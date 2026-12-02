"""
Confirming and cancelling an upload, under the conditions that broke them.

* Two confirms of one staged file — a double-click, or a retry racing the
  first request — each started an import of the same stage.
* Cancelling a running job deleted the stage file out from under it.

Kept as a flat ``tests_*.py`` module because the repository ignores
``tests/`` and ``test_*.py``; Django's runner still discovers it.
"""
import json
import os
import tempfile
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from reconciliation import importer, roles
from reconciliation.models import (ReconImportJob, ReconRecord, ReconUserAccess,
                                   ReconUserVertical, ReconVerticalGstin,
                                   ReconVerticalMaster)


def stage_file(rows):
    handle = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False,
                                         encoding="utf-8")
    for row in rows:
        handle.write(json.dumps(row) + "\n")
    handle.close()
    return handle.name


ROWS = [{"EntityName": "MHPL_GJ", "EntityGstin": "24AAHCM1404G1ZZ",
         "DocumentNumber": f"DOC-{n}", "DocumentType": "Invoice",
         "ReasonRemark": "All Field Ok", "Health": "ok"} for n in range(1, 4)]


class UploadJobTests(TestCase):

    def setUp(self):
        master = ReconVerticalMaster.objects.create(code="MHPL", name="MHPL")
        # A vertical is only usable once a GSTIN is registered under it
        # (roles.registered_vertical_codes), so test verticals get one.
        ReconVerticalGstin.objects.create(vertical=master, state="GJ", gstin="24AAHCM1404G1ZZ")
        self.user = get_user_model().objects.create_user("uploader", "u@merillife.com")
        self.user.groups.add(Group.objects.get_or_create(name=roles.ADMIN)[0])
        ReconUserAccess.objects.create(user=self.user, can_view=True, can_upload=True,
                                       can_export=True)
        ReconUserVertical.objects.create(user=self.user, vertical=master)
        self.client.force_login(self.user)
        self.stage = stage_file(ROWS)

    def tearDown(self):
        if os.path.exists(self.stage):
            os.remove(self.stage)

    def _job(self, kind, state, **extra):
        return ReconImportJob.objects.create(
            kind=kind, state=state, created_by=self.user, filename="sept.xlsx",
            vertical_name="MHPL", vertical_codes=["MHPL"], stage_path=self.stage,
            row_count=len(ROWS), summary={}, **extra)

    def _post(self, job, action):
        return self.client.post(
            reverse(f"reconciliation:{action}", args=[job.pk]),
            data=json.dumps({}), content_type="application/json")

    def test_a_second_confirm_of_the_same_stage_is_refused(self):
        read = self._job(ReconImportJob.KIND_READ, ReconImportJob.STATE_DONE)
        with patch("reconciliation.views.importer.start_job") as start:
            first = self._post(read, "confirm_import")
            second = self._post(read, "confirm_import")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 409)
        self.assertEqual(start.call_count, 1)
        self.assertEqual(ReconImportJob.objects.filter(
            kind=ReconImportJob.KIND_IMPORT).count(), 1)

    def test_confirming_a_running_import_is_refused(self):
        running = self._job(ReconImportJob.KIND_IMPORT, ReconImportJob.STATE_RUNNING)
        with patch("reconciliation.views.importer.start_job") as start:
            response = self._post(running, "confirm_import")
        self.assertEqual(response.status_code, 409)
        start.assert_not_called()

    def test_cancelling_a_running_job_keeps_its_stage(self):
        running = self._job(ReconImportJob.KIND_IMPORT, ReconImportJob.STATE_RUNNING)
        response = self._post(running, "cancel_upload")
        self.assertEqual(response.status_code, 200)
        running.refresh_from_db()
        self.assertTrue(running.cancel_requested)
        self.assertEqual(running.stage_path, self.stage)
        self.assertTrue(os.path.exists(self.stage), "the stage was deleted mid-run")

    def test_a_cancelled_job_tears_itself_down_without_importing(self):
        job = self._job(ReconImportJob.KIND_IMPORT, ReconImportJob.STATE_QUEUED,
                        cancel_requested=True)
        importer.run_job(job.pk)
        job.refresh_from_db()
        self.assertEqual((job.state, job.phase), (ReconImportJob.STATE_ERROR, "Cancelled"))
        self.assertEqual(job.stage_path, "")
        self.assertFalse(os.path.exists(self.stage))
        self.assertFalse(ReconRecord.objects.exists())

    def test_a_cancel_during_matching_stops_before_anything_is_written(self):
        job = self._job(ReconImportJob.KIND_IMPORT, ReconImportJob.STATE_QUEUED)
        real_progress = importer._progress

        def cancel_once_matching_starts(target, done, total, phase):
            real_progress(target, done, total, phase)
            if phase.startswith("Matching"):
                ReconImportJob.objects.filter(pk=target.pk).update(cancel_requested=True)

        with patch.object(importer, "_progress", side_effect=cancel_once_matching_starts):
            importer.run_job(job.pk)
        job.refresh_from_db()
        self.assertEqual(job.phase, "Cancelled")
        self.assertFalse(ReconRecord.objects.exists())
        self.assertFalse(os.path.exists(self.stage))

    def test_cancelling_a_finished_preview_discards_its_stage(self):
        read = self._job(ReconImportJob.KIND_READ, ReconImportJob.STATE_DONE)
        self._post(read, "cancel_upload")
        read.refresh_from_db()
        self.assertEqual(read.stage_path, "")
        self.assertFalse(os.path.exists(self.stage))
