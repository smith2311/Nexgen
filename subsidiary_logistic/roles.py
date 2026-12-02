"""Who may do what in Subsidiary Logistics Cost.

Two roles, each a Django group:

  * manager (Admin)  — Sub-Manager: upload, edit and remove records, manage users.
  * member  (Viewer) — Sub-Member: dashboard, records and export, read only.

A superuser is always a manager. Every page and API guard goes through
`sub_role`, so the sidebar, the views and the User Master cannot disagree.
"""
from functools import wraps

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect

MANAGER = "manager"
MEMBER = "member"
MANAGER_GROUP = "Sub-Manager"
MEMBER_GROUP = "Sub-Member"

_CACHE_ATTR = "_sub_role_cache"


def sub_role(user):
    """'manager', 'member' or None. Cached on the user for the request, since
    one page checks it several times and each check is a query."""
    if not user.is_authenticated:
        return None
    if not hasattr(user, _CACHE_ATTR):
        role = None
        if user.is_superuser:
            role = MANAGER
        else:
            names = set(user.groups.filter(name__in=(MANAGER_GROUP, MEMBER_GROUP))
                        .values_list("name", flat=True))
            if MANAGER_GROUP in names:
                role = MANAGER
            elif MEMBER_GROUP in names:
                role = MEMBER
        setattr(user, _CACHE_ATTR, role)
    return getattr(user, _CACHE_ATTR)


def forget_role(user):
    """Drop the cached role after the user's groups change."""
    if hasattr(user, _CACHE_ATTR):
        delattr(user, _CACHE_ATTR)


def require_role(manager=False):
    """Guard a view: signed in, holding a module role (manager if asked)."""
    def decorator(view_fn):
        @wraps(view_fn)
        def _inner(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect(f"{settings.LOGIN_URL}?next={request.path}")
            role = sub_role(request.user)
            if role is None or (manager and role != MANAGER):
                raise PermissionDenied
            return view_fn(request, *args, **kwargs)
        return _inner
    return decorator


sub_login_required = require_role()
sub_require_manager = require_role(manager=True)
