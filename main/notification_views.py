"""JSON endpoints behind the navbar bell (templates/base.html).

    GET  notifications/api/               latest 50 for the signed-in user, unread first
    GET  notifications/api/unread_count/  {"count": N}
    POST notifications/api/mark_read/     {"id": pk} marks one, {} marks all

Each list only covers apps the person can currently open — see
``main.notifications.visible_apps``.
"""
import json

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from .models import Notification
from .notifications import app_meta, visible_apps


def _mine(user):
    mine = Notification.objects.filter(recipient=user)
    # The badge polls every 30 s for everyone signed in; most people have no
    # entries at all, so skip the access check (several queries) for them.
    if not mine.exists():
        return mine
    return mine.filter(app__in=visible_apps(user))


@login_required
@never_cache
@require_GET
def notification_list(request):
    rows = _mine(request.user).order_by("is_read", "-created_at")[:50]
    data = []
    for row in rows:
        label, icon = app_meta(row.app)
        data.append({
            "id": row.pk,
            "app": row.app,
            "app_label": label,
            "app_icon": icon,
            "title": row.title,
            "message": row.message,
            "url": row.url,
            "is_read": row.is_read,
            "created_at": row.created_at.isoformat(),
        })
    return JsonResponse(data, safe=False)


@login_required
@never_cache
@require_GET
def notification_unread_count(request):
    return JsonResponse({"count": _mine(request.user).filter(is_read=False).count()})


@login_required
@require_POST
def notification_mark_read(request):
    try:
        body = json.loads(request.body or b"{}")
    except ValueError:
        body = {}
    mine = _mine(request.user)
    notif_id = body.get("id") if isinstance(body, dict) else None
    if notif_id:
        mine.filter(pk=notif_id).update(is_read=True)
    else:
        mine.filter(is_read=False).update(is_read=True)
    return JsonResponse({"status": "ok", "unread_count": mine.filter(is_read=False).count()})
