"""
reconciliation/jobs.py — who may start a heavy job, and where and when it runs.
=============================================================================
Uploads (read and import), rule re-runs and exports are the module's heavy
work. Rules that keep them from overloading the server:

1. **One job per person.** While someone's upload or export is queued or
   running, they cannot start another; :func:`busy_message` says what is still
   running and how far it has got.
2. **A fixed number of job slots for the whole server** (``MAX_RUNNING``,
   default 2). A job that finds every slot taken waits in a queue, oldest
   first, and is started the moment a slot frees up.
3. **Each job runs once.** A job is handed to ``core.background.dispatch`` —
   the Celery worker when one answers, a thread in the web process otherwise —
   and the runner *claims* the job row (:func:`claim`) before doing any work.
   A second delivery of the same job (a publish that raised after reaching
   Redis and also fell back to a thread, a retried task) finds it claimed and
   does nothing.
4. **No job is left "running" forever.** :func:`recover_orphans` fails a job
   whose runner died — a thread job whose web process restarted, any job that
   stopped reporting progress, any job past ``RECON_JOB_TIMEOUT_MINUTES`` — so
   the person sees "please run it again" instead of a bar that never moves.
   The job row, not a Celery result, is the record of every job.

Progress reaches the page by polling those job rows (api/job/…,
api/exports/…), so it works the same whether the job runs on the worker or on
a thread: the worker writes the row, daphne reads it. No websockets.
"""
import logging
import threading
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

#: Heavy jobs allowed to run at the same time across the server.
MAX_RUNNING = getattr(settings, "RECON_MAX_RUNNING_JOBS", 2)

#: A running job that has not reported progress for this long is dead.
STALE_AFTER = timedelta(minutes=15)

#: When this process started. A *thread* job marked running that started
#: before it cannot still be running: its thread died with the old process.
#: (A worker job is judged by its heartbeat instead — the worker outlives web.)
PROCESS_STARTED = timezone.now()

_DISPATCH_LOCK = threading.Lock()

RESTARTED_MESSAGE = ("The server restarted while this job was running, so it stopped. "
                     "Nothing was saved — please run it again.")
STALE_JOB_MESSAGE = ("This job stopped without finishing — most likely the server restarted "
                     "while it ran. Please run it again.")
NOT_ALLOWED_MESSAGE = ("Your account is no longer allowed to do this, so the job did not "
                       "run. Nothing was changed.")


def _models():
    from .models import ReconExportJob, ReconImportJob
    return ReconImportJob, ReconExportJob


def _active_states():
    ReconImportJob, _ = _models()
    return (ReconImportJob.STATE_QUEUED, ReconImportJob.STATE_RUNNING)


def _timeout():
    return timedelta(minutes=settings.RECON_JOB_TIMEOUT_MINUTES)


# ── the rules ────────────────────────────────────────────────────────────────

def recover_orphans():
    """Fail jobs whose runner is gone, and jobs past the timeout."""
    now = timezone.now()
    limit = _timeout()
    for model in _models():
        active = model.objects.filter(state__in=_active_states())
        # Past the timeout — queued or running. The Celery task has the same
        # hard limit, so a job really still running is stopped at this point.
        active.filter(created_at__lt=now - limit).update(
            state=model.STATE_ERROR, phase="Failed", message=STALE_JOB_MESSAGE,
            finished_at=now)
        running = model.objects.filter(state=model.STATE_RUNNING)
        # A thread job from before this process started: its thread is gone.
        running.filter(run_mode="thread", started_at__lt=PROCESS_STARTED).update(
            state=model.STATE_ERROR, phase="Interrupted", message=RESTARTED_MESSAGE,
            finished_at=now)
        # Any job that stopped reporting progress — once a runner has claimed
        # it. A job still waiting in the worker's queue behind other apps'
        # tasks has no runner yet; only the timeout above applies to it.
        running.exclude(run_token="").filter(heartbeat_at__lt=now - STALE_AFTER).update(
            state=model.STATE_ERROR, phase="Interrupted", message=STALE_JOB_MESSAGE,
            finished_at=now)


def expire_if_stale(job):
    """Apply :func:`recover_orphans` and return ``job`` refreshed."""
    if job.state in _active_states():
        recover_orphans()
        job.refresh_from_db()
    return job


def active_job(user):
    """The person's queued or running job, or ``None``. Imports first."""
    if user is None or not getattr(user, "pk", None):
        return None
    recover_orphans()
    for model in _models():
        job = (model.objects.filter(created_by=user, state__in=_active_states())
               .order_by("created_at").first())
        if job:
            return job
    return None


def describe(job):
    """A short phrase for a job — "Your filing summary export"."""
    ReconImportJob, _ = _models()
    if isinstance(job, ReconImportJob):
        what = {"read": "upload", "import": "import", "rerun": "rule re-run"}.get(job.kind, "job")
        name = f" of {job.filename}" if job.filename else ""
        return f"Your {what}{name}"
    return f"Your {job.get_kind_display().lower()} export"


def progress_text(job):
    if job.state == job.STATE_QUEUED:
        ahead = queue_position(job)
        return f"waiting for a free slot ({ahead} ahead)" if ahead else "about to start"
    if job.total:
        return f"{job.done:,} of {job.total:,} done"
    return job.phase or "running"


def busy_message(user):
    """Why ``user`` cannot start another heavy job now, or ``None``."""
    job = active_job(user)
    if job is None:
        return None
    return (f"{describe(job)} is still running — {progress_text(job)}. "
            "Wait for it to finish, or cancel it, before starting another upload or export.")


def queue_position(job):
    """How many queued jobs, across uploads and exports, are ahead of ``job``."""
    if job.state != job.STATE_QUEUED:
        return 0
    return sum(model.objects.filter(state=model.STATE_QUEUED, created_at__lt=job.created_at)
               .count() for model in _models())


def running_count():
    return sum(model.objects.filter(state=model.STATE_RUNNING).count() for model in _models())


# ── executing a job exactly once ─────────────────────────────────────────────

def claim(model, job_id):
    """Claim ``job_id`` for this runner. False when another runner already has.

    One conditional UPDATE, so of two deliveries of the same job — on the
    worker and on a thread, or a task delivered twice — exactly one wins.
    """
    token = uuid.uuid4().hex
    return bool(model.objects.filter(pk=job_id, run_token="").update(
        run_token=token, heartbeat_at=timezone.now()))


def permitted(job):
    """Re-check, at execution time, that the job's owner may still run it.

    The decision is made from the user stored on the job row — never from
    anything the enqueue carried — and from that user's *current* access:
    an account deactivated or stripped of upload/export since the click does
    not get its job run. Jobs with no owner come from management commands.
    """
    from . import roles

    if job.created_by_id is None:
        return True
    user = job.created_by
    if user is None or not user.is_active:
        return False
    ReconImportJob, _ = _models()
    if isinstance(job, ReconImportJob):
        return roles.can_import(user)
    return roles.can_export(user)


# ── starting work ────────────────────────────────────────────────────────────

def _task_for(job):
    from .tasks import run_export_task, run_job_task

    ReconImportJob, _ = _models()
    return run_job_task if isinstance(job, ReconImportJob) else run_export_task


def submit(job):
    """Queue ``job`` (already saved as queued) and start it if a slot is free.

    Under ``RECON_SYNC_JOBS`` — tests, management commands — it runs inline.
    """
    if getattr(settings, "RECON_SYNC_JOBS", False):
        now = timezone.now()
        type(job).objects.filter(pk=job.pk).update(
            started_at=now, heartbeat_at=now, run_mode="inline")
        from core.background import dispatch as run_in_background
        run_in_background(_task_for(job), job.pk, sync=True)
        return job
    dispatch()
    return job


def _claim_slots(free):
    """Mark up to ``free`` of the oldest queued jobs running; return them."""
    queued = []
    for model in _models():
        queued.extend(model.objects.filter(state=model.STATE_QUEUED).order_by("created_at")[:free])
    queued.sort(key=lambda job: job.created_at)
    claimed = []
    now = timezone.now()
    for job in queued[:free]:
        updated = type(job).objects.filter(pk=job.pk, state=job.STATE_QUEUED).update(
            state=job.STATE_RUNNING, started_at=now, heartbeat_at=now, phase="Starting…")
        if updated:
            claimed.append(job)
    return claimed


def dispatch():
    """Start queued jobs while there are free slots. Safe to call any time,
    from any process — the slot count is taken under a database lock."""
    with _DISPATCH_LOCK:
        recover_orphans()
        with transaction.atomic():
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_advisory_xact_lock(hashtext('reconciliation:jobs'))")
            free = MAX_RUNNING - running_count()
            claimed = _claim_slots(free) if free > 0 else []
    for job in claimed:
        _launch(job)


def _launch(job):
    """Hand a slot's job to the worker, or to a thread when there is none."""
    from core.background import dispatch as run_in_background

    try:
        mode = run_in_background(_task_for(job), job.pk, sync=False)
    except Exception:  # noqa: BLE001 — never leave a claimed slot hanging
        logger.exception("Could not start %s %s", type(job).__name__, job.pk)
        type(job).objects.filter(pk=job.pk, state=job.STATE_RUNNING).update(
            state=job.STATE_ERROR, phase="Failed", finished_at=timezone.now(),
            message="The job could not be started. Please try again.")
        return
    if isinstance(mode, str):
        type(job).objects.filter(pk=job.pk).update(run_mode=mode)


def heartbeat(job):
    type(job).objects.filter(pk=job.pk).update(heartbeat_at=timezone.now())
