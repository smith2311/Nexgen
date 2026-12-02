"""
Bulk Logistics Performance import.

The large-sheet counterpart of lp_upload_api + lp_confirm_api, shaped like
location_import: a check pass (dry_run) that reads and validates the saved
file and writes nothing, then — only when the user presses Import — a second
job against the same file that writes it.

The rules are not copied. Validation, the calculated fields, the Docket No +
Billing Doc match and the field mapping are the helpers the small-sheet
preview uses, imported from views, so the two paths cannot drift. What
differs is only how the work is batched: master lookups are loaded once,
the TAT lookup is cached per courier, and rows are written with bulk_create /
bulk_update in batches instead of one save() each.
"""
import functools
import logging

from django.db import transaction
from django.utils import timezone

from ..models import LogisticsPerformance, LPUpload
from .location_import import (
    BATCH_SIZE, _RejectSheet, _SampleRows, _phase_pct, _read_rows,
)

logger = logging.getLogger(__name__)

# What the review table shows for each sampled row.
SAMPLE_FIELDS = (
    'division', 'location', 'plant_name', 'billing_doc', 'dispatch_date',
    'docket_no', 'courier_name', 'mode', 'shipto_city', 'pincode',
    'tat_from_master', 'expected_delivery_date', 'dispatch_vs_edd_tat',
    'dispatch_vs_delivery_tat', 'actual_logistics_cost', 'creator',
)


def _mark(upload, *, phase=None, processed=None, pct=None, **fields):
    """Write progress to the job row — the only thing the poll endpoint reads."""
    if phase is not None:
        upload.phase = phase
    if processed is not None:
        upload.processed_rows = processed
    if pct is not None:
        upload.progress_pct = max(0, min(100, int(pct)))
    for key, value in fields.items():
        setattr(upload, key, value)
    upload.save(update_fields=[
        'phase', 'processed_rows', 'progress_pct', 'status', 'message',
        'total_rows', 'created_count', 'updated_count', 'duplicate_count',
        'error_count', 'started_at', 'finished_at', 'updated_at',
    ])


def _load_existing_keys():
    """Key (see views.LP_KEY_FIELDS) -> pk for every active record that has one."""
    from ..views import LP_KEY_FIELDS, _lp_key_parts

    keys = {}
    for pk, *values in (LogisticsPerformance.objects
                        .exclude(docket_no='').exclude(billing_doc='')
                        .exclude(docket_no__isnull=True)
                        .exclude(billing_doc__isnull=True)
                        .values_list('pk', *LP_KEY_FIELDS)
                        .iterator(chunk_size=5000)):
        key = _lp_key_parts(*values)
        if key is not None:
            keys.setdefault(key, pk)
    return keys


def _flush_creates(pending, dry_run):
    if not pending:
        return
    if not dry_run:
        with transaction.atomic():
            LogisticsPerformance.objects.bulk_create(pending, batch_size=BATCH_SIZE)
    pending.clear()


def _flush_updates(pending, username, dry_run):
    """
    Apply one batch of updates. Every field is overwritten, as lp_confirm_api
    does for a matched record — there is no "unchanged" case here.
    """
    if not pending:
        return
    if not dry_run:
        by_pk = dict(pending)
        objects = list(LogisticsPerformance.objects.filter(pk__in=list(by_pk)))
        fields = set()
        now = timezone.now()
        for obj in objects:
            for field, value in by_pk[obj.pk].items():
                setattr(obj, field, value)
                fields.add(field)
            obj.updated_by = username
            obj.updated_at = now
        if objects:
            fields.update({'updated_by', 'updated_at'})
            with transaction.atomic():
                LogisticsPerformance.objects.bulk_update(
                    objects, sorted(fields), batch_size=BATCH_SIZE)
    pending.clear()


def process_lp_upload(upload, username=None, creator=None):
    """
    Check (dry_run) or import one saved LP sheet, reporting progress as it
    goes. Never raises: a failure is recorded on the job row as FAILED, because
    the caller is a worker nobody is watching.
    """
    # Imported here, not at module scope: views imports this package, so a
    # top-level import would be circular.
    from ..views import (
        LP_REJECT_HEADERS, _compute_lp_fields, _get_master_data_by_courier,
        _load_lp_masters, _lp_key, _lp_model_fields, _lp_row_status,
        _normalize_lp_row, _validate_lp_row,
    )

    creator = creator or username or ''

    _mark(upload, phase=LPUpload.Phase.READING,
          status=LPUpload.Status.PROCESSING,
          started_at=timezone.now(), pct=0)

    try:
        _mark(upload, phase=LPUpload.Phase.PREPARING, pct=10)
        masters = _load_lp_masters()
        existing = _load_existing_keys()
        # One query per courier/mode, not one per row.
        tat_lookup = functools.lru_cache(maxsize=None)(_get_master_data_by_courier)

        _mark(upload, phase=LPUpload.Phase.VALIDATING, pct=15)

        dry_run = upload.dry_run
        seen = set()
        counts = dict(created=0, updated=0, duplicate=0, error=0)
        problems = []                             # a few, for the on-screen note
        rejects = _RejectSheet(LP_REJECT_HEADERS)  # all of them, for the download
        samples = _SampleRows(fields=SAMPLE_FIELDS)
        to_create, to_update = [], []
        processed = 0

        for raw in _read_rows(upload):
            processed += 1
            row_no = processed + 1                # the header is row 1
            data = _normalize_lp_row(raw)

            # Blank rows are skipped, as in the preview.
            if not any(str(v).strip() for v in data.values()):
                continue

            errors = _validate_lp_row(data, masters)
            _compute_lp_fields(data, master_lookup=tat_lookup)
            key = _lp_key(data)
            status, message = _lp_row_status(errors, key, seen, existing)

            if status == 'error':
                counts['error'] += 1
                rejects.add(row_no, message, data)
                samples.add(row_no, status, message, data)
                if len(problems) < 20:
                    problems.append('Row %d: %s' % (row_no, message))
            elif status == 'duplicate':
                counts['duplicate'] += 1
                samples.add(row_no, status, message, data)
            else:
                fields = _lp_model_fields(data, creator)
                if status == 'update':
                    counts['updated'] += 1
                    to_update.append((existing[key], fields))
                    samples.add(row_no, status, message, data)
                else:
                    counts['created'] += 1
                    to_create.append(LogisticsPerformance(
                        docket_no=data.get('docket_no', ''),
                        billing_doc=data.get('billing_doc', ''),
                        created_by=username, updated_by=username,
                        **fields,
                    ))

            if len(to_create) >= BATCH_SIZE:
                _flush_creates(to_create, dry_run)
            if len(to_update) >= BATCH_SIZE:
                _flush_updates(to_update, username, dry_run)

            if processed % BATCH_SIZE == 0:
                total = max(upload.total_rows, processed)
                _mark(upload, processed=processed,
                      pct=_phase_pct('VALIDATING', processed, total),
                      total_rows=total,
                      created_count=counts['created'],
                      updated_count=counts['updated'],
                      duplicate_count=counts['duplicate'],
                      error_count=counts['error'])

        _mark(upload, phase=LPUpload.Phase.WRITING, pct=60,
              total_rows=processed, processed=processed)

        _flush_creates(to_create, dry_run)
        _flush_updates(to_update, username, dry_run)

        rejects.save_to(upload)
        upload.sample_rows = samples.rows
        upload.save(update_fields=['sample_rows'])

        if dry_run:
            summary = ('Checked only — nothing was written. %d would be '
                       'created, %d would be updated, %d duplicate rows in '
                       'the file, %d rejected.'
                       % (counts['created'], counts['updated'],
                          counts['duplicate'], counts['error']))
        else:
            summary = ('%d created, %d updated, %d duplicate rows skipped, '
                       '%d rejected.'
                       % (counts['created'], counts['updated'],
                          counts['duplicate'], counts['error']))

        if problems:
            summary += '\n\nExamples of rejected rows:\n' + '\n'.join(problems)
            if counts['error'] > len(problems):
                summary += ('\n\nAll %d rejected rows, with the reason for '
                            'each, are in the download.' % counts['error'])

        _mark(upload, phase=LPUpload.Phase.DONE,
              status=LPUpload.Status.COMPLETED, pct=100,
              processed=processed, total_rows=processed,
              created_count=counts['created'], updated_count=counts['updated'],
              duplicate_count=counts['duplicate'], error_count=counts['error'],
              message=summary, finished_at=timezone.now())

    except Exception as exc:                      # noqa: BLE001 — see docstring
        logger.exception('LP upload %s failed', upload.pk)
        _mark(upload, status=LPUpload.Status.FAILED,
              message='Import failed: %s' % exc, finished_at=timezone.now())

    return upload.status
