"""Which time zone NexGen shows a person's dates and times in — their device's, unless they chose one.

Every page reports the browser's own zone (Intl.DateTimeFormat) in the ``nx_tz`` cookie — the sign-in page
first, so it is known before anything is shown. UserTimezoneMiddleware then activates, for each request:

  1. the zone chosen in Profile → Settings, when it isn't "Automatic";
  2. otherwise the device's zone from the cookie;
  3. otherwise settings.TIME_ZONE (India).

Django renders every date and time in the active zone (|date, localtime, localdate), so every app follows it
with no change of its own. Work done outside a request — the timers, management commands — keeps India time.

The zones to pick from (choices) are the whole tz database's: every country's, from its zone.tab.
"""

import os
from datetime import date, datetime, time, timezone as dt_timezone
from functools import lru_cache
from urllib.parse import unquote
from zoneinfo import TZPATH, ZoneInfo, available_timezones

from django.conf import settings
from django.utils import timezone

COOKIE = "nx_tz"
AUTO = "auto"
AUTO_LABEL = "Automatic — the time zone of the device you're using"
# Where the tz database's country name isn't the one people look for.
COUNTRY_NAMES = {"GB": "United Kingdom", "KR": "South Korea", "KP": "North Korea", "CD": "Congo (Kinshasa)",
                 "CG": "Congo (Brazzaville)"}


@lru_cache(maxsize=1)
def _known():
    return frozenset(available_timezones())


def valid(name):
    """The zone's current IANA name (Europe/Brussels; Asia/Kolkata for an old Asia/Calcutta), else ""."""
    return _names().get((name or "").strip(), "")


def _table(name):
    """A tz database table: the system's, which ZoneInfo reads first, else the tzdata package's."""
    for root in TZPATH:
        path = os.path.join(root, name)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as table:
                return table.read()
    try:
        from importlib.resources import files

        return files("tzdata.zoneinfo").joinpath(name).read_text(encoding="utf-8")
    except Exception:  # no tz tables at all
        return ""


def _rows(text):
    return [line.split("\t") for line in text.splitlines() if line.strip() and not line.startswith("#")]


@lru_cache(maxsize=1)
def _names():
    """Each zone name Python knows → the one NexGen uses: itself, or for an old name its current one.

    Browsers still report some old names (Chrome says Asia/Calcutta for India) and Python knows them, but they are
    only links in the tz database, and Debian 13 moved those out to tzdata-legacy: the Postgres server, without
    them, refuses any query that reads dates in that zone — 'time zone "Asia/Calcutta" not recognized'. So a name
    stays when it's a country's zone (zone.tab), UTC or a zone of its own; a link is followed to its zone."""
    zones, links = set(), {}
    for parts in (line.split() for line in _table("tzdata.zi").splitlines()):
        if len(parts) > 1 and parts[0] == "Z":
            zones.add(parts[1])
        elif len(parts) == 3 and parts[0] == "L":  # L Asia/Kolkata Asia/Calcutta
            links[parts[2]] = parts[1]
    if not zones:  # no tzdata.zi: the names as they are
        return {name: name for name in _known()}
    kept = zones | {"UTC"} | {row[2] for row in _rows(_table("zone.tab")) if len(row) > 2}
    names = {}
    for name in _known():
        current = name
        for _hop in range(4):  # a link to a link
            if current in kept or current not in links:
                break
            current = links[current]
        if current in kept and current in _known():
            names[name] = current
    return names


@lru_cache(maxsize=1)
def _places():
    """(country, place, zone) for each zone of each country, A–Z: India, Kolkata, Asia/Kolkata."""
    names = {row[0]: row[1] for row in _rows(_table("iso3166.tab")) if len(row) > 1} | COUNTRY_NAMES
    places = set()
    for row in _rows(_table("zone.tab")):
        if len(row) > 2 and valid(row[2]):
            parts = row[2].split("/")[1:]  # America/Indiana/Indianapolis: Indianapolis, Indiana
            place = parts[-1] + (f", {parts[0]}" if len(parts) > 1 else "")
            places.add((names.get(row[0], row[0]), place.replace("_", " "), row[2]))
    if not places:  # no zone.tab: the zones by name
        places = {(zone.split("/")[0], zone.split("/", 1)[1].replace("_", " "), zone) for zone in _known()
                  if "/" in zone and zone.split("/")[0] in ("Africa", "America", "Asia", "Atlantic", "Australia",
                                                            "Europe", "Indian", "Pacific")}
    return sorted(places)


def _offset(zone, moment):
    minutes = round(moment.astimezone(ZoneInfo(zone)).utcoffset().total_seconds() / 60)
    return f"UTC{'+' if minutes >= 0 else '-'}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"


@lru_cache(maxsize=2)
def _choices_on(day):
    noon = datetime.combine(day, time(12), tzinfo=dt_timezone.utc)
    return ((AUTO, AUTO_LABEL), ("UTC", "UTC — Coordinated Universal Time")) + tuple(
        (zone, f"{country} — {place} ({_offset(zone, noon)})") for country, place, zone in _places())


def choices():
    """Profile → Preferences: Automatic, UTC, then every country's zones A–Z with today's offset — so typing a
    country's name in the list finds it."""
    return _choices_on(date.today())


def choice(request):
    """(zone name, where it came from: "profile", "device" or "default") for this request."""
    user = getattr(request, "user", None)
    if getattr(user, "is_authenticated", False):
        try:
            chosen = valid(user.profile.timezone)
        except Exception:  # an account without a profile yet
            chosen = ""
        if chosen:
            return chosen, "profile"
    device = valid(unquote(request.COOKIES.get(COOKIE, "")))
    if device:
        return device, "device"
    return settings.TIME_ZONE, "default"


class UserTimezoneMiddleware:
    """Show this request's dates and times in the person's zone (choice). After AuthenticationMiddleware."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        name, source = choice(request)
        request.tz_name, request.tz_source = name, source
        timezone.activate(ZoneInfo(name))
        try:
            return self.get_response(request)
        finally:
            timezone.deactivate()


def context(request):
    """For every template: the zone in use and where it came from, for the user menu and the profile page."""
    name = getattr(request, "tz_name", "") or settings.TIME_ZONE
    return {"tz_name": name, "tz_source": getattr(request, "tz_source", "default"),
            "tz_city": name.split("/")[-1].replace("_", " ")}
