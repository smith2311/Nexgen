"""The Excel workbook for one reconciliation run."""
from __future__ import annotations

import tempfile
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill

from core import sheet_safety

from . import engine
from .models import RunLine

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

_VERDICT = {
    engine.RECONCILED: "Reconciled: totals agree and every item matches",
    engine.TOTALS_AGREE: "Totals agree, but some items differ",
    engine.DIFFERENCES: "Differences found",
}


def _header(sheet, labels):
    cells = []
    for label in labels:
        cell = WriteOnlyCell(sheet, value=label)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="993C1D")
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        cells.append(cell)
    sheet.append(cells)


def _number(value):
    return float(Decimal(str(value)))


def build(run):
    """The workbook as an open temporary file, positioned at its start."""
    book = sheet_safety.guard_workbook(Workbook(write_only=True))
    summary = run.summary or {}
    differences = summary.get("differences", {})
    documents = summary.get("documents", {})
    accounts = summary.get("accounts", {})
    warnings = summary.get("warnings", {})

    sheet = book.create_sheet("Summary")
    sheet.column_dimensions["A"].width = 46
    sheet.column_dimensions["B"].width = 34
    sheet.append([run.display_title])
    sheet.append(["Company", run.company or "-"])
    sheet.append(["Period", run.period_label])
    sheet.append(["Currency", run.currency])
    sheet.append(["Tolerance", _number(run.tolerance)])
    sheet.append(["Account prefix", run.account_prefix or "all accounts in the General Ledger file"])
    sheet.append(["Prepared by", (run.created_by.get_full_name() or run.created_by.username)
                  if run.created_by else "-"])
    sheet.append(["Prepared on", run.created_at.strftime("%d %b %Y %H:%M")])
    sheet.append([])
    sheet.append(["Result", _VERDICT.get(summary.get("verdict"), "")])
    sheet.append([])
    _header(sheet, ["Totals", "Amount"])
    sheet.append([f"Sales Register ({run.register_filename})", _number(summary.get("register_total", 0))])
    sheet.append([f"General Ledger ({run.gl_filename})", _number(summary.get("gl_total", 0))])
    sheet.append([f"Trial Balance ({run.tb_filename})", _number(summary.get("tb_total", 0))])
    sheet.append(["Register minus General Ledger", _number(differences.get("register_vs_gl", 0))])
    sheet.append(["General Ledger minus Trial Balance", _number(differences.get("gl_vs_tb", 0))])
    sheet.append(["Register minus Trial Balance", _number(differences.get("register_vs_tb", 0))])
    sheet.append([])
    _header(sheet, ["Documents (Register vs General Ledger)", "Count"])
    for label, key in (("Matched", "matched"), ("Amount differs", "difference"),
                       ("Only in Register", "only_register"), ("Only in General Ledger", "only_gl")):
        sheet.append([label, documents.get(key, 0)])
    sheet.append([])
    _header(sheet, ["Accounts (General Ledger vs Trial Balance)", "Count"])
    for label, key in (("Matched", "matched"), ("Amount differs", "difference"),
                       ("Only in General Ledger", "only_gl"), ("Only in Trial Balance", "only_tb")):
        sheet.append([label, accounts.get(key, 0)])
    sheet.append([])
    _header(sheet, ["Checks", "Rows"])
    for label, key in (
        ("Register rows left out: dated outside the period", "register_out_of_period"),
        ("General Ledger rows left out: dated outside the period", "gl_out_of_period"),
        ("General Ledger rows left out: account outside the prefix", "gl_outside_prefix"),
        ("Register rows with no document number", "register_no_reference"),
        ("General Ledger rows with no document number", "gl_no_reference"),
        ("Register rows with no usable date", "register_undated"),
        ("General Ledger rows with no usable date", "gl_undated"),
    ):
        sheet.append([label, warnings.get(key, 0)])

    for title, section, left, right in (
        ("Documents", RunLine.Section.DOCUMENT, "Sales Register", "General Ledger"),
        ("Accounts", RunLine.Section.ACCOUNT, "General Ledger", "Trial Balance"),
    ):
        sheet = book.create_sheet(title)
        for letter, width in zip("ABCDEFG", (24, 36, 18, 18, 18, 22, 36)):
            sheet.column_dimensions[letter].width = width
        _header(sheet, ["Document number" if section == RunLine.Section.DOCUMENT else "Account",
                        "Customer / account name", left, right, "Difference", "Status", "Note"])
        for line in run.lines.filter(section=section).iterator(chunk_size=2000):
            sheet.append([line.key, line.name, _number(line.left_amount), _number(line.right_amount),
                          _number(line.difference), line.status_label, line.detail])

    handle = tempfile.TemporaryFile(suffix=".xlsx")
    try:
        book.save(handle)
        handle.seek(0)
    except Exception:
        handle.close()
        raise
    return handle


def template(kind):
    """A small example workbook showing the columns a source report needs."""
    samples = {
        "register": (
            ["Invoice No", "Invoice Date", "Customer", "Document Type", "Net Amount"],
            [["INV-1001", "2026-10-03", "Apex Hospitals", "Invoice", 1000.00],
             ["INV-1002", "2026-10-09", "City Care Pvt Ltd", "Invoice", 2500.00],
             ["CN-2001", "2026-10-20", "Apex Hospitals", "Credit Note", 500.00]],
        ),
        "gl": (
            ["Account Code", "Account Name", "Posting Date", "Document No", "Description", "Debit", "Credit"],
            [["4001", "Sales - Domestic", "2026-10-03", "INV-1001", "Sales invoice", 0, 1000.00],
             ["4001", "Sales - Domestic", "2026-10-09", "INV-1002", "Sales invoice", 0, 2500.00],
             ["4001", "Sales - Domestic", "2026-10-20", "CN-2001", "Credit note", 500.00, 0]],
        ),
        "tb": (
            ["Account Code", "Account Name", "Period Debit", "Period Credit"],
            [["4001", "Sales - Domestic", 500.00, 3500.00]],
        ),
    }
    headers, rows = samples[kind]
    book = Workbook()
    sheet = book.active
    sheet.title = "Template"
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for index in range(1, len(headers) + 1):
        sheet.column_dimensions[chr(64 + index)].width = 20
    sheet_safety.neutralise_workbook(book)
    handle = tempfile.TemporaryFile(suffix=".xlsx")
    book.save(handle)
    handle.seek(0)
    return handle
