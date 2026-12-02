"""
reconciliation/export_jobs.py — exports built in the background.
=============================================================================
An export is planned in the request and built in a job slot (jobs.py):

* :func:`plan_for` does everything that must answer *now* — permission-free
  checks the person can act on (nothing matches, rules are stale, too many
  rows for a PDF) — and returns a :class:`Plan` that knows how to write the
  file. It runs again inside the job, against the same saved filters, so a
  file is never built from a stale decision.
* :func:`run_export` writes the file to disk while reporting "X of Y rows",
  then the page fetches it with :func:`views.export_download`.

The exports themselves are unchanged — ``exports.py`` and ``pdf_exports.py``
— and they already stream rows to disk, so memory stays flat. What moves is
*where* they run: no longer inside a request a proxy can cut off after a
minute, and never more than ``jobs.MAX_RUNNING`` of them at once.

The synchronous download URLs still exist for small selections (up to
``SYNC_ROW_LIMIT`` rows) and go through the same plans.
"""
import hashlib
import json
import logging
import os
import uuid
from dataclasses import dataclass, field
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.db.models import Count, Max
from django.http import QueryDict
from django.utils import timezone

from . import activity, exports, filters, pivot, roles
from .classify import rules_fingerprint, stale_count
from .models import ReconExportJob

logger = logging.getLogger(__name__)

#: Above this many rows the plain download URLs refuse and point at the
#: background export instead — the page's Export button always uses it.
SYNC_ROW_LIMIT = 5_000

#: The most documents one PDF may hold (ReportLab lays out pages in memory).
PDF_ROW_LIMIT = 5_000

#: Progress is written to the database every this many rows.
PROGRESS_EVERY = 1000

#: A built file is kept this long after it is first downloaded (so a failed
#: download can be retried), and at most this long after it was built.
KEEP_AFTER_DOWNLOAD = timedelta(hours=1)
KEEP_AT_MOST = timedelta(hours=24)

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PDF = "application/pdf"

KINDS = {
    ReconExportJob.KIND_RECORDS: activity.EXPORT_RECORDS,
    ReconExportJob.KIND_SUMMARY: activity.EXPORT_SUMMARY,
    ReconExportJob.KIND_TRACE: activity.EXPORT_TRACE,
    ReconExportJob.KIND_MONTH_UPLOADS: activity.EXPORT_MONTH_UPLOADS,
}


class PlanError(Exception):
    """The export cannot be produced. ``str()`` is for the person; ``status``
    is the HTTP status the synchronous endpoints answer with."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class _Cancelled(Exception):
    pass


@dataclass
class Plan:
    kind: str
    fmt: str
    rows: int
    units: int                      # progress total: rows x sheets walked
    filename: str
    write: object                   # write(binary_file) -> None
    activity_action: str
    activity_meta: dict = field(default_factory=dict)
    queryset: object = None         # what the file is built from (reuse_key)

    @property
    def content_type(self):
        return PDF if self.fmt == ReconExportJob.FORMAT_PDF else XLSX


def _stamp():
    return timezone.localtime().strftime("%Y%m%d_%H%M%S")


def to_query(params):
    """A QueryDict from a saved ``{key: [values]}`` dict (or a QueryDict)."""
    if isinstance(params, QueryDict):
        return params
    query = QueryDict(mutable=True)
    for key, values in (params or {}).items():
        query.setlist(key, values if isinstance(values, list) else [values])
    return query


def params_of(query):
    """A QueryDict as a JSON-able ``{key: [values]}`` dict."""
    return {key: query.getlist(key) for key in query.keys()}


def _pdf_refusal(count):
    if count > PDF_ROW_LIMIT:
        raise PlanError(
            f"A PDF can hold up to {PDF_ROW_LIMIT:,} documents; this selection has "
            f"{count:,}. Narrow it with the vertical or location above, or with the "
            "page filters — or choose Excel, which has no limit.")


def plan_for(kind, user, params, fmt=None):
    """The :class:`Plan` for an export, or :class:`PlanError` saying why not."""
    query = to_query(params)
    fmt = fmt or query.get("format") or ReconExportJob.FORMAT_EXCEL
    if fmt not in (ReconExportJob.FORMAT_EXCEL, ReconExportJob.FORMAT_PDF):
        raise PlanError("Choose Excel or PDF.")
    if kind == ReconExportJob.KIND_RECORDS:
        return _plan_records(user, query, fmt)
    if kind == ReconExportJob.KIND_SUMMARY:
        return _plan_summary(user, query, fmt)
    if kind == ReconExportJob.KIND_TRACE:
        return _plan_trace(user, query)
    if kind == ReconExportJob.KIND_MONTH_UPLOADS:
        return _plan_month_uploads(user, query)
    raise PlanError("Unknown export.")


def _plan_records(user, query, fmt):
    queryset, _ = filters.filtered_records(query, user=user)
    queryset = filters.export_scope(queryset, query)
    queryset, _, _ = filters.order_records(queryset, query.get("sort"), query.get("dir"))
    count = queryset.count()
    if not count:
        raise PlanError("Nothing matches the current filters.")
    meta = {"rows": count, "filters": filters.FilterSpec(query).describe()}
    if fmt == ReconExportJob.FORMAT_PDF:
        _pdf_refusal(count)

        def write(handle):
            from .pdf_exports import report
            handle.write(report(queryset))
        return Plan("records", fmt, count, count, f"GST_Reconciliation_{_stamp()}.pdf",
                    write, activity.EXPORT_RECORDS, meta, queryset)

    def write(handle):
        exports.records_workbook(queryset).save(handle)
    return Plan("records", fmt, count, count, f"GST_Reconciliation_{_stamp()}.xlsx",
                write, activity.EXPORT_RECORDS, meta, queryset)


def _plan_summary(user, query, fmt):
    queryset, _ = filters.filtered_records(query, user=user)
    queryset = filters.export_scope(queryset, query)
    queryset = queryset.filter(IsDeleted=False)
    is_admin = roles.is_admin(user)

    # The stale-rules guard. Fail closed — the business team should never
    # receive a filing summary built from mixed-rule verdicts without being
    # told. ``allow_stale=1`` goes through, and the file says so.
    stale = stale_count(queryset)
    allow_stale = query.get("allow_stale") == "1"
    if stale and not allow_stale:
        raise PlanError(
            f"{stale:,} record(s) in this view were classified under older "
            "rules. Re-run the rules, or add ?allow_stale=1 to export anyway.",
            status=409)
    count = queryset.count()
    if not count:
        raise PlanError("Nothing to export yet.")
    ordered = queryset.order_by("EntityGstin", "DocumentNumber", "id")
    sheets = exports.ADMIN_SHEETS if is_admin else exports.USER_SHEETS
    meta = {"rows": count, "sheets": list(sheets), "role": roles.role_of(user) or "",
            "filters": filters.FilterSpec(query).describe()}
    stale_shown = stale if allow_stale else 0
    if fmt == ReconExportJob.FORMAT_PDF:
        _pdf_refusal(count)

        def write(handle):
            from .pdf_exports import report
            handle.write(report(ordered, summary=True, include_admin=is_admin,
                                stale_count=stale_shown))
        return Plan("summary", fmt, count, count, f"GST_Filing_Summary_{_stamp()}.pdf",
                    write, activity.EXPORT_SUMMARY, meta, queryset)

    def write(handle):
        # The pivot is only built for the role that receives it.
        rows = pivot.build_pivot(queryset) if is_admin else []
        letterheads = pivot.letterheads(queryset) if is_admin else {}
        exports.filing_summary_workbook(
            rows, letterheads, ordered, include_admin_sheets=is_admin,
            stale_count=stale_shown).save(handle)
    # Data + Validation for everyone, + Errors for an Admin: rows walked.
    passes = 3 if is_admin else 2
    return Plan("summary", fmt, count, count * passes, f"GST_Filing_Summary_{_stamp()}.xlsx",
                write, activity.EXPORT_SUMMARY, meta, queryset)


def _plan_trace(user, query):
    queryset, _ = filters.filtered_records(query, user=user)
    queryset = queryset.filter(IsDeleted=False).select_related("ReconciledByJob")
    count = queryset.count()
    if not count:
        raise PlanError("Nothing to export yet.")

    def write(handle):
        exports.classification_trace_workbook(queryset).save(handle)
    return Plan("trace", ReconExportJob.FORMAT_EXCEL, count, count,
                f"GST_Classification_Trace_{_stamp()}.xlsx", write,
                activity.EXPORT_TRACE, {"rows": count}, queryset)


def _plan_month_uploads(user, query):
    """The immutable month-wise history the upload page selected."""
    items, _ = filters.historical_upload_items(query, user)
    # Only the snapshot is written; dropping the joins keeps each batch small.
    items = items.select_related(None).only("pk", "uploaded_at", "snapshot")
    count = items.count()
    if not count:
        raise PlanError("Nothing matches the current filters.")

    def write(handle):
        exports.historical_upload_workbook(items).save(handle)
    return Plan("month", ReconExportJob.FORMAT_EXCEL, count, count,
                f"GST_Upload_History_{_stamp()}.xlsx", write,
                activity.EXPORT_MONTH_UPLOADS, {"rows": count}, items)


# ── reusing a file already built (Redis) ─────────────────────────────────────
#
# Building a 20,000-document workbook takes about a minute whatever runs it.
# But the same person often exports the same selection again — a second copy,
# the other tab, after closing the file. When nothing the file depends on has
# changed since it was built, the finished file is handed over at once instead
# of being built again.
#
# "Nothing changed" is decided by a fingerprint of everything the file is made
# from: the export kind, format and filters; the person (their role decides
# the sheets); the rules version; the selection's size, highest id, latest edit,
# latest upload and stale count; the GSTIN master; and PostgreSQL's own change
# counters for the reconciliation tables, which catch any write the others
# miss. The fingerprint maps to the finished job in the shared cache (Redis),
# so the web process sees what the worker built. Without Redis the cache is per
# process and a reuse simply does not happen — never a wrong file.

REUSE_SECONDS = int(KEEP_AT_MOST.total_seconds())

#: Tables whose changes can change an export. Job and activity tables are left
#: out on purpose: every export writes to them.
_DATA_TABLES = ("recon_records", "recon_run_items", "recon_monthly_runs",
                "recon_vertical_master", "recon_vertical_gstins", "recon_billing_types",
                "recon_sales_types", "recon_reason_rules")


def _table_changes():
    if connection.vendor != "postgresql":
        return None
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT COALESCE(SUM(n_tup_ins + n_tup_upd + n_tup_del), 0) "
            "FROM pg_stat_user_tables WHERE relname = ANY(%s)", [list(_DATA_TABLES)])
        return int(cursor.fetchone()[0])


def reuse_key(plan, user, query):
    """The fingerprint of ``plan``'s file, or None when it cannot be reused."""
    from .models import ReconRecord, ReconVerticalGstin

    changes = _table_changes()
    if changes is None or plan.queryset is None or user is None:
        return None
    queryset = plan.queryset.order_by()
    facts = {"n": Count("pk"), "top": Max("pk")}
    if queryset.model is ReconRecord:
        facts.update(edited=Max("UpdatedAt"), uploaded=Max("UploadedAt"))
    shape = queryset.aggregate(**facts)
    if queryset.model is ReconRecord:
        shape["stale"] = stale_count(plan.queryset)
    gstins = ReconVerticalGstin.objects.aggregate(n=Count("pk"), edited=Max("updated_at"))
    params = sorted((key, value) for key in query.keys() for value in query.getlist(key)
                    if value and key != "format")
    payload = json.dumps([plan.kind, plan.fmt, params, user.pk, roles.role_of(user),
                          rules_fingerprint(), shape, gstins, changes], default=str)
    return "recon:export:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def reusable(key, user):
    """The finished export ``key`` points to, if it is ``user``'s and still on disk."""
    if not key:
        return None
    job_id = cache.get(key)
    if not job_id:
        return None
    job = (ReconExportJob.objects.filter(pk=job_id, created_by=user,
                                         state=ReconExportJob.STATE_DONE)
           .exclude(result_path="").first())
    if job is None or not os.path.exists(job.result_path):
        return None
    return job


# ── the job ──────────────────────────────────────────────────────────────────

def export_dir():
    path = os.path.join(settings.MEDIA_ROOT, "reconciliation", "exports")
    os.makedirs(path, exist_ok=True)
    return path


def _update(job, **fields):
    fields.setdefault("heartbeat_at", timezone.now())
    ReconExportJob.objects.filter(pk=job.pk).update(**fields)


def failure_reference(job_id):
    return f"EXP-{job_id}"


def run_export(job_id):
    """Build one export to disk. Records its own success or failure.

    Idempotent (the row is claimed first — jobs.claim) and re-checks, from the
    stored user, that they may still export; the filters, the vertical scope
    and the role-based sheets are all re-derived from that user here.
    """
    from . import jobs

    job = ReconExportJob.objects.select_related("created_by").get(pk=job_id)
    if job.state not in (job.STATE_QUEUED, job.STATE_RUNNING):
        logger.info("Export job %s is %s; not running it", job_id, job.state)
        return
    if not jobs.claim(ReconExportJob, job_id):
        logger.info("Export job %s is already being run; not running it again", job_id)
        return
    if not jobs.permitted(job):
        _update(job, state=job.STATE_ERROR, phase="Failed", message=jobs.NOT_ALLOWED_MESSAGE,
                finished_at=timezone.now())
        return
    if job.cancel_requested:
        _update(job, state=job.STATE_ERROR, phase="Cancelled",
                message="Cancelled before it started.", finished_at=timezone.now())
        return
    path = ""
    try:
        _update(job, state=job.STATE_RUNNING, phase="Checking the selection…")
        plan = plan_for(job.kind, job.created_by, job.params, job.format)
        key = reuse_key(plan, job.created_by, to_query(job.params))
        _update(job, total=plan.units, rows=plan.rows, done=0,
                phase=f"Building the {'PDF' if plan.fmt == 'pdf' else 'Excel file'}…")
        extension = "pdf" if plan.fmt == job.FORMAT_PDF else "xlsx"
        # 128 random bits: the name is not the protection (the download view
        # checks the owner), but it must not be guessable either.
        path = os.path.join(export_dir(), f"export_{job.pk}_{uuid.uuid4().hex}.{extension}")
        counter = {"done": 0}

        def tick():
            counter["done"] += 1
            if counter["done"] % PROGRESS_EVERY == 0:
                done = min(counter["done"], plan.units)
                _update(job, done=done,
                        phase=f"Writing rows — {done:,} of {plan.units:,}…")
                if ReconExportJob.objects.filter(pk=job.pk, cancel_requested=True).exists():
                    raise _Cancelled

        with exports.reporting(tick), open(path, "wb") as handle:
            plan.write(handle)
        if ReconExportJob.objects.filter(pk=job.pk, cancel_requested=True).exists():
            raise _Cancelled
        activity.log(job.created_by, plan.activity_action, **plan.activity_meta)
        _update(job, state=job.STATE_DONE, phase="Ready to download", done=plan.units,
                result_path=path, filename=plan.filename, finished_at=timezone.now(),
                message=f"{plan.rows:,} document(s) exported.")
        if key:
            cache.set(key, job.pk, REUSE_SECONDS)
    except PlanError as exc:
        _remove(path)
        _update(job, state=job.STATE_ERROR, phase="Failed", message=str(exc),
                finished_at=timezone.now())
    except _Cancelled:
        _remove(path)
        _update(job, state=job.STATE_ERROR, phase="Cancelled",
                message="Export cancelled.", finished_at=timezone.now())
    except Exception:  # noqa: BLE001 — never show a traceback on screen
        _remove(path)
        reference = failure_reference(job.pk)
        logger.exception("Export job %s failed [%s]", job.pk, reference)
        _update(job, state=job.STATE_ERROR, phase="Failed", finished_at=timezone.now(),
                message=("The export could not be built. Please try again. If it keeps "
                         f"happening, quote reference {reference} to the SCM Digital "
                         "Support Team."))
    finally:
        cleanup()


def _remove(path):
    if path:
        try:
            os.remove(path)
        except OSError:
            pass


def cleanup():
    """Delete built files nobody will download any more. See also the
    ``recon_cleanup`` management command, which also clears old stages."""
    now = timezone.now()
    stale = ReconExportJob.objects.exclude(result_path="").filter(
        finished_at__lt=now - KEEP_AT_MOST) | ReconExportJob.objects.exclude(
        result_path="").filter(downloaded_at__lt=now - KEEP_AFTER_DOWNLOAD)
    for job in stale:
        _remove(job.result_path)
        ReconExportJob.objects.filter(pk=job.pk).update(result_path="")
