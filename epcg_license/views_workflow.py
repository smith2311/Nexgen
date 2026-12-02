"""EPCG workflow screens.

Screen 1 — Requests list
Screen 2 — Stage 1 (Production, Part A) create / edit

Kept apart from views.py, which is the legacy single-screen port. The two share
the app, the company master and the parsing helpers, and nothing else; mixing a
workflow into that file would make both harder to follow.

Every handler resolves permission through epcg_license.roles rather than
deciding for itself, so the button the template drew and the check the server
ran are the same check.
"""
import json

from decimal import Decimal

from django.contrib import messages
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.template.loader import render_to_string
from django.views.decorators.http import require_POST

from ui.decorators import uses_components

from . import countries, roles
from .models import (
    EPCGApproval, EPCGCapitalGood, EPCGCompany, EPCGDocument, EPCGPartII,
    EPCGPartIII,
    EPCGMachineryRequirement, EPCGPort, EPCGPurchaseOrder, EPCGRequest,
)
from .services import assignees, workflow
from .services import purchase_orders as po_service
from .services import purchase_requisitions as pr_service
# Legacy helpers: ISO plus the dd-MM-yyyy variants, and the tolerant number
# parse the old grid used. Reused rather than rewritten so both screens read a
# posted date or quantity identically.
from .views import parse_date, parse_decimal


# ═════════════════════════════════════════════════════════════════════════════
# MODULE HOME — submodule launcher
# ═════════════════════════════════════════════════════════════════════════════
#
# Every other module on the platform opens on a card grid of its submodules
# (see logistics_performance/home.html and grocery_stock/home.html). EPCG did
# not have one: /epcg/ went straight to the legacy application list, so the
# workflow, the licence register and the masters had no shared front door and
# nothing showed a user the whole module at once.
#
# Cards are declared as data rather than written out in the template, because
# each one has to answer "may this user see it?" and a list of predicates is far
# easier to audit than the same conditions spread through markup.

def _mine(user, prefix):
    """Assigned to this user in the given slot — by FK, or by the email it was
    assigned to before their account existed. The same pair roles.py checks."""
    from django.db.models import Q

    # No email, no email match: Postgres refuses a NUL placeholder, and an
    # empty address would match every unassigned slot.
    named = Q(**{f"{prefix}_assignee": user})
    if user.email:
        named |= Q(**{f"{prefix}_assignee_email__iexact": user.email})
    return named


def _undecided(role):
    """No Import / GST decision yet in the request's current round."""
    from django.db.models import Exists, OuterRef

    return ~Exists(EPCGApproval.objects.filter(
        request=OuterRef("pk"), role=role,
        rectification_round=OuterRef("rectification_round")))


def _pending_q(user, held):
    """Requests on which it is this user's turn to act, per role held.

    The one definition of "waiting on me": the module-home counts and the
    list's Pending tab both read it, so the number on a card is the number of
    rows the card opens.
    """
    from django.db.models import Q

    S = EPCGRequest
    pending = {}
    if roles.ROLE_PRODUCTION in held:
        pending[roles.ROLE_PRODUCTION] = Q(
            created_by=user.username,
            stage__in=[S.STAGE_DRAFT, S.STAGE_PART_A_RECTIFICATION])
    if roles.ROLE_HOD in held:
        pending[roles.ROLE_HOD] = _mine(user, "hod") & Q(stage=S.STAGE_HOD)
    if roles.ROLE_PURCHASE in held:
        pending[roles.ROLE_PURCHASE] = _mine(user, "purchase") & Q(
            stage__in=[S.STAGE_PURCHASE, S.STAGE_RECTIFICATION])
    # Stage 3 is parallel: once one reviewer has decided, the request stays in
    # the stage for the other but has left the first one's queue.
    if roles.ROLE_IMPORT in held:
        pending[roles.ROLE_IMPORT] = (_mine(user, "import")
                                      & Q(stage=S.STAGE_PARALLEL)
                                      & _undecided(EPCGApproval.ROLE_IMPORT))
    if roles.ROLE_GST in held:
        pending[roles.ROLE_GST] = _mine(user, "gst") & (
            (Q(stage=S.STAGE_PARALLEL) & _undecided(EPCGApproval.ROLE_GST))
            | Q(stage=S.STAGE_GST_PART_I))
    return pending


def _queue_counts(user, held):
    """How many requests are waiting on this user, per stage.

    Counts are scoped to the person, not the department: a Purchase card
    reading "12" when only two of them are yours is worse than no number at
    all.
    """
    mine_hod = _mine(user, "hod")
    mine_purchase = _mine(user, "purchase")
    mine_import = _mine(user, "import")
    mine_gst = _mine(user, "gst")

    qs = EPCGRequest.objects.all()
    S = EPCGRequest

    def count(*args, **kwargs):
        return qs.filter(*args, **kwargs).count()

    counts = {}
    if roles.ROLE_PRODUCTION in held:
        counts["my_drafts"] = count(stage=S.STAGE_DRAFT, created_by=user.username)
        counts["my_part_a_rectification"] = count(
            stage=S.STAGE_PART_A_RECTIFICATION, created_by=user.username)
        counts["my_open"] = count(created_by=user.username).__sub__(
            count(created_by=user.username,
                  stage__in=[S.STAGE_COMPLETED, S.STAGE_REJECTED]))
    if roles.ROLE_HOD in held:
        counts["hod"] = count(mine_hod, stage=S.STAGE_HOD)
    if roles.ROLE_PURCHASE in held:
        counts["purchase"] = count(mine_purchase, stage=S.STAGE_PURCHASE)
        counts["rectification"] = count(mine_purchase, stage=S.STAGE_RECTIFICATION)
    if roles.ROLE_IMPORT in held:
        # Only the ones this person can actually act on — the rest of the
        # department's queue is readable but not theirs to clear.
        counts["import"] = count(mine_import, _undecided(EPCGApproval.ROLE_IMPORT),
                                 stage=S.STAGE_PARALLEL)
    if roles.ROLE_GST in held:
        counts["gst"] = count(mine_gst, _undecided(EPCGApproval.ROLE_GST),
                              stage=S.STAGE_PARALLEL)
        counts["part_i"] = count(mine_gst, stage=S.STAGE_GST_PART_I)
        # Part II is open work until every machine is imported and the
        # Installation Certificate is approved.
        counts["part_ii"] = (
            qs.filter(mine_gst, stage=S.STAGE_COMPLETED, part_i__isnull=False)
            .exclude(part_i__epcg_license_no="")
            .exclude(part_ii__import_status=EPCGPartII.IMPORT_COMPLETED,
                     part_ii__ic_approval_date__isnull=False)
            .count())
        # Part III is open work until the exports discharge the obligation.
        counts["part_iii"] = (
            qs.filter(mine_gst, stage=S.STAGE_COMPLETED, part_i__isnull=False)
            .exclude(part_i__epcg_license_no="")
            .exclude(part_iii__eo_status=EPCGPartIII.EO_FULFILLED)
            .count())
    if held:
        counts["all_open"] = qs.exclude(
            stage__in=[S.STAGE_COMPLETED, S.STAGE_REJECTED]).count()
        counts["completed"] = count(stage=S.STAGE_COMPLETED)
    return counts


def _submodules(user):
    """Every EPCG card, with the rule that decides who sees it.

    This is a work queue, not a menu: each card is one role's pending work and
    carries the count waiting on this person, so somebody signing in can tell
    at a glance whether anything needs them. A superuser holds every role
    (roles.roles_for returns the full set), so they see the lot — which is what
    makes this the one page an administrator can survey the module from.

    Declared as data rather than written out in the template because each card
    has to answer "may this user see it?", and a list of predicates is far
    easier to audit than the same conditions spread through markup.
    """
    held = roles.roles_for(user)
    is_staff = user.is_staff or user.is_superuser
    counts = _queue_counts(user, held)
    requests_url = reverse("epcg:requests")

    # The legacy single-screen port has its own, older pair of groups. They are
    # honoured so nobody who could use that screen yesterday loses the way in.
    legacy = (user.is_superuser
              or user.groups.filter(
                  name__in=("EPCG-Manager", "EPCG-Member")).exists())

    cards = [
        {
            "show": roles.can_create(user),
            "url": reverse("epcg:request_new"),
            "colour": "teal", "icon": "fa-file-circle-plus",
            "title": "New Request",
            "desc": "Raise a capital goods requirement, fill Part A and send "
                    "it to your HOD for approval.",
            "count": None, "cta": "Start a request",
        },
        {
            "show": roles.ROLE_PRODUCTION in held,
            "url": requests_url + "?stage=draft&mine=1&tab=pending",
            "colour": "slate", "icon": "fa-pen-to-square",
            "title": "My Drafts",
            "desc": "Part A still with you, not yet submitted to your HOD.",
            "count": counts.get("my_drafts"), "cta": "Open drafts",
        },
        {
            "show": roles.ROLE_PRODUCTION in held,
            "url": requests_url + "?stage=part_a_rectification&mine=1&tab=pending",
            "colour": "amber", "icon": "fa-rotate-left",
            "title": "Part A Rectification",
            "desc": "Sent back by your HOD or by Purchase with a remark. "
                    "Correct Part A and resubmit.",
            "count": counts.get("my_part_a_rectification"), "cta": "Open returned",
        },
        {
            "show": roles.ROLE_HOD in held,
            "url": requests_url + "?stage=hod&mine=1&tab=pending",
            "colour": "navy", "icon": "fa-user-tie",
            "title": "HOD Approvals",
            "desc": "Part A requests naming you as HOD. Approve to release "
                    "them to Purchase, send back, or reject.",
            "count": counts.get("hod"), "cta": "Review",
        },
        {
            "show": roles.ROLE_PRODUCTION in held,
            "url": requests_url,
            "colour": "blue", "icon": "fa-diagram-project",
            "title": "EPCG Requests",
            "desc": "Every request you can see, at any stage, with filters and "
                    "search.",
            "count": counts.get("all_open"), "cta": "Browse all",
        },
        {
            "show": roles.ROLE_PURCHASE in held,
            "url": requests_url + "?stage=purchase&mine=1&tab=pending",
            "colour": "purple", "icon": "fa-cart-shopping",
            "title": "Purchase — Part B & Documents",
            "desc": "Fill the purchase details, add the capital goods and "
                    "upload the PO, Catalog and PI PDFs.",
            "count": counts.get("purchase"), "cta": "Open my queue",
        },
        {
            "show": roles.ROLE_PURCHASE in held,
            "url": requests_url + "?stage=rectification&mine=1&tab=pending",
            "colour": "amber", "icon": "fa-rotate-left",
            "title": "Rectification",
            "desc": "Part B sent back by Import or GST with a remark. Correct "
                    "the details or re-upload, then submit again.",
            "count": counts.get("rectification"), "cta": "Open returned",
        },
        {
            "show": roles.ROLE_IMPORT in held,
            "url": requests_url + "?stage=parallel&mine=1&tab=pending",
            "colour": "navy", "icon": "fa-ship",
            "title": "Import Department Approvals",
            "desc": "Review Part A, Part B and the three PDFs, then approve, "
                    "reject or ask for rectification.",
            "count": counts.get("import"), "cta": "Review",
        },
        {
            "show": roles.ROLE_GST in held,
            "url": requests_url + "?stage=parallel&mine=1&tab=pending",
            "colour": "purple", "icon": "fa-file-circle-check",
            "title": "GST Approvals",
            "desc": "Same review as Import, plus their decision and the "
                    "override if you need it.",
            "count": counts.get("gst"), "cta": "Review",
        },
        {
            "show": roles.ROLE_GST in held,
            "url": reverse("epcg:part_i"),
            "colour": "amber", "icon": "fa-calculator",
            "title": "Part I Filing",
            "desc": "EPCG Part I register. Pick an approved Indent No.; Part A "
                    "and B fill in, and the duty and obligation are calculated "
                    "per machine.",
            "count": counts.get("part_i"), "cta": "File Part I",
        },
        {
            "show": bool(held & {roles.ROLE_GST, roles.ROLE_ADMIN}),
            "url": reverse("epcg:part_ii"),
            "colour": "teal", "icon": "fa-boxes-stacked",
            "title": "Part II — Imports & IC",
            "desc": "For issued licences: enter the invoice and Bill of Entry "
                    "per machine as goods arrive, and the Installation "
                    "Certificate.",
            "count": counts.get("part_ii"), "cta": "Open Part II",
        },
        {
            "show": bool(held & {roles.ROLE_GST, roles.ROLE_ADMIN}),
            "url": reverse("epcg:part_iii"),
            "colour": "purple", "icon": "fa-plane-departure",
            "title": "Part III — Export Obligation",
            "desc": "For issued licences: the actual duty saved, the export "
                    "shipping bills and BRCs against the obligation, and the "
                    "licence status.",
            "count": counts.get("part_iii"), "cta": "Open Part III",
        },
        {
            "show": bool(held & {roles.ROLE_GST, roles.ROLE_ADMIN}),
            "url": requests_url + "?stage=completed",
            "colour": "green", "icon": "fa-award",
            "title": "License Register",
            "desc": "Licences already registered, ready for BoE reconciliation "
                    "and export obligation tracking.",
            "count": counts.get("completed"), "cta": "View register",
        },
        {
            "show": legacy,
            "url": reverse("epcg:applications"),
            "colour": "slate", "icon": "fa-table-list",
            "title": "License Applications",
            "desc": "The full application sheet — Parts I to IV, duty "
                    "calculation and bank guarantee tracking.",
            "count": None, "cta": "Open sheet",
        },
        {
            "show": is_staff,
            "url": "/admin/epcg_license/epcgcompany/",
            "colour": "navy", "icon": "fa-building",
            "title": "Company Master",
            "desc": "Entities an EPCG request can be raised against.",
            "count": None, "cta": "Manage",
        },
        {
            "show": roles.ROLE_ADMIN in held,
            "url": reverse("epcg:port_master"),
            "colour": "teal", "icon": "fa-anchor",
            "title": "Ports Master",
            "desc": "Ports of import offered on the Part B form.",
            "count": None, "cta": "Manage",
        },
        {
            "show": roles.ROLE_ADMIN in held,
            "url": reverse("epcg:hsn_master"),
            "colour": "amber", "icon": "fa-percent",
            "title": "HSN Master",
            "desc": "BCD, SWS, IGST and EIDC rates per HSN code — for all "
                    "countries or one. Part I fills machine rates from it.",
            "count": None, "cta": "Manage",
        },
        {
            "show": roles.ROLE_ADMIN in held,
            "url": reverse("epcg:user_master"),
            "colour": "purple", "icon": "fa-users-gear",
            "title": "User Master",
            "desc": "Import Department and GST Team members. Production, "
                    "HOD and Purchase are assigned automatically.",
            "count": None, "cta": "Manage",
        },
        {
            "show": is_staff,
            "url": "/admin/epcg_license/epcgauditevent/",
            "colour": "red", "icon": "fa-clock-rotate-left",
            "title": "Audit Trail",
            "desc": "Read-only record of every stage change, field edit, "
                    "rectification and override.",
            "count": None, "cta": "Inspect",
        },
    ]
    return [c for c in cards if c["show"]]


def module_home(request):
    """EPCG front door. Anyone with any EPCG role gets in; the cards decide
    what they can actually reach."""
    if not request.user.is_authenticated:
        return redirect("/")

    held = roles.roles_for(request.user)
    if not roles.can_open_module(request.user):
        messages.error(request, "You do not have access to the EPCG module.")
        return redirect("/")

    cards = _submodules(request.user)
    counts = _queue_counts(request.user, held)

    # What is actually waiting on this person, across every role they hold.
    # Summed from the same per-card figures so the banner and the cards can
    # never disagree.
    waiting = sum(
        c["count"] or 0 for c in cards
        if c["title"] in ("Part A Rectification", "HOD Approvals",
                          "Purchase — Part B & Documents", "Rectification",
                          "Import Department Approvals", "GST Approvals",
                          "Part I Filing"))

    primary = roles.primary_role(request.user)
    others = [roles.ROLE_LABELS[r] for r in sorted(held) if r != primary]

    return render(request, "epcg_license/module_home.html", {
        "cards": cards,
        "counts": counts,
        "waiting": waiting,
        "epcg_roles": sorted(held),
        "primary_role": primary,
        "primary_role_label": roles.ROLE_LABELS.get(primary, "—"),
        "all_roles_label": ", ".join(others),
    })


# ═════════════════════════════════════════════════════════════════════════════
# SCREEN 1 — REQUESTS LIST
# ═════════════════════════════════════════════════════════════════════════════

@roles.epcg_require_role(*roles.ROLE_GROUPS)
@uses_components("data_table", "adv_filter", "master_page")
def request_list(request):
    """Every request this user is allowed to see, filtered.

    Visibility is applied in the database rather than by filtering a full list
    in Python — the permission rules map cleanly onto a queryset, and a list
    screen must not load rows it is only going to discard.
    """
    from django.db.models import Q

    user = request.user
    held = roles.roles_for(user)
    # part_i / part_ii / part_iii feed the stage pill and tracker of a
    # registered request; joined here so a page of rows is one query.
    qs = EPCGRequest.objects.select_related(
        "company", "purchase_assignee", "part_i", "part_ii", "part_iii")

    if roles.ROLE_ADMIN not in held:
        visible = Q(pk__in=[])
        if roles.ROLE_PRODUCTION in held:
            visible |= Q(created_by=user.username)
        if roles.ROLE_HOD in held:
            visible |= _mine(user, "hod") & ~Q(stage=EPCGRequest.STAGE_DRAFT)
        if roles.ROLE_PURCHASE in held:
            # Same rule as EPCGRequest.reached_purchase: nothing reaches Purchase
            # before the HOD has approved it once.
            released = Q(hod_approved_at__isnull=False) | ~Q(stage__in=[
                EPCGRequest.STAGE_DRAFT, EPCGRequest.STAGE_HOD,
                EPCGRequest.STAGE_PART_A_RECTIFICATION])
            visible |= _mine(user, "purchase") & released
        # Import and GST see what Purchase sent to them by name, once it has
        # reached Stage 3 — the same rule as roles.can_view.
        reached_parallel = Q(stage__in=[
            EPCGRequest.STAGE_PARALLEL, EPCGRequest.STAGE_RECTIFICATION,
            EPCGRequest.STAGE_GST_PART_I, EPCGRequest.STAGE_COMPLETED,
            EPCGRequest.STAGE_REJECTED,
        ])
        if roles.ROLE_IMPORT in held:
            visible |= _mine(user, "import") & reached_parallel
        if roles.ROLE_GST in held:
            visible |= _mine(user, "gst") & reached_parallel
        qs = qs.filter(visible)

    stage = request.GET.get("stage") or ""
    if stage:
        qs = qs.filter(stage=stage)

    if request.GET.get("mine") == "1":
        mine = Q(created_by=user.username)
        if user.email:
            for slot in ("hod", "purchase", "import", "gst"):
                mine |= Q(**{f"{slot}_assignee_email__iexact": user.email})
        qs = qs.filter(mine)

    date_from = request.GET.get("date_from")
    date_to = request.GET.get("date_to")
    if date_from:
        qs = qs.filter(created_at__date__gte=date_from)
    if date_to:
        qs = qs.filter(created_at__date__lte=date_to)

    search = (request.GET.get("q") or "").strip()
    if search:
        qs = qs.filter(Q(request_no__icontains=search)
                       | Q(indent_no__icontains=search)
                       | Q(pk__in=EPCGPurchaseOrder.objects
                           .filter(po_no__icontains=search)
                           .values("request_id")))

    # ── tabs ────────────────────────────────────────────────────────────────
    # Applied last, on top of the filters, so each tab's count is what that
    # tab would show with the filters as they are.
    my_queues = _pending_q(user, held)
    pending = Q(pk__in=[])
    for q in my_queues.values():
        pending |= q
    terminal = Q(stage__in=[EPCGRequest.STAGE_COMPLETED, EPCGRequest.STAGE_REJECTED])
    tab_filters = {
        "pending": pending,
        "progress": ~pending & ~terminal,
        "closed": terminal,
        "all": Q(),
    }
    tab_labels = [
        ("pending", "Pending my action", "fa-hourglass-half"),
        ("progress", "In progress", "fa-arrows-spin"),
        ("closed", "Completed / Rejected", "fa-flag-checkered"),
        ("all", "All", "fa-list"),
    ]
    if not my_queues:
        tab_labels = tab_labels[1:]
    # An approver lands on their queue. Production lands on everything they
    # raised, with the tracker showing where each one is; an admin has no
    # queue of their own. A stage link from a home card means "show me that
    # stage", so it opens on All rather than being narrowed twice.
    approver = bool(held & {roles.ROLE_HOD, roles.ROLE_PURCHASE,
                            roles.ROLE_IMPORT, roles.ROLE_GST})
    default_tab = "pending" if approver and not stage else "all"
    tab = request.GET.get("tab") or default_tab
    if tab not in {key for key, _, _ in tab_labels}:
        tab = default_tab

    tabs = []
    for key, label, icon in tab_labels:
        params = request.GET.copy()
        params["tab"] = key
        tabs.append({
            "key": key, "label": label, "icon": icon,
            "count": qs.filter(tab_filters[key]).count(),
            "url": "?" + params.urlencode(),
        })
    qs = qs.filter(tab_filters[tab])

    rows = list(qs[:500])
    # Sub-status is only meaningful while both reviewers are still deciding, so
    # it is computed for the rows on screen rather than stored on the model.
    for req in rows:
        req.sub_status = _sub_status(req)

    return render(request, "epcg_license/request_list.html", {
        "requests": rows,
        "tabs": tabs,
        "tab": tab,
        "stages": EPCGRequest.STAGE_CHOICES,
        "selected_stage": stage,
        "search": search,
        "mine": request.GET.get("mine") == "1",
        "date_from": date_from or "",
        "date_to": date_to or "",
        "can_create": roles.can_create(user),
        "epcg_roles": sorted(held),
        "primary_role": roles.primary_role(user),
    })


def _sub_status(req):
    """"Import: ✓ / GST: ⧗" for a request sitting in parallel approval."""
    if req.stage != EPCGRequest.STAGE_PARALLEL:
        return ""
    glyph = {
        "approved": "✓",
        "rejected": "✗",
        "rectification": "↩",
    }
    parts = []
    for role, label in (("import", "Import"), ("gst", "GST")):
        decision = req.latest_approval(role)
        parts.append(f"{label}: {glyph.get(decision.decision, '⧗') if decision else '⧗'}")
    return " / ".join(parts)


# ═════════════════════════════════════════════════════════════════════════════
# SCREEN 2 — STAGE 1, PRODUCTION (PART A)
# ═════════════════════════════════════════════════════════════════════════════

# Plain text fields on EPCGRequest that Part A owns, posted under their own name.
PART_A_TEXT = [
    "indent_no", "fg_consumed_in", "exported_by_self", "other_entity_name",
    "ce_usfda_available", "ce_usfda_expected", "expected_export_year",
    "production_remarks", "indent_raised_by", "production_incharge_name",
    "production_incharge_phone", "plant_head_name", "plant_head_phone",
]


@roles.epcg_require_role(roles.ROLE_PRODUCTION)
@uses_components("master_page", "modal")
def request_new(request):
    """Blank Stage 1 form. The row is created on first save, not on GET, so
    abandoning the screen does not litter the list with empty drafts."""
    return render(request, "epcg_license/request_form.html",
                  _form_context(request, None))


@roles.epcg_require_role(*roles.ROLE_GROUPS)
@uses_components("master_page", "modal")
def request_edit(request, pk):
    req = get_object_or_404(EPCGRequest, pk=pk)
    if not roles.can_view(request.user, req):
        messages.error(request, "You do not have access to that request.")
        return redirect("epcg:requests")

    # Only a Production draft opens in the Stage 1 editor; anything further
    # along belongs to the detail screen, which is built in the next stage of
    # this work.
    if not roles.can_edit_part_a(request.user, req):
        return redirect("epcg:detail", pk=req.pk)

    return render(request, "epcg_license/request_form.html",
                  _form_context(request, req))


def _machinery_seed(req):
    """Part A rows as plain dicts for the inline editor.

    Serialised through json_script in the template rather than assembled as
    JSON by hand there — a quote or an apostrophe in a machine description
    would otherwise break the page.
    """
    if not req:
        return []
    return [
        {
            "id": row.pk,
            "description": row.description,
            "application_function": row.application_function,
            "goods_produced": row.goods_produced,
            "material_code": row.material_code,
            "hsn_code": row.hsn_code,
            "goods_type": row.goods_type,
            "quantity": row.quantity,
            "plant_location": row.plant_location,
            "machine_used_for": row.machine_used_for,
        }
        for row in req.machinery.all()
    ]


def _form_context(request, req):
    return {
        "req": req,
        "companies": EPCGCompany.objects.filter(is_deleted=False),
        "machinery_seed": _machinery_seed(req),
        "applicant_name": applicant_name(request.user),
        "goods_types": EPCGMachineryRequirement.TYPE_CHOICES,
        "indent_date_max": workflow.indent_date_max(),
        "export_years": workflow.export_year_choices(),
        "export_years_labels": [y for y, _ in workflow.export_year_choices()],
        "purchase_people": assignees.search(roles.ROLE_PURCHASE),
        # The creator is left out: nobody approves their own Part A.
        "hod_people": [p for p in assignees.search(roles.ROLE_HOD)
                       if p["username"] != request.user.username],
        # What the HOD or Purchase asked to be fixed, shown above the form.
        "last_send_back": (req.last_part_a_send_back()
                           if req and req.stage == EPCGRequest.STAGE_PART_A_RECTIFICATION
                           else None),
        # There is no SAP connector on this platform; the button renders
        # disabled and says so rather than throwing when pressed. See
        # services/assignees.py and workflow.record_indent_source.
        "sap_available": False,
        "permissions": (roles.permissions_for(request.user, req) if req else {}),
    }


def applicant_name(user):
    """What "Indent Raised By" always says: the person filling Part A."""
    return (user.get_full_name() or user.username).strip()


def _apply_part_a(req, post):
    """Copy the posted Part A fields onto the instance. Does not save."""
    for field in PART_A_TEXT:
        setattr(req, field, (post.get(field) or "").strip())

    req.indent_date = parse_date(post.get("indent_date"))

    company_id = post.get("company")
    req.company = (EPCGCompany.objects.filter(pk=company_id).first()
                   if company_id else None)

    hod_email = (post.get("hod_assignee_email") or "").strip()
    req.hod_assignee_email = hod_email
    req.hod_assignee_name = (post.get("hod_assignee_name") or "").strip()
    req.hod_assignee = assignees.resolve(roles.ROLE_HOD, hod_email)

    email = (post.get("purchase_assignee_email") or "").strip()
    req.purchase_assignee_email = email
    req.purchase_assignee_name = (post.get("purchase_assignee_name") or "").strip()
    # Resolved server-side: the picker only offers valid people, but a
    # hand-posted address must not be able to assign work to someone who could
    # never open the request.
    req.purchase_assignee = assignees.resolve(roles.ROLE_PURCHASE, email)
    return req


def _replace_machinery(req, rows):
    """Rewrite the Part A rows to match what was posted.

    Replace rather than diff: the table is small, it is edited as a block, and
    a diff would have to carry row identity through the browser for no gain.
    Soft-deleted so the audit trail behind a submitted request stays readable.
    """
    existing = {row.pk: row for row in req.machinery.all()}
    seen = set()

    for index, row in enumerate(rows, start=1):
        pk = row.get("id")
        obj = existing.get(int(pk)) if str(pk or "").isdigit() else None
        if obj is None:
            obj = EPCGMachineryRequirement(request=req)
        obj.row_no = index
        obj.description = (row.get("description") or "").strip()
        obj.application_function = (row.get("application_function") or "").strip()
        obj.goods_produced = (row.get("goods_produced") or "").strip()
        obj.material_code = (row.get("material_code") or "").strip()
        obj.hsn_code = (row.get("hsn_code") or "").strip()
        obj.goods_type = (row.get("goods_type") or "").strip()
        qty = str(row.get("quantity") or "").strip()
        obj.quantity = int(qty) if qty.isdigit() and int(qty) > 0 else None
        obj.plant_location = (row.get("plant_location") or "").strip()
        obj.machine_used_for = (row.get("machine_used_for") or "").strip()
        obj.save()
        seen.add(obj.pk)

    for pk, obj in existing.items():
        if pk not in seen:
            obj.soft_delete(getattr(obj, "updated_by", None))


def _rows_from_post(post, field="machinery_json"):
    """Rows from an inline grid, which posts itself as one JSON field."""
    try:
        return json.loads(post.get(field) or "[]")
    except (TypeError, ValueError):
        return []


@require_POST
@roles.epcg_require_role(roles.ROLE_PRODUCTION)
def request_save(request, pk=None):
    """Save as Draft, or Submit to the HOD — one handler, one parse.

    Both buttons post the same form; splitting them into two handlers would
    mean two copies of the field mapping and an opportunity for them to drift.
    """
    action = request.POST.get("action") or "draft"
    creating = pk is None

    if creating:
        try:
            req = workflow.create_request(request.user)
        except workflow.WorkflowError as exc:
            messages.error(request, str(exc))
            return redirect("epcg:requests")
        before = None
    else:
        req = get_object_or_404(EPCGRequest, pk=pk)
        if not roles.can_edit_part_a(request.user, req):
            messages.error(request, "This request is no longer editable.")
            return redirect("epcg:detail", pk=req.pk)
        before = workflow._part_a_snapshot(req)

    indent_before = req.indent_no
    _apply_part_a(req, request.POST)
    # Defaults to the applicant; the PR upload fills in the SAP Requisitioner
    # and Production may correct it.
    req.indent_raised_by = req.indent_raised_by or applicant_name(request.user)
    req.save()
    _replace_machinery(req, _rows_from_post(request.POST))

    # Flag how the indent was captured, the first time one is entered. With no
    # SAP connector every indent is manual today, and the brief asks for that
    # to be visible rather than assumed.
    if req.indent_no and req.indent_no != indent_before:
        workflow.record_indent_source(
            req, request.user, EPCGRequest.INDENT_SOURCE_MANUAL)
        req.save(update_fields=["indent_source", "updated_at"])

    if action == "submit":
        try:
            workflow.submit_part_a(req, request.user)
        except workflow.WorkflowError as exc:
            # The draft is already saved, so nothing is lost — the user fixes
            # the listed problems and presses Submit again.
            messages.error(request, str(exc))
            return redirect("epcg:request_edit", pk=req.pk)
        messages.success(
            request,
            f"{req.request_no} submitted to {req.hod_assignee_email} "
            f"for HOD approval.")
        return redirect("epcg:requests")

    workflow.save_draft(req, request.user, before=before)
    messages.success(request, f"{req.request_no} saved as draft.")
    return redirect("epcg:request_edit", pk=req.pk)


# ═════════════════════════════════════════════════════════════════════════════
# PART A PDF
# ═════════════════════════════════════════════════════════════════════════════

@roles.epcg_require_role(*roles.ROLE_GROUPS)
def part_a_pdf(request, pk):
    """Part A as a PDF, rendered through the same engine the Visa letters use.

    xhtml2pdf rather than a headless browser, because that is what this
    platform already ships and depends on (visa_management.letter_renderer).
    """
    from xhtml2pdf import pisa

    req = get_object_or_404(EPCGRequest, pk=pk)
    if not roles.can_view(request.user, req):
        messages.error(request, "You do not have access to that request.")
        return redirect("epcg:requests")

    html = render_to_string("epcg_license/part_a_pdf.html", {
        "req": req,
        "machinery": req.machinery.all(),
    })

    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = (
        f'attachment; filename="EPCG_PartA_{req.request_no}.pdf"')
    result = pisa.CreatePDF(html, dest=response, encoding="utf-8")
    if result.err:
        messages.error(request, "Could not render the PDF.")
        return redirect("epcg:request_edit", pk=req.pk)
    return response


# ═════════════════════════════════════════════════════════════════════════════
# ASSIGNEE AUTOCOMPLETE
# ═════════════════════════════════════════════════════════════════════════════

@roles.epcg_api_require_role(*roles.ROLE_GROUPS)
def assignee_search(request):
    """Users who hold the requested EPCG role. See services/assignees.py for
    why this is the platform's own user table and not the Zoho directory."""
    role = request.GET.get("role") or roles.ROLE_PURCHASE
    if role not in roles.ROLE_GROUPS:
        return JsonResponse({"error": "Unknown role"}, status=400)
    results = assignees.search(role, request.GET.get("q", ""))
    if role == roles.ROLE_HOD:
        # Nobody approves their own Part A, so don't offer yourself.
        results = [p for p in results
                   if p["username"] != request.user.username]
    return JsonResponse({"results": results})


# ═════════════════════════════════════════════════════════════════════════════
# DETAIL  (stages 2-4 land here; this is the shell the next slice fills in)
# ═════════════════════════════════════════════════════════════════════════════

@roles.epcg_require_role(*roles.ROLE_GROUPS)
@uses_components("master_page", "modal")
def request_detail(request, pk):
    from django.db.models import Q

    req = get_object_or_404(
        EPCGRequest.objects.select_related("company"), pk=pk)
    if not roles.can_view(request.user, req):
        messages.error(request, "You do not have access to that request.")
        return redirect("epcg:requests")

    # A Production draft is still a Stage 1 form, not a read-only record.
    if roles.can_edit_part_a(request.user, req):
        return redirect("epcg:request_edit", pk=req.pk)

    perms = roles.permissions_for(request.user, req)

    doc_slots = _doc_slots(req)
    purchase_orders = list(req.purchase_orders.select_related("port"))

    # Each department's standing decision for THIS round. A decision from an
    # earlier round is history and must not read as the current position.
    import_decision = req.latest_approval(roles.ROLE_IMPORT)
    gst_decision = req.latest_approval(roles.ROLE_GST)

    # A GST approval on top of a negative Import decision is an override and
    # needs a reason. The template asks for one only when that is actually the
    # situation, so the field does not appear on an ordinary approval.
    needs_override = bool(
        import_decision
        and import_decision.decision != EPCGApproval.DECISION_APPROVED)

    # Part I exists from the moment Stage 4 opens. It is filled on its own
    # screen; this page shows where it stands and links there.
    part_i = getattr(req, "part_i", None)
    if part_i is not None:
        part_i.license_status = part_i.current_status
    part_ii = getattr(req, "part_ii", None)
    # Every member, not a first page: Purchase picks from the department list
    # the admin keeps in User Master, and cannot type anyone else.
    import_people = assignees.search(roles.ROLE_IMPORT, limit=None)
    gst_people = assignees.search(roles.ROLE_GST, limit=None)

    return render(request, "epcg_license/request_detail.html", {
        "req": req,
        "part_i": part_i,
        "part_ii": part_ii,
        "license_register": getattr(req, "license_register", None),
        "machinery": req.machinery.all(),
        "capital_goods": req.capital_goods.all(),
        "capital_goods_seed": _capital_goods_seed(req),
        "doc_slots": doc_slots,
        "superseded": req.documents.filter(is_current=False),
        "approvals": req.approvals.all(),
        "import_decision": import_decision,
        "gst_decision": gst_decision,
        "needs_override": needs_override,
        "last_rectification": req.approvals.filter(
            role__in=[EPCGApproval.ROLE_IMPORT, EPCGApproval.ROLE_GST],
            decision=EPCGApproval.DECISION_RECTIFICATION).first(),
        "hod_decision": req.latest_hod_approval(),
        "last_part_a_send_back": req.last_part_a_send_back(),
        "purchase_orders": purchase_orders,
        "purchase_orders_seed": _purchase_orders_seed(purchase_orders),
        "po_options": _po_options(purchase_orders) if perms.get(
            "can_edit_part_b") else None,
        # Every member, not a first page: Purchase picks from the department
        # list the admin keeps in User Master, and cannot type anyone else.
        "import_people": import_people,
        "gst_people": gst_people,
        "import_assignee_listed": _listed(import_people,
                                          req.import_assignee_email),
        "gst_assignee_listed": _listed(gst_people, req.gst_assignee_email),
        "max_upload_mb": EPCGDocument.MAX_BYTES // 1048576,
        "max_files_per_type": EPCGDocument.MAX_FILES_PER_TYPE,
        "audit_events": req.audit_events.all()[:200],
        "permissions": perms,
        "sub_status": _sub_status(req),
    })


# ═════════════════════════════════════════════════════════════════════════════
# SCREEN 3 — STAGE 2, PURCHASE (PART B)
# ═════════════════════════════════════════════════════════════════════════════

# Plain text fields on EPCGRequest that Part B owns. The POs are a grid of
# their own (EPCGPurchaseOrder), posted as purchase_orders_json.
PART_B_TEXT = [
    "applicant_raised_by", "purchase_head_name", "purchase_head_phone",
]

PO_TEXT = ("po_no", "pi_no", "supplier_name_address", "country")
PO_DATES = ("po_date", "pi_date", "expected_delivery_date")


def _purchase_orders_seed(orders):
    """The PO grid as plain dicts, for json_script."""
    return [
        {"id": po.pk,
         **{f: getattr(po, f) for f in PO_TEXT},
         **{f: _iso_date(getattr(po, f)) for f in PO_DATES},
         "port": po.port_id or ""}
        for po in orders
    ]


def _iso_date(value):
    return value.isoformat() if value else ""


def _listed(people, email):
    email = (email or "").strip().lower()
    return any(p["email"].lower() == email for p in people)


def _po_options(orders):
    """The grid's two dropdowns. Ports come live from the Port Master; a port
    a PO already holds stays listed even if it has since been retired, and so
    does a country typed before the list existed, so re-saving never drops
    either."""
    from django.db.models import Q

    held = [po.port_id for po in orders if po.port_id]
    ports = EPCGPort.all_objects.filter(
        Q(is_active=True, is_deleted=False) | Q(pk__in=held))
    return {
        "countries": countries.choices_for(*(po.country for po in orders)),
        "ports": [{"id": p.pk, "label": str(p),
                   "search": f"{p.category} {p.state}".strip()}
                  for p in ports.order_by("port_name")],
    }


def _capital_goods_seed(req):
    """Part B rows as plain dicts for the inline editor — same reason as Part A:
    hand-built JSON in a template breaks on the first apostrophe.

    Only what Purchase saved: the rows come from the POs (bulk upload or typed),
    not from Part A's machinery, whose descriptions and HSN are Production's
    and need not match what was ordered. With nothing saved the editor shows
    one empty row.
    """
    return [
        {
            "id": row.pk,
            "description": row.description,
            "material_code": row.material_code,
            "hsn_code": row.hsn_code,
            "quantity": str(row.quantity or ""),
            "uom": row.uom,
            "price_in_fc": str(row.price_in_fc or ""),
            "currency": row.currency,
            "total_value_in_fc": str(row.total_value_in_fc or ""),
        }
        for row in req.capital_goods.all()
    ]


def _apply_part_b(req, post):
    """Copy the posted Part B fields onto the instance. Does not save."""
    for field in PART_B_TEXT:
        setattr(req, field, (post.get(field) or "").strip())

    for role, prefix in ((roles.ROLE_IMPORT, "import"), (roles.ROLE_GST, "gst")):
        email = (post.get(f"{prefix}_assignee_email") or "").strip()
        setattr(req, f"{prefix}_assignee_email", email)
        setattr(req, f"{prefix}_assignee_name",
                (post.get(f"{prefix}_assignee_name") or "").strip())
        # Resolved server-side against the role's group, so a hand-posted
        # address cannot route a request to someone who could never open it.
        setattr(req, f"{prefix}_assignee", assignees.resolve(role, email))
    return req


def _replace_purchase_orders(req, rows):
    """Rewrite the PO grid to match what was posted.

    Rows with nothing typed are dropped rather than stored: the grid always
    shows one empty row to type into, and storing it would fail the submit
    check with a row Purchase never meant to add.
    """
    existing = {po.pk: po for po in req.purchase_orders.all()}
    seen = set()
    live_ports = None
    index = 0

    for row in rows:
        values = {f: str(row.get(f) or "").strip() for f in PO_TEXT}
        dates = {f: parse_date(row.get(f)) for f in PO_DATES}
        port_id = str(row.get("port") or "").strip()
        if not any(values.values()) and not any(dates.values()) and not port_id:
            continue

        pk = row.get("id")
        obj = existing.get(int(pk)) if str(pk or "").isdigit() else None
        if obj is None:
            obj = EPCGPurchaseOrder(request=req)
        index += 1
        obj.row_no = index
        for field, value in values.items():
            setattr(obj, field, value)
        for field, value in dates.items():
            setattr(obj, field, value)

        if not port_id.isdigit():
            obj.port = None
        elif int(port_id) != obj.port_id:
            # A new choice must be a live port; keeping the one already held
            # is fine even if it has since been retired from the Port Master.
            if live_ports is None:
                live_ports = set(EPCGPort.objects.filter(is_active=True)
                                 .values_list("pk", flat=True))
            obj.port_id = int(port_id) if int(port_id) in live_ports else None
        obj.save()
        seen.add(obj.pk)

    for pk, obj in existing.items():
        if pk not in seen:
            obj.soft_delete(getattr(obj, "updated_by", None))


def _replace_capital_goods(req, rows):
    """Rewrite the Part B rows to match what was posted.

    Total value is recomputed from quantity x price rather than trusted from
    the browser: it is the figure Part I sums the FOB from, and a hand-edited
    total would silently change the duty the licence is applied for.
    """
    existing = {row.pk: row for row in req.capital_goods.all()}
    seen = set()

    for index, row in enumerate(rows, start=1):
        pk = row.get("id")
        obj = existing.get(int(pk)) if str(pk or "").isdigit() else None
        if obj is None:
            obj = EPCGCapitalGood(request=req)
        obj.row_no = index
        obj.description = (row.get("description") or "").strip()
        obj.hsn_code = (row.get("hsn_code") or "").strip()
        obj.material_code = (row.get("material_code") or "").strip()[:60]
        obj.quantity = parse_decimal(row.get("quantity"))
        obj.uom = (row.get("uom") or "").strip()
        obj.price_in_fc = parse_decimal(row.get("price_in_fc"))
        obj.currency = (row.get("currency") or "").strip()
        qty = obj.quantity or Decimal("0")
        price = obj.price_in_fc or Decimal("0")
        obj.total_value_in_fc = qty * price
        obj.save()
        seen.add(obj.pk)

    for pk, obj in existing.items():
        if pk not in seen:
            obj.soft_delete(getattr(obj, "updated_by", None))


@require_POST
@roles.epcg_require_role(roles.ROLE_PURCHASE, roles.ROLE_ADMIN)
def part_b_save(request, pk):
    """Save as Draft, Send Part A back to Production, or Approve & Submit.

    One handler for all three, so the field mapping exists once and the three
    buttons cannot drift apart in what they persist.
    """
    req = get_object_or_404(EPCGRequest, pk=pk)
    if not roles.can_edit_part_b(request.user, req):
        messages.error(request, "You cannot edit this request.")
        return redirect("epcg:detail", pk=req.pk)

    action = request.POST.get("action") or "draft"

    # A send-back returns the request untouched — persisting a half-filled
    # Part B on the way out would leave edits behind that were never submitted.
    if action == "send_back":
        try:
            workflow.send_back_part_a(
                req, request.user, request.POST.get("remark", ""))
        except workflow.WorkflowError as exc:
            messages.error(request, str(exc))
            return redirect("epcg:detail", pk=req.pk)
        messages.success(
            request,
            f"Part A of {req.request_no} sent back to Production for "
            f"rectification.")
        return redirect("epcg:requests")

    before = workflow._part_b_snapshot(req)
    _apply_part_b(req, request.POST)
    req.save()
    _replace_purchase_orders(
        req, _rows_from_post(request.POST, "purchase_orders_json"))
    _replace_capital_goods(req, _rows_from_post(request.POST, "capital_goods_json"))

    if action == "submit":
        try:
            workflow.submit_to_parallel(req, request.user)
        except workflow.WorkflowError as exc:
            # The draft is saved, so nothing typed is lost — the user fixes the
            # listed problems and presses Approve again.
            messages.error(request, str(exc))
            return redirect("epcg:detail", pk=req.pk)
        messages.success(
            request,
            f"{req.request_no} sent to {req.import_assignee_email} and "
            f"{req.gst_assignee_email} for approval.")
        return redirect("epcg:requests")

    workflow.log_field_changes(
        req, request.user, before, workflow._part_b_snapshot(req))
    workflow.log(req, "draft_saved", request.user, "Part B draft saved")
    messages.success(request, "Part B saved as draft.")
    return redirect("epcg:detail", pk=req.pk)


# ── Part A purchase requisition upload ───────────────────────────────────────

@roles.epcg_require_role(roles.ROLE_PRODUCTION)
def pr_template(request):
    """The machinery upload template: the SAP PR dump's headings, unchanged."""
    indent = (request.GET.get("indent_no") or "").strip()
    name = f"EPCG_PR_Template_{indent or 'new'}".replace("/", "-")
    response = HttpResponse(
        pr_service.build_template(indent),
        content_type="application/vnd.openxmlformats-officedocument."
                     "spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="{name}.xlsx"'
    return response


@require_POST
@roles.epcg_api_require_role(roles.ROLE_PRODUCTION)
def pr_upload(request):
    """Preview a SAP purchase requisition dump for the Part A machinery grid.

    Nothing is saved and no request is needed, so a new, unsaved Part A can
    be filled from the dump. Confirm puts the ready rows in the grid; Save
    stores them like typed rows. `indent_no` is the form's current indent and
    `existing_material` the material codes already in the grid.
    """
    file_obj = request.FILES.get("file")
    if not file_obj:
        return JsonResponse({"success": False, "message": "No file uploaded."},
                            status=400)
    try:
        result = pr_service.parse_upload(
            file_obj, file_obj.name,
            indent_no=request.POST.get("indent_no", ""),
            existing_materials=request.POST.getlist("existing_material"))
    except pr_service.UploadError as exc:
        return JsonResponse({"success": False, "message": str(exc)}, status=400)
    return JsonResponse({"success": True, **result})


# ── PO bulk upload ───────────────────────────────────────────────────────────

@roles.epcg_require_role(roles.ROLE_PURCHASE, roles.ROLE_ADMIN)
def po_template(request, pk):
    """The PO upload template: the SAP PO report's headings, unchanged."""
    req = get_object_or_404(EPCGRequest, pk=pk)
    if not roles.can_edit_part_b(request.user, req):
        messages.error(request, "You cannot edit this request.")
        return redirect("epcg:detail", pk=req.pk)
    name = f"EPCG_PO_Template_{req.request_no}".replace("/", "-")
    response = HttpResponse(
        po_service.build_template(req),
        content_type="application/vnd.openxmlformats-officedocument."
                     "spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="{name}.xlsx"'
    return response


@require_POST
@roles.epcg_api_require_role(roles.ROLE_PURCHASE, roles.ROLE_ADMIN)
def po_upload(request, pk):
    """Preview a SAP PO export: every row with its status and reason, plus
    the POs and lines ready to add.

    Nothing is saved here. Purchase reviews the preview, Confirm adds the
    ready POs and lines to the grids on screen, and Save / Submit stores them
    like any typed row. `existing_po` lists the POs already in the grid.
    """
    req = get_object_or_404(EPCGRequest, pk=pk)
    if not roles.can_edit_part_b(request.user, req):
        return JsonResponse({"success": False,
                             "message": "You cannot edit this request."},
                            status=403)
    file_obj = request.FILES.get("file")
    if not file_obj:
        return JsonResponse({"success": False, "message": "No file uploaded."},
                            status=400)
    try:
        result = po_service.parse_upload(
            req, file_obj, file_obj.name,
            existing_pos=request.POST.getlist("existing_po"))
    except po_service.UploadError as exc:
        return JsonResponse({"success": False, "message": str(exc)}, status=400)
    return JsonResponse({"success": True, **result})


# ═════════════════════════════════════════════════════════════════════════════
# DOCUMENTS — the three mandatory Part B document types, one or more PDFs each
# ═════════════════════════════════════════════════════════════════════════════

def _doc_slots(req):
    """The current PDFs grouped by type, so the template can render a slot per
    required document type rather than only the ones that happen to exist."""
    current = {}
    for d in req.documents.filter(is_current=True).order_by("created_at"):
        current.setdefault(d.doc_type, []).append(d)
    return [
        {"key": key, "label": label, "docs": current.get(key, []),
         "can_add": len(current.get(key, [])) < EPCGDocument.MAX_FILES_PER_TYPE}
        for key, label in EPCGDocument.DOC_CHOICES
    ]


def _doc_reply(request, req, message, ok=True):
    """Answer an upload/delete.

    The detail page posts these with fetch() so a half-filled Part B above the
    documents card is not wiped by a reload; it gets the message and the
    re-rendered card back as JSON. A plain form post (no JS) still gets the
    flash message and a redirect.
    """
    if request.headers.get("x-requested-with") != "XMLHttpRequest":
        (messages.success if ok else messages.error)(request, message)
        return redirect("epcg:detail", pk=req.pk)
    html = render_to_string("epcg_license/_documents_card.html", {
        "req": req,
        "doc_slots": _doc_slots(req),
        "superseded": req.documents.filter(is_current=False),
        "permissions": roles.permissions_for(request.user, req),
        "max_upload_mb": EPCGDocument.MAX_BYTES // 1048576,
        "max_files_per_type": EPCGDocument.MAX_FILES_PER_TYPE,
    }, request=request)
    return JsonResponse({"ok": ok, "message": message, "html": html},
                        status=200 if ok else 400)


@require_POST
@roles.epcg_require_role(roles.ROLE_PURCHASE, roles.ROLE_ADMIN)
def document_upload(request, pk):
    """Add one or more PDFs to a document type, or replace a single one.

    With ``replace_id`` exactly one file is accepted and it supersedes that
    document only; without it the files are added alongside the ones already
    there. A replacement supersedes rather than deletes: an approver who
    rejected in round 1 must still be able to see the document they were
    looking at when they did.
    """
    req = get_object_or_404(EPCGRequest, pk=pk)
    if not roles.can_edit_part_b(request.user, req):
        return _doc_reply(request, req, "You cannot upload to this request.",
                          ok=False)

    doc_type = request.POST.get("doc_type")
    uploads = request.FILES.getlist("file")
    valid = dict(EPCGDocument.DOC_CHOICES)

    if doc_type not in valid:
        return _doc_reply(request, req, "Unknown document type.", ok=False)
    label = valid[doc_type]
    if not uploads:
        return _doc_reply(request, req, "No file was selected.", ok=False)

    replace_id = request.POST.get("replace_id") or ""
    target = None
    if replace_id:
        target = req.documents.filter(
            pk=replace_id if replace_id.isdigit() else 0,
            doc_type=doc_type, is_current=True).first()
        if target is None:
            return _doc_reply(
                request, req, f"That {label} file is no longer current.",
                ok=False)
        if len(uploads) != 1:
            return _doc_reply(
                request, req, "Choose a single PDF to replace a file.",
                ok=False)

    # Checked on the server as well as in the picker: the accept attribute is a
    # convenience, not a control, and these files are what a licence
    # application is filed on. The whole batch is refused if any one fails, so
    # a partial upload never has to be untangled.
    for upload in uploads:
        if not upload.name.lower().endswith(".pdf"):
            return _doc_reply(
                request, req, f"{label}: {upload.name} must be a PDF.",
                ok=False)
        if upload.size > EPCGDocument.MAX_BYTES:
            return _doc_reply(
                request, req,
                f"{label}: {upload.name} is {upload.size / 1048576:.1f} MB — "
                f"the limit is {EPCGDocument.MAX_BYTES // 1048576} MB.",
                ok=False)

    with transaction.atomic():
        existing = req.documents.filter(doc_type=doc_type, is_current=True).count()
        if target is None and existing + len(uploads) > EPCGDocument.MAX_FILES_PER_TYPE:
            return _doc_reply(
                request, req,
                f"{label} can hold at most {EPCGDocument.MAX_FILES_PER_TYPE} "
                f"files — {existing} already attached.",
                ok=False)

        if target is not None:
            target.is_current = False
            target.save(update_fields=["is_current", "updated_at"])

        for upload in uploads:
            EPCGDocument.objects.create(
                request=req,
                doc_type=doc_type,
                file=upload,
                original_name=upload.name,
                size_bytes=upload.size,
                rectification_round=req.rectification_round,
                is_current=True,
            )
            detail = {"doc_type": doc_type, "name": upload.name,
                      "size": upload.size}
            if target is not None:
                detail["replaced"] = target.original_name
            workflow.log(
                req,
                "document_replaced" if target else "document_uploaded",
                request.user,
                (f"{label}: {target.original_name} replaced by {upload.name}"
                 if target else f"{label}: {upload.name}"),
                detail=detail)

    if target is not None:
        message = f"{label} file replaced."
    elif len(uploads) == 1:
        message = f"{label} uploaded."
    else:
        message = f"{len(uploads)} {label} files uploaded."
    return _doc_reply(request, req, message)


@require_POST
@roles.epcg_require_role(roles.ROLE_PURCHASE, roles.ROLE_ADMIN)
def document_delete(request, pk, doc_id):
    req = get_object_or_404(EPCGRequest, pk=pk)
    if not roles.can_edit_part_b(request.user, req):
        return _doc_reply(
            request, req, "You cannot change this request's documents.",
            ok=False)

    doc = get_object_or_404(EPCGDocument, pk=doc_id, request=req,
                            is_current=True)
    doc.is_current = False
    doc.save(update_fields=["is_current", "updated_at"])
    workflow.log(req, "document_replaced", request.user,
                 f"{doc.get_doc_type_display()} removed: {doc.original_name}",
                 detail={"doc_type": doc.doc_type, "name": doc.original_name})
    return _doc_reply(
        request, req,
        f"{doc.get_doc_type_display()} file {doc.original_name} removed.")


# ═════════════════════════════════════════════════════════════════════════════
# STAGE 1b — HOD APPROVAL OF PART A
# ═════════════════════════════════════════════════════════════════════════════

@require_POST
@roles.epcg_require_role(roles.ROLE_HOD)
def hod_decision(request, pk):
    """HOD records Approve / Send back for rectification / Reject."""
    req = get_object_or_404(EPCGRequest, pk=pk)
    try:
        approval = workflow.record_hod_decision(
            req, request.user, request.POST.get("decision"),
            remark=request.POST.get("remark", ""))
    except workflow.WorkflowError as exc:
        messages.error(request, str(exc))
        return redirect("epcg:detail", pk=req.pk)

    req.refresh_from_db()
    messages.success(
        request,
        f"{approval.get_decision_display()} recorded for {req.request_no}. "
        f"It is now {req.stage_label.lower()}.")
    return redirect("epcg:requests")


# ═════════════════════════════════════════════════════════════════════════════
# SCREENS 4 & 5 — STAGE 3, PARALLEL APPROVAL
# ═════════════════════════════════════════════════════════════════════════════

@require_POST
@roles.epcg_require_role(roles.ROLE_IMPORT, roles.ROLE_GST)
def record_decision(request, pk):
    """Import or GST records Approve / Reject / Rectification.

    Which department is acting comes from the form, not from the user's groups:
    somebody who sits in both Import and GST has to say which hat they are
    wearing, and the service layer then checks they are that department's named
    assignee.
    """
    req = get_object_or_404(EPCGRequest, pk=pk)
    role = request.POST.get("role")
    decision = request.POST.get("decision")

    if role not in (roles.ROLE_IMPORT, roles.ROLE_GST):
        messages.error(request, "Unknown department.")
        return redirect("epcg:detail", pk=req.pk)
    if decision not in dict(EPCGApproval.DECISION_CHOICES):
        messages.error(request, "Unknown decision.")
        return redirect("epcg:detail", pk=req.pk)

    try:
        approval = workflow.record_decision(
            req, request.user, role, decision,
            remark=request.POST.get("remark", ""),
            override_reason=request.POST.get("override_reason", ""))
    except workflow.WorkflowError as exc:
        messages.error(request, str(exc))
        return redirect("epcg:detail", pk=req.pk)

    req.refresh_from_db()
    note = " (overriding the Import department)" if approval.is_override else ""
    messages.success(
        request,
        f"{approval.get_decision_display()} recorded for {req.request_no}"
        f"{note}. It is now {req.stage_label.lower()}.")
    return redirect("epcg:requests")


# Stage 4 — the GST team's Part I register — has its own screen in
# views_part_i.py: it is reached by Indent No. rather than from this page, and
# its per-machine grid has nothing in common with the stage 2-3 handlers here.
