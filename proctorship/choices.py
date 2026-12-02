"""The request form's lists and suggestions, from the masters — and how a sent request adds to them.

Every list on the form but the country also takes an answer that isn't on it, and a
new hospital or contact can be typed in with "Other – Add new". The request uses it
straight away; when it is sent, remember() keeps each new one as an inactive entry
waiting for an admin's approval (Masters → Waiting for approval, pending.py) — a
requester can't add to a list (Vishesh's review). Once approved, the form offers it
like any other.

The country is chosen from its list only (masters.country): it decides the hospital's
time zone, public holidays and country managers.
"""

from django.db.models import F, Max

from . import masters
from .models import Hospital, ListItem, MerilContact, Proctor, ProctorshipRequest

# The form's list fields and the master each one belongs to.
FIELDS = {"series": ListItem.SERIES, "valveType": ListItem.VALVE,
          "pathology": ListItem.PATHOLOGY, "procedureType": ListItem.PROCEDURE,
          "priorValve": ListItem.PRIOR_VALVE, "access": ListItem.ACCESS, "complexity": ListItem.COMPLEXITY}


def lists():
    return masters.form_lists()


def _new_item(kind, value, user, parent=""):
    if masters.find(kind, value, parent if kind == ListItem.PATHOLOGY else None):
        return None
    siblings = ListItem.objects.filter(kind=kind, parent=parent)
    order = (siblings.aggregate(n=Max("order"))["n"] or 0) + 10
    trailing = siblings.filter(behaviour="details").order_by("order").first()
    if trailing and not siblings.filter(order__gt=trailing.order).exclude(behaviour="details").exists():
        order = trailing.order  # "Not specified" and the like stay last
        siblings.filter(order__gte=trailing.order).update(order=F("order") + 10)
    skill = None
    if kind == ListItem.ACCESS:  # a route besides the listed ones is an alternative access
        skill = ListItem.objects.filter(kind=ListItem.SKILL, code="alternative_access").first()
    return ListItem.objects.create(kind=kind, name=value[:100], parent=parent, skill=skill, order=order,
                                   source="request", active=False, needs_approval=True,
                                   created_by=user if getattr(user, "pk", None) else None)


def remember(form, user=None):
    """Keep what a sent request typed in, waiting for approval to join the masters. Returns the names kept, for the
    confirmation."""
    data = form.cleaned_data
    added = []
    series = (data.get("series") or "").strip()
    if series and _new_item(ListItem.SERIES, series, user):
        added.append(series)
    for case in form.cases:
        for field in ("valveType", "procedureType", "priorValve", "access", "complexity"):
            value = (case.get(field) or "").strip()
            if value and not (field == "priorValve" and value == "N/A") and _new_item(FIELDS[field], value, user):
                added.append(value)
        value = (case.get("pathology") or "").strip()
        if value and _new_item(ListItem.PATHOLOGY, value, user, parent=case.get("valveType", "")):
            added.append(value)

    who = user if getattr(user, "pk", None) else None
    hospital = (data.get("hospital") or "").strip()
    if hospital and not Hospital.objects.filter(name__iexact=hospital, city__iexact=data.get("city", "")).exists():
        Hospital.objects.create(name=hospital, city=data.get("city", ""), country=data.get("country", ""),
                                source="request", created_by=who, active=False, needs_approval=True)
        added.append(hospital)
    people = [(p["name"], p["email"], "is_poc") for p in form.pocs]
    for name, email, role in people + [(data.get("cs_name"), data.get("cs_email"), "is_cs")]:
        if remember_contact(name, email, role, user):
            added.append(name.strip())
    return list(dict.fromkeys(added))


def contact_on_file(name):
    """Whether the Meril team has this person with an email — else a request typing them gives it (13 Nov)."""
    name = (name or "").strip()
    return bool(name) and MerilContact.objects.filter(name__iexact=name).exclude(email="").exists()


def remember_contact(name, email, role, user=None):
    """A Meril person typed in ("Other – Add new"). Vishesh, 13 Nov: free text, and offered in the form's list from
    the next request on — so they join it at once, active, with their email. They still show under Masters →
    Waiting for approval, where a duplicate can be merged or a mistake removed. Someone already on the list gains
    the role (`role` is "is_poc" or "is_cs") and their email if it was missing. Returns whether they were new."""
    name, email = (name or "").strip(), (email or "").strip()
    if not name:
        return False
    found = MerilContact.objects.filter(name__iexact=name).first()
    if found:
        changed = []
        if not getattr(found, role):
            setattr(found, role, True)
            changed.append(role)
        if email and not found.email:
            found.email = email
            changed.append("email")
        if changed:
            found.save(update_fields=changed + ["updated_at"])
        return False
    MerilContact.objects.create(name=name, email=email, source="request", active=True, needs_approval=True,
                                created_by=user if getattr(user, "pk", None) else None, **{role: True})
    return True


def memory(limit=500):
    """Suggestions for the form's text fields: the hospital and team masters, and what earlier requests said."""
    hospitals = [{"name": h.name, "city": h.city, "country": h.country}
                 for h in Hospital.objects.filter(active=True)]
    contacts = list(MerilContact.objects.filter(active=True))
    cities, physicians, languages = {}, {}, {}
    for h in hospitals:
        if h["city"]:
            cities.setdefault(h["city"].casefold(), h["city"])
    for row in (ProctorshipRequest.objects.order_by("-created_at")
                .values("city", "physician", "physicians", "language")[:limit]):
        if row["city"]:
            cities.setdefault(row["city"].casefold(), row["city"])
        for name in row["physicians"] or ([row["physician"]] if row["physician"] else []):
            physicians.setdefault(name.casefold(), name)
        for language in (row["language"] or "").replace(";", ",").split(","):
            if language.strip():
                languages.setdefault(language.strip().casefold(), language.strip())
    # The languages proctors speak are what a request will most often ask for.
    for native, other in Proctor.objects.filter(is_active=True).values_list("native_language", "other_languages"):
        for language in f"{native},{other}".replace(";", ",").replace("/", ",").split(","):
            if language.strip():
                languages.setdefault(language.strip().casefold(), language.strip().capitalize())
    return {
        "hospitals": hospitals,
        "cities": sorted(cities.values(), key=str.casefold),
        "physicians": sorted(physicians.values(), key=str.casefold),
        "pocs": [{"name": c.name, "email": c.email} for c in contacts if c.is_poc],
        "specialists": [{"name": c.name, "email": c.email} for c in contacts if c.is_cs],
        "languages": sorted(languages.values(), key=str.casefold),
    }
