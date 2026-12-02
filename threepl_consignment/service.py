"""3PL consignment — read the 3PL Shipments Report and build its dashboard.

The 3PL warehouse ships consigned stock straight to hospitals and
distributors, so those movements never pass through a MeriTrack scanning
session. Its "Shipments Report" export is the only record of them: a manager
uploads it on the 3PL Consignment page and this module turns it into tracked data.

Three rules carry the design:

  * Every upload is kept — its lines and the original file — so any past
    upload can be opened exactly as it arrived. A delivery note is the unit
    of currency: the newest upload carrying a note holds its current copy,
    and the "latest data" view reads only current copies, so re-uploading a
    cumulative report never double-counts and a corrected note wins. A note
    with any unreadable row is skipped whole rather than half-loaded.
  * The report has no country column. Country belongs to the consignee
    (Consignee), guessed from the company's legal form and confirmed
    by a manager.
  * Serial numbers rotate between consignees — a loan comes back to the 3PL
    and goes out again. A serial's latest shipment says where it is now;
    every earlier line for it has "moved on".

A delivery note can also be typed in by hand (record_manual_delivery). It is
loaded exactly like a one-note upload, so the same replace rules apply both
ways. The salesperson and the proof of delivery live per note in
threepl_documents, out of reach of the line replacement. The bulk upload also
takes a Usage sheet instead of a report (threepl_usage); the sheet's header
says which one it is.
"""

import difflib
import io
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime

from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone

from . import access
from . import documents
from . import masters
from . import stock
from . import tracker
from .models import (
    Consignee,
    Consumption,
    DeliveryNote,
    Document,
    LotExpiry,
    ShipmentLine,
    StockReturn,
    Upload,
)

# ── Column contract ──────────────────────────────────────────────────────────
# Header text of the 3PL "Shipments Report" export, in report order, then the
# optional columns this module adds. Matching ignores case and spacing; column
# order does not matter.
COLUMNS = [
    ("shipment_id", "SHIPMENT ID", True),
    ("ship_date", "SCHEDULED SHIP DATE", True),
    ("delivery_note", "DELIVERY NOTE NUM", True),
    ("ship_to_desc", "SHIP TO DESC", True),
    ("ship_to_code", "SHIP TO", False),
    ("item_code", "ITEM", True),
    ("item_description", "ITEM DESC", True),
    ("lot", "LOT", True),
    ("serial_number", "SN", True),
    ("company", "COMPANY", False),
    ("quantity", "TOTAL QTY", True),
    ("expiry_date", "EXP DATE", False),
    ("salesperson_name", "SALESPERSON", False),
    ("salesperson_email", "SALESPERSON EMAIL", False),
    ("salesperson_phone", "SALESPERSON PHONE", False),
    ("dn_file", "DN FILE", False),
    ("pod_file", "POD FILE", False),
]
# Other spellings of the optional columns, mapped onto their canonical names.
HEADER_ALIASES = {
    "EXPIRY DATE": "EXP DATE",
    "EXP. DATE": "EXP DATE",
    "EXPIRY": "EXP DATE",
    "EXPIRATION DATE": "EXP DATE",
    "EXP": "EXP DATE",
    "SALES PERSON": "SALESPERSON",
    "SALESPERSON NAME": "SALESPERSON",
    "SALES PERSON NAME": "SALESPERSON",
    "SALES REP": "SALESPERSON",
    "SALES REPRESENTATIVE": "SALESPERSON",
    "SALESPERSON E-MAIL": "SALESPERSON EMAIL",
    "SALES PERSON EMAIL": "SALESPERSON EMAIL",
    "SALES PERSON E-MAIL": "SALESPERSON EMAIL",
    "SALESPERSON MAIL": "SALESPERSON EMAIL",
    "SALES PERSON PHONE": "SALESPERSON PHONE",
    "SALESPERSON MOBILE": "SALESPERSON PHONE",
    "SALESPERSON CONTACT": "SALESPERSON PHONE",
    "SALESPERSON PHONE NO": "SALESPERSON PHONE",
    "DELIVERY NOTE FILE": "DN FILE",
    "DN FILE NAME": "DN FILE",
    "POD FILE NAME": "POD FILE",
    "PROOF OF DELIVERY FILE": "POD FILE",
}
TEMPLATE_HEADERS = [header for _, header, _ in COLUMNS]
REQUIRED_HEADERS = [header for _, header, required in COLUMNS if required]
# What each column holds — the template's "How to fill" sheet.
COLUMN_HELP = {
    "SHIPMENT ID": "The 3PL shipment reference. A shipment ID containing RETURN marks the row as a return.",
    "SCHEDULED SHIP DATE": "Date shipped, e.g. 01.10.2026.",
    "DELIVERY NOTE NUM": "Delivery note number. Rows with the same number form one note; "
                         "uploading the note again replaces the copy on file.",
    "SHIP TO DESC": "Hospital or distributor the note was shipped to.",
    "SHIP TO": "3PL ship-to code.",
    "ITEM": "Product GTIN / 3PL item code.",
    "ITEM DESC": "Product description.",
    "LOT": "Lot / batch number.",
    "SN": "Serial number — one unit per row. Leave blank for lot-tracked items.",
    "COMPANY": "Owning company, e.g. MERIL LIFE.",
    "TOTAL QTY": "Units on the row — a whole number above 0.",
    "EXP DATE": "Expiry date of the lot.",
    "SALESPERSON": "Salesperson responsible for the delivery note — the same on every row of the note. "
                   "Left blank, the salesperson already on file is kept.",
    "SALESPERSON EMAIL": "The salesperson's e-mail address.",
    "SALESPERSON PHONE": "The salesperson's phone number.",
    "DN FILE": "File name of the 3PL partner's delivery note document (e.g. DN_122931.pdf, or just 122931.pdf). "
               "Drop the file together with this sheet.",
    "POD FILE": "File name of the note's proof of delivery (e.g. POD_122931.pdf). Drop the file together with this sheet.",
}
# Line-dict keys that are not ShipmentLine fields.
NOTE_KEYS = ("ship_to_desc", *documents.SALESPERSON_FIELDS, "dn_file", "pod_file")
FILE_FIELDS = {"dn": "dn_file", "pod": "pod_file"}


@dataclass(frozen=True)
class SheetSpec:
    """The header contract of one kind of sheet the bulk upload reads."""

    name: str
    columns: list  # (field, header, required)
    aliases: dict

    @property
    def headers(self):
        return [header for _, header, _ in self.columns]

    @property
    def required(self):
        return [header for _, header, required in self.columns if required]


SHIPMENTS = SheetSpec("Shipments Report", COLUMNS, HEADER_ALIASES)

# The item lines of one delivery note, imported into the manual-entry form.
# Only ITEM is required, so the item columns of a Shipments Report read too.
ITEM_COLUMNS = [
    ("item_code", "ITEM", True),
    ("item_description", "ITEM DESC", False),
    ("lot", "LOT", False),
    ("serial_number", "SN", False),
    ("quantity", "QTY", False),
    ("expiry_date", "EXP DATE", False),
]
ITEM_ALIASES = {
    **{alias: canonical for alias, canonical in HEADER_ALIASES.items() if canonical == "EXP DATE"},
    "ITEM CODE": "ITEM",
    "GTIN": "ITEM",
    "PRODUCT CODE": "ITEM",
    "ITEM DESCRIPTION": "ITEM DESC",
    "DESCRIPTION": "ITEM DESC",
    "PRODUCT": "ITEM DESC",
    "LOT NUMBER": "LOT",
    "BATCH": "LOT",
    "BATCH NUMBER": "LOT",
    "SERIAL": "SN",
    "SERIAL NUMBER": "SN",
    "TOTAL QTY": "QTY",
    "QUANTITY": "QTY",
}
ITEMS = SheetSpec("list of items", ITEM_COLUMNS, ITEM_ALIASES)
ITEM_HELP = {
    "ITEM": "Product GTIN / 3PL item code.",
    "ITEM DESC": "Product description. Left blank, the description of a product seen before is used.",
    "LOT": "Lot / batch number.",
    "SN": "Serial number — one unit per row. Leave blank for lot-tracked items.",
    "QTY": "Units on the row; 1 when blank. Always 1 for a serial number.",
    "EXP DATE": "Expiry date of the lot.",
}
MAX_ITEM_ROWS = 500

# The export puts a blank row above the headers; look a little further down.
HEADER_SCAN_ROWS = 15
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
DATE_FORMATS = ("%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y.%m.%d")
RETURN_RE = re.compile(r"\bRETURNS?\b|\bRETOUR\b", re.IGNORECASE)

# Model field lengths — values are cut to fit rather than failing the import.
FIELD_LIMITS = {
    "shipment_id": 100,
    "delivery_note": 50,
    "ship_to_desc": 255,
    "ship_to_code": 50,
    "item_code": 50,
    "item_description": 255,
    "lot": 100,
    "serial_number": 100,
    "company": 100,
    **documents.SALESPERSON_LIMITS,
    "dn_file": 255,
    "pod_file": 255,
}

# ── Countries ────────────────────────────────────────────────────────────────
COUNTRIES = [
    ("Austria", "AT"),
    ("Belgium", "BE"),
    ("Bosnia and Herzegovina", "BA"),
    ("Bulgaria", "BG"),
    ("Croatia", "HR"),
    ("Cyprus", "CY"),
    ("Czech Republic", "CZ"),
    ("Denmark", "DK"),
    ("Estonia", "EE"),
    ("Finland", "FI"),
    ("France", "FR"),
    ("Germany", "DE"),
    ("Greece", "GR"),
    ("Hungary", "HU"),
    ("Ireland", "IE"),
    ("Italy", "IT"),
    ("Latvia", "LV"),
    ("Lithuania", "LT"),
    ("Luxembourg", "LU"),
    ("Malta", "MT"),
    ("Montenegro", "ME"),
    ("Netherlands", "NL"),
    ("North Macedonia", "MK"),
    ("Norway", "NO"),
    ("Poland", "PL"),
    ("Portugal", "PT"),
    ("Romania", "RO"),
    ("Serbia", "RS"),
    ("Slovakia", "SK"),
    ("Slovenia", "SI"),
    ("Spain", "ES"),
    ("Sweden", "SE"),
    ("Switzerland", "CH"),
    ("Turkey", "TR"),
    ("United Kingdom", "GB"),
]
COUNTRY_ISO = dict(COUNTRIES)

# First match wins. Only legal forms that belong to ONE country are listed:
# s.r.o. (Czech Republic / Slovakia) and d.o.o. (Slovenia / Croatia / Serbia /
# Bosnia) are shared, so guessing them would be wrong half the time — those
# consignees stay unassigned until a manager sets them.
COUNTRY_HINTS = [
    (re.compile(r"\bkft\b", re.IGNORECASE), "Hungary"),
    (re.compile(r"\b(orsz[aá]gos|semmelweis|v[aá]rosmajori)\b", re.IGNORECASE), "Hungary"),
    (re.compile(r"\bi\.?\s?k\.?\s?e\b", re.IGNORECASE), "Greece"),
    (re.compile(r"\buab\b", re.IGNORECASE), "Lithuania"),
    (re.compile(r"^sia\b|\bsia$", re.IGNORECASE), "Latvia"),
    (re.compile(r"\bsp\.?\s*z\.?\s*o\.?\s*o\b", re.IGNORECASE), "Poland"),
    (re.compile(r"\bspain\b|\bs\.l\.?$|\bslu?$", re.IGNORECASE), "Spain"),
    (re.compile(r"\bkefo\b", re.IGNORECASE), "Slovenia"),
    (re.compile(r"\bmagdalena\b", re.IGNORECASE), "Croatia"),
]

UNASSIGNED = "__none__"
SIMILAR_NAME_CUTOFF = 0.88


def guess_country(ship_to_desc):
    """Best-effort country for a consignee name, or "" when it is ambiguous."""
    for pattern, country in COUNTRY_HINTS:
        if pattern.search(ship_to_desc or ""):
            return country
    return ""


# ── Cell helpers ─────────────────────────────────────────────────────────────
def _clean(value):
    """Cell value → trimmed text with every whitespace run (incl. NBSP) as one space."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return value.isoformat()
    return " ".join(str(value).split())


def _header(value, aliases):
    text = _clean(value).upper()
    return aliases.get(text, text)


def _name_key(name):
    """Case/spacing/punctuation-blind key, so "Variomedic HUngary Kft." meets its twin."""
    return re.sub(r"[^0-9a-z]", "", (name or "").casefold())


def _parse_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _clean(value).rstrip(".")
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _parse_quantity(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    text = _clean(value).replace(",", ".")
    try:
        number = float(text)
    except ValueError:
        return None
    return int(number) if number.is_integer() else None


def _item_code(value):
    # A GTIN typed into a numeric cell loses its leading zeros
    # (00884450088746 → 884450088746); pad it back to 14 digits.
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        text = _clean(value)
        return text.zfill(14) if text.isdigit() and len(text) < 14 else text
    return _clean(value)


def _dn_sort_key(delivery_note):
    return (0, int(delivery_note), "") if delivery_note.isdigit() else (1, 0, delivery_note)


def _line_sort_key(line):
    return (line.ship_date, _dn_sort_key(line.delivery_note), line.row_number)


# ── Parsing ──────────────────────────────────────────────────────────────────
def _find_header(rows, spec):
    """(row_index, {field: column_index}, missing headers) — missing is [] on a match.

    On no match, `missing` is the closest row's missing headers, or None when
    no row looked like this kind of sheet at all.
    """
    best_missing = None
    for index, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        positions = {}
        for col, cell in enumerate(row):
            positions.setdefault(_header(cell, spec.aliases), col)
        missing = [h for h in spec.required if h not in positions]
        if not missing:
            return index, {field: positions[h] for field, h, _ in spec.columns if h in positions}, []
        if len(missing) < len(spec.required) and (best_missing is None or len(missing) < len(best_missing)):
            best_missing = missing
    return None, None, best_missing


def load_sheets(file_obj):
    """Every sheet of an uploaded .xlsx as a list of row tuples. Raises ValueError for an unusable file."""
    name = (getattr(file_obj, "name", "") or "").lower()
    if not name.endswith((".xlsx", ".xlsm")):
        raise ValueError("Upload an .xlsx file — in Excel, save the sheet as .xlsx.")
    if getattr(file_obj, "size", 0) and file_obj.size > MAX_UPLOAD_BYTES:
        raise ValueError("The file is larger than 10 MB.")

    import openpyxl

    try:
        workbook = openpyxl.load_workbook(io.BytesIO(file_obj.read()), read_only=True, data_only=True)
    except Exception as exc:  # openpyxl raises a zoo of types for a bad file
        raise ValueError(f"Cannot read the workbook: {exc}") from exc
    try:
        return [list(sheet.iter_rows(values_only=True)) for sheet in workbook.worksheets]
    finally:
        workbook.close()
        file_obj.seek(0)


def find_sheet(sheets, specs):
    """The first sheet whose header matches one of `specs`: (spec, rows, header_index, columns).

    Raises ValueError naming the missing columns of the closest match.
    """
    closest = None  # (share missing, spec, missing)
    for rows in sheets:
        for spec in specs:
            header_index, columns, missing = _find_header(rows, spec)
            if not missing and columns is not None:
                return spec, rows, header_index, columns
            if missing and (closest is None or len(missing) / len(spec.required) < closest[0]):
                closest = (len(missing) / len(spec.required), spec, missing)
    if closest:
        _, spec, missing = closest
        prefix = f"This looks like a {spec.name}, but the" if len(specs) > 1 else "The"
        raise ValueError(f"{prefix} header row is missing column(s): " + ", ".join(missing))
    if not sheets:
        raise ValueError("The workbook has no sheets.")
    expected = "; or ".join(f"a {s.name}: " + ", ".join(s.headers) for s in specs)
    raise ValueError(f"No header row found. Expected {expected}")


def _parse_row(raw, columns, row_number):
    """One sheet row → (line dict, error message or None)."""

    def cell(field):
        col = columns.get(field)
        return raw[col] if col is not None and col < len(raw) else None

    line = {field: _clean(cell(field))[:limit] for field, limit in FIELD_LIMITS.items()}
    line["item_code"] = _item_code(cell("item_code"))[: FIELD_LIMITS["item_code"]]
    line["row_number"] = row_number
    line["ship_date"] = _parse_date(cell("ship_date"))
    line["quantity"] = _parse_quantity(cell("quantity"))
    line["is_return"] = bool(RETURN_RE.search(line["shipment_id"]))
    raw_expiry = cell("expiry_date")
    line["expiry_date"] = _parse_date(raw_expiry) if _clean(raw_expiry) else None
    warnings = []
    if _clean(raw_expiry) and line["expiry_date"] is None:
        warnings.append(f"EXP DATE '{_clean(raw_expiry)}' unreadable — line imported without an expiry")
    email = line["salesperson_email"]
    if email and not documents.email_ok(email):
        warnings.append(f"SALESPERSON EMAIL '{email}' does not look like an e-mail address — kept as written")

    problems = []
    if not line["delivery_note"]:
        problems.append("no DELIVERY NOTE NUM")
    if not line["ship_to_desc"]:
        problems.append("no SHIP TO DESC")
    if not line["item_code"]:
        problems.append("no ITEM")
    if line["ship_date"] is None:
        problems.append(f"unreadable SCHEDULED SHIP DATE '{_clean(cell('ship_date'))}'")
    if line["quantity"] is None or line["quantity"] <= 0:
        problems.append(f"TOTAL QTY '{_clean(cell('quantity'))}' is not a whole number above 0")
    return line, ("; ".join(problems) or None), ("; ".join(warnings) or None)


def parse_report(file_obj):
    """Read a Shipments Report upload.

    Returns (lines, errors, rows_read). `lines` holds the readable rows,
    `errors` one {row, delivery_note, message} per unreadable row. Raises
    ValueError when the file itself is unusable (wrong type, no header).
    """
    _, rows, header_index, columns = find_sheet(load_sheets(file_obj), [SHIPMENTS])
    return _parse_shipment_rows(rows, header_index, columns)


def _parse_shipment_rows(rows, header_index, columns):
    lines, errors, rows_read = [], [], 0
    for offset, raw in enumerate(rows[header_index + 1 :]):
        if all(_clean(v) == "" for v in raw):
            continue
        rows_read += 1
        row_number = header_index + offset + 2  # 1-based sheet row
        line, problem, warning = _parse_row(raw, columns, row_number)
        if problem:
            errors.append({"row": row_number, "delivery_note": line["delivery_note"], "message": problem})
        else:
            lines.append(line)
            if warning:
                errors.append({"row": row_number, "delivery_note": "", "message": warning, "warning": True})
    return lines, errors, rows_read


# ── Import ───────────────────────────────────────────────────────────────────
def _resolve_consignees(lines):
    """ship_to_desc → Consignee, creating any not seen before."""
    codes = {}
    for line in lines:
        if not codes.get(line["ship_to_desc"]):
            codes[line["ship_to_desc"]] = line["ship_to_code"]

    known = {c.ship_to_desc: c for c in Consignee.objects.filter(ship_to_desc__in=codes)}
    twins = {_name_key(c.ship_to_desc): c for c in Consignee.objects.all()}
    for desc, code in codes.items():
        consignee = known.get(desc)
        if consignee is None:
            # A spelling twin ("HUngary" vs "Hungary") inherits the grouping
            # and country already set for it.
            twin = twins.get(_name_key(desc))
            consignee = Consignee.objects.create(
                ship_to_desc=desc,
                ship_to_code=code,
                display_name=twin.display_name if twin else desc,
                country=twin.country if twin else guess_country(desc),
                country_confirmed=twin.country_confirmed if twin else False,
            )
            twins.setdefault(_name_key(desc), consignee)
            known[desc] = consignee
        elif code and not consignee.ship_to_code:
            consignee.ship_to_code = code
            consignee.save(update_fields=["ship_to_code", "updated_at"])
    return known


def _note_salespeople(lines, errors):
    """Delivery note → the salesperson its rows name. The first row naming one wins."""
    picked = {}
    for line in lines:
        values = {f: line[f] for f in documents.SALESPERSON_FIELDS}
        if not any(values.values()):
            continue
        dn = line["delivery_note"]
        first = picked.setdefault(dn, values)
        if values["salesperson_name"].casefold() != first["salesperson_name"].casefold():
            errors.append({
                "row": line["row_number"], "delivery_note": "", "warning": True,
                "message": f"Delivery note {dn} names more than one salesperson — kept "
                           f"{first['salesperson_name'] or first['salesperson_email'] or 'the first'}",
            })
    return picked


def _note_file_references(lines):
    """{(note, kind): {file names}} from the DN FILE and POD FILE columns."""
    references = defaultdict(set)
    for line in lines:
        for kind, field in FILE_FIELDS.items():
            if line.get(field):
                references[(line["delivery_note"], kind)].add(line[field])
    return references


def import_upload(file_obj, files, user):
    """The bulk upload: a Shipments Report or a Usage sheet, plus any documents dropped with it."""
    from . import usage  # it builds on this module

    spec, rows, header_index, columns = find_sheet(load_sheets(file_obj), [SHIPMENTS, usage.SPEC])
    if spec is usage.SPEC:
        return usage.import_usage(rows, header_index, columns, file_obj, files, user)
    lines, errors, rows_read = _parse_shipment_rows(rows, header_index, columns)
    return _import_shipments(lines, errors, rows_read, file_obj, files, user)


def import_report(file_obj, user, files=()):
    """Parse a Shipments Report and load it. Returns the summary dict the API sends back."""
    lines, errors, rows_read = parse_report(file_obj)
    return _import_shipments(lines, errors, rows_read, file_obj, files, user)


@transaction.atomic
def _import_shipments(lines, errors, rows_read, file_obj, files, user):
    checked = documents.read_files(files, max_files=documents.MAX_BULK_FILES)
    raw = file_obj.read()
    filename = getattr(file_obj, "name", "") or "upload.xlsx"
    return _store(lines, errors, rows_read, user, filename=filename, source="excel", raw=raw, files=checked)


def _store(lines, errors, rows_read, user, *, filename, source, raw=b"", files=()):
    """Load parsed lines as one upload — the Excel import and manual entry both end here.

    `files` are checked proofs of delivery dropped with a report, matched to
    its notes by the DN FILE / POD FILE columns or by their own names.
    """
    # A note with any bad row is held back whole: loading the readable half
    # would replace a complete note already on file with a partial one.
    held_back = {e["delivery_note"] for e in errors if e["delivery_note"] and not e.get("warning")}
    lines = [line for line in lines if line["delivery_note"] not in held_back]
    for dn in sorted(held_back, key=_dn_sort_key):
        message = f"Delivery note {dn} skipped — fix the rows above and upload again"
        errors.append({"row": None, "delivery_note": dn, "message": message})

    notes = {line["delivery_note"] for line in lines}
    previous = ShipmentLine.objects.filter(delivery_note__in=notes, is_current=True)
    replaced = set(previous.values_list("delivery_note", flat=True).distinct())
    dates = [line["ship_date"] for line in lines]
    salespeople = _note_salespeople(lines, errors)
    references = _note_file_references(lines)
    pairs, unmatched = documents.match_note_files(files, references, notes) if files or references else ([], [])
    errors.extend({"row": None, "delivery_note": "", "message": w, "warning": True} for w in unmatched)
    upload = Upload.objects.create(
        original_filename=filename[:255],
        source=source,
        uploaded_by=user if getattr(user, "is_authenticated", False) else None,
        rows_read=rows_read,
        rows_imported=len(lines),
        rows_skipped=rows_read - len(lines),
        delivery_notes_new=len(notes - replaced),
        delivery_notes_replaced=len(replaced),
        first_ship_date=min(dates) if dates else None,
        last_ship_date=max(dates) if dates else None,
        errors=errors[:500],
        file_data=raw or None,
        file_size=len(raw),
    )

    consignees = _resolve_consignees(lines)
    # Older copies stay on file for their own upload's view; they just stop
    # counting towards the latest data.
    previous.update(is_current=False)
    ShipmentLine.objects.bulk_create(
        [
            ShipmentLine(
                upload=upload,
                consignee=consignees[line["ship_to_desc"]],
                **{k: v for k, v in line.items() if k not in NOTE_KEYS},
            )
            for line in lines
        ],
        batch_size=1000,
    )
    # The 3PL system's expiry is authoritative for its lots.
    for (item_code, lot), expiry in {(ln["item_code"], ln["lot"]): ln["expiry_date"] for ln in lines
                                     if ln["expiry_date"] and ln["lot"]}.items():
        stock.save_lot_expiry(item_code, lot, expiry, "report", upload.uploaded_by)
    # A note whose rows name nobody keeps the salesperson already on file.
    for dn, values in salespeople.items():
        documents.set_salesperson(dn, values, upload.uploaded_by)
    stored = sum(len(documents.attach_to_note(dn, kind, [f], upload.uploaded_by)) for dn, kind, f in pairs)
    return {"upload": upload_row(upload), "errors": errors, "documents": stored}


# ── Manual entry ─────────────────────────────────────────────────────────────
class DeliveryNoteExists(ValueError):
    """The note is already on file. Saving replaces that copy, so the caller must ask for it.

    Only a 3PL admin may replace a note on file (can_replace says whether this user may).
    """

    def __init__(self, message, can_replace=True):
        super().__init__(message)
        self.can_replace = can_replace


def _manual_lines(data, head, ship_date, salesperson, problems):
    """The form's item rows → line dicts in the importer's shape; problems go to `problems`."""
    is_return = bool(RETURN_RE.search(head["shipment_id"]))
    rows = data.get("lines") if isinstance(data.get("lines"), list) else []
    lines, serials = [], set()
    for number, raw in enumerate((r for r in rows if isinstance(r, dict)), start=1):
        item = {f: _clean(raw.get(f))[: FIELD_LIMITS[f]] for f in ("item_code", "item_description", "lot", "serial_number")}
        raw_qty, raw_expiry = raw.get("quantity"), raw.get("expiry_date")
        scanned = raw.get("scanned") is True
        if not any(item.values()):
            continue  # an empty row left in the form
        quantity = _parse_quantity(raw_qty) if _clean(raw_qty) else 1
        expiry = _parse_date(raw_expiry) if _clean(raw_expiry) else None
        serial = item["serial_number"]
        if item["item_code"] and not item["item_description"]:
            item["item_description"] = stock.product_name(item["item_code"])[:255]

        wrong = []
        if not item["item_code"]:
            wrong.append("enter the item code (GTIN)")
        # A GS1 label carries no description, so a scanned line may go without one.
        elif not item["item_description"] and not scanned:
            wrong.append("enter the product description")
        if quantity is None or quantity <= 0:
            wrong.append("quantity must be a whole number above 0")
        elif serial and quantity != 1:
            wrong.append("a serial number is one unit — give each serial its own line")
        if serial and serial in serials:
            wrong.append(f"serial {serial} is entered twice")
        if _clean(raw_expiry) and expiry is None:
            wrong.append("the expiry date is unreadable")
        if wrong:
            problems.append(f"Line {number}: " + "; ".join(wrong) + ".")
        serials.add(serial)
        lines.append({
            **head,
            **item,
            **salesperson,
            "ship_date": ship_date,
            "quantity": quantity,
            "expiry_date": expiry,
            "is_return": is_return,
            "row_number": number,
        })
    return lines


def read_item_sheet(file_obj):
    """An item list (.xlsx) → line rows for the manual-entry form, which then shows them for review.

    Nothing is saved here; saving the form checks every line again. Rows that
    cannot be read come back as errors with their sheet row.
    """
    _, rows, header_index, columns = find_sheet(load_sheets(file_obj), [ITEMS])
    lines, errors, described = [], [], {}
    for offset, raw in enumerate(rows[header_index + 1:]):
        if all(_clean(v) == "" for v in raw):
            continue
        row_number = header_index + offset + 2  # 1-based sheet row

        def cell(field):
            col = columns.get(field)
            return raw[col] if col is not None and col < len(raw) else None

        item = {f: _clean(cell(f))[: FIELD_LIMITS[f]] for f in ("item_description", "lot", "serial_number")}
        item["item_code"] = _item_code(cell("item_code"))[: FIELD_LIMITS["item_code"]]
        qty_text, exp_text = _clean(cell("quantity")), _clean(cell("expiry_date"))
        quantity = _parse_quantity(cell("quantity")) if qty_text else 1
        expiry = _parse_date(cell("expiry_date")) if exp_text else None
        problems = []
        if not item["item_code"]:
            problems.append("no ITEM")
        if quantity is None or quantity <= 0:
            problems.append(f"QTY '{qty_text}' is not a whole number above 0")
        elif item["serial_number"] and quantity != 1:
            problems.append("a serial number is one unit — give each serial its own row")
        if exp_text and expiry is None:
            problems.append(f"EXP DATE '{exp_text}' unreadable")
        if problems:
            errors.append({"row": row_number, "message": "; ".join(problems)})
            continue
        if not item["item_description"]:
            code = item["item_code"]
            item["item_description"] = described.setdefault(code, stock.product_name(code)[:255])
        lines.append({**item, "quantity": quantity, "expiry_date": expiry.isoformat() if expiry else ""})
        if len(lines) > MAX_ITEM_ROWS:
            raise ValueError(f"The list has more than {MAX_ITEM_ROWS} lines — split it, or upload it as a Shipments Report.")
    return {"lines": lines, "errors": errors}


def item_template_workbook():
    """An empty item list for the manual-entry form."""
    return sheet_template(
        ITEMS, ITEM_HELP, "Items", widths=[20, 44, 16, 22, 8, 14],
        notes=[("Use", "", "Import it under Manual entry → Items. The lines land in the form for review; the delivery "
                           "note's own details, salesperson and proof of delivery are filled in on the form.")],
    )


@transaction.atomic
def record_manual_delivery(data, files, user):
    """One delivery note typed in on the Uploads tab, loaded as a one-note upload.

    `data` holds the note's fields, salesperson and `lines`; `files` maps
    "pod" to its proof of delivery files. Nothing is saved unless all of it is
    valid. A note already on file is replaced only when `replace` is set.
    """
    head = {f: _clean(data.get(f))[: FIELD_LIMITS[f]]
            for f in ("shipment_id", "delivery_note", "ship_to_desc", "ship_to_code", "company")}
    ship_date = _parse_date(data.get("ship_date")) if _clean(data.get("ship_date")) else None
    problems = []
    if not head["delivery_note"]:
        problems.append("Enter the delivery note number.")
    if not head["shipment_id"]:
        problems.append("Enter the shipment ID.")
    if ship_date is None:
        problems.append("Enter the ship date.")
    elif ship_date > timezone.localdate():
        # Stock dated tomorrow is not at the hospital yet, so no use could be recorded against it today.
        problems.append("The ship date cannot be in the future.")
    if not head["ship_to_desc"]:
        problems.append("Enter the hospital or consignee it was shipped to.")
    try:
        salesperson = documents.clean_salesperson(data)
    except ValueError as exc:
        problems.append(str(exc))
        salesperson = {f: "" for f in documents.SALESPERSON_FIELDS}
    lines = _manual_lines(data, head, ship_date, salesperson, problems)
    if not lines:
        problems.append("Add at least one item.")
    checked = {}
    for kind in documents.NOTE_KINDS:
        try:
            checked[kind] = documents.read_files((files or {}).get(kind, []))
        except ValueError as exc:
            problems.append(f"{documents.KINDS[kind]}: {exc}")
    if problems:
        raise ValueError("\n".join(problems))

    dn = head["delivery_note"]
    on_file = ShipmentLine.objects.filter(delivery_note=dn, is_current=True).exists()
    if on_file and not access.is_admin(user):
        raise DeliveryNoteExists(f"Delivery note {dn} is already on file. Only a 3PL admin can change a note on file.",
                                 can_replace=False)
    if on_file and not data.get("replace"):
        raise DeliveryNoteExists(f"Delivery note {dn} is already on file. Saving replaces the copy on file with this entry.")
    result = _store(lines, [], len(lines), user, filename=f"Manual entry — DN {dn}", source="manual")
    result["replaced"] = on_file
    result["documents"] = sum(
        len(documents.attach_to_note(dn, kind, kind_files, user)) for kind, kind_files in checked.items() if kind_files
    )
    return result


def note_snapshot(dn):
    """A note on file as the audit log compares it: its head, and each line as one line of text."""
    lines = list(ShipmentLine.objects.filter(delivery_note=dn, is_current=True).select_related("consignee")
                 .order_by("row_number", "id"))
    if not lines:
        return {}
    first = lines[0]
    return {
        "shipment_id": first.shipment_id,
        "ship_date": first.ship_date,
        "hospital": first.consignee.ship_to_desc,
        "ship_to_code": first.ship_to_code,
        "company": first.company,
        "lines": "; ".join(
            f"{ln.item_code} lot {ln.lot or '—'}" + (f" serial {ln.serial_number}" if ln.serial_number else "")
            + f" ×{ln.quantity}" + (f" exp {ln.expiry_date:%d.%m.%Y}" if ln.expiry_date else "")
            for ln in lines
        ),
    }


# ── Serialisers ──────────────────────────────────────────────────────────────
def _iso(value):
    return value.isoformat() if value else None


def upload_row(upload):
    user = upload.uploaded_by
    return {
        "id": upload.id,
        "filename": upload.original_filename,
        "source": upload.source,
        "uploaded_at": _iso(upload.uploaded_at),
        "uploaded_by": (user.get_full_name() or user.username) if user else "",
        "rows_read": upload.rows_read,
        "rows_imported": upload.rows_imported,
        "rows_skipped": upload.rows_skipped,
        "delivery_notes_new": upload.delivery_notes_new,
        "delivery_notes_replaced": upload.delivery_notes_replaced,
        "first_ship_date": _iso(upload.first_ship_date),
        "last_ship_date": _iso(upload.last_ship_date),
        "error_count": len(upload.errors or []),
        "has_file": bool(upload.file_size),
        # How many of its lines are still the newest copy (annotated by upload_rows()).
        "current_lines": getattr(upload, "current_lines", None),
    }


def upload_rows():
    """Every upload, newest first — the history the Uploads tab lists."""
    uploads = Upload.objects.select_related("uploaded_by").defer("file_data")
    uploads = uploads.annotate(current_lines=Count("lines", filter=Q(lines__is_current=True)))
    # Explicit: Meta.ordering is dropped from GROUP BY queries like this one.
    return [upload_row(u) for u in uploads.order_by("-uploaded_at", "-id")]


# ── Deleting an upload ───────────────────────────────────────────────────────
def _deletion_plan(upload):
    """What deleting `upload` takes away and what takes over. Read-only; delete_upload carries it out.

    A delivery note this upload holds the current copy of falls back to the
    newest other upload that carries it — the same rule an import follows —
    so deleting a cumulative re-upload loses nothing. A note no other upload
    carries is gone, with its salesperson and documents.
    """
    lines = ShipmentLine.objects.filter(upload=upload)
    notes = set(lines.values_list("delivery_note", flat=True))
    current = set(lines.filter(is_current=True).values_list("delivery_note", flat=True))
    elsewhere = {}  # note → (uploaded_at, upload id, filename) of the newest other upload carrying it
    for dn, up_id, at, name in (
        ShipmentLine.objects.filter(delivery_note__in=notes, upload__isnull=False).exclude(upload=upload)
        .values_list("delivery_note", "upload_id", "upload__uploaded_at", "upload__original_filename").distinct()
    ):
        if dn not in elsewhere or (at, up_id) > elsewhere[dn][:2]:
            elsewhere[dn] = (at, up_id, name)
    restore = {dn: elsewhere[dn] for dn in current if dn in elsewhere}
    gone = notes - set(elsewhere)
    uses = Consumption.objects.filter(upload=upload)
    # Surgery uses not from this upload, at lots whose shipments disappear without a copy taking over.
    lost_lots = set(lines.filter(delivery_note__in=gone).values_list("consignee__display_name", "item_code", "lot"))
    at_risk = sum(
        1 for c in Consumption.objects.filter(voided=False).exclude(upload=upload).select_related("consignee")
        if (c.consignee.display_name, c.item_code, c.lot) in lost_lots
    )
    return {
        "lines": lines,
        "notes": notes,
        "restore": restore,
        "gone": gone,
        "uses": uses,
        "note_documents": Document.objects.filter(delivery_note__delivery_note__in=gone).count(),
        "uses_at_risk": at_risk,
    }


def upload_deletion_preview(upload, plan=None):
    """The confirm dialog's summary of what deleting an upload does."""
    plan = plan or _deletion_plan(upload)
    restored_from = Counter(name for _, _, name in plan["restore"].values())
    return {
        "upload": upload_row(upload),
        "lines": plan["lines"].count(),
        "notes": len(plan["notes"]),
        "notes_removed": len(plan["gone"]),
        "notes_restored": len(plan["restore"]),
        "restored_from": [{"filename": name, "notes": n} for name, n in restored_from.most_common()],
        "documents": plan["note_documents"],
        "uses": plan["uses"].count(),
        "uses_at_risk": plan["uses_at_risk"],
    }


@transaction.atomic
def delete_upload(upload, user=None):
    """Delete an upload and everything it brought in. Returns the summary shown afterwards."""
    upload = Upload.objects.select_for_update().defer("file_data").get(pk=upload.pk)
    plan = _deletion_plan(upload)
    summary = upload_deletion_preview(upload, plan)

    # A usage sheet: the uses it recorded go, and stock comes back.
    use_days = set(plan["uses"].values_list("consignee__display_name", "consumption_date"))
    touched = set(plan["uses"].values_list("consignee_id", flat=True))
    plan["uses"].delete()

    touched |= set(plan["lines"].values_list("consignee_id", flat=True))
    lots = set(plan["lines"].values_list("item_code", "lot"))
    plan["lines"].delete()
    for dn, (_, up_id, _) in plan["restore"].items():
        ShipmentLine.objects.filter(delivery_note=dn, upload_id=up_id).update(is_current=True)
    # Notes no upload carries any more go with their salesperson and documents (cascade).
    DeliveryNote.objects.filter(delivery_note__in=plan["gone"]).delete()
    # A day of use left without any use has nothing for its usage form / invoice to prove.
    for hospital, day in use_days:
        if not Consumption.objects.filter(consignee__display_name=hospital, consumption_date=day).exists():
            Document.objects.filter(kind__in=documents.DAY_KINDS, consignee__display_name=hospital,
                                           usage_date=day).delete()
    # Hospitals this upload alone brought in, and expiry dates no shipment refers to any more.
    Consignee.objects.filter(
        pk__in=touched, lines__isnull=True, consumptions__isnull=True, usage_documents__isnull=True
    ).delete()
    for item_code, lot in lots:
        if not ShipmentLine.objects.filter(item_code=item_code, lot=lot).exists():
            LotExpiry.objects.filter(item_code=item_code, lot=lot).delete()
    upload.delete()
    return summary


def consignee_rows():
    """Every consignee with its volume and a likely-duplicate hint, for the mapping screen."""
    consignees = list(
        Consignee.objects.annotate(
            units=Sum("lines__quantity", filter=Q(lines__is_current=True)),
            line_count=Count("lines", filter=Q(lines__is_current=True)),
        ).order_by("display_name", "ship_to_desc")
    )
    group_units = Counter()
    for c in consignees:
        group_units[c.display_name] += c.units or 0
    folded = {n.casefold(): n for n in group_units}
    rows = []
    for c in consignees:
        # Point only from the smaller spelling to the bigger one, so the typo
        # is told to merge into the real name and never the other way round.
        mine = (group_units[c.display_name], c.display_name)
        bigger = [n.casefold() for n in group_units if (group_units[n], n) > mine]
        close = difflib.get_close_matches(c.display_name.casefold(), bigger, n=1, cutoff=SIMILAR_NAME_CUTOFF)
        rows.append(
            {
                "id": c.id,
                "ship_to_desc": c.ship_to_desc,
                "ship_to_code": c.ship_to_code,
                "display_name": c.display_name,
                "country": c.country,
                "iso2": COUNTRY_ISO.get(c.country, ""),
                "country_confirmed": c.country_confirmed,
                "suggested_country": guess_country(c.ship_to_desc),
                "similar_to": folded[close[0]] if close else "",
                "units": c.units or 0,
                "line_count": c.line_count,
            }
        )
    return rows


@transaction.atomic
def update_consignee(consignee, data, user):
    """Rename/re-country a consignee. The country applies to its whole display-name group."""
    old_group = consignee.display_name
    if "display_name" in data:
        name = " ".join(str(data["display_name"] or "").split())[:255]
        if not name:
            raise ValueError("Display name cannot be empty.")
        consignee.display_name = name
    if "country" in data:
        country = " ".join(str(data["country"] or "").split())[:100]
        # Snap to the canonical spelling so "hungary" groups with "Hungary".
        country = next((c for c, _ in COUNTRIES if c.casefold() == country.casefold()), country)
        consignee.country = country
        consignee.country_confirmed = bool(country)
    consignee.updated_by = user
    consignee.save()
    Consignee.objects.filter(display_name=consignee.display_name).exclude(pk=consignee.pk).update(
        country=consignee.country, country_confirmed=consignee.country_confirmed, updated_by=user
    )
    # The last spelling of a group moving to a new name takes the account's assignments along.
    if not Consignee.objects.filter(display_name=old_group).exists():
        masters.rename_hospital(old_group, consignee.display_name)
    return consignee


# ── Dashboard ────────────────────────────────────────────────────────────────
def in_hospital_scope(hospital, hospital_country, country, consignee):
    """Does a hospital pass the country (name / "__none__") and hospital filters?"""
    if country == UNASSIGNED and hospital_country:
        return False
    if country and country != UNASSIGNED and hospital_country != country:
        return False
    return not consignee or hospital == consignee


def hospital_scope(country="", consignee=""):
    """(hospitals passing the filters, {hospital: country}) — grouped by display name."""
    # Ascending, so a named country is written last and wins over a blank one.
    group_country = {c.display_name: c.country for c in Consignee.objects.order_by("country")}
    hospitals = {h for h, c in group_country.items() if in_hospital_scope(h, c, country, consignee)}
    return hospitals, group_country


def _lot_left(line, ledger):
    """Units without a serial still on hand at this line's hospital, for its lot."""
    lot = ledger.lots.get((line.consignee.display_name, line.item_code, line.lot))
    return lot.loose if lot else 0


def _line_status(line, latest_by_serial, ledger):
    if line.is_return:
        return "returned"
    if not line.serial_number:
        # Units without a serial cannot be followed one by one, so the line
        # reports its lot's position at the hospital instead.
        left = _lot_left(line, ledger)
        if left > 0:
            return "lot_stock"
        return "lot_short" if left < 0 else "lot_empty"
    if latest_by_serial.get(line.serial_number) != line.id:
        return "moved"
    return "consumed" if (line.consignee.display_name, line.serial_number) in ledger.consumed_serials else "on_loan"


def _matches_search(line, needle, info):
    note = info.get(line.delivery_note, {})
    haystack = " ".join(
        (
            line.shipment_id,
            line.delivery_note,
            line.item_code,
            line.item_description,
            line.lot,
            line.serial_number,
            line.consignee.display_name,
            line.consignee.ship_to_desc,
            note.get("salesperson", ""),
            note.get("salesperson_email", ""),
        )
    ).casefold()
    return needle in haystack


def _bucket():
    return {"units": 0, "returned_units": 0, "on_loan": 0, "moved": 0, "notes": set(), "first": None, "last": None}


def _add(bucket, line, status):
    if line.is_return:
        bucket["returned_units"] += line.quantity
    else:
        bucket["units"] += line.quantity
        bucket["notes"].add(line.delivery_note)
    if status == "on_loan":
        bucket["on_loan"] += line.quantity
    elif status == "moved":
        bucket["moved"] += line.quantity
    bucket["first"] = min(filter(None, (bucket["first"], line.ship_date)))
    bucket["last"] = max(filter(None, (bucket["last"], line.ship_date)))


def _bucket_out(bucket):
    return {
        "units": bucket["units"],
        "returned_units": bucket["returned_units"],
        "on_loan": bucket["on_loan"],
        "moved": bucket["moved"],
        "shipments": len(bucket["notes"]),
        "first_ship_date": _iso(bucket["first"]),
        "last_ship_date": _iso(bucket["last"]),
    }


def _lot_row(lot, expiries, today):
    expiry = expiries.get((lot.item_code, lot.lot))
    ageing = stock.lot_ageing(lot, today) if lot.on_hand > 0 else {}
    return {
        "oldest_in": _iso(ageing.get("oldest_in")),
        "age_days": ageing.get("age_days"),
        "avg_age_days": ageing.get("avg_age_days"),
        "serial_ages": {sn: max((today - when).days, 0) for sn, when in lot.serials.items()},
        "item_code": lot.item_code,
        "item_description": lot.item_description,
        "lot": lot.lot,
        "expiry_date": _iso(expiry),
        "expiry_tier": stock.expiry_tier(expiry, today) if lot.on_hand > 0 else "",
        "shipped": lot.shipped,
        "out": lot.out,
        "used": lot.used,
        "on_hand": lot.on_hand,
        "serials": sorted(lot.serials),
        "loose": lot.loose,
        "first_in": _iso(lot.first_in),
    }


def _stock_rows(ledger, hospital, expiries, today):
    lots = [lot for lot in ledger.for_hospital(hospital) if lot.shipped or lot.used or lot.out]
    rows = [_lot_row(lot, expiries, today) for lot in lots]
    return sorted(rows, key=lambda r: (r["on_hand"] <= 0, r["item_description"], r["lot"]))


def _stock_index(ledger, group_country, expiries, today):
    """Every hospital's lots with stock on hand — what the record-use dialog offers, whatever the filters."""
    index = defaultdict(list)
    for (hospital, _, _), lot in ledger.lots.items():
        if lot.on_hand > 0:
            expiry = expiries.get((lot.item_code, lot.lot))
            ageing = stock.lot_ageing(lot, today)
            index[hospital].append({
                "item_code": lot.item_code, "item_description": lot.item_description, "lot": lot.lot,
                "on_hand": lot.on_hand, "loose": max(lot.loose, 0), "serials": sorted(lot.serials),
                "expiry_date": _iso(expiry), "first_in": _iso(lot.first_in),
                "oldest_in": _iso(ageing["oldest_in"]), "age_days": ageing["age_days"],
                "avg_age_days": ageing["avg_age_days"],
            })
    return [
        {"hospital": h, "country": group_country.get(h, ""),
         "lots": sorted(lots, key=lambda x: (x["item_description"], x["lot"]))}
        for h, lots in sorted(index.items(), key=lambda kv: kv[0].casefold())
    ]


def _consignee_card(name, entries):
    """One hospital/consignee: totals, product breakdown and its delivery notes."""
    totals = _bucket()
    products = {}
    deliveries = {}
    countries = Counter()
    descs, codes = set(), set()
    for line, status in entries:
        _add(totals, line, status)
        countries[line.consignee.country] += 1
        descs.add(line.consignee.ship_to_desc)
        if line.ship_to_code:
            codes.add(line.ship_to_code)

        product = products.setdefault(
            line.item_code,
            {"item_code": line.item_code, "item_description": line.item_description, "units": 0,
             "returned_units": 0, "on_loan": 0, "lots": set(), "serials_on_loan": []},
        )
        product["returned_units" if line.is_return else "units"] += line.quantity
        if line.lot:
            product["lots"].add(line.lot)
        if status == "on_loan":
            product["on_loan"] += line.quantity
            product["serials_on_loan"].append(line.serial_number)

        note = deliveries.setdefault(
            line.delivery_note,
            {"delivery_note": line.delivery_note, "shipment_id": line.shipment_id, "ship_date": _iso(line.ship_date),
             "units": 0, "lines": 0, "is_return": line.is_return},
        )
        note["units"] += line.quantity
        note["lines"] += 1

    country = countries.most_common(1)[0][0] if countries else ""
    first = entries[0][0].consignee
    return {
        "name": name,
        "country": country,
        "iso2": COUNTRY_ISO.get(country, ""),
        "country_confirmed": first.country_confirmed,
        "ship_to_descs": sorted(descs),
        "ship_to_codes": sorted(codes),
        **_bucket_out(totals),
        "products": sorted(
            ({**p, "lots": sorted(p["lots"]), "serials_on_loan": sorted(p["serials_on_loan"])} for p in products.values()),
            key=lambda p: (-p["units"], p["item_description"]),
        ),
        "deliveries": sorted(
            deliveries.values(), key=lambda d: (d["ship_date"] or "", _dn_sort_key(d["delivery_note"])), reverse=True
        ),
    }


def tracker_board():
    """The status board for the latest data with no filters — what the email reminders read."""
    lines = sorted(ShipmentLine.objects.filter(is_current=True).select_related("consignee"), key=_line_sort_key)
    entries = list(Consumption.objects.filter(voided=False).select_related("consignee"))
    returns = list(StockReturn.objects.filter(voided=False).select_related("consignee"))
    _, group_country = hospital_scope()
    return tracker.build(
        lines, entries, stock.build_ledger(lines, entries, returns=returns), documents.note_info(),
        documents.day_document_counts(),
        group_country, COUNTRY_ISO, hospital_ok=lambda h: True, salesperson="", date_from=None, date_to=None, needle="",
    )


def build_dashboard(params):
    """Everything the 3PL Consignment page draws, honouring its filters.

    params: upload (id — show that upload exactly as it arrived; omitted =
    latest copy of every delivery note across all uploads), country (name, or
    "__none__" for unassigned), consignee (display name), salesperson (name,
    or "__none__" for nobody named), date_from / date_to (YYYY-MM-DD), q
    (free-text search) and month (YYYY-MM for the monthly balance; "" = all
    time; omitted = the latest month with activity).

    Stock (shipped / used / on hand) is always today's, whatever the date
    filter — it answers "what is at the hospital now". Date filters narrow the
    shipments and the consumption list. The salesperson filter follows each
    delivery note's salesperson for shipments, and the account's for stock and
    consumption (threepl_tracker).
    """
    viewing = None
    upload_id = str(params.get("upload") or "")
    if upload_id.isdigit():
        viewing = Upload.objects.select_related("uploaded_by").defer("file_data").filter(pk=upload_id).first()
    source = ShipmentLine.objects.select_related("consignee")
    source = source.filter(upload=viewing) if viewing else source.filter(is_current=True)
    all_lines = sorted(source, key=_line_sort_key)

    # Consumption belongs to the latest data; a past upload is shown as it
    # arrived, before anything was used.
    entries = [] if viewing else list(
        Consumption.objects.select_related("consignee", "recorded_by", "voided_by", "edited_by")
    )
    marked = [] if viewing else list(
        StockReturn.objects.select_related("consignee", "recorded_by", "voided_by", "edited_by")
    )
    ledger = stock.build_ledger(all_lines, [c for c in entries if not c.voided],
                                returns=[r for r in marked if not r.voided])
    expiries = stock.expiry_map()
    today = timezone.localdate()
    info = documents.note_info()
    owners = tracker.Owners(all_lines, info)

    def note(dn):
        return info.get(dn, documents.EMPTY_NOTE)

    def owner(line):
        return owners.note(line.delivery_note, line.consignee.display_name)["name"]

    def account_owner(hospital):
        return owners.account(hospital)["name"]

    # Statuses come from the whole view, never the filtered slice — a date
    # filter must not make a serial that later moved look like it is still out.
    latest_by_serial = {line.serial_number: line.id for line in all_lines if line.serial_number}

    date_from = _parse_date(params.get("date_from") or "") if params.get("date_from") else None
    date_to = _parse_date(params.get("date_to") or "") if params.get("date_to") else None
    needle = " ".join((params.get("q") or "").split()).casefold()
    country = params.get("country") or ""
    consignee = params.get("consignee") or ""
    salesperson = params.get("salesperson") or ""

    # `base` ignores the country/consignee picks so the country chips keep
    # showing every country to switch to.
    base = []
    for line in all_lines:
        if date_from and line.ship_date < date_from:
            continue
        if date_to and line.ship_date > date_to:
            continue
        if needle and not _matches_search(line, needle, info):
            continue
        if not tracker.salesperson_matches(owner(line), salesperson):
            continue
        base.append((line, _line_status(line, latest_by_serial, ledger)))

    def hospital_in_scope(hospital, hospital_country):
        return (in_hospital_scope(hospital, hospital_country, country, consignee)
                and tracker.salesperson_matches(account_owner(hospital), salesperson))

    def in_scope(line):
        return in_hospital_scope(line.consignee.display_name, line.consignee.country, country, consignee)

    scoped = [(line, status) for line, status in base if in_scope(line)]
    scope_hospitals, group_country = hospital_scope(country, consignee)
    scope_hospitals = {h for h in scope_hospitals if tracker.salesperson_matches(account_owner(h), salesperson)}
    scope_lots = [lot for (h, _, _), lot in ledger.lots.items() if h in scope_hospitals]

    by_country = defaultdict(lambda: {"bucket": _bucket(), "consignees": set()})
    for line, status in base:
        entry = by_country[line.consignee.country]
        _add(entry["bucket"], line, status)
        entry["consignees"].add(line.consignee.display_name)
    on_hand_by_country = Counter()
    for (hospital, _, _), lot in ledger.lots.items():
        on_hand_by_country[group_country.get(hospital, "")] += lot.on_hand
    countries = sorted(
        (
            {"country": name, "iso2": COUNTRY_ISO.get(name, ""), "consignees": len(entry["consignees"]),
             "on_hand": on_hand_by_country[name], **_bucket_out(entry["bucket"])}
            for name, entry in by_country.items()
        ),
        key=lambda c: (c["country"] == "", -c["units"], c["country"]),
    )

    groups = defaultdict(list)
    for line, status in scoped:
        groups[line.consignee.display_name].append((line, status))
    consignees = []
    for name, group_lines in groups.items():
        card = _consignee_card(name, group_lines)
        card["stock"] = _stock_rows(ledger, name, expiries, today)
        card["used"] = sum(r["used"] for r in card["stock"])
        card["on_hand"] = sum(r["on_hand"] for r in card["stock"])
        card["shipped_total"] = sum(r["shipped"] for r in card["stock"])
        card["salesperson"] = account_owner(name)
        for d in card["deliveries"]:
            d["salesperson"] = owners.note(d["delivery_note"], name)["name"]
            d["dn"] = note(d["delivery_note"])["dn"]
            d["pod"] = note(d["delivery_note"])["pod"]
        consignees.append(card)
    consignees.sort(key=lambda c: (-c["units"], c["name"]))

    # Consumption and returns lists: the scope plus the date range and search.
    def entry_matches(c, when=None, text=None):
        when = when or c.consumption_date
        if not hospital_in_scope(c.consignee.display_name, c.consignee.country):
            return False
        if date_from and when < date_from:
            return False
        if date_to and when > date_to:
            return False
        haystack = " ".join((c.consignee.display_name, c.item_code, c.item_description, c.lot,
                             c.serial_number, c.patient_reference if text is None else text)).casefold()
        return not needle or needle in haystack

    consumption = [stock.consumption_row(c) for c in entries if entry_matches(c)]
    returns = [
        stock.return_row(r, ledger) for r in marked
        if entry_matches(r, r.return_date, r.reason)
    ]
    months = sorted({m.when.strftime("%Y-%m") for m in ledger.moves}, reverse=True)
    month = params.get("month")
    if month is None:
        month = months[0] if months else ""
    if month and month not in months:
        month = ""
    balance = stock.monthly_balance(ledger, month, scope_hospitals)

    totals = _bucket()
    monthly = Counter()
    for line, status in scoped:
        _add(totals, line, status)
        if not line.is_return:
            monthly[line.ship_date.strftime("%Y-%m")] += line.quantity

    all_consignees = Consignee.objects.all()
    lines_out = [
        {
            "id": line.id,
            "ship_date": _iso(line.ship_date),
            "shipment_id": line.shipment_id,
            "delivery_note": line.delivery_note,
            "consignee": line.consignee.display_name,
            "ship_to_desc": line.consignee.ship_to_desc,
            "country": line.consignee.country,
            "iso2": COUNTRY_ISO.get(line.consignee.country, ""),
            "item_code": line.item_code,
            "item_description": line.item_description,
            "lot": line.lot,
            "serial_number": line.serial_number,
            "quantity": line.quantity,
            "is_return": line.is_return,
            "expiry_date": _iso(expiries.get((line.item_code, line.lot)) or line.expiry_date),
            "status": status,
            "lot_left": None if line.serial_number or line.is_return else _lot_left(line, ledger),
            # Days since it shipped, while it is still out at the hospital.
            "age_days": (today - line.ship_date).days if status in ("on_loan", "lot_stock") else None,
            "salesperson": owner(line),
            "dn": note(line.delivery_note)["dn"],
            "pod": note(line.delivery_note)["pod"],
        }
        for line, status in reversed(scoped)
    ]

    status_counts = Counter()
    for line, status in scoped:
        status_counts[status] += 1

    day_docs = {} if viewing else documents.day_document_counts()
    board = None if viewing else tracker.build(
        all_lines, [c for c in entries if not c.voided], ledger, info, day_docs, group_country, COUNTRY_ISO,
        hospital_ok=lambda h: in_hospital_scope(h, group_country.get(h, ""), country, consignee),
        salesperson=salesperson, date_from=date_from, date_to=date_to, needle=needle, owners=owners,
    )
    hospitals_on_file = {line.consignee.display_name for line in all_lines}

    return {
        "tracker": board,
        # Everyone who answers for something now, plus the active master — for the filter.
        # Parenthesised: `-` binds tighter than `|`, and without them the blank
        # name of an account nobody owns slipped through as an empty option.
        "salesperson_options": sorted(({owners.account(h)["name"] for h in hospitals_on_file} | {
            owners.person(n["salesperson"])["name"] for n in info.values() if n["salesperson"]} | {
            p["name"] for p in owners.people.values() if p["is_active"]}) - {""}, key=str.casefold),
        # The salesperson master, for name suggestions and contact autofill in forms.
        "salespeople": sorted(owners.people.values(), key=lambda p: p["name"].casefold()),
        "has_unassigned_salesperson": any(not owner(line) for line in all_lines),
        # "hospital|YYYY-MM-DD" → {usage, invoice} documents on file, for the consumption list.
        "day_documents": {f"{h}|{d.isoformat()}": n for (h, d), n in day_docs.items() if h and d},
        "has_data": bool(all_lines),
        "has_any_upload": Upload.objects.exists(),
        "viewing_upload": upload_row(viewing) if viewing else None,
        "status_counts": dict(status_counts),
        "consumption_enabled": not viewing,
        "stock_index": [] if viewing else _stock_index(ledger, group_country, expiries, today),
        "ageing": None if viewing else build_ageing(ledger, scope_hospitals, group_country, today, needle),
        "consumption": consumption,
        "returns": returns,
        "balance": {
            "month": month,
            "months": months,
            "rows": [{**r, "country": group_country.get(r["hospital"], ""),
                      "iso2": COUNTRY_ISO.get(group_country.get(r["hospital"], ""), "")} for r in balance],
        },
        "kpis": {
            **_bucket_out(totals),
            "used": sum(c["quantity"] for c in consumption if not c["voided"]),
            "on_hand": sum(lot.on_hand for lot in scope_lots),
            "expiring_lots": sum(
                1 for lot in scope_lots
                if lot.on_hand > 0
                and stock.expiry_tier(expiries.get((lot.item_code, lot.lot)), today) in ("expired", "urgent", "soon")
            ),
            "conflicts": len(ledger.conflicts),
            "countries": len({line.consignee.country for line, _ in scoped}),
            "consignees": len(groups),
            "serialised_units": sum(ln.quantity for ln, _ in scoped if ln.serial_number and not ln.is_return),
            "unassigned_consignees": all_consignees.filter(country="").count(),
            "unconfirmed_consignees": all_consignees.exclude(country="").filter(country_confirmed=False).count(),
        },
        "countries": countries,
        "consignees": consignees,
        "monthly": [{"month": m, "units": monthly[m]} for m in sorted(monthly)],
        "lines": lines_out,
        "uploads": upload_rows(),
        "country_options": [{"name": n, "iso2": c} for n, c in COUNTRIES],
        # For the manual-entry form: who has been shipped to, and the products
        # seen so far (item code → description), so neither is retyped.
        "ship_to_options": [
            {"ship_to_desc": c.ship_to_desc, "ship_to_code": c.ship_to_code, "display_name": c.display_name}
            for c in all_consignees.order_by("ship_to_desc")
        ],
        "known_products": dict(
            ShipmentLine.objects.exclude(item_description="")
            .order_by("item_code", "item_description")
            .values_list("item_code", "item_description")
            .distinct()
        ),
        "document_accept": documents.ACCEPT,
    }


def ageing_units(ledger, hospitals, today):
    """Every holding on hand in `hospitals`: one row per serial, or per arrival batch of loose units."""
    rows = []
    for (hospital, _, _), lot in ledger.lots.items():
        if hospital not in hospitals or lot.on_hand <= 0:
            continue
        held = [(when, 1, sn) for sn, when in lot.serials.items()] + [(when, qty, "") for when, qty in lot.batches]
        for when, qty, serial in held:
            days = max((today - when).days, 0)
            rows.append({"hospital": hospital, "item_code": lot.item_code, "item_description": lot.item_description,
                         "lot": lot.lot, "serial": serial, "units": qty, "shipped": when, "days": days,
                         "bucket": stock.AGE_BUCKETS[stock.age_bucket(days)][1]})
    return sorted(rows, key=lambda r: (-r["days"], r["hospital"].casefold(), r["item_description"]))


def build_ageing(ledger, hospitals, group_country, today, needle=""):
    """Shipping ageing of the stock on hand, product by product — where it sits and for how long.

    Each product: units on hand, the age of its oldest unit, the unit-weighted
    average age, units per age bucket, and its holdings (hospital + lot).
    """
    labels = [label for _, label in stock.AGE_BUCKETS]
    totals = [0] * len(labels)
    products = {}
    for (hospital, item_code, lot_code), lot in ledger.lots.items():
        if hospital not in hospitals or lot.on_hand <= 0:
            continue
        if needle and needle not in " ".join((item_code, lot.item_description, lot_code, hospital, *lot.serials)).casefold():
            continue
        a = stock.lot_ageing(lot, today)
        units = sum(a["buckets"])
        p = products.setdefault(item_code, {
            "item_code": item_code, "item_description": lot.item_description, "on_hand": 0, "buckets": [0] * len(labels),
            "age_days": None, "age_total": 0, "units_dated": 0, "holdings": [],
        })
        p["on_hand"] += lot.on_hand
        p["buckets"] = [x + y for x, y in zip(p["buckets"], a["buckets"])]
        totals = [x + y for x, y in zip(totals, a["buckets"])]
        if a["age_days"] is not None:
            p["age_days"] = max(p["age_days"] or 0, a["age_days"])
            p["age_total"] += (a["avg_age_days"] or 0) * units
            p["units_dated"] += units
        country = group_country.get(hospital, "")
        p["holdings"].append({
            "hospital": hospital, "country": country, "iso2": COUNTRY_ISO.get(country, ""), "lot": lot_code,
            "on_hand": lot.on_hand, "oldest_in": _iso(a["oldest_in"]), "age_days": a["age_days"],
            "avg_age_days": a["avg_age_days"], "buckets": a["buckets"],
            "serials": sorted(({"serial": sn, "days": max((today - when).days, 0)} for sn, when in lot.serials.items()),
                              key=lambda s: -s["days"]),
        })
    rows = []
    for p in products.values():
        p["avg_age_days"] = round(p.pop("age_total") / p["units_dated"]) if p["units_dated"] else None
        p.pop("units_dated")
        p["holdings"].sort(key=lambda h: -(h["age_days"] or 0))
        rows.append(p)
    rows.sort(key=lambda p: (-(p["age_days"] or 0), p["item_description"]))
    dated = sum(totals)
    return {
        "labels": labels,
        "buckets": totals,
        "on_hand": sum(p["on_hand"] for p in rows),
        "avg_age_days": round(sum(p["avg_age_days"] * sum(p["buckets"]) for p in rows if p["avg_age_days"] is not None)
                              / dated) if dated else None,
        "products": rows,
    }


def delivery_note_detail(delivery_note, upload_id=""):
    """One delivery note — its lines, salesperson and documents — for its dialog.

    Shows the current copy, or the copy a past upload brought when
    `upload_id` is given. Raises ValueError when there is no such note.
    """
    lines = ShipmentLine.objects.select_related("consignee", "upload", "upload__uploaded_by").defer(
        "upload__file_data"
    ).filter(delivery_note=delivery_note)
    lines = lines.filter(upload_id=upload_id) if str(upload_id or "").isdigit() else lines.filter(is_current=True)
    lines = sorted(lines, key=lambda ln: ln.row_number)
    if not lines:
        raise ValueError(f"No delivery note {delivery_note} on file.")
    first = lines[0]
    record = DeliveryNote.objects.filter(delivery_note=delivery_note).first()
    hospital = first.consignee.display_name
    account = tracker.Owners(
        ShipmentLine.objects.filter(consignee__display_name=hospital, is_current=True).select_related("consignee"),
        documents.note_info(), hospitals=[hospital],
    ).account(hospital)
    expiries = stock.expiry_map()
    return {
        "delivery_note": delivery_note,
        "shipment_id": first.shipment_id,
        "ship_date": _iso(first.ship_date),
        "hospital": first.consignee.display_name,
        "ship_to_desc": first.consignee.ship_to_desc,
        "ship_to_code": first.ship_to_code or first.consignee.ship_to_code,
        "country": first.consignee.country,
        "iso2": COUNTRY_ISO.get(first.consignee.country, ""),
        "company": first.company,
        "is_return": first.is_return,
        "is_current": first.is_current,
        "upload": upload_row(first.upload) if first.upload else None,
        "units": sum(ln.quantity for ln in lines),
        "lines": [
            {
                "item_code": ln.item_code,
                "item_description": ln.item_description,
                "lot": ln.lot,
                "serial_number": ln.serial_number,
                "quantity": ln.quantity,
                "expiry_date": _iso(expiries.get((ln.item_code, ln.lot)) or ln.expiry_date),
            }
            for ln in lines
        ],
        "salesperson": {f: getattr(record, f, "") for f in documents.SALESPERSON_FIELDS},
        # Who answers for the note when it names nobody.
        "account_salesperson": account,
        "documents": documents.note_documents(delivery_note),
    }


@transaction.atomic
def update_salesperson(data, user):
    dn = _clean(data.get("delivery_note"))[:50]
    if not ShipmentLine.objects.filter(delivery_note=dn).exists():
        raise ValueError(f"No delivery note {dn} on file.")
    documents.set_salesperson(dn, documents.clean_salesperson(data), user)
    return dn


def update_account_salesperson(data, user):
    """Hand an account to a salesperson (account master). Returns how many notes let go of another name."""
    hospital = " ".join(str(data.get("hospital") or "").split())
    return documents.set_account_salesperson(
        hospital, documents.clean_salesperson(data), bool(data.get("overwrite")), user
    )


def salesperson_master():
    """The Salespeople dialog: the master with each person's accounts, and every account with its owner."""
    masters.sync_from_notes()
    lines = list(ShipmentLine.objects.filter(is_current=True).select_related("consignee"))
    owners = tracker.Owners(lines, documents.note_info())
    group_country = {c.display_name: c.country for c in Consignee.objects.order_by("country")}
    histories = masters.histories()
    held = Counter()
    accounts = []
    for hospital in sorted({ln.consignee.display_name for ln in lines}, key=str.casefold):
        owner = owners.account(hospital)
        source, since = owners.account_source(hospital)
        held[owner["name"].casefold()] += bool(owner["name"])
        country = group_country.get(hospital, "")
        accounts.append({
            "hospital": hospital, "country": country, "iso2": COUNTRY_ISO.get(country, ""),
            "salesperson": owner["name"], "source": source, "since": since, "history": histories.get(hospital, []),
        })
    people = [{**p, "accounts": held[p["name"].casefold()]}
              for p in sorted(owners.people.values(), key=lambda p: p["name"].casefold())]
    return {
        "salespeople": people,
        "accounts": accounts,
        "roles": [{"value": k, "label": v} for k, v in masters.ROLES.items()],
        "countries": [name for name, _ in COUNTRIES],
    }


def save_salesperson(data, user):
    masters.save_salesperson(data, user)
    return salesperson_master()


def assign_account(data, user):
    """Assign an account from the master dialog: a salesperson by id, or nobody."""
    hospital = " ".join(str(data.get("hospital") or "").split())
    if not ShipmentLine.objects.filter(consignee__display_name=hospital, is_current=True).exists():
        raise ValueError(f"No 3PL hospital called {hospital!r}.")
    person = None
    if data.get("salesperson_id"):
        person = masters.Salesperson.objects.filter(pk=data["salesperson_id"]).first()
        if person is None:
            raise ValueError("That salesperson is no longer in the master.")
    masters.assign(hospital, person, user)
    return salesperson_master()


def usage_day_detail(hospital, day):
    """One hospital's surgery use on one day, with its usage form / PO and sales invoice — for its dialog."""
    when = _parse_date(day or "")
    if when is None:
        raise ValueError("Give the day as YYYY-MM-DD.")
    entries = Consumption.objects.filter(
        consignee__display_name=hospital, consumption_date=when, voided=False
    ).select_related("consignee", "recorded_by", "voided_by")
    rows = [stock.consumption_row(c) for c in entries]
    if not rows:
        raise ValueError(f"No surgery use recorded at {hospital} on {when:%d.%m.%Y}.")
    return {
        "hospital": hospital,
        "date": when.isoformat(),
        "entries": rows,
        "units": sum(r["quantity"] for r in rows),
        "documents": documents.day_documents(hospital, when),
    }


# ── Template ─────────────────────────────────────────────────────────────────
def _finish_help_sheet(sheet):
    from openpyxl.styles import Alignment, Font

    for col, width in zip("ABC", (24, 11, 100)):
        sheet.column_dimensions[col].width = width
    for row in sheet.iter_rows(min_row=2):
        row[2].alignment = Alignment(wrap_text=True, vertical="top")
        row[0].font = Font(bold=True)


def sheet_template(spec, help_texts, title, widths, notes=()):
    """An empty sheet in `spec`'s layout plus a "How to fill" sheet.

    Required headers are dark blue, optional ones lighter. The importer reads
    the first sheet whose header row matches, so the help sheet is never
    mistaken for data.
    """
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Font, PatternFill

    required_fill = PatternFill("solid", fgColor="0056B3")
    optional_fill = PatternFill("solid", fgColor="6B8FC7")
    white = Font(bold=True, color="FFFFFF")

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = title
    sheet.append(spec.headers)
    for cell, (_, header, required) in zip(sheet[1], spec.columns):
        cell.font = white
        cell.fill = required_fill if required else optional_fill
        if not required:
            cell.comment = Comment(f"Optional. {help_texts[header]}", "3PL Consignment")
    for col, width in enumerate(widths, start=1):
        sheet.column_dimensions[sheet.cell(row=1, column=col).column_letter].width = width
    sheet.freeze_panes = "A2"

    help_sheet = workbook.create_sheet("How to fill")
    help_sheet.append(["Column", "Required", "What goes in it"])
    for cell in help_sheet[1]:
        cell.font = white
        cell.fill = required_fill
    for _, header, required in spec.columns:
        help_sheet.append([header, "Yes" if required else "Optional", help_texts[header]])
    if notes:
        help_sheet.append([])
        for note in notes:
            help_sheet.append(list(note))
    _finish_help_sheet(help_sheet)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def template_workbook():
    """An empty Shipments Report in the exact layout the importer reads."""
    return sheet_template(
        SHIPMENTS, COLUMN_HELP, "Shipments_Report",
        widths=[22, 20, 18, 44, 14, 18, 40, 14, 20, 14, 10, 14, 24, 30, 18, 26, 26],
        notes=[(
            "Documents", "",
            "Drop the 3PL's delivery note documents and the proofs of delivery together with this sheet. Each file "
            "is matched to its delivery note by the DN FILE / POD FILE columns, or by its own name: DN_<note> or just "
            "<note> for the delivery note (e.g. 122931.pdf), POD_<note> for the proof of delivery. PDF, JPG, PNG, "
            "WEBP or HEIC, up to 10 MB each. Usage forms / POs and sales invoices belong to the days of use: send "
            "them with a Usage sheet. Anything missing stays pending on the Tracker, where it can be added later.",
        )],
    )
