"""Case information added after a request was sent — a note, files, or both.

The requester (or the team) adds what came in later: a CT, a 3mensio analysis, a note on the patient's
work-up. It is kept as a RequestUpdate, its files with the request's others, and the proctors holding the
request are emailed: the confirmed proctor, or — before that — everyone being asked or tentative. The
approvers hear too. Files still reach a proctor only once they confirm (their page); the note goes in the email.

This is for information, not for changing the visit: its procedure, dates or proctor stay as they are — a change
like that goes through the approver.
"""

import logging
from collections import namedtuple

from django.db import transaction
from django.urls import reverse

from . import emails, offers
from .models import Offer, ProctorshipRequest, RequestFile, RequestUpdate

logger = logging.getLogger(__name__)

Request = ProctorshipRequest
CLOSED = (Request.CANCELLED, Request.REJECTED, Request.EXPIRED)
HOLDING = (Offer.APPROVED, Offer.SENT, Offer.TENTATIVE)


# One change to the request (an admin's edit, the requester's clinical specialist): a field's label and its value
# before and after, in words — or, with no values, a sentence of its own ("Cases updated"). `for_proctor`: the
# proctors holding the request are told only of what matters to them — dates, times, hospital, cases, documents
# (Xavier, 5 Nov).
Change = namedtuple("Change", "label before after for_proctor", defaults=(None, None, True))


def history_line(change):
    """For the request's history: "Start time on day 1: — → 08:00"."""
    return change.label if change.before is None else f"{change.label}: {change.before} → {change.after}"


def email_line(change):
    """For the emails, in plain words: "Start time on day 1: 08:00" (Xavier, 5 Nov)."""
    if change.before is None:
        return change.label
    return f"{change.label}: {change.after if change.after not in ('', '—') else 'removed'}"


def can_add(req):
    """Information can be added until the request is cancelled or rejected."""
    return req.status not in CLOSED


def holders(req):
    """The proctors' offers the request is with: the confirmed one, else everyone being asked or tentative."""
    held = list(req.offers.select_related("proctor").filter(status__in=HOLDING).order_by("priority"))
    confirmed = [o for o in held if o.status == Offer.APPROVED]
    return confirmed or held


def add(req, user, note, uploads, *, ct=None, base=None):
    """Keep a note and files — uploads as [(RequestFile kind, file)] — and a CT link (`ct`: link, access, dob),
    and tell the proctors and the approver. Returns the update."""
    note = (note or "").strip()[:4000]
    if not can_add(req):
        raise offers.NotAllowed(f"{req.reference} is {req.get_status_display().lower()} — nothing more can be added.")
    if not note and not uploads and not ct:
        raise offers.NotAllowed("Write a note, choose the files or give the CT link to add.")
    if ct:  # the link itself stays on the confirmed proctor's page; the note only says it's there
        note = "\n".join(part for part in (note, "The CT link is now on the request — the confirmed proctor sees it on "
                                                 "their page.") if part)[:4000]
    with transaction.atomic():
        if ct:
            req.ct_link, req.ct_access, req.ct_patient_dob = ct["link"], ct.get("access", ""), ct.get("dob")
            req.details = {**(req.details or {}), "ct_available": "Yes", "ct_note": ""}
            req.save(update_fields=["ct_link", "ct_access", "ct_patient_dob", "details", "updated_at"])
        update = RequestUpdate.objects.create(request=req, note=note,
                                              created_by=user if getattr(user, "pk", None) else None)
        for kind, upload in uploads:
            RequestFile.store(req, kind, upload, user, update=update)
        answered = {RequestFile.ANSWER[kind] for kind, _ in uploads if kind in RequestFile.ANSWER}
        if any((req.details or {}).get(answer) != "Yes" for answer in answered):
            # The file is here now, so the form's answer says so.
            req.details = {**(req.details or {}), **{answer: "Yes" for answer in answered},
                           **({"ct_note": ""} if "ct_available" in answered else {})}
            req.save(update_fields=["details", "updated_at"])
    try:
        _tell(update, (base or emails.link_base()).rstrip("/"))
    except Exception:
        logger.exception("proctorship: the update to %s could not be emailed", req.reference)
    update.refresh_from_db()  # who was emailed
    return update


def record_changes(req, user, changes, uploads=(), *, base=None):
    """A change to the request itself — an admin's edit (request_edit), or the requester's clinical specialist —
    kept as an update ("Changed — Hospital: A → B; …"), and told to the requester and, when it matters to them,
    the proctors holding the request. `changes` are Change. Returns the update."""
    note = ("Changed — " + "; ".join(history_line(c) for c in changes))[:4000]
    with transaction.atomic():
        update = RequestUpdate.objects.create(request=req, note=note,
                                              created_by=user if getattr(user, "pk", None) else None)
        for kind, upload in uploads:
            RequestFile.store(req, kind, upload, user, update=update)
    try:
        _tell(update, (base or emails.link_base()).rstrip("/"), changed=True, team=False, requester=True,
              lines=[email_line(c) for c in changes],
              proctor_lines=[email_line(c) for c in changes if c.for_proctor])
    except Exception:
        logger.exception("proctorship: the change to %s could not be emailed", req.reference)
    update.refresh_from_db()
    return update


def _tell(update, base, *, changed=False, team=True, requester=False, lines=(), proctor_lines=None):
    """Information added (emails 11, 12) or the request changed (16, 17). A change reaches the proctors only with
    `proctor_lines` — what matters to them — or new documents."""
    req = update.request
    files = list(update.files.all())
    who = (update.created_by.get_full_name() or update.created_by.username) if update.created_by else "Meril"
    held = holders(req) if not changed or proctor_lines or files else []
    context = {"req": req, "update": update, "files": files, "who": who, "offers": held, "changed": changed,
               "lines": list(lines)}
    told, told_offers, errors = [], [], []
    for offer in held:
        proctor = offer.proctor
        subject = (f"Update – proctorship visit at {req.hospital}, {req.dates_label}" if changed
                   else f"New information – proctorship visit at {req.hospital}, {req.dates_label}")
        sent_to, error = emails.send(
            subject, "case_update",
            {**context, "lines": list(proctor_lines or []), "offer": offer, "proctor": proctor,
             "dear": offers.dear(proctor.name), "page": offers.offer_links(offer, base)["page"],
             "confirmed": offer.status == Offer.APPROVED},
            to=[proctor.email], meant_for=proctor,
        )
        if sent_to and not error:
            told.append(f"{proctor.name} ({sent_to})")
            told_offers.append(offer)
        if error:
            errors.append(f"{proctor.name}: {error}")
    if held:
        RequestUpdate.objects.filter(pk=update.pk).update(emailed_to="; ".join(told)[:300],
                                                          email_error="; ".join(errors))
    context["told"] = told_offers
    if team:
        emails.send(f"{req.reference}: new case information from {who}", "case_update_team",
                    {**context, "page": base + reverse("proctorship:request_detail", args=[req.pk])},
                    to=emails.approvers())
    address = getattr(req.created_by, "email", "") if req.created_by_id != update.created_by_id else ""
    if requester and address:
        emails.send(f"{req.reference} updated – {req.hospital}, {req.dates_label}", "case_update_team",
                    {**context, "page": base + reverse("proctorship:my_request", args=[req.pk])}, to=[address])
