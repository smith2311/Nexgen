"""The Real Estate register as the .NET handlers serve it.

Two calls: GenerateSID.ashx trades the configured username and password for a
session id, and RealEstateHandler.ashx returns every non-deleted agreement for that
id. The portfolio dashboard reads this register instead of the local
RealEstateMaster table.

THE SID
It lives in the handler's Application memory, so an IIS recycle forgets it
without telling anyone. The SID is cached here and, on "Invalid SID", fetched
once more and the call repeated, so a recycle costs one extra round trip
rather than an error on the page.

THE ROWS
One fetch serves the cards and every panel. The register is a few hundred rows,
so it is fetched whole (no pageNo / pageSize) and cached for
REAL_ESTATE_API_CACHE_SECONDS; each panel then aggregates in memory. Refresh on
the page passes ``fresh`` to skip the cache.

Each row is normalised once, on the way in, into the flat shape
services/portfolio.py aggregates: text columns trimmed with "NA" read as
blank, Rent and Total Area as numbers ("10,000" included), and the agreement
dates as dates.
"""
import logging
from datetime import datetime

import requests
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from .. import constants as C

log = logging.getLogger(__name__)

SID_CACHE_KEY = 're.portfolio.sid'
ROWS_CACHE_KEY = 're.portfolio.rows'
LOOKUPS_CACHE_KEY = 're.portfolio.lookups'
# The last complete set of names, kept with no expiry: what the dashboard
# shows while a master (or the whole service) cannot be read.
LAST_LOOKUPS_CACHE_KEY = 're.portfolio.lookups.last'

# Set when the service could not be reached. Until it expires every call
# fails at once instead of each waiting out the timeout — a dashboard makes
# eight requests, and each used to wait for several handlers in turn.
DOWN_CACHE_KEY = 're.portfolio.down'
DOWN_SECONDS = 60
# How long to wait for a connection, as opposed to an answer. A server that
# is up connects in milliseconds.
CONNECT_TIMEOUT = 5
# How long a lookup that failed is reused before the master is asked again.
FAILED_LOOKUP_SECONDS = 60

# id -> name masters, by the ``lookup`` key portfolio_columns uses:
# (handler, id key, name key[, parent key]). Division is a company in
# Company_Master. A parent key also yields ``<key>_parent`` ({id: parent id}),
# which is how the State filter narrows to the countries picked.
LOOKUP_HANDLERS = {
    'country': ('CountriesHandler.ashx', 'id', 'name'),
    'state': ('StateMaster1Handler.ashx', 'id', 'name', 'countryId'),
    'division': ('CompaniesHandler.ashx', 'cId', 'companyName'),
}

# The ``source`` of every register row; uploaded rows say "Uploaded".
SOURCE_LIVE = 'Live'

# What the handler's data entry uses for "nothing here".
_BLANKS = {'', 'na', 'n/a', 'null', 'none', '-'}


class PortfolioSourceError(Exception):
    """The register could not be read. The message is safe to show the user."""


# ─────────────────────────────────────────────
# HTTP
# ─────────────────────────────────────────────
def _url(name):
    return '{}/{}'.format(settings.REAL_ESTATE_API_BASE_URL, name)


def _unreachable():
    return PortfolioSourceError(
        'The Real Estate service at {} is not reachable. Check that it is '
        'running and that this server can reach it.'.format(
            settings.REAL_ESTATE_API_BASE_URL))


def _call(method, name, headers=None, **kwargs):
    if cache.get(DOWN_CACHE_KEY):
        raise _unreachable()
    headers = dict(headers or {})
    if settings.REAL_ESTATE_API_HOST_HEADER:
        headers['Host'] = settings.REAL_ESTATE_API_HOST_HEADER
    kwargs['headers'] = headers
    read = settings.REAL_ESTATE_API_TIMEOUT
    try:
        resp = requests.request(method, _url(name),
                                timeout=(min(CONNECT_TIMEOUT, read), read),
                                **kwargs)
        resp.raise_for_status()
        return resp.json()
    except requests.ConnectionError:
        # ConnectTimeout is a ConnectionError too: nothing answered at all.
        log.warning('Real Estate handler unreachable at %s', _url(name))
        cache.set(DOWN_CACHE_KEY, True, DOWN_SECONDS)
        raise _unreachable()
    except requests.Timeout:
        cache.set(DOWN_CACHE_KEY, True, DOWN_SECONDS)
        raise PortfolioSourceError('The Real Estate service did not answer in '
                                   'time. Try again in a moment.')
    except (requests.RequestException, ValueError) as exc:
        log.warning('Real Estate handler %s failed: %s', name, exc)
        raise PortfolioSourceError('The Real Estate service returned an '
                                   'unexpected response.')


def _new_sid():
    if not (settings.REAL_ESTATE_API_USERNAME and settings.REAL_ESTATE_API_PASSWORD):
        raise PortfolioSourceError(
            'The Real Estate service credentials are not configured '
            '(REAL_ESTATE_API_USERNAME / REAL_ESTATE_API_PASSWORD).')
    body = _call('POST', 'GenerateSID.ashx', data={
        'username': settings.REAL_ESTATE_API_USERNAME,
        'password': settings.REAL_ESTATE_API_PASSWORD,
    })
    sid = body.get('sid') if body.get('success') else None
    if not sid:
        raise PortfolioSourceError('The Real Estate service refused the '
                                   'configured credentials.')
    # No expiry of our own: the handler decides when a SID dies, and says so.
    cache.set(SID_CACHE_KEY, sid, None)
    return sid


def _get(name):
    """GET a handler with the cached SID, renewing it once if it has died.

    CompaniesHandler.ashx answers with the bare list rather than
    ``{"success": …, "data": […]}``; it is wrapped so every caller sees one
    shape."""
    sid = cache.get(SID_CACHE_KEY) or _new_sid()
    body = _call('GET', name, headers={'SID': sid})
    if isinstance(body, list):
        return {'success': True, 'data': body}
    if not body.get('success') and 'sid' in str(body.get('error', '')).lower():
        # Recycled app pool — one fresh SID, one retry, then give up.
        body = _call('GET', name, headers={'SID': _new_sid()})
    return body


def _fetch_raw():
    body = _get('RealEstateHandler.ashx')
    if not body.get('success'):
        raise PortfolioSourceError('The Real Estate service reported: {}'.format(
            body.get('error') or 'an unknown error'))
    data = body.get('data')
    if not isinstance(data, list):
        raise PortfolioSourceError('The Real Estate service returned no data.')
    return data


# ─────────────────────────────────────────────
# NORMALISING
# ─────────────────────────────────────────────
def _text(value):
    text = str(value if value is not None else '').strip()
    return '' if text.lower() in _BLANKS else text


def _number(value):
    text = _text(value).replace(',', '')
    try:
        return float(text) if text else 0.0
    except ValueError:
        return 0.0


def _date(value):
    text = _text(value)
    if not text:
        return None
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d', '%d-%m-%Y'):
        try:
            return datetime.strptime(text[:19], fmt).date()
        except ValueError:
            continue
    return None


def expiry_bucket(end, today):
    """The local dashboard's five lease buckets, by days to the end date."""
    if end is None:
        return ''
    days = (end - today).days
    for _key, label, _view, _action, lo, hi in C.LEASE_BUCKETS:
        if (lo is None or days >= lo) and (hi is None or days <= hi):
            return label
    return ''


def normalise(raw, today=None):
    today = today or timezone.localdate()
    start = _date(raw.get('agreementStartDate'))
    end = _date(raw.get('agreementEndDate'))
    return {
        'id': raw.get('rId'),
        'unique_code': _text(raw.get('uniqueCode')),
        'landlord': _text(raw.get('landLordName')),
        'vendor_code': _text(raw.get('vendorCode')),
        'region': _text(raw.get('region')),
        'continent': _text(raw.get('continent')),
        'country': _id_key(raw.get('country')),
        'state': _id_key(raw.get('stateId')),
        'city': _text(raw.get('cityId')),
        'division': _id_key(raw.get('division')),
        'property_type': _text(raw.get('propertyType')),
        'agreement_status': _text(raw.get('agreementStatus')),
        'agreement_type': _text(raw.get('agreementType')),
        'lease_type': _text(raw.get('leaseType')),
        'currency': _text(raw.get('currency')),
        'contact_person': _text(raw.get('contactPersonNamePremises')),
        'address': _text(raw.get('address')),
        'notice_period': _text(raw.get('noticePeriod')),
        'rent': _number(raw.get('rent')),
        'rent_local': _number(raw.get('rentInLocalCurrency')),
        'area': _number(raw.get('totalArea')),
        'start_date': start,
        'end_date': end,
        'start_year': str(start.year) if start else '',
        'end_year': str(end.year) if end else '',
        'expiry_bucket': expiry_bucket(end, today),
        'source': SOURCE_LIVE,
    }


# ─────────────────────────────────────────────
# ENTRY POINT
# ─────────────────────────────────────────────
def _id_key(value):
    """101, 101.0 and "101" are the same id; the register sends text."""
    text = _text(value)
    try:
        return str(int(float(text)))
    except ValueError:
        return text


def _lookup(handler, id_key='id', name_key='name', parent_key=None):
    """``({id: name}, {id: parent id})`` from one master. A master that
    cannot be read is two empty maps — the dashboard then shows ids, it does
    not fail. The parent map is empty unless ``parent_key`` is given."""
    try:
        body = _get(handler)
    except PortfolioSourceError as exc:
        log.warning('Real Estate lookup %s unavailable: %s', handler, exc)
        return {}, {}
    if not body.get('success') or not isinstance(body.get('data'), list):
        log.warning('Real Estate lookup %s failed: %s', handler, body.get('error'))
        return {}, {}
    names, parents = {}, {}
    for r in body['data']:
        if not (isinstance(r, dict) and _text(r.get(id_key)) and _text(r.get(name_key))):
            continue
        key = _id_key(r.get(id_key))
        names[key] = _text(r.get(name_key))
        if parent_key and _text(r.get(parent_key)):
            parents[key] = _id_key(r.get(parent_key))
    return names, parents


def fetch_lookups(fresh=False):
    """``{"country": {id: name}, "state": …, "division": …,
    "state_parent": {state id: country id}}``, cached like the rows."""
    if not fresh:
        cached = cache.get(LOOKUPS_CACHE_KEY)
        if cached is not None:
            return cached
    lookups = {}
    for key, spec in LOOKUP_HANDLERS.items():
        lookups[key], parents = _lookup(*spec)
        if len(spec) > 3:
            lookups[key + '_parent'] = parents
    if all(lookups[key] for key in LOOKUP_HANDLERS):
        cache.set(LOOKUPS_CACHE_KEY, lookups, settings.REAL_ESTATE_API_CACHE_SECONDS)
        cache.set(LAST_LOOKUPS_CACHE_KEY, lookups, None)
        return lookups
    # A master could not be read. Show the last names that could, and only
    # ask again after a short while — not on every one of the page's requests.
    fallback = cache.get(LAST_LOOKUPS_CACHE_KEY) or lookups
    cache.set(LOOKUPS_CACHE_KEY, fallback, FAILED_LOOKUP_SECONDS)
    return fallback


def fetch_rows(fresh=False):
    """Every agreement, normalised. Cached; ``fresh`` re-reads the handler,
    trying it again even if it was just found unreachable."""
    if fresh:
        cache.delete(DOWN_CACHE_KEY)
    else:
        cached = cache.get(ROWS_CACHE_KEY)
        if cached is not None:
            return cached
    today = timezone.localdate()
    rows = [normalise(r, today) for r in _fetch_raw() if isinstance(r, dict)]
    cache.set(ROWS_CACHE_KEY, rows, settings.REAL_ESTATE_API_CACHE_SECONDS)
    return rows
