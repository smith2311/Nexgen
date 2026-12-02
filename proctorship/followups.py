"""After the visit: a case summary from the clinical specialist, and the proctor's feedback.

At the planned procedure time on the last case day — the request's start time, or the
time set on Masters → Request settings (09:00 at the hospital) without one — plus any
delay set there (none by default), the clinical specialist is emailed for their case
feedback and the confirmed proctor for theirs, so the forms are there to fill in once
the case is done. Each email carries a personal link (no NexGen login) to the
programme's own form: the clinical specialist's "Case Feedback" (case_feedback.py)
or the proctor's feedback (FEEDBACK below). What comes back shows on the request's
page, and its PDF is emailed to the approvers (Vishesh) only — not back to the proctor or the clinical
specialist (Vishesh's review, 28 Oct). It stays viewable and downloadable on the request's page.

The time is set as the request is confirmed (offers.approve) and worked out
again by the timer (scheduler.py), which sends whatever is due. A request cancelled meanwhile is never
followed up. From the request's page an admin can ask straight away once the
last case day has come, and send either email again.
"""

import logging
from collections import namedtuple
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from . import countries, emails, offers
from .models import FollowUp, Offer, ProctorshipRequest
from .offers import NotAllowed

logger = logging.getLogger(__name__)

Request = ProctorshipRequest


def _zone(req):
    """The hospital's time zone: its country's, from Masters → Proctor countries; India's otherwise."""
    name = countries.timezone(req.country_code)
    try:
        return ZoneInfo(name) if name else timezone.get_default_timezone()
    except (KeyError, ValueError):  # a time zone mistyped on the master
        return timezone.get_default_timezone()


def due_at(req, settings_=None):
    """The day after the last case day (Masters → Request settings: days after, 1), at the time set there (09:00),
    at the hospital — once for the visit, however many days it has."""
    from .models import RequestSettings

    s = settings_ or RequestSettings.get()
    day = req.last_date + timedelta(days=s.follow_up_days_after)
    return datetime.combine(day, s.follow_up_send_time, tzinfo=_zone(req))


def timing(settings_=None):
    """When the forms go out, in words — for the request's page and the guide."""
    from .models import RequestSettings

    s = settings_ or RequestSettings.get()
    days = s.follow_up_days_after
    when = ("on the last case day" if days == 0 else "the day after the last case day" if days == 1
            else f"{days} days after the last case day")
    return f"{when}, at {s.follow_up_send_time:%H:%M} at the hospital"


# ── The proctor's feedback — the programme's own questions, once for the visit ─
# kind: "choice" (one of `choices`), "text" (a line) or "long" (a paragraph). The clinical specialist's case
# feedback is a form of its own: case_feedback.py.
Question = namedtuple("Question", "key label kind choices required hint", defaults=((), False, ""))

YES_NO = ("Yes", "No")
VERSION = 2  # the programme's forms; answers without it were sent on the first, shorter forms
FEEDBACK = [
    ("Procedural outcome", [
        Question("deployment", "Successful deployment", "choice", YES_NO, True),
        Question("core", "CORE technique", "choice", YES_NO, True),
        Question("complications", "Any complications", "long", hint="Please specify — or leave it empty if none"),
    ]),
    ("Clinical specialist input", [
        Question("cs_support", "Was the level of support appropriate?", "choice", YES_NO, True),
        Question("cs_comments", "Comments", "long"),
        Question("cs_preparedness", "Preparedness and procedural knowledge", "long"),
        Question("cs_teamwork", "Communication and teamwork", "long"),
    ]),
    ("Key learnings / observations", [
        Question("went_well", "What went well", "long"),
        Question("challenges", "Any challenges", "long"),
    ]),
    ("Suggestions for improvement", [
        Question("suggestions", "Suggestions for improvement", "long"),
    ]),
]


def form(fu, values=None, errors=None):
    """The proctor's feedback with each question's value and error, for the page: [{title, fields}]."""
    values = (fu.answers or {}) if values is None else values
    errors = errors or {}
    return [{"title": title, "fields": [{"name": q.key, "q": q, "value": values.get(q.key, ""),
                                         "error": errors.get(q.key, "")} for q in questions]}
            for title, questions in FEEDBACK]


def clean(fu, data):
    """The proctor's answers as posted, and what is missing or wrong: (answers, errors)."""
    answers, errors = {"version": VERSION}, {}
    for _, questions in FEEDBACK:
        for q in questions:
            raw = str(data.get(q.key, ""))
            value = raw.strip()[:4000] if q.kind == "long" else " ".join(raw.split())[:200]
            if value and q.kind == "choice" and value not in q.choices:
                errors[q.key] = "Pick one of the answers."
            elif q.required and not value:
                errors[q.key] = "Please answer this."
            answers[q.key] = value
    return answers, errors


def case_details(req):
    """The visit, as both forms open: [(label, value)]."""
    return [(label, value) for label, value in [
        ("Centre", f"{req.hospital}, {req.city}"), ("Operator", req.physician), ("Procedure date", req.dates_label),
        ("Myval series", req.series_label), ("Cases", "\n".join(req.case_lines()) or f"{req.n_cases} planned"),
    ] if value]


def _on_programme_form(fu, answers):
    """Sent on the programme's own forms — the case feedback since version 2 (3 since 18 Nov), the proctor's at 2 —
    rather than the first, shorter ones."""
    version = answers.get("version") or 0
    return version >= VERSION if fu.kind == FollowUp.CASE_SUMMARY else version == VERSION


def answer_sections(fu):
    """What came back, for the request's page and the PDF: [(title, [(question, answer)])], empty ones left out."""
    from . import case_feedback

    answers = fu.answers or {}
    if _on_programme_form(fu, answers):
        if fu.kind == FollowUp.CASE_SUMMARY:
            return case_feedback.sections(answers)
        out = []
        for title, questions in FEEDBACK:
            rows = [(q.label, answers[q.key]) for q in questions if answers.get(q.key)]
            if rows:
                out.append((title, rows))
        return out
    # Sent on the first, shorter forms: their answers as they were named.
    rows = [(key.replace("case-", "Case ").replace("-", " ").replace("_", " ").capitalize(), str(value))
            for key, value in answers.items() if value not in ("", None)]
    return [("Answers", rows)] if rows else []


def record(fu, generated):
    """The machine-readable lines for the tracker, at the end of the PDF."""
    from . import case_feedback

    answers, req = fu.answers or {}, fu.request

    def flat(value):
        return " ".join(str(value or "").replace("|", "/").split())

    kind = "cs-case-feedback" if fu.kind == FollowUp.CASE_SUMMARY else "proctor-feedback"
    if not _on_programme_form(fu, answers):  # sent on the first, shorter forms: their answers as they were named
        return "\n".join([f"#FORM|type={kind}|version=1|generated={generated:%Y-%m-%dT%H:%M}",
                          "#ANSWERS|" + "|".join(f"{k}={flat(v)}" for k, v in answers.items())])
    if fu.kind == FollowUp.CASE_SUMMARY:
        return case_feedback.record(answers, generated)
    return "\n".join([
        f"#FORM|type=proctor-feedback|version={VERSION}|generated={generated:%Y-%m-%dT%H:%M}",
        f"#VISIT|reference={req.reference}|centre={flat(req.hospital)}|operator={flat(req.physician)}"
        f"|procedure_date={req.first_date.isoformat()}|series={flat(req.series)}|proctor={flat(fu.name)}",
        "#FEEDBACK|" + "|".join(f"{q.key}={flat((fu.answers or {}).get(q.key))}"
                                for _, questions in FEEDBACK for q in questions),
    ])


def submit(fu, answers, *, base=None, now=None):
    """Keep what was sent, then email its PDF to the approvers."""
    first = fu.answered_at is None
    save_answers(fu, answers, now=now)
    try:
        _send_received(fu, first, (base or emails.link_base()).rstrip("/"))
    except Exception:
        logger.exception("proctorship: the PDF of follow-up %s could not be emailed", fu.pk)


def pdf_name(fu):
    return f"{fu.request.reference}_{'case_feedback' if fu.kind == FollowUp.CASE_SUMMARY else 'proctor_feedback'}.pdf"


def _send_received(fu, first, base):
    from . import pdf

    req = fu.request
    try:
        attachments = [(pdf_name(fu), pdf.follow_up(fu), "application/pdf")]
    except Exception:  # without the PDF, the answers still go: they're on the request's page
        logger.exception("proctorship: no PDF for follow-up %s", fu.pk)
        attachments = []
    what = TITLES[fu.kind]
    verb = "" if first else " (updated)"
    sender = fu.name or ("the proctor" if fu.kind == FollowUp.FEEDBACK else "the clinical specialist")
    context = {"fu": fu, "req": req, "what": what, "first": first, "sender": sender,
               "page": base + reverse("proctorship:request_detail", args=[req.pk]),
               "link": link(fu, base), "sections": answer_sections(fu)}
    emails.send(f"Feedback received{verb}: {req.reference} – {req.hospital} – from {sender}",
                "follow_up_received", context, to=emails.approvers(), attachments=attachments)


def save_answers(fu, answers, *, now=None):
    fu.answers, fu.answered_at = answers, now or timezone.now()
    fu.save(update_fields=["answers", "answered_at"])


TITLES = {FollowUp.CASE_SUMMARY: "Case feedback", FollowUp.FEEDBACK: "Proctor feedback"}
PDF_TITLES = {FollowUp.CASE_SUMMARY: "Clinical Specialist - Case Feedback", FollowUp.FEEDBACK: "Proctor Feedback"}
SHORT = {FollowUp.CASE_SUMMARY: "case feedback", FollowUp.FEEDBACK: "proctor feedback"}


def progress(req):
    """Where the follow-up stands, in a few words: "case summary in · feedback awaited"; "" before it is asked."""
    return " · ".join(f"{SHORT[fu.kind]} {'in' if fu.answered_at else 'awaited'}" for fu in req.follow_ups.all())


# ── Asking ───────────────────────────────────────────────────────────────────
def link(fu, base):
    return base.rstrip("/") + reverse("proctorship:follow_up", args=[fu.token])


SUBJECTS = {
    FollowUp.CASE_SUMMARY: "Feedback form – proctorship visit at {req.hospital}, {req.dates_label}",
    FollowUp.FEEDBACK: "Your feedback – proctorship visit at {req.hospital}, {req.dates_label}",
}
# One reminder, never more, when the form isn't back a few days after it was sent (Xavier, 5 Nov).
REMINDER_SUBJECTS = {
    FollowUp.CASE_SUMMARY: "Reminder – case feedback form: {req.reference}, {req.hospital}, {req.dates_label}",
    FollowUp.FEEDBACK: "Reminder – your feedback on the proctorship visit at {req.hospital}, {req.dates_label}",
}
REMIND_AFTER = timedelta(days=3)


def _mail(fu, base, *, reminder=False):
    """The form's email — or its one reminder: the clinical specialist's copies the requester, who follows up
    locally (Xavier, 5 Nov). Returns (sent_to, error)."""
    req = fu.request
    approved = req.offers.select_related("proctor").filter(status=Offer.APPROVED).first()
    # Written to a proctor or to the clinical specialist; while testing, either goes to the test inboxes.
    meant_for = fu.proctor or SimpleNamespace(name=fu.name or "Clinical specialist", email=fu.email)
    requester = getattr(req.created_by, "email", "") or ""
    cc = [requester] if reminder and fu.kind == FollowUp.CASE_SUMMARY and requester.lower() != fu.email.lower() else []
    return emails.send(
        (REMINDER_SUBJECTS if reminder else SUBJECTS)[fu.kind].format(req=req),
        f"follow_up_{fu.kind}{'_reminder' if reminder else ''}",
        {"fu": fu, "req": req, "link": link(fu, base), "proctor": approved.proctor if approved else None,
         "proctor_dear": offers.dear(approved.proctor.name) if approved else "",
         "details": case_details(req), "dear": offers.dear(fu.name)},
        to=[fu.email], cc=cc, meant_for=meant_for,
    )


def _send(fu, base, now):
    """Email one of them their link. A mail that fails, or has no address, is kept on it for the page to show."""
    if not fu.email:
        sent_to, error = "", f"No email address for {fu.name or 'the clinical specialist'}."
    else:
        sent_to, error = _mail(fu, base)
    fu.sent_at, fu.sent_to, fu.email_error = now, sent_to[:300], error
    fu.save(update_fields=["sent_at", "sent_to", "email_error"])
    return fu


def start(request_id, *, base=None, now=None):
    """Ask the clinical specialist for the case summary and the proctor for feedback, now. Returns the follow-ups."""
    now = now or timezone.now()
    with transaction.atomic():
        req = Request.objects.select_for_update().get(pk=request_id)
        if req.status != Request.CONFIRMED:
            raise NotAllowed("Only a confirmed visit is followed up.")
        if req.follow_ups.exists():
            raise NotAllowed("The case summary and feedback have been asked for already.")
        made = []
        if req.cs_name or req.cs_email:  # no clinical specialist yet: asked once one is named (hand_over)
            made.append(FollowUp.objects.create(request=req, kind=FollowUp.CASE_SUMMARY, name=req.cs_name,
                                                email=req.cs_email))
        approved = req.offers.select_related("proctor").filter(status=Offer.APPROVED).first()
        if approved:
            made.append(FollowUp.objects.create(request=req, kind=FollowUp.FEEDBACK, proctor=approved.proctor,
                                                name=approved.proctor.name, email=approved.proctor.email))
        req.clear_ct_access()  # the case is over: the CT link's password and the patient's birth date go
    base = base or emails.link_base()
    return [_send(fu, base, now) for fu in made]


def reschedule(settings_=None):
    """Re-time every confirmed visit not followed up yet — after the timing changed in Masters. Returns how many
    moved."""
    from .models import RequestSettings

    settings_ = settings_ or RequestSettings.get()
    moved = 0
    for req in Request.objects.filter(status=Request.CONFIRMED, follow_ups__isnull=True):
        when = due_at(req, settings_)
        if req.follow_up_at != when:
            Request.objects.filter(pk=req.pk).update(follow_up_at=when)
            moved += 1
    return moved


def send_due(*, now=None):
    """Ask for every case feedback and proctor feedback that is due. Returns for how many requests.

    The time is worked out again each time (due_at), so a visit confirmed under an earlier rule, or whose dates
    or start time changed, is asked for when it should be.
    """
    from .models import RequestSettings

    now = now or timezone.now()
    settings_ = RequestSettings.get()
    due = []
    candidates = Request.objects.filter(status=Request.CONFIRMED, follow_ups__isnull=True,
                                        last_date__lte=(now + timedelta(days=1)).date())
    for req in candidates:
        when = due_at(req, settings_)
        if req.follow_up_at != when:
            Request.objects.filter(pk=req.pk).update(follow_up_at=when)
        if when <= now:
            due.append(req.pk)
    for request_id in due:
        try:
            start(request_id, now=now)
        except NotAllowed:
            pass  # an admin asked meanwhile
        except Exception:
            logger.exception("proctorship: could not ask for the follow-up of request %s", request_id)
    return len(due)


def send_reminders_due(*, now=None, base=None):
    """Remind once whoever hasn't sent their form back REMIND_AFTER after it was emailed — the proctor (email 31)
    and the clinical specialist (32). Returns how many were reminded."""
    now = now or timezone.now()
    base = base or emails.link_base()
    waiting = (FollowUp.objects.filter(answered_at__isnull=True, reminded_at__isnull=True, sent_at__lte=now - REMIND_AFTER,
                                       email_error="", request__status=Request.CONFIRMED)
               .exclude(email="").select_related("request", "request__created_by", "proctor"))
    sent = 0
    for fu in waiting:
        # Marked first, so a mail that fails isn't sent again every few minutes; the log says it failed.
        if not FollowUp.objects.filter(pk=fu.pk, reminded_at__isnull=True).update(reminded_at=now):
            continue
        _, error = remind(fu, base=base)
        if error:
            logger.warning("proctorship: the feedback reminder for %s failed: %s", fu.request.reference, error)
        sent += 1
    return sent


def remind(fu, *, base=None):
    """The one reminder for a form not sent back (emails 31, 32). Returns (sent_to, error)."""
    return _mail(fu, base or emails.link_base(), reminder=True)


def hand_over(req, *, base=None, now=None):
    """The clinical specialist changed (an admin's edit, or the requester): the case feedback goes to the new one.

    Not asked yet: nothing to do — it is asked of whoever is on the request when it's due. Asked and not answered:
    it moves to the new clinical specialist with a new link (the old one stops working) and is emailed to them; with
    nobody named any more, it is withdrawn. Answered already: it stays as it is. Asked of the proctor but never of
    a clinical specialist (there was none): now there is one, so they're asked. Returns the follow-up sent, or None.
    """
    from .models import new_token

    fu = req.follow_ups.filter(kind=FollowUp.CASE_SUMMARY).first()
    if fu is None:
        if not req.follow_ups.exists() or not (req.cs_name or req.cs_email):
            return None
        fu = FollowUp.objects.create(request=req, kind=FollowUp.CASE_SUMMARY, name=req.cs_name, email=req.cs_email)
        return _send(fu, base or emails.link_base(), now or timezone.now())
    if fu.answered_at or (fu.name, fu.email) == (req.cs_name, req.cs_email):
        return None
    if not (req.cs_name or req.cs_email):
        fu.delete()
        return None
    fu.name, fu.email, fu.token, fu.reminded_at = req.cs_name, req.cs_email, new_token(), None  # a new person
    fu.save(update_fields=["name", "email", "token", "reminded_at"])
    return _send(fu, base or emails.link_base(), now or timezone.now())


def resend(request_id, follow_up_id, *, email="", base=None, now=None):
    """Email one of them again — to `email` instead, when given (say the request had no address for them)."""
    fu = FollowUp.objects.select_related("request", "proctor").filter(pk=follow_up_id, request_id=request_id).first()
    if fu is None:
        raise NotAllowed("That follow-up is gone.")
    if fu.answered_at:
        raise NotAllowed(f"{fu.name or 'They'} answered already.")
    email = (email or "").strip()
    if email:
        try:
            validate_email(email)
        except ValidationError:
            raise NotAllowed(f"“{email}” isn't an email address.") from None
        fu.email = email
        fu.save(update_fields=["email"])
    return _send(fu, base or emails.link_base(), now or timezone.now())
