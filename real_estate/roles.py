"""Role-based access for Real Estate Management.

Three roles, as specified:

    RE-Admin    full CRUD, import, delete
    RE-Manager  CRUD and import, but cannot delete
    RE-Viewer   read and export only

RE-Admin is the module's superadmin: every capability, including managing who
else may open the module on the User Master screen. It is the only role the
User Master hands out for now; Manager and Viewer stay recognised so anyone
already holding them keeps their access.

Follows the logistics_performance pattern — Django groups resolved to a single
role string, checked by a decorator. Capabilities are named rather than tested
as role comparisons scattered through the views, so "can this user delete?" has
exactly one answer in one place.
"""
from functools import wraps

from django.http import JsonResponse
from django.shortcuts import redirect

ROLE_ADMIN = 'admin'
ROLE_MANAGER = 'manager'
ROLE_VIEWER = 'viewer'

GROUP_ADMIN = 'RE-Admin'
GROUP_MANAGER = 'RE-Manager'
GROUP_VIEWER = 'RE-Viewer'

ALL_GROUPS = [GROUP_ADMIN, GROUP_MANAGER, GROUP_VIEWER]

# capability -> roles that hold it
CAPABILITIES = {
    'view':   {ROLE_ADMIN, ROLE_MANAGER, ROLE_VIEWER},
    'export': {ROLE_ADMIN, ROLE_MANAGER, ROLE_VIEWER},
    'create': {ROLE_ADMIN, ROLE_MANAGER},
    'edit':   {ROLE_ADMIN, ROLE_MANAGER},
    'import': {ROLE_ADMIN, ROLE_MANAGER},
    'attach': {ROLE_ADMIN, ROLE_MANAGER},
    'delete': {ROLE_ADMIN},
    'manage_users': {ROLE_ADMIN},
}

# Highest first: the first group a user holds decides their role.
_GROUP_ROLES = ((GROUP_ADMIN, ROLE_ADMIN),
                (GROUP_MANAGER, ROLE_MANAGER),
                (GROUP_VIEWER, ROLE_VIEWER))

_CACHE_ATTR = '_re_role_cache'


def role_from(user, names):
    """Role for a user whose group names are already loaded (no query)."""
    if user.is_superuser:
        return ROLE_ADMIN
    for group, role in _GROUP_ROLES:
        if group in names:
            return role
    return None


def role_for(user):
    """Highest Real Estate role held, or None.

    One query, cached on the user for the request: a single page asks this
    several times (the decorator, the template context, the capabilities).
    """
    if not user or not user.is_authenticated:
        return None
    if not hasattr(user, _CACHE_ATTR):
        names = () if user.is_superuser else set(
            user.groups.filter(name__in=ALL_GROUPS)
            .values_list('name', flat=True))
        setattr(user, _CACHE_ATTR, role_from(user, names))
    return getattr(user, _CACHE_ATTR)


def forget_role(user):
    """Drop the cached role after the user's groups change."""
    if hasattr(user, _CACHE_ATTR):
        delattr(user, _CACHE_ATTR)


def can(user, capability):
    role = role_for(user)
    return role is not None and role in CAPABILITIES.get(capability, set())


def capabilities_for(user):
    """Flat dict the templates and JS read to show or hide controls.

    The server still enforces every one of these on the request — this only
    stops the UI offering a button that would be refused.
    """
    role = role_for(user)
    return {name: (role in roles) for name, roles in CAPABILITIES.items()}


def can_open_module(user):
    """Whether this user may open Real Estate at all.

    One rule for the landing tile, the sidebar link and the module's own
    pages, so the platform never offers a link that bounces the user back out.
    """
    return can(user, 'view')


def require(capability):
    """Gate a view on a capability.

    Answers JSON for API calls and a redirect for pages, decided by the request
    path, so a denied fetch gets a readable error rather than a login page body.
    """
    def decorator(view_fn):
        @wraps(view_fn)
        def wrapper(request, *args, **kwargs):
            is_api = '/api/' in request.path

            if not request.user.is_authenticated:
                if is_api:
                    return JsonResponse(
                        {'success': False, 'message': 'Authentication required'},
                        status=401)
                return redirect('/')

            if not can(request.user, capability):
                if is_api:
                    return JsonResponse(
                        {'success': False,
                         'message': 'You do not have permission to {} here.'.format(
                             capability)},
                        status=403)
                if role_for(request.user) is None:
                    return redirect('/')
                return redirect('real_estate:home')

            return view_fn(request, *args, **kwargs)
        return wrapper
    return decorator
