"""
export_e2c/services/ingest.py

Upload → rows, for every dataset in datasets.DATASETS:

    file → worksheet + header located by content (sheet.locate_header)
         → each row parsed by header NAME, whole row kept as JSON
         → identity check (+ the dataset's own skip rule)
         → the dataset's storage strategy
         → counts + a plain-English report on the E2CUpload

A bad file never raises out of here: it ends as a FAILED upload with a message.
All writes for one file happen in a single transaction, so a file is either
fully applied or not at all.
"""
from __future__ import annotations

import hashlib
import logging

from django.db import transaction
from django.db.models.functions import Upper
from django.utils import timezone

from ..models import E2CUpload
from .sheet import SheetError, Workbook, locate_header, read_records

logger = logging.getLogger("export_e2c")

_BATCH = 2000
_IN_CHUNK = 500           # values per __in lookup (keeps every backend's parameter limit happy)
_MAX_NOTES = 25
MAX_STORED_ISSUES = 5000  # row issues kept on the upload (all are counted)


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ── Helpers ──────────────────────────────────────────────────────────────────
def _key_part(value):
    # SQL Server's default collation compared these case-insensitively and
    # the old pages turned NULLs into '' before comparing.
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip().casefold()
    return value


def _key(row, fields):
    return tuple(_key_part(row.get(f)) for f in fields)


def _chunks(seq, n):
    seq = list(seq)
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def _maxlens(model):
    return {f.name: f.max_length for f in model._meta.concrete_fields
            if f.get_internal_type() == "CharField" and f.max_length}


def _stamp(row, upload, username, now):
    row["upload"] = upload
    row["created_by"] = username
    row["updated_by"] = username
    row["created_at"] = now
    row["updated_at"] = now
    row["is_deleted"] = False
    return row


def _active_matching(model, field, values):
    """Active rows whose ``field`` equals one of ``values`` ignoring case, as
    the old SQL Server collation compared them (chunked)."""
    out = []
    wanted = {str(v).strip().upper() for v in values if v not in (None, "")}
    for chunk in _chunks(wanted, _IN_CHUNK):
        out.extend(model.objects.annotate(_match=Upper(field)).filter(_match__in=chunk))
    return out


def _bulk_insert(model, rows):
    concrete = {f.name for f in model._meta.concrete_fields} | {"upload"}
    objs = [model(**{k: v for k, v in r.items() if k in concrete}) for r in rows]
    for chunk in _chunks(objs, _BATCH):
        model.objects.bulk_create(chunk)
    return len(objs)


# ── Strategies ───────────────────────────────────────────────────────────────
def _snapshot(ds, rows, upload, username, now):
    """Keep every row under this upload. A session reads only its own
    uploads, so earlier files — and the sessions built on them — stay as they
    were."""
    _bulk_insert(ds.model, rows)
    return dict(inserted=len(rows)), f"{len(rows)} row(s) read."


def _insert_new(ds, rows, upload, username, now):
    """Insert a row only if no active row (or earlier row in this file) has its key."""
    seen = {
        _key({f: getattr(o, f) for f in ds.key}, ds.key)
        for o in _active_matching(ds.model, ds.key[0], {r[ds.key[0]] for r in rows})
    }
    fresh, dupes = [], 0
    for r in rows:
        k = _key(r, ds.key)
        if k in seen:
            dupes += 1
            continue
        seen.add(k)
        fresh.append(r)
    _bulk_insert(ds.model, fresh)
    return dict(inserted=len(fresh), duplicates=dupes), f"{len(fresh)} inserted, {dupes} duplicate(s) not inserted."


def _replace(ds, rows, upload, username, now):
    """The file is the whole list: it replaces the active rows. A key listed
    more than once keeps the values the file gives it most often (the first
    seen on a tie), so a sheet of repeated pairs reads as its mapping."""
    values = [c.field for c in ds.spec.cols if c.field not in ds.key]
    by_key = {}
    for r in rows:
        tally = by_key.setdefault(_key(r, ds.key), {})
        seen = tally.setdefault(_key(r, values), [0, r])
        seen[0] += 1
    chosen = [max(tally.values(), key=lambda seen: seen[0])[1] for tally in by_key.values()]
    conflicts = sum(1 for tally in by_key.values() if len(tally) > 1)
    retired = ds.model.objects.filter(is_deleted=False).update(
        is_deleted=True, deleted_by=username, deleted_at=now, updated_by=username, updated_at=now)
    _bulk_insert(ds.model, chosen)
    summary = (f"{len(chosen)} row(s) now in the list ({len(rows) - len(chosen)} repeat(s) folded"
               + (f", {conflicts} listed with more than one value — the most frequent kept" if conflicts else "")
               + f"); {retired} earlier row(s) replaced.")
    return dict(inserted=len(chosen), duplicates=len(rows) - len(chosen)), summary


STRATEGIES = {
    "snapshot": _snapshot,
    "insert_new": _insert_new,
    "replace": _replace,
}


def find_identical(kind, sha256):
    """An earlier completed upload of exactly this file, if any."""
    return (E2CUpload.objects.filter(kind=kind, file_sha256=sha256, status=E2CUpload.Status.COMPLETED)
            .order_by("-created_at", "-pk").first())


# ── Entry point ──────────────────────────────────────────────────────────────
def _fail(upload, message):
    upload.status = E2CUpload.Status.FAILED
    upload.message = message
    upload.save()
    return upload


def process_upload(upload: E2CUpload, dataset, username: str) -> E2CUpload:
    spec = dataset.spec
    upload.file_sha256 = file_sha256(upload.file.path)
    try:
        book = Workbook(upload.file.path)
    except SheetError as exc:
        return _fail(upload, str(exc))

    notes, rows, issues = [], [], []
    total = skipped = skipped_by_rule = issue_count = 0

    def note_issue(row, column, value, problem):
        nonlocal issue_count
        issue_count += 1
        if len(issues) < MAX_STORED_ISSUES:
            issues.append({"row": row, "column": column, "value": value, "problem": problem})
    try:
        try:
            sheet_name, header_idx, hm = locate_header(book, spec)
        except SheetError as exc:
            return _fail(upload, str(exc))

        upload.headers = [hm.key_by_col[i] for i in sorted(hm.key_by_col)]
        upload.column_map = hm.column_map
        upload.unmapped_headers = hm.unmapped
        upload.missing_columns = hm.missing
        upload.detected_columns = hm.detected_columns

        missing_required = hm.missing_required(spec)
        if missing_required:
            found = ", ".join(str(h) for h in hm.header_row if h not in (None, "")) or "none"
            return _fail(upload, (
                f"No {' / '.join(missing_required)} column found, so rows cannot be identified. "
                f"Spelling, spacing and position are flexible, but the column must be present. "
                f"Headers found on sheet '{sheet_name}': {found}."))

        required_labels = " / ".join(spec.by_field[f].header for f in spec.required)
        for excel_row, parsed, raw, cell_issues in read_records(
                book, sheet_name, header_idx, hm, _maxlens(dataset.model)):
            total += 1
            missing = [spec.by_field[f].header for f in spec.required if parsed.get(f) in (None, "")]
            if missing:
                skipped += 1
                note_issue(excel_row, ", ".join(missing), None, "identity value missing — row skipped")
                if len(notes) < _MAX_NOTES:
                    notes.append(f"Row {excel_row}: no {required_labels} — skipped.")
                continue
            reason = dataset.skip_row(parsed) if dataset.skip_row else None
            if reason:
                skipped_by_rule += 1
                note_issue(excel_row, "", None, reason)
                continue
            for column, value, problem in cell_issues:
                note_issue(excel_row, column, value, problem)
            parsed["raw"] = raw
            rows.append(parsed)
    finally:
        book.close()
    upload.issue_count = issue_count
    upload.row_issues = issues

    now = timezone.now()
    for r in rows:
        _stamp(r, upload, username, now)

    try:
        with transaction.atomic():
            counts, summary = STRATEGIES[dataset.strategy](dataset, rows, upload, username, now)
    except Exception as exc:  # noqa: BLE001 — surface any DB failure as a FAILED upload
        logger.exception("E2E %s upload %s failed", dataset.kind, upload.pk)
        upload.errors = len(rows)
        return _fail(upload, f"Nothing was saved — the database rejected the file: {exc}")

    upload.status = E2CUpload.Status.COMPLETED
    upload.total_rows = total
    upload.skipped = skipped + skipped_by_rule
    for k, v in counts.items():
        setattr(upload, k, v)

    lines = [
        summary,
        f"Read {total} data row(s) from sheet '{sheet_name}' (header on row {header_idx + 1}); "
        f"{skipped} skipped for having no {required_labels}"
        + (f", {skipped_by_rule} left out as marked deleted at source." if skipped_by_rule else "."),
        f"Matched {len(hm.column_map)} known column(s) by header name — column order does not matter. "
        f"{len(hm.unmapped)} other column(s) kept in each row's JSON"
        + (f": {', '.join(hm.unmapped[:15])}{' …' if len(hm.unmapped) > 15 else ''}." if hm.unmapped else "."),
    ]
    if hm.missing:
        lines.append(f"Not in this file, left blank: {', '.join(hm.missing)}.")
    cell_issue_count = issue_count - skipped - skipped_by_rule
    if cell_issue_count:
        lines.append(f"{cell_issue_count} cell(s) could not be read as their column expects — "
                     "see Row issues on the upload page.")
    earlier = (E2CUpload.objects.filter(kind=upload.kind, file_sha256=upload.file_sha256,
                                        status=E2CUpload.Status.COMPLETED)
               .exclude(pk=upload.pk).order_by("-created_at").first())
    if earlier:
        lines.append(f"This exact file was already uploaded on {timezone.localtime(earlier.created_at):%d %b %Y %H:%M}"
                     f" by {earlier.created_by or 'someone'}.")
    if notes:
        lines += ["", "First skipped rows:"] + notes
    upload.message = "\n".join(lines)
    upload.save()
    logger.info("E2E %s upload %s: %s", dataset.kind, upload.pk, summary)
    return upload
