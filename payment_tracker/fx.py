"""Historical INR rates for bills, resolved once per upload.

Every bill is converted at the rate on its own invoice date, so an upload needs
one rate per (currency, date) pair — about 125 for the April–August workbook.
They are resolved here in one pass, before the import's database transaction
opens, in three steps:

1. **Stored.** A past day's rate never changes, so anything already in
   ``HistoricalFxRate`` is used as-is. Re-uploading needs no network at all.
2. **ECB series.** One request per currency returns every daily reference rate
   across the upload's date range — 8 requests for those 125 dates. A weekend
   or holiday takes the last rate published before it.
3. **Per date.** Whatever is left — a currency ECB does not publish (AED, SAR,
   KES…), or a gap — is asked of grandtrunk, then Frankfurter, one date at a
   time. Sequential on purpose: grandtrunk throttles bursts with HTTP 503.

A pair that still cannot be resolved is simply absent from the result. The
caller reports it and leaves that bill's INR amount blank; nothing here ever
substitutes a default rate.
"""

from __future__ import annotations

import datetime as dt
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from decimal import Decimal

from django.utils import timezone

from vendorlink.fx import fetch_ecb_series, fetch_historical_rate

from .models import HistoricalFxRate

#: Stored precision. Rates are rounded to it as soon as they arrive, so a later
#: upload that reads one back converts to exactly the same INR as this one.
RATE_STORED = Decimal("1e-12")
#: How far back a weekend or holiday may reach for the last published rate.
LOOKBACK_DAYS = 10
#: Currencies whose ECB series are fetched at once. ECB's API copes; it is the
#: per-date fallback that has to stay sequential.
SERIES_WORKERS = 8

SOURCE_ECB = "ecb"


@dataclass(frozen=True)
class FxQuote:
    rate: Decimal
    effective_date: dt.date
    source: str


def rate_day(invoice_date: dt.date) -> dt.date:
    """The day to ask about: the invoice date, or today for a future-dated bill.

    No source publishes a rate for a day that has not happened yet; today's is
    the closest honest answer, and the quote records the date it is really for.
    """
    return min(invoice_date, timezone.localdate())


def resolve_rates(pairs) -> dict[tuple[str, dt.date], FxQuote]:
    """``{(currency, invoice_date): FxQuote}`` for every pair that could be resolved."""
    quotes: dict[tuple[str, dt.date], FxQuote] = {}
    by_query: dict[tuple[str, dt.date], list] = {}
    for currency, day in {(c, d) for c, d in pairs if c and d}:
        if currency == "INR":
            quotes[(currency, day)] = FxQuote(Decimal("1"), day, "par")
        else:
            by_query.setdefault((currency, rate_day(day)), []).append((currency, day))

    stored = _stored(by_query)
    fetched = _from_ecb_series([query for query in by_query if query not in stored])
    fetched.update(_per_date([q for q in by_query if q not in stored and q not in fetched]))
    _store(fetched)

    for query, quote in {**stored, **fetched}.items():
        for pair in by_query.get(query, ()):
            quotes[pair] = quote
    return quotes


def _stored(by_query):
    if not by_query:
        return {}
    rows = HistoricalFxRate.objects.filter(
        currency__in={currency for currency, _ in by_query},
        rate_date__in={day for _, day in by_query},
    )
    return {
        (row.currency, row.rate_date): FxQuote(row.rate, row.effective_date, row.source)
        for row in rows
        if (row.currency, row.rate_date) in by_query
    }


def _from_ecb_series(queries):
    days_by_currency: dict[str, list[dt.date]] = {}
    for currency, day in queries:
        days_by_currency.setdefault(currency, []).append(day)
    if not days_by_currency:
        return {}

    def series_for(currency):
        days = days_by_currency[currency]
        start = min(days) - dt.timedelta(days=LOOKBACK_DAYS)
        return currency, fetch_ecb_series(currency, start, max(days))

    with ThreadPoolExecutor(max_workers=min(SERIES_WORKERS, len(days_by_currency))) as pool:
        all_series = dict(pool.map(series_for, days_by_currency))

    found = {}
    for currency, days in days_by_currency.items():
        series = all_series.get(currency) or {}
        for day in days:
            published = _last_published(series, day)
            if published is not None:
                found[(currency, day)] = FxQuote(series[published].quantize(RATE_STORED), published, SOURCE_ECB)
    return found


def _last_published(series, day):
    """The latest date in ``series`` on or before ``day``, within the lookback."""
    for back in range(LOOKBACK_DAYS + 1):
        candidate = day - dt.timedelta(days=back)
        if candidate in series:
            return candidate
    return None


def _per_date(queries):
    found = {}
    for currency, day in sorted(queries):
        rate, effective, source = fetch_historical_rate(currency, day)
        if rate is not None:
            found[(currency, day)] = FxQuote(rate.quantize(RATE_STORED), effective, source)
    return found


def _store(quotes):
    # ignore_conflicts: another upload may have stored the same day meanwhile;
    # the rows already there are just as valid.
    HistoricalFxRate.objects.bulk_create(
        [
            HistoricalFxRate(
                currency=currency, rate_date=day, rate=quote.rate,
                effective_date=quote.effective_date, source=quote.source,
            )
            for (currency, day), quote in quotes.items()
        ],
        ignore_conflicts=True,
    )
