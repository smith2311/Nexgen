"""One access rule for the module, dashboard tile, and sidebar link."""

ADMIN = "Revenue Reconciliation Admin"
USER = "Revenue Reconciliation User"
GROUPS = (ADMIN, USER)


def can_access(user):
    if not getattr(user, "is_authenticated", False):
        return False
    return user.is_superuser or user.groups.filter(name__in=GROUPS).exists()


def is_admin(user):
    """Sees every run, and may delete any. Everyone else sees only their own."""
    if not getattr(user, "is_authenticated", False):
        return False
    return user.is_superuser or user.groups.filter(name=ADMIN).exists()
