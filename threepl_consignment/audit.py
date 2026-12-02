"""3PL Consignment — the audit log.

record() writes one AuditLog row for a change, after it has been made; page()
reads them back for the admins' Audit log, newest first. Values in `changes`
are stored JSON-plain (dates as ISO text), so an old row reads the same as a
new one.
"""

from datetime import date, datetime

from django.db.models import Q

from .models import AuditLog

PAGE = 100


def _plain(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def diff(before, after):
    """field → [before, after] for each field of `after` whose value changed."""
    return {
        field: [_plain(before.get(field)), _plain(value)]
        for field, value in after.items()
        if _plain(before.get(field)) != _plain(value)
    }


def record(user, action, target="", summary="", changes=None):
    authed = getattr(user, "is_authenticated", False)
    return AuditLog.objects.create(
        user=user if authed else None,
        username=user.get_username() if authed else "",
        action=action,
        target=str(target)[:255],
        summary=str(summary)[:500],
        changes={field: [_plain(a), _plain(b)] for field, (a, b) in (changes or {}).items()},
    )


def _row(entry):
    user = entry.user
    return {
        "id": entry.id,
        "at": entry.at.isoformat(),
        "user": (user.get_full_name() or user.username) if user else entry.username,
        "action": entry.action,
        "action_label": entry.get_action_display(),
        "target": entry.target,
        "summary": entry.summary,
        "changes": entry.changes,
    }


def page(params):
    """One page of the log, newest first. params: action, q (who / what), from, to (YYYY-MM-DD), before (id)."""
    entries = AuditLog.objects.select_related("user")
    if params.get("action"):
        entries = entries.filter(action=params["action"])
    needle = " ".join(str(params.get("q") or "").split())
    if needle:
        entries = entries.filter(
            Q(username__icontains=needle) | Q(user__first_name__icontains=needle) | Q(user__last_name__icontains=needle)
            | Q(target__icontains=needle) | Q(summary__icontains=needle)
        )
    for key, lookup in (("from", "at__date__gte"), ("to", "at__date__lte")):
        try:
            entries = entries.filter(**{lookup: date.fromisoformat(str(params.get(key) or ""))})
        except ValueError:
            pass
    before = str(params.get("before") or "")
    if before.isdigit():
        entries = entries.filter(id__lt=int(before))
    rows = list(entries.order_by("-id")[: PAGE + 1])
    return {
        "entries": [_row(e) for e in rows[:PAGE]],
        "more": len(rows) > PAGE,
        "actions": [{"value": value, "label": label} for value, label in AuditLog.ACTIONS],
    }
