"""
reconciliation/roles.py — who may do what.
=============================================================================
The Recon-Admin and Recon-User Django groups name the role. Independent
ReconUserAccess flags grant View, Upload and Export. ReconUserVertical rows
limit both roles to their assigned entity GSTINs.

The split between the two is about **blast radius**, not seniority. Fixing one
document's HSN code affects one document; changing a billing type's Final
Remark silently re-labels several thousand rows on the next re-run, and
uploading the wrong file rewrites whatever it matches. Those belong with the
people who own the filing.

Everything here is read-only and side-effect free, so it is safe to call from a
template, a view or a permission class.
"""
ADMIN = "Recon-Admin"
USER = "Recon-User"

ALL_GROUPS = (ADMIN, USER)

#: What each role is called on screen. Django group names carry the module
#: prefix so they read unambiguously in Django's own group list; people think
#: in terms of "Admin" and "User".
ROLE_LABELS = {
    ADMIN: "Admin",
    USER: "User",
}

#: The capability matrix, stated once.
#:
#: The admin screen renders this so the person granting a role can see exactly
#: what they are granting, and the module guide quotes it. A capability that
#: exists in code but not here would be invisible to whoever hands it out,
#: which is how people end up granting more than they meant to.
CAPABILITIES = (
    ("View assigned verticals (when View is enabled)", (ADMIN, USER)),
    ("Correct an individual document (when Upload is enabled)", (ADMIN, USER)),
    ("Export assigned records (when Export and View are enabled)", (ADMIN, USER)),
    ("Upload an assigned vertical (when Upload is enabled)", (ADMIN, USER)),
    ("Re-run reason rules for assigned verticals (Upload enabled)", (ADMIN, USER)),
    ("Remove assigned records in bulk (Upload enabled)", (ADMIN, USER)),
    ("Edit the billing-type master (Admin and Upload enabled)", (ADMIN,)),
)


import re

from django.db.models import Q


def _groups(user):
    """The module groups this user holds."""
    if not user or not user.is_authenticated:
        return set()
    return set(user.groups.filter(name__in=ALL_GROUPS).values_list("name", flat=True))


def role_of(user):
    """``ADMIN``, ``USER`` or None — the single role this user acts with.

    Admin wins when someone holds both, and a Django superuser is always an
    admin here: a platform administrator who could grant themselves the group
    anyway gains nothing from being made to.
    """
    if not user or not user.is_authenticated:
        return None
    if user.is_superuser:
        return ADMIN
    from .models import ReconUserAccess
    if ReconUserAccess.objects.filter(user=user, is_revoked=True).exists():
        return None
    held = _groups(user)
    if ADMIN in held:
        return ADMIN
    if USER in held:
        return USER
    return None


def is_admin(user):
    """Holds ``Recon-Admin``, or is a Django superuser."""
    return role_of(user) == ADMIN


def can_access(user):
    """May open the module to view data or upload a file."""
    return role_of(user) is not None and (can_view(user) or can_import(user))


#: The capability flags, in the order the admin screen shows them.
FLAGS = ("can_view", "can_upload", "can_export")


def default_flags(role):
    """The View / Upload / Export an account holds by its role alone.

    The single source for those defaults. ``_flag`` falls back to them when an
    account has no access row yet, and every place that *creates* a row seeds
    it from them. A row created with the model's own defaults — all False —
    used to stop that fallback for good, so a Recon-User promoted to Admin
    after migration 0014 could not open the module at all.
    """
    if role == ADMIN:
        return {"can_view": True, "can_upload": True, "can_export": True}
    if role == USER:
        return {"can_view": True, "can_upload": False, "can_export": True}
    return {name: False for name in FLAGS}


def _flag(user, name):
    role = role_of(user)
    if role is None:
        return False
    from .models import ReconUserAccess
    row = ReconUserAccess.objects.filter(user=user).values_list(name, flat=True).first()
    if row is not None:
        return bool(row)
    # Backward-compatible defaults for group members created before the
    # independent capability row existed. The data migration persists these
    # values for production accounts; this fallback also keeps fresh test and
    # SSO-created users safe and predictable.
    return default_flags(role)[name]


def can_view(user):
    return _flag(user, "can_view")


def can_edit(user):
    """May correct an individual document: create, edit, remove or restore it.

    ``CAPABILITIES`` grants this "when Upload is enabled", and it is the same
    blast radius as an upload — one row rather than a file of them. This used
    to be ``can_view``, so a View-only account could create, change and delete
    records the matrix on the admin screen said it could only read.
    """
    return can_import(user)


def can_export(user):
    """May download records or the filing summary."""
    return _flag(user, "can_export") and can_view(user)


def can_import(user):
    """May upload a file, re-run the rules, or bulk-remove."""
    return _flag(user, "can_upload")


def is_superadmin(user):
    """May see what everyone else in the module has been doing.

    Deliberately narrower than :func:`is_admin`: a Recon-Admin runs the filing,
    a superadmin audits the people running it. Django's own ``is_superuser``
    is the line, so the right to read the activity trail is granted in one
    place and cannot be handed out from inside this module.
    """
    return bool(user and user.is_authenticated and user.is_superuser)


def can_manage_masters(user):
    """May edit the billing-type master — "Admin and Upload enabled".

    Both conditions, as ``CAPABILITIES`` states them. An Admin can be made
    view-only; a master edit re-labels every stored row on the next re-run,
    so it belongs with Upload, not with the role on its own.
    """
    return is_admin(user) and can_import(user)


def has_all_verticals(user):
    """Every Admin sees every vertical.

    Full scope is part of what Admin *means* here, not a separate switch an
    operator can forget to tick. ``role_of`` already returns None for a revoked
    account, so a revoked Admin loses the scope along with the role.
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return is_admin(user)


def vertical_code(value):
    """Return the parent code from a master or dump value such as ``MHPL_GJ``."""
    return (value or "").strip().partition("_")[0].strip().upper()


def assigned_vertical_codes(user):
    """Parent vertical codes the account may use; Admin remains unrestricted."""
    if role_of(user) is None:
        return []
    from .models import ReconUserVertical, ReconVerticalMaster
    if has_all_verticals(user):
        # The master is the list of verticals. This used to add every code
        # found by SELECT DISTINCT EntityName over all of recon_records — a
        # full scan, several times per request. An Admin's *scope* never
        # depended on it (see vertical_scope_q); only option lists did.
        values = ReconVerticalMaster.objects.values_list("code", flat=True)
        return sorted({value for value in values if value})
    values = ReconUserVertical.objects.filter(user=user).values_list("code", "name")
    return sorted({code or vertical_code(name) for code, name in values if code or name})


def assigned_verticals(user):
    """State-level names (``MHPL_GJ``) known under the user's parent verticals.

    For display only. Never build a filter from it — a state nobody has
    registered is still under the user's vertical but not in this list; filter
    with :func:`vertical_scope_q`. Read from the masters and the saved upload
    runs, both small, rather than by scanning every record.
    """
    if role_of(user) is None:
        return []
    from .models import ReconMonthlyRun, ReconVerticalGstin
    codes = set(assigned_vertical_codes(user))
    names = set(codes)
    names.update(f"{code}_{state}" for code, state in ReconVerticalGstin.objects
                 .filter(vertical__code__in=codes).values_list("vertical__code", "state"))
    names.update(name for name in ReconMonthlyRun.objects.values_list(
        "vertical_name", flat=True).distinct() if vertical_code(name) in codes)
    return sorted(name for name in names if name)


def vertical_name_q(field, codes):
    """``Q`` for rows whose vertical-name ``field`` sits under one of ``codes``.

    The SQL form of ``vertical_code(value) in codes``: the parent code is what
    precedes the first underscore, with surrounding whitespace and case
    ignored, so ``MHPL``, ``mhpl_gj`` and `` MHPL _Delhi`` all match MHPL and
    ``MHPLX_GJ`` does not. No codes matches nothing.
    """
    codes = sorted({vertical_code(code) for code in codes} - {""})
    if not codes:
        return Q(pk__in=[])
    pattern = r"^\s*(" + "|".join(re.escape(code) for code in codes) + r")\s*(_|$)"
    return Q(**{f"{field}__iregex": pattern})


def vertical_scope_q(user, field):
    """``Q`` limiting a vertical-name ``field`` to what ``user`` may see.

    ``Q()`` — everything — for full scope. Otherwise one predicate on the
    user's parent codes, evaluated inside the query that needs it. This used
    to be ``field__in=assigned_verticals(user)``, and building that list ran
    SELECT DISTINCT EntityName over all of recon_records; there is no index on
    EntityName, so every page paid a full scan per call on top of its own.
    """
    if has_all_verticals(user):
        return Q()
    return vertical_name_q(field, assigned_vertical_codes(user))


def scope_records(user, queryset):
    return queryset.filter(vertical_scope_q(user, "EntityName"))


def can_use_vertical(user, name):
    return can_use_vertical_code(user, vertical_code(name))


def registered_vertical_codes():
    """Parent codes that may be picked, uploaded to or assigned.

    A vertical counts only when it is active in the Vertical Master *and* has
    at least one active GSTIN registered under it. Anything else — a vertical
    nobody has registered a GSTIN for yet, or one switched off — is ignored
    wherever a vertical is chosen. Existing records are not hidden by this;
    it governs what can be selected and used.
    """
    from .models import ReconVerticalGstin
    return sorted({code for code in ReconVerticalGstin.objects
                   .filter(is_active=True, vertical__is_active=True)
                   .values_list("vertical__code", flat=True) if code})


def registered_locations():
    """``{(CODE, state)}`` — state casefolded — with an active GSTIN under an
    active vertical. The state-level form of :func:`registered_vertical_codes`,
    for lists that offer ``MHPL_GJ`` rather than ``MHPL``."""
    from .models import ReconVerticalGstin
    return {(code.strip().upper(), state.strip().casefold())
            for code, state in ReconVerticalGstin.objects
            .filter(is_active=True, vertical__is_active=True)
            .values_list("vertical__code", "state") if code and state}


def is_registered_location(entity_name, registered=None):
    """Whether ``MHPL_GJ``-style ``entity_name`` has its state's GSTIN registered."""
    from .gstins import split_entity_name
    code, state = split_entity_name(entity_name)
    if registered is None:
        registered = registered_locations()
    return bool(code and state) and (code, state.casefold()) in registered


def can_use_vertical_code(user, code):
    if not code:
        return False
    code = vertical_code(code)
    if code not in registered_vertical_codes():
        return False
    return has_all_verticals(user) or code in assigned_vertical_codes(user)


def available_verticals(user, *, active_only=True):
    """Vertical master rows the user may choose on a new request.

    Only verticals with at least one active GSTIN — see
    :func:`registered_vertical_codes`.
    """
    from .models import ReconVerticalMaster
    queryset = ReconVerticalMaster.objects.filter(gstins__is_active=True).distinct()
    if active_only:
        queryset = queryset.filter(is_active=True)
    if not has_all_verticals(user):
        queryset = queryset.filter(code__in=assigned_vertical_codes(user))
    return queryset.order_by("code", "name")


def available_vertical_codes(user, *, active_only=True):
    """Parent codes available for an assignment, filter, or upload selection."""
    queryset = available_verticals(user, active_only=active_only)
    return sorted({code for code in queryset.values_list("code", flat=True) if code})


def permissions_for(user):
    """The flags the templates and the page script read, in one dict."""
    assigned = assigned_vertical_codes(user)
    return {
        "role": role_of(user),
        "role_label": ROLE_LABELS.get(role_of(user), ""),
        "access": can_access(user),
        "view": can_view(user),
        "edit": can_edit(user),
        "export": can_export(user),
        "import": can_import(user),
        "masters": can_manage_masters(user),
        "admin": is_admin(user),
        "superadmin": is_superadmin(user),
        "all_verticals": has_all_verticals(user),
        "has_verticals": bool(assigned),
    }
