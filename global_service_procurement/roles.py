"""
Global Service Procurement — roles and access control
─────────────────────────────────────────────────────────────────────────────
Two roles, exactly as the specification's table sets them out:

    Admin           — the ``GSP-Admin`` Django group (or a superuser, or a
                      User Master row whose role is 'admin'). Sees every
                      dashboard, every card, every chart and every row; may
                      upload and edit anything.

    Buyer           — anyone whose e-mail matches a User Master row (shown as
                      "Coll. No. User" before the rename). Sees NO dashboard,
                      NO cards and NO charts. Sees only the Domestic Purchase
                      rows whose ``Coll. No.`` equals their Collective Number,
                      and may edit any column of those rows. Upload, add and
                      delete stay with administrators.

The group name follows the ``Visa-Department`` / ``PR-Manager`` /
``Grocery-Admin`` convention already used in this codebase. It is created by
migration 0002 so a fresh environment comes up with it in place.

WHY THE CHECKS LIVE HERE AND NOT IN THE TEMPLATES
The specification is explicit that row-level filtering must be enforced
server-side and must not be bypassable from the browser. Every queryset in
this module therefore goes through ``scope_domestic_queryset``, and every
write goes through ``editable_fields``. A hidden button is a courtesy; these
two functions are the control.
"""
from django.core.exceptions import PermissionDenied
from rest_framework import permissions

from .columns import DOMESTIC_INPUT_COLUMNS, field_names
from .models import GspUserMaster, GspUserRole

# ── Group names ─────────────────────────────────────────────────────────────

ADMIN_GROUP = "GSP-Admin"
ALL_GROUPS = [ADMIN_GROUP]

# What a Buyer may change on their own rows: every column of the sheet that a
# person types — the INR and saving columns are worked out on save, by anyone.
# This used to be Coll. No. alone; buyers now correct their own records
# instead of asking an administrator to. The row scope is unchanged — a row
# outside their Collective Number is still not found — so this widens what
# they may write, never which rows.
COLL_USER_EDITABLE_FIELDS = frozenset(field_names(DOMESTIC_INPUT_COLUMNS))


def _identities(user):
    """
    The strings this user could be known by in the User Master.

    Both the e-mail and the username are tried: NexGen signs people in through
    Zoho OAuth, which sets the e-mail, but locally-created accounts sometimes
    carry the address as the username instead. Matching either means an
    administrator who typed the address into the User Master does not also
    have to know which of the two the account happens to use.
    """
    out = []
    for value in (getattr(user, "email", ""), getattr(user, "get_username", lambda: "")()):
        value = (value or "").strip().lower()
        if value and "@" in value and value not in out:
            out.append(value)
    return out


def user_master_row(user):
    """
    The User Master row for this signed-in user, or None.

    Cached on the request-scoped user object: the sidebar context processor,
    the page view and the API permission each ask the same question during one
    request, and this is a database round trip.
    """
    if not user or not user.is_authenticated:
        return None
    cached = getattr(user, "_gsp_master_row", "missing")
    if cached != "missing":
        return cached

    row = None
    identities = _identities(user)
    if identities:
        # __in with a lowercased list would miss rows typed in mixed case, so
        # the comparison is done with iexact, one identity at a time. There is
        # at most one alternative, so this is one or two indexed lookups.
        for identity in identities:
            # order_by is not decoration. The supplied user list has one
            # address against two Collective Numbers (HK and HKP), so this
            # query can legitimately match more than one row — and which row
            # wins decides which purchase records that person sees. Ordering
            # makes the answer the same on every request and every server
            # instead of whatever the database returns first; an administrator
            # who wants the other one edits the User Master.
            row = (GspUserMaster.objects
                   .filter(email_id__iexact=identity)
                   .order_by("collective_number")
                   .first())
            if row is not None:
                break
    try:
        user._gsp_master_row = row
    except AttributeError:      # AnonymousUser and friends
        pass
    return row


def is_admin(user):
    """Full access: a superuser, the GSP-Admin group, or an 'admin' master row."""
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    if user.groups.filter(name=ADMIN_GROUP).exists():
        return True
    row = user_master_row(user)
    return bool(row and row.role == GspUserRole.ADMIN)


def collective_number(user):
    """
    The Collective Number this user owns, or None.

    Returns None for an admin as well as for a stranger — an admin is not
    scoped to one Coll. No. even when they happen to have a master row, and
    callers use ``is_admin`` first to decide that.
    """
    row = user_master_row(user)
    return row.collective_number if row else None


def can_open_module(user):
    """
    True when this user may open Global Service Procurement at all.

    Either role qualifies. A Coll. No. User's landing page is their own data
    grid, not the module home — see views_pages.home.
    """
    if not user or not user.is_authenticated:
        return False
    return is_admin(user) or user_master_row(user) is not None


# ── Page-level guards ───────────────────────────────────────────────────────

def require_module(user):
    if not can_open_module(user):
        raise PermissionDenied(
            "You do not have access to Global Service Procurement.")


def require_admin(user):
    """
    Guard for every screen the specification puts out of a Coll. No. User's
    reach: both dashboards with their cards and charts, the User Master, the
    Subsidiaries data, and every upload.
    """
    require_module(user)
    if not is_admin(user):
        raise PermissionDenied(
            "This screen is available to Global Service Procurement "
            "administrators only.")


# ── Row-level scoping (the control the specification calls critical) ────────

def scope_domestic_queryset(queryset, user):
    """
    Narrow a Domestic Purchase queryset to what ``user`` may see.

    Admin gets it unchanged. Everyone else gets only the rows carrying their
    Collective Number — and a user with no master row gets nothing at all,
    rather than everything, which is the difference between a safe default and
    a data leak.

    ``iexact`` because Coll. No. is a hand-typed code: "hkp" and "HKP" are the
    same collective number to the person who typed them.
    """
    if is_admin(user):
        return queryset
    coll_no = collective_number(user)
    if not coll_no:
        return queryset.none()
    return queryset.filter(coll_no__iexact=coll_no)


def editable_fields(user):
    """
    Which columns this user may write on a Domestic Purchase row.

    None means "every column" (admin). A frozenset means exactly those — for a
    Coll. No. User that is ``coll_no`` alone, so the Submit button on their
    grid cannot be made to save anything else by editing the request.
    """
    return None if is_admin(user) else COLL_USER_EDITABLE_FIELDS


# ── API permissions ─────────────────────────────────────────────────────────

class GspModulePermission(permissions.BasePermission):
    """Any Global Service Procurement user; row scoping happens per view."""

    message = "You do not have access to Global Service Procurement."

    def has_permission(self, request, view):
        return can_open_module(request.user)


class GspAdminPermission(permissions.BasePermission):
    """
    Administrators only — the dashboards, the uploads, the User Master and
    everything Subsidiaries.
    """

    message = ("This action is available to Global Service Procurement "
               "administrators only.")

    def has_permission(self, request, view):
        return is_admin(request.user)
