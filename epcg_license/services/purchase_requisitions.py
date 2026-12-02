"""Part A machinery grid: the purchase-requisition bulk-upload template and
its parser.

The upload is the SAP purchase requisition dump exactly as SAP exports it:
the template carries the dump's own column titles, unchanged and in the same
order, so Production can upload the export as it is or paste it into the
template. Only a handful of the columns are read; the rest are ignored.

Every line's `Purchase Requisition` must be the request's indent. When the
form has no Indent No. yet, the file's first requisition becomes it, so a
brand-new, unsaved request can be filled from the dump too.

Uploading does not save anything — the same contract as the Part B PO
upload. The parse goes back to the browser as a preview; Confirm adds the
ready rows to the grid, where every value stays editable, and Part A is then
saved as usual.
"""
import io
from decimal import ROUND_HALF_UP, Decimal

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .purchase_orders import (
    HEADER_SEARCH_ROWS, UploadError, _date, _decimal, _key, _plain,
    _read_table, _text,
)

# The SAP purchase requisition dump's columns, exactly as SAP titles them.
# The template repeats them verbatim: do not rename, re-order or "tidy" these.
SAP_COLUMNS = (
    'Purchase Requisition', 'Item of Requisition', 'Plant',
    'Processing status', 'Deletion Indicator', 'Item Category',
    'Acct Assignment Cat.', 'Material', 'Short Text', 'Quantity Requested',
    'Unit of Measure', 'Deliv. Date Category', 'Purchasing Group',
    'Requisitioner', 'Release indicator', 'Release Date', 'Purchase Order',
    'Purchase Order Item', 'Purchase Order Date', 'Quantity Ordered',
    'Requisition Date', 'Vendor', 'Total Value', 'Currency',
)

# The columns read, by field. Everything else in the dump is ignored.
READ = {
    "indent": "Purchase Requisition",       # -> Indent No.
    "item": "Item of Requisition",
    "plant": "Plant",                       # -> Plant Location
    "deleted": "Deletion Indicator",        # flagged lines are skipped
    "material": "Material",                 # -> Material Code
    "description": "Short Text",            # -> Description
    "quantity": "Quantity Requested",       # -> Qty (whole number)
    "uom": "Unit of Measure",               # shown in the preview only
    "requisitioner": "Requisitioner",       # -> Indent Raised By
    "indent_date": "Requisition Date",      # -> Indent Date
}
REQUIRED_COLUMNS = ("indent",)

SHEET_TITLE = "Purchase Requisitions"
DATE_COLUMNS = {READ["indent_date"], "Release Date", "Purchase Order Date"}
MAX_LINES = 500
DATE_FORMAT = "dd-mm-yyyy"

# What happened to each SAP row, for the preview.
READY = "ready"         # becomes a machinery row
REPEAT = "repeat"       # the same requisition item again
EXISTS = "exists"       # its material is already in the grid
DELETED = "deleted"     # SAP marks the line deleted
REJECTED = "rejected"   # Purchase Requisition is not this request's indent
SKIPPED = "skipped"     # no Purchase Requisition — a blank or totals row

_TRUE = {"true", "x", "1", "yes", "y"}


# ═════════════════════════════════════════════════════════════════════════════
# TEMPLATE
# ═════════════════════════════════════════════════════════════════════════════

def build_template(indent_no=""):
    """The upload template, as xlsx bytes: the SAP dump's headings, as is."""
    wb = Workbook()
    ws = wb.active
    ws.title = SHEET_TITLE

    head_fill = PatternFill("solid", fgColor="0B1F3A")
    read_fill = PatternFill("solid", fgColor="1D4ED8")
    thin = Side(style="thin", color="B7C3D0")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    read = set(READ.values())

    for col, heading in enumerate(SAP_COLUMNS, start=1):
        cell = ws.cell(row=1, column=col, value=heading)
        cell.font = Font(bold=True, color="FFFFFF")
        # The columns the platform reads stand out; the titles stay as SAP's.
        cell.fill = read_fill if heading in read else head_fill
        cell.border = border
        cell.alignment = Alignment(vertical="center", horizontal="center")
        letter = get_column_letter(col)
        ws.column_dimensions[letter].width = (
            40 if heading == READ["description"] else 18)
        if heading in DATE_COLUMNS:
            for row in range(2, 202):
                ws.cell(row=row, column=col).number_format = DATE_FORMAT
    ws.freeze_panes = "B2"

    notes = wb.create_sheet("Instructions")
    notes.column_dimensions["A"].width = 110
    for line in (
        "Machinery requirement upload — SAP purchase requisition dump"
        + (f" · Indent {indent_no}" if indent_no else ""),
        "",
        "• The columns are the SAP purchase requisition dump's, exactly. Paste "
        "the SAP export under the headings, or upload the SAP export itself.",
        "• Purchase Requisition must be the request's Indent No. on every "
        "line. If Part A has no Indent No. yet, the file's first requisition "
        "becomes it.",
        "• Read from the file: Purchase Requisition (Indent No.), Requisition "
        "Date (Indent Date), Requisitioner (Indent Raised By), Material "
        "(Material Code), Short Text (Description), Quantity Requested (Qty), "
        "Plant (Plant Location). The other columns are ignored.",
        "• Qty is a whole number; a decimal quantity is rounded and flagged.",
        "• Lines marked in Deletion Indicator are skipped. A requisition item "
        "repeated in the file is counted once.",
        "• HSN Code, Application / Function, Goods to be produced, Type and "
        "Used for are not in the dump: fill them in the grid, then save.",
    ):
        notes.append([line])
    notes["A1"].font = Font(bold=True, size=12)

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


# ═════════════════════════════════════════════════════════════════════════════
# UPLOAD
# ═════════════════════════════════════════════════════════════════════════════

def _read_rows(file_obj, filename):
    """[(excel_row, {field: raw})] for every row under the heading row."""
    table = _read_table(file_obj, filename)
    if not table:
        raise UploadError("The file is empty.")

    by_heading = {_key(heading): field for field, heading in READ.items()}
    header_at, header = None, None
    for index, values in enumerate(table[:HEADER_SEARCH_ROWS]):
        mapped = [by_heading.get(_key(v)) for v in values]
        if "indent" in mapped:
            header_at, header = index, mapped
            break
    if header is None:
        raise UploadError("This file does not have the SAP purchase "
                          "requisition columns. Download the template and "
                          "fill that in.")
    missing = [READ[f] for f in REQUIRED_COLUMNS if f not in header]
    if missing:
        raise UploadError(f"The column {', '.join(missing)} is missing. Keep "
                          "the template's headings exactly as they are.")

    rows = []
    for number, values in enumerate(table[header_at + 1:], start=header_at + 2):
        data = {}
        for field, value in zip(header, values):
            if field and field not in data:
                data[field] = value
        rows.append((number, data))
    return rows


def _whole(value):
    """(int or None, notes). The grid's Qty is a positive whole number."""
    number, ok = _decimal(value)
    if not ok:
        return None, [f"Quantity Requested '{_text(value)}' is not a number "
                      "— enter Qty in the grid."]
    if number is None:
        return None, []
    whole = int(number.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if whole <= 0:
        return None, [f"Quantity Requested {_plain(number)} is not above "
                      "zero — enter Qty in the grid."]
    if whole != number:
        return whole, [f"Quantity Requested {_plain(number)} rounded to "
                       f"{whole}."]
    return whole, []


def _preview_line(number, data):
    """One SAP row as the preview shows it, before its status is decided."""
    quantity, notes = _whole(data.get("quantity"))
    indent_date, ok_date = _date(data.get("indent_date"))
    if not ok_date:
        notes.append(f"Requisition Date '{_text(data.get('indent_date'))}' is "
                     "not a date.")
    description = _text(data.get("description"))
    if not description:
        notes.append("Short Text is blank — Description is required.")
    return {
        "row": number,
        "purchase_req": _text(data.get("indent")),
        "item": _text(data.get("item")),
        "material_code": _text(data.get("material")),
        "description": description,
        "quantity": quantity,
        "uom": _text(data.get("uom")),
        "plant": _text(data.get("plant")),
        "requisitioner": _text(data.get("requisitioner")),
        "indent_date": indent_date.isoformat() if indent_date else "",
        "deleted": _text(data.get("deleted")).casefold() in _TRUE,
        "status": READY, "reason": "", "notes": notes,
    }


def _rule_out(line, own, in_grid):
    """(status, reason) for a row that will not be added, or (None, '')."""
    if not line["purchase_req"]:
        return SKIPPED, "No Purchase Requisition — not a requisition line."
    if line["purchase_req"].casefold() != own.casefold():
        return REJECTED, (f"Purchase Requisition {line['purchase_req']} is "
                          f"not this request's indent {own}.")
    if line["deleted"]:
        return DELETED, "Marked deleted in SAP (Deletion Indicator)."
    material = line["material_code"].casefold()
    if material and material in in_grid:
        return EXISTS, (f"Material {line['material_code']} is already in "
                        "the machinery grid.")
    return None, ""


def parse_upload(file_obj, filename, indent_no="", existing_materials=()):
    """The upload's preview: every SAP row with what will happen to it, plus
    the machinery rows and Part A header values that Confirm fills in.

    Returns {"rows", "header", "preview", "summary"}. `rows` holds only what
    is ready to add. `indent_no` is what the form holds now (may be blank);
    `existing_materials` are the material codes already in the grid.

    Raises UploadError only when the file cannot be used at all.
    """
    table = _read_rows(file_obj, filename)
    if len(table) > MAX_LINES:
        raise UploadError(f"At most {MAX_LINES} rows can be uploaded at once.")
    in_grid = {str(m).strip().casefold() for m in existing_materials if m}

    own = (indent_no or "").strip()
    if not own:
        # A fresh request: the file's first requisition is the indent.
        own = next((_text(d.get("indent")) for _n, d in table
                    if _text(d.get("indent"))), "")
    if not own:
        raise UploadError("No Purchase Requisition found in the file.")

    rows, preview, first_of_item = [], [], {}
    header = {"indent_no": own, "indent_date": "", "indent_raised_by": ""}
    for number, data in table:
        if not any(_text(v) for v in data.values()):
            continue                        # an empty row: not worth a line
        line = _preview_line(number, data)
        preview.append(line)
        status, reason = _rule_out(line, own, in_grid)
        if status:
            line.update(status=status, reason=reason, notes=[])
            continue
        item_key = line["item"] or (line["material_code"], line["description"])
        if item_key in first_of_item:
            line.update(status=REPEAT, notes=[], reason=(
                f"Same requisition item as row {first_of_item[item_key]} — "
                "counted once."))
            continue
        first_of_item[item_key] = number
        header["indent_date"] = header["indent_date"] or line["indent_date"]
        header["indent_raised_by"] = (header["indent_raised_by"]
                                      or line["requisitioner"])
        rows.append({
            "id": None,
            "description": line["description"],
            "material_code": line["material_code"],
            "quantity": line["quantity"],
            "plant_location": line["plant"],
        })

    if not preview:
        raise UploadError("No rows found under the headings — the file is "
                          "empty.")
    summary = {status: sum(1 for p in preview if p["status"] == status)
               for status in (READY, REPEAT, EXISTS, DELETED, REJECTED,
                              SKIPPED)}
    summary.update(total=len(preview), indent=own)
    return {"rows": rows, "header": header, "preview": preview,
            "summary": summary}
