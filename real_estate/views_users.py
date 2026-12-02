"""Real Estate Management — User Master.

Who can open the module, and who administers it. A role is the Django group
roles.role_for already checks, so a change here takes effect on the user's
next request with nothing else to update.

RE-Admin is the only role handed out here for now: the module's superadmin,
with every submodule and every action. Members still holding the older
RE-Manager / RE-Viewer groups are listed with that role so an Admin can see
them, promote them, or remove them. Adding a role later is one entry in
ASSIGNABLE_ROLES plus its radio on the page.

A superuser is always an Admin whatever their groups say, so they are listed
but cannot be changed here, and nobody changes their own role, so the module is
never left without an Admin. Each change is written to Django's admin history
(LogEntry) against the user.
"""
import json

from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import transaction
from django.db.models import Prefetch, Q
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_http_methods

from ui.decorators import uses_components

from . import roles
from .views import _page_context

ROLE_LABELS = {roles.ROLE_ADMIN: 'Admin',
               roles.ROLE_MANAGER: 'Manager',
               roles.ROLE_VIEWER: 'Viewer'}
ASSIGNABLE_ROLES = {roles.ROLE_ADMIN: roles.GROUP_ADMIN}
SEARCH_LIMIT = 20


def _name(user):
    return (user.get_full_name() or user.username).strip()


def _module_groups():
    """Only the RE groups, so a user in fifty other groups costs nothing."""
    return Prefetch('groups', to_attr='re_groups',
                    queryset=Group.objects.filter(name__in=roles.ALL_GROUPS))


def _payload(user):
    """`user` must come from a queryset carrying _module_groups()."""
    return {
        'id': user.pk,
        'name': _name(user),
        'email': user.email,
        'username': user.username,
        'is_active': user.is_active,
        'is_superuser': user.is_superuser,
        'role': roles.role_from(user, {g.name for g in user.re_groups}),
        'last_login': user.last_login.isoformat() if user.last_login else None,
    }


def _fail(message, status=400, **errors):
    body = {'success': False, 'message': message}
    if errors:
        body['errors'] = {k: [v] for k, v in errors.items()}
    return JsonResponse(body, status=status)


# ── page ─────────────────────────────────────────────────────────────────────

@roles.require('manage_users')
@uses_components('data_table', 'modal', 'master_page', 'user_master')
def user_master(request):
    context = _page_context(request, 'users')
    context['me'] = request.user.pk
    return render(request, 'real_estate/user_master.html', context)


# ── API ──────────────────────────────────────────────────────────────────────

@require_GET
@roles.require('manage_users')
def user_list_api(request):
    """Everyone holding a module role, plus superusers (always Admin).

    Two queries whatever the number of users: the users, then their RE groups.
    """
    users = (get_user_model().objects
             .filter(Q(groups__name__in=roles.ALL_GROUPS) | Q(is_superuser=True))
             .distinct().prefetch_related(_module_groups()))
    data = sorted((_payload(u) for u in users),
                  key=lambda d: d['name'].lower())
    return JsonResponse({
        'success': True, 'data': data,
        'stats': {
            'total': len(data),
            'admin': sum(1 for d in data if d['role'] == roles.ROLE_ADMIN),
        },
    })


@require_GET
@roles.require('manage_users')
def user_search_api(request):
    """Active platform users to add. Every account comes from a Zoho sign-in,
    so someone who has never signed in cannot be added yet."""
    term = (request.GET.get('q') or '').strip()
    qs = get_user_model().objects.filter(is_active=True).exclude(email='')
    if term:
        qs = qs.filter(Q(first_name__icontains=term)
                       | Q(last_name__icontains=term)
                       | Q(username__icontains=term)
                       | Q(email__icontains=term))
    users = (qs.order_by('first_name', 'username')
             .prefetch_related(_module_groups())[:SEARCH_LIMIT])
    return JsonResponse({'success': True,
                         'data': [_payload(u) for u in users]})


def _set_role(actor, user, wanted):
    """Make `user` hold exactly `wanted` (or no RE role at all); log it."""
    before = roles.role_for(user)
    with transaction.atomic():
        user.groups.remove(*Group.objects.filter(name__in=roles.ALL_GROUPS))
        if wanted:
            user.groups.add(Group.objects.get_or_create(
                name=ASSIGNABLE_ROLES[wanted])[0])
        roles.forget_role(user)
        after = roles.role_for(user)
        if before != after:
            change = ('set to {}'.format(ROLE_LABELS[after]) if after
                      else 'removed from the module')
            LogEntry.objects.log_actions(
                user_id=actor.pk,
                queryset=get_user_model().objects.filter(pk=user.pk),
                action_flag=CHANGE,
                change_message='Real Estate User Master: {}.'.format(change),
                single_object=True)


def _refuse_change(actor, user):
    """A reason this user's role may not be changed here, or None."""
    if user.is_superuser:
        return '{} is a superuser and is always an Admin.'.format(_name(user))
    if user.pk == actor.pk:
        return ('You cannot change your own role. Ask another Admin, so the '
                'module is never left without one.')
    return None


@require_http_methods(['POST'])
@roles.require('manage_users')
def user_assign_api(request):
    """Give a platform user a role. The role defaults to Admin, the only one
    on offer for now."""
    try:
        body = json.loads(request.body or b'{}')
    except json.JSONDecodeError:
        return _fail('Invalid JSON')
    role = body.get('role') or roles.ROLE_ADMIN
    if role not in ASSIGNABLE_ROLES:
        return _fail('Pick a valid role.', role='Pick a role')
    user_id = str(body.get('user_id') or '')
    user = (get_user_model().objects.filter(pk=user_id, is_active=True)
            .exclude(email='').first() if user_id.isdigit() else None)
    if user is None:
        return _fail('Pick an active user from the list.', user='Pick a user')
    refusal = _refuse_change(request.user, user)
    if refusal:
        return _fail(refusal)
    _set_role(request.user, user, role)
    user = (get_user_model().objects.prefetch_related(_module_groups())
            .get(pk=user.pk))
    return JsonResponse({'success': True,
                         'message': '{} saved as {}.'.format(
                             _name(user), ROLE_LABELS[role]),
                         'data': _payload(user)})


@require_http_methods(['DELETE'])
@roles.require('manage_users')
def user_remove_api(request, pk):
    """Take a member out of the module. The platform account stays."""
    user = get_user_model().objects.filter(pk=pk).first()
    if user is None:
        return _fail('User not found', status=404)
    refusal = _refuse_change(request.user, user)
    if refusal:
        return _fail(refusal)
    _set_role(request.user, user, None)
    return JsonResponse({
        'success': True,
        'message': '{} removed from Real Estate.'.format(_name(user)),
    })
