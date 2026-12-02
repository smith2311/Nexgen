"""Build the Payment Tracker Excel export.

A single multi-sheet workbook that mirrors the dashboard: an overview of the
KPIs, the pending breakdowns, quarter/month values and FX rates, and
finally the full bill-level detail — every bill with its converted rate and
INR amount. This module is pure presentation; the view hands it plain Python
structures (numbers, strings, dicts) so it never touches the database or models.
"""

import datetime as dt
import io
import re
from decimal import Decimal

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.utils import get_column_letter

_NAVY = "16324F"
_SLATE = "334155"
_MUTED = "64748B"
_HEADER_FILL = PatternFill("solid", fgColor=_NAVY)
_SUBHEAD_FILL = PatternFill("solid", fgColor="E8F1FC")
_TOTAL_FILL = PatternFill("solid", fgColor="F1F5F9")
_HEADER_FONT = Font(bold=True, color="FFFFFF", size=10)
_TITLE_FONT = Font(bold=True, size=15, color=_NAVY)
_SUB_FONT = Font(italic=True, size=9, color=_MUTED)
_LABEL_FONT = Font(bold=True, color=_SLATE)
_TOTAL_FONT = Font(bold=True, color=_NAVY)
_MONEY_FMT = "#,##0.00"
_RATE_FMT = "#,##0.0000"
_RIGHT = Alignment(horizontal="right")
_LEFT = Alignment(horizontal="left", vertical="center")
_THIN = Side(style="thin", color="DCE4EF")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)

_NUMERIC = re.compile(r"-?\d+(\.\d+)?")

UPLOAD_TEMPLATE_HEADERS = (
    "Bill ID",
    "Country",
    "Service Provider",
    "Invoice Date",
    "Month",
    "Bill Amount (Local)",
    "Currency",
    "Payment Status",
    "Paid Amount",
    "Pending Amount",
)

_UPLOAD_TEMPLATE_NOTES = (
    ("Bill ID", "Required. Invoice or bill number."),
    ("Country", "Required. Used to find the currency when Currency is blank."),
    ("Service Provider", "Optional. Used for the dashboard service breakdown."),
    ("Invoice Date", "Recommended. The FX rate is taken from this date."),
    ("Month", "Optional fallback when Invoice Date is blank. Use YYYY-MM or month name."),
    ("Bill Amount (Local)", "Required for conversion when Amount (INR) is not provided."),
    ("Currency", "Optional ISO code like INR, USD, MYR. Overrides country currency."),
    ("Payment Status", "Required. Use Paid or Pending."),
    ("Paid Amount", "Optional. Local or INR depending on your column naming."),
    ("Pending Amount", "Optional. Local or INR depending on your column naming."),
)


def _num(value):
    """A Decimal/None as a float for Excel; ``None`` stays blank."""
    if value is None or value == "":
        return None
    if isinstance(value, Decimal):
        return float(value)
    return value


def _coerce(value):
    """Turn a numeric-looking string into a number so Excel treats it as one."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        if text and _NUMERIC.fullmatch(text):
            return float(text)
    return value


def _describe_filters(filters):
    parts = []
    if filters.get("from"):
        parts.append(f"From {filters['from']}")
    if filters.get("to"):
        parts.append(f"To {filters['to']}")
    if filters.get("country"):
        parts.append(f"Country: {filters['country']}")
    if filters.get("continent"):
        parts.append(f"Continent: {filters.get('continent_label') or filters['continent']}")
    if filters.get("quarter"):
        parts.append(f"Quarter: {filters['quarter']}")
    if filters.get("status"):
        parts.append(f"Status: {filters['status'].title()}")
    if filters.get("service"):
        parts.append(f"Service: {filters['service']}")
    if filters.get("q"):
        parts.append(f"Search: “{filters['q']}”")
    return " · ".join(parts) if parts else "None (all bills)"


def _write_header(ws, row, labels, widths=None):
    for col, label in enumerate(labels, start=1):
        cell = ws.cell(row, col, label)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = _LEFT
        cell.border = _BORDER
        if widths and col - 1 < len(widths):
            ws.column_dimensions[get_column_letter(col)].width = widths[col - 1]


def _money_cell(ws, row, col, value, fmt=_MONEY_FMT, unconverted=0):
    cell = ws.cell(row, col, _num(value))
    cell.number_format = fmt
    cell.alignment = _RIGHT
    cell.border = _BORDER
    if unconverted:
        note = ws.cell(row, col + 1, f"{unconverted} unconverted")
        note.font = Font(color="BE123C", size=9)
    return cell


def _overview_sheet(ws, upload_name, filters, summary):
    ws.title = "Overview"
    ws.sheet_view.showGridLines = False
    ws["A1"] = "Payment Tracker — Export"
    ws["A1"].font = _TITLE_FONT
    ws["A2"] = f"Source workbook: {upload_name}"
    ws["A2"].font = _SUB_FONT
    ws["A3"] = f"Generated {dt.datetime.now():%d %b %Y, %H:%M}"
    ws["A3"].font = _SUB_FONT

    described = _describe_filters(filters)
    is_filtered = described != "None (all bills)"
    scope_word = "FILTERED VIEW" if is_filtered else "ALL BILLS"
    scope = ws["A4"]
    scope.value = (
        f"Scope: {scope_word} — {summary['total_bills']} bills "
        f"({summary['paid_bills']} paid, {summary['pending_bills']} pending)"
    )
    scope.font = Font(bold=True, size=11, color="BE123C" if is_filtered else "15803D")
    ws["A5"] = f"Filters applied: {described}"
    ws["A5"].font = _SUB_FONT

    row = 7
    _write_header(ws, row, ["Summary", "Value"], widths=[30, 22])
    row += 1
    rows = [
        ("Total bills", summary["total_bills"], None),
        ("Paid bills", summary["paid_bills"], None),
        ("Pending bills", summary["pending_bills"], None),
        ("Payment %", summary["percent"], "percent"),
        ("Total amount (INR)", summary["total"]["total"], summary["total"]["unconverted"]),
        ("Paid amount (INR)", summary["paid"]["total"], summary["paid"]["unconverted"]),
        ("Pending amount (INR)", summary["pending"]["total"], summary["pending"]["unconverted"]),
    ]
    for label, value, extra in rows:
        label_cell = ws.cell(row, 1, label)
        label_cell.font = _LABEL_FONT
        label_cell.border = _BORDER
        if extra == "percent":
            cell = ws.cell(row, 2, _num(value) / 100 if value else 0)
            cell.number_format = "0.00%"
            cell.alignment = _RIGHT
            cell.border = _BORDER
        elif isinstance(value, dict) or extra is not None or isinstance(value, Decimal):
            _money_cell(ws, row, 2, value, unconverted=extra or 0)
        else:
            cell = ws.cell(row, 2, value)
            cell.alignment = _RIGHT
            cell.border = _BORDER
        row += 1


def _breakdown_sheet(ws, label, month_labels, rows, totals):
    """A country/service x month matrix of pending bills.

    Every entity is a row and every month in scope is a column, even when the
    count is 0, so the grid is complete and an empty cell reads as 0 — the same
    shape as the on-screen table. A bold TOTAL row closes it.
    """
    ws.sheet_view.showGridLines = False
    headers = [label, *month_labels, "Total Pending (Bill Count)", "Pending Amount (INR)"]
    widths = [26] + [9] * len(month_labels) + [20, 22]
    _write_header(ws, 1, headers, widths=widths)
    total_col = 2 + len(month_labels)      # 1-based column of the "Total Pending" count
    amount_col = total_col + 1

    def _count(r, c, value, bold=False):
        cell = ws.cell(r, c, value)
        cell.alignment = _RIGHT
        cell.border = _BORDER
        if bold:
            cell.font = _TOTAL_FONT
            cell.fill = _TOTAL_FILL
        return cell

    def _amount(r, value, bold=False):
        cell = ws.cell(r, amount_col, _num(value) or 0)
        cell.number_format = _MONEY_FMT
        cell.alignment = _RIGHT
        cell.border = _BORDER
        if bold:
            cell.font = _TOTAL_FONT
            cell.fill = _TOTAL_FILL
        return cell

    r = 2
    for item in rows:
        ws.cell(r, 1, item["name"]).border = _BORDER
        for i, cnt in enumerate(item["counts"]):
            _count(r, 2 + i, cnt)
        _count(r, total_col, item["count"])
        _amount(r, item["amount"])
        r += 1
    name = ws.cell(r, 1, "TOTAL")
    name.font = _TOTAL_FONT
    name.fill = _TOTAL_FILL
    name.border = _BORDER
    for i, cnt in enumerate(totals["counts"]):
        _count(r, 2 + i, cnt, bold=True)
    _count(r, total_col, totals["count"], bold=True)
    _amount(r, totals["amount"], bold=True)
    ws.freeze_panes = "B2"


def _period_sheet(ws, rows):
    ws.sheet_view.showGridLines = False
    _write_header(
        ws, 1,
        [
            "Period", "Total INR", "Paid INR", "Pending INR", "Pending bills", "Paid bills", "Payment %",
            "Total unconverted", "Paid unconverted", "Pending unconverted",
        ],
        widths=[22, 18, 18, 18, 14, 12, 12, 18, 18, 20],
    )
    row = 2
    for item in rows:
        ws.cell(row, 1, item["label"]).border = _BORDER
        for col, key in ((2, "total"), (3, "paid"), (4, "pending")):
            cell = ws.cell(row, col, _num(item[key]))
            cell.number_format = _MONEY_FMT
            cell.alignment = _RIGHT
            cell.border = _BORDER
        for col, key in ((5, "pending_bills"), (6, "paid_bills")):
            cell = ws.cell(row, col, item[key])
            cell.alignment = _RIGHT
            cell.border = _BORDER
        pct = ws.cell(row, 7, _num(item["percent"]) / 100 if item["percent"] else 0)
        pct.number_format = "0.0%"
        pct.alignment = _RIGHT
        pct.border = _BORDER
        for col, key in ((8, "total_unknown"), (9, "paid_unknown"), (10, "pending_unknown")):
            cell = ws.cell(row, col, item[key])
            cell.alignment = _RIGHT
            cell.border = _BORDER
        row += 1


def _rates_sheet(ws, rows):
    ws.sheet_view.showGridLines = False
    _write_header(
        ws, 1,
        ["Currency", "Countries", "Bills", "Lowest rate", "Highest rate", "Without a rate"],
        widths=[12, 40, 10, 16, 16, 16],
    )
    row = 2
    for item in rows:
        ws.cell(row, 1, item["currency"]).border = _BORDER
        ws.cell(row, 2, item["countries"]).border = _BORDER
        bills = ws.cell(row, 3, item["bills"])
        bills.alignment = _RIGHT
        bills.border = _BORDER
        for col, key in ((4, "low"), (5, "high")):
            cell = ws.cell(row, col, _num(item[key]))
            cell.number_format = _RATE_FMT
            cell.alignment = _RIGHT
            cell.border = _BORDER
        miss = ws.cell(row, 6, item["missing"] or "")
        miss.alignment = _RIGHT
        miss.border = _BORDER
        row += 1


def _bills_sheet(ws, headers, rows):
    ws.sheet_view.showGridLines = False
    _write_header(ws, 1, headers)
    for r, data in enumerate(rows, start=2):
        for c, value in enumerate(data, start=1):
            cell = ws.cell(r, c, _coerce(value))
            cell.border = _BORDER
            if isinstance(cell.value, (int, float)) and not isinstance(cell.value, bool):
                header = headers[c - 1]
                if "Rate" in header:
                    cell.number_format = _RATE_FMT
                elif "INR" in header or "Amount" in header:
                    cell.number_format = _MONEY_FMT
                else:
                    cell.number_format = "General"
                cell.alignment = _RIGHT
    # Sensible, capped column widths from the header and a sample of the data.
    for c, header in enumerate(headers, start=1):
        width = len(str(header))
        for data in rows[:60]:
            if c - 1 < len(data) and data[c - 1] not in (None, ""):
                width = max(width, len(str(data[c - 1])))
        ws.column_dimensions[get_column_letter(c)].width = min(max(width + 2, 10), 42)
    ws.freeze_panes = "A2"


def build_workbook(*, upload_name, filters, summary, month_labels,
                   by_country, country_totals, by_service, service_totals, periods, rates,
                   bill_headers, bill_rows):
    wb = openpyxl.Workbook()
    _overview_sheet(wb.active, upload_name, filters, summary)
    # Both breakdowns share the Jan→Dec axis; a quarter filter narrows which
    # of those columns carry anything, and the Overview banner names it.
    _breakdown_sheet(
        wb.create_sheet("Pending by Country"), "Country", month_labels, by_country, country_totals
    )
    _breakdown_sheet(wb.create_sheet("Pending by Service"), "Service Provider", month_labels, by_service, service_totals)
    _period_sheet(wb.create_sheet("Quarterly Values"), periods)
    _rates_sheet(wb.create_sheet("FX Rates"), rates)
    _bills_sheet(wb.create_sheet("Bill-Level Detail"), bill_headers, bill_rows)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def build_upload_template():
    """Blank import template for the bill-level Payment Tracker upload."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Bill-Level Input"
    ws.sheet_view.showGridLines = False
    _write_header(ws, 1, UPLOAD_TEMPLATE_HEADERS)
    widths = [16, 18, 24, 16, 14, 20, 12, 16, 16, 18]
    for col, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.freeze_panes = "A2"

    status = DataValidation(type="list", formula1='"Paid,Pending"', allow_blank=False)
    ws.add_data_validation(status)
    status.add("H2:H1000")
    for row in range(2, 1001):
        ws.cell(row, 4).number_format = "yyyy-mm-dd"
        for col in (6, 9, 10):
            ws.cell(row, col).number_format = _MONEY_FMT

    notes = wb.create_sheet("Column Guide")
    notes.sheet_view.showGridLines = False
    _write_header(notes, 1, ("Column", "How to fill"), widths=[24, 72])
    for row, (column, hint) in enumerate(_UPLOAD_TEMPLATE_NOTES, start=2):
        notes.cell(row, 1, column).border = _BORDER
        notes.cell(row, 1).font = _LABEL_FONT
        notes.cell(row, 2, hint).border = _BORDER
        notes.cell(row, 2).alignment = Alignment(wrap_text=True, vertical="top")

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
