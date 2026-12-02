"""Public holidays, filled into the holiday master automatically.

Every calendar that opens first makes sure the holidays of the years it shows
are in the master (``ensure``). Each country/year is filled in once, from the
`holidays` library, and recorded in HolidayLoad — after that the master is the
admin's: hiding, renaming or deleting a holiday sticks. "Reload" on the
Holidays tab (``load(..., refresh=True)``) fetches a year again on request,
adding what is missing and updating auto-filled names, without un-hiding
anything or touching holidays added by hand.
"""

import logging

from django.db import IntegrityError, transaction

from . import countries
from .models import Holiday, HolidayLoad

logger = logging.getLogger(__name__)

# National holidays only, except where a country has none without a region:
# the United Kingdom's bank holidays are set per nation, so England's are used.
SUBDIVISIONS = {"GB": "ENG"}
# Sweden counts every Sunday as a public holiday; the calendar already shows weekends.
# A holiday on a Sunday comes as "Easter Sunday; Sunday", so names are filtered per part.
SKIP_NAMES = {"Sunday"}


def public_holidays(country, year):
    """{date: name} of a country's public holidays in a year, in English where the library has it.

    Empty when the `holidays` library is not installed, so a missing package
    shows calendars without holidays rather than breaking them.
    """
    try:
        import holidays
    except ImportError:
        logger.warning("proctorship: the holidays package is not installed; no public holidays loaded")
        return {}
    try:
        cls = holidays.country_holidays(country, subdiv=SUBDIVISIONS.get(country))
        languages = getattr(cls, "supported_languages", ()) or ()
        language = next((lang for lang in ("en_US", "en_GB") if lang in languages), None)
        found = holidays.country_holidays(country, subdiv=SUBDIVISIONS.get(country), years=year, language=language)
    except (NotImplementedError, KeyError) as exc:
        logger.warning("proctorship: no public holidays for %s: %s", country, exc)
        return {}
    result = {}
    for day, names in sorted(found.items()):
        name = "; ".join(part for part in names.split("; ") if part not in SKIP_NAMES)
        if name:
            result[day] = name[:200]
    return result


def load(country, year, *, refresh=False):
    """Fill in a country's public holidays for a year. Returns how many were added."""
    found = public_holidays(country, year)
    existing = {h.date: h for h in Holiday.objects.filter(country=country, date__year=year)}
    new = [Holiday(country=country, date=day, name=name, source="auto")
           for day, name in found.items() if day not in existing]
    with transaction.atomic():
        Holiday.objects.bulk_create(new)
        if refresh:
            for day, name in found.items():
                holiday = existing.get(day)
                if holiday is not None and holiday.source == "auto" and holiday.name != name:
                    holiday.name = name
                    holiday.save(update_fields=["name"])
        HolidayLoad.objects.update_or_create(country=country, year=year)
    return len(new)


def ensure(years, codes=None):
    """Make sure the public holidays of these years are in the master, for every proctor country.

    Cheap once done: one query finds nothing left to load.
    """
    codes = list(codes or countries.codes())
    years = sorted(set(years))
    done = set(HolidayLoad.objects.filter(year__in=years, country__in=codes).values_list("country", "year"))
    for year in years:
        for code in codes:
            if (code, year) in done:
                continue
            try:
                load(code, year)
            except IntegrityError:
                # Another request filled the same country/year in at the same moment.
                logger.info("proctorship: holidays for %s %s were loaded concurrently", code, year)
