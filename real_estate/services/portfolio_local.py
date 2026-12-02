"""The uploaded Real Estate Master table, in the shape of the register.

The portfolio dashboard shows the properties uploaded here next to the
RealEstateHandler.ashx register. Each RealEstateMaster row becomes the dict
portfolio_source.normalise() makes, so every card, panel and filter works on
both; ``source`` ("Live" / "Uploaded") tells them apart, and is the
dashboard's Data Source filter.

What an upload does not carry (state, division, region, start date, lease
type) is blank. Two things are matched to the register so the two merge:

- Country: the upload stores a name, the register an id. The name is looked
  up in the country master, so India from either side is one group.
- Rent: the register's Rent is INR; the upload's Monthly Rent is in its own
  currency. It is converted at the rate the register itself uses for that
  currency (Rent / Rent in local currency). A currency the register never
  uses has no rate, so that rent stays out of the INR totals rather than
  being guessed.

Status: an uploaded lease is "Live" until its end date, then "Expired".

Uploaded alone does not need the register to be up: the last rates and
country names read from it are kept.
"""
from collections import defaultdict

from django.core.cache import cache
from django.utils import timezone

from ..models import RealEstateMaster
from .portfolio_source import expiry_bucket

SOURCE_UPLOADED = 'Uploaded'

# The last rates read from the register, kept with no expiry, so Uploaded
# still converts rent while the register cannot be reached.
RATES_CACHE_KEY = 're.portfolio.inr_rates'


def inr_rates(live_rows):
    """``{currency: INR per unit}`` from the register's own conversions."""
    inr, local = defaultdict(float), defaultdict(float)
    for r in live_rows:
        currency = (r['currency'] or '').upper()
        if currency and r['rent'] > 0 and r.get('rent_local', 0) > 0:
            inr[currency] += r['rent']
            local[currency] += r['rent_local']
    rates = {currency: inr[currency] / local[currency] for currency in inr}
    rates['INR'] = 1.0
    if len(rates) > 1:
        cache.set(RATES_CACHE_KEY, rates, None)
    else:
        # An empty or rate-less reply must not replace the last good rates:
        # every uploaded non-INR rent would then convert to 0.
        rates = last_rates()
    return rates


def last_rates():
    """The rates from the last register read; INR alone if there was none."""
    return cache.get(RATES_CACHE_KEY) or {'INR': 1.0}


def _row(p, country_ids, rates, today):
    end = p.lease_end_date
    currency = (p.currency or '').upper()
    local = float(p.monthly_rent or 0)
    rate = rates.get(currency)
    return {
        'id': 'U{}'.format(p.pk),
        'unique_code': 'UPL-{}'.format(p.pk),
        'landlord': p.landlord_vendor or '',
        'vendor_code': '',
        'region': '',
        'continent': '',
        'country': country_ids.get((p.country or '').casefold(), p.country or ''),
        'state': '',
        'city': p.city or '',
        'division': '',
        'property_type': p.property_type or '',
        'agreement_status': 'Live' if end and end >= today else 'Expired',
        'agreement_type': '',
        'lease_type': '',
        'currency': currency,
        'contact_person': '',
        'address': '',
        'notice_period': '',
        'rent': local * rate if rate else 0.0,
        'rent_local': local,
        'area': float(p.space_area or 0),
        'start_date': None,
        'end_date': end,
        'start_year': '',
        'end_year': str(end.year) if end else '',
        'expiry_bucket': expiry_bucket(end, today),
        'source': SOURCE_UPLOADED,
    }


def rows(lookups=None, rates=None, today=None):
    """Every uploaded property, normalised. Read fresh: it is a local table."""
    today = today or timezone.localdate()
    country_ids = {name.casefold(): cid
                   for cid, name in (lookups or {}).get('country', {}).items()}
    rates = rates or {'INR': 1.0}
    return [_row(p, country_ids, rates, today)
            for p in RealEstateMaster.objects.all()]
