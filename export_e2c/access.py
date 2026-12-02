"""
export_e2c/access.py

Who may reach Export E2E, and what they may do once inside.

* ``E2E-Admin``   — everything, including deleting rows from the source
  uploads (All Orders, Allocation, Shipment Delivery, LOB).
* ``E2E-Members`` — the dashboard, sync and the uploads, which the old pages
  left open to any logged-in user.

One ``can_access_e2c`` is read by both entry points (the sidebar in
core.context_processors and the landing tile in main.views) so they cannot
drift apart — see material_rework/access.py for why that matters.
"""

from __future__ import annotations

ADMIN_GROUP  = "E2E-Admin"
MEMBER_GROUP = "E2E-Members"

#: Every group that puts the module in front of someone.
MODULE_GROUPS = (ADMIN_GROUP, MEMBER_GROUP)

#: Groups offered for owner teams on the Settings page: the module's own.
GROUP_PREFIX = "E2E-"


def _groups(user) -> set:
    # Cached on the user object: one request asks several of these questions.
    cached = getattr(user, "_e2c_groups", None)
    if cached is None:
        cached = set(user.groups.filter(name__in=MODULE_GROUPS).values_list("name", flat=True))
        user._e2c_groups = cached
    return cached


def can_access_e2c(user) -> bool:
    if not getattr(user, "is_authenticated", False):
        return False
    return user.is_superuser or bool(_groups(user))


def is_e2c_admin(user) -> bool:
    if not getattr(user, "is_authenticated", False):
        return False
    return user.is_superuser or ADMIN_GROUP in _groups(user)
