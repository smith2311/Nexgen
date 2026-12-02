"""
Bulk Location Master import.

WHY THIS EXISTS
───────────────
The original upload validated one row at a time, and each row cost five
database round trips — four of them checking lookup tables holding 349, 6, 4
and 36 rows. On a 688,550-row sheet that is 3.4 million queries. Measured on
the real file: about 2.5 hours, before a single record was written, with the
whole 260 MB preview then stuffed into one session row and shipped to the
browser as a single JSON response.

Three changes, in order of how much they matter:

  1. The lookup tables are read ONCE into Python sets. A set membership test
     is not a query; it is a hash lookup that costs nothing and never touches
     the network. This alone measured 686x faster on 2,000 real rows.

  2. The existing-record check is also preloaded — one query for every stored
     key, instead of one query per uploaded row. That matters more than it
     looks: ``__iexact`` wraps the column in UPPER(), so it cannot use the
     ``uniq_active_pincode`` index and Postgres falls back to a sequential
     scan. Per-row, against a full table, that is quadratic.

  3. Rows are written with bulk_create/bulk_update in batches, inside one
     transaction per batch, rather than one INSERT or UPDATE each.

Rows are processed in chunks so memory stays flat whatever the file size —
what is held for the whole run is two sets of keys, not the rows themselves.

WHAT IS DELIBERATELY UNCHANGED
──────────────────────────────
Every validation rule and every error message is the one the preview screen
already produced. The helpers are imported from views rather than copied, so
there is exactly one definition of what a valid row is and the two paths
cannot drift apart.
"""
import logging
from io import BytesIO as _BytesIO

from django.db import transaction
from django.utils import timezone

from ..models import (
    CourierMaster, LocationUpload, ModeMaster, PincodeMaster, StateMaster,
    ZoneMaster,
)

logger = logging.getLogger("logistics_performance")

# Rows per write batch. Big enough that the per-statement overhead disappears,
# small enough that a batch's objects are not a memory problem and progress
# still moves visibly on the bar.
BATCH_SIZE = 2000

# How many rows of each kind (update, duplicate, rejected) the check pass puts
# on screen. The rest stay in the downloadable workbook: a table is for
# scanning what went wrong, and nobody scans the 39,000th row of one. Per kind,
# so a sheet that updates everything cannot push the rejects off the list.
SAMPLE_LIMIT = 500

# Progress is a database write, so it is not done per row. Every batch is
# frequent enough for a bar that looks alive on a file of any size.
_PHASE_SPAN = {          # (start%, end%) each phase occupies on the bar
    'READING':    (0, 10),
    'PREPARING':  (10, 15),
    'VALIDATING': (15, 60),
    'WRITING':    (60, 100),
}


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
        'total_rows', 'created_count', 'updated_count', 'unchanged_count',
        'duplicate_count', 'error_count', 'started_at', 'finished_at',
        'updated_at',
    ])


def _phase_pct(phase, done, total):
    lo, hi = _PHASE_SPAN[phase]
    if not total:
        return lo
    return lo + (hi - lo) * min(done, total) / total


def _read_rows(upload):
    """
    Stream the saved file into dicts, one per row.

    read_only=True keeps openpyxl from building the whole sheet in memory;
    the generator means the caller decides how many rows exist at once.
    """
    import csv
    import io as _io

    from openpyxl import load_workbook

    name = (upload.original_name or '').lower()
    upload.file.open('rb')
    try:
        if name.endswith('.csv'):
            text = upload.file.read().decode('utf-8-sig', errors='replace')
            for row in csv.DictReader(_io.StringIO(text)):
                yield {(k or '').strip().lower(): (v or '').strip()
                       for k, v in row.items()}
            return

        workbook = load_workbook(_io.BytesIO(upload.file.read()),
                                 read_only=True, data_only=True)
        sheet = workbook.active
        rows = sheet.iter_rows(values_only=True)
        try:
            header = next(rows)
        except StopIteration:
            return
        headers = [str(c).strip().lower() if c is not None else ''
                   for c in header]
        for row in rows:
            if not any(c is not None and str(c).strip() != '' for c in row):
                continue
            yield {
                headers[i] if i < len(headers) else 'col_%d' % i:
                    (str(v).strip() if v is not None else '')
                for i, v in enumerate(row)
            }
    finally:
        upload.file.close()


def _courier_maps():
    """
    (code -> canonical name, ambiguous codes) from the Courier Master.

    The code alone identifies the courier, so a row is judged on its code and
    the name it carries is replaced with the master's spelling — an uploader
    typing "Bluedart" where the master says "Blue Dart" should not lose the
    row over it.

    CourierMaster's unique_together is (code, name), not code alone, so
    nothing stops one code from carrying several names. Where that has
    happened there is no single answer to "what is this code called", so the
    code is collected as ambiguous and _validate refuses rows using it rather
    than picking one of the spellings at random.
    """
    names, ambiguous = {}, set()
    for code, name in (CourierMaster.objects.filter(is_deleted=False)
                       .values_list('courier_code', 'courier_name')):
        key = (code or '').strip().lower()
        if not key:
            continue
        existing = names.get(key)
        if existing is None:
            names[key] = (name or '').strip()
        elif existing.lower() != (name or '').strip().lower():
            ambiguous.add(key)
    return names, ambiguous


def _load_masters():
    """Every lookup table, once. The whole point of this module."""
    courier_names, courier_ambiguous = _courier_maps()
    return {
        'courier_names': courier_names,
        'courier_ambiguous': courier_ambiguous,
        'zones': {
            (z or '').lower() for z in ZoneMaster.objects
            .filter(is_deleted=False).values_list('zone', flat=True)
        },
        'modes': {
            (m or '').lower() for m in ModeMaster.objects
            .filter(is_deleted=False).values_list('mode', flat=True)
        },
        'states': {
            (s or '').lower() for s in StateMaster.objects
            .filter(is_deleted=False).values_list('state', flat=True)
        },
        # state -> zone from the State & Zone Master; see _validate.
        'state_zones': {
            (s or '').strip().lower(): z for s, z in StateMaster.objects
            .filter(is_deleted=False).exclude(zone='')
            .values_list('state', 'zone')
        },
    }


def _load_existing_keys():
    """
    key -> pk for every ACTIVE stored row.

    Only the key and the primary key are held; the rows themselves are fetched
    a batch at a time when one actually needs updating. On 600,000 stored rows
    this is tens of megabytes, against the 260 MB the old flow put in a session.
    """
    return {
        _key(name, pincode, courier_code, mode): pk
        for pk, name, pincode, courier_code, mode in
        PincodeMaster.objects.filter(is_deleted=False)
        .values_list('id', 'name', 'pincode', 'courier_code', 'mode')
    }


def _key(name, pincode, courier_code, mode):
    """
    The upload control's duplicate key: name + pincode + courier_code + mode.

    Keyed on the CODE, not the name. The code is what identifies a courier —
    the name is display text the Courier Master owns and can restyle at any
    time. While the name was in the key, renaming "Bluedart" to "Blue Dart" in
    the master silently re-keyed every stored row that used it, so the next
    upload of the same sheet matched nothing and inserted a second copy of the
    whole file.
    """
    return '|'.join([
        (name or '').strip().lower(),
        (pincode or '').strip(),
        (courier_code or '').strip().lower(),
        (mode or '').strip().lower(),
    ])


def _validate(data, masters):
    """
    The preview screen's rules, evaluated against preloaded sets.

    Same checks, same order, same wording — see _build_location_preview.
    """
    errors = []

    if not data['name']:
        errors.append('Missing name')

    pincode = data['pincode']
    if not pincode:
        errors.append('Missing pincode')
    else:
        pin = pincode[:-2] if pincode.endswith('.0') else pincode
        if not (pin.isdigit() and len(pin) == 6):
            errors.append("Pincode '%s' must be exactly 6 digits (numbers only)"
                          % pincode)

    if data['tat'] and not data['tat'].replace('.0', '').isdigit():
        errors.append("Invalid tat '%s' (must be a whole number)" % data['tat'])

    for field, label in (('rate', 'Rate'), ('min_weight', 'Min weight')):
        if data[field]:
            try:
                if float(data[field]) < 0:
                    errors.append("%s '%s' cannot be negative" % (label, data[field]))
            except ValueError:
                errors.append("Invalid %s '%s' (must be a number)"
                              % (label.lower(), data[field]))

    # The zone follows the state: the State & Zone Master's zone replaces
    # whatever the sheet says (same rule as _build_location_preview). A state
    # with no zone there yet keeps the row's own zone, checked below as before.
    data['zone'] = masters['state_zones'].get(data['state'].lower()) or data['zone']

    # Courier: the code decides. The name is whatever the master says it is,
    # so only a missing or unknown code can fail a row — see _canonical_courier.
    if not data['courier_code']:
        errors.append('Missing courier code')
    elif data['courier_code'].lower() in masters['courier_ambiguous']:
        errors.append("Courier code '%s' is in the Courier Master under more "
                      "than one name, so the name cannot be determined from "
                      "the code — fix the Courier Master first"
                      % data['courier_code'])
    elif data['courier_code'].lower() not in masters['courier_names']:
        errors.append("Courier code '%s' not in Courier Master"
                      % data['courier_code'])

    for field, bucket, label in (('zone', 'zones', 'Zone'),
                                 ('mode', 'modes', 'Mode'),
                                 ('state', 'states', 'State')):
        if not data[field]:
            errors.append('Missing %s' % field)
        elif data[field].lower() not in masters[bucket]:
            errors.append("%s '%s' not in %s Master" % (label, data[field], label))

    return errors


def _canonical_courier(data, masters):
    """
    Replace the row's courier name with the Courier Master's spelling.

    Returns True when the name actually changed, so the import can say how
    many it corrected. Called only on rows _validate has passed, which means
    the code is present, known and unambiguous — so the lookup cannot miss.

    The key no longer includes courier_name, so this no longer decides whether
    two rows collide — the code does that on its own. What it still decides is
    which spelling gets stored, so the master stays the single source of how a
    courier is written.
    """
    canonical = masters['courier_names'].get(data['courier_code'].lower())
    if canonical is None or canonical == data['courier_name']:
        return False
    data['courier_name'] = canonical
    return True


def process_location_upload(upload, username=None):
    """
    Validate and import one uploaded file, reporting progress as it goes.

    Never raises: a failure is recorded on the job row as FAILED with the
    reason, because the caller is a worker with nobody watching it and an
    exception there would leave the bar stuck at whatever it last showed.
    """
    # Imported here, not at module scope: views imports this package's
    # services, so a top-level import would be circular. Importing the real
    # helpers rather than copying them is what keeps the two paths honest.
    from ..views import (
        _location_incoming_values, _location_row_differs,
        _normalize_location_row,
    )

    _mark(upload, phase=LocationUpload.Phase.READING,
          status=LocationUpload.Status.PROCESSING,
          started_at=timezone.now(), pct=0)

    try:
        _mark(upload, phase=LocationUpload.Phase.PREPARING, pct=10)
        masters = _load_masters()
        existing = _load_existing_keys()

        _mark(upload, phase=LocationUpload.Phase.VALIDATING, pct=15)

        seen = set()                 # duplicate-within-this-file detection
        counts = dict(created=0, updated=0, unchanged=0, duplicate=0, error=0,
                      courier_fixed=0)
        problems = []                # a few examples, for the on-screen note
        rejects = _RejectSheet()     # all of them, for the download
        samples = _SampleRows()      # the first few hundred, for the screen
        dry_run = upload.dry_run
        to_create, to_update_pks = [], []
        processed = 0

        # Row number and data of rows that match a stored record, kept only
        # while the review table still has room for updates. Whether a match
        # really changes anything is only known when its batch is flushed.
        update_rows = {}

        def note_update(pk):
            hit = update_rows.get(pk)
            if hit is not None:
                samples.add(hit[0], 'update', 'Will update existing record',
                            hit[1])

        # total_rows is not known until the file has been walked; the bar uses
        # rows-processed against it, so it is filled in as an estimate and
        # corrected at the end rather than requiring a second pass.
        for data_raw in _read_rows(upload):
            processed += 1
            data = _normalize_location_row(data_raw)
            errors = _validate(data, masters)
            if not errors and _canonical_courier(data, masters):
                counts['courier_fixed'] += 1

            pin = data['pincode']
            if pin.endswith('.0'):
                pin = pin[:-2]
            key = _key(data['name'], pin, data['courier_code'], data['mode'])

            if errors:
                counts['error'] += 1
                reason = '; '.join(errors)
                rejects.add(processed + 1, reason, data)
                samples.add(processed + 1, 'error', reason, data)
                if len(problems) < 20:
                    problems.append('Row %d: %s' % (processed + 1, reason))
            elif key in seen:
                counts['duplicate'] += 1
                samples.add(processed + 1, 'duplicate',
                            'Duplicate row in file', data)
            else:
                seen.add(key)
                values = _location_incoming_values(data)
                pk = existing.get(key)
                if pk is None:
                    to_create.append(PincodeMaster(
                        name=data['name'], pincode=pin, mode=data['mode'],
                        created_by=username, updated_by=username, **values,
                    ))
                else:
                    to_update_pks.append((pk, values))
                    if samples.wants('update'):
                        update_rows[pk] = (processed + 1, data)

            if len(to_create) >= BATCH_SIZE:
                counts['created'] += _flush_creates(to_create, dry_run)
            if len(to_update_pks) >= BATCH_SIZE:
                done, same = _flush_updates(to_update_pks, username,
                                            _location_row_differs, dry_run,
                                            on_changed=note_update)
                update_rows.clear()
                counts['updated'] += done
                counts['unchanged'] += same

            if processed % BATCH_SIZE == 0:
                _mark(upload, processed=processed,
                      pct=_phase_pct('VALIDATING', processed,
                                     max(upload.total_rows, processed)),
                      total_rows=max(upload.total_rows, processed),
                      created_count=counts['created'],
                      updated_count=counts['updated'],
                      unchanged_count=counts['unchanged'],
                      duplicate_count=counts['duplicate'],
                      error_count=counts['error'])

        _mark(upload, phase=LocationUpload.Phase.WRITING, pct=60,
              total_rows=processed, processed=processed)

        counts['created'] += _flush_creates(to_create, dry_run)
        done, same = _flush_updates(to_update_pks, username,
                                    _location_row_differs, dry_run,
                                    on_changed=note_update)
        update_rows.clear()
        counts['updated'] += done
        counts['unchanged'] += same

        rejects.save_to(upload)
        # Updates join the list when their batch is flushed, so put it back
        # in file order.
        samples.rows.sort(key=lambda r: r['row'])
        upload.sample_rows = samples.rows
        upload.save(update_fields=['sample_rows'])

        if dry_run:
            summary = ('Checked only — nothing was written. '
                       '%d would be created, %d would be updated, %d already '
                       'match, %d duplicate rows in the file, %d rejected.'
                       % (counts['created'], counts['updated'],
                          counts['unchanged'], counts['duplicate'],
                          counts['error']))
        else:
            summary = ('%d created, %d updated, %d unchanged, %d duplicate '
                       'rows skipped, %d rejected.'
                       % (counts['created'], counts['updated'],
                          counts['unchanged'], counts['duplicate'],
                          counts['error']))

        # Said out loud rather than left to be noticed: these rows went in
        # with a courier name the uploader did not type.
        if counts['courier_fixed']:
            summary += ('\n\n%d courier name(s) were corrected to the Courier '
                        'Master spelling for the code given.'
                        % counts['courier_fixed'])

        if problems:
            summary += ('\n\nExamples of rejected rows:\n'
                        + '\n'.join(problems))
            if counts['error'] > len(problems):
                summary += ('\n\nAll %d rejected rows, with the reason '
                            'for each, are in the download below.'
                            % counts['error'])

        _mark(upload, phase=LocationUpload.Phase.DONE,
              status=LocationUpload.Status.COMPLETED, pct=100,
              processed=processed, total_rows=processed,
              created_count=counts['created'], updated_count=counts['updated'],
              unchanged_count=counts['unchanged'],
              duplicate_count=counts['duplicate'], error_count=counts['error'],
              message=summary, finished_at=timezone.now())

    except Exception as exc:                      # noqa: BLE001 — see docstring
        logger.exception('Location upload %s failed', upload.pk)
        _mark(upload, status=LocationUpload.Status.FAILED,
              message='Import failed: %s' % exc, finished_at=timezone.now())

    return upload.status


class _SampleRows:
    """
    The first SAMPLE_LIMIT rows of each kind that need a human decision.

    Updates, duplicates and rejects are kept — a new row has nothing to
    review, and listing 580,000 of them is what made the old preview
    unusable. Each kind stops collecting once full rather than growing, so
    the memory this costs is bounded no matter how bad the sheet is.
    """

    FIELDS = ('name', 'pincode', 'state', 'zone', 'courier_code',
              'courier_name', 'mode')

    def __init__(self, limit=SAMPLE_LIMIT, fields=None):
        self.limit = limit
        # Another upload (Logistics Performance) keeps its own columns.
        self.fields = fields or self.FIELDS
        self.rows = []
        self.total = 0
        self.kept = {}

    def wants(self, status):
        return self.kept.get(status, 0) < self.limit

    def add(self, row_number, status, reason, data):
        self.total += 1
        if not self.wants(status):
            return
        self.kept[status] = self.kept.get(status, 0) + 1
        self.rows.append({
            'row':     row_number,
            'status':  status,
            'message': reason,
            'data':    {f: data.get(f, '') for f in self.fields},
        })


class _RejectSheet:
    """
    Every rejected row, written out as it is found.

    write_only mode streams rows straight into the file instead of building a
    sheet in memory — it has to, because the worst case is that the whole
    upload is rejected, and holding 688,000 rows would be a bigger problem
    than the one this solves.

    The columns are the uploader's own, in their original order, with the row
    number and the reason in front. So the file opens in Excel, sorts by
    reason, gets fixed in place, and comes back as the next upload.
    """

    HEADERS = ['Row', 'Reason', 'name', 'state', 'zone',
               'pincode', 'courier_code', 'courier_name', 'mode', 'rate',
               'tat', 'oda_nonoda', 'min_weight', 'service_type', 'is_active']

    def __init__(self, headers=None):
        # Another upload (Logistics Performance) passes its own columns; the
        # first two are always Row and Reason.
        if headers is not None:
            self.HEADERS = headers
        # The workbook is not created until something is actually rejected.
        # A clean import should not build one at all, and an unsaved
        # write-only workbook cannot be closed cleanly — openpyxl's streaming
        # writer raises from inside its own generator when asked to.
        self.book = None
        self.sheet = None
        self.count = 0

    def _open(self):
        from openpyxl import Workbook
        self.book = Workbook(write_only=True)
        self.sheet = self.book.create_sheet('Rejected rows')
        self.sheet.append(self.HEADERS)

    def add(self, row_number, reason, data):
        if self.book is None:
            self._open()
        self.sheet.append(
            [row_number, reason] + [data.get(h, '') for h in self.HEADERS[2:]]
        )
        self.count += 1

    def save_to(self, upload):
        """Attach the workbook to the job. No rejects means no file."""
        if self.book is None:
            return
        from django.core.files.base import ContentFile
        buffer = _BytesIO()
        self.book.save(buffer)
        upload.rejects_file.save(
            'rejected_rows_%s.xlsx' % upload.pk,
            ContentFile(buffer.getvalue()),
            save=True,
        )


def _flush_creates(pending, dry_run=False):
    """Insert one batch and empty the list. Returns how many were written."""
    if not pending:
        return 0
    if not dry_run:
        with transaction.atomic():
            PincodeMaster.objects.bulk_create(pending, batch_size=BATCH_SIZE)
    written = len(pending)
    pending.clear()
    return written


def _flush_updates(pending, username, differs, dry_run=False, on_changed=None):
    """
    Apply one batch of updates, skipping rows whose values already match.

    The stored rows are fetched in a single query for the batch — the point of
    holding only (key -> pk) is that this is the only place a full row is
    needed, and then only for rows that actually matched something.

    on_changed, if given, is called with the pk of every row that really
    changes — this is the first point that is known, so the review table
    learns about updates here rather than when the row was read.
    """
    if not pending:
        return 0, 0

    by_pk = dict(pending)
    objects = list(PincodeMaster.objects.filter(pk__in=list(by_pk)))
    changed, unchanged, fields = [], 0, set()

    for obj in objects:
        values = by_pk.get(obj.pk) or {}
        if not differs(values, obj):
            unchanged += 1
            continue
        for field, value in values.items():
            setattr(obj, field, value)
            fields.add(field)
        obj.updated_by = username
        obj.updated_at = timezone.now()
        changed.append(obj)
        if on_changed is not None:
            on_changed(obj.pk)

    if changed and not dry_run:
        fields.update({'updated_by', 'updated_at'})
        with transaction.atomic():
            PincodeMaster.objects.bulk_update(changed, sorted(fields),
                                              batch_size=BATCH_SIZE)
    pending.clear()
    return len(changed), unchanged
