"""
The filing-summary pivot and its drill-down must say the same thing.

0017 renamed the filing remark "All Filed Ok" to "All Field Ok", but five
classifier constants kept the old spelling and two drill-down comparisons in
``exports`` kept matching against it. Two things followed:

* the pivot showed one bucket twice — ``All Field Ok-EWB-NA-CN`` from the
  billing master beside ``All Filed Ok-EWB-NA-CN`` from the classifier;
* a matched invoice with one source absent and no e-way bill was counted by
  the pivot (``pivot.source_reportable_q`` compares "All Field Ok") but
  scored 0 by the drill-down and cell export (``exports._source_amount``
  compared "all filed ok"), so a cell's documents did not add up to the cell.

Kept as a flat ``tests_*.py`` module because the repository ignores
``tests/`` and ``test_*.py``; Django's runner still discovers it.
"""
from collections import defaultdict
from datetime import date
from decimal import Decimal

from django.test import TestCase

from reconciliation import billing_types, classify, exports, pivot
from reconciliation.models import ReconRecord

SPELLING = "All Field Ok"


def _record(number, **values):
    base = dict(EntityName="MHPL_GJ", EntityGstin="24AAHCM1404G1ZZ",
                DocumentNumber=number, DocumentType="Invoice",
                Segment="GST", Gstr1Section="B2B", Health="ok",
                ReasonRemark=SPELLING)
    base.update(values)
    return ReconRecord.objects.create(**base)


class PivotDrillDownTests(TestCase):

    def setUp(self):
        amount = Decimal("1000.00")
        # The case that used to disagree: E-Invoice present, GST date absent,
        # no e-way bill, all three taxable amounts equal. The pivot counts its
        # GST figure under the accepted "All Field Ok" rule.
        _record("INV-ACCEPTED", EINVDocumentDate=date(2026, 9, 10),
                EINVDocumentStatus="Generated",
                GSTDocumentTaxableValue=amount, EINVDocumentTaxableValue=amount,
                EWBDocumentTaxableValue=amount)
        # An ordinary fully-evidenced invoice in the same cell.
        _record("INV-FULL", GstDocumentDate=date(2026, 9, 11),
                EINVDocumentDate=date(2026, 9, 11), EINVDocumentStatus="Generated",
                EWBDocumentDate=date(2026, 9, 11), EwbNumber="331000000001",
                EWBDocumentStatus="Active",
                GSTDocumentTaxableValue=Decimal("500.00"),
                EINVDocumentTaxableValue=Decimal("500.00"),
                EWBDocumentTaxableValue=Decimal("500.00"))
        # A classifier-written EWB-NA remark, in its own cell.
        _record("INV-SERVICE", ReasonRemark=classify.EWB_SERVICES,
                GstDocumentDate=date(2026, 9, 12), EINVDocumentDate=date(2026, 9, 12),
                EINVDocumentStatus="Generated",
                GSTDocumentTaxableValue=Decimal("250.00"),
                EINVDocumentTaxableValue=Decimal("250.00"))

    def _scope(self):
        queryset, _ = pivot.partition_records(ReconRecord.objects.filter(IsDeleted=False))
        return queryset

    def test_every_pivot_cell_equals_its_drill_down(self):
        queryset = self._scope()
        drill = defaultdict(lambda: {"GST": Decimal(0), "EINV": Decimal(0)})
        for record in queryset:
            key = tuple(pivot._s(getattr(record, name)) for name in pivot.GROUP_FIELDS)
            for source in ("GST", "EINV"):
                drill[key][source] += Decimal(exports._source_amount(record, source) or 0)

        rows = pivot.pivot_groups(queryset)
        self.assertTrue(rows)
        for row in rows:
            key = tuple(pivot._s(row[name]) for name in pivot.GROUP_FIELDS)
            for source, column in (("GST", "gst"), ("EINV", "einv")):
                self.assertEqual(
                    Decimal(row[column] or 0), drill[key][source],
                    f"{source} for {key[3]!r}: the pivot cell and the documents "
                    "behind it must add up to the same figure")

    def test_accepted_invoice_is_counted_by_the_drill_down(self):
        record = ReconRecord.objects.get(DocumentNumber="INV-ACCEPTED")
        self.assertEqual(exports._source_amount(record, "GST"), Decimal("1000.00"))
        self.assertIn("Counted in All Field Ok", exports._ewb_evidence(record))

    def test_one_spelling_everywhere(self):
        constants = [value for name, value in vars(classify).items()
                     if name.startswith("EWB_") and isinstance(value, str)
                     and "Ok" in value]
        constants += [value for name, value in vars(billing_types).items()
                      if name.startswith("REMARK_") and isinstance(value, str)]
        self.assertTrue(constants)
        for value in constants:
            self.assertNotIn("Filed Ok", value)
        remarks = {row["ReasonRemark"] for row in pivot.pivot_groups(self._scope())}
        self.assertFalse([r for r in remarks if "Filed Ok" in r], remarks)
