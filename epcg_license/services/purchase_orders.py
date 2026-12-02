"""Part B purchase-order grid: the bulk-upload template and its parser.

The upload is the SAP purchase-order line report exactly as SAP exports it:
the template carries the report's own column titles, unchanged and in the
same order, so Purchase can upload the export as it is or paste it into the
template. Only a handful of the columns are read; the rest are ignored.

Each line's `Purchase Req.` must be this request's indent (Part A); a line
raised against another indent is rejected, so it cannot reach this request.

One file fills two grids:
  * Purchase Orders — one row per `Purchasing Doc.`
  * Capital Goods   — one row per PO line (`Purchasing Doc.` + `Item`)

SAP repeats a PO line once per goods movement (103, 105, …), so lines are
de-duplicated on PO + item. The port is not in the export and is still
picked in the grid.

Uploading does not save anything. The parse goes back to the browser as a
preview — every SAP row with its status and the reason — and only on Confirm
do the ready rows join the grids; Purchase then picks the port and saves
Part B as usual, one save path whether a PO was typed or uploaded.
"""
import csv
import io
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .. import countries

# The SAP PO line report's columns, exactly as SAP titles them. The template
# repeats them verbatim: do not rename, re-order or "tidy" these.
SAP_COLUMNS = (
    'Purchasing Doc.', 'Item', 'Document Date', 'Vendor', 'Material',
    'Short Text', 'Order Unit', 'BED(Cr)', 'PO Quantity(OU)', 'Deletion Ind.',
    'Add.Custm.Duty(Cr)', 'Price Unit', 'Currency', 'Net Price(DC)',
    'Net Amount', 'Net Value(DC)', 'Item Category', 'Supplying Plant',
    'Country Name', 'Base Unit', 'Vend.Misc', 'Pack.& Handl.',
    'Erec/Inst/Train', 'NLP Per Unit', 'Miscellaneous', 'NLP',
    'Net Value(LC)', 'Exchange Rate', 'Order Price Un.', 'Payment Terms',
    'Explanation of Term', 'Tax code', 'Count', 'Name', 'Purchase Req.',
    'Requisn Date', 'Days1', 'Days2', 'Days3', 'Control indicator',
    'Movement Type', 'Plant', 'Material Type', 'Base Amount', 'Discount',
    'Doc. Category', 'Purchasing Org.', 'Doc. condition', 'Company Code',
    'GR-Based IV', 'HSN Code', 'Deliverd(OU)', 'Open GR Qty(OU)',
    'Open IR Qty(OU)', 'Open GR Val(DC)', 'Open IR Val(DC)',
    'Vendor Mat. No.', 'Returns Item', 'Deliv. Compl.', 'HCESS(Cr)',
    'HCESS(NCr)', 'Serv.Tax', 'Add.CST', 'Add.Custm.Duty(NCr)', 'Add.VAT(Cr)',
    'Add.VAT(NCr)', 'CESS(Cr)', 'CESS(NCr)', 'CGST Amount', 'CHA Misc',
    'Changed on', 'Clear & Fwd.', 'CST', 'Custm.Duty', 'CVD(Cr)', 'CVD(NCr)',
    'Delivery Date', 'Dev.Chrg', 'F&F AirSea', 'F&F Dest', 'F&F Misc',
    'HCESS(BCD+CVD)', 'IGST Amount', 'Insurance', 'Landing Chrg',
    'Local Freight', 'Matl Category', 'Material Group', 'Octroi',
    'Document Type', 'Release Date', 'Serv.CESS', 'Serv.HCESS',
    'Servc.Chrg(CHA))', 'Servc.Chrg(Dest)', 'SGST Amount', 'Surcharge',
    'VAT(Cr)', 'VAT(NCr)', 'Agency Chrg', 'BED(NCr)', 'CESS(BCD+CVD)',
    'Purch. Group', 'Req.Track.No', 'Tax Number 3', 'BED(%)', 'CESS(%)',
    'HCESS(%)', 'Serv.Tax(%)', 'Serv.CESS(%)', 'Serv.HCESS(%)',
    'Custm.Duty(%)', 'CVD(%)', 'CESS(BCD+CVD%)', 'HCESS(BCD+CVD%)',
    'Add.Custm.Duty(%)', 'VAT/CST(%)', 'Add.VAT/CST(%)', 'IGST RATE',
    'CGST RATE', 'SGST RATE', 'Gross Amount', 'Collective No',
    'Requisitioner', 'Dispatch Mode', 'Delivery Terms', 'Contact Person',
    'Contact E-mail', 'Contact Phone No.',
)

# The columns read, by field. Everything else in the export is ignored.
READ = {
    "po_no": "Purchasing Doc.",
    "item": "Item",
    "po_date": "Document Date",
    "delivery_date": "Delivery Date",
    "supplier": "Name",
    "country": "Country Name",
    "indent": "Purchase Req.",
    "description": "Short Text",
    "material": "Material",                 # the asset code in Part II
    "hsn_code": "HSN Code",
    "quantity": "PO Quantity(OU)",
    "uom": "Order Unit",
    "net_price": "Net Price(DC)",
    "price_unit": "Price Unit",
    "currency": "Currency",
    "movement_type": "Movement Type",       # shown in the preview only
}
# Without these the file cannot be matched to the request or split into POs.
REQUIRED_COLUMNS = ("po_no", "indent")

SHEET_TITLE = "Purchase Orders"
DATE_COLUMNS = {READ["po_date"], READ["delivery_date"]}
MAX_POS = 200
MAX_LINES = 2000
DATE_FORMAT = "dd-mm-yyyy"
# How far down an uploaded file is searched for the heading row.
HEADER_SEARCH_ROWS = 15

# SAP spellings that differ from the grid's country list.
COUNTRY_ALIASES = {
    alias: country
    for country, aliases in (
        ("United States", ("usa", "us", "united states of america")),
        ("United Kingdom", ("uk", "great britain")),
        ("South Korea", ("korea", "korea, south", "republic of korea")),
        ("United Arab Emirates", ("uae", "u.a.e.")),
        ("Czechia", ("czech republic",)),
        ("Russia", ("russian federation",)),
        ("Vietnam", ("viet nam",)),
        ("Turkey", ("turkiye",)),
    )
    for alias in aliases
}


class UploadError(ValueError):
    """The file as a whole cannot be used (wrong type, no columns, empty)."""


# What happened to each SAP row, for the preview.
READY = "ready"         # becomes a capital-goods line
REPEAT = "repeat"       # the same PO line again (another goods movement)
EXISTS = "exists"       # its PO is already in the Part B grid
REJECTED = "rejected"   # Purchase Req. is not this request's indent
SKIPPED = "skipped"     # no Purchasing Doc. — a blank or totals row


def _key(heading):
    """'Purchasing Doc.' -> 'purchasing_doc'."""
    return re.sub(r"[^a-z0-9]+", "_", str(heading or "").lower()).strip("_")


# ═════════════════════════════════════════════════════════════════════════════
# TEMPLATE
# ═════════════════════════════════════════════════════════════════════════════

def build_template(req):
    """The upload template, as xlsx bytes: the SAP report's headings, as is."""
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
            36 if heading in (READ["description"], READ["supplier"]) else 16)
        if heading in DATE_COLUMNS:
            for row in range(2, 202):
                ws.cell(row=row, column=col).number_format = DATE_FORMAT
    ws.freeze_panes = "B2"

    notes = wb.create_sheet("Instructions")
    notes.column_dimensions["A"].width = 110
    for line in (
        f"Purchase order upload — {req.request_no} · Indent "
        f"{req.indent_no or '—'}",
        "",
        "• The columns are the SAP PO line report's, exactly. Paste the SAP "
        "export under the headings, or upload the SAP export itself.",
        f"• Purchase Req. must be this request's indent ({req.indent_no or '—'})"
        " on every line; a file with any other indent is refused.",
        "• Read from the file: Purchasing Doc. (PO No.), Document Date (PO "
        "Date), Delivery Date (Expected Delivery), Name (Supplier), Country "
        "Name, Short Text (Description), Material (Asset Code), HSN Code, "
        "PO Quantity(OU), Order "
        "Unit, Net Price(DC) ÷ Price Unit (Price in FC) and Currency. The "
        "other columns are ignored.",
        "• A PO line repeated by SAP (one row per goods movement) is counted "
        "once. Rows without a Purchasing Doc. (such as a totals row) are "
        "ignored.",
        "• The port is not in the export: pick it for each PO in the grid "
        "after uploading, then save Part B. The Proforma Invoice is optional.",
    ):
        notes.append([line])
    notes["A1"].font = Font(bold=True, size=12)

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


# ═════════════════════════════════════════════════════════════════════════════
# UPLOAD
# ═════════════════════════════════════════════════════════════════════════════

def _read_table(file_obj, filename):
    """The file's cells as a list of row lists. Values keep their type, so a
    real Excel date arrives as a date rather than as text."""
    ext = (filename or "").rsplit(".", 1)[-1].lower()
    if ext == "csv":
        text = file_obj.read().decode("utf-8-sig", errors="replace")
        return list(csv.reader(io.StringIO(text)))
    if ext in ("xlsx", "xlsm"):
        try:
            wb = load_workbook(io.BytesIO(file_obj.read()), read_only=True,
                               data_only=True)
        except Exception as exc:  # corrupt file, password-protected, …
            raise UploadError("Could not read the Excel file.") from exc
        ws = (wb[SHEET_TITLE] if SHEET_TITLE in wb.sheetnames
              else wb.worksheets[0])
        return [list(r) for r in ws.iter_rows(values_only=True)]
    raise UploadError("Upload the .xlsx template or SAP export (or a .csv "
                      "with the same columns).")


def _read_rows(file_obj, filename):
    """[(excel_row, {field: raw})] for every row under the heading row.

    The heading row is found by looking for `Purchasing Doc.` rather than
    assumed, so a sheet with a title line or two above the table still reads.
    """
    table = _read_table(file_obj, filename)
    if not table:
        raise UploadError("The file is empty.")

    by_heading = {_key(heading): field for field, heading in READ.items()}
    header_at, header = None, None
    for index, values in enumerate(table[:HEADER_SEARCH_ROWS]):
        mapped = [by_heading.get(_key(v)) for v in values]
        if "po_no" in mapped:
            header_at, header = index, mapped
            break
    if header is None:
        raise UploadError("This file does not have the SAP PO report's "
                          "columns. Download the template and fill that in.")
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


def _text(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)          # a PO number Excel stored as 9302000099.0
    # SAP pads some text with non-breaking spaces.
    return re.sub(r"\s+", " ", str(value).replace("\xa0", " ")).strip()


def _date(value):
    """(date or None, ok). Blank is fine; something unreadable is not."""
    if value in (None, ""):
        return None, True
    if isinstance(value, datetime):
        return value.date(), True
    if isinstance(value, date):
        return value, True
    from ..views import parse_date
    text = str(value).strip()
    # "2026-08-20 00:00:00" — a date that passed through text somewhere.
    parsed = parse_date(text) or parse_date(text[:10])
    return parsed, parsed is not None


def _decimal(value):
    """(Decimal or None, ok). Blank is fine; something unreadable is not."""
    if value in (None, ""):
        return None, True
    try:
        return Decimal(str(value).replace(",", "").strip()), True
    except InvalidOperation:
        return None, False


def _plain(number):
    """Decimal('2000.0000') -> '2000', Decimal('55.5') -> '55.5'."""
    if number is None:
        return ""
    text = format(number.quantize(Decimal("0.0001")).normalize(), "f")
    return "0" if text in ("-0", "") else text


def _country(value):
    """The grid's spelling of an SAP country name, or '' if it is not known."""
    name = _text(value)
    if not name:
        return ""
    lookup = {c.casefold(): c for c in countries.COUNTRIES}
    found = lookup.get(name.casefold())
    if found:
        return found
    alias = COUNTRY_ALIASES.get(name.casefold())
    return alias if alias in countries.COUNTRIES else ""


def _indent_problem(own, given):
    """Why a line's Purchase Req. rules it out, or ''."""
    if not given:
        return f"Purchase Req. is blank — it must be indent {own}."
    if given.casefold() != own.casefold():
        return f"Purchase Req. {given} is not this request's indent {own}."
    return ""


def _preview_line(number, data):
    """One SAP row as the preview shows it, before its status is decided."""
    quantity, ok_qty = _decimal(data.get("quantity"))
    net_price, ok_price = _decimal(data.get("net_price"))
    per, ok_per = _decimal(data.get("price_unit"))
    # Net Price(DC) is quoted per `Price Unit` units (1, 10, 100 …).
    price = net_price / per if net_price is not None and per else net_price
    delivery, ok_delivery = _date(data.get("delivery_date"))
    _po_date, ok_po_date = _date(data.get("po_date"))

    notes = []
    if not ok_po_date:
        notes.append(f"Document Date '{_text(data.get('po_date'))}' is not "
                     "a date.")
    if not ok_delivery:
        notes.append(f"Delivery Date '{_text(data.get('delivery_date'))}' is "
                     "not a date.")
    if not (ok_qty and ok_price and ok_per):
        notes.append("PO Quantity(OU), Net Price(DC) or Price Unit is not a "
                     "number — check it in the grid.")
    description = _text(data.get("description"))
    if not description:
        notes.append("Short Text is blank — Description is required.")

    return {
        "row": number,
        "po_no": _text(data.get("po_no")),
        "item": _text(data.get("item")),
        "purchase_req": _text(data.get("indent")),
        "movement_type": _text(data.get("movement_type")),
        "description": description,
        "material_code": _text(data.get("material")),
        "hsn_code": _text(data.get("hsn_code")),
        "quantity": _plain(quantity),
        "uom": _text(data.get("uom")),
        "price_in_fc": _plain(price),
        "currency": _text(data.get("currency")),
        "delivery_date": delivery.isoformat() if delivery else "",
        "status": READY, "reason": "", "notes": notes,
    }


def _add_to_po(orders, line, data):
    """Fold a row's PO-level fields into its PO, creating the PO if new."""
    key = line["po_no"].casefold()
    po = orders.get(key)
    if po is None:
        if len(orders) >= MAX_POS:
            raise UploadError(f"At most {MAX_POS} purchase orders can be "
                              "uploaded at once.")
        po = orders[key] = {
            "po_no": line["po_no"], "po_date": None, "pi_no": "",
            "pi_date": "", "delivery": None, "supplier_name_address": "",
            "country": "", "source_row": line["row"], "_country_raw": "",
        }
    po["po_date"] = po["po_date"] or _date(data.get("po_date"))[0]
    # A PO delivered in instalments: the first delivery is the expected one.
    delivery = _date(data.get("delivery_date"))[0]
    if delivery and (po["delivery"] is None or delivery < po["delivery"]):
        po["delivery"] = delivery
    po["supplier_name_address"] = (po["supplier_name_address"]
                                   or _text(data.get("supplier")))
    po["_country_raw"] = po["_country_raw"] or _text(data.get("country"))


def _finish_orders(orders, warnings):
    """The POs as the grid takes them, warning about what still needs a hand."""
    rows = []
    for po in orders.values():
        raw = po.pop("_country_raw")
        po["country"] = _country(raw)
        if raw and not po["country"]:
            warnings.append(f"PO {po['po_no']}: country '{raw}' is not in the "
                            "list — pick it in the grid.")
        if not po["supplier_name_address"]:
            warnings.append(f"PO {po['po_no']}: Name (supplier) is blank — "
                            "fill it in the grid.")
        po["po_date"] = po["po_date"].isoformat() if po["po_date"] else ""
        delivery = po.pop("delivery")
        po["expected_delivery_date"] = delivery.isoformat() if delivery else ""
        rows.append(po)
    return rows


def _rule_out(line, own, in_grid):
    """(status, reason) for a row that will not be added, or (None, '')."""
    if not line["po_no"]:
        return SKIPPED, ("No Purchasing Doc. — not a PO line (e.g. the SAP "
                         "totals row).")
    problem = _indent_problem(own, line["purchase_req"])
    if problem:
        return REJECTED, problem
    if line["po_no"].casefold() in in_grid:
        return EXISTS, f"PO {line['po_no']} is already in the Part B grid."
    return None, ""


def parse_upload(req, file_obj, filename, existing_pos=()):
    """The upload's preview: every SAP row with what will happen to it, plus
    the POs and capital-goods lines that Confirm adds to the grids.

    Returns {"rows", "goods", "preview", "summary", "warnings"}. `rows` and
    `goods` hold only what is ready to add. `existing_pos` are the PO numbers
    already in the Part B grid; their lines are not added a second time.

    Raises UploadError only when the file cannot be used at all.
    """
    own = (req.indent_no or "").strip()
    if not own:
        raise UploadError("Part A has no Indent No., so the file's Purchase "
                          "Req. cannot be checked. Fill the Indent No. in "
                          "Part A first.")
    table = _read_rows(file_obj, filename)
    if len(table) > MAX_LINES:
        raise UploadError(f"At most {MAX_LINES} rows can be uploaded at once.")
    in_grid = {str(p).strip().casefold() for p in existing_pos if p}

    orders, goods, preview = {}, [], []
    first_of_line = {}
    for number, data in table:
        if not any(_text(v) for v in data.values()):
            continue                        # an empty row: not worth a line
        line = _preview_line(number, data)
        preview.append(line)
        status, reason = _rule_out(line, own, in_grid)
        if status:
            line.update(status=status, reason=reason, notes=[])
            continue

        _add_to_po(orders, line, data)
        # SAP lists a PO line once per goods movement, each with the line's
        # full quantity: it is one line of goods, and adding the rows up would
        # count it several times over.
        line_key = (line["po_no"].casefold(),
                    line["item"] or (line["description"], line["hsn_code"]))
        if line_key in first_of_line:
            line.update(status=REPEAT, notes=[], reason=(
                f"Same PO line as row {first_of_line[line_key]} (SAP repeats "
                "a line per goods movement) — counted once."))
            continue
        first_of_line[line_key] = number
        goods.append({
            "id": None, "po_no": line["po_no"], "source_row": number,
            **{f: line[f] for f in ("description", "material_code",
                                    "hsn_code", "quantity", "uom",
                                    "price_in_fc", "currency")},
        })

    if not preview:
        raise UploadError("No rows found under the headings — the file is "
                          "empty.")
    warnings = []
    rows = _finish_orders(orders, warnings)
    summary = {status: sum(1 for p in preview if p["status"] == status)
               for status in (READY, REPEAT, EXISTS, REJECTED, SKIPPED)}
    summary.update(total=len(preview), pos=len(rows), indent=own)
    return {"rows": rows, "goods": goods, "preview": preview,
            "summary": summary, "warnings": warnings}
