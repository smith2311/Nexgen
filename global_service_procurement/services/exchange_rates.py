"""
Global Service Procurement — exchange rates
─────────────────────────────────────────────────────────────────────────────
The rate a Subsidiaries Purchase row is converted to INR at: 1 unit of the
row's Currency, in rupees, on the row's PO Date.

SOURCE
The same public service the old procurement tool used:

    GET {base}/getrate/<yyyy-mm-dd>/<FROM>/INR    the rate on a date
    GET {base}/getlatest/<FROM>/INR               the latest rate
    GET {base}/currencies                         every code it knows

Each answers with a bare number on success. An unknown code answers "False"
and a date it has no data for answers "Date … out of range" — both are read
here as "no rate", never as an error that stops a save.

The base URL is ``settings.GSP_FX_API_BASE`` when set, so a proxy or a
different provider with the same shape can be swapped in without a code
change.

CACHING
A rate for a past date does not change, so each (currency, date) pair is
fetched once and stored in GspExchangeRate. A bulk upload resolves all of its
distinct pairs up front with ``rates_for``, in parallel, so a 2,000-row sheet
costs as many requests as it has distinct currency-and-date pairs that have
never been seen before — usually a handful.

A PO Date in the future has no rate yet. The latest rate is used for it and
is NOT cached against that date, so the date's real rate replaces it once
the row is saved again after that day.
"""
import datetime as dt
import logging
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, InvalidOperation

import requests
from django.conf import settings
from django.core.cache import cache
from django.db import IntegrityError
from django.utils import timezone

logger = logging.getLogger(__name__)

DEFAULT_API_BASE = "http://currencies.apps.grandtrunk.net"
BASE_CURRENCY = "INR"
TIMEOUT_SECONDS = 8
MAX_WORKERS = 8

_CODES_CACHE_KEY = "gsp:fx:supported-codes"
_CODES_CACHE_SECONDS = 24 * 60 * 60


def _base():
    return getattr(settings, "GSP_FX_API_BASE", DEFAULT_API_BASE).rstrip("/")


def normalise_code(value):
    """ " usd " -> "USD"; anything blank -> "". """
    return str(value or "").strip().upper()


def as_date(value):
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, str) and value:
        try:
            return dt.date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _get(path):
    """The body of one API call, or None if it could not be made."""
    try:
        response = requests.get(_base() + path, timeout=TIMEOUT_SECONDS)
    except requests.RequestException as exc:
        logger.warning("GSP exchange-rate request failed: %s (%s)", path, exc)
        return None
    if response.status_code != 200:
        logger.warning("GSP exchange-rate request %s answered %s",
                       path, response.status_code)
        return None
    return response.text.strip()


def _parse_rate(text):
    """A positive Decimal, or None for "False", "out of range" and the like."""
    if not text:
        return None
    try:
        rate = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    if not rate.is_finite() or rate <= 0:
        return None
    return rate.quantize(Decimal("0.000001"))


def fetch(code, on_date):
    """
    Ask the API directly — no cache. ``(rate, rate_date_used)`` or
    ``(None, None)``.

    A date after today asks for the latest rate instead, since the API has
    nothing for the future; the date returned is then today's.
    """
    code = normalise_code(code)
    on_date = as_date(on_date)
    if not code or on_date is None:
        return None, None
    if code == BASE_CURRENCY:
        return Decimal("1"), on_date

    today = timezone.localdate()
    if on_date > today:
        return _parse_rate(_get("/getlatest/{}/{}".format(code, BASE_CURRENCY))), today
    rate = _parse_rate(_get("/getrate/{}/{}/{}".format(
        on_date.isoformat(), code, BASE_CURRENCY)))
    return rate, on_date


def _cached(pairs):
    """{(code, date): rate} for the pairs already stored."""
    from ..models import GspExchangeRate

    if not pairs:
        return {}
    codes = {code for code, _ in pairs}
    dates = {day for _, day in pairs}
    found = {}
    rows = (GspExchangeRate.objects
            .filter(currency__in=codes, rate_date__in=dates)
            .values_list("currency", "rate_date", "rate"))
    for code, day, rate in rows:
        if (code, day) in pairs:
            found[(code, day)] = rate
    return found


def _store(code, day, rate):
    from ..models import GspExchangeRate

    try:
        GspExchangeRate.objects.update_or_create(
            currency=code, rate_date=day, defaults={"rate": rate})
    except IntegrityError:
        # Two requests stored the same pair at once; either copy is right.
        pass


def rates_for(pairs):
    """
    ``{(CODE, date): Decimal rate or None}`` for every pair asked about.

    INR is always 1. Stored pairs are read in one query; the rest are fetched
    in parallel and stored, except a future date's stand-in (see the module
    note). A pair that cannot be resolved maps to None.
    """
    wanted = set()
    out = {}
    for code, day in pairs:
        code, day = normalise_code(code), as_date(day)
        if not code or day is None:
            continue
        if code == BASE_CURRENCY:
            out[(code, day)] = Decimal("1")
        else:
            wanted.add((code, day))

    known = _cached(wanted)
    out.update(known)
    missing = sorted(wanted - set(known))
    if not missing:
        return out

    workers = max(1, min(MAX_WORKERS, len(missing)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda pair: fetch(*pair), missing))

    for (code, day), (rate, used) in zip(missing, results):
        out[(code, day)] = rate
        if rate is not None and used == day:
            _store(code, day, rate)
    return out


def rate_for(code, on_date):
    """One pair — the Add/Edit card's lookup and a single save."""
    code, day = normalise_code(code), as_date(on_date)
    if not code or day is None:
        return None
    return rates_for([(code, day)]).get((code, day))


def supported_codes():
    """
    Every code the rates API can convert, as a set — or None if the list
    cannot be fetched right now, in which case callers fall back to the ISO
    4217 list in services/currency_master.py rather than refusing everything.
    """
    codes = cache.get(_CODES_CACHE_KEY)
    if codes is not None:
        return set(codes)
    text = _get("/currencies")
    if not text:
        return None
    codes = sorted({normalise_code(line) for line in text.splitlines()
                    if len(line.strip()) == 3 and line.strip().isalpha()})
    if not codes:
        return None
    cache.set(_CODES_CACHE_KEY, codes, _CODES_CACHE_SECONDS)
    return set(codes)
