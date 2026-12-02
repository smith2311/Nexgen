"""Uploads sent in 25 MB pieces, so a large file goes up with a real progress bar.

A browser posting one 100 MB file in one request gets one opaque wait: no
progress, and a dropped connection at 95 % starts it all again. Here the page
slices the file (``static/js/chunked_upload.js``), posts the pieces in order to
:func:`receive`, and shows how much has gone up after each one. When the last
piece lands, the page posts its normal upload form with the ``upload_id``
instead of the file, and the view picks the assembled file up with
:func:`claim` — so everything after the upload (validation, reading,
importing) is unchanged.

The whole file is capped by :func:`max_total_bytes`, and each piece is capped
at :data:`CHUNK_BYTES`. A piece is checked for its position and its size, so a
missing or repeated piece cannot produce a silently corrupted file.

Pieces are kept per user under private media
(``PRIVATE_MEDIA_ROOT/chunked_uploads/<user id>/``), which core/urls.py never
serves, so a half-uploaded file cannot be fetched by URL. One
person can never claim another person's upload. Anything left unclaimed for
:data:`STALE_SECONDS` is removed the next time anyone starts an upload.

Each module wires :func:`receive` behind its own URL and permission check —
see ``reconciliation.views.upload_chunk`` and
``material_rework.views.upload_chunk``.
"""

import json
import math
import os
import re
import time

from django.conf import settings
from django.core.files import File
from django.http import JsonResponse

#: The size of every piece but the last.
CHUNK_BYTES = 25 * 1024 * 1024

#: Unclaimed uploads older than this are deleted.
STALE_SECONDS = 24 * 3600

#: The largest whole file accepted, whatever the piece size. Checked on the
#: server for the declared size and again against what actually arrives, so a
#: client that lies about the size, or keeps sending pieces, is refused. Set
#: CHUNKED_UPLOAD_MAX_BYTES in settings to change it.
DEFAULT_MAX_TOTAL_BYTES = 500 * 1024 * 1024


#: Uploads one person may have half-finished at once. Starting another drops
#: their oldest unfinished one, so pieces cannot be used to fill the disk by
#: starting upload after upload, and an abandoned upload never blocks a new one.
MAX_OPEN_UPLOADS = 3


def _drop_oldest_open_uploads(user, keep, current):
    folder = _user_dir(user)
    parts = sorted(
        (os.path.join(folder, name) for name in os.listdir(folder)
         if name.endswith(".part") and name != current),
        key=os.path.getmtime,
    )
    for part in parts[:max(0, len(parts) - keep)]:
        for path in (part, part[:-len(".part")] + ".json"):
            try:
                os.remove(path)
            except OSError:
                pass


def max_total_bytes():
    return int(getattr(settings, "CHUNKED_UPLOAD_MAX_BYTES", DEFAULT_MAX_TOTAL_BYTES))


#: Only spreadsheet uploads go through here.
ALLOWED_EXTENSIONS = (".xlsx", ".xlsm", ".xls", ".csv")

_UPLOAD_ID = re.compile(r"^[0-9a-f]{32}$")


def _root():
    private = getattr(settings, "PRIVATE_MEDIA_ROOT", None) or os.path.join(settings.MEDIA_ROOT, "private")
    return os.path.join(str(private), "chunked_uploads")


def _user_dir(user):
    return os.path.join(_root(), str(int(user.pk)))


def _paths(user, upload_id):
    base = os.path.join(_user_dir(user), upload_id)
    return base + ".part", base + ".json"


def _error(message, status=400):
    return JsonResponse({"ok": False, "error": message}, status=status)


def _read_meta(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def _write_meta(path, meta):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(meta, handle)
    os.replace(tmp, path)


def sweep_stale(now=None):
    """Delete pieces nobody claimed within :data:`STALE_SECONDS`."""
    now = now or time.time()
    root = _root()
    if not os.path.isdir(root):
        return
    for user_dir in os.listdir(root):
        folder = os.path.join(root, user_dir)
        if not os.path.isdir(folder):
            continue
        for name in os.listdir(folder):
            path = os.path.join(folder, name)
            try:
                if now - os.path.getmtime(path) > STALE_SECONDS:
                    os.remove(path)
            except OSError:
                pass


def receive(request):
    """Store one piece. The caller has already checked login and permission.

    Posted fields: ``upload_id`` (32 hex characters, chosen by the page),
    ``index`` (0-based), ``total_chunks``, ``size`` (bytes of the whole file),
    ``filename`` and the piece itself as ``chunk``.
    """
    upload_id = (request.POST.get("upload_id") or "").strip().lower()
    if not _UPLOAD_ID.match(upload_id):
        return _error("The upload could not be identified. Please try again.")
    try:
        index = int(request.POST.get("index", ""))
        total_chunks = int(request.POST.get("total_chunks", ""))
        size = int(request.POST.get("size", ""))
    except ValueError:
        return _error("The upload sent an invalid piece. Please try again.")
    filename = os.path.basename((request.POST.get("filename") or "").replace("\\", "/")).strip()
    piece = request.FILES.get("chunk")

    if not filename or not filename.casefold().endswith(ALLOWED_EXTENSIONS):
        return _error("Please choose a .xlsx or .csv file.")
    if size <= 0 or piece is None:
        return _error("The file is empty.")
    limit = max_total_bytes()
    if size > limit:
        return _error(f"The file is larger than the {limit // (1024 * 1024)} MB limit.", status=413)
    if total_chunks != max(1, math.ceil(size / CHUNK_BYTES)) or not 0 <= index < total_chunks:
        return _error("The upload sent an invalid piece. Please try again.")
    expected = CHUNK_BYTES if index < total_chunks - 1 else size - CHUNK_BYTES * (total_chunks - 1)
    if piece.size != expected:
        return _error("A piece of the file arrived incomplete. Please try again.")

    os.makedirs(_user_dir(request.user), exist_ok=True)
    part_path, meta_path = _paths(request.user, upload_id)

    if index == 0:
        sweep_stale()
        _drop_oldest_open_uploads(request.user, keep=MAX_OPEN_UPLOADS - 1,
                                  current=os.path.basename(part_path))
        meta = {"filename": filename, "size": size, "total_chunks": total_chunks, "received": 0}
        open(part_path, "wb").close()
    else:
        meta = _read_meta(meta_path)
        if not meta or meta["size"] != size or meta["total_chunks"] != total_chunks:
            return _error("This upload has expired. Please choose the file again.")
        if index < meta["received"]:
            # The page resent a piece it had no answer for. Already stored.
            return JsonResponse({"ok": True, "received": meta["received"],
                                 "total_chunks": total_chunks,
                                 "complete": meta["received"] == total_chunks})
        if index != meta["received"]:
            return _error("A piece of the file went missing. Please choose the file again.")

    with open(part_path, "ab") as handle:
        for block in piece.chunks():
            handle.write(block)
    meta["received"] = index + 1
    _write_meta(meta_path, meta)
    return JsonResponse({"ok": True, "received": meta["received"], "total_chunks": total_chunks,
                         "complete": meta["received"] == total_chunks})


def claim(user, upload_id):
    """The finished file as a Django ``File`` named after the original, or None.

    None when the id is malformed, belongs to someone else, or not every piece
    arrived. The caller should call :func:`discard` once it is done with it.
    """
    upload_id = (upload_id or "").strip().lower()
    if not user or not user.is_authenticated or not _UPLOAD_ID.match(upload_id):
        return None
    part_path, meta_path = _paths(user, upload_id)
    meta = _read_meta(meta_path)
    if not meta or meta.get("received") != meta.get("total_chunks"):
        return None
    try:
        if os.path.getsize(part_path) != meta["size"]:
            return None
        handle = open(part_path, "rb")
    except OSError:
        return None
    return File(handle, name=meta["filename"])


def discard(user, upload_id):
    """Delete an upload's pieces. Safe to call for an id that is already gone."""
    upload_id = (upload_id or "").strip().lower()
    if not user or not user.is_authenticated or not _UPLOAD_ID.match(upload_id):
        return
    for path in _paths(user, upload_id):
        try:
            os.remove(path)
        except OSError:
            pass
