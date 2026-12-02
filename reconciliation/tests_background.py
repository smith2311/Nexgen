"""
Reconciliation jobs on the Celery worker
─────────────────────────────────────────────────────────────────────────────
1. ``start_job`` goes through core/background.dispatch — Celery when a worker
   answers, a thread otherwise, inline under RECON_SYNC_JOBS.
2. A rule saved in one process reaches another process's cached ruleset
   through the shared token, without that process seeing the save signal.
3. A job its runner abandoned (restart, deploy) is reported as failed once it
   is older than RECON_JOB_TIMEOUT_MINUTES, and is never started after that.
"""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import classify, importer, jobs, roles
from .models import ReconImportJob, ReconReasonRule
from .tasks import run_job_task


def _segment():
    return ReconReasonRule._meta.get_field("segment").choices[0][0]


def _reset_rules_cache():
    classify._REASON_RULES_CACHE = None
    classify._REASON_RULES_TOKEN = None
    classify._TOKEN_CHECKED_AT = 0.0


class StartJobTests(TestCase):
    def test_start_job_hands_the_id_to_the_dispatcher(self):
        job = ReconImportJob.objects.create(kind=ReconImportJob.KIND_RERUN)
        with mock.patch("core.background.dispatch") as dispatch, \
                override_settings(RECON_SYNC_JOBS=False):
            importer.start_job(job)
        dispatch.assert_called_once_with(run_job_task, job.pk, sync=False)

    def test_sync_setting_is_passed_through(self):
        job = ReconImportJob.objects.create(kind=ReconImportJob.KIND_RERUN)
        with mock.patch("core.background.dispatch") as dispatch, \
                override_settings(RECON_SYNC_JOBS=True):
            importer.start_job(job)
        self.assertIs(dispatch.call_args.kwargs["sync"], True)


class SharedRulesTokenTests(TestCase):
    def setUp(self):
        cache.clear()
        _reset_rules_cache()
        self.addCleanup(_reset_rules_cache)
        self.rule = ReconReasonRule.objects.create(name="first", priority=10, segment=_segment())

    def _name(self):
        """Our rule's name as the cached ruleset has it (migrations seed others)."""
        return {r.pk: r.name for r in classify._load_reason_rules()}[self.rule.pk]

    def test_a_save_in_another_process_is_picked_up(self):
        self.assertEqual(self._name(), "first")

        # "Another process" edits the rule: a queryset update fires no signal
        # here, so only the shared token can tell this process about it.
        ReconReasonRule.objects.filter(pk=self.rule.pk).update(name="renamed")
        cache.set(classify._REASON_RULES_TOKEN_KEY, "from-the-other-process", None)

        later = classify._TOKEN_CHECKED_AT + classify._TOKEN_CHECK_SECONDS + 1
        with mock.patch.object(classify.time, "monotonic", return_value=later):
            self.assertEqual(self._name(), "renamed")

    def test_an_unchanged_token_keeps_the_cached_rules(self):
        self.assertEqual(self._name(), "first")
        ReconReasonRule.objects.filter(pk=self.rule.pk).update(name="renamed")

        later = classify._TOKEN_CHECKED_AT + classify._TOKEN_CHECK_SECONDS + 1
        with mock.patch.object(classify.time, "monotonic", return_value=later):
            self.assertEqual(self._name(), "first")

    def test_saving_a_rule_publishes_a_new_token(self):
        before = cache.get(classify._REASON_RULES_TOKEN_KEY)
        self.rule.name = "edited"
        self.rule.save()
        after = cache.get(classify._REASON_RULES_TOKEN_KEY)
        self.assertIsNotNone(after)
        self.assertNotEqual(before, after)


@override_settings(RECON_JOB_TIMEOUT_MINUTES=60)
class StaleJobTests(TestCase):
    def _job(self, state, age_minutes):
        job = ReconImportJob.objects.create(kind=ReconImportJob.KIND_READ, state=state)
        ReconImportJob.objects.filter(pk=job.pk).update(
            created_at=timezone.now() - timedelta(minutes=age_minutes))
        job.refresh_from_db()
        return job

    def test_an_abandoned_running_job_is_failed(self):
        job = importer.expire_if_stale(self._job(ReconImportJob.STATE_RUNNING, 61))
        self.assertEqual(job.state, ReconImportJob.STATE_ERROR)
        self.assertEqual(job.message, importer.STALE_JOB_MESSAGE)
        self.assertIsNotNone(job.finished_at)

    def test_a_young_running_job_is_left_alone(self):
        job = importer.expire_if_stale(self._job(ReconImportJob.STATE_RUNNING, 30))
        self.assertEqual(job.state, ReconImportJob.STATE_RUNNING)

    def test_a_finished_job_is_never_rewritten(self):
        job = importer.expire_if_stale(self._job(ReconImportJob.STATE_DONE, 600))
        self.assertEqual(job.state, ReconImportJob.STATE_DONE)

    def test_an_expired_job_is_not_started_later_from_the_queue(self):
        job = importer.expire_if_stale(self._job(ReconImportJob.STATE_QUEUED, 61))
        with mock.patch.object(importer, "_run_read") as run_read:
            importer.run_job(job.pk)
        run_read.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.message, importer.STALE_JOB_MESSAGE)

    def test_polling_reports_the_abandoned_job_as_failed(self):
        group, _ = Group.objects.get_or_create(name=roles.USER)
        user = User.objects.create_user("recon.poller", "recon.poller@merillife.com")
        user.groups.add(group)
        self.client.force_login(user)

        job = self._job(ReconImportJob.STATE_RUNNING, 61)
        ReconImportJob.objects.filter(pk=job.pk).update(created_by=user)

        response = self.client.get(reverse("reconciliation:job_status", args=[job.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["job"]["state"], ReconImportJob.STATE_ERROR)


class QueuedJobPollingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("recon.queue", "recon.queue@merillife.com")
        self.user.groups.add(Group.objects.get_or_create(name=roles.USER)[0])
        self.client.force_login(self.user)

    def test_job_status_starts_a_queued_job_when_a_slot_is_free(self):
        job = ReconImportJob.objects.create(
            kind=ReconImportJob.KIND_READ,
            state=ReconImportJob.STATE_QUEUED,
            created_by=self.user,
        )
        launched = []
        with mock.patch.object(jobs, "MAX_RUNNING", 1), \
                mock.patch.object(jobs, "_launch", side_effect=lambda queued: launched.append(queued.pk)):
            response = self.client.get(reverse("reconciliation:job_status", args=[job.pk]))
        job.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["job"]["state"], ReconImportJob.STATE_RUNNING)
        self.assertEqual(job.state, ReconImportJob.STATE_RUNNING)
        self.assertEqual(launched, [job.pk])
