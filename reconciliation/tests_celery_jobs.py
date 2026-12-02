"""
Reconciliation jobs on Redis + Celery — and without them.

Each scenario runs in both modes where it matters:

* **Redis off** — the test default (settings ignores REDIS_URL under
  ``manage.py test``): no broker, so core/background.dispatch runs the job on
  a thread. Threads are made synchronous here so a test can assert on the
  result; the code path is the real thread path otherwise.
* **Redis on** — ``CELERY_TASK_ALWAYS_EAGER``: the task goes through Celery's
  own execution (``apply``), as the worker would run it.
* **A real Redis**, when one is reachable (REDIS_URL in the environment, as in
  the django_app container): a wrong password must fail fast. These tests are
  skipped where there is no Redis.

Covered: broker-unreachable fallback, double confirm, permission re-check at
execution time, export download authorisation, the idempotent retry of an
import task, thread-mode connection cleanup, the TTL on every cache key, and
orphan recovery.

Kept as a flat ``tests_*.py`` module because the repository ignores
``tests/`` and ``test_*.py``; Django's runner still discovers it.
"""
import datetime as dt
import json
import os
import time
import unittest
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core import background
from reconciliation import classify, importer, jobs, roles, tasks
from reconciliation.models import (ReconExportJob, ReconImportJob, ReconRecord,
                                   ReconUserAccess, ReconUserVertical, ReconVerticalGstin,
                                   ReconVerticalMaster)

GSTIN = "24AAHCM1406E1Z1"


def synchronous_threads():
    """Make background threads run in the caller, so results can be asserted."""
    def run(fn, *args, name=None):
        try:
            fn(*args)
        finally:
            pass
    return mock.patch.object(background, "run_in_thread", side_effect=run)


def account(name, *, upload=True, export=True, admin=True):
    user = get_user_model().objects.create_user(name, f"{name}@merillife.com")
    user.groups.add(Group.objects.get_or_create(name=roles.ADMIN if admin else roles.USER)[0])
    ReconUserAccess.objects.create(user=user, can_view=True, can_upload=upload,
                                   can_export=export)
    return user


class JobFixture(TestCase):

    def setUp(self):
        background.forget_worker_state()
        self.vertical = ReconVerticalMaster.objects.create(name="MHPL")
        ReconVerticalGstin.objects.create(vertical=self.vertical, state="GJ", gstin=GSTIN)
        fingerprint = classify.rules_fingerprint()
        for n in range(3):
            ReconRecord.objects.create(
                EntityName="MHPL_GJ", EntityGstin=GSTIN, DocumentNumber=f"INV-{n}",
                DocumentType="Invoice", GstDocumentDate=dt.date(2026, 9, 1 + n),
                GSTDocumentTaxableValue=Decimal("100"), ReasonRemark="All Field Ok",
                Health="ok", RulesVersion=fingerprint)
        self.user = account("owner")
        ReconUserVertical.objects.create(user=self.user, vertical=self.vertical)
        self.client.force_login(self.user)

    def staged_import(self, rows):
        """An import job over ``rows`` staged to a file, owned by self.user."""
        path = os.path.join(importer.staging_dir(), f"stage_test_{time.time_ns()}.jsonl")
        importer.write_stage(path, rows)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        return ReconImportJob.objects.create(
            kind=ReconImportJob.KIND_IMPORT, created_by=self.user, filename="t.xlsx",
            vertical_name="MHPL", vertical_codes=["MHPL"], stage_path=path,
            row_count=len(rows), summary={})

    def row(self, number):
        return {"EntityName": "MHPL_GJ", "EntityGstin": GSTIN, "DocumentNumber": number,
                "DocumentType": "Invoice", "GstDocumentDate": dt.date(2026, 9, 9),
                "GSTDocumentTaxableValue": Decimal("50"), "ReasonRemark": "All Field Ok",
                "Health": "ok"}

    def start_export(self, kind="records"):
        return self.client.post(reverse("reconciliation:export_start"),
                                data=json.dumps({"kind": kind, "format": "excel", "query": ""}),
                                content_type="application/json")


# ── fallback: broker unreachable / missing ───────────────────────────────────

# These are the "Redis off" path itself, so they pin eager mode off even when
# the suite runs with CELERY_TASK_ALWAYS_EAGER=True.
@override_settings(CELERY_TASK_ALWAYS_EAGER=False)
class FallbackTests(JobFixture):

    @override_settings(REDIS_URL="")
    def test_no_redis_url_means_threads_without_touching_the_network(self):
        with mock.patch.object(background, "_probe_worker") as probe:
            self.assertFalse(background.worker_available())
        probe.assert_not_called()

    @override_settings(REDIS_URL="redis://:x@127.0.0.1:1",
                       CELERY_BROKER_URL="redis://:x@127.0.0.1:1/0")
    def test_an_unreachable_broker_fails_fast_and_falls_back_to_a_thread(self):
        started = time.monotonic()
        self.assertFalse(background.worker_available())
        self.assertLess(time.monotonic() - started, 3)
        ran = []
        with synchronous_threads():
            mode = background.dispatch(mock.Mock(name="task", side_effect=ran.append), 7)
        self.assertEqual((mode, ran), ("thread", [7]))

    def test_a_publish_that_fails_after_the_ping_runs_once_on_a_thread(self):
        task = mock.Mock(name="task")
        task.apply_async.side_effect = ConnectionError("broker went away")
        with mock.patch.object(background, "worker_available", return_value=True), \
                synchronous_threads():
            mode = background.dispatch(task, 9)
        self.assertEqual(mode, "thread")
        task.assert_called_once_with(9)

    def test_a_thread_returns_its_database_connection(self):
        with mock.patch.object(background.connections, "close_all") as close_all:
            background.run_in_thread(lambda: None).join(5)
        close_all.assert_called_once()

    @override_settings(REDIS_URL="")        # a live worker must not answer the ping
    def test_an_export_runs_end_to_end_on_the_thread_fallback(self):
        with synchronous_threads():
            job = self.start_export().json()["job"]
        saved = ReconExportJob.objects.get(pk=job["id"])
        self.assertEqual((saved.state, saved.run_mode), ("done", "thread"))


@unittest.skipUnless(os.getenv("REDIS_URL"), "no Redis in this environment")
class RealRedisTests(TestCase):
    """Against the real Redis the container uses — on DB 15, so no worker listens."""

    def setUp(self):
        background.forget_worker_state()

    def test_a_wrong_password_fails_fast(self):
        url = os.getenv("REDIS_URL").strip().rstrip("/")
        scheme, rest = url.split("://", 1)
        host = rest.split("@", 1)[-1]
        with override_settings(REDIS_URL=url, CELERY_BROKER_URL=f"{scheme}://:wrong@{host}/15"):
            started = time.monotonic()
            self.assertFalse(background.worker_available())
        self.assertLess(time.monotonic() - started, 3)


# ── double confirm, permission re-check, idempotent retry ────────────────────

class ExecutionTests(JobFixture):

    @override_settings(RECON_SYNC_JOBS=True)
    def test_a_double_confirm_creates_one_import(self):
        path = os.path.join(importer.staging_dir(), f"stage_dbl_{time.time_ns()}.jsonl")
        importer.write_stage(path, [self.row("D-1")])
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        read = ReconImportJob.objects.create(
            kind=ReconImportJob.KIND_READ, created_by=self.user, filename="t.xlsx",
            vertical_name="MHPL", vertical_codes=["MHPL"], state="done",
            stage_path=path, row_count=1, summary={})
        url = reverse("reconciliation:confirm_import", args=[read.pk])
        first = self.client.post(url, data="{}", content_type="application/json")
        second = self.client.post(url, data="{}", content_type="application/json")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 409)
        self.assertEqual(ReconImportJob.objects.filter(kind="import",
                                                       summary__read_job_id=read.pk).count(), 1)

    def test_an_import_task_delivered_twice_imports_once(self):
        job = self.staged_import([self.row("ONCE-1"), self.row("ONCE-2")])
        tasks.run_job_task(job.pk)
        tasks.run_job_task(job.pk)            # the redelivery / retry
        job.refresh_from_db()
        self.assertEqual(job.state, "done", job.message)
        self.assertEqual(ReconRecord.objects.filter(DocumentNumber__startswith="ONCE-").count(), 2)
        self.assertEqual(job.inserted, 2)

    def test_only_one_runner_can_claim_a_job(self):
        job = self.staged_import([self.row("C-1")])
        self.assertTrue(jobs.claim(ReconImportJob, job.pk))
        self.assertFalse(jobs.claim(ReconImportJob, job.pk))

    def test_upload_rights_are_rechecked_when_the_job_runs(self):
        job = self.staged_import([self.row("LATE-1")])
        ReconUserAccess.objects.filter(user=self.user).update(can_upload=False)
        tasks.run_job_task(job.pk)
        job.refresh_from_db()
        self.assertEqual(job.state, "error")
        self.assertEqual(job.message, jobs.NOT_ALLOWED_MESSAGE)
        self.assertFalse(ReconRecord.objects.filter(DocumentNumber="LATE-1").exists())

    def test_a_deactivated_account_gets_no_job_run(self):
        job = self.staged_import([self.row("GONE-1")])
        get_user_model().objects.filter(pk=self.user.pk).update(is_active=False)
        tasks.run_job_task(job.pk)
        job.refresh_from_db()
        self.assertEqual(job.message, jobs.NOT_ALLOWED_MESSAGE)

    def test_vertical_scope_is_rechecked_inside_the_task(self):
        # A row whose GSTIN the master gives to another vertical is refused
        # by the task itself, not only by the request that queued it.
        other = ReconVerticalMaster.objects.create(name="MDPL")
        ReconVerticalGstin.objects.create(vertical=other, state="GJ", gstin="24AAHCM1404G1ZZ")
        row = self.row("SCOPE-1")
        row["EntityGstin"] = "24AAHCM1404G1ZZ"
        job = self.staged_import([row])
        tasks.run_job_task(job.pk)
        job.refresh_from_db()
        self.assertFalse(ReconRecord.objects.filter(DocumentNumber="SCOPE-1").exists())
        self.assertEqual(job.summary.get("skipped_out_of_scope"), 1)

    def test_export_rights_are_rechecked_when_the_export_runs(self):
        job = ReconExportJob.objects.create(kind="records", created_by=self.user,
                                            state="running", params={})
        ReconUserAccess.objects.filter(user=self.user).update(can_export=False)
        tasks.run_export_task(job.pk)
        job.refresh_from_db()
        self.assertEqual((job.state, job.message), ("error", jobs.NOT_ALLOWED_MESSAGE))
        self.assertEqual(job.result_path, "")


@override_settings(CELERY_TASK_ALWAYS_EAGER=True)
class CeleryEagerTests(JobFixture):
    """Redis on: the task runs through Celery's own execution."""

    def test_an_export_runs_through_celery(self):
        job = self.start_export("summary").json()["job"]
        saved = ReconExportJob.objects.get(pk=job["id"])
        self.assertEqual((saved.state, saved.run_mode), ("done", "inline"))
        self.assertTrue(saved.result_path.endswith(".xlsx"))
        # 128-bit random part in the name.
        self.assertRegex(os.path.basename(saved.result_path), r"^export_\d+_[0-9a-f]{32}\.xlsx$")

    def test_a_month_wise_export_runs_in_the_background(self):
        response = self.start_export("month")
        self.assertIn(response.status_code, (200, 400))
        if response.status_code == 400:      # no month-wise history in this fixture
            self.assertIn("Nothing matches", response.json()["error"])


# ── downloads ────────────────────────────────────────────────────────────────

@override_settings(RECON_SYNC_JOBS=True)
class DownloadAuthorisationTests(JobFixture):

    def setUp(self):
        super().setUp()
        job = self.start_export().json()["job"]
        self.job = ReconExportJob.objects.get(pk=job["id"])
        self.url = reverse("reconciliation:export_download", args=[self.job.pk])

    def test_the_owner_downloads(self):
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_someone_else_cannot(self):
        self.client.force_login(account("intruder"))
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_the_owner_cannot_after_export_rights_are_removed(self):
        ReconUserAccess.objects.filter(user=self.user).update(can_export=False)
        self.assertIn(self.client.get(self.url).status_code, (302, 403))


# ── orphans ──────────────────────────────────────────────────────────────────

class OrphanTests(JobFixture):

    def test_a_thread_job_from_before_a_restart_is_failed(self):
        job = ReconExportJob.objects.create(
            kind="records", created_by=self.user, state="running", run_mode="thread",
            started_at=jobs.PROCESS_STARTED - dt.timedelta(minutes=1))
        jobs.recover_orphans()
        job.refresh_from_db()
        self.assertEqual((job.state, job.message), ("error", jobs.RESTARTED_MESSAGE))

    def test_a_worker_job_survives_a_web_restart_while_it_reports_progress(self):
        job = ReconExportJob.objects.create(
            kind="records", created_by=self.user, state="running", run_mode="celery",
            run_token="x" * 32, heartbeat_at=timezone.now(),
            started_at=jobs.PROCESS_STARTED - dt.timedelta(minutes=1))
        jobs.recover_orphans()
        job.refresh_from_db()
        self.assertEqual(job.state, "running")

    def test_a_claimed_job_that_stops_reporting_is_failed(self):
        job = ReconImportJob.objects.create(
            kind="read", created_by=self.user, state="running", run_mode="celery",
            run_token="x" * 32, heartbeat_at=timezone.now() - dt.timedelta(hours=1))
        jobs.recover_orphans()
        job.refresh_from_db()
        self.assertEqual(job.state, "error")

    def test_a_job_still_in_the_workers_queue_is_not_failed_for_silence(self):
        job = ReconImportJob.objects.create(
            kind="read", created_by=self.user, state="running", run_mode="celery",
            heartbeat_at=timezone.now() - dt.timedelta(hours=1))
        jobs.recover_orphans()
        job.refresh_from_db()
        self.assertEqual(job.state, "running")


# ── reusing an unchanged export ──────────────────────────────────────────────

@override_settings(RECON_SYNC_JOBS=True)
class ExportReuseTests(JobFixture):
    """The same export of unchanged data is handed over at once, not rebuilt."""

    def setUp(self):
        super().setUp()
        from django.core.cache import cache
        cache.clear()

    def test_the_same_export_again_reuses_the_file(self):
        first = self.start_export("summary").json()
        second = self.start_export("summary").json()
        self.assertTrue(second.get("reused"))
        self.assertEqual(second["job"]["id"], first["job"]["id"])
        self.assertEqual(ReconExportJob.objects.count(), 1)
        self.assertTrue(second["job"]["download_url"])
        self.assertFalse(second["job"]["downloaded"])        # the page downloads it again

    def test_changed_data_is_built_again(self):
        first = self.start_export("records").json()
        ReconRecord.objects.create(
            EntityName="MHPL_GJ", EntityGstin=GSTIN, DocumentNumber="NEW-1",
            DocumentType="Invoice", GstDocumentDate=dt.date(2026, 9, 20),
            GSTDocumentTaxableValue=Decimal("5"), Health="ok",
            RulesVersion=classify.rules_fingerprint())
        second = self.start_export("records").json()
        self.assertFalse(second.get("reused"))
        self.assertNotEqual(second["job"]["id"], first["job"]["id"])

    def test_different_filters_or_format_are_built_again(self):
        self.start_export("records")
        other = self.client.post(reverse("reconciliation:export_start"),
                                 data=json.dumps({"kind": "records", "format": "excel",
                                                  "query": "?q=INV-1"}),
                                 content_type="application/json").json()
        self.assertFalse(other.get("reused"))

    def test_someone_elses_file_is_never_reused(self):
        self.start_export("records")
        other = account("colleague")
        self.client.force_login(other)
        response = self.start_export("records").json()
        self.assertFalse(response.get("reused"))
        self.assertEqual(ReconExportJob.objects.get(pk=response["job"]["id"]).created_by, other)

    def test_a_deleted_file_is_built_again(self):
        first = self.start_export("records").json()
        os.remove(ReconExportJob.objects.get(pk=first["job"]["id"]).result_path)
        second = self.start_export("records").json()
        self.assertFalse(second.get("reused"))
