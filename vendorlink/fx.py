"""Exchange rates, for showing every vendor quote in INR.

Vendors bid in their own currency — a German 3PL may quote EUR or, just as
often, USD. Meril reads the results in INR, so every figure on every VendorLink
screen is converted here.

**Rates are stored, not just cached.** A quote converted today and the same
quote converted next month are different numbers, and a procurement record has
to be able to say which rate it used. Each fetch is written to ``FxRate`` with
its timestamp, so a converted figure can always be shown with the rate and the
age behind it.

**Nothing is ever converted at a guessed rate.** If no rate is available the
conversion returns ``None`` and the caller shows the vendor's own currency
untouched. A missing rate must never degrade into a plausible-looking wrong
number: a bad rate on a bid still reads as a price, and would be acted on.

**Providers.** Which service to call is configuration, because an API key does
not identify its provider. Two shapes are supported:

* ``open-er-api`` (the default) — ``https://open.er-api.com/v6/latest/<base>``,
  HTTPS and no key required, so conversion works before anyone signs up.
* ``exchangerate-api`` — the keyed v6 endpoint of the same service, used when
  ``CURRENCY_CONVERSION_API_KEY`` is set.

A third shape, ``http://currencies.apps.grandtrunk.net/getlatest/{from}/{to}``,
was suggested but is deliberately not the default: it is plain HTTP, so the
rate can be altered in transit, and it takes no key at all — which is what
made the presence of a configured key ambiguous in the first place. It is
supported as ``grandtrunk`` for anyone who wants it.
"""

from __future__ import annotations

import datetime as dt
import logging
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

#: What everything is reported in.
TARGET = "INR"

#: How long a stored rate is treated as current. Procurement decisions are not
#: made on intraday moves, and refetching per page view would put an external
#: service in the path of every render.
MAX_AGE_HOURS = 12

#: Never let a page hang on the rates service.
TIMEOUT_SECONDS = 6

#: Country -> the currency a vendor there is most likely to quote. Used only to
#: preselect the bid form; the vendor can always choose another, which is the
#: whole point — plenty of German suppliers quote in USD.
COUNTRY_CURRENCY = {
    "India": "INR",
    "Germany": "EUR",
    "France": "EUR",
    "Italy": "EUR",
    "Spain": "EUR",
    "Netherlands": "EUR",
    "Belgium": "EUR",
    "Ireland": "EUR",
    "Austria": "EUR",
    "Portugal": "EUR",
    "United States": "USD",
    "United States of America": "USD",
    "United Kingdom": "GBP",
    "United Arab Emirates": "AED",
    "Saudi Arabia": "SAR",
    "Singapore": "SGD",
    "Japan": "JPY",
    "China": "CNY",
    "Australia": "AUD",
    "Canada": "CAD",
    "Switzerland": "CHF",
}


def default_currency_for(country):
    """The currency to preselect for a vendor in ``country``.

    A default, never a constraint — see COUNTRY_CURRENCY.
    """
    return COUNTRY_CURRENCY.get((country or "").strip(), "USD")


def _provider():
    return (getattr(settings, "CURRENCY_CONVERSION_PROVIDER", "") or "open-er-api").strip()


def _api_key():
    return (getattr(settings, "CURRENCY_CONVERSION_API_KEY", "") or "").strip()


def _endpoint(base):
    """(url, kind) for the configured provider, or (None, None) if unusable."""
    provider = _provider()
    key = _api_key()

    if provider == "exchangerate-api":
        if not key:
            # Falling back rather than failing: the keyless endpoint of the
            # same service answers the same question.
            return f"https://open.er-api.com/v6/latest/{base}", "rates"
        return f"https://v6.exchangerate-api.com/v6/{key}/latest/{base}", "conversion_rates"
    if provider == "fixer":
        return f"https://data.fixer.io/api/latest?access_key={key}&base={base}", "rates"
    if provider == "openexchangerates":
        return f"https://openexchangerates.org/api/latest.json?app_id={key}&base={base}", "rates"
    if provider == "currencylayer":
        return f"https://api.currencylayer.com/live?access_key={key}&source={base}", "quotes"
    if provider == "grandtrunk":
        return f"http://currencies.apps.grandtrunk.net/getlatest/{base}/{TARGET}", "bare"
    return f"https://open.er-api.com/v6/latest/{base}", "rates"


def _parse(payload, kind, base):
    """Pull the base->INR rate out of a provider response."""
    if kind == "bare":
        return Decimal(str(payload).strip())
    if kind == "quotes":
        # currencylayer keys its quotes as e.g. "USDINR".
        value = payload.get("quotes", {}).get(f"{base}{TARGET}")
        return None if value is None else Decimal(str(value))
    value = payload.get(kind, {}).get(TARGET)
    return None if value is None else Decimal(str(value))


def fetch_rate(base):
    """Ask the provider for base->INR. Returns a Decimal, or None on any failure.

    Deliberately swallows every error into None. A rates service being down,
    rate-limited or newly reshaped must not 500 a procurement screen — the
    caller renders the original currency instead.
    """
    base = (base or "").upper()
    if not base or base == TARGET:
        return Decimal("1")

    url, kind = _endpoint(base)
    if not url:
        return None

    try:
        import requests

        response = requests.get(url, timeout=TIMEOUT_SECONDS)
        response.raise_for_status()
        rate = _parse(response.text if kind == "bare" else response.json(), kind, base)
    except Exception as exc:
        logger.warning("FX lookup failed for %s->%s via %s: %s", base, TARGET, _provider(), exc)
        return None

    if rate is None or rate <= 0:
        logger.warning("FX lookup for %s->%s returned no usable rate", base, TARGET)
        return None
    return rate


#: Every country's own currency, by ISO 3166 short name, for working out the
#: currency of a bill from its country. Deliberately separate from
#: COUNTRY_CURRENCY above: that one is a vendor-form *default* that falls back
#: to USD, and widening it would change what the vendor screens preselect.
#: This one has no fallback — a country it does not know gets no currency, and
#: the caller reports it rather than guessing.
ISO_COUNTRY_CURRENCY = {
    "Afghanistan": "AFN", "Albania": "ALL", "Algeria": "DZD", "Andorra": "EUR", "Angola": "AOA",
    "Antigua and Barbuda": "XCD", "Argentina": "ARS", "Armenia": "AMD", "Australia": "AUD",
    "Austria": "EUR", "Azerbaijan": "AZN", "Bahamas": "BSD", "Bahrain": "BHD", "Bangladesh": "BDT",
    "Barbados": "BBD", "Belarus": "BYN", "Belgium": "EUR", "Belize": "BZD", "Benin": "XOF",
    "Bhutan": "BTN", "Bolivia": "BOB", "Bosnia and Herzegovina": "BAM", "Botswana": "BWP",
    "Brazil": "BRL", "Brunei": "BND", "Bulgaria": "BGN", "Burkina Faso": "XOF", "Burundi": "BIF",
    "Cabo Verde": "CVE", "Cambodia": "KHR", "Cameroon": "XAF", "Canada": "CAD",
    "Central African Republic": "XAF", "Chad": "XAF", "Chile": "CLP", "China": "CNY",
    "Colombia": "COP", "Comoros": "KMF", "Congo": "XAF", "Democratic Republic of the Congo": "CDF",
    "Costa Rica": "CRC", "Cote d'Ivoire": "XOF", "Croatia": "EUR", "Cuba": "CUP", "Cyprus": "EUR",
    "Czechia": "CZK", "Denmark": "DKK", "Djibouti": "DJF", "Dominica": "XCD",
    "Dominican Republic": "DOP", "Ecuador": "USD", "Egypt": "EGP", "El Salvador": "USD",
    "Equatorial Guinea": "XAF", "Eritrea": "ERN", "Estonia": "EUR", "Eswatini": "SZL",
    "Ethiopia": "ETB", "Fiji": "FJD", "Finland": "EUR", "France": "EUR", "Gabon": "XAF",
    "Gambia": "GMD", "Georgia": "GEL", "Germany": "EUR", "Ghana": "GHS", "Greece": "EUR",
    "Grenada": "XCD", "Guatemala": "GTQ", "Guinea": "GNF", "Guinea-Bissau": "XOF", "Guyana": "GYD",
    "Haiti": "HTG", "Honduras": "HNL", "Hong Kong": "HKD", "Hungary": "HUF", "Iceland": "ISK",
    "India": "INR", "Indonesia": "IDR", "Iran": "IRR", "Iraq": "IQD", "Ireland": "EUR",
    "Israel": "ILS", "Italy": "EUR", "Jamaica": "JMD", "Japan": "JPY", "Jordan": "JOD",
    "Kazakhstan": "KZT", "Kenya": "KES", "Kiribati": "AUD", "Kosovo": "EUR", "Kuwait": "KWD",
    "Kyrgyzstan": "KGS", "Laos": "LAK", "Latvia": "EUR", "Lebanon": "LBP", "Lesotho": "LSL",
    "Liberia": "LRD", "Libya": "LYD", "Liechtenstein": "CHF", "Lithuania": "EUR",
    "Luxembourg": "EUR", "Macao": "MOP", "Madagascar": "MGA", "Malawi": "MWK", "Malaysia": "MYR",
    "Maldives": "MVR", "Mali": "XOF", "Malta": "EUR", "Marshall Islands": "USD",
    "Mauritania": "MRU", "Mauritius": "MUR", "Mexico": "MXN", "Micronesia": "USD",
    "Moldova": "MDL", "Monaco": "EUR", "Mongolia": "MNT", "Montenegro": "EUR", "Morocco": "MAD",
    "Mozambique": "MZN", "Myanmar": "MMK", "Namibia": "NAD", "Nauru": "AUD", "Nepal": "NPR",
    "Netherlands": "EUR", "New Zealand": "NZD", "Nicaragua": "NIO", "Niger": "XOF",
    "Nigeria": "NGN", "North Korea": "KPW", "North Macedonia": "MKD", "Norway": "NOK",
    "Oman": "OMR", "Pakistan": "PKR", "Palau": "USD", "Panama": "PAB",
    "Papua New Guinea": "PGK", "Paraguay": "PYG", "Peru": "PEN", "Philippines": "PHP",
    "Poland": "PLN", "Portugal": "EUR", "Qatar": "QAR", "Romania": "RON", "Russia": "RUB",
    "Rwanda": "RWF", "Saint Kitts and Nevis": "XCD", "Saint Lucia": "XCD",
    "Saint Vincent and the Grenadines": "XCD", "Samoa": "WST", "San Marino": "EUR",
    "Sao Tome and Principe": "STN", "Saudi Arabia": "SAR", "Senegal": "XOF", "Serbia": "RSD",
    "Seychelles": "SCR", "Sierra Leone": "SLE", "Singapore": "SGD", "Slovakia": "EUR",
    "Slovenia": "EUR", "Solomon Islands": "SBD", "Somalia": "SOS", "South Africa": "ZAR",
    "South Korea": "KRW", "South Sudan": "SSP", "Spain": "EUR", "Sri Lanka": "LKR",
    "Sudan": "SDG", "Suriname": "SRD", "Sweden": "SEK", "Switzerland": "CHF", "Syria": "SYP",
    "Taiwan": "TWD", "Tajikistan": "TJS", "Tanzania": "TZS", "Thailand": "THB",
    "Timor-Leste": "USD", "Togo": "XOF", "Tonga": "TOP", "Trinidad and Tobago": "TTD",
    "Tunisia": "TND", "Turkey": "TRY", "Turkmenistan": "TMT", "Tuvalu": "AUD", "Uganda": "UGX",
    "Ukraine": "UAH", "United Arab Emirates": "AED", "United Kingdom": "GBP",
    "United States": "USD", "Uruguay": "UYU", "Uzbekistan": "UZS", "Vanuatu": "VUV",
    "Venezuela": "VES", "Vietnam": "VND", "Yemen": "YER", "Zambia": "ZMW", "Zimbabwe": "ZWL",
}

#: The other names the same countries are written under in the workbooks.
_COUNTRY_ALIASES = {
    "usa": "United States", "us": "United States", "united states of america": "United States",
    "u s a": "United States", "uk": "United Kingdom", "great britain": "United Kingdom",
    "britain": "United Kingdom", "england": "United Kingdom", "uae": "United Arab Emirates",
    "korea": "South Korea", "republic of korea": "South Korea", "korea republic of": "South Korea",
    "korea south": "South Korea", "czech republic": "Czechia", "turkiye": "Turkey",
    "viet nam": "Vietnam", "russian federation": "Russia", "holland": "Netherlands",
    "the netherlands": "Netherlands", "ivory coast": "Cote d'Ivoire", "cote divoire": "Cote d'Ivoire",
    "swaziland": "Eswatini", "macedonia": "North Macedonia", "burma": "Myanmar",
    "cape verde": "Cabo Verde", "dr congo": "Democratic Republic of the Congo",
    "drc": "Democratic Republic of the Congo", "east timor": "Timor-Leste", "ksa": "Saudi Arabia",
    "hong kong sar": "Hong Kong", "macau": "Macao", "lao pdr": "Laos",
}


def _country_key(name):
    import re
    import unicodedata

    plain = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", plain.casefold().replace("&", " and ")).strip()


_CURRENCY_BY_KEY = {_country_key(country): code for country, code in ISO_COUNTRY_CURRENCY.items()}
_CURRENCY_BY_KEY.update(
    {alias: ISO_COUNTRY_CURRENCY[country] for alias, country in _COUNTRY_ALIASES.items()}
)


def currency_for_country(country):
    """ISO 4217 code for ``country``, or ``""`` when the country is not recognised.

    Matching ignores case, accents, punctuation and "&"/"and", so "south korea",
    "Korea, Republic of" and "SOUTH  KOREA" all land on KRW.
    """
    return _CURRENCY_BY_KEY.get(_country_key(country), "")


#: How many times a throttled or timed-out request is tried in all.
_ATTEMPTS = 3


def _get(url, timeout=TIMEOUT_SECONDS):
    """GET with a short backoff on the answers that mean "not now" rather than "no".

    grandtrunk answers bursts with HTTP 503 — 55 of 80 parallel requests in a
    test — so a 503, a 429 or a dropped connection is retried; a 4xx that is a
    real refusal (an unknown currency, a date out of range) is not.
    """
    import time

    import requests

    for attempt in range(_ATTEMPTS):
        try:
            response = requests.get(url, timeout=timeout)
        except (requests.ConnectionError, requests.Timeout):
            if attempt == _ATTEMPTS - 1:
                raise
        else:
            if response.status_code not in (429, 502, 503, 504) or attempt == _ATTEMPTS - 1:
                response.raise_for_status()
                return response
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError("unreachable")


def fetch_ecb_series(base, start, end):
    """``{date: rate}`` — every ECB reference rate for base->INR from ``start`` to ``end``.

    One request covers the whole range, which is what makes converting a few
    hundred bills at their own invoice dates practical: a quarter's bills need
    a handful of requests, one per currency, instead of one per bill date.
    Weekends and ECB holidays are simply absent; the caller takes the last
    published rate on or before the day it needs.

    An empty dict means ECB does not publish that currency (AED, SAR, KES… are
    not in its basket) or the service could not be reached.
    """
    base = (base or "").strip().upper()
    if base == TARGET or start > end:
        return {}
    url = f"https://api.frankfurter.dev/v1/{start.isoformat()}..{end.isoformat()}?base={base}&symbols={TARGET}"
    try:
        payload = _get(url, timeout=TIMEOUT_SECONDS * 3).json()
    except Exception as exc:  # 404 for a currency ECB does not publish; network errors
        logger.info("ECB series %s->%s %s..%s unavailable: %s", base, TARGET, start, end, exc)
        return {}
    series = {}
    for day, quote in (payload.get("rates") or {}).items():
        try:
            rate = Decimal(str(quote[TARGET]))
            on = dt.date.fromisoformat(day)
        except (KeyError, TypeError, ValueError, InvalidOperation):
            continue
        if rate.is_finite() and rate > 0:
            series[on] = rate
    return series


def _grandtrunk_rate(base, on_date):
    """grandtrunk answers with a bare number — or the literal ``False`` for a
    currency it does not know, with HTTP 200, so the status alone proves nothing."""
    url = f"http://currencies.apps.grandtrunk.net/getrate/{on_date.isoformat()}/{base}/{TARGET}"
    return Decimal(_get(url).text.strip()), on_date


def _frankfurter_rate(base, on_date):
    """ECB reference rate on or before ``on_date`` — the date it answers with may
    be the previous working day, and that is the date recorded."""
    url = f"https://api.frankfurter.dev/v1/{on_date.isoformat()}?base={base}&symbols={TARGET}"
    payload = _get(url).json()
    return Decimal(str(payload["rates"][TARGET])), dt.date.fromisoformat(payload["date"])


#: Per-date sources, tried in order, for what the ECB series could not answer.
#: grandtrunk first because it is the one that covers the currencies ECB does
#: not publish — and the one the finance team's own tool already uses.
HISTORICAL_SOURCES = ("grandtrunk", "frankfurter")
_HISTORICAL_FETCHERS = {"grandtrunk": _grandtrunk_rate, "frankfurter": _frankfurter_rate}


def fetch_historical_rate(base, on_date):
    """``(rate, effective_date, source)`` for 1 ``base`` in INR on ``on_date``.

    ``(None, None, "")`` when no source has a usable answer — never a guessed
    or default rate, because a wrong rate turns into a wrong INR amount that
    looks perfectly plausible on the dashboard.
    """
    base = (base or "").strip().upper()
    if not isinstance(on_date, dt.date) or isinstance(on_date, dt.datetime):
        return None, None, ""
    if base == TARGET:
        return Decimal("1"), on_date, "par"
    if len(base) != 3 or not base.isalpha():
        return None, None, ""

    for source in HISTORICAL_SOURCES:
        try:
            rate, effective = _HISTORICAL_FETCHERS[source](base, on_date)
        except Exception as exc:  # network, HTTP, "False", malformed — try the next source
            logger.info("Historical FX %s->%s on %s from %s failed: %s", base, TARGET, on_date, source, exc)
            continue
        if rate.is_finite() and rate > 0 and effective <= on_date:
            return rate, effective, source
        logger.info("Historical FX %s->%s on %s from %s was unusable: %s", base, TARGET, on_date, source, rate)
    logger.warning("No historical FX rate for %s->%s on %s from any source", base, TARGET, on_date)
    return None, None, ""


def rate_to_inr(base, allow_fetch=True):
    """base->INR, from storage when it is fresh, otherwise fetched and stored.

    A stale stored rate is preferred over no rate at all when a fetch fails:
    "converted at last week's rate, and here is the date" is useful, while
    nothing at all leaves the reader comparing currencies by eye.
    """
    from .models import FxRate

    base = (base or "").upper()
    if not base or base == TARGET:
        return Decimal("1")

    stored = FxRate.objects.filter(base=base).first()
    if stored and not stored.is_stale(MAX_AGE_HOURS):
        return stored.rate
    if not allow_fetch:
        return stored.rate if stored else None

    fresh = fetch_rate(base)
    if fresh is None:
        return stored.rate if stored else None

    FxRate.objects.update_or_create(
        base=base, defaults={"rate": fresh, "fetched_at": timezone.now()},
    )
    return fresh


def to_inr(amount, currency, allow_fetch=True):
    """``amount`` in ``currency`` as INR, or None when no rate is known."""
    if amount is None:
        return None
    rate = rate_to_inr(currency, allow_fetch=allow_fetch)
    if rate is None:
        return None
    try:
        return (Decimal(str(amount)) * rate).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError):
        return None


def rates_for(currencies, allow_fetch=True):
    """{currency: rate} for several currencies in one pass.

    Used by the screens that convert a whole table: without this each cell
    would hit storage on its own.
    """
    wanted = {(c or "").upper() for c in currencies if c}
    return {code: rate_to_inr(code, allow_fetch=allow_fetch) for code in wanted}


def describe(currency):
    """How a converted figure should be labelled: the rate and its age.

    A converted number shown bare is indistinguishable from a quoted one, so
    every screen that converts has to be able to say what it used.
    """
    from .models import FxRate

    code = (currency or "").upper()
    if not code or code == TARGET:
        return None
    stored = FxRate.objects.filter(base=code).first()
    if not stored:
        return None
    return {
        "base": code,
        "rate": stored.rate,
        "fetched_at": stored.fetched_at,
        "is_stale": stored.is_stale(MAX_AGE_HOURS),
        "provider": _provider(),
    }
