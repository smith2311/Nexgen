"""What requests typed in that isn't on a list yet — hospitals, Meril people, and the form's list answers.

Vishesh's review (28 Oct): a hospital typed with "Other" is used on its request straight away (the emails go out),
but joins the list only once an admin approves it. choices.remember() keeps each new one as an inactive entry marked
needs_approval. A Meril person (point of contact, clinical specialist) joins their list at once since 13 Nov — active,
still marked needs_approval. Masters → Waiting for approval shows them all, each with the entry it most likely
duplicates ("CHU Liege" and "CHU Liège"), to approve, merge into that one, or remove.
"""

import difflib
import unicodedata

from django.db import transaction
from django.db.models import Q

from .models import Hospital, ListItem, MerilContact, ProctorshipRequest

KINDS = {"hospital": Hospital, "contact": MerilContact, "item": ListItem}
SIMILAR = 0.85  # how alike two names must be to flag a likely duplicate


def key(text):
    """ "CHU Liège" → "chuliege": no accents, no case, letters and digits only."""
    plain = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in plain.casefold() if ch.isalnum() and not unicodedata.combining(ch))


def similar(a, b):
    a, b = key(a), key(b)
    return bool(a and b) and (a == b or difflib.SequenceMatcher(None, a, b).ratio() >= SIMILAR)


def _best(name, candidates, label=lambda c: c.name):
    """The candidate whose name is most like `name`, if alike enough."""
    scored = [(difflib.SequenceMatcher(None, key(name), key(label(c))).ratio(), c) for c in candidates
              if similar(name, label(c))]
    return max(scored, key=lambda pair: pair[0])[1] if scored else None


def count():
    return sum(model.objects.filter(needs_approval=True).count() for model in KINDS.values())


def rows():
    """Every entry waiting, oldest first: [{kind, pk, what, name, detail, used, duplicate}]."""
    out = []
    approved_hospitals = list(Hospital.objects.filter(needs_approval=False))
    for h in Hospital.objects.filter(needs_approval=True).order_by("created_at"):
        same_city = [c for c in approved_hospitals if not h.city or not c.city or similar(h.city, c.city)]
        dup = _best(h.name, same_city)
        out.append({"kind": "hospital", "pk": h.pk, "what": "Hospital", "name": h.name,
                    "detail": ", ".join(filter(None, [h.city, h.country])), "created": h.created_at,
                    "used": _used(Q(hospital__iexact=h.name)),
                    "duplicate": dup and {"pk": dup.pk, "name": dup.name, "detail": ", ".join(filter(None, [dup.city, dup.country]))}})
    approved_contacts = list(MerilContact.objects.filter(needs_approval=False))
    for c in MerilContact.objects.filter(needs_approval=True).order_by("created_at"):
        dup = (next((o for o in approved_contacts if c.email and o.email.lower() == c.email.lower()), None)
               or _best(c.name, approved_contacts))
        role = "Clinical specialist" if c.is_cs else "Meril point of contact" if c.is_poc else "Meril team"
        out.append({"kind": "contact", "pk": c.pk, "what": role, "name": c.name, "detail": c.email,
                    "created": c.created_at, "used": _used(Q(cs_name__iexact=c.name) | Q(poc__icontains=c.name)),
                    "duplicate": dup and {"pk": dup.pk, "name": dup.name, "detail": dup.email}})
    for item in ListItem.objects.filter(needs_approval=True).order_by("created_at"):
        siblings = ListItem.objects.filter(kind=item.kind, needs_approval=False,
                                           **({"parent": item.parent} if item.kind == ListItem.PATHOLOGY else {}))
        dup = _best(item.name, siblings)
        out.append({"kind": "item", "pk": item.pk, "what": item.get_kind_display(), "name": item.name,
                    "detail": f"for {item.parent}" if item.parent else "", "created": item.created_at, "used": [],
                    "duplicate": dup and {"pk": dup.pk, "name": dup.name, "detail": ""}})
    return sorted(out, key=lambda row: row["created"])


def _used(query):
    return list(ProctorshipRequest.objects.filter(query).order_by("pk").values_list("pk", flat=True)[:20])


def _entry(kind, pk):
    model = KINDS.get(kind)
    found = model.objects.filter(pk=pk, needs_approval=True).first() if model else None
    if found is None:
        raise ValueError("That entry isn't waiting for approval any more.")
    return found


def approve(kind, pk):
    """It joins its list: offered on the form from now on."""
    entry = _entry(kind, pk)
    entry.needs_approval, entry.active = False, True
    entry.save(update_fields=["needs_approval", "active"])
    return entry


@transaction.atomic
def merge(kind, pk, into_pk):
    """It's the same as an entry already on the list: the requests that typed it name that one instead, and the
    typed one goes."""
    entry = _entry(kind, pk)
    target = KINDS[kind].objects.filter(pk=into_pk, needs_approval=False).first()
    if target is None:
        raise ValueError("Choose an entry on the list to merge it into.")
    if kind == "hospital":
        for req in ProctorshipRequest.objects.filter(hospital__iexact=entry.name):
            req.hospital, req.city = target.name, target.city or req.city
            req.country = target.country or req.country
            req.save(update_fields=["hospital", "city", "country", "updated_at"])
    elif kind == "contact":
        ProctorshipRequest.objects.filter(cs_name__iexact=entry.name).update(
            cs_name=target.name, cs_email=target.email or entry.email)
        for req in ProctorshipRequest.objects.filter(poc__icontains=entry.name):
            changed = [{"name": target.name, "email": target.email or p.get("email", "")}
                       if p.get("name", "").casefold() == entry.name.casefold() else p for p in req.poc_list]
            if changed != req.poc_list:
                req.pocs = changed
                req.poc = ", ".join(p["name"] for p in changed)[:500]
                req.poc_email = changed[0].get("email", "") if changed else ""
                req.save(update_fields=["pocs", "poc", "poc_email", "updated_at"])
    entry.delete()  # a list answer typed on a case stays as typed on that case
    return target


def remove(kind, pk):
    """Not wanted on the list; the requests that typed it keep it as typed."""
    entry = _entry(kind, pk)
    entry.delete()
    return entry
