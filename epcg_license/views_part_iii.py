"""EPCG – Part III screen (Form 3: the export obligation against the licence).

Opens with Part II, once the licence number is in, and is filled by the GST
team only. The licence, machines and Part I / Part II figures are shown
read-only; GST types the actual duty saved as per BOE and the installation
date per machine, the export shipments that discharge the obligation, and the
licence's status. There is no submit: the EO status follows the shipments.

    GET  part-iii/                     the queue, or the screen with
                                       ?request=<pk> (?tab= picks the queue)
    GET  part-iii/<pk>/data/           licence + sheets + shipments (JSON)
    POST part-iii/<pk>/save/           save (JSON)
    GET  part-iii/<pk>/export.xlsx     the register in the Format.xlsx layout
"""
from datetime import date
from io import BytesIO

from django.contrib import messages
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from ui.decorators import uses_components

from . import roles
from .models import EPCGPartIII, EPCGPort, EPCGRequest
from .services import gst_queue
from .services import part_i as part_i_service
from .services import part_iii as part_iii_service
from .services import workflow
from .views_part_i import (INVALID_JSON, PERMISSION_DENIED, NUMBER_FORMATS,
                           _applications, _body, _label)

QUEUE_TABS = [
    ("pending", "EO Pending", "fa-hourglass-half"),
    ("fulfilled", "EO Fulfilled", "fa-circle-check"),
    ("all", "All", "fa-list"),
]
STATUS_CSS = {EPCGPartIII.EO_PENDING: "amber",
              EPCGPartIII.EO_PARTIAL: "blue",
              EPCGPartIII.EO_FULFILLED: "green"}


def _queue_status(members):
    status = part_iii_service.application_status(members)
    bucket = "fulfilled" if status == EPCGPartIII.EO_FULFILLED else "pending"
    return bucket, status, STATUS_CSS[status]


def _eligible_requests(user):
    qs = (EPCGRequest.objects
          .filter(stage=EPCGRequest.STAGE_COMPLETED, part_i__isnull=False)
          .exclude(part_i__epcg_license_no="")
          .select_related("part_i", "part_i__merge_group", "company")
          .order_by("-updated_at"))
    return [r for r in qs if roles.can_open_part_iii(user, r)]


def _get_openable(request, pk):
    req = get_object_or_404(EPCGRequest.objects.select_related("part_i"), pk=pk)
    if not roles.can_open_part_iii(request.user, req):
        return None
    return req


def _payload(user, req):
    members = workflow.members_of(req)
    primary = members[0]
    group = primary.part_i.merge_group
    sheets = []
    for m in members:
        sheet = part_iii_service.sheet_payload(m)
        sheet["detail_url"] = reverse("epcg:detail", args=[m.pk])
        sheets.append(sheet)
    part_iii = part_iii_service.part_iii_of(primary)
    return {
        "licence": {"epcg_license_no": primary.part_i.epcg_license_no,
                    "epcg_license_date": (primary.part_i.epcg_license_date
                                          .isoformat()
                                          if primary.part_i.epcg_license_date
                                          else "")},
        "status": part_iii_service.status_payload(part_iii),
        "ic": part_iii_service.ic_payload(primary),
        "sheets": sheets,
        "exports": part_iii_service.exports_payload(primary),
        "totals": part_iii_service.totals_payload(members),
        "meta": {
            "request_id": primary.pk,
            "request_no": _label(primary, group),
            "group": ({"group_no": group.group_no,
                       "members": [m.request_no for m in members]}
                      if group is not None else None),
            "can_fill": all(roles.can_fill_part_iii(user, m) for m in members),
            "saved_at": (part_iii.saved_at.strftime("%d %b %Y, %H:%M")
                         if part_iii and part_iii.saved_at else ""),
            "detail_url": reverse("epcg:detail", args=[primary.pk]),
            "part_ii_url": f"{reverse('epcg:part_ii')}?request={primary.pk}",
            "save_url": reverse("epcg:part_iii_save", args=[primary.pk]),
            "export_url": reverse("epcg:part_iii_export", args=[primary.pk]),
        },
    }


# ═════════════════════════════════════════════════════════════════════════════
# SCREEN
# ═════════════════════════════════════════════════════════════════════════════

@roles.epcg_require_role(roles.ROLE_GST, roles.ROLE_ADMIN)
@uses_components("data_table", "master_page")
def part_iii_register(request):
    eligible = _eligible_requests(request.user)

    initial = None
    wanted = request.GET.get("request")
    if wanted and str(wanted).isdigit():
        selected = next((r for r in eligible if r.pk == int(wanted)), None)
        if selected is None:
            messages.error(request, "That request is not open for Part III. "
                                    "Part III opens once Part I is registered "
                                    "and the EPCG License No. is entered.")
            return redirect("epcg:part_iii")
        initial = _payload(request.user, selected)

    queue = (gst_queue.build(eligible, _queue_status, QUEUE_TABS,
                             request.GET.get("tab"), reverse("epcg:part_iii"))
             if initial is None else None)

    return render(request, "epcg_license/part_iii_form.html", {
        "queue": queue,
        "applications": _applications(eligible),
        "initial_json": initial,
        "currencies": part_i_service.currency_codes(),
        "ports": EPCGPort.objects.filter(is_active=True)
                                 .order_by("port_code")
                                 .values_list("port_code", "port_name"),
        "license_statuses": part_iii_service.LICENSE_STATUSES,
        "data_url_template": reverse("epcg:part_iii_data", args=[0]),
    })


# ═════════════════════════════════════════════════════════════════════════════
# API
# ═════════════════════════════════════════════════════════════════════════════

@require_GET
@roles.epcg_api_require_role(roles.ROLE_GST, roles.ROLE_ADMIN)
def part_iii_data(request, pk):
    req = _get_openable(request, pk)
    if req is None:
        return JsonResponse({"error": PERMISSION_DENIED}, status=403)
    return JsonResponse({"success": True, **_payload(request.user, req)})


@require_POST
@roles.epcg_api_require_role(roles.ROLE_GST)
def part_iii_save(request, pk):
    req = _get_openable(request, pk)
    if req is None:
        return JsonResponse({"error": PERMISSION_DENIED}, status=403)
    body = _body(request)
    if body is None:
        return JsonResponse({"error": INVALID_JSON}, status=400)
    try:
        members = workflow.save_part_iii(req, request.user,
                                         body.get("sheets") or [],
                                         body.get("exports") or [],
                                         body.get("status") or {})
    except workflow.PartIInvalid as exc:
        return JsonResponse({"success": False, "errors": exc.errors,
                             "error": str(exc)}, status=400)
    except workflow.WorkflowError as exc:
        return JsonResponse({"success": False, "error": str(exc)}, status=400)

    req = EPCGRequest.objects.select_related("part_i").get(pk=members[0].pk)
    payload = _payload(request.user, req)
    return JsonResponse({"success": True,
                         "message": ("Part III saved — "
                                     f"{payload['status']['eo_status']}."),
                         **payload})


# ═════════════════════════════════════════════════════════════════════════════
# EXCEL EXPORT
# ═════════════════════════════════════════════════════════════════════════════

# The "Part III" sheet of Format.xlsx, one row per machine. (heading, source,
# kind). Sources: "h:" Part I header, "p:" PO list, "i:" Part I line,
# "r:" Part III line, "s:" licence status block, "c:" IC from Part II.
MACHINE_COLUMNS = [
    ("DGFT Lic. Sr. No.", "h:dgft_lic_sr_no", "text"),
    ("EPCG License No.", "h:epcg_license_no", "text"),
    ("Date", "h:epcg_license_date", "date"),
    ("Name & Address of Supplier", "p:supplier_name_address", "text"),
    ("Sr. No.", "i:row_no", "int"),
    ("Description of Imported Goods (Machine)", "i:description", "text"),
    ("Qty.", "i:quantity", "qty"),
    ("Duty Saved as per EPCG Lic. (INR)", "i:duty_saved_inr", "inr"),
    ("Duty Saved as per EPCG Lic. (USD)", "i:duty_saved_fc", "fc"),
    ("Export Obligation as per Lic. (INR)", "i:export_obligation_inr", "inr"),
    ("Export Obligation as per Lic. (FC)", "i:export_obligation_fc", "fc"),
    ("Actual Duty Saved as per BoE (INR)", "r:actual_duty_saved_inr", "inr"),
    ("Actual Duty Saved as per BoE (USD)", "r:actual_duty_saved_fc", "fc"),
    ("Actual Export Obligation (INR)", "r:actual_export_obligation_inr", "inr"),
    ("Actual Export Obligation (USD)", "r:actual_export_obligation_fc", "fc"),
    ("Date of Installation", "r:installation_date", "date"),
    ("Status of EPCG License", "s:license_status", "text"),
    ("File No.", "s:file_no", "text"),
    ("Action Remarks", "s:action_remarks", "text"),
    ("IC File No.", "c:ic_file_no", "text"),
    ("I/C Status", "c:ic_approval_status", "text"),
]
MACHINE_TOTALS = {"quantity", "duty_saved_inr", "duty_saved_fc",
                  "export_obligation_inr", "export_obligation_fc",
                  "actual_duty_saved_inr", "actual_duty_saved_fc",
                  "actual_export_obligation_inr",
                  "actual_export_obligation_fc"}

# The shipment columns of the same sheet, one row per shipping bill.
EXPORT_COLUMNS = [
    ("Description of Goods Exported (SB)", "goods_description", "text"),
    ("HSN Code", "hsn_code", "text"),
    ("Export Invoice No.", "invoice_no", "text"),
    ("Export Invoice Date", "invoice_date", "date"),
    ("Export Invoice Value", "invoice_value", "fc"),
    ("SB No.", "sb_no", "text"),
    ("SB Date", "sb_date", "date"),
    ("Port Code", "port_code", "text"),
    ("BRC No.", "brc_no", "text"),
    ("BRC Date", "brc_date", "date"),
    ("Export Proceeds", "export_proceeds", "fc"),
    ("Currency", "currency", "text"),
    ("Difference in Receipt", "difference_in_receipt", "fc"),
    ("Export (FOB Value)", "fob_value_fc", "fc"),
    ("Export (FOB Value INR)", "fob_value_inr", "inr"),
    ("Exchange Rate FC", "exchange_rate_fc", "fx"),
    ("Exchange Rate in USD", "exchange_rate_usd", "fx"),
    ("EO (FOB in USD)", "fob_value_usd", "fc"),
]
EXPORT_TOTALS = {"fob_value_inr", "fob_value_usd"}


def _machine_value(src, part_i, line, item, pos, status, ic):
    scope, field = src.split(":", 1)
    if scope == "h":
        return getattr(part_i, field, None)
    if scope == "i":
        return getattr(line, field, None)
    if scope == "s":
        return status.get(field)
    if scope == "c":
        return ic.get(field)
    if scope == "p":
        values = [(getattr(po, field) or "—").replace("\n", " ") for po in pos]
        return "\n".join(values) or None
    return getattr(item, field, None) if item is not None else None


def _sheet_writer(ws):
    """Header / cell helpers sharing one look with the Part II export."""
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    thin = Side(style="thin", color="B7C3D0")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_fill = PatternFill("solid", fgColor="0B1F3A")
    total_fill = PatternFill("solid", fgColor="E6F2FB")

    def headings(row, columns):
        for col, (heading, _src, kind) in enumerate(columns, start=1):
            cell = ws.cell(row=row, column=col, value=heading)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = head_fill
            cell.border = border
            cell.alignment = Alignment(wrap_text=True, vertical="center",
                                       horizontal="center")
            ws.column_dimensions[get_column_letter(col)].width = (
                34 if kind == "text" and len(heading) > 20 else 16)
        ws.row_dimensions[row].height = 48

    def value(row, col, value, kind):
        if kind not in ("text", "date") and value is not None:
            value = float(value)
        cell = ws.cell(row=row, column=col,
                       value=value if value != "" else None)
        cell.border = border
        if kind in NUMBER_FORMATS:
            cell.number_format = NUMBER_FORMATS[kind]
        if kind == "text":
            cell.alignment = Alignment(wrap_text=True, vertical="top")

    def total_row(row, columns, first, label_field, sum_fields, field_of):
        label_col = next(i for i, c in enumerate(columns, start=1)
                         if field_of(c) == label_field)
        ws.cell(row=row, column=label_col, value="TOTAL")
        for col, column in enumerate(columns, start=1):
            cell = ws.cell(row=row, column=col)
            cell.fill = total_fill
            cell.border = border
            cell.font = Font(bold=True)
            if field_of(column) in sum_fields:
                letter = get_column_letter(col)
                cell.value = f"=SUM({letter}{first}:{letter}{row - 1})"
                cell.number_format = NUMBER_FORMATS[column[2]]

    return headings, value, total_row


@require_GET
@roles.epcg_require_role(roles.ROLE_GST, roles.ROLE_ADMIN)
def part_iii_export(request, pk):
    from openpyxl import Workbook
    from openpyxl.styles import Font

    req = _get_openable(request, pk)
    if req is None:
        messages.error(request, "You cannot export that register.")
        return redirect("epcg:part_iii")
    members = workflow.members_of(req)
    primary = members[0]
    label = _label(primary, primary.part_i.merge_group)
    status = part_iii_service.status_payload(
        part_iii_service.part_iii_of(primary))
    ic = part_iii_service.ic_payload(primary)
    totals = part_iii_service.application_totals(members)

    wb = Workbook()
    ws = wb.active
    ws.title = "Part III"
    headings, put, total_row = _sheet_writer(ws)
    ws.cell(row=1, column=1,
            value=(f"EPCG – Part III · {label} · Licence "
                   f"{primary.part_i.epcg_license_no} · "
                   f"{totals['eo_status']}")).font = Font(bold=True, size=13)

    headings(2, MACHINE_COLUMNS)
    row_idx = 3
    for member in members:
        part_i = member.part_i
        saved = part_iii_service._saved_items(
            part_iii_service.part_iii_of(member))
        pos = list(part_i.purchase_orders.all())
        for line in part_i.items.all():
            item = saved.get(line.pk)
            for col, (_h, src, kind) in enumerate(MACHINE_COLUMNS, start=1):
                put(row_idx, col,
                    _machine_value(src, part_i, line, item, pos, status, ic),
                    kind)
            row_idx += 1
    if row_idx > 3:
        total_row(row_idx, MACHINE_COLUMNS, 3, "description", MACHINE_TOTALS,
                  lambda c: c[1].split(":", 1)[1])
    ws.freeze_panes = "G3"

    # Shipments and the obligation they discharge, below the machines.
    row_idx += 3
    ws.cell(row=row_idx, column=1,
            value="Export Shipments").font = Font(bold=True, size=12)
    row_idx += 1
    headings(row_idx, EXPORT_COLUMNS)
    first = row_idx + 1
    part_iii = part_iii_service.part_iii_of(primary)
    exports = list(part_iii.exports.all()) if part_iii else []
    for export in exports:
        row_idx += 1
        for col, (_h, field, kind) in enumerate(EXPORT_COLUMNS, start=1):
            put(row_idx, col, getattr(export, field), kind)
    row_idx += 1
    if exports:
        total_row(row_idx, EXPORT_COLUMNS, first, "goods_description",
                  EXPORT_TOTALS, lambda c: c[1])
        row_idx += 1

    row_idx += 1
    for heading, key, kind in [
            ("Export Obligation (INR)", "eo_inr", "inr"),
            ("Export Obligation (USD)", "eo_fc", "fc"),
            ("EO Fulfilled (INR)", "fulfilled_inr", "inr"),
            ("EO Fulfilled (USD)", "fulfilled_fc", "fc"),
            ("Pending EO (INR)", "pending_inr", "inr"),
            ("Pending EO (USD)", "pending_fc", "fc"),
            ("EO Status", "eo_status", "text")]:
        ws.cell(row=row_idx, column=1, value=heading).font = Font(bold=True)
        put(row_idx, 2, totals[key], kind)
        row_idx += 1

    buffer = BytesIO()
    wb.save(buffer)
    filename = (f"EPCG_Part_III_{label}_{date.today():%Y%m%d}.xlsx"
                .replace("/", "-"))
    response = HttpResponse(
        buffer.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument."
                     "spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
