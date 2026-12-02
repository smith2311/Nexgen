"""EPCG – HSN Master lookup: which BCD / SWS / IGST a machine row starts with.

HSN codes reach us in no fixed format — 8471, 8471.30, 84713010 — so a code
is compared on its digits only, and a row's HSN matches the LONGEST master
code it starts with: 84713010 uses a master row for 84713010 if there is one,
else 847130, else 8471. At each length a row for the goods' country wins over
the blank-country row, which applies to every country.

The rates found are a starting point. Part I keeps them editable; the master
is never consulted again for a row GST has saved.
"""
import re

from .. import countries
from ..models import EPCGHsnRate

RATE_FIELDS = ("bcd_percent", "sws_percent", "igst_percent")


def normalise(code):
    """'8471.30 10' -> '84713010'."""
    return re.sub(r"\D", "", str(code or ""))


def canonical_country(name):
    """The country list's spelling of `name`, '' for blank, None if unknown."""
    name = (name or "").strip()
    if not name:
        return ""
    lookup = {c.casefold(): c for c in countries.COUNTRIES}
    return lookup.get(name.casefold())


def sheet_country(names):
    """The one country a sheet's purchase orders come from, or '' when they
    name none or several — rows are not tied to a PO, so with two countries
    there is no telling which a machine came from and the all-country rate
    is used."""
    distinct = {}
    for name in names:
        name = (name or "").strip()
        if name:
            distinct.setdefault(name.casefold(), name)
    return next(iter(distinct.values())) if len(distinct) == 1 else ""


class Matcher:
    """Every live master row, loaded once and matched in memory."""

    def __init__(self):
        self.by_key = {(r.hsn_code, r.country.casefold()): r
                       for r in EPCGHsnRate.objects.all()}

    def find(self, hsn, country=""):
        code = normalise(hsn)
        country = (country or "").strip().casefold()
        for length in range(len(code), 0, -1):
            prefix = code[:length]
            hit = ((country and self.by_key.get((prefix, country)))
                   or self.by_key.get((prefix, "")))
            if hit:
                return hit
        return None

    def rates(self, hsn, country=""):
        """{'bcd_percent': '7.5', ..., 'matched_hsn': ..., 'matched_country': ...}
        or None when the master has nothing for this HSN."""
        hit = self.find(hsn, country)
        if hit is None:
            return None
        return {
            **{f: num(getattr(hit, f)) for f in RATE_FIELDS},
            "eidc_percent": num(hit.eidc_percent),
            "matched_hsn": hit.hsn_code,
            "matched_country": hit.country,
        }


def num(value):
    """Decimal -> compact string for the browser ('7.500' -> '7.5')."""
    if value is None:
        return ""
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"
