"""
reconciliation/sez.py — SEZ supplies: where they sit, and what moving them changes.
=============================================================================
GSTR-1 files supplies to SEZ units inside the B2B table — "SEZ supplies with
payment" and "SEZ supplies without payment" are B2B invoice types, not exports.
The export carries them in ``GstTransactionType`` as SEZWP / SEZWOP, for any
vertical that sells to an SEZ customer.

Moving them under B2B in the sales-type master changes which section (and
possibly which segment) those documents are counted in. Before that is done
on real data, finance wants proof that nothing else moves: every vertical's
total and the grand total stay the same, and the only change is SEZ documents
leaving one section for B2B.

:func:`impact` produces that proof. It re-classifies the selection's SEZ
documents with SEZ mapped to B2B inside a transaction, measures the totals the
filing summary would show, and rolls the transaction back. Nothing is saved.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from django.db import transaction
from django.db.models import Count, Q, Sum
from openpyxl import Workbook
from openpyxl.styles import Font

from . import pivot, roles
from .classify import classify_values, load_masters, stale_count, _lookup_netted, _record_values
from .master_bulk import HEADER_FILL, HEADER_FONT
from .models import ReconRecord
from .sales_types import SalesTypeRule

#: The SEZ transaction types GSTR-1 files under B2B.
SEZ_CODES = ("SEZWP", "SEZWOP")
PROPOSED_SECTION = "B2B"
ZERO = Decimal("0")

#: Fields the classifier writes; the only ones the what-if touches.
_DERIVED = ("ReasonRemark", "Segment", "Gstr1Section", "Health", "MatchedRuleId",
            "Presence", "MaxGap")


def sez_q():
    """Rows whose GST transaction type is an SEZ supply (any SEZ* spelling)."""
    return Q(GstTransactionType__iregex=r"^\s*SEZ")


def proposed_sales_types(sales_types, codes=SEZ_CODES):
    """``sales_types`` with every code in ``codes`` filed under B2B, as a
    plain B2B supply: not an export, so credit/debit notes go to their note
    sections exactly as a B2B note does."""
    proposed = dict(sales_types)
    for code in codes:
        code = code.strip().upper()
        current = proposed.get(code)
        proposed[code] = SalesTypeRule(
            code=code,
            description=current.description if current else code,
            gstr1_section=PROPOSED_SECTION, is_export=False, is_b2c=False,
            notes=current.notes if current else "")
    return proposed


def _totals(queryset):
    """``{(vertical, segment, section): [docs, gst, einv, ewb]}`` — the same
    taxable sums the filing summary pivot uses."""
    result = {}
    rows = (queryset.values("EntityName", "Segment", "Gstr1Section")
            .annotate(docs=Count("id"),
                      gst=Sum("GSTDocumentTaxableValue",
                              filter=pivot.source_reportable_q("GST")),
                      einv=Sum("EINVDocumentTaxableValue",
                               filter=pivot.source_reportable_q("EINV")),
                      ewb=Sum("EWBDocumentTaxableValue")))
    for row in rows:
        key = (roles.vertical_code(row["EntityName"]) or "(none)",
               row["Segment"] or "", row["Gstr1Section"] or "")
        bucket = result.setdefault(key, [0, ZERO, ZERO, ZERO])
        bucket[0] += row["docs"]
        for index, name in ((1, "gst"), (2, "einv"), (3, "ewb")):
            bucket[index] += row[name] or ZERO
    return result


def _roll_up(totals, by):
    out = defaultdict(lambda: [0, ZERO, ZERO, ZERO])
    for key, values in totals.items():
        target = out[by(key)]
        for index in range(4):
            target[index] += values[index]
    return dict(out)


class _Rollback(Exception):
    pass


@dataclass
class Impact:
    documents: list = field(default_factory=list)   # one dict per SEZ document
    before: dict = field(default_factory=dict)
    after: dict = field(default_factory=dict)
    stale: int = 0
    total_documents: int = 0

    @property
    def vertical_before(self):
        return _roll_up(self.before, lambda key: key[0])

    @property
    def vertical_after(self):
        return _roll_up(self.after, lambda key: key[0])

    @property
    def grand_before(self):
        return _roll_up(self.before, lambda key: "all").get("all", [0, ZERO, ZERO, ZERO])

    @property
    def grand_after(self):
        return _roll_up(self.after, lambda key: "all").get("all", [0, ZERO, ZERO, ZERO])

    @property
    def moved(self):
        return [doc for doc in self.documents
                if (doc["before_segment"], doc["before_section"])
                != (doc["after_segment"], doc["after_section"])]

    @property
    def verticals_unchanged(self):
        before, after = self.vertical_before, self.vertical_after
        return all(before.get(key) == after.get(key) for key in set(before) | set(after))

    @property
    def grand_unchanged(self):
        return self.grand_before == self.grand_after

    @property
    def only_sez_moved(self):
        """Every cell that changed is accounted for by SEZ documents moving."""
        expected = defaultdict(lambda: [0, ZERO])
        for doc in self.moved:
            vertical = doc["vertical"]
            gst = doc["gst_reportable"]
            out = expected[(vertical, doc["before_segment"], doc["before_section"])]
            out[0] -= 1
            out[1] -= gst
            into = expected[(vertical, doc["after_segment"], doc["after_section"])]
            into[0] += 1
            into[1] += gst
        for key in set(self.before) | set(self.after):
            before = self.before.get(key, [0, ZERO, ZERO, ZERO])
            after = self.after.get(key, [0, ZERO, ZERO, ZERO])
            change = [after[0] - before[0], after[1] - before[1]]
            if change != expected.get(key, [0, ZERO]):
                return False
        return True

    @property
    def safe(self):
        return self.grand_unchanged and self.verticals_unchanged and self.only_sez_moved


def impact(queryset):
    """What moving SEZ under B2B would change in ``queryset``. Saves nothing."""
    base = queryset.filter(IsDeleted=False)
    result = Impact(stale=stale_count(base), total_documents=base.count())
    result.before = _totals(base)
    sez_rows = list(ReconRecord.objects.filter(
        pk__in=base.filter(sez_q()).values("pk")).order_by("EntityName", "pk"))
    if not sez_rows:
        result.after = dict(result.before)
        return result

    masters = load_masters()
    codes = set(SEZ_CODES) | {(row.GstTransactionType or "").strip().upper()
                              for row in sez_rows}
    proposed = proposed_sales_types(masters["sales_types"], codes)
    gst_reportable = set(base.filter(sez_q()).filter(pivot.source_reportable_q("GST"))
                         .values_list("pk", flat=True))
    try:
        with transaction.atomic():
            for record in sez_rows:
                values = _record_values(record)
                derived = classify_values(values, masters["rules"], sales_types=proposed,
                                          netted=_lookup_netted(values))
                result.documents.append({
                    "vertical": roles.vertical_code(record.EntityName) or "(none)",
                    "entity": record.EntityName or "",
                    "document": record.DocumentNumber or "",
                    "date": record.GstDocumentDate,
                    "document_type": record.DocumentType or "",
                    "transaction_type": record.GstTransactionType or "",
                    "gst": record.GSTDocumentTaxableValue or ZERO,
                    "gst_reportable": (record.GSTDocumentTaxableValue or ZERO)
                    if record.pk in gst_reportable else ZERO,
                    "before_segment": record.Segment or "",
                    "before_section": record.Gstr1Section or "",
                    "before_remark": record.ReasonRemark or "",
                    "after_segment": derived.get("Segment") or "",
                    "after_section": derived.get("Gstr1Section") or "",
                    "after_remark": derived.get("ReasonRemark") or "",
                })
                update = {name: derived[name] for name in _DERIVED if name in derived}
                ReconRecord.objects.filter(pk=record.pk).update(**update)
            result.after = _totals(base)
            raise _Rollback
    except _Rollback:
        pass
    return result


# ── the workbook ─────────────────────────────────────────────────────────────

def _sheet(book, title, columns):
    sheet = book.create_sheet(title)
    sheet.append(columns)
    for cell in sheet[1]:
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        sheet.column_dimensions[cell.column_letter].width = max(12, len(columns[cell.column - 1]) + 4)
    sheet.freeze_panes = "A2"
    return sheet


def _yes(flag):
    return "Yes" if flag else "NO — see the sheets"


def workbook(result, *, description=""):
    book = Workbook()
    summary = book.active
    summary.title = "Summary"
    summary.column_dimensions["A"].width = 52
    summary.column_dimensions["B"].width = 60
    grand_b, grand_a = result.grand_before, result.grand_after
    lines = [
        ("SEZ under B2B — impact check", ""),
        ("Selection", description or "All documents you can see"),
        ("Documents in the selection", result.total_documents),
        ("SEZ documents (SEZWP / SEZWOP)", len(result.documents)),
        ("SEZ documents that would change section or segment", len(result.moved)),
        ("", ""),
        ("Grand total unchanged", _yes(result.grand_unchanged)),
        ("Every vertical's total unchanged", _yes(result.verticals_unchanged)),
        ("Only SEZ documents move", _yes(result.only_sez_moved)),
        ("Safe to move SEZ under B2B", "Yes" if result.safe else "NO — do not re-run yet"),
        ("", ""),
        ("Grand total before — documents / GST / EINV / EWB taxable",
         f"{grand_b[0]:,} / {grand_b[1]:,.2f} / {grand_b[2]:,.2f} / {grand_b[3]:,.2f}"),
        ("Grand total after — documents / GST / EINV / EWB taxable",
         f"{grand_a[0]:,} / {grand_a[1]:,.2f} / {grand_a[2]:,.2f} / {grand_a[3]:,.2f}"),
        ("", ""),
        ("How this was measured",
         "Each SEZ document was re-classified with SEZWP and SEZWOP filed under B2B, "
         "the filing-summary totals were taken, and the change was rolled back. "
         "Nothing was saved."),
    ]
    if result.stale:
        lines.append(("Note", f"{result.stale:,} document(s) in this selection were "
                      "classified under older rules. Re-run rules will re-label those "
                      "too, whatever happens to SEZ."))
    if not result.documents:
        lines.append(("Result", "No SEZ documents in this selection — moving SEZ under "
                      "B2B changes nothing here."))
    for line in lines:
        summary.append(line)
    summary["A1"].font = Font(bold=True, size=13)

    census = _sheet(book, "SEZ today", ("Vertical", "Transaction type", "Segment",
                                        "GSTR-1 section", "Documents", "GST taxable"))
    counts = defaultdict(lambda: [0, ZERO])
    for doc in result.documents:
        key = (doc["vertical"], doc["transaction_type"], doc["before_segment"],
               doc["before_section"])
        counts[key][0] += 1
        counts[key][1] += doc["gst"]
    for key in sorted(counts):
        census.append((*key, counts[key][0], counts[key][1]))

    compare = _sheet(book, "Before vs after", (
        "Vertical", "Segment", "GSTR-1 section",
        "Docs before", "GST before", "EINV before", "EWB before",
        "Docs after", "GST after", "EINV after", "EWB after",
        "Docs change", "GST change"))
    zero = [0, ZERO, ZERO, ZERO]
    for key in sorted(set(result.before) | set(result.after)):
        before, after = result.before.get(key, zero), result.after.get(key, zero)
        compare.append((*key, *before, *after, after[0] - before[0], after[1] - before[1]))
    vb, va = result.vertical_before, result.vertical_after
    for vertical in sorted(set(vb) | set(va)):
        before, after = vb.get(vertical, zero), va.get(vertical, zero)
        compare.append((vertical, "", "VERTICAL TOTAL", *before, *after,
                        after[0] - before[0], after[1] - before[1]))
    compare.append(("", "", "GRAND TOTAL", *grand_b, *grand_a,
                    grand_a[0] - grand_b[0], grand_a[1] - grand_b[1]))

    documents = _sheet(book, "SEZ documents", (
        "Vertical", "EntityName", "Document", "GST date", "Document type",
        "Transaction type", "GST taxable", "Segment before", "Section before",
        "Remark before", "Segment after", "Section after", "Remark after"))
    for doc in result.documents:
        documents.append((doc["vertical"], doc["entity"], doc["document"], doc["date"],
                          doc["document_type"], doc["transaction_type"], doc["gst"],
                          doc["before_segment"], doc["before_section"],
                          doc["before_remark"], doc["after_segment"],
                          doc["after_section"], doc["after_remark"]))
    return book
