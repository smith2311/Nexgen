"""
proctorship/access.py

Who may do what in Proctorship. Three roles, each a group; someone in several has the highest:

  Admin      "Proctorship admins" (and every superuser) — everything, including deciding any request and
             giving people their roles (Masters → People and roles).
  Team       "Proctorship" — everything but deciding (approving or rejecting) a request they sent themselves:
             an admin decides that.
  Requester  "Proctorship requesters" — sales reps, clinical specialists and managers: the calendar, Who's
             available and the proctor list to look at, the request form, and their own requests. Nothing else.

Deleting for good — a request with everything on it, or an inactive proctor — is for superusers only
(can_delete_for_good, 18 Nov).

A proctor's phone and email are for admins only (can_see_contacts): never shown to requesters, nor in any
email (Vishesh's review, 28 Oct).

Proctors never sign in; their personal link is the only thing that opens their calendar, and it opens nothing
else.

``can_view`` is read by the dashboard, the sidebar (core.context_processors) and the landing tile (main.views),
so those three can never disagree.
"""

from __future__ import annotations

from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

ADMIN, TEAM, REQUESTER = "admin", "team", "requester"
ADMIN_GROUP = "Proctorship admins"
GROUP = "Proctorship"
REQUESTER_GROUP = "Proctorship requesters"
GROUPS = {ADMIN: ADMIN_GROUP, TEAM: GROUP, REQUESTER: REQUESTER_GROUP}  # highest first
ROLE_LABELS = {ADMIN: "Admin", TEAM: "Team", REQUESTER: "Requester"}


def role(user) -> str | None:
    """The user's Proctorship role — ADMIN, TEAM or REQUESTER — or None."""
    if not getattr(user, "is_authenticated", False):
        return None
    if user.is_superuser:
        return ADMIN
    if not hasattr(user, "_proctorship_role"):  # one request asks several times
        names = set(user.groups.filter(name__in=GROUPS.values()).values_list("name", flat=True))
        user._proctorship_role = next((key for key, group in GROUPS.items() if group in names), None)
    return user._proctorship_role


def is_admin(user) -> bool:
    return role(user) == ADMIN


def can_delete_for_good(user) -> bool:
    """Deletes what can't be brought back — a request with everything on it, or an inactive proctor with their
    calendar: superusers only (18 Nov). Admins cancel and deactivate instead."""
    return bool(getattr(user, "is_authenticated", False) and user.is_superuser)


def can_see_contacts(user) -> bool:
    """A proctor's phone and email: admins only. Everyone else sees names and availability, so nobody reaches a
    proctor around the request form — not even once one confirms: Meril arranges the travel with them."""
    return is_admin(user)


def can_access(user) -> bool:
    """Runs the tool: an admin or the team."""
    return role(user) in (ADMIN, TEAM)


def can_view(user) -> bool:
    """Opens the dashboard — a requester sees the calendar only: one number a day, no names."""
    return role(user) is not None


def can_request(user) -> bool:
    """May fill the request form: any role."""
    return role(user) is not None


def _named_cs(user, req) -> bool:
    email = (getattr(user, "email", "") or "").strip().casefold()
    return bool(email) and (req.cs_email or "").strip().casefold() == email


def can_see_request(user, req) -> bool:
    """An admin and the team see every request; a requester their own, and those naming them as the clinical
    specialist — nothing else, from any country (Vishesh's review)."""
    return can_access(user) or (can_request(user) and (req.created_by_id == user.pk or _named_cs(user, req)))


def own_requests(user):
    """The requests a requester sees: their own, and those naming them as the clinical specialist."""
    from django.db.models import Q

    from .models import ProctorshipRequest

    mine = Q(created_by=user)
    if (getattr(user, "email", "") or "").strip():
        mine |= Q(cs_email__iexact=user.email.strip())
    return ProctorshipRequest.objects.filter(mine)


def can_decide(user, req) -> bool:
    """May approve or reject this request: an admin, or the team for a request someone else sent."""
    return is_admin(user) or (can_access(user) and req.created_by_id != user.pk)


def _only(allowed, doc):
    def decorator(view):
        @login_required
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not allowed(request.user):
                raise PermissionDenied
            return view(request, *args, **kwargs)
        return wrapped
    decorator.__doc__ = doc
    return decorator


team_only = _only(can_access, "A view of the tool itself: an admin or the team, or 403.")
viewer_only = _only(can_view, "The dashboard: any Proctorship role (a requester gets its view-only tabs), or 403.")
requester_only = _only(can_request, "A view for anyone who may send requests — any role — or 403.")
proctorship_admin_only = _only(is_admin, "For admins only — giving people their roles — or 403.")
superuser_only = _only(can_delete_for_good, "Deleting for good — superusers only — or 403.")
