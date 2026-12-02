"""EPCG roles and the server-side permission matrix.

HOW A ROLE IS RESOLVED — AND WHY IT IS NOT FROM ZOHO

The brief says the role is "auto-resolved from Zoho" on login. That is not how
this platform works today and this module does not change it unilaterally:

  * Zoho is the IDENTITY provider only. main/backends.py exchanges the OAuth
    code and reads the user's own profile from accounts.zoho.in; there is no
    call anywhere in the codebase that reads an org directory, a department, or
    a group from Zoho, and the scope the app requests (profile.userinfo.READ)
    would not return one.
  * AUTHORISATION everywhere else on the platform — Visa, Logistics
    Performance, Grocery, Subsidiary Logistics — comes from Django groups.

So a role here is a Django group, resolved exactly the way
visa_management.decorators._visa_role and logistics_performance.views._lp_role
resolve theirs. The group names are the mapping table, and admins maintain them
from the existing User Master screen. If Zoho-driven roles are genuinely
wanted, that is a platform-wide change (a directory scope, a sync job and a
mapping table) and belongs in its own piece of work, not smuggled in here.

A user may hold several roles — GST staff who also sit in Import is the normal
case — so `roles_for` returns a set and every check asks "does this set contain
what I need", rather than picking one winner.

THREE ROLES ARE NOT GROUPS

  * Production is everyone who holds no other department role (Admin keeps it
    regardless): they raise requests and fill Part A, and see and edit only
    the requests they created. Purchase, Import, GST and HOD lose it — and
    with it any drafts of their own.
  * HOD and Purchase are whoever Production names on a request. A user holds
    the role because they are an assignee on at least one request, and every
    per-request check below still asks "are you the one assigned to THIS
    request", so holding the role never opens anyone else's work.

Import, GST and Admin stay group-based: Purchase names Import and GST from the
people in those groups, and Admin is a platform decision.
"""
from functools import wraps

from django.http import JsonResponse
from django.shortcuts import redirect

# Role → the Django group that grants it.
ROLE_PRODUCTION = "production"
ROLE_HOD = "hod"
ROLE_PURCHASE = "purchase"
ROLE_IMPORT = "import"
ROLE_GST = "gst"
ROLE_ADMIN = "admin"

ROLE_GROUPS = {
    ROLE_PRODUCTION: "EPCG-Production",
    ROLE_HOD: "EPCG-HOD",
    ROLE_PURCHASE: "EPCG-Purchase",
    ROLE_IMPORT: "EPCG-Import",
    ROLE_GST: "EPCG-GST",
    ROLE_ADMIN: "EPCG-Admin",
}

ROLE_LABELS = {
    ROLE_PRODUCTION: "Production Department",
    ROLE_HOD: "HOD / Reporting Head",
    ROLE_PURCHASE: "Purchase Department",
    ROLE_IMPORT: "Import Department",
    ROLE_GST: "GST Team",
    ROLE_ADMIN: "EPCG Administrator",
}


def roles_for(user):
    """Every EPCG role this user holds. Empty set means no access at all."""
    if not user or not user.is_authenticated:
        return set()

    # A superuser is an admin here for the same reason it is in every other
    # module: so a platform admin is never locked out of a module they own.
    if user.is_superuser:
        return set(ROLE_GROUPS)

    names = set(user.groups.values_list("name", flat=True))
    held = {role for role, group in ROLE_GROUPS.items()
            if group in names and role not in ASSIGNMENT_ROLES}
    held |= _assigned_roles(user)
    # Production is everyone who holds no other department role. Someone in
    # Purchase, Import or GST — or named HOD / Purchase on any request — works
    # their own queue and does not raise requests. Admin keeps Production.
    # The HOD / Purchase groups grant nothing on their own, but still mark the
    # person as that team, so they are not Production either.
    team_groups = {ROLE_GROUPS[r] for r in ASSIGNMENT_ROLES}
    if ROLE_ADMIN in held or not (held & NON_PRODUCTION_ROLES
                                  or names & team_groups):
        held.add(ROLE_PRODUCTION)
    return held


# Holding any of these takes Production away.
NON_PRODUCTION_ROLES = {ROLE_HOD, ROLE_PURCHASE, ROLE_IMPORT, ROLE_GST}


# Roles that come from being named on a request, never from a group.
ASSIGNMENT_ROLES = (ROLE_HOD, ROLE_PURCHASE)


def _assigned_roles(user):
    """HOD / Purchase, for each slot this user is named in on any request —
    by account, or by the email it was assigned to before the account existed."""
    from django.db.models import Q

    from .models import EPCGRequest

    held = set()
    for role in ASSIGNMENT_ROLES:
        named = Q(**{f"{role}_assignee": user})
        if user.email:
            named |= Q(**{f"{role}_assignee_email__iexact": user.email})
        if EPCGRequest.objects.filter(named).exists():
            held.add(role)
    return held


def can_open_module(user):
    """Whether this user may open the EPCG module at all.

    One rule for the landing tile, the sidebar link and module_home, so the
    platform never offers a link that bounces the user straight back out.
    """
    # Production is open to everyone, so every signed-in user may open it.
    return bool(user and user.is_authenticated)


def has_role(user, *roles):
    return bool(roles_for(user) & set(roles))


def primary_role(user):
    """The single role to show in the UI when a user holds several.

    Ordered by how much of the workflow the role drives, so a GST user who is
    also in Import is greeted as GST.
    """
    held = roles_for(user)
    for role in (ROLE_ADMIN, ROLE_GST, ROLE_IMPORT, ROLE_PURCHASE, ROLE_HOD,
                 ROLE_PRODUCTION):
        if role in held:
            return role
    return None


# ═════════════════════════════════════════════════════════════════════════════
# PERMISSION MATRIX
# ═════════════════════════════════════════════════════════════════════════════
#
# Every function takes (user, request_obj) and answers one question. Views and
# API handlers call these; the templates call the same functions through the
# context so a button is never shown for an action the server would refuse.
#
# The brief asks for this to be enforced server-side, "not just UI". That is
# why the checks live here rather than inside the view bodies: one place to
# read, and one place to test.

def _is_assigned_purchase(user, req):
    if req.purchase_assignee_id and req.purchase_assignee_id == user.id:
        return True
    # Fall back to the email actually assigned, so a request assigned before
    # the user's account existed still resolves once they log in.
    return bool(req.purchase_assignee_email
                and user.email
                and req.purchase_assignee_email.lower() == user.email.lower())


def _is_assigned_hod(user, req):
    if req.hod_assignee_id and req.hod_assignee_id == user.id:
        return True
    return bool(req.hod_assignee_email
                and user.email
                and req.hod_assignee_email.lower() == user.email.lower())


def _is_assigned_import(user, req):
    if req.import_assignee_id and req.import_assignee_id == user.id:
        return True
    return bool(req.import_assignee_email
                and user.email
                and req.import_assignee_email.lower() == user.email.lower())


def _is_assigned_gst(user, req):
    if req.gst_assignee_id and req.gst_assignee_id == user.id:
        return True
    return bool(req.gst_assignee_email
                and user.email
                and req.gst_assignee_email.lower() == user.email.lower())


def can_create(user):
    """Only Production opens a request — see roles_for for who that is."""
    return has_role(user, ROLE_PRODUCTION)


def can_view(user, req):
    from .models import EPCGRequest

    roles = roles_for(user)
    if not roles:
        return False
    if ROLE_ADMIN in roles:
        return True
    if ROLE_PRODUCTION in roles and req.created_by == (user.username or ""):
        return True
    # The HOD sees what they were asked to approve, from submit onwards.
    if (ROLE_HOD in roles and _is_assigned_hod(user, req)
            and req.stage != EPCGRequest.STAGE_DRAFT):
        return True
    if (ROLE_PURCHASE in roles and _is_assigned_purchase(user, req)
            and req.reached_purchase):
        return True
    # Import and GST see a request only once it has actually reached the
    # parallel stage — before that it is a draft that Production and Purchase
    # are still working on.
    reached_parallel = req.stage in (
        EPCGRequest.STAGE_PARALLEL,
        EPCGRequest.STAGE_RECTIFICATION,
        EPCGRequest.STAGE_GST_PART_I,
        EPCGRequest.STAGE_COMPLETED,
        EPCGRequest.STAGE_REJECTED,
    )
    # Import and GST see only the requests Purchase sent to them by name, the
    # same as the HOD and Purchase. Cover for an absent reviewer is an admin
    # reassign, which moves the request into the stand-in's list.
    if (ROLE_IMPORT in roles and reached_parallel
            and _is_assigned_import(user, req)):
        return True
    if ROLE_GST in roles and reached_parallel and _is_assigned_gst(user, req):
        return True
    return False


def can_edit_part_a(user, req):
    """Part A is Production's, and only while it is with Production.

    That is a fresh draft, or a Part A the HOD or Purchase has sent back for
    rectification. Anywhere else it is the record the HOD, Purchase, Import and
    GST all read, so it is frozen. An Import / GST rectification is about Part
    B and goes to Purchase, never back to Part A.
    """
    return (has_role(user, ROLE_PRODUCTION)
            and req.is_part_a_open
            and req.created_by == (user.username or ""))


def can_decide_hod(user, req):
    """Only the named HOD, and only while the request is waiting on them.

    Production cannot approve its own Part A even when the same person holds
    both groups: the approval exists to put a second pair of eyes on it.
    """
    from .models import EPCGRequest

    return (req.stage == EPCGRequest.STAGE_HOD
            and has_role(user, ROLE_HOD)
            and _is_assigned_hod(user, req)
            and req.created_by != (user.username or ""))


def can_send_back_part_a(user, req):
    """Purchase may return Part A to Production whenever Part B is with them,
    including during an Import / GST rectification round: the correction
    Import asked for may turn out to be a Part A problem."""
    return can_edit_part_b(user, req)


def can_edit_part_b(user, req):
    """Purchase fills Part B in Stage 2, and again on every rectification."""
    from .models import EPCGRequest

    return (has_role(user, ROLE_PURCHASE)
            and _is_assigned_purchase(user, req)
            and req.stage in (EPCGRequest.STAGE_PURCHASE,
                              EPCGRequest.STAGE_RECTIFICATION))


def can_decide(user, req, role):
    """Whether this user may record an Import or GST decision right now.

    Import and GST act independently and in parallel, so neither waits for the
    other; what stops a double decision is the per-round approval row, checked
    by the service layer, not this function.
    """
    from .models import EPCGRequest

    if req.stage != EPCGRequest.STAGE_PARALLEL:
        return False
    # Both reviewers are named by Purchase, so both checks are symmetric: being
    # in the group is not enough, you must be the person this request was sent
    # to. An absent assignee is handled by an admin reassign, not by anyone in
    # the group being able to step in.
    if role == ROLE_IMPORT:
        return has_role(user, ROLE_IMPORT) and _is_assigned_import(user, req)
    if role == ROLE_GST:
        return has_role(user, ROLE_GST) and _is_assigned_gst(user, req)
    return False


def can_fill_part_i(user, req):
    from .models import EPCGRequest

    return (has_role(user, ROLE_GST)
            and _is_assigned_gst(user, req)
            and req.stage == EPCGRequest.STAGE_GST_PART_I)


def can_update_licence(user, req):
    """After Part I is submitted the register is frozen, except for what DGFT
    sends later: the licence number and date, and where the import has got to.
    Only the GST assignee who filed it may add those."""
    from .models import EPCGRequest

    return (has_role(user, ROLE_GST)
            and _is_assigned_gst(user, req)
            and req.stage == EPCGRequest.STAGE_COMPLETED
            and hasattr(req, "part_i"))


def can_open_part_i(user, req):
    """Who may open the Part I register screen for this request at all —
    the GST team and administrators, once Stage 4 has been reached."""
    from .models import EPCGRequest

    return (has_role(user, ROLE_GST, ROLE_ADMIN)
            and can_view(user, req)
            and req.stage in (EPCGRequest.STAGE_GST_PART_I,
                              EPCGRequest.STAGE_COMPLETED)
            and hasattr(req, "part_i"))


def can_merge(user, req):
    """Whether this request may go into a merged EPCG application: only while
    GST is still filling Part I, only by its GST assignee, and only once — a
    request already in a group is demerged first. Same-company and the
    other cross-request rules are checked by workflow.merge."""
    part_i = getattr(req, "part_i", None)
    return (can_fill_part_i(user, req)
            and part_i is not None and part_i.merge_group_id is None)


def can_demerge(user, req):
    """A merged application can be split back by GST — the assignee of every
    member — until DGFT has issued the licence. After that the licence
    number belongs to the whole application and splitting it would leave
    requests claiming a licence they were not filed under."""
    from .models import EPCGRequest

    part_i = getattr(req, "part_i", None)
    if (part_i is None or part_i.merge_group_id is None
            or (part_i.epcg_license_no or "").strip()
            or not has_role(user, ROLE_GST)):
        return False
    return all(_is_assigned_gst(user, m)
               and m.stage in (EPCGRequest.STAGE_GST_PART_I,
                               EPCGRequest.STAGE_COMPLETED)
               for m in part_i.merge_group.members())


def _licence_issued(req):
    part_i = getattr(req, "part_i", None)
    return part_i is not None and bool((part_i.epcg_license_no or "").strip())


def can_open_part_ii(user, req):
    """Part II (Form 2) opens once Part I is registered and DGFT has issued
    the licence number, which its header carries."""
    from .models import EPCGRequest

    return (has_role(user, ROLE_GST, ROLE_ADMIN)
            and can_view(user, req)
            and req.stage == EPCGRequest.STAGE_COMPLETED
            and _licence_issued(req))


def can_fill_part_ii(user, req):
    """The GST assignee who filed Part I keeps Part II up to date."""
    from .models import EPCGRequest

    return (has_role(user, ROLE_GST)
            and _is_assigned_gst(user, req)
            and req.stage == EPCGRequest.STAGE_COMPLETED
            and _licence_issued(req))


def can_open_part_iii(user, req):
    """Part III (Form 3) — the export obligation — opens with Part II: the
    obligation runs from the day the licence is issued."""
    return can_open_part_ii(user, req)


def can_fill_part_iii(user, req):
    """Filled by the GST team only — the assignee who filed Part I."""
    return can_fill_part_ii(user, req)


def can_reassign(user):
    return has_role(user, ROLE_ADMIN)


def permissions_for(user, req):
    """Everything the detail template needs, in one dict.

    Templates read this rather than calling individual helpers, so a button and
    the handler behind it can never disagree about who is allowed to press it.
    """
    return {
        "can_view": can_view(user, req),
        "can_edit_part_a": can_edit_part_a(user, req),
        "can_edit_part_b": can_edit_part_b(user, req),
        "can_decide_hod": can_decide_hod(user, req),
        "can_send_back_part_a": can_send_back_part_a(user, req),
        "is_hod_assignee": _is_assigned_hod(user, req),
        "can_decide_import": can_decide(user, req, ROLE_IMPORT),
        "is_import_assignee": _is_assigned_import(user, req),
        "is_gst_assignee": _is_assigned_gst(user, req),
        "can_decide_gst": can_decide(user, req, ROLE_GST),
        "can_fill_part_i": can_fill_part_i(user, req),
        "can_update_licence": can_update_licence(user, req),
        "can_open_part_i": can_open_part_i(user, req),
        "can_open_part_ii": can_open_part_ii(user, req),
        "can_fill_part_ii": can_fill_part_ii(user, req),
        "can_open_part_iii": can_open_part_iii(user, req),
        "can_fill_part_iii": can_fill_part_iii(user, req),
        "can_reassign": can_reassign(user),
        "roles": sorted(roles_for(user)),
        "primary_role": primary_role(user),
    }


# ═════════════════════════════════════════════════════════════════════════════
# VIEW DECORATORS  (same shape as visa_management.decorators)
# ═════════════════════════════════════════════════════════════════════════════

def epcg_require_role(*roles):
    """Page decorator — redirects an unauthorised user to the module home."""
    def decorator(view_fn):
        @wraps(view_fn)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect("/")
            if not has_role(request.user, *roles):
                return redirect("epcg:home")
            return view_fn(request, *args, **kwargs)
        return wrapper
    return decorator


def epcg_api_require_role(*roles):
    """API decorator — 403 JSON rather than a redirect."""
    def decorator(view_fn):
        @wraps(view_fn)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return JsonResponse({"error": "Authentication required"}, status=401)
            if not has_role(request.user, *roles):
                return JsonResponse({"error": "Permission denied"}, status=403)
            return view_fn(request, *args, **kwargs)
        return wrapper
    return decorator
