"""
payment_tracker/access.py

Who may reach Payment Tracker. Two roles: ``Payment Tracker Admin`` uploads,
edits the masters and manages the module's users; ``Payment Tracker User``
reads. A superuser is both.

The groups are created by migration 0007, which also enrols everyone who could
open the module while it shared the Billing-* groups with billing_dashboard, so
moving it onto its own groups took nobody's access away.

``can_access`` is read by the views, the sidebar (core.context_processors) and
the landing tile (main.views), so those three can never disagree about who
gets in.
"""

from __future__ import annotations

PAYMENT_TRACKER_ADMIN = "Payment Tracker Admin"
PAYMENT_TRACKER_USER = "Payment Tracker User"
GROUPS = (PAYMENT_TRACKER_ADMIN, PAYMENT_TRACKER_USER)


def can_access(user) -> bool:
    if not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    cached = getattr(user, "_payment_tracker_access", None)  # one request asks several times
    if cached is None:
        cached = user.groups.filter(name__in=GROUPS).exists()
        user._payment_tracker_access = cached
    return cached
