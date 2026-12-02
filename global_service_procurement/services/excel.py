"""
Global Service Procurement — Excel reading, validation, template and export
─────────────────────────────────────────────────────────────────────────────
Every upload in this module goes through ``read_workbook`` and every download
through ``build_template`` / ``build_export``, so the column names a user
uploads, the column names in the blank template and the column names in an
export are the same strings from columns.py by construction.

The specification's upload rules, and where each one lives:

    1. .xlsx / .xls only                    -> read_workbook
    2. strict header validation, per-column
       error ("Missing column: Coll. No.")  -> validate_headers
    3. skip fully-empty rows                -> read_workbook
    4. parse Excel serial or string dates   -> parse_date
    5. per-row insert/update/failure reason -> the caller (views_api)
    6. Download Template button             -> build_template
"""
import datetime as dt
import io
import re
from decimal import Decimal, InvalidOperation

from django.http import HttpResponse
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from ..columns import by_header, header_names, normalise_header

MAX_UPLOAD_BYTES = 10 * 1024 * 1024   # 10 MB, matching the other NexGen uploads

XLSX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

# Header styling — the navy used by every other NexGen template download.
_HDR_FILL = PatternFill("solid", fgColor="0B1F3A")
_HDR_FONT = Font(bold=True, color="FFFFFF", name="Calibri", size=11)
_HDR_ALIGN = Alignment(horizontal="center", vertical="center", wrap_text=True)


class UploadError(Exception):
    """A problem with the file as a whole — wrong type, no header, no rows."""


# ── Value parsing ───────────────────────────────────────────────────────────

# Anything that is not a digit, sign, decimal point or exponent. Strips the
# thousands separators, currency symbols and stray "%" that hand-maintained
# sheets carry in otherwise numeric columns.
_NUM_NOISE = re.compile(r"[^0-9eE.,+\-]")

# Date spellings seen in these sheets, most specific first. Two-digit years
# come last so "01-02-25" is read as d-m-y rather than y-m-d.
_DATE_FORMATS = (
    "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%m/%d/%Y",
    "%d.%m.%Y", "%d-%b-%Y", "%d %b %Y", "%b %d, %Y",
    "%Y/%m/%d", "%d-%b-%y", "%d-%m-%y", "%d/%m/%y",
)

# Excel's day zero. Excel wrongly treats 1900 as a leap year, so serials from
# 61 upwards are one day ahead of a naive count — the offset below is the
# standard correction, and serials under 61 are ambiguous anyway (they are
# 1900 dates, which never appear in a purchase register).
_EXCEL_EPOCH = dt.date(1899, 12, 30)


def parse_date(value):
    """Excel serial, datetime, or string -> ``datetime.date``.

    Returns None for a blank. Raises ValueError with a readable message for
    something that is present but is not a date, so the row can be reported
    rather than silently emptied.
    """
    if value is None or value == "":
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value

    # A date-formatted cell read by openpyxl with data_only=True already
    # arrives as a datetime; a serial reaches us only from a General-formatted
    # cell or a CSV-ish export.
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        serial = int(value)
        if 61 <= serial <= 60000:
            return _EXCEL_EPOCH + dt.timedelta(days=serial)
        raise ValueError('"{}" is not a date'.format(value))

    raw = str(value).strip()
    if not raw:
        return None
    # Excel sometimes hands over "2025-04-01 00:00:00".
    raw = raw.split(" 00:00:00")[0].strip()
    for fmt in _DATE_FORMATS:
        try:
            return dt.datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    if raw.isdigit():
        return parse_date(int(raw))
    raise ValueError('"{}" is not a date'.format(value))


_NOT_A_NUMBER = '"{}" is not a number'


def parse_decimal(value):
    """Text or number -> ``Decimal``. Blank -> None.

    Tolerates the shapes a hand-kept sheet produces: "1,234.50", "₹1234.50",
    "12.5%", "(450)" for a negative, and a bare "-" or "NA" for "not filled".
    """
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError(_NOT_A_NUMBER.format(value))
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, float)):
        return Decimal(str(value))

    raw = str(value).strip()
    if not raw or raw in {"-", "--", "—", "NA", "N/A", "na", "n/a"}:
        return None

    negative = raw.startswith("(") and raw.endswith(")")
    cleaned = _NUM_NOISE.sub("", raw).replace(",", "")
    if not cleaned or cleaned in {"+", "-", ".", "e", "E"}:
        raise ValueError(_NOT_A_NUMBER.format(value))
    try:
        parsed = Decimal(cleaned)
    except InvalidOperation:
        raise ValueError(_NOT_A_NUMBER.format(value))
    return -parsed if negative and parsed > 0 else parsed


def parse_int(value):
    """Text or number -> int. Blank -> None. Accepts Excel's "12.0"."""
    parsed = parse_decimal(value)
    if parsed is None:
        return None
    if parsed != parsed.to_integral_value():
        raise ValueError('"{}" is not a whole number'.format(value))
    return int(parsed)


def parse_text(value):
    """Anything -> a trimmed string. Excel's numeric "12.0" keeps its shape as
    "12" so a PO number typed as a number does not gain a decimal tail."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (dt.datetime, dt.date)):
        return value.strftime("%d-%m-%Y")
    return str(value).strip()


def coerce(value, column):
    """Parse one cell according to its column spec. Raises ValueError."""
    kind = column["type"]
    if kind == "date":
        return parse_date(value)
    if kind == "decimal":
        return parse_decimal(value)
    if kind == "int":
        return parse_int(value)
    parsed = parse_text(value)
    # CharField columns have a hard length; truncating quietly would corrupt
    # the data, so an over-long value is an error the uploader can see.
    limit = column.get("max_length")
    if limit and len(parsed) > limit:
        raise ValueError("longer than {} characters".format(limit))
    return parsed


# ── Reading ─────────────────────────────────────────────────────────────────

def validate_headers(found, columns):
    """
    Compare a file's header row against the expected columns.

    Returns a list of human-readable problems, empty when the file is good.
    Missing columns are reported one per line and named with their exact
    spelling — that is the "Missing column: Coll. No." message the
    specification asks for. Extra columns are reported too but as information;
    the caller decides whether to reject on them (this module does not, so a
    sheet carrying an extra working column still uploads).
    """
    seen = {normalise_header(h) for h in found if normalise_header(h)}
    problems = []
    for column in columns:
        # A worked-out column (``computed``) or one with a fallback
        # (``optional``) may be left off the sheet.
        if column.get("computed") or column.get("optional"):
            continue
        # A column present under an older name (an ``alias``) is present.
        if not any(normalise_header(name) in seen
                   for name in header_names(column)):
            problems.append("Missing column: {}".format(column["header"]))
    return problems


def _open_workbook(file_obj, filename):
    """The uploaded file as an openpyxl workbook. Raises UploadError."""
    ext = (filename or "").rsplit(".", 1)[-1].lower()
    if ext not in ("xlsx", "xls"):
        raise UploadError(
            'Unsupported file type ".{}" — upload an .xlsx or .xls file.'.format(ext))
    try:
        return load_workbook(io.BytesIO(file_obj.read()),
                             read_only=True, data_only=True)
    except Exception:
        raise UploadError(
            "Could not read the workbook. Re-save it as .xlsx and try again.")


def _pick_sheet(workbook, sheet_name):
    """The sheet called ``sheet_name`` (ignoring case and spacing), else the
    first one. Falling back rather than failing: a user who exported just
    their own tab should not be told the sheet is missing."""
    if sheet_name:
        wanted = normalise_header(sheet_name)
        for name in workbook.sheetnames:
            if normalise_header(name) == wanted:
                return workbook[name]
    return workbook.active


def _header_positions(found, columns):
    """``({column index: field}, extra_headers)`` for a validated header row."""
    lookup = by_header(columns)
    positions = {}
    for index, header in enumerate(found):
        column = lookup.get(normalise_header(header))
        # First occurrence wins, so a sheet that repeats a header (Excel
        # does this on a bad copy-paste) reads the leftmost one.
        if column is not None and column["field"] not in positions.values():
            positions[index] = column["field"]
    extra = [h for h in found if h and normalise_header(h) not in lookup]
    return positions, extra


def _data_rows(worksheet, positions):
    """``[(excel_row_number, {field: raw value})]`` below the header."""
    rows = []
    for excel_row, values in enumerate(
            worksheet.iter_rows(min_row=2, values_only=True), start=2):
        # Rule 3 — a fully empty row is skipped, not reported as an error.
        if all(v is None or str(v).strip() == "" for v in values):
            continue
        rows.append((excel_row, {field: values[index] if index < len(values) else None
                                 for index, field in positions.items()}))
    return rows


def read_workbook(file_obj, filename, columns, sheet_name=None):
    """
    Parse an uploaded workbook into ``(rows, extra_headers)``.

    ``rows`` is a list of ``(excel_row_number, {field: raw_cell_value})``.
    Values are the *raw* cell objects; coercion happens per row in the caller
    so one bad cell fails one row instead of the whole file.

    Only the columns declared in ``columns`` are extracted, matched by
    normalised header, so a re-ordered sheet still reads correctly and a sheet
    with extra working columns is not rejected for them.

    Raises UploadError for a file-level problem: wrong extension, unreadable
    workbook, missing sheet, no header row, no data rows, or a header row that
    fails validate_headers.
    """
    workbook = _open_workbook(file_obj, filename)
    try:
        worksheet = _pick_sheet(workbook, sheet_name)

        head_row = next(worksheet.iter_rows(min_row=1, max_row=1, values_only=True), None)
        if head_row is None:
            raise UploadError("The first row of the sheet must be the column header.")

        found = [parse_text(cell) for cell in head_row]
        problems = validate_headers(found, columns)
        if problems:
            raise UploadError(
                "The file's columns do not match the template.\n"
                + "\n".join(problems))

        positions, extra = _header_positions(found, columns)
        rows = _data_rows(worksheet, positions)
    finally:
        workbook.close()

    if not rows:
        raise UploadError("The file has no data rows below the header.")

    return rows, extra


# ── Writing ─────────────────────────────────────────────────────────────────

def _write_header(worksheet, columns):
    for index, column in enumerate(columns, start=1):
        cell = worksheet.cell(row=1, column=index, value=column["header"])
        cell.fill = _HDR_FILL
        cell.font = _HDR_FONT
        cell.alignment = _HDR_ALIGN
        worksheet.column_dimensions[get_column_letter(index)].width = column["width"]
    worksheet.row_dimensions[1].height = 30
    worksheet.freeze_panes = "A2"


def _as_response(workbook, filename):
    response = HttpResponse(content_type=XLSX_CONTENT_TYPE)
    response["Content-Disposition"] = 'attachment; filename="{}"'.format(filename)
    workbook.save(response)
    return response


def build_template(columns, sheet_title, filename, sample_rows=None):
    """
    A blank workbook carrying exactly the expected headers.

    This is what the "Download Template" button returns. Sample rows are
    optional and are written as text so the file round-trips through the
    upload validator unchanged.
    """
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = sheet_title[:31]      # Excel's sheet-name limit
    _write_header(worksheet, columns)

    for row_index, row in enumerate(sample_rows or [], start=2):
        for col_index, column in enumerate(columns, start=1):
            worksheet.cell(row=row_index, column=col_index,
                           value=row.get(column["field"], ""))

    return _as_response(workbook, filename)


def build_export(columns, records, sheet_title, filename):
    """
    Export rows to Excel under the exact same headers as the template.

    ``records`` is an iterable of dicts keyed by model field name — normally
    a ``.values()`` queryset, which keeps this streaming-friendly for a large
    register.
    """
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = sheet_title[:31]
    _write_header(worksheet, columns)

    for row_index, record in enumerate(records, start=2):
        for col_index, column in enumerate(columns, start=1):
            value = record.get(column["field"])
            if isinstance(value, Decimal):
                value = float(value)
            worksheet.cell(row=row_index, column=col_index, value=value)

    return _as_response(workbook, filename)
