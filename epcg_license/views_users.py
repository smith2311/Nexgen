"""EPCG User Master — who sits in the Import Department and the GST Team.

Only those two roles are managed here, because only they are chosen by an
administrator. The rest assign themselves (see roles.py):

  * Production — everyone who holds no other department role.
  * HOD / Purchase — whoever Production names on a request.
  * Admin — the EPCG-Admin group, a platform decision kept in Django admin.

A role is still the Django group roles.ROLE_GROUPS names, so this screen adds
and removes group membership and nothing else reads it differently: Purchase's
Import / GST picker (services.assignees) and every permission check see a
change at once. Each change is written to Django's admin history (LogEntry)
against the user, since EPCGAuditEvent belongs to a request.
"""
import json

from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_http_methods

from ui.decorators import uses_components

from . import roles
from .models import EPCGRequest

# The roles this screen assigns, in the order they are shown.
MANAGED_ROLES = (roles.ROLE_IMPORT, roles.ROLE_GST)
# Requests still in flight: an assignee leaving the team strands these.
CLOSED_STAGES = (EPCGRequest.STAGE_COMPLETED, EPCGRequest.STAGE_REJECTED)
SEARCH_LIMIT = 20


def _name(user):
    return (user.get_full_name() or user.username).strip()


def _open_work(user, role):
    """Open requests this user is the named `role` assignee on."""
    named = Q(**{f"{role}_assignee": user})
    if user.email:
        named |= Q(**{f"{role}_assignee_email__iexact": user.email})
    return (EPCGRequest.objects.filter(named)
            .exclude(stage__in=CLOSED_STAGES).count())


def _payload(user, held=None):
    if held is None:
        names = set(user.groups.values_list("name", flat=True))
        held = [r for r in MANAGED_ROLES if roles.ROLE_GROUPS[r] in names]
    return {
        "id": user.pk,
        "name": _name(user),
        "email": user.email,
        "username": user.username,
        "is_active": user.is_active,
        "roles": held,
        "open_work": {r: _open_work(user, r) for r in held},
        "last_login": user.last_login.isoformat() if user.last_login else None,
    }


def _groups():
    """The managed roles' groups, created on first use so a fresh database
    does not need a fixture before the screen works."""
    return {role: Group.objects.get_or_create(name=roles.ROLE_GROUPS[role])[0]
            for role in MANAGED_ROLES}


# ── page ─────────────────────────────────────────────────────────────────────

@roles.epcg_require_role(roles.ROLE_ADMIN)
@uses_components("data_table", "modal", "master_page", "user_master")
def user_master(request):
    return render(request, "epcg_license/user_master.html")


# ── API ──────────────────────────────────────────────────────────────────────

@require_GET
@roles.epcg_api_require_role(roles.ROLE_ADMIN)
def user_list_api(request):
    """Everyone holding Import or GST, with the roles they hold."""
    groups = _groups()
    members = {}
    for role, group in groups.items():
        for user in group.user_set.all():
            members.setdefault(user.pk, (user, []))[1].append(role)
    data = sorted((_payload(user, held) for user, held in members.values()),
                  key=lambda d: d["name"].lower())
    return JsonResponse({
        "success": True, "data": data,
        "stats": {
            "total": len(data),
            **{role: sum(1 for d in data if role in d["roles"])
               for role in MANAGED_ROLES},
        },
    })


@require_GET
@roles.epcg_api_require_role(roles.ROLE_ADMIN)
def user_search_api(request):
    """Active platform users to add. Every account comes from a Zoho sign-in,
    so someone who has never signed in cannot be added yet."""
    term = (request.GET.get("q") or "").strip()
    qs = get_user_model().objects.filter(is_active=True).exclude(email="")
    if term:
        qs = qs.filter(Q(first_name__icontains=term)
                       | Q(last_name__icontains=term)
                       | Q(username__icontains=term)
                       | Q(email__icontains=term))
    users = qs.order_by("first_name", "username")[:SEARCH_LIMIT]
    return JsonResponse({"success": True,
                         "data": [_payload(u) for u in users]})


def _wanted_roles(request):
    """The roles posted, or None if the body is unusable."""
    try:
        body = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return None, None
    wanted = body.get("roles")
    if not isinstance(wanted, list) or any(r not in MANAGED_ROLES
                                           for r in wanted):
        return body, None
    return body, list(dict.fromkeys(wanted))


def _set_roles(actor, user, wanted):
    """Make `user`'s Import / GST membership exactly `wanted`; log the change."""
    groups = _groups()
    before = {r for r, g in groups.items()
              if user.groups.filter(pk=g.pk).exists()}
    added, removed = set(wanted) - before, before - set(wanted)
    with transaction.atomic():
        for role in added:
            user.groups.add(groups[role])
        for role in removed:
            user.groups.remove(groups[role])
        if added or removed:
            parts = ([f"added to {roles.ROLE_LABELS[r]}" for r in sorted(added)]
                     + [f"removed from {roles.ROLE_LABELS[r]}"
                        for r in sorted(removed)])
            LogEntry.objects.log_actions(
                user_id=actor.pk,
                queryset=get_user_model().objects.filter(pk=user.pk),
                action_flag=CHANGE,
                change_message=f"EPCG User Master: {', '.join(parts)}.",
                single_object=True)
    return added, removed


def _stranded(user, removed):
    """A note for each removed role the user still has open requests in."""
    notes = []
    for role in sorted(removed):
        count = _open_work(user, role)
        if count:
            notes.append(f"{_name(user)} is still the {roles.ROLE_LABELS[role]}"
                         f" assignee on {count} open request"
                         f"{'' if count == 1 else 's'}; Purchase must "
                         "reassign them.")
    return notes


@require_http_methods(["POST"])
@roles.epcg_api_require_role(roles.ROLE_ADMIN)
def user_assign_api(request):
    """Add a platform user to Import and/or GST (or change their roles)."""
    body, wanted = _wanted_roles(request)
    if body is None:
        return JsonResponse({"success": False, "message": "Invalid JSON"},
                            status=400)
    if not wanted:
        return JsonResponse({"success": False,
                             "message": "Pick Import Department, GST Team or "
                                        "both.",
                             "errors": {"roles": ["Pick at least one role"]}},
                            status=400)
    user = (get_user_model().objects.filter(pk=body.get("user_id"))
            .exclude(email="").first()
            if str(body.get("user_id") or "").isdigit() else None)
    if user is None or not user.is_active:
        return JsonResponse({"success": False,
                             "message": "Pick an active user from the list.",
                             "errors": {"user": ["Pick a user"]}}, status=400)
    _set_roles(request.user, user, wanted)
    return JsonResponse({"success": True,
                         "message": f"{_name(user)} saved.",
                         "data": _payload(user)})


@require_http_methods(["PUT", "DELETE"])
@roles.epcg_api_require_role(roles.ROLE_ADMIN)
def user_roles_api(request, pk):
    """PUT changes a member's roles; DELETE takes them off both teams."""
    user = get_user_model().objects.filter(pk=pk).first()
    if user is None:
        return JsonResponse({"success": False, "message": "User not found"},
                            status=404)
    if request.method == "DELETE":
        wanted = []
    else:
        body, wanted = _wanted_roles(request)
        if body is None or wanted is None:
            return JsonResponse({"success": False, "message": "Invalid roles"},
                                status=400)
        if not wanted:
            return JsonResponse({
                "success": False,
                "message": "Pick at least one role, or use Remove.",
                "errors": {"roles": ["Pick at least one role"]}}, status=400)
    _added, removed = _set_roles(request.user, user, wanted)
    return JsonResponse({
        "success": True,
        "message": (f"{_name(user)} removed from EPCG roles." if not wanted
                    else f"{_name(user)} updated."),
        "warnings": _stranded(user, removed),
        "data": _payload(user),
    })
