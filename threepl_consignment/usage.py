"""3PL consignment — surgery use from a Usage sheet, and its usage forms.

The "Record consumption" dialog enters one use at a time; a Usage sheet is its
bulk twin, one row per use, each checked against stock exactly as the dialog
checks it. Every day of use at a hospital needs its own usage form / PO and
sales invoice (threepl_documents): the sheet names the files in USAGE FORM FILE
and INVOICE FILE and they are dropped together with the sheet; the dialog takes
them directly. One file named on several days covers each of them.

A usage sheet is often sent again after a fix, so a use already on file is
recognised and not deducted twice. A row is on file when an earlier entry has
the same hospital, product, lot, serial, day, quantity and patient reference —
matched one for one, so two identical uses in one sheet still count as two.
"""

from collections import Counter, defaultdict

from django.db import transaction

from . import documents
from . import service as svc
from . import stock
from .models import Consignee, Consumption, Upload

COLUMNS = [
    ("hospital", "HOSPITAL", True),
    ("consumption_date", "USAGE DATE", True),
    ("item_code", "ITEM", True),
    ("lot", "LOT", True),
    ("serial_number", "SN", False),
    ("quantity", "QTY", True),
    ("patient_reference", "PATIENT REF", False),
    ("notes", "NOTES", False),
    ("usage_form_file", "USAGE FORM FILE", False),
    ("invoice_file", "INVOICE FILE", False),
]
ALIASES = {
    "HOSPITAL NAME": "HOSPITAL",
    "ACCOUNT": "HOSPITAL",
    "CUSTOMER": "HOSPITAL",
    "SURGERY DATE": "USAGE DATE",
    "DATE OF USE": "USAGE DATE",
    "DATE USED": "USAGE DATE",
    "CONSUMPTION DATE": "USAGE DATE",
    "ITEM CODE": "ITEM",
    "GTIN": "ITEM",
    "PRODUCT CODE": "ITEM",
    "LOT NUMBER": "LOT",
    "BATCH": "LOT",
    "BATCH NUMBER": "LOT",
    "SERIAL": "SN",
    "SERIAL NUMBER": "SN",
    "QUANTITY": "QTY",
    "QTY USED": "QTY",
    "PATIENT REFERENCE": "PATIENT REF",
    "CASE REF": "PATIENT REF",
    "CASE NUMBER": "PATIENT REF",
    "USAGE FORM": "USAGE FORM FILE",
    "USAGE FORM FILE NAME": "USAGE FORM FILE",
    "PO FILE": "USAGE FORM FILE",
    "USAGE FORM / PO FILE": "USAGE FORM FILE",
    "SALES INVOICE FILE": "INVOICE FILE",
    "INVOICE FILE NAME": "INVOICE FILE",
}
SPEC = svc.SheetSpec("Usage sheet", COLUMNS, ALIASES)
COLUMN_HELP = {
    "HOSPITAL": "Hospital as the dashboard groups it, or its name in the 3PL report.",
    "USAGE DATE": "Day of the surgery, e.g. 03.10.2026. Every day of use at a hospital needs its own usage form / PO "
                  "and sales invoice.",
    "ITEM": "Product GTIN / 3PL item code.",
    "LOT": "Lot / batch number used.",
    "SN": "Serial number — one unit per row. Leave blank for lot-tracked items.",
    "QTY": "Units used — 1 for a serial number.",
    "PATIENT REF": "Hospital case / patient ID — never the patient's name.",
    "NOTES": "Anything else worth keeping.",
    "USAGE FORM FILE": "File name of that day's signed usage form or the hospital's PO. Drop the file together "
                       "with this sheet.",
    "INVOICE FILE": "File name of the sales invoice for that day's use. One invoice named on several days "
                    "covers each of them. Drop the file together with this sheet.",
}


def _warn(errors, message):
    errors.append({"row": None, "delivery_note": "", "message": message, "warning": True})


def _hospital_lookup():
    """Any spelling a sheet may use → the hospital's display name."""
    lookup = {}
    for c in Consignee.objects.all():
        lookup.setdefault(c.display_name.casefold(), c.display_name)
        lookup.setdefault(c.ship_to_desc.casefold(), c.display_name)
    return lookup


def _use_key(hospital, item_code, lot, serial, day, quantity, patient):
    return hospital, item_code, lot, serial, day, quantity, patient


# The sheet's file columns, by the kind of document they name.
FILE_COLUMNS = {"usage": ("usage_form_file", "USAGE FORM FILE"), "invoice": ("invoice_file", "INVOICE FILE")}


def _attach_day_files(named, files, errors, user):
    """Attach the files the sheet names: {(hospital, kind, file name): {days}}. Returns how many were stored."""
    by_name = {}
    for f in files:
        by_name.setdefault(f[0].casefold(), f)
    used, stored = set(), 0
    for (hospital, kind, name), days in sorted(named.items(), key=lambda kv: kv[0]):
        column = FILE_COLUMNS[kind][1]
        when = ", ".join(f"{d:%d.%m.%Y}" for d in sorted(days))
        f = by_name.get(name.casefold())
        if f is None:
            _warn(errors, f"{column} '{name}' ({hospital}, {when}) was not among the uploaded files — "
                          f"the {documents.KINDS[kind].lower()} is still pending")
            continue
        # A day whose every row failed has no use on file to attach to.
        live = [d for d in days if Consumption.objects.filter(
            consignee__display_name=hospital, consumption_date=d, voided=False).exists()]
        if len(live) < len(days):
            _warn(errors, f"{f[0]}: no surgery use on file at {hospital} on "
                          + ", ".join(f"{d:%d.%m.%Y}" for d in sorted(set(days) - set(live))) + " — not attached there")
        if live:
            stored += len(documents.attach_to_days(hospital, live, kind, [f], user))
        used.add(name.casefold())
    for key, f in by_name.items():
        if key not in used:
            _warn(errors, f"{f[0]} is not named in the USAGE FORM FILE or INVOICE FILE column — not attached")
    return stored


@transaction.atomic
def import_usage(rows, header_index, columns, file_obj, files, user):
    """Load a Usage sheet (already read by svc.find_sheet) and the documents dropped with it."""
    checked = documents.read_files(files, max_files=documents.MAX_BULK_FILES)
    raw = file_obj.read()
    lookup = _hospital_lookup()
    on_file = Counter(
        _use_key(c.consignee.display_name, c.item_code, c.lot, c.serial_number, c.consumption_date, c.quantity,
                 c.patient_reference)
        for c in Consumption.objects.filter(voided=False).select_related("consignee")
    )
    upload = Upload.objects.create(
        original_filename=(getattr(file_obj, "name", "") or "usage.xlsx")[:255],
        source="usage",
        uploaded_by=user if getattr(user, "is_authenticated", False) else None,
        file_data=raw or None,
        file_size=len(raw),
    )

    errors, named, days = [], defaultdict(set), []
    rows_read = recorded = already = 0
    for offset, raw_row in enumerate(rows[header_index + 1:]):
        if all(svc._clean(v) == "" for v in raw_row):
            continue
        rows_read += 1
        row_number = header_index + offset + 2  # 1-based sheet row

        def cell(field):
            col = columns.get(field)
            return raw_row[col] if col is not None and col < len(raw_row) else None

        name = svc._clean(cell("hospital"))
        hospital = lookup.get(name.casefold())
        day = svc._parse_date(cell("consumption_date"))
        item_code = svc._item_code(cell("item_code"))[:50]
        qty_text = svc._clean(cell("quantity"))
        quantity = svc._parse_quantity(cell("quantity")) if qty_text else 1
        problems = []
        if not hospital:
            problems.append(f"no 3PL hospital called '{name}'" if name else "no HOSPITAL")
        if day is None:
            problems.append(f"unreadable USAGE DATE '{svc._clean(cell('consumption_date'))}'")
        if not item_code:
            problems.append("no ITEM")
        if quantity is None or quantity <= 0:
            problems.append(f"QTY '{qty_text}' is not a whole number above 0")
        if problems:
            errors.append({"row": row_number, "delivery_note": "", "message": "; ".join(problems)})
            continue

        lot = svc._clean(cell("lot"))[:100]
        serial = svc._clean(cell("serial_number"))[:100]
        patient = svc._clean(cell("patient_reference"))[:100]
        for kind, (field, _) in FILE_COLUMNS.items():
            file_name = svc._clean(cell(field))
            if file_name:
                named[(hospital, kind, file_name)].add(day)
        key = _use_key(hospital, item_code, lot, serial, day, 1 if serial else quantity, patient)
        if on_file[key] > 0:
            on_file[key] -= 1
            already += 1
            continue
        try:
            stock.record_consumption({
                "hospital": hospital, "item_code": item_code, "lot": lot, "serial_number": serial,
                "quantity": quantity, "consumption_date": day.isoformat(), "patient_reference": patient,
                "notes": svc._clean(cell("notes")),
            }, user, upload=upload)
        except ValueError as exc:
            errors.append({"row": row_number, "delivery_note": "", "message": str(exc)})
            continue
        recorded += 1
        days.append(day)

    stored = _attach_day_files(named, checked, errors, user)
    upload.rows_read = rows_read
    upload.rows_imported = recorded
    upload.rows_skipped = rows_read - recorded - already
    upload.first_ship_date = min(days) if days else None
    upload.last_ship_date = max(days) if days else None
    upload.errors = errors[:500]
    upload.save()
    return {"upload": svc.upload_row(upload), "errors": errors, "kind": "usage", "recorded": recorded,
            "already_on_file": already, "documents": stored}


@transaction.atomic
def record_with_form(data, files, user):
    """The Record consumption dialog: one use, plus that day's usage form / PO and sales invoice when attached.

    `files` maps "usage" / "invoice" to uploaded files; all are checked before the use is saved.
    """
    checked = {kind: documents.read_files((files or {}).get(kind, [])) for kind in documents.DAY_KINDS}
    entry = stock.record_consumption(data, user)
    hospital, day = entry.consignee.display_name, entry.consumption_date
    stored = sum(len(documents.attach_to_days(hospital, [day], kind, kind_files, user))
                 for kind, kind_files in checked.items() if kind_files)
    return entry, stored


def template_workbook():
    """An empty Usage sheet in the layout the importer reads."""
    return svc.sheet_template(
        SPEC, COLUMN_HELP, "Usage",
        widths=[36, 14, 18, 14, 18, 8, 20, 30, 30, 30],
        notes=[(
            "Documents", "",
            "Each day of surgery use at a hospital needs its usage form / PO and its sales invoice. Name the files "
            "in USAGE FORM FILE and INVOICE FILE on that day's rows and drop them together with this sheet; a file "
            "named on several days covers each of them. A day without one stays pending on the Tracker, where it "
            "can be added later. Sending the sheet again never deducts a use twice.",
        )],
    )
