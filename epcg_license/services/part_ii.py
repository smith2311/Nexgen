"""EPCG – Part II (Form 2): imports against an issued licence.

Part II follows a registered Part I once DGFT has issued the licence number.
Almost everything on it is Part I's, read from the frozen register rather
than copied: the licence header, the POs and, per machine line, the
descriptions, the PO quantity and every duty and obligation figure. What GST
types here is only what happens at import:

  * per machine line — asset code (pre-filled from the SAP Material), price
    and currency as per BOE, received quantity, invoice and BOE particulars;
  * per application — the Installation Certificate.

The screen and the server exchange the same shape as Part I:

    {"licence": {...}, "ic": {...},
     "sheets": [{"request_id": pk, "request_no": "...",
                 "dgft_lic_sr_no": "...",
                 "purchase_orders": [{...}, ...],
                 "rows": [{"item_id": <Part I line pk>, ...}, ...]}, ...]}

Rows are keyed by their Part I line, so a save updates the line it was
typed against however the screen orders them.
"""
from django.utils import timezone

from ..models import EPCGPartII, EPCGPartIIItem
from .part_i import _iso, _num, _parse_date, _parse_decimal

# Typed on Part II, per machine line.
ROW_TEXT = ("asset_code", "currency_boe", "invoice_no", "boe_no")
ROW_DATES = ("invoice_date", "boe_date")
ROW_NUMBERS = ("price_in_fc_boe", "received_qty")
ROW_FIELDS = ROW_TEXT + ROW_DATES + ROW_NUMBERS
ROW_MAX = {"asset_code": 60, "currency_boe": 20, "invoice_no": 100,
           "boe_no": 100}

IC_TEXT = ("ic_file_no",)
IC_DATES = ("ic_file_date", "ic_approval_date")
IC_FIELDS = IC_TEXT + IC_DATES

# Read from the Part I line, shown read-only. The order is the screen's and
# the export's: Form 1's figures from freight to the export obligation.
PART_I_TEXT = ("description", "application_function", "fg_details",
               "fg_hsn_code", "currency")
PART_I_NUMBERS = (
    "quantity", "price_in_fc_po", "price_in_fc",
    "freight_percent", "insurance_percent", "freight_value",
    "insurance_value", "cif_value", "exchange_rate_import",
    "assessable_value", "bcd_percent", "bcd_value", "sws_percent",
    "sws_value", "igst_percent", "igst_value", "duty_saved_inr",
    "duty_saved_fc", "export_obligation_inr", "export_obligation_fc",
    "exchange_rate_export",
)

LABELS = {
    "asset_code": "Asset Code",
    "price_in_fc_boe": "Price in FC (As per BOE)",
    "currency_boe": "Currency (As per BOE)",
    "received_qty": "Received Qty",
    "invoice_no": "Invoice No.",
    "invoice_date": "Invoice Date",
    "boe_no": "BOE No.",
    "boe_date": "BOE Date",
    "ic_file_no": "IC File No.",
    "ic_file_date": "IC File Date",
    "ic_approval_date": "IC Approval Date",
}


# ═════════════════════════════════════════════════════════════════════════════
# READING
# ═════════════════════════════════════════════════════════════════════════════

def part_ii_of(req):
    return getattr(req, "part_ii", None)


def _defaults(line):
    """A Part II line before GST has typed anything: the asset code and the
    BOE price and currency start as Part I has them; the rest is blank."""
    return {
        "asset_code": line.material_code or "",
        "price_in_fc_boe": _num(line.price_in_fc_po
                                if line.price_in_fc_po is not None
                                else line.price_in_fc),
        "currency_boe": line.currency or "",
        "received_qty": "",
        "invoice_no": "", "invoice_date": "",
        "boe_no": "", "boe_date": "",
    }


def _typed(item):
    out = {f: getattr(item, f) or "" for f in ROW_TEXT}
    out.update({f: _iso(getattr(item, f)) for f in ROW_DATES})
    out.update({f: _num(getattr(item, f)) for f in ROW_NUMBERS})
    return out


def _saved_items(part_ii):
    if part_ii is None:
        return {}
    return {i.part_i_item_id: i for i in part_ii.items.all()
            if i.part_i_item_id}


def sheet_payload(req):
    part_i = req.part_i
    saved = _saved_items(part_ii_of(req))
    rows = []
    for line in part_i.items.all():
        item = saved.get(line.pk)
        row = {"item_id": line.pk, "row_no": line.row_no}
        row.update({f: getattr(line, f) or "" for f in PART_I_TEXT})
        row.update({f"pi_{f}": _num(getattr(line, f)) for f in PART_I_NUMBERS})
        row.update(_typed(item) if item is not None else _defaults(line))
        row["import_status"] = (item.import_status if item is not None
                                else EPCGPartII.IMPORT_PENDING)
        rows.append(row)
    return {
        "request_id": req.pk,
        "request_no": req.request_no,
        "indent_no": part_i.indent_no,
        "dgft_lic_sr_no": part_i.dgft_lic_sr_no,
        "purchase_orders": [
            {"po_no": po.po_no,
             "supplier_name_address": po.supplier_name_address,
             "country": po.country}
            for po in part_i.purchase_orders.all()
        ],
        "rows": rows,
    }


def licence_payload(part_i):
    return {"epcg_license_no": part_i.epcg_license_no,
            "epcg_license_date": _iso(part_i.epcg_license_date)}


def ic_payload(part_ii):
    if part_ii is None:
        return {"ic_file_no": "", "ic_file_date": "", "ic_approval_date": "",
                "ic_approval_status": EPCGPartII.IC_PENDING}
    out = {f: getattr(part_ii, f) or "" for f in IC_TEXT}
    out.update({f: _iso(getattr(part_ii, f)) for f in IC_DATES})
    out["ic_approval_status"] = part_ii.ic_approval_status
    return out


def application_status(members):
    """The import status of the whole application, over every member's
    lines. A line with no Part II row yet is pending."""
    statuses = []
    for member in members:
        saved = _saved_items(part_ii_of(member))
        for line in member.part_i.items.all():
            item = saved.get(line.pk)
            statuses.append(item.import_status if item is not None
                            else EPCGPartII.IMPORT_PENDING)
    return EPCGPartII.overall_status(statuses)


# ═════════════════════════════════════════════════════════════════════════════
# VALIDATION
# ═════════════════════════════════════════════════════════════════════════════

def _err(field, message, row=None):
    return {"row": row, "field": field, "message": message}


def validate_rows(req, rows):
    """Errors for one sheet's rows, as {row, field, message}. Nothing is
    mandatory — Part II fills in as goods arrive — but what is typed must be
    storable, and a line cannot have received more than was ordered."""
    lines = {line.pk: line for line in req.part_i.items.all()}
    errors = []
    for index, row in enumerate(rows or [], start=1):
        line = lines.get(_item_id(row))
        if line is None:
            errors.append(_err("rows", "This register has changed since it "
                                       "was opened. Reload the page.", index))
            continue
        errors += _row_errors(row, line, index)
    return errors


def _row_errors(row, line, index):
    who = f"Machine {line.row_no}: "

    def add(field, message):
        errors.append(_err(field, who + message, index))

    errors = []
    for field in ROW_DATES:
        raw = str(row.get(field) or "").strip()
        if raw and _parse_date(raw) is None:
            add(field, f"{LABELS[field]} is not a valid date.")
    for field in ROW_TEXT:
        if len(str(row.get(field) or "").strip()) > ROW_MAX[field]:
            add(field, f"{LABELS[field]} is too long.")

    price = _number(row, "price_in_fc_boe", add)
    if price is not None and price <= 0:
        add("price_in_fc_boe", "Price in FC (As per BOE) must be greater "
                               "than zero.")
    received = _number(row, "received_qty", add)
    if received is not None and received < 0:
        add("received_qty", "Received Qty cannot be negative.")
    elif (received is not None and line.quantity is not None
          and received > line.quantity):
        add("received_qty", f"Received Qty ({_num(received)}) is more than "
                            f"the PO Qty ({_num(line.quantity)}).")

    has_boe_no = bool(str(row.get("boe_no") or "").strip())
    has_boe_date = bool(str(row.get("boe_date") or "").strip())
    if has_boe_no and not has_boe_date:
        add("boe_date", "Enter the BOE Date as well.")
    elif has_boe_date and not has_boe_no:
        add("boe_no", "Enter the BOE No. as well.")
    if has_boe_no and received is None:
        add("received_qty", "Enter the Received Qty for this BOE.")
    return errors


def validate_ic(ic):
    errors = []
    for field in IC_DATES:
        raw = str((ic or {}).get(field) or "").strip()
        if raw and _parse_date(raw) is None:
            errors.append(_err(field, f"{LABELS[field]} is not a valid date."))
    return errors


def _item_id(row):
    try:
        return int(row.get("item_id"))
    except (TypeError, ValueError, AttributeError):
        return None


def _number(row, field, add):
    raw = str(row.get(field) or "").strip()
    if not raw:
        return None
    value = _parse_decimal(raw)
    if value is None:
        add(field, f"{LABELS[field]} must be a number.")
    return value


# ═════════════════════════════════════════════════════════════════════════════
# WRITING
# ═════════════════════════════════════════════════════════════════════════════

def apply(req, rows, ic, user=None):
    """Write one request's Part II lines and the IC block; returns the
    Part II. Lines are matched to Part I by `item_id` and updated in place."""
    part_ii, _created = EPCGPartII.objects.get_or_create(request=req)
    username = getattr(user, "username", None) or None
    lines = {line.pk: line for line in req.part_i.items.all()}
    saved = _saved_items(part_ii)

    for row in rows or []:
        line = lines.get(_item_id(row))
        if line is not None:
            saved[line.pk] = _write_line(part_ii, line, saved.get(line.pk),
                                         row, username)

    ic = ic or {}
    part_ii.ic_file_no = str(ic.get("ic_file_no") or "").strip()[:100]
    for field in IC_DATES:
        setattr(part_ii, field, _parse_date(ic.get(field)))
    part_ii.import_status = EPCGPartII.overall_status(
        (saved[pk].import_status if pk in saved
         else EPCGPartII.IMPORT_PENDING)
        for pk in lines)
    part_ii.saved_at = timezone.now()
    part_ii.updated_by = username
    part_ii.save()
    return part_ii


def _write_line(part_ii, line, item, row, username):
    if item is None:
        item = EPCGPartIIItem(part_ii=part_ii, part_i_item=line,
                              created_by=username)
    item.row_no = line.row_no
    for field in ROW_TEXT:
        setattr(item, field, str(row.get(field) or "").strip())
    for field in ROW_DATES:
        setattr(item, field, _parse_date(row.get(field)))
    for field in ROW_NUMBERS:
        setattr(item, field, _parse_decimal(row.get(field)))
    item.import_status = EPCGPartII.line_status(
        item.boe_no, item.boe_date, item.received_qty, line.quantity)
    item.updated_by = username
    item.save()
    return item
