"""EPCG – Part I register: what fills it, what makes it valid, how it is saved.

The register is the "Part I" sheet of Format.xlsx: one header plus a grid with
one row per machine. It opens pre-filled from Production Part A and Purchase
Part B for the chosen indent, and every pre-filled value stays editable — the
GST team corrects typos on the register rather than sending the request back.

GST may merge several requests into one EPCG application (EPCGMergeGroup).
The screen then shows one sheet per request and ONE licence block, so the
screen and the server exchange this shape everywhere:

    {"licence": {field: value, ...},
     "sheets": [{"request_id": pk, "request_no": "...",
                 "header": {field: value, ...},
                 "purchase_orders": [{field: value, ...}, ...],
                 "rows": [{field: value, ...}, ...]}, ...]}

An unmerged request is simply a group of one. `sheet_payload` builds a sheet
from Parts A and B or from what was stored, `apply` writes one back and
`apply_licence` writes the shared block. Keeping one shape means the "fetch",
"load a draft" and "save" paths cannot drift apart.

Stage transitions (draft, submit, licence update) live in services/workflow.py
and call into this module; nothing here moves `stage`.
"""
import re
from decimal import Decimal

from django.utils import timezone

from ..models import EPCGPartIItem, EPCGPartIPurchaseOrder
from . import calculations, hsn

HSN_RE = re.compile(r"^\d{8}$")

HEADER_TEXT = (
    "dgft_lic_sr_no", "indent_no", "plant_location", "indent_raised_by",
    "production_incharge", "plant_head",
)
HEADER_DATES = ("indent_date",)

# One row per Part B purchase order. The port is carried as its label text:
# the register is a copy GST may correct, not a link back to the Port Master.
PO_TEXT = ("po_no", "pi_no", "supplier_name_address", "country", "port")
PO_DATES = ("po_date", "pi_date", "expected_delivery_date")
PO_FIELDS = ("po_no", "po_date", "pi_no", "pi_date", "expected_delivery_date",
             "supplier_name_address", "country", "port")

# The licence block — shared by every request of a merged application.
LICENCE_TEXT = ("application_file_no", "epcg_license_no")
LICENCE_DATES = ("application_file_date", "epcg_license_date")
LICENCE_FIELDS = LICENCE_TEXT + LICENCE_DATES

ROW_TEXT = (
    "description_po", "description", "material_code", "hsn_code", "currency", "application_function",
    "fg_details", "fg_hsn_code",
)
# Inputs that must be greater than zero when given.
ROW_POSITIVE = (
    "quantity", "price_in_fc", "exchange_rate_import", "exchange_rate_export",
)
# Rates that may legitimately be zero (a 0% BCD line) but never negative.
ROW_RATES = (
    "freight_percent", "insurance_percent", "bcd_percent", "sws_percent",
    "igst_percent",
)
ROW_NUMBERS = ROW_POSITIVE + ROW_RATES
# Price in FC as per PO: copied from Part B and shown read-only, so it is
# stored as sent but never validated or calculated on.
ROW_REFERENCE = ("price_in_fc_po",)

# Labels for messages, matching the column headings on screen.
LABELS = {
    "dgft_lic_sr_no": "DGFT Lic. Sr. No.",
    "indent_no": "Indent No.",
    "application_file_no": "EPCG Application File No.",
    "application_file_date": "EPCG Application File Date",
    "epcg_license_date": "EPCG License Date",
    "po_date": "PO Date",
    "pi_date": "PI Date",
    "expected_delivery_date": "Expected Delivery Date",
    "description_po": "Description of Plant & Machinery as per PO",
    "description": "Description of Plant & Machinery as per EPCG Application",
    "hsn_code": "HSN",
    "quantity": "Qty.",
    "price_in_fc_po": "Price in FC (As per PO)",
    "price_in_fc": "Price in FC (Dollar)",
    "currency": "Currency",
    "fg_details": "Details of Finished Goods",
    "fg_hsn_code": "HSN Code of FG",
    "freight_percent": "Freight %",
    "insurance_percent": "Insurance %",
    "exchange_rate_import": "Exchange Rate (Import)",
    "bcd_percent": "BCD %",
    "sws_percent": "SWS %",
    "igst_percent": "IGST %",
    "exchange_rate_export": "Exchange Rate (Export)",
}

ROW_REQUIRED = (
    "description", "quantity", "price_in_fc", "currency", "fg_details",
    "fg_hsn_code", "exchange_rate_import", "exchange_rate_export",
)

FALLBACK_CURRENCIES = ("USD", "EUR", "GBP", "JPY", "CHF", "CNY", "SGD", "AUD")


# ═════════════════════════════════════════════════════════════════════════════
# SMALL HELPERS
# ═════════════════════════════════════════════════════════════════════════════

def _parse_decimal(value):
    # Imported late: views.py is the legacy screen and pulls in a good deal at
    # import time; the helper is reused so both screens read a number alike.
    from ..views import parse_decimal
    return parse_decimal(value)


def _parse_date(value):
    from ..views import parse_date
    return parse_date(value)


def _num(value):
    """Decimal → compact string for the browser ('7.5000' → '7.5')."""
    if value is None:
        return ""
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _iso(value):
    return value.isoformat() if value else ""


def _norm(text):
    """Description key for matching a Part B row to its Part A row: case and
    spacing differences between the two departments' typing are not real."""
    return " ".join((text or "").split()).casefold()


def currency_codes():
    """Currencies offered in the grid's dropdown.

    Reads the platform's currency master (kept by Global Service Procurement)
    so there is one list of currencies across modules; falls back to a short
    fixed list if that master is empty or the app is absent.
    """
    try:
        from global_service_procurement.models import GspCurrencyMaster
        codes = list(GspCurrencyMaster.objects
                     .filter(is_deleted=False)
                     .order_by("code")
                     .values_list("code", flat=True)
                     .distinct())
    except Exception:          # app not installed / table not migrated
        codes = []
    return [c for c in codes if c] or list(FALLBACK_CURRENCIES)


# ═════════════════════════════════════════════════════════════════════════════
# BUILDING THE PAYLOAD
# ═════════════════════════════════════════════════════════════════════════════

def row_defaults():
    return {k: _num(v) for k, v in calculations.PART_I_ROW_DEFAULTS.items()} | {
        "exchange_rate_import": "",
        "exchange_rate_export": "",
    }


def source_payload(req):
    """The register as it opens for a fresh indent: everything Parts A and B
    already know, nothing GST has to decide."""
    part_a_rows = list(req.machinery.all())
    by_description = {}
    for row in part_a_rows:
        by_description.setdefault(_norm(row.description), row)

    # Plant location is per machine on Part A but one field on the register;
    # join the distinct sites in the order Production listed them.
    sites = []
    for row in part_a_rows:
        site = (row.plant_location or "").strip()
        if site and site not in sites:
            sites.append(site)

    incharge = " – ".join(p for p in (req.production_incharge_name,
                                      req.production_incharge_phone) if p)

    header = {
        "dgft_lic_sr_no": "",
        "indent_no": req.indent_no,
        "indent_date": _iso(req.indent_date),
        "plant_location": ", ".join(sites),
        "indent_raised_by": req.indent_raised_by,
        "production_incharge": incharge,
        "plant_head": req.plant_head_name,
    }

    pos = list(req.purchase_orders.select_related("port"))
    # BCD / SWS / IGST start from the HSN Master where it knows the HSN,
    # else from the sheet defaults. Either way GST may change them.
    country = hsn.sheet_country(po.country for po in pos)
    matcher = hsn.Matcher()

    rows = []
    for good in req.capital_goods.all():
        # Price in FC is the row's value — the sheet calculates freight and
        # duty on it directly, so a 2-off line must carry the 2-off value.
        value = good.total_value_in_fc
        if value is None and good.price_in_fc is not None:
            value = good.price_in_fc * (good.quantity or Decimal("1"))
        match = by_description.get(_norm(good.description))
        rows.append({
            # The PO wording is kept as fetched; the application wording
            # starts from it and is GST's to reword for DGFT.
            "description_po": good.description,
            "description": good.description,
            "material_code": good.material_code,
            "hsn_code": good.hsn_code,
            "quantity": _num(good.quantity),
            # Both start at the PO value: the first stays as the PO has it,
            # the second is GST's to correct and is what duty is worked on.
            "price_in_fc_po": _num(value),
            "price_in_fc": _num(value),
            # Codes are upper case in the currency master; Part B is free text.
            "currency": (good.currency or "").strip().upper(),
            # Blank when no Part A row has the same description: a guess here
            # would put the wrong machine's purpose on a licence.
            "application_function": match.application_function if match else "",
            "fg_details": "",
            "fg_hsn_code": "",
            **row_defaults(),
            **_master_rates(matcher, good.hsn_code, country),
        })
    orders = [
        {
            "po_no": po.po_no,
            "po_date": _iso(po.po_date),
            "pi_no": po.pi_no,
            "pi_date": _iso(po.pi_date),
            "expected_delivery_date": _iso(po.expected_delivery_date),
            "supplier_name_address": po.supplier_name_address,
            "country": po.country,
            "port": str(po.port or ""),
        }
        for po in pos
    ]
    return {"header": header, "purchase_orders": orders, "rows": rows}


def _master_rates(matcher, hsn_code, country):
    found = matcher.rates(hsn_code, country) if hsn_code else None
    if not found:
        return {}
    return {f: found[f] for f in hsn.RATE_FIELDS}


def _po_payload(po):
    out = {f: getattr(po, f) or "" for f in PO_TEXT}
    out.update({f: _iso(getattr(po, f)) for f in PO_DATES})
    return out


def saved_payload(part_i):
    header = {f: getattr(part_i, f) or "" for f in HEADER_TEXT}
    header.update({f: _iso(getattr(part_i, f)) for f in HEADER_DATES})
    rows = []
    for item in part_i.items.all():
        row = {f: getattr(item, f) for f in ROW_TEXT}
        row.update({f: _num(getattr(item, f))
                    for f in ROW_NUMBERS + ROW_REFERENCE})
        rows.append(row)
    orders = [_po_payload(po) for po in part_i.purchase_orders.all()]
    return {"header": header, "purchase_orders": orders, "rows": rows}


def payload_for(req, fresh=False):
    """What the screen opens with: the saved register if GST has saved one,
    otherwise a fresh fetch from Parts A and B."""
    part_i = getattr(req, "part_i", None)
    if part_i is not None and not fresh and part_i.items.exists():
        return saved_payload(part_i)
    return source_payload(req)


def sheet_payload(req, fresh=False):
    return {"request_id": req.pk, "request_no": req.request_no,
            **payload_for(req, fresh)}


def licence_payload(part_i):
    out = {f: getattr(part_i, f) or "" for f in LICENCE_TEXT}
    out.update({f: _iso(getattr(part_i, f)) for f in LICENCE_DATES})
    return out


def licence_file_payload(part_i):
    """The attached licence document, or None."""
    if not part_i.license_file:
        return None
    return {"name": part_i.license_file_name or part_i.license_file.name,
            "size": part_i.license_file_size,
            "url": part_i.license_file.url}


# ═════════════════════════════════════════════════════════════════════════════
# VALIDATION
# ═════════════════════════════════════════════════════════════════════════════

def _err(field, message, row=None):
    return {"row": row, "field": field, "message": message}


def validate(header, rows, final, purchase_orders=None):
    """Errors as a list of {row, field, message}; empty means valid.

    A draft is checked only for values that cannot be stored (a word in a
    number box, a negative rate), so half a sheet can always be saved. Submit
    adds every mandatory field and the 8-digit HSN rule.

    PO errors carry `po_row` instead of `row`, since the two grids number
    their rows independently.
    """
    errors = []
    header = header or {}
    rows = rows or []

    for index, po in enumerate(purchase_orders or [], start=1):
        for field in PO_DATES:
            raw = str(po.get(field) or "").strip()
            if raw and _parse_date(raw) is None:
                errors.append({"row": None, "po_row": index, "field": field,
                               "message": f"PO {index}: {LABELS[field]} is "
                                          "not a valid date."})

    if final:
        for field in ("dgft_lic_sr_no", "indent_no"):
            if not (header.get(field) or "").strip():
                errors.append(_err(field, f"{LABELS[field]} is required."))
        if not rows:
            errors.append(_err("rows", "Add at least one machinery row."))

    for index, row in enumerate(rows, start=1):
        for field in ROW_NUMBERS:
            raw = str(row.get(field) or "").strip()
            if not raw:
                continue
            value = _parse_decimal(raw)
            if value is None:
                errors.append(_err(field, f"Row {index}: {LABELS[field]} must be a number.", index))
            elif field in ROW_POSITIVE and value <= 0:
                errors.append(_err(field, f"Row {index}: {LABELS[field]} must be greater than zero.", index))
            elif value < 0:
                errors.append(_err(field, f"Row {index}: {LABELS[field]} cannot be negative.", index))

        if not final:
            continue

        for field in ROW_REQUIRED:
            if not str(row.get(field) or "").strip():
                errors.append(_err(field, f"Row {index}: {LABELS[field]} is required.", index))
        for field in ("hsn_code", "fg_hsn_code"):
            raw = str(row.get(field) or "").strip()
            if raw and not HSN_RE.match(raw):
                errors.append(_err(field, f"Row {index}: {LABELS[field]} must be exactly 8 digits.", index))
    return errors


def validate_licence(licence, final):
    """The shared licence block. The DGFT application file number is the one
    thing submit needs: without it the application has not been filed."""
    errors = []
    licence = licence or {}
    if final and not (licence.get("application_file_no") or "").strip():
        errors.append(_err("application_file_no",
                           f"{LABELS['application_file_no']} is required."))
    for field in LICENCE_DATES:
        raw = (licence.get(field) or "").strip()
        if raw and _parse_date(raw) is None:
            errors.append(_err(field, f"{LABELS[field]} is not a valid date."))
    return errors


# ═════════════════════════════════════════════════════════════════════════════
# WRITING
# ═════════════════════════════════════════════════════════════════════════════

def compute_rows(rows):
    """Each posted row with its derived columns, plus the TOTAL row.

    Used by the live preview and by the save, so the figure on screen is the
    figure stored.
    """
    out = []
    for row in rows or []:
        inputs = {f: _parse_decimal(row.get(f)) for f in ROW_NUMBERS}
        derived = calculations.compute_item(inputs)
        out.append({"quantity": inputs["quantity"],
                    "price_in_fc": inputs["price_in_fc"], **derived})
    return out, calculations.total_rows(out)


def apply_licence(part_i, licence):
    """The licence block — the only fields that stay open after submit.
    Sets the fields; the caller saves."""
    licence = licence or {}
    part_i.application_file_no = (licence.get("application_file_no") or "").strip()
    part_i.epcg_license_no = (licence.get("epcg_license_no") or "").strip()
    # A date with no number is meaningless; the screen disables the box, and
    # this keeps a stale date from surviving the number being cleared.
    part_i.application_file_date = (
        _parse_date(licence.get("application_file_date"))
        if part_i.application_file_no else None)
    part_i.epcg_license_date = (_parse_date(licence.get("epcg_license_date"))
                                if part_i.epcg_license_no else None)
    # The document belongs to the number, like the date. The stored file is
    # kept on disk: it may already have been mailed out.
    if not part_i.epcg_license_no:
        clear_licence_file(part_i)
    part_i.license_status = part_i.current_status


def apply(part_i, header, rows, user=None, purchase_orders=None):
    """Write one sheet's header, POs and rows and recompute every figure. The
    licence block is written separately, by apply_licence.

    Rows are replaced rather than diffed — the grid is edited as a block and
    re-sequenced on every add and delete, so row identity carries nothing.
    The PO grid is replaced the same way; None (not sent) leaves it as is.
    """
    header = header or {}
    for field in HEADER_TEXT:
        setattr(part_i, field, (header.get(field) or "").strip())
    for field in HEADER_DATES:
        setattr(part_i, field, _parse_date(header.get(field)))

    computed, totals = compute_rows(rows)

    # The header's derived columns hold the TOTAL row.
    part_i.fob_value_fc = totals["price_in_fc"]
    for key in calculations.PART_I_ROW_OUTPUTS:
        setattr(part_i, key, totals[key])
    part_i.save()

    # Hard-deleted, unlike the Part A / B rows: these are GST's working sheet,
    # not a submission another department relied on, and the audit trail
    # records each save.
    part_i.items.all().delete()
    username = getattr(user, "username", None) or None
    if purchase_orders is not None:
        part_i.purchase_orders.all().delete()
        EPCGPartIPurchaseOrder.objects.bulk_create([
            EPCGPartIPurchaseOrder(
                part_i=part_i,
                row_no=index,
                created_by=username,
                updated_by=username,
                **{f: (po.get(f) or "").strip() for f in PO_TEXT},
                **{f: _parse_date(po.get(f)) for f in PO_DATES},
            )
            for index, po in enumerate(
                (po for po in purchase_orders
                 if any(str(po.get(f) or "").strip() for f in PO_FIELDS)),
                start=1)
        ])
    EPCGPartIItem.objects.bulk_create([
        EPCGPartIItem(
            part_i=part_i,
            row_no=index,
            created_by=username,
            updated_by=username,
            **{f: (row.get(f) or "").strip() for f in ROW_TEXT},
            **{f: _parse_decimal(row.get(f))
               for f in ROW_NUMBERS + ROW_REFERENCE},
            **{k: derived[k] for k in calculations.PART_I_ROW_OUTPUTS},
        )
        for index, (row, derived) in enumerate(zip(rows or [], computed), start=1)
    ])
    return part_i


def clear_licence_file(part_i):
    part_i.license_file = ""
    part_i.license_file_name = ""
    part_i.license_file_size = 0


def joined(values, sep=", "):
    """Distinct non-blank values in order — one register row or export cell
    per request, so a request bought on several POs lists them all."""
    return sep.join(dict.fromkeys(
        v.strip() for v in values if (v or "").strip()))


def register_defaults(part_i, req):
    """The licence register row as it stands for this Part I."""
    orders = list(part_i.purchase_orders.all())
    return {
        "license_no": part_i.epcg_license_no,
        "license_date": part_i.epcg_license_date,
        "license_status": part_i.license_status,
        "application_file_no": part_i.application_file_no,
        "application_file_date": part_i.application_file_date,
        "dgft_lic_sr_no": part_i.dgft_lic_sr_no,
        "po_no": joined(po.po_no for po in orders)[:500],
        "company": req.company,
        "supplier_name_address": joined(
            (po.supplier_name_address for po in orders), sep="\n\n"),
        "country": joined(po.country for po in orders)[:500],
        "duty_saved_inr": part_i.duty_saved_inr,
        "export_obligation_inr": part_i.export_obligation_inr,
    }


def mark_submitted(part_i):
    part_i.submitted_at = timezone.now()
    part_i.save(update_fields=["submitted_at", "updated_at"])
