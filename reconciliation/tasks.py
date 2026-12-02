"""
Celery tasks for reconciliation jobs: read / import / re-run, and exports.

Started by reconciliation/jobs.py through core/background.dispatch, which
queues them only when a worker answers — otherwise the same functions run on
a thread in the web process.

Each task is idempotent: the runner claims the job row before working on it
(jobs.claim), so a second delivery of the same job id does nothing. Job state
lives in the job row, never only in a Celery result. When a task ends it hands
its slot on (jobs.dispatch), so the next queued job starts.

The hard time limit matches ``RECON_JOB_TIMEOUT_MINUTES``, the age at which a
job is reported as failed (jobs.recover_orphans), so a job can never still be
writing after the person was told it stopped. The soft limit a minute earlier
lets the runner record the failure itself. Never retried automatically: a
failed import rolled back, and running it again is the person's decision.
"""
from celery import shared_task
from django.conf import settings

_LIMIT = settings.RECON_JOB_TIMEOUT_MINUTES * 60
_OPTIONS = dict(time_limit=_LIMIT, soft_time_limit=max(60, _LIMIT - 60),
                acks_late=False, max_retries=0)


@shared_task(name="reconciliation.run_job", **_OPTIONS)
def run_job_task(job_id):
    from . import jobs
    from .importer import run_job

    try:
        run_job(job_id)
    finally:
        jobs.dispatch()


@shared_task(name="reconciliation.run_export", **_OPTIONS)
def run_export_task(job_id):
    from . import jobs
    from .export_jobs import run_export

    try:
        run_export(job_id)
    finally:
        jobs.dispatch()
