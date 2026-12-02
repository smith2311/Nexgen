"""
reconciliation/exports.py — Excel output, and the preview of it.
=============================================================================
Two exports, both real .xlsx files:

* **Filing summary** — a workbook whose sheets depend on who is downloading
  it. Everyone gets ``Data`` (the uploaded rows, unchanged) and ``Validation``
  (one line per document ending in an OK / WARNING / ERROR column). An Admin
  additionally gets ``Errors`` (every finding, one per line, with the field it
  is about) and ``Reco Summary`` (the pivot, laid out exactly as the report the
  finance team already reconciles against: a letterhead per vendor, the vendor
  / segment / section labels merged down their blocks, a coloured subtotal band
  at each level, and a Grand Total).

  The role decides what is *written*, not what is shown — see
  :func:`filing_summary_workbook`. There is no sheet in a User's file to
  unhide, and no parameter that adds one.

* **Records** — whatever the current filters show, one row per document, under
  the source workbook's own 204 headings plus the derived classification
  columns. Because every stored column keeps its original heading, this is a
  straight pass-through: a file exported here can be corrected and uploaded
  straight back.

Both can be **previewed before downloading**. The preview is HTML built from
this module's own ``PALETTE`` and the same rows the workbook writer walks, so
what the preview shows and what the file contains cannot drift into different
layouts or different colours.

── On the colours ──────────────────────────────────────────────────────────
The layout is taken from the legacy report (``GST_Filing_Summary_*.xls``),
which was an HTML table served as ``.xls``. Its palette is kept in spirit but
not literally: that file bands every GSTR-1 subtotal in pure ``#FFFF00``, and
since those are the most numerous rows in the sheet, most of the page arrives
as saturated yellow with black text on top. It is legible for one row and
exhausting for two hundred.

Here the same four levels are tinted instead of filled, and the tint gets
stronger as the subtotal gets broader — section, segment, vendor, grand — so
the hierarchy is something you can see at a glance rather than something you
have to read. Every fill stays light enough for dark text to sit on it
comfortably, which is the actual requirement: this is a document people read
across, not a chart.
"""
import contextvars
from contextlib import contextmanager
from copy import copy

from openpyxl import Workbook as _Workbook
from openpyxl.cell import WriteOnlyCell as _WriteOnlyCell
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from core import sheet_safety

from . import gstins, schema
from .classify import ewb_cancelled, source_present, three_taxable_amounts_match

# The derived columns, in the order the records export writes them after the
# original uploaded columns.
EXPORT_DERIVED = ("Presence", "ReasonRemark", "Segment", "Gstr1Section", "Health", "MaxGap")

EXPORT_COLUMNS = tuple(schema.ALL_COLUMNS) + EXPORT_DERIVED

# The second worksheet keeps every uploaded source column in its original
# order, then appends the three filing fields used in the detailed report.
FILING_DUMP_DERIVED = ("GSTR 1", "SEGMENT", "REASON REMARK")
FILING_DUMP_COLUMNS = tuple(schema.ALL_COLUMNS) + FILING_DUMP_DERIVED

# ── progress ────────────────────────────────────────────────────────────────
#
# A background export (export_jobs.py) wants to say "12,000 of 38,000 rows".
# Every loop that walks records goes through ``_rows``, which calls the hook
# set by ``reporting`` once per record. Without a hook it is a plain iterator.

_progress_hook = contextvars.ContextVar("recon_export_progress", default=None)


# Every workbook and cell in this module goes through these two, so text that
# starts with "=" (a remark, a party name, a document number) is written as
# text and can never run as a formula when the export is opened. See
# core/sheet_safety.py.
def Workbook(*args, **kwargs):  # noqa: N802 — stands in for openpyxl's class
    return sheet_safety.guard_workbook(_Workbook(*args, **kwargs))


def WriteOnlyCell(ws=None, value=None):  # noqa: N802 — stands in for openpyxl's factory
    return _WriteOnlyCell(ws, value=sheet_safety.cell_value(value))


@contextmanager
def reporting(callback):
    """Call ``callback()`` once for every record any writer here walks."""
    token = _progress_hook.set(callback)
    try:
        yield
    finally:
        _progress_hook.reset(token)


def _value(value):
    """An empty string is written as no cell at all.

    42% of the cells in a dump are "" — blank text columns. Excel shows an
    empty cell and a "" cell identically, and the upload parser reads both as
    blank, but openpyxl writes every "" as a cell of its own. Skipping them is
    the single biggest saving in building the export.
    """
    return None if value == "" else value


class _Styles:
    """Styled write-only cells without re-registering their style each time.

    Assigning ``cell.font = ...`` (or fill, border, alignment, number_format)
    makes openpyxl hash that style object to find its index in the workbook —
    for every cell. On the Validation sheet that hashing was the largest single
    cost. Here each combination is built once on a template cell and every
    later cell just copies its small integer style array.
    """

    def __init__(self, sheet):
        self.sheet = sheet
        self._cache = {}

    def cell(self, value, key, **style):
        array = self._cache.get(key)
        if array is None:
            template = WriteOnlyCell(self.sheet)
            for name, setting in style.items():
                setattr(template, name, setting)
            array = self._cache[key] = template._style
        cell = WriteOnlyCell(self.sheet, value=value)
        cell._style = copy(array)
        return cell


def _rows(queryset):
    hook = _progress_hook.get()
    for record in queryset.iterator(chunk_size=1000):
        yield record
        if hook is not None:
            hook()


# ── sheet names, which are part of the contract ─────────────────────────────
#
# Named here rather than inline because the role split in
# ``filing_summary_workbook`` is stated as "these two, or these four", and a
# sheet name typed twice is a sheet that can go missing from one branch.
SHEET_DATA = "Data"
SHEET_VALIDATION = "Validation"
SHEET_ERRORS = "Errors"
SHEET_SUMMARY = "Reco Summary"

#: Every sheet, and who gets it. The User role is not given a cut-down version
#: of the admin file: the two sheets it receives are byte-for-byte the two the
#: admin file opens with, so a figure quoted off one is the same figure on the
#: other.
USER_SHEETS = (SHEET_DATA, SHEET_VALIDATION)
ADMIN_SHEETS = USER_SHEETS + (SHEET_ERRORS, SHEET_SUMMARY)


def historical_upload_workbook(items):
    """Raw rows as classified on each upload, with the three filing fields.

    ``items`` is a ``ReconRunItem`` queryset, walked in batches so the history
    is streamed to the write-only sheet rather than loaded first. A plain
    iterable still works for callers that already hold the rows.
    """
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet("Month-wise uploads")
    sheet.freeze_panes = "E2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(FILING_DUMP_COLUMNS))}1"
    sheet.append(FILING_DUMP_COLUMNS)
    rows = _rows(items) if hasattr(items, "iterator") else items
    for item in rows:
        row = item.snapshot
        sheet.append([*[_value(row.get(name)) for name in schema.ALL_COLUMNS],
                      _value(row.get("Gstr1Section")), _value(row.get("Segment")),
                      _value(row.get("ReasonRemark"))])
    return workbook


def classification_trace_workbook(queryset):
    """Invoice-level evidence and rule IDs for investigating summary gaps."""
    from .classify import explain_record, load_masters, explain

    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet("Classification trace")
    sheet.append(("EntityGstin", "Registered GSTIN", "DocumentNumber",
                  "DocumentType", "GST date",
                  "GST taxable", "EINV taxable", "EWB taxable", "Presence",
                  "Reason Remark", "Segment", "GSTR 1", "Health", "Rule ID",
                  "Rule explanation", "Source file", "Uploaded at", "Reconciled at",
                  "Reconciled by upload"))
    masters = load_masters()
    # The Vertical Master's answer for this row's state, beside the one the
    # dump supplied. Investigating a summary gap is exactly when the difference
    # between the two matters.
    index = gstins.gstin_index()
    for record in _rows(queryset):
        _, context = explain_record(record, **masters)
        sheet.append((
            record.EntityGstin,
            gstins.master_gstin(record.EntityName, index=index),
            record.DocumentNumber, record.DocumentType,
            record.GstDocumentDate, record.GSTDocumentTaxableValue,
            record.EINVDocumentTaxableValue, record.EWBDocumentTaxableValue,
            record.Presence, record.ReasonRemark, record.Segment,
            record.Gstr1Section, record.Health, context.rule_id,
            explain(context.rule_id), record.SourceFile,
            record.UploadedAt.isoformat() if record.UploadedAt else "",
            record.ReconciledAt.isoformat() if record.ReconciledAt else "",
            record.ReconciledByJob.filename if record.ReconciledByJob_id else "",
        ))
    return workbook


# ── the palette, shared by the workbooks and their previews ─────────────────
#
# Fills are light; text is always the same near-black, so nothing depends on a
# viewer distinguishing two similar mid-tones. The four subtotal levels
# escalate deliberately: a section band is barely tinted, a grand total is the
# strongest thing on the sheet.

PALETTE = {
    "text":          "1E2D40",
    "text_soft":     "4A5C6E",
    "border":        "D6DEE8",
    "border_strong": "AFC0D4",

    "header":        "EEF3FA",   # the column heading row
    "letterhead":    "FFFFFF",

    "gstr1_total":   "FFF8E1",   # innermost — the lightest
    "segment_total": "FDEADC",
    "entity_total":  "E4F1DD",
    "grand_total":   "D6E8F7",   # outermost — the strongest

    # Health tints for the Reason Remark column of the records export.
    "health_ok":     "EAF6EC",
    "health_warn":   "FFF6E0",
    "health_bad":    "FDEAEA",

    "accent":        "2E6FD8",   # sheet tab
}

# CSS colours for the on-screen preview, keyed the same way.
CSS = {key: f"#{value}" for key, value in PALETTE.items()}

_THIN = Side(style="thin", color=PALETTE["border"])
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)

_HEAD_SIDE = Side(style="thin", color=PALETTE["border_strong"])
_HEAD_BORDER = Border(left=_THIN, right=_THIN, top=_HEAD_SIDE, bottom=_HEAD_SIDE)

PIVOT_HEADERS = (
    "EntityGstin", "Segment", "GSTR1", "Reason Remarks", "DocumentType",
    "DocumentNumber", "GST", "EINV", "EWB",
)

# Whole rupees, no decimals — matching the source report's own number style.
MONEY_FORMAT = "#,##0;-#,##0"
# The records export keeps paise: it is the file someone corrects and re-uploads.
AMOUNT_FORMAT = "#,##0.00;-#,##0.00"
COUNT_FORMAT = "#,##0"
DATE_FORMAT = "DD-MM-YYYY"

BAND_FILL = {
    "gstr1_total": PALETTE["gstr1_total"],
    "segment_total": PALETTE["segment_total"],
    "entity_total": PALETTE["entity_total"],
    "grand_total": PALETTE["grand_total"],
}

HEALTH_FILL = {
    "ok": PALETTE["health_ok"],
    "warn": PALETTE["health_warn"],
    "bad": PALETTE["health_bad"],
}

# How many rows a preview shows before it stops. Enough to judge the layout and
# spot a wrong column; not so many that the browser has to lay out the whole
# export twice.
PREVIEW_ROWS = 40


def _source_amount(record, source):
    """The taxable value this row contributes to its source column.

    EWB is returned outright, matching ``pivot.pivot_groups``: these rows sit
    behind a pivot cell and have to add up to it. Whether the e-way bill is
    live, cancelled or not raised yet is reported alongside by
    ``_ewb_evidence`` rather than by zeroing the amount — a row that shows 0
    against a non-zero cell is the one thing a drill-down must never do.

    GST and EINV keep the evidence test: a value copied into their column by
    the hub is not proof the document exists there.
    """
    if source == "EWB":
        return getattr(record, "EWBDocumentTaxableValue", None)
    values = {column: getattr(record, column, None) for column in (
        "GstDocumentDate", "EINVDocumentDate", "EINVDocumentStatus",
        "EWBDocumentDate", "EWBDocumentStatus", "EwbNumber",
        "EWBCancelledReason", "EWBPushStatus",
        "GSTDocumentTaxableValue", "EINVDocumentTaxableValue",
        "EWBDocumentTaxableValue")}
    field = {
        "GST": "GSTDocumentTaxableValue",
        "EINV": "EINVDocumentTaxableValue",
    }[source]
    if source_present(values, source):
        return getattr(record, field, None)
    reason = str(getattr(record, "ReasonRemark", "") or "").casefold()
    accepted_matched_invoice = (
            reason == "all field ok"
            and str(getattr(record, "DocumentType", "") or "").casefold() == "invoice"
            and (source_present(values, "GST") or source_present(values, "EINV"))
            and not source_present(values, "EWB")
            and not ewb_cancelled(values)
            and three_taxable_amounts_match(values))
    if accepted_matched_invoice:
        return getattr(record, field, None)
    if ((source == "GST" and reason.startswith("gst data missing"))
            or (source == "EINV" and reason.startswith("e-invoice data missing"))):
        return getattr(record, field, None)
    return 0


# ═══════════════════════════════════════════════════════════════════════════
#  Records export
# ═══════════════════════════════════════════════════════════════════════════

def _column_format(column):
    """The number format for one export column, or None for text."""
    if column in schema.DATE_COLUMNS:
        return DATE_FORMAT
    if column in schema.DECIMAL_COLUMNS or column == "MaxGap":
        return AMOUNT_FORMAT
    if column in schema.INT_COLUMNS:
        return COUNT_FORMAT
    return None


def _column_width(column):
    """Wide enough for the heading, wider for the fields people actually read."""
    if column in ("ReasonRemark", "EntityName", "GSTBillToTradeName",
                  "EINVBillToTradeName", "EWBBillToTradeName", "GSTBillToLegalName"):
        return 34
    if column in ("EINVIrn", "GSTIrn", "EWBIrn"):
        return 30
    if column in schema.DATE_COLUMNS:
        return 13
    if column in schema.DECIMAL_COLUMNS or column == "MaxGap":
        return 15
    return min(28, max(12, len(column) + 2))


def records_workbook(queryset):
    """A styled workbook of the filtered records.

    ``write_only`` mode: a 10,000-row export across 210 columns is two million
    cells, and building them as objects first would hold the whole sheet in
    memory before a byte is written.

    That mode is also why the number formats are set on the **columns** rather
    than the cells. Styling every cell individually costs about nine seconds
    and doubles the file; a column carries its format to every cell in it for
    free. The header row is the only row built cell by cell, because it is the
    only row that needs its own look.
    """
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet("Reconciliation Export")

    sheet.sheet_properties.tabColor = PALETTE["accent"]
    # The heading row stays put while you scroll 3,700 rows, and the first four
    # columns — vendor, name, document number, type — stay put while you scroll
    # 210 of them. Without this the export is a maze.
    sheet.freeze_panes = "E2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(EXPORT_COLUMNS))}1"

    for index, column in enumerate(EXPORT_COLUMNS, start=1):
        letter = get_column_letter(index)
        sheet.column_dimensions[letter].width = _column_width(column)
        number_format = _column_format(column)
        if number_format:
            sheet.column_dimensions[letter].number_format = number_format

    header_font = Font(bold=True, color=PALETTE["text"], size=11)
    header_fill = PatternFill("solid", fgColor=PALETTE["header"])
    heading = []
    for column in EXPORT_COLUMNS:
        cell = WriteOnlyCell(sheet, value=column)
        cell.font = header_font
        cell.fill = header_fill
        cell.border = _HEAD_BORDER
        cell.alignment = Alignment(vertical="center", wrap_text=False)
        heading.append(cell)
    sheet.append(heading)

    # The one column worth tinting per row: a filing team scans Reason Remark
    # and needs Clear / Watch / Exception to separate without being read.
    remark_index = EXPORT_COLUMNS.index("ReasonRemark")
    fills = {health: PatternFill("solid", fgColor=colour)
             for health, colour in HEALTH_FILL.items()}

    for record in _rows(queryset):
        row = [_value(getattr(record, column, None)) for column in EXPORT_COLUMNS]
        fill = fills.get(record.Health)
        if fill is not None:
            cell = WriteOnlyCell(sheet, value=row[remark_index])
            cell.fill = fill
            row[remark_index] = cell
        sheet.append(row)

    return workbook


def pivot_cell_workbook(queryset):
    """Excel breakdown for one pivot cell, with all three source amounts.

    Write-only, like every other export here: one cell of an unfiltered pivot
    can cover most of a month, and an ordinary workbook holds every row of it
    in the web process until the download finishes.
    """
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet("Document breakdown")
    headers = ("GST invoice / document number", "Party", "GST", "E-Invoice",
               "EWB amount in file", "EWB evidence", "Reason remark")
    widths = (27, 42, 16, 16, 20, 52, 42)
    # Write-only emits <cols> with the sheet header, so widths go first.
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = "A1:G1"
    header_fill = PatternFill("solid", fgColor=PALETTE["header"])
    header_font = Font(bold=True, color=PALETTE["text"])
    heading = []
    for header in headers:
        cell = WriteOnlyCell(sheet, value=header)
        cell.fill = header_fill
        cell.font = header_font
        cell.border = _HEAD_BORDER
        heading.append(cell)
    sheet.append(heading)

    def amount(value):
        cell = WriteOnlyCell(sheet, value=value)
        cell.number_format = AMOUNT_FORMAT
        return cell

    for record in _rows(queryset):
        sheet.append([
            record.DocumentNumber or "(no number)",
            record.display_party or "—",
            amount(_source_amount(record, "GST") or 0),
            amount(_source_amount(record, "EINV") or 0),
            amount(_source_amount(record, "EWB") or 0),
            _ewb_evidence(record),
            record.ReasonRemark or "",
        ])
    return workbook


def _ewb_evidence(record):
    """Plain-language evidence status for an EWB drill-down/export row."""
    from .classify import source_present

    values = record.__dict__
    number = getattr(record, "EwbNumber", None)
    date = getattr(record, "EWBDocumentDate", None)
    status = str(getattr(record, "EWBDocumentStatus", "") or "").strip()
    if source_present(values, "EWB"):
        return f"Verified EWB — bill {number}; date {date}; status {status or 'not supplied'}"
    if ewb_cancelled(values):
        cancelled_reason = (getattr(record, "EWBCancelledReason", None)
                            or status or "cancelled on portal")
        details = []
        if number:
            details.append(f"bill {number}")
        if date:
            details.append(f"date {date}")
        prefix = "EWB " + "; ".join(details) if details else "EWB"
        return (f"{prefix} was cancelled ({cancelled_reason}); "
                "counted in the EWB total — verify before filing.")
    if (str(getattr(record, "ReasonRemark", "") or "").strip().casefold() == "all field ok"
            and str(getattr(record, "DocumentType", "") or "").casefold() == "invoice"
            and (source_present(values, "GST") or source_present(values, "EINV"))
            and not source_present(values, "EWB")
            and not ewb_cancelled(values)
            and three_taxable_amounts_match(values)):
        return ("Counted in All Field Ok because all three supplied taxable amounts match; "
                "EWB bill/date evidence is not present in the uploaded data.")

    missing = []
    if not date:
        missing.append("date")
    if not number:
        missing.append("bill number")
    if not status:
        missing.append("status")
    if status.casefold() == "yetnotgenerated":
        missing.append("generation pending")
    section = str(getattr(record, "GstVsEwbSection", "") or "").strip()
    label = "EWB evidence missing: " + (", ".join(missing) if missing else "not verified")
    if section:
        friendly_section = {
            "ewbnotavailable": "portal says EWB unavailable",
            "ewbnotapplicable": "portal says EWB not applicable",
            "ewbmatched": "portal says EWB matched; verify missing fields",
        }.get(section.casefold(), f"portal: {section}")
        label += f" — {friendly_section}"
    return label


# ═══════════════════════════════════════════════════════════════════════════
#  Filing summary export
# ═══════════════════════════════════════════════════════════════════════════

#: The validation sheet: identity, the three amounts the reconciliation
#: compares, the classifier's verdict, and the status column the business team
#: reads down. ``Status`` is deliberately last — it is "the last-column
#: validation sheet" in the change request, and a reader scrolling right stops
#: at the answer.
VALIDATION_COLUMNS = (
    "EntityGstin", "Registered GSTIN", "EntityName", "DocumentNumber",
    "DocumentType", "GstDocumentDate", "Presence", "GST Taxable",
    "EINV Taxable", "EWB Taxable", "MaxGap", "GSTR 1", "SEGMENT",
    "REASON REMARK", "Status", "Status detail",
)

#: The error sheet. One row per *finding*, not per document: a row that is both
#: a GSTIN mismatch and an amount mismatch is two entries, because the whole
#: point of this sheet is that each line names one field and one reason that
#: somebody can go and fix.
ERROR_COLUMNS = (
    "Error type", "Severity", "Invoice reference", "DocumentType",
    "EntityGstin", "EntityName", "GstDocumentDate", "Field", "Reason",
    "REASON REMARK",
)

STATUS_FILL = {
    "OK": PALETTE["health_ok"],
    "WARNING": PALETTE["health_warn"],
    "ERROR": PALETTE["health_bad"],
}


def _validation_row(record, index):
    """One validation line, with its status severity for tinting."""
    from . import findings

    severity, detail = findings.record_status(record, index=index)
    return severity, [
        record.EntityGstin or "",
        gstins.master_gstin(record.EntityName, index=index),
        record.EntityName or "",
        record.DocumentNumber or "",
        record.DocumentType or "",
        record.GstDocumentDate,
        record.Presence or "",
        record.GSTDocumentTaxableValue,
        record.EINVDocumentTaxableValue,
        record.EWBDocumentTaxableValue,
        record.MaxGap,
        record.Gstr1Section or "",
        record.Segment or "",
        record.ReasonRemark or "",
        severity,
        detail,
    ]


def _write_header(sheet, columns, widths, line=1):
    """Column headings on ``line``, with the freeze and filter to match."""
    for index, (column, width) in enumerate(zip(columns, widths), start=1):
        letter = get_column_letter(index)
        sheet.column_dimensions[letter].width = width
        cell = sheet.cell(row=line, column=index, value=column)
        cell.font = Font(bold=True, color=PALETTE["text"], size=11)
        cell.fill = PatternFill("solid", fgColor=PALETTE["header"])
        cell.border = _HEAD_BORDER
        cell.alignment = Alignment(vertical="center")
    sheet.freeze_panes = f"A{line + 1}"
    last = get_column_letter(len(columns))
    sheet.auto_filter.ref = f"A{line}:{last}{line}"
    return line + 1


_VALIDATION_WIDTHS = (20, 20, 34, 24, 14, 13, 11, 15, 15, 15, 13, 14, 12, 34, 11, 70)
_ERROR_WIDTHS = (24, 11, 24, 14, 20, 34, 13, 28, 80, 34)


def _write_validation_sheet(sheet, queryset, index, stale_count=0):
    """Per-document OK / WARNING / ERROR, one row each.

    Carries the stale-rules banner as well as the pivot does. This is the only
    sheet every role receives, so it is the only place the warning can live and
    still reach a User — whose file has no pivot for it to sit on. The Data
    sheet is not an option: its headings have to stay on row 1 for a corrected
    copy to be uploadable again.
    """
    def prefix(scratch):
        scratch.sheet_properties.tabColor = PALETTE["accent"]
        scratch.sheet_view.showGridLines = False
        line = 1
        if stale_count:
            line = _write_stale_banner(scratch, line, stale_count,
                                       width=len(VALIDATION_COLUMNS))
        _write_header(scratch, VALIDATION_COLUMNS, _VALIDATION_WIDTHS, line=line)

    # Banner and headings are a handful of cells with a merge, so they are
    # drawn in a scratch sheet and copied across; the per-document rows, one
    # per record in scope, are appended straight to the write-only sheet.
    _stream_prefix(sheet, prefix)

    date_column = VALIDATION_COLUMNS.index("GstDocumentDate")
    money_columns = {VALIDATION_COLUMNS.index(name) for name in
                     ("GST Taxable", "EINV Taxable", "EWB Taxable", "MaxGap")}
    status_column = VALIDATION_COLUMNS.index("Status")
    fills = {status: PatternFill("solid", fgColor=colour)
             for status, colour in STATUS_FILL.items()}
    status_font = Font(bold=True, color=PALETTE["text"])
    centre = Alignment(horizontal="center")
    right = Alignment(horizontal="right")

    styles = _Styles(sheet)
    for record in _rows(queryset):
        severity, values = _validation_row(record, index)
        row = []
        for column, value in enumerate(values):
            if column == date_column:
                cell = styles.cell(value, "date", border=_BORDER, number_format=DATE_FORMAT)
            elif column in money_columns:
                cell = styles.cell(value, "money", border=_BORDER,
                                   number_format=AMOUNT_FORMAT, alignment=right)
            elif column == status_column:
                cell = styles.cell(value, ("status", severity), border=_BORDER,
                                   font=status_font, alignment=centre, fill=fills[severity])
            else:
                cell = styles.cell(value, "plain", border=_BORDER)
            row.append(cell)
        sheet.append(row)


def _write_error_sheet(sheet, queryset, index):
    """Every finding across the dataset, consolidated.

    Returns the number of entries written, so the caller can say "none" rather
    than hand over an empty sheet with no explanation.
    """
    from . import findings

    def prefix(scratch):
        scratch.sheet_properties.tabColor = PALETTE["accent"]
        scratch.sheet_view.showGridLines = False
        _write_header(scratch, ERROR_COLUMNS, _ERROR_WIDTHS)

    _stream_prefix(sheet, prefix)

    date_column = ERROR_COLUMNS.index("GstDocumentDate")
    severity_column = ERROR_COLUMNS.index("Severity")
    fills = {status: PatternFill("solid", fgColor=colour)
             for status, colour in STATUS_FILL.items()}
    severity_font = Font(bold=True, color=PALETTE["text"])
    centre = Alignment(horizontal="center")

    written = 0
    styles = _Styles(sheet)
    for record in _rows(queryset):
        for finding in findings.record_findings(record, index=index):
            written += 1
            values = (
                finding.kind, finding.severity,
                record.DocumentNumber or "(no number)",
                record.DocumentType or "", record.EntityGstin or "",
                record.EntityName or "", record.GstDocumentDate,
                finding.field, finding.reason, record.ReasonRemark or "",
            )
            row = []
            for column, value in enumerate(values):
                if column == date_column:
                    cell = styles.cell(value, "date", border=_BORDER,
                                       number_format=DATE_FORMAT)
                elif column == severity_column:
                    cell = styles.cell(value, ("severity", finding.severity), border=_BORDER,
                                       font=severity_font, alignment=centre,
                                       fill=fills[finding.severity])
                else:
                    cell = styles.cell(value, "plain", border=_BORDER)
                row.append(cell)
            sheet.append(row)

    if not written:
        cell = WriteOnlyCell(sheet, value="No errors were flagged in this selection.")
        cell.font = Font(italic=True, color=PALETTE["text_soft"])
        sheet.append([cell])
    return written


def filing_summary_workbook(rows, letterheads, source_queryset, *,
                            include_admin_sheets, title=SHEET_SUMMARY,
                            stale_count=0):
    """The filing summary, with the sheets the downloader's role allows.

    The reconciliation pivot keeps the layout of the report the finance team
    already works from: a letterhead per vendor, the vendor / segment / section
    labels merged down their blocks, a coloured subtotal band at each level and
    a Grand Total. ``stale_count`` is the number of records in scope that were
    classified under older rules; it is non-zero only on an ``?allow_stale=1``
    export, and puts a banner at the top of that sheet so a downstream reader
    cannot miss that the figures mix two rule versions.

    Two sheets for a User — the uploaded data and the per-line validation — and
    those same two plus the consolidated Error sheet and the reconciliation
    pivot for an Admin. The split happens *here*, while the file is being
    built, rather than by hiding a button: a sheet a User is not entitled to is
    never written, so there is nothing in the file for a shared copy or a
    hand-edited URL to reach.

    ``rows`` and ``letterheads`` come from ``pivot``; they are only consumed on
    the admin branch, and the caller is free to skip building them otherwise.

    ── Memory ──────────────────────────────────────────────────────────────
    The workbook is **write-only**: rows go to a temporary file as they are
    appended. The Data sheet alone is 207 columns × every record in scope, and
    built as an ordinary in-memory workbook a month of ~9,600 records held
    ~700 MB inside the web process per download. The whole platform runs in
    one daphne process, so that is a platform outage, not a slow export.

    Write-only cannot address cells at random, which the pivot writer needs
    for its merged labels, so the pivot — and the short banner/heading block
    at the top of the Validation and Errors sheets — is drawn into a small
    in-memory scratch sheet and copied across by :func:`_stream_prefix`. Only
    a few hundred rows ever live in memory at once.
    """
    workbook = Workbook(write_only=True)

    _write_filing_dump_sheet(workbook.create_sheet(SHEET_DATA), source_queryset)

    # One query for the master, reused by both of the sheets that resolve a
    # state's registered GSTIN. The export walks tens of thousands of records.
    index = gstins.gstin_index()

    # The stale banner goes on Validation for every role, and again on the
    # pivot for an Admin. Validation is the only sheet a User receives that can
    # carry it, and a warning the User's copy does not have is not a warning.
    _write_validation_sheet(
        workbook.create_sheet(SHEET_VALIDATION), source_queryset, index,
        stale_count=stale_count)

    if include_admin_sheets:
        _write_error_sheet(
            workbook.create_sheet(SHEET_ERRORS), source_queryset, index)
        _stream_sheet(workbook, title[:31], lambda sheet: _write_pivot_sheet(
            sheet, rows, letterheads, stale_count=stale_count))

    return workbook


def _stream_prefix(target, draw):
    """Draw cells in a scratch sheet with ``draw(sheet)``, then copy them onto
    the top of the write-only ``target``. Returns the number of rows copied.

    Restored from 26a6d0ca (where it was ``_stream_sheet``) and split in two
    so a sheet can take a drawn heading block and then carry on streaming its
    own rows.

    Copies what the writers here use — tab colour and view (grid lines,
    panes), the auto-filter range, column widths, row heights, merged ranges,
    and every cell's value and style. Merged-over cells are copied too: the
    pivot writer gives them borders and fills so a merged band is outlined and
    shaded edge to edge.
    """
    scratch = Workbook().active
    draw(scratch)

    target.sheet_properties = copy(scratch.sheet_properties)
    target.views = copy(scratch.views)
    if scratch.auto_filter.ref:
        target.auto_filter.ref = scratch.auto_filter.ref
    # Column widths and row heights must be in place before the first append:
    # write-only emits <cols> with the sheet header and each row's height as
    # that row is written.
    for key, dimension in scratch.column_dimensions.items():
        if dimension.width:
            target.column_dimensions[key].width = dimension.width
    for index, dimension in scratch.row_dimensions.items():
        if dimension.height is not None:
            target.row_dimensions[index].height = dimension.height
    for merged in scratch.merged_cells.ranges:
        target.merged_cells.add(merged.coord)

    cells = scratch._cells
    for row_index in range(1, scratch.max_row + 1):
        row = []
        for column_index in range(1, scratch.max_column + 1):
            source = cells.get((row_index, column_index))
            if source is None:
                row.append(None)
                continue
            # A merged-over cell has no value of its own; WriteOnlyCell with
            # value None still carries the style through.
            cell = WriteOnlyCell(target, value=getattr(source, "value", None))
            if source.has_style:
                cell.font = copy(source.font)
                cell.fill = copy(source.fill)
                cell.border = copy(source.border)
                cell.alignment = copy(source.alignment)
                cell.protection = copy(source.protection)
                cell.number_format = source.number_format
            row.append(cell)
        target.append(row)
    return scratch.max_row


def _stream_sheet(workbook, title, draw):
    """Draw a whole sheet in memory, then stream it into the write-only
    ``workbook`` under ``title``. Only for sheets that are small by
    construction — the pivot is a few hundred rows however many records feed
    it."""
    _stream_prefix(workbook.create_sheet(title), draw)


def _write_filing_dump_sheet(sheet, queryset):
    """Write the uploaded data that produced a filing-summary download.

    ``sheet`` is write-only (see :func:`filing_summary_workbook`), so rows go
    straight to disk as they are appended and memory stays flat however many
    records are in scope. The query is streamed in batches for the same
    reason. Values are the stored source values from the upload, in the
    original source column order, plus the three calculated filing fields.
    """
    sheet.sheet_properties.tabColor = PALETTE["accent"]
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(FILING_DUMP_COLUMNS))}1"

    # Column settings first: write-only emits them with the sheet header.
    for index, column in enumerate(FILING_DUMP_COLUMNS, start=1):
        letter = get_column_letter(index)
        sheet.column_dimensions[letter].width = _column_width(
            {"GSTR 1": "Gstr1Section", "SEGMENT": "Segment",
             "REASON REMARK": "ReasonRemark"}.get(column, column))

        number_format = _column_format(column)
        if number_format:
            sheet.column_dimensions[letter].number_format = number_format

    header_font = Font(bold=True, color=PALETTE["text"], size=11)
    header_fill = PatternFill("solid", fgColor=PALETTE["header"])
    header_alignment = Alignment(vertical="center", wrap_text=False)
    heading = []
    for column in FILING_DUMP_COLUMNS:
        cell = WriteOnlyCell(sheet, value=column)
        cell.font = header_font
        cell.fill = header_fill
        cell.border = _HEAD_BORDER
        cell.alignment = header_alignment
        heading.append(cell)
    sheet.append(heading)

    for record in _rows(queryset):
        sheet.append([
            *[_value(getattr(record, column, None)) for column in schema.ALL_COLUMNS],
            record.Gstr1Section or None, record.Segment or None,
            record.ReasonRemark or None,
        ])


def _write_pivot_sheet(sheet, rows, letterheads, stale_count=0):
    from . import pivot

    sheet.sheet_properties.tabColor = PALETTE["accent"]
    sheet.sheet_view.showGridLines = False

    widths = (20, 12, 14, 38, 14, 13, 16, 16, 16)
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width

    line = 1
    if stale_count:
        line = _write_stale_banner(sheet, line, stale_count)

    last_entity = None

    for row in rows:
        if row.kind == pivot.DETAIL and row.entity != last_entity:
            line = _write_letterhead(sheet, line, row.entity, letterheads)
            last_entity = row.entity

        line = _write_pivot_row(sheet, line, row)

        if row.kind == pivot.ENTITY_TOTAL:
            last_entity = None  # the next vendor gets its own letterhead
            line += 1           # a blank line between vendors


def _write_stale_banner(sheet, line, stale_count, width=9):
    """A visible row at the top of the sheet when stale verdicts are included.

    Written only on an ``?allow_stale=1`` export: the view blocks the normal
    download when stale rows are in scope. Having the file itself say so means
    a downstream reader cannot miss what the on-screen warning was already
    telling the person who downloaded it.
    """
    sheet.merge_cells(start_row=line, start_column=1, end_row=line, end_column=width)
    cell = sheet.cell(
        row=line, column=1,
        value=f"STALE RULES — {stale_count:,} record(s) in this export were "
              "classified under an older version of the reason rules."
    )
    cell.font = Font(bold=True, color=PALETTE["text"])
    cell.fill = PatternFill("solid", fgColor=PALETTE["health_bad"])
    cell.alignment = Alignment(horizontal="center", vertical="center")
    sheet.row_dimensions[line].height = 22
    return line + 2  # a blank spacer below the banner so it reads apart


def _write_letterhead(sheet, line, entity, letterheads):
    info = letterheads.get(entity, {})
    name = info.get("name") or entity or "—"
    period = info.get("period") or ""

    sheet.merge_cells(start_row=line, start_column=1, end_row=line, end_column=9)
    cell = sheet.cell(row=line, column=1, value=name)
    cell.font = Font(bold=True, size=16, color=PALETTE["text"])
    cell.alignment = Alignment(horizontal="center", vertical="center")
    sheet.row_dimensions[line].height = 26
    line += 1

    sheet.merge_cells(start_row=line, start_column=1, end_row=line, end_column=9)
    cell = sheet.cell(row=line, column=1, value=f"3Way Reco M/o {period}".strip())
    cell.font = Font(bold=True, size=12, color=PALETTE["text_soft"])
    cell.alignment = Alignment(horizontal="center", vertical="center")
    sheet.row_dimensions[line].height = 20
    line += 1

    for index, heading in enumerate(PIVOT_HEADERS, start=1):
        cell = sheet.cell(row=line, column=index, value=heading)
        cell.font = Font(bold=True, color=PALETTE["text"])
        cell.fill = PatternFill("solid", fgColor=PALETTE["header"])
        cell.border = _HEAD_BORDER
        cell.alignment = Alignment(
            horizontal="right" if index >= 6 else "left", vertical="center")
    sheet.row_dimensions[line].height = 20
    return line + 1


def _write_pivot_row(sheet, line, row):
    from . import pivot

    fill = BAND_FILL.get(row.kind)
    if row.kind == pivot.DETAIL and (row.missing_gst or row.missing_einv or row.missing_ewb):
        fill = "FFF1F2"

    if row.kind == pivot.DETAIL:
        _merged_label(sheet, line, 1, row.entity, row.entity_span, bold=True)
        _merged_label(sheet, line, 2, row.segment, row.segment_span)
        _merged_label(sheet, line, 3, row.gstr1, row.gstr1_span)
        _text_cell(sheet, line, 4, row.reason)
        _text_cell(sheet, line, 5, row.doc_type)
    else:
        # Starts after whatever vertical merges from the rows above already
        # own — see PivotRow.label_start_column. Writing into one of those is
        # what makes openpyxl refuse with "MergedCell value is read-only".
        start = row.label_start_column
        end = start + row.label_colspan - 1
        if end > start:
            sheet.merge_cells(start_row=line, start_column=start,
                              end_row=line, end_column=end)
        cell = sheet.cell(row=line, column=start, value=row.label)
        cell.font = Font(bold=True, color=PALETTE["text"])
        cell.alignment = Alignment(horizontal="center", vertical="center")
        for column in range(start, end + 1):
            target = sheet.cell(row=line, column=column)
            target.border = _BORDER
            target.fill = PatternFill("solid", fgColor=fill)

    _number_cell(sheet, line, 6, row.doc_count, fill, COUNT_FORMAT)
    for column, value in ((7, row.gst), (8, row.einv), (9, row.ewb)):
        _number_cell(sheet, line, column, value, fill, MONEY_FORMAT)
    return line + 1


def _merged_label(sheet, line, column, value, span, bold=False):
    """A label cell that may be merged down over the rows it covers.

    ``span`` of 0 means an earlier row's merge already owns this cell, so
    nothing is written — writing into a merged range is what produces the
    "cannot overwrite a merged cell" errors.
    """
    if span <= 0:
        return
    if span > 1:
        sheet.merge_cells(start_row=line, start_column=column,
                          end_row=line + span - 1, end_column=column)
    cell = sheet.cell(row=line, column=column, value=value)
    cell.alignment = Alignment(vertical="center", wrap_text=False)
    cell.border = _BORDER
    cell.font = Font(bold=bold, color=PALETTE["text"])


def _text_cell(sheet, line, column, value):
    cell = sheet.cell(row=line, column=column, value=value)
    cell.border = _BORDER
    cell.alignment = Alignment(vertical="center")
    cell.font = Font(color=PALETTE["text"])


def _number_cell(sheet, line, column, value, fill, number_format):
    cell = sheet.cell(row=line, column=column, value=value)
    cell.border = _BORDER
    cell.alignment = Alignment(horizontal="right", vertical="center")
    cell.number_format = number_format
    cell.font = Font(bold=bool(fill), color=PALETTE["text"])
    if fill:
        cell.fill = PatternFill("solid", fgColor=fill)
