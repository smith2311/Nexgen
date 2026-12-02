"""
Cancelling an upload from the progress screen.

The button asks a running read or import to stop; the job tears itself down
and leaves nothing behind — including a file it was still staging.

Kept as a flat ``tests_*.py`` module because the repository ignores
``tests/`` and ``test_*.py``; Django's runner still discovers it.
"""
import glob
import os
import threading
import unittest
from unittest.mock import patch

from django.db import close_old_connections, connection
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from reconciliation import importer, roles
from reconciliation.models import (ReconImportJob, ReconRecord, ReconUserAccess, ReconUserVertical,
                                   ReconVerticalGstin, ReconVerticalMaster)


class CancelButtonTests(TestCase):

    def setUp(self):
        mhpl = ReconVerticalMaster.objects.create(code="MHPL", name="MHPL")
        ReconVerticalGstin.objects.create(vertical=mhpl, state="GJ", gstin="24AAHCM1404G1ZZ")
        self.user = get_user_model().objects.create_user("up", "u@merillife.com")
        self.user.groups.add(Group.objects.get_or_create(name=roles.ADMIN)[0])
        ReconUserAccess.objects.create(user=self.user, can_view=True, can_upload=True)
        ReconUserVertical.objects.create(user=self.user, vertical=mhpl)

    def test_the_progress_screen_offers_a_cancel_button(self):
        self.client.force_login(self.user)
        page = self.client.get(reverse("reconciliation:records"))
        self.assertContains(page, 'id="rcCancelRunning"')

    def test_cancelling_mid_read_leaves_no_staged_file(self):
        job = ReconImportJob.objects.create(
            kind="read", created_by=self.user, filename="dump.xlsx",
            vertical_name="MHPL", vertical_codes=["MHPL"], summary={})
        rows = [{"EntityName": "MHPL_GJ", "DocumentNumber": f"D{n}",
                 "DocumentType": "Invoice"} for n in range(50)]
        real_progress = importer._progress

        def cancel_while_reading(target, done, total, phase):
            real_progress(target, done, total, phase)
            if phase.startswith("Reading"):
                ReconImportJob.objects.filter(pk=target.pk).update(cancel_requested=True)

        with patch("reconciliation.importer.parsing.iter_file", side_effect=lambda *a, **k: iter(rows)), \
             patch("reconciliation.importer.parsing.count_known_headers", return_value=1), \
             patch("reconciliation.importer.parsing.map_row", side_effect=dict), \
             patch.object(importer, "_progress", side_effect=cancel_while_reading):
            importer.run_job(job.pk)

        job.refresh_from_db()
        self.assertEqual((job.state, job.phase), (ReconImportJob.STATE_ERROR, "Cancelled"))
        self.assertEqual(job.stage_path, "")
        leftovers = glob.glob(os.path.join(importer.staging_dir(), f"stage_{job.pk}_*"))
        self.assertEqual(leftovers, [], "a cancelled read left its staged file behind")


@unittest.skipUnless(connection.vendor == "postgresql", "requires concurrent PostgreSQL connections")
class MidSaveCancelTests(TransactionTestCase):
    """A cancel request must commit while the import transaction is still open."""

    reset_sequences = True

    def setUp(self):
        master = ReconVerticalMaster.objects.create(code="MHPL", name="MHPL")
        ReconVerticalGstin.objects.create(
            vertical=master, state="GJ", gstin="24AAHCM1404G1ZZ")
        self.user = get_user_model().objects.create_user("mid-save", "mid-save@merillife.com")
        self.user.groups.add(Group.objects.get_or_create(name=roles.ADMIN)[0])
        ReconUserAccess.objects.create(user=self.user, can_view=True, can_upload=True)
        ReconUserVertical.objects.create(user=self.user, vertical=master)
        self.job = ReconImportJob.objects.create(
            kind=ReconImportJob.KIND_IMPORT,
            state=ReconImportJob.STATE_RUNNING,
            created_by=self.user,
            vertical_name="MHPL",
            vertical_codes=["MHPL"],
            summary={},
        )

    def test_cancel_during_save_is_observed_and_rolls_back_every_record(self):
        rows = [{
            "EntityName": "MHPL_GJ",
            "EntityGstin": "24AAHCM1404G1ZZ",
            "DocumentNumber": f"CANCEL-{number}",
            "DocumentType": "Invoice",
            "ReasonRemark": "All Field Ok",
            "Health": "ok",
        } for number in range(8)]
        first_chunk_saved = threading.Event()
        cancel_committed = threading.Event()
        outcome = {}
        real_progress = importer._progress

        def pause_after_first_chunk(job, done, total, phase):
            real_progress(job, done, total, phase)
            if phase.startswith("Saving documents") and not first_chunk_saved.is_set():
                first_chunk_saved.set()
                if not cancel_committed.wait(10):
                    raise AssertionError("cancel request did not commit while the import was saving")

        def run_import():
            close_old_connections()
            try:
                with patch.object(importer, "CHUNK_ROWS", 2), \
                        patch.object(importer, "_progress", side_effect=pause_after_first_chunk):
                    importer._upsert_all(
                        self.job, rows, self.user.username, "cancel.xlsx", timezone.now())
            except Exception as exc:  # recorded for the assertion in the test thread
                outcome["exception"] = exc
            finally:
                close_old_connections()

        worker = threading.Thread(target=run_import, name="recon-mid-save-cancel")
        worker.start()
        self.assertTrue(first_chunk_saved.wait(10), "the import never reached its first saved chunk")
        updated = ReconImportJob.objects.filter(pk=self.job.pk).update(cancel_requested=True)
        self.assertEqual(updated, 1, "the cancel request could not update the job row")
        cancel_committed.set()
        worker.join(15)
        self.assertFalse(worker.is_alive(), "the import did not stop after cancellation")
        self.assertIsInstance(outcome.get("exception"), importer._Cancelled)
        self.assertFalse(ReconRecord.objects.filter(DocumentNumber__startswith="CANCEL-").exists())
