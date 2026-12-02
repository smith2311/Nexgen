"""
The SEZ-under-B2B impact check: measures, proves totals hold, saves nothing.

Kept as a flat ``tests_*.py`` module because the repository ignores
``tests/`` and ``test_*.py``; Django's runner still discovers it.
"""
import io
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook

from reconciliation import activity, classify, roles, sez
from reconciliation.models import (ReconActivityLog, ReconRecord, ReconSalesType,
                                   ReconUserAccess)


def document(number, entity, code, amount="1000", **overrides):
    values = dict(
        EntityName=entity, EntityGstin="24AAHCM1404G1ZZ", DocumentNumber=number,
        DocumentType="Invoice", GSTCustom1="ZSAE", GstTransactionType=code,
        GSTBillToGstin="27AAACM0000A1Z5", GstDocumentDate=date(2026, 9, 10),
        EINVDocumentDate=date(2026, 9, 10), EINVIrn=f"irn-{number}",
        EINVDocumentStatus="Generated", EwbNumber=f"33100{number}",
        EWBDocumentDate=date(2026, 9, 10), EWBDocumentStatus="Active",
    )
    for source in ("GST", "EINV", "EWB"):
        values[source + "DocumentTaxableValue"] = Decimal(amount)
        values[source + "DocumentValue"] = Decimal(amount)
    values.update(overrides)
    return values


class SezImpactTests(TestCase):

    def setUp(self):
        # The legacy mapping: SEZ filed with exports, as it was before 0032.
        ReconSalesType.objects.update_or_create(
            code="SEZWOP", defaults={"gstr1_section": "WOPAY", "is_export": True})
        masters = classify.load_masters()
        for values in (document("1", "MDPL_GJ", "SEZWOP", "1000"),
                       document("2", "MHPL_GJ", "SEZWOP", "2500"),
                       document("3", "MDPL_GJ", "B2B", "4000"),
                       document("4", "MHPL_Delhi", "EXPWOP", "700",
                                GSTBillToGstin="")):
            record = ReconRecord(**values)
            classify.classify_record(record, **masters)
            record.save()

    def test_moves_only_sez_and_keeps_every_total(self):
        before = list(ReconRecord.objects.values_list("pk", "Gstr1Section", "Segment"))
        result = sez.impact(ReconRecord.objects.all())
        self.assertEqual(len(result.documents), 2)
        self.assertEqual({doc["before_section"] for doc in result.documents}, {"WOPAY"})
        self.assertEqual({doc["after_section"] for doc in result.documents}, {"B2B"})
        self.assertEqual({doc["vertical"] for doc in result.documents}, {"MDPL", "MHPL"})
        self.assertTrue(result.grand_unchanged)
        self.assertTrue(result.verticals_unchanged)
        self.assertTrue(result.only_sez_moved)
        self.assertTrue(result.safe)
        # Nothing was saved.
        self.assertEqual(
            list(ReconRecord.objects.values_list("pk", "Gstr1Section", "Segment")), before)

    def test_an_export_is_not_touched(self):
        result = sez.impact(ReconRecord.objects.all())
        self.assertNotIn("EXPWOP", {doc["transaction_type"] for doc in result.documents})

    def test_no_sez_documents_means_no_change(self):
        result = sez.impact(ReconRecord.objects.exclude(sez.sez_q()))
        self.assertEqual(result.documents, [])
        self.assertEqual(result.before, result.after)
        self.assertTrue(result.safe)

    def test_the_page_downloads_the_check(self):
        admin = get_user_model().objects.create_user("admin", "a@merillife.com")
        admin.groups.add(Group.objects.get_or_create(name=roles.ADMIN)[0])
        ReconUserAccess.objects.create(user=admin, can_view=True, can_upload=True)
        self.client.force_login(admin)
        self.assertIn(reverse("reconciliation:sez_impact_check"),
                      self.client.get(reverse("reconciliation:sales_types")).content.decode())
        response = self.client.get(reverse("reconciliation:sez_impact_check"),
                                   {"gst_date_from": "2026-09-01",
                                    "gst_date_to": "2026-09-30"})
        book = load_workbook(io.BytesIO(b"".join(response.streaming_content)))
        self.assertEqual(book.sheetnames,
                         ["Summary", "SEZ today", "Before vs after", "SEZ documents"])
        summary = dict(row[:2] for row in book["Summary"].values)
        self.assertEqual(summary["Safe to move SEZ under B2B"], "Yes")
        self.assertEqual(summary["SEZ documents (SEZWP / SEZWOP)"], 2)
        log = ReconActivityLog.objects.get(action=activity.SEZ_IMPACT)
        self.assertEqual((log.metadata["sez_documents"], log.metadata["safe"]), (2, True))

    def test_command_prints_the_verdict(self):
        out = io.StringIO()
        call_command("recon_sez_impact", "--vertical", "mdpl", stdout=out)
        text = out.getvalue()
        self.assertIn("SEZ documents: 1", text)
        self.assertIn("SAFE", text)
