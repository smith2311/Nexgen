"""Subsidiary Logistics Cost — User Master.

Who can open the module, and who administers it. A role is the Django group
the rest of the module already checks (roles.sub_role), so a change here takes
effect on the user's next request with nothing else to update:

  * Admin  — Sub-Manager: upload, edit and remove records, manage users.
  * Viewer — Sub-Member: dashboard and records, read only.

A superuser is always an Admin whatever their groups say, so they are listed
but cannot be changed here. Each change is written to Django's admin history
(LogEntry) against the user.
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

from .roles import (MANAGER_GROUP, MEMBER_GROUP, forget_role,
                    sub_require_manager)

ROLE_ADMIN = "admin"
ROLE_VIEWER = "viewer"
# Role -> group, in the order the screen shows them.
ROLE_GROUPS = {ROLE_ADMIN: MANAGER_GROUP, ROLE_VIEWER: MEMBER_GROUP}
ROLE_LABELS = {ROLE_ADMIN: "Admin", ROLE_VIEWER: "Viewer"}
SEARCH_LIMIT = 20


def _name(user):
    return (user.get_full_name() or user.username).strip()


def _groups():
    """The role groups, created on first use so a fresh database needs no
    fixture before the screen works."""
    return {role: Group.objects.get_or_create(name=name)[0]
            for role, name in ROLE_GROUPS.items()}


def _role_of(user, names=None):
    if names is None:
        names = set(user.groups.values_list("name", flat=True))
    if user.is_superuser or ROLE_GROUPS[ROLE_ADMIN] in names:
        return ROLE_ADMIN
    if ROLE_GROUPS[ROLE_VIEWER] in names:
        return ROLE_VIEWER
    return None


def _payload(user, names=None):
    return {
        "id": user.pk,
        "name": _name(user),
        "email": user.email,
        "username": user.username,
        "is_active": user.is_active,
        "is_superuser": user.is_superuser,
        "role": _role_of(user, names),
        "last_login": user.last_login.isoformat() if user.last_login else None,
    }


# ── page ─────────────────────────────────────────────────────────────────────

@sub_require_manager
@uses_components("data_table", "modal", "master_page", "user_master")
def user_master(request):
    return render(request, "subsidiary_logistic/user_master.html", {
        "sub_role": "manager",
        "me": request.user.pk,
    })


# ── API ──────────────────────────────────────────────────────────────────────

@require_GET
@sub_require_manager
def user_list_api(request):
    """Everyone holding a module role, plus superusers (always Admin)."""
    groups = _groups()
    users = (get_user_model().objects
             .filter(Q(groups__in=groups.values()) | Q(is_superuser=True))
             .distinct().prefetch_related("groups"))
    data = sorted(
        (_payload(u, {g.name for g in u.groups.all()}) for u in users),
        key=lambda d: d["name"].lower())
    return JsonResponse({
        "success": True, "data": data,
        "stats": {
            "total": len(data),
            **{role: sum(1 for d in data if d["role"] == role)
               for role in ROLE_GROUPS},
        },
    })


@require_GET
@sub_require_manager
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


def _wanted_role(request):
    """(body, role); body is None when unusable, role None when invalid."""
    try:
        body = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return None, None
    role = body.get("role")
    return body, (role if role in ROLE_GROUPS else None)


def _set_role(actor, user, wanted):
    """Make `user` hold exactly `wanted` (or no role at all); log the change."""
    groups = _groups()
    before = _role_of(user)
    with transaction.atomic():
        for role, group in groups.items():
            if role == wanted:
                user.groups.add(group)
            else:
                user.groups.remove(group)
        forget_role(user)
        after = _role_of(user)
        if before != after:
            change = (f"set to {ROLE_LABELS[after]}" if after
                      else "removed from the module")
            LogEntry.objects.log_actions(
                user_id=actor.pk,
                queryset=get_user_model().objects.filter(pk=user.pk),
                action_flag=CHANGE,
                change_message=f"Subsidiary Logistics User Master: {change}.",
                single_object=True)


def _refuse_change(actor, user):
    """A reason this user's role may not be changed here, or None."""
    if user.is_superuser:
        return f"{_name(user)} is a superuser and is always an Admin."
    if user.pk == actor.pk:
        return ("You cannot change your own role. Ask another Admin, so the "
                "module is never left without one.")
    return None


@require_http_methods(["POST"])
@sub_require_manager
def user_assign_api(request):
    """Give a platform user a role (or change the one they hold)."""
    body, role = _wanted_role(request)
    if body is None:
        return JsonResponse({"success": False, "message": "Invalid JSON"},
                            status=400)
    if role is None:
        return JsonResponse({"success": False,
                             "message": "Pick Admin or Viewer.",
                             "errors": {"role": ["Pick a role"]}}, status=400)
    user = (get_user_model().objects.filter(pk=body.get("user_id"))
            .exclude(email="").first()
            if str(body.get("user_id") or "").isdigit() else None)
    if user is None or not user.is_active:
        return JsonResponse({"success": False,
                             "message": "Pick an active user from the list.",
                             "errors": {"user": ["Pick a user"]}}, status=400)
    refusal = _refuse_change(request.user, user)
    if refusal:
        return JsonResponse({"success": False, "message": refusal}, status=400)
    _set_role(request.user, user, role)
    return JsonResponse({"success": True,
                         "message": f"{_name(user)} saved as "
                                    f"{ROLE_LABELS[role]}.",
                         "data": _payload(user)})


@require_http_methods(["PUT", "DELETE"])
@sub_require_manager
def user_role_api(request, pk):
    """PUT changes a member's role; DELETE takes them out of the module."""
    user = get_user_model().objects.filter(pk=pk).first()
    if user is None:
        return JsonResponse({"success": False, "message": "User not found"},
                            status=404)
    refusal = _refuse_change(request.user, user)
    if refusal:
        return JsonResponse({"success": False, "message": refusal}, status=400)
    if request.method == "DELETE":
        role = None
    else:
        body, role = _wanted_role(request)
        if body is None or role is None:
            return JsonResponse({"success": False,
                                 "message": "Pick Admin or Viewer.",
                                 "errors": {"role": ["Pick a role"]}},
                                status=400)
    _set_role(request.user, user, role)
    return JsonResponse({
        "success": True,
        "message": (f"{_name(user)} removed from Subsidiary Logistics Cost."
                    if role is None
                    else f"{_name(user)} is now {ROLE_LABELS[role]}."),
        "data": _payload(user),
    })
