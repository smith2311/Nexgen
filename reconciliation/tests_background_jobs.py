"""
Background exports and the job rules: one job per person, a fixed number of
job slots with a queue, recovery of jobs whose thread died.

Kept as a flat ``tests_*.py`` module because the repository ignores
``tests/`` and ``test_*.py``; Django's runner still discovers it.
"""
import datetime as dt
import io
import json
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from reconciliation import classify, export_jobs, jobs, roles
from reconciliation.models import (ReconExportJob, ReconImportJob, ReconRecord,
                                   ReconUserAccess, ReconVerticalGstin, ReconVerticalMaster)

GSTIN = "24AAHCM1406E1Z1"


def admin(name="admin"):
    user = get_user_model().objects.create_user(name, f"{name}@merillife.com")
    user.groups.add(Group.objects.get_or_create(name=roles.ADMIN)[0])
    ReconUserAccess.objects.create(user=user, can_view=True, can_upload=True,
                                   can_export=True)
    return user


class JobsTestCase(TestCase):

    def setUp(self):
        vertical = ReconVerticalMaster.objects.create(name="MHPL")
        ReconVerticalGstin.objects.create(vertical=vertical, state="GJ", gstin=GSTIN)
        fingerprint = classify.rules_fingerprint()
        for n in range(6):
            ReconRecord.objects.create(
                EntityName="MHPL_GJ", EntityGstin=GSTIN, DocumentNumber=f"INV-{n}",
                DocumentType="Invoice", GstDocumentDate=dt.date(2026, 9, 1 + n),
                GSTDocumentTaxableValue=Decimal("100"), ReasonRemark="All Field Ok",
                Health="ok", RulesVersion=fingerprint)
        self.user = admin()
        self.client.force_login(self.user)

    def start(self, kind="records", fmt="excel", query=""):
        return self.client.post(reverse("reconciliation:export_start"),
                                data=json.dumps({"kind": kind, "format": fmt, "query": query}),
                                content_type="application/json")


@override_settings(RECON_SYNC_JOBS=True)
class BackgroundExportTests(JobsTestCase):

    def test_export_is_built_then_downloaded(self):
        for kind in ("records", "summary", "trace"):
            with self.subTest(kind=kind):
                response = self.start(kind)
                self.assertEqual(response.status_code, 200, response.content)
                job = response.json()["job"]
                status = self.client.get(reverse("reconciliation:export_status",
                                                 args=[job["id"]])).json()["job"]
                self.assertEqual(status["state"], "done", status["message"])
                self.assertEqual(status["done"], status["total"])
                download = self.client.get(status["download_url"])
                self.assertEqual(download.status_code, 200)
                book = load_workbook(io.BytesIO(b"".join(download.streaming_content)))
                self.assertTrue(book.sheetnames)
                self.assertIsNotNone(ReconExportJob.objects.get(pk=job["id"]).downloaded_at)

    def test_progress_is_reported_per_row(self):
        with patch.object(export_jobs, "PROGRESS_EVERY", 2):
            job = self.start("summary").json()["job"]
        saved = ReconExportJob.objects.get(pk=job["id"])
        # Admin: Data + Validation + Errors sheets each walk the 6 records.
        self.assertEqual((saved.rows, saved.total, saved.done), (6, 18, 18))

    def test_problems_are_reported_before_queueing(self):
        response = self.start("records", query="?q=nothing-matches-this")
        self.assertEqual(response.status_code, 400)
        self.assertIn("Nothing matches", response.json()["error"])
        self.assertFalse(ReconExportJob.objects.exists())
        with patch.object(export_jobs, "PDF_ROW_LIMIT", 3):
            response = self.start("records", fmt="pdf")
        self.assertIn("A PDF can hold up to 3", response.json()["error"])

    def test_someone_else_cannot_see_or_download_my_export(self):
        job = self.start("records").json()["job"]
        self.client.force_login(admin("other"))
        self.assertEqual(self.client.get(reverse("reconciliation:export_status",
                                                 args=[job["id"]])).status_code, 404)
        self.assertEqual(self.client.get(reverse("reconciliation:export_download",
                                                 args=[job["id"]])).status_code, 404)

    def test_small_direct_downloads_still_work_and_large_ones_are_refused(self):
        url = reverse("reconciliation:export_records")
        self.assertEqual(self.client.get(url).status_code, 200)
        with patch.object(export_jobs, "SYNC_ROW_LIMIT", 3):
            response = self.client.get(url)
        self.assertEqual(response.status_code, 409)
        self.assertIn("built in the background", response.json()["error"])


class JobRuleTests(JobsTestCase):

    def test_one_job_per_person(self):
        ReconExportJob.objects.create(kind="records", created_by=self.user,
                                      state=ReconExportJob.STATE_RUNNING,
                                      started_at=timezone.now(), heartbeat_at=timezone.now(),
                                      total=10, done=4, run_mode="celery")
        response = self.start("records")
        self.assertEqual(response.status_code, 409)
        self.assertIn("still running — 4 of 10 done", response.json()["error"])
        upload = self.client.post(reverse("reconciliation:rerun_rules"),
                                  data="{}", content_type="application/json")
        self.assertEqual(upload.status_code, 409)

    def test_jobs_beyond_the_slots_wait_in_a_queue(self):
        others = [admin(f"user{n}") for n in range(3)]
        started = []
        with patch.object(jobs, "MAX_RUNNING", 2), \
                patch.object(jobs, "_launch", side_effect=lambda job: started.append(job.pk)):
            for user in others:
                self.client.force_login(user)
                self.assertEqual(self.start("records").status_code, 200)
            states = list(ReconExportJob.objects.order_by("created_at")
                          .values_list("state", flat=True))
            self.assertEqual(states, ["running", "running", "queued"])
            queued = ReconExportJob.objects.get(state="queued")
            self.assertEqual(jobs.queue_position(queued), 0)
            status = self.client.get(reverse("reconciliation:export_status",
                                             args=[queued.pk])).json()["job"]
            self.assertEqual(status["state"], "queued")
            # The first job finishes; its hand-off starts the queued one.
            first = ReconExportJob.objects.order_by("created_at").first()
            ReconExportJob.objects.filter(pk=first.pk).update(state="done")
            jobs.dispatch()
        queued.refresh_from_db()
        self.assertEqual(queued.state, "running")
        self.assertEqual(len(started), 3)

    def test_a_job_whose_thread_died_is_failed_not_left_running(self):
        job = ReconImportJob.objects.create(
            kind="import", created_by=self.user, state=ReconImportJob.STATE_RUNNING,
            run_mode="thread", started_at=jobs.PROCESS_STARTED - dt.timedelta(minutes=1))
        stale = ReconExportJob.objects.create(
            kind="records", created_by=self.user, state=ReconExportJob.STATE_RUNNING,
            run_mode="celery", run_token="t" * 32,
            started_at=timezone.now(), heartbeat_at=timezone.now() - dt.timedelta(hours=1))
        self.assertIsNone(jobs.active_job(self.user))
        job.refresh_from_db()
        stale.refresh_from_db()
        self.assertEqual((job.state, job.phase), ("error", "Interrupted"))
        self.assertEqual(stale.state, "error")
        self.assertIn("restarted", job.message)

    def test_cancel_a_queued_export(self):
        job = ReconExportJob.objects.create(kind="records", created_by=self.user)
        response = self.client.post(reverse("reconciliation:export_cancel", args=[job.pk]),
                                    data="{}", content_type="application/json")
        self.assertEqual(response.json()["message"], "Export cancelled.")
        job.refresh_from_db()
        self.assertEqual((job.state, job.phase), ("error", "Cancelled"))

    def test_the_panel_finds_the_running_job_after_a_reload(self):
        job = ReconExportJob.objects.create(kind="summary", created_by=self.user,
                                            state="running", started_at=timezone.now(),
                                            heartbeat_at=timezone.now(), total=20, done=5,
                                            run_mode="celery")
        payload = self.client.get(reverse("reconciliation:jobs_active")).json()["job"]
        self.assertEqual((payload["id"], payload["type"], payload["done"]), (job.pk, "export", 5))

    def test_pages_carry_the_job_panel(self):
        for name in ("reconciliation:records", "reconciliation:dashboard"):
            page = self.client.get(reverse(name)).content.decode()
            self.assertIn('id="rcJobPanel"', page, name)
            self.assertIn("recon_jobs.js", page, name)
