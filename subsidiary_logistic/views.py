import json
from datetime import datetime, timedelta

from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Q
from django.db.models.functions import TruncMinute
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill

from ui.decorators import uses_components
from .models import SubLogisticEntry
from .roles import MANAGER, sub_login_required, sub_require_manager, sub_role
from .services import dashboard as dashboard_service
from .services import rows as rows_service


# ── Shared helpers ─────────────────────────────────────────────────────────────

XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
HEADER_FILL = PatternFill("solid", fgColor="0B1F3A")
HEADER_FONT = Font(bold=True, color="FFFFFF", size=11)


def _write_header(ws, headers, widths):
    """Navy header row plus column widths — the house style of every export."""
    for col, title in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=title)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center",
                                   wrap_text=True)
    for col, width in enumerate(widths, 1):
        ws.column_dimensions[ws.cell(row=1, column=col).column_letter].width = width
    ws.freeze_panes = "A2"


def _xlsx_response(wb, filename):
    response = HttpResponse(content_type=XLSX_TYPE)
    response["Content-Disposition"] = 'attachment; filename="{}"'.format(filename)
    wb.save(response)
    return response


def _json_body(request):
    """(body, error). The body is always a dict when there is no error."""
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None, "Invalid request body."
    if not isinstance(body, dict):
        return None, "Invalid request body."
    return body, None


def _fail(message, status=400, **extra):
    return JsonResponse({"success": False, "message": message, **extra},
                        status=status)


def _plural(n):
    return "" if n == 1 else "s"


# ── Upload ─────────────────────────────────────────────────────────────────────

# Column order of the upload template. Subsidiary, Import CHA and WH Type sit
# before/after the original columns rather than being appended, so the sheet
# reads in the same order as the report it feeds.
UPLOAD_COLUMNS = [
    "Name of Subsidiary", "Country", "Total Sales (In Cr.)",
    "Import CHA Cost (In Cr.)", "OB Logistics Cost (In Cr.)",
    "Warehouse Cost (In Cr.)", "WH (Own / 3PL)", "Date (DD-MM-YYYY)",
    # Appended at the end deliberately. Inserting it beside the other cost
    # columns would shift "Date" one place right, and every spreadsheet already
    # filled in from the previous template would import its dates as inventory.
    "Inventory (In Cr.)",
]
# The model field each template column feeds, in the same order.
UPLOAD_FIELDS = [
    "subsidiary_name", "country", "total_sales", "import_cha_cost",
    "ob_logistics_cost", "wh_cost", "wh_type", "period_date",
    "inventory_value",
]
# The preview round-trips every row through the browser as JSON; past this
# the sheet is almost certainly the wrong file, and memory grows with it.
MAX_UPLOAD_ROWS = 5000


def _is_blank_row(row):
    return all(c is None or str(c).strip() == "" for c in row)


def _parse_upload(fileobj):
    """Read an .xlsx and return (rows, errors) for the preview.

    read_only streams the sheet instead of loading every cell into memory.
    """
    wb = load_workbook(fileobj, data_only=True, read_only=True)
    try:
        rows, errors = [], []
        for i, row in enumerate(wb.active.iter_rows(min_row=2, values_only=True),
                                start=2):
            if _is_blank_row(row):
                continue
            if len(rows) >= MAX_UPLOAD_ROWS:
                errors.append("Only the first {} rows were read; split the "
                              "sheet to upload more.".format(MAX_UPLOAD_ROWS))
                break
            raw = dict(zip(UPLOAD_FIELDS, row))
            cleaned, row_errs = rows_service.clean_row(raw)
            problems = list(row_errs.values())
            rows.append({"row": i, **rows_service.to_json(cleaned),
                         "errors": problems, "valid": not problems})
            if problems:
                errors.append("Row {}: {}".format(i, "; ".join(problems)))
        return rows, errors
    finally:
        wb.close()


def _save_rows(rows, username):
    """Re-validate the previewed rows and insert the valid ones in one go.

    The browser's own "valid" flag is not trusted: every row is checked again
    here with the same rules the preview used. One bulk INSERT instead of one
    per row, inside a transaction so a failure leaves nothing half-saved.
    bulk_create skips save(), so the audit user is stamped explicitly.
    """
    entries = []
    for raw in rows:
        if not isinstance(raw, dict):
            continue
        cleaned, errors = rows_service.clean_row(raw)
        if not errors:
            entries.append(SubLogisticEntry(**cleaned, created_by=username,
                                            updated_by=username))
    with transaction.atomic():
        SubLogisticEntry.objects.bulk_create(entries, batch_size=500)
    return len(entries)


def _handle_save(request):
    try:
        rows = json.loads(request.POST.get("rows_json", "[]"))
    except (json.JSONDecodeError, TypeError):
        rows = None
    if not isinstance(rows, list):
        messages.error(request, "Invalid data — please re-upload and preview again.")
        return redirect("sub:upload")

    saved = _save_rows(rows, request.user.get_username())
    skipped = len(rows) - saved
    messages.success(request, "{} record{} saved successfully.".format(
        saved, _plural(saved)))
    if skipped:
        messages.warning(request, "{} row{} skipped because of errors.".format(
            skipped, _plural(skipped)))
    return redirect("sub:dashboard")


# ── Views ──────────────────────────────────────────────────────────────────────

@sub_login_required
@uses_components("data_table", "master_page")
def home(request):
    return render(request, "subsidiary_logistic/home.html", {
        "sub_role": sub_role(request.user),
    })


@sub_login_required
@uses_components("data_table", "master_page")
def dashboard(request):
    """Shell only — every figure arrives from dashboard_api.

    The aggregates live in services/dashboard.py so the dashboard, the JSON API
    and the Excel export all read one implementation and cannot drift apart on
    a percentage.
    """
    role = sub_role(request.user)
    return render(request, "subsidiary_logistic/dashboard.html", {
        "sub_role": role,
        "can_upload": role == MANAGER,
    })


@sub_login_required
def dashboard_api(request):
    """The whole dashboard in one response — KPIs, charts and the breakdown."""
    return JsonResponse(dashboard_service.build(request.GET))


EXPORT_HEADERS = ["Sr #", "Name of Subsidiary", "Country", "Import CHA Cost",
                  "OB Logistics Cost", "Warehouse Cost", "WH (Own / 3PL)",
                  "Sales", "Inventory", "Log Cost % (OB/Sales)",
                  "Overall % ((CHA+OB+WH)/Sales)"]
EXPORT_WIDTHS = [7, 30, 18, 18, 20, 18, 16, 16, 16, 22, 28]


@sub_login_required
def dashboard_export(request):
    """The breakdown as .xlsx, honouring the filters currently on screen.

    A real workbook, not an HTML table renamed .xls. The legacy exporter also
    printed a Total row of zeros — it read instance fields that were only
    populated while rendering the grid. Totals here come from the same service
    the page uses.
    """
    data = dashboard_service.build(request.GET)
    t = data["totals"]

    wb = Workbook()
    ws = wb.active
    ws.title = "Subsidiary Log Cost"
    _write_header(ws, EXPORT_HEADERS, EXPORT_WIDTHS)

    for r in data["breakdown"]:
        ws.append([r["sr_no"], r["subsidiary_name"] or "—", r["country"],
                   r["import_cha_cost"], r["ob_logistics_cost"], r["wh_cost"],
                   r["wh_type"] or "—", r["total_sales"], r["inventory_value"],
                   r["log_cost_pct"], r["overall_pct"]])

    ws.append(["", "Total", "", t["import_cha_cost"], t["ob_logistics_cost"],
               t["wh_cost"], "", t["total_sales"], t["inventory_value"],
               t["log_cost_pct"], t["overall_pct"]])
    total_font = Font(bold=True)
    total_fill = PatternFill("solid", fgColor="EEF2FB")
    for cell in ws[ws.max_row]:
        cell.font = total_font
        cell.fill = total_fill

    return _xlsx_response(
        wb, "subsidiary_log_cost_{}.xlsx".format(data["period"]["start"]))


@sub_require_manager
@uses_components("data_table", "master_page")
def upload(request):
    if request.method == "POST" and request.POST.get("action") == "save":
        return _handle_save(request)
    return render(request, "subsidiary_logistic/upload.html", {
        "sub_role": sub_role(request.user),
    })


@sub_require_manager
@require_POST
def upload_preview(request):
    """AJAX endpoint: receive .xlsx, parse, return JSON rows for preview."""
    f = request.FILES.get("excel_file")
    if not f:
        return JsonResponse({"error": "No file provided"}, status=400)
    if not f.name.lower().endswith(".xlsx"):
        return JsonResponse({"error": "Only .xlsx files are accepted"}, status=400)

    try:
        rows, errors = _parse_upload(f)
    except Exception:  # openpyxl raises many types for a damaged or fake .xlsx
        return JsonResponse({"error": "Could not read the file. Is it a valid "
                                      ".xlsx workbook?"}, status=400)

    valid_count = sum(1 for r in rows if r["valid"])
    return JsonResponse({
        "rows":        rows,
        "total":       len(rows),
        "valid":       valid_count,
        "error_count": len(rows) - valid_count,
        "errors":      errors,
    })


# Sample rows. Warehouse Cost and WH Type may be left blank; Subsidiary and
# Import CHA are shown filled so their format is clear.
TEMPLATE_SAMPLES = [
    ("Meril GmbH",         "GMBH",         "46.88", "0.41", "1.65", "0.73", "Own", "01-04-2026", "12.40"),
    ("Meril Brasil Ltda.", "Brazil",       "29.15", "0.33", "1.76", "0.71", "3PL", "01-04-2026", "8.15"),
    ("Meril Russia LLC",   "Russia",       "79.25", "",     "",     "",     "",    "01-04-2026", ""),
    ("Meril South Africa", "South Africa", "2.80",  "0.05", "0.22", "0.15", "3PL", "01-04-2026", "0.90"),
    ("Meril Turkey",       "Turkey",       "62.43", "0.19", "0.42", "0.28", "Own", "01-04-2026", ""),
]
TEMPLATE_WIDTHS = [28, 20, 22, 24, 26, 24, 18, 20, 20]


@sub_login_required
def template_download(request):
    """Download a styled .xlsx template."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Sub Logistics Data"
    _write_header(ws, UPLOAD_COLUMNS, TEMPLATE_WIDTHS)
    ws.row_dimensions[1].height = 22
    for sample in TEMPLATE_SAMPLES:
        ws.append(sample)
    return _xlsx_response(wb, "sub_logistics_template.xlsx")


# ═══════════════════════════════════════════════════════════════════════════
# RECORDS — browse, correct and remove uploaded rows
#
# The dashboard shows aggregates; this screen shows the individual rows behind
# them, numbered, so a bad upload can be found and taken out.
#
# Removal is a SOFT delete, which is the rule this model family sets out. The
# row stops counting towards every aggregate immediately (ActiveManager and the
# dashboard both filter on is_deleted) but stays recoverable, which matters
# when the thing being removed is a bulk upload someone may have got wrong.
# ═══════════════════════════════════════════════════════════════════════════

RECORD_PAGE_SIZES = [25, 50, 100, 200]
RECORD_SORTS = {
    "id", "subsidiary_name", "country", "total_sales", "import_cha_cost",
    "ob_logistics_cost", "wh_cost", "wh_type", "inventory_value",
    "period_date", "created_at",
}
# status param -> filter. Anything unrecognised shows everything, as "all" does.
_STATUS_FILTERS = {"active": {"is_deleted": False},
                   "deleted": {"is_deleted": True}}
# iexact: the dropdowns list one spelling per name (distinct_values).
_NAME_FILTERS = (("country", "country__iexact"),
                 ("subsidiary", "subsidiary_name__iexact"))
_DATE_FILTERS = (("date_from", "period_date__gte"),
                 ("date_to", "period_date__lte"))
# An upload batch: every row written in the same minute. There is no batch
# column, and created_at to the minute is a faithful stand-in because a bulk
# save writes all its rows in one statement.
BATCH_SPAN = timedelta(minutes=1)


def _param(params, key):
    return str(params.get(key) or "").strip()


def _iso_date(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None


def _parse_batch(value):
    """'YYYY-MM-DD HH:MM' -> aware datetime, or None."""
    try:
        start = datetime.strptime(value, "%Y-%m-%d %H:%M")
    except ValueError:
        return None
    return timezone.make_aware(start) if timezone.is_naive(start) else start


def _record_filters(params):
    """The exact-match lookups the query string asks for."""
    lookups = {}
    for key, lookup in _NAME_FILTERS:
        value = _param(params, key)
        if value:
            lookups[lookup] = value
    for key, lookup in _DATE_FILTERS:
        value = _iso_date(_param(params, key))
        if value:
            lookups[lookup] = value
    batch = _parse_batch(_param(params, "batch"))
    if batch:
        lookups.update(created_at__gte=batch, created_at__lt=batch + BATCH_SPAN)
    return lookups


def _records_qs(params):
    """All rows, deleted included — the status filter decides what shows."""
    status = _param(params, "status") or "active"
    qs = SubLogisticEntry.all_objects.filter(**_STATUS_FILTERS.get(status, {}))

    search = _param(params, "search")
    if search:
        qs = qs.filter(Q(subsidiary_name__icontains=search)
                       | Q(country__icontains=search))

    sort = _param(params, "sort")
    if sort.lstrip("-") not in RECORD_SORTS:
        sort = "-created_at"
    return qs.filter(**_record_filters(params)).order_by(sort, "-id")


def _num(value):
    return float(value) if value is not None else None


def _iso(value):
    return value.isoformat() if value else None


def _record_json(e, index):
    data = {
        "index": index,                 # position in the current listing
        "id": e.pk,                     # the stable database identifier
        "subsidiary_name": e.subsidiary_name or "",
        "country": e.country,
        "wh_type": e.wh_type or "",
        "period_date": _iso(e.period_date),
        "created_at": _iso(e.created_at),
        "created_by": e.created_by or "",
        "is_deleted": e.is_deleted,
        "deleted_by": e.deleted_by or "",
        "deleted_at": _iso(e.deleted_at),
        "log_cost_pct": e.log_cost_pct,
        "overall_pct": e.overall_pct,
    }
    data.update({field: _num(getattr(e, field))
                 for field, _label in rows_service.MONEY_FIELDS})
    return data


def _upload_batches():
    """Distinct upload minutes with their row counts, newest first.

    This is what makes "remove the upload I did not want" a single action
    rather than hunting for its rows one at a time.
    """
    rows = (SubLogisticEntry.all_objects
            .annotate(batch=TruncMinute("created_at"))
            .values("batch")
            .annotate(rows=Count("pk"),
                      live=Count("pk", filter=Q(is_deleted=False)))
            .order_by("-batch")[:40])

    out = []
    for r in rows:
        if not r["batch"]:
            continue
        stamp = timezone.localtime(r["batch"])
        removed = r["rows"] - r["live"]
        out.append({
            "value": stamp.strftime("%Y-%m-%d %H:%M"),
            "label": "{} — {} row(s){}".format(
                stamp.strftime("%d %b %Y, %H:%M"), r["rows"],
                ", {} already removed".format(removed) if removed else ""),
            "rows": r["rows"],
            "live": r["live"],
        })
    return out


def _page_args(params):
    try:
        page = max(1, int(params.get("page", 1)))
    except (TypeError, ValueError):
        page = 1
    try:
        size = int(params.get("page_size", 50))
    except (TypeError, ValueError):
        size = 50
    return page, (size if size in RECORD_PAGE_SIZES else 50)


@sub_login_required
@uses_components("data_table", "master_page", "modal")
def records(request):
    is_manager = sub_role(request.user) == MANAGER
    return render(request, "subsidiary_logistic/records.html", {
        "sub_role": sub_role(request.user),
        "can_delete": is_manager,
        # Correcting a figure changes every dashboard number that row feeds,
        # so it sits behind the same manager check as removing it.
        "can_edit": is_manager,
    })


@sub_login_required
def records_api(request):
    qs = _records_qs(request.GET)
    page, size = _page_args(request.GET)

    count = qs.count()
    start = (page - 1) * size
    rows = list(qs[start:start + size])

    base = SubLogisticEntry.all_objects.all()
    counts = base.aggregate(active=Count("pk", filter=Q(is_deleted=False)),
                            deleted=Count("pk", filter=Q(is_deleted=True)))
    return JsonResponse({
        "success": True,
        # Numbering continues across pages, so row 51 is 51 on page 2 rather
        # than restarting at 1 and making two rows look like the same record.
        "data": [_record_json(e, start + i + 1) for i, e in enumerate(rows)],
        "meta": {"page": page, "page_size": size, "count": count,
                 "pages": max(1, -(-count // size))},
        "options": {
            "countries": dashboard_service.distinct_values(base, "country"),
            "subsidiaries": dashboard_service.distinct_values(
                base, "subsidiary_name"),
            "batches": _upload_batches(),
            "page_sizes": RECORD_PAGE_SIZES,
        },
        "counts": counts,
    })


def _ids_from(request):
    """(ids, error). Only integer ids are kept, so a stray value cannot turn
    the lookup into a server error."""
    body, err = _json_body(request)
    if err:
        return None, err
    ids = body.get("ids")
    if isinstance(ids, list):
        ids = [i for i in ids if isinstance(i, int) or str(i).isdigit()]
    if not ids:
        return None, "Select at least one record."
    return ids, None


def _soft_delete(qs, username):
    """Soft-delete every live row in `qs` with one UPDATE; returns the count."""
    now = timezone.now()
    return qs.filter(is_deleted=False).update(
        is_deleted=True, deleted_by=username, deleted_at=now,
        updated_at=now, updated_by=username)


@sub_require_manager
@require_POST
def records_delete_api(request):
    """Soft-delete the selected rows."""
    ids, err = _ids_from(request)
    if err:
        return _fail(err)

    removed = _soft_delete(SubLogisticEntry.all_objects.filter(pk__in=ids),
                           request.user.get_username())
    return JsonResponse({
        "success": True, "removed": removed,
        "message": "{} record{} removed. They no longer count towards the "
                   "dashboard, and can be restored.".format(removed, _plural(removed)),
    })


@sub_require_manager
@require_POST
def records_restore_api(request):
    """Undo a soft delete."""
    ids, err = _ids_from(request)
    if err:
        return _fail(err)

    restored = SubLogisticEntry.all_objects.filter(
        pk__in=ids, is_deleted=True).update(
            is_deleted=False, deleted_by=None, deleted_at=None,
            updated_at=timezone.now(), updated_by=request.user.get_username())
    return JsonResponse({
        "success": True, "restored": restored,
        "message": "{} record{} restored.".format(restored, _plural(restored)),
    })


@sub_require_manager
@require_POST
def records_delete_batch_api(request):
    """Remove an entire upload in one action."""
    body, err = _json_body(request)
    if err:
        return _fail(err)

    start = _parse_batch(_param(body, "batch"))
    if not start:
        return _fail("That upload reference is not valid.")

    removed = _soft_delete(
        SubLogisticEntry.all_objects.filter(created_at__gte=start,
                                            created_at__lt=start + BATCH_SPAN),
        request.user.get_username())
    return JsonResponse({
        "success": True, "removed": removed,
        "message": "Upload of {} removed ({} record{}).".format(
            timezone.localtime(start).strftime("%d %b %Y, %H:%M"), removed,
            _plural(removed)),
    })


# ── Editing one row ────────────────────────────────────────────────────────────
#
# A single mistyped figure in a 200-row upload should not mean removing the
# upload and redoing it. Same "edit modal" contract as Logistics Performance:
# PUT the editable fields as JSON, get either
#   {"success": true}  or  {"success": false, "errors": {field: message}}
# so the modal can paint the message against the field that caused it. The
# rules are rows_service.clean_row — the same ones an upload is held to.

@sub_require_manager
def records_update_api(request, pk):
    """Correct the figures on one row, in place."""
    if request.method not in ("PUT", "POST"):
        return _fail("PUT required.", status=405)

    entry = SubLogisticEntry.all_objects.filter(pk=pk).first()
    if entry is None:
        return _fail("That record no longer exists.", status=404)

    # A removed row is out of every figure already; editing it would quietly
    # change history nobody is looking at. Restore first, then correct.
    if entry.is_deleted:
        return _fail("This record is removed. Restore it before editing.",
                     status=409)

    body, err = _json_body(request)
    if err:
        return _fail(err)

    cleaned, errors = rows_service.clean_row(body)
    if errors:
        return _fail("Please correct the highlighted field(s).", errors=errors)

    for field, value in cleaned.items():
        setattr(entry, field, value)
    # created_at is left alone on purpose: it is what groups a row into its
    # upload batch, and correcting a figure does not make the row a new upload.
    entry.save(update_fields=rows_service.FIELDS + ["updated_at"])

    return JsonResponse({
        "success": True,
        "id": entry.pk,
        "record": _record_json(entry, body.get("index") or 0),
        "message": "Record #{} updated. Dashboard figures now use the "
                   "corrected values.".format(entry.pk),
    })
