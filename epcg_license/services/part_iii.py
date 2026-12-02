"""EPCG – Part III (Form 3): the export obligation against an issued licence.

Part III opens with Part II, once DGFT has issued the licence number, and is
filled by the GST team only. Like Part II, most of it is read rather than
typed:

  * from Part I — the licence header, DGFT Lic. Sr. No., suppliers and, per
    machine line, the description, quantity, duty saved and export obligation
    as per the licence;
  * from Part II — the received quantity, the IC File No. and the IC status.

What GST types:

  * per machine line — the actual duty saved as per BOE (INR) and the date of
    installation. The USD figure is the INR one at the line's export exchange
    rate, and the actual export obligation is the actual duty times the line's
    multiplier, as the workbook works them out;
  * per application — the export shipments (shipping bill, invoice, BRC, FOB
    and rates) and the licence's status, file no. and action remarks.

The obligation a shipment counts against is the actual one where GST has
typed the actual duty, and the licence's otherwise, line by line. The EO is
tracked in the licence's foreign currency (USD), like Part I's EO (FC).

The screen and the server exchange:

    {"licence": {...}, "status": {...}, "ic": {...},
     "sheets": [{"request_id": pk, ..., "rows": [{"item_id": ...}, ...]}],
     "exports": [{...}, ...], "totals": {...}}
"""
from decimal import Decimal

from django.utils import timezone

from ..models import EPCGPartII, EPCGPartIII, EPCGPartIIIExport, EPCGPartIIIItem
from .calculations import _money
from .part_i import _iso, _num, _parse_date, _parse_decimal
from .part_ii import _item_id

# Typed on Part III, per machine line.
ROW_NUMBERS = ("actual_duty_saved_inr",)
ROW_DATES = ("installation_date",)
ROW_FIELDS = ROW_NUMBERS + ROW_DATES
ROW_DERIVED = ("actual_duty_saved_fc", "actual_export_obligation_inr",
               "actual_export_obligation_fc")

# Typed per export shipment.
EXPORT_TEXT = ("goods_description", "hsn_code", "invoice_no", "sb_no",
               "port_code", "brc_no", "currency")
EXPORT_DATES = ("invoice_date", "sb_date", "brc_date")
EXPORT_NUMBERS = ("invoice_value", "export_proceeds", "fob_value_fc",
                  "exchange_rate_fc", "exchange_rate_usd")
EXPORT_FIELDS = EXPORT_TEXT + EXPORT_DATES + EXPORT_NUMBERS
EXPORT_DERIVED = ("difference_in_receipt", "fob_value_inr", "fob_value_usd")
EXPORT_MAX = {"goods_description": 500, "hsn_code": 20, "invoice_no": 100,
              "sb_no": 100, "port_code": 60, "brc_no": 100, "currency": 20}

STATUS_TEXT = ("license_status", "file_no")
STATUS_MAX = {"license_status": 120, "file_no": 100}

# Read from the Part I line, shown read-only.
PART_I_TEXT = ("description", "currency")
PART_I_NUMBERS = ("quantity", "duty_saved_inr", "duty_saved_fc",
                  "export_obligation_inr", "export_obligation_fc",
                  "exchange_rate_export", "export_obligation_multiplier")

# Offered on the screen; the field itself is free text.
LICENSE_STATUSES = ("EO Running", "EODC Applied", "EODC Received",
                    "Licence Redeemed / Closed")

LABELS = {
    "actual_duty_saved_inr": "Actual Duty Saved as per BoE (INR)",
    "installation_date": "Date of Installation",
    "goods_description": "Description of Goods Exported (SB)",
    "hsn_code": "HSN Code",
    "invoice_no": "Export Invoice No.",
    "invoice_date": "Export Invoice Date",
    "invoice_value": "Export Invoice Value",
    "sb_no": "SB No.",
    "sb_date": "SB Date",
    "port_code": "Port Code",
    "brc_no": "BRC No.",
    "brc_date": "BRC Date",
    "export_proceeds": "Export Proceeds",
    "currency": "Currency",
    "fob_value_fc": "Export (FOB Value)",
    "exchange_rate_fc": "Exchange Rate FC",
    "exchange_rate_usd": "Exchange Rate in USD",
    "license_status": "Status of EPCG License",
    "file_no": "File No.",
}

INR = "INR"
USD = "USD"


# ═════════════════════════════════════════════════════════════════════════════
# CALCULATION
# ═════════════════════════════════════════════════════════════════════════════

def line_figures(line, actual_inr):
    """The actual duty in USD and the actual export obligation for one line,
    from the actual duty in INR. None where the INR figure is not typed."""
    if actual_inr is None:
        return {"actual_duty_saved_fc": None,
                "actual_export_obligation_inr": None,
                "actual_export_obligation_fc": None}
    multiplier = line.export_obligation_multiplier or Decimal("6")
    rate = line.exchange_rate_export
    actual_fc = _money(actual_inr / rate) if rate else None
    return {
        "actual_duty_saved_fc": actual_fc,
        "actual_export_obligation_inr": _money(actual_inr * multiplier),
        "actual_export_obligation_fc": (_money(actual_fc * multiplier)
                                        if actual_fc is not None else None),
    }


def export_figures(values):
    """The derived columns of one shipment, from its typed values."""
    fob = values.get("fob_value_fc")
    currency = (values.get("currency") or "").strip().upper()
    rate_fc = values.get("exchange_rate_fc")
    rate_usd = values.get("exchange_rate_usd")
    invoice = values.get("invoice_value")
    proceeds = values.get("export_proceeds")

    fob_inr = fob_usd = None
    if fob is not None:
        if currency == INR:
            fob_inr = _money(fob)
        elif rate_fc:
            fob_inr = _money(fob * rate_fc)
        if currency == USD:
            fob_usd = _money(fob)
        elif fob_inr is not None and rate_usd:
            fob_usd = _money(fob_inr / rate_usd)
    return {
        "difference_in_receipt": (_money(invoice - proceeds)
                                  if invoice is not None and proceeds is not None
                                  else None),
        "fob_value_inr": fob_inr,
        "fob_value_usd": fob_usd,
    }


def _sum(values):
    values = [v for v in values if v is not None]
    return sum(values, Decimal("0")) if values else None


def totals(lines, exports):
    """The application's obligation, what is fulfilled and what is pending.

    `lines` are (part_i_line, actual_eo_inr, actual_eo_fc) — the actual
    obligation where typed, else the licence's. `exports` are dicts with
    fob_value_inr / fob_value_usd.
    """
    eo_lic_inr = _sum(line.export_obligation_inr for line, _i, _f in lines)
    eo_lic_fc = _sum(line.export_obligation_fc for line, _i, _f in lines)
    eo_inr = _sum(a if a is not None else line.export_obligation_inr
                  for line, a, _f in lines)
    eo_fc = _sum(a if a is not None else line.export_obligation_fc
                 for line, _i, a in lines)
    done_inr = _sum(e.get("fob_value_inr") for e in exports)
    done_fc = _sum(e.get("fob_value_usd") for e in exports)
    zero = Decimal("0")

    def pending(target, done):
        if target is None:
            return None
        return max(target - (done or zero), zero)

    return {
        "eo_licence_inr": eo_lic_inr, "eo_licence_fc": eo_lic_fc,
        "eo_inr": eo_inr, "eo_fc": eo_fc,
        "fulfilled_inr": done_inr, "fulfilled_fc": done_fc,
        "pending_inr": pending(eo_inr, done_inr),
        "pending_fc": pending(eo_fc, done_fc),
        "eo_status": EPCGPartIII.status_for(eo_fc, done_fc),
    }


# ═════════════════════════════════════════════════════════════════════════════
# READING
# ═════════════════════════════════════════════════════════════════════════════

def part_iii_of(req):
    return getattr(req, "part_iii", None)


def _saved_items(part_iii):
    if part_iii is None:
        return {}
    return {i.part_i_item_id: i for i in part_iii.items.all()
            if i.part_i_item_id}


def _received(req):
    """Received qty per Part I line, from Part II."""
    part_ii = getattr(req, "part_ii", None)
    if part_ii is None:
        return {}
    return {i.part_i_item_id: i.received_qty for i in part_ii.items.all()}


def sheet_payload(req):
    part_i = req.part_i
    saved = _saved_items(part_iii_of(req))
    received = _received(req)
    rows = []
    for line in part_i.items.all():
        item = saved.get(line.pk)
        row = {"item_id": line.pk, "row_no": line.row_no,
               "received_qty": _num(received.get(line.pk))}
        row.update({f: getattr(line, f) or "" for f in PART_I_TEXT})
        row.update({f"pi_{f}": _num(getattr(line, f)) for f in PART_I_NUMBERS})
        if item is not None:
            row.update({f: _num(getattr(item, f))
                        for f in ROW_NUMBERS + ROW_DERIVED})
            row.update({f: _iso(getattr(item, f)) for f in ROW_DATES})
        else:
            row.update({f: "" for f in ROW_FIELDS + ROW_DERIVED})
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


def status_payload(part_iii):
    if part_iii is None:
        return {"license_status": "", "file_no": "", "action_remarks": "",
                "eo_status": EPCGPartIII.EO_PENDING}
    return {"license_status": part_iii.license_status,
            "file_no": part_iii.file_no,
            "action_remarks": part_iii.action_remarks,
            "eo_status": part_iii.eo_status or EPCGPartIII.EO_PENDING}


def ic_payload(req):
    """The Installation Certificate, as Part II has it — read-only here."""
    part_ii = getattr(req, "part_ii", None)
    if part_ii is None:
        return {"ic_file_no": "", "ic_approval_status": EPCGPartII.IC_PENDING,
                "import_status": EPCGPartII.IMPORT_PENDING}
    return {"ic_file_no": part_ii.ic_file_no,
            "ic_approval_status": part_ii.ic_approval_status,
            "import_status": part_ii.import_status}


def _export_dict(export):
    out = {f: getattr(export, f) or "" for f in EXPORT_TEXT}
    out.update({f: _iso(getattr(export, f)) for f in EXPORT_DATES})
    out.update({f: _num(getattr(export, f))
                for f in EXPORT_NUMBERS + EXPORT_DERIVED})
    return out


def exports_payload(primary):
    part_iii = part_iii_of(primary)
    if part_iii is None:
        return []
    return [_export_dict(e) for e in part_iii.exports.all()]


def _line_actuals(members):
    """(line, actual EO INR, actual EO FC) for every machine of the
    application, as last saved."""
    out = []
    for member in members:
        saved = _saved_items(part_iii_of(member))
        for line in member.part_i.items.all():
            item = saved.get(line.pk)
            out.append((line,
                        item.actual_export_obligation_inr if item else None,
                        item.actual_export_obligation_fc if item else None))
    return out


def application_totals(members):
    primary = members[0]
    part_iii = part_iii_of(primary)
    exports = ([{f: getattr(e, f) for f in EXPORT_DERIVED}
                for e in part_iii.exports.all()] if part_iii else [])
    return totals(_line_actuals(members), exports)


def totals_payload(members):
    out = application_totals(members)
    return {k: (_num(v) if not isinstance(v, str) else v)
            for k, v in out.items()}


def application_status(members):
    return application_totals(members)["eo_status"]


# ═════════════════════════════════════════════════════════════════════════════
# VALIDATION
# ═════════════════════════════════════════════════════════════════════════════

def _err(field, message, row=None):
    return {"row": row, "field": field, "message": message}


def _number(values, field, add):
    raw = str(values.get(field) or "").strip()
    if not raw:
        return None
    value = _parse_decimal(raw)
    if value is None:
        add(field, f"{LABELS[field]} must be a number.")
    elif value < 0:
        add(field, f"{LABELS[field]} cannot be negative.")
        return None
    return value


def _dates(values, fields, add):
    for field in fields:
        raw = str(values.get(field) or "").strip()
        if raw and _parse_date(raw) is None:
            add(field, f"{LABELS[field]} is not a valid date.")


def validate_rows(req, rows):
    """Errors for one sheet's machine lines. Nothing is mandatory — Part III
    fills in over the life of the licence — but what is typed must be
    storable."""
    lines = {line.pk: line for line in req.part_i.items.all()}
    errors = []
    for index, row in enumerate(rows or [], start=1):
        line = lines.get(_item_id(row))
        if line is None:
            errors.append(_err("rows", "This register has changed since it "
                                       "was opened. Reload the page.", index))
            continue
        who = f"Machine {line.row_no}: "

        def add(field, message, index=index, who=who):
            errors.append(_err(field, who + message, index))

        _number(row, "actual_duty_saved_inr", add)
        _dates(row, ROW_DATES, add)
    return errors


def _is_blank(export):
    return not any(str(export.get(f) or "").strip() for f in EXPORT_FIELDS)


def validate_exports(exports):
    """Errors for the shipments, as {export, field, message}. A shipment's FOB
    only counts towards the obligation once it can be converted, so an FOB
    value asks for its currency and the rates that convert it."""
    errors = []
    for index, export in enumerate(exports or [], start=1):
        if _is_blank(export):
            continue
        who = f"Shipment {index}: "

        def add(field, message, index=index, who=who):
            errors.append({"export": index, "field": field,
                           "message": who + message})

        _dates(export, EXPORT_DATES, add)
        for field in EXPORT_TEXT:
            if len(str(export.get(field) or "").strip()) > EXPORT_MAX[field]:
                add(field, f"{LABELS[field]} is too long.")
        numbers = {f: _number(export, f, add) for f in EXPORT_NUMBERS}

        has_sb_no = bool(str(export.get("sb_no") or "").strip())
        has_sb_date = bool(str(export.get("sb_date") or "").strip())
        if has_sb_no and not has_sb_date:
            add("sb_date", "Enter the SB Date as well.")
        elif has_sb_date and not has_sb_no:
            add("sb_no", "Enter the SB No. as well.")

        if numbers["fob_value_fc"] is None:
            continue
        currency = str(export.get("currency") or "").strip().upper()
        if not currency:
            add("currency", "Enter the Currency of the FOB value.")
            continue
        if currency != INR and not numbers["exchange_rate_fc"]:
            add("exchange_rate_fc", f"Enter the Exchange Rate FC (INR per "
                                    f"{currency}).")
        if currency != USD and not numbers["exchange_rate_usd"]:
            add("exchange_rate_usd", "Enter the Exchange Rate in USD (INR "
                                     "per USD) to count this FOB in USD.")
    return errors


def validate_status(status):
    errors = []
    for field in STATUS_TEXT:
        if len(str((status or {}).get(field) or "").strip()) > STATUS_MAX[field]:
            errors.append(_err(field, f"{LABELS[field]} is too long."))
    return errors


# ═════════════════════════════════════════════════════════════════════════════
# WRITING
# ═════════════════════════════════════════════════════════════════════════════

def apply_lines(req, rows, status, user=None):
    """Write one request's machine lines and the licence status block;
    returns its Part III. Lines are matched to Part I by `item_id`."""
    part_iii, _created = EPCGPartIII.objects.get_or_create(request=req)
    username = getattr(user, "username", None) or None
    lines = {line.pk: line for line in req.part_i.items.all()}
    saved = _saved_items(part_iii)

    for row in rows or []:
        line = lines.get(_item_id(row))
        if line is None:
            continue
        item = saved.get(line.pk) or EPCGPartIIIItem(
            part_iii=part_iii, part_i_item=line, created_by=username)
        item.row_no = line.row_no
        item.actual_duty_saved_inr = _parse_decimal(
            row.get("actual_duty_saved_inr"))
        item.installation_date = _parse_date(row.get("installation_date"))
        for field, value in line_figures(line,
                                         item.actual_duty_saved_inr).items():
            setattr(item, field, value)
        item.updated_by = username
        item.save()

    status = status or {}
    for field in STATUS_TEXT:
        setattr(part_iii, field,
                str(status.get(field) or "").strip()[:STATUS_MAX[field]])
    part_iii.action_remarks = str(status.get("action_remarks") or "").strip()
    part_iii.saved_at = timezone.now()
    part_iii.updated_by = username
    part_iii.save()
    return part_iii


def apply_exports(primary, exports, user=None):
    """Replace the application's shipments, kept on its first member.

    Hard-deleted and rewritten, like Part I's machine rows: this is GST's
    working sheet, and every save is in the audit trail.
    """
    part_iii, _created = EPCGPartIII.objects.get_or_create(request=primary)
    username = getattr(user, "username", None) or None
    part_iii.exports.all().delete()
    objects = []
    for index, export in enumerate(
            (e for e in exports or [] if not _is_blank(e)), start=1):
        values = {f: str(export.get(f) or "").strip() for f in EXPORT_TEXT}
        values["currency"] = values["currency"].upper()
        values.update({f: _parse_date(export.get(f)) for f in EXPORT_DATES})
        values.update({f: _parse_decimal(export.get(f))
                       for f in EXPORT_NUMBERS})
        values.update(export_figures(values))
        objects.append(EPCGPartIIIExport(
            part_iii=part_iii, row_no=index,
            created_by=username, updated_by=username, **values))
    EPCGPartIIIExport.objects.bulk_create(objects)


def set_status(members):
    """Work the EO status out over the whole application and store it on
    every member."""
    eo_status = application_status(members)
    for member in members:
        EPCGPartIII.objects.filter(request=member).update(eo_status=eo_status)
    return eo_status
