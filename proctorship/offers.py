"""A request, from the approver's approval to a confirmed proctor (spec v2, part 3).

    sent ─▶ AWAITING_APPROVAL ─ approve (as is, reordered, replaced or added to) ─▶ OFFERING: `in_play` at a time
                               ├ approve, a proctor having already accepted ─▶ CONFIRMED (nobody is asked)
                               ├ reject, with a comment ─▶ REJECTED
                               └ the approver records a proctor he found ─▶ CONFIRMED

    CONFIRMED ─ the proctor can no longer attend ─▶ REPLACING ─ the approver chooses whom to ask ─▶ OFFERING

    Each proctor:  QUEUED ─ their turn ─▶ SENT ─ Available ──────────────▶ APPROVED   request CONFIRMED
                                          ├─ Not available ──────────▶ DECLINED → room for the next
                                          ├─ no answer by the deadline ─▶ EXPIRED → room for the next
                                          └─ Tentative ──────────────▶ TENTATIVE  (stays in play)

Nobody is asked before the approver (Vishesh) approves — an urgent request too: it is flagged red and the
requester emails him. He chooses how many proctors are asked at the same time (`in_play`, 1 to 3). The first
to answer Available is confirmed and every other proctor still in play is told they're no longer needed.

A tentative proctor stays in play, so nobody is asked in their place: the approver follows up, confirms them
or skips them — or asks one more without withdrawing them ("Ask one more"). A tentative proctor can still
confirm from their own link. The request is OFFERING while anyone is being asked, TENTATIVE while everyone in
play is tentative (the approver's to follow up), NO_PROCTOR once nobody is in play and nobody is left.

A requester who reached a proctor directly, and had them accept, marks them "already accepted" with the reason
(Vishesh, 29 Oct): approving the request confirms them straight away, with no availability request.

A confirmed proctor who can't attend after all replies to their confirmation; the approver cancels them here with
the reason (Vishesh, 31 Oct). Their days are free again, the proctor is thanked for letting us know, everyone who
had the confirmation is told to cancel or hold the travel bookings, and the request waits for the approver to
choose whom to ask next (ask_again).

Nobody confirmed (Xavier, 16 Nov): the approvers hear "No proctor found" and the requester "Still looking" as soon
as everyone asked said no or didn't answer — or 3 days after approval at the latest, while proctors are still
being asked or tentative. The requester hears it once. And once the first case day is over at the hospital, a
request still without a proctor closes by itself as EXPIRED: anyone still asked is withdrawn, the CT access is
forgotten, and nothing more is sent.

One email per event (Vishesh's review of 28 Oct): the approver hears every answer — nobody else does; the requester
hears that it was received, approved, confirmed — or rejected or cancelled. An availability request copies the
proctor's Meril points of contact (29 Oct). The confirmation is one email: the proctor, with everyone involved
copied, so the Meril team can reply to all about the travel (Xavier's wording, agreed 5 Nov). Meril's travel desk
gets its own email at the same time — logistics only, never the case — and an update when the visit's dates,
time or hospital change, the visit is cancelled or the proctor drops out (Xavier, 19 Nov).

The deadline is the same local time on the next working day, in the proctor's time zone: Friday,
Saturday and Sunday all run to Monday; public holidays don't extend it (deadline()).

Every change locks the request row first, so the timer (scheduler.py), a proctor answering and an admin
acting can't trip over each other: whoever comes second sees what the first one did. Emails go out once
the change is committed — never for a change that was rolled back. A mail that fails is recorded on its
offer, and the request page offers to send it again.
"""

import logging
import math
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from . import countries, emails, vocab
from .models import MerilContact, Offer, Proctor, ProctorshipRequest

logger = logging.getLogger(__name__)

Request = ProctorshipRequest
ANSWERS = ("available", "not_available", "tentative")
TENTATIVE_REASONS = dict(Offer.TENTATIVE_REASONS)


def reply_hours():
    """How long a proctor has to answer — Masters → Request settings (24: the next working day)."""
    from .models import RequestSettings

    return RequestSettings.get().reply_hours or 24


def _zone(code):
    name = countries.timezone(code)
    try:
        return ZoneInfo(name) if name else timezone.get_default_timezone()
    except (KeyError, ValueError):  # a time zone mistyped on the master
        return timezone.get_default_timezone()


def deadline(sent_at, proctor):
    """When a proctor's answer is due: the same local time, a working day later per 24 hours to answer.

    Saturdays and Sundays never count — a request sent on Friday, Saturday or Sunday is due on Monday —
    and public holidays don't extend it. Local time is the proctor's country's.
    """
    zone = _zone(proctor.country)
    local = sent_at.astimezone(zone)
    day, left = local.date(), max(1, math.ceil(reply_hours() / 24))
    while left:
        day += timedelta(days=1)
        if day.weekday() < 5:
            left -= 1
    return datetime.combine(day, local.time().replace(microsecond=0), tzinfo=zone)


def local_deadline(offer):
    """ "Monday 26 October, 10:00 CET" — the deadline as the proctor reads it."""
    if not offer.expires_at:
        return ""
    return offer.expires_at.astimezone(_zone(offer.proctor.country)).strftime("%A %-d %B, %H:%M %Z")


class NotAllowed(Exception):
    """The request isn't in a state where that can be done (someone else may have acted first)."""


# ── Moving a request along ───────────────────────────────────────────────────
def _lock(request_id):
    return Request.objects.select_for_update().get(pk=request_id)


def _ask(offer, now, outbox):
    offer.status, offer.sent_at, offer.email_error = Offer.SENT, now, ""
    offer.expires_at = deadline(now, offer.proctor)
    offer.save(update_fields=["status", "sent_at", "expires_at", "email_error"])
    outbox.append(("offer", offer.pk))


ASKING = (Request.OFFERING, Request.TENTATIVE)  # a request whose proctors are being asked
IN_PLAY = (Offer.SENT, Offer.TENTATIVE)  # an offer being asked, or tentative: both hold a place
MOST_IN_PLAY = 3
NO_PROCTOR_AFTER = timedelta(days=3)  # nobody confirmed this long after approval: everyone is told (Xavier, 16 Nov)


def _step(req, now, outbox):
    """Bring an asking request up to date: expire answers whose deadline passed, ask the next proctors until
    `in_play` are asked or tentative, and set the request's status from them. A request whose first case day is
    over expires first; one nobody confirmed 3 days after approval is reported."""
    if req.status in Request.OPEN and visit_started(req, now, over=True):
        _expire(req, now)
        return
    if req.status not in ASKING:
        return
    offers = list(req.offers.select_related("proctor").order_by("priority"))
    for offer in offers:
        if offer.status == Offer.SENT and offer.expires_at and offer.expires_at <= now:
            offer.status = Offer.EXPIRED
            offer.save(update_fields=["status"])
            outbox.append(("answered", offer.pk))  # the approver hears they didn't answer
    room = max(1, min(req.in_play, MOST_IN_PLAY)) - sum(offer.status in IN_PLAY for offer in offers)
    for offer in offers:
        if room <= 0:
            break
        if offer.status != Offer.QUEUED:
            continue
        if not offer.proctor.is_active:
            offer.status = Offer.WITHDRAWN
            offer.admin_note = "Passed over: the proctor was deactivated"
            offer.save(update_fields=["status", "admin_note"])
            continue
        _ask(offer, now, outbox)
        room -= 1
    if any(offer.status == Offer.SENT for offer in offers):
        status = Request.OFFERING
    elif any(offer.status == Offer.TENTATIVE for offer in offers):
        status = Request.TENTATIVE  # everyone in play is tentative: the approver follows up
    else:
        status = Request.NO_PROCTOR
    if status != req.status:
        req.status = status
        req.save(update_fields=["status", "updated_at"])
        if status == Request.NO_PROCTOR:  # everyone said no: the approvers always, the requester once
            _no_proctor_told(req, now, outbox, everyone_out=True)
            return
    if (req.status in ASKING and req.approved_at and not req.no_proctor_told_at
            and now >= req.approved_at + NO_PROCTOR_AFTER
            and not any(o.status in (Offer.APPROVED, Offer.DROPPED) for o in offers)):
        _no_proctor_told(req, now, outbox, everyone_out=False)  # still asking, 3 days on: at the latest


def _no_proctor_told(req, now, outbox, *, everyone_out):
    """Queue "No proctor found" for the approvers and, the first time only, "Still looking" for the requester."""
    first = req.no_proctor_told_at is None
    if first:
        req.no_proctor_told_at = now
        req.save(update_fields=["no_proctor_told_at", "updated_at"])
    outbox.append(("no_proctor", (req.pk, everyone_out, first)))


def visit_started(req, now=None, *, over=False):
    """Has the first case day begun at the hospital — or, with `over`, ended?"""
    from .followups import _zone

    today = timezone.localtime(now or timezone.now(), _zone(req)).date()
    return today > req.first_date if over else today >= req.first_date


def _expire(req, now):
    """The first case day is over and nobody is confirmed: closed, with no email to anyone (Xavier, 16 Nov)."""
    for offer in req.offers.filter(status__in=(Offer.QUEUED, Offer.SENT, Offer.ACCEPTED, Offer.TENTATIVE)):
        offer.status, offer.admin_note = Offer.WITHDRAWN, "The first case day passed with no proctor confirmed"
        offer.save(update_fields=["status", "admin_note"])
    req.status, req.closed_at = Request.EXPIRED, now
    req.save(update_fields=["status", "closed_at", "updated_at"])
    req.clear_ct_access()  # patient data nobody will need now


def _run(request_id, change, *, base=None, now=None):
    """Lock the request, apply `change(req, now, outbox)`, commit, then send what it queued."""
    now = now or timezone.now()
    outbox = []
    with transaction.atomic():
        req = _lock(request_id)
        _step(req, now, outbox)  # whatever happened while nobody looked comes first
        result = change(req, now, outbox)
    _deliver(outbox, base)
    return result


def advance(request_id, *, base=None, now=None):
    """Expire an answer whose deadline passed and ask the next proctor, if that is due."""
    return _run(request_id, lambda req, now, outbox: None, base=base, now=now)


def expire_due(*, now=None):
    """Move on every request whose proctor let the deadline pass. Returns how many.

    Also picks up a request that is asking nobody — say the first email's step failed half-way — so no
    request can sit still unnoticed.
    """
    now = now or timezone.now()
    due = set(Offer.objects.filter(status=Offer.SENT, expires_at__lte=now, request__status__in=ASKING)
              .values_list("request_id", flat=True))
    due |= set(Request.objects.filter(status=Request.OFFERING)
               .exclude(offers__status__in=(Offer.SENT, Offer.TENTATIVE)).values_list("pk", flat=True))
    # Nobody confirmed 3 days after approval, and any open request whose first case day may be over (checked
    # at the hospital's own date in _step).
    due |= set(Request.objects.filter(status__in=ASKING, no_proctor_told_at__isnull=True,
                                      approved_at__lte=now - NO_PROCTOR_AFTER).values_list("pk", flat=True))
    past = [r for r in Request.objects.filter(status__in=Request.OPEN, first_date__lte=timezone.localdate(now))
            if visit_started(r, now, over=True)]
    due |= {r.pk for r in past}
    for request_id in sorted(due):
        try:
            advance(request_id, now=now)
        except Exception:
            logger.exception("proctorship: could not move request %s on", request_id)
    return len(due)


def _queue(req, proctor_ids):
    """Line the proctors up in this order, after anyone already asked; anyone queued and not in it drops off."""
    req.offers.filter(status=Offer.QUEUED).exclude(proctor_id__in=proctor_ids).delete()
    have = {o.proctor_id: o for o in req.offers.all()}
    top = max((o.priority for o in have.values()), default=0)
    for n, pid in enumerate(dict.fromkeys(proctor_ids), start=1):
        offer = have.get(pid)
        if offer is None:
            Offer.objects.create(request=req, proctor_id=pid, priority=top + n)
        elif offer.status == Offer.QUEUED:
            Offer.objects.filter(pk=offer.pk).update(priority=top + n)
    for n, pk in enumerate(req.offers.order_by("priority").values_list("pk", flat=True), start=1):
        Offer.objects.filter(pk=pk).update(priority=n)  # 1, 2, 3 again


# ── A new request ────────────────────────────────────────────────────────────
def submit(req, proctor_ids, *, accepted=None, base=None):
    """A request just sent: its proctors queued, nobody asked. The approver is emailed to approve it (an
    urgent one flagged red), and the requester that it was received. `accepted` is the proctor who already
    accepted, if any — one of `proctor_ids`."""
    Offer.objects.bulk_create(
        [Offer(request=req, proctor_id=pid, priority=n, already_accepted=pid == accepted)
         for n, pid in enumerate(proctor_ids, start=1)]
    )

    def change(req, now, outbox):
        req.status = Request.AWAITING_APPROVAL
        req.save(update_fields=["status", "updated_at"])
        outbox.append(("to_approve", req.pk))
        outbox.append(("submitted", req.pk))
    return _run(req.pk, change, base=base)


def start(req, proctor_ids, *, base=None, now=None):
    """Queue proctors and ask the first straight away, with no approval step (tests and data loads)."""
    Offer.objects.bulk_create(
        [Offer(request=req, proctor_id=pid, priority=n) for n, pid in enumerate(proctor_ids, start=1)]
    )

    def change(req, now, outbox):
        req.status = Request.OFFERING
        req.save(update_fields=["status", "updated_at"])
        _step(req, now, outbox)
    return _run(req.pk, change, base=base, now=now)


# ── What the approver does ───────────────────────────────────────────────────
def approve(request_id, user, proctor_ids=None, *, in_play=1, base=None, now=None):
    """Approve a request: its proctors as they are, or in `proctor_ids`' order (reordered, some replaced).
    The asking starts — `in_play` (1 to 3) at the same time — and the requester is told.

    A proctor who already accepted (the requester reached them directly) is confirmed instead, and nobody is
    asked: the confirmation tells everyone, the requester too."""
    def change(req, now, outbox):
        if req.status != Request.AWAITING_APPROVAL:
            raise NotAllowed("This request isn't waiting for approval.")
        if proctor_ids is not None:
            if not proctor_ids:
                raise NotAllowed("Choose at least one proctor to ask.")
            _queue(req, proctor_ids)
        if not req.offers.filter(status=Offer.QUEUED).exists():
            raise NotAllowed("Choose at least one proctor to ask.")
        accepted = already_accepted(req)
        if accepted is not None:
            _not_booked(req, accepted.proctor)
        req.status, req.in_play = Request.OFFERING, _in_play(in_play)
        req.approved_at, req.approved_by = now, user if getattr(user, "pk", None) else None
        req.save(update_fields=["status", "in_play", "approved_at", "approved_by", "updated_at"])
        if accepted is not None:
            accepted.admin_note = "Already accepted — confirmed on approval"
            accepted.save(update_fields=["admin_note"])
            _confirm(req, accepted, now, outbox, user)
            return
        outbox.append(("approved", req.pk))
        _step(req, now, outbox)
    return _run(request_id, change, base=base, now=now)


def already_accepted(req):
    """The queued proctor the requester marked as having already accepted, if they're still on the list."""
    return (req.offers.select_related("proctor")
            .filter(status=Offer.QUEUED, already_accepted=True, proctor__is_active=True).first())


def _not_booked(req, proctor):
    """A proctor confirmed without being asked must not be confirmed for another visit on these days."""
    from .availability import booked_days

    taken = booked_days([proctor.pk], req.first_date, req.last_date).get(proctor.pk, {})
    other = next((r for r in taken.values() if r.pk != req.pk), None)
    if other is not None:
        raise NotAllowed(f"{proctor.name} is already confirmed for {other.reference} on these days — "
                         f"change the proctors first.")


def reject(request_id, user, note, *, base=None, now=None):
    """Turn a request down before anyone is asked; the requester is told why."""
    def change(req, now, outbox):
        if req.status != Request.AWAITING_APPROVAL:
            raise NotAllowed("Only a request waiting for approval can be rejected — cancel it instead.")
        if not (note or "").strip():
            raise NotAllowed("Say why it's rejected — the requester is told.")
        req.offers.filter(status=Offer.QUEUED).update(status=Offer.WITHDRAWN, admin_note="Request rejected")
        req.status, req.rejection_note = Request.REJECTED, note.strip()[:2000]
        req.closed_at, req.closed_by = now, user if getattr(user, "pk", None) else None
        req.save(update_fields=["status", "rejection_note", "closed_at", "closed_by", "updated_at"])
        req.clear_ct_access()  # patient data nobody will need now
        outbox.append(("rejected", req.pk))
    return _run(request_id, change, base=base, now=now)


RELEASED = "Another proctor was confirmed"  # the note on those still in play when one is confirmed


def _confirm(req, offer, now, outbox, by=None):
    """Offer `offer`'s proctor is confirmed: the request closes, the follow-up is planned, everyone is told."""
    from . import followups  # it imports this module

    by = by if getattr(by, "pk", None) else None
    offer.status, offer.responded_at, offer.answered_by = Offer.APPROVED, offer.responded_at or now, by
    offer.save(update_fields=["status", "responded_at", "answered_by"])
    for other in req.offers.filter(status__in=IN_PLAY).exclude(pk=offer.pk):
        _decide(other, Offer.WITHDRAWN, by, now, RELEASED)
        outbox.append(("stand_down", other.pk))
    req.status = Request.CONFIRMED
    req.closed_at, req.closed_by = now, by
    req.follow_up_at = followups.due_at(req)
    req.save(update_fields=["status", "closed_at", "closed_by", "follow_up_at", "updated_at"])
    outbox.append(("confirmed", offer.pk))  # one email: the proctor's own, and one to everyone else, in Bcc
    outbox.append(("travel", (offer.pk, "book")))  # the travel desk's own, at the same time (Xavier, 19 Nov)


# ── An answer ────────────────────────────────────────────────────────────────
def respond(token, answer, *, reason="", tentative_reason="", confirm_by=None, base=None, now=None, by=None):
    """A proctor's answer from their page — or the approver's, recorded on their behalf (`by`).

    It only counts while the offer is in play — being asked, or tentative — and the request is still asking:
    once the deadline has passed, another proctor was confirmed or the request moved on, the answer changes
    nothing. A tentative proctor can still confirm or say no. Returns the offer.
    """
    if answer not in ANSWERS:
        raise NotAllowed("Choose Available, Not available or Tentative.")
    offer = Offer.objects.get(token=token)

    def change(req, now, outbox):
        current = Offer.objects.select_related("proctor").get(pk=offer.pk)
        if current.status not in IN_PLAY or req.status not in ASKING:
            return
        current.responded_at = now
        current.answered_by = by if getattr(by, "pk", None) else None
        if answer == "available":
            _confirm(req, current, now, outbox, by)
        elif answer == "not_available":
            current.status = Offer.DECLINED
            current.decline_reason = (reason or "").strip()[:2000]
            current.save(update_fields=["status", "responded_at", "answered_by", "decline_reason"])
            outbox.append(("answered", current.pk))
            _step(req, now, outbox)
        elif current.status == Offer.SENT:  # tentative — they stay in play; the approver follows up
            current.status = Offer.TENTATIVE
            current.tentative_reason = tentative_reason if tentative_reason in TENTATIVE_REASONS else "other"
            current.tentative_note = (reason or "").strip()[:2000]
            current.confirm_by = confirm_by
            current.save(update_fields=["status", "responded_at", "answered_by", "tentative_reason",
                                        "tentative_note", "confirm_by"])
            outbox.append(("tentative", current.pk))  # the approver only
            _step(req, now, outbox)

    _run(offer.request_id, change, base=base, now=now)
    return Offer.objects.select_related("request", "proctor").get(pk=offer.pk)


def record(request_id, user, offer_id, answer, *, base=None, now=None):
    """The approver records a proctor's answer for them — after a phone call, say."""
    offer = Offer.objects.filter(pk=offer_id, request_id=request_id).first()
    if offer is None or offer.status not in (Offer.SENT, Offer.TENTATIVE):
        raise NotAllowed("That proctor isn't waiting on an answer.")
    if answer not in ("available", "not_available"):
        raise NotAllowed("Record Available or Not available.")
    result = respond(offer.token, answer, base=base, now=now, by=user)
    if result.status == offer.status:
        raise NotAllowed("The request has moved on — nothing was recorded.")
    return result


def record_proctor(request_id, user, proctor_id, *, base=None, now=None):
    """The approver confirms the proctor he found himself (an urgent request, or one nobody could take)."""
    def change(req, now, outbox):
        if req.status not in (Request.AWAITING_APPROVAL, Request.NO_PROCTOR, Request.REPLACING, *ASKING):
            raise NotAllowed("This request isn't waiting for a proctor.")
        proctor = Proctor.objects.filter(pk=proctor_id, is_active=True).first()
        if proctor is None:
            raise NotAllowed("Choose an active proctor.")
        offer = req.offers.filter(proctor=proctor).first()
        if offer is None:
            top = max(req.offers.values_list("priority", flat=True), default=0)
            offer = Offer.objects.create(request=req, proctor=proctor, priority=top + 1)
        if not req.approved_at:
            req.approved_at, req.approved_by = now, user if getattr(user, "pk", None) else None
            req.save(update_fields=["approved_at", "approved_by"])
        _confirm(req, offer, now, outbox, user)
        return offer
    return _run(request_id, change, base=base, now=now)


# ── More for the approver ────────────────────────────────────────────────────
def _in_play(value):
    try:
        return min(max(int(value), 1), MOST_IN_PLAY)
    except (TypeError, ValueError):
        return 1


def _held(req, offer_id, statuses=IN_PLAY):
    offer = req.offers.select_related("proctor").filter(pk=offer_id, status__in=statuses).first()
    if req.status not in ASKING or offer is None:
        raise NotAllowed("That proctor isn't being asked any more — the request has moved on.")
    return offer


def skip(request_id, user, offer_id, *, base=None, now=None):
    """Stop waiting for a proctor being asked, or a tentative one: they're told they're no longer needed, and
    the next proctor is asked in their place."""
    def change(req, now, outbox):
        offer = _held(req, offer_id)
        _decide(offer, Offer.WITHDRAWN, user, now, f"Skipped by {_who(user)}")
        outbox.append(("stand_down", offer.pk))  # they may be keeping the days
        _step(req, now, outbox)
        return offer
    return _run(request_id, change, base=base, now=now)


def resend(request_id, user, offer_id, *, base=None, now=None):
    """Email a proctor being asked again; they get a fresh deadline."""
    def change(req, now, outbox):
        offer = _held(req, offer_id, (Offer.SENT,))
        _ask(offer, now, outbox)
        return offer
    return _run(request_id, change, base=base, now=now)


def ask_more(request_id, user, *, base=None, now=None):
    """Ask one more proctor at the same time, without withdrawing anyone — say one is tentative."""
    def change(req, now, outbox):
        if req.status not in ASKING:
            raise NotAllowed("Proctors are asked once the request is approved and still open.")
        if req.in_play >= MOST_IN_PLAY:
            raise NotAllowed(f"{MOST_IN_PLAY} proctors are already asked at the same time — the most.")
        nxt = req.offers.select_related("proctor").filter(status=Offer.QUEUED, proctor__is_active=True)
        nxt = nxt.order_by("priority").first()
        if nxt is None:
            raise NotAllowed("Nobody is left on the list — add a proctor first.")
        req.in_play = max(1, req.in_play) + 1
        req.save(update_fields=["in_play", "updated_at"])
        _step(req, now, outbox)
        return nxt
    return _run(request_id, change, base=base, now=now)


def add(request_id, proctor_ids, user, *, base=None, now=None):
    """Put more proctors at the end of the queue; a request that had run out starts asking again."""
    def change(req, now, outbox):
        if req.status not in (Request.NO_PROCTOR, *ASKING):
            raise NotAllowed("Proctors are added once the request is approved and still open.")
        have = set(req.offers.values_list("proctor_id", flat=True))
        top = max(req.offers.values_list("priority", flat=True), default=0)
        new = [pid for pid in dict.fromkeys(proctor_ids) if pid not in have]
        Offer.objects.bulk_create([Offer(request=req, proctor_id=pid, priority=top + n)
                                   for n, pid in enumerate(new, start=1)])
        if req.status == Request.NO_PROCTOR and new:
            req.status = Request.OFFERING
            req.save(update_fields=["status", "updated_at"])
        _step(req, now, outbox)
        return len(new)
    return _run(request_id, change, base=base, now=now)


# ── A confirmed proctor who can't attend after all (Vishesh, 31 Oct) ─────────
def drop(request_id, user, offer_id, reason, *, ours=False, base=None, now=None):
    """The confirmed proctor won't proctor the visit after all — they told us they can't attend, or it was our
    decision (`ours`; team review, 12 Nov: the proctor's email then doesn't thank them for letting us know). Their
    days are free again in their calendar (only a confirmed visit locks them), everyone who had the confirmation is
    told to cancel or hold the travel bookings, and the request waits for the approver to choose whom to ask next
    (ask_again)."""
    def change(req, now, outbox):
        if req.status != Request.CONFIRMED:
            raise NotAllowed("Only the proctor of a confirmed visit can be cancelled.")
        offer = req.offers.select_related("proctor").filter(pk=offer_id, status=Offer.APPROVED).first()
        if offer is None:
            raise NotAllowed("That proctor isn't the confirmed one any more.")
        if req.follow_ups.exists():
            raise NotAllowed("The feedback was already asked for — this visit has taken place.")
        why = (reason or "").strip()
        if not why:
            raise NotAllowed("Say why they can't attend — it is kept on the request.")
        offer.decline_reason = why[:2000]
        offer.save(update_fields=["decline_reason"])
        _decide(offer, Offer.DROPPED, user, now,
                f"Cancelled by {_who(user)} — {'our decision' if ours else 'they can no longer attend'}")
        req.status, req.closed_at, req.closed_by, req.follow_up_at = Request.REPLACING, None, None, None
        req.save(update_fields=["status", "closed_at", "closed_by", "follow_up_at", "updated_at"])
        outbox.append(("dropped", (offer.pk, bool(ours))))
        outbox.append(("travel", (offer.pk, "dropped")))
        return offer
    return _run(request_id, change, base=base, now=now)


AGAIN_FROM = (Request.REPLACING, Request.NO_PROCTOR)


def ask_again(request_id, user, proctor_ids, *, in_play=1, base=None, now=None):
    """The approver chooses whom to ask next — proctors already on the request (released, not asked yet, or who
    said no before) or anyone else — in this order; the asking starts again, `in_play` at a time."""
    def change(req, now, outbox):
        if req.status not in AGAIN_FROM:
            raise NotAllowed("The asking starts again once the visit is waiting for a proctor.")
        ids = list(dict.fromkeys(proctor_ids))
        if not ids:
            raise NotAllowed("Choose at least one proctor to ask.")
        have = {o.proctor_id: o for o in req.offers.select_related("proctor")}
        dropped = [have[pid].proctor.name for pid in ids if pid in have and have[pid].status == Offer.DROPPED]
        if dropped:
            raise NotAllowed(f"{join_names(dropped)} can no longer attend — choose someone else, or record "
                             f"them as the proctor you found if they can come after all.")
        req.offers.filter(status=Offer.QUEUED).exclude(proctor_id__in=ids).delete()
        for pid in ids:
            offer = have.get(pid)
            if offer is None:
                Offer.objects.create(request=req, proctor_id=pid, priority=0)
            elif offer.status != Offer.QUEUED:
                _ask_afresh(offer)
        before = [pk for pk, pid in req.offers.order_by("priority").values_list("pk", "proctor_id") if pid not in ids]
        chosen = dict(req.offers.values_list("proctor_id", "pk"))
        for n, pk in enumerate(before + [chosen[pid] for pid in ids], start=1):
            Offer.objects.filter(pk=pk).update(priority=n)
        req.status, req.in_play = Request.OFFERING, _in_play(in_play)
        req.save(update_fields=["status", "in_play", "updated_at"])
        _step(req, now, outbox)
        return len(ids)
    return _run(request_id, change, base=base, now=now)


def _ask_afresh(offer):
    """A proctor asked before (released, no reply, said no) put back in the queue as if new — with a new link."""
    from .models import new_token

    Offer.objects.filter(pk=offer.pk).update(
        status=Offer.QUEUED, token=new_token(), already_accepted=False, sent_at=None, expires_at=None,
        responded_at=None, decline_reason="", tentative_reason="", tentative_note="", confirm_by=None,
        confirm_by_alerted_at=None,
        answered_by=None, decided_at=None, decided_by=None, admin_note="", sent_to="", email_error="",
        cancel_sent_at=None, cancel_error="")


# Still holding the days: being asked, tentative or confirmed. One who said no, didn't answer in time, or was
# already told they aren't needed is no longer involved (Xavier, 5 Nov).
TOLD_ON_CANCEL = (Offer.SENT, Offer.ACCEPTED, Offer.TENTATIVE, Offer.APPROVED)


def told_on_cancel(offer):
    """Whether this proctor is emailed when the request is cancelled: the request reached them, and they may
    still be keeping the days. Not one whose offer email failed, or who was deactivated."""
    return (offer.status in TOLD_ON_CANCEL and offer.sent_at is not None and not offer.email_error
            and offer.proctor.is_active)


def cancel(request_id, user, *, note="", base=None, now=None):
    """Close the request. Everyone it was emailed to who may still be keeping the days is told it is off — and why
    (`note`, from the cancel box)."""
    def change(req, now, outbox):
        if req.status in (Request.CANCELLED, Request.REJECTED, Request.EXPIRED):
            raise NotAllowed(f"This request is already closed: {req.get_status_display().lower()}.")
        for offer in req.offers.select_related("proctor"):
            if told_on_cancel(offer):
                outbox.append(("cancelled", (offer.pk, offer.status)))  # what they were told before, for the mail
            if offer.status == Offer.APPROVED:  # the confirmed proctor's travel was booked: it's off
                outbox.append(("travel", (offer.pk, "cancelled")))
            if offer.status in (Offer.SENT, Offer.ACCEPTED, Offer.TENTATIVE, Offer.APPROVED):
                _decide(offer, Offer.WITHDRAWN, user, now, f"Request cancelled by {_who(user)}")
        req.status = Request.CANCELLED
        req.closed_at, req.closed_by = now, user
        req.cancel_note = (note or "").strip()[:2000]
        req.save(update_fields=["status", "closed_at", "closed_by", "cancel_note", "updated_at"])
        req.clear_ct_access()  # patient data nobody will need now
    return _run(request_id, change, base=base, now=now)


def _decide(offer, status, user, now, note=""):
    offer.status, offer.decided_at, offer.decided_by = status, now, user if getattr(user, "pk", None) else None
    if note:
        offer.admin_note = note[:300]
    offer.save(update_fields=["status", "decided_at", "decided_by", "admin_note"])


def _who(user):
    return (user.get_full_name() or user.get_username()) if getattr(user, "pk", None) else "an admin"


# ── Emails ───────────────────────────────────────────────────────────────────
def _deliver(outbox, base):
    base = (base or emails.link_base()).rstrip("/")
    for kind, pk in outbox:
        try:
            SENDERS[kind](pk, base)
        except Exception:
            logger.exception("proctorship: the %s email for %s could not be sent", kind, pk)


def offer_links(offer, base):
    """The proctor's page, and the three answers in the email — each opens the page with that answer chosen,
    for one tap to confirm (a mail scanner opening every link can't answer for them)."""
    page = base + reverse("proctorship:offer", args=[offer.token])
    return {"page": page, "available": f"{page}?answer=available", "not_available": f"{page}?answer=not_available",
            "tentative": f"{page}?answer=tentative"}


def case_dates(req):
    """Each case date, in full: "Friday 23 October 2026"."""
    found = sorted({c.get("date") for c in req.cases or [] if c.get("date")})
    days = found or sorted({req.first_date.isoformat(), req.last_date.isoformat()})
    return [datetime.fromisoformat(d).strftime("%A %-d %B %Y") for d in days]


def dear(name):
    """ "Dr. Claire Dubois" → "Dr Dubois", as the request email greets them."""
    words = [w for w in (name or "").split() if w.casefold() not in vocab.TITLES]
    return f"Dr {words[-1]}" if words else "Doctor"


def _proctor_context(offer, base):
    from email.utils import parseaddr

    req = offer.request
    sender_name = parseaddr(emails.proctor_sender())[0]
    return {
        "offer": offer, "req": req, "proctor": offer.proctor, "links": offer_links(offer, base),
        "reply_by": local_deadline(offer), "case_dates": case_dates(req), "case_summary": req.case_lines(),
        "dear": dear(offer.proctor.name), "signature_name": sender_name or "The Meril proctorship team",
    }


def _page(req, base):
    return base + reverse("proctorship:request_detail", args=[req.pk])


def _requester(req):
    return getattr(req.created_by, "email", "") or ""


def _names(text):
    return {part.strip().casefold() for part in (text or "").replace(";", ",").split(",") if part.strip()}


def country_managers(*places):
    """The Meril team's country managers who look after any of these countries (Masters → Meril team):
    a country as the form names it ("Germany") or a proctor's country code ("DE")."""
    wanted = set()
    for place in filter(None, places):
        code = countries.resolve(place)
        wanted |= {place.strip().casefold()} | ({code.casefold(), countries.name(code).casefold()} if code else set())
    return [contact.email for contact in MerilContact.objects.filter(is_country_manager=True, active=True).exclude(email="")
            if _names(contact.covers) & wanted]


def _contact_parts(proctor):
    """A proctor's Meril contacts as written: names or addresses, separated by commas, semicolons, slashes or line
    breaks (a sheet cell often has one per line) — addresses by spaces too."""
    parts = []
    for part in re.split(r"[,;/\r\n]+", proctor.meril_contacts or ""):
        part = part.strip()
        if part:
            parts.extend(part.split() if "@" in part else [part])
    return parts


def proctor_contacts(proctor):
    """A proctor's Meril points of contact, as their record names them: a Meril team member's name (or an
    email address), comma-separated."""
    by_name = {c.name.strip().casefold(): c.email for c in MerilContact.objects.filter(active=True).exclude(email="")}
    return [a for a in (part if "@" in part else by_name.get(part.casefold(), "") for part in _contact_parts(proctor))
            if a]


def proctor_contact_names(proctor):
    """The same contacts by name, for the emails' "… will be in touch": "Lena Fischer"."""
    by_email = {c.email.strip().casefold(): c.name for c in MerilContact.objects.filter(active=True).exclude(email="")}
    return [by_email.get(part.casefold(), part) if "@" in part else part for part in _contact_parts(proctor)]


def requester_name(req):
    user = req.created_by
    return (user.get_full_name() or user.get_username()) if user else (req.completed_by or "")


def join_names(names):
    """ "A", "A and B", "A, B and C"."""
    names = list(names)
    return " and ".join([", ".join(names[:-1]), names[-1]]) if len(names) > 1 else "".join(names)


def in_touch(req, proctor):
    """ "Xavier Robe and Lena Fischer" — the requester and the proctor's Meril contacts, who arrange the travel."""
    names = list(dict.fromkeys(n for n in [requester_name(req), *proctor_contact_names(proctor)] if n))
    return join_names(names) or "The Meril proctorship team"


def confirmation_recipients(req, offer):
    """Who hears a visit is confirmed, besides the proctor: the requester, the hospital's sales rep (the form's
    Meril point of contact), the clinical specialist, the country managers of the hospital's and the proctor's
    countries, the proctor's own Meril points of contact, and the approvers."""
    proctor = offer.proctor
    return list(dict.fromkeys(a.lower() for a in [
        _requester(req), *req.poc_emails, req.cs_email,
        *country_managers(req.country, proctor.country),
        *proctor_contacts(proctor),
        *emails.approvers(),
    ] if a))


def _send_team(subject, template, req, base, *, to, extra=None):
    emails.send(subject, template, {"req": req, "page": _page(req, base),
                                    "offers": req.offers.select_related("proctor").order_by("priority"), **(extra or {})},
                to=list(dict.fromkeys(a for a in to if a)))


def _mine(req, base):
    """The requester's own page of a request."""
    return base + reverse("proctorship:my_request", args=[req.pk])


def new_entries(req):
    """What the request typed in with "Other – Add new" and now waits for approval — its hospital, its clinical
    specialist — with the closest entry already on the list, if one is alike (pending.py)."""
    from . import pending

    found = []
    for row in pending.rows():
        if row["kind"] == "hospital" and row["name"].casefold() == (req.hospital or "").casefold():
            what = "hospital"
        elif row["what"] == "Clinical specialist" and row["name"].casefold() == (req.cs_name or "").casefold():
            what = "clinical specialist"
        else:
            continue
        dup = row["duplicate"] or {}
        similar = f"{dup['name']} ({dup['detail']})" if dup.get("detail") else dup.get("name", "")
        found.append({"what": what, "name": row["name"], "details": row["detail"], "similar": similar})
    return found


def _mail_to_approve(pk, base):
    """The approvers: the proctors chosen, one who already accepted and why, and anything new to approve."""
    req = Request.objects.select_related("created_by").get(pk=pk)
    flag = "URGENT – " if req.urgent else f"{req.flag_label.upper()} – " if req.red_flag else ""
    _send_team(f"{flag}To approve: {req.reference} – {req.hospital}, {req.city} – {req.dates_label}", "to_approve",
               req, base, to=emails.approvers(),
               extra={"accepted": already_accepted(req), "new_entries": new_entries(req)})


def _mail_submitted(pk, base):
    """The requester's receipt: received, and what happens now. The PDF is on the request's page."""
    req = Request.objects.select_related("created_by").get(pk=pk)
    emails.send(f"{'URGENT – ' if req.urgent else ''}{req.reference} received – {req.hospital}, {req.dates_label}",
                "submitted", {"req": req, "page": _mine(req, base), "approver": emails.approver_contact(),
                              "offers": req.offers.select_related("proctor").order_by("priority")},
                to=[_requester(req)])


def _mail_approved(pk, base):
    """The requester only — it reassures them."""
    req = Request.objects.select_related("created_by").get(pk=pk)
    _send_team(f"{req.reference} approved – {req.hospital}, {req.dates_label}", "approved", req, base,
               to=[_requester(req)], extra={"page": _mine(req, base)})


def _mail_rejected(pk, base):
    req = Request.objects.select_related("created_by").get(pk=pk)
    _send_team(f"{req.reference} not approved – {req.hospital}, {req.dates_label}", "rejected", req, base,
               to=[_requester(req)],
               extra={"page": _mine(req, base)})


def _mail_offer(pk, base):
    offer = Offer.objects.select_related("request", "proctor").get(pk=pk)
    req = offer.request
    # The proctor's Meril points of contact are copied, to be kept in the loop (Vishesh, 29 Oct).
    own = (offer.proctor.email or "").lower()
    sent_to, error = emails.send(
        f"Proctoring request – {req.hospital}, {req.city} – {req.dates_label}", "offer",
        _proctor_context(offer, base), to=[offer.proctor.email], meant_for=offer.proctor,
        cc=[a for a in dict.fromkeys(a.lower() for a in proctor_contacts(offer.proctor)) if a != own],
    )
    Offer.objects.filter(pk=pk).update(sent_to=sent_to[:300], email_error=error)


def _mail_answered(pk, base):
    """The approver hears that a proctor said no, or didn't answer in time — and who is asked next."""
    offer = Offer.objects.select_related("request", "proctor").get(pk=pk)
    req = offer.request
    expired = offer.status == Offer.EXPIRED
    what = "did not answer in time" if expired else "is not available"
    _send_team(f"{req.reference}: {offer.proctor.name} {what}", "answered", req, base, to=emails.approvers(),
               extra={"offer": offer, "expired": expired, **_in_play_now(req, offer)})


def _in_play_now(req, offer):
    """Who else is being asked, or tentative, after `offer`'s answer — for the approver's emails."""
    others = [o for o in req.offers.select_related("proctor").filter(status__in=IN_PLAY).exclude(pk=offer.pk)]
    return {"now_asking": [o for o in others if o.status == Offer.SENT],
            "also_tentative": [o for o in others if o.status == Offer.TENTATIVE],
            "queued": req.offers.filter(status=Offer.QUEUED).count(),
            "can_ask_more": req.in_play < MOST_IN_PLAY}


def _mail_tentative(pk, base):
    """The approvers only: follow up — confirm them, skip them, or ask one more without withdrawing them."""
    offer = Offer.objects.select_related("request", "proctor").get(pk=pk)
    req = offer.request
    _send_team(f"{req.reference}: {offer.proctor.name} is tentative", "tentative", req, base,
               to=emails.approvers(), extra={"offer": offer, **_in_play_now(req, offer)})


def confirmation_subject(req, offer):
    return f"Confirmed: {offer.proctor.name} – proctorship visit at {req.hospital}, {req.city}, {req.dates_label}"


def _mail_confirmed(pk, base):
    """One single confirmation (Vishesh, 28 Oct; Xavier's wording, 5 Nov): the proctor in To, and everyone involved
    copied where all can see them — the requester, the sales reps, the clinical specialist, the country managers,
    the proctor's Meril contacts and the approvers — so the Meril team can reply to all about the travel. The link
    is the proctor's page; the Meril people copied may see it. From the proctors' sender (Vishesh)."""
    offer = Offer.objects.select_related("request", "proctor").get(pk=pk)
    req = offer.request
    emails.send(confirmation_subject(req, offer), "confirmed",
                {**_proctor_context(offer, base), "in_touch": in_touch(req, offer.proctor),
                 "team_page": _page(req, base)},
                to=[offer.proctor.email], cc=everyone(req, offer), meant_for=offer.proctor)


def everyone(req, offer):
    """Everyone the confirmation reaches besides the proctor — copied on it, and told if the proctor drops out."""
    return [a for a in confirmation_recipients(req, offer) if a != (offer.proctor.email or "").lower()]


def _travel_people(req, proctor):
    """Who books the proctor's travel: the requester and the proctor's Meril contacts — copied when it's off."""
    own = (proctor.email or "").lower()
    return [a for a in dict.fromkeys(a.lower() for a in [_requester(req), *proctor_contacts(proctor)] if a) if a != own]


def _mail_dropped(key, base):
    """The confirmed proctor won't proctor the visit (Vishesh, 31 Oct; Xavier's wording, 5 Nov): they are told —
    thanked for letting us know, or, when it was our decision, told the arrangements changed (team review, 12 Nov) —
    with the requester and their Meril contacts copied, who cancel the bookings (email 29); and everyone who had the
    confirmation hears it, with the reason, visible to all: cancel or hold the travel, a replacement is being found
    (email 30)."""
    pk, ours = key if isinstance(key, tuple) else (key, False)
    offer = Offer.objects.select_related("request", "proctor").get(pk=pk)
    req = offer.request
    names = in_touch(req, offer.proctor)
    subject = (f"Proctorship visit at {req.hospital}, {req.dates_label} – change of arrangements" if ours
               else f"Proctorship visit at {req.hospital}, {req.dates_label} – thank you for letting us know")
    emails.send(subject, "proctor_dropped", {**_proctor_context(offer, base), "in_touch": names, "ours": ours},
                to=[offer.proctor.email], cc=_travel_people(req, offer.proctor), meant_for=offer.proctor)
    what = "will no longer proctor" if ours else "can no longer attend"
    emails.send(f"{req.reference}: {offer.proctor.name} {what} – {req.hospital}, {req.dates_label}",
                "dropped", {"req": req, "offer": offer, "proctor": offer.proctor, "in_touch": names, "ours": ours,
                            "page": _mine(req, base)},
                to=everyone(req, offer))


def tell_new_cs(req, *, base=None):
    """A clinical specialist named after the visit was confirmed gets the confirmation everyone else had (email 14),
    with a line saying why."""
    if req.status != Request.CONFIRMED or not req.cs_email:
        return None
    offer = req.offers.select_related("proctor").filter(status=Offer.APPROVED).first()
    if offer is None:
        return None
    base = (base or emails.link_base()).rstrip("/")
    return emails.send(confirmation_subject(req, offer), "confirmed",
                       {**_proctor_context(offer, base), "in_touch": in_touch(req, offer.proctor),
                        "copy_for": req.cs_name or "Dear colleague", "page": _mine(req, base)},
                       to=[req.cs_email])


def tell_former_cs(req, name, email, *, base=None):
    """The clinical specialist was replaced (or removed) on a confirmed visit: the former one is told, so they don't
    keep the days — or travel — for nothing (Xavier, 5 Nov). They lose access to the request."""
    if req.status != Request.CONFIRMED or not email or email.lower() == (req.cs_email or "").lower():
        return None
    return emails.send(f"Change of clinical specialist – {req.hospital}, {req.dates_label}",
                       "cs_replaced", {"req": req, "former": name or "colleague", "successor": req.cs_name},
                       to=[email])


# ── The travel desk: the confirmed proctor's flights and hotel (Xavier, 19 Nov) ──────────────────────────────
# Its own email, apart from the confirmation: the travel desk (Masters → Request settings) must not see the case —
# no CT link, patient data, documents, notes or reasons, and no NexGen link. Logistics only.
TRAVEL_SUBJECTS = {"book": "Travel booking", "change": "Travel change", "cancelled": "Travel cancelled",
                   "dropped": "Travel cancelled"}


def doctor(name):
    """ "Prof. Dr. Claire Dubois" → "Dr Claire Dubois", as the travel desk books them."""
    words = [w for w in (name or "").split() if w.casefold() not in vocab.TITLES]
    return f"Dr {' '.join(words)}" if words else "the proctor"


def travel_copy(req, proctor):
    """Who is copied on the travel desk's emails: the proctor's Meril points of contact, the requester, and the
    country managers of the hospital's and of the proctor's countries."""
    leave_out = {a.lower() for a in emails.travel_desk()} | {(proctor.email or "").lower()}
    return [a for a in dict.fromkeys(a.lower() for a in [
        *proctor_contacts(proctor), _requester(req), *country_managers(req.country, proctor.country),
    ] if a) if a not in leave_out]


def travel_facts(req):
    """What the travel desk books by — compared before and after an edit (views_requests.request_edit)."""
    return {"hospital": req.hospital, "city": req.city, "country": req.country, "first_date": req.first_date,
            "last_date": req.last_date, "start_time": req.start_time, "case_dates": case_dates(req)}


def _send_travel(req, offer, kind, lines=()):
    """One email to the travel desk, the people who arrange the visit in copy. `kind`: book (a proctor is confirmed),
    change (its dates, time or hospital moved: `lines`), cancelled (the visit), dropped (the proctor won't come).
    Nothing when Request settings name no travel desk. Returns (sent_to, error), or None."""
    desk = emails.travel_desk()
    if not desk:
        return None
    proctor = offer.proctor
    name, days = doctor(proctor.name), case_dates(req)
    mats = proctor.mats_number or "to be confirmed"
    start = f"{req.start_time:%H:%M}" if req.start_time else ""
    rows = [("PR number", req.reference), ("Proctor", name), ("MATS number", mats),
            ("Proctor based in", ", ".join(filter(None, (proctor.city, proctor.country_name))) or "—"),
            ("Hospital", ", ".join(filter(None, (req.hospital, req.city, req.country)))),
            ("Case dates", ", ".join(days)), ("Start time on day 1", start or "to be confirmed")]
    return emails.send(
        f"{TRAVEL_SUBJECTS[kind]}: {name} – {req.reference} – {req.hospital}, {req.city}, {req.dates_label}",
        "travel_desk",
        {"kind": kind, "req": req, "name": name, "mats": mats, "start": start, "rows": rows, "lines": list(lines),
         "on_days": join_names(days), "requester": requester_name(req) or "the Meril proctorship team"},
        to=desk, cc=travel_copy(req, proctor))


def _mail_travel(key, base):
    pk, kind = key
    offer = Offer.objects.select_related("request", "request__created_by", "proctor").get(pk=pk)
    _send_travel(offer.request, offer, kind)


def tell_travel_change(req, lines, *, base=None):
    """The dates, start time or hospital of a confirmed visit changed (an admin's edit): the travel desk changes the
    booking, told what changed and the visit as it now stands."""
    if req.status != Request.CONFIRMED:
        return None
    offer = req.offers.select_related("proctor").filter(status=Offer.APPROVED).first()
    return _send_travel(req, offer, "change", lines) if offer else None


def _mail_stand_down(pk, base):
    offer = Offer.objects.select_related("request", "proctor").get(pk=pk)
    req = offer.request
    emails.send(f"Proctorship visit at {req.hospital}, {req.dates_label} – thank you", "stand_down",
                {**_proctor_context(offer, base), "another_confirmed": req.status == Request.CONFIRMED},
                to=[offer.proctor.email], meant_for=offer.proctor)


def _mail_cancelled(key, base):
    """A proctor still holding the days: being asked (email 24), tentative (21) or confirmed (22). The confirmed one
    is told with the requester and their Meril contacts copied — Meril booked the travel, and cancels it."""
    pk, was = key
    offer = Offer.objects.select_related("request", "proctor").get(pk=pk)
    req = offer.request
    confirmed = was == Offer.APPROVED
    sent_to, error = emails.send(f"Cancelled – proctorship visit at {req.hospital}, {req.dates_label}", "cancelled",
                                 {**_proctor_context(offer, base), "was": was,
                                  "in_touch": in_touch(req, offer.proctor)},
                                 to=[offer.proctor.email], cc=_travel_people(req, offer.proctor) if confirmed else (),
                                 meant_for=offer.proctor)
    Offer.objects.filter(pk=pk).update(cancel_sent_at=None if error else timezone.now(), cancel_error=error)


def _mail_no_proctor(key, base):
    """Nobody is confirmed: everyone asked said no or didn't answer (`everyone_out`), or it's 3 days after approval
    and proctors are still being asked or tentative (Xavier, 16 Nov). The approvers see every answer and choose
    someone else; the requester only hears the search goes on, and only the first time (`first`) — proctors'
    answers stay with the approver (Vishesh, 29 Oct)."""
    pk, everyone_out, first = key
    req = Request.objects.select_related("created_by").get(pk=pk)
    subject = (f"{req.reference}: no proctor found – please choose another" if everyone_out
               else f"{req.reference}: no proctor confirmed yet, 3 days after approval")
    _send_team(subject, "admin_no_proctor", req, base, to=emails.approvers(),
               extra={"everyone_out": everyone_out, "days": NO_PROCTOR_AFTER.days})
    if first and _requester(req):
        emails.send(f"{req.reference}: still looking for a proctor – {req.hospital}, {req.dates_label}",
                    "still_looking", {"req": req, "page": _mine(req, base)}, to=[_requester(req)])


SENDERS = {
    "to_approve": _mail_to_approve,
    "submitted": _mail_submitted,
    "approved": _mail_approved,
    "rejected": _mail_rejected,
    "offer": _mail_offer,
    "answered": _mail_answered,
    "tentative": _mail_tentative,
    "confirmed": _mail_confirmed,
    "stand_down": _mail_stand_down,
    "cancelled": _mail_cancelled,
    "no_proctor": _mail_no_proctor,
    "dropped": _mail_dropped,
    "travel": _mail_travel,
}
