"""3PL consignment — the salesperson master and the account assignments.

Two masters, both optional:

  * Salesperson — who the salespeople are: name, contact, the country
    they cover, sales representative or country head;
  * AccountSalesperson — which salesperson each account (hospital)
    belongs to, from which date, with the handover history.

The module never needs them. A salesperson typed on a delivery note still
counts, and an account without an assignment belongs to whoever its latest
named delivery note names. When the masters are filled they take part in the
order threepl_tracker.Owners follows:

    the salesperson named on the delivery note
      → the account's assigned salesperson (this master)
      → the salesperson on the account's latest note that names anyone

and the master's spelling and contact details are the ones shown.

They keep themselves up to date. Every place a salesperson is named — a
delivery note's dialog, a manual entry, the SALESPERSON columns of a report,
an account's dialog — goes through remember(), which adds the person or
refreshes their contact details; assigning an account writes an assignment.
"""

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

from .models import AccountSalesperson, DeliveryNote, Salesperson

ROLES = dict(Salesperson.ROLE_CHOICES)


def _user(user):
    return user if getattr(user, "is_authenticated", False) else None


def _clean(value, limit):
    return " ".join(str(value or "").split())[:limit]


def _email_ok(email):
    try:
        validate_email(email)
    except ValidationError:
        return False
    return True


def person_row(p):
    return {
        "id": p.id, "name": p.name, "email": p.email, "phone": p.phone, "country": p.country,
        "role": p.role, "role_label": ROLES.get(p.role, p.role), "is_active": p.is_active,
    }


def directory():
    """{name, casefolded: person} for everyone in the master."""
    return {p.name.casefold(): person_row(p) for p in Salesperson.objects.all()}


def heads_by_country(people):
    """{country: [names]} of the active country heads in `people` (a directory())."""
    heads = {}
    for p in people.values():
        if p["role"] == "head" and p["is_active"] and p["country"]:
            heads.setdefault(p["country"], []).append(p["name"])
    return heads


def find(name):
    name = _clean(name, 150)
    return Salesperson.objects.filter(name__iexact=name).first() if name else None


# ── Kept up to date from the dashboard ───────────────────────────────────────
@transaction.atomic
def remember(values, user=None):
    """Add the salesperson `values` names (salesperson_name/_email/_phone) or refresh their details.

    New contact details replace old ones; a blank never erases, and an
    e-mail that is not one is left out. Returns the master row, or None
    when no name is given.
    """
    name = _clean(values.get("salesperson_name"), 150)
    if not name:
        return None
    email = _clean(values.get("salesperson_email"), 254)
    email = email if email and _email_ok(email) else ""
    phone = _clean(values.get("salesperson_phone"), 50)
    person = Salesperson.objects.select_for_update().filter(name__iexact=name).first()
    if person is None:
        return Salesperson.objects.create(name=name, email=email, phone=phone, updated_by=_user(user))
    changed = [f for f, v in (("email", email), ("phone", phone)) if v and getattr(person, f) != v]
    if changed:
        person.email = email or person.email
        person.phone = phone or person.phone
        person.updated_by = _user(user)
        person.save(update_fields=[*changed, "updated_by", "updated_at"])
    return person


def current_assignments(hospitals=None):
    """{hospital: latest assignment row} for every account that has one (row.salesperson may be None)."""
    rows = AccountSalesperson.objects.filter(since__lte=timezone.localdate()).select_related("salesperson")
    if hospitals is not None:
        rows = rows.filter(hospital__in=hospitals)
    current = {}
    for row in rows.order_by("hospital", "-since", "-id"):
        current.setdefault(row.hospital, row)
    return current


@transaction.atomic
def assign(hospital, person, user=None, since=None):
    """Hand an account to `person` (None: unassign it) from `since` (today).

    A row is written only when the owner changes, so the rows are the
    handover history. Returns (row, changed).
    """
    current = current_assignments([hospital]).get(hospital)
    if current is not None and current.salesperson_id == (person.id if person else None):
        return current, False
    if current is None and person is None:
        return None, False
    row = AccountSalesperson.objects.create(
        hospital=hospital, salesperson=person, since=since or timezone.localdate(), assigned_by=_user(user)
    )
    return row, True


def histories():
    """{hospital: [{salesperson, since}], newest first} — every account's handovers."""
    out = {}
    for row in AccountSalesperson.objects.select_related("salesperson"):
        out.setdefault(row.hospital, []).append(
            {"salesperson": row.salesperson.name if row.salesperson else "", "since": row.since.isoformat()}
        )
    return out


def sync_from_notes():
    """Add anyone named on a delivery note before the master existed. Returns how many were added."""
    known = {name.casefold() for name in Salesperson.objects.values_list("name", flat=True)}
    added = 0
    for name, email, phone in (
        DeliveryNote.objects.exclude(salesperson_name="")
        .order_by("-updated_at").values_list("salesperson_name", "salesperson_email", "salesperson_phone")
    ):
        if name.casefold() not in known:
            known.add(name.casefold())
            remember({"salesperson_name": name, "salesperson_email": email, "salesperson_phone": phone})
            added += 1
    return added


def rename_hospital(old, new):
    """An account regrouped under a new name keeps its assignments, unless the new name has its own."""
    if old != new and not AccountSalesperson.objects.filter(hospital=new).exists():
        AccountSalesperson.objects.filter(hospital=old).update(hospital=new)


# ── Edited in the master's own dialog ────────────────────────────────────────
@transaction.atomic
def save_salesperson(data, user):
    """Create or change a salesperson from the master dialog. A rename follows onto the delivery notes."""
    pk = data.get("id") or None
    name = _clean(data.get("name"), 150)
    if not name:
        raise ValueError("Enter the salesperson's name.")
    email = _clean(data.get("email"), 254)
    if email and not _email_ok(email):
        raise ValueError(f"'{email}' is not a valid e-mail address.")
    role = data.get("role") or "rep"
    if role not in ROLES:
        raise ValueError("Choose sales representative or country head.")
    clash = Salesperson.objects.filter(name__iexact=name).exclude(pk=pk or 0).first()
    if clash:
        raise ValueError(f"{clash.name} is already in the master.")
    person = Salesperson.objects.select_for_update().get(pk=pk) if pk else Salesperson()
    old_name = person.name if pk else ""
    person.name = name
    person.email = email
    person.phone = _clean(data.get("phone"), 50)
    person.country = _clean(data.get("country"), 100)
    person.role = role
    person.is_active = bool(data.get("is_active", True))
    person.updated_by = _user(user)
    person.save()
    if old_name and old_name != name:
        # Notes name people by text; keep them pointing at the same person.
        DeliveryNote.objects.filter(salesperson_name__iexact=old_name).update(salesperson_name=name)
    return person
