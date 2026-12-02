"""
reconciliation/master_bulk.py — bulk upload for the masters.
=============================================================================
Each master (Vertical Master, billing types, sales types, reason rules) has
its own template and its own upload; this module holds only what they share:
reading an uploaded sheet against a fixed set of columns, building the
template workbook, and reading TRUE/FALSE and health values.

The rules each row must satisfy live beside each master's one-row save view in
``views.py``, and the bulk path calls those same rules. A bulk upload that
checked less than the single-row form would be the easy way round them.

Every upload is all-or-nothing: rows are validated first, and nothing is
written unless every row passes. Uploads add and update; they never delete —
a row missing from the file is left as it is.
"""
import csv
import io

from django.http import HttpResponse
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

from core import sheet_safety

#: More rows than any master here holds; a guard against a wrong file.
MAX_ROWS = 2000

#: How many row errors the result banner names individually.
ERRORS_NAMED = 10

TRUE_VALUES = {"1", "true", "yes", "y"}
FALSE_VALUES = {"0", "false", "no", "n"}
HEALTH_VALUES = {"ok": "ok", "clear": "ok", "warn": "warn", "watch": "warn",
                 "bad": "bad", "exception": "bad"}

HEADER_FONT = Font(bold=True, color="1E2D40", size=11)
HEADER_FILL = PatternFill("solid", fgColor="EEF3FA")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class BulkError(ValueError):
    """The upload cannot be applied. ``str()`` is the message to show."""


def errors_message(errors, what):
    """One banner line from a list of ``"Row n: …"`` problems."""
    shown = " · ".join(errors[:ERRORS_NAMED])
    more = len(errors) - ERRORS_NAMED
    return (f"Nothing was saved — {len(errors)} row(s) in the {what} upload need "
            f"fixing. {shown}" + (f" · and {more} more." if more > 0 else ""))


def read_rows(uploaded, *, sheet_name, columns, required=()):
    """``[(row_number, {column: text})]`` from an uploaded .xlsx or UTF-8 .csv.

    Headings are matched case-insensitively and in any order; columns not in
    ``columns`` are ignored, and every name in ``required`` must be present.
    Blank rows are skipped. Values come back as stripped text.
    """
    if uploaded is None:
        raise BulkError("Choose the filled-in template first.")
    name = (uploaded.name or "").casefold()
    if name.endswith(".csv"):
        try:
            text = uploaded.read().decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise BulkError("Use a UTF-8 CSV file or the Excel template.") from exc
        rows = list(csv.reader(io.StringIO(text)))
    elif name.endswith(".xlsx"):
        try:
            workbook = load_workbook(uploaded, read_only=True, data_only=True)
        except Exception as exc:
            raise BulkError("The Excel file could not be read. Download a fresh "
                            "template and try again.") from exc
        try:
            sheet = (workbook[sheet_name] if sheet_name in workbook.sheetnames
                     else workbook.worksheets[0])
            rows = list(sheet.iter_rows(values_only=True))
        finally:
            workbook.close()
    else:
        raise BulkError("Upload the Excel template (.xlsx) or a UTF-8 CSV file.")

    if not rows:
        raise BulkError("The upload is empty.")
    headings = [str(value or "").strip().casefold() for value in rows[0]]
    missing = [column for column in required if column.casefold() not in headings]
    if missing:
        raise BulkError("Missing required column(s): " + ", ".join(missing) +
                        ". Download a fresh template.")
    positions = {column: headings.index(column.casefold())
                 for column in columns if column.casefold() in headings}

    result = []
    for row_number, row in enumerate(rows[1:], start=2):
        values = ["" if value is None else str(value).strip() for value in row]
        if not any(values):
            continue
        result.append((row_number, {
            column: values[position] if position < len(values) else ""
            for column, position in positions.items()
        }))
    if not result:
        raise BulkError("The file has no rows below the headings.")
    if len(result) > MAX_ROWS:
        raise BulkError(f"Upload no more than {MAX_ROWS:,} rows at one time.")
    return result


def boolean(value, *, default=None):
    """``True`` / ``False`` from TRUE/FALSE, yes/no, 1/0; ``default`` when blank.

    Raises ``ValueError`` for anything else, so the caller can name the row.
    """
    text = str(value or "").strip().casefold()
    if not text:
        if default is None:
            raise ValueError("is required (TRUE or FALSE)")
        return default
    if text in TRUE_VALUES:
        return True
    if text in FALSE_VALUES:
        return False
    raise ValueError("must be TRUE or FALSE")


def health(value):
    """``ok`` / ``warn`` / ``bad`` from those or Clear / Watch / Exception."""
    text = str(value or "").strip().casefold()
    if not text:
        return "ok"
    if text not in HEALTH_VALUES:
        raise ValueError("must be Clear, Watch or Exception (or ok, warn, bad)")
    return HEALTH_VALUES[text]


def yes_no(flag):
    return "TRUE" if flag else "FALSE"


def template_response(*, filename, sheet_name, columns, rows, guide, widths=None):
    """The download: the master's current rows on ``sheet_name``, plus a
    "Read me" sheet. Editing and re-uploading the file is the bulk edit."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = sheet_name
    sheet.append(columns)
    for cell in sheet[1]:
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
    for row in rows:
        sheet.append(list(row))
    sheet.freeze_panes = "A2"
    for index, column in enumerate(columns):
        width = (widths or {}).get(column) or max(14, min(48, len(column) + 6))
        sheet.column_dimensions[sheet.cell(row=1, column=index + 1).column_letter].width = width

    readme = workbook.create_sheet("Read me")
    readme.column_dimensions["A"].width = 120
    for line in guide:
        readme.append((line,))
    readme["A1"].font = Font(bold=True)

    stream = io.BytesIO()
    sheet_safety.neutralise_workbook(workbook).save(stream)
    response = HttpResponse(stream.getvalue(), content_type=XLSX)
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


COMMON_GUIDE = (
    "Uploads are all-or-nothing: every row is checked first, and if any row has a "
    "problem nothing is saved and the problem rows are listed.",
    "Uploads add and update only. A row you remove from this file is NOT deleted "
    "from the master — delete it on the screen if you mean to.",
    "Keep the heading row exactly as it is. Columns can be in any order.",
)
