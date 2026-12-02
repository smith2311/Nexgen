"""EPCG – Part I register screen (Plant & Machinery Import / EPCG License Register).

Stage 4 of the workflow: after Import and GST have both approved, the GST team
files the licence here. The screen picks an application by its Indent No.,
opens pre-filled from Production Part A and Purchase Part B, and calculates
duty and export obligation per machine as the "Part I" sheet of Format.xlsx
does.

GST may merge several requests of one company into a single EPCG application.
The screen then shows one sheet per request and one licence block shared by
all of them; any member's pk opens the whole application.

    GET  part-i/                       the queue, or the screen with
                                       ?request=<pk> (?tab= picks the queue)
    GET  part-i/<pk>/data/             licence + sheets for one application
    POST part-i/preview/               live figures for the grid (JSON)
    POST part-i/<pk>/save/             draft / submit / update_licence (JSON)
    POST part-i/merge/                 merge requests into one application
    POST part-i/<pk>/demerge/          split a merged application back
    POST part-i/<pk>/licence-file/     attach the licence document (multipart)
    POST part-i/<pk>/licence-mail/     email the licence document (JSON)
    GET  part-i/<pk>/export.xlsx       the register in the Format.xlsx layout

Every handler resolves permission through epcg_license.roles, like the rest of
the workflow.
"""
import json
from datetime import date
from io import BytesIO

from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.contrib import messages
from django.views.decorators.http import require_GET, require_POST

from ui.decorators import uses_components

from . import countries, roles
from .models import EPCGPartI, EPCGRequest
from .services import calculations, gst_queue, notifications, workflow
from .services import part_i as part_i_service

PERMISSION_DENIED = "Permission denied"
INVALID_JSON = "Invalid JSON"


def _eligible_requests(user):
    """Requests whose register this user may open.

    Filtered through roles.can_open_part_i rather than re-expressed as a
    query, so the dropdown and the data endpoint cannot disagree.
    """
    qs = (EPCGRequest.objects
          .filter(stage__in=[EPCGRequest.STAGE_GST_PART_I,
                             EPCGRequest.STAGE_COMPLETED],
                  part_i__isnull=False)
          .select_related("part_i", "part_i__merge_group", "company")
          .prefetch_related("purchase_orders")
          .order_by("-updated_at"))
    return [r for r in qs if roles.can_open_part_i(user, r)]


def _applications(eligible):
    """The Indent dropdown: one option per application, so a merged one is
    picked once rather than once per member. The option opens the member
    with the lowest request number — the one _meta reports as `request_id` —
    which loads them all."""
    options, seen = [], {}
    for r in eligible:
        group = r.part_i.merge_group
        if group is None:
            options.append({"id": r.pk, "stage_label": r.stage_label,
                            "label": f"{r.indent_no or '(no indent)'} — {r.request_no}"})
            continue
        if group.pk in seen:
            entry = seen[group.pk]
            entry["indents"].append(r.indent_no or "(no indent)")
            if r.request_no < entry["first_no"]:
                entry["id"], entry["first_no"] = r.pk, r.request_no
            continue
        entry = {"id": r.pk, "first_no": r.request_no,
                 "stage_label": r.stage_label,
                 "group_no": group.group_no,
                 "indents": [r.indent_no or "(no indent)"]}
        seen[group.pk] = entry
        options.append(entry)
    for entry in seen.values():
        entry["label"] = (f"{entry['group_no']} — merged: "
                          f"{', '.join(sorted(entry['indents']))}")
    return options


def _mergeable(user, eligible):
    return [{"id": r.pk, "request_no": r.request_no,
             "indent_no": r.indent_no,
             "po_no": part_i_service.joined(
                 po.po_no for po in r.purchase_orders.all()),
             "company_id": r.company_id,
             "company": str(r.company) if r.company else "—"}
            for r in eligible if roles.can_merge(user, r)]


QUEUE_TABS = [
    ("pending", "Pending Filing", "fa-hourglass-half"),
    ("awaiting", "Awaiting Licence No.", "fa-stamp"),
    ("issued", "Licence Issued", "fa-award"),
    ("all", "All", "fa-list"),
]


def _queue_status(members):
    """Which Part I tab an application sits under: still being filed,
    registered but waiting for DGFT's licence number, or issued."""
    primary = members[0]
    if primary.stage == EPCGRequest.STAGE_GST_PART_I:
        if any(m.part_i.items.exists() for m in members):
            return "pending", "Draft Saved", "blue"
        return "pending", "Part I Pending", "amber"
    status = primary.part_i.current_status
    if status == EPCGPartI.STATUS_LICENSE_ISSUED:
        return "issued", status, "green"
    return "awaiting", status, "purple"


def _label(req, group):
    return group.group_no if group is not None else req.request_no


def _meta(user, members):
    primary = members[0]
    part_i = primary.part_i
    group = part_i.merge_group
    can_mail = (bool(part_i.license_file)
                and all(roles.can_update_licence(user, m) for m in members))
    return {
        "request_id": primary.pk,
        "request_no": _label(primary, group),
        "group": ({"group_no": group.group_no,
                   "members": [m.request_no for m in members]}
                  if group is not None else None),
        "stage": primary.stage,
        "stage_label": primary.stage_label,
        "can_fill": all(roles.can_fill_part_i(user, m) for m in members),
        "can_update_licence": all(roles.can_update_licence(user, m)
                                  for m in members),
        "can_demerge": roles.can_demerge(user, primary),
        "can_mail": can_mail,
        "mail_defaults": (notifications.licence_mail_defaults(members, part_i)
                          if can_mail else None),
        "license_status": part_i.current_status,
        "submitted_at": (part_i.submitted_at.strftime("%d %b %Y, %H:%M")
                         if part_i.submitted_at else ""),
        "has_saved": any(m.part_i.items.exists() for m in members),
        "detail_url": reverse("epcg:detail", args=[primary.pk]),
        "save_url": reverse("epcg:part_i_save", args=[primary.pk]),
        "export_url": reverse("epcg:part_i_export", args=[primary.pk]),
        "data_url": reverse("epcg:part_i_data", args=[primary.pk]),
        "demerge_url": reverse("epcg:part_i_demerge", args=[primary.pk]),
        "licence_file_url": reverse("epcg:part_i_licence_file",
                                    args=[primary.pk]),
        "mail_url": reverse("epcg:part_i_licence_mail", args=[primary.pk]),
        # Part II opens once the request is registered and the licence issued.
        "part_ii_url": (f"{reverse('epcg:part_ii')}?request={primary.pk}"
                        if roles.can_open_part_ii(user, primary) else ""),
    }


def _payload(user, req, fresh=False):
    """The whole application `req` belongs to, as the screen reads it."""
    members = workflow.members_of(req)
    sheets = []
    for m in members:
        sheet = part_i_service.sheet_payload(m, fresh=fresh)
        sheet["detail_url"] = reverse("epcg:detail", args=[m.pk])
        sheets.append(sheet)
    return {"licence": part_i_service.licence_payload(members[0].part_i),
            "licence_file": part_i_service.licence_file_payload(
                members[0].part_i),
            "sheets": sheets,
            "meta": _meta(user, members)}


def _get_openable(request, pk):
    req = get_object_or_404(EPCGRequest.objects.select_related("part_i"), pk=pk)
    if not roles.can_open_part_i(request.user, req):
        return None
    return req


# ═════════════════════════════════════════════════════════════════════════════
# SCREEN
# ═════════════════════════════════════════════════════════════════════════════

@roles.epcg_require_role(roles.ROLE_GST, roles.ROLE_ADMIN)
@uses_components("data_table", "modal", "master_page")
def part_i_register(request):
    eligible = _eligible_requests(request.user)

    selected = None
    wanted = request.GET.get("request")
    if wanted and str(wanted).isdigit():
        selected = next((r for r in eligible if r.pk == int(wanted)), None)
        if selected is None:
            messages.error(request, "That request is not open for Part I.")
            return redirect("epcg:part_i")

    initial = None
    if selected is not None:
        initial = _payload(request.user, selected)

    queue = (gst_queue.build(eligible, _queue_status, QUEUE_TABS,
                             request.GET.get("tab"), reverse("epcg:part_i"))
             if initial is None else None)

    return render(request, "epcg_license/part_i_form.html", {
        "queue": queue,
        "applications": _applications(eligible),
        "selected_id": initial["meta"]["request_id"] if initial else None,
        # Rendered with json_script, so plain Python objects, not JSON text.
        "initial_json": initial,
        "mergeable_json": _mergeable(request.user, eligible),
        "currencies_json": part_i_service.currency_codes(),
        "countries": countries.COUNTRIES,
        "row_defaults_json": part_i_service.row_defaults(),
        "data_url_template": reverse("epcg:part_i_data", args=[0]),
        "preview_url": reverse("epcg:part_i_preview"),
        "merge_url": reverse("epcg:part_i_merge"),
        "hsn_lookup_url": reverse("epcg:hsn_lookup_api"),
    })


# ═════════════════════════════════════════════════════════════════════════════
# API
# ═════════════════════════════════════════════════════════════════════════════

@require_GET
@roles.epcg_api_require_role(roles.ROLE_GST, roles.ROLE_ADMIN)
def part_i_data(request, pk):
    """Licence + sheets for one application. `?fresh=1` re-fetches every
    sheet from Parts A and B even when a draft exists — the "re-fetch" the
    user confirms on screen."""
    req = _get_openable(request, pk)
    if req is None:
        return JsonResponse({"error": PERMISSION_DENIED}, status=403)
    fresh = request.GET.get("fresh") == "1" and all(
        roles.can_fill_part_i(request.user, m)
        for m in workflow.members_of(req))
    return JsonResponse({"success": True,
                         **_payload(request.user, req, fresh=fresh)})


def _strings(values):
    # Decimals as strings: floats would reintroduce the rounding the engine
    # exists to avoid, and the client only formats them.
    return {k: (str(v) if v is not None else None) for k, v in values.items()}


def _body(request):
    try:
        return json.loads(request.body or b"{}")
    except (TypeError, ValueError):
        return None


@require_POST
@roles.epcg_api_require_role(roles.ROLE_GST, roles.ROLE_ADMIN)
def part_i_preview(request):
    """Live figures for the grid, from the same engine the save writes with,
    so what is on screen is what gets filed.

    Takes `rows` for one sheet, or `sets` (a list of row lists) for a merged
    application, which also returns the application's grand total.
    """
    body = _body(request)
    if body is None:
        return JsonResponse({"error": INVALID_JSON}, status=400)
    if "sets" not in body:
        rows, totals = part_i_service.compute_rows(body.get("rows") or [])
        return JsonResponse({"success": True,
                             "rows": [_strings(r) for r in rows],
                             "totals": _strings(totals)})

    sets, every_row = [], []
    for rows in body.get("sets") or []:
        computed, totals = part_i_service.compute_rows(rows or [])
        every_row += computed
        sets.append({"rows": [_strings(r) for r in computed],
                     "totals": _strings(totals)})
    return JsonResponse({"success": True, "sets": sets,
                         "totals": _strings(calculations.total_rows(every_row))})


@require_POST
@roles.epcg_api_require_role(roles.ROLE_GST, roles.ROLE_ADMIN)
def part_i_save(request, pk):
    req = _get_openable(request, pk)
    if req is None:
        return JsonResponse({"error": PERMISSION_DENIED}, status=403)
    body = _body(request)
    if body is None:
        return JsonResponse({"error": INVALID_JSON}, status=400)

    action = body.get("action") or "draft"
    sheets = body.get("sheets") or []
    licence = body.get("licence") or {}

    try:
        if action == "submit":
            members = workflow.finalise(req, request.user, sheets, licence)
            message = (f"{_label(req, req.part_i.merge_group)} registered — "
                       f"{members[0].part_i.license_status}.")
        elif action == "update_licence":
            members = workflow.update_licence(req, request.user, licence)
            message = ("Licence particulars updated — "
                       f"{members[0].part_i.license_status}.")
        else:
            workflow.save_part_i(req, request.user, sheets, licence)
            message = "Part I saved as draft."
    except workflow.PartIInvalid as exc:
        return JsonResponse({"success": False, "errors": exc.errors,
                             "error": str(exc)}, status=400)
    except workflow.WorkflowError as exc:
        return JsonResponse({"success": False, "error": str(exc)}, status=400)

    req = EPCGRequest.objects.select_related("part_i").get(pk=req.pk)
    return JsonResponse({"success": True, "message": message,
                         **_payload(request.user, req)})


@require_POST
@roles.epcg_api_require_role(roles.ROLE_GST)
def part_i_merge(request):
    body = _body(request)
    if body is None:
        return JsonResponse({"error": INVALID_JSON}, status=400)
    try:
        group = workflow.merge(request.user, body.get("request_ids"))
    except workflow.WorkflowError as exc:
        return JsonResponse({"success": False, "error": str(exc)}, status=400)
    first = group.members().first()
    messages.success(request, f"Merged into EPCG application {group.group_no}.")
    return JsonResponse({"success": True, "group_no": group.group_no,
                         "redirect": f"{reverse('epcg:part_i')}?request={first.pk}"})


@require_POST
@roles.epcg_api_require_role(roles.ROLE_GST)
def part_i_demerge(request, pk):
    req = _get_openable(request, pk)
    if req is None:
        return JsonResponse({"error": PERMISSION_DENIED}, status=403)
    group_no = req.part_i.merge_group.group_no if req.part_i.merge_group else ""
    try:
        workflow.demerge(request.user, req)
    except workflow.WorkflowError as exc:
        return JsonResponse({"success": False, "error": str(exc)}, status=400)
    messages.success(request, f"{group_no} demerged — each request is back on "
                              "its own EPCG application number.")
    return JsonResponse({"success": True,
                         "redirect": f"{reverse('epcg:part_i')}?request={req.pk}"})


@require_POST
@roles.epcg_api_require_role(roles.ROLE_GST)
def part_i_licence_file(request, pk):
    """The licence document, posted on its own after the licence number has
    been saved — the screen sends it right after Save / Submit / Update."""
    req = _get_openable(request, pk)
    if req is None:
        return JsonResponse({"error": PERMISSION_DENIED}, status=403)
    try:
        members = workflow.attach_licence_file(req, request.user,
                                               request.FILES.get("file"))
    except workflow.WorkflowError as exc:
        return JsonResponse({"success": False, "error": str(exc)}, status=400)
    req = EPCGRequest.objects.select_related("part_i").get(pk=members[0].pk)
    return JsonResponse({"success": True,
                         "message": "Licence document uploaded.",
                         **_payload(request.user, req)})


@require_POST
@roles.epcg_api_require_role(roles.ROLE_GST)
def part_i_licence_mail(request, pk):
    req = _get_openable(request, pk)
    if req is None:
        return JsonResponse({"error": PERMISSION_DENIED}, status=403)
    body = _body(request)
    if body is None:
        return JsonResponse({"error": INVALID_JSON}, status=400)
    try:
        workflow.mail_licence(req, request.user,
                              to=body.get("to") or [], cc=body.get("cc") or [],
                              subject=body.get("subject") or "",
                              message=body.get("message") or "")
    except workflow.WorkflowError as exc:
        return JsonResponse({"success": False, "error": str(exc)}, status=400)
    return JsonResponse({"success": True,
                         "message": "Licence document emailed."})


# ═════════════════════════════════════════════════════════════════════════════
# EXCEL EXPORT  — the "Part I" sheet layout of Format.xlsx
# ═════════════════════════════════════════════════════════════════════════════

# (heading, source, kind). Source is a header field ("h:"), a PO field ("p:"),
# or a row field ("r:"). Kinds pick the number format.
EXPORT_COLUMNS = [
    ("DGFT Lic. Sr. No.", "h:dgft_lic_sr_no", "text"),
    ("Indent No.", "h:indent_no", "text"),
    ("Date", "h:indent_date", "date"),
    ("PO No.", "p:po_no", "text"),
    ("PO Date", "p:po_date", "date"),
    ("PI No.", "p:pi_no", "text"),
    ("PI Date", "p:pi_date", "date"),
    ("Expected Delivery Date", "p:expected_delivery_date", "date"),
    ("Name & Address of Supplier", "p:supplier_name_address", "text"),
    ("Country", "p:country", "text"),
    ("Port", "p:port", "text"),
    ("Item Sr. No.", "r:row_no", "int"),
    ("Description of Plant & Machinery as per PO", "r:description_po", "text"),
    ("Description of Plant & Machinery as per EPCG Application", "r:description", "text"),
    ("HSN", "r:hsn_code", "text"),
    ("Qty.", "r:quantity", "qty"),
    ("Price in FC (As per PO)", "r:price_in_fc_po", "fc"),
    ("Price in FC (Dollar)", "r:price_in_fc", "fc"),
    ("Currency", "r:currency", "text"),
    ("Application / Function of each Plant & Machinery", "r:application_function", "text"),
    ("Details of Finished Goods to be Produced", "r:fg_details", "text"),
    ("HSN Code of FG", "r:fg_hsn_code", "text"),
    ("Plant Location (Installation Site)", "h:plant_location", "text"),
    ("Indent Raised By", "h:indent_raised_by", "text"),
    ("Name and Signature of Production In-Charge and Contact Number", "h:production_incharge", "text"),
    ("Name and Signature of Plant Head", "h:plant_head", "text"),
    ("EPCG Application File No.", "h:application_file_no", "text"),
    ("Application File Date", "h:application_file_date", "date"),
    ("EPCG License No.", "h:epcg_license_no", "text"),
    ("Date", "h:epcg_license_date", "date"),
    ("EPCG License Status", "h:license_status", "text"),
    ("Freight %", "r:freight_percent", "rate"),
    ("Insurance %", "r:insurance_percent", "rate"),
    ("Freight", "r:freight_value", "fc"),
    ("Insurance", "r:insurance_value", "fc"),
    ("CIF Value", "r:cif_value", "fc"),
    ("Exchange Rate", "r:exchange_rate_import", "fx"),
    ("Assessable Value as per BoE", "r:assessable_value", "inr"),
    ("BCD %", "r:bcd_percent", "rate"),
    ("BCD Value", "r:bcd_value", "inr"),
    ("SWS %", "r:sws_percent", "rate"),
    ("SWS Value", "r:sws_value", "inr"),
    ("IGST %", "r:igst_percent", "rate"),
    ("IGST Value", "r:igst_value", "inr"),
    ("Total Duty Saved as per EPCG Lic. In INR", "r:duty_saved_inr", "inr"),
    ("Total Duty Saved as per EPCG Lic. In FC", "r:duty_saved_fc", "fc"),
    ("Export Obligation in INR", "r:export_obligation_inr", "inr"),
    ("Export Obligation in FC", "r:export_obligation_fc", "fc"),
    ("Exchange Rate Export", "r:exchange_rate_export", "fx"),
]

# Indian grouping (12,34,567.89) for rupees; Western grouping for FC.
NUMBER_FORMATS = {
    "inr": '[>=10000000]##\\,##\\,##\\,##0.00;[>=100000]##\\,##\\,##0.00;##,##0.00',
    "fc": "#,##0.00",
    "fx": "0.0000",
    "rate": "0.######",
    "qty": "#,##0.###",
    "int": "0",
    "date": "dd-mm-yyyy",
}

TOTAL_FIELDS = {"quantity", "price_in_fc_po", "price_in_fc"} | set(
    calculations.PART_I_ROW_OUTPUTS)


@require_GET
@roles.epcg_require_role(roles.ROLE_GST, roles.ROLE_ADMIN)
def part_i_export(request, pk):
    """The whole application on one sheet: a merged one lists every member's
    machines, each row carrying its own indent and PO, under one TOTAL."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    req = _get_openable(request, pk)
    if req is None:
        messages.error(request, "You cannot export that register.")
        return redirect("epcg:part_i")
    members = workflow.members_of(req)
    group = members[0].part_i.merge_group
    label = _label(req, group)
    lines = []
    for member in members:
        part_i = member.part_i
        part_i.license_status = part_i.current_status
        lines += [(part_i, item) for item in part_i.items.all()]

    wb = Workbook()
    ws = wb.active
    ws.title = "Part I"

    thin = Side(style="thin", color="B7C3D0")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_fill = PatternFill("solid", fgColor="0B1F3A")
    total_fill = PatternFill("solid", fgColor="E6F2FB")

    indents = ", ".join(dict.fromkeys(m.part_i.indent_no for m in members
                                      if m.part_i.indent_no))
    ws.cell(row=1, column=1,
            value=f"EPCG – Part I · {label} · Indent {indents}"
            ).font = Font(bold=True, size=13)

    for col, (heading, _src, _kind) in enumerate(EXPORT_COLUMNS, start=1):
        cell = ws.cell(row=2, column=col, value=heading)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = head_fill
        cell.border = border
        cell.alignment = Alignment(wrap_text=True, vertical="center",
                                   horizontal="center")
        ws.column_dimensions[get_column_letter(col)].width = (
            34 if _kind == "text" and len(heading) > 20 else 16)
    ws.row_dimensions[2].height = 48

    # A request bought on several POs has one machine grid, not one per PO,
    # so each machine line carries all of the request's POs: one per line in
    # the cell, in the same order in every PO column so they read across.
    po_lists = {part_i.pk: list(part_i.purchase_orders.all())
                for part_i, _item in lines}

    def po_value(part_i, field):
        values = [getattr(po, field) for po in po_lists[part_i.pk]]
        if len(values) == 1:
            return values[0] or None
        if field in part_i_service.PO_DATES:
            values = [f"{v:%d-%m-%Y}" if v else "—" for v in values]
        else:
            values = [(v or "—").replace("\n", " ") for v in values]
        return "\n".join(values) or None

    def value_for(part_i, item, src):
        scope, field = src.split(":", 1)
        if scope == "p":
            return po_value(part_i, field)
        return getattr(part_i if scope == "h" else item, field, None)

    row_idx = 3
    for part_i, item in lines:
        for col, (_h, src, kind) in enumerate(EXPORT_COLUMNS, start=1):
            value = value_for(part_i, item, src)
            if kind not in ("text", "date") and value is not None:
                value = float(value)
            if kind == "date" and isinstance(value, str):
                kind = "text"
            cell = ws.cell(row=row_idx, column=col,
                           value=value if value not in ("",) else None)
            cell.border = border
            if kind in NUMBER_FORMATS:
                cell.number_format = NUMBER_FORMATS[kind]
            if kind == "text":
                cell.alignment = Alignment(wrap_text=True, vertical="top")
        row_idx += 1

    # TOTAL row — plain sums in Excel so the sheet stays live if edited.
    if lines:
        label_col = next(i for i, c in enumerate(EXPORT_COLUMNS, start=1)
                         if c[1] == "r:description")
        ws.cell(row=row_idx, column=label_col, value="TOTAL")
        for col, (_h, src, kind) in enumerate(EXPORT_COLUMNS, start=1):
            cell = ws.cell(row=row_idx, column=col)
            cell.fill = total_fill
            cell.border = border
            cell.font = Font(bold=True)
            if src.split(":", 1)[1] in TOTAL_FIELDS:
                letter = get_column_letter(col)
                cell.value = f"=SUM({letter}3:{letter}{row_idx - 1})"
                cell.number_format = NUMBER_FORMATS[kind]

    ws.freeze_panes = "N3"

    buffer = BytesIO()
    wb.save(buffer)
    filename = (f"EPCG_Part_I_{label}_{date.today():%Y%m%d}.xlsx"
                .replace("/", "-"))
    response = HttpResponse(
        buffer.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument."
                     "spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
