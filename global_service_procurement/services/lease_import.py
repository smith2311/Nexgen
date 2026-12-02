"""
Global Service Procurement — reading and writing the lease workbooks
─────────────────────────────────────────────────────────────────────────────
The lease sheets do not look like the purchase registers, so they get their
own reader, plugged into the same UploadSpec (preview → confirm) flow through
its ``reader`` hook. What is different, and where it is handled:

  1. The header is not on row 1. ORIX has a totals row above it (header on
     row 2), MIZZO a blank row and a totals row (header on row 3). The header
     row is whichever of the first five rows has an "SR.NO" cell, so the
     totals above it are never read as data.
  2. One workbook carries a sheet per financial year ("2025-2026 orix
     Summary", "2026-2027 orix summary"). Every sheet whose name contains one
     of the register's words is imported, and a row with no Year of its own
     takes the financial year from its sheet's name.
  3. MIZZO has two data columns with an empty header and repeats "Final Rate
     (Each Qty)" three times. Blank headers straight after an anchor are
     named positionally, and the nth repeat of a header is told apart as
     "<header> [n]" — see lease_columns.py.
  4. The 2026-2027 ORIX sheet has an extra empty column between Release Date
     and Stamp legal clarity. Columns are matched by header, not position, so
     it is simply not read.
  5. Formula errors (#REF!, #DIV/0!) sit in numeric cells. They carry no
     value to recover, so they are read as blank rather than failing the row.
  6. Totals lines inside the data (numbers but no text at all, not even an
     SR.NO) are skipped, as are fully blank rows. The source sheets are
     formatted down to row 1,048,576, so reading stops after a long run of
     blank rows instead of walking a million of them.

Nothing here writes to the database: rows come back in the shape
excel.read_workbook returns, and UploadSpec does the rest.
"""
import datetime as dt
import io
import re

from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font

from ..columns import normalise_header
from .excel import UploadError, _as_response, _write_header, parse_text

# Rows searched for the header. The specification says five.
HEADER_SCAN_ROWS = 5
HEADER_MARKER = normalise_header("SR.NO")

# Consecutive blank rows after which a sheet is taken to have ended.
MAX_BLANK_RUN = 500

_FY = re.compile(r"(20\d{2})\s*[-–/]\s*(20\d{2}|\d{2})")

_EXCEL_ERRORS = {"#REF!", "#DIV/0!", "#N/A", "#VALUE!", "#NAME?", "#NUM!",
                 "#NULL!", "#SPILL!", "#CALC!", "#GETTING_DATA"}


def fy_from_sheet(name):
    """
    "2025-2026 orix Summary" -> "2025-2026"; "2026 -2027 Mizzo " ->
    "2026-2027"; "FY 2025-26" -> "2025-2026". "" when the name carries none.
    """
    found = _FY.search(name or "")
    if not found:
        return ""
    start, end = found.groups()
    if len(end) == 2:
        end = start[:2] + end
    return "{}-{}".format(start, end)


def match_key(column):
    """The comparison key a column is found under in a header row."""
    return normalise_header(column.get("match") or column["header"])


def label_headers(cells, blank_after=None):
    """
    A header row -> one comparison key per cell.

    ``blank_after`` is ``{anchor header: [names]}``: the empty header cells
    immediately after the anchor take those names, in order. A named cell in
    between ends the run, so a blank elsewhere in the row stays blank.

    A header seen for the nth time (n >= 2) becomes "<header> [n]", which is
    how MIZZO's three "Final Rate (Each Qty)" columns are kept apart.
    """
    anchors = {normalise_header(k): [normalise_header(n) for n in v]
               for k, v in (blank_after or {}).items()}
    keys, pending, seen = [], [], {}
    for cell in cells:
        key = normalise_header(parse_text(cell))
        if key:
            pending = list(anchors.get(key, []))
        elif pending:
            key = pending.pop(0)
        if key:
            seen[key] = seen.get(key, 0) + 1
            if seen[key] > 1:
                key = "{} [{}]".format(key, seen[key])
        keys.append(key)
    return keys


def _find_header(worksheet):
    """``(row_number, cells)`` of the SR.NO row in the first five, or None."""
    for number, cells in enumerate(
            worksheet.iter_rows(min_row=1, max_row=HEADER_SCAN_ROWS,
                                values_only=True), start=1):
        if any(normalise_header(parse_text(c)) == HEADER_MARKER for c in cells):
            return number, cells
    return None


def _clean(value, column):
    """A raw cell, tidied before UploadSpec coerces it."""
    if isinstance(value, str):
        value = value.strip()
        if value.upper() in _EXCEL_ERRORS:
            return None
        return value
    if column.get("datelike") and isinstance(value, (dt.datetime, dt.date)):
        return value.strftime("%d.%m.%Y")
    return value


def _blank(value):
    return value is None or (isinstance(value, str) and not value.strip())


def read_lease_workbook(file_obj, filename, columns, *, sheet_words,
                        register, blank_after=None):
    """
    Parse every matching sheet of a lease workbook.

    Returns ``(rows, extra_headers)`` like excel.read_workbook: ``rows`` is a
    list of ``(excel_row_number, {field: raw value})``. Raises UploadError for
    a file-level problem, naming the sheet and the column.
    """
    ext = (filename or "").rsplit(".", 1)[-1].lower()
    if ext not in ("xlsx", "xls"):
        raise UploadError(
            'Unsupported file type ".{}" — upload an .xlsx or .xls file.'.format(ext))

    try:
        workbook = load_workbook(io.BytesIO(file_obj.read()),
                                 read_only=True, data_only=True)
    except Exception:
        raise UploadError(
            "Could not read the workbook. Re-save it as .xlsx and try again.")

    words = [w.casefold() for w in sheet_words]
    lookup = {match_key(c): c for c in columns}
    text_fields = [c["field"] for c in columns
                   if c["type"] in ("text", "longtext") and c["field"] != "year"]

    rows, extra, problems = [], [], []
    try:
        sheets = [ws for ws in workbook.worksheets
                  if any(w in ws.title.casefold() for w in words)]
        if not sheets:
            # A file saved from the template, or a single tab exported on its
            # own, may carry any sheet name. Take every sheet that has the
            # header at all; the column check below still decides.
            sheets = [ws for ws in workbook.worksheets if _find_header(ws)]
        if not sheets:
            raise UploadError(
                "No {} sheet found. The sheet name should contain {}, and "
                "its header row (the one starting SR.NO) must be within the "
                "first {} rows.".format(
                    register, " or ".join('"{}"'.format(w) for w in sheet_words),
                    HEADER_SCAN_ROWS))

        for worksheet in sheets:
            title = worksheet.title.strip()
            found = _find_header(worksheet)
            if found is None:
                problems.append(
                    'Sheet "{}": no header row — "SR.NO" was not found in the '
                    "first {} rows".format(title, HEADER_SCAN_ROWS))
                continue
            header_row, cells = found
            keys = label_headers(cells, blank_after)

            present = set(keys)
            missing = [c["header"] for c in columns if match_key(c) not in present]
            if missing:
                where = ' (sheet "{}")'.format(title) if len(sheets) > 1 else ""
                problems.extend("Missing column: {} in {} upload{}".format(
                    header.strip(), register, where) for header in missing)
                continue

            positions = {}
            for index, key in enumerate(keys):
                column = lookup.get(key)
                if column is not None and column["field"] not in positions.values():
                    positions[index] = column["field"]
                elif key and column is None:
                    label = parse_text(cells[index]) or key
                    if label not in extra:
                        extra.append(label)

            by_field = {c["field"]: c for c in columns}
            fiscal_year = fy_from_sheet(title)
            blank_run = 0
            for excel_row, values in enumerate(
                    worksheet.iter_rows(min_row=header_row + 1, values_only=True),
                    start=header_row + 1):
                if all(_blank(v) for v in values):
                    blank_run += 1
                    if blank_run >= MAX_BLANK_RUN:
                        break
                    continue
                blank_run = 0

                record = {}
                for index, field in positions.items():
                    raw = values[index] if index < len(values) else None
                    record[field] = _clean(raw, by_field[field])

                # A totals line: figures but no text anywhere and no SR.NO.
                if _blank(record.get("sr_no")) and all(
                        _blank(record.get(f)) for f in text_fields):
                    continue

                if _blank(record.get("year")) and fiscal_year:
                    record["year"] = fiscal_year
                rows.append((excel_row, record))
    finally:
        workbook.close()

    if problems:
        raise UploadError(
            "The file's columns do not match the {} template.\n".format(register)
            + "\n".join(problems))
    if not rows:
        raise UploadError("The file has no data rows below the header.")
    return rows, extra


# ── The blank template ──────────────────────────────────────────────────────

def build_lease_template(columns, sheet_title, filename, sample_rows=None,
                         notes=None):
    """
    The Download Template workbook: the exact headers, quirks included.

    Headers are written from the column list untouched — "PR " keeps its
    space, "4  Qtr in a year" its two — and MIZZO's repeated "Final Rate
    (Each Qty)" is written three times, as the source sheet has it. A column
    with a ``note`` carries it as a cell comment on its header, and the notes
    also go on a second sheet, which the upload ignores because its name
    matches no register.
    """
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = sheet_title[:31]
    _write_header(worksheet, columns)

    for index, column in enumerate(columns, start=1):
        if column.get("note"):
            comment = Comment(column["note"], "NexGen")
            comment.width, comment.height = 320, 110
            worksheet.cell(row=1, column=index).comment = comment

    for row_index, row in enumerate(sample_rows or [], start=2):
        for col_index, column in enumerate(columns, start=1):
            worksheet.cell(row=row_index, column=col_index,
                           value=row.get(column["field"], ""))

    if notes:
        sheet = workbook.create_sheet("Notes")
        sheet.column_dimensions["A"].width = 120
        for row_index, line in enumerate(notes, start=1):
            cell = sheet.cell(row=row_index, column=1, value=line)
            cell.font = Font(name="Calibri", size=11, bold=row_index == 1)
            cell.alignment = Alignment(wrap_text=True, vertical="top")

    return _as_response(workbook, filename)
