"""The masters, as the rest of the app reads them.

Everything the admin keeps on the dashboard's Masters tab — the request form's
lists, a proctor's expertise, roles and series, the proctor countries — is read
through here. It is cached for a few seconds and cleared the moment a master is
saved or deleted, so a change shows on the next page.

needs() is what ranks proctors: the skills a request's answers ask for, as each
list entry's "proctor needs" says.
"""

import re
import time

from django.db.models.signals import post_delete, post_save

from . import vocab

TTL = 30  # seconds; a save in this process clears it at once
_cache = {}
_SERIES, _SKILL = "series", "skill"


def clear(**kwargs):
    _cache.clear()


def _data():
    if not _cache or time.monotonic() - _cache["at"] > TTL:
        from .models import ListItem, ProctorCountry

        _cache.update(
            items=list(ListItem.objects.select_related("skill").order_by("kind", "parent", "order", "name")),
            countries=list(ProctorCountry.objects.order_by("name")),
            at=time.monotonic(),
        )
    return _cache


def connect():
    """Clear the cache whenever a master changes (ProctorshipConfig.ready)."""
    from .models import ListItem, ProctorCountry

    for model in (ListItem, ProctorCountry):
        post_save.connect(clear, sender=model, dispatch_uid=f"proctorship-masters-{model.__name__}-save")
        post_delete.connect(clear, sender=model, dispatch_uid=f"proctorship-masters-{model.__name__}-delete")


# ── Lists ────────────────────────────────────────────────────────────────────
def items(kind, *, parent=None, active_only=True):
    found = [i for i in _data()["items"] if i.kind == kind and (i.active or not active_only)]
    return [i for i in found if i.parent == parent] if parent is not None else found


def names(kind, parent=None):
    return [i.name for i in items(kind, parent=parent)]


def coded(kind):
    """(code, name) of the active series, skills or roles — what a proctor can be ticked for."""
    return [(i.code, i.name) for i in items(kind)]


def label(kind, code):
    return next((i.name for i in items(kind, active_only=False) if i.code == code), code)


def _key(text):
    return "".join(ch for ch in (text or "").casefold() if ch.isalnum())


def find(kind, value, parent=None):
    """The entry a value names — by name, code or another name — hidden ones included (older requests use them)."""
    key = _key(value)
    if not key:
        return None
    candidates = items(kind, parent=parent, active_only=False)
    for item in candidates:
        if key in (_key(item.name), _key(item.code)) or key in (_key(a) for a in item.alias_list):
            return item
    return None


def country(value, keep=""):
    """The Countries list's own name for a country chosen on a form ("belgium" → "Belgium"); "" when it isn't on
    the list. Only a shown entry counts — or `keep`, a hidden one the record being edited already has.

    The country decides the hospital's time zone, public holidays and country managers, so a request or a
    hospital takes one from this list only: a name typed in ("Belg") would time the emails at India's hours."""
    item = find("country", value)
    if item is None:  # a proctor country's code or other spelling ("BE", "Great Britain") names the same country
        from . import countries

        code = countries.resolve(value)
        same = [i for i in items("country", active_only=False) if code and countries.resolve(i.name) == code]
        item = min(same, key=lambda i: (i.needs_approval, not i.active), default=None)
    if item is None:
        return ""
    # A hidden entry only for the record that has it; one typed in earlier and waiting for approval, never.
    if not item.active and (item.needs_approval or not keep or find("country", keep) is not item):
        return ""
    return item.name


def country_options(keep=""):
    """The countries a form's dropdown offers, in the list's order: the shown ones, and `keep` if it is a hidden
    one still in use."""
    kept = country(keep, keep=keep)
    return [i.name for i in items("country", active_only=False) if i.active or i.name == kept]


def parse_series(text):
    """The series named in a sheet's cell such as "Octacor and Octapro" → ["octacor", "octapro"]."""
    words = " " + re.sub(r"[^0-9a-z+]+", " ", (text or "").casefold()) + " "
    found = []
    names_ = sorted(((n, i) for i in items(_SERIES, active_only=False) for n in [i.name, *i.alias_list]),
                    key=lambda pair: -len(pair[0]))  # "Octapro Plus" before "Octapro"
    for name, item in names_:
        needle = " " + re.sub(r"[^0-9a-z+]+", " ", name.casefold()).strip() + " "
        if needle.strip() and needle in words:
            words = words.replace(needle, " ")
            if item.code not in found:
                found.append(item.code)
    order = [i.code for i in items(_SERIES, active_only=False)]
    return sorted(found, key=order.index)


def form_lists():
    """What the request form offers, and what each case answer makes the form ask next."""
    pathology = {}
    for item in items("pathology"):
        pathology.setdefault(item.parent, []).append(item.name)
    behaviour = {}
    for field, kind in (("pathology", "pathology"), ("procedureType", "procedure"), ("complexity", "complexity")):
        behaviour[field] = {i.name: i.behaviour for i in items(kind, active_only=False) if i.behaviour}
    return {
        "country": names("country"), "series": names("series"), "valveType": names("valve"),
        "pathology": pathology, "procedureType": names("procedure"), "priorValve": names("prior_valve"),
        "access": names("access"), "complexity": names("complexity"), "behaviour": behaviour,
        "maxCases": vocab.MAX_CASES, "yesNo": vocab.YES_NO, "yesNoPending": vocab.YES_NO_PENDING,
        "orientation": vocab.ORIENTATION, "languages": vocab.LANGUAGES, "maxPeople": vocab.MAX_PEOPLE,
        "maxProctors": vocab.MAX_PROCTORS, "proctorSource": vocab.PROCTOR_SOURCES,
        "newSiteMax": vocab.NEW_SITE_MAX_CASES,
    }


def behaviour(kind, value, parent=None):
    item = find(kind, value, parent)
    return item.behaviour if item else ""


# ── What a request needs from a proctor ──────────────────────────────────────
CASE_FIELDS = (("valveType", "valve"), ("pathology", "pathology"), ("procedureType", "procedure"),
               ("access", "access"), ("complexity", "complexity"))


def needs(series, cases):
    """The series and skills a visit asks for: [(kind, code, label)], kind "series" or "skill".

    Each answer adds the skill its list entry needs. An access route that isn't on
    the list at all is an alternative access.
    """
    wanted = []

    def add(kind, code, name):
        if (kind, code, name) not in wanted:
            wanted.append((kind, code, name))

    known = find(_SERIES, series)
    if known:
        add("series", known.code, known.name)
    for case in cases or []:
        for field, kind in CASE_FIELDS:
            value = case.get(field)
            if not value:
                continue
            item = find(kind, value, case.get("valveType", "") if kind == "pathology" else None)
            skill = item.skill if item else None
            if item is None and kind == "access":
                skill = next((s for s in items(_SKILL, active_only=False) if s.code == "alternative_access"), None)
            if skill is not None:
                add("skill", skill.code, skill.name)
    return wanted
