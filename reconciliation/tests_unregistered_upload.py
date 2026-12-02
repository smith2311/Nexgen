"""
A file naming a vertical or state with no registered GSTIN is not uploaded.

The person is told which verticals and states to add to the Vertical Master,
and nothing is staged until they have been.

Kept as a flat ``tests_*.py`` module because the repository ignores
``tests/`` and ``test_*.py``; Django's runner still discovers it.
"""
import os
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase

from reconciliation import importer, roles
from reconciliation.models import (ReconImportJob, ReconUserAccess, ReconUserVertical,
                                   ReconVerticalGstin, ReconVerticalMaster)


class UnregisteredUploadTests(TestCase):

    def setUp(self):
        mhpl = ReconVerticalMaster.objects.create(code="MHPL", name="MHPL")
        ReconVerticalGstin.objects.create(vertical=mhpl, state="GJ", gstin="24AAHCM1404G1ZZ")
        ReconVerticalMaster.objects.create(code="MDPL", name="MDPL")      # no GSTIN
        self.user = get_user_model().objects.create_user("up", "u@merillife.com")
        self.user.groups.add(Group.objects.get_or_create(name=roles.ADMIN)[0])
        ReconUserAccess.objects.create(user=self.user, can_view=True, can_upload=True)
        ReconUserVertical.objects.create(user=self.user, vertical=mhpl)

    def _read(self, rows):
        job = ReconImportJob.objects.create(
            kind="read", created_by=self.user, filename="dump.xlsx",
            vertical_name="MHPL", vertical_codes=["MHPL"], summary={})
        with patch("reconciliation.importer.parsing.iter_file", side_effect=lambda *a, **k: iter(rows)), \
             patch("reconciliation.importer.parsing.count_known_headers", return_value=1), \
             patch("reconciliation.importer.parsing.map_row", side_effect=dict):
            importer.run_job(job.pk)
        job.refresh_from_db()
        return job

    def test_finds_new_verticals_new_states_and_missing_states(self):
        found = importer.unregistered_in([
            {"EntityName": "MHPL_GJ"}, {"EntityName": "MHPL_MH"}, {"EntityName": "MHPL_MH"},
            {"EntityName": "MDPL_GJ"}, {"EntityName": "XYZ_TN"}, {"EntityName": "MHPL"},
            {"EntityName": ""}])
        self.assertEqual(found["verticals"], [{"code": "MDPL", "rows": 1},
                                              {"code": "XYZ", "rows": 1}])
        self.assertEqual(found["states"], [{"code": "MHPL", "state": "MH", "rows": 2}])
        self.assertEqual(found["no_state"], [{"code": "MHPL", "rows": 1}])

    def test_a_file_with_a_new_vertical_or_state_is_refused_before_staging(self):
        job = self._read([{"EntityName": "MHPL_GJ"}, {"EntityName": "MHPL_MH"},
                          {"EntityName": "XYZ_TN"}])
        self.assertEqual(job.state, ReconImportJob.STATE_ERROR)
        self.assertEqual(job.stage_path, "")
        self.assertIn("New vertical(s) detected: XYZ (1 rows)", job.message)
        self.assertIn("New state(s) detected: MH in MHPL (1 rows)", job.message)
        self.assertIn("Vertical Master with their GSTIN", job.message)
        self.assertEqual(job.summary["unregistered"]["verticals"][0]["code"], "XYZ")

    def test_a_vertical_without_a_gstin_counts_as_new(self):
        job = self._read([{"EntityName": "MDPL_GJ"}])
        self.assertIn("MDPL", job.message)
        self.assertEqual(job.state, ReconImportJob.STATE_ERROR)

    def test_a_fully_registered_file_goes_through(self):
        job = self._read([{"EntityName": "MHPL_GJ", "DocumentNumber": "D1",
                           "DocumentType": "Invoice"}])
        self.assertEqual(job.state, ReconImportJob.STATE_DONE, job.message)
        self.assertTrue(job.stage_path)
        if os.path.exists(job.stage_path):
            os.remove(job.stage_path)
