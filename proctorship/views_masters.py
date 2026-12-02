"""The Masters tab: every list and setting the admin keeps for proctorship, one master at a time.

Lists (models.ListItem): the request form's — countries, Myval series, valve types,
pathologies, procedures, prior valves, access routes, complexity — and a proctor's
expertise and programme roles. Then the proctor countries, the Meril team, the
hospitals, the request settings, and — for admins only — People and roles. Every change is a POST that comes back to the
master it was made on; masters.py clears its cache so the next page shows it.

Proctors, holidays and congresses keep their own tabs.
"""

import json
from collections import Counter

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.models import Group, User
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from . import emails, followups, masters, pending, sheets
from .access import GROUPS, ROLE_LABELS, is_admin, proctorship_admin_only, role, team_only
from .forms import HospitalForm, ListItemForm, MerilContactForm, ProctorCountryForm, RequestSettingsForm
from .models import Congress, Holiday, Hospital, ListItem, MerilContact, Proctor, ProctorCountry, RequestSettings

LIST_KINDS = dict(ListItem.KINDS)
NAV = [
    ("To approve", ["pending"]),
    ("Request form", ["country", "series", "valve", "pathology", "procedure", "prior_valve", "access", "complexity"]),
    ("Proctors", ["skill", "role", "countries"]),
    ("People and places", ["team", "hospitals"]),
    ("Settings", ["settings"]),
]
ADMIN_NAV = ("Access", ["people"])  # admins only
TITLES = {**LIST_KINDS, "countries": "Proctor countries", "team": "Meril team", "hospitals": "Hospitals",
          "settings": "Request settings", "people": "People and roles", "pending": "Waiting for approval"}
HELP = {
    "pending": "Hospitals, Meril people and list answers typed on a request with “Other”. The request used them "
               "straight away; they join the request form's lists only once approved here. A likely duplicate is "
               "flagged — merge it into the one on the list, and the requests that typed it name that one instead.",
    "country": "The countries offered for the hospital on the request form. Any other can be typed on the form; it joins this list once the request is sent.",
    "series": "Chosen on the request form, and ticked on a proctor as their experience. A request asks for proctors who know its series.",
    "valve": "The valve type of each case. “Proctor needs” is the expertise a proctor should have for it — the request form's proctor list shows who has it.",
    "pathology": "Kept per valve type. One that asks to describe it opens a box on the form.",
    "procedure": "A native procedure has no prior valve; a valve-in-valve one asks for the failing prosthesis.",
    "prior_valve": "Asked for when a case's procedure isn't native.",
    "access": "A route typed on the form that isn't here counts as an alternative access until you set what it needs.",
    "complexity": "A standard case needs no reason; any other asks why it isn't standard, and a sizing tag asks for the annulus.",
    "skill": "The expertise ticked on a proctor, and the Yes / No columns of the proctor sheet. The request form's answers point to these.",
    "role": "Ticked on a proctor, and their Yes / No columns on the proctor sheet.",
    "countries": "Where proctors can be based. The code decides their public holidays; the time zone is how they read their reply-by time.",
    "team": "Meril points of contact and clinical specialists. The request form suggests them and fills in their email.",
    "hospitals": "Sites requests come from. Picking one on the request form fills in its city and country.",
    "settings": "How requests behave: how long a proctor has to answer, when the feedback forms go out after the visit, "
                "test mode, and who else is told.",
    "people": "Who may use Proctorship, and what they may do. Admin: everything, including deciding any request, "
              "the proctors' emails and phone numbers, and giving roles. Team: everything but deciding a request "
              "they sent themselves, and the proctors' contacts. Requester: the calendar, Who's available and the "
              "proctor list to look at, sending requests and following their own.",
}
# "Add a …" — one entry of each list.
ITEM_LABELS = {"country": "country", "series": "series", "valve": "valve type", "pathology": "pathology",
               "procedure": "procedure", "prior_valve": "prior valve", "access": "access route",
               "complexity": "complexity tag", "skill": "expertise", "role": "programme role"}
MODELS = {
    "item": (ListItem, ListItemForm),
    "country": (ProctorCountry, ProctorCountryForm),
    "contact": (MerilContact, MerilContactForm),
    "hospital": (Hospital, HospitalForm),
}


def _master_of(model, obj=None):
    """Which master a saved object belongs to — where to come back to."""
    if model == "item":
        return obj.kind if obj is not None else "valve"
    return {"country": "countries", "contact": "team", "hospital": "hospitals"}[model]


def _back(request, master, valve=""):
    target = request.POST.get("next", "")
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()},
                                                  require_https=request.is_secure()):
        return redirect(target)
    return redirect(f"{reverse('proctorship:dashboard')}?tab=masters&m={master}" + (f"&valve={valve}" if valve else ""))


def _errors(form):
    return "; ".join(" ".join(errs) for errs in form.errors.values())


# ── The tab ──────────────────────────────────────────────────────────────────
def tab(request, today):
    admin = is_admin(request.user)
    m = request.GET.get("m", "country")
    if m not in TITLES or (m == "people" and not admin):
        m = "country"
    counts = Counter(ListItem.objects.values_list("kind", flat=True))
    counts.update({"countries": ProctorCountry.objects.count(), "team": MerilContact.objects.count(),
                   "hospitals": Hospital.objects.count(), "pending": pending.count()})
    people = _people() if admin else []
    counts["people"] = len(people)
    context = {
        "m": m,
        "title": TITLES[m],
        "help": HELP[m],
        "masters_nav": [(group, [{"key": key, "label": TITLES[key], "count": counts.get(key, "")} for key in keys])
                for group, keys in NAV + ([ADMIN_NAV] if admin else [])],
    }
    if m in LIST_KINDS:
        context.update(_list_context(request, m))
    elif m == "pending":
        context["rows"] = pending.rows()
    elif m == "countries":
        used = Counter(Proctor.objects.values_list("country", flat=True))
        rows = list(ProctorCountry.objects.order_by("name"))
        for c in rows:
            c.used = used.get(c.code, 0)
            c.record = json.dumps({"id": c.pk, "code": c.code, "name": c.name, "aliases": c.aliases,
                                   "timezone": c.timezone, "active": c.active})
        context["rows"] = rows
        context["zones"] = sorted(_zones())
    elif m == "team":
        rows = list(MerilContact.objects.select_related("created_by").order_by("name"))
        for c in rows:
            c.record = json.dumps({"id": c.pk, "name": c.name, "email": c.email, "phone": c.phone,
                                   "is_poc": c.is_poc, "is_cs": c.is_cs, "is_country_manager": c.is_country_manager,
                                   "covers": c.covers, "active": c.active})
        context["rows"] = rows
    elif m == "people":
        have = {u.pk for u in people}
        context["rows"] = people
        context["role_choices"] = list(ROLE_LABELS.items())
        context["others"] = (User.objects.filter(is_active=True, is_superuser=False).exclude(pk__in=have)
                             .order_by("first_name", "last_name", "username"))
    elif m == "hospitals":
        rows = list(Hospital.objects.select_related("created_by").order_by("name", "city"))
        for h in rows:
            # The country as the dropdown names it; one typed in before ("Belg") opens blank, to be chosen.
            h.record = json.dumps({"id": h.pk, "name": h.name, "city": h.city,
                                   "country": masters.country(h.country, keep=h.country), "active": h.active})
        context["rows"] = rows
        # The Countries list, and a hidden country a hospital still has, so editing it doesn't lose it.
        used = {masters.country(h.country, keep=h.country) for h in rows} - {""}
        context["country_names"] = [i.name for i in masters.items("country", active_only=False)
                                    if i.active or i.name in used]
    else:
        context["settings_form"] = RequestSettingsForm(instance=RequestSettings.get())
        context["env_test_recipients"] = ", ".join(emails.env_test_recipients())
        context["test_blocked"] = emails.test_blocked()
        context["env_proctor_sender"] = emails.env_proctor_sender()
        context["default_sender"] = settings.DEFAULT_FROM_EMAIL
    return context


# ── People and roles (admins only) ────────────────────────────────────────────
def _people():
    """Every active user holding a Proctorship group, highest role first, then by name.

    Superusers are admins here without a group (access.role), but they are platform accounts, not
    Proctorship people, so one is listed only if they also hold a group.
    """
    users = User.objects.filter(is_active=True, groups__name__in=GROUPS.values()).distinct()
    order = list(GROUPS)
    rows = []
    for user in users:
        user.role = role(user)
        user.role_label = ROLE_LABELS[user.role]
        user.display = user.get_full_name() or user.username
        rows.append(user)
    return sorted(rows, key=lambda u: (order.index(u.role), u.display.casefold()))


def _find_user(text):
    """A NexGen user by their username or email; (user, problem)."""
    text = (text or "").strip()
    if not text:
        return None, "Choose someone first."
    found = list(User.objects.filter(is_active=True).filter(Q(username__iexact=text) | Q(email__iexact=text))[:2])
    if len(found) > 1:
        return None, f"More than one account has “{text}” — use their username."
    if not found:
        return None, f"No NexGen account matches “{text}”. They need to sign in to NexGen once first."
    return found[0], ""


@proctorship_admin_only
@require_POST
def people_save(request):
    """Give someone a role — their Proctorship group — or take it away (role empty)."""
    user, problem = _find_user(request.POST.get("user"))
    wanted = request.POST.get("role", "")
    if not problem and wanted and wanted not in GROUPS:
        problem = "Choose Admin, Team or Requester."
    if not problem and user.pk == request.user.pk:
        problem = "You can't change your own role — ask another admin."
    if not problem and user.is_superuser:
        problem = f"{user.get_full_name() or user.username} is a superuser, so always an admin."
    if problem:
        messages.error(request, problem)
        return _back(request, "people")
    user.groups.remove(*Group.objects.filter(name__in=GROUPS.values()))
    name = user.get_full_name() or user.username
    if wanted:
        group, _ = Group.objects.get_or_create(name=GROUPS[wanted])
        user.groups.add(group)
        now = {"admin": "an admin", "team": "on the team", "requester": "a requester"}[wanted]
        messages.success(request, f"{name} is now {now} in Proctorship.")
    else:
        messages.success(request, f"{name} no longer has a Proctorship role.")
    return _back(request, "people")


def _zones():
    from zoneinfo import available_timezones

    return {z for z in available_timezones() if "/" in z and not z.startswith(("Etc/", "SystemV/", "US/"))}


def _list_context(request, kind):
    rows = ListItem.objects.filter(kind=kind).select_related("skill", "created_by")
    valves, valve = [], ""
    if kind == ListItem.PATHOLOGY:
        valves = list(ListItem.objects.filter(kind=ListItem.VALVE).order_by("order", "name").values_list("name", flat=True))
        valves += sorted(set(rows.values_list("parent", flat=True)) - set(valves))
        valve = request.GET.get("valve") if request.GET.get("valve") in valves else (valves[0] if valves else "")
        rows = rows.filter(parent=valve)
    rows = list(rows.order_by("order", "name"))
    used = Counter()
    if kind in ListItem.CODED_KINDS:
        field = {"series": "series", "skill": "expertise", "role": "roles"}[kind]
        for codes in Proctor.objects.values_list(field, flat=True):
            used.update(codes or [])
    behaviours = dict(ListItem.BEHAVIOURS)
    for item in rows:
        item.used = used.get(item.code, 0)
        item.behaviour_label = behaviours.get(item.behaviour, "") if item.behaviour else ""
        item.record = json.dumps({"id": item.pk, "name": item.name, "code": item.code, "parent": item.parent,
                                  "skill": item.skill_id or "", "behaviour": item.behaviour,
                                  "aliases": item.aliases, "active": item.active})
    return {
        "rows": rows,
        "kind": kind,
        "valves": valves,
        "valve": valve,
        "has_skill": kind in ListItem.CASE_KINDS,
        "has_behaviour": kind in ListItem.KIND_BEHAVIOURS,
        "has_code": kind in ListItem.CODED_KINDS,
        "skills": ListItem.objects.filter(kind=ListItem.SKILL).order_by("order", "name"),
        "behaviour_choices": [(k, t) for k, t in ListItem.BEHAVIOURS if k in ListItem.KIND_BEHAVIOURS.get(kind, ())],
        "item_label": ITEM_LABELS[kind],
    }


# ── Changes ──────────────────────────────────────────────────────────────────
@team_only
@require_POST
def save(request, model):
    if model not in MODELS:
        return redirect(f"{reverse('proctorship:dashboard')}?tab=masters")
    Model, Form = MODELS[model]
    instance = get_object_or_404(Model, pk=request.POST["id"]) if request.POST.get("id", "").isdigit() else None
    kwargs = {"kind": instance.kind if instance else request.POST.get("kind", "")} if model == "item" else {}
    if model == "item" and kwargs["kind"] not in LIST_KINDS:
        messages.error(request, "Unknown list.")
        return _back(request, "valve")
    form = Form(request.POST, instance=instance, **kwargs)
    master = kwargs.get("kind") or _master_of(model)
    if not form.is_valid():
        messages.error(request, f"Not saved — {_errors(form)}")
        return _back(request, master, request.POST.get("parent", ""))
    obj = form.save(user=request.user) if model == "item" else form.save(commit=False)
    if model != "item":
        if instance is None and hasattr(obj, "source"):
            obj.source, obj.created_by = "admin", request.user
        obj.save()
    messages.success(request, f"{obj.name if hasattr(obj, 'name') else obj} {'saved' if instance else 'added'}.")
    return _back(request, master, getattr(obj, "parent", ""))


@team_only
@require_POST
def toggle(request, model, pk):
    if model not in MODELS:
        raise Http404
    Model, _ = MODELS[model]
    obj = get_object_or_404(Model, pk=pk)
    obj.active = not obj.active
    if obj.active and getattr(obj, "needs_approval", False):  # shown again: approved
        obj.needs_approval = False
        obj.save(update_fields=["active", "needs_approval", "updated_at"])
    else:
        obj.save(update_fields=["active", "updated_at"])
    shown = "shown again" if obj.active else "hidden — it isn't offered any more, and what used it keeps it"
    messages.success(request, f"{obj.name} {shown}.")
    return _back(request, _master_of(model, obj), getattr(obj, "parent", ""))


@team_only
@require_POST
def delete(request, model, pk):
    if model not in MODELS:
        raise Http404
    Model, _ = MODELS[model]
    obj = get_object_or_404(Model, pk=pk)
    master = _master_of(model, obj)
    blocker = _in_use(model, obj)
    if blocker:
        messages.error(request, f"{obj.name} can't be deleted: {blocker}. Hide it instead.")
        return _back(request, master, getattr(obj, "parent", ""))
    name = obj.name
    obj.delete()
    messages.success(request, f"{name} deleted.")
    return _back(request, master, getattr(obj, "parent", ""))


def _in_use(model, obj):
    """Why something can't be deleted, or "" — what is stored by code must not be left pointing nowhere."""
    if model == "item" and obj.kind in ListItem.CODED_KINDS:
        field = {"series": "series", "skill": "expertise", "role": "roles"}[obj.kind]
        n = sum(obj.code in (codes or []) for codes in Proctor.objects.values_list(field, flat=True))
        if n:
            return f"{n} proctor{'s have' if n != 1 else ' has'} it"
        if obj.kind == ListItem.SKILL and ListItem.objects.filter(skill=obj).exists():
            return "request form answers point to it"
    if model == "item" and obj.kind == ListItem.VALVE and ListItem.objects.filter(
            kind=ListItem.PATHOLOGY, parent=obj.name).exists():
        return "it has pathologies"
    if model == "country":
        n = (Proctor.objects.filter(country=obj.code).count() + Holiday.objects.filter(country=obj.code).count()
             + Congress.objects.filter(country=obj.code).count())
        if n:
            return f"{n} proctor{'s' if n != 1 else ''}, holidays or congresses use it"
    return ""


@team_only
@require_POST
def move(request, pk, direction):
    """Move a list entry up or down — the order the form shows it in."""
    item = get_object_or_404(ListItem, pk=pk)
    siblings = list(ListItem.objects.filter(kind=item.kind, parent=item.parent).order_by("order", "name"))
    i = next(n for n, s in enumerate(siblings) if s.pk == item.pk)
    j = i - 1 if direction == "up" else i + 1
    if 0 <= j < len(siblings):
        siblings[i], siblings[j] = siblings[j], siblings[i]
        for n, sibling in enumerate(siblings, start=1):
            if sibling.order != n * 10:
                ListItem.objects.filter(pk=sibling.pk).update(order=n * 10)
        from . import masters

        masters.clear()
    return _back(request, item.kind, item.parent)


@team_only
@require_POST
def save_settings(request):
    current = RequestSettings.get()
    timing = (current.follow_up_days_after, current.follow_up_send_time)
    form = RequestSettingsForm(request.POST, instance=current)
    if not form.is_valid():
        messages.error(request, f"Settings not saved — {_errors(form)}")
        return _back(request, "settings")
    settings_ = form.save(commit=False)
    settings_.updated_by = request.user
    settings_.save()
    if (settings_.follow_up_days_after, settings_.follow_up_send_time) != timing:
        followups.reschedule(settings_)  # the visits not followed up yet move to the new time
    mode = (f"Test mode is on: every proctorship email goes to {emails.test_recipient_text()}."
            if settings_.test_mode else "Test mode is off: everyone gets their emails themselves.")
    messages.success(request, f"Request settings saved. {mode} Proctors' emails come from {emails.proctor_sender()}.")
    return _back(request, "settings")


# ── Waiting for approval: what requests typed in (pending.py) ────────────────
@team_only
@require_POST
def pending_decide(request, kind, pk):
    action = request.POST.get("action", "")
    try:
        if action == "approve":
            entry = pending.approve(kind, pk)
            messages.success(request, f"{entry.name} approved — the request form offers it from now on.")
        elif action == "merge":
            entry = pending.merge(kind, pk, request.POST.get("into"))
            messages.success(request, f"Merged into {entry.name}: the requests that typed it name {entry.name} now.")
        elif action == "remove":
            entry = pending.remove(kind, pk)
            messages.success(request, f"{entry.name} removed — the requests that typed it keep it as typed.")
        else:
            raise ValueError("Unknown action.")
    except ValueError as exc:
        messages.error(request, str(exc))
    return _back(request, "pending")


# ── Hospitals and the Meril team from Excel (sheets.import_hospitals / import_team) ─────────
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
UPLOADS = {"hospitals": (sheets.import_hospitals, sheets.hospital_template, "hospitals_template.xlsx"),
           "team": (sheets.import_team, sheets.team_template, "meril_team_template.xlsx")}


@team_only
@require_POST
def upload(request, master):
    if master not in UPLOADS:
        raise Http404
    file = request.FILES.get("file")
    if file is None:
        messages.error(request, "Choose an .xlsx or .csv file to upload.")
        return _back(request, master)
    try:
        result = UPLOADS[master][0](file)
    except Exception as exc:  # unreadable file, no header row
        messages.error(request, f"Could not read {file.name}: {exc}")
        return _back(request, master)
    done = ", ".join(f"{n} {what}" for what, n in result.items() if what != "skipped" and n)
    messages.success(request, f"{file.name}: {done or 'nothing new'}.")
    skipped = result["skipped"]
    if skipped:
        messages.warning(request, f"{len(skipped)} row(s) skipped — "
                         + "; ".join(f"row {n}: {why}" for n, why in skipped[:8]))
    return _back(request, master)


@team_only
@require_GET
def template(request, master):
    if master not in UPLOADS:
        raise Http404
    response = HttpResponse(UPLOADS[master][1](), content_type=XLSX)
    response["Content-Disposition"] = f'attachment; filename="{UPLOADS[master][2]}"'
    return response
