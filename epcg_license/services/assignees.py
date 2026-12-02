"""Assignee lookup for the "Assign …" fields on Stages 1 and 2.

WHY THIS IS NOT THE ZOHO DIRECTORY

The brief asks for autocomplete "against Zoho directory API" and for the email
to be validated as existing "in Zoho org". There is no such integration on this
platform: main/backends.py performs an OAuth2 exchange and reads the signed-in
user's own profile, with scope profile.userinfo.READ. Nothing reads an org
directory, and that scope would not return one.

What we do have is better for this purpose anyway. Every account on the
platform was created by a Zoho sign-in, so a user row IS a Zoho identity that
has actually logged in — a stronger guarantee than a directory hit, which would
confirm a mailbox exists without confirming the person can reach this module at
all. Searching the users who already hold the relevant EPCG group therefore
validates two things at once: the address is real, and the recipient will be
able to open the request when the mail arrives.

If a true Zoho directory lookup is wanted later, `search` is the one function to
swap and its return shape is the contract.
"""
from django.contrib.auth import get_user_model
from django.db.models import Q

from ..roles import ASSIGNMENT_ROLES, ROLE_GROUPS

# Enough to choose from without turning the dropdown into a directory browser.
LIMIT = 20


def _candidates(role):
    """Who may be named for `role`. HOD and Purchase are whoever Production
    picks, so any active user qualifies; Import and GST still need the group."""
    qs = get_user_model().objects.filter(is_active=True).exclude(email="")
    if role in ASSIGNMENT_ROLES:
        return qs
    group = ROLE_GROUPS.get(role)
    if not group:
        return qs.none()
    return qs.filter(groups__name=group).distinct()


def search(role, term="", limit=LIMIT):
    """Active users who may be named for `role`, matched on name, username or
    email.

    Returns [{name, email, username}] — the shape the autocomplete widget and
    the server-side validator both read. `limit=None` returns everyone, for
    the Import / GST dropdowns, which list the whole department.
    """
    qs = _candidates(role)

    term = (term or "").strip()
    if term:
        qs = qs.filter(
            Q(first_name__icontains=term)
            | Q(last_name__icontains=term)
            | Q(username__icontains=term)
            | Q(email__icontains=term)
        )

    qs = qs.order_by("first_name", "username")
    if limit is not None:
        qs = qs[:limit]
    return [
        {
            "name": (u.get_full_name() or u.username).strip(),
            "email": u.email,
            "username": u.username,
        }
        for u in qs
    ]


def resolve(role, email):
    """The User behind an assigned email, or None if they cannot hold the role.

    Called server-side on submit. The UI restricts the picker to valid people,
    but the brief requires the permission model to be enforced on the server,
    and a hand-posted email must not be able to assign work to someone who
    could never open it.
    """
    email = (email or "").strip().lower()
    if not email:
        return None
    return _candidates(role).filter(email__iexact=email).first()
