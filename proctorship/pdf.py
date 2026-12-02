"""The request form as a PDF — downloadable from the request's page (it isn't emailed: Vishesh's review, 28 Oct).

The PDF is the programme's own form read back, under the Meril logo: every
section, each case, the proctors in the order they are asked, the notes, and a
Meril Confidential note to close. It is drawn from what was submitted, so every
download is the same document.
"""

import io
import os
from datetime import date

from django.contrib.staticfiles import finders
from django.template.loader import render_to_string
from django.utils import timezone


# DejaVu covers the letters Helvetica doesn't (Polish, Greek, Turkish names); Helvetica if it isn't there.
FONTS = {"regular": "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
         "bold": "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"}
# The wordmark at the top, cropped from img/Meril Logo.jpg; the header falls back to text if it's missing.
LOGO = "proctorship/img/meril-wordmark.png"


def filename(req):
    """PR-0007_Hopital_Test.pdf — plain ASCII, which every browser and mail program keeps as it is."""
    import unicodedata

    plain = unicodedata.normalize("NFKD", req.hospital).encode("ascii", "ignore").decode()
    place = "_".join("".join(ch if ch.isalnum() else " " for ch in plain).split())[:50]
    return f"{req.reference}_{place or 'request'}.pdf"


def asked_in_order(req):
    """The proctors the request was sent with, first to ask first — as submitted, not as it grew."""
    names = (req.details or {}).get("asked")
    if names:
        return names
    return [o.proctor.name for o in req.offers.select_related("proctor").order_by("priority")]


# The programme's request form writes version 3; NexGen's, with the keys of Vishesh's update of 18 Nov, is 4 —
# so the tracker can tell old submissions from new.
RECORD_VERSION = 4
LETTERS = "abcdefgh"


def record(req, generated):
    """The tracker's machine-readable lines, as the programme's request form writes them: #FORM, #VISIT, #STATUS,
    #PREP, #PEOPLE, a #CASE per case and #NOTES. Read by key, not by position. No patient data: the CT link,
    its password and the date of birth never leave NexGen."""
    d = req.details or {}

    def flat(value):
        return " ".join(str("" if value is None else value).replace("|", "/").split())

    def line(tag, pairs):
        return tag + "|" + "|".join(f"{key}={flat(value)}" for key, value in pairs)

    asked = (asked_in_order(req) + ["", "", ""])[:3]
    lines = [
        f"#FORM|type=proctorship-request|version={RECORD_VERSION}|generated={generated:%Y-%m-%dT%H:%M}"
        f"|reference={req.reference}",
        line("#VISIT", [
            ("request_date", req.request_date), ("completed_by", req.completed_by), ("country", req.country),
            ("city", req.city), ("hospital", req.hospital), ("physician", req.physician), ("poc", req.poc),
            ("poc_email", req.poc_email), ("visit_date", req.first_date), ("visit_date_end", req.last_date),
            ("visit_days", req.days), ("visit_time", f"{req.start_time:%H:%M}" if req.start_time else ""),
            ("n_cases", req.n_cases), ("series", req.series), ("cases_done", d.get("cases_done")),
            ("cases_proctored", d.get("cases_proctored")), ("short_notice_reason", d.get("short_notice_reason"))]),
        line("#STATUS", [
            ("new_site", d.get("new_site")), ("new_operator", req.new_operator), ("orientation", d.get("orientation")),
            ("orientation_date", d.get("orientation_date")), ("orientation_note", d.get("orientation_note")),
            ("vol_site", d.get("vol_site")), ("vol_operator", d.get("vol_operator"))]),
        line("#PREP", [("ct_available", d.get("ct_available")), ("ct_note", d.get("ct_note")),
                       ("three_mensio", d.get("three_mensio")), ("language", req.language)]),
        line("#PEOPLE", [
            ("proctor_1", asked[0]), ("proctor_2", asked[1]), ("proctor_3", asked[2]),
            ("proctor_source", d.get("proctor_source")),
            ("proctor_accepted", "Yes" if req.offers.filter(already_accepted=True).exists() else "No"),
            ("cs", req.cs_name), ("cs_email", req.cs_email), ("cs_accepted", "Yes" if req.cs_name else "")]),
    ]
    for i, case in enumerate(req.cases or []):
        try:
            day = (date.fromisoformat(case.get("date") or "") - req.first_date).days + 1
        except ValueError:
            day = ""
        lines.append(line(f"#CASE {LETTERS[i] if i < len(LETTERS) else i + 1}", [
            ("date", case.get("date")), ("day", day if day != "" and 1 <= day <= req.days else ""),
            ("valve", case.get("valveType")), ("pathology", case.get("pathology")),
            ("pathology_free", case.get("pathologyFree")), ("procedure", case.get("procedureType")),
            ("prior_valve", case.get("priorValve")), ("access", case.get("access")),
            ("access_free", case.get("accessFree")), ("complexity", case.get("complexity")),
            ("complexity_free", case.get("complexityFree")), ("complexity_reason", case.get("complexJust")),
            ("annulus", case.get("annulus")), ("failing_prosthesis", case.get("vivDetail"))]))
    lines.append(f"#NOTES|{flat(req.notes)}")
    return "\n".join(lines)


def render(req):
    """The PDF, as bytes."""
    from xhtml2pdf import pisa

    fonts = FONTS if all(os.path.exists(path) for path in FONTS.values()) else None
    note = _confidential_note(fonts)
    html = render_to_string("proctorship/request_pdf.html", {
        "req": req, "sections": req.sections(), "case_blocks": req.case_blocks(), "asked": asked_in_order(req),
        "submitted": timezone.localtime(req.created_at), "fonts": fonts, "logo": finders.find(LOGO),
        "note_room": round(note.height + NOTE_GAP), "record": record(req, timezone.localtime()),
    })
    out = io.BytesIO()
    result = pisa.CreatePDF(html, dest=out, encoding="utf-8")
    if result.err:
        raise RuntimeError("The request PDF could not be made.")
    return _on_last_page(out.getvalue(), note)


def follow_up(fu):
    """A follow-up as sent — the clinical specialist's case feedback or the proctor's feedback — as PDF bytes:
    every answer, read back like the programme's own form, and the tracker's machine-readable lines."""
    from xhtml2pdf import pisa

    from . import followups

    fonts = FONTS if all(os.path.exists(path) for path in FONTS.values()) else None
    note = _confidential_note(fonts)
    sent = timezone.localtime(fu.answered_at or timezone.now())
    html = render_to_string("proctorship/follow_up_pdf.html", {
        "fu": fu, "req": fu.request, "title": followups.PDF_TITLES[fu.kind], "sent": sent,
        "sections": followups.answer_sections(fu), "record": followups.record(fu, sent),
        "fonts": fonts, "logo": finders.find(LOGO), "note_room": round(note.height + NOTE_GAP),
    })
    out = io.BytesIO()
    result = pisa.CreatePDF(html, dest=out, encoding="utf-8")
    if result.err:
        raise RuntimeError("The follow-up PDF could not be made.")
    return _on_last_page(out.getvalue(), note)


# ── Meril Confidential, at the foot of the last page ─────────────────────────
# xhtml2pdf can only put the same footer on every page, so the note is drawn onto the last one afterwards.
# The template ends with a spacer of the note's height, so the foot of that page is always free.
CONFIDENTIAL = ("<b>Meril Confidential.</b> This document holds confidential information of Meril Life Sciences "
                "Pvt. Ltd., meant only for the people it was sent to. Do not share, copy or forward it outside Meril.")
SIDE = 34.02       # the templates' 1.2cm left and right margins, in points (14 x 12 mm print margins, 18 Nov)
FOOT = 53.86       # its 1.9cm bottom margin: the note sits just above the page footer
NOTE_PAD = 7
NOTE_GAP = 14      # between the end of the form and the note, when they share the page


class _Note:
    def __init__(self, paragraph, width, height):
        self.paragraph, self.width, self.height = paragraph, width, height


def _confidential_note(fonts):
    """The note as a wrapped paragraph, measured so the template can leave room for it."""
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph

    family = "Helvetica"
    if fonts:
        family = "PxNote"
        if family not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(family, fonts["regular"]))
            pdfmetrics.registerFont(TTFont(family + "-Bold", fonts["bold"]))
            pdfmetrics.registerFontFamily(family, normal=family, bold=family + "-Bold")
    style = ParagraphStyle("note", fontName=family, fontSize=7.8, leading=11.3, textColor=HexColor("#486581"))
    paragraph = Paragraph(CONFIDENTIAL.replace("<b>", '<b><font color="#102a43">').replace("</b>", "</font></b>"),
                          style)
    width = A4[0] - 2 * SIDE
    _, text_height = paragraph.wrap(width - 2 * NOTE_PAD - 2.5, 200)
    return _Note(paragraph, width, text_height + 2 * NOTE_PAD)


def _on_last_page(content, note):
    from pypdf import PdfReader, PdfWriter
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    overlay = io.BytesIO()
    c = canvas.Canvas(overlay, pagesize=A4)
    c.setLineWidth(0.6)
    c.setStrokeColor(HexColor("#d9e2ec"))
    c.setFillColor(HexColor("#f6f8fb"))
    c.rect(SIDE, FOOT, note.width, note.height, stroke=1, fill=1)
    c.setFillColor(HexColor("#0056b3"))
    c.rect(SIDE, FOOT, 2.5, note.height, stroke=0, fill=1)
    note.paragraph.drawOn(c, SIDE + 2.5 + NOTE_PAD, FOOT + NOTE_PAD)
    c.save()

    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(content)))
    writer.pages[-1].merge_page(PdfReader(io.BytesIO(overlay.getvalue())).pages[0])
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()
