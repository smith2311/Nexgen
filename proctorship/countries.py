"""The countries proctors can be based in, and how names in a sheet or a request map onto them.

The list is the Proctor countries master (ProctorCountry), kept by the admin on the
dashboard's Masters tab: a code, a name, a time zone and other spellings. The code
is the one the `holidays` library knows, so a proctor there gets their public
holidays automatically (holiday_loader.py).
"""

from zoneinfo import ZoneInfo


def _countries():
    from . import masters

    return masters._data()["countries"]


def listed(active_only=True):
    return [c for c in _countries() if c.active or not active_only]


def choices(include=""):
    """(code, name) of the countries a proctor, holiday or congress can be given — plus `include`, if hidden since."""
    out = [(c.code, c.name) for c in listed()]
    if include and include not in {code for code, _ in out}:
        out += [(c.code, f"{c.name} (hidden)") for c in listed(False) if c.code == include]
    return out


def codes():
    return [c.code for c in listed()]


def name(code):
    """Display name of a country code; "All countries" for the blank code."""
    if not code:
        return "All countries"
    return next((c.name for c in _countries() if c.code == code), code)


def resolve(text):
    """Country code for a code, name or other spelling as typed in a sheet or a request; "" if unknown."""
    key = (text or "").strip().casefold()
    if not key:
        return ""
    for c in _countries():
        if key in (c.code.casefold(), c.name.casefold()) or key in (a.casefold() for a in c.alias_list):
            return c.code
    return ""


def timezone(code):
    return next((c.timezone for c in _countries() if c.code == code), "")


def local_time(moment, code):
    """A moment as a proctor in that country reads it, e.g. "Sat 18 Oct, 09:30 CEST"."""
    from django.utils import timezone as tz

    zone = timezone(code)
    try:
        local = moment.astimezone(ZoneInfo(zone)) if zone else tz.localtime(moment)
    except (KeyError, ValueError):  # a time zone mistyped on the master
        local = tz.localtime(moment)
    return local.strftime("%a %-d %b, %H:%M %Z")
