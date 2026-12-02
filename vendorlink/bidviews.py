"""Tier 1 redesign screens: AI Bid Evaluation and Bid Comparison Heatmap.

Kept out of views.py deliberately — that file is already ~2,400 lines across
Vendor Master, requests, registration, bid analytics and the evaluator, and a
sixth concern bolted on would make it the file nobody wants to open. Same
reasoning that put commercial.py and admin_console.py in their own modules.

Both screens are per-request views of data the module already holds; neither
adds a model or an endpoint of its own. The existing evaluate / callback /
status endpoints in views.py stay the single way an evaluation is run, so this
module reads and renders only.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from io import BytesIO
import mimetypes
import os

from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Count, Q
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import content_disposition_header
from django.views.decorators.http import require_GET, require_POST
from cryptography.fernet import InvalidToken

from . import bidcompare, fx
from .fields import _fernet, decrypt_bytes
from .capabilities import capability_rows
from .gpt_drawer import drawer_context
from .models import (
    BidAward, BidOutcomeNotice, VendorBid, VendorBidMessage, VendorBidMessageAttachment,
    VendorEvaluation, VendorRequest, VendorRequestConversation,
    VendorRequestConversationMessage, VendorRequestConversationAttachment,
)
from .rbac import (
    ADMIN_GROUPS,
    can_access_vendorlink, can_edit_vendorlink, can_manage_award,
    is_vendor_user, is_vendorlink_admin,
)

access_required = user_passes_test(can_access_vendorlink, login_url="landing_page")
edit_required = user_passes_test(can_edit_vendorlink, login_url="vendorlink:bid_analytics")


def _script_json(value):
    """JSON that is safe to place inside a <script> block with |safe.

    json.dumps alone leaves ``</script>`` intact, so a vendor name containing
    it would end the script and run whatever follows. Escaping ``<``, ``>``
    and ``&`` as unicode escapes keeps the same values in JavaScript.
    """
    import json
    return (json.dumps(value).replace("<", "\\u003c")
            .replace(">", "\\u003e").replace("&", "\\u0026"))


def _ctx(request, **extra):
    base = {
        "is_vm_admin": is_vendorlink_admin(request.user),
        "can_edit": can_access_vendorlink(request.user),
        # Templates hide staff-only links from vendor accounts with this; the
        # URLs themselves answer 403 to vendors (rbac.deny_vendors).
        "is_vendor": is_vendor_user(request.user),
    }
    base.update(extra)
    return base


def _require_bid_access(user, bid):
    """Vendors see only their own bid thread; buyer/requester may see this bid."""
    if is_vendor_user(user):
        if bid.submitted_by_id != user.pk:
            raise Http404
    elif not is_vendorlink_admin(user) and bid.vendor_request.raised_by_id != user.pk:
        raise Http404


def _request_chat_participants(user, vendor_request):
    """Return the people who can actually open this request's chat.

    Exactly the three kinds the access check below admits: the vendors that bid,
    whoever raised the request, and VendorLink admins. It used to add every
    account in ADMIN_GROUPS **or EDITOR_GROUPS** — so every "VendorLink User" in
    the company was listed as a private-message recipient on every request, while
    the same check threw them out at the door (404). A private message addressed
    to one of them was accepted, stored, and then seen by nobody. Listing them
    also handed external vendors the names of internal staff.
    """
    from django.contrib.auth import get_user_model
    User = get_user_model()
    if is_vendor_user(user):
        allowed = set(VendorBid.objects.filter(vendor_request=vendor_request, submitted_by=user).values_list("submitted_by_id", flat=True))
        if user.pk not in allowed:
            raise Http404
    elif not is_vendorlink_admin(user) and vendor_request.raised_by_id != user.pk:
        raise Http404
    ids = set(VendorBid.objects.filter(vendor_request=vendor_request).values_list("submitted_by_id", flat=True))
    if vendor_request.raised_by_id:
        ids.add(vendor_request.raised_by_id)
    # Admins, matching rbac.is_vendorlink_admin: a superuser qualifies without
    # holding any group, which a groups-only query silently missed.
    ids.update(User.objects.filter(Q(is_superuser=True) | Q(groups__name__in=ADMIN_GROUPS), is_active=True)
               .values_list("id", flat=True))
    return User.objects.filter(id__in=ids).order_by("first_name", "last_name", "username")


def _may_receive_private(sender, recipient):
    """Whether ``sender`` may send ``recipient`` a private message on a request.

    Vendors talk privately with the buyer's side only. The group chat is
    deliberately an open room where bidders see each other (product decision,
    28 Nov 2026), but a private channel between two competing bidders on the
    same RFI is a place to agree a price, which open bidding exists to prevent.
    Staff may write privately to anyone in the room, vendors included.
    """
    if not is_vendor_user(sender):
        return True
    return not is_vendor_user(recipient)


def _request_chat_payload(message, user):
    attachments = []
    for attachment in message.attachments.all():
        content_type = attachment.content_type or mimetypes.guess_type(attachment.original_name)[0] or "application/octet-stream"
        previewable = content_type in {"application/pdf", "image/jpeg", "image/png", "image/gif", "image/webp", "text/plain"}
        url = reverse("vendorlink:request_chat_attachment", args=[attachment.pk])
        attachments.append({"name": attachment.original_name, "size": attachment.size, "previewable": previewable, "preview_url": url if previewable else "", "download_url": url + "?download=1"})
    return {
        "id": message.pk, "body": message.body, "sender_name": message.sender_name,
        "sender_id": message.sender_id, "recipient_id": message.recipient_id,
        "private": bool(message.recipient_id),
        "private_with_id": (message.recipient_id if message.sender_id == user.pk else message.sender_id) if message.recipient_id else None,
        "created_at": timezone.localtime(message.created_at).isoformat(),
        "attachments": attachments,
    }


def _message_payload(message, user):
    attachments = []
    for attachment in message.attachments.all():
        content_type = attachment.content_type or mimetypes.guess_type(attachment.original_name)[0] or "application/octet-stream"
        previewable = content_type in {
            "application/pdf", "image/jpeg", "image/png", "image/gif", "image/webp", "text/plain",
        }
        download_url = reverse("vendorlink:bid_message_attachment", args=[attachment.pk])
        attachments.append({
            "id": attachment.pk,
            "name": attachment.original_name,
            "size": attachment.size,
            "download_url": download_url + "?download=1",
            "preview_url": download_url if previewable else "",
        })
    return {
        "id": message.pk,
        "body": message.body,
        "sender_name": message.sender_name,
        "sender_role": message.sender_role,
        "is_mine": message.sender_id == user.pk,
        "created_at": timezone.localtime(message.created_at).isoformat(),
        "attachments": attachments,
    }


def _decorate_message_attachments(messages):
    preview_types = {
        "application/pdf", "image/jpeg", "image/png", "image/gif", "image/webp", "text/plain",
    }
    for message in messages:
        for attachment in message.attachments.all():
            content_type = mimetypes.guess_type(attachment.original_name)[0] or "application/octet-stream"
            attachment.previewable = content_type in preview_types
            attachment.preview_url = reverse("vendorlink:bid_message_attachment", args=[attachment.pk])
            attachment.download_url = attachment.preview_url + "?download=1"


@login_required
@access_required
@require_GET
def request_chat_requests(request):
    qs = VendorRequest.objects.all().order_by("-created_at")
    if is_vendor_user(request.user):
        qs = qs.filter(bids__submitted_by=request.user).distinct()
    elif not is_vendorlink_admin(request.user):
        qs = qs.filter(raised_by=request.user)
    return JsonResponse({"requests": [{
        "id": row.pk, "subject": row.subject, "reference": row.reference_id,
        "bids": row.bids.count(),
    } for row in qs[:200]]})


@login_required
@access_required
@require_GET
def request_chat_unread(request):
    """Return the latest visible message id for each request for client badges."""
    qs = VendorRequest.objects.all().order_by("-created_at")
    if is_vendor_user(request.user):
        qs = qs.filter(bids__submitted_by=request.user).distinct()
    elif not is_vendorlink_admin(request.user):
        qs = qs.filter(raised_by=request.user)
    visible = Q(recipient__isnull=True) | Q(sender=request.user) | Q(recipient=request.user)
    rows = []
    for row in qs[:200]:
        latest = VendorRequestConversationMessage.objects.filter(
            conversation__vendor_request=row,
        ).filter(visible).order_by("-pk").values_list("pk", flat=True).first() or 0
        rows.append({"id": row.pk, "subject": row.subject, "latest_id": latest})
    return JsonResponse({"requests": rows})


@login_required
@access_required
@require_GET
def request_chat_data(request, pk):
    vendor_request = get_object_or_404(VendorRequest, pk=pk)
    participants = list(_request_chat_participants(request.user, vendor_request))
    conversation, _ = VendorRequestConversation.objects.get_or_create(vendor_request=vendor_request)
    try:
        after = max(0, int(request.GET.get("after", "0")))
    except (TypeError, ValueError):
        return JsonResponse({"error": "Invalid message cursor."}, status=400)
    messages_qs = conversation.messages.filter(
        Q(recipient__isnull=True) | Q(sender=request.user) | Q(recipient=request.user)
    ).filter(pk__gt=after).select_related("sender", "recipient").prefetch_related("attachments").order_by("created_at", "pk")[:100]
    return JsonResponse({
        "request": {"id": vendor_request.pk, "subject": vendor_request.subject, "reference": vendor_request.reference_id},
        # can_receive_private drives the "Send to" list. Everyone in the room is
        # still listed — bidders see each other by design — but a vendor may only
        # address the buyer's side; see _may_receive_private.
        "participants": [{"id": p.pk, "name": p.get_full_name() or p.get_username(), "email": p.email,
                          "can_receive_private": p.pk != request.user.pk and _may_receive_private(request.user, p)}
                         for p in participants],
        "messages": [_request_chat_payload(row, request.user) for row in messages_qs],
    })


@login_required
@access_required
@require_POST
def request_chat_send(request, pk):
    vendor_request = get_object_or_404(VendorRequest, pk=pk)
    participants = list(_request_chat_participants(request.user, vendor_request))
    participant_ids = {p.pk for p in participants}
    body = (request.POST.get("body") or "").strip()
    uploads = request.FILES.getlist("attachments")
    recipient_raw = (request.POST.get("recipient") or "").strip()
    recipient_id = int(recipient_raw) if recipient_raw.isdigit() else None
    reply_to_raw = (request.POST.get("reply_to") or "").strip()
    reply_to_id = int(reply_to_raw) if reply_to_raw.isdigit() else None
    if recipient_raw and recipient_id is None:
        return JsonResponse({"ok": False, "error": "Invalid recipient."}, status=400)
    if reply_to_raw and reply_to_id is None:
        return JsonResponse({"ok": False, "error": "Invalid reply target."}, status=400)
    if recipient_id and recipient_id not in participant_ids:
        return JsonResponse({"ok": False, "error": "That participant is not part of this request."}, status=400)
    if recipient_id == request.user.pk:
        return JsonResponse({"ok": False, "error": "You cannot send a private message to yourself."}, status=400)
    if recipient_id:
        recipient = next((p for p in participants if p.pk == recipient_id), None)
        if recipient is not None and not _may_receive_private(request.user, recipient):
            return JsonResponse({"ok": False, "error": (
                "Private messages go to the buyer's team. Use the group message to reach the "
                "other vendors on this request."
            )}, status=400)
    conversation = None
    if reply_to_id:
        conversation = VendorRequestConversation.objects.filter(vendor_request=vendor_request).first()
        reply_to = conversation.messages.filter(pk=reply_to_id).select_related("sender", "recipient").first() if conversation else None
        if reply_to is None:
            return JsonResponse({"ok": False, "error": "That message is no longer available for reply."}, status=400)
        if reply_to.recipient_id:
            private_ids = {reply_to.sender_id, reply_to.recipient_id}
            if request.user.pk not in private_ids:
                return JsonResponse({"ok": False, "error": "You are not a participant in that private conversation."}, status=403)
            expected_recipient = reply_to.recipient_id if reply_to.sender_id == request.user.pk else reply_to.sender_id
            if recipient_id != expected_recipient:
                return JsonResponse({"ok": False, "error": "Replies to private messages must remain in that private conversation."}, status=400)
    if len(uploads) > 5 or any(upload.size > 25 * 1024 * 1024 for upload in uploads) or sum(upload.size for upload in uploads) > 45 * 1024 * 1024:
        return JsonResponse({"ok": False, "error": "Attach up to 5 files, 25 MB each and 45 MB total."}, status=400)
    if not body and not uploads or len(body) > 20000:
        return JsonResponse({"ok": False, "error": "Enter a message up to 20,000 characters or attach a file."}, status=400)
    conversation, _ = VendorRequestConversation.objects.get_or_create(vendor_request=vendor_request)
    with transaction.atomic():
        message = VendorRequestConversationMessage.objects.create(
            conversation=conversation, sender=request.user,
            recipient_id=recipient_id, sender_name=(request.user.get_full_name() or request.user.get_username())[:200], body=body,
        )
        for upload in uploads:
            original_name = os.path.basename(str(upload.name).replace("\\", "/")) or "attachment"
            encrypted_file = _fernet().encrypt(upload.read())
            VendorRequestConversationAttachment.objects.create(
                message=message, file=ContentFile(encrypted_file, name=original_name[:255] + ".enc"),
                original_name=original_name[:255], content_type=(upload.content_type or "")[:150],
                size=upload.size, encrypted=True,
            )
        VendorRequestConversation.objects.filter(pk=conversation.pk).update(updated_at=timezone.now())
    message = VendorRequestConversationMessage.objects.prefetch_related("attachments").get(pk=message.pk)
    return JsonResponse({"ok": True, "message": _request_chat_payload(message, request.user)})


@login_required
@access_required
def request_chat_attachment(request, pk):
    attachment = get_object_or_404(
        VendorRequestConversationAttachment.objects.select_related("message__conversation__vendor_request"), pk=pk,
    )
    _request_chat_participants(request.user, attachment.message.conversation.vendor_request)
    if attachment.message.recipient_id and request.user.pk not in {attachment.message.sender_id, attachment.message.recipient_id}:
        raise Http404
    filename = attachment.original_name or os.path.basename(attachment.file.name)
    content_type = attachment.content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"
    inline = request.GET.get("download") != "1" and content_type in {"application/pdf", "image/jpeg", "image/png", "image/gif", "image/webp", "text/plain"}
    try:
        if attachment.encrypted:
            response = FileResponse(BytesIO(decrypt_bytes(attachment.file.read())), content_type=content_type)
        else:
            response = FileResponse(attachment.file.open("rb"), content_type=content_type)
    except (FileNotFoundError, OSError, ValueError):
        raise Http404("Attachment is missing.")
    except InvalidToken:
        raise Http404("Attachment is unavailable.")
    response["Content-Disposition"] = content_disposition_header(not inline, filename)
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "sandbox; default-src 'none'; style-src 'unsafe-inline'"
    response["Cache-Control"] = "private, no-store"
    return response


def _bids_for(vendor_request):
    return list(
        VendorBid.objects.filter(vendor_request=vendor_request)
        .select_related("vendor_registration", "vendor_registration__vendor", "submitted_by")
        .order_by("submitted_by_id", "bid_number", "submitted_at")
    )


def _vendor_name(bid):
    """Whatever this bid's vendor should be called on screen.

    A bid identifies its vendor through the registration it was submitted
    against; that row can be missing (deleted, or a staff-entered bid), so the
    submitter is the fallback rather than rendering a blank column header.
    """
    registration = bid.vendor_registration
    if registration and registration.vendor_name:
        return registration.vendor_name
    submitter = bid.submitted_by
    if submitter:
        return submitter.get_full_name() or submitter.username
    return "Unknown vendor"


def _vendor_record(bid):
    """The Vendor row behind a bid, when the registration is linked to one.

    Only a linked Vendor carries the capability booleans, so an unlinked bid
    shows "no data" in the capability rows rather than a column of crosses that
    would read as "this vendor cannot do any of it".
    """
    registration = bid.vendor_registration
    return getattr(registration, "vendor", None) if registration else None


def _evaluation_for(vendor_request):
    try:
        evaluation = vendor_request.evaluation
    except VendorEvaluation.DoesNotExist:
        return None
    # Recovers a run whose worker died mid-flight, so the page offers a retry
    # instead of showing "Processing" for ever.
    evaluation.mark_stale_if_needed()
    return evaluation


# ── 1.2 — AI Bid Evaluation ──────────────────────────────────────────────────
@login_required
@access_required
def evaluation_detail(request, pk):
    """The flagship evaluation view for one request.

    Renders whichever of the five states the evaluation is actually in —
    never run, processing, failed, completed, or completed-with-gaps — rather
    than an empty results table that leaves the reader guessing which.
    """
    vendor_request = get_object_or_404(VendorRequest, pk=pk)
    bids = _bids_for(vendor_request)
    evaluation = _evaluation_for(vendor_request)

    ranked = evaluation.ranked_vendors if evaluation else []
    top_score = None
    for entry in ranked:
        score = entry.get("score") if isinstance(entry, dict) else None
        if isinstance(score, (int, float)):
            top_score = score if top_score is None else max(top_score, score)

    # Bids missing every cost line can still be ranked by the model on services
    # alone, which is worth flagging rather than presenting as a like-for-like
    # comparison — Tier 1's "partial data" state.
    incomplete = [
        _vendor_name(bid) for bid in bids
        if not any(getattr(bid, attr, None) for attr, _ in bidcompare.COST_LINES)
    ]

    return render(request, "vendorlink/evaluation.html", _ctx(
        request,
        vendor_request=vendor_request,
        evaluation=evaluation,
        ranked=ranked,
        top_score=top_score,
        bids=bids,
        bid_count=len(bids),
        incomplete_vendors=incomplete,
        capability_fields=[(attr, label) for attr, label, _ in capability_rows()],
        **drawer_context(request, focus=vendor_request.pk),
    ))


# ── 1.3 — Bid Comparison Heatmap ─────────────────────────────────────────────
@login_required
@access_required
def bid_heatmap(request, pk):
    """Cost + capability matrix across every bid on one request."""
    vendor_request = get_object_or_404(VendorRequest, pk=pk)
    bids = _bids_for(vendor_request)

    # Rates for every currency on this request in one pass, so the columns do
    # not each look one up. Missing rates come back as None and those columns
    # stay un-converted rather than being converted at a guess.
    rates = fx.rates_for({bid.currency for bid in bids})
    columns = [
        bidcompare.column_for(
            bid, _vendor_name(bid), vendor=_vendor_record(bid),
            inr_rate=rates.get((bid.currency or "").upper()),
        )
        for bid in bids
    ]
    columns.sort(key=lambda col: (
        (col["vendor_name"] or "").casefold(),
        col["vendor_key"],
        col["bid_number"] or 0,
        col["pk"] or 0,
    ))
    matrix = bidcompare.build(
        columns,
        capability_fields=[(attr, label) for attr, label, _ in capability_rows()],
    )

    # The award is the request's one outcome, and this screen had no
    # representation of it at all — so the per-vendor "chosen revision" badges
    # were the only marks on the page and read as if they named winners. Bid is
    # select_related because the template matches the awarded column on bid pk.
    try:
        award = BidAward.objects.select_related("bid").get(vendor_request=vendor_request)
    except BidAward.DoesNotExist:
        award = None

    return render(request, "vendorlink/bid_heatmap.html", _ctx(
        request,
        vendor_request=vendor_request,
        matrix=matrix,
        award=award,
        view_mode=(request.GET.get("view") or "all").strip(),
    ))


# ── 2.1 — Bid Analytics Dashboard ────────────────────────────────────────────
def _spread_pct(totals):
    """How far the dearest bid sits above the cheapest, as a percentage.

    The single number that says whether a request drew real competition: a
    spread near zero means every vendor quoted the same and there is nothing to
    negotiate, while a wide one is where the money is. Returns None rather than
    zero when there is nothing to compare, so the tile can say "—" instead of
    implying the bids agreed.
    """
    usable = [t for t in totals if t]
    if len(usable) < 2:
        return None
    low, high = min(usable), max(usable)
    return round((high - low) / low * 100, 1) if low else None


@login_required
@access_required
def analytics_dashboard(request):
    """Tier 2.1 — the parent screen for the per-request Tier 1 pages.

    Deliberately currency-aware: bid totals across requests are summed only
    within a currency, and the "average bid" tile reports the currency that
    carries the most bids rather than averaging across all of them, which
    would produce a number that means nothing.
    """
    requests_qs = (
        VendorRequest.objects.annotate(bid_count=Count("bids"))
        .select_related("evaluation")
        .order_by("-created_at")
    )

    bids = list(
        VendorBid.objects.select_related("vendor_request", "vendor_registration", "submitted_by")
    )

    by_currency = defaultdict(list)
    for bid in bids:
        by_currency[(bid.currency or "").upper()].append(bidcompare.column_for(
            bid, _vendor_name(bid))["total"])

    # The currency most bids are quoted in — the only one whose average and
    # cheapest are worth putting on a tile without qualification.
    main_currency, main_totals = "", []
    if by_currency:
        main_currency, main_totals = max(by_currency.items(), key=lambda kv: len(kv[1]))

    per_vendor = defaultdict(float)
    per_vendor_currency = {}
    for bid in bids:
        if (bid.currency or "").upper() != main_currency:
            continue
        name = _vendor_name(bid)
        total = bidcompare.column_for(bid, name)["total"]
        # A vendor's figure is its cheapest bid on each request, summed — a
        # later revision replaces an earlier one rather than adding to it.
        per_vendor[name] = per_vendor.get(name, 0.0) + (total or 0.0)
        per_vendor_currency[name] = main_currency

    vendor_chart = sorted(per_vendor.items(), key=lambda kv: kv[1], reverse=True)[:10]

    # Capability coverage across every vendor that has bid, for the donut.
    # Master read once outside the loop — the labels on the donut have to be the
    # master's, and re-reading per vendor would query per vendor.
    catalogue = capability_rows()
    coverage = Counter()
    seen_vendors = set()
    for bid in bids:
        vendor = _vendor_record(bid)
        if vendor is None or vendor.pk in seen_vendors:
            continue
        seen_vendors.add(vendor.pk)
        for attr, label, _ in catalogue:
            if vendor.has_capability(attr):
                coverage[label] += 1

    # Bids per day for the sparkline, oldest first.
    per_day = Counter()
    for bid in bids:
        per_day[bid.submitted_at.date()] += 1
    timeline = sorted(per_day.items())

    evaluated = sum(
        1 for r in requests_qs
        if getattr(getattr(r, "evaluation", None), "status", "") == "completed"
    )

    return render(request, "vendorlink/analytics_dashboard.html", _ctx(
        request,
        requests=requests_qs,
        request_count=len(requests_qs),
        bid_count=len(bids),
        evaluated_count=evaluated,
        main_currency=main_currency,
        avg_bid=round(sum(main_totals) / len(main_totals), 2) if main_totals else None,
        cheapest_bid=min(main_totals) if main_totals else None,
        spread_pct=_spread_pct(main_totals),
        mixed_currency=len(by_currency) > 1,
        currencies=sorted(c for c in by_currency if c),
        vendor_chart_labels=_script_json([name for name, _ in vendor_chart]),
        vendor_chart_values=[round(total, 2) for _, total in vendor_chart],
        coverage_labels=_script_json([label for label, _ in coverage.most_common()]),
        coverage_values=[n for _, n in coverage.most_common()],
        timeline_labels=_script_json([d.strftime("%d %b") for d, _ in timeline]),
        timeline_values=[n for _, n in timeline],
        vendor_count=len({_vendor_name(b) for b in bids}),
        **drawer_context(request),
    ))


# ── 2.2 — Vendor Bid Detail ──────────────────────────────────────────────────
@login_required
@access_required
def bid_detail(request, pk):
    """One bid, in full — cost breakdown beside notes and provenance."""
    bid = get_object_or_404(
        VendorBid.objects.select_related(
            "vendor_request", "vendor_registration", "vendor_registration__vendor", "submitted_by"
        ),
        pk=pk,
    )
    _require_bid_access(request.user, bid)
    column = bidcompare.column_for(bid, _vendor_name(bid), vendor=_vendor_record(bid))

    # A vendor sees their own bid and nothing derived from anyone else's: no
    # price rank, no "of M", no count of rival bids, no comparison chips. They
    # are not computed at all for a vendor, so no template branch can leak them.
    internal = not is_vendor_user(request.user)
    siblings, totals, rank = [], [], None
    if internal:
        siblings = [b for b in _bids_for(bid.vendor_request) if b.pk != bid.pk]
        # Where this bid sits on price among the bids quoted in the same
        # currency; ranking it against another currency would be meaningless.
        same_currency = [
            b for b in _bids_for(bid.vendor_request)
            if (b.currency or "").upper() == (bid.currency or "").upper()
        ]
        totals = sorted(
            bidcompare.column_for(b, _vendor_name(b))["total"] for b in same_currency
        )
        rank = totals.index(column["total"]) + 1 if column["total"] in totals else None

    cost_lines = [
        {"label": label, "value": column["costs"].get(attr)}
        for attr, label in bidcompare.COST_LINES
    ]

    # One Meril GPT, scoped to this bid's request. Staff only: the template
    # renders the drawer for non-vendors, and a vendor's context carries none.
    gpt = drawer_context(request, focus=bid.vendor_request_id) if internal else {}
    bid_messages = list(reversed(list(
        bid.messages.select_related("sender").prefetch_related("attachments")
        .order_by("-created_at", "-pk")[:100]
    )))
    _decorate_message_attachments(bid_messages)

    return render(request, "vendorlink/bid_detail.html", _ctx(
        request,
        bid=bid,
        bid_messages=bid_messages,
        latest_bid_message_id=bid_messages[-1].pk if bid_messages else 0,
        column=column,
        cost_lines=cost_lines,
        sibling_count=len(siblings),
        rank=rank,
        rank_of=len(totals),
        # Resolved here rather than in the template: Django cannot do a dynamic
        # getattr, and a per-field template filter would be a lot of machinery
        # for nine booleans.
        capabilities=[
            {"label": label, "yes": column["vendor"].has_capability(attr)}
            for attr, label, _ in capability_rows()
        ] if column["vendor"] is not None else [],
        **gpt,
        # The request's award, if it has one -- which may belong to a DIFFERENT
        # vendor's bid than the one on screen. The template needs both facts so
        # it can say "already awarded to someone else" rather than just hiding
        # the button with no explanation.
        award=BidAward.objects.filter(
            vendor_request=bid.vendor_request,
        ).select_related("bid").first(),
        # Separate from is_vm_admin: the award actions are also open to
        # whoever raised THIS request, even without admin group membership --
        # every other admin-gated control on this screen (Shortlist, Reject,
        # comparison select) stays admin/editor-only. See rbac.can_manage_award.
        can_manage_award=can_manage_award(request.user, bid.vendor_request),
        # How many losing bidders have been written to. Shown because "did the
        # runners-up get told?" is otherwise invisible to the buyer, and the
        # answer changes whether they can still go back to one of them.
        regrets_sent=BidOutcomeNotice.objects.filter(
            vendor_request=bid.vendor_request,
            kind=BidOutcomeNotice.KIND_REGRET,
            sent_at__isnull=False,
        ).count(),
    ))


@login_required
@access_required
@require_GET
def bid_message_feed(request, pk):
    bid = get_object_or_404(VendorBid.objects.select_related("vendor_request"), pk=pk)
    _require_bid_access(request.user, bid)
    try:
        after = max(0, int(request.GET.get("after", "0")))
    except (TypeError, ValueError):
        return JsonResponse({"error": "Invalid message cursor."}, status=400)
    rows = (
        bid.messages.filter(pk__gt=after).select_related("sender")
        .prefetch_related("attachments").order_by("created_at", "pk")[:100]
    )
    return JsonResponse({"messages": [_message_payload(row, request.user) for row in rows]})


@login_required
@access_required
@require_POST
def bid_message_send(request, pk):
    bid = get_object_or_404(VendorBid.objects.select_related("vendor_request"), pk=pk)
    _require_bid_access(request.user, bid)
    body = (request.POST.get("body") or "").strip()
    uploads = request.FILES.getlist("attachments")
    max_files, max_file_size = 5, 25 * 1024 * 1024

    def invalid(reason):
        if request.headers.get("x-requested-with") == "XMLHttpRequest":
            return JsonResponse({"ok": False, "error": reason}, status=400)
        messages.error(request, reason)
        return redirect("vendorlink:bid_detail", pk=bid.pk)

    if len(uploads) > max_files:
        return invalid(f"Attach up to {max_files} files per message.")
    if any(upload.size > max_file_size for upload in uploads):
        return invalid("Each attachment must be 25 MB or smaller.")
    if sum(upload.size for upload in uploads) > 45 * 1024 * 1024:
        return invalid("Attachments must total 45 MB or less per message.")
    if not body and not uploads:
        return invalid("Write a message or attach a file before sending.")
    if len(body) > 20000:
        return invalid("Messages must be 20,000 characters or less.")

    sender_name = request.user.get_full_name() or request.user.get_username()
    sender_role = "Vendor" if is_vendor_user(request.user) else "VendorLink team"
    with transaction.atomic():
        message = VendorBidMessage.objects.create(
            bid=bid, sender=request.user, sender_name=sender_name[:200],
            sender_role=sender_role, body=body,
        )
        for upload in uploads:
            original_name = os.path.basename(str(upload.name).replace("\\", "/")) or "attachment"
            # Sealed like the request chat's files: a bid thread carries prices
            # and terms, and the bytes otherwise sat readable on disk.
            encrypted_file = _fernet().encrypt(upload.read())
            VendorBidMessageAttachment.objects.create(
                message=message, file=ContentFile(encrypted_file, name=original_name[:255] + ".enc"),
                original_name=original_name[:255],
                content_type=(upload.content_type or "")[:150], size=upload.size, encrypted=True,
            )
        VendorBid.objects.filter(pk=bid.pk).update(updated_at=timezone.now())
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return JsonResponse({"ok": True, "message_id": message.pk})
    return redirect(f"{reverse('vendorlink:bid_detail', args=[bid.pk])}#bid-chat")


@login_required
@access_required
def bid_message_attachment(request, pk):
    attachment = get_object_or_404(
        VendorBidMessageAttachment.objects.select_related("message__bid__vendor_request"), pk=pk,
    )
    _require_bid_access(request.user, attachment.message.bid)
    filename = attachment.original_name or os.path.basename(attachment.file.name)
    content_type = attachment.content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"
    preview_types = {
        "application/pdf", "image/jpeg", "image/png", "image/gif", "image/webp", "text/plain",
    }
    inline = request.GET.get("download") != "1" and content_type in preview_types
    try:
        if attachment.encrypted:
            response = FileResponse(BytesIO(decrypt_bytes(attachment.file.read())), content_type=content_type)
        else:
            response = FileResponse(attachment.file.open("rb"), content_type=content_type)
    except (FileNotFoundError, OSError, ValueError):
        raise Http404("Attachment is missing.")
    except InvalidToken:
        raise Http404("Attachment is unavailable.")
    response["Content-Disposition"] = content_disposition_header(not inline, filename)
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "sandbox; default-src 'none'; style-src 'unsafe-inline'"
    response["Cache-Control"] = "private, no-store"
    return response


@login_required
@edit_required
@require_POST
def bid_set_status(request, pk):
    """Shortlist or reject a bid.

    VendorBid has carried these statuses since it was written but nothing ever
    set them — only ``bid_select`` existed, and that flips is_selected, which is
    a different axis: a bid can be shortlisted without being the winner. The
    status is whitelisted against the model's own choices so an arbitrary POST
    cannot write a value the UI has no chip for.
    """
    bid = get_object_or_404(VendorBid, pk=pk)
    wanted = (request.POST.get("status") or "").strip()
    valid = {value for value, _ in VendorBid.STATUS_CHOICES}
    if wanted not in valid:
        messages.error(request, "That is not a bid status.")
        return redirect("vendorlink:bid_detail", pk=bid.pk)

    bid.status = wanted
    bid.save(update_fields=["status", "updated_at"])
    messages.success(request, f"Bid marked {bid.get_status_display().lower()}.")
    return redirect("vendorlink:bid_detail", pk=bid.pk)
