"""EPCG – Part II screen (Form 2: imports against an issued licence).

Opens once Part I is registered and the licence number is in. The licence
header, POs and every Part I figure are shown read-only; GST types the BOE
particulars per machine line and the Installation Certificate, and saves as
goods arrive — there is no submit.

    GET  part-ii/                      the queue, or the screen with
                                       ?request=<pk> (?tab= picks the queue)
    GET  part-ii/<pk>/data/            licence + sheets for one application
    POST part-ii/<pk>/save/            save (JSON)
    GET  part-ii/<pk>/export.xlsx      the register with its BOE columns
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
from .models import EPCGPartII, EPCGRequest
from .services import gst_queue
from .services import part_i as part_i_service
from .services import part_ii as part_ii_service
from .services import workflow
from .views_part_i import (INVALID_JSON, PERMISSION_DENIED, NUMBER_FORMATS,
                           _applications, _body, _label)


def _eligible_requests(user):
    qs = (EPCGRequest.objects
          .filter(stage=EPCGRequest.STAGE_COMPLETED, part_i__isnull=False)
          .exclude(part_i__epcg_license_no="")
          .select_related("part_i", "part_i__merge_group", "company")
          .order_by("-updated_at"))
    return [r for r in qs if roles.can_open_part_ii(user, r)]


QUEUE_TABS = [
    ("pending", "Pending", "fa-hourglass-half"),
    ("done", "Imported & IC Approved", "fa-circle-check"),
    ("all", "All", "fa-list"),
]
STATUS_CSS = {EPCGPartII.IMPORT_PENDING: "amber",
              EPCGPartII.IMPORT_PARTIAL: "blue",
              EPCGPartII.IMPORT_COMPLETED: "green"}


def _queue_status(members):
    """Part II is open work until every machine is imported and the
    Installation Certificate is approved — the launcher count's rule."""
    status = part_ii_service.application_status(members)
    part_ii = part_ii_service.part_ii_of(members[0])
    approved = part_ii is not None and part_ii.ic_approval_date is not None
    if status == EPCGPartII.IMPORT_COMPLETED:
        if approved:
            return "done", "Imported · IC Approved", "green"
        return "pending", "Imported · IC Pending", "purple"
    return "pending", status, STATUS_CSS[status]


def _get_openable(request, pk):
    req = get_object_or_404(EPCGRequest.objects.select_related("part_i"), pk=pk)
    if not roles.can_open_part_ii(request.user, req):
        return None
    return req


def _payload(user, req):
    members = workflow.members_of(req)
    primary = members[0]
    group = primary.part_i.merge_group
    sheets = []
    for m in members:
        sheet = part_ii_service.sheet_payload(m)
        sheet["detail_url"] = reverse("epcg:detail", args=[m.pk])
        sheets.append(sheet)
    part_ii = part_ii_service.part_ii_of(primary)
    return {
        "licence": part_ii_service.licence_payload(primary.part_i),
        "ic": part_ii_service.ic_payload(part_ii),
        "sheets": sheets,
        "meta": {
            "request_id": primary.pk,
            "request_no": _label(primary, group),
            "group": ({"group_no": group.group_no,
                       "members": [m.request_no for m in members]}
                      if group is not None else None),
            "can_fill": all(roles.can_fill_part_ii(user, m) for m in members),
            "import_status": part_ii_service.application_status(members),
            "saved_at": (part_ii.saved_at.strftime("%d %b %Y, %H:%M")
                         if part_ii and part_ii.saved_at else ""),
            "detail_url": reverse("epcg:detail", args=[primary.pk]),
            "part_i_url": f"{reverse('epcg:part_i')}?request={primary.pk}",
            "part_iii_url": (f"{reverse('epcg:part_iii')}?request={primary.pk}"
                             if roles.can_open_part_iii(user, primary) else ""),
            "save_url": reverse("epcg:part_ii_save", args=[primary.pk]),
            "export_url": reverse("epcg:part_ii_export", args=[primary.pk]),
        },
    }


# ═════════════════════════════════════════════════════════════════════════════
# SCREEN
# ═════════════════════════════════════════════════════════════════════════════

@roles.epcg_require_role(roles.ROLE_GST, roles.ROLE_ADMIN)
@uses_components("data_table", "master_page")
def part_ii_register(request):
    eligible = _eligible_requests(request.user)

    initial = None
    wanted = request.GET.get("request")
    if wanted and str(wanted).isdigit():
        selected = next((r for r in eligible if r.pk == int(wanted)), None)
        if selected is None:
            messages.error(request, "That request is not open for Part II. "
                                    "Part II opens once Part I is registered "
                                    "and the EPCG License No. is entered.")
            return redirect("epcg:part_ii")
        initial = _payload(request.user, selected)

    queue = (gst_queue.build(eligible, _queue_status, QUEUE_TABS,
                             request.GET.get("tab"), reverse("epcg:part_ii"))
             if initial is None else None)

    return render(request, "epcg_license/part_ii_form.html", {
        "queue": queue,
        "applications": _applications(eligible),
        "selected_id": initial["meta"]["request_id"] if initial else None,
        "initial_json": initial,
        "currencies": part_i_service.currency_codes(),
        "data_url_template": reverse("epcg:part_ii_data", args=[0]),
    })


# ═════════════════════════════════════════════════════════════════════════════
# API
# ═════════════════════════════════════════════════════════════════════════════

@require_GET
@roles.epcg_api_require_role(roles.ROLE_GST, roles.ROLE_ADMIN)
def part_ii_data(request, pk):
    req = _get_openable(request, pk)
    if req is None:
        return JsonResponse({"error": PERMISSION_DENIED}, status=403)
    return JsonResponse({"success": True, **_payload(request.user, req)})


@require_POST
@roles.epcg_api_require_role(roles.ROLE_GST)
def part_ii_save(request, pk):
    req = _get_openable(request, pk)
    if req is None:
        return JsonResponse({"error": PERMISSION_DENIED}, status=403)
    body = _body(request)
    if body is None:
        return JsonResponse({"error": INVALID_JSON}, status=400)
    try:
        members = workflow.save_part_ii(req, request.user,
                                        body.get("sheets") or [],
                                        body.get("ic") or {})
    except workflow.PartIInvalid as exc:
        return JsonResponse({"success": False, "errors": exc.errors,
                             "error": str(exc)}, status=400)
    except workflow.WorkflowError as exc:
        return JsonResponse({"success": False, "error": str(exc)}, status=400)

    req = EPCGRequest.objects.select_related("part_i").get(pk=members[0].pk)
    payload = _payload(request.user, req)
    return JsonResponse({"success": True,
                         "message": ("Part II saved — "
                                     f"{payload['meta']['import_status']}."),
                         **payload})


# ═════════════════════════════════════════════════════════════════════════════
# EXCEL EXPORT
# ═════════════════════════════════════════════════════════════════════════════

# (heading, source, kind). Sources: "h:" sheet header, "l:" licence,
# "p:" PO list, "r:" Part II row, "i:" Part I line, "c:" IC block.
EXPORT_COLUMNS = [
    ("DGFT Lic. Sr. No.", "h:dgft_lic_sr_no", "text"),
    ("EPCG License No.", "l:epcg_license_no", "text"),
    ("EPCG License Date", "l:epcg_license_date", "date"),
    ("PO No.", "p:po_no", "text"),
    ("Name & Address of Supplier", "p:supplier_name_address", "text"),
    ("Country", "p:country", "text"),
    ("Sr. No.", "i:row_no", "int"),
    ("Asset Code", "r:asset_code", "text"),
    ("Description of Imported Goods (Machine)", "i:description", "text"),
    ("PO Qty", "i:quantity", "qty"),
    ("Received Qty", "r:received_qty", "qty"),
    ("Price in FC (As per BOE)", "r:price_in_fc_boe", "fc"),
    ("Currency (As per BOE)", "r:currency_boe", "text"),
    ("Application / Function of each Plant & Machinery",
     "i:application_function", "text"),
    ("Details of Finished Goods to be Produced", "i:fg_details", "text"),
    ("HSN Code of FG", "i:fg_hsn_code", "text"),
    ("Freight %", "i:freight_percent", "rate"),
    ("Insurance %", "i:insurance_percent", "rate"),
    ("Freight", "i:freight_value", "fc"),
    ("Insurance", "i:insurance_value", "fc"),
    ("CIF Value", "i:cif_value", "fc"),
    ("Exchange Rate", "i:exchange_rate_import", "fx"),
    ("Assessable Value", "i:assessable_value", "inr"),
    ("BCD %", "i:bcd_percent", "rate"),
    ("BCD Value", "i:bcd_value", "inr"),
    ("SWS %", "i:sws_percent", "rate"),
    ("SWS Value", "i:sws_value", "inr"),
    ("IGST %", "i:igst_percent", "rate"),
    ("IGST Value", "i:igst_value", "inr"),
    ("Duty Saved as per EPCG Lic. (INR)", "i:duty_saved_inr", "inr"),
    ("Duty Saved as per EPCG Lic. (USD)", "i:duty_saved_fc", "fc"),
    ("Export Obligation as per Lic. (INR)", "i:export_obligation_inr", "inr"),
    ("Export Obligation as per Lic. (FC)", "i:export_obligation_fc", "fc"),
    ("Invoice No.", "r:invoice_no", "text"),
    ("Invoice Date", "r:invoice_date", "date"),
    ("BOE No.", "r:boe_no", "text"),
    ("BOE Date", "r:boe_date", "date"),
    ("Import Status", "r:import_status", "text"),
    ("IC File No.", "c:ic_file_no", "text"),
    ("IC File Date", "c:ic_file_date", "date"),
    ("IC Approval Date", "c:ic_approval_date", "date"),
    ("IC Approval Status", "c:ic_approval_status", "text"),
]
TOTAL_FIELDS = {"quantity", "received_qty", "price_in_fc_boe",
                "freight_value", "insurance_value", "cif_value",
                "assessable_value", "bcd_value", "sws_value", "igst_value",
                "duty_saved_inr", "duty_saved_fc", "export_obligation_inr",
                "export_obligation_fc"}


def _export_lines(members):
    """(part_i, line, item, pos) for every machine of the application."""
    out = []
    for member in members:
        part_i = member.part_i
        part_ii = part_ii_service.part_ii_of(member)
        saved = ({i.part_i_item_id: i for i in part_ii.items.all()}
                 if part_ii else {})
        pos = list(part_i.purchase_orders.all())
        out += [(part_i, line, saved.get(line.pk), pos)
                for line in part_i.items.all()]
    return out


def _export_value(src, part_i, line, item, pos, ic):
    scope, field = src.split(":", 1)
    if scope in ("h", "l"):
        return getattr(part_i, field, None)
    if scope == "i":
        return getattr(line, field, None)
    if scope == "c":
        return ic.get(field)
    if scope == "p":
        values = [(getattr(po, field) or "—").replace("\n", " ") for po in pos]
        return "\n".join(values) or None
    if item is None:
        return EPCGPartII.IMPORT_PENDING if field == "import_status" else None
    return getattr(item, field, None)


@require_GET
@roles.epcg_require_role(roles.ROLE_GST, roles.ROLE_ADMIN)
def part_ii_export(request, pk):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    req = _get_openable(request, pk)
    if req is None:
        messages.error(request, "You cannot export that register.")
        return redirect("epcg:part_ii")
    members = workflow.members_of(req)
    primary = members[0]
    label = _label(primary, primary.part_i.merge_group)
    part_ii = part_ii_service.part_ii_of(primary)
    ic = {"ic_file_no": part_ii.ic_file_no if part_ii else "",
          "ic_file_date": part_ii.ic_file_date if part_ii else None,
          "ic_approval_date": part_ii.ic_approval_date if part_ii else None,
          "ic_approval_status": (part_ii.ic_approval_status if part_ii
                                 else EPCGPartII.IC_PENDING)}
    lines = _export_lines(members)

    wb = Workbook()
    ws = wb.active
    ws.title = "Part II"
    thin = Side(style="thin", color="B7C3D0")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_fill = PatternFill("solid", fgColor="0B1F3A")
    total_fill = PatternFill("solid", fgColor="E6F2FB")

    ws.cell(row=1, column=1,
            value=(f"EPCG – Part II · {label} · Licence "
                   f"{primary.part_i.epcg_license_no} · "
                   f"{part_ii_service.application_status(members)}")
            ).font = Font(bold=True, size=13)

    for col, (heading, _src, kind) in enumerate(EXPORT_COLUMNS, start=1):
        cell = ws.cell(row=2, column=col, value=heading)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = head_fill
        cell.border = border
        cell.alignment = Alignment(wrap_text=True, vertical="center",
                                   horizontal="center")
        ws.column_dimensions[get_column_letter(col)].width = (
            34 if kind == "text" and len(heading) > 20 else 16)
    ws.row_dimensions[2].height = 48

    row_idx = 3
    for part_i, line, item, pos in lines:
        for col, (_h, src, kind) in enumerate(EXPORT_COLUMNS, start=1):
            value = _export_value(src, part_i, line, item, pos, ic)
            if kind not in ("text", "date") and value is not None:
                value = float(value)
            cell = ws.cell(row=row_idx, column=col,
                           value=value if value != "" else None)
            cell.border = border
            if kind in NUMBER_FORMATS:
                cell.number_format = NUMBER_FORMATS[kind]
            if kind == "text":
                cell.alignment = Alignment(wrap_text=True, vertical="top")
        row_idx += 1

    if lines:
        label_col = next(i for i, c in enumerate(EXPORT_COLUMNS, start=1)
                         if c[1] == "i:description")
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

    ws.freeze_panes = "I3"
    buffer = BytesIO()
    wb.save(buffer)
    filename = (f"EPCG_Part_II_{label}_{date.today():%Y%m%d}.xlsx"
                .replace("/", "-"))
    response = HttpResponse(
        buffer.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument."
                     "spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
