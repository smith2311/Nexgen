"""The proctor's own calendar, opened by their personal link — no NexGen login.

The token in the URL is the only key, and it opens this one proctor's calendar
and nothing else. An admin who is signed in may open the same link to see or
correct a proctor's calendar; their changes are recorded under their username
and their visit does not count as the proctor opening the link.
"""

import json

from django.http import FileResponse, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import availability as av
from . import emails, followups, offers
from .access import can_access
from .models import Availability, FollowUp, Offer, Proctor, ProctorshipRequest

MAX_CHANGES = 400
MAX_COMMENT = 2000


def _proctor(token):
    proctor = Proctor.objects.filter(token=token).first()
    return proctor if proctor is not None and proctor.is_active else None


def _private(response):
    """The link is a password: keep it out of other sites' referrers, search engines and caches.

    "same-origin", not "no-referrer": under no-referrer a browser posts a form
    back with "Origin: null", and Django's CSRF check turns the proctor's answer
    away (403). same-origin still never shows the link to another site.
    """
    response["Referrer-Policy"] = "same-origin"
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Cache-Control"] = "no-store, private"
    return response


@require_GET
def calendar(request, token):
    proctor = _proctor(token)
    if proctor is None:
        return _private(render(request, "proctorship/public/invalid.html", status=404))
    as_admin = can_access(request.user)
    if not as_admin:
        Proctor.objects.filter(pk=proctor.pk).update(last_opened_at=timezone.now())
    data = av.calendar_data(proctor)
    data["saveUrl"] = reverse("proctorship:public_save", args=[token])
    data["counts"] = av.upcoming_counts(proctor)
    return _private(render(request, "proctorship/public/calendar.html", {
        "proctor": proctor,
        "data": data,
        "as_admin": as_admin,
    }))


@require_POST
def save(request, token):
    """Save a batch of day changes, and/or the proctor's comment.

    Body: {"changes": {"2026-11-03": "available", "2026-11-04": null, ...}, "comment": "..."}
    A null status clears the day back to "not marked".
    """
    proctor = _proctor(token)
    if proctor is None:
        return _private(JsonResponse({"ok": False, "error": "This link is no longer active."}, status=404))
    try:
        payload = json.loads(request.body or b"{}")
    except ValueError:
        return JsonResponse({"ok": False, "error": "Bad request."}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({"ok": False, "error": "Bad request."}, status=400)

    raw = payload.get("changes") or {}
    if not isinstance(raw, dict) or len(raw) > MAX_CHANGES:
        return JsonResponse({"ok": False, "error": "Too many changes at once."}, status=400)
    first = av.editable_from()
    _, last = av.calendar_window()
    changes = {}
    for key, status in raw.items():
        day = av.parse_date(key)
        if day is None or status not in (*Availability.STATUSES, None):
            return JsonResponse({"ok": False, "error": f"Bad change for {key}."}, status=400)
        if not first <= day <= last:
            return JsonResponse({"ok": False, "error": f"{day:%d %b %Y} can no longer be changed."}, status=400)
        changes[day] = status
    # Days of a visit they said yes to are locked: a change goes through Meril.
    booked = av.booked_days([proctor.id], min(changes, default=first), max(changes, default=first)).get(proctor.id, {})
    for day in changes:
        if day in booked:
            return JsonResponse({"ok": False, "error": f"{day:%-d %b %Y} is booked for {av.booking_label(booked[day])} — "
                                                       f"to change it, please contact Meril."}, status=400)

    changed_by = request.user.get_username() if can_access(request.user) else ""
    if changes:
        av.apply_changes(proctor, changes, changed_by=changed_by)
    if isinstance(payload.get("comment"), str):
        proctor.comment = payload["comment"].strip()[:MAX_COMMENT]
        proctor.save(update_fields=["comment", "updated_at"])

    return _private(JsonResponse({
        "ok": True,
        "savedAt": timezone.localtime().isoformat(),
        "updatedOn": f"{timezone.localtime(proctor.availability_updated_at):%-d %B %Y}" if proctor.availability_updated_at else "",
        "counts": av.upcoming_counts(proctor),
    }))


# ── A request offered to a proctor ───────────────────────────────────────────
# The email's Available / Not available / Tentative buttons open this page with that answer chosen;
# nothing changes until the proctor confirms here. Mail scanners open every link in a message, so a
# link that answered by itself could answer for the proctor unseen.
OFFER_STATES = {
    Offer.SENT: "open",
    Offer.ACCEPTED: "tentative",  # the old flow's "yes, awaiting approval": with the approver now
    Offer.TENTATIVE: "tentative",
    Offer.APPROVED: "confirmed",
    Offer.DECLINED: "declined",
    Offer.EXPIRED: "expired",
    Offer.NOT_APPROVED: "not_approved",
    Offer.WITHDRAWN: "withdrawn",
    Offer.DROPPED: "dropped",  # confirmed, then let Meril know they can't attend
}
LEGACY_ANSWERS = {"yes": "available", "no": "not_available"}  # links in emails sent before the third answer


def _offer(token):
    offer = Offer.objects.select_related("request", "proctor").filter(token=token).first()
    return offer if offer is not None and offer.proctor.is_active and offer.status != Offer.QUEUED else None


def _contact():
    """Who a proctor writes to about a request — the proctors' sender (Vishesh)."""
    from email.utils import parseaddr

    name, address = parseaddr(emails.proctor_sender())
    return {"name": name or "Meril", "email": address}


@require_GET
def offer(request, token):
    found = _offer(token)
    if found is None:
        return _private(render(request, "proctorship/public/invalid.html", status=404))
    offers.advance(found.request_id, base=emails.link_base(request))  # the deadline may have passed meanwhile
    found = _offer(token)
    if found is None:
        return _private(render(request, "proctorship/public/invalid.html", status=404))
    req = found.request
    state = OFFER_STATES.get(found.status, "withdrawn")
    if state == "confirmed" and req.status != req.CONFIRMED:
        state = "withdrawn"
    if req.status == req.CANCELLED:
        state = "cancelled"
    elif req.status == req.EXPIRED:
        state = "past"  # the first case day went by with nobody confirmed (Xavier, 16 Nov)
    answer = request.GET.get("answer", "")
    confirmed = state == "confirmed"
    late = request.GET.get("late") == "1"
    # Another proctor confirmed first (they were asked at the same time): thank them rather than "moved on".
    beaten = state == "withdrawn" and req.status == req.CONFIRMED
    return _private(render(request, "proctorship/public/offer.html", {
        "offer": found,
        "req": req,
        "proctor": found.proctor,
        "state": state,
        "answer": LEGACY_ANSWERS.get(answer, answer),
        "done": request.GET.get("done") == "1",
        "late": late,
        "beaten": beaten,
        # A tentative proctor can still confirm, or say no, from their own link.
        "can_answer": state in ("open", "tentative") and not late,
        "in_touch": offers.in_touch(req, found.proctor) if confirmed else "",
        "reply_by": offers.local_deadline(found),
        "sections": req.sections()[1:],  # not the request's own bookkeeping
        "case_blocks": req.case_blocks(),
        "added": list(req.updates.all()),  # notes added since it was sent; their files come with the case documents
        "tentative_reasons": Offer.TENTATIVE_REASONS,
        "confirm_by_max": req.first_date,
        "confirm_late": request.GET.get("confirm_late") == "1",
        "contact": _contact(),
        # The case documents: only a confirmed proctor, only through their own link (spec v2, 4.3).
        "files": list(req.files.all()) if confirmed else [],
        "ct_link": req.ct_link if confirmed else "",
        "ct_access": req.ct_access if confirmed and req.ct_link else "",
        "ct_patient_dob": req.ct_patient_dob if confirmed and req.ct_link else None,
    }))


@require_POST
def offer_answer(request, token):
    found = _offer(token)
    if found is None:
        return _private(render(request, "proctorship/public/invalid.html", status=404))
    answer = LEGACY_ANSWERS.get(request.POST.get("answer", ""), request.POST.get("answer", ""))
    if answer not in offers.ANSWERS:
        return redirect(reverse("proctorship:offer", args=[token]))
    confirm_by = av.parse_date(request.POST.get("confirm_by"), None)
    if answer == "tentative" and confirm_by and confirm_by > found.request.first_date:
        # Tentative is for confirming by the visit: a date after its first day is refused (Vishesh's review).
        return redirect(reverse("proctorship:offer", args=[token]) + "?answer=tentative&confirm_late=1")
    result = offers.respond(token, answer, reason=request.POST.get("reason", ""),
                            tentative_reason=request.POST.get("tentative_reason", ""), confirm_by=confirm_by,
                            base=emails.link_base(request))
    # An answer that came after the request moved on changed nothing: say so, rather than thank them for it
    # (a cancelled request says so itself).
    took = {"available": Offer.APPROVED, "not_available": Offer.DECLINED, "tentative": Offer.TENTATIVE}[answer]
    late = result.status != took and result.request.status != result.request.CANCELLED
    return redirect(reverse("proctorship:offer", args=[token]) + ("?late=1" if late else "?done=1"))


@require_GET
def offer_file(request, token, file_id):
    """A case document (CT, 3mensio report) for the confirmed proctor — through their link, nowhere else."""
    found = _offer(token)
    if found is None or found.status != Offer.APPROVED or found.request.status != found.request.CONFIRMED:
        return _private(render(request, "proctorship/public/invalid.html", status=404))
    document = found.request.files.filter(pk=file_id).first()
    if document is None:
        return _private(render(request, "proctorship/public/invalid.html", status=404))
    try:
        handle = document.file.open("rb")
    except FileNotFoundError:
        return _private(render(request, "proctorship/public/invalid.html", status=404))
    response = FileResponse(handle, as_attachment=True, filename=document.name, content_type="application/octet-stream")
    response["X-Content-Type-Options"] = "nosniff"
    return _private(response)


# ── After the visit ──────────────────────────────────────────────────────────
# The clinical specialist's case summary, or the proctor's feedback: a short form
# behind the link in their email. It can be changed later from the same link.
def _follow_up(token):
    fu = FollowUp.objects.select_related("request", "proctor").filter(token=token).first()
    return fu if fu is not None and fu.request.status == ProctorshipRequest.CONFIRMED else None


@require_http_methods(["GET", "POST"])
def follow_up(request, token):
    """After the visit, through the personal link: the clinical specialist's case feedback, or the proctor's
    feedback. Once sent, the same link shows it — as a PDF too — and lets it be changed."""
    fu = _follow_up(token)
    if fu is None:
        return _private(render(request, "proctorship/public/invalid.html", status=404))
    if fu.kind == FollowUp.CASE_SUMMARY:
        return _case_feedback(request, fu)
    values, errors = None, {}
    if request.method == "POST":
        values, errors = followups.clean(fu, request.POST)
        if not errors:
            followups.submit(fu, values, base=emails.link_base(request))
            return redirect(reverse("proctorship:follow_up", args=[token]) + "?done=1")
    return _private(render(request, "proctorship/public/follow_up.html", {
        **_follow_up_context(request, fu),
        "sections": followups.form(fu, values, errors),
        "error_count": len(errors),
    }))


def _follow_up_context(request, fu):
    req = fu.request
    approved = req.offers.select_related("proctor").filter(status=Offer.APPROVED).first()
    return {
        "fu": fu, "req": req, "proctor": approved.proctor if approved else None,
        "editing": request.method == "POST" or not fu.answered_at or request.GET.get("edit") == "1",
        "done": request.GET.get("done") == "1",
        "details": followups.case_details(req),
        "answers": followups.answer_sections(fu),
        "contact": _contact(),
    }


def _case_feedback(request, fu):
    """The programme's Clinical Specialist — Case Feedback: built on the page from what the request says, and
    posted back as one JSON payload (case_feedback.py checks it)."""
    from . import case_feedback

    payload, problems = case_feedback.initial(fu), []
    if request.method == "POST":
        try:
            posted = json.loads(request.POST.get("payload") or "{}")
        except ValueError:
            posted = {}
        answers, problems = case_feedback.clean(posted, planned=fu.request.n_cases)
        if not problems:
            followups.submit(fu, answers, base=emails.link_base(request))
            return redirect(reverse("proctorship:follow_up", args=[fu.token]) + "?done=1")
        payload = answers
    return _private(render(request, "proctorship/public/case_feedback.html", {
        **_follow_up_context(request, fu),
        "lists": case_feedback.lists(),
        "payload": payload,
        "problems": problems,
    }))


@require_GET
def follow_up_pdf(request, token):
    """What was sent, as a PDF — for whoever holds the link."""
    from . import pdf

    fu = _follow_up(token)
    if fu is None or not fu.answered_at:
        return _private(render(request, "proctorship/public/invalid.html", status=404))
    response = HttpResponse(pdf.follow_up(fu), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{followups.pdf_name(fu)}"'
    return _private(response)
