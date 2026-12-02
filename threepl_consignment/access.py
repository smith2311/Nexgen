"""
threepl_consignment/access.py

Who may reach 3PL Consignment. Membership of ``3PL Consignment`` (or being a
superuser) opens all of it — the page, the API, the reports. One thing more is
kept for ``3PL Consignment Admin`` (and superusers): changing what was already
submitted — editing a surgery use, a return or a delivery note on file, and
reading the audit log. An admin needs no second group to get in.

The group is created by migration 0003, which also enrols everyone who could
open the module while it was a MeriTrack tab (MT Manager / MT Logistics), so
moving it out of MeriTrack took nobody's access away.

``can_access`` is read by the page, the API, the sidebar
(core.context_processors) and the landing tile (main.views), so those four can
never disagree about who gets in.
"""

from __future__ import annotations

GROUP = "3PL Consignment"
ADMIN_GROUP = "3PL Consignment Admin"


def _groups(user):
    cached = getattr(user, "_threepl_groups", None)  # one request asks several times
    if cached is None:
        cached = set(user.groups.filter(name__in=(GROUP, ADMIN_GROUP)).values_list("name", flat=True))
        user._threepl_groups = cached
    return cached


def can_access(user) -> bool:
    if not getattr(user, "is_authenticated", False):
        return False
    return user.is_superuser or bool(_groups(user))


def is_admin(user) -> bool:
    if not getattr(user, "is_authenticated", False):
        return False
    return user.is_superuser or ADMIN_GROUP in _groups(user)


def recipients():
    """Active members of the module, and superusers — who gets the managers' reminder mail."""
    from django.contrib.auth.models import User
    from django.db.models import Q

    users = User.objects.filter(Q(groups__name=GROUP) | Q(is_superuser=True), is_active=True)
    return list(users.distinct())
