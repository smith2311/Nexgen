"""3PL consignment — the documents of the consignment flow, and who is responsible.

Each document belongs to one stage — four uploads in all:

    shipped ──▶ delivered ──▶ used ──────▶ invoiced
    delivery    proof of      usage form    sales
    note (3PL)  delivery      / PO          invoice

Every outbound delivery note needs the 3PL partner's delivery note document
(from the consignment fill-up) and a proof of delivery. Every day a hospital
uses consigned stock in surgery needs a usage form (or the hospital's PO) and
a sales invoice — one file may cover several days. Whatever is missing is
pending, and threepl_tracker sorts it into the bucket of the salesperson
responsible.

Documents and the salesperson hang on a delivery note's number, or on
(hospital, day) — never on shipment lines or single consumption entries — so
no re-upload can drop them (DeliveryNote says why). They arrive with a
manual entry, alongside an Excel upload, or later from the dashboard.
"""

import os
import re

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Count, Q

from . import masters
from . import stock
from .models import Consumption, DeliveryNote, Document, ShipmentLine

KINDS = {"dn": "Delivery note (3PL)", "pod": "Proof of delivery", "usage": "Usage form / PO",
         "invoice": "Sales invoice"}
NOTE_KINDS = ("dn", "pod")  # per delivery note
DAY_KINDS = ("usage", "invoice")  # per hospital and day of use
FILE_COLUMNS = {"dn": "DN FILE", "pod": "POD FILE"}  # a Shipments Report's columns naming them

SALESPERSON_FIELDS = ("salesperson_name", "salesperson_email", "salesperson_phone")
SALESPERSON_LIMITS = {"salesperson_name": 150, "salesperson_email": 254, "salesperson_phone": 50}

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_FILES = 10  # attached from a form or dialog
MAX_BULK_FILES = 99  # dropped with one Excel — Django refuses more than 100 files a request
# The only files accepted, and the type each is served back as — never the
# type the browser claimed, so a renamed file cannot be served as something else.
FILE_TYPES = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".heic": "image/heic",
}
ACCEPT = ",".join(FILE_TYPES)
# A file dropped with a Shipments Report but not named in its DN FILE / POD
# FILE columns is matched by its own name: POD_122931.pdf is that note's proof
# of delivery; DN_122931.pdf, or just 122931.pdf as the 3PL sends it, its
# delivery note.
NAME_RE = re.compile(r"^(?:(?P<kind>pod|dn)[\s_.-]*)?(?P<dn>[A-Za-z0-9]+)", re.IGNORECASE)


def _user(user):
    return user if getattr(user, "is_authenticated", False) else None


def _text(value, limit):
    return " ".join(str(value or "").split())[:limit]


# ── Salesperson ──────────────────────────────────────────────────────────────
def email_ok(email):
    try:
        validate_email(email)
    except ValidationError:
        return False
    return True


def clean_salesperson(data):
    """{field: text} from a form; a malformed e-mail is refused."""
    values = {f: _text(data.get(f), SALESPERSON_LIMITS[f]) for f in SALESPERSON_FIELDS}
    email = values["salesperson_email"]
    if email and not email_ok(email):
        raise ValueError(f"Salesperson e-mail '{email}' is not a valid address.")
    return values


def set_salesperson(delivery_note, values, user):
    note, _ = DeliveryNote.objects.get_or_create(delivery_note=delivery_note)
    for f in SALESPERSON_FIELDS:
        setattr(note, f, values.get(f, ""))
    note.updated_by = _user(user)
    note.save()
    masters.remember(values, user)  # the salesperson master follows every change
    return note


@transaction.atomic
def set_account_salesperson(hospital, values, overwrite, user):
    """Hand an account to a salesperson in the account master (a blank name unassigns it).

    Notes naming nobody follow the account. With `overwrite`, notes naming
    someone else let go of their own name and follow it too. Returns how
    many notes let go.
    """
    notes = set(
        ShipmentLine.objects.filter(consignee__display_name=hospital, is_current=True)
        .values_list("delivery_note", flat=True)
    )
    if not notes:
        raise ValueError(f"No 3PL hospital called {hospital!r}.")
    person = masters.remember(values, user)
    masters.assign(hospital, person, user)
    if not overwrite:
        return 0
    named = DeliveryNote.objects.filter(delivery_note__in=notes).exclude(salesperson_name="")
    if person is not None:
        named = named.exclude(salesperson_name__iexact=person.name)
    return named.update(salesperson_name="", salesperson_email="", salesperson_phone="", updated_by=_user(user))


EMPTY_NOTE = {"salesperson": "", "salesperson_email": "", "salesperson_phone": "", "dn": 0, "pod": 0}
EMPTY_DAY = {"usage": 0, "invoice": 0}


def note_info():
    """{delivery note: salesperson + its documents on file, by kind} for every note with anything recorded."""
    rows = DeliveryNote.objects.annotate(
        dn_docs=Count("documents", filter=Q(documents__kind="dn")),
        pod_docs=Count("documents", filter=Q(documents__kind="pod")),
    ).values_list("delivery_note", "salesperson_name", "salesperson_email", "salesperson_phone", "dn_docs", "pod_docs")
    return {
        dn: {"salesperson": name, "salesperson_email": email, "salesperson_phone": phone, "dn": dn_docs, "pod": pod}
        for dn, name, email, phone, dn_docs, pod in rows
    }


def day_document_counts():
    """{(hospital, day): {"usage": n, "invoice": n}} — the documents on file for each day of use."""
    rows = (
        Document.objects.filter(kind__in=DAY_KINDS)
        .values("consignee__display_name", "usage_date", "kind")
        .annotate(n=Count("id"))
    )
    counts = {}
    for r in rows:
        counts.setdefault((r["consignee__display_name"], r["usage_date"]), dict(EMPTY_DAY))[r["kind"]] = r["n"]
    return counts


# ── Files ────────────────────────────────────────────────────────────────────
def _looks_like(ext, head):
    """Does the file start the way its extension says it should?"""
    if ext == ".pdf":
        return head.startswith(b"%PDF")
    if ext in (".jpg", ".jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext == ".png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == ".webp":
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    if ext == ".heic":
        return head[4:8] == b"ftyp"
    return False


def read_files(files, max_files=MAX_FILES):
    """Check uploaded files before anything is saved. Returns [(name, content type, bytes)]."""
    files = [f for f in files if f]
    if len(files) > max_files:
        raise ValueError(f"Attach at most {max_files} files at a time.")
    checked = []
    for f in files:
        name = os.path.basename(getattr(f, "name", "") or "file")[:255]
        ext = os.path.splitext(name)[1].lower()
        if ext not in FILE_TYPES:
            raise ValueError(f"{name}: attach a PDF or a photo (JPG, PNG, WEBP, HEIC).")
        if (getattr(f, "size", 0) or 0) > MAX_FILE_BYTES:
            raise ValueError(f"{name} is larger than 10 MB.")
        data = f.read()
        if not _looks_like(ext, data[:16]):
            raise ValueError(f"{name} is not a readable {ext[1:].upper()} file.")
        checked.append((name, FILE_TYPES[ext], data))
    return checked


def _store(kind, files, user, **target):
    """Save the files that are not on file yet; the same name and size twice is one document."""
    seen = set(Document.objects.filter(kind=kind, **target).values_list("original_filename", "file_size"))
    stored = []
    for name, content_type, data in files:
        if (name, len(data)) in seen:
            continue  # a sheet sent again with its files
        seen.add((name, len(data)))
        stored.append(Document.objects.create(
            kind=kind, original_filename=name, content_type=content_type, file_size=len(data), file_data=data,
            uploaded_by=_user(user), **target,
        ))
    return stored


@transaction.atomic
def attach_to_note(delivery_note, kind, files, user):
    """Store checked files (from read_files) as a note's delivery note (3PL) or proof of delivery."""
    if kind not in NOTE_KINDS:
        raise ValueError("A delivery note takes the 3PL's delivery note and its proof of delivery; usage forms "
                         "and sales invoices belong to the days of use.")
    if not ShipmentLine.objects.filter(delivery_note=delivery_note).exists():
        raise ValueError(f"No delivery note {delivery_note} on file.")
    note, _ = DeliveryNote.objects.get_or_create(delivery_note=delivery_note)
    return _store(kind, files, user, delivery_note=note)


@transaction.atomic
def attach_to_days(hospital, days, kind, files, user):
    """Store checked files as the usage form / PO or sales invoice of a hospital's days of use.

    One file often covers several days (a monthly invoice, a PO for a week),
    so each day named gets it.
    """
    if kind not in DAY_KINDS:
        raise ValueError("A day of use takes a usage form / PO or a sales invoice.")
    days = sorted(set(days))
    if not days:
        raise ValueError("Choose the day(s) of use.")
    used = set(Consumption.objects.filter(consignee__display_name=hospital, consumption_date__in=days,
                                                 voided=False).values_list("consumption_date", flat=True))
    missing = [d for d in days if d not in used]
    if missing:
        raise ValueError(f"No surgery use recorded at {hospital} on " + ", ".join(f"{d:%d.%m.%Y}" for d in missing) + ".")
    consignee = stock._group_consignee(hospital)
    return [doc for day in days for doc in _store(kind, files, user, consignee=consignee, usage_date=day)]


def document_row(d):
    user = d.uploaded_by
    return {
        "id": d.id,
        "kind": d.kind,
        "kind_label": KINDS.get(d.kind, d.kind),
        "filename": d.original_filename,
        "content_type": d.content_type,
        "size": d.file_size,
        "uploaded_at": d.uploaded_at.isoformat(),
        "uploaded_by": (user.get_full_name() or user.username) if user else "",
    }


def _listing():
    # file_data stays out of every listing; files are fetched one at a time.
    return Document.objects.select_related("uploaded_by").defer("file_data")


def note_documents(delivery_note):
    out = {kind: [] for kind in NOTE_KINDS}
    for d in _listing().filter(kind__in=NOTE_KINDS, delivery_note__delivery_note=delivery_note):
        out[d.kind].append(document_row(d))
    return out


def day_documents(hospital, day):
    out = {kind: [] for kind in DAY_KINDS}
    for d in _listing().filter(kind__in=DAY_KINDS, consignee__display_name=hospital, usage_date=day):
        out[d.kind].append(document_row(d))
    return out


# ── Files dropped with an Excel upload ───────────────────────────────────────
def match_note_files(files, references, notes):
    """Pair files dropped with a Shipments Report to its delivery notes' documents.

    `references` is {(note, kind): {file names}} from the DN FILE and POD FILE
    columns; `notes` the notes the upload loaded. A file no column names is
    matched by its own name: POD_<note> for a proof of delivery, DN_<note> or
    the bare note number for the 3PL's delivery note. Returns
    ([(note, kind, file)], warnings).
    """
    by_name = {}
    for f in files:
        by_name.setdefault(f[0].casefold(), f)
    pairs, used, warnings = [], set(), []
    for (dn, kind), names in sorted(references.items()):
        for name in sorted(names):
            f = by_name.get(name.casefold())
            if f:
                pairs.append((dn, kind, f))
                used.add(name.casefold())
            else:
                warnings.append(f"{FILE_COLUMNS[kind]} '{name}' of delivery note {dn} was not among the uploaded "
                                f"files — its {KINDS[kind].lower()} is still pending")
    for key, f in by_name.items():
        if key in used:
            continue
        m = NAME_RE.match(os.path.splitext(f[0])[0])
        if m and m["dn"] in notes:
            pairs.append((m["dn"], "pod" if (m["kind"] or "").lower() == "pod" else "dn", f))
        else:
            warnings.append(f"{f[0]} matches no delivery note in this upload — not attached. Name it DN_<note> or "
                            "POD_<note>, or list it in the DN FILE / POD FILE column. Usage forms and sales "
                            "invoices go with a Usage sheet.")
    return pairs, warnings
