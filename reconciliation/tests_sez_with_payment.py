"""
SEZWP (SEZ with payment) files under B2B like SEZWOP, in every vertical.

Kept as a flat ``tests_*.py`` module because the repository ignores
``tests/`` and ``test_*.py``; Django's runner still discovers it.
"""
import importlib
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from django.apps import apps
from django.db import connection
from django.test import TestCase

from reconciliation import billing_types, classify, sales_types
from reconciliation.models import ReconSalesType

migration = importlib.import_module("reconciliation.migrations.0033_sez_with_payment_b2b")


def invoice(code, entity, **overrides):
    values = dict(
        EntityName=entity, EntityGstin="24AAHCM1404G1ZZ", DocumentNumber=code,
        DocumentType="Invoice", GSTCustom1="ZSAE", GstTransactionType=code,
        GSTBillToGstin="27AAACM0000A1Z5", GstDocumentDate=date(2026, 9, 10),
        EINVDocumentDate=date(2026, 9, 10), EINVIrn="irn",
        EINVDocumentStatus="Generated", EwbNumber="331000000001",
        EWBDocumentDate=date(2026, 9, 10), EWBDocumentStatus="Active",
    )
    for source in ("GST", "EINV", "EWB"):
        values[source + "DocumentTaxableValue"] = Decimal("1000")
        values[source + "DocumentValue"] = Decimal("1000")
    values.update(overrides)
    return values


class SezWithPaymentTests(TestCase):

    def test_both_sez_codes_file_under_b2b_in_every_vertical(self):
        for entity in ("MDPL_GJ", "MHPL_Delhi", "MLSIPL_Gujarat"):
            for code in ("SEZWP", "SEZWOP"):
                with self.subTest(entity=entity, code=code):
                    derived = classify.classify_values(
                        invoice(code, entity), billing_types.seed_rules(),
                        sales_types=sales_types.seed_rules())
                    self.assertEqual(derived["Gstr1Section"], "B2B")

    def test_an_sez_credit_note_goes_to_the_registered_note_section(self):
        derived = classify.classify_values(
            invoice("SEZWP", "MDPL_GJ", DocumentType="Credit Note"),
            billing_types.seed_rules(), sales_types=sales_types.seed_rules())
        self.assertNotIn(derived["Gstr1Section"], ("B2B", "WOPAY", "WPAY"))

    def test_migration_adds_or_corrects_sezwp(self):
        ReconSalesType.objects.filter(code="SEZWP").delete()
        migration.add_sezwp(apps, SimpleNamespace(connection=connection))
        row = ReconSalesType.objects.get(code="SEZWP")
        self.assertEqual((row.gstr1_section, row.is_export, row.is_b2c), ("B2B", False, False))
        row.gstr1_section, row.is_export = "WPAY", True
        row.save()
        migration.add_sezwp(apps, SimpleNamespace(connection=connection))
        row.refresh_from_db()
        self.assertEqual((row.gstr1_section, row.is_export), ("B2B", False))
