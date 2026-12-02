"""SEZ customer invoices move categories without changing report amounts."""
import importlib
from dataclasses import replace
from datetime import date
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace

from django.apps import apps
from django.db import connection
from django.test import SimpleTestCase, TestCase
from openpyxl import load_workbook

from reconciliation import analytics, billing_types, classify, exports, pivot, sales_types
from reconciliation.models import ReconRecord, ReconSalesType


migration = importlib.import_module(
    "reconciliation.migrations.0032_sez_customer_invoices_b2b")


def invoice(code="SEZWOP", amount="1000", **overrides):
    values = dict(
        EntityName="MDPL_GJ", EntityGstin="24AAHCM1404G1ZZ",
        DocumentNumber=code, DocumentType="Invoice", GSTCustom1="ZSAE",
        GstTransactionType=code, GSTBillToGstin="27AAACM0000A1Z5",
        GstDocumentDate=date(2026, 9, 10),
        EINVDocumentDate=date(2026, 9, 10), EINVIrn="irn",
        EINVDocumentStatus="Generated", EwbNumber="331000000001",
        EWBDocumentDate=date(2026, 9, 10), EWBDocumentStatus="Active",
    )
    for source in ("GST", "EINV", "EWB"):
        values[source + "DocumentTaxableValue"] = Decimal(amount)
        values[source + "DocumentValue"] = Decimal(amount)
    values.update(overrides)
    return values


def classified(values, masters=None):
    return classify.classify_values(
        values, billing_types.seed_rules(),
        sales_types=sales_types.seed_rules() if masters is None else masters)


class SezClassificationTests(SimpleTestCase):
    def test_sez_invoices_use_b2b_with_and_without_the_master(self):
        for code in ("SEZWOP", "sezwop", " SEZWOP "):
            for masters in (sales_types.seed_rules(), {}):
                with self.subTest(code=code, master=bool(masters)):
                    values = invoice(code)
                    original = values.copy()
                    self.assertEqual(classified(values, masters)["Gstr1Section"], "B2B")
                    self.assertEqual(values, original)

    def test_other_sales_and_export_categories_do_not_move(self):
        old = sales_types.seed_rules()
        old["SEZWOP"] = replace(old["SEZWOP"], gstr1_section="WOPAY", is_export=True)
        for code, expected in (("B2B", "B2B"), ("EXPWP", "WPAY"),
                               ("EXPWOP", "WOPAY"), ("OTH", "B2B"),
                               ("B2C", "B2CS")):
            with self.subTest(code=code):
                values = invoice(code)
                self.assertEqual(classified(values)["Gstr1Section"], expected)
                self.assertEqual(classified(values), classified(values, old))

    def test_sez_invoice_changes_only_section(self):
        old = sales_types.seed_rules()
        old["SEZWOP"] = replace(old["SEZWOP"], gstr1_section="WOPAY", is_export=True)
        before = classified(invoice(), old)
        after = classified(invoice())
        self.assertEqual(before.pop("Gstr1Section"), "WOPAY")
        self.assertEqual(after.pop("Gstr1Section"), "B2B")
        self.assertEqual(before, after)

    def test_registered_sez_notes_keep_separate_note_sections(self):
        for document, section in (("Credit Note", "CDNR"), ("Debit Note", "DDNR")):
            for masters in (sales_types.seed_rules(), {}):
                with self.subTest(document=document, master=bool(masters)):
                    self.assertEqual(classify._gstr1_section(
                        gst_txn_type="SEZWOP", is_note=True,
                        is_credit_note=document == "Credit Note",
                        bill_to_gstin="27AAACM0000A1Z5", invoice_val=Decimal("1000"),
                        pos=27, entity_state=24, sales_types=masters), section)


class SezReportTests(TestCase):
    def test_pivot_drilldown_and_excel_keep_totals_and_source_data(self):
        old = sales_types.seed_rules()
        old["SEZWOP"] = replace(old["SEZWOP"], gstr1_section="WOPAY", is_export=True)
        for code, amount in (("SEZWOP", "1000"), ("B2B", "2000"), ("EXPWOP", "3000")):
            values = invoice(code, amount)
            ReconRecord.objects.create(**values, **classified(values, old))
        records = ReconRecord.objects.all().order_by("pk")
        before = pivot.build_pivot(records)[-1]
        before_kpis = analytics.kpis(records)
        sez = records.get(GstTransactionType="SEZWOP")
        derived = classified(invoice())
        for field, value in derived.items():
            setattr(sez, field, value)
        sez.save(update_fields=list(derived))

        rows = pivot.build_pivot(records)
        after = rows[-1]
        self.assertEqual(after.kind, pivot.GRAND_TOTAL)
        self.assertEqual((before.doc_count, before.gst, before.einv, before.ewb),
                         (after.doc_count, after.gst, after.einv, after.ewb))
        self.assertEqual(after.gst, Decimal("6000"))
        self.assertEqual(analytics.kpis(records), before_kpis)
        sections = {row.gstr1: row.gst for row in rows if row.kind == pivot.GSTR1_TOTAL}
        self.assertEqual(sections, {"B2B": Decimal("3000"), "WOPAY": Decimal("3000")})
        for section, amount in sections.items():
            self.assertEqual(sum(exports._source_amount(r, "GST") or 0
                                 for r in records.filter(Gstr1Section=section)), amount)

        workbook = exports.filing_summary_workbook(
            rows, pivot.letterheads(records), source_queryset=records,
            include_admin_sheets=True)
        stream = BytesIO()
        workbook.save(stream)
        stream.seek(0)
        result = load_workbook(stream, read_only=True, data_only=True)
        data = result[exports.SHEET_DATA].iter_rows(values_only=True)
        headings = next(data)
        exported = [dict(zip(headings, row)) for row in data]
        self.assertEqual(len(exported), 3)
        sez_row = next(row for row in exported if row["GstTransactionType"] == "SEZWOP")
        self.assertEqual(sez_row["GSTR 1"], "B2B")
        self.assertEqual(sez_row["GSTDocumentTaxableValue"], 1000)
        self.assertEqual(sez_row["GSTBillToGstin"], "27AAACM0000A1Z5")
        summary = list(result[exports.SHEET_SUMMARY].values)
        grand = next(row for row in summary if "Grand Total" in row)
        self.assertEqual(grand[5], 3)
        self.assertEqual(grand[6:9], (6000, 6000, 6000))
        result.close()

    def test_migration_updates_master_and_requires_rerun_without_rewriting_records(self):
        # Both codes are seeded by 0007; put them back to the pre-0032 mapping.
        master, _ = ReconSalesType.objects.update_or_create(
            code="SEZWOP", defaults={"gstr1_section": "WOPAY", "is_export": True})
        export, _ = ReconSalesType.objects.update_or_create(
            code="EXPWOP", defaults={"gstr1_section": "WOPAY", "is_export": True})
        record = ReconRecord.objects.create(
            **invoice(), Gstr1Section="WOPAY", RulesVersion=classify.rules_fingerprint())
        self.assertEqual(classify.stale_count(ReconRecord.objects.all()), 0)
        for _ in range(2):
            migration.update_sez_mapping(apps, SimpleNamespace(connection=connection))
        master.refresh_from_db()
        export.refresh_from_db()
        record.refresh_from_db()
        self.assertEqual((master.gstr1_section, master.is_export, master.is_b2c),
                         ("B2B", False, False))
        self.assertEqual((export.gstr1_section, export.is_export), ("WOPAY", True))
        self.assertEqual(record.Gstr1Section, "WOPAY")
        self.assertEqual(classify.stale_count(ReconRecord.objects.all()), 1)

    def test_migration_creates_missing_sez_mapping(self):
        ReconSalesType.objects.filter(code="SEZWOP").delete()
        migration.update_sez_mapping(apps, SimpleNamespace(connection=connection))
        master = ReconSalesType.objects.get(code="SEZWOP")
        self.assertEqual((master.gstr1_section, master.is_export), ("B2B", False))
