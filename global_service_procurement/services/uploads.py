"""
Global Service Procurement — the shared upload engine
─────────────────────────────────────────────────────────────────────────────
All three uploads (User Master, Domestic Purchase, Subsidiaries Purchase) run
the same two-step flow, which is the one the Grocery masters already use:

    POST .../upload/          parse + validate -> a preview, nothing written
    POST .../upload/confirm/  write the rows the preview marked importable
    POST .../upload/cancel/   throw the preview away

Nothing touches the database until confirm, so a file with a bad column is
rejected whole and a file with three bad rows imports the rest.

WHERE THE PREVIEW LIVES
Not in the session. A 35-column register can be tens of thousands of rows, and
Django's default session backend would put every one of them in a database row
that is written back on each request. The parsed preview is written to a JSON
file under MEDIA_ROOT/gsp_uploads/ instead, and only its token is held in the
session — so a preview cannot be confirmed by another user or another session,
and stale files are pruned on the next upload.

ROW STATUS
    new        will be inserted
    update     matches an existing row on the natural key; will be overwritten
    error      could not be parsed; will be skipped, with a per-column reason
    duplicate  identical in every column to an earlier row of the file or to
               a stored record (specs with ``detect_duplicates``); skipped
    review     a ``suggest`` column holds a value its master does not know —
               the uploader chooses a correction in the preview, and the row
               is imported with it or skipped

DUPLICATES ARE WHOLE-ROW DUPLICATES
The two purchase registers declare no natural key, because a register
genuinely repeats the same PR, PO and description across call-offs and
monthly billing lines, and keying on those lost real data. What they do
reject is a row identical in *every* column — same dates, same amounts, same
remarks — to an earlier line of the file or to a record already stored. That
is a sheet uploaded twice, not a call-off, and it is reported as "Duplicate"
with the row or record it repeats.

EVERY SKIPPED ROW KEEPS ITS REASON
The preview lists each skipped row with why; after the import the same list
— rejected, duplicate, and rows whose correction was declined — is kept as a
report the uploader can download as Excel (see ``report``).

WHAT DOES FAIL A ROW
  * a cell that cannot be parsed at all — a date column reading "TBD", a
    number column reading "to be confirmed", a value longer than the column
    holds;
  * a ``required`` column left blank;
  * an ``exists_in`` column naming something that is not in its master — on
    the Domestic register that is Coll. No. against the User Master, because
    a row whose Coll. No. belongs to nobody is a row nobody can see.

Those rows are skipped rather than silently emptied, and the preview names
the column, the value and the reason, so nothing disappears without the
uploader seeing why. The rest of the file still imports.

The User Master keeps its key. The specification requires an upsert on
Collective Number there, and one code has to mean one person.
"""
import json
import os
import time
import uuid
from decimal import Decimal

from django.conf import settings
from django.db import transaction

from ..columns import field_names, header_for_field
from . import category_master
from .excel import MAX_UPLOAD_BYTES, UploadError, coerce, read_workbook

# Rows sent to the browser for review. The import itself reads the file, not
# this slice, so a 20,000-row upload still imports in full — the preview grid
# just does not try to render all of it.
PREVIEW_LIMIT = 500

# How long an unconfirmed preview survives on disk.
PREVIEW_TTL_SECONDS = 6 * 60 * 60


def _preview_dir():
    path = os.path.join(settings.MEDIA_ROOT, "gsp_uploads")
    os.makedirs(path, exist_ok=True)
    return path


def _preview_path(token):
    # The token is generated here and is hex-only, but a path is still built
    # from a client-supplied string on confirm — so the basename is rebuilt
    # from scratch rather than joined, and anything unexpected fails the
    # isalnum check before it reaches the filesystem.
    if not token or not str(token).isalnum():
        return None
    return os.path.join(_preview_dir(), "{}.json".format(token))


def _prune_previews():
    """Drop preview files older than the TTL. Best effort — never raises."""
    cutoff = time.time() - PREVIEW_TTL_SECONDS
    try:
        for name in os.listdir(_preview_dir()):
            path = os.path.join(_preview_dir(), name)
            try:
                if os.path.getmtime(path) < cutoff:
                    os.remove(path)
            except OSError:
                continue
    except OSError:
        pass


def _report_path(token):
    if not token or not str(token).isalnum():
        return None
    return os.path.join(_preview_dir(), "report_{}.json".format(token))


# Session key holding the tokens whose reports this session may download.
REPORTS_SESSION_KEY = "gsp_upload_reports"


def _remember_report(request, token):
    held = [t for t in request.session.get(REPORTS_SESSION_KEY, []) if t != token]
    held.append(token)
    request.session[REPORTS_SESSION_KEY] = held[-20:]
    request.session.modified = True


def report(request, token):
    """
    The skipped-rows report for ``token``, or None.

    Only a token this session uploaded can be read, so one person cannot
    download another's rejected rows by guessing. After an import it is the
    final report written by commit; before one, the preview itself.
    """
    if token not in request.session.get(REPORTS_SESSION_KEY, []):
        return None
    for path in (_report_path(token), _preview_path(token)):
        if path and os.path.exists(path):
            with open(path, encoding="utf-8") as handle:
                stored = json.load(handle)
            rows = [r for r in stored.get("rows", [])
                    if r.get("status") not in ("new", "update")]
            return {"columns": stored.get("columns", []),
                    "label": stored.get("label", "rows"),
                    "rows": rows}
    return None


def _signature(values, fields):
    """One row's comparison form for the whole-row duplicate check."""
    out = []
    for field in fields:
        value = values.get(field)
        if value in (None, ""):
            out.append("")
        elif isinstance(value, Decimal):
            out.append(str(value.normalize()))
        elif hasattr(value, "isoformat"):
            out.append(value.isoformat())
        else:
            out.append(category_master.key(value))
    return tuple(out)


def _json_safe(value):
    """Decimals and dates -> strings, so the preview file is plain JSON."""
    if isinstance(value, Decimal):
        return str(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def with_lengths(columns, model):
    """
    Copy of ``columns`` with each text column's ``max_length`` filled in from
    the model.

    columns.py deliberately knows nothing about Django, and models.py
    deliberately knows nothing about the header names; this is the one place
    the two are put together, so a column that is 100 characters in the
    database is validated at 100 characters on upload without either file
    having to repeat the other's numbers.
    """
    limits = {}
    for field in model._meta.get_fields():
        limit = getattr(field, "max_length", None)
        if limit:
            limits[field.name] = limit

    out = []
    for column in columns:
        column = dict(column)
        limit = limits.get(column["field"])
        if limit:
            column["max_length"] = limit
        out.append(column)
    return out


class UploadSpec:
    """
    Everything that differs between the three uploads.

    key_fields    the natural key that decides insert vs update. An empty
                  tuple means "always insert", which is what both purchase
                  registers use: their sheets have no stable row identity, so
                  every line is a new record.
    required      fields that must carry a value for the row to be importable.
                  The User Master requires its Collective Number because that
                  is the unique join key; the Domestic register requires
                  Coll. No. because it is the row-level access key, and a row
                  without one is a row that appears on nobody's grid.
    exists_in     ``{field: (loader, note)}`` — a value in ``field`` must be
                  present in the set ``loader()`` returns, or the row fails
                  with "<Header>: "<value>" <note>". The loader is called once
                  per file, not once per row, and is a callable rather than a
                  set so this module never imports the master it checks
                  against: the caller states the rule, and a 20,000-row sheet
                  still costs one query.

                  Matching is case-insensitive on the stripped value, the
                  same way roles.scope_domestic_queryset matches a Coll. No.
                  with ``iexact`` — a sheet spelling it "hkp" means HKP.

                  A blank value is not checked here; that is what ``required``
                  is for, and reporting both against one empty cell would say
                  the same thing twice.
    detect_duplicates
                  True on a keyless register: a row identical in every column
                  to an earlier line of the file or to a stored record is
                  skipped as "duplicate". See the module docstring.
    suggest       ``{field: (loader, label, adder)}`` — the value in
                  ``field`` should be one of ``loader()`` (a list of names).
                  A match ignoring case and spacing is stored in the master's
                  spelling; anything else puts the row in "review", with the
                  closest names offered as corrections. ``adder(name)`` adds a
                  value to the master when the uploader chooses that instead.
                  An empty master checks nothing.
    enrich        ``(parsed_rows) -> None`` — called once with every parsed row
                  (``{"row", "values", "errors", …}``) after the cells are
                  read and checked, before duplicates are looked for. It may
                  change ``values`` and append to ``errors``. Subsidiaries
                  uses it to fetch exchange rates for the whole file in one
                  batch and work out the derived INR columns, so the preview
                  shows the figures that will be stored.
    reader        ``(file_obj, filename, columns) -> (rows, extra)`` in place
                  of excel.read_workbook. The lease registers use it: their
                  header is not on row 1 and one file carries a sheet per
                  financial year. Omitted, the one-sheet reader is used.
    """

    def __init__(self, model, columns, key_fields, sheet_name,
                 required=(), exists_in=None, label="rows", reader=None,
                 detect_duplicates=False, suggest=None, enrich=None):
        self.model = model
        self.columns = with_lengths(columns, model)
        self.key_fields = tuple(key_fields)
        self.sheet_name = sheet_name
        self.required = tuple(required)
        self.exists_in = dict(exists_in or {})
        self.label = label
        self.reader = reader
        self.detect_duplicates = detect_duplicates
        self.suggest = dict(suggest or {})
        self.enrich = enrich

    # ── parsing ─────────────────────────────────────────────────────────────

    def _key(self, values):
        """
        The natural-key tuple for one parsed row, or None when it has no
        usable key (every part blank) and must therefore be inserted.
        """
        if not self.key_fields:
            return None
        parts = []
        for field in self.key_fields:
            value = values.get(field)
            parts.append("" if value in (None, "") else str(value).strip().upper())
        return tuple(parts) if any(parts) else None

    def _existing_ids(self, keys):
        """
        Map natural key -> id for the keys present in this file.

        One query for the whole file rather than one per row: a 5,000-row
        upload used to mean 5,000 round trips, and the key columns are indexed
        precisely so this can be a single scan.
        """
        if not keys or not self.key_fields:
            return {}
        found = {}
        rows = self.model.objects.values("id", *self.key_fields)
        for row in rows.iterator(chunk_size=2000):
            key = tuple(
                "" if row[f] in (None, "") else str(row[f]).strip().upper()
                for f in self.key_fields
            )
            if key in keys and key not in found:
                found[key] = row["id"]
        return found

    def _read(self, file_obj, filename):
        """``(rows, extra_headers)`` from the file. Raises UploadError."""
        if file_obj.size > MAX_UPLOAD_BYTES:
            raise UploadError("File is larger than 10 MB.")
        if self.reader is not None:
            return self.reader(file_obj, filename, self.columns)
        return read_workbook(
            file_obj, filename, self.columns, sheet_name=self.sheet_name)

    def _suggest_masters(self):
        """
        The suggest masters, as ``{field: (choices, folded, label)}`` where
        ``folded`` maps a folded name to the master's spelling. An empty
        master is left out entirely: it checks nothing.
        """
        suggest = {}
        for field, (loader, label, _adder) in self.suggest.items():
            choices = list(loader())
            if choices:
                folded = {}
                for name in choices:
                    folded.setdefault(category_master.key(name), name)
                suggest[field] = (choices, folded, label)
        return suggest

    def _coerce_row(self, raw, headers):
        """Every cell of one row parsed for its column: ``(values, errors)``."""
        values, errors = {}, []
        for column in self.columns:
            field = column["field"]
            try:
                values[field] = coerce(raw.get(field), column)
            except ValueError as exc:
                errors.append("{}: {}".format(headers[field], exc))
                values[field] = None if column["type"] != "text" else ""
        return values, errors

    def _check_row(self, values, errors, headers, masters):
        """Append the ``required`` and ``exists_in`` failures to ``errors``."""
        for field in self.required:
            if values.get(field) in (None, ""):
                errors.append("{} is required".format(headers[field]))

        for field, (allowed, note) in masters.items():
            # Blank is the ``required`` check's business, and a cell that
            # failed to parse is already "" by the time it gets here — so
            # one empty Coll. No. is reported once, not twice.
            text = str(values.get(field) or "").strip()
            if text and text.upper() not in allowed:
                errors.append('{}: "{}" {}'.format(headers[field], text, note))

    @staticmethod
    def _match_suggest(values, suggest):
        """
        Store each suggest field in its master's spelling when it matches
        ignoring case and spacing. Returns ``{field: typed}`` for the values
        that match nothing and so need the uploader's correction.
        """
        pending = {}
        for field, (_choices, folded, _label) in suggest.items():
            text = str(values.get(field) or "").strip()
            if not text:
                continue
            canonical = folded.get(category_master.key(text))
            if canonical is not None:
                values[field] = canonical
            else:
                pending[field] = text
        return pending

    def _stored_signatures(self, fields):
        """``{whole-row signature: id}`` for every stored row, or {} when
        this spec does not look for duplicates."""
        stored = {}
        if self.detect_duplicates:
            rows_db = self.model.objects.values("id", *fields)
            for row in rows_db.iterator(chunk_size=2000):
                stored.setdefault(_signature(row, fields), row["id"])
        return stored

    @staticmethod
    def _review_note(pending, suggest, headers):
        notes = []
        for field, typed in pending.items():
            choices, _folded, label = suggest[field]
            hint = category_master.suggestions(typed, choices)
            notes.append('{}: "{}" is not in the {}{}'.format(
                headers[field], typed, label,
                ' — did you mean "{}"?'.format(hint[0]) if hint else ""))
        return "; ".join(notes)

    @staticmethod
    def _classify(row, sig, stored_sigs, seen_sigs, existing, review_note):
        """``(status, message)`` for one parsed row."""
        if row["errors"]:
            return "error", "; ".join(row["errors"])
        if sig is not None and sig in stored_sigs:
            return "duplicate", ("Duplicate — already uploaded: identical to "
                                 "stored record #{}".format(stored_sigs[sig]))
        if sig is not None and sig in seen_sigs:
            return "duplicate", ("Duplicate — identical to row {} of this file"
                                 .format(seen_sigs[sig]))
        if row["pending"]:
            return "review", review_note(row["pending"])
        if row["key"] is not None and row["key"] in existing:
            return "update", "Matches an existing record — will be updated"
        return "new", ""

    @staticmethod
    def _corrections(preview, suggest, headers):
        """
        The corrections panel: one line per distinct unknown value, with how
        many rows carry it and the closest master names. Only values on rows
        that reached "review" — a row already rejected or duplicate needs no
        correction.
        """
        in_review = {}
        for entry in preview:
            for field, typed in (entry.get("pending") or {}).items():
                in_review.setdefault(field, {}).setdefault(typed, []).append(entry["row"])
        corrections = []
        for field, typed_rows in in_review.items():
            choices, _folded, label = suggest[field]
            for typed, on_rows in sorted(typed_rows.items(),
                                         key=lambda kv: kv[0].casefold()):
                corrections.append({
                    "field": field,
                    "header": headers[field],
                    "label": label,
                    "value": typed,
                    "rows": len(on_rows),
                    "first_rows": on_rows[:5],
                    "suggestions": category_master.suggestions(typed, choices),
                })
        return corrections, in_review

    def parse(self, file_obj, filename):
        """
        Parse and classify a whole file.

        Returns ``(preview_rows, summary)``. Raises UploadError for a
        file-level problem — wrong type, missing column, no data.
        """
        rows, extra = self._read(file_obj, filename)
        headers = header_for_field(self.columns)

        # One query per master for the whole file — see the exists_in note on
        # UploadSpec. Resolved before the loop so a 20,000-row sheet does not
        # ask the same question 20,000 times.
        masters = {field: (loader(), note)
                   for field, (loader, note) in self.exists_in.items()}
        suggest = self._suggest_masters()

        parsed = []
        keys_in_file = set()
        for excel_row, raw in rows:
            values, errors = self._coerce_row(raw, headers)
            self._check_row(values, errors, headers, masters)
            pending = self._match_suggest(values, suggest)
            key = self._key(values)
            if key is not None:
                keys_in_file.add(key)
            parsed.append({"row": excel_row, "key": key, "values": values,
                           "errors": errors, "pending": pending})

        if self.enrich is not None:
            self.enrich(parsed)

        existing = self._existing_ids(keys_in_file)

        # Whole-row duplicates: against what is stored (one scan of the
        # table), then against earlier lines of this file. Only the columns
        # a person types are compared — a worked-out one may have been
        # rounded differently by the sheet than by the save, and is a
        # function of the others anyway.
        fields = [c["field"] for c in self.columns if not c.get("computed")]
        stored_sigs = self._stored_signatures(fields)
        seen_sigs = {}

        def review_note(pending):
            return self._review_note(pending, suggest, headers)

        # No rejection for a key repeated inside one file. A register sheet
        # legitimately carries the same PR, PO and description more than once
        # — a call-off against a rate contract, a monthly billing line — and
        # refusing the earlier ones lost real rows. Keyed specs (the User
        # Master) apply repeats in file order, so the last line wins without
        # anything being reported as a failure; keyless specs (the two
        # registers) simply insert every line.
        preview = []
        counts = {"new": 0, "update": 0, "error": 0, "duplicate": 0, "review": 0}
        for row in parsed:
            sig = None
            if self.detect_duplicates and not row["errors"]:
                sig = _signature(row["values"], fields)
            status, message = self._classify(
                row, sig, stored_sigs, seen_sigs, existing, review_note)

            if sig is not None and status != "duplicate":
                seen_sigs.setdefault(sig, row["row"])

            counts[status] += 1
            entry = {
                "row": row["row"],
                "status": status,
                "message": message,
                "values": {k: _json_safe(v) for k, v in row["values"].items()},
            }
            if status == "review":
                entry["pending"] = row["pending"]
            preview.append(entry)

        corrections, in_review = self._corrections(preview, suggest, headers)

        summary = {
            "total": len(preview),
            "new": counts["new"],
            "update": counts["update"],
            "error": counts["error"],
            "duplicate": counts["duplicate"],
            "review": counts["review"],
            "extra_columns": extra,
            "corrections": corrections,
            # Every master name per corrected field, so the panel can offer
            # any of them, not only the closest three.
            "choices": {field: suggest[field][0] for field in in_review},
        }
        return preview, summary

    # ── preview storage ─────────────────────────────────────────────────────

    def store(self, request, preview, summary, filename):
        _prune_previews()
        token = uuid.uuid4().hex
        path = _preview_path(token)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"rows": preview, "summary": summary,
                       "filename": filename, "label": self.label,
                       "columns": self._report_columns()}, handle)
        request.session[self.session_key] = token
        request.session.modified = True
        _remember_report(request, token)
        return token

    def _report_columns(self):
        return [{"field": c["field"], "header": c["header"]}
                for c in self.columns]

    @property
    def session_key(self):
        return "gsp_upload_{}".format(self.model._meta.db_table)

    def load(self, request, token):
        """The stored preview for this session, or None."""
        held = request.session.get(self.session_key)
        if not held or not token or held != token:
            return None
        path = _preview_path(token)
        if not path or not os.path.exists(path):
            return None
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)

    def discard(self, request):
        token = request.session.pop(self.session_key, None)
        request.session.modified = True
        path = _preview_path(token) if token else None
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass

    # ── import ──────────────────────────────────────────────────────────────

    def _find_by_key(self, values):
        """
        The stored row this parsed row's natural key points at, or None.

        Keyless specs — both purchase registers — always return None, which is
        what makes every line of their file an insert.
        """
        if not self.key_fields:
            return None
        lookup = {}
        for field in self.key_fields:
            value = values.get(field)
            if isinstance(value, str):
                lookup["{}__iexact".format(field)] = value.strip()
            else:
                lookup[field] = value
        return self.model.objects.filter(**lookup).order_by("id").first()

    def _resolve_one(self, field, typed, choice, header, added):
        """
        One unknown value, resolved by the uploader's ``choice``.

        Returns ``(value, None)``, or ``(None, remark)`` when the row is to be
        skipped.
        """
        spec = self.suggest.get(field)
        action = choice.get("action")
        if spec is None or action not in ("replace", "add"):
            label = spec[1] if spec else "master"
            return None, ('{}: "{}" is not in the {} — skipped, no '
                          'correction chosen'.format(header, typed, label))
        loader, label, adder = spec
        if action == "add":
            if category_master.key(typed) not in added:
                adder(typed)
                added.add(category_master.key(typed))
            return typed, None
        wanted = str(choice.get("value") or "").strip()
        folded = {category_master.key(n): n for n in loader()}
        canonical = folded.get(category_master.key(wanted))
        if canonical is None:
            return None, ('{}: "{}" — the chosen correction "{}" is '
                          'not in the {}; skipped'.format(
                              header, typed, wanted, label))
        return canonical, None

    def _resolve(self, row, corrections, added):
        """
        Apply the uploader's choices to one "review" row.

        ``corrections`` is ``{field: {typed value: {"action": ..., "value": ...}}}``
        where action is "replace" (use ``value``, a master name), "add" (add
        the typed value to the master and keep it) or "skip".

        Returns ``(values, None)`` when every unknown value was resolved, or
        ``(None, remark)`` when the row is to be skipped.
        """
        values = dict(row["values"])
        headers = header_for_field(self.columns)
        for field, typed in (row.get("pending") or {}).items():
            choice = ((corrections or {}).get(field) or {}).get(typed) or {}
            value, remark = self._resolve_one(
                field, typed, choice, headers.get(field, field), added)
            if remark is not None:
                return None, remark
            values[field] = value
        return values, None

    def _write(self, values):
        """Insert, or update the row the natural key points at. Returns
        True for an insert."""
        instance = self._find_by_key(values)
        if instance is None:
            self.model(**values).save()
            return True
        for field, value in values.items():
            setattr(instance, field, value)
        instance.save()
        return False

    def _save_report(self, request, token, skipped):
        """The downloadable report of what was not imported, and why."""
        if request is None or not token:
            return
        path = _report_path(token)
        if path:
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"rows": skipped, "label": self.label,
                           "columns": self._report_columns()}, handle)
            _remember_report(request, token)

    def commit(self, stored, corrections=None, request=None, token=None):
        """
        Write the previewed rows, in file order.

        Order matters for a keyed spec: the key is re-resolved per row, so the
        second line naming HKP updates the row the first line just created and
        the last line in the file wins. That is what lets the parse step
        accept repeated keys instead of rejecting the earlier ones.

        Re-resolving also means the import is not relying on a primary key
        captured at preview time, which could have been deleted in between.

        Every write goes through the model's ``save()`` rather than a
        bulk_create/bulk_update so CurrentUserMiddleware stamps created_by and
        updated_by. The whole import is one transaction: a half-imported
        register is worse than a rejected one, because the uploader cannot
        tell which half.
        """
        fields = field_names(self.columns)
        created = updated = 0
        corrected = 0
        added = set()
        # What was not imported, with why — the downloadable report.
        skipped = []

        with transaction.atomic():
            for row in stored["rows"]:
                raw = row["values"]
                if row["status"] == "review":
                    raw, remark = self._resolve(row, corrections, added)
                    if raw is None:
                        skipped.append(dict(row, status="skipped", message=remark))
                        continue
                    corrected += 1
                elif row["status"] not in ("new", "update"):
                    skipped.append(row)
                    continue
                if self._write({f: self._restore(f, raw.get(f)) for f in fields}):
                    created += 1
                else:
                    updated += 1

        self._save_report(request, token, skipped)

        return {"created": created, "updated": updated,
                "failed": len(skipped),
                "rejected": sum(1 for r in skipped if r["status"] == "error"),
                "duplicates": sum(1 for r in skipped if r["status"] == "duplicate"),
                "not_corrected": sum(1 for r in skipped if r["status"] == "skipped"),
                "corrected": corrected,
                "masters_added": len(added),
                "report_token": token if skipped else None,
                "total": stored["summary"]["total"]}

    def _restore(self, field, value):
        """JSON string -> the Python value the model field wants."""
        column = next(c for c in self.columns if c["field"] == field)
        if value in (None, ""):
            return "" if column["type"] in ("text", "longtext") else None
        if column["type"] == "date":
            from datetime import date
            return date.fromisoformat(value)
        if column["type"] == "decimal":
            return Decimal(str(value))
        if column["type"] == "int":
            return int(value)
        return str(value)


def preview_payload(preview, summary, token):
    """The response body both the browser and the tests read."""
    return {
        "success": True,
        "token": token,
        "summary": summary,
        "rows": preview[:PREVIEW_LIMIT],
        "truncated": len(preview) > PREVIEW_LIMIT,
        "preview_limit": PREVIEW_LIMIT,
    }


# UploadError is re-exported so views_api can raise-and-catch the upload's
# two failure modes without importing both this module and excel.py.
__all__ = ["UploadSpec", "UploadError", "preview_payload", "with_lengths",
           "PREVIEW_LIMIT", "report"]
