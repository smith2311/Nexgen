"""Readable, location-separated PDF reports using the workbook's validation."""
from io import BytesIO
from itertools import groupby
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import LongTable, PageBreak, Paragraph, SimpleDocTemplate, TableStyle

from . import findings, gstins, pivot
from .states import state_label


def location_label(name):
    code, _, state = (name or "Unspecified location").partition("_")
    return f"{code} - {state_label(state)}" if state else code


def report(queryset, *, summary=False, include_admin=False, stale_count=0):
    """Never scale a report to fit. Repeat location and column headings on overflow."""
    output = BytesIO()
    page = landscape(A4)
    doc = SimpleDocTemplate(output, pagesize=page, leftMargin=30, rightMargin=30,
                            topMargin=49, bottomMargin=35,
                            title="GST filing summary" if summary else "GST reconciliation")
    body = ParagraphStyle("cell", fontName="Helvetica", fontSize=8.5, leading=11)
    heading = ParagraphStyle("heading", parent=body, fontName="Helvetica-Bold",
                             textColor=colors.white)
    title = "GST filing summary" if summary else "GST reconciliation records"

    def p(value, style=body):
        return Paragraph(escape(str(value if value is not None else "-")), style)

    def amount(value):
        return "-" if value is None else f"{value:,.2f}"

    def table(label, headers, widths, rows, severities=()):
        data = [[p(label, heading)] + [""] * (len(headers) - 1),
                [p(x, heading) for x in headers]] + rows
        commands = [("SPAN", (0, 0), (-1, 0)),
                    ("BACKGROUND", (0, 0), (-1, 1), colors.HexColor("#124767")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 6),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                    ("LINEBELOW", (0, 1), (-1, -1), .3, colors.HexColor("#d8e2eb")),
                    ("ROWBACKGROUNDS", (0, 2), (-1, -1),
                     [colors.white, colors.HexColor("#f3f7fb")])]
        for index, severity in enumerate(severities, start=2):
            if severity in (findings.ERROR, findings.WARNING):
                color = "#ffe4e4" if severity == findings.ERROR else "#fff2cf"
                commands.append(("BACKGROUND", (-1, index), (-1, index), colors.HexColor(color)))
        return LongTable(data, colWidths=widths, repeatRows=2, splitByRow=1,
                         splitInRow=1, style=TableStyle(commands), hAlign="LEFT")

    story = []
    index = gstins.gstin_index()
    records = queryset.order_by("EntityName", "EntityGstin", "DocumentNumber", "pk").iterator(chunk_size=1000)
    for (name, gstin), group in groupby(records, key=lambda r: (r.EntityName, r.EntityGstin)):
        if story:
            story.append(PageBreak())
        location = f"{location_label(name)} | GSTIN: {gstin or 'Not supplied'}"
        group = list(group)
        # Admin summary follows the same pivot calculation as Excel, separately
        # for each location. User exports never contain the admin-only pivot.
        if summary and include_admin:
            scoped = queryset.filter(EntityName=name, EntityGstin=gstin)
            rows = []
            for row in pivot.build_pivot(scoped):
                if row.kind == pivot.GRAND_TOTAL:
                    continue
                rows.append([p(row.segment), p(row.gstr1),
                             p(row.reason if row.kind == pivot.DETAIL else row.label),
                             p(row.doc_type), p(row.doc_count), p(amount(row.gst)),
                             p(amount(row.einv)), p(amount(row.ewb))])
            story.append(table(location + " | Summary (INR)",
                               ["Segment", "GSTR-1", "Reason / total", "Type", "Docs", "GST", "E-Invoice", "E-Way Bill"],
                               [64, 55, 245, 65, 40, 104, 104, 104.89], rows))
            story.append(PageBreak())
        rows, severities = [], []
        for record in group:
            severity, detail = findings.record_status(record, index=index)
            severities.append(severity)
            reason = f"{severity}: {record.ReasonRemark or 'Unclassified'}"
            if detail:
                reason += " | " + detail
            rows.append([p(record.DocumentNumber), p(record.display_party),
                         p(record.GstDocumentDate), p(amount(record.GSTDocumentTaxableValue)),
                         p(amount(record.EINVDocumentTaxableValue)), p(amount(record.EWBDocumentTaxableValue)),
                         p(f"{record.Segment or '-'} / {record.Gstr1Section or '-'}"), p(reason)])
        story.append(table(location + " | Records and validation (taxable amounts, INR)",
                           ["Document", "Bill-to", "GST date", "GST", "E-Invoice", "E-Way Bill", "Segment / section", "Reason / validation"],
                           [74, 100, 65, 77, 77, 77, 83, 228.89], rows, severities))

    def decorate(canvas, document):
        canvas.saveState()
        canvas.setFont("Helvetica-Bold", 12)
        canvas.drawString(30, page[1] - 25, title)
        canvas.setFont("Helvetica", 8)
        if stale_count:
            canvas.setFillColor(colors.HexColor("#a33b00"))
            canvas.drawString(30, page[1] - 38, f"Warning: {stale_count:,} records use older classification rules.")
        canvas.setFillColor(colors.HexColor("#46586a"))
        canvas.drawString(30, 19, "Filtered selection | PDF shows key fields and validation; Excel includes all source columns.")
        canvas.drawRightString(page[0] - 30, 19, f"Page {document.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return output.getvalue()
