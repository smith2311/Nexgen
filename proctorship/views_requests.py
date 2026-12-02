"""Proctorship requests — the request form, the ranked proctor list behind it, and each request's page.

Who is asked when, approval and the emails live in offers.py; these views
collect the form, show where a request stands and pass the admin's decisions on.
"""

import json
import logging
import math
import os
from datetime import date

from django.contrib import messages
from django.db import transaction
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import choices, countries, emails, followups, masters, matching, offers, pdf, updates, vocab
from .access import (can_access, can_decide, can_see_contacts, can_see_request, own_requests, requester_only,
                     superuser_only, team_only)
from .forms import CASE_KEYS, MB, URGENT_DAYS, RequestForm, filled_cases, too_big, upload_problems
from .models import FollowUp, MerilContact, Offer, Proctor, ProctorshipRequest, RequestDraft, RequestFile

Request = ProctorshipRequest
logger = logging.getLogger(__name__)

FILTERS = [
    ("open", "Open", Request.OPEN),
    ("needs", "Needs you", Request.NEEDS_APPROVER),  # to approve, tentative, nobody left: the approver's list
    ("confirmed", "Confirmed", (Request.CONFIRMED,)),
    ("closed", "Closed", (Request.REJECTED, Request.CANCELLED, Request.EXPIRED)),
    ("all", "All", None),
]


def _parse_date(text):
    try:
        return date.fromisoformat((text or "").strip())
    except ValueError:
        return None


def _hours_left(offer, now):
    return max(0, math.ceil((offer.expires_at - now).total_seconds() / 3600)) if offer.expires_at else 0


def _where(req, now):
    """Where a request stands, in a few words: (text, the offer it is about — the confirmed one, or the first in
    play)."""
    offers_ = sorted(req.offers.all(), key=lambda o: o.priority)
    by = {o.status: o for o in offers_}
    asking = [o for o in offers_ if o.status == Offer.SENT]
    tentative = [o for o in offers_ if o.status == Offer.TENTATIVE]
    if req.status == Request.AWAITING_APPROVAL:
        return f"{'Urgent — w' if req.urgent else 'W'}aiting for approval — nobody asked yet", None
    if req.status in offers.ASKING and (asking or tentative):
        parts = [f"{o.proctor.name} is tentative" for o in tentative]
        if len(asking) == 1:
            o = asking[0]
            parts.append(f"waiting for {o.proctor.name} · {_hours_left(o, now)} h left")
        elif asking:
            parts.append("asking " + _names([f"{o.proctor.name} ({_hours_left(o, now)} h left)" for o in asking]))
        text = " · ".join(parts)
        if not asking:
            text += " — follow up"
        return text[:1].upper() + text[1:], (tentative + asking)[0]
    if req.status == Request.CONFIRMED and Offer.APPROVED in by:
        after = followups.progress(req)  # once the visit is over: "case summary in · feedback awaited"
        return f"{by[Offer.APPROVED].proctor.name} confirmed" + (f" · {after}" if after else ""), by[Offer.APPROVED]
    if req.status == Request.NO_PROCTOR:
        return "No proctor found — choose another", None
    if req.status == Request.REPLACING:
        dropped = next((o for o in reversed(offers_) if o.status == Offer.DROPPED), None)
        who = f"{dropped.proctor.name} can no longer attend" if dropped else "The confirmed proctor can no longer attend"
        return f"{who} — waiting for a new proctor", dropped
    if req.status == Request.REJECTED:
        return "Rejected", None
    if req.status == Request.CANCELLED:
        return (f"Cancelled: {req.cancel_note}" if req.cancel_note else "Cancelled"), None
    if req.status == Request.EXPIRED:
        return "Expired - the first case day passed with no proctor confirmed", None
    return req.get_status_display(), None


# ── The dashboard tab ─────────────────────────────────────────────────────────
def tab(request, today):
    offers.expire_due()  # nobody should see a request that is behind
    followups.send_due()
    show = request.GET.get("show", "open")
    drafts = RequestDraft.objects.filter(created_by=request.user)
    if show == "drafts":
        return {"show": show, "drafts": list(drafts), "filters": _filters(drafts.count())}
    statuses = next((s for key, _, s in FILTERS if key == show), Request.OPEN)
    everything = Request.objects.all()
    counts = {key: (everything.filter(status__in=s) if s else everything).count() for key, _, s in FILTERS}
    requests_ = everything.filter(status__in=statuses) if statuses else everything
    now = timezone.now()
    rows = []
    for req in (requests_.select_related("created_by").prefetch_related("offers__proctor", "follow_ups")
                .order_by("first_date", "pk")):
        text, offer = _where(req, now)
        rows.append({"req": req, "where": text, "offer": offer})
    return {"rows": rows, "show": show, "filters": _filters(drafts.count(), counts)}


def _filters(draft_count, counts=None):
    """The Requests tab's switch: the request statuses, then your drafts."""
    if counts is None:
        everything = Request.objects.all()
        counts = {key: (everything.filter(status__in=s) if s else everything).count() for key, _, s in FILTERS}
    return ([{"key": key, "label": label, "count": counts[key]} for key, label, _ in FILTERS]
            + [{"key": "drafts", "label": "My drafts", "count": draft_count}])


# ── New request ───────────────────────────────────────────────────────────────
# Form fields that aren't answers, so a draft doesn't keep them.
NOT_ANSWERS = {"csrfmiddlewaretoken", "action", "draft", "draft_action", "next"}  # case_count is kept: it's the cards
# Patient data isn't kept in a draft either, like the files: it's typed in again when the request is sent.
NOT_KEPT = {"ct_access", "ct_patient_dob"}


def _own_draft(request, pk):
    return RequestDraft.objects.filter(pk=pk, created_by=request.user).first() if str(pk or "").isdigit() else None


@requester_only
@require_http_methods(["GET", "POST"])
def request_new(request):
    """The request form — new, sent back with what's missing, or carried on from a draft (?draft=…).

    Open to the Proctorship group and to requesters (sales reps, clinical specialists). "Filled in by"
    is whoever is signed in, whatever was posted (spec v2, 2.1).
    """
    draft = _own_draft(request, request.POST.get("draft") or request.GET.get("draft"))
    if request.method == "POST" and "draft" in (request.POST.get("action"), request.POST.get("draft_action")):
        return _save_draft(request, draft)
    if request.method == "POST":
        posted = request.POST.copy()
        posted["completed_by"] = _signed_in_name(request.user)
        form = RequestForm(posted, request.FILES)
        if form.is_valid():
            req = _create(form, request.user)
            for kind, upload in form.uploads:  # the CT and the 3mensio report, kept private (models.RequestFile)
                RequestFile.store(req, kind, upload, request.user)
            if draft is not None:
                draft.delete()  # it's a request now
            kept = choices.remember(form, request.user)  # typed in: used now; people offered at once, the rest once approved
            accepted = form.cleaned_data["accepted_proctor"]
            offers.submit(req, form.cleaned_data["proctors"], accepted=accepted, base=emails.link_base(request))
            if accepted:
                name = Proctor.objects.get(pk=accepted).name
                messages.success(request, f"{req.reference} is sent: the proctorship team gets it to approve now. "
                                          f"{name} already accepted, so once it's approved they're confirmed straight "
                                          f"away and you get the confirmation email.")
            else:
                messages.success(request, f"{req.reference} is sent: the proctorship team gets it to approve now. "
                                          f"You'll get an email when it's approved, and when a proctor confirms.")
            if req.urgent:
                messages.warning(request, f"{req.reference} is urgent: please email {_email(emails.approver_contact())} "
                                          f"so it's approved first.")
            if kept:
                messages.info(request, "New on the form's lists, from this request: " + ", ".join(kept) + ".")
            if form.uploads:
                messages.info(request, f"{_files(len(form.uploads))} attached — under Imaging and language below.")
            # No PDF email (Vishesh's review): the PDF is on the request's page, to download.
            return redirect(_request_url(request.user, req) + "?new=1")
        values, cases, picked = posted, _posted_cases(posted), posted.get("proctors", "")
        if request.FILES:
            messages.warning(request, "A form sent back can't keep its files — choose the 3mensio report and other documents again.")
    elif draft is not None:
        form = None
        values = {**draft.data, "completed_by": _signed_in_name(request.user)}
        cases, picked = _posted_cases(draft.data), draft.data.get("proctors", "")
    else:
        form = None
        values = {"completed_by": _signed_in_name(request.user), "n_cases": "1"}
        cases, picked = [], ""
    if hasattr(values, "dict"):  # the form sent back: one value per field — {**QueryDict} would give its lists
        values = values.dict()
    values = {**values, "request_date": timezone.localdate().isoformat()}  # always today, even for an old draft
    return _form_page(request, form=form, values=values, cases=cases, picked=picked, draft=draft)


def _form_page(request, *, form, values, cases, picked, draft=None, editing=None):
    keep = editing.country if editing else ""  # a country hidden since stays choosable on its own request
    return render(request, "proctorship/request_form.html", {
        "editing": editing,
        "form": form,
        "v": values,
        # The country is a dropdown of the Countries list — one typed earlier ("Belg") isn't chosen, so it's asked.
        "countries": masters.country_options(keep),
        "country_now": masters.country(values.get("country"), keep=keep),
        # Field by field, so the page can put each message next to its field and open that step.
        "field_errors": {name: [str(e) for e in errs] for name, errs in form.errors.items()} if form is not None else {},
        "lists": choices.lists(),
        "memory": choices.memory(),
        "initial": {"cases": cases, "proctors": [int(x) for x in picked.split(",") if x.strip().isdigit()],
                    "accepted": int(values.get("accepted_proctor")) if str(values.get("accepted_proctor") or "").isdigit()
                    else None,
                    "physicians": _rows(values, "physician"), "pocs": _poc_rows(values)},
        "urgent_days": URGENT_DAYS,
        "test_recipient": emails.test_recipient_text(),
        "test_blocked": emails.test_blocked(),
        "draft": draft,
        "upload_max_mb": vocab.UPLOAD_MAX_MB,
        "report_types": ",".join(vocab.REPORT_TYPES),
        "max_proctors": vocab.MAX_PROCTORS,
        "approver": emails.approver_contact(),
        "back_url": (reverse("proctorship:request_detail", args=[editing.pk]) if editing
                     else f"{reverse('proctorship:dashboard')}?tab=requests" if can_access(request.user)
                     else reverse("proctorship:my_requests")),
    })


# ── Editing a sent request: an admin or the team, any field, at any stage (Vishesh's review) ──────────────
# What each field is called in the note of what changed. The cases, the site preparation and the CT are
# noted as changed without their values: the note is emailed, and the CT's details are patient data.
EDIT_LABELS = [("hospital", "Hospital"), ("city", "City"), ("country", "Country"), ("physician", "Requesting physician"),
               ("poc", "Meril point of contact"), ("first_date", "First case day"), ("last_date", "Last case day"),
               ("start_time", "Start time on day 1"), ("n_cases", "Cases planned"), ("series", "Myval series"),
               ("language", "Language"), ("cs_name", "Clinical specialist"), ("cs_email", "Clinical specialist's email"),
               ("urgent", "Urgent"), ("notes", "Notes")]
EDIT_QUIET = [("cases", "Cases updated"), ("details", "Site preparation updated"), ("ct", "CT link updated")]
# What a proctor holding the request is told of: dates, times, hospital, cases, documents (Xavier, 5 Nov).
FOR_PROCTOR = {"hospital", "city", "country", "first_date", "last_date", "start_time", "n_cases", "series", "cases",
               "ct"}
# What the travel desk books by: a change to these on a confirmed visit is sent to them (Xavier, 19 Nov).
FOR_TRAVEL = ("hospital", "city", "country", "first_date", "last_date", "start_time")


def _travel_lines(before, after):
    """What changed for the travel desk, in words: "First case day: 24 Nov 2026" — and the case dates when only
    they moved."""
    labels = dict(EDIT_LABELS)
    lines = [updates.email_line(updates.Change(labels[key], _shown(before[key]), _shown(after[key])))
             for key in FOR_TRAVEL if before[key] != after[key]]
    if before["case_dates"] != after["case_dates"] and not lines:
        lines.append("Case dates: " + ", ".join(after["case_dates"]))
    return lines


def _edit_values(req):
    """A sent request as the form posts it, to fill the form in."""
    values = {"request_date": req.request_date.isoformat(), "completed_by": req.completed_by,
              "country": req.country, "city": req.city, "hospital": req.hospital,
              "first_date": req.first_date.isoformat(), "last_date": req.last_date.isoformat(),
              "start_time": f"{req.start_time:%H:%M}" if req.start_time else "", "n_cases": str(req.n_cases),
              "case_count": str(len(req.cases or []) or 1), "series": req.series, "language": req.language,
              "cs_name": req.cs_name, "cs_email": req.cs_email, "notes": req.notes, "urgent": req.urgent,
              **{key: "" if value is None else str(value) for key, value in (req.details or {}).items()
                 if key not in ("asked",)}}
    values["new_operator"] = req.new_operator  # asked on its own since 18 Nov: an older one may only imply it
    for i, name in enumerate(req.physicians or [req.physician]):
        values["physician" if i == 0 else f"physician-{i}"] = name
    for i, poc in enumerate(req.poc_list):
        values["poc" if i == 0 else f"poc-{i}"] = poc.get("name", "")
        values["poc_email" if i == 0 else f"poc_email-{i}"] = poc.get("email", "")
    for i, case in enumerate(req.cases or []):
        for key, value in case.items():
            values[f"case-{i}-{key}"] = value
    return values


def _shown(value):
    if value in (None, ""):
        return "—"
    if value is True:
        return "Yes"
    if value is False:
        return "No"
    if isinstance(value, date):
        return f"{value:%-d %b %Y}"
    if hasattr(value, "strftime"):
        return f"{value:%H:%M}"
    return str(value)


def _apply_edit(req, form):
    """Save an admin's edit onto the request. Returns what changed, in words, for the note and the emails."""
    d = form.cleaned_data
    before = {key: getattr(req, key) for key, _ in EDIT_LABELS}
    quiet_before = (req.cases, req.details, (req.ct_link, req.ct_access, req.ct_patient_dob))
    req.hospital, req.city, req.country = d["hospital"], d["city"], d["country"]
    req.physician, req.physicians = d["physician"], form.physicians
    req.poc, req.poc_email, req.pocs = d["poc"], d["poc_email"], form.pocs
    req.first_date, req.last_date, req.start_time = d["first_date"], d["last_date"], d["start_time"]
    req.n_cases, req.series, req.language = d["n_cases"], d["series"], d["language"]
    req.cs_name, req.cs_email, req.notes, req.urgent = d["cs_name"], d["cs_email"], d["notes"], d["urgent"]
    req.details = {**(req.details or {}), **form.details()}
    req.cases = form.cases
    if d["ct_link"]:  # a new CT link replaces the old, with what opens it; left empty, the CT stays as it was
        req.ct_link, req.ct_access, req.ct_patient_dob = d["ct_link"], d["ct_access"], d["ct_patient_dob"]
    changes = [updates.Change(label, _shown(before[key]), _shown(getattr(req, key)), key in FOR_PROCTOR)
               for key, label in EDIT_LABELS if before[key] != getattr(req, key)]
    after = (req.cases, req.details, (req.ct_link, req.ct_access, req.ct_patient_dob))
    changes += [updates.Change(label, for_proctor=key in FOR_PROCTOR)
                for (key, label), old, new in zip(EDIT_QUIET, quiet_before, after) if old != new]
    if req.status == Request.CONFIRMED and not req.follow_ups.exists():
        req.follow_up_at = followups.due_at(req)  # the dates may have moved
    req.save()
    return changes


@team_only
@require_http_methods(["GET", "POST"])
def request_edit(request, pk):
    """Every field of a sent request, at any stage — even after confirmation (Vishesh's review): the form, filled
    in. The proctors are changed on the request's page."""
    req = get_object_or_404(Request, pk=pk)
    if request.method == "POST":
        posted = request.POST.copy()
        posted["completed_by"], posted["proctors"] = req.completed_by, ""
        form = RequestForm(posted, request.FILES, keep_country=req.country, sent_on=req.request_date)
        if form.is_valid():
            cs_before = (req.cs_name, req.cs_email)
            travel_before = offers.travel_facts(req)
            changes = _apply_edit(req, form)
            if form.uploads:
                changes.append(updates.Change(f"{_files(len(form.uploads))} added"))
            if not changes:
                messages.info(request, "Nothing changed.")
                return redirect("proctorship:request_detail", pk=pk)
            base = emails.link_base(request)
            update = updates.record_changes(req, request.user, changes, form.uploads, base=base)
            if (req.cs_name, req.cs_email) != cs_before:
                followups.hand_over(req, base=base)
                offers.tell_new_cs(req, base=base)
                offers.tell_former_cs(req, *cs_before, base=base)
            travel = _travel_lines(travel_before, offers.travel_facts(req))
            if travel and req.status == Request.CONFIRMED:
                try:
                    offers.tell_travel_change(req, travel, base=base)
                except Exception:
                    logger.exception("proctorship: the travel desk could not be told of the change to %s",
                                     req.reference)
            told = [part.split(" (")[0] for part in update.emailed_to.split("; ") if part]
            messages.success(request, f"{req.reference} saved — {len(changes)} change{'s' if len(changes) != 1 else ''}"
                                      f" kept on the request." + (f" {_names(told)} {'was' if len(told) == 1 else 'were'}"
                                                                 f" emailed what changed." if told else ""))
            return redirect("proctorship:request_detail", pk=pk)
        values, cases = posted, _posted_cases(posted)
    else:
        form, values = None, _edit_values(req)
        cases = _posted_cases(values)
    return _form_page(request, form=form, values=values, cases=cases, picked="", editing=req)


# ── The requester's clinical specialist: added or changed after sending (Vishesh's review) ──────────────
@requester_only
@require_POST
def request_cs(request, pk):
    req = get_object_or_404(Request, pk=pk)
    if not can_see_request(request.user, req) or (not can_access(request.user) and req.created_by_id != request.user.pk):
        raise Http404
    if not updates.can_add(req):
        messages.error(request, f"{req.reference} is {req.get_status_display().lower()} — nothing more can be changed.")
        return redirect(_request_url(request.user, req))
    from django import forms as django_forms

    name, email = request.POST.get("cs_name", "").strip()[:200], request.POST.get("cs_email", "").strip()
    try:
        email = django_forms.EmailField(required=False).clean(email)
    except django_forms.ValidationError:
        messages.error(request, f"“{email}” isn't an email address.")
        return redirect(_request_url(request.user, req))
    if not name:  # required (Vishesh, 13 Nov): someone else is named instead
        messages.error(request, "A request needs a clinical specialist — name the one who's going instead.")
        return redirect(_request_url(request.user, req))
    known = choices.contact_on_file(name)
    if not known and not email:  # "Other – Add new": a new one comes with their email (Vishesh, 31 Oct)
        messages.error(request, f"{name} isn't on the clinical specialists' list yet — give their email too.")
        return redirect(_request_url(request.user, req))
    if (name, email) == (req.cs_name, req.cs_email):
        messages.info(request, "The clinical specialist is unchanged.")
        return redirect(_request_url(request.user, req))
    former = (req.cs_name, req.cs_email)
    req.cs_name, req.cs_email = name, email
    req.save(update_fields=["cs_name", "cs_email", "updated_at"])
    base = emails.link_base(request)
    updates.record_changes(req, request.user, [updates.Change("Clinical specialist", former[0] or "none",
                                                              name or "none", for_proctor=False)], base=base)
    followups.hand_over(req, base=base)
    offers.tell_new_cs(req, base=base)
    offers.tell_former_cs(req, *former, base=base)
    messages.success(request, f"The clinical specialist is now {name}.")
    if choices.remember_contact(name, email, "is_cs", request.user):
        messages.info(request, f"{name} is on the clinical specialists' list now, offered from the next request on.")
    return redirect(_request_url(request.user, req))


def _rows(values, name):
    """The rows of a repeating field as posted (or kept in a draft): name, name-1, name-2 …"""
    found = [values.get(name, "")] + [values.get(f"{name}-{i}", "") for i in range(1, vocab.MAX_PEOPLE)]
    return [value for n, value in enumerate(found) if n == 0 or value]


def _poc_rows(values):
    rows = [{"name": values.get("poc", ""), "email": values.get("poc_email", "")}]
    for i in range(1, vocab.MAX_PEOPLE):
        name, email = values.get(f"poc-{i}", ""), values.get(f"poc_email-{i}", "")
        if name or email:
            rows.append({"name": name, "email": email})
    return rows


def _email(approver):
    """ "Vishesh Rohatgi (vishesh@…)" — an urgent request is flagged by email, never by phone."""
    return f"{approver['name']} ({approver['email']})" if approver["email"] else approver["name"]


def _signed_in_name(user):
    return user.get_full_name() or user.get_username()


def _request_url(user, req):
    """A request's page for this user: the full page for the Proctorship group, their own view for a requester."""
    return reverse("proctorship:request_detail" if can_access(user) else "proctorship:my_request", args=[req.pk])


def _drafts_url(user):
    return (f"{reverse('proctorship:dashboard')}?tab=requests&show=drafts" if can_access(user)
            else f"{reverse('proctorship:my_requests')}?show=drafts")


def _save_draft(request, draft):
    """Keep the form as it stands — nothing is checked — and go where the admin was heading."""
    data = {key: value[:5000] for key, value in request.POST.items() if key not in NOT_ANSWERS | NOT_KEPT}
    if draft is None:
        draft = RequestDraft.objects.create(created_by=request.user, data=data)
    else:
        draft.data = data
        draft.save(update_fields=["data", "updated_at"])
    where = "Requests → My drafts" if can_access(request.user) else "Proctorship requests → My drafts"
    messages.success(request, f"Draft saved: {draft.title}. Carry on with it any time from {where}.")
    target = request.POST.get("next", "")
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()},
                                                  require_https=request.is_secure()):
        return redirect(target)
    return redirect(f"{reverse('proctorship:request_new')}?draft={draft.pk}")


@requester_only
@require_POST
def draft_delete(request, pk):
    draft = _own_draft(request, pk)
    if draft is None:
        messages.error(request, "That draft is gone already.")
    else:
        title = draft.title
        draft.delete()
        messages.success(request, f"Draft deleted: {title}.")
    return redirect(_drafts_url(request.user))


def _create(form, user):
    d = form.cleaned_data
    by_id = Proctor.objects.in_bulk(d["proctors"])
    asked = [by_id[pid].name for pid in d["proctors"] if pid in by_id]  # as submitted, for the PDF
    return Request.objects.create(
        request_date=d["request_date"], completed_by=d["completed_by"], country=d["country"], city=d["city"],
        hospital=d["hospital"], physician=d["physician"], physicians=form.physicians, poc=d["poc"],
        poc_email=d["poc_email"], pocs=form.pocs,
        first_date=d["first_date"], last_date=d["last_date"], start_time=d["start_time"], n_cases=d["n_cases"],
        series=d["series"], language=d["language"], cs_name=d["cs_name"], cs_email=d["cs_email"],
        notes=d["notes"], details={**form.details(), "asked": asked}, cases=form.cases, created_by=user,
        urgent=d["urgent"], ct_link=d["ct_link"], ct_access=d["ct_access"], ct_patient_dob=d["ct_patient_dob"],
        direct_reason=d["direct_reason"],
    )


def _posted_cases(post):
    """The case cards as posted, so a form sent back with errors (or a draft) keeps them."""
    return [{key: post.get(f"case-{i}-{key}", "") for key in CASE_KEYS} for i in range(filled_cases(post))]


@requester_only
@require_GET
def request_rank(request):
    """The proctors for what the form says so far, best first — the form's list, as JSON."""
    g = request.GET
    first = _parse_date(g.get("first"))
    last = _parse_date(g.get("last")) or first
    try:
        cases = json.loads(g.get("cases") or "[]")
    except ValueError:
        cases = []
    if not isinstance(cases, list):
        cases = []
    cases = [c for c in cases if isinstance(c, dict)]
    team = can_access(request.user)
    on_request = (Request.objects.filter(pk=g["exclude"]).first() if team and g.get("exclude", "").isdigit()
                  else None)
    result = matching.rank(first, last, country=g.get("country", ""), series=g.get("series", ""),
                           language=g.get("language", ""), cases=cases, exclude_request=on_request)
    if on_request is not None:
        taken = set(on_request.offers.values_list("proctor_id", flat=True))
        for candidate in result["candidates"]:
            candidate["taken"] = candidate["id"] in taken
    if not team:  # a requester: names, places and one word each — no expertise, ranking or other requests
        result = {"candidates": [matching.for_requester(c) for c in result["candidates"]],
                  "needs": [], "days": result["days"], "congresses": result["congresses"],
                  "site_holidays": result["site_holidays"], "site_country": result["site_country"]}
    return JsonResponse(result)


# ── One request ───────────────────────────────────────────────────────────────
@team_only
@require_GET
def request_detail(request, pk):
    get_object_or_404(Request, pk=pk)  # one that doesn't exist is "not found", before anything moves it on
    offers.advance(pk, base=emails.link_base(request))
    req = get_object_or_404(Request.objects.select_related("created_by", "closed_by"), pk=pk)
    now = timezone.now()
    queue = list(req.offers.select_related("proctor", "decided_by").order_by("priority"))
    for offer in queue:
        offer.hours_left = _hours_left(offer, now) if offer.status == Offer.SENT else None
        offer.link = offers.offer_links(offer, emails.link_base(request))["page"]
    where, current = _where(req, now)
    tells = [o.proctor.name for o in queue if offers.told_on_cancel(o)]
    files = list(req.files.all())
    base = emails.link_base(request)
    follow_ups = list(req.follow_ups.all())
    for fu in follow_ups:
        fu.link, fu.answer_sections = followups.link(fu, base), followups.answer_sections(fu)
        fu.title = followups.TITLES[fu.kind]
    return render(request, "proctorship/request_detail.html", {
        "req": req,
        "queue": queue,
        "where": where,
        "current": current,
        "needs": [label for _, _, label in req.needs()],
        "sections": req.sections(),
        "case_blocks": req.case_blocks(),
        "test_recipient": emails.test_recipient_text(),
        "test_blocked": emails.test_blocked(),
        "can_decide": can_decide(request.user, req),
        "can_add_info": updates.can_add(req),
        "updates_list": list(req.updates.select_related("created_by").prefetch_related("files")),
        "contacts": can_see_contacts(request.user),
        "own_request": OWN_REQUEST,
        "reply_hours": offers.reply_hours(),
        "cancel_tells": _names(tells),  # who is emailed if it's cancelled
        "asking": [o for o in queue if o.status == Offer.SENT],
        "in_play_count": sum(o.status in offers.IN_PLAY for o in queue),
        "tentatives": [o for o in queue if o.status == Offer.TENTATIVE],
        "can_ask_more": (req.status in offers.ASKING and req.in_play < offers.MOST_IN_PLAY
                         and any(o.status == Offer.QUEUED and o.proctor.is_active for o in queue)),
        "most_in_play": offers.MOST_IN_PLAY,
        "queued_ids": ",".join(str(o.proctor_id) for o in queue if o.status == Offer.QUEUED),
        # The proctor the requester says already accepted, and why they were reached directly (Vishesh, 29 Oct).
        "accepted": next((o for o in queue if o.already_accepted), None),
        # Whom to ask next once the confirmed proctor dropped out: those released when they were confirmed, and
        # those not asked yet — in their order (Vishesh, 31 Oct).
        "again_ids": ",".join(str(o.proctor_id) for o in queue if o.status == Offer.QUEUED or (
            o.status == Offer.WITHDRAWN and o.admin_note == offers.RELEASED)),
        # The CT and the 3mensio report sent with it, under Imaging and language.
        "file_groups": [(kind, label, [f for f in files if f.kind == kind]) for kind, label in RequestFile.KIND_CHOICES],
        "upload_max_mb": vocab.UPLOAD_MAX_MB,
        "cancel_tells_count": len(tells),
        # After the visit: when the case summary and feedback are asked for, and what came back.
        "follow_ups": follow_ups,
        # Worked out afresh, as the timer does — a visit confirmed under an earlier rule shows the current one.
        "follow_up_when": (countries.local_time(followups.due_at(req), req.country_code)
                           if req.status == Request.CONFIRMED and not follow_ups else ""),
        "follow_up_timing": followups.timing(),
        "can_follow_up": (req.status == Request.CONFIRMED and not follow_ups
                          and req.last_date <= timezone.localdate()),
        "rank_query": {"first": req.first_date.isoformat(), "last": req.last_date.isoformat(),
                       "country": req.country, "series": req.series, "language": req.language,
                       "cases": req.cases, "exclude": req.pk},
    })


@requester_only
@require_GET
def request_pdf(request, pk):
    """The request form as a PDF, as it was submitted — for the Proctorship group, or the requester who sent it."""
    req = get_object_or_404(Request.objects.select_related("created_by"), pk=pk)
    if not can_see_request(request.user, req):
        raise Http404
    try:
        content = pdf.render(req)
    except Exception as exc:
        messages.error(request, f"The PDF could not be made: {exc}")
        return redirect("proctorship:request_detail", pk=pk)
    response = HttpResponse(content, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{pdf.filename(req)}"'
    return response


@team_only
@require_GET
def follow_up_pdf(request, pk, follow_up_id):
    """A case feedback or proctor feedback as it was sent, as a PDF."""
    fu = get_object_or_404(FollowUp.objects.select_related("request", "proctor"), pk=follow_up_id, request_id=pk)
    if not fu.answered_at:
        raise Http404
    response = HttpResponse(pdf.follow_up(fu), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{followups.pdf_name(fu)}"'
    return response


# ── A requester's own requests ────────────────────────────────────────────────
# Sales reps and clinical specialists see what they sent and where it stands — nothing else, and no actions.
@requester_only
@require_GET
def my_requests(request):
    if can_access(request.user) and request.GET.get("show") != "drafts":
        return redirect(f"{reverse('proctorship:dashboard')}?tab=requests")
    offers.expire_due()
    show = "drafts" if request.GET.get("show") == "drafts" else "requests"
    mine = (own_requests(request.user).select_related("created_by").prefetch_related("offers__proctor", "follow_ups")
            .order_by("-created_at"))
    now = timezone.now()
    return render(request, "proctorship/requests_mine.html", {
        "show": show,
        "rows": [{"req": req, "where": _where(req, now)[0], "as_cs": req.created_by_id != request.user.pk}
                 for req in mine],
        "drafts": list(RequestDraft.objects.filter(created_by=request.user)),
        "test_recipient": emails.test_recipient_text(),
    })


@requester_only
@require_GET
def my_request(request, pk):
    """One of a requester's own requests, read-only: where it stands, who is asked, what was sent."""
    req = get_object_or_404(Request.objects.select_related("created_by"), pk=pk)
    if can_access(request.user):
        return redirect("proctorship:request_detail", pk=pk)
    if not can_see_request(request.user, req):
        raise Http404
    offers.advance(pk, base=emails.link_base(request))
    req.refresh_from_db()
    files = list(req.files.all())
    return render(request, "proctorship/request_mine.html", {
        "req": req,
        "where": _where(req, timezone.now())[0],
        "queue": list(req.offers.select_related("proctor").order_by("priority")),
        "sections": req.sections(),
        "case_blocks": req.case_blocks(),
        "file_groups": [(kind, label, [f for f in files if f.kind == kind]) for kind, label in RequestFile.KIND_CHOICES],
        "readonly": True,
        "can_add_info": updates.can_add(req) and req.created_by_id == request.user.pk,
        "can_change_cs": updates.can_add(req) and req.created_by_id == request.user.pk,
        "specialists": choices.memory()["specialists"],
        "updates_list": list(req.updates.select_related("created_by").prefetch_related("files")),
        "upload_max_mb": vocab.UPLOAD_MAX_MB,
        "test_recipient": emails.test_recipient_text(),
        "approver": emails.approver_contact(),
    })


# ── The CT and the 3mensio report ─────────────────────────────────────────────
# Patient data: stored under media/private/, which core/urls.py never serves, and handed out only here.
@requester_only
@require_GET
def request_file(request, pk, file_id):
    found = get_object_or_404(RequestFile.objects.select_related("request"), pk=file_id, request_id=pk)
    if not can_see_request(request.user, found.request):
        raise Http404
    try:
        handle = found.file.open("rb")
    except FileNotFoundError:
        raise Http404("That file is missing.") from None
    response = FileResponse(handle, as_attachment=True, filename=found.name, content_type="application/octet-stream")
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@requester_only
@require_POST
def request_update(request, pk):
    """Case information that came in later — a note, files, or both — added by the request's requester or the
    team. The proctors holding the request and the approver are emailed (updates.py). A clinical specialist named
    on someone else's request sees it, but doesn't add to it."""
    req = get_object_or_404(Request, pk=pk)
    if not can_see_request(request.user, req) or (not can_access(request.user) and req.created_by_id != request.user.pk):
        raise Http404
    kind = request.POST.get("kind") or RequestFile.OTHER
    files = [f for f in request.FILES.getlist("files") if f.size]
    problems = []
    if kind not in dict(RequestFile.KIND_CHOICES) or kind == RequestFile.CT:  # a CT comes as a link
        problems = ["Choose whether it's the 3mensio report or another document — a CT goes in as a link."]
    ct, ct_problem = _posted_ct(request)
    if ct_problem:
        problems.append(ct_problem)
    problems = problems or upload_problems(kind, files)
    total = sum(f.size for f in files)
    if total > vocab.UPLOAD_MAX_MB * MB:
        problems.append(too_big(total))
    if problems:
        messages.error(request, " ".join(problems))
        return redirect(_request_url(request.user, req))
    try:
        update = updates.add(req, request.user, request.POST.get("note", ""), [(kind, f) for f in files], ct=ct,
                             base=emails.link_base(request))
    except offers.NotAllowed as exc:
        messages.error(request, str(exc))
        return redirect(_request_url(request.user, req))
    added = _names([part for part in ("your note" if request.POST.get("note", "").strip() else "",
                                      _files(len(files)) if files else "", "the CT link" if ct else "") if part])
    told_names = [part.split(" (")[0] for part in update.emailed_to.split("; ") if part]
    told = (f" {_names(told_names)} {'was' if len(told_names) == 1 else 'were'} emailed about it." if told_names
            else " No proctor holds the request yet — they'll see it when they're asked.")
    messages.success(request, f"Added {added} to {req.reference}.{told}")
    return redirect(_request_url(request.user, req))


def _posted_ct(request):
    """A CT link added later, with its password and the patient's date of birth: ({...} or None, problem)."""
    from django import forms as django_forms

    link = request.POST.get("ct_link", "").strip()
    if not link:
        return None, ""
    try:
        link = django_forms.URLField(max_length=500, assume_scheme="https").clean(link)
    except django_forms.ValidationError:
        return None, "Give the full web address of the CT, starting https://"
    return {"link": link, "access": request.POST.get("ct_access", "").strip()[:200],
            "dob": _parse_date(request.POST.get("ct_patient_dob"))}, ""


@team_only
@require_POST
def request_files_add(request, pk):
    """Files the team adds from the request's page — the same as any added information (request_update)."""
    return request_update(request, pk)


@team_only
@require_POST
def request_file_delete(request, pk, file_id):
    found = get_object_or_404(RequestFile, pk=file_id, request_id=pk)
    name = found.name
    found.delete()
    messages.success(request, f"{name} removed.")
    return redirect("proctorship:request_detail", pk=pk)


@superuser_only
@require_POST
def request_delete(request, pk):
    """A request deleted for good, with everything on it: the proctors asked and their answers, the follow-ups
    and their answers, the added information, and the files on disk. Superusers only (18 Nov). Nobody is
    emailed — to tell the proctors and the requester, cancel it first."""
    req = get_object_or_404(Request, pk=pk)
    reference = req.reference
    gone = [(req.offers.count(), "proctor asked", "proctors asked"),
            (req.follow_ups.count(), "follow-up", "follow-ups"),
            (req.files.count(), "file", "files")]
    paths = [name for name in req.files.values_list("file", flat=True) if name]
    with transaction.atomic():
        req.delete()  # its offers, follow-ups, updates and file rows go with it
    # The files themselves once the rows are gone - never the other way round.
    storage = RequestFile._meta.get_field("file").storage
    for name in paths:
        try:
            storage.delete(name)
        except OSError:
            logger.exception("Proctorship: %s of deleted %s left on disk", name, reference)
    try:
        os.rmdir(storage.path(f"private/proctorship/{pk}"))
    except (NotImplementedError, OSError):
        pass  # not on local disk, or something else is in it
    logger.warning("Proctorship request %s deleted for good by %s", reference, request.user.get_username())
    parts = [f"{n} {one if n == 1 else many}" for n, one, many in gone if n]
    with_it = f", with its {_names(parts)}" if parts else ""
    messages.success(request, f"{reference} deleted for good{with_it}. Nobody was emailed.")
    return redirect(f"{reverse('proctorship:dashboard')}?tab=requests")


def _files(n):
    return f"{n} file{'s' if n != 1 else ''}"


def _posted_ids(request):
    return [int(x) for x in request.POST.get("proctors", "").split(",") if x.strip().isdigit()]


def _choice(pk, ids, *, most=None, block_unavailable=True):
    """The approver's choice of proctors, held to the form's rules: nobody booked on the visit days — nor,
    unless `block_unavailable` is off, marked unavailable — and, when given, at most `most`."""
    req = Request.objects.get(pk=pk)
    ids = list(dict.fromkeys(ids))
    if not ids:
        raise offers.NotAllowed("Choose at least one proctor.")
    if most and len(ids) > most:
        raise offers.NotAllowed(f"Choose at most {most} proctor{'s' if most != 1 else ''}.")
    chosen = Proctor.objects.filter(pk__in=ids, is_active=True)
    for c in matching.rank(req.first_date, req.last_date, proctors=chosen, exclude_request=req)["candidates"]:
        if c["availability"]["key"] == "booked" or (block_unavailable and not c["possible"]):
            why = c["availability"]["detail"] or c["availability"]["label"]
            raise offers.NotAllowed(f"{c['name']} can't come on these dates ({why.lower()}).")
    return ids


ACTIONS = {
    "approve": lambda pk, request: offers.approve(
        pk, request.user, _choice(pk, _posted_ids(request)) if request.POST.get("change") else None,
        in_play=request.POST.get("in_play", 1), base=emails.link_base(request)),
    "reject": lambda pk, request: offers.reject(pk, request.user, request.POST.get("note", ""),
                                                base=emails.link_base(request)),
    "record": lambda pk, request: offers.record(pk, request.user, request.POST.get("offer"),
                                                request.POST.get("answer", ""), base=emails.link_base(request)),
    # The proctor the approver found himself: he spoke to them, so their calendar's "unavailable" may be out of
    # date — only a visit already booked on those days stops it.
    "record_proctor": lambda pk, request: offers.record_proctor(
        pk, request.user, _choice(pk, _posted_ids(request), most=1, block_unavailable=False)[0],
        base=emails.link_base(request)),
    "skip": lambda pk, request: offers.skip(pk, request.user, request.POST.get("offer"),
                                            base=emails.link_base(request)),
    "resend": lambda pk, request: offers.resend(pk, request.user, request.POST.get("offer"),
                                                base=emails.link_base(request)),
    "ask_more": lambda pk, request: offers.ask_more(pk, request.user, base=emails.link_base(request)),
    "cancel": lambda pk, request: offers.cancel(pk, request.user, note=_reason(request),
                                                base=emails.link_base(request)),
    "ask_follow_up": lambda pk, request: followups.start(pk, base=emails.link_base(request)),
    "resend_follow_up": lambda pk, request: followups.resend(pk, request.POST.get("follow_up"),
                                                            email=request.POST.get("email", ""),
                                                            base=emails.link_base(request)),
    "add": lambda pk, request: offers.add(
        pk, [int(x) for x in request.POST.get("proctors", "").split(",") if x.strip().isdigit()], request.user,
        base=emails.link_base(request)),
    # The confirmed proctor can't attend (they replied to the confirmation), then whom to ask next (Vishesh, 31 Oct).
    "drop": lambda pk, request: offers.drop(pk, request.user, request.POST.get("offer"), request.POST.get("note", ""),
                                            ours=request.POST.get("by") == "us", base=emails.link_base(request)),
    "ask_again": lambda pk, request: offers.ask_again(pk, request.user, _choice(pk, _posted_ids(request)),
                                                      in_play=request.POST.get("in_play", 1),
                                                      base=emails.link_base(request)),
}


# Deciding a request waiting for approval. A team member never decides one they sent: an admin does.
DECISIONS = {"approve", "reject", "record_proctor"}
OWN_REQUEST = "You sent this request, so a Proctorship admin approves it."


@team_only
@require_POST
def request_action(request, pk, action):
    req = get_object_or_404(Request, pk=pk)
    if action not in ACTIONS:
        messages.error(request, "Unknown action.")
        return redirect("proctorship:request_detail", pk=pk)
    if action in DECISIONS and req.status == Request.AWAITING_APPROVAL and not can_decide(request.user, req):
        messages.error(request, OWN_REQUEST)
        return redirect("proctorship:request_detail", pk=pk)
    try:
        result = ACTIONS[action](pk, request)
    except offers.NotAllowed as exc:
        messages.error(request, str(exc))
        return redirect("proctorship:request_detail", pk=pk)
    req.refresh_from_db()
    asking = list(req.offers.select_related("proctor").filter(status=Offer.SENT).order_by("priority"))
    next_up = (" Now asking " + _names([f"{o.proctor.name} (until {offers.local_deadline(o)})" for o in asking]) + "."
               if asking else "")
    if req.status == Request.NO_PROCTOR:
        next_up = " Nobody is left to ask — add another proctor, or record one you found."
    text = {
        "approve": lambda: (_approved_already_accepted(req) if req.status == Request.CONFIRMED
                            else f"{req.reference} approved; the requester is told who will be asked.{next_up}"),
        "reject": lambda: f"{req.reference} rejected. The requester is emailed your comment.",
        "record": lambda: (f"{result.proctor.name} is confirmed for {req.reference}. The confirmation email is on its way."
                           if result.status == Offer.APPROVED else f"Recorded: {result.proctor.name} is not available.{next_up}"),
        "record_proctor": lambda: (f"{result.proctor.name} is confirmed for {req.reference}. "
                                   f"The confirmation email is on its way."),
        "skip": lambda: f"{result.proctor.name} was skipped and thanked by email.{next_up}",
        "ask_more": lambda: f"{req.in_play} proctors are now asked at the same time.{next_up}",
        "resend": lambda: f"Request emailed to {result.proctor.name} again; they have until {offers.local_deadline(result)}.",
        "cancel": lambda: f"{req.reference} cancelled." + _told_cancelled(req),
        "add": lambda: (f"{result} proctor{'s' if result != 1 else ''} added to the end of the list.{next_up}"
                        if result else "Those proctors are already on this request."),
        "drop": lambda: (f"{result.proctor.name} is cancelled for {req.reference}; their days are free again. They were "
                         + ("told the arrangements changed" if request.POST.get("by") == "us"
                            else "thanked for letting us know")
                         + ", and everyone who had the confirmation was told to cancel or hold the travel bookings. "
                           "Choose whom to ask next."),
        "ask_again": lambda: f"The asking starts again.{next_up}",
        "ask_follow_up": lambda: " ".join(_asked(fu) for fu in result),
        "resend_follow_up": lambda: _asked(result),
    }[action]()
    failed = ((action == "cancel" and req.offers.exclude(cancel_error="").exists())
              or (action == "ask_follow_up" and any(fu.email_error for fu in result))
              or (action == "resend_follow_up" and bool(result.email_error)))
    (messages.warning if failed else messages.success)(request, text)
    if action == "resend":
        result.refresh_from_db()
        if result.email_error:
            messages.error(request, f"The email failed again: {result.email_error}")
    return redirect("proctorship:request_detail", pk=pk)


def _reason(request):
    """The cancel box: why — every proctor the request reached is told it."""
    note = request.POST.get("note", "").strip()
    if not note:
        raise offers.NotAllowed("Say why it's cancelled — the proctors are told.")
    return note


def _asked(fu):
    what = "case summary" if fu.kind == fu.CASE_SUMMARY else "feedback"
    if fu.email_error:
        return f"The {what} email to {fu.name or 'the clinical specialist'} didn't go out: {fu.email_error}"
    return f"{fu.name or 'The clinical specialist'} was emailed for the {what} ({fu.sent_to})."


_names = offers.join_names


def _approved_already_accepted(req):
    """Approved with a proctor who had already accepted: confirmed on the spot, so nobody is asked."""
    confirmed = req.offers.filter(status=Offer.APPROVED).select_related("proctor").first()
    name = confirmed.proctor.name if confirmed else "The proctor"
    return (f"{req.reference} approved. {name} had already accepted, so they're confirmed and nobody else is asked. "
            f"The confirmation email is on its way to them and everyone involved.")


def _told_cancelled(req):
    told = list(req.offers.filter(cancel_sent_at__isnull=False).select_related("proctor"))
    failed = list(req.offers.exclude(cancel_error="").select_related("proctor"))
    text = ""
    if told:
        text += f" {_names([o.proctor.name for o in told])} {'was' if len(told) == 1 else 'were'} emailed that it's off."
    for o in failed:
        text += f" The email to {o.proctor.name} failed: {o.cancel_error}"
    return text
