"""
A vertical can be registered more than once in the same state.

An SEZ unit or a second registration has its own GSTIN in a state the vertical
already files in. The master refused the second number, so it could not be
entered, and every document filed under it was reported as a GSTIN mismatch.

Kept as a flat ``tests_*.py`` module because the repository ignores
``tests/`` and ``test_*.py``; Django's runner still discovers it.
"""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from reconciliation import findings, gstins, importer, roles
from reconciliation.models import (ReconImportJob, ReconRecord, ReconUserAccess,
                                   ReconUserVertical, ReconVerticalGstin,
                                   ReconVerticalMaster)

MAIN = "24AAHCM1404G1ZZ"
SEZ = "24AAHCM1404G2ZY"


class MultipleGstinPerStateTests(TestCase):

    def setUp(self):
        self.mhpl = ReconVerticalMaster.objects.create(code="MHPL", name="MHPL")
        self.mmipl = ReconVerticalMaster.objects.create(code="MMIPL", name="MMIPL")
        ReconVerticalGstin.objects.create(vertical=self.mhpl, state="GJ", gstin=MAIN)
        ReconVerticalGstin.objects.create(vertical=self.mmipl, state="TN",
                                          gstin="33AAACM1234B1ZQ")
        self.admin = get_user_model().objects.create_user("admin", "a@merillife.com")
        self.admin.groups.add(Group.objects.get_or_create(name=roles.ADMIN)[0])
        ReconUserAccess.objects.create(user=self.admin, can_view=True, can_upload=True,
                                       can_export=True)
        self.client.force_login(self.admin)

    def _add(self, vertical, state, gstin):
        return self.client.post(reverse("reconciliation:vertical_gstin_create"),
                                {"vertical": vertical.pk, "state": state, "gstin": gstin})

    def test_a_second_gstin_in_the_same_state_can_be_added(self):
        self._add(self.mhpl, "GJ", SEZ)
        self.assertEqual(sorted(ReconVerticalGstin.objects.filter(
            vertical=self.mhpl, state="GJ").values_list("gstin", flat=True)), [MAIN, SEZ])

    def test_one_gstin_still_has_one_owner(self):
        self._add(self.mhpl, "GJ", MAIN)                       # again, same vertical
        self._add(self.mmipl, "GJ", MAIN)                      # under another vertical
        self.assertEqual(ReconVerticalGstin.objects.filter(gstin=MAIN).count(), 1)

    def test_either_registration_matches_and_others_do_not(self):
        self._add(self.mhpl, "GJ", SEZ)
        index = gstins.gstin_index()
        self.assertEqual(gstins.master_gstins("MHPL_GJ", index=index), (MAIN, SEZ))
        self.assertEqual(gstins.master_gstin("MHPL_GJ", index=index), f"{MAIN}, {SEZ}")
        self.assertIsNone(gstins.gstin_mismatch("MHPL_GJ", MAIN, index=index))
        self.assertIsNone(gstins.gstin_mismatch("MHPL_GJ", f" {SEZ.lower()} ", index=index))
        self.assertEqual(gstins.gstin_mismatch("MHPL_GJ", "24AAACX0000X1Z0", index=index),
                         (f"{MAIN}, {SEZ}", "24AAACX0000X1Z0"))

    def test_an_sez_invoice_is_not_reported_as_a_gstin_mismatch(self):
        self._add(self.mhpl, "GJ", SEZ)
        record = ReconRecord.objects.create(
            EntityName="MHPL_GJ", EntityGstin=SEZ, DocumentNumber="SEZ-1",
            DocumentType="Invoice", ReasonRemark="All Field Ok", Health="ok")
        kinds = [finding.kind for finding in findings.record_findings(record)]
        self.assertNotIn(findings.GSTIN_MISMATCH, kinds)

    def test_another_vertical_cannot_upload_under_the_second_registration(self):
        self._add(self.mhpl, "GJ", SEZ)
        uploader = get_user_model().objects.create_user("up", "u@merillife.com")
        uploader.groups.add(Group.objects.get_or_create(name=roles.USER)[0])
        ReconUserAccess.objects.create(user=uploader, can_view=True, can_upload=True)
        ReconUserVertical.objects.create(user=uploader, vertical=self.mmipl)
        job = ReconImportJob.objects.create(
            kind="import", created_by=uploader, vertical_name="MMIPL",
            vertical_codes=["MMIPL"], summary={})
        summary = importer._upsert_all(job, [{
            "EntityName": "MMIPL_GJ", "EntityGstin": SEZ, "DocumentNumber": "NEW-1",
            "DocumentType": "Invoice"}], "up", "x.xlsx", timezone.now())
        self.assertEqual(summary["skipped_out_of_scope"], 1)
        self.assertFalse(ReconRecord.objects.filter(DocumentNumber="NEW-1").exists())

    def test_an_index_in_the_old_one_string_shape_still_resolves(self):
        old = {("MHPL", "gj"): MAIN}
        self.assertEqual(gstins.master_gstins("MHPL_GJ", index=old), (MAIN,))
        self.assertIsNone(gstins.gstin_mismatch("MHPL_GJ", MAIN, index=old))
