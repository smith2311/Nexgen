"""Reminders that go out by themselves. scheduler.py checks every few minutes.

• The requester (Vishesh's review, 28 Oct): a request can be sent without a clinical specialist. While none is
  named, the requester is emailed once: 3 days before the first case, or 1 day before for a request made later
  than that — at 09:00 at the hospital.
• The approvers (Xavier, 5 Nov): a tentative proctor gave a date they could confirm by; the morning after it, if
  they are still tentative, the approvers are told once — so a request doesn't wait on them unnoticed.
• Each proctor (Xavier, 5 Nov): every 3 months — the first Monday of January, April, July and October, at 09:00
  where they are — a reminder to check their calendar is up to date, with their own link. Only for proctors who
  already had their link before that day, and never later than a week after it (a server that was off doesn't
  send an old quarter's).
"""

import logging
from datetime import date, datetime, time, timedelta

from django.urls import reverse
from django.utils import timezone

from . import emails
from .models import LinkEmail, Offer, Proctor, ProctorshipRequest

logger = logging.getLogger(__name__)

Request = ProctorshipRequest
EARLY, LATE = 3, 1  # days before the first case
AT = time(9)
STILL_ON = (Request.AWAITING_APPROVAL, Request.OFFERING, Request.TENTATIVE, Request.NO_PROCTOR, Request.REPLACING,
            Request.CONFIRMED)


def cs_due_at(req):
    """When the requester is reminded to name a clinical specialist."""
    from .followups import _zone

    sent = timezone.localtime(req.created_at, _zone(req)).date() if req.created_at else timezone.localdate()
    day = req.first_date - timedelta(days=EARLY)
    if sent > day:
        day = max(req.first_date - timedelta(days=LATE), sent)
    return datetime.combine(day, AT, tzinfo=_zone(req))


def send_cs_due(*, now=None, base=None):
    """Remind every requester whose request still has no clinical specialist, when it's due. Returns how many."""
    now = now or timezone.now()
    waiting = (Request.objects.filter(status__in=STILL_ON, cs_name="", cs_email="", cs_reminded_at__isnull=True,
                                      first_date__gte=timezone.localdate(now) - timedelta(days=1))
               .select_related("created_by"))
    sent = 0
    for req in waiting:
        if cs_due_at(req) <= now and remind_cs(req, now=now, base=base):
            sent += 1
    return sent


def remind_cs(req, *, now=None, base=None):
    """Email this request's requester to name a clinical specialist — once. Returns whether it went out."""
    now = now or timezone.now()
    if not getattr(req.created_by, "email", ""):
        return False
    # Marked first, so a mail that fails isn't sent again every few minutes; the log says it failed.
    if not Request.objects.filter(pk=req.pk, cs_reminded_at__isnull=True).update(cs_reminded_at=now):
        return False
    page = (base or emails.link_base()).rstrip("/") + reverse("proctorship:my_request", args=[req.pk])
    _, error = emails.send(f"{req.reference}: clinical specialist missing – {req.hospital}, {req.dates_label}",
                           "cs_reminder", {"req": req, "page": page}, to=[req.created_by.email])
    if error:
        logger.warning("proctorship: the clinical specialist reminder for %s failed: %s", req.reference, error)
    return True


# ── A tentative proctor's confirm-by date passed (email 34) ─────────────────────
def tentative_due_at(offer):
    """09:00 at the hospital, the day after the date the proctor said they could confirm by."""
    from .followups import _zone

    return datetime.combine(offer.confirm_by + timedelta(days=1), AT, tzinfo=_zone(offer.request))


def send_tentative_due(*, now=None, base=None):
    """Tell the approvers, once per offer, of every tentative proctor still tentative after their own confirm-by
    date. Returns how many."""
    from .followups import _zone
    from .offers import ASKING

    now = now or timezone.now()
    waiting = (Offer.objects.filter(status=Offer.TENTATIVE, confirm_by__isnull=False, confirm_by_alerted_at__isnull=True,
                                    confirm_by__lt=timezone.localdate(now), request__status__in=ASKING)
               .select_related("request", "proctor"))
    sent = 0
    for offer in waiting:
        if tentative_due_at(offer) > now:
            continue
        if not Offer.objects.filter(pk=offer.pk, confirm_by_alerted_at__isnull=True).update(confirm_by_alerted_at=now):
            continue
        if (offer.request.first_date - timezone.localtime(now, _zone(offer.request)).date()).days < 0:
            continue  # the visit's days are over: nothing left to follow up
        tell_still_tentative(offer, now=now, base=base)
        sent += 1
    return sent


def tell_still_tentative(offer, *, now=None, base=None):
    """The approvers' email for one tentative proctor past their confirm-by date. Returns (sent_to, error)."""
    from .followups import _zone

    req = offer.request
    days = (req.first_date - timezone.localtime(now or timezone.now(), _zone(req)).date()).days
    base = (base or emails.link_base()).rstrip("/")
    sent_to, error = emails.send(f"{req.reference}: {offer.proctor.name} is still tentative – please follow up",
                                 "tentative_overdue",
                                 {"req": req, "offer": offer, "days": max(days, 0),
                                  "page": base + reverse("proctorship:request_detail", args=[req.pk])},
                                 to=emails.approvers())
    if error:
        logger.warning("proctorship: the still-tentative email for %s failed: %s", req.reference, error)
    return sent_to, error


# ── The quarterly calendar check (email 33) ──────────────────────────────────
QUARTER_MONTHS = (1, 4, 7, 10)
CHECK_WINDOW = timedelta(days=7)  # sent within a week of the day, never later
CALENDAR_CHECK_SUBJECT = "Your availability for the coming months – Myval Proctorship Programme"


def check_day(day):
    """The first Monday of the quarter `day` falls in."""
    first = date(day.year, QUARTER_MONTHS[(day.month - 1) // 3], 1)
    return first + timedelta(days=(7 - first.weekday()) % 7)


def calendar_check_due_at(proctor, today):
    """09:00 where the proctor is, on this quarter's check day."""
    from .offers import _zone

    return datetime.combine(check_day(today), AT, tzinfo=_zone(proctor.country))


def send_calendar_checks(*, now=None, base=None):
    """Ask every active proctor who already has their link to check their calendar, once a quarter. Returns how
    many were emailed."""
    now = now or timezone.now()
    today = timezone.localdate(now)
    start = check_day(today)
    if not start - timedelta(days=1) <= today <= start + CHECK_WINDOW + timedelta(days=1):
        return 0  # outside this quarter's week (with a day's margin for time zones)
    sent = 0
    for proctor in Proctor.objects.filter(is_active=True).exclude(email=""):
        due = calendar_check_due_at(proctor, timezone.localtime(now).date())
        if not (due <= now < due + CHECK_WINDOW):
            continue
        if proctor.calendar_check_at and proctor.calendar_check_at >= due:
            continue  # this quarter's went already
        if not LinkEmail.objects.filter(proctor=proctor, ok=True, sent_at__lt=due).exists():
            continue  # their link came only now (or never): no check yet
        if not Proctor.objects.filter(pk=proctor.pk, calendar_check_at=proctor.calendar_check_at).update(
                calendar_check_at=now):
            continue  # another check got there first
        check_calendar(proctor)
        sent += 1
    return sent


def check_calendar(proctor):
    """One proctor's calendar check, with their own link. Returns (sent_to, error)."""
    from .offers import dear

    sent_to, error = emails.send(CALENDAR_CHECK_SUBJECT, "calendar_check",
                                 {"proctor": proctor, "dear": dear(proctor.name), "link": emails.link_for(proctor),
                                  "last_updated": proctor.availability_updated_at},
                                 to=[proctor.email], meant_for=proctor)
    if error:
        logger.warning("proctorship: the calendar check to %s failed: %s", proctor.email, error)
    return sent_to, error
