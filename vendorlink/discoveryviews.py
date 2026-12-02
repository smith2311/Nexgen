"""Screens for AI vendor discovery and the staging queue it feeds.

Three steps, each with its own screen:

* ``discover`` — an admin describes what they are sourcing and starts a run.
* ``run_detail`` — polls while the run works, then lists what was found with a
  checkbox per row. Selected rows go to staging; nothing else happens.
* ``staged_list`` — the review queue. Approving copies the row into the Vendor
  master and issues portal credentials through the module's existing path;
  rejecting records the reason and sends nothing.

Everything here is admin-gated: discovery spends money and approval creates
logins.
"""

import json
import logging
import unicodedata

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .agents.vendor_scraper import discovery
from .capabilities import active_capabilities
from .models import (
    StagedVendor,
    Vendor,
    VendorDiscoveryRun,
    VendorRegistration,
    VendorRequest,
)
from .utils import (
    canonical_country,
    continent_of,
    continent_name,
    geonames_valid_names,
)
from .views import (
    _create_vendor_portal_account,
    _ctx,
    _ensure_vendor_registration,
    _send_vendor_credentials_async,
    admin_required,
)

logger = logging.getLogger(__name__)

AI_OFF_MESSAGE = (
    "AI features are not configured on this environment. Ask IT to set "
    "TEST_OPENAI_API_KEY before using vendor discovery."
)


DISCOVER_URL = "vendorlink:discover"
DISCOVERY_RUN_URL = "vendorlink:discovery_run"


# ── step 1 + 2: describe the need, run the search ───────────────────────────

@login_required
@admin_required
def discover(request):
    """Start vendor discovery from a saved VendorLink request."""
    if request.method == "POST":
        return _start_discovery(request)

    runs = (
        VendorDiscoveryRun.objects.select_related("created_by", "request")
        .order_by("-created_at")[:15]
    )
    vendor_requests = _open_vendor_requests().annotate(
        attachment_count=Count("attachments"),
    ).order_by("-created_at")
    for vendor_request in vendor_requests:
        vendor_request.discovery_brief = discovery.request_brief(vendor_request)
    return render(request, "vendorlink/discover.html", _ctx(
        request,
        runs=runs,
        vendor_requests=vendor_requests,
        ai_ready=discovery.ai_configured(),
        staged_new=StagedVendor.objects.filter(status=StagedVendor.STATUS_NEW).count(),
    ))


def _start_discovery(request):
    """Validate the chosen request, create the run and start it."""
    if not discovery.ai_configured():
        messages.error(request, AI_OFF_MESSAGE)
        return redirect(DISCOVER_URL)

    vendor_request, country, error = _discoverable_request(request.POST.get("reference_id"))
    if error:
        messages.error(request, error)
        return redirect(DISCOVER_URL)

    brief = discovery.request_brief(vendor_request)
    if not brief:
        messages.error(request, f"Request {vendor_request.reference_id} has no sourcing details.")
        return redirect(DISCOVER_URL)

    try:
        documents, _, notes = discovery.request_attachments_content(
            vendor_request.attachments.order_by("pk")
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(DISCOVER_URL)

    run = VendorDiscoveryRun.objects.create(
        request=vendor_request,
        service_type=(vendor_request.product_verticals or vendor_request.subject)[:120],
        country=country[:100],
        continent=continent_of(country),
        brief=brief,
        documents_text=documents,
        source_notes="\n".join(notes),
        created_by=request.user,
    )
    discovery.start_run(run)
    return redirect(DISCOVERY_RUN_URL, pk=run.pk)


def _discoverable_request(reference_id):
    """``(vendor_request, country, None)``, or ``(None, None, why not)``."""
    reference_id = (reference_id or "").strip()
    if not reference_id:
        return None, None, "Select a request before searching for vendors."

    vendor_request = (
        _open_vendor_requests()
        .prefetch_related("attachments")
        .filter(reference_id=reference_id)
        .first()
    )
    if vendor_request is None:
        return None, None, (
            "That request is no longer open or the reference is invalid. "
            "Select an open request from the list."
        )

    country = canonical_country(vendor_request.country)
    if country and country not in geonames_valid_names():
        return None, None, (
            f"Request {vendor_request.reference_id} has an invalid country. "
            "Correct the request country before searching."
        )
    if not country:
        return None, None, f"Request {vendor_request.reference_id} has no country."
    return vendor_request, country, None


def _open_vendor_requests():
    """Requests whose bid window is open now, including unbounded windows."""
    now = timezone.now()
    return VendorRequest.objects.filter(
        (Q(bid_open_at__isnull=True) | Q(bid_open_at__lte=now))
        & (Q(bid_close_at__isnull=True) | Q(bid_close_at__gte=now))
    )


@login_required
@admin_required
def run_detail(request, pk):
    """Results for one run, with a checkbox per discovered vendor."""
    run = get_object_or_404(
        VendorDiscoveryRun.objects.select_related("created_by", "request"),
        pk=pk,
    )
    rows = _result_rows(run)
    return render(request, "vendorlink/discovery_run.html", _ctx(
        request,
        run=run,
        rows=rows,
        notes=[n for n in (run.source_notes or "").splitlines() if n.strip()],
        intent=run.intent,
        continent_label=continent_name(run.continent) or run.continent,
        already_staged=StagedVendor.objects.filter(run=run).count(),
    ))


def _result_rows(run):
    """Discovered vendors, annotated for the table.

    ``staged`` marks a row already sent to staging so a second visit cannot
    silently duplicate it; the match is on website-or-name because the model
    does not emit a stable id. Existing vendor matches are country-scoped and
    are sorted ahead of other results so the reviewer sees them first.
    """
    rows = run.results
    if not rows:
        return []
    existing = _existing_vendor_keys()
    staged = StagedVendor.objects.filter(run=run).values_list("company_name", "website")
    seen = {(name or "").casefold() for name, _ in staged}
    seen |= {(site or "").casefold() for _, site in staged if site}
    out = [
        _result_row(run, row, index, seen, existing)
        for index, row in enumerate(rows)
        if isinstance(row, dict)
    ]
    out.sort(key=lambda row: not row["already_exists"])
    return out


def _confidence_score(row):
    """The model's 0-100 confidence, clamped; anything unreadable is 0."""
    try:
        score = int(row.get("ai_confidence_score") or 0)
    except (TypeError, ValueError):
        score = 0
    return max(0, min(100, score))


def _confidence_band(score):
    if score >= 80:
        return "green"
    if score >= 50:
        return "amber"
    return "red"


def _result_row(run, row, index, seen, existing):
    """One discovered vendor, annotated for the results table."""
    score = _confidence_score(row)
    name = str(row.get("company_name") or "").strip()
    site = str(row.get("website") or "").strip()
    country = canonical_country(row.get("country")) or canonical_country(run.country)
    return {
        **row,
        "company_name": name,
        "country": country,
        "ai_confidence_score": score,
        "index": index,
        "band": _confidence_band(score),
        "continent_label": continent_name(row.get("continent") or "") or row.get("continent") or "",
        "staged": name.casefold() in seen or (bool(site) and site.casefold() in seen),
        "already_exists": _vendor_identity(name, country) in existing,
    }


def _vendor_identity(name, country):
    """Identity key for matching a discovered company to a country record."""
    normalized_name = "".join(
        char
        for char in unicodedata.normalize("NFKD", str(name or "").casefold())
        if char.isalnum()
    )
    normalized_country = canonical_country(country).casefold()
    if not normalized_name or not normalized_country:
        return None
    return normalized_name, normalized_country


def _existing_vendor_keys():
    """Identities already in the Vendor master or an active registration."""
    identities = set()
    for name, country in Vendor.objects.values_list("vendor_name", "country").iterator():
        key = _vendor_identity(name, country)
        if key:
            identities.add(key)
    for name, country in VendorRegistration.objects.filter(
        status__in=(VendorRegistration.STATUS_PENDING, VendorRegistration.STATUS_APPROVED)
    ).values_list("vendor_name", "country").iterator():
        key = _vendor_identity(name, country)
        if key:
            identities.add(key)
    return identities


@login_required
@admin_required
def run_status(request, pk):
    """Polled by the run page while the search is working."""
    run = get_object_or_404(VendorDiscoveryRun, pk=pk)
    # A thread that died without writing its result would otherwise leave the
    # page spinning for ever.
    if run.is_stale:
        VendorDiscoveryRun.objects.filter(pk=run.pk, status=VendorDiscoveryRun.STATUS_RUNNING).update(
            status=VendorDiscoveryRun.STATUS_FAILED,
            error="The search did not finish in time. Try again, or narrow the brief.",
            finished_at=timezone.now(),
        )
        run.refresh_from_db()
    return JsonResponse({
        "status": run.status,
        "settled": run.is_settled,
        "error": run.error,
        "count": len(run.results),
    })


# ── step 3 + 4: select, and hold in staging ─────────────────────────────────

@login_required
@admin_required
@require_POST
def stage_selected(request, pk):
    """Copy the ticked rows into staging. Grants nothing."""
    run = get_object_or_404(VendorDiscoveryRun, pk=pk)
    if run.status != VendorDiscoveryRun.STATUS_DONE:
        messages.error(request, "Only completed discovery results can be added to staging.")
        return redirect(DISCOVERY_RUN_URL, pk=run.pk)

    wanted, invalid = _wanted_rows(request.POST.getlist("rows"))
    if not wanted:
        if invalid:
            messages.error(request, "The selected vendor rows were invalid. Refresh the results and try again.")
        else:
            messages.error(request, "Tick at least one vendor to add to staging.")
        return redirect(DISCOVERY_RUN_URL, pk=run.pk)

    with transaction.atomic():
        counts = _stage_wanted(run, wanted, request.user)
    counts["invalid"] += invalid
    _report_staging(request, counts)
    # Keep the discovery workflow ready for the next open request. The staged
    # queue remains one click away from the discovery screen.
    return redirect(DISCOVER_URL)


def _wanted_rows(raw_values):
    """The ticked row indexes, and how many ticks were not numbers at all."""
    wanted, invalid = set(), 0
    for raw in raw_values:
        try:
            wanted.add(int(raw))
        except (TypeError, ValueError):
            invalid += 1
    return wanted, invalid


def _stage_wanted(run, wanted, actor):
    """Stage each wanted row; return what happened as counts."""
    rows = run.results
    # Re-read what is already staged for this run rather than trusting the
    # page: the operator may have another tab open on the same results.
    existing = {
        name.casefold()
        for name in StagedVendor.objects.filter(run=run).values_list("company_name", flat=True)
    }
    existing_vendors = _existing_vendor_keys()
    counts = {"created": 0, "skipped": 0, "skipped_existing": 0, "invalid": 0}
    for index in sorted(wanted):
        row = rows[index] if 0 <= index < len(rows) else None
        name = str(row.get("company_name") or "").strip() if isinstance(row, dict) else ""
        if not name:
            counts["invalid"] += 1
            continue
        country = canonical_country(row.get("country")) or canonical_country(run.country)
        if _vendor_identity(name, country) in existing_vendors:
            counts["skipped_existing"] += 1
        elif name.casefold() in existing:
            counts["skipped"] += 1
        else:
            existing.add(name.casefold())
            _stage_row(run, row, name, actor)
            counts["created"] += 1
    return counts


def _plural(count, word, plural=None):
    return word if count == 1 else (plural or word + "s")


def _report_staging(request, counts):
    created, skipped = counts["created"], counts["skipped"]
    skipped_existing, invalid = counts["skipped_existing"], counts["invalid"]
    if created:
        messages.success(
            request,
            f"{created} {_plural(created, 'vendor')} added to staging. "
            f"Nothing has been contacted — review and approve them to create portal access.",
        )
    if skipped:
        messages.info(request, f"{skipped} already in staging, left as they were.")
    if skipped_existing:
        messages.warning(
            request,
            f"{skipped_existing} selected {_plural(skipped_existing, 'vendor')} "
            "already exist in the database for this country and were not staged.",
        )
    if invalid:
        messages.warning(request, f"{invalid} invalid vendor {_plural(invalid, 'selection')} were ignored.")


def _stage_row(run, row, name, actor):
    """Write one discovered row into staging."""
    return StagedVendor.objects.create(
        run=run,
        request=run.request,
        company_name=name[:200],
        contact_person=(row.get("contact_person") or "")[:150],
        contact_number=(row.get("contact_number") or "")[:40],
        email=(row.get("email") or "").strip().lower()[:254],
        website=(row.get("website") or "")[:300],
        country=(canonical_country(row.get("country")) or canonical_country(run.country))[:100],
        continent=(row.get("continent") or "")[:60],
        services_offered=json.dumps(row.get("services_offered") or []),
        certifications=json.dumps(row.get("certifications") or []),
        ai_confidence_score=_confidence_score(row),
        ai_rationale=row.get("ai_rationale") or "",
        source_url=(row.get("source_url") or "")[:500],
        added_by=actor,
    )


# ── step 5: review ──────────────────────────────────────────────────────────

@login_required
@admin_required
def staged_list(request):
    """The review queue, filtered by status."""
    status = request.GET.get("status", StagedVendor.STATUS_NEW)
    query = (request.GET.get("q") or "").strip()

    rows = StagedVendor.objects.select_related(
        "run", "request", "reviewed_by", "added_by", "vendor",
    )
    if status in dict(StagedVendor.STATUS_CHOICES):
        rows = rows.filter(status=status)
    else:
        status = "all"
    if query:
        rows = rows.filter(
            Q(company_name__icontains=query)
            | Q(email__icontains=query)
            | Q(country__icontains=query)
            | Q(contact_person__icontains=query)
            | Q(request__reference_id__icontains=query)
            | Q(request__subject__icontains=query)
        )

    counts = {
        key: StagedVendor.objects.filter(status=key).count()
        for key, _ in StagedVendor.STATUS_CHOICES
    }
    counts["all"] = sum(counts.values())
    return render(request, "vendorlink/staged_vendors.html", _ctx(
        request,
        rows=rows,
        status_filter=status,
        counts=counts,
        q=query,
    ))


@login_required
@admin_required
@require_POST
def staged_action(request):
    """Bulk approve or reject staged vendors.

    Matches the registration queue's POST contract — ``action``, repeated
    ``pks``, optional ``reason`` — so the two review screens behave the same.
    """
    _apply_staged_action(
        request,
        request.POST.get("action", ""),
        request.POST.getlist("pks"),
        (request.POST.get("reason") or "").strip(),
    )
    return redirect("vendorlink:staged_vendors")


def _apply_staged_action(request, action, pks, reason):
    """Do the approve or reject and leave the outcome in messages."""
    if action not in ("approve", "reject") or not pks:
        messages.error(request, "Pick at least one vendor and an action.")
        return

    rows = list(StagedVendor.objects.filter(pk__in=pks, status=StagedVendor.STATUS_NEW))
    if not rows:
        messages.info(request, "Nothing to do — those vendors have already been reviewed.")
        return

    if action == "reject":
        StagedVendor.objects.filter(pk__in=[r.pk for r in rows]).update(
            status=StagedVendor.STATUS_REJECTED,
            rejection_reason=reason,
            reviewed_by=request.user,
            reviewed_at=timezone.now(),
        )
        messages.info(
            request,
            f"{len(rows)} {_plural(len(rows), 'vendor')} rejected. No email was sent.",
        )
        return

    approved, failed, no_email = _approve_many(rows, request.user)
    _report_approvals(request, approved, failed, no_email)


def _first_five(names):
    """``a, b, c, d, e and 3 more.`` — or just the names when there are five or fewer."""
    text = ", ".join(names[:5])
    return text + (f" and {len(names) - 5} more." if len(names) > 5 else "")


def _report_approvals(request, approved, failed, no_email):
    if approved:
        messages.success(
            request,
            f"{approved} {_plural(approved, 'vendor')} approved — added to the Vendor "
            f"master and credentials on their way.",
        )
    if no_email:
        messages.warning(
            request,
            "No email address, so no login could be created for: "
            + _first_five(no_email) + ("" if len(no_email) > 5 else "."),
        )
    if failed:
        messages.error(
            request,
            "Could not complete: " + _first_five(failed)
            + " They are still in the queue — use Grant Portal Access on the vendor page.",
        )


def _approve_many(rows, actor):
    """Approve each row, returning ``(approved, failed, no_email)``."""
    approved, failed, no_email = 0, [], []
    for staged in rows:
        if not staged.email:
            no_email.append(staged.company_name)
            continue
        try:
            vendor, temp_pw, created = _approve_staged(staged, actor)
        except Exception:
            logger.exception("approving staged vendor %s failed", staged.pk)
            failed.append(staged.company_name)
            continue
        if temp_pw:
            # Exactly the vendor_grant_access sequence — the module's one path
            # for issuing credentials, rather than a fourth hand-rolled copy.
            _send_vendor_credentials_async(vendor, temp_pw, created=created)
            approved += 1
        else:
            failed.append(staged.company_name)
    return approved, failed, no_email


def _approve_staged(staged, actor):
    """Promote one staged row to a real Vendor and issue its portal account.

    Returns ``(vendor, temp_password, created)``. The staged row is marked
    approved inside the same transaction as the Vendor write, so a failure
    cannot leave a vendor in the master that the queue still shows as new.
    The credentials email is deliberately sent by the caller, outside this
    transaction — mail must not be sent for a transaction that then rolls back.
    """
    email = (staged.email or "").strip().lower()
    with transaction.atomic():
        vendor, _ = Vendor.objects.update_or_create(
            vendor_name=staged.company_name,
            defaults={
                "country": staged.country,
                "contact_person": staged.contact_person,
                "email": email,
                "mobile": staged.contact_number,
                "website": staged.website,
                "is_active": True,
            },
        )
        codes = discovery.map_capability_codes(
            staged.services_list, staged.certifications_list,
        )
        if codes:
            matched = [c for c in active_capabilities() if c.code in set(codes)]
            vendor.capabilities.set(matched)
            # The mixin caches this set on the instance; a stale cache would
            # make has_capability answer for the pre-approval state.
            vendor.__dict__.pop("_capability_codes", None)

        staged.status = StagedVendor.STATUS_APPROVED
        staged.vendor = vendor
        staged.reviewed_by = actor
        staged.reviewed_at = timezone.now()
        staged.save(update_fields=["status", "vendor", "reviewed_by", "reviewed_at", "updated_at"])

    temp_pw, created = _create_vendor_portal_account(vendor, actor)
    if temp_pw:
        _ensure_vendor_registration(vendor, actor)
    return vendor, temp_pw, created
