"""
reconciliation/importer.py — upload, stage, preview, commit.
=============================================================================
An import is two steps on purpose, and nothing is written to the database
between them:

1. **Read** — parse the workbook, type every cell, classify every row, and
   write the result to a staging file. The user sees what the file says and
   what each row was classified as, and can walk away.
2. **Confirm** — match the staged rows against what is already stored and
   write them, all inside one transaction. A failure rolls the whole batch
   back and *keeps the staging file*, so "Confirm" can simply be pressed again
   without re-reading the file.

Both steps run in the background — on the Celery worker when one is up,
otherwise on a thread in the web process (core/background.py) — and report
real counts into ``ReconImportJob``, which the page polls. The counts are
genuine progress through the actual work, not a spinner pretending.

**Matching semantics** use vendor GSTIN, document number, document type and
financial year. A portal-only follow-up can resolve one unique open invoice
across the year boundary without erasing its earlier GST values. Every upload
saves monthly run snapshots and a revision before updating a stored invoice.

A match revives a soft-deleted record. A match against a record someone pinned
by hand (``ManualReason``) leaves it alone entirely. No match inserts.

Nothing here bulk-deletes or bulk-replaces: re-uploading a file only ever
touches the documents actually in it.
"""
import datetime as dt
import json
import logging
import os
import pickle
import shutil
import tempfile
import traceback
import uuid
from contextlib import ExitStack, contextmanager
from decimal import Decimal

from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.db import DEFAULT_DB_ALIAS, connection, connections, transaction
from django.utils import timezone

from . import classify as classify_module
from . import parsing, schema
from .jobs import STALE_JOB_MESSAGE  # noqa: F401 — importer.STALE_JOB_MESSAGE, as callers use it
from .roles import vertical_code as roles_vertical_code
from .classify import (UNCLASSIFIED, classify_values, load_masters,
                       netted_einv_only_ids, rules_fingerprint)
from .models import (ReconImportJob, ReconMonthlyRun, ReconRecord,
                     ReconRecordRevision, ReconRunItem, quantize_decimal)

logger = logging.getLogger(__name__)

# A job in one of these states is still owed a result by someone.
ACTIVE_STATES = (ReconImportJob.STATE_QUEUED, ReconImportJob.STATE_RUNNING)

# How many progress updates one phase writes. Forty is enough for a bar that
# looks alive on a 10,000-row file without writing a row per record.
PROGRESS_STEPS = 40

# Batch sizes chosen against Postgres' 65,535 bound parameters per statement.
# A record carries 211 writable columns, so 150 × 211 ≈ 31,650 — comfortably
# under, with room for the audit columns.
INSERT_BATCH = 150
UPDATE_BATCH = 100

# How many document numbers to probe per lookup query.
LOOKUP_CHUNK = 2000

#: Rows matched and written per step of an import. Memory during an import is
#: about this many rows' worth, whatever the size of the file.
CHUNK_ROWS = 1000

#: How often the read step reports progress (and checks for a cancel).
READ_PROGRESS_EVERY = 1000

#: Buffer for the stage and scratch files — large, so a slow mount sees a few
#: big reads and writes rather than one per row.
IO_BUFFER = 1 << 20

AUDIT_UPDATE_FIELDS = ("CreatedBy", "SourceFile", "IsDeleted", "DeletedAt",
                       "DeletedBy", "UploadedAt")

# Any of these three source status columns reading "cancelled" (case-folded,
# the legacy "cancel" spelling included) is a hard signal from the hub that
# the row's underlying document was cancelled upstream. We soft-delete on
# import so the row still carries its evidence but no longer counts.
_CANCEL_STATUS_COLUMNS = ("GSTDocumentStatus", "EINVDocumentStatus",
                          "EWBDocumentStatus")
_CANCEL_TOKENS = ("cancelled", "cancel")
CANCELLED_ON_IMPORT = "(cancelled on import)"


def _is_cancelled_row(values):
    """True when any source status column flags the row as cancelled upstream."""
    for column in _CANCEL_STATUS_COLUMNS:
        token = values.get(column)
        if token is None:
            continue
        if str(token).strip().casefold() in _CANCEL_TOKENS:
            return True
    return False


class ImportError_(Exception):
    """Something the user needs to fix, phrased for them rather than for a log."""


# ── where files live ─────────────────────────────────────────────────────────

def _media_dir(*parts):
    path = os.path.join(settings.MEDIA_ROOT, "reconciliation", *parts)
    os.makedirs(path, exist_ok=True)
    return path


def upload_dir():
    return _media_dir("uploads")


def staging_dir():
    return _media_dir("staging")


def save_upload(uploaded_file):
    """Write the uploaded file to disk and return its path.

    Timestamped rather than overwritten: when an import turns out to have been
    wrong, the file that caused it is still there to look at.
    """
    stamp = timezone.localtime().strftime("%Y%m%d_%H%M%S")
    safe = os.path.basename(uploaded_file.name).replace("/", "_").replace("\\", "_")
    path = os.path.join(upload_dir(), f"{stamp}_{uuid.uuid4().hex[:6]}_{safe}")
    with open(path, "wb") as handle:
        for chunk in uploaded_file.chunks():
            handle.write(chunk)
    return path


# ── staging file codec ───────────────────────────────────────────────────────
#
# JSON Lines: one row per line, so a 10,000-row stage streams back in without
# holding the whole file as one parsed object. Dates and decimals go out as
# strings and are re-typed on the way in from schema.py's own type buckets —
# the same single source of truth the model's columns come from.

def _encode(value):
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return value


def _decode(column, value):
    if value is None:
        return None
    if column in schema.DATE_COLUMNS:
        return dt.date.fromisoformat(value) if isinstance(value, str) else value
    if column in schema.DECIMAL_COLUMNS or column == "MaxGap":
        return quantize_decimal(Decimal(str(value)))
    if column in schema.INT_COLUMNS:
        return int(value)
    return value


def write_stage(path, rows):
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps({k: _encode(v) for k, v in row.items()}) + "\n")


def read_stage(path, limit=None, offset=0):
    """Staged rows, re-typed. ``limit``/``offset`` page the preview without
    reading the whole file."""
    rows = []
    with open(path, encoding="utf-8") as handle:
        for index, line in enumerate(handle):
            if index < offset:
                continue
            if limit is not None and len(rows) >= limit:
                break
            raw = json.loads(line)
            rows.append({key: _decode(key, value) for key, value in raw.items()})
    return rows


def count_stage(path):
    with open(path, encoding="utf-8") as handle:
        return sum(1 for _ in handle)


# ── job running ──────────────────────────────────────────────────────────────

def _progress(job, done, total, phase):
    fields = dict(done=done, total=total, phase=phase, state=ReconImportJob.STATE_RUNNING,
                  heartbeat_at=timezone.now())
    writer = getattr(job, "_row_writer", None)
    if writer is not None:
        writer.update(**fields)
        return
    ReconImportJob.objects.filter(pk=job.pk).update(**fields)


class _JobRowWriter:
    """Writes the job row on a database connection of its own, in autocommit.

    The import saves every record inside one transaction, so that a failure or
    a cancel rolls the whole file back. Progress used to be written to the job
    row from inside that transaction, which locked the row until commit: the
    Cancel request's UPDATE of the same row then waited behind the import, the
    button hung, and by the time it got through the import had already
    committed. Progress now goes through this separate connection instead, so
    the import transaction never locks the job row; a cancel is saved at once,
    and ``_check_cancel`` (a plain read, which sees committed changes) stops
    the import at the next chunk and rolls it back.

    Progress is a display, so a failed write here is logged and ignored rather
    than allowed to fail the import.
    """

    def __init__(self, job):
        self.job_pk = job.pk
        self._conn = None

    def update(self, **fields):
        try:
            if self._conn is None:
                self._conn = connections.create_connection(DEFAULT_DB_ALIAS)
            ops = self._conn.ops
            assignments, params = [], []
            for name, value in fields.items():
                field = ReconImportJob._meta.get_field(name)
                assignments.append(f"{ops.quote_name(field.column)} = %s")
                params.append(field.get_db_prep_save(value, connection=self._conn))
            table = ops.quote_name(ReconImportJob._meta.db_table)
            key = ops.quote_name(ReconImportJob._meta.pk.column)
            with self._conn.cursor() as cursor:
                cursor.execute(f"UPDATE {table} SET {', '.join(assignments)} WHERE {key} = %s",
                               [*params, self.job_pk])
        except Exception:  # noqa: BLE001 - progress must never fail an import
            logger.warning("Could not record progress for import job %s", self.job_pk, exc_info=True)

    def close(self):
        if self._conn is not None:
            try:
                self._conn.close()
            finally:
                self._conn = None


@contextmanager
def _progress_outside_transaction(job):
    """Route ``_progress`` for ``job`` through a :class:`_JobRowWriter` while inside."""
    # SQLite serialises writers for the whole database, so a second connection
    # cannot update progress while the import transaction is open.  Keep the
    # ordinary in-transaction update for local/test SQLite databases; the
    # separate autocommit connection is for PostgreSQL, where row-level locking
    # is what allows the cancel request and progress writer to stay responsive.
    if connection.vendor == "sqlite":
        yield
        return
    writer = _JobRowWriter(job)
    job._row_writer = writer
    try:
        yield
    finally:
        job._row_writer = None
        writer.close()


def _finish(job, **fields):
    fields.setdefault("finished_at", timezone.now())
    ReconImportJob.objects.filter(pk=job.pk).update(**fields)


#: What a person sees when a job dies of something this module did not
#: anticipate. The real exception goes to the server log under the same
#: reference, so support can find it in seconds — without the screen printing a
#: database constraint, a table name and a customer's full invoice row at
#: somebody who only wanted to upload a spreadsheet.
UNEXPECTED_FAILURE = (
    "Something went wrong while processing this file, and nothing was saved. "
    "Please try again. If it keeps happening, quote reference {reference} to "
    "the SCM Digital Support Team."
)


def failure_reference(job_id):
    """The handle that ties what the user sees to what the log holds."""
    return f"IMP-{job_id}"


def _fail(job, message):
    _finish(job, state=ReconImportJob.STATE_ERROR, message=message, phase="Failed")


class _Cancelled(Exception):
    """Raised at a safe point when someone cancelled this job while it ran."""


CANCELLED_MESSAGE = "Cancelled before it finished. Nothing was imported."


def _check_cancel(job):
    """Stop here if a cancel arrived.

    Called before the import's write transaction opens and between its chunks.
    Raising inside the transaction rolls every chunk back, so a cancel never
    leaves half a file imported. A plain read: it sees a cancel committed by
    another request, and takes no lock on the job row."""
    if ReconImportJob.objects.filter(pk=job.pk, cancel_requested=True).exists():
        raise _Cancelled


def _tear_down_cancelled(job):
    """The running job discards its own stage, then records the outcome."""
    path = (ReconImportJob.objects.filter(pk=job.pk)
            .values_list("stage_path", flat=True).first()) or job.stage_path
    if path:
        try:
            os.remove(path)
        except OSError:
            pass
    _finish(job, state=ReconImportJob.STATE_ERROR, phase="Cancelled",
            message=CANCELLED_MESSAGE, stage_path="")


def run_job(job_id):
    """Run one job to completion. Safe to call directly — tests do.

    Idempotent: the job row is claimed first (jobs.claim), so a second delivery
    of the same job — the worker and a fallback thread, a redelivered task —
    returns without touching anything. The owner's access is re-checked here,
    from the user stored on the row, before any work.
    """
    from . import jobs

    job = ReconImportJob.objects.select_related("created_by").get(pk=job_id)
    if job.state not in ACTIVE_STATES:
        # Already given up on (expire_if_stale) while it waited in the queue —
        # running it now would overwrite the error the user has already seen.
        logger.info("Reconciliation job %s is %s; not running it", job_id, job.state)
        return
    if not jobs.claim(ReconImportJob, job_id):
        logger.info("Reconciliation job %s is already being run; not running it again", job_id)
        return
    if job.cancel_requested:
        _tear_down_cancelled(job)
        return
    if not jobs.permitted(job):
        _fail(job, jobs.NOT_ALLOWED_MESSAGE)
        return
    # This process may be a worker that never saw the save signal of a rule
    # edited since its last job: start every job from the rules in the DB.
    classify_module._invalidate_reason_rules_cache(broadcast=False)
    try:
        if job.kind == ReconImportJob.KIND_READ:
            _run_read(job)
        elif job.kind == ReconImportJob.KIND_IMPORT:
            _run_import(job)
        elif job.kind == ReconImportJob.KIND_RERUN:
            _run_rerun(job)
        else:
            _fail(job, f"Unknown job kind {job.kind!r}.")
    except _Cancelled:
        _tear_down_cancelled(job)
    except ImportError_ as exc:
        _fail(job, str(exc))
    except parsing.ReadError as exc:
        _fail(job, str(exc))
    except Exception:  # noqa: BLE001 — anything unanticipated lands here
        # Deliberately NOT str(exc). A psycopg IntegrityError stringifies to the
        # constraint, the table, the column AND the entire failing row — party
        # names, GSTINs, amounts — and this message is rendered on the activity
        # screen. The exception and its traceback go to the log instead, under a
        # reference the user can quote.
        reference = failure_reference(job_id)
        logger.exception("Reconciliation job %s failed [%s]", job_id, reference)
        _fail(job, UNEXPECTED_FAILURE.format(reference=reference))
        if settings.DEBUG:
            traceback.print_exc()


def start_job(job):
    """Queue ``job``; it runs in the background as soon as a job slot is free.

    The slots, the queue and the one-job-per-person rule live in jobs.py.
    ``RECON_SYNC_JOBS`` (tests, management commands) runs it inline instead.
    """
    from . import jobs
    return jobs.submit(job)


def expire_if_stale(job):
    """Fail ``job`` if its runner is gone or it is past the timeout.

    The rules — and the message — live in jobs.py (recover_orphans), shared
    with exports. Returns the job, refreshed.
    """
    from . import jobs
    return jobs.expire_if_stale(job)


# ── step 1: read and stage ───────────────────────────────────────────────────

def _run_read(job):
    """Parse, check and classify the file into a stage — streaming.

    Two passes, neither of which holds the file in memory:

    1. Read the workbook row by row. Every row is checked against the Vertical
       Master; rows for the selected verticals are written, typed, to a scratch
       file; and the few EINV-only rows the netting rule needs are kept.
    2. Read the scratch file back row by row, classify each row and write it to
       the stage.

    Memory stays at roughly one row plus the EINV-only candidates whatever the
    size of the file. It used to grow by ~14 MB per 1,000 rows, because every
    row of the sheet was held three times over (raw, typed, classified).
    """
    _progress(job, 0, 0, "Opening the file…")
    masters = load_masters()

    stage_path = os.path.join(staging_dir(), f"stage_{job.pk}_{uuid.uuid4().hex[:8]}.jsonl")
    # Known to the job from the start (in memory; it is saved when the read
    # finishes) so a cancel caught mid-read deletes this file rather than
    # leaving it orphaned in the staging folder.
    job.stage_path = stage_path
    # The scratch file is local and anonymous: it lives only for this read, and
    # the media folder can be a slow network or bind mount (it is on a Windows
    # development machine), where many small writes cost far more than the work.
    scratch = tempfile.TemporaryFile(buffering=IO_BUFFER)

    from .classify import _is_einv_only_candidate
    from .roles import assigned_vertical_codes, can_use_vertical_code, vertical_code
    selected = job.selected_vertical_codes
    selected_set = set(selected)

    try:
        # ── pass 1: read, check, keep the selected rows ──────────────────────
        tally = UnregisteredTally()
        netting_candidates = []
        source_total = kept = 0
        matched = None
        for raw in parsing.iter_file(job.source_path, job.filename):
            if matched is None:
                matched = parsing.count_known_headers(raw.keys())
            values = parsing.map_row(raw)
            source_total += 1
            tally.add(values)
            # A full dump may contain every company vertical. Only rows
            # belonging to the explicit selections are staged; all other
            # rows are ignored before a preview can reveal them or an
            # import can write them.
            if vertical_code(values.get("EntityName")) in selected_set:
                pickle.dump(values, scratch, protocol=pickle.HIGHEST_PROTOCOL)
                kept += 1
                # Netting is a cross-row question — a row cannot answer
                # whether its own EINV-only reversal is paired — so the
                # candidates are gathered here and answered once below.
                if _is_einv_only_candidate(values):
                    netting_candidates.append(values)
            if source_total % READ_PROGRESS_EVERY == 0:
                _progress(job, source_total, 0,
                          f"Reading the file — {source_total:,} rows so far…")
                _check_cancel(job)
        if not source_total:
            raise ImportError_("No data rows were found below the heading row.")

        # The whole file is checked against the Vertical Master, not only the
        # selected verticals — see _refuse_unregistered.
        _refuse_unregistered(job, found=tally.result(), file_total=source_total)

        # The selected scope itself is checked here and again before
        # confirmation, so changing form data in the browser cannot enlarge a
        # user's access.
        allowed = assigned_vertical_codes(job.created_by)
        allowed_text = ", ".join(allowed) if allowed else "none yet"
        unavailable = [name for name in selected
                       if not job.created_by or not can_use_vertical_code(job.created_by, name)]
        if not selected or unavailable:
            raise ImportError_(
                ("The selected verticals are no longer assigned to your account. "
                 if unavailable else "Choose at least one vertical before uploading. ") +
                f"You can upload: {allowed_text}. Nothing has been imported.")

        job.summary = {
            "file_total": source_total, "selected": kept,
            "skipped_vertical": source_total - kept, "committed": False,
        }
        job.save(update_fields=["summary"])
        if not kept:
            raise ImportError_(
                "The file does not contain any rows for the selected verticals: " +
                ", ".join(selected) + ". Nothing has been imported.")

        _progress(job, 0, kept, "Pairing EINV-only cancellations…")
        netted = netted_einv_only_ids(netting_candidates)
        del netting_candidates
        total = kept
        step = max(1, min(READ_PROGRESS_EVERY, total // PROGRESS_STEPS or 1))

        # One fingerprint for the whole batch — the rules do not change halfway
        # through a read. Stored on every row so the dashboard's stale-rules
        # check can tell at a glance whether an uploaded batch was classified
        # under the rules currently in force.
        fingerprint = rules_fingerprint()

        # ── pass 2: classify into the stage ──────────────────────────────────
        unclassified = 0
        scratch.seek(0)
        with open(stage_path, "w", encoding="utf-8", buffering=IO_BUFFER) as handle:
            for index in range(1, total + 1):
                values = pickle.load(scratch)
                values.update(classify_values(values, netted=netted, **masters))
                values["RulesVersion"] = fingerprint
                if values["ReasonRemark"] == UNCLASSIFIED:
                    unclassified += 1
                handle.write(json.dumps({k: _encode(v) for k, v in values.items()}) + "\n")
                if index % step == 0 or index == total:
                    _progress(job, index, total, "Reading and classifying rows…")
                    # Stop a cancelled read here rather than after the whole file.
                    _check_cancel(job)
    finally:
        scratch.close()

    _check_cancel(job)
    skipped = source_total - total
    if unclassified == 0:
        message = "Every selected row was classified. Review below, then confirm."
    else:
        message = f"{unclassified:,} selected row(s) matched no rule and need review."
    if skipped:
        message += f" {skipped:,} row(s) outside the selected verticals were skipped."

    _finish(
        job,
        state=ReconImportJob.STATE_DONE,
        phase="Ready to import",
        done=total, total=total,
        stage_path=stage_path,
        row_count=total,
        matched_headers=matched,
        unclassified=unclassified,
        message=message,
    )
    _check_cancel(job)


# ── step 2: match and write ──────────────────────────────────────────────────

def _match_key(values):
    source_date = (values.get("GstDocumentDate") or
                   values.get("EINVDocumentDate") or
                   values.get("EWBDocumentDate"))
    year = (source_date.year if source_date else None)
    fy = (year if source_date and source_date.month >= 4 else year - 1
          if year else None)
    return (
        (values.get("EntityGstin") or "").strip(),
        (values.get("DocumentNumber") or "").strip(),
        (values.get("DocumentType") or "").strip(),
        fy,
    )


def _build_record(values, created_by, source_file, uploaded_at):
    record = ReconRecord(
        CreatedBy=created_by, SourceFile=source_file, UploadedAt=uploaded_at,
        # First seen now. Unlike UploadedAt this is never moved again, so a
        # row upserted by six later files still says when it first arrived.
        CreatedAt=uploaded_at,
    )
    _apply(record, values)
    # A row cancelled by any of the three source status columns comes in as a
    # memo of the fact — the document was raised and then withdrawn upstream —
    # not an active entry anyone has to reconcile against. Soft-deleted at
    # insert so it keeps all its data for an audit trail but drops out of the
    # default active scope.
    if _is_cancelled_row(values):
        record.IsDeleted = True
        record.DeletedAt = timezone.now()
        record.DeletedBy = CANCELLED_ON_IMPORT
    return record


def _apply(record, values):
    """Copy every writable column off a staged row onto a record."""
    for column in schema.ALL_COLUMNS:
        value = values.get(column)
        if column in schema.DECIMAL_COLUMNS:
            value = quantize_decimal(value)
        record.set(column, value)
    record.Presence = values.get("Presence") or ""
    record.ReasonRemark = values.get("ReasonRemark") or ""
    record.Segment = values.get("Segment") or ""
    record.Gstr1Section = values.get("Gstr1Section") or ""
    record.Health = values.get("Health") or ""
    record.MaxGap = quantize_decimal(values.get("MaxGap")) or Decimal("0")
    # The stale-rules guard: the batch's fingerprint rides along with the row.
    # Falls back to the current fingerprint so an older stage file that has no
    # RulesVersion still produces fresh rows rather than stale ones.
    record.RulesVersion = values.get("RulesVersion") or rules_fingerprint()


def _run_import(job):
    if not job.stage_path or not os.path.exists(job.stage_path):
        raise ImportError_("The staged file is no longer available — please upload it again.")

    _progress(job, 0, 0, "Preparing the batch…")
    from .roles import assigned_vertical_codes, can_use_vertical_code
    selected = job.selected_vertical_codes
    selected_set = set(selected)
    # One pass over the stage file: it is indexed (not loaded), checked
    # against the Vertical Master and against the selected verticals.
    staged = _FileStage(job, job.stage_path, selected_set)
    total = staged.total
    if not total:
        raise ImportError_("There is nothing staged to import.")
    # The same gate again, on the staged rows. Not redundant: reading a file and
    # confirming it are two separate requests, and access can be revoked in
    # between. Re-checking here is what stops a confirm from writing rows the
    # person is no longer allowed to write.
    unavailable = [name for name in selected
                   if not job.created_by or not can_use_vertical_code(job.created_by, name)]
    if not selected or unavailable:
        allowed = assigned_vertical_codes(job.created_by) if job.created_by else []
        raise ImportError_(
            f"{', '.join(unavailable or selected)} is no longer assigned to your account, so this "
            "import was stopped. You can upload: "
            f"{', '.join(allowed) if allowed else 'none yet'}. Nothing has been "
            "imported.")
    # Registrations can be removed between reading the file and confirming it.
    _refuse_unregistered(job, found=staged.unregistered, file_total=total)
    if staged.outside:
        position, vertical = staged.outside
        raise ImportError_(
            f"The staged file contains {vertical or 'a row with no vertical'} "
            f"(row {position:,}) outside the selected verticals. "
            "Read the file again. Nothing has been imported.")

    _check_cancel(job)
    created_by = job.created_by.get_username() if job.created_by else ""
    source_file = job.filename
    # One stamp for the whole batch — every row in this upload shares a date,
    # which is the whole point of filtering by it. Keep it UTC-aware (timezone
    # already handles that) so the stored value survives the project switching
    # on USE_TZ later.
    uploaded_at = timezone.now()

    summary = _upsert_all(
        job, staged, created_by, source_file, uploaded_at)

    # The staging file has served its purpose; the uploaded original is kept.
    try:
        os.remove(job.stage_path)
    except OSError:
        pass

    parts = [f"{summary['file_total']:,} file rows: {summary['added']:,} added",
             f"{summary['updated']:,} updated",
             f"{summary['reclassified']:,} reclassified (within updated)",
             f"{summary['unchanged']:,} unchanged", f"{summary['skipped']:,} skipped"]
    message = ", ".join(parts) + "."
    if summary.get("skipped_out_of_scope"):
        message += (f" {summary['skipped_out_of_scope']:,} row(s) were refused because "
                    "they belong to a vertical outside this upload — see the upload summary.")

    _finish(
        job,
        state=ReconImportJob.STATE_DONE,
        phase="Imported",
        done=total, total=total,
        stage_path="",
        inserted=summary["added"], updated=summary["updated"],
        skipped_manual=summary["skipped_manual"], summary=summary,
        message=message,
    )


def _insert_all(job, staged, created_by, source_file, uploaded_at):
    total = len(staged)
    step = max(1, total // PROGRESS_STEPS)
    inserted = 0
    with _progress_outside_transaction(job), transaction.atomic():
        batch = []
        for index, values in enumerate(staged, start=1):
            batch.append(_build_record(
                values, created_by, source_file, uploaded_at))
            if len(batch) >= INSERT_BATCH:
                ReconRecord.objects.bulk_create(batch)
                inserted += len(batch)
                batch = []
            if index % step == 0 or index == total:
                _progress(job, index, total, "Saving…")
        if batch:
            ReconRecord.objects.bulk_create(batch)
            inserted += len(batch)
    return inserted


@contextmanager
def _vertical_import_lock(gstin):
    """Serialize imports for one vertical across production worker processes."""
    if connection.vendor != "postgresql":
        yield
        return
    key = f"reconciliation:{gstin}"
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_lock(hashtext(%s))", [key])
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(hashtext(%s))", [key])


class _ListStage:
    """Staged rows already in memory (tests, small callers)."""

    def __init__(self, rows):
        rows = list(rows)
        self.total = len(rows)
        # A document number can legitimately repeat inside one upload — it
        # happens in this data. Keeping only the last occurrence per key stops
        # two staged rows from both claiming the same stored record; the key
        # keeps the position of its first occurrence.
        deduped = {}
        for values in rows:
            deduped[_match_key(values)] = values
        self.items = list(deduped.items())

    def load(self, ref):
        return ref


class _FileStage:
    """The stage file, indexed rather than loaded.

    One pass records, per match key, the byte offset of its last occurrence
    (in first-occurrence order — the same de-duplication :class:`_ListStage`
    does), tallies unregistered verticals/states, and notes the first row that
    falls outside the selected verticals. Rows are read back by offset, one
    chunk at a time, while importing.
    """

    def __init__(self, job, path, selected_set):
        from .roles import vertical_code

        self.total = 0
        self.outside = None
        tally = UnregisteredTally()
        offsets = {}
        # Rows are read back by offset, so work on a local copy: seeking row by
        # row on a slow mount is a round trip per row. One sequential copy is not.
        self._handle = tempfile.TemporaryFile(buffering=IO_BUFFER)
        with open(path, "rb", buffering=IO_BUFFER) as source:
            shutil.copyfileobj(source, self._handle, IO_BUFFER)
        self._handle.seek(0)
        handle = self._handle
        while True:
            offset = handle.tell()
            line = handle.readline()
            if not line:
                break
            values = self._decode(line)
            self.total += 1
            tally.add(values)
            vertical = (values.get("EntityName") or "").strip()
            if self.outside is None and vertical_code(vertical) not in selected_set:
                self.outside = (self.total, vertical)
            offsets[_match_key(values)] = offset
            if self.total % READ_PROGRESS_EVERY == 0:
                _progress(job, 0, 0, f"Checking the batch — {self.total:,} rows…")
        self.unregistered = tally.result()
        self.items = list(offsets.items())

    @staticmethod
    def _decode(line):
        raw = json.loads(line)
        return {key: _decode(key, value) for key, value in raw.items()}

    def load(self, offset):
        self._handle.seek(offset)
        return self._decode(self._handle.readline())

    def close(self):
        if self._handle is not None:
            self._handle.close()
            self._handle = None


def _upsert_all(job, staged, created_by, source_file, uploaded_at):
    """Match ``staged`` rows against what is stored and write them.

    ``staged`` is a :class:`_FileStage` (an import job) or any list of staged
    rows. Always acquire the vertical locks in name order: two overlapping
    multi-vertical uploads then wait safely instead of each holding one lock
    and waiting for the other.
    """
    if not isinstance(staged, (_ListStage, _FileStage)):
        staged = _ListStage(staged)
    verticals = job.selected_vertical_codes or [job.vertical_name]
    try:
        with ExitStack() as locks:
            for vertical in sorted(set(filter(None, verticals))):
                locks.enter_context(_vertical_import_lock(vertical))
            return _upsert_all_locked(job, staged, created_by, source_file, uploaded_at)
    finally:
        if isinstance(staged, _FileStage):
            staged.close()


#: The stored fields matching reads, fetched as light rows for every candidate.
_CANDIDATE_FIELDS = ("id", "EntityGstin", "DocumentNumber", "DocumentType", "GstDocumentDate",
                     "EINVDocumentDate", "EWBDocumentDate", "Health", "IsDeleted",
                     "UploadedAt", "UpdatedAt", "ManualReason", "EntityName")


def _load_candidate_rows(keys, scope):
    """Like :func:`_load_candidates`, but light named rows, not records.

    Matching every row of a large upload needs the *pre-upload* state of every
    stored record that could match. Held as model instances that was the bulk
    of an import's memory; a named tuple of the dozen fields matching reads is
    a fraction of it. The full record is fetched only when it is about to be
    written, one chunk at a time.
    """
    entities = {key[0] for key in keys if key[0]}
    numbers = sorted({key[1] for key in keys if key[1]})
    grouped, foreign = {}, {}
    for start in range(0, len(numbers), LOOKUP_CHUNK):
        chunk = numbers[start:start + LOOKUP_CHUNK]
        query = ReconRecord.objects.filter(DocumentNumber__in=chunk)
        if entities:
            query = query.filter(EntityGstin__in=entities)
        for row in query.values_list(*_CANDIDATE_FIELDS, named=True).iterator(chunk_size=2000):
            key = ((row.EntityGstin or "").strip(), (row.DocumentNumber or "").strip(),
                   (row.DocumentType or "").strip())
            if roles_vertical_code(row.EntityName) in scope:
                grouped.setdefault(key, []).append(row)
            else:
                foreign.setdefault(key, row.EntityName or "(no vertical)")
    return grouped, foreign


def _upsert_all_locked(job, staged, created_by, source_file, uploaded_at):
    """Match and write, ``CHUNK_ROWS`` rows at a time, in one transaction.

    Each chunk is matched, its full records fetched, written, and let go before
    the next chunk is read, so memory stays at about one chunk whatever the
    size of the upload. It is still all or nothing: every chunk is written
    inside the same transaction, and a failure — or a cancel, checked between
    chunks — rolls the whole upload back.

    Matching is decided against the stored records as they were before this
    upload began (:func:`_load_candidate_rows`), so splitting the work into
    chunks cannot change what a row matches.
    """
    from .upload_summary import new_summary, update_reason
    total = staged.total
    items = staged.items
    summary = new_summary(job.summary, total, total - len(items))

    # The verticals this job may write. Every stored record the loop below can
    # match, update or supersede has to belong to one of them — see
    # _load_candidates — and every incoming row has to as well.
    scope = _job_scope(job)
    owners = _gstin_owners()

    _progress(job, 0, len(items), "Matching existing documents…")
    existing, foreign = _load_candidate_rows([key for key, _ in items], scope)

    claimed_ids = set()
    masters = load_masters()
    update_fields = list(schema.WRITABLE_COLUMNS) + ["SourceFile", "UploadedAt",
                                                     "IsDeleted", "DeletedAt",
                                                     "DeletedBy", "RulesVersion",
                                                     "ReconciledAt", "ReconciledByJob"]
    runs = {}        # (vertical, fy, month) -> [ReconMonthlyRun, count]
    processed = 0

    with _progress_outside_transaction(job), transaction.atomic():
        for start in range(0, len(items), CHUNK_ROWS):
            chunk = [(key, staged.load(ref)) for key, ref in items[start:start + CHUNK_ROWS]]
            _write_chunk(job, chunk, existing, foreign, scope, owners, claimed_ids,
                         masters, summary, update_fields, runs, update_reason,
                         created_by, source_file, uploaded_at)
            processed += len(chunk)
            _progress(job, processed, len(items),
                      f"Saving documents — {processed:,} of {len(items):,}…")
            # Safe even mid-transaction: raising here rolls back every chunk.
            # The cancel itself was saved by its own request without waiting:
            # nothing in this transaction locks the job row (see _JobRowWriter).
            _check_cancel(job)

        for monthly, count in runs.values():
            ReconMonthlyRun.objects.filter(pk=monthly.pk).update(record_count=count)

        summary["committed"] = True
        job.summary = summary
        job.save(update_fields=["summary"])

    return summary


def _write_chunk(job, chunk, existing, foreign, scope, owners, claimed_ids, masters,
                 summary, update_fields, runs, update_reason,
                 created_by, source_file, uploaded_at):
    """Match one chunk of staged rows, then write it. See _upsert_all_locked."""
    # ── decide, against the pre-upload candidates ───────────────────────────
    plans = []
    wanted = set()
    for key, values in chunk:
        candidates = existing.get(key[:3], ())
        refusal = _out_of_scope_reason(values, key, scope, owners,
                                       has_local=bool(candidates),
                                       foreign=foreign.get(key[:3]))
        if refusal:
            _refuse_row(summary, values, refusal)
            continue
        matches = [row for row in candidates if _match_key({
            "EntityGstin": row.EntityGstin,
            "DocumentNumber": row.DocumentNumber,
            "DocumentType": row.DocumentType,
            "GstDocumentDate": row.GstDocumentDate,
            "EINVDocumentDate": row.EINVDocumentDate,
            "EWBDocumentDate": row.EWBDocumentDate,
        })[3] == key[3]]
        # A later EWB/EINV-only upload may carry a portal date in the new FY
        # for a March invoice. A unique open record on the document triple is
        # enough to carry its original GST period forward.
        if not matches and not values.get("GstDocumentDate"):
            open_candidates = [row for row in candidates if row.Health != "ok"
                               and not row.IsDeleted]
            if len(open_candidates) == 1:
                matches = open_candidates
            elif len(open_candidates) > 1:
                raise ImportError_(
                    f"{key[1] or 'This document'} has open records in multiple "
                    "financial years. Include the GST invoice date in the upload.")
        obsolete = []
        if len(matches) > 1:
            # Historic append-mode duplicates: update the latest row.
            matches.sort(key=lambda row: (row.UploadedAt or row.UpdatedAt, row.id),
                         reverse=True)
            obsolete = [row.id for row in matches[1:]
                        if not (row.ManualReason or row.IsDeleted)]
            matches = matches[:1]

        if roles_vertical_code(values.get("EntityName")) not in scope:
            # Unreachable while _run_import checks every staged row first, and
            # kept that way on purpose: this is the line that guarantees no
            # write below can carry a record into a vertical the job does not
            # cover, whatever changes upstream of it later.
            raise ImportError_(
                f"Row for {key[1] or 'a document'} names a vertical outside this "
                "upload. Nothing has been imported.")

        match_id = matches[0].id if matches else None
        if match_id is not None:
            if match_id in claimed_ids:
                raise ImportError_(
                    f"Two uploaded rows claim {matches[0].DocumentNumber}. Add the GST "
                    "invoice date so the financial year is unambiguous.")
            claimed_ids.add(match_id)
            wanted.add(match_id)
        wanted.update(obsolete)
        plans.append((values, match_id, obsolete))

    full = ReconRecord.objects.in_bulk(list(wanted)) if wanted else {}

    # ── build the writes ─────────────────────────────────────────────────────
    to_insert, to_update, revisions, selected_records = [], [], [], []
    for values, match_id, obsolete_ids in plans:
        for obsolete_id in obsolete_ids:
            obsolete = full[obsolete_id]
            previous = {column: getattr(obsolete, column) for column in schema.ALL_COLUMNS}
            previous.update({"ReasonRemark": obsolete.ReasonRemark,
                             "Health": obsolete.Health, "IsDeleted": obsolete.IsDeleted})
            revisions.append(ReconRecordRevision(
                record=obsolete, upload_job=job,
                previous_values=json.loads(json.dumps(previous, cls=DjangoJSONEncoder))))
            obsolete.IsDeleted = True
            obsolete.DeletedAt = uploaded_at
            obsolete.DeletedBy = "(superseded by later upload)"
            to_update.append(obsolete)
            summary["superseded_existing"] += 1

        if match_id is None:
            record = _build_record(values, created_by, source_file, uploaded_at)
            to_insert.append(record)
            summary["added"] += 1
        else:
            record = full[match_id]
            previous = {column: getattr(record, column) for column in schema.ALL_COLUMNS}
            previous.update({name: getattr(record, name) for name in
                             ("Presence", "ReasonRemark", "Segment", "Gstr1Section",
                              "Health", "MaxGap", "SourceFile", "UploadedAt", "IsDeleted")})
            cancelled = _is_cancelled_row(values)
            if record.ManualReason:
                # Pinned by hand: the whole point is that a re-import does not
                # undo someone's decision. The cancellation flag is a source
                # fact, not a verdict though, so we still flip IsDeleted when
                # the upstream row says cancelled — keeping the pinned remark
                # but dropping the row from the active scope.
                if cancelled and not record.IsDeleted:
                    record.IsDeleted = True
                    record.DeletedAt = timezone.now()
                    record.DeletedBy = CANCELLED_ON_IMPORT
                    to_update.append(record)
                else:
                    summary["skipped_manual"] += 1
                    summary["skipped"] += 1
            else:
                previous_health = record.Health
                # Sparse follow-ups complete a pending document without
                # erasing evidence supplied by an earlier upload. Populated
                # fields from the latest upload still replace older values.
                if previous_health != "ok" and not record.IsDeleted:
                    merged = {column: getattr(record, column) for column in schema.ALL_COLUMNS}
                    merged.update({column: value for column, value in values.items()
                                   if column in schema.ALL_COLUMNS and value not in (None, "")})
                    merged.update(classify_values(merged, **masters))
                    merged["RulesVersion"] = values.get("RulesVersion")
                    values = merged
                if roles_vertical_code(values.get("EntityName")) not in scope:
                    raise ImportError_(
                        f"{record.DocumentNumber or 'A document'} would move outside "
                        "this upload's verticals. Nothing has been imported.")
                _apply(record, values)
                record.SourceFile = source_file
                record.UploadedAt = uploaded_at
                if previous_health != "ok" and record.Health == "ok":
                    record.ReconciledAt = uploaded_at
                    record.ReconciledByJob = job
                elif record.Health != "ok":
                    record.ReconciledAt = None
                    record.ReconciledByJob = None
                if cancelled:
                    # Flip to deleted on an active row; leave a row already
                    # soft-deleted for another reason alone (don't un-delete,
                    # don't overwrite someone else's reason stamp).
                    if not record.IsDeleted:
                        record.IsDeleted = True
                        record.DeletedAt = timezone.now()
                        record.DeletedBy = CANCELLED_ON_IMPORT
                else:
                    # Default upsert behaviour: a re-import of a row somebody
                    # removed brings it back.
                    record.IsDeleted = False
                    record.DeletedAt = None
                    record.DeletedBy = ""
                to_update.append(record)
                revisions.append(ReconRecordRevision(
                    record=record, upload_job=job,
                    previous_values=json.loads(json.dumps(previous, cls=DjangoJSONEncoder))))

            if not record.ManualReason or (cancelled and not previous["IsDeleted"]):
                reason, reclassified = update_reason(previous, record)
                if reason:
                    summary["updated"] += 1
                    summary["reclassified"] += int(reclassified)
                    summary["update_reasons"][reason] = summary["update_reasons"].get(reason, 0) + 1
                else:
                    summary["unchanged"] += 1

        selected_records.append(record)

    # ── write ────────────────────────────────────────────────────────────────
    ReconRecordRevision.objects.bulk_create(revisions, batch_size=500)
    for start in range(0, len(to_insert), INSERT_BATCH):
        ReconRecord.objects.bulk_create(to_insert[start:start + INSERT_BATCH])
    for start in range(0, len(to_update), UPDATE_BATCH):
        ReconRecord.objects.bulk_update(to_update[start:start + UPDATE_BATCH], update_fields)

    # Month-wise snapshots of every document this upload selected. A month's
    # run row is created the first time the upload reaches that month; its
    # count is settled once every chunk is in.
    periods = {}
    for record in selected_records:
        source_date = (record.GstDocumentDate or record.EINVDocumentDate
                       or record.EWBDocumentDate)
        if source_date:
            fy = source_date.year if source_date.month >= 4 else source_date.year - 1
            key_period = (record.EntityName or "", f"{fy}-{(fy + 1) % 100:02d}",
                          source_date.month)
            periods.setdefault(key_period, []).append(record)
    for key_period, records in periods.items():
        entry = runs.get(key_period)
        if entry is None:
            vertical, fy, month = key_period
            entry = runs[key_period] = [ReconMonthlyRun.objects.create(
                upload_job=job, vertical_name=vertical, financial_year=fy,
                month=month, record_count=0), 0]
        entry[1] += len(records)
        monthly = entry[0]
        for start in range(0, len(records), 100):
            ReconRunItem.objects.bulk_create([
                ReconRunItem(monthly_run=monthly, record=record,
                             uploaded_at=uploaded_at,
                             snapshot=json.loads(json.dumps({
                                 **{column: getattr(record, column)
                                    for column in schema.ALL_COLUMNS},
                                 "Presence": record.Presence,
                                 "ReasonRemark": record.ReasonRemark,
                                 "Segment": record.Segment,
                                 "Gstr1Section": record.Gstr1Section,
                                 "Health": record.Health,
                                 "MaxGap": record.MaxGap,
                                 "IsDeleted": record.IsDeleted,
                                 "SourceFile": record.SourceFile,
                                 "UploadedAt": record.UploadedAt,
                                 "ReconciledAt": record.ReconciledAt,
                             }, cls=DjangoJSONEncoder)))
                for record in records[start:start + 100]
            ], batch_size=100)


def _load_candidates(keys, scope):
    """Stored records that could match any of ``keys``, grouped by key.

    Returns ``(in_scope, foreign)``:

    * ``in_scope`` — ``{key: [record, ...]}``, only records whose own vertical
      is one of ``scope`` (parent codes). These are the only records an upload
      may match, update or supersede.
    * ``foreign`` — ``{key: EntityName}`` for keys that also exist under a
      vertical outside ``scope``. Never matched; used to refuse the row rather
      than let it overwrite, or silently duplicate, someone else's document.

    Matching used to stop at GSTIN + document number + type. A row carrying
    one vertical's EntityName and another vertical's GSTIN and number then
    matched — and ``_apply`` rewrote — the other vertical's record, moving it
    into the uploader's view; the superseded-duplicates branch could
    soft-delete it too.

    The vertical is decided with :func:`roles.vertical_code`, the same parse
    every access check uses, rather than an ``EntityName`` prefix filter in
    SQL: a filter that disagreed with it on whitespace or case would hide a
    record from this lookup without marking it foreign, and the upload would
    then insert a duplicate beside it.

    Probed by (vendor, document number) so Postgres can use the composite
    document-key index, then narrowed on the full triple in Python. Deleted
    records are included on purpose: a re-upload of a document someone removed
    should bring it back rather than create a second copy beside it.
    """
    entities = {key[0] for key in keys if key[0]}
    numbers = sorted({key[1] for key in keys if key[1]})

    grouped, foreign = {}, {}
    for start in range(0, len(numbers), LOOKUP_CHUNK):
        chunk = numbers[start:start + LOOKUP_CHUNK]
        query = ReconRecord.objects.filter(DocumentNumber__in=chunk)
        if entities:
            query = query.filter(EntityGstin__in=entities)
        for record in query:
            key = (
                (record.EntityGstin or "").strip(),
                (record.DocumentNumber or "").strip(),
                (record.DocumentType or "").strip(),
            )
            if roles_vertical_code(record.EntityName) in scope:
                grouped.setdefault(key, []).append(record)
            else:
                foreign.setdefault(key, record.EntityName or "(no vertical)")
    return grouped, foreign


#: How many unregistered verticals / states the message names individually.
UNREGISTERED_NAMED = 12


class UnregisteredTally:
    """Counts, row by row, the verticals and states the Vertical Master does
    not register with a GSTIN — so a file can be checked while it streams."""

    def __init__(self):
        from collections import Counter

        from .roles import registered_locations, registered_vertical_codes

        self.codes = set(registered_vertical_codes())
        self.locations = registered_locations()
        self.verticals, self.states, self.no_state = Counter(), Counter(), Counter()
        self._seen = {}

    def add(self, values):
        from .gstins import split_entity_name

        name = (values.get("EntityName") or "").strip()
        if not name:
            return
        verdict = self._seen.get(name)
        if verdict is None:
            code, state = split_entity_name(name)
            if code not in self.codes:
                verdict = ("verticals", code)
            elif not state:
                verdict = ("no_state", code)
            elif (code, state.casefold()) not in self.locations:
                verdict = ("states", (code, state))
            else:
                verdict = ("ok", None)
            self._seen[name] = verdict
        bucket, key = verdict
        if bucket != "ok":
            getattr(self, bucket)[key] += 1

    def result(self):
        return {
            "verticals": [{"code": c, "rows": n} for c, n in sorted(self.verticals.items())],
            "states": [{"code": c, "state": s, "rows": n}
                       for (c, s), n in sorted(self.states.items())],
            "no_state": [{"code": c, "rows": n} for c, n in sorted(self.no_state.items())],
        }


def unregistered_in(rows):
    """Verticals and states the rows name that the Vertical Master does not
    register with a GSTIN.

    Returns ``{"verticals": [{code, rows}], "states": [{code, state, rows}],
    "no_state": [{code, rows}]}`` — empty lists when everything is registered.
    Rows with no EntityName name no vertical and are left out.
    """
    tally = UnregisteredTally()
    for values in rows:
        tally.add(values)
    return tally.result()


def _named(entries, label):
    shown = [label(entry) for entry in entries[:UNREGISTERED_NAMED]]
    more = len(entries) - UNREGISTERED_NAMED
    return ", ".join(shown) + (f" and {more} more" if more > 0 else "")


def _refuse_unregistered(job, rows=None, *, found=None, file_total=None):
    """Stop the upload if the file names a vertical or state with no GSTIN.

    Nothing is staged or written. The whole file is checked — not only the
    verticals selected — so a dump is accepted only once every vertical and
    state in it has been added to the Vertical Master with its GSTIN. The
    detail goes into the job summary for the upload card to list.
    """
    if found is None:
        found = unregistered_in(rows)
    if not any(found.values()):
        return
    parts = []
    if found["verticals"]:
        parts.append("New vertical(s) detected: " + _named(
            found["verticals"], lambda e: f"{e['code']} ({e['rows']:,} rows)") + ".")
    if found["states"]:
        parts.append("New state(s) detected: " + _named(
            found["states"],
            lambda e: f"{e['state']} in {e['code']} ({e['rows']:,} rows)") + ".")
    if found["no_state"]:
        parts.append("Rows with no state in the vertical name: " + _named(
            found["no_state"], lambda e: f"{e['code']} ({e['rows']:,} rows)") + ".")
    summary = dict(job.summary or {})
    summary["unregistered"] = found
    # The upload card only draws once it knows the file's size; a file refused
    # this early has not been counted anywhere else yet.
    summary.setdefault("file_total", file_total if file_total is not None else len(rows))
    job.summary = summary
    ReconImportJob.objects.filter(pk=job.pk).update(summary=summary)
    raise ImportError_(
        " ".join(parts) + " Add them to the Vertical Master with their GSTIN first, "
        "then upload the file again. Nothing has been imported.")


def _job_scope(job):
    """Parent vertical codes this job may write, e.g. ``{"MHPL"}``."""
    codes = job.selected_vertical_codes or [job.vertical_name]
    return {roles_vertical_code(code) for code in codes if code}


def _gstin_owners():
    """``{GSTIN: parent code}`` from the Vertical Master.

    Inactive registrations are included: switching a GSTIN row off does not
    hand that registration to a different vertical.
    """
    from .gstins import normalise
    from .models import ReconVerticalGstin

    return {
        normalise(gstin): (code or "").strip().upper()
        for gstin, code in ReconVerticalGstin.objects.values_list(
            "gstin", "vertical__code")
        if gstin and code
    }


def _out_of_scope_reason(values, key, scope, owners, *, has_local, foreign):
    """Why this staged row may not be written, or ``None`` if it may."""
    from .gstins import normalise

    gstin = normalise(values.get("EntityGstin"))
    owner = owners.get(gstin)
    if owner and owner not in scope:
        return (f"GSTIN {gstin} is registered to {owner} in the Vertical Master, "
                f"which is not one of this upload's verticals "
                f"({', '.join(sorted(scope))}).")
    if foreign and not has_local:
        return (f"Document {key[1] or '(no number)'} already exists under "
                f"{foreign}, which is outside this upload's verticals.")
    return None


#: How many refused rows the summary names individually. The count is always
#: exact; the list is there to say *what* to fix, not to replay the file.
OUT_OF_SCOPE_EXAMPLES = 25


def _refuse_row(summary, values, reason):
    summary["skipped_out_of_scope"] = summary.get("skipped_out_of_scope", 0) + 1
    summary["skipped"] += 1
    examples = summary.setdefault("out_of_scope_rows", [])
    if len(examples) < OUT_OF_SCOPE_EXAMPLES:
        examples.append({
            "document": (values.get("DocumentNumber") or "").strip(),
            "entity": (values.get("EntityName") or "").strip(),
            "reason": reason,
        })


# ── re-running the rules over what is already stored ─────────────────────────

def _run_rerun(job):
    """Re-classify every stored record against the current master.

    Records pinned by hand keep their remark — ``classify_values`` returns it
    untouched — but their Presence and MaxGap are still refreshed, so a pinned
    row does not quietly hold a stale gap figure.
    """
    masters = load_masters()
    from .roles import scope_records
    queryset = (scope_records(job.created_by, ReconRecord.objects.all())
                if job.created_by else ReconRecord.objects.all())
    total = queryset.count()
    _progress(job, 0, total, "Pairing EINV-only cancellations…")

    # Pre-pass: pair up EINV-only cancellations. The classifier needs this
    # answer per row and a row cannot answer it about itself, so one scan over
    # the DB builds the "netted" set and the second pass does the rules.
    def _snapshot(record):
        values = {column: getattr(record, column) for column in schema.ALL_COLUMNS}
        values["ManualReason"] = record.ManualReason
        values["ReasonRemark"] = record.ReasonRemark
        values["Segment"] = record.Segment
        values["Gstr1Section"] = record.Gstr1Section
        values["Health"] = record.Health
        return values

    netted = netted_einv_only_ids(
        _snapshot(record) for record in queryset.iterator(chunk_size=1000))

    _progress(job, 0, total, "Re-running the rules…")
    step = max(1, total // PROGRESS_STEPS)

    # One fingerprint for the whole re-run — the rules do not change halfway
    # through. Every row the loop touches is stamped with it, pinned or not,
    # so the stale-rules guard knows the row was looked at against the current
    # rules even when the verdict itself did not change.
    fingerprint = rules_fingerprint()

    changed = 0
    done = 0
    pending = []
    update_columns = ["Presence", "ReasonRemark", "Segment", "Gstr1Section",
                      "Health", "MaxGap", "RulesVersion"]

    for record in queryset.iterator(chunk_size=1000):
        before = (record.ReasonRemark, record.Segment, record.Gstr1Section,
                  record.Health, record.Presence, record.MaxGap)
        before_version = record.RulesVersion
        values = _snapshot(record)

        derived = classify_values(values, netted=netted, **masters)
        derived["MaxGap"] = quantize_decimal(derived["MaxGap"]) or Decimal("0")
        for key, value in derived.items():
            setattr(record, key, value)
        record.RulesVersion = fingerprint

        after = (record.ReasonRemark, record.Segment, record.Gstr1Section,
                 record.Health, record.Presence, record.MaxGap)
        if before != after or before_version != fingerprint:
            pending.append(record)
            if before != after:
                changed += 1

        done += 1
        if len(pending) >= UPDATE_BATCH:
            ReconRecord.objects.bulk_update(pending, update_columns)
            pending = []
        if done % step == 0 or done == total:
            _progress(job, done, total, "Re-running the rules…")

    if pending:
        ReconRecord.objects.bulk_update(pending, update_columns)

    if changed:
        message = (f"Re-ran the rules over {total:,} record(s). "
                   f"{changed:,} classification(s) changed.")
    else:
        message = f"Re-ran the rules over {total:,} record(s). Nothing changed."

    _finish(job, state=ReconImportJob.STATE_DONE, phase="Done",
            done=total, total=total, row_count=total, updated=changed, message=message)
