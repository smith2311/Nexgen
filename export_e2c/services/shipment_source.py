"""
export_e2c/services/shipment_source.py

The Export Shipment register live from Merigate: ExportShipmentDataHandler.ashx
on the same .NET service, with the same login and the same cached SID as the
Real Estate handlers (real_estate.services.portfolio_source).

THE PAGES
The handler pages at a fixed 50 rows (``?page=n``; no page size is honoured)
and its only filters are a searchby/vertical/country trio the page does not
need, so the register is fetched whole — page 1 for the page count, then the
rest a few at a time. ~18,000 rows take 25–70 s, far too long for a request,
so the fetch runs in the background (refresh() → the Celery worker when one
answers, else a thread; core/background.dispatch) and the page polls status()
for its progress. A complete fetch is current for E2C_SHIPMENT_CACHE_SECONDS
and kept with no expiry after that: snapshot() serves it — stale while a newer
one is fetched, or while the service is down — so the page waits only the
first time. The rows, the progress and the one-fetch-at-a-time lock all live
in the Django cache: Redis when configured, so every process shares one fetch;
LocMem otherwise, where each process fetches once for itself.

Its own HTTP rather than portfolio_source._call: one kept-alive session per
worker (a TLS handshake per page is what made pages time out), a page retried
before the fetch gives up, and no "service down" flag — one slow page out of
366 must not blank the Real Estate dashboard for a minute.

THE ROWS
Each row is normalised once into a ShipmentRow: text trimmed with "NA" read as
blank, dates as dates, EId / Invoice Qty / Value as numbers. The Excel
download writes the Export Shipment Master's columns (EXPORT_COLUMNS), in its
order and under its headers, so the file uploads straight back into E2E.
"""
from __future__ import annotations

import datetime as dt
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, InvalidOperation

import requests
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from real_estate.services import portfolio_source

from . import e2e

log = logging.getLogger(__name__)

HANDLER = "ExportShipmentDataHandler.ashx"
ROWS_CACHE_KEY = "e2c.live_shipments"
# Set for E2C_SHIPMENT_CACHE_SECONDS after a complete fetch: the rows are current.
CURRENT_CACHE_KEY = "e2c.live_shipments.current"
WORKERS = 8
ATTEMPTS = 3
CONNECT_TIMEOUT = 10
#: A page answers in well under a second; this is for a busy server.
READ_TIMEOUT = 60


class ShipmentSourceError(Exception):
    """The register could not be read. The message is safe to show the user."""


#: The Export Shipment Master's columns, in its order: (header, handler key, attribute, kind).
EXPORT_COLUMNS = [
    ("EId", "eId", "eid", "int"), ("Vertical", "vertical", "vertical", "text"),
    ("Country", "country", "country", "text"), ("ConsigneeName", "consigneeName", "consignee_name", "text"),
    ("SONo", "soNo", "so_no", "text"), ("InvoiceNo", "invoiceNo", "invoice_no", "text"),
    ("InvoiceDate", "invoiceDate", "invoice_date", "date"), ("InvoiceQty", "invoiceQty", "invoice_qty", "dec"),
    ("InvoiceValue", "invoiceValue", "invoice_value", "dec"), ("Incoterms", "incoterms", "incoterms", "text"),
    ("Forwarder", "forwarder", "forwarder", "text"), ("AWBNo", "awbNo", "awb_no", "text"),
    ("AWBDate", "awbDate", "awb_date", "date"), ("Airline", "airline", "airline", "text"),
    ("ETD", "etd", "etd", "date"), ("ETA", "eta", "eta", "date"),
    ("RevisedETD", "revisedETD", "revised_etd", "date"), ("RevisedETA", "revisedETA", "revised_eta", "date"),
    ("ActualETA", "actualETA", "actual_eta", "date"), ("ActualArrival", "actualArrival", "actual_arrival", "date"),
    ("Status", "status", "status", "text"), ("Remarks", "remarks", "remarks", "text"),
    ("CreatedBy", "createdBy", "created_by", "text"), ("CreatedDate", "createdDate", "created_date", "date"),
    ("ModifiedBy", "modifiedBy", "modified_by", "text"), ("ModifiedDate", "modifiedDate", "modified_date", "date"),
    ("IsDeleted", "isDeleted", "is_deleted", "text"), ("DeletedBy", "deletedBy", "deleted_by", "text"),
    ("DeletedDate", "deletedDate", "deleted_date", "date"), ("Currency", "currency", "currency", "text"),
    ("DispatchDate", "dispatchDate", "dispatch_date", "date"),
    ("ExpDispatchDate", "expDispatchDate", "exp_dispatch_date", "date"),
]
#: What the handler sends beyond the template: shown on the page, not exported.
EXTRA_COLUMNS = [
    ("Mode", "mode", "mode", "text"),
    ("Email Sent Status", "emailSentStatus", "email_sent_status", "text"),
    ("Email Sent Date", "emailSentDate", "email_sent_date", "date"),
    ("WhatsApp Sent Status", "whatsAppSentStatus", "whatsapp_sent_status", "text"),
    ("WhatsApp Sent Date", "whatsAppSentDate", "whatsapp_sent_date", "date"),
]

_BLANKS = {"", "na", "n/a", "null", "none", "-", "&nbsp;"}


class ShipmentRow:
    """One shipment: the handler's keys as snake_case attributes, typed.

    Carries the attribute names e2e.shipment_stage reads (status, awb_no,
    actual_arrival, dispatch_date)."""

    def __init__(self, raw):
        for _h, key, attr, kind in EXPORT_COLUMNS + EXTRA_COLUMNS:
            setattr(self, attr, _parse(raw.get(key), kind))
        self.deleted = self.is_deleted.lower() == "true"
        self.stage = e2e.shipment_stage(self)
        self.status_label = e2e.tidy_status(self.status)
        self.mode_label = e2e.tidy_status(self.mode)
        self.eta_now = self.revised_eta or self.eta

    @property
    def overdue(self):
        return (self.stage in ("transit", "awb", "not_dispatched")
                and self.eta_now is not None and self.eta_now < dt.date.today())


def _text(value):
    text = " ".join(str(value if value is not None else "").split())
    return "" if text.lower() in _BLANKS else text


def _parse(value, kind):
    text = _text(value)
    if kind == "text" or not text:
        return text if kind == "text" else None
    if kind == "date":
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y"):
            try:
                return dt.datetime.strptime(text[:19], fmt).date()
            except ValueError:
                continue
        return None
    try:
        number = Decimal(text.replace(",", ""))
    except InvalidOperation:
        return None
    return int(number) if kind == "int" else number


_local = threading.local()


def _session():
    if not hasattr(_local, "session"):
        _local.session = requests.Session()
        if settings.REAL_ESTATE_API_HOST_HEADER:
            _local.session.headers["Host"] = settings.REAL_ESTATE_API_HOST_HEADER
    return _local.session


def _sid(renew=False):
    try:
        if not renew:
            sid = cache.get(portfolio_source.SID_CACHE_KEY)
            if sid:
                return sid
        return portfolio_source._new_sid()
    except portfolio_source.PortfolioSourceError as exc:
        raise ShipmentSourceError(str(exc).replace("Real Estate", "Export Shipment")) from exc


def _request(n, sid):
    url = f"{settings.REAL_ESTATE_API_BASE_URL}/{HANDLER}"
    for attempt in range(1, ATTEMPTS + 1):
        try:
            resp = _session().get(url, params={"page": n}, headers={"SID": sid},
                                  timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))
            resp.raise_for_status()
            return resp.json()
        except (requests.ConnectionError, requests.Timeout) as exc:
            log.warning("Export Shipment page %s, attempt %s: %s", n, attempt, exc)
            if attempt == ATTEMPTS:
                raise ShipmentSourceError(
                    f"The Export Shipment service at {settings.REAL_ESTATE_API_BASE_URL} did not answer. "
                    "Try again in a moment.") from exc
        except (requests.RequestException, ValueError) as exc:
            log.warning("Export Shipment page %s failed: %s", n, exc)
            raise ShipmentSourceError("The Export Shipment service returned an unexpected response.") from exc


def _page(n):
    body = _request(n, _sid())
    if not body.get("success") and "sid" in str(body.get("error", "")).lower():
        # Recycled app pool: one fresh SID, one more try.
        body = _request(n, _sid(renew=True))
    if not body.get("success"):
        raise ShipmentSourceError("The Export Shipment service reported: {}".format(
            body.get("error") or "an unknown error"))
    return body


def _fetch_raw(progress):
    # Page 1 first: it says how many pages there are, and leaves a live SID in
    # the cache so the workers do not each ask for one.
    first = _page(1)
    pages = int(first.get("totalPages") or 1)
    progress(1, pages)
    data = list(first.get("data") or [])
    if pages > 1:
        with ThreadPoolExecutor(WORKERS) as pool:
            for done, body in enumerate(pool.map(_page, range(2, pages + 1)), start=2):
                data.extend(body.get("data") or [])
                progress(done, pages)
    total = first.get("totalRecords")
    if total is not None and len(data) != int(total):
        log.warning("Export Shipment register: %s rows read, the handler reported %s", len(data), total)
    return data


# ── The background fetch ─────────────────────────────────────────────────────
# Shared through the cache, because with Redis the fetch may run in the Celery
# worker while status() is answered by any web process.
#: Present while a fetch runs. Expires on its own if the fetcher died with it.
FETCH_LOCK_KEY = "e2c.live_shipments.fetching"
#: {"done", "pages", "error"} of the latest fetch.
FETCH_STATE_KEY = "e2c.live_shipments.fetch"
#: A fetch takes 25–70 s; a lock this old belongs to a fetch that is not coming back.
FETCH_LOCK_SECONDS = 15 * 60
CACHE_DOWN_MESSAGE = ("The shipment cache is unavailable right now, so a fresh copy has "
                      "nowhere to be kept. Try again in a minute.")
_IDLE = {"done": 0, "pages": 0, "error": ""}
#: Set (in this process) when the shared cache could not be reached at all.
_cache_down = False


def _progress(done, pages):
    cache.set(FETCH_STATE_KEY, {"done": done, "pages": pages, "error": ""}, FETCH_LOCK_SECONDS)


def fetch():
    """Read the whole register into the cache. The body of the background job."""
    try:
        got = {"rows": [ShipmentRow(r) for r in _fetch_raw(_progress)], "fetched_at": timezone.now()}
    except ShipmentSourceError as exc:
        cache.set(FETCH_STATE_KEY, {**_IDLE, "error": str(exc)}, None)
    except Exception:                      # a background job's exception would vanish
        log.exception("Export Shipment fetch failed")
        cache.set(FETCH_STATE_KEY, {**_IDLE, "error": "The Export Shipment register could not be read."}, None)
    else:
        cache.set(CURRENT_CACHE_KEY, True, settings.E2C_SHIPMENT_CACHE_SECONDS)
        cache.set(ROWS_CACHE_KEY, got, None)
    finally:
        cache.delete(FETCH_LOCK_KEY)


def refresh(force=False):
    """Start a fetch unless one is running or (without ``force``) the rows are current."""
    global _cache_down
    if not force and cache.get(CURRENT_CACHE_KEY):
        return False
    # cache.add is atomic in Redis and LocMem alike: exactly one caller wins.
    acquired = cache.add(FETCH_LOCK_KEY, True, FETCH_LOCK_SECONDS)
    if acquired is None:
        # django-redis with IGNORE_EXCEPTIONS answers None when Redis is down.
        # Fetching then would only repeat on every page view — the rows could
        # not be kept — so say so instead.
        _cache_down = True
        return False
    _cache_down = False
    if not acquired:
        return False                       # a fetch is already running somewhere
    cache.set(FETCH_STATE_KEY, dict(_IDLE), FETCH_LOCK_SECONDS)

    from core.background import dispatch

    from ..tasks import fetch_shipments_task

    dispatch(fetch_shipments_task)
    return True


def snapshot():
    """The last complete fetch — {"rows": [ShipmentRow], "fetched_at"} — or None."""
    return cache.get(ROWS_CACHE_KEY)


def status():
    state = {**_IDLE, **(cache.get(FETCH_STATE_KEY) or {})}
    if _cache_down:
        state["error"] = CACHE_DOWN_MESSAGE
    return {**state, "running": bool(cache.get(FETCH_LOCK_KEY)),
            "current": bool(cache.get(CURRENT_CACHE_KEY))}


def export_row(s):
    """A row in EXPORT_COLUMNS order: dates and numbers typed, text trimmed."""
    return [getattr(s, attr) for _h, _key, attr, _kind in EXPORT_COLUMNS]
