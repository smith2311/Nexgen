"""
reconciliation/master_backup.py — backup downloads for the masters.
=============================================================================
A backup of a master is two things in one workbook:

* **Its upload sheet** — the same sheet name and columns as that master's
  bulk-upload template. Uploading the backup file on the master's page puts
  those rows back, because the bulk upload reads its own sheet by name and
  ignores every other sheet. The all-masters backup holds all four upload
  sheets, so the one file restores any of them.
* **Every field of every row** — IDs, inactive rows, timestamps, who created
  each row, and verticals that have no GSTIN yet: things the upload sheet does
  not carry. This sheet is the record; it is not read back by any upload.

Nothing here writes to the database.
"""
import json
from dataclasses import dataclass
from datetime import date, datetime

from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Font

from .master_bulk import HEADER_FILL, HEADER_FONT


@dataclass(frozen=True)
class Spec:
    """One master, as its backup sees it."""

    key: str
    title: str
    file_label: str
    permission: object          # roles.<check>(user) -> bool
    sheet: str                  # the bulk-upload sheet name
    columns: tuple              # the bulk-upload columns
    rows: object                # () -> [tuple, ...] in ``columns`` order
    models: tuple               # ((Model, "Sheet label"), ...)


def _cell_value(value):
    """A value openpyxl can write and Excel will show as it is stored."""
    if isinstance(value, datetime):
        if timezone.is_aware(value):
            value = timezone.localtime(value)
        return value.replace(tzinfo=None)
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    if value is None or isinstance(value, (str, int, float, bool, date)):
        return value
    return str(value)


def _append(sheet, values):
    """Append a row. Text that starts with "=" stays text, never a formula."""
    sheet.append([_cell_value(value) for value in values])
    for cell in sheet[sheet.max_row]:
        if isinstance(cell.value, str) and cell.value.startswith("="):
            cell.data_type = "s"


def _header(sheet, columns, widths=None):
    _append(sheet, columns)
    for index, cell in enumerate(sheet[1]):
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        width = (widths or {}).get(columns[index]) or max(12, min(44, len(str(columns[index])) + 6))
        sheet.column_dimensions[cell.column_letter].width = width
    sheet.freeze_panes = "A2"


def _field_rows(model):
    """``(headings, rows)`` — every concrete field of every row of ``model``."""
    fields = list(model._meta.concrete_fields)
    related = [field.name for field in fields if field.is_relation]
    headings = [field.name for field in fields]
    rows = []
    for obj in model.objects.select_related(*related).order_by("pk"):
        values = []
        for field in fields:
            if field.is_relation:
                target = getattr(obj, field.name)
                values.append("" if target is None else
                              getattr(target, "username", None) or str(target))
            else:
                values.append(getattr(obj, field.attname))
        rows.append(values)
    return headings, rows


def _sheet_title(label):
    return f"{label} (all fields)"[:31]


def workbook(specs, *, actor):
    """The backup workbook for ``specs`` — upload sheets first, then detail."""
    book = Workbook()
    readme = book.active
    readme.title = "Read me"
    readme.column_dimensions["A"].width = 120
    stamp = timezone.localtime().strftime("%d %b %Y, %H:%M")
    who = getattr(actor, "get_username", lambda: "")() or ""
    lines = [
        "3 Way Reconciliation — master data backup",
        f"Taken {stamp} by {who}." if who else f"Taken {stamp}.",
        "",
        "To restore a master: open that master's page and upload this file in its "
        "Bulk upload panel. The upload reads only its own sheet (named below) and "
        "ignores the rest, so the same file works on every master page.",
        "A restore adds and updates rows; it never deletes. Rows added after this "
        "backup stay unless you remove them on the screen.",
        "Reason rules are matched by ID. A rule deleted since the backup has no ID "
        "to match — clear its ID cell to add it back as a new rule.",
        "The \"(all fields)\" sheets are the full record — IDs, inactive rows, "
        "timestamps, who created each row. They are for reference and are not read "
        "by any upload.",
        "",
        "Sheets in this file:",
    ]
    for spec in specs:
        lines.append(f"  • {spec.sheet} — upload sheet for {spec.title}")
        for _model, label in spec.models:
            lines.append(f"  • {_sheet_title(label)} — every field, every row")
    for line in lines:
        readme.append((line,))
    readme["A1"].font = Font(bold=True, size=13)

    for spec in specs:
        sheet = book.create_sheet(spec.sheet)
        _header(sheet, spec.columns)
        for row in spec.rows():
            _append(sheet, row)
    for spec in specs:
        for model, label in spec.models:
            headings, rows = _field_rows(model)
            sheet = book.create_sheet(_sheet_title(label))
            _header(sheet, headings)
            for row in rows:
                _append(sheet, row)
    return book
