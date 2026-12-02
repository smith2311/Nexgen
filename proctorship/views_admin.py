"""The Proctorship dashboard — one page, five tabs — and the actions behind it.

Tabs: Calendar (who is available, month by month), Availability (a date or a
date range, proctor by proctor), Proctors (the master, their links, emailing
and regenerating them), Holidays and Congresses (the reference markers).
Every action is a POST that redirects back to the tab it came from.
"""

import json
import logging
from datetime import date, timedelta

from django.contrib import messages
from django.db.models import Count, Max, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from . import availability as av
from . import countries, emails, followups, holiday_loader, masters, sheets, views_masters, views_requests, vocab
from .access import (can_access, can_see_contacts, is_admin, requester_only, role, superuser_only, team_only,
                     viewer_only)
from .forms import CongressForm, HolidayForm, ProctorForm
from .models import Congress, Holiday, LinkEmail, Proctor, ProctorshipRequest

logger = logging.getLogger(__name__)

TABS = ("calendar", "availability", "requests", "proctors", "holidays", "congresses", "masters")
# All a requester sees (Vishesh's review): the calendar — one number a day, no names. Names appear only at the
# proctor step of a request.
VIEW_TABS = ("calendar",)
# A calendar not touched for this long is flagged on the Proctors tab, so Vishesh can chase it.
STALE_DAYS = 30
# The guide's section for each tab, for the Guide button; tabs it doesn't cover yet open at the start.
GUIDE_SECTIONS = {"calendar": "calendar", "availability": "availability", "proctors": "proctors",
                  "holidays": "holidays", "congresses": "holidays", "requests": "approve", "masters": "settings"}
DEFAULT_RANGE_DAYS = 13


def _back(request, tab):
    """Where an action returns to: the page it was posted from, else the tab."""
    target = request.POST.get("next", "")
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()},
                                                  require_https=request.is_secure()):
        return redirect(target)
    return redirect(f"{reverse('proctorship:dashboard')}?tab={tab}")


def _form_errors(form):
    return "; ".join(f"{'' if field == '__all__' else form[field].label + ': '}{' '.join(errs)}"
                     for field, errs in form.errors.items())


# Where a proctor is with their link, furthest first — the header's progress bar and the Proctors filter.
STAGES = [
    ("responded", "Responded"),
    ("opened", "Opened, nothing marked"),
    ("sent", "Link sent"),
    ("not_sent", "Not sent yet"),
]


def _proctors_with_status():
    today = timezone.localdate()
    proctors = list(Proctor.objects.annotate(
        last_sent=Max("link_emails__sent_at", filter=Q(link_emails__ok=True)),
        upcoming=Count("availability", filter=Q(availability__date__gte=today), distinct=True),
    ).order_by("name"))
    for p in proctors:
        p.stage = ("responded" if p.availability_updated_at else "opened" if p.last_opened_at
                   else "sent" if p.last_sent else "not_sent")
        idle = (today - timezone.localtime(p.availability_updated_at).date()).days if p.availability_updated_at else 0
        p.stale_days = idle if idle >= STALE_DAYS else 0
    return proctors


def _progress(proctors):
    active = [p for p in proctors if p.is_active]
    counts = {key: sum(p.stage == key for p in active) for key, _ in STAGES}
    return {"total": len(active), "stages": [{"key": k, "label": label, "count": counts[k]} for k, label in STAGES],
            **counts}


# ── The page ──────────────────────────────────────────────────────────────────
@viewer_only
@require_GET
def dashboard(request):
    team = can_access(request.user)
    tabs = TABS if team else VIEW_TABS
    tab = request.GET.get("tab", tabs[0])
    if tab not in tabs:
        tab = tabs[0]
    today = timezone.localdate()
    context = {
        "team": team,
        "is_admin": is_admin(request.user),
        "contacts": can_see_contacts(request.user),  # proctors' phones and emails: admins only
        "role": role(request.user),
        "tab": tab,
        "today": today,
        "today_30": today + timedelta(days=29),
        "countries": countries.choices(),
        "test_recipient": emails.test_recipient_text(),
        "test_blocked": emails.test_blocked(),
        "progress": _progress(_proctors_with_status()) if team else {},
        # Waiting on the approver: to approve, tentative, or nobody left to ask.
        "needs_approval": (ProctorshipRequest.objects.filter(status__in=ProctorshipRequest.NEEDS_APPROVER).count()
                           if team else 0),
        "guide_section": GUIDE_SECTIONS.get(tab, "start") if team else "calendar",
    }
    builder = {"calendar": _calendar_tab, "availability": _availability_tab, "requests": views_requests.tab,
               "proctors": _proctors_tab, "holidays": _holidays_tab, "congresses": _congresses_tab,
               "masters": views_masters.tab}[tab]
    context.update(builder(request, today))
    return render(request, "proctorship/dashboard.html", context)


@requester_only
@require_GET
def guide(request):
    """How to use the app, step by step: the whole flow and who does what. An admin and the team see every
    section; a requester the ones about Who's available, sending and following a request."""
    return render(request, "proctorship/guide.html", {
        "team": can_access(request.user),
        "is_admin": is_admin(request.user),
        "approver": emails.approver_contact(),
        "test_recipient": emails.test_recipient_text(),
        "months_ahead": av.CALENDAR_MONTHS - 1,
        "max_days": av.MAX_RANGE_DAYS,
        "upload_max_mb": vocab.UPLOAD_MAX_MB,
        "follow_up_timing": followups.timing(),
    })


def _filtered_proctors(request):
    """Active proctors, narrowed by the country and proctor filters."""
    proctors = Proctor.objects.filter(is_active=True)
    country = request.GET.get("country", "")
    if country:
        proctors = proctors.filter(country=country)
    proctor_id = request.GET.get("proctor", "")
    if proctor_id.isdigit():
        proctors = proctors.filter(pk=int(proctor_id))
    return proctors.order_by("name"), country, proctor_id


def _calendar_tab(request, today):
    try:
        year, month_no = (int(x) for x in request.GET.get("month", "").split("-"))
        first = date(year, month_no, 1)
    except ValueError:
        first = today.replace(day=1)
    team = can_access(request.user)
    proctors, country, proctor_id = _filtered_proctors(request)
    if not team:  # a requester: every proctor, no names to filter by
        proctors, proctor_id = Proctor.objects.filter(is_active=True, **({"country": country} if country else {})), ""
    return {
        "month": av.month(first.year, first.month, proctors, today),
        "country": country,
        "proctor_id": proctor_id,
        "proctor_options": Proctor.objects.filter(is_active=True).order_by("name") if team else [],
    }


def _range(request, today):
    start = av.parse_date(request.GET.get("from"), today)
    end = av.parse_date(request.GET.get("to"), None)
    if end is None:
        end = start + timedelta(days=DEFAULT_RANGE_DAYS) if "from" not in request.GET else start
    if end < start:
        start, end = end, start
    clamped = (end - start).days + 1 > av.MAX_RANGE_DAYS
    if clamped:
        end = start + timedelta(days=av.MAX_RANGE_DAYS - 1)
    return start, end, clamped


def _availability_tab(request, today):
    start, end, clamped = _range(request, today)
    proctors, country, proctor_id = _filtered_proctors(request)
    weekdays = request.GET.get("weekdays") == "1"
    data = av.grid(start, end, proctors, weekdays_only=weekdays)
    show = request.GET.get("show", "")
    rows = [r for r in data["rows"] if r["bucket"] == show] if show in av.BUCKET_LABELS else data["rows"]
    return {
        "grid": data,
        "rows": rows,
        "start": start,
        "end": end,
        "clamped": clamped,
        "single_day": start == end,
        "next_30": start + timedelta(days=29),
        "max_days": av.MAX_RANGE_DAYS,
        "weekdays": weekdays,
        "show": show,
        "country": country,
        "proctor_id": proctor_id,
        "proctor_options": Proctor.objects.filter(is_active=True).order_by("name"),
    }


def _proctors_tab(request, today):
    proctors = _proctors_with_status()
    if not can_access(request.user):  # a requester: the list to look at — no personal links, no internal notes
        return {"proctors": [p for p in proctors if p.is_active], "readonly": True, "inactive_count": 0}
    contacts = can_see_contacts(request.user)
    for proctor in proctors:
        proctor.link = emails.link_for(proctor, request)
        proctor.dialog = json.dumps({
            "id": proctor.id, "name": proctor.name,
            **({"email": proctor.email, "email_cc": proctor.email_cc, "phone": proctor.phone}
               if contacts else {}),  # admins only
            "country": proctor.country, "city": proctor.city, "hospital": proctor.hospital,
            "specialty": proctor.specialty, "role": proctor.role, "series": proctor.series,
            "expertise": proctor.expertise, "roles": proctor.roles, "native_language": proctor.native_language,
            "other_languages": proctor.other_languages, "meril_contacts": proctor.meril_contacts,
            "mats_number": proctor.mats_number, "notes": proctor.notes, "is_active": proctor.is_active,
        })
    inactive = sum(not p.is_active for p in proctors)
    return {"proctors": proctors, "form": ProctorForm(), "inactive_count": inactive,
            "series_choices": masters.coded("series"), "expertise_choices": masters.coded("skill"),
            "role_choices": masters.coded("role")}


def _holidays_tab(request, today):
    try:
        year = int(request.GET.get("year", today.year))
    except ValueError:
        year = today.year
    year = min(max(year, 2000), 2100)
    holiday_loader.ensure([year])
    country = request.GET.get("country", "")
    holidays = Holiday.objects.filter(date__year=year)
    if country == "all":
        holidays = holidays.filter(country="")
    elif country:
        holidays = holidays.filter(country=country)
    proctor_countries = set(Proctor.objects.filter(is_active=True).values_list("country", flat=True))
    return {
        "holidays": holidays.order_by("date", "country"),
        "year": year,
        "years": range(today.year - 1, today.year + 3),
        "country": country,
        "proctor_countries": [(c, n) for c, n in countries.choices() if c in proctor_countries],
    }


def _congresses_tab(request, today):
    return {"congresses": Congress.objects.order_by("start_date", "name")}


# ── Proctors ──────────────────────────────────────────────────────────────────
@team_only
@require_POST
def proctor_save(request):
    instance = get_object_or_404(Proctor, pk=request.POST["id"]) if request.POST.get("id") else None
    data = request.POST
    if instance is not None and not can_see_contacts(request.user):
        # The team never sees a proctor's phone or email: left empty, they stay as they are; typed, they replace.
        data = data.copy()
        for field in ("email", "email_cc", "phone"):
            if not data.get(field, "").strip():
                data[field] = getattr(instance, field)
    form = ProctorForm(data, instance=instance)
    if not form.is_valid():
        messages.error(request, f"Proctor not saved — {_form_errors(form)}")
        return _back(request, "proctors")
    proctor = form.save(commit=False)
    if instance is None:
        proctor.created_by = request.user
    proctor.save()
    messages.success(request, f"{proctor.name} {'updated' if instance else 'added — their link is ready'}.")
    return _back(request, "proctors")


@team_only
@require_POST
def proctor_toggle(request, pk):
    proctor = get_object_or_404(Proctor, pk=pk)
    proctor.is_active = not proctor.is_active
    proctor.save(update_fields=["is_active", "updated_at"])
    messages.success(request, f"{proctor.name} {'re-activated' if proctor.is_active else 'deactivated — their link no longer opens'}.")
    return _back(request, "proctors")


@superuser_only
@require_POST
def proctor_delete(request, pk):
    """An inactive proctor deleted for good, with their calendar and their link emails. Superusers only (18 Nov).
    Never one who was ever asked on a request: a request's history of who was asked, and what they answered, stays
    (Xavier, 16 Nov) — they stay deactivated. Delete the request first if it was only a test."""
    proctor = get_object_or_404(Proctor, pk=pk)
    if proctor.is_active:
        messages.error(request, f"{proctor.name} is active - deactivate them first, then delete.")
        return _back(request, "proctors")
    on = list(ProctorshipRequest.objects.filter(Q(offers__proctor=proctor) | Q(follow_ups__proctor=proctor))
              .distinct().order_by("pk"))
    if on:
        refs = ", ".join(r.reference for r in on[:8]) + (f" and {len(on) - 8} more" if len(on) > 8 else "")
        messages.error(request, f"{proctor.name} can't be deleted: they were asked on {refs}, and a request keeps the "
                                f"history of who was asked. They stay deactivated. If those were only tests, delete "
                                f"the requests first.")
        return _back(request, "proctors")
    name, days = proctor.name, proctor.availability.count()
    proctor.delete()
    logger.warning("Proctorship proctor %s (%s) deleted for good by %s", name, pk, request.user.get_username())
    messages.success(request, f"{name} deleted for good"
                     + (f", with {days} day{'s' if days != 1 else ''} of their calendar" if days else "") + ".")
    return _back(request, "proctors")


@team_only
@require_POST
def proctor_regenerate(request, pk):
    proctor = get_object_or_404(Proctor, pk=pk)
    proctor.regenerate_token()
    note = "The old link no longer works."
    if request.POST.get("email") == "1" and proctor.is_active:
        sent, failed = emails.send_links([proctor], sent_by=request.user, request=request, regenerated=True)
        if sent:
            test = emails.test_recipient_text()
            note += f" New link emailed (test inbox: {test})." if test \
                else " New link emailed."
        else:
            note += f" Emailing it failed: {failed[0][1]}"
    messages.success(request, f"New link for {proctor.name}. {note}")
    return _back(request, "proctors")


# More proctors than this at once are emailed in the background: each first link carries the tutorial video (19 Nov),
# so sending all 60 takes minutes — too long for one page load, and a long view holds up everyone else's.
SEND_IN_BACKGROUND_OVER = 10


def _send_links_in_background(proctor_ids, user, base):
    """On the Celery worker when one answers, else a thread here (core/background.py)."""
    from core.background import dispatch

    from .tasks import send_links_task

    dispatch(send_links_task, list(proctor_ids), getattr(user, "pk", None), base)


@team_only
@require_POST
def proctor_email(request):
    ids = [int(i) for i in request.POST.getlist("ids") if i.isdigit()]
    proctors = list(Proctor.objects.filter(pk__in=ids, is_active=True).order_by("name"))
    if not proctors:
        messages.error(request, "Select at least one active proctor to email.")
        return _back(request, "proctors")
    test = emails.test_recipient_text()
    where = f" — to the test inbox {test}" if test else ""
    if len(proctors) > SEND_IN_BACKGROUND_OVER:
        _send_links_in_background([p.pk for p in proctors], request.user, emails.link_base(request))
        messages.success(request, f"Sending the link to {len(proctors)} proctors in the background{where}. It takes a "
                                  f"few minutes: reload this tab to see each one's status, and any that failed under "
                                  f"Email history.")
        return _back(request, "proctors")
    sent, failed = emails.send_links(proctors, sent_by=request.user, request=request)
    if sent:
        names = sent[0].name if len(sent) == 1 else f"{len(sent)} proctors"
        messages.success(request, f"Link emailed for {names}{where}.")
    if failed:
        messages.error(request, f"{len(failed)} email(s) failed: " + "; ".join(f"{p.name}: {e}" for p, e in failed[:5]))
    return _back(request, "proctors")


@team_only
@require_POST
def proctor_import(request):
    upload = request.FILES.get("file")
    if upload is None:
        messages.error(request, "Choose an .xlsx or .csv file to upload.")
        return _back(request, "proctors")
    try:
        result = sheets.import_proctors(upload, user=request.user)
    except Exception as exc:  # unreadable workbook, no header row
        messages.error(request, f"Could not read {upload.name}: {exc}")
        return _back(request, "proctors")
    messages.success(request, f"{upload.name}: {result['created']} added, {result['updated']} updated.")
    if result["unknown_contacts"]:
        names = result["unknown_contacts"]
        messages.info(request, f"{len(names)} Meril point(s) of contact aren't on the Meril team yet, so they're kept "
                               f"as written and get the confirmation email once Masters → Meril team has them with "
                               f"an email: " + ", ".join(names[:15]) + (f" and {len(names) - 15} more" if len(names) > 15 else "") + ".")
    if result["skipped"]:
        messages.warning(request, f"{len(result['skipped'])} row(s) skipped — "
                         + "; ".join(f"row {n}: {why}" for n, why in result["skipped"][:8]))
    return _back(request, "proctors")


@team_only
@require_GET
def proctor_template(request):
    response = HttpResponse(sheets.template(),
                            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="proctor_list_template.xlsx"'
    return response


@team_only
@require_GET
def proctor_emails(request, pk):
    """The link emails of one proctor, for the history popover."""
    proctor = get_object_or_404(Proctor, pk=pk)
    return render(request, "proctorship/_email_log.html",
                  {"proctor": proctor, "log": LinkEmail.objects.filter(proctor=proctor).select_related("sent_by")[:30],
                   "contacts": can_see_contacts(request.user)})


# ── Availability export ───────────────────────────────────────────────────────
@team_only  # names and statuses: not for requesters (Vishesh's review)
@require_GET
def export(request):
    today = timezone.localdate()
    start, end, _ = _range(request, today)
    proctors, _, _ = _filtered_proctors(request)
    data = av.grid(start, end, proctors, weekdays_only=request.GET.get("weekdays") == "1")
    show = request.GET.get("show", "")
    if show in av.BUCKET_LABELS:
        data["rows"] = [r for r in data["rows"] if r["bucket"] == show]
    response = HttpResponse(sheets.export_grid(data, start, end, contacts=can_see_contacts(request.user)),
                            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="proctor_availability_{start:%Y%m%d}_{end:%Y%m%d}.xlsx"'
    return response


# ── Holidays ──────────────────────────────────────────────────────────────────
@team_only
@require_POST
def holiday_save(request):
    instance = get_object_or_404(Holiday, pk=request.POST["id"]) if request.POST.get("id") else None
    form = HolidayForm(request.POST, instance=instance)
    if not form.is_valid():
        messages.error(request, f"Holiday not saved — {_form_errors(form)}")
        return _back(request, "holidays")
    holiday = form.save(commit=False)
    if instance is None:
        holiday.source = "manual"
    holiday.save()
    messages.success(request, f"{holiday.name} ({holiday.date:%d %b %Y}, {holiday.country_name}) saved.")
    return _back(request, "holidays")


@team_only
@require_POST
def holiday_toggle(request, pk):
    holiday = get_object_or_404(Holiday, pk=pk)
    holiday.is_active = not holiday.is_active
    holiday.save(update_fields=["is_active"])
    messages.success(request, f"{holiday.name} {'shown' if holiday.is_active else 'hidden'} on calendars.")
    return _back(request, "holidays")


@team_only
@require_POST
def holiday_delete(request, pk):
    holiday = get_object_or_404(Holiday, pk=pk)
    holiday.delete()
    messages.success(request, f"{holiday.name} deleted.")
    return _back(request, "holidays")


@team_only
@require_POST
def holiday_reload(request):
    """Fetch a year's public holidays again: adds missing ones, renames auto-filled ones."""
    try:
        year = int(request.POST.get("year", ""))
    except ValueError:
        year = timezone.localdate().year
    code = request.POST.get("country", "")
    codes = [code] if code in countries.codes() else countries.codes()
    added = sum(holiday_loader.load(c, year, refresh=True) for c in codes)
    where = countries.name(code) if code in countries.codes() else "every country"
    messages.success(request, f"Public holidays {year} reloaded for {where}: {added} added.")
    return _back(request, "holidays")


# ── Congresses ────────────────────────────────────────────────────────────────
@team_only
@require_POST
def congress_save(request):
    instance = get_object_or_404(Congress, pk=request.POST["id"]) if request.POST.get("id") else None
    form = CongressForm(request.POST, instance=instance)
    if not form.is_valid():
        messages.error(request, f"Congress not saved — {_form_errors(form)}")
        return _back(request, "congresses")
    congress = form.save()
    messages.success(request, f"{congress.name} saved.")
    return _back(request, "congresses")


# ── Holidays and congresses from Excel ────────────────────────────────────────
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _upload(request):
    """The file posted, or None with the reason shown."""
    upload = request.FILES.get("file")
    if upload is None:
        messages.error(request, "Choose an .xlsx or .csv file to upload.")
    return upload


def _skipped(request, skipped):
    if skipped:
        messages.warning(request, f"{len(skipped)} row(s) skipped — "
                         + "; ".join(f"row {n}: {why}" for n, why in skipped[:8])
                         + (f"; and {len(skipped) - 8} more" if len(skipped) > 8 else ""))


@team_only
@require_POST
def holiday_import(request):
    upload = _upload(request)
    if upload is None:
        return _back(request, "holidays")
    try:
        result = sheets.import_holidays(upload)
    except Exception as exc:  # unreadable file, no header row
        messages.error(request, f"Could not read {upload.name}: {exc}")
        return _back(request, "holidays")
    done = f"{upload.name}: {result['created']} added, {result['updated']} renamed"
    if result["unchanged"]:
        done += f", {result['unchanged']} already there"
    messages.success(request, done + ".")
    _skipped(request, result["skipped"])
    return _back(request, "holidays")


@team_only
@require_GET
def holiday_template(request):
    response = HttpResponse(sheets.holiday_template(), content_type=XLSX)
    response["Content-Disposition"] = 'attachment; filename="holidays_template.xlsx"'
    return response


@team_only
@require_POST
def congress_import(request):
    upload = _upload(request)
    if upload is None:
        return _back(request, "congresses")
    try:
        result = sheets.import_congresses(upload, update=request.POST.get("update") == "on")
    except Exception as exc:  # unreadable file, no header row
        messages.error(request, f"Could not read {upload.name}: {exc}")
        return _back(request, "congresses")
    messages.success(request, f"{upload.name}: {len(result['added'])} added, {len(result['updated'])} updated.")
    if result["kept"]:
        messages.info(request, f"{len(result['kept'])} already on the list with other dates, kept as they are "
                               f"(tick “Update the dates” to change them): " + "; ".join(result["kept"][:5]))
    if result["waiting"]:
        messages.info(request, f"No dates yet, so not added: {', '.join(result['waiting'][:8])}.")
    _skipped(request, result["skipped"])
    return _back(request, "congresses")


@team_only
@require_GET
def congress_template(request):
    response = HttpResponse(sheets.congress_template(), content_type=XLSX)
    response["Content-Disposition"] = 'attachment; filename="congresses_template.xlsx"'
    return response


@team_only
@require_POST
def congress_delete(request, pk):
    congress = get_object_or_404(Congress, pk=pk)
    congress.delete()
    messages.success(request, f"{congress.name} deleted.")
    return _back(request, "congresses")
