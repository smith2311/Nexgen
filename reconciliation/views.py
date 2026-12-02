"""
reconciliation/views.py — GST / E-Invoice / E-Way Bill reconciliation.
=============================================================================
Three screens, and the JSON endpoints behind them:

* **Records** — upload an export, preview what it says, import it, then filter,
  sort, correct and export the documents.
* **Dashboard** — the filing summary pivot, per vendor.
* **Billing Type Master** — the 53 rules the classifier judges rows against.

The pages are server-rendered shells; the grid, the upload progress and the
edit drawer talk to the endpoints below. That split is what makes a
10,000-row import bearable: the page never re-renders the table to show a
different page of it, and the progress bar shows counts from the work actually
happening rather than a spinner.

Every write is POST and CSRF-protected, and every endpoint re-checks the role —
hiding a button is a courtesy to the user, not a permission.
"""
import csv
import io
import json
import os
import re
import calendar
import tempfile
from collections import Counter
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.core.paginator import Paginator
from django.db.models import Count, Max, Min, Q, Sum
from django.db.models.functions import ExtractYear, TruncDate, TruncWeek
from django.http import FileResponse, Http404, HttpResponse, JsonResponse, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

from main.utils import is_platform_admin

from core import chunked_upload, sheet_safety

from . import (activity, analytics, export_jobs, exports, filters, gstins, importer, jobs,
               master_backup, master_bulk, parsing, pivot, previews, roles, schema, sez,
               states)
from .classify import (AMOUNT_TOLERANCE, SOURCE_LABELS, SOURCES, classify_record,
                       explain, explain_record, load_masters, stale_count)
from .templatetags.recon_tags import rupees
from .models import (ReconAccessAudit, ReconActivityLog, ReconBillingType, ReconExportJob, ReconImportJob, ReconMonthlyRun, ReconReasonRule,
                     ReconRecord, ReconRunItem, ReconSalesType, ReconUserAccess,
                     ReconUserVertical, ReconVerticalGstin, ReconVerticalMaster,
                     quantize_decimal)

PAGE_SIZE = 50
MAX_PAGE_SIZE = 200
PREVIEW_PAGE_SIZE = 25

# There is one way to change a record: the edit drawer, which walks
# schema.ALL_COLUMNS, parses every field the way an import parses it, and
# re-classifies afterwards. A second, lighter "just the six columns the grid
# shows" endpoint is tempting and was tried; it is also a second place for the
# parse-and-reclassify rules to drift, for the sake of saving a request.


# ── guards ───────────────────────────────────────────────────────────────────

def _require(user, check):
    if not check(user):
        raise PermissionDenied("Your role does not allow this action.")


def _own_job(user, pk):
    """A job, if it is this user's to look at.

    Scoped to the person who started it rather than to the module role: a
    staged file is one operator's work in progress, and two people watching the
    same stage would each be able to confirm the other's upload.
    """
    job = get_object_or_404(ReconImportJob, pk=pk)
    if job.created_by_id != user.pk:
        raise PermissionDenied("That import belongs to someone else.")
    unavailable = [code for code in job.selected_vertical_codes
                   if not roles.can_use_vertical_code(user, code)]
    if unavailable:
        raise PermissionDenied("One or more selected verticals are no longer assigned to you.")
    return job


def _records(user):
    return roles.scope_records(user, ReconRecord.objects.all())


def _period_options(user):
    today = timezone.localdate()
    current_start = today.year if today.month >= 4 else today.year - 1
    years = {f"{year}-{(year + 1) % 100:02d}"
             for year in range(current_start - 5, current_start + 2)}
    years.update(ReconMonthlyRun.objects.filter(
        roles.vertical_scope_q(user, "vertical_name")).values_list(
            "financial_year", flat=True).distinct())
    months = [(number, calendar.month_abbr[number])
              for number in list(range(4, 13)) + list(range(1, 4))]
    return sorted(years, reverse=True), months


def _upload_year_options(user):
    """Calendar years that actually carry an upload this user may see.

    Offered as a list rather than a free-text box so nobody can type a year the
    data does not cover and be shown an empty screen with no reason given. Both
    sources are already vertical-scoped, so the list cannot disclose that a
    vertical the user has no access to was uploaded in some year.
    """
    years = set(_records(user).exclude(UploadedAt=None)
                .annotate(_year=ExtractYear("UploadedAt"))
                .values_list("_year", flat=True).distinct())
    years.update(ReconRunItem.objects
                 .filter(roles.vertical_scope_q(user, "monthly_run__vertical_name"))
                 .exclude(uploaded_at=None)
                 .annotate(_year=ExtractYear("uploaded_at"))
                 .values_list("_year", flat=True).distinct())
    return sorted((year for year in years if year), reverse=True)


def _ok(**payload):
    payload.setdefault("ok", True)
    return JsonResponse(payload)


def _error(message, status=400):
    return JsonResponse({"ok": False, "error": message}, status=status)


class _BadBody(ValueError):
    """The request body is not a JSON object."""


def _json_body(request):
    """The request body as a JSON object, or raise ``_BadBody``.

    The endpoints that take a JSON body used to call ``json.loads`` bare, so a
    malformed body — or valid JSON that is not an object, which then failed on
    ``payload.get`` — came back as a 500. Callers turn ``_BadBody`` into a 400
    in this module's usual ``{"ok": false, "error": ...}`` shape.
    """
    try:
        payload = json.loads(request.body or b"{}")
    except ValueError as exc:   # JSONDecodeError and UnicodeDecodeError both
        raise _BadBody("The request body is not valid JSON.") from exc
    if not isinstance(payload, dict):
        raise _BadBody("The request body must be a JSON object.")
    return payload


# ── serialisation ────────────────────────────────────────────────────────────

def _money(value):
    """A number the browser can format, or None. Sent as a float rather than a
    Decimal string because the grid right-aligns and groups it in the page;
    the authoritative value stays NUMERIC in the database."""
    if value is None:
        return None
    return float(value)


def _uploader_names(records):
    """Resolve original uploader names in one query for the visible records."""
    usernames = {record.CreatedBy for record in records if record.CreatedBy}
    if not usernames:
        return {}
    User = get_user_model()
    users = User.objects.filter(**{f"{User.USERNAME_FIELD}__in": usernames})
    return {
        user.get_username(): (user.get_full_name() or "").strip() or user.get_username()
        for user in users
    }


def _row(record, uploader_names=None):
    if uploader_names is None:
        uploader_names = _uploader_names([record])
    return {
        "id": record.pk,
        "DocumentNumber": record.DocumentNumber,
        "DocumentType": record.DocumentType,
        "EntityGstin": record.EntityGstin,
        "party": record.display_party,
        # CreatedBy is the immutable audit value captured when this document
        # first enters reconciliation.  It lets every scoped viewer see who
        # originally uploaded the row, even when a later file updates it.
        "CreatedBy": record.CreatedBy or "",
        "UploadedBy": uploader_names.get(record.CreatedBy, record.CreatedBy or ""),
        "GstDocumentDate": record.GstDocumentDate.isoformat() if record.GstDocumentDate else None,
        # Taxable value: what reconciliation compares, so what the grid shows.
        # The document values ride along for the detail modal, which shows both.
        "gst": _money(record.GSTDocumentTaxableValue),
        "einv": _money(record.EINVDocumentTaxableValue),
        "ewb": _money(record.EWBDocumentTaxableValue),
        "EwbNumber": record.EwbNumber or "",
        "EWBDocumentDate": (record.EWBDocumentDate.isoformat()
                            if record.EWBDocumentDate else None),
        "EWBDocumentStatus": record.EWBDocumentStatus or "",
        "GSTDocumentValue": _money(record.GSTDocumentValue),
        "EINVDocumentValue": _money(record.EINVDocumentValue),
        "EWBDocumentValue": _money(record.EWBDocumentValue),
        "Presence": record.Presence or "---",
        "ReasonRemark": record.ReasonRemark or "",
        "Segment": record.Segment or "",
        "Gstr1Section": record.Gstr1Section or "",
        "Health": record.Health or "idle",
        "MaxGap": _money(record.MaxGap),
        "ManualReason": record.ManualReason,
        "IsDeleted": record.IsDeleted,
    }


def _staged_row(values):
    """One staged row, shaped like a stored one so the preview table and the
    records table are the same component."""
    def party():
        for column in ("EINVBillToTradeName", "EWBBillToTradeName",
                       "GSTBillToTradeName", "GSTBillToLegalName"):
            value = values.get(column)
            if value:
                return value
        return ""

    date = values.get("GstDocumentDate")
    return {
        "id": None,
        "DocumentNumber": values.get("DocumentNumber"),
        "DocumentType": values.get("DocumentType"),
        "EntityGstin": values.get("EntityGstin"),
        "party": party(),
        "GstDocumentDate": date.isoformat() if date else None,
        "gst": _money(values.get("GSTDocumentTaxableValue")),
        "einv": _money(values.get("EINVDocumentTaxableValue")),
        "ewb": _money(values.get("EWBDocumentTaxableValue")),
        "EwbNumber": values.get("EwbNumber") or "",
        "EWBDocumentDate": (values["EWBDocumentDate"].isoformat()
                            if values.get("EWBDocumentDate") else None),
        "EWBDocumentStatus": values.get("EWBDocumentStatus") or "",
        "GSTDocumentValue": _money(values.get("GSTDocumentValue")),
        "EINVDocumentValue": _money(values.get("EINVDocumentValue")),
        "EWBDocumentValue": _money(values.get("EWBDocumentValue")),
        "Presence": values.get("Presence") or "---",
        "ReasonRemark": values.get("ReasonRemark") or "",
        "Segment": values.get("Segment") or "",
        "Gstr1Section": values.get("Gstr1Section") or "",
        "Health": values.get("Health") or "idle",
        "MaxGap": _money(values.get("MaxGap")),
        "ManualReason": False,
        "IsDeleted": False,
    }


def _job_payload(job):
    return {
        "id": job.pk,
        "kind": job.kind,
        "state": job.state,
        "mode": job.mode,
        "phase": job.phase,
        "done": job.done,
        "total": job.total,
        "percent": job.percent,
        "message": _safe_job_message(job.message, job.pk),
        "filename": job.filename,
        "verticals": job.selected_vertical_codes,
        "vertical_label": job.vertical_label,
        "row_count": job.row_count,
        "matched_headers": job.matched_headers,
        "known_columns": len(schema.ALL_COLUMNS),
        "unclassified": job.unclassified,
        "inserted": job.inserted,
        "updated": job.updated,
        "skipped_manual": job.skipped_manual,
        "summary": job.summary,
        "has_stage": bool(job.stage_path),
        # Who performed this upload, so the page can name them the moment the
        # import finishes rather than only after the next full page load.
        "uploader": job.uploader_name,
        "uploader_role": job.uploader_role_label,
        "uploaded_at": _upload_moment(job),
        "type": "import",
        "queue_position": jobs.queue_position(job),
        "started_at": job.started_at.isoformat() if job.started_at else None,
    }


def _upload_moment(job):
    """When an upload landed, as the page prints it."""
    moment = job.finished_at or job.created_at
    return timezone.localtime(moment).strftime("%d %b %Y, %H:%M") if moment else ""


def _latest_upload(user):
    """The most recent completed import this account is allowed to know about.

    Scoped to the user's own verticals, not module-wide: naming the uploader of
    a vertical somebody cannot see would tell them that vertical exists, which
    is the one thing the vertical scoping is for. An Admin has every vertical,
    so for them this is simply the last import.

    Only ``KIND_IMPORT`` jobs count. A read job stages a file and writes
    nothing, and reporting one as "uploaded by" would name a person for data
    that is not in the database.
    """
    jobs = (ReconImportJob.objects
            .filter(kind=ReconImportJob.KIND_IMPORT,
                    state=ReconImportJob.STATE_DONE)
            .exclude(created_by__isnull=True))

    if not roles.has_all_verticals(user):
        codes = roles.assigned_vertical_codes(user)
        if not codes:
            return None
        scope = Q()
        for code in codes:
            # ``vertical_codes`` is the complete scope of the job;
            # ``vertical_name`` covers jobs written before that field existed.
            scope |= Q(vertical_codes__contains=[code]) | Q(vertical_name=code)
        jobs = jobs.filter(scope)

    job = jobs.select_related("created_by").order_by("-created_at").first()
    if job is None:
        return None
    return {
        "name": job.uploader_name,
        "role": job.uploader_role_label,
        "at": _upload_moment(job),
        "filename": job.filename,
        "verticals": ", ".join(job.selected_vertical_codes),
    }


def _format_for_edit(value):
    """The same formatting the grid uses, so a value round-trips through the
    edit drawer unchanged when nobody touches it."""
    if value is None:
        return ""
    if hasattr(value, "isoformat") and not isinstance(value, str):
        return value.strftime("%d-%m-%Y")
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    return str(value)


# ── pages ────────────────────────────────────────────────────────────────────

@ensure_csrf_cookie
@login_required
def records(request):
    """The records screen: upload, filter, correct, export."""
    _require(request.user, roles.can_access)

    # A job left over from a previous visit — the user read a file, navigated
    # away, and came back. Its stage is still on disk, so offer the preview
    # rather than making them upload it again.
    pending = (
        ReconImportJob.objects
        .filter(created_by=request.user, kind=ReconImportJob.KIND_READ,
                state=ReconImportJob.STATE_DONE)
        .exclude(stage_path="")
        .first()
    )

    years, months = _period_options(request.user)
    context = {
        "recon_perms": roles.permissions_for(request.user),
        # Passed as objects, not pre-encoded strings: |json_script does the
        # encoding, and handing it a string would deliver the page a quoted
        # blob the browser parses back into a string rather than an object.
        "filter_options": (_filter_options(request.user)
                           if roles.can_view(request.user) else
                           {"vendors": [], "reasons": [], "presence": [],
                            "segments": [], "sections": []}),
        "verticals": roles.available_vertical_codes(request.user),
        "financial_years": years,
        "month_choices": months,
        # Upload year is a list here for the same reason it is one on the
        # filing summary: a typed year the data does not cover returns an
        # empty screen with nothing to explain it.
        "upload_years": _upload_year_options(request.user),
        "month_upload_view": (getattr(request.resolver_match, "url_name", None)
                              == "month_upload_view"),
        "pending_job": _job_payload(pending) if pending else None,
        "last_upload": _latest_upload(request.user),
        "upload_summaries": [
            _job_payload(job) for job in ReconImportJob.objects.filter(
                created_by=request.user, kind=ReconImportJob.KIND_IMPORT,
                state=ReconImportJob.STATE_DONE,
            ).exclude(summary={}).select_related("created_by")[:10]
        ],
        "page_size": PAGE_SIZE,
        "column_count": len(schema.ALL_COLUMNS),
    }
    return render(request, "reconciliation/records.html", context)


@login_required
def landing(request):
    """Role-aware entry point for the three reconciliation work areas."""
    _require(request.user, roles.can_access)
    return render(request, "reconciliation/landing.html", {
        "recon_perms": roles.permissions_for(request.user),
    })


@login_required
def master_data(request):
    _require(request.user, roles.is_admin)
    # Each tile says how much is behind it, so an admin can see at a glance
    # whether a master has been filled in without opening all four.
    return render(request, "reconciliation/master_data.html", {
        "recon_perms": roles.permissions_for(request.user),
        "vertical_count": ReconVerticalMaster.objects.count(),
        "active_vertical_count": ReconVerticalMaster.objects.filter(is_active=True).count(),
        "billing_count": ReconBillingType.objects.count(),
        "active_billing_count": ReconBillingType.objects.filter(is_active=True).count(),
        "sales_count": ReconSalesType.objects.count(),
        "active_sales_count": ReconSalesType.objects.filter(is_active=True).count(),
        "rule_count": ReconReasonRule.objects.count(),
        "active_rule_count": ReconReasonRule.objects.filter(is_active=True).count(),
    })


@login_required
def activity_log(request):
    """One timeline of what everyone has done in this module.

    Three sources are merged rather than replaced, because each already knows
    something a generic log would have thrown away: the import job knows the
    file name and the row counts, the access audit knows the old and new value
    of the field that changed, and the activity log covers the rest. Merging
    them in the view keeps all of that and still reads as one list.
    """
    _require(request.user, roles.is_superadmin)

    # `who` is a primary key straight off the query string and it is fed to
    # created_by_id / changed_by_id / actor_id. Django raises ValueError — a
    # 500, not a 400 — the moment it is not a number, so ?who=abc crashed the
    # page. An unparseable value means "no person chosen", the same as blank.
    who = (request.GET.get("who") or "").strip()
    if who:
        try:
            who = str(int(who))
        except (TypeError, ValueError):
            who = ""
    kind = (request.GET.get("kind") or "").strip()
    query = (request.GET.get("q") or "").strip()
    days = request.GET.get("days") or "30"
    try:
        days = max(1, min(365, int(days)))
    except (TypeError, ValueError):
        days = 30
    since = timezone.now() - timedelta(days=days)

    entries = []
    # Set only for the kinds in scope; the chart helper reads None as excluded.
    jobs = audits = logs = None

    # ── uploads: who put which file in, and what came of it ────────────────
    if kind in ("", "upload"):
        jobs = (ReconImportJob.objects.filter(created_at__gte=since)
                .select_related("created_by").order_by("-created_at"))
        if who:
            jobs = jobs.filter(created_by_id=who)
        if query:
            jobs = jobs.filter(Q(filename__icontains=query)
                               | Q(vertical_name__icontains=query))
        for job in jobs[:400]:
            entries.append({
                "when": job.created_at,
                "actor": job.created_by,
                "action": ("Re-ran reason rules" if job.kind == ReconImportJob.KIND_RERUN
                           else "Uploaded a file"),
                "kind": "upload",
                "filename": job.filename,
                "vertical": job.vertical_label,
                "detail": _job_detail(job),
                "state": job.state,
                # The dump itself, where it is still on disk. The row carries
                # the job id so the template can offer it; whether the file is
                # really there is checked again when the download is asked for,
                # because an old upload may have been cleared since.
                "job_id": job.pk,
                "can_download": bool(job.source_path),
            })

    # ── access changes: who gave whom what ─────────────────────────────────
    if kind in ("", "access"):
        audits = (ReconAccessAudit.objects.filter(changed_at__gte=since)
                  .select_related("changed_by", "target_user")
                  .order_by("-changed_at"))
        if who:
            audits = audits.filter(changed_by_id=who)
        if query:
            audits = audits.filter(Q(target_user__email__icontains=query)
                                   | Q(target_user__username__icontains=query)
                                   | Q(field__icontains=query))
        for row in audits[:400]:
            target = row.target_user
            entries.append({
                "when": row.changed_at,
                "actor": row.changed_by,
                "action": f"Changed {row.field.replace('_', ' ')}",
                "kind": "access",
                "filename": "",
                "vertical": "",
                "detail": (f"{target.email or target.username}: "
                           f"{row.old_value or '—'} → {row.new_value or '—'}"),
                "state": "",
            })

    # ── everything else ────────────────────────────────────────────────────
    if kind in ("", "other"):
        logs = (ReconActivityLog.objects.filter(created_at__gte=since)
                .select_related("actor").order_by("-created_at"))
        if who:
            logs = logs.filter(actor_id=who)
        if query:
            logs = logs.filter(action__icontains=query)
        for row in logs[:400]:
            meta = row.metadata or {}
            bits = [f"{key.replace('_', ' ')}: {value}"
                    for key, value in meta.items() if value not in ("", None, [])]
            entries.append({
                "when": row.created_at,
                "actor": row.actor,
                "action": activity.label_for(row.action),
                "kind": "other",
                "filename": meta.get("filename", ""),
                "vertical": meta.get("vertical", ""),
                "detail": " · ".join(bits),
                "state": "",
            })

    entries.sort(key=lambda row: row["when"], reverse=True)
    page = Paginator(entries, 50).get_page(request.GET.get("page") or 1)

    # Only people who have actually done something are worth listing.
    actor_ids = set(ReconImportJob.objects.exclude(created_by=None)
                    .values_list("created_by_id", flat=True).distinct())
    actor_ids |= set(ReconActivityLog.objects.exclude(actor=None)
                     .values_list("actor_id", flat=True).distinct())
    actor_ids |= set(ReconAccessAudit.objects.exclude(changed_by=None)
                     .values_list("changed_by_id", flat=True).distinct())

    uploads = ReconImportJob.objects.filter(created_at__gte=since)
    query_string = request.GET.copy()
    query_string.pop("page", None)
    return render(request, "reconciliation/activity.html", {
        "recon_perms": roles.permissions_for(request.user),
        "page": page,
        "people": get_user_model().objects.filter(pk__in=actor_ids).order_by(
            "email", "username"),
        "filters": {"who": who, "kind": kind, "q": query, "days": str(days)},
        "kind_choices": (("upload", "Uploads and rule re-runs"),
                         ("access", "Access changes"),
                         ("other", "Exports and record changes")),
        "day_choices": (("7", "Last 7 days"), ("30", "Last 30 days"),
                        ("90", "Last 90 days"), ("365", "Last year")),
        "totals": {
            "entries": len(entries),
            "uploads": uploads.count(),
            "people": len(actor_ids),
            # Added *and* updated: a re-upload that corrects 9,600 existing
            # documents wrote 9,600 rows, and a tile reading 0 for it is wrong.
            "rows": ((uploads.aggregate(n=Sum("inserted"))["n"] or 0)
                     + (uploads.aggregate(n=Sum("updated"))["n"] or 0)),
            "failed": uploads.filter(state=ReconImportJob.STATE_ERROR).count(),
        },
        "charts": _activity_charts(jobs, audits, logs, since, days, who, query),
        "query_string": query_string.urlencode(),
    })


@login_required
@require_GET
def activity_download(request, pk):
    """Hand back the dump a row in the activity trail is about.

    Superadmin only, the same gate as the screen the link is on: the file is
    a GST dump for one vertical, and the point of the activity trail is that
    the person reading it is auditing everyone, not scoped to their own
    verticals.

    The stored path is checked against the upload directory before anything is
    opened. ``source_path`` is written by the module itself today, but it is a
    plain CharField on a row that an admin can reach, and a path column that is
    opened without question is how a download view turns into "read any file on
    the server". Resolving both sides and requiring one to sit inside the other
    makes that impossible regardless of what the column says.
    """
    _require(request.user, roles.is_superadmin)
    job = get_object_or_404(ReconImportJob, pk=pk)
    if not job.source_path:
        raise Http404("This entry has no stored file.")

    root = os.path.realpath(importer.upload_dir())
    path = os.path.realpath(job.source_path)
    if os.path.commonpath([root, path]) != root:
        raise Http404("This entry has no stored file.")
    if not os.path.isfile(path):
        raise Http404("The file for this upload is no longer on the server.")

    activity.log(request.user, activity.UPLOAD_DOWNLOADED,
                 target_type="import_job", target_id=job.pk,
                 filename=job.filename, vertical=job.vertical_label)
    return FileResponse(open(path, "rb"), as_attachment=True,
                        filename=job.filename or os.path.basename(path))


#: Validated categorical slots for the activity charts. Slot 1 is the
#: platform's own Meril blue (--primary in static/css/modern-ui.css), so the
#: charts lead with the same colour as every button and link around them.
#:
#: Re-checked with the data-viz palette validator after the brand change,
#: against a white card surface on the all-pairs list: lightness band, chroma
#: floor, CVD separation (worst ΔE 13.8), normal-vision separation (worst ΔE
#: 15.1) and contrast all PASS. Of the candidates tried on this blue it was
#: the only one with no warning. Keep the order; it is what was checked.
ACTIVITY_SERIES_COLORS = ("#0076c8", "#ea580c", "#0d9488")


def _activity_charts(jobs, audits, logs, since, days, who="", query=""):
    """Aggregates for the four charts on the activity screen.

    Counted in the database, not from the merged entry list: that list is
    capped at 400 rows per source so a busy month would silently flatten every
    chart. Each queryset already carries the screen's filters, so the charts
    and the table below them always describe the same slice.
    """
    # Past a month a bar per day is unreadable, so the bucket widens with the
    # period rather than the chart growing another 300 bars.
    weekly = days > 31
    trunc = TruncWeek if weekly else TruncDate

    def by_bucket(queryset, field):
        if queryset is None:
            return {}
        # `.order_by()` is load-bearing. These querysets arrive ordered by
        # created_at, and Django puts any ordering field into the GROUP BY — so
        # without this the "grouping" is one row per record and every bucket
        # comes back with a count of 1.
        rows = (queryset.order_by().annotate(_b=trunc(field)).values("_b")
                .annotate(n=Count("id")).values_list("_b", "n"))
        counted = {}
        for bucket, total in rows:
            if bucket is None:
                continue
            # TruncDate yields a date, TruncWeek an aware datetime.
            key = bucket.date() if hasattr(bucket, "hour") else bucket
            counted[key] = counted.get(key, 0) + total
        return counted

    upload_days = by_bucket(jobs, "created_at")
    access_days = by_bucket(audits, "changed_at")
    other_days = by_bucket(logs, "created_at")

    # A dense axis: a day with nothing on it is information, and leaving it out
    # would make two quiet weeks look like two busy days side by side.
    start = timezone.localtime(since).date()
    today = timezone.localdate()
    if weekly:
        start -= timedelta(days=start.weekday())
    buckets = []
    cursor = start
    while cursor <= today:
        buckets.append(cursor)
        cursor += timedelta(days=7 if weekly else 1)

    timeline = {
        "labels": [b.strftime("%d %b") for b in buckets],
        "bucket": "week" if weekly else "day",
        "series": [
            {"label": "Uploads", "data": [upload_days.get(b, 0) for b in buckets]},
            {"label": "Access changes", "data": [access_days.get(b, 0) for b in buckets]},
            {"label": "Exports & edits", "data": [other_days.get(b, 0) for b in buckets]},
        ],
    }

    # ── what was done ──────────────────────────────────────────────────────
    actions = Counter()
    if jobs is not None:
        for kind_value, total in (jobs.order_by().values_list("kind")
                                  .annotate(n=Count("id"))
                                  .values_list("kind", "n")):
            label = ("Re-ran reason rules"
                     if kind_value == ReconImportJob.KIND_RERUN
                     else "Read a file" if kind_value == ReconImportJob.KIND_READ
                     else "Uploaded a file")
            actions[label] += total
    if audits is not None:
        for field, total in (audits.order_by().values_list("field")
                             .annotate(n=Count("id"))
                             .values_list("field", "n")):
            actions[f"Changed {field.replace('_', ' ')}"] += total
    if logs is not None:
        for action, total in (logs.order_by().values_list("action")
                              .annotate(n=Count("id"))
                              .values_list("action", "n")):
            actions[activity.label_for(action)] += total

    # ── who did it ─────────────────────────────────────────────────────────
    people = Counter()
    for queryset, column in ((jobs, "created_by"), (audits, "changed_by"),
                             (logs, "actor")):
        if queryset is None:
            continue
        rows = (queryset.order_by().exclude(**{column: None})
                .values(f"{column}__email", f"{column}__username")
                .annotate(n=Count("id")))
        for row in rows:
            name = (row[f"{column}__email"] or row[f"{column}__username"] or "—")
            people[name] += row["n"]

    # ── rows written, per vertical ─────────────────────────────────────────
    # Counted from the month-wise history rather than from the import job.
    # ReconImportJob.vertical_name is empty on every row written before that
    # field was populated, so the job table cannot answer this for the data
    # that already exists; ReconRunItem knows its vertical through its monthly
    # run, which is the same source the Month-wise uploads screen reads.
    verticals = Counter()
    if jobs is not None:
        # Scoped on the run's own created_at, not the item's uploaded_at:
        # uploaded_at is null on every existing run item, so filtering by it
        # returns nothing at all. The run is written when the upload lands, so
        # its timestamp is the activity time this screen is asking about.
        items = ReconRunItem.objects.filter(monthly_run__created_at__gte=since)
        if who:
            items = items.filter(monthly_run__upload_job__created_by_id=who)
        if query:
            items = items.filter(
                Q(monthly_run__vertical_name__icontains=query)
                | Q(monthly_run__upload_job__filename__icontains=query))
        rows = (items.order_by().exclude(monthly_run__vertical_name="")
                .values("monthly_run__vertical_name").annotate(n=Count("id")))
        for row in rows:
            verticals[row["monthly_run__vertical_name"]] += row["n"]

    def ranked(counter, limit=8):
        """Top entries, with the tail folded into one bar rather than cycled.

        Eight is where categorical colour runs out and a ninth bar would have to
        reuse a hue; these are single-series charts so that is not the risk here,
        but a chart past eight rows stops being readable either way.
        """
        top = counter.most_common(limit)
        rest = sum(count for _, count in counter.most_common()[limit:])
        if rest:
            top.append((f"Other ({len(counter) - limit})", rest))
        return {"labels": [name for name, _ in top],
                "data": [count for _, count in top]}

    return {
        "timeline": timeline,
        "actions": ranked(actions),
        "people": ranked(people),
        "verticals": ranked(verticals),
        "colors": list(ACTIVITY_SERIES_COLORS),
        "empty": not (sum(actions.values()) or sum(people.values())),
    }


#: Fragments that mean a message came from the database driver or the
#: interpreter rather than from this module.
#:
#: The leak itself is fixed at source in importer.run_job, but jobs that failed
#: BEFORE that fix still carry the raw text in their `message` column, and the
#: activity screen reads straight from it. Redacting at the point of display
#: covers those rows without rewriting an audit trail, and catches any future
#: path that puts an exception where a sentence belongs.
_INTERNAL_ERROR_MARKERS = re.compile(
    r"""(?x)
    \b(?:Integrity|Data|Operational|Programming|Interface|InternalError|
         Value|Key|Type|Attribute|Index|Import|Runtime|Assertion)Error\b
  | \bTraceback\b | \bpsycopg\d?\b | \bdjango\.db\b
  | ^\s*DETAIL: | \brelation\s+" | \bcolumn\s+" | \bconstraint\b
  | \bviolates\s+(?:not-null|unique|foreign\s+key)\b
    """,
    re.IGNORECASE | re.MULTILINE,
)


def _safe_job_message(message, job_id):
    """A job message fit to put on a page."""
    if message and _INTERNAL_ERROR_MARKERS.search(message):
        return importer.UNEXPECTED_FAILURE.format(
            reference=importer.failure_reference(job_id))
    return message or ""


def _job_detail(job):
    """What an upload actually did, in one phrase."""
    if job.kind == ReconImportJob.KIND_RERUN:
        return f"{job.total or 0:,} record(s) re-classified"
    bits = []
    if job.inserted:
        bits.append(f"{job.inserted:,} added")
    if job.updated:
        bits.append(f"{job.updated:,} updated")
    if job.skipped_manual:
        bits.append(f"{job.skipped_manual:,} left alone")
    return (", ".join(bits)
            or _safe_job_message(job.message, job.pk)
            or job.phase or "")


def _verticals_redirect(message="", tone="ok"):
    url = reverse("reconciliation:verticals")
    if message:
        url = f"{url}?{urlencode({'msg': message, 'tone': tone})}"
    return redirect(url)


@login_required
def verticals(request):
    """Parent vertical master — state is never part of an assignment."""
    _require(request.user, roles.is_admin)
    query = (request.GET.get("q") or "").strip()
    rows = ReconVerticalMaster.objects.all()
    if query:
        # A GSTIN is the other handle an admin has on a vertical — it is what
        # is printed on the document in front of them — so the search covers
        # the child rows too, by code, by state and by registration number.
        rows = rows.filter(Q(name__icontains=query) | Q(code__icontains=query)
                           | Q(gstins__state__icontains=query)
                           | Q(gstins__gstin__icontains=query)).distinct()
    rows = rows.prefetch_related("gstins").order_by("code", "name")

    return render(request, "reconciliation/verticals.html", {
        "recon_perms": roles.permissions_for(request.user),
        "rows": rows,
        "total": rows.count(),
        "query": query,
        # Same two groups the state picker has always offered: tokens proven to
        # match the data first, the canonical list second. See states.py.
        "state_groups": states.grouped_options(),
        "registration_choices": ReconVerticalGstin.REGISTRATION_CHOICES,
        "banner": {"msg": (request.GET.get("msg") or "").strip(),
                   "tone": (request.GET.get("tone") or "ok").strip()},
    })


@login_required
@require_POST
def vertical_gstin_save(request, pk=None):
    """Add or correct one GSTIN under a vertical. A state may hold several."""
    _require(request.user, roles.is_admin)

    row = get_object_or_404(ReconVerticalGstin, pk=pk) if pk else None
    if row is None:
        vertical = get_object_or_404(
            ReconVerticalMaster, pk=request.POST.get("vertical") or 0)
        row = ReconVerticalGstin(vertical=vertical, created_by=request.user)

    state = (request.POST.get("state") or "").strip()
    if not state:
        return _verticals_redirect("Choose the state this GSTIN is registered in.",
                                   "bad")
    try:
        gstin = gstins.validate(request.POST.get("gstin"), state)
    except ValidationError as exc:
        return _verticals_redirect(" ".join(exc.messages), "bad")
    registration = request.POST.get("registration_type") or row.registration_type
    if registration not in dict(ReconVerticalGstin.REGISTRATION_CHOICES):
        return _verticals_redirect("Choose Regular, SEZ unit or Additional registration.",
                                   "bad")

    # A second GSTIN for a state this vertical already has is allowed — a
    # second registration or an SEZ unit. What is refused is the same GSTIN
    # twice, here or under another vertical: one number, one owner.
    owner = (ReconVerticalGstin.objects.exclude(pk=row.pk)
             .filter(gstin__iexact=gstin).select_related("vertical").first())
    if owner:
        return _verticals_redirect(
            f"{gstin} is already registered under {owner.entity_name}. "
            "A GSTIN belongs to one vertical in one state.", "bad")

    row.state = state
    row.gstin = gstin
    row.registration_type = registration
    row.is_active = True
    try:
        row.save()
    except IntegrityError:
        return _verticals_redirect(
            "That GSTIN is already in the master.", "bad")
    others = (ReconVerticalGstin.objects.filter(vertical=row.vertical, state__iexact=state)
              .exclude(pk=row.pk).count())
    extra = (f" {row.vertical.code} now has {others + 1} GSTINs in {state}."
             if others else "")
    return _verticals_redirect(
        f"{row.entity_name} now files under {row.gstin} "
        f"({row.get_registration_type_display()}).{extra}")


VERTICAL_BULK_SHEET = "Vertical GSTINs"
VERTICAL_BULK_COLUMNS = ("Vertical code", "State", "GSTIN", "Active", "Registration")


def _vertical_bulk_rows():
    return [(row.vertical.code, row.state, row.gstin, master_bulk.yes_no(row.is_active),
             row.get_registration_type_display())
            for row in ReconVerticalGstin.objects.select_related("vertical")
            .order_by("vertical__code", "state", "gstin")]


def _registration_type(value):
    """``regular`` / ``sez_unit`` / ``additional`` from a key or its label;
    ``None`` when blank. Raises ``ValueError`` for anything else."""
    text = str(value or "").strip().casefold()
    if not text:
        return None
    for key, label in ReconVerticalGstin.REGISTRATION_CHOICES:
        if text in (key, label.casefold(), label.split()[0].casefold()):
            return key
    raise ValueError("must be Regular, SEZ unit or Additional registration")


@login_required
@require_GET
def vertical_bulk_template(request):
    """The Vertical Master as a sheet — one row per GSTIN — to edit and upload."""
    _require(request.user, roles.is_admin)
    rows = _vertical_bulk_rows()
    return master_bulk.template_response(
        filename="Reconciliation_Vertical_Master_Template.xlsx",
        sheet_name=VERTICAL_BULK_SHEET, columns=VERTICAL_BULK_COLUMNS, rows=rows,
        widths={"Vertical code": 16, "State": 22, "GSTIN": 22, "Active": 10},
        guide=("Vertical Master bulk upload — one row per GSTIN",
               "Vertical code: the parent code only, e.g. MHPL — never MHPL_GJ. A code "
               "that is not in the master yet is created.",
               "State: spell it exactly as the dump does for that vertical — MHPL dumps "
               "say GJ, MLSIPL dumps say Gujarat. A different spelling will not match "
               "the data and uploads for that state will stay blocked.",
               "GSTIN: 15 characters; its first two digits must be the state's GST code. "
               "A GSTIN belongs to one vertical only. A vertical may have more than one "
               "GSTIN in the same state (an SEZ unit) — add each as its own row.",
               "Active: TRUE or FALSE (blank means TRUE). Every vertical must keep at "
               "least one active GSTIN.",
               "Registration: Regular, SEZ unit or Additional registration. Blank keeps "
               "an existing GSTIN's type, and makes a new one Regular. Use it to say "
               "which of two GSTINs in one state is the SEZ unit.",
               "Verticals with no GSTIN yet are not listed here; add a row for each of "
               "their states.",
               *master_bulk.COMMON_GUIDE))


def _apply_vertical_bulk(rows, actor):
    """Validate every row, then add/update GSTINs (creating verticals) at once."""
    errors, seen, plan = [], {}, []
    existing = {row.gstin.upper(): row
                for row in ReconVerticalGstin.objects.select_related("vertical")}
    for number, row in rows:
        raw_code = row.get("Vertical code", "")
        if "_" in raw_code:
            errors.append(f"Row {number}: enter the vertical code only (e.g. MHPL), "
                          f"not {raw_code}")
            continue
        code = roles.vertical_code(raw_code)
        state = row.get("State", "").strip()
        if not code or not state:
            errors.append(f"Row {number}: Vertical code and State are required")
            continue
        try:
            gstin = gstins.validate(row.get("GSTIN"), state)
        except ValidationError as exc:
            errors.append(f"Row {number}: " + " ".join(exc.messages))
            continue
        try:
            active = master_bulk.boolean(row.get("Active"), default=True)
        except ValueError as exc:
            errors.append(f"Row {number}: Active {exc}")
            continue
        try:
            registration = _registration_type(row.get("Registration"))
        except ValueError as exc:
            errors.append(f"Row {number}: Registration {exc}")
            continue
        if gstin in seen:
            errors.append(f"Row {number}: {gstin} is also on row {seen[gstin]}")
            continue
        seen[gstin] = number
        current = existing.get(gstin)
        if current and current.vertical.code != code:
            errors.append(f"Row {number}: {gstin} is registered under "
                          f"{current.vertical.code}; a GSTIN belongs to one vertical")
            continue
        if registration is None:
            registration = current.registration_type if current else ReconVerticalGstin.REGULAR
        plan.append((code, state, gstin, active, registration, current))
    if errors:
        raise master_bulk.BulkError(master_bulk.errors_message(errors, "Vertical Master"))

    summary = {"added": 0, "updated": 0, "unchanged": 0, "new_verticals": []}
    with transaction.atomic():
        masters = {row.code: row for row in ReconVerticalMaster.objects.all()}
        touched = set()
        for code, state, gstin, active, registration, current in plan:
            vertical = masters.get(code)
            if vertical is None:
                vertical = ReconVerticalMaster.objects.create(
                    code=code, name=code, created_by=actor)
                masters[code] = vertical
                summary["new_verticals"].append(code)
            touched.add(vertical.pk)
            if current is None:
                ReconVerticalGstin.objects.create(
                    vertical=vertical, state=state, gstin=gstin, is_active=active,
                    registration_type=registration, created_by=actor)
                summary["added"] += 1
            elif ((current.state, current.is_active, current.registration_type)
                  != (state, active, registration)):
                current.state, current.is_active = state, active
                current.registration_type = registration
                current.save()
                summary["updated"] += 1
            else:
                summary["unchanged"] += 1
        # Checked on the result, so rows can move a GSTIN between states or
        # switch one off as long as another stays on. Raising rolls back.
        empty = sorted(row.code for row in ReconVerticalMaster.objects.filter(pk__in=touched)
                       if not row.gstins.filter(is_active=True).exists())
        if empty:
            raise master_bulk.BulkError(
                "Nothing was saved — every vertical needs at least one active GSTIN, "
                "and this upload would leave " + ", ".join(empty) + " with none.")
    return summary


@login_required
@require_POST
def vertical_bulk_upload(request):
    _require(request.user, roles.is_admin)
    try:
        rows = master_bulk.read_rows(
            request.FILES.get("file"), sheet_name=VERTICAL_BULK_SHEET,
            columns=VERTICAL_BULK_COLUMNS, required=VERTICAL_BULK_COLUMNS[:3])
        summary = _apply_vertical_bulk(rows, request.user)
    except master_bulk.BulkError as exc:
        return _verticals_redirect(str(exc), "bad")
    activity.log(request.user, activity.MASTER_BULK_UPLOAD, target_type="master",
                 target_id="verticals", **summary)
    message = (f"Vertical Master uploaded: {summary['added']} GSTIN(s) added, "
               f"{summary['updated']} updated, {summary['unchanged']} unchanged.")
    if summary["new_verticals"]:
        message += " New vertical(s): " + ", ".join(summary["new_verticals"]) + "."
    return _verticals_redirect(message)


@login_required
@require_POST
def vertical_gstin_delete(request, pk):
    """Remove a state's GSTIN.

    Deleted outright rather than soft-deleted: this table holds configuration,
    not history. Nothing references a row by id — the reconciliation side looks
    GSTINs up by (vertical, state) — so removing one only means the module
    stops recognising that registration until it is entered again.
    """
    _require(request.user, roles.is_admin)
    row = get_object_or_404(ReconVerticalGstin, pk=pk)
    label = row.entity_name
    # Every vertical keeps at least one state with a GSTIN.
    others = (ReconVerticalGstin.objects.filter(vertical=row.vertical, is_active=True)
              .exclude(pk=row.pk))
    if not others.exists():
        return _verticals_redirect(
            f"{label} is {row.vertical.code}'s only registered state, and a vertical "
            "needs at least one. Add another state's GSTIN first, or deactivate the "
            "vertical.", "bad")
    row.delete()
    return _verticals_redirect(f"GSTIN for {label} removed.")


@login_required
@require_POST
def vertical_save(request, pk=None):
    _require(request.user, roles.is_admin)
    vertical = get_object_or_404(ReconVerticalMaster, pk=pk) if pk else ReconVerticalMaster(
        created_by=request.user)
    code = roles.vertical_code(request.POST.get("code") or request.POST.get("name"))
    if not code:
        return _verticals_redirect("Enter a vertical code, for example MHPL.", "bad")
    if vertical.pk and code != vertical.code:
        return _verticals_redirect(
            "A saved vertical code cannot be renamed because uploaded data uses it. "
            "Add the new code and deactivate the old one instead.", "bad")
    duplicate = ReconVerticalMaster.objects.exclude(pk=vertical.pk)
    if duplicate.filter(code__iexact=code).exists():
        return _verticals_redirect(f"{code} is already in the master.", "bad")

    # A new vertical starts with its first state and that state's GSTIN, saved
    # together: a vertical with no registered GSTIN cannot be picked, uploaded
    # to or assigned (roles.registered_vertical_codes), so creating one empty
    # would only leave a dead entry in the master.
    first = None
    if not vertical.pk:
        state = (request.POST.get("state") or "").strip()
        if not state:
            return _verticals_redirect(
                "A new vertical needs its first state and that state's GSTIN.", "bad")
        try:
            gstin = gstins.validate(request.POST.get("gstin"), state)
        except ValidationError as exc:
            return _verticals_redirect(" ".join(exc.messages), "bad")
        owner = (ReconVerticalGstin.objects.filter(gstin__iexact=gstin)
                 .select_related("vertical").first())
        if owner:
            return _verticals_redirect(
                f"{gstin} is already registered under {owner.entity_name}. "
                "A GSTIN belongs to one vertical.", "bad")
        first = (state, gstin)

    vertical.name = code
    vertical.code = code
    try:
        with transaction.atomic():
            vertical.save()
            if first:
                ReconVerticalGstin.objects.create(
                    vertical=vertical, state=first[0], gstin=first[1],
                    created_by=request.user)
    except IntegrityError:
        return _verticals_redirect(f"{code} or that GSTIN is already in the master.", "bad")
    if first:
        return _verticals_redirect(
            f"{code} saved with {code}_{first[0]} under {first[1]}. Add its other "
            "states' GSTINs from the vertical's row.")
    return _verticals_redirect(f"{code} saved. It grants access to every {code} state.")


@login_required
@require_POST
def vertical_toggle(request, pk):
    _require(request.user, roles.is_admin)
    vertical = get_object_or_404(ReconVerticalMaster, pk=pk)
    vertical.is_active = not vertical.is_active
    vertical.save(update_fields=["is_active", "updated_at"])
    state = "activated" if vertical.is_active else "deactivated"
    return _verticals_redirect(f"{vertical.name} {state}.")


@login_required
@require_POST
def vertical_delete(request, pk):
    _require(request.user, roles.is_admin)
    vertical = get_object_or_404(ReconVerticalMaster, pk=pk)
    name = vertical.name
    try:
        vertical.delete()
    except ProtectedError:
        return _verticals_redirect(
            "This vertical is in use. Deactivate it to keep historical data intact.", "bad")
    return _verticals_redirect(f"{name} deleted.")


@ensure_csrf_cookie
@login_required
def month_upload_view(request):
    """Historical upload results, even after a later import changes a record."""
    _require(request.user, roles.can_view)
    items, spec = filters.historical_upload_items(request.GET, request.user)
    page = Paginator(items, 25).get_page(request.GET.get("page") or 1)
    columns = (*schema.ALL_COLUMNS, "GSTR 1", "SEGMENT", "REASON REMARK")
    rows = []
    for item in page.object_list:
        source = item.snapshot
        rows.append({
            "uploaded_at": item.uploaded_at,
            "filename": item.monthly_run.upload_job.filename
                        if item.monthly_run.upload_job else "",
            "financial_year": item.monthly_run.financial_year,
            "month": item.monthly_run.month,
            "values": [*[source.get(column) for column in schema.ALL_COLUMNS],
                       source.get("Gstr1Section"), source.get("Segment"),
                       source.get("ReasonRemark")],
        })
    query = request.GET.copy()
    query.pop("page", None)
    return render(request, "reconciliation/month_uploads.html", {
        "recon_perms": roles.permissions_for(request.user),
        "verticals": list(roles.available_verticals(request.user)),
        "financial_years": _period_options(request.user)[0],
        "month_choices": _period_options(request.user)[1],
        "upload_years": _upload_year_options(request.user),
        "spec": spec, "page": page, "rows": rows, "columns": columns,
        "query_string": query.urlencode(),
    })


@login_required
@require_GET
def export_month_uploads(request):
    """The same immutable history selected by the month-wise upload page.

    The page's Export button builds it in the background (export_start, kind
    "month"); this URL serves small selections directly.
    """
    _require(request.user, roles.can_export)
    return _sync_export(request, ReconExportJob.KIND_MONTH_UPLOADS)


@login_required
@require_GET
def monthly_run_detail(request, pk):
    """Immutable invoice results from one saved upload/month."""
    _require(request.user, roles.can_view)
    run = get_object_or_404(
        ReconMonthlyRun.objects.filter(
            roles.vertical_scope_q(request.user, "vertical_name"))
        .select_related("upload_job"), pk=pk)
    page = Paginator(ReconRunItem.objects.filter(monthly_run=run).order_by("pk"),
                     25).get_page(request.GET.get("page") or 1)
    columns = (*schema.ALL_COLUMNS, "GSTR 1", "SEGMENT", "REASON REMARK")
    rows = []
    for item in page.object_list:
        source = item.snapshot
        rows.append([*[source.get(column) for column in schema.ALL_COLUMNS],
                     source.get("Gstr1Section"), source.get("Segment"),
                     source.get("ReasonRemark")])
    return render(request, "reconciliation/monthly_run.html", {
        "recon_perms": roles.permissions_for(request.user),
        "run": run, "page": page, "columns": columns, "rows": rows,
    })


#: Which stored column each clickable money column of the pivot sums.
_CELL_COLUMNS = {
    "gst":  ("GSTDocumentTaxableValue",  "GST"),
    "einv": ("EINVDocumentTaxableValue", "EINV"),
    "ewb":  ("EWBDocumentTaxableValue",  "EWB"),
}

#: A cell can cover a whole vendor, so the list is capped. The total is always
#: aggregated over the full set, never over the truncated page, so the figure
#: shown still reconciles with the cell that was clicked.
_CELL_ROW_LIMIT = 500


@login_required
@require_GET
def pivot_cell(request):
    """The documents behind one pivot cell: invoice number, party, amount.

    Answers "where does this total come from". The scope is the dashboard's own
    filtered queryset narrowed by whichever grouping levels the clicked cell
    carries — a detail cell sends all five, a subtotal band only the levels
    above it, and the grand total none at all — so the sum returned here is the
    same number the cell is showing.
    """
    _require(request.user, roles.can_view)

    column = (request.GET.get("column") or "").lower()
    if column not in _CELL_COLUMNS:
        return JsonResponse({"error": "Unknown column."}, status=400)
    field, label = _CELL_COLUMNS[column]

    records_qs, _ = filters.filtered_records(request.GET, user=request.user)
    records_qs = records_qs.filter(IsDeleted=False)
    records_qs, _ = pivot.partition_records(records_qs)

    crumbs = []
    for name in pivot.GROUP_FIELDS:
        if name not in request.GET:
            continue
        value = request.GET.get(name) or ""
        if value:
            records_qs = records_qs.filter(**{name: value})
        else:
            # pivot._s() folds NULL and '' into one group, so the drill-down
            # has to match both or a blank-segment cell would open empty.
            records_qs = records_qs.filter(
                Q(**{name: ""}) | Q(**{f"{name}__isnull": True}))
        crumbs.append(value or "(blank)")

    presence_columns = (
        "GstDocumentDate", "EINVDocumentDate", "EINVDocumentStatus",
        "EWBDocumentDate", "EWBDocumentStatus", "EwbNumber",
        "EWBCancelledReason", "EWBPushStatus", "GstVsEwbSection",
        "ReasonRemark")
    page = list(
        records_qs.only("id", "DocumentNumber", "DocumentType",
                        "GSTDocumentTaxableValue", "EINVDocumentTaxableValue",
                        "EWBDocumentTaxableValue", field,
                        *presence_columns,
                        *ReconRecord.PARTY_COLUMNS)
        .order_by("-" + field, "DocumentNumber")[:_CELL_ROW_LIMIT + 1]
    )
    truncated = len(page) > _CELL_ROW_LIMIT
    page = page[:_CELL_ROW_LIMIT]

    totals = records_qs.aggregate(total=Sum(field), documents=Count("id"))
    # EWB is unfiltered here for the same reason it is unfiltered in
    # ``pivot.pivot_groups``: this modal opens from a pivot cell and has to
    # total to the figure that was clicked.
    source_totals = records_qs.aggregate(
        GST=Sum("GSTDocumentTaxableValue", filter=pivot.source_reportable_q("GST")),
        EINV=Sum("EINVDocumentTaxableValue", filter=pivot.source_reportable_q("EINV")),
        EWB=Sum("EWBDocumentTaxableValue"),
    )
    # How much of that EWB total has no live e-way bill behind it — cancelled
    # on the portal, not generated yet, or missing its bill number or date.
    # It is counted in the total (the filed report counts it) and disclosed
    # here, so a cancelled Rs 2 cr gate-pass is visible rather than silently
    # netted out of a number nobody can then reconcile.
    unverified_ewb_total = records_qs.filter(
        ~pivot.source_presence_q("EWB")
    ).aggregate(total=Sum("EWBDocumentTaxableValue"))["total"] or Decimal("0")

    return JsonResponse({
        "column": label,
        "crumbs": crumbs,
        "documents": totals["documents"] or 0,
        "shown": len(page),
        "truncated": truncated,
        "total": rupees(totals["total"] or Decimal("0")),
        "source_totals": {
            source: rupees(source_totals.get(source) or Decimal("0"))
            for source in ("GST", "EINV", "EWB")
        },
        # ``rupees`` prints zero as an em dash, so the formatted string can
        # never be tested for "is there anything to warn about" -- "—" is not
        # "0" and the banner fired on every cell. The flag carries that answer
        # and the string stays purely for display.
        "unverified_ewb_total": rupees(unverified_ewb_total),
        "has_unverified_ewb": bool(unverified_ewb_total),
        "rows": [{
            "number": record.DocumentNumber or "(no number)",
            "party": record.display_party or "—",
            "amount": rupees(record.get(field) or Decimal("0")),
            "GST": rupees(exports._source_amount(record, "GST") or Decimal("0")),
            "EINV": rupees(exports._source_amount(record, "EINV") or Decimal("0")),
            "EWB": rupees(exports._source_amount(record, "EWB") or Decimal("0")),
            "ewb_evidence": exports._ewb_evidence(record),
        } for record in page],
    })


@login_required
@require_GET
def pivot_cell_export(request):
    """Download the complete three-source breakdown for a pivot cell."""
    _require(request.user, roles.can_export)
    column = (request.GET.get("column") or "").lower()
    if column not in _CELL_COLUMNS:
        return _error("Unknown column.", status=400)

    records_qs, _ = filters.filtered_records(request.GET, user=request.user)
    records_qs = records_qs.filter(IsDeleted=False)
    records_qs, _ = pivot.partition_records(records_qs)
    for name in pivot.GROUP_FIELDS:
        if name not in request.GET:
            continue
        value = request.GET.get(name) or ""
        if value:
            records_qs = records_qs.filter(**{name: value})
        else:
            records_qs = records_qs.filter(
                Q(**{name: ""}) | Q(**{f"{name}__isnull": True}))

    if not records_qs.exists():
        return _error("Nothing matches this pivot cell.")
    return _xlsx_response(
        exports.pivot_cell_workbook(records_qs),
        f"GST_Cell_Breakdown_{_stamp()}.xlsx",
    )


@ensure_csrf_cookie
@login_required
def dashboard(request):
    """The filing summary pivot."""
    _require(request.user, roles.can_view)

    records_qs, spec = filters.filtered_records(request.GET, user=request.user)
    # Removed records never appear on the dashboard: a filing summary that
    # counts documents someone deleted is not a filing summary.
    records_qs = records_qs.filter(IsDeleted=False)

    # Every record remains in the main pivot. Missing-source and mismatch
    # reasons are separate detail rows so their present-source amounts remain
    # auditable instead of being hidden in a second sheet.
    main_qs, _ = pivot.partition_records(records_qs)
    rows = pivot.build_pivot(main_qs)
    heads = pivot.letterheads(main_qs) if rows else {}

    # Tiles, charts, insights and the vendor table all come from one call, so
    # the analytics half of the screen and the pivot below it can never be
    # describing different populations.
    analysis = analytics.build(records_qs)
    summary = {"documents": analysis["kpis"]["documents"],
               "vendors": analysis["kpis"]["vendors"]}
    period = records_qs.aggregate(
        d_from=Min("GstDocumentDate"), d_to=Max("GstDocumentDate"))

    # Where the letterhead banners go: before the first detail row of each
    # vendor. Worked out here so the template stays a loop with no lookahead.
    banner_at = {}
    last = None
    for index, row in enumerate(rows):
        if row.kind == pivot.DETAIL and row.entity != last:
            banner_at[index] = heads.get(row.entity, {"name": row.entity, "period": ""})
            last = row.entity
        elif row.kind == pivot.ENTITY_TOTAL:
            last = None

    # The stale-rules guard: how many unpinned rows in scope were classified
    # under an older version of the rules than the one in force now. Shown as a
    # banner on the dashboard with a Re-run button when non-zero, so a filing
    # team never sees a summary made of mixed-rule verdicts without being told.
    stale = stale_count(records_qs)

    years, months = _period_options(request.user)
    raw_page = Paginator(records_qs.order_by("id"), 25).get_page(
        request.GET.get("raw_page") or 1)
    raw_rows = [{"id": record.pk, "values": [
        *[getattr(record, column) for column in schema.ALL_COLUMNS],
        record.Gstr1Section, record.Segment, record.ReasonRemark,
    ]} for record in raw_page.object_list]
    raw_query = request.GET.copy()
    raw_query.pop("raw_page", None)
    monthly_runs = ReconMonthlyRun.objects.filter(
        roles.vertical_scope_q(request.user, "vertical_name"))
    if spec.vendor:
        monthly_runs = monthly_runs.filter(vertical_name=spec.vendor)
    if spec.financial_year:
        monthly_runs = monthly_runs.filter(financial_year=spec.financial_year)
    if spec.month:
        monthly_runs = monthly_runs.filter(month=spec.month)
    context = {
        "recon_perms": roles.permissions_for(request.user),
        "rows": [(index, row, banner_at.get(index)) for index, row in enumerate(rows)],
        "has_rows": bool(rows),
        "any_records": _records(request.user).filter(IsDeleted=False).exists(),
        "spec": spec,
        "vendors": _vertical_options(request.user),
        "financial_years": years,
        "month_choices": months,
        "upload_years": _upload_year_options(request.user),
        "summary": summary,
        "period": pivot.format_period(period["d_from"], period["d_to"]),
        "health_counts": _health_counts(records_qs),
        "stale_count": stale,
        "analysis": analysis,
        # The chart series, handed to Chart.js through |json_script rather than
        # a second request — the page already has the numbers.
        "chart_data": {
            "trend": analysis["trend"],
            "reasons": analysis["reasons"],
            "presence": analysis["presence"],
            "sections": analysis["sections"],
        },
        "query_string": request.GET.urlencode(),
        "raw_columns": (*schema.ALL_COLUMNS, "GSTR 1", "SEGMENT", "REASON REMARK"),
        "raw_rows": raw_rows,
        "raw_page": raw_page,
        "raw_query_string": raw_query.urlencode(),
        "monthly_runs": monthly_runs.select_related("upload_job").order_by("-created_at")[:24],
    }
    return render(request, "reconciliation/dashboard.html", context)


@ensure_csrf_cookie
@login_required
def billing_types(request):
    """The 53-code master the classifier reads."""
    _require(request.user, roles.can_manage_masters)

    rows = list(ReconBillingType.objects.all())
    usage = {
        row["GSTCustom1"]: row["n"]
        for row in (_records(request.user).filter(IsDeleted=False)
                    .exclude(GSTCustom1__isnull=True).exclude(GSTCustom1="")
                    .values("GSTCustom1").annotate(n=Count("id")))
    }
    context = {
        "recon_perms": roles.permissions_for(request.user),
        "rows": rows,
        "usage": usage,
        "doc_types": ["Invoice", "Service", "Scrap Invoice", "Credit note",
                      "Debit note", "Challan", "Jobwork", "Exempt"],
    }
    return render(request, "reconciliation/billing_types.html", context)


@ensure_csrf_cookie
@login_required
def sales_types(request):
    """The sales-type master: which GSTR-1 section each transaction type files
    under. Add a row here when the export starts carrying a new code."""
    _require(request.user, roles.can_manage_masters)

    rows = list(ReconSalesType.objects.all())
    usage = {
        row["GstTransactionType"]: row["n"]
        for row in (_records(request.user).filter(IsDeleted=False)
                    .exclude(GstTransactionType__isnull=True)
                    .exclude(GstTransactionType="")
                    .values("GstTransactionType").annotate(n=Count("id")))
    }
    # Codes the file carries that the master has no row for. These are the ones
    # worth adding, and the screen says so rather than leaving someone to
    # compare two lists by eye.
    known = {row.code.upper() for row in rows}
    unmapped = sorted(
        ({"code": code, "count": count} for code, count in usage.items()
         if code and code.upper() not in known),
        key=lambda item: -item["count"])

    context = {
        "recon_perms": roles.permissions_for(request.user),
        "rows": rows,
        "usage": usage,
        "unmapped": unmapped,
        "sections": ["B2B", "B2CS", "B2CL", "B2CL_CDNUR", "CDNR", "DDNR",
                     "WPAY", "WOPAY", "EXEMPT", "JOBWORK", "CONSG", "LBT",
                     "ITC_Rev", "EXCEPTION", "UNMAPPED"],
    }
    return render(request, "reconciliation/sales_types.html", context)


# ── filter option lists ──────────────────────────────────────────────────────

def _counted(queryset, column, deleted_scope=False):
    base = queryset if deleted_scope else queryset.filter(IsDeleted=False)
    rows = (base.exclude(**{f"{column}__isnull": True}).exclude(**{column: ""})
            .values(column).annotate(n=Count("id")).order_by("-n"))
    return [{"value": row[column], "count": row["n"]} for row in rows]


def _vertical_options(user):
    """The verticals this user can actually pick in the records filter.

    This used to count EntityGstin and then keep only the values that appeared
    in `available_verticals`, which holds vertical NAMES. A GSTIN is never a
    vertical name, so the intersection was always empty and the Vertical
    dropdown on the records screen had no options at all — while the filter
    behind it worked fine, matching on EntityName. The column counted here now
    matches the column filters.py filters on.

    Only locations whose state GSTIN is registered under an active vertical
    are offered (``roles.registered_locations``). Records from anywhere else
    stay in the grid — this decides what can be picked, not what can be seen.

    Listed regardless of deleted state: picking a vertical and picking
    active-or-deleted are independent choices.
    """
    registered = roles.registered_locations()
    options = [option for option in
               _counted(_records(user), "EntityName", deleted_scope=True)
               if roles.is_registered_location(option["value"], registered)]
    for option in options:
        option["label"] = option["value"]
    return sorted(options, key=lambda option: option["value"])


def _filter_options(user):
    records_qs = _records(user)
    return {
        "vendors": _vertical_options(user),
        "reasons": _counted(records_qs, "ReasonRemark"),
        "presence": sorted(_counted(records_qs, "Presence"),
                           key=lambda row: row["value"]),
        "segments": _counted(records_qs, "Segment"),
        "sections": _counted(records_qs, "Gstr1Section"),
    }


def _health_counts(queryset):
    """How many Clear / Watch / Exception rows the current view holds.

    ``.order_by()`` first, and it is not cosmetic. Django folds a queryset's
    ordering columns into the GROUP BY of a ``.values().annotate()``, so
    counting over the *sorted* grid queryset grouped by ``id`` — one group per
    record, every count 1. The tiles read "1 / 1 / 1" against 3,732 documents
    and nobody could tell whether that was the data or the page.
    """
    counts = {"ok": 0, "warn": 0, "bad": 0}
    tally = queryset.order_by().values("Health").annotate(n=Count("id"))
    for row in tally:
        if row["Health"] in counts:
            counts[row["Health"]] = row["n"]
    return counts


def _cancelled_count(queryset):
    """How many cancelled invoices the current view holds — either side.

    Counted off the raw queryset rather than the active-only grid so the
    Cancelled tile reads the same number whether the user has the cancelled
    filter on or off: it is a running total of what is cancellable in scope,
    not an echo of the filter.
    """
    return queryset.order_by().filter(
        Q(GSTDocumentStatus__iexact="Cancelled")
        | Q(EINVDocumentStatus__iexact="Cancelled")
    ).count()


@login_required
@require_GET
def filter_options(request):
    """Refreshed after anything that changes the counts."""
    _require(request.user, roles.can_view)
    return _ok(options=_filter_options(request.user))


# ── the grid ─────────────────────────────────────────────────────────────────

@login_required
@require_GET
def records_data(request):
    _require(request.user, roles.can_view)

    queryset, spec = filters.filtered_records(request.GET, user=request.user)
    queryset, sort, direction = filters.order_records(
        queryset, request.GET.get("sort"), request.GET.get("dir"))

    try:
        page_size = min(MAX_PAGE_SIZE, max(10, int(request.GET.get("page_size", PAGE_SIZE))))
    except (TypeError, ValueError):
        page_size = PAGE_SIZE

    paginator = Paginator(queryset, page_size)
    page = paginator.get_page(request.GET.get("page") or 1)

    page_records = list(page.object_list)
    uploader_names = _uploader_names(page_records)

    # The denominator matches the same active/deleted/all scope as the view, so
    # "12 of 3,733" means something. Comparing a filtered active count against
    # a total that included removed rows would be quietly misleading.
    scope_total = filters.apply_status(_records(request.user), spec.status).count()

    return _ok(
        rows=[_row(record, uploader_names) for record in page_records],
        page=page.number,
        pages=paginator.num_pages,
        filtered=paginator.count,
        total=scope_total,
        page_size=page_size,
        sort=sort,
        dir=direction,
        health=_health_counts(queryset),
        cancelled=_cancelled_count(queryset),
        narrowed=spec.is_narrowed,
        describe=spec.describe(),
        notices=spec.notices,
    )


# ── single record ────────────────────────────────────────────────────────────

@login_required
@require_GET
def record_detail(request, pk):
    """Every one of the 204 source columns, grouped for the edit drawer."""
    _require(request.user, roles.can_view)
    record = get_object_or_404(_records(request.user), pk=pk)

    groups = []
    for name, label, columns in schema.grouped_columns():
        groups.append({
            "name": name,
            "label": label,
            "fields": [
                {"column": column, "value": _format_for_edit(getattr(record, column))}
                for column in columns
            ],
        })

    return _ok(
        record=_row(record),
        groups=groups,
        classification={
            "ReasonRemark": record.ReasonRemark or "",
            "Segment": record.Segment or "",
            "Gstr1Section": record.Gstr1Section or "",
            "Health": record.Health or "",
            "ManualReason": record.ManualReason,
        },
        audit={
            "CreatedBy": record.CreatedBy or "",
            "SourceFile": record.SourceFile or "",
            "UpdatedAt": record.UpdatedAt.isoformat() if record.UpdatedAt else "",
            "DeletedBy": record.DeletedBy or "",
            "ReconciledAt": record.ReconciledAt.isoformat() if record.ReconciledAt else "",
            "ReconciledByUpload": (record.ReconciledByJob.filename
                                    if record.ReconciledByJob_id else ""),
        },
    )


# ── the document detail modal ────────────────────────────────────────────────
#
# Read-only, and deliberately not the edit drawer. The drawer exists to change
# a record; this exists to answer "why does this row say that", which is a
# different question and a different risk — nobody should have to open an
# editable form to find out why a remark was generated.

def _source_columns():
    """The 204 columns, split by which source they describe.

    Grouped so the modal can show GSTR-1, the e-invoice and the e-way bill side
    by side: comparing them is the whole job, and a single alphabetical list of
    204 fields makes that comparison impossible.
    """
    groups = {key: [] for key in ("Document", "GST", "EINV", "EWB", "Comparison", "Other")}
    for column in schema.ALL_COLUMNS:
        groups[schema.group_for(column)].append(column)
    return groups


def _field(record, column):
    value = getattr(record, column, None)
    empty = value is None or (isinstance(value, str) and not value.strip())
    return {
        "column": column,
        # "NA" rather than a blank: the source genuinely does not carry this,
        # and an empty cell reads as "we lost it".
        "value": "NA" if empty else _format_for_edit(value),
        "empty": empty,
    }


@login_required
@require_GET
def record_document(request, pk):
    """Everything behind one document, and why it was classified as it was."""
    _require(request.user, roles.can_view)
    record = get_object_or_404(_records(request.user), pk=pk)

    derived, ctx = explain_record(record, **load_masters())

    # The MAP, per source: is it here, is it expected to agree, what does it say.
    sources = []
    for source in SOURCES:
        sources.append({
            "key": source,
            "label": SOURCE_LABELS[source],
            "present": ctx.present(source),
            "applicable": ctx.applicable(source),
            "taxable": _money(ctx.taxable(source)),
        })

    rule = ctx.rule
    groups = _source_columns()

    return _ok(
        record=_row(record),
        verdict={
            "presence": ctx.presence,
            "remark": derived["ReasonRemark"],
            "health": derived["Health"],
            "segment": derived["Segment"],
            "section": derived["Gstr1Section"],
            "max_gap": _money(derived["MaxGap"]),
            "tolerance": float(AMOUNT_TOLERANCE),
            "matched": ctx.matches(),
            "gap": _money(ctx.gap()),
            "rule_id": ctx.rule_id,
            "why": explain(ctx.rule_id) + (
                " It is filed under NAP, not GST, because GSTR-1 carries no value for it."
                if ctx.moved_to_nap else ""),
            "manual": record.ManualReason,
            "compared": [source for source, _ in ctx.compared],
            "sources": sources,
            "billing_type": None if rule is None else {
                "code": rule.code,
                "description": rule.description,
                "doc_type": rule.doc_type,
                "gst": rule.gst_applicable,
                "einv": rule.einv_applicable,
                "ewb": rule.ewb_applicable,
                "final_remark": rule.final_remark,
            },
            "billing_code": ctx.bt_code,
        },
        panels=[
            {
                "key": key,
                "label": label,
                "fields": [_field(record, column) for column in groups[key]],
            }
            for key, label in (
                ("Document", "Document"),
                ("GST", "GSTR-1"),
                ("EINV", "E-Invoice"),
                ("EWB", "E-Way Bill"),
                ("Comparison", "Portal verdicts"),
                ("Other", "Other"),
            )
            if groups[key]
        ],
        audit={
            "CreatedBy": record.CreatedBy or "NA",
            "SourceFile": record.SourceFile or "NA",
            "UpdatedAt": record.UpdatedAt.isoformat() if record.UpdatedAt else "",
            "ReconciledAt": record.ReconciledAt.isoformat() if record.ReconciledAt else "",
            "ReconciledByUpload": (record.ReconciledByJob.filename
                                    if record.ReconciledByJob_id else ""),
        },
    )


def _assign(record, payload, columns):
    """Parse and assign the columns present in ``payload``.

    Parsed exactly the way an import parses them — same ``parse_for`` — so a
    date typed into the drawer means what a date in the file means, and a
    number with a comma in it is still a number.
    """
    for column in columns:
        if column not in payload:
            continue
        value = parsing.parse_for(column, payload.get(column))
        if column in schema.DECIMAL_COLUMNS:
            value = quantize_decimal(value)
        record.set(column, value)


def _entity_name_for_gstin(gstin_value):
    """The vertical name a record under this GSTIN is filed as, or ``""``.

    ``<vertical code>_<registered state>`` - ``MHPL_GJ``, ``MHPL_Delhi`` - which
    is how every imported record under the six MHPL GSTINs is already named. An
    unregistered or blank GSTIN gives ``""``; the caller's GSTIN rule then says
    why. An active registration wins over an inactive one.
    """
    from .gstins import normalise
    from .models import ReconVerticalGstin

    gstin = normalise(gstin_value)
    if not gstin:
        return ""
    rows = [row for row in ReconVerticalGstin.objects.select_related("vertical")
            if normalise(row.gstin) == gstin]
    if not rows:
        return ""
    row = sorted(rows, key=lambda r: not r.is_active)[0]
    code = (row.vertical.code or "").strip().upper()
    state = (row.state or "").strip()
    return f"{code}_{state}" if code and state else code


def _gstin_refusal(user, record):
    """Why ``user`` may not file ``record`` under its GSTIN, or None if they may.

    A GSTIN belongs to the vertical it is registered under in the Vertical
    Master. Checking only the vertical name typed on the record let someone
    file a document against another vertical's GSTIN by pairing it with a
    vertical of their own. A record with no GSTIN is not filed under anyone's.
    """
    from .gstins import normalise

    gstin = normalise(record.EntityGstin)
    if not gstin:
        return None
    owner = importer._gstin_owners().get(gstin)
    if owner is None:
        return (f"GSTIN {gstin} is not registered in the Vertical Master. Ask a Reconciliation "
                "admin to register it under its vertical first.")
    if not roles.can_use_vertical_code(user, owner):
        return f"GSTIN {gstin} belongs to {owner}, which is not assigned to you."
    vertical = roles.vertical_code(record.EntityName)
    if vertical and vertical != owner:
        return (f"GSTIN {gstin} is registered to {owner}, not to {vertical}. "
                "Choose the vertical that owns this GSTIN.")
    return None


@login_required
@require_POST
def record_save(request, pk):
    """Save the edit drawer: every source column, plus the classification pins."""
    _require(request.user, roles.can_edit)
    record = get_object_or_404(_records(request.user), pk=pk)
    try:
        payload = _json_body(request)
    except _BadBody as exc:
        return _error(str(exc))
    fields = payload.get("fields") or {}

    filed_under = (record.EntityGstin, record.EntityName)
    _assign(record, fields, schema.ALL_COLUMNS)

    if not (record.DocumentNumber or "").strip():
        return _error("A document number is required.")

    classification = payload.get("classification") or {}
    record.ManualReason = bool(classification.get("ManualReason"))
    if record.ManualReason:
        # Only meaningful when pinned — otherwise the classifier is about to
        # overwrite all four anyway, and accepting them would make the form
        # look like it had saved something it had not.
        record.ReasonRemark = (classification.get("ReasonRemark") or "").strip()
        record.Segment = (classification.get("Segment") or "").strip()
        record.Gstr1Section = (classification.get("Gstr1Section") or "").strip()
        record.Health = (classification.get("Health") or "").strip()

    if not roles.can_use_vertical(request.user, record.EntityName):
        raise PermissionDenied("This vertical is not assigned to you.")
    # Only when the GSTIN or vertical changes: an older record whose GSTIN was
    # never registered can still have its other fields corrected.
    if (record.EntityGstin, record.EntityName) != filed_under:
        refusal = _gstin_refusal(request.user, record)
        if refusal:
            return _error(refusal, status=403)
    classify_record(record, **load_masters())
    record.save()

    activity.log(request.user, activity.RECORD_EDITED, target_type="record",
                 target_id=record.pk, document=record.DocumentNumber,
                 vertical=record.EntityName)
    return _ok(record=_row(record),
               message=f"{record.DocumentNumber} saved. Reason remark: {record.ReasonRemark}")


@login_required
@require_POST
def record_create(request):
    """Add one document by hand.

    Only the handful of fields the add form offers; everything else stays
    empty and can be filled in from the edit drawer. The reason remark is
    worked out from what was entered, the same as for an imported row.
    """
    _require(request.user, roles.can_edit)
    try:
        payload = _json_body(request)
    except _BadBody as exc:
        return _error(str(exc))

    record = ReconRecord(CreatedBy=request.user.get_username(),
                         CreatedAt=timezone.now(),
                         SourceFile="(entered by hand)")
    _assign(record, payload, schema.ALL_COLUMNS)

    if not (record.DocumentNumber or "").strip():
        return _error("A document number is required.")

    # The Add record form has no vertical field, so it sends a GSTIN and nothing
    # else. File the record under the vertical that GSTIN is registered to, as an
    # import would, instead of refusing a blank vertical before the GSTIN rule
    # (which is what decides who may file it) has been asked.
    if not (record.EntityName or "").strip():
        record.EntityName = _entity_name_for_gstin(record.EntityGstin)
    refusal = _gstin_refusal(request.user, record)
    if refusal:
        return _error(refusal, status=403)
    if not (record.EntityName or "").strip():
        return _error("Enter the Entity GSTIN so the record can be filed under its vertical.")
    if not roles.can_use_vertical(request.user, record.EntityName):
        raise PermissionDenied("This vertical is not assigned to you.")
    classify_record(record, **load_masters())
    record.save()
    activity.log(request.user, activity.RECORD_CREATED, target_type="record",
                 target_id=record.pk, document=record.DocumentNumber,
                 vertical=record.EntityName)
    return _ok(record=_row(record),
               message=f"Record created. Reason remark: {record.ReasonRemark}")


@login_required
@require_POST
def record_delete(request, pk):
    """Soft delete — recoverable from the Record status filter."""
    _require(request.user, roles.can_edit)
    record = get_object_or_404(_records(request.user), pk=pk)
    record.IsDeleted = True
    record.DeletedAt = timezone.now()
    record.DeletedBy = request.user.get_username()
    record.save(update_fields=["IsDeleted", "DeletedAt", "DeletedBy", "UpdatedAt"])
    activity.log(request.user, activity.RECORD_DELETED, target_type="record",
                 target_id=record.pk, document=record.DocumentNumber,
                 vertical=record.EntityName)
    return _ok(record=_row(record),
               message="Record removed. Switch Record status to \"Deleted only\" to restore it.")


@login_required
@require_POST
def record_restore(request, pk):
    _require(request.user, roles.can_edit)
    record = get_object_or_404(_records(request.user), pk=pk)
    record.IsDeleted = False
    record.DeletedAt = None
    record.DeletedBy = ""
    record.save(update_fields=["IsDeleted", "DeletedAt", "DeletedBy", "UpdatedAt"])
    activity.log(request.user, activity.RECORD_RESTORED, target_type="record",
                 target_id=record.pk, document=record.DocumentNumber,
                 vertical=record.EntityName)
    return _ok(record=_row(record), message="Record restored.")


@login_required
@require_POST
def remove_filtered(request):
    """Soft-delete whatever the current filters show — never the whole table.

    With several vendors' data in one table, an unscoped "clear everything"
    button is exactly the control that should not exist. Scoping it to the
    active filters means clearing one vendor's bad import can never touch
    anyone else's data, and the soft delete means it is recoverable either way.
    """
    _require(request.user, roles.can_import)
    try:
        payload = _json_body(request)
    except _BadBody as exc:
        return _error(str(exc))

    queryset, spec = filters.filtered_records(payload, user=request.user)
    if not spec.is_narrowed:
        return _error(
            "Choose at least one filter — vendor, date, remark — before removing "
            "records. This will not run unfiltered."
        )

    affected = queryset.filter(IsDeleted=False).update(
        IsDeleted=True, DeletedAt=timezone.now(), DeletedBy=request.user.get_username())

    activity.log(request.user, activity.RECORDS_BULK_REMOVED, rows=affected,
                 filters=spec.describe())
    return _ok(affected=affected,
               message=f"{affected:,} record(s) removed. Soft delete — recoverable "
                       "from the Record status filter.")


# ── upload and import ────────────────────────────────────────────────────────

@login_required
@require_POST
def upload(request):
    """Step 1: save the file and start reading it. Nothing is stored yet."""
    _require(request.user, roles.can_import)
    # The page sends large files in 25 MB pieces first (see upload_chunk) and
    # then posts only their upload_id; a plain file field still works too.
    upload_id = request.POST.get("upload_id", "")
    uploaded = None
    try:
        busy = jobs.busy_message(request.user)
        if busy:
            return _error(busy, status=409)
        uploaded = request.FILES.get("file") or chunked_upload.claim(request.user, upload_id)
        return _start_read(request, uploaded)
    finally:
        if upload_id:
            if uploaded is not None:
                uploaded.close()
            chunked_upload.discard(request.user, upload_id)


@login_required
@require_POST
def upload_chunk(request):
    """One 25 MB piece of a file on its way to :func:`upload`."""
    _require(request.user, roles.can_import)
    return chunked_upload.receive(request)


def _start_read(request, uploaded):
    if not uploaded:
        return _error("Choose a file first, or upload it again if it did not finish.")

    name = uploaded.name.casefold()
    if name.endswith(".xls"):
        return _error("The legacy .xls format isn't supported — please save as .xlsx "
                      "and try again.")
    if not name.endswith((".xlsx", ".xlsm", ".csv")):
        return _error("Please choose a .xlsx or .csv file.")

    mode = request.POST.get("mode") or ReconImportJob.MODE_UPSERT
    if mode not in dict(ReconImportJob.MODE_CHOICES):
        mode = ReconImportJob.MODE_UPSERT
    # Repeated document keys always update the latest stored record.
    mode = ReconImportJob.MODE_UPSERT
    # ``vertical`` is accepted for an older page still open in a browser. The
    # page posts parent vertical codes, never state/province names.
    selected = []
    for raw in [*request.POST.getlist("verticals"), request.POST.get("vertical", "")]:
        code = roles.vertical_code(raw)
        if code and code not in selected:
            selected.append(code)
    available = roles.available_vertical_codes(request.user)
    # Empty means "all I am allowed to upload", not "nothing".  This lets an
    # Admin read the full dump, while a User remains restricted to their own
    # assigned parent codes.  The importer enforces that stored scope again
    # before staging and before committing rows.
    if not selected:
        selected = available
    unavailable = [code for code in selected
                   if not roles.can_use_vertical_code(request.user, code)]
    if not selected or unavailable:
        # Name what they CAN do. "Choose a vertical assigned to your account"
        # leaves someone who has two verticals guessing which two.
        mine = roles.assigned_vertical_codes(request.user)
        return _error(
            ((", ".join(unavailable) + " is not assigned to your account. ")
             if unavailable else "Choose at least one vertical first. ") +
            ("You can upload: " + ", ".join(mine) + "." if mine else
             "No vertical is assigned to your account yet — contact the SCM "
             "Digital Support Team."),
            status=403)

    # Any earlier stage belonging to this user is abandoned — one upload at a
    # time, so "Confirm" can never import a file the user has forgotten about.
    _discard_stages(request.user)

    job = ReconImportJob.objects.create(
        kind=ReconImportJob.KIND_READ,
        mode=mode,
        created_by=request.user,
        created_by_role=roles.role_of(request.user) or "",
        filename=uploaded.name,
        vertical_name=selected[0],
        vertical_codes=selected,
        source_path=importer.save_upload(uploaded),
        phase="Queued",
    )
    importer.start_job(job)
    return _ok(job=_job_payload(job))


@login_required
@require_GET
def job_status(request, pk):
    _require(request.user, roles.can_access)
    job = _own_job(request.user, pk)
    if job.state in (ReconImportJob.STATE_QUEUED, ReconImportJob.STATE_RUNNING):
        # The page polls this while it waits. A job queued behind a full set
        # of slots is started here once one comes free, in case the finishing
        # job's own hand-off was missed (its worker died, or it ran in a thread
        # of a process that has since restarted) -- the same as export_status.
        # dispatch() also fails a running job whose worker has gone.
        jobs.dispatch()
        job.refresh_from_db()
    job = importer.expire_if_stale(job)
    return _ok(job=_job_payload(job))


@login_required
@require_GET
def preview(request, pk):
    """A page of the staged rows, before anything is written."""
    _require(request.user, roles.can_access)
    job = _own_job(request.user, pk)
    if not job.stage_path:
        return _error("There is nothing staged for this upload.")

    try:
        page = max(1, int(request.GET.get("page", 1)))
    except (TypeError, ValueError):
        page = 1

    offset = (page - 1) * PREVIEW_PAGE_SIZE
    try:
        rows = importer.read_stage(job.stage_path, limit=PREVIEW_PAGE_SIZE, offset=offset)
    except FileNotFoundError:
        return _error("The staged file is no longer available — please upload it again.")

    pages = max(1, -(-job.row_count // PREVIEW_PAGE_SIZE))
    return _ok(rows=[_staged_row(values) for values in rows],
               page=page, pages=pages, job=_job_payload(job))


@login_required
@require_GET
def preview_full(request, pk):
    """The staged file across all 204 columns, in the export's own layout.

    The upload step's own table shows eight columns, because eight is what you
    judge a classification on. This answers the other question — did every
    column land where I think it did — before anything is written.
    """
    _require(request.user, roles.can_access)
    job = _own_job(request.user, pk)
    if not job.stage_path:
        return _error("There is nothing staged for this upload.")

    try:
        rows = importer.read_stage(job.stage_path, limit=exports.PREVIEW_ROWS)
    except FileNotFoundError:
        return _error("The staged file is no longer available — please upload it again.")

    preview = previews.staged_preview(rows, job.row_count)
    preview["filename"] = job.filename
    return _ok(preview=preview)


@login_required
@require_POST
def confirm_import(request, pk):
    """Step 2: write the staged rows. One transaction — all or nothing."""
    _require(request.user, roles.can_import)
    job = _own_job(request.user, pk)
    mode = ReconImportJob.MODE_UPSERT

    # Claim the stage under a row lock. Two confirms — a double-click, a retry
    # racing the first request — used to both see the stage and each start an
    # import of the same file. Now the second waits for the first, finds the
    # stage already handed over, and is refused.
    with transaction.atomic():
        job = ReconImportJob.objects.select_for_update().get(pk=job.pk)
        if job.cancel_requested:
            return _error("This upload was cancelled. Upload the file again.")
        if job.state in (ReconImportJob.STATE_QUEUED, ReconImportJob.STATE_RUNNING):
            return _error("This upload is already being imported.", status=409)
        if not job.stage_path:
            return _error("There is nothing staged to import — upload a file first.",
                          status=409)
        busy = jobs.busy_message(request.user)
        if busy:
            return _error(busy, status=409)
        import_job = _hand_over_stage(request, job, mode)

    importer.start_job(import_job)
    return _ok(job=_job_payload(import_job))


def _hand_over_stage(request, job, mode):
    """Create the import job and move the stage to it. Call under the lock."""
    import_job = ReconImportJob.objects.create(
        kind=ReconImportJob.KIND_IMPORT,
        mode=mode,
        created_by=request.user,
        # Stamped again rather than copied from the read job: the role is the
        # one in force when the data is actually written.
        created_by_role=roles.role_of(request.user) or "",
        filename=job.filename,
        vertical_name=job.vertical_name,
        vertical_names=job.selected_verticals,
        vertical_codes=job.selected_vertical_codes,
        stage_path=job.stage_path,
        source_path=job.source_path,
        row_count=job.row_count,
        summary={**job.summary, "read_job_id": job.pk},
        phase="Queued",
    )
    # The read job hands its stage over: only one job owns it, so a retry after
    # a failed import re-uses the import job's own stage rather than the read's.
    ReconImportJob.objects.filter(pk=job.pk).update(stage_path="")
    return import_job


@login_required
@require_POST
def cancel_upload(request, pk):
    """Throw the staged rows away. Nothing was written, so nothing is undone.

    A job still queued or running is never pulled out from under itself: its
    stage is in use. It is marked instead, and stops at its next safe point —
    before the import's single write transaction — discarding its own stage.
    """
    _require(request.user, roles.can_import)
    job = _own_job(request.user, pk)
    if job.state in (ReconImportJob.STATE_QUEUED, ReconImportJob.STATE_RUNNING):
        ReconImportJob.objects.filter(pk=job.pk).update(cancel_requested=True)
        activity.log(request.user, activity.UPLOAD_CANCELLED, target_type="job",
                     target_id=job.pk, filename=job.filename, while_running=True)
        return _ok(message="Cancelling — the job will stop before anything is written.")
    _discard_stage(job)
    activity.log(request.user, activity.UPLOAD_CANCELLED, target_type="job",
                 target_id=job.pk, filename=job.filename)
    return _ok(message="Upload discarded.")


def _discard_stage(job):
    if job.stage_path:
        try:
            os.remove(job.stage_path)
        except OSError:
            pass
        ReconImportJob.objects.filter(pk=job.pk).update(stage_path="")


def _discard_stages(user):
    for job in ReconImportJob.objects.filter(created_by=user).exclude(stage_path=""):
        _discard_stage(job)


@login_required
@require_POST
def rerun_rules(request):
    """Re-classify every stored record against the current master."""
    _require(request.user, roles.can_import)
    busy = jobs.busy_message(request.user)
    if busy:
        return _error(busy, status=409)
    job = ReconImportJob.objects.create(
        kind=ReconImportJob.KIND_RERUN,
        created_by=request.user,
        phase="Queued",
    )
    importer.start_job(job)
    activity.log(request.user, activity.RULES_RERUN, target_type="job",
                 target_id=job.pk)
    return _ok(job=_job_payload(job))


# ── exports ──────────────────────────────────────────────────────────────────

def _stamp():
    return timezone.localtime().strftime("%Y%m%d_%H%M%S")


XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _xlsx_response(workbook, filename):
    """Send a workbook as a download, streamed from a temporary file.

    Saving straight into an ``HttpResponse`` holds the whole compressed file
    in the web process until the last byte is sent. The workbooks here are
    write-only, so their rows are already on disk; finishing the zip into an
    anonymous temporary file and streaming that keeps the download flat too.
    The file has no name on disk and is removed when the response closes it.

    ``FileResponse`` sets ``Content-Length`` from the file itself, which the
    dashboard download overlay uses for an honest byte-level progress bar.
    """
    handle = tempfile.TemporaryFile(suffix=".xlsx")
    try:
        sheet_safety.neutralise_workbook(workbook)   # no-op for write-only books
        workbook.save(handle)
        handle.seek(0)
    except Exception:
        handle.close()
        raise
    return FileResponse(handle, as_attachment=True, filename=filename,
                        content_type=XLSX_CONTENT_TYPE)


@login_required
@require_GET
def export_records_preview(request):
    """What the records export will contain, before it is downloaded.

    Rendered by previews.py from the exporter's own palette, so this is the
    file rather than an impression of it. Scoped by exactly the same filters
    the download uses — the point is to answer "did my filters do what I
    meant" without waiting for a 1.5 MB file first.
    """
    _require(request.user, roles.can_export)
    queryset, spec = filters.filtered_records(request.GET, user=request.user)
    queryset, _, _ = filters.order_records(
        queryset, request.GET.get("sort"), request.GET.get("dir"))

    total = queryset.count()
    if not total:
        return _error("Nothing matches the current filters.")

    preview = previews.records_preview(queryset, total)
    preview["describe"] = spec.describe()
    preview["filename"] = f"GST_Reconciliation_{_stamp()}.xlsx"
    return _ok(preview=preview)


@login_required
@require_GET
def export_summary_preview(request):
    """What the filing summary will look like, before it is downloaded.

    Role-aware for the same reason the download is: an Admin's file opens on
    the reconciliation pivot, a User's does not contain it. Previewing a sheet
    that will not be in the file you receive is worse than no preview, so a
    User is shown the validation sheet — the last sheet their export actually
    has, and the one they are going to read.
    """
    _require(request.user, roles.can_export)
    queryset, spec = filters.filtered_records(request.GET, user=request.user)
    queryset = queryset.filter(IsDeleted=False)
    is_admin = roles.is_admin(request.user)

    # The stale-rules guard: fail closed. A preview that quietly shows older-rule
    # verdicts is exactly what the business team asked us to stop producing. The
    # override lets someone who knows what they are doing download it anyway,
    # and the preview below marks the stale header so there is nothing silent
    # about it.
    stale = stale_count(queryset)
    allow_stale = request.GET.get("allow_stale") == "1"
    if stale and not allow_stale:
        return _error(
            f"{stale:,} record(s) in this view were classified under older "
            "rules. Re-run the rules, or add ?allow_stale=1 to export anyway.",
            status=409,
        )

    if is_admin:
        main_qs, _ = pivot.partition_records(queryset)
        rows = pivot.build_pivot(main_qs)
        if not rows:
            return _error("Nothing to preview yet.")
        preview = previews.summary_preview(rows, pivot.letterheads(main_qs))
    else:
        total = queryset.count()
        if not total:
            return _error("Nothing to preview yet.")
        preview = previews.validation_preview(
            queryset.order_by("EntityGstin", "DocumentNumber"), total)

    preview["sheets"] = list(
        exports.ADMIN_SHEETS if is_admin else exports.USER_SHEETS)
    preview["describe"] = spec.describe()
    preview["filename"] = f"GST_Filing_Summary_{_stamp()}.xlsx"
    preview["stale_count"] = stale
    if stale:
        # Rendered above the preview table so the on-screen view carries the
        # same warning the downloaded file will.
        preview["stale_warning"] = (
            f"STALE RULES — {stale:,} record(s) in this export were classified "
            "under an older version of the reason rules."
        )
    return _ok(preview=preview)


@login_required
@require_GET
def export_options(request):
    _require(request.user, roles.can_export)
    queryset, _ = filters.filtered_records(request.GET, user=request.user)
    from .pdf_exports import location_label
    names = queryset.order_by("EntityName").values_list("EntityName", flat=True).distinct()
    registered = roles.registered_locations()
    # Only locations with a registered GSTIN can be chosen to narrow an export.
    locations = [{"value": name, "label": location_label(name),
                  "vertical": roles.vertical_code(name)} for name in names
                 if name and roles.is_registered_location(name, registered)]
    return _ok(locations=locations, pdf_row_limit=PDF_ROW_LIMIT)


#: The most documents one PDF may hold — see export_jobs.PDF_ROW_LIMIT.
PDF_ROW_LIMIT = export_jobs.PDF_ROW_LIMIT


@login_required
@require_GET
def export_records(request):
    """Whatever the current filters show, as a real .xlsx (or PDF).

    The page's Export button builds the file in the background
    (:func:`export_start`); this URL serves small selections directly.
    """
    _require(request.user, roles.can_export)
    return _sync_export(request, ReconExportJob.KIND_RECORDS)


@login_required
@require_GET
def export_summary(request):
    """The filing summary, as a real .xlsx, with the sheets this role may have.

    A User receives the data and the per-line validation; an Admin receives
    those plus the consolidated Error sheet and the reconciliation pivot. The
    decision is made while the file is built (export_jobs._plan_summary) and
    the excluded sheets are never written, so a file forwarded on or a URL
    edited by hand cannot produce them. Large selections are built in the
    background (:func:`export_start`).
    """
    _require(request.user, roles.can_export)
    return _sync_export(request, ReconExportJob.KIND_SUMMARY)


@login_required
@require_GET
def export_classification_trace(request):
    _require(request.user, roles.can_export)
    return _sync_export(request, ReconExportJob.KIND_TRACE)


def _sync_export(request, kind):
    """A small export, built and sent inside this request.

    Above ``export_jobs.SYNC_ROW_LIMIT`` rows it refuses: a large file built
    here would hold a request open past the proxy timeout, inside the web
    process. The page's Export button never comes here — it starts a
    background export — so this only catches hand-typed and old links.
    """
    try:
        plan = export_jobs.plan_for(kind, request.user, request.GET)
    except export_jobs.PlanError as exc:
        return _error(str(exc), status=exc.status)
    if plan.rows > export_jobs.SYNC_ROW_LIMIT:
        return _error(
            f"This export has {plan.rows:,} documents, so it is built in the background. "
            "Use the Export button on the page; it shows the progress and downloads the "
            "file when it is ready.", status=409)
    activity.log(request.user, plan.activity_action, **plan.activity_meta)
    handle = tempfile.TemporaryFile()
    try:
        plan.write(handle)
        handle.seek(0)
    except Exception:
        handle.close()
        raise
    return FileResponse(handle, as_attachment=True, filename=plan.filename,
                        content_type=plan.content_type)


# ── background exports and the job panel ─────────────────────────────────────

def _export_payload(job):
    return {
        "id": job.pk,
        "type": "export",
        "kind": job.kind,
        "label": job.get_kind_display(),
        "format": job.format,
        "state": job.state,
        "phase": job.phase,
        "done": job.done,
        "total": job.total,
        "percent": job.percent,
        "rows": job.rows,
        "message": job.message,
        "filename": job.filename,
        "queue_position": jobs.queue_position(job),
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "download_url": (reverse("reconciliation:export_download", args=[job.pk])
                         if job.state == job.STATE_DONE and job.result_path else ""),
        "downloaded": bool(job.downloaded_at),
    }


def _own_export(user, pk):
    return get_object_or_404(ReconExportJob, pk=pk, created_by=user)


@login_required
@require_POST
def export_start(request):
    """Plan an export now; build it in the background. Returns the job."""
    _require(request.user, roles.can_export)
    try:
        payload = _json_body(request)
    except _BadBody as exc:
        return _error(str(exc))
    kind = (payload.get("kind") or "").strip()
    if kind not in export_jobs.KINDS:
        return _error("Unknown export.")
    query = QueryDict(str(payload.get("query") or "").lstrip("?"), mutable=True)
    fmt = (payload.get("format") or query.get("format") or "excel").strip()
    query["format"] = fmt
    try:
        plan = export_jobs.plan_for(kind, request.user, query, fmt)
    except export_jobs.PlanError as exc:
        return _error(str(exc), status=exc.status)
    # The same file, built earlier from data that has not changed since:
    # hand it over now instead of building it again (export_jobs.reuse_key).
    ready = export_jobs.reusable(export_jobs.reuse_key(plan, request.user, query),
                                 request.user)
    if ready is not None:
        ReconExportJob.objects.filter(pk=ready.pk).update(downloaded_at=None)
        ready.downloaded_at = None
        activity.log(request.user, plan.activity_action, reused=True, **plan.activity_meta)
        return _ok(job=_export_payload(ready), reused=True)
    busy = jobs.busy_message(request.user)
    if busy:
        return _error(busy, status=409)
    job = ReconExportJob.objects.create(
        kind=kind, format=plan.fmt, params=export_jobs.params_of(query),
        created_by=request.user, rows=plan.rows, total=plan.units, phase="Queued")
    jobs.submit(job)
    job.refresh_from_db()
    return _ok(job=_export_payload(job))


@login_required
@require_GET
def export_status(request, pk):
    _require(request.user, roles.can_export)
    job = _own_export(request.user, pk)
    if job.state in (job.STATE_QUEUED, job.STATE_RUNNING):
        # A job whose thread died is failed here; a queued job whose slot came
        # free is started here, in case the finishing job's hand-off was missed.
        jobs.dispatch()
        job.refresh_from_db()
    return _ok(job=_export_payload(job))


@login_required
@require_POST
def export_cancel(request, pk):
    _require(request.user, roles.can_export)
    job = _own_export(request.user, pk)
    if job.state == job.STATE_QUEUED:
        ReconExportJob.objects.filter(pk=job.pk, state=job.STATE_QUEUED).update(
            state=job.STATE_ERROR, phase="Cancelled", message="Export cancelled.",
            cancel_requested=True, finished_at=timezone.now())
        return _ok(message="Export cancelled.")
    if job.state == job.STATE_RUNNING:
        ReconExportJob.objects.filter(pk=job.pk).update(cancel_requested=True)
        return _ok(message="Cancelling — the export stops within a few seconds.")
    return _ok(message="That export has already finished.")


@login_required
@require_GET
def export_download(request, pk):
    """The finished file. Kept for an hour after the first download."""
    _require(request.user, roles.can_export)
    job = _own_export(request.user, pk)
    if job.state != job.STATE_DONE or not job.result_path or not os.path.exists(job.result_path):
        return _error("This file is no longer available. Please export it again.", status=410)
    ReconExportJob.objects.filter(pk=job.pk, downloaded_at__isnull=True).update(
        downloaded_at=timezone.now())
    content_type = (export_jobs.PDF if job.format == job.FORMAT_PDF else export_jobs.XLSX)
    return FileResponse(open(job.result_path, "rb"), as_attachment=True,
                        filename=job.filename, content_type=content_type)


@login_required
@require_GET
def jobs_active(request):
    """The person's running job — or a finished export not yet downloaded —
    so the progress panel can reappear after a reload or on another page."""
    _require(request.user, roles.can_access)
    job = jobs.active_job(request.user)
    if job is not None:
        payload = (_export_payload(job) if isinstance(job, ReconExportJob)
                   else _job_payload(job))
        return _ok(job=payload)
    ready = (ReconExportJob.objects.filter(
        created_by=request.user, state=ReconExportJob.STATE_DONE,
        downloaded_at__isnull=True, finished_at__gte=timezone.now() - timedelta(hours=1))
        .exclude(result_path="").order_by("-finished_at").first())
    return _ok(job=_export_payload(ready) if ready else None)


# ── billing-type master ──────────────────────────────────────────────────────

@login_required
@require_POST
def sales_type_save(request, pk):
    """Edit one sales type, or create the row for a code the file carries.

    Like the billing-type master, saving does not re-label anything by itself:
    the numbers move when the rules are re-run, which is a separate and
    deliberate action.
    """
    _require(request.user, roles.can_manage_masters)
    try:
        payload = _json_body(request)
    except _BadBody as exc:
        return _error(str(exc))

    if pk:
        rule = get_object_or_404(ReconSalesType, pk=pk)
    else:
        code = (payload.get("code") or "").strip().upper()
        if not code:
            return _error("A transaction-type code is required.")
        if ReconSalesType.objects.filter(code__iexact=code).exists():
            return _error(f"{code} is already in the master.")
        rule = ReconSalesType(code=code)

    error = _parse_sales_type_payload(rule, payload)
    if error:
        return _error(error)
    rule.save()

    # ``stale_count`` reads the fingerprint fresh — the save above moved it —
    # so the number here is "how many rows are now out of sync with the rules",
    # which is exactly what the master-save page needs to tell the user.
    stale = stale_count(_records(request.user))
    return _ok(message=f"{rule.code} saved. Re-run the reason rules to apply it "
                       "to records already imported.",
               stale_count=stale)


def _parse_sales_type_payload(rule, payload):
    """Put a payload's fields on ``rule``. Returns an error string, or None.

    The one place sales-type rules are checked — the edit form and the bulk
    upload both come through here.
    """
    section = (payload.get("gstr1_section") or "").strip()
    if not section:
        return "Choose the GSTR-1 section this type files under."
    rule.description = (payload.get("description") or "").strip()
    rule.gstr1_section = section
    rule.is_export = bool(payload.get("is_export"))
    rule.is_b2c = bool(payload.get("is_b2c"))
    rule.is_active = bool(payload.get("is_active", True))
    rule.notes = (payload.get("notes") or "").strip()
    return None


SALES_BULK_SHEET = "Sales types"
SALES_BULK_COLUMNS = ("Code", "Description", "GSTR-1 section", "Export", "B2C", "Active",
                      "Notes")
_SALES_FIELDS = ("description", "gstr1_section", "is_export", "is_b2c", "is_active", "notes")


def _sales_bulk_rows():
    yes = master_bulk.yes_no
    return [(rule.code, rule.description, rule.gstr1_section, yes(rule.is_export),
             yes(rule.is_b2c), yes(rule.is_active), rule.notes)
            for rule in ReconSalesType.objects.order_by("code")]


@login_required
@require_GET
def sales_type_bulk_template(request):
    """The sales-type master as a sheet, to edit and upload."""
    _require(request.user, roles.can_manage_masters)
    rows = _sales_bulk_rows()
    return master_bulk.template_response(
        filename="Reconciliation_Sales_Type_Template.xlsx",
        sheet_name=SALES_BULK_SHEET, columns=SALES_BULK_COLUMNS, rows=rows,
        widths={"Code": 12, "Description": 30, "GSTR-1 section": 18, "Notes": 40},
        guide=("Sales type master bulk upload — one row per GST transaction type",
               "Code: GstTransactionType exactly as the export spells it. An existing "
               "code is updated; a new one is added.",
               "GSTR-1 section: required — the section documents of this type file "
               "under, e.g. B2B, B2CL, B2CS, EXPWP.",
               "Export, B2C and Active: TRUE or FALSE.",
               "Changes do not re-label documents already imported. Press Re-run "
               "reason rules afterwards to apply them.",
               *master_bulk.COMMON_GUIDE))


def _apply_sales_bulk(rows):
    errors, plan, seen = [], [], {}
    existing = {rule.code.upper(): rule for rule in ReconSalesType.objects.all()}
    for number, row in rows:
        code = row.get("Code", "").strip().upper()
        if not code or len(code) > 20:
            errors.append(f"Row {number}: Code is required, up to 20 characters")
            continue
        if code in seen:
            errors.append(f"Row {number}: {code} is also on row {seen[code]}")
            continue
        seen[code] = number
        try:
            payload = {
                "description": row.get("Description", ""),
                "gstr1_section": row.get("GSTR-1 section", ""),
                "is_export": master_bulk.boolean(row.get("Export"), default=False),
                "is_b2c": master_bulk.boolean(row.get("B2C"), default=False),
                "is_active": master_bulk.boolean(row.get("Active"), default=True),
                "notes": row.get("Notes", ""),
            }
        except ValueError as exc:
            errors.append(f"Row {number}: {exc}")
            continue
        rule = existing.get(code) or ReconSalesType(code=code)
        before = {field: getattr(rule, field) for field in _SALES_FIELDS}
        error = _parse_sales_type_payload(rule, payload)
        if error:
            errors.append(f"Row {number}: {error}")
            continue
        plan.append((rule, before))
    if errors:
        raise master_bulk.BulkError(master_bulk.errors_message(errors, "sales type"))

    summary = {"added": 0, "updated": 0, "unchanged": 0}
    with transaction.atomic():
        for rule, before in plan:
            if rule.pk is None:
                rule.save()
                summary["added"] += 1
            elif before != {field: getattr(rule, field) for field in _SALES_FIELDS}:
                rule.save()
                summary["updated"] += 1
            else:
                summary["unchanged"] += 1
    return summary


@login_required
@require_POST
def sales_type_bulk_upload(request):
    _require(request.user, roles.can_manage_masters)
    try:
        rows = master_bulk.read_rows(
            request.FILES.get("file"), sheet_name=SALES_BULK_SHEET,
            columns=SALES_BULK_COLUMNS, required=("Code", "GSTR-1 section"))
        summary = _apply_sales_bulk(rows)
    except master_bulk.BulkError as exc:
        return _master_redirect("reconciliation:sales_types", str(exc), "bad")
    activity.log(request.user, activity.MASTER_BULK_UPLOAD, target_type="master",
                 target_id="sales_types", **summary)
    message = (f"Sales types uploaded: {summary['added']} added, {summary['updated']} "
               f"updated, {summary['unchanged']} unchanged.")
    if summary["added"] or summary["updated"]:
        message += " Re-run the reason rules to apply them to records already imported."
    return _master_redirect("reconciliation:sales_types", message)


@login_required
@require_GET
def sez_impact_check(request):
    """Before SEZ moves under B2B: what would change, for the chosen period.

    Re-classifies the selection's SEZ documents with SEZ filed under B2B,
    compares every vertical's totals and the grand total, and rolls back.
    Nothing is saved; the answer is a workbook.
    """
    _require(request.user, roles.can_manage_masters)
    queryset, spec = filters.filtered_records(request.GET, user=request.user)
    result = sez.impact(queryset)
    activity.log(request.user, activity.SEZ_IMPACT, target_type="master",
                 target_id="sales_types", sez_documents=len(result.documents),
                 moved=len(result.moved), safe=result.safe, filters=spec.describe())
    return _xlsx_response(sez.workbook(result, description=", ".join(spec.describe())),
                          f"SEZ_Impact_Check_{_stamp()}.xlsx")


# ── portal-authored reason rules ─────────────────────────────────────────────
#
# Admin-only. A rule authored here refines whatever the hard-coded chain
# produced — see classify.apply_reason_rules. Saving a rule moves the fingerprint
# like a master edit, so the dashboard's Re-run banner surfaces afterwards.

_REASON_RULE_SEGMENT_CHOICES = [c[0] for c in ReconReasonRule.SEGMENT_CHOICES]
_REASON_RULE_HEALTH_CHOICES = [c[0] for c in ReconReasonRule.HEALTH_CHOICES]


def _rule_summary(rule):
    """A short "criteria -> output" sentence for the admin table."""
    criteria = []
    if rule.billing_type_code:
        criteria.append(f"billing {rule.billing_type_code}")
    if rule.document_type:
        criteria.append(f"doc {rule.document_type}")
    if rule.presence_mask:
        source_names = ("GST", "E-Invoice", "EWB")
        present = [label for marker, label in zip(rule.presence_mask, source_names)
                   if marker == "G" or marker == "E" or marker == "W"]
        absent = [label for marker, label in zip(rule.presence_mask, source_names)
                  if marker == "-"]
        if present:
            criteria.append(f"{', '.join(present)} present")
        if absent:
            criteria.append(f"{', '.join(absent)} absent")
    if rule.gstr1_section_in:
        criteria.append(f"section in [{rule.gstr1_section_in}]")
    if rule.gst_txn_type:
        criteria.append(f"txn {rule.gst_txn_type}")
    if rule.is_credit_note is not None:
        criteria.append("credit note" if rule.is_credit_note else "not credit note")
    if rule.gst_value_sign:
        criteria.append(f"gst value {rule.gst_value_sign}")
    if rule.condition_expr:
        try:
            conditions = json.loads(rule.condition_expr)
        except (TypeError, ValueError):
            conditions = {}
        known = set()
        if conditions.get("ewb_transaction_type") == "OTH" and conditions.get(
                "billing_code_blank") is True:
            criteria.append("EWB transaction is OTH and billing type code is blank")
            known.update(("ewb_transaction_type", "billing_code_blank"))
        if conditions.get("all_sources_present") is True:
            criteria.append("GST, E-Invoice and EWB are all present")
            known.add("all_sources_present")
        if conditions.get("all_three_values_within_tolerance") is True:
            criteria.append("all three amounts match within tolerance")
            known.add("all_three_values_within_tolerance")
        missing_labels = {
            "GST": "GST amount exists but GST evidence is missing",
            "EINV": "E-Invoice amount exists but E-Invoice evidence is missing",
            "EWB": "EWB amount exists but EWB evidence is missing",
        }
        missing_sources = conditions.get("amount_without_evidence", [])
        if isinstance(missing_sources, list):
            for source in missing_sources:
                if source in missing_labels:
                    criteria.append(missing_labels[source])
            if missing_sources:
                known.add("amount_without_evidence")
        if "source_presence" in conditions:
            criteria.append(f"source presence {conditions['source_presence']}")
            known.add("source_presence")
        if set(conditions) - known:
            criteria.append("additional special check")
    outputs = [f"segment {rule.segment}"]
    if rule.gstr1_section:
        outputs.append(f"section {rule.gstr1_section}")
    if rule.reason_remark:
        outputs.append(f"remark “{rule.reason_remark}”")
    return " · ".join(criteria) or "(always matches)", " · ".join(outputs)


@ensure_csrf_cookie
@login_required
def reason_rules(request):
    """The portal-authored reason rules screen — admin-only.

    Dynamic rules customize the standard classification; a blank output keeps
    the existing slot. Saving reminds the admin to rerun rules so stored
    records pick up the new verdict.
    """
    _require(request.user, roles.is_admin)
    _require(request.user, roles.can_manage_masters)
    rows = []
    for rule in ReconReasonRule.objects.select_related("created_by").all():
        criteria, outputs = _rule_summary(rule)
        rows.append({"rule": rule, "criteria": criteria, "outputs": outputs})

    context = {
        "recon_perms": roles.permissions_for(request.user),
        "rows": rows,
        "segment_choices": ReconReasonRule.SEGMENT_CHOICES,
        "health_choices": ReconReasonRule.HEALTH_CHOICES,
        "sign_choices": ReconReasonRule.SIGN_CHOICES,
        "document_types": ["Invoice", "Credit Note", "Debit Note", "Challan"],
    }
    return render(request, "reconciliation/reason_rules.html", context)


def _parse_rule_payload(rule, payload):
    """Pull a POST payload onto ``rule``. Returns an error string, or None."""
    name = (payload.get("name") or "").strip()
    if not name:
        return "A rule name is required."
    segment = (payload.get("segment") or "").strip()
    if segment not in _REASON_RULE_SEGMENT_CHOICES:
        return "Pick a segment."
    health = (payload.get("health") or "ok").strip()
    if health not in _REASON_RULE_HEALTH_CHOICES:
        health = "ok"

    presence = (payload.get("presence_mask") or "").strip().upper()
    if presence and (len(presence) != 3 or any(c not in "GEW-" for c in presence)):
        return "Presence mask must be exactly three characters from G, E, W, -."

    try:
        priority = int(payload.get("priority") or 100)
    except (TypeError, ValueError):
        return "Priority must be a whole number."
    if priority < 0:
        return "Priority must be zero or more."

    sign = (payload.get("gst_value_sign") or "").strip()
    if sign not in {c[0] for c in ReconReasonRule.SIGN_CHOICES}:
        sign = ""

    condition_expr = (payload.get("condition_expr") or "").strip()
    if condition_expr:
        try:
            conditions = json.loads(condition_expr)
        except (TypeError, ValueError):
            return "Advanced conditions must be valid JSON."
        allowed = {
            "source_presence", "ewb_transaction_type", "billing_code_blank",
            "all_sources_present", "all_three_values_within_tolerance",
            "amount_without_evidence",
        }
        if not isinstance(conditions, dict) or set(conditions) - allowed:
            return "Advanced conditions contain an unsupported field."
        presence_value = conditions.get("source_presence")
        if presence_value is not None and (
                not isinstance(presence_value, str) or len(presence_value) != 3
                or any(char not in "GEW-" for char in presence_value.upper())):
            return "source_presence must be a three-character G/E/W/- mask."
        for key in ("billing_code_blank", "all_sources_present",
                    "all_three_values_within_tolerance"):
            if key in conditions and not isinstance(conditions[key], bool):
                return f"{key} must be true or false."
        if "ewb_transaction_type" in conditions and not isinstance(
                conditions["ewb_transaction_type"], str):
            return "ewb_transaction_type must be text."
        amount_sources = conditions.get("amount_without_evidence", [])
        if (not isinstance(amount_sources, list)
                or any(not isinstance(source, str)
                       or source not in {"GST", "EINV", "EWB"}
                       for source in amount_sources)):
            return "amount_without_evidence accepts GST, EINV, and/or EWB."

    is_cn = payload.get("is_credit_note")
    if is_cn in ("", None, "any"):
        rule.is_credit_note = None
    else:
        rule.is_credit_note = bool(is_cn) and is_cn not in ("false", "0", 0, False)

    rule.name = name
    rule.priority = priority
    rule.is_active = bool(payload.get("is_active", True))
    rule.billing_type_code = (payload.get("billing_type_code") or "").strip().upper()
    rule.document_type = (payload.get("document_type") or "").strip()
    rule.presence_mask = presence
    rule.gstr1_section_in = (payload.get("gstr1_section_in") or "").strip()
    rule.gst_txn_type = (payload.get("gst_txn_type") or "").strip().upper()
    rule.gst_value_sign = sign
    rule.condition_expr = condition_expr
    rule.segment = segment
    rule.gstr1_section = (payload.get("gstr1_section") or "").strip()
    rule.reason_remark = (payload.get("reason_remark") or "").strip()
    rule.health = health
    return None


REASON_BULK_SHEET = "Reason rules"
REASON_BULK_COLUMNS = ("ID", "Name", "Priority", "Active", "Billing type code",
                       "Document type", "Presence mask", "GSTR-1 section in",
                       "GST transaction type", "Credit note", "GST value sign",
                       "Advanced conditions", "Segment", "GSTR-1 section",
                       "Reason remark", "Health")
_REASON_FIELDS = ("name", "priority", "is_active", "billing_type_code", "document_type",
                  "presence_mask", "gstr1_section_in", "gst_txn_type", "is_credit_note",
                  "gst_value_sign", "condition_expr", "segment", "gstr1_section",
                  "reason_remark", "health")


def _reason_bulk_rows():
    yes = master_bulk.yes_no

    def credit(value):
        return "any" if value is None else yes(value)

    return [(rule.pk, rule.name, rule.priority, yes(rule.is_active), rule.billing_type_code,
             rule.document_type, rule.presence_mask, rule.gstr1_section_in,
             rule.gst_txn_type, credit(rule.is_credit_note), rule.gst_value_sign,
             rule.condition_expr, rule.segment, rule.gstr1_section, rule.reason_remark,
             rule.health)
            for rule in ReconReasonRule.objects.order_by("priority", "pk")]


@login_required
@require_GET
def reason_rule_bulk_template(request):
    """The reason rules as a sheet, to edit and upload. ID identifies a rule."""
    _require(request.user, roles.can_manage_masters)
    rows = _reason_bulk_rows()
    return master_bulk.template_response(
        filename="Reconciliation_Reason_Rule_Template.xlsx",
        sheet_name=REASON_BULK_SHEET, columns=REASON_BULK_COLUMNS, rows=rows,
        widths={"ID": 8, "Name": 32, "Advanced conditions": 40, "Reason remark": 40},
        guide=("Reason rules bulk upload — one row per rule",
               "ID: keep it to update that rule; leave it blank to add a new rule. Two "
               "rules may share a name, so the ID is what identifies a rule.",
               "Name, Segment: required. Segment is one of " +
               ", ".join(_REASON_RULE_SEGMENT_CHOICES) + ".",
               "Priority: a whole number, 0 or more (lower runs first). Active: TRUE or FALSE.",
               "Presence mask: three characters from G, E, W, - (e.g. GE-), or blank.",
               "Credit note: TRUE, FALSE, or any (blank means any).",
               "GST value sign: +, -, 0, or blank for any.",
               "Advanced conditions: JSON, exactly as the edit form accepts it, or blank.",
               "Health: Clear, Watch or Exception (ok, warn, bad also accepted).",
               "Changes do not re-label documents already imported. Press Re-run "
               "reason rules afterwards to apply them.",
               *master_bulk.COMMON_GUIDE))


def _apply_reason_bulk(rows, actor):
    errors, plan, seen = [], [], {}
    existing = {rule.pk: rule for rule in ReconReasonRule.objects.all()}
    for number, row in rows:
        raw_id = row.get("ID", "").strip()
        rule = None
        if raw_id:
            try:
                rule_id = int(float(raw_id))
            except ValueError:
                errors.append(f"Row {number}: ID must be a number, or blank for a new rule")
                continue
            if rule_id in seen:
                errors.append(f"Row {number}: ID {rule_id} is also on row {seen[rule_id]}")
                continue
            seen[rule_id] = number
            rule = existing.get(rule_id)
            if rule is None:
                errors.append(f"Row {number}: there is no rule with ID {rule_id} — leave "
                              "ID blank to add a new rule")
                continue
        try:
            credit = row.get("Credit note", "").strip()
            payload = {
                "name": row.get("Name", ""),
                "priority": row.get("Priority", "") or 100,
                "is_active": master_bulk.boolean(row.get("Active"), default=True),
                "billing_type_code": row.get("Billing type code", ""),
                "document_type": row.get("Document type", ""),
                "presence_mask": row.get("Presence mask", ""),
                "gstr1_section_in": row.get("GSTR-1 section in", ""),
                "gst_txn_type": row.get("GST transaction type", ""),
                "is_credit_note": ("" if credit.casefold() in ("", "any")
                                   else master_bulk.boolean(credit)),
                "gst_value_sign": row.get("GST value sign", ""),
                "condition_expr": row.get("Advanced conditions", ""),
                "segment": row.get("Segment", ""),
                "gstr1_section": row.get("GSTR-1 section", ""),
                "reason_remark": row.get("Reason remark", ""),
                "health": master_bulk.health(row.get("Health")),
            }
            # A whole number typed in Excel comes back as "100.0".
            if isinstance(payload["priority"], str) and payload["priority"].endswith(".0"):
                payload["priority"] = payload["priority"][:-2]
        except ValueError as exc:
            errors.append(f"Row {number}: {exc}")
            continue
        target = rule or ReconReasonRule(created_by=actor)
        before = {field: getattr(target, field) for field in _REASON_FIELDS}
        error = _parse_rule_payload(target, payload)
        if error:
            errors.append(f"Row {number}: {error}")
            continue
        plan.append((target, before))
    if errors:
        raise master_bulk.BulkError(master_bulk.errors_message(errors, "reason rule"))

    summary = {"added": 0, "updated": 0, "unchanged": 0}
    with transaction.atomic():
        for rule, before in plan:
            if rule.pk is None:
                rule.save()
                summary["added"] += 1
            elif before != {field: getattr(rule, field) for field in _REASON_FIELDS}:
                rule.save()
                summary["updated"] += 1
            else:
                summary["unchanged"] += 1
    return summary


@login_required
@require_POST
def reason_rule_bulk_upload(request):
    _require(request.user, roles.can_manage_masters)
    try:
        rows = master_bulk.read_rows(
            request.FILES.get("file"), sheet_name=REASON_BULK_SHEET,
            columns=REASON_BULK_COLUMNS, required=("Name", "Segment"))
        summary = _apply_reason_bulk(rows, request.user)
    except master_bulk.BulkError as exc:
        return _master_redirect("reconciliation:reason_rules", str(exc), "bad")
    activity.log(request.user, activity.MASTER_BULK_UPLOAD, target_type="master",
                 target_id="reason_rules", **summary)
    message = (f"Reason rules uploaded: {summary['added']} added, {summary['updated']} "
               f"updated, {summary['unchanged']} unchanged.")
    if summary["added"] or summary["updated"]:
        message += " Re-run the reason rules to apply them to records already imported."
    return _master_redirect("reconciliation:reason_rules", message)


# ── master backups ───────────────────────────────────────────────────────────

def _master_backup_specs():
    """Every master, in the order the backup lists them. Each backup carries the
    master's upload sheet, so uploading the backup on that page restores it."""
    return {spec.key: spec for spec in (
        master_backup.Spec(
            key="verticals", title="Vertical Master", file_label="Vertical_Master",
            permission=roles.is_admin, sheet=VERTICAL_BULK_SHEET,
            columns=VERTICAL_BULK_COLUMNS, rows=_vertical_bulk_rows,
            models=((ReconVerticalMaster, "Verticals"),
                    (ReconVerticalGstin, "Vertical GSTINs"))),
        master_backup.Spec(
            key="billing-types", title="Billing Type Master", file_label="Billing_Types",
            permission=roles.can_manage_masters, sheet=BILLING_BULK_SHEET,
            columns=BILLING_BULK_COLUMNS, rows=_billing_bulk_rows,
            models=((ReconBillingType, "Billing types"),)),
        master_backup.Spec(
            key="sales-types", title="Sales Type Master", file_label="Sales_Types",
            permission=roles.can_manage_masters, sheet=SALES_BULK_SHEET,
            columns=SALES_BULK_COLUMNS, rows=_sales_bulk_rows,
            models=((ReconSalesType, "Sales types"),)),
        master_backup.Spec(
            key="reason-rules", title="Reason Rules", file_label="Reason_Rules",
            permission=roles.can_manage_masters, sheet=REASON_BULK_SHEET,
            columns=REASON_BULK_COLUMNS, rows=_reason_bulk_rows,
            models=((ReconReasonRule, "Reason rules"),)),
    )}


@login_required
@require_GET
def master_backup_download(request, key):
    """One master's backup, or every master's (``key == "all"``) in one file."""
    specs = _master_backup_specs()
    if key == "all":
        chosen, label = list(specs.values()), "All_Masters"
    elif key in specs:
        chosen, label = [specs[key]], specs[key].file_label
    else:
        raise Http404("No such master.")
    for spec in chosen:
        _require(request.user, spec.permission)
    activity.log(request.user, activity.MASTER_BACKUP, target_type="master",
                 target_id=key)
    return _xlsx_response(master_backup.workbook(chosen, actor=request.user),
                          f"Reconciliation_{label}_Backup_{_stamp()}.xlsx")


@login_required
@require_POST
def reason_rule_save(request, pk):
    """Create or edit one portal rule. Admin-only."""
    _require(request.user, roles.can_manage_masters)
    try:
        payload = _json_body(request)
    except _BadBody as exc:
        return _error(str(exc))

    if pk:
        rule = get_object_or_404(ReconReasonRule, pk=pk)
    else:
        rule = ReconReasonRule(created_by=request.user)

    error = _parse_rule_payload(rule, payload)
    if error:
        return _error(error)

    rule.save()
    stale = stale_count(_records(request.user))
    return _ok(
        message=f"{rule.name} saved. Re-run the reason rules to apply it to "
                "records already imported.",
        stale_count=stale,
    )


@login_required
@require_POST
def reason_rule_delete(request, pk):
    """Remove one rule. Admin-only."""
    _require(request.user, roles.can_manage_masters)
    rule = get_object_or_404(ReconReasonRule, pk=pk)
    name = rule.name
    rule.delete()
    stale = stale_count(_records(request.user))
    return _ok(message=f"{name} removed. Re-run the reason rules to apply.",
               stale_count=stale)


def _parse_billing_type_payload(rule, payload):
    """Put a payload's fields on ``rule``. Returns an error string, or None.

    The one place billing-type rules are checked — the edit form and the bulk
    upload both come through here.
    """
    health = (payload.get("health") or "ok").strip()
    if health not in dict(ReconBillingType.HEALTH_CHOICES):
        return "Choose Clear, Watch, or Exception for Health."
    rule.description = (payload.get("description") or "").strip()
    rule.doc_type = (payload.get("doc_type") or "").strip()
    rule.gst_applicable = bool(payload.get("gst_applicable"))
    rule.einv_applicable = bool(payload.get("einv_applicable"))
    rule.ewb_applicable = bool(payload.get("ewb_applicable"))
    rule.final_remark = (payload.get("final_remark") or "").strip()
    rule.pending_remark = (payload.get("pending_remark") or "").strip()
    rule.health = health
    rule.other_conditions = (payload.get("other_conditions") or "").strip()
    rule.is_active = bool(payload.get("is_active", True))
    return None


BILLING_BULK_SHEET = "Billing types"
BILLING_BULK_COLUMNS = ("Code", "Description", "Document type", "GST applicable",
                        "E-Invoice applicable", "E-Way Bill applicable", "Final remark",
                        "Pending remark", "Health", "Other conditions", "Active")
_BILLING_FIELDS = ("description", "doc_type", "gst_applicable", "einv_applicable",
                   "ewb_applicable", "final_remark", "pending_remark", "health",
                   "other_conditions", "is_active")


def _billing_bulk_rows():
    yes = master_bulk.yes_no
    return [(rule.code, rule.description, rule.doc_type, yes(rule.gst_applicable),
             yes(rule.einv_applicable), yes(rule.ewb_applicable), rule.final_remark,
             rule.pending_remark, rule.health, rule.other_conditions, yes(rule.is_active))
            for rule in ReconBillingType.objects.order_by("code")]


def _master_redirect(name, message, tone="ok"):
    """Back to a master page with a banner (shown by _bulk_master.html)."""
    return redirect(f"{reverse(name)}?{urlencode({'msg': message, 'tone': tone})}")


@login_required
@require_GET
def billing_type_bulk_template(request):
    """The billing-type master as a sheet, to edit and upload."""
    _require(request.user, roles.can_manage_masters)
    rows = _billing_bulk_rows()
    return master_bulk.template_response(
        filename="Reconciliation_Billing_Type_Template.xlsx",
        sheet_name=BILLING_BULK_SHEET, columns=BILLING_BULK_COLUMNS, rows=rows,
        widths={"Code": 10, "Description": 28, "Final remark": 40, "Pending remark": 34,
                "Other conditions": 40},
        guide=("Billing type master bulk upload — one row per SAP billing code",
               "Code: the billing code as the dump writes it (GSTCustom1), up to 20 "
               "characters. An existing code is updated; a new one is added.",
               "GST / E-Invoice / E-Way Bill applicable and Active: TRUE or FALSE.",
               "Health: Clear, Watch or Exception (ok, warn, bad also accepted).",
               "Changes do not re-label documents already imported. Press Re-run "
               "reason rules afterwards to apply them.",
               *master_bulk.COMMON_GUIDE))


def _apply_billing_bulk(rows):
    errors, plan, seen = [], [], {}
    existing = {rule.code.upper(): rule for rule in ReconBillingType.objects.all()}
    for number, row in rows:
        code = row.get("Code", "").strip().upper()
        if not code or len(code) > 20:
            errors.append(f"Row {number}: Code is required, up to 20 characters")
            continue
        if code in seen:
            errors.append(f"Row {number}: {code} is also on row {seen[code]}")
            continue
        seen[code] = number
        try:
            payload = {
                "description": row.get("Description", ""),
                "doc_type": row.get("Document type", ""),
                "gst_applicable": master_bulk.boolean(row.get("GST applicable"), default=False),
                "einv_applicable": master_bulk.boolean(row.get("E-Invoice applicable"),
                                                       default=False),
                "ewb_applicable": master_bulk.boolean(row.get("E-Way Bill applicable"),
                                                      default=False),
                "final_remark": row.get("Final remark", ""),
                "pending_remark": row.get("Pending remark", ""),
                "health": master_bulk.health(row.get("Health")),
                "other_conditions": row.get("Other conditions", ""),
                "is_active": master_bulk.boolean(row.get("Active"), default=True),
            }
        except ValueError as exc:
            errors.append(f"Row {number}: {exc}")
            continue
        rule = existing.get(code) or ReconBillingType(code=code)
        before = {field: getattr(rule, field) for field in _BILLING_FIELDS}
        error = _parse_billing_type_payload(rule, payload)
        if error:
            errors.append(f"Row {number}: {error}")
            continue
        plan.append((rule, before))
    if errors:
        raise master_bulk.BulkError(master_bulk.errors_message(errors, "billing type"))

    summary = {"added": 0, "updated": 0, "unchanged": 0}
    with transaction.atomic():
        for rule, before in plan:
            if rule.pk is None:
                rule.save()
                summary["added"] += 1
            elif before != {field: getattr(rule, field) for field in _BILLING_FIELDS}:
                rule.save()
                summary["updated"] += 1
            else:
                summary["unchanged"] += 1
    return summary


@login_required
@require_POST
def billing_type_bulk_upload(request):
    _require(request.user, roles.can_manage_masters)
    try:
        rows = master_bulk.read_rows(
            request.FILES.get("file"), sheet_name=BILLING_BULK_SHEET,
            columns=BILLING_BULK_COLUMNS, required=("Code",))
        summary = _apply_billing_bulk(rows)
    except master_bulk.BulkError as exc:
        return _master_redirect("reconciliation:billing_types", str(exc), "bad")
    activity.log(request.user, activity.MASTER_BULK_UPLOAD, target_type="master",
                 target_id="billing_types", **summary)
    message = (f"Billing types uploaded: {summary['added']} added, {summary['updated']} "
               f"updated, {summary['unchanged']} unchanged.")
    if summary["added"] or summary["updated"]:
        message += " Re-run the reason rules to apply them to records already imported."
    return _master_redirect("reconciliation:billing_types", message)


@login_required
@require_POST
def billing_type_save(request, pk=None):
    """Create or edit one billing-type rule.

    Changing a rule does not re-label anything by itself — the numbers only
    move when the rules are re-run, which is a separate, deliberate action. The
    response says so, because an edit that looks like it did nothing is worse
    than one that did too much.
    """
    _require(request.user, roles.can_manage_masters)
    try:
        payload = _json_body(request)
    except _BadBody as exc:
        return _error(str(exc))
    code = (payload.get("code") or "").strip().upper()
    if pk is None:
        if not code:
            return _error("A billing-type code is required.")
        if len(code) > 20:
            return _error("Billing-type code must be 20 characters or fewer.")
        if ReconBillingType.objects.filter(code__iexact=code).exists():
            return _error(f"{code} already exists in the Billing Type Master.")
        rule = ReconBillingType(code=code)
        action = "added"
    else:
        rule = get_object_or_404(ReconBillingType, pk=pk)
        action = "saved"

    error = _parse_billing_type_payload(rule, payload)
    if error:
        return _error(error)
    rule.save()

    # Fresh fingerprint: the save moved it. Returning the stale count here lets
    # the master-save page tell the user exactly how many stored rows are now
    # out of sync with the rules they just edited.
    stale = stale_count(_records(request.user))
    return _ok(message=f"{rule.code} {action}. Re-run the reason rules to apply it to "
                       "records already imported.",
               stale_count=stale)


@login_required
@require_POST
def billing_type_delete(request, pk):
    """Delete an obsolete billing type without altering historic records."""
    _require(request.user, roles.can_manage_masters)
    rule = get_object_or_404(ReconBillingType, pk=pk)
    code = rule.code
    used = _records(request.user).filter(IsDeleted=False, GSTCustom1=code).count()
    rule.delete()
    stale = stale_count(_records(request.user))
    message = (f"{code} deleted. {used:,} existing document(s) keep their current result; "
               "re-run the reason rules to apply the generic fallback." if used else
               f"{code} deleted.")
    return _ok(message=message, stale_count=stale)


# ── module user administration ───────────────────────────────────────────────
#
# A module-level screen that replaces the Django-admin ReconciliationAccess
# page for day-to-day use: an admin pre-provisions a user by email, picks a
# role, and the Zoho SSO pipeline links the first login to that account by
# matching the email (see main/pipeline.associate_by_email). The admin.py
# screen stays wired at /admin/ as a super-admin fallback.
#
# One record of who has access, same as everywhere else: write Recon-* group
# membership, let roles.py read it. The admin screen and this one cannot
# disagree because neither owns the fact.

USER_ADMIN_ROLES = (roles.ADMIN, roles.USER)


def _recon_group(name):
    """The Recon-* group row, created on demand.
    Migration 0003/0004 seeds them, but a fresh test DB may not have run them
    yet; get_or_create keeps both callers (prod and tests) honest."""
    group, _ = Group.objects.get_or_create(name=name)
    return group


def _unique_username(email):
    """A free username derived from an email, mimicking social-auth.

    social-auth's default pipeline uses the email prefix and appends a counter
    when it clashes. Doing the same here means a pre-provisioned account and
    one Zoho would have created on first login converge on the same username,
    so associate_by_email never has two candidates to pick between.
    """
    User = get_user_model()
    prefix = (email.split("@", 1)[0] or email)[:150]
    if prefix and not User.objects.filter(username__iexact=prefix).exists():
        return prefix
    base = prefix[:140] or "user"
    for suffix in range(2, 10_000):
        candidate = f"{base}{suffix}"
        if not User.objects.filter(username__iexact=candidate).exists():
            return candidate
    # Pathological: ten thousand collisions on one prefix. The email itself
    # falls back as a last resort, since it is unique by construction.
    return email[:150]


def _apply_role(user, role):
    """Make ``role`` the only Recon-* group this user holds (or none)."""
    for name in USER_ADMIN_ROLES:
        group = _recon_group(name)
        if name == role:
            user.groups.add(group)
        else:
            user.groups.remove(group)


def _member_or_404(pk):
    """A user this screen may act on: someone it lists, i.e. who holds a Recon-* role.

    The role, revoke and deactivate actions take a user id from the form, so
    without this a Recon-Admin could post any id and act on any account on the
    platform, not just the module's members.
    """
    User = get_user_model()
    members = User.objects.filter(
        Q(groups__name__in=USER_ADMIN_ROLES) | Q(is_superuser=True)
        | Q(recon_access__is_revoked=True)).distinct()
    return get_object_or_404(members, pk=pk)


def _refuse_platform_admin(user):
    """Platform administrators are managed in Django admin, never from a module screen.

    They are admins here whatever their groups say (see roles.role_of), so a
    role change or revoke would do nothing, and deactivating one would let a
    module admin lock out the people who run the platform.
    """
    if is_platform_admin(user):
        raise PermissionDenied("Platform administrators are managed in Django admin, not here.")


def _has_other_access(user):
    """Whether this account reaches anything besides reconciliation.

    Deactivating is platform-wide, so this screen may only do it to an account
    that exists for this module alone: no other group, not staff.
    """
    return user.is_staff or any(g.name not in USER_ADMIN_ROLES for g in user.groups.all())


def _users_redirect(msg="", tone="ok"):
    """Back to the users page with a transient banner."""
    url = reverse("reconciliation:recon_users")
    if msg:
        url = f"{url}?{urlencode({'msg': msg, 'tone': tone})}"
    return redirect(url)


BULK_USER_COLUMNS = ("Email", "Name", "Admin", "User", "Verticals")
#: How many skipped-inactive emails the result banner lists by name.
BULK_INACTIVE_NAMED = 10
#: The heading row of the bulk-user workbook. Dark text on the same pale
#: blue every other export in this module uses (exports.PALETTE["header"]).
#: It was white text with no fill, which left the column names invisible
#: against the default white cell background.
_BULK_HEADER_FONT = Font(bold=True, color="1E2D40", size=11)
_BULK_HEADER_FILL = PatternFill("solid", fgColor="EEF3FA")
_TRUE_VALUES = {"1", "true", "yes", "y"}
_FALSE_VALUES = {"", "0", "false", "no", "n"}


def _bulk_bool(value, *, row_number, column):
    value = str(value or "").strip().casefold()
    if value in _TRUE_VALUES:
        return True
    if value in _FALSE_VALUES:
        return False
    raise ValueError(
        f"Row {row_number}: {column} must be TRUE or FALSE.")


def _bulk_user_rows(uploaded):
    """Read the compact bulk-user template without accepting arbitrary columns."""
    filename = (uploaded.name or "").casefold()
    if filename.endswith(".csv"):
        try:
            text = uploaded.read().decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError("Use a UTF-8 CSV file or the Excel template.") from exc
        rows = list(csv.reader(io.StringIO(text)))
    elif filename.endswith(".xlsx"):
        try:
            workbook = load_workbook(uploaded, read_only=True, data_only=True)
            sheet = workbook["Users"] if "Users" in workbook.sheetnames else workbook.active
            rows = list(sheet.iter_rows(values_only=True))
        except Exception as exc:
            raise ValueError("The Excel file could not be read. Download a fresh template and try again.") from exc
        finally:
            try:
                workbook.close()
            except UnboundLocalError:
                pass
    else:
        raise ValueError("Upload the bulk-user Excel template (.xlsx) or a UTF-8 CSV file.")

    if not rows:
        raise ValueError("The upload is empty. Add users on the Users sheet and try again.")
    headers = [str(value or "").strip().casefold() for value in rows[0]]
    wanted = [column.casefold() for column in BULK_USER_COLUMNS]
    missing = [column for column in BULK_USER_COLUMNS if column.casefold() not in headers]
    if missing:
        raise ValueError("Missing required column(s): " + ", ".join(missing) + ".")
    positions = {header: headers.index(header) for header in wanted}
    result = []
    for row_number, row in enumerate(rows[1:], start=2):
        values = ["" if value is None else str(value).strip() for value in row]
        if not any(values):
            continue
        result.append((row_number, {
            column: values[positions[column.casefold()]]
            if positions[column.casefold()] < len(values) else ""
            for column in BULK_USER_COLUMNS
        }))
    if not result:
        raise ValueError("Add at least one user row on the Users sheet.")
    if len(result) > 500:
        raise ValueError("Upload no more than 500 users at one time.")
    return result


def _bulk_user_payloads(uploaded, actor):
    """Validate every row before changing even one account."""
    active_verticals = set(roles.registered_vertical_codes())
    seen_emails = set()
    payloads = []
    User = get_user_model()
    for row_number, row in _bulk_user_rows(uploaded):
        email = row["Email"].strip()
        name = row["Name"].strip()
        try:
            validate_email(email)
        except ValidationError as exc:
            raise ValueError(f"Row {row_number}: enter a valid Email address.") from exc
        if not name:
            raise ValueError(f"Row {row_number}: Name is required.")
        key = email.casefold()
        if key in seen_emails:
            raise ValueError(f"Row {row_number}: {email} is repeated in this file.")
        seen_emails.add(key)
        admin = _bulk_bool(row["Admin"], row_number=row_number, column="Admin")
        user = _bulk_bool(row["User"], row_number=row_number, column="User")
        if not admin and not user:
            raise ValueError(f"Row {row_number}: set Admin or User to TRUE.")
        # Admin wins deliberately when both columns are TRUE.
        role = roles.ADMIN if admin else roles.USER
        verticals = sorted({roles.vertical_code(value) for value in row["Verticals"].split(",")
                            if value.strip()})
        if role == roles.USER:
            if not verticals:
                raise ValueError(f"Row {row_number}: User rows need at least one Vertical.")
            invalid = [name for name in verticals if name not in active_verticals]
            if invalid:
                raise ValueError(
                    f"Row {row_number}: Vertical(s) unknown, inactive or without a "
                    "registered GSTIN: " +
                    ", ".join(invalid) + ".")
        else:
            # An Admin has every active vertical by role; ignore any supplied
            # value rather than retaining a misleading partial assignment.
            verticals = []
        existing = User.objects.filter(email__iexact=email).first()
        if existing:
            if existing.pk == actor.pk and not is_platform_admin(actor):
                raise ValueError(f"Row {row_number}: you cannot change your own access in bulk.")
            if is_platform_admin(existing) and not is_platform_admin(actor):
                raise PermissionDenied("Only a platform admin may edit platform-admin access.")
            if _access_snapshot(existing)["role"] == roles.ADMIN and role != roles.ADMIN:
                raise ValueError(
                    f"Row {row_number}: Admins cannot be demoted in bulk; use the individual edit action.")
        payloads.append({"row_number": row_number, "email": email, "name": name,
                         "role": role, "verticals": verticals, "existing": existing})
    return payloads


def _vertical_code_choices():
    """Parent codes that can be assigned: active, with a GSTIN registered.
    State/province is deliberately never assigned."""
    return roles.registered_vertical_codes()


def _access_payload(post, role, existing=None):
    if post.get("access_flags_present"):
        flags = {name: post.get(name) == "on" for name in
                 ("can_view", "can_upload", "can_export")}
    elif existing is not None:
        flags = {name: getattr(existing, name) for name in
                 ("can_view", "can_upload", "can_export")}
    else:
        flags = {"can_view": True, "can_upload": role == roles.ADMIN,
                 "can_export": True}
    verticals = [roles.vertical_code(value) for value in post.getlist("verticals")]
    allowed = set(roles.registered_vertical_codes())
    if any(value not in allowed for value in verticals):
        raise ValueError("Select parent verticals that are active and have a GSTIN "
                         "registered in the Vertical Master.")
    # Admin implies every vertical, so the stored flag is derived from the role
    # rather than posted. Nothing in the form can narrow an Admin's scope.
    all_verticals = role == roles.ADMIN
    return flags, sorted({value for value in verticals if value}), all_verticals


def _access_snapshot(user):
    access = ReconUserAccess.objects.filter(user=user).first()
    held = set(user.groups.filter(name__in=USER_ADMIN_ROLES)
               .values_list("name", flat=True))
    role = roles.ADMIN if user.is_superuser or roles.ADMIN in held else (
        roles.USER if roles.USER in held else (access.revoked_role if access else ""))
    return {
        "role": role,
        "can_view": bool(access and access.can_view),
        "can_upload": bool(access and access.can_upload),
        "can_export": bool(access and access.can_export),
        "all_verticals": roles.has_all_verticals(user),
        "status": "Revoked" if access and access.is_revoked else "Active",
        "verticals": ", ".join(roles.assigned_vertical_codes(user)),
    }


def _audit_access(actor, user, before):
    after = _access_snapshot(user)
    changes = [ReconAccessAudit(target_user=user, changed_by=actor, field=field,
                                old_value=str(before.get(field, "")),
                                new_value=str(after.get(field, "")))
               for field in after if before.get(field) != after.get(field)]
    if changes:
        ReconAccessAudit.objects.bulk_create(changes)


def _save_access(user, flags, verticals, *, actor=None, all_verticals=False,
                 is_revoked=False):
    before = _access_snapshot(user)
    ReconUserAccess.objects.update_or_create(
        user=user,
        defaults={**flags, "all_verticals": all_verticals,
                  "is_revoked": is_revoked, "updated_by": actor})
    ReconUserVertical.objects.filter(user=user).exclude(code__in=verticals).delete()
    masters = {}
    for row in ReconVerticalMaster.objects.filter(code__in=verticals, is_active=True).order_by(
            "code", "name"):
        masters.setdefault(row.code, row)
    for vertical_code in verticals:
        ReconUserVertical.objects.update_or_create(
            user=user, code=vertical_code,
            defaults={"name": masters[vertical_code].name,
                      "vertical": masters[vertical_code]})
    _audit_access(actor, user, before)


def _access_row(user, role):
    """This user's access row, created with ``role``'s defaults if missing.

    On a role change or a restore, a row with every capability off is given
    the role's defaults too. Those rows were written by the model defaults
    (all False), not by anyone choosing them — and an account holding a role
    with every capability off cannot open the module, which is never what
    granting or restoring a role means. A row with any flag set is left as
    the admin set it: an Admin can be deliberately view-only.
    """
    access, created = ReconUserAccess.objects.get_or_create(
        user=user, defaults=roles.default_flags(role))
    if not created and role and not any(getattr(access, name) for name in roles.FLAGS):
        for name, value in roles.default_flags(role).items():
            setattr(access, name, value)
        access.save(update_fields=list(roles.FLAGS))
    return access


def _active_admin_count():
    User = get_user_model()
    return (User.objects.filter(Q(groups__name=roles.ADMIN) | Q(is_superuser=True),
                                is_active=True)
            .exclude(recon_access__is_revoked=True).distinct().count())


@ensure_csrf_cookie
@login_required
def recon_users(request):
    """List the users who hold a Recon-* role, and offer the add-by-email form."""
    _require(request.user, roles.is_admin)
    User = get_user_model()

    members = (User.objects
               .filter(Q(groups__name__in=USER_ADMIN_ROLES) | Q(is_superuser=True)
                       | Q(recon_access__is_revoked=True))
               .distinct()
               .prefetch_related("groups", "recon_verticals")
               .select_related("recon_access")
               .order_by("email", "username"))

    query = (request.GET.get("q") or "").strip()
    role_filter = (request.GET.get("role") or "").strip()
    status_filter = (request.GET.get("status") or "").strip()
    vertical_filter = (request.GET.get("vertical") or "").strip()
    if query:
        members = members.filter(Q(first_name__icontains=query)
                                 | Q(last_name__icontains=query)
                                 | Q(email__icontains=query)
                                 | Q(username__icontains=query))
    if role_filter in USER_ADMIN_ROLES:
        members = members.filter(Q(groups__name=role_filter)
                                 | Q(recon_access__revoked_role=role_filter))
    if status_filter == "revoked":
        members = members.filter(recon_access__is_revoked=True)
    elif status_filter == "active":
        members = members.exclude(recon_access__is_revoked=True)
    if vertical_filter:
        members = members.filter(recon_verticals__code=vertical_filter)
    members = members.distinct()

    rows = []
    for user in members:
        held = {g.name for g in user.groups.all()}
        # `select_related("recon_access")` above already loaded this row, so
        # read it off the instance. Re-querying it per user was the first of
        # seventeen queries this loop used to issue for every single member:
        # 2 users cost 47 queries, 42 users cost 727.
        access = getattr(user, "recon_access", None)
        role = roles.ADMIN if user.is_superuser or roles.ADMIN in held else (
            roles.USER if roles.USER in held else (access.revoked_role if access else ""))
        revoked = bool(access and access.is_revoked)

        # The effective role, mirroring roles.role_of() exactly — including
        # that a superuser outranks a revocation, which is why the is_superuser
        # test comes before the revoked test here as it does there.
        if user.is_superuser:
            effective = roles.ADMIN
        elif revoked:
            effective = None
        elif roles.ADMIN in held:
            effective = roles.ADMIN
        elif roles.USER in held:
            effective = roles.USER
        else:
            effective = None

        def flag(name, _access=access, _role=effective):
            """roles._flag(), answered from the row already in memory."""
            if _role is None:
                return False
            value = getattr(_access, name, None) if _access else None
            if value is not None:
                return bool(value)
            # The same backward-compatible defaults roles._flag() applies for
            # members created before the capability row existed.
            if _role == roles.ADMIN:
                return True
            return name in ("can_view", "can_export")

        can_view = flag("can_view")
        platform_admin = is_platform_admin(user)
        # Prefetched by `prefetch_related("recon_verticals")`. Sorting in
        # Python keeps that cache; `.order_by()` or `.values_list()` on the
        # related manager would each have issued a fresh query per user.
        assigned = sorted(user.recon_verticals.all(), key=lambda v: v.code or v.name)
        rows.append({
            "pk": user.pk,
            "email": user.email or user.username,
            "name": (user.get_full_name() or "").strip(),
            "role": role,
            "role_label": roles.ROLE_LABELS.get(role, ""),
            "is_active": user.is_active,
            "last_login": user.last_login,
            "is_self": user.pk == request.user.pk,
            "is_platform_admin": platform_admin,
            "can_deactivate": not _has_other_access(user),
            "can_revoke": user.pk != request.user.pk and not platform_admin,
            "can_edit_access": ((not platform_admin
                                 or is_platform_admin(request.user))
                                and (user.pk != request.user.pk
                                     or is_platform_admin(request.user))),
            "can_view": can_view,
            "can_upload": flag("can_upload"),
            # roles.can_export() is `_flag("can_export") and can_view`.
            "can_export": flag("can_export") and can_view,
            "verticals": [v.code or roles.vertical_code(v.name) for v in assigned],
            "assigned_verticals": assigned,
            # roles.has_all_verticals() is roles.is_admin(), i.e. the effective
            # role being ADMIN.
            "all_verticals": effective == roles.ADMIN,
            "revoked": revoked,
            "access_updated": access.updated_at if access else None,
        })

    context = {
        "recon_perms": roles.permissions_for(request.user),
        "rows": rows,
        "role_choices": [(roles.ADMIN, roles.ROLE_LABELS[roles.ADMIN]),
                         (roles.USER, roles.ROLE_LABELS[roles.USER])],
        "vertical_choices": _vertical_code_choices(),
        "filters": {"q": query, "role": role_filter, "status": status_filter,
                    "vertical": vertical_filter},
        "recent_changes": ReconAccessAudit.objects.select_related(
            "target_user", "changed_by")[:12],
        "banner": {
            "msg": (request.GET.get("msg") or "").strip(),
            "tone": (request.GET.get("tone") or "ok").strip(),
        },
    }
    return render(request, "reconciliation/users.html", context)


@login_required
@require_POST
def recon_users_add(request):
    """Add a user by email: pre-provision for Zoho SSO, grant the chosen role.

    get_or_create by email (case-insensitive) so an existing account is reused
    rather than duplicated. New accounts are left unusable-password because
    Zoho SSO is the only login path; is_active=True so the login goes through.

    An account that already exists is the platform's, not this module's: only
    its Recon role and module access change here — never its name, and never
    whether it is active. A deactivated account is refused outright, because
    granting it a role is how a leaver IT switched off would come back with
    every group they ever held in other modules.
    """
    _require(request.user, roles.is_admin)
    User = get_user_model()

    email = (request.POST.get("email") or "").strip()
    name = (request.POST.get("name") or "").strip()
    role = (request.POST.get("role") or "").strip()
    if not email or "@" not in email:
        return _users_redirect("Enter a valid email address.", tone="bad")
    if role not in USER_ADMIN_ROLES:
        return _users_redirect("Pick a role.", tone="bad")
    try:
        flags, verticals, all_verticals = _access_payload(request.POST, role)
    except ValueError as exc:
        return _users_redirect(str(exc), tone="bad")

    existing = User.objects.filter(email__iexact=email).first()
    if existing:
        if not existing.is_active:
            return _users_redirect(
                f"{email} belongs to a deactivated account, so access was not granted. "
                "Accounts are reactivated by IT in Django admin, not from this screen.",
                tone="bad")
        if existing.pk == request.user.pk and not is_platform_admin(request.user):
            return _users_redirect("Ask another admin to change your own access.", tone="bad")
        if is_platform_admin(existing) and not is_platform_admin(request.user):
            raise PermissionDenied("Only a platform admin may edit platform-admin access.")
        user = existing
        created = False
    else:
        user = User(
            username=_unique_username(email),
            email=email,
            first_name=name[:150],
            is_active=True,
        )
        user.set_unusable_password()
        user.save()
        created = True

    held = set(user.groups.filter(name__in=USER_ADMIN_ROLES)
               .values_list("name", flat=True))
    already_had_role = existing is not None and role in held \
        and not ReconUserAccess.objects.filter(user=user, is_revoked=True).exists()
    before = _access_snapshot(user)
    _apply_role(user, role)
    _audit_access(request.user, user, before)
    _save_access(user, flags, verticals, actor=request.user,
                 all_verticals=all_verticals, is_revoked=False)
    verb = ("created and granted" if created else
            ("already had" if already_had_role else "granted"))
    return _users_redirect(
        f"{email} {verb} the {roles.ROLE_LABELS[role]} role.", tone="ok")


@login_required
@require_GET
def recon_users_bulk_template(request):
    """A safe starter workbook: examples are separate from the import sheet."""
    _require(request.user, roles.is_admin)
    workbook = Workbook()
    users = workbook.active
    users.title = "Users"
    users.append(BULK_USER_COLUMNS)
    for cell in users[1]:
        cell.font = _BULK_HEADER_FONT
        cell.fill = _BULK_HEADER_FILL
    users.freeze_panes = "A2"
    users.auto_filter.ref = "A1:E1"
    for column, width in zip("ABCDE", (34, 24, 12, 12, 42)):
        users.column_dimensions[column].width = width

    examples = workbook.create_sheet("Examples")
    examples.append(BULK_USER_COLUMNS)
    examples.append(("anita.admin@example.com", "Anita Admin", "TRUE", "FALSE", ""))
    examples.append(("ravi.user@example.com", "Ravi User", "FALSE", "TRUE", "MHPL"))
    examples.append(("neha.user@example.com", "Neha User", "FALSE", "TRUE", "MHPL, MDPL"))
    for cell in examples[1]:
        cell.font = _BULK_HEADER_FONT
        cell.fill = _BULK_HEADER_FILL
    examples.freeze_panes = "A2"
    for column, width in zip("ABCDE", (34, 24, 12, 12, 42)):
        examples.column_dimensions[column].width = width

    guide = workbook.create_sheet("Read me")
    guide.column_dimensions["A"].width = 115
    for line in (
        "Bulk user upload — how to use this file",
        "1. Add real users only on the Users sheet. The Examples sheet is only for reference.",
        "2. Use TRUE or FALSE in Admin and User columns.",
        "3. If Admin and User are both TRUE, Admin access wins and User access is removed.",
        "4. User rows need one or more active parent vertical codes in Verticals, separated by commas (for example MHPL).",
        "5. Admin rows receive access to all verticals; leave Verticals blank.",
        "6. The entire upload is rejected if any row is invalid, so correct the reported row and upload again.",
        "7. Existing accounts keep their name; only their reconciliation access changes. "
        "Deactivated accounts are skipped and listed — IT reactivates accounts, not this upload.",
    ):
        guide.append((line,))
    guide["A1"].font = Font(bold=True)

    stream = io.BytesIO()
    sheet_safety.neutralise_workbook(workbook).save(stream)
    response = HttpResponse(
        stream.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="Reconciliation_Bulk_User_Template.xlsx"'
    return response


@login_required
@require_POST
def recon_users_bulk_upload(request):
    _require(request.user, roles.is_admin)
    uploaded = request.FILES.get("file")
    if not uploaded:
        return _users_redirect("Choose the completed bulk-user template first.", tone="bad")
    try:
        payloads = _bulk_user_payloads(uploaded, request.user)
    except ValueError as exc:
        return _users_redirect(str(exc), tone="bad")

    User = get_user_model()
    created = updated = 0
    inactive = []
    with transaction.atomic():
        for item in payloads:
            user = item["existing"]
            if user is None:
                user = User(username=_unique_username(item["email"]),
                            email=item["email"], first_name=item["name"][:150],
                            is_active=True)
                user.set_unusable_password()
                user.save()
                created += 1
            elif not user.is_active:
                # Deactivated by IT. Reactivating it from here would restore
                # every group the account holds in other modules too, so the
                # row is left alone entirely and named in the result instead.
                inactive.append(item["email"])
                continue
            else:
                # An existing account is only given module access. Its name and
                # active flag belong to the platform and are not changed here.
                updated += 1
            before = _access_snapshot(user)
            _apply_role(user, item["role"])
            _audit_access(request.user, user, before)
            flags = {"can_view": True,
                     "can_upload": item["role"] == roles.ADMIN,
                     "can_export": True}
            _save_access(user, flags, item["verticals"], actor=request.user,
                         all_verticals=item["role"] == roles.ADMIN,
                         is_revoked=False)
    message = f"Bulk upload complete: {created} user(s) created and {updated} updated."
    if inactive:
        shown = ", ".join(inactive[:BULK_INACTIVE_NAMED])
        more = len(inactive) - BULK_INACTIVE_NAMED
        message += (f" {len(inactive)} skipped — account inactive: {shown}"
                    + (f" and {more} more" if more > 0 else "") +
                    ". Ask IT to reactivate them in Django admin first.")
    return _users_redirect(message, tone="bad" if inactive and not (created or updated)
                           else "ok")


@login_required
@require_POST
def recon_users_update_access(request, pk):
    _require(request.user, roles.is_admin)
    user = _member_or_404(pk)
    if is_platform_admin(user) and not is_platform_admin(request.user):
        raise PermissionDenied("Only a platform admin may edit platform-admin access.")
    if user.pk == request.user.pk and not is_platform_admin(request.user):
        return _users_redirect("Ask another admin to change your own access.", tone="bad")
    current = ReconUserAccess.objects.filter(user=user).first()
    current_role = _access_snapshot(user)["role"]
    requested_role = (request.POST.get("role") or current_role).strip()
    if requested_role not in USER_ADMIN_ROLES:
        return _users_redirect("Pick a valid role.", tone="bad")
    if user.pk == request.user.pk and requested_role != roles.ADMIN:
        return _users_redirect("You can't demote your own Admin access.", tone="bad")
    if current_role == roles.ADMIN and requested_role != roles.ADMIN \
            and _active_admin_count() <= 1:
        return _users_redirect("The last active Admin cannot be demoted.", tone="bad")
    try:
        flags, verticals, all_verticals = _access_payload(
            request.POST, requested_role, current)
        if current_role != roles.ADMIN and requested_role == roles.ADMIN:
            all_verticals = True
    except ValueError as exc:
        return _users_redirect(str(exc), tone="bad")
    if user.pk == request.user.pk and not (flags["can_view"] or flags["can_upload"]):
        return _users_redirect("Keep your own view or upload access enabled.", tone="bad")
    before_role = _access_snapshot(user)
    _apply_role(user, requested_role)
    _save_access(user, flags, verticals, actor=request.user,
                 all_verticals=all_verticals,
                 is_revoked=bool(current and current.is_revoked))
    _audit_access(request.user, user, before_role)
    return _users_redirect(f"Access updated for {user.email or user.username}.")


@login_required
@require_POST
def recon_users_set_role(request, pk):
    """Switch an existing member between Admin and User."""
    _require(request.user, roles.is_admin)
    user = _member_or_404(pk)
    _refuse_platform_admin(user)

    role = (request.POST.get("role") or "").strip()
    if role not in USER_ADMIN_ROLES:
        return _users_redirect("Pick a role.", tone="bad")

    # Safety: an admin cannot drop their own admin role. Otherwise the last
    # admin could lock themselves (and everyone else) out of this screen.
    if user.pk == request.user.pk and role != roles.ADMIN:
        return _users_redirect(
            "You can't drop your own Admin role — ask another admin.",
            tone="bad")

    if _access_snapshot(user)["role"] == roles.ADMIN and role != roles.ADMIN \
            and _active_admin_count() <= 1:
        return _users_redirect("The last active Admin cannot be demoted.", tone="bad")

    before = _access_snapshot(user)
    _apply_role(user, role)
    access = _access_row(user, role)
    if role == roles.ADMIN:
        access.all_verticals = True
        access.updated_by = request.user
        access.save(update_fields=["all_verticals", "updated_by", "updated_at"])
    _audit_access(request.user, user, before)
    label = user.email or user.username
    return _users_redirect(
        f"{label} is now {roles.ROLE_LABELS[role]}.", tone="ok")


@login_required
@require_POST
def recon_users_revoke(request, pk):
    """Remove every Recon-* group from this user. Account kept — they may hold
    roles in other modules, so a module revoke never deletes the account."""
    _require(request.user, roles.is_admin)
    user = _member_or_404(pk)
    _refuse_platform_admin(user)

    if user.pk == request.user.pk:
        return _users_redirect(
            "You can't revoke your own access — ask another admin.", tone="bad")

    if _access_snapshot(user)["role"] == roles.ADMIN and _active_admin_count() <= 1:
        return _users_redirect("The last active Admin cannot be revoked.", tone="bad")

    before = _access_snapshot(user)
    # Seeded from the role being revoked, so the restore that follows gives
    # back what the account had rather than a row with everything off.
    access = _access_row(user, before["role"])
    access.revoked_role = before["role"]
    access.is_revoked = True
    access.updated_by = request.user
    access.save(update_fields=["is_revoked", "revoked_role", "updated_by", "updated_at"])
    _apply_role(user, None)
    _audit_access(request.user, user, before)
    label = user.email or user.username
    return _users_redirect(f"{label} access was revoked and can be restored.", tone="ok")


@login_required
@require_POST
def recon_users_restore(request, pk):
    """Give a revoked member back the role they had.

    Only ever acts on an account that *is* revoked. It used to take any member
    and re-apply ``revoked_role`` — which is empty on an active account, so
    "restoring" an active Admin quietly demoted them to User. That worked on
    yourself and on platform administrators too.
    """
    _require(request.user, roles.is_admin)
    user = _member_or_404(pk)
    _refuse_platform_admin(user)
    label = user.email or user.username

    if user.pk == request.user.pk:
        return _users_redirect(
            "You can't restore your own access — ask another admin.", tone="bad")

    access = ReconUserAccess.objects.filter(user=user, is_revoked=True).first()
    if access is None:
        return _users_redirect(
            f"{label} is not revoked, so there is nothing to restore.", tone="bad")

    before = _access_snapshot(user)
    restore_role = access.revoked_role if access.revoked_role in USER_ADMIN_ROLES else roles.USER
    # A revoked account holds no role, so a restore cannot take an Admin
    # away; stated here anyway so the guarantee does not depend on that.
    if before["role"] == roles.ADMIN and restore_role != roles.ADMIN \
            and _active_admin_count() <= 1:
        return _users_redirect("The last active Admin cannot be demoted.", tone="bad")

    _apply_role(user, restore_role)
    access = _access_row(user, restore_role)
    access.is_revoked = False
    access.revoked_role = ""
    access.updated_by = request.user
    access.save(update_fields=["is_revoked", "revoked_role", "updated_by", "updated_at"])
    _audit_access(request.user, user, before)
    return _users_redirect(f"{label} access restored.")


@login_required
@require_POST
def recon_users_bulk_assign(request):
    _require(request.user, roles.is_admin)
    code = roles.vertical_code(request.POST.get("vertical"))
    vertical = (ReconVerticalMaster.objects.filter(code=code, is_active=True)
                .order_by("code", "name").first())
    if vertical is None or code not in roles.registered_vertical_codes():
        return _users_redirect(
            "Choose an active parent vertical with a GSTIN registered.", tone="bad")
    try:
        ids = {int(value) for value in request.POST.getlist("member_ids") if value}
    except (TypeError, ValueError):
        return _users_redirect("Choose valid users.", tone="bad")
    if not ids:
        return _users_redirect("Select at least one user.", tone="bad")
    users = get_user_model().objects.filter(pk__in=ids,
        groups__name__in=USER_ADMIN_ROLES).distinct()
    changed = 0
    for user in users:
        before = _access_snapshot(user)
        _, created = ReconUserVertical.objects.get_or_create(
            user=user, code=code,
            defaults={"name": vertical.name, "vertical": vertical})
        if created:
            changed += 1
            _audit_access(request.user, user, before)
    return _users_redirect(f"{code} assigned to {changed} user(s).")


@login_required
@require_POST
def recon_users_bulk_revoke(request):
    """Remove selected people from this module in one operation.

    This deliberately removes reconciliation group membership instead of
    deleting Django accounts. A selected person may still work in another
    NexGen module, and a module administrator must not be able to erase that
    account or affect platform administrators from this screen.
    """
    _require(request.user, roles.is_admin)

    raw_ids = request.POST.getlist("member_ids")
    try:
        ids = {int(value) for value in raw_ids if value}
    except (TypeError, ValueError):
        return _users_redirect("Choose valid users to remove.", tone="bad")
    if not ids:
        return _users_redirect("Select at least one user to remove.", tone="bad")

    User = get_user_model()
    members = (User.objects.filter(pk__in=ids, groups__name__in=USER_ADMIN_ROLES)
               .distinct().prefetch_related("groups"))
    removed = 0
    skipped = 0
    for user in members:
        if user.pk == request.user.pk or is_platform_admin(user):
            skipped += 1
            continue
        before = _access_snapshot(user)
        access = _access_row(user, before["role"])
        access.revoked_role = before["role"]
        access.is_revoked = True
        access.updated_by = request.user
        access.save(update_fields=["is_revoked", "revoked_role", "updated_by", "updated_at"])
        _apply_role(user, None)
        _audit_access(request.user, user, before)
        removed += 1

    if not removed:
        return _users_redirect(
            "No selected users could be removed. Your own and platform-admin access stay protected.",
            tone="warn",
        )

    message = f"Removed reconciliation access for {removed} user(s)."
    if skipped:
        message += f" {skipped} protected user(s) were skipped."
    return _users_redirect(message, tone="ok")


@login_required
@require_POST
def recon_users_deactivate(request, pk):
    """Set is_active=False on the Django user. The extreme case — stops them
    logging in anywhere on the platform, not just this module — so it is only
    offered for an account that has nothing else. Confirmed in the browser."""
    _require(request.user, roles.is_admin)
    user = _member_or_404(pk)
    _refuse_platform_admin(user)

    if user.pk == request.user.pk:
        return _users_redirect(
            "You can't deactivate your own account.", tone="bad")

    label = user.email or user.username
    if _has_other_access(user):
        return _users_redirect(
            f"{label} also has access outside reconciliation, and deactivating would lock "
            "them out of that too. Revoke their reconciliation access instead.", tone="bad")

    user.is_active = False
    user.save(update_fields=["is_active"])
    return _users_redirect(
        f"{label} is deactivated — they can no longer sign in.", tone="warn")
