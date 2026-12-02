"""3PL consignment — the downloadable reports.

  * Hospital inventory (.xlsx) — what is at each hospital today, lot by lot,
    for the hospital account to verify. Quantities only, no values.
  * Shipping ageing (.xlsx) — how long the stock on hand has been out, by
    product and unit by unit.
  * Internal usage (.xlsx) — every surgery use, for matching against sales.
  * Monthly report (.pdf) — per hospital, opening + added − used − returned/
    moved = closing, with the additions, each use (label scan and patient
    reference included) and the stock left at month end.

All three read the same ledger as the dashboard, so their figures agree.
"""

import io
from datetime import date

from django.template.loader import render_to_string
from django.utils import timezone

from . import stock
from .models import Consumption
from .service import COUNTRY_ISO, ageing_units, build_ageing, hospital_scope

HEADER_FILL = "0056B3"


def _scope_label(country, consignee):
    if consignee:
        return consignee
    if country == "__none__":
        return "Hospitals without a country"
    return country or "All countries"


def _fmt(value):
    return value.strftime("%d.%m.%Y") if value else ""


def _sheet(workbook, title, heading, subtitle, headers, rows, widths, first=False):
    from openpyxl.styles import Alignment, Font, PatternFill

    sheet = workbook.active if first else workbook.create_sheet()
    sheet.title = title
    sheet.append([heading])
    sheet["A1"].font = Font(bold=True, size=14, color=HEADER_FILL)
    sheet.append([subtitle])
    sheet["A2"].font = Font(italic=True, color="6C757D")
    sheet.append([])
    sheet.append(headers)
    for cell in sheet[4]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=HEADER_FILL)
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    for row in rows:
        sheet.append(row)
    for col, width in enumerate(widths, start=1):
        sheet.column_dimensions[sheet.cell(row=4, column=col).column_letter].width = width
    sheet.freeze_panes = "A5"
    if rows:
        sheet.auto_filter.ref = f"A4:{sheet.cell(row=4, column=len(headers)).column_letter}{3 + len(rows) + 1}"
    return sheet


def _workbook_bytes(workbook):
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


# ── Hospital inventory ───────────────────────────────────────────────────────
def inventory_workbook(params):
    from openpyxl import Workbook

    country, consignee = params.get("country") or "", params.get("consignee") or ""
    hospitals, group_country = hospital_scope(country, consignee)
    ledger = stock.current_ledger()
    expiries = stock.expiry_map()
    today = timezone.localdate()

    lots = sorted(
        (lot for (h, _, _), lot in ledger.lots.items() if h in hospitals and (lot.shipped or lot.used or lot.out)),
        key=lambda lot: (group_country.get(lot.hospital, ""), lot.hospital.casefold(), lot.item_description, lot.lot),
    )

    def age(lot):
        a = stock.lot_ageing(lot, today) if lot.on_hand > 0 else {}
        return [_fmt(a.get("oldest_in")), a.get("age_days")]

    detail = [
        [
            group_country.get(lot.hospital, "") or "Unassigned",
            lot.hospital,
            lot.item_description,
            lot.item_code,
            lot.lot,
            _fmt(expiries.get((lot.item_code, lot.lot))),
            lot.shipped,
            lot.used,
            lot.out,
            lot.on_hand,
            *age(lot),
            ", ".join(sorted(lot.serials)),
        ]
        for lot in lots
    ]
    totals = {}
    for lot in lots:
        t = totals.setdefault(lot.hospital, [0, 0, 0, 0])
        for i, value in enumerate((lot.shipped, lot.used, lot.out, lot.on_hand)):
            t[i] += value
    summary = [
        [group_country.get(h, "") or "Unassigned", h, *t]
        for h, t in sorted(totals.items(), key=lambda kv: (group_country.get(kv[0], ""), kv[0].casefold()))
    ]

    workbook = Workbook()
    subtitle = f"Stock at each hospital on {_fmt(today)} · {_scope_label(country, consignee)} · quantities only"
    _sheet(workbook, "Inventory", "3PL consignment inventory", subtitle,
           ["Country", "Hospital", "Product", "GTIN", "Lot", "Expiry", "Shipped", "Used", "Returned / moved",
            "On hand", "Oldest on hand shipped", "Days out (oldest)", "Serials on hand"],
           detail, [14, 34, 40, 18, 14, 12, 10, 10, 16, 10, 14, 12, 60], first=True)
    _sheet(workbook, "By hospital", "3PL consignment inventory — totals", subtitle,
           ["Country", "Hospital", "Shipped", "Used", "Returned / moved", "On hand"],
           summary, [14, 40, 12, 12, 18, 12])
    return _workbook_bytes(workbook), f"3PL_inventory_{today:%Y%m%d}.xlsx"


# ── Shipping ageing ──────────────────────────────────────────────────────────
def ageing_workbook(params):
    from openpyxl import Workbook

    country, consignee = params.get("country") or "", params.get("consignee") or ""
    hospitals, group_country = hospital_scope(country, consignee)
    ledger = stock.current_ledger()
    today = timezone.localdate()
    ageing = build_ageing(ledger, hospitals, group_country, today)
    labels = [f"{label} days" for label in ageing["labels"]]

    by_product = [
        [p["item_description"], p["item_code"], p["on_hand"], p["age_days"], p["avg_age_days"], *p["buckets"]]
        for p in ageing["products"]
    ]
    units = [
        [group_country.get(u["hospital"], "") or "Unassigned", u["hospital"], u["item_description"], u["item_code"],
         u["lot"], u["serial"], u["units"], _fmt(u["shipped"]), u["days"], u["bucket"]]
        for u in ageing_units(ledger, hospitals, today)
    ]
    workbook = Workbook()
    subtitle = (f"Stock on hand on {_fmt(today)} · {_scope_label(country, consignee)} · days since shipped; "
                "units without a serial leave first in, first out")
    _sheet(workbook, "By product", "3PL shipping ageing", subtitle,
           ["Product", "GTIN", "On hand", "Oldest (days)", "Average (days)", *labels],
           by_product, [40, 18, 10, 13, 14, *[12] * len(labels)], first=True)
    _sheet(workbook, "By unit", "3PL shipping ageing — unit by unit", subtitle,
           ["Country", "Hospital", "Product", "GTIN", "Lot", "Serial", "Units", "Shipped", "Days", "Bucket"],
           units, [14, 34, 40, 18, 14, 18, 8, 12, 8, 10])
    return _workbook_bytes(workbook), f"3PL_ageing_{today:%Y%m%d}.xlsx"


# ── Internal usage ───────────────────────────────────────────────────────────
def _usage_entries(params):
    country, consignee = params.get("country") or "", params.get("consignee") or ""
    hospitals, _ = hospital_scope(country, consignee)
    start, end = stock.month_bounds(params.get("month") or "")
    entries = Consumption.objects.select_related("consignee", "recorded_by", "voided_by")
    entries = entries.filter(consignee__display_name__in=hospitals).order_by("consumption_date", "id")
    if start:
        entries = entries.filter(consumption_date__gte=start, consumption_date__lte=end)
    return entries, country, consignee


def usage_workbook(params):
    from openpyxl import Workbook

    entries, country, consignee = _usage_entries(params)
    expiries = stock.expiry_map()
    month = params.get("month") or ""
    period = date.fromisoformat(month + "-01").strftime("%B %Y") if month else "All dates"

    def row(c):
        return [
            _fmt(c.consumption_date),
            c.consignee.country or "Unassigned",
            c.consignee.display_name,
            c.item_description,
            c.item_code,
            c.lot,
            c.serial_number,
            c.quantity,
            _fmt(expiries.get((c.item_code, c.lot))),
            c.patient_reference,
            c.label_data,
            (c.recorded_by.get_full_name() or c.recorded_by.username) if c.recorded_by else "",
            timezone.localtime(c.recorded_at).strftime("%d.%m.%Y %H:%M"),
            c.notes,
        ]

    headers = ["Surgery date", "Country", "Hospital", "Product", "GTIN", "Lot", "Serial", "Qty", "Expiry",
               "Patient / case ref", "Label scan", "Recorded by", "Recorded at", "Notes"]
    widths = [12, 14, 34, 40, 18, 14, 18, 6, 12, 18, 40, 20, 16, 30]
    workbook = Workbook()
    subtitle = f"{period} · {_scope_label(country, consignee)} · internal — match against sales"
    _sheet(workbook, "Usage", "3PL consignment usage", subtitle, headers,
           [row(c) for c in entries if not c.voided], widths, first=True)
    voided = [row(c) + [c.void_reason, (c.voided_by.get_full_name() or c.voided_by.username) if c.voided_by else ""]
              for c in entries if c.voided]
    _sheet(workbook, "Voided entries", "Voided usage entries (not counted)", subtitle,
           headers + ["Void reason", "Voided by"], voided, widths + [30, 20])
    stamp = month.replace("-", "") if month else f"{timezone.localdate():%Y%m%d}"
    return _workbook_bytes(workbook), f"3PL_usage_{stamp}.xlsx"


# ── Monthly PDF ──────────────────────────────────────────────────────────────
def monthly_pdf(params, user):
    from xhtml2pdf import pisa

    country, consignee = params.get("country") or "", params.get("consignee") or ""
    hospitals, group_country = hospital_scope(country, consignee)
    ledger = stock.current_ledger()
    months = sorted({m.when.strftime("%Y-%m") for m in ledger.moves}, reverse=True)
    month = params.get("month") or (months[0] if months else timezone.localdate().strftime("%Y-%m"))
    start, end = stock.month_bounds(month)
    closing_ledger = stock.current_ledger(until=end)
    expiries = stock.expiry_map()
    entries = {
        str(c.id): c for c in Consumption.objects.filter(voided=False, consumption_date__range=(start, end))
        .select_related("recorded_by")
    }

    balance = stock.monthly_balance(ledger, month, hospitals)
    sections = []
    for row in balance:
        hospital = row["hospital"]
        in_month = [m for m in ledger.moves if m.hospital == hospital and start <= m.when <= end]
        uses = []
        for m in in_month:
            if m.kind != "used":
                continue
            entry = entries.get(m.ref)
            label = stock.parse_label(entry.label_data) if entry and entry.label_data else None
            uses.append({"move": m, "entry": entry, "label": label})
        remaining = sorted(
            (lot for lot in closing_ledger.for_hospital(hospital) if lot.on_hand),
            key=lambda lot: (lot.item_description, lot.lot),
        )
        sections.append({
            "row": row,
            "country": group_country.get(hospital, "") or "Unassigned",
            "iso2": COUNTRY_ISO.get(group_country.get(hospital, ""), ""),
            "added": [m for m in in_month if m.kind == "in"],
            "uses": uses,
            "out": [m for m in in_month if m.kind == "out"],
            "remaining": [{"lot": lot, "expiry": expiries.get((lot.item_code, lot.lot)),
                           "serials": sorted(lot.serials)} for lot in remaining],
        })
    totals = {k: sum(r[k] for r in balance) for k in ("opening", "added", "used", "out", "closing")}

    html = render_to_string("threepl_consignment/monthly_report.html", {
        "month_label": start.strftime("%B %Y"),
        "start": start,
        "end": end,
        "scope": _scope_label(country, consignee),
        "balance": balance,
        "totals": totals,
        "sections": sections,
        "generated_at": timezone.localtime(),
        "generated_by": (user.get_full_name() or user.username) if user else "",
        "group_country": group_country,
    })
    buffer = io.BytesIO()
    result = pisa.CreatePDF(html, dest=buffer, encoding="utf-8")
    if result.err:
        raise ValueError("The monthly report could not be generated.")
    return buffer.getvalue(), f"3PL_monthly_{month.replace('-', '')}.pdf"
