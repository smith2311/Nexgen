"""
Global Service Procurement — web pages and file downloads
─────────────────────────────────────────────────────────────────────────────
Server-rendered shells, filled from views_api by the page's script — the same
split grocery_stock uses, so nothing about a column is stated twice.

The role rules are applied twice on purpose. Here, so a Coll. No. User never
reaches a dashboard URL and never renders a cards-and-charts template; and
again in views_api, so the data behind that template is refused as well.
Neither one is decoration: the page guard gives the user a clear message, and
the API guard is what actually protects the rows.
"""
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_safe

from ui.decorators import uses_components

from . import roles
from .columns import (
    CATEGORY_MASTER_COLUMNS,
    CHART_TYPES,
    CURRENCY_MASTER_COLUMNS,
    DOMESTIC_COLUMNS,
    DOMESTIC_DEFAULT_PANELS,
    DOMESTIC_DIMENSIONS,
    DOMESTIC_FILTERS,
    DOMESTIC_INPUT_COLUMNS,
    PANEL_LIMITS,
    PANEL_METRICS,
    PANEL_ORDERS,
    SUBSIDIARIES_COLUMNS,
    SUBSIDIARIES_DEFAULT_PANELS,
    SUBSIDIARIES_DIMENSIONS,
    SUBSIDIARIES_FILTERS,
    SUBSIDIARIES_INPUT_COLUMNS,
    USER_MASTER_COLUMNS,
    VENDOR_MASTER_COLUMNS,
)
from .lease import REGISTERS as LEASE_REGISTERS
from .lease_columns import LEASE_PANEL_METRICS
from .models import (
    GspCurrencyMaster,
    GspDomesticPurchase,
    GspModule,
    GspSubsidiariesAttachment,
    GspSubsidiariesPurchase,
    GspUserMaster,
)
from .services import uploads
from .services.excel import build_export, build_template
from .services.lease_import import build_lease_template
from .views_api import DOMESTIC_REQUIRED_FIELDS

MODULE_TITLE = "Global Service Procurement"
DOMESTIC_TITLE = "Domestic Purchase"
SUBSIDIARIES_TITLE = "Subsidiaries Purchase"
PURCHASE_HOME_URL = "gsp:purchase_home"
RECORDS_TEMPLATE = "global_service_procurement/records_page.html"

# Sample rows written into the downloadable templates. They exist so the
# expected date and number formats are unambiguous; every value round-trips
# through the upload validator unchanged.
USER_MASTER_SAMPLE = [
    {"name": "Anees Ali", "collective_number": "AA",
     "email_id": "anees.ali@merillife.com"},
    {"name": "Gautam Kaushal", "collective_number": "GK",
     "email_id": "gautam.kaushal@merillife.com"},
]

DOMESTIC_SAMPLE = [{
    "client": "Meril Life Sciences", "pr_no": "PR-100234", "pr_date": "01-04-2026",
    "received_on": "02-04-2026", "released_on": "04-04-2026", "coll_no": "HKP",
    "head": "Marketing", "amended_head": "Marketing", "product_service": "Service",
    "po_no": "PO-556677", "po_date": "10-04-2026", "month": "Apr-26",
    "vendor": "Bright Media Services Pvt Ltd",
    "short_text": "Annual conference AV setup", "order_qty": "1",
    "uom": "AU", "currency": "INR", "exch_rate": "1", "initial_rate": "250000",
    "initial_rate_inr": "250000", "negotiate_rate": "215000",
    "negotiate_rate_in_inr": "215000", "total_order_value": "215000",
    "total_order_value_inr": "215000", "saving_per_unit_inr": "35000",
    "total_saving_inr": "35000", "saving_in_percent": "14.00",
    "nego_by_purchase": "Yes", "potential_for_future": "Yes",
    "exact_comodity": "Event Management", "regularization": "No",
    "remark_1": "Three quotes obtained", "addl_remark": "",
    "nego_by": "Hetal Keyur Patel", "apprv_remark": "Approved",
}]

SUBSIDIARIES_SAMPLE = [{
    "sr_no": "1", "country": "Germany", "product_name": "Packaging Film",
    "po_no": "PO-889900", "po_date": "12-04-2026", "month": "Apr-26",
    "vendor": "Rhein Verpackung GmbH", "short_text": "Laminated film 120 micron",
    "order_qty": "5000", "uom": "MTR", "currency": "EUR", "exch_rate": "",
    "initial_rate": "1.20", "negotiate_rate": "1.05",
    "total_order_value": "5250",
}]

CURRENCY_MASTER_SAMPLE = [
    {"country": "United States", "currency": "US Dollar", "code": "USD"},
    {"country": "European Union", "currency": "Euro", "code": "EUR"},
    {"country": "India", "currency": "Indian Rupee", "code": "INR"},
]


def _nav(user):
    """
    Role flags every page in this module shares.

    ``coll_no`` is None for an admin on purpose — an administrator is not
    scoped to one Collective Number even if they happen to have a row in the
    User Master, and a template that showed one would be describing a
    restriction that is not being applied.
    """
    admin = roles.is_admin(user)
    return {
        "is_admin": admin,
        "coll_no": None if admin else roles.collective_number(user),
    }


# ═══════════════════════════════════════════════════════════════════════════
# Pages
# ═══════════════════════════════════════════════════════════════════════════

@require_safe
@login_required
def home(request):
    """
    Module landing page — the Logistics Performance landing page's layout.

    No @uses_components and no context: the template is the .lph-* card grid,
    which needs only its own stylesheet, exactly as
    logistics_performance.views.logistics_home does. It used to carry three
    COUNT(*) queries for a stats strip the Logistics layout does not have, so
    they went with it rather than being computed and thrown away.

    A Coll. No. User has exactly one screen in this module, so they are sent
    straight to it rather than shown a page with one card on it — that is the
    "land directly on a filtered data grid" step of the specification's login
    flow.
    """
    roles.require_module(request.user)
    if not roles.is_admin(request.user):
        return redirect("gsp:domestic_records")
    return render(request, "global_service_procurement/home.html", {})


# ── The two purchase groups ────────────────────────────────────────────────
#
# The module home shows three cards — Domestic Purchase, Subsidiaries Purchase
# and Lease Management — and each purchase card opens one of these: the
# register's dashboard, its records, and its masters, as a card grid of its
# own (the same .lph-* page Lease Management already uses).

PURCHASE_GROUPS = {
    GspModule.DOMESTIC: {
        "title": DOMESTIC_TITLE,
        "icon": "fas fa-building",
        "dashboard": "gsp:domestic_dashboard",
        "records": "gsp:domestic_records",
    },
    GspModule.SUBSIDIARIES: {
        "title": SUBSIDIARIES_TITLE,
        "icon": "fas fa-earth-asia",
        "dashboard": "gsp:subsidiaries_dashboard",
        "records": "gsp:subsidiaries_records",
    },
}


def _group(module):
    group = PURCHASE_GROUPS.get(module)
    if group is None:
        raise Http404("No such purchase register.")
    return group


@login_required
@uses_components("master_page")
def purchase_home(request, module):
    """Dashboard, Vendor Master, Category Master, User Master, Records and
    Create Vendor for one purchase register."""
    roles.require_admin(request.user)
    group = _group(module)
    return render(request, "global_service_procurement/purchase_home.html", {
        "module": module,
        "group": group,
        "dashboard_url": reverse(group["dashboard"]),
        "records_url": reverse(group["records"]),
        "vendors_url": reverse("gsp:vendor_master", args=[module]),
        # Category Heads belong to the Domestic sheet only — Subsidiaries has
        # no Category Head column, so it has no Category Master either.
        "categories_url": (reverse("gsp:category_master", args=[module])
                           if module == GspModule.DOMESTIC else ""),
        "users_url": reverse("gsp:user_master"),
        # Only the Subsidiaries sheet is in foreign currencies.
        "currencies_url": (reverse("gsp:currency_master")
                           if module == GspModule.SUBSIDIARIES else ""),
    })


MASTER_KINDS = {
    "vendor": {
        "title": "Vendor Master",
        "noun": "Vendor",
        "icon": "fas fa-truck-field",
        "columns": VENDOR_MASTER_COLUMNS,
        "api": "gsp:vendors-list",
        "search": "Search vendor name, code, GSTIN, contact or city…",
        "seed_note": "Add every vendor name already in the register's records.",
    },
    "category": {
        "title": "Category Master",
        "noun": "Category Head",
        "icon": "fas fa-tags",
        "columns": CATEGORY_MASTER_COLUMNS,
        "api": "gsp:categories-list",
        "search": "Search Category Head…",
        "seed_note": "Add every Category Head already in the register's records.",
    },
}


def _module_master(request, module, kind):
    roles.require_admin(request.user)
    group = _group(module)
    spec = MASTER_KINDS[kind]
    return render(request, "global_service_procurement/module_master.html", {
        "module": module,
        "group": group,
        "kind": kind,
        "spec": spec,
        "columns": spec["columns"],
        "api_url": reverse(spec["api"]),
        "back_url": reverse(PURCHASE_HOME_URL, args=[module]),
        # Category Heads exist only on the Domestic sheet; on Subsidiaries the
        # list is kept, but there is no column to fill it from.
        "can_seed": kind == "vendor" or module == GspModule.DOMESTIC,
        **_nav(request.user),
    })


# "data_table" is what styles the form grid, inputs and labels inside the
# modal (form-grid / form-field / form-input) — without it the Add card
# renders as bare, unspaced inputs. Same set as the User Master.
@login_required
@uses_components("data_table", "modal", "master_page")
def vendor_master(request, module):
    return _module_master(request, module, "vendor")


@login_required
@uses_components("data_table", "modal", "master_page")
def category_master(request, module):
    if module != GspModule.DOMESTIC:
        raise Http404("Subsidiaries Purchase has no Category Master.")
    return _module_master(request, module, "category")


@login_required
@uses_components("data_table", "adv_filter", "modal", "master_page")
def user_master(request):
    """User ↔ Collective Number mapping: grid, add/edit/delete, bulk upload."""
    roles.require_admin(request.user)
    return render(request, "global_service_procurement/user_master.html", {
        "columns": USER_MASTER_COLUMNS,
        "can_write": True,
        **_nav(request.user),
    })


@login_required
@uses_components("data_table", "adv_filter", "modal", "master_page")
def currency_master(request):
    """Country, Currency and Code — the currencies a Subsidiaries Purchase
    row may be in: grid, add/edit/delete, bulk upload."""
    roles.require_admin(request.user)
    return render(request, "global_service_procurement/currency_master.html", {
        "columns": CURRENCY_MASTER_COLUMNS,
        "api_url": reverse("gsp:currencies-list"),
        "back_url": reverse(PURCHASE_HOME_URL, args=[GspModule.SUBSIDIARIES]),
        **_nav(request.user),
    })


def _panel_context(dimensions, defaults):
    """
    Everything a dashboard's panel builder needs to describe itself.

    All of it comes from columns.py, which is also what the panel endpoint
    validates against — so a dimension offered by a dropdown here cannot be
    one the server refuses, and "Top 10" in a control cannot mean something
    else in a query.
    """
    return {
        "dimensions": dimensions,
        "chart_types": CHART_TYPES,
        "panel_metrics": PANEL_METRICS,
        "panel_orders": PANEL_ORDERS,
        # None is the "all groups" choice and JSON-encodes as null, which the
        # script reads back as "no cap".
        "panel_limits": PANEL_LIMITS,
        "default_panels": defaults,
    }


@login_required
# "modal" is not decoration: the per-panel settings card is the shared
# lmodal- component, and without it declared the card has no stylesheet and
# never becomes visible.
@uses_components("data_table", "modal", "master_page")
def domestic_dashboard(request):
    """Cards and charts for Domestic Purchase — administrators only."""
    roles.require_admin(request.user)
    return render(request, "global_service_procurement/domestic_dashboard.html", {
        "filters": DOMESTIC_FILTERS,
        **_panel_context(DOMESTIC_DIMENSIONS, DOMESTIC_DEFAULT_PANELS),
        **_nav(request.user),
    })


def _combos(url_name, fields):
    """``{field: url}`` for the Add/Edit modal's searchable dropdowns."""
    base = reverse(url_name)
    return {field: "{}?field={}".format(base, field) for field in fields}


@login_required
@uses_components("data_table", "adv_filter", "modal", "master_page")
def domestic_records(request):
    """
    The Domestic Purchase register.

    One template — records_page.html — serves both roles and both sheets,
    because the difference between them is data, not layout. What the grid is
    allowed to contain is settled server-side by roles.scope_domestic_queryset
    before the page is even rendered; ``editable_fields`` only decides which
    cells are drawn as inputs, and the save endpoint enforces it again.
    """
    roles.require_module(request.user)
    is_admin = roles.is_admin(request.user)
    editable = sorted(
        roles.editable_fields(request.user)
        or [c["field"] for c in DOMESTIC_INPUT_COLUMNS])

    return render(request, RECORDS_TEMPLATE, {
        "spec": {
            "title": "Domestic Purchase Records",
            "icon": "fas fa-table-list",
            "subtitle": ("The full purchase register — every column of the "
                         "Domestic Purchase sheet. Use Edit on a row to "
                         "correct it."
                         if is_admin else
                         "The purchase records assigned to your Collective Number."),
            "noun": DOMESTIC_TITLE,
            "sheet_name": DOMESTIC_TITLE,
            "search_placeholder": "Search PR No., PO No., vendor, short text…",
            "empty_message": ("No records yet — upload the Domestic Purchase sheet."
                              if is_admin else
                              "No records are assigned to your Collective Number yet."),
            "rows_url": reverse("gsp:domestic_rows"),
            "filters_url": reverse("gsp:domestic_filters"),
            "save_url": reverse("gsp:domestic_save"),
            "create_url": reverse("gsp:domestic_create"),
            "bulk_delete_url": reverse("gsp:domestic_bulk_delete"),
            "upload_url": reverse("gsp:domestic_upload"),
            "confirm_url": reverse("gsp:domestic_upload_confirm"),
            "cancel_url": reverse("gsp:domestic_upload_cancel"),
            "template_url": reverse("gsp:domestic_template"),
            "export_url": reverse("gsp:domestic_export"),
            "dashboard_url": reverse("gsp:domestic_dashboard"),
            # The Coll. No. master, for the dropdown that replaces the
            # free-text Coll. No. cell. Subsidiaries leaves this out and the
            # script falls back to a plain input, which is right: that sheet
            # has no Coll. No. column.
            "coll_options_url": reverse("gsp:coll_options"),
            "back_url": reverse(PURCHASE_HOME_URL, args=[GspModule.DOMESTIC]),
            "back_label": DOMESTIC_TITLE,
            # Compact rows, as on Subsidiaries.
            "page_class": "gsp-compact",
        },
        # Suggestions offered while typing these fields in the Add/Edit modal,
        # from the register's own masters.
        "datalists": {
            "amended_head": reverse("gsp:categories-list") + "?module=domestic&all=1",
        },
        # Searchable dropdowns on the Add/Edit modal — see
        # services/pick_lists.py.
        "combos": _combos("gsp:domestic_options", ("uom", "vendor")),
        # The Subsidiaries layout: Edit at the end of each row (frozen to the
        # right edge), a Table / Card switch above the register, and no
        # running row number beside each record.
        "row_tail": True,
        "card_view": True,
        "row_numbers": False,
        "columns": DOMESTIC_COLUMNS,
        "filters": DOMESTIC_FILTERS,
        "editable_fields": editable,
        # What the upload will not import without, straight from the spec that
        # enforces it — the upload tab's column reference marks these
        # "Required", and the badge cannot drift from the validator.
        "required_fields": DOMESTIC_REQUIRED_FIELDS,
        # Rendered as a dropdown of Collective Numbers rather than a text box,
        # in the grid and in the Add/Edit modal alike. The same rule the
        # upload enforces, applied where the value is typed instead of only
        # where it is imported.
        "coll_field": "coll_no",
        # Shown in the upload preview grid — the columns that identify a row.
        "preview_fields": ["client", "pr_no", "coll_no", "vendor", "po_no"],
        "can_edit": True,
        "can_upload": is_admin,
        # Adding a row is an administrator's action on both registers. A Coll.
        # No. User may reassign the Coll. No. on rows already theirs, which is
        # not the same permission as inventing one — see DomesticCreateView.
        "can_create": is_admin,
        # Nor is removing one. The tick column, the row numbers and the delete
        # bar are all drawn off this flag; the endpoint refuses them anyway.
        "can_delete": is_admin,
        # Both roles edit through the row's Edit button now — a Buyer may
        # write every column of their own rows, so the always-on single
        # Coll. No. input no longer fits what they do.
        "always_edit": False,
        "show_dashboard_link": is_admin,
        "scope_coll_no": None if is_admin else roles.collective_number(request.user),
        "is_admin": is_admin,
    })


@login_required
@uses_components("data_table", "modal", "master_page")
def subsidiaries_dashboard(request):
    roles.require_admin(request.user)
    return render(request,
                  "global_service_procurement/subsidiaries_dashboard.html", {
                      "filters": SUBSIDIARIES_FILTERS,
                      **_panel_context(SUBSIDIARIES_DIMENSIONS,
                                       SUBSIDIARIES_DEFAULT_PANELS),
                      **_nav(request.user),
                  })


@login_required
@uses_components("data_table", "adv_filter", "modal", "master_page")
def subsidiaries_records(request):
    """
    The Subsidiaries Purchase register — the same screen as Domestic, with a
    different column list.

    Administrators only, and every column is editable through the row edit
    modal: there is no per-user ownership on this sheet, so there is no
    narrower scope to apply and no field to withhold. Corrections used to
    mean re-uploading the row — and since this upload has no natural key,
    that stored the sheet twice rather than updating it.
    """
    roles.require_admin(request.user)
    return render(request, RECORDS_TEMPLATE, {
        "spec": {
            "title": "Subsidiaries Purchase Records",
            "icon": "fas fa-table-list",
            "subtitle": "The full purchase register — every column of the "
                        "Subsidiaries Purchase sheet. Use Edit on a row to "
                        "correct it.",
            "noun": SUBSIDIARIES_TITLE,
            "sheet_name": SUBSIDIARIES_TITLE,
            "search_placeholder": "Search country, product, PO No., vendor…",
            "empty_message": "No records yet — upload the Subsidiaries Purchase sheet.",
            "rows_url": reverse("gsp:subsidiaries_rows"),
            "filters_url": reverse("gsp:subsidiaries_filters"),
            "save_url": reverse("gsp:subsidiaries_save"),
            "create_url": reverse("gsp:subsidiaries_create"),
            "bulk_delete_url": reverse("gsp:subsidiaries_bulk_delete"),
            "upload_url": reverse("gsp:subsidiaries_upload"),
            "confirm_url": reverse("gsp:subsidiaries_upload_confirm"),
            "cancel_url": reverse("gsp:subsidiaries_upload_cancel"),
            "template_url": reverse("gsp:subsidiaries_template"),
            "export_url": reverse("gsp:subsidiaries_export"),
            "dashboard_url": reverse("gsp:subsidiaries_dashboard"),
            "back_url": reverse(PURCHASE_HOME_URL, args=[GspModule.SUBSIDIARIES]),
            "back_label": SUBSIDIARIES_TITLE,
            # Multiple attachments on the Add/Edit modal, as on the PR
            # Tracker's Assign screen. "0" is replaced by the row id.
            "attach_url": reverse("gsp:subsidiaries_attach", args=[0]),
            "attach_delete_url": reverse("gsp:subsidiaries_attach_delete", args=[0]),
            # The Add/Edit card fetches the PO Date's rate as soon as the
            # Currency and PO Date are both filled in, and works out the INR
            # columns live — see services/subsidiaries_pricing.py.
            "fx_url": reverse("gsp:exchange_rate"),
            "page_class": "gsp-compact",
        },
        # Searchable dropdowns on the Add/Edit modal — see
        # services/pick_lists.py.
        "combos": _combos("gsp:subsidiaries_options", ("country", "uom", "vendor")),
        # Currency is a dropdown of the Currency Master, not free text.
        "selects": {
            "currency": reverse("gsp:currencies-list") + "?all=1",
        },
        # Compact rows, Documents and Edit at the end of each row, and a
        # Table / Card switch above the register.
        "row_tail": True,
        "card_view": True,
        # Sr No. already numbers each row; a second running number beside it
        # only invited the two to be confused.
        "row_numbers": False,
        "attachments": True,
        "columns": SUBSIDIARIES_COLUMNS,
        "filters": SUBSIDIARIES_FILTERS,
        # The derived INR and saving columns are shown read-only on the card.
        "editable_fields": [c["field"] for c in SUBSIDIARIES_INPUT_COLUMNS],
        # Nothing on this sheet is compulsory and it carries no Coll. No.
        # column — the Coll. No. rules are the Domestic register's alone.
        "required_fields": [],
        "coll_field": "",
        "preview_fields": ["sr_no", "country", "product_name", "po_no", "vendor"],
        "can_edit": True,
        "can_upload": True,
        "can_create": True,
        "can_delete": True,
        "always_edit": False,
        "show_dashboard_link": True,
        "scope_coll_no": None,
        "is_admin": True,
    })


# ═══════════════════════════════════════════════════════════════════════════
# Downloads
#
# Plain Django views rather than DRF ones: these return a binary workbook, and
# DRF's content negotiation has nothing useful to add to that. Both the blank
# template and the export are written from the same columns.py list, so the
# file a user uploads always carries the headers the validator expects.
# ═══════════════════════════════════════════════════════════════════════════

@require_safe
@login_required
def user_master_template(request):
    roles.require_admin(request.user)
    return build_template(USER_MASTER_COLUMNS, "User Master",
                          "gsp_user_master_template.xlsx", USER_MASTER_SAMPLE)


@require_safe
@login_required
def domestic_template(request):
    roles.require_admin(request.user)
    # Only what a person fills in — Total Order Value and the INR and saving
    # columns are worked out on import.
    return build_template(DOMESTIC_INPUT_COLUMNS, DOMESTIC_TITLE,
                          "gsp_domestic_purchase_template.xlsx", DOMESTIC_SAMPLE)


@require_safe
@login_required
def subsidiaries_template(request):
    roles.require_admin(request.user)
    # Only what a person fills in — the INR and saving columns are worked
    # out on import, so asking for them would only invite figures that get
    # replaced.
    return build_template(SUBSIDIARIES_INPUT_COLUMNS, SUBSIDIARIES_TITLE,
                          "gsp_subsidiaries_purchase_template.xlsx",
                          SUBSIDIARIES_SAMPLE)


@require_safe
@login_required
def currency_master_template(request):
    roles.require_admin(request.user)
    return build_template(CURRENCY_MASTER_COLUMNS, "Currency Master",
                          "gsp_currency_master_template.xlsx",
                          CURRENCY_MASTER_SAMPLE)


@require_safe
@login_required
def currency_master_export(request):
    roles.require_admin(request.user)
    rows = GspCurrencyMaster.objects.values(
        *[c["field"] for c in CURRENCY_MASTER_COLUMNS])
    return build_export(CURRENCY_MASTER_COLUMNS, rows, "Currency Master",
                        "gsp_currency_master.xlsx")


@require_safe
@login_required
def user_master_export(request):
    roles.require_admin(request.user)
    rows = GspUserMaster.objects.values(*[c["field"] for c in USER_MASTER_COLUMNS])
    return build_export(USER_MASTER_COLUMNS, rows, "User Master",
                        "gsp_user_master.xlsx")


@require_safe
@login_required
def domestic_export(request):
    """
    Export what the caller can see, not what the table holds.

    Same scoping function as the grid, so an export is never a way around the
    Coll. No. restriction.
    """
    roles.require_module(request.user)
    queryset = roles.scope_domestic_queryset(
        GspDomesticPurchase.objects.all(), request.user)
    rows = queryset.values(*[c["field"] for c in DOMESTIC_COLUMNS]).iterator(
        chunk_size=2000)
    return build_export(DOMESTIC_COLUMNS, rows, DOMESTIC_TITLE,
                        "gsp_domestic_purchase.xlsx")


@require_safe
@login_required
def subsidiaries_export(request):
    roles.require_admin(request.user)
    rows = GspSubsidiariesPurchase.objects.values(
        *[c["field"] for c in SUBSIDIARIES_COLUMNS]).iterator(chunk_size=2000)
    return build_export(SUBSIDIARIES_COLUMNS, rows, SUBSIDIARIES_TITLE,
                        "gsp_subsidiaries_purchase.xlsx")


# ── Subsidiaries attachments ────────────────────────────────────────────────

@require_safe
@login_required
def subsidiaries_attachment(request, pk):
    """Download one attachment. Behind the login, never a bare MEDIA path."""
    roles.require_admin(request.user)
    return _serve_attachment(pk, inline=False)


@require_safe
@login_required
def subsidiaries_attachment_preview(request, pk):
    """Serve one attachment for reading in place, when a browser can draw it."""
    roles.require_admin(request.user)
    return _serve_attachment(pk, inline=True)


def _serve_attachment(pk, inline):
    """
    The PR Tracker's _serve_document, for this module's attachments.

    The type is pinned to the extension (never the uploader's claim) and
    sent with nosniff; an inline response also gets SAMEORIGIN, because the
    site sends X-Frame-Options: DENY and the preview is an iframe.
    """
    attachment = get_object_or_404(GspSubsidiariesAttachment, pk=pk)
    try:
        handle = attachment.file.open("rb")
    except (FileNotFoundError, ValueError):
        raise Http404("That attachment is no longer on the server.")

    preview_type = attachment.preview_type
    show_inline = inline and preview_type is not None
    response = FileResponse(
        handle,
        as_attachment=not show_inline,
        filename=attachment.original_name,
        content_type=preview_type if show_inline else "application/octet-stream",
    )
    response["X-Content-Type-Options"] = "nosniff"
    if show_inline:
        response["X-Frame-Options"] = "SAMEORIGIN"
        response["Content-Security-Policy"] = "frame-ancestors 'self'"
    return response


# ── Upload report: the rows an upload did not import, with why ─────────────

STATUS_LABELS = {
    "error": "Rejected",
    "duplicate": "Duplicate",
    "review": "Needs correction",
    "skipped": "Not corrected",
}


@require_safe
@login_required
def upload_report(request, token):
    """
    The skipped rows of one upload as Excel — Row, Status and Remark first,
    then the sheet's own columns.

    Only a token this session uploaded is served (uploads.report checks),
    so the link cannot be used to read someone else's file.
    """
    roles.require_admin(request.user)
    stored = uploads.report(request, token)
    if stored is None:
        raise Http404("That upload report has expired — upload the file again.")

    columns = (
        [{"header": "Row in file", "field": "_row", "width": 12},
         {"header": "Status", "field": "_status", "width": 18},
         {"header": "Remark", "field": "_remark", "width": 60}]
        + [{"header": c["header"], "field": c["field"], "width": 18}
           for c in stored["columns"]]
    )
    records = []
    for row in stored["rows"]:
        record = dict(row.get("values") or {})
        record["_row"] = row.get("row")
        record["_status"] = STATUS_LABELS.get(row.get("status"), row.get("status"))
        record["_remark"] = row.get("message") or ""
        records.append(record)
    return build_export(columns, records, "Skipped rows",
                        "gsp_upload_skipped_rows.xlsx")


# ═══════════════════════════════════════════════════════════════════════════
# Lease Management — ORIX and MIZZO
#
# Administrators only, like Subsidiaries Purchase. Each view takes the
# register's key from urls.py and reads everything else off lease.REGISTERS,
# so the two lessors are the same screens with a different description.
# ═══════════════════════════════════════════════════════════════════════════

def _lease(key):
    register = LEASE_REGISTERS.get(key)
    if register is None:
        raise Http404("No such lease register.")
    return register


@login_required
# master_page for the back link's .lp-back style only; the cards are lp_home.css.
@uses_components("master_page")
def lease_home(request):
    """The Lease Management group: one pair of cards per lessor."""
    roles.require_admin(request.user)
    return render(request, "global_service_procurement/lease_home.html", {
        "registers": list(LEASE_REGISTERS.values()),
    })


@login_required
@uses_components("data_table", "modal", "master_page")
def lease_dashboard(request, key):
    """Cards, lifecycle strip and charts for one lease register."""
    roles.require_admin(request.user)
    reg = _lease(key)
    context = _panel_context(reg.dimensions, reg.default_panels)
    context["panel_metrics"] = LEASE_PANEL_METRICS
    return render(request, "global_service_procurement/lease_dashboard.html", {
        "register": reg,
        "filters": reg.filters,
        "extra_cards": reg.cards,
        "urls": {
            "cards": reverse("gsp:{}_cards".format(key)),
            "panel": reverse("gsp:{}_panel".format(key)),
            "filters": reverse("gsp:{}_filters".format(key)),
            "records": reverse("gsp:{}_records".format(key)),
        },
        **context,
        **_nav(request.user),
    })


@login_required
@uses_components("data_table", "adv_filter", "modal", "master_page")
def lease_records(request, key):
    """
    One lease register — the same records screen as the purchase registers.

    Every column is editable through the row edit modal, and the upload
    upserts on the register's key, so the duplicate-upload warning the
    purchase registers carry does not apply here.
    """
    roles.require_admin(request.user)
    reg = _lease(key)

    def url(name):
        return reverse("gsp:{}_{}".format(key, name))

    return render(request, RECORDS_TEMPLATE, {
        "spec": {
            "title": "{} Records".format(reg.title),
            "icon": reg.icon,
            "subtitle": "Every column of the {} sheet, headers exactly as the "
                        "source workbook spells them. Use Edit on a row to "
                        "correct it.".format(reg.title),
            "noun": reg.title,
            "sheet_name": "any sheet whose name contains {}".format(reg.sheet_hint),
            "search_placeholder": "Search {}…".format(", ".join(
                c["header"].strip() for c in reg.columns
                if c["field"] in reg.search_fields[:4])),
            "empty_message": "No records yet — upload the {} workbook.".format(
                reg.title),
            "rows_url": url("rows"),
            "filters_url": url("filters"),
            "save_url": url("save"),
            "create_url": url("create"),
            "bulk_delete_url": url("bulk_delete"),
            "upload_url": url("upload"),
            "confirm_url": url("upload_confirm"),
            "cancel_url": url("upload_cancel"),
            "template_url": url("template"),
            "export_url": url("export"),
            "dashboard_url": url("dashboard"),
            "back_url": reverse("gsp:lease_home"),
            "back_label": "Lease Management",
            "page_class": "gsp-lease",
            "lease_upload": True,
            "key_text": " + ".join(reg.key_headers),
            "sheet_hint": reg.sheet_hint,
        },
        # The lease additions to the shared records page: the summary tiles
        # (the dashboard's own card list), the lifecycle stages behind the
        # per-row Stage column, and the register's colour for the header.
        "lease": True,
        "lease_tone": reg.tone,
        "extra_cards": reg.cards,
        "stages": reg.stages,
        "columns": reg.columns,
        "filters": reg.filters,
        "editable_fields": reg.fields,
        "required_fields": [],
        "coll_field": "",
        "preview_fields": reg.preview_fields,
        "can_edit": True,
        "can_upload": True,
        "can_create": True,
        "can_delete": True,
        "always_edit": False,
        "show_dashboard_link": True,
        "scope_coll_no": None,
        "is_admin": True,
    })


@login_required
def lease_template(request, key):
    roles.require_admin(request.user)
    reg = _lease(key)
    return build_lease_template(reg.columns, reg.template_sheet,
                                reg.template_file, notes=reg.template_notes())


@login_required
def lease_export(request, key):
    roles.require_admin(request.user)
    reg = _lease(key)
    rows = reg.model.objects.values(*reg.fields).iterator(chunk_size=2000)
    return build_export(reg.columns, rows, reg.title,
                        "gsp_{}_lease.xlsx".format(key))
