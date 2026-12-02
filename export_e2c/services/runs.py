"""
export_e2c/services/runs.py

Generate — the module's one workflow: four files in, one stored session out.

    for each of the four files (datasets.SESSION_KINDS):
        a new file   → read into its own E2CUpload (services/ingest.py);
                       a file identical to an earlier upload reuses that upload
        no file      → reuse the latest completed upload of that kind
    all four ready   → refused if they are the latest dashboard's four files;
                       else build the E2E lines from exactly those uploads
                       (services/e2e.build_rows) and store them under a new
                       E2ERun, in one transaction

Reusing a file is for a dashboard that differs from the latest one in at least
one file, or for retrying after a failed attempt: a file that cannot be read
stops the run before anything is built, but the files that were read are kept,
so the next attempt only needs the one that failed. Files compare by content
(SHA-256), so uploading the same file again does not count as new.

Deleting a session also removes any upload no other session uses.
"""
from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field

from django.db import transaction
from django.utils import timezone

from ..datasets import DATASETS, SESSION_KINDS
from ..models import E2CUpload, E2EOrder, E2ERun
from . import e2e
from .ingest import find_identical, process_upload
from .sheet import SheetError, Workbook, locate_header

logger = logging.getLogger("export_e2c")

ALLOWED_EXT = (".xlsx", ".xlsm", ".xls")
_RUN_FIELD = {E2CUpload.Kind.ALL_ORDERS: "orders_upload", E2CUpload.Kind.ALLOCATION: "allocation_upload",
              E2CUpload.Kind.BILLING: "billing_upload", E2CUpload.Kind.SHIPMENT_DELIVERY: "shipment_upload"}


@dataclass
class Slot:
    """One of the four files, as the Generate page and the result show it."""
    kind: str
    upload: E2CUpload | None = None
    how: str = ""               # "new" | "same-file" | "reused"
    error: str = ""


@dataclass
class Outcome:
    run: E2ERun | None
    slots: dict = field(default_factory=dict)
    problem: str = ""           # why nothing was generated, when it is not one file's fault

    @property
    def errors(self):
        return {k: s.error for k, s in self.slots.items() if s.error}


def latest_upload(kind):
    return (E2CUpload.objects.filter(kind=kind, status=E2CUpload.Status.COMPLETED)
            .order_by("-created_at", "-pk").first())


def latest_run():
    return E2ERun.objects.order_by("-created_at", "-pk").first()


def same_file(a, b):
    """The same upload, or two uploads of byte-identical files."""
    if a is None or b is None:
        return False
    return a.pk == b.pk or (bool(a.file_sha256) and a.file_sha256 == b.file_sha256)


def unchanged_from(run, sources):
    """True when ``sources`` are exactly ``run``'s four files."""
    return run is not None and all(same_file(sources.get(kind), up) for kind, up in run.uploads)


def _sha256(django_file):
    h = hashlib.sha256()
    for chunk in django_file.chunks():
        h.update(chunk)
    django_file.seek(0)
    return h.hexdigest()


def sniff_kind(path):
    """The session file ``path`` looks like — every identity column present,
    most columns matched — or None."""
    try:
        book = Workbook(path)
    except SheetError:
        return None
    try:
        best = None
        for kind in SESSION_KINDS:
            spec = DATASETS[kind].spec
            try:
                _, _, hm = locate_header(book, spec)
            except SheetError:
                continue
            if hm.missing_required(spec):
                continue
            score = len(hm.column_map) / max(1, len(spec.by_field))
            if best is None or score > best[0]:
                best = (score, kind)
        return best[1] if best else None
    finally:
        book.close()


def _read_file(kind, django_file, username):
    slot = Slot(kind)
    if not django_file.name.lower().endswith(ALLOWED_EXT):
        slot.error = f"'{django_file.name}' is not an Excel file (.xlsx, .xlsm or .xls)."
        return slot
    sha = _sha256(django_file)
    same = find_identical(kind, sha)
    if same:
        slot.upload, slot.how = same, "same-file"
        return slot
    up = E2CUpload.objects.create(kind=kind, file=django_file, original_name=django_file.name,
                                  created_by=username, updated_by=username)
    try:
        process_upload(up, DATASETS[kind], username)
    except Exception as exc:  # noqa: BLE001 — a bad file must never 500 the page
        logger.exception("E2E %s upload %s failed", kind, up.pk)
        up.status, up.message = E2CUpload.Status.FAILED, f"Processing error: {exc}"
        up.save(update_fields=["status", "message", "updated_at"])
    if up.status != E2CUpload.Status.COMPLETED:
        slot.error = (up.message or "The file could not be read.").splitlines()[0]
        other = sniff_kind(up.file.path)
        if other and other != kind:
            slot.error += f" It looks like the {DATASETS[other].title} file — put it in that box."
        return slot
    slot.upload, slot.how = up, "new"
    return slot


def generate(files, username) -> Outcome:
    """``files``: {kind: UploadedFile or None}. Returns the new run (or None
    when a file is missing or unreadable) and what happened to each file."""
    out = Outcome(run=None)
    for kind in SESSION_KINDS:
        f = files.get(kind)
        if f:
            out.slots[kind] = _read_file(kind, f, username)
        else:
            up = latest_upload(kind)
            out.slots[kind] = Slot(kind, up, "reused") if up else Slot(
                kind, error=f"Choose the {DATASETS[kind].title} file — none has been uploaded before.")
    if out.errors:
        return out

    sources = {k: s.upload for k, s in out.slots.items()}
    latest = latest_run()
    if unchanged_from(latest, sources):
        out.problem = (f"These are the same four files as the latest dashboard "
                       f"({timezone.localtime(latest.created_at):%d %b %Y %H:%M}) — choose at least one new file.")
        return out
    rows = e2e.build_rows(sources=sources)
    links = e2e.shipment_links(rows)
    now = timezone.now()
    shipments = list(DATASETS[E2CUpload.Kind.SHIPMENT_DELIVERY].model.objects
                     .filter(upload=sources[E2CUpload.Kind.SHIPMENT_DELIVERY]).values_list("invoice_no", flat=True))
    shipment_links = {}
    for inv in shipments:
        key = e2e.invoice_key(inv)
        if key in links:
            shipment_links[key] = links[key]

    with transaction.atomic():
        run = E2ERun.objects.create(
            created_by=username, updated_by=username,
            **{_RUN_FIELD[k]: up for k, up in sources.items()},
            order_lines=len(rows),
            open_lines=sum(1 for r in rows if r["final_status"] == "Open"),
            delivered_lines=sum(1 for r in rows if r["step"] == 1),
            shipments=len(shipments),
            shipments_linked=len(shipment_links),
            shipment_links=shipment_links,
        )
        objs = []
        for r in rows:
            r = {k: v for k, v in r.items() if not k.startswith("_")}
            objs.append(E2EOrder(**r, run=run, created_by=username, updated_by=username,
                                 created_at=now, updated_at=now))
        E2EOrder.objects.bulk_create(objs, batch_size=2000)
    run.message = describe(out.slots)
    run.save(update_fields=["message", "updated_at"])
    out.run = run
    logger.info("E2E session %s: %s line(s), %s shipment(s)", run.pk, run.order_lines, run.shipments)
    return out


def describe(slots):
    lines = []
    for kind in SESSION_KINDS:
        s = slots[kind]
        name = DATASETS[kind].title
        when = f"{timezone.localtime(s.upload.created_at):%d %b %Y %H:%M}"
        if s.how == "new":
            lines.append(f"{name}: read {s.upload.original_name} ({s.upload.inserted} rows).")
        elif s.how == "same-file":
            lines.append(f"{name}: {s.upload.original_name} is the same file as the one uploaded {when} — reused it.")
        else:
            lines.append(f"{name}: no new file — reused {s.upload.original_name} from {when}.")
    return "\n".join(lines)


def upload_in_use(up):
    field = _RUN_FIELD.get(up.kind)
    return bool(field) and E2ERun.all_objects.filter(**{field: up}).exists()


def delete_run(run):
    """Remove a session: its lines, and each of its uploads no other session
    uses (rows, stored file and record). Returns the uploads removed."""
    removed = []
    with transaction.atomic():
        uploads = [up for _, up in run.uploads]
        run.lines.all().delete()
        run.delete()
        for up in uploads:
            if upload_in_use(up):
                continue
            DATASETS[up.kind].model.all_objects.filter(upload=up).delete()
            removed.append(up)
            up.delete()
    for up in removed:
        try:
            up.file.delete(save=False)
        except Exception:  # noqa: BLE001 — a missing file must not undo the delete
            logger.warning("E2E upload %s: stored file could not be removed", up.pk)
    return removed
