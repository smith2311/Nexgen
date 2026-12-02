"""Audit trail recording.

Every create, update, delete, import and attachment goes through here, so the
log cannot be half-populated by whichever view remembered to write to it.

Updates record only the fields that actually changed. Snapshotting whole rows
would bury a one-field edit in eighteen unchanged values, and the question the
log exists to answer is "what changed?".
"""
from decimal import Decimal

from django.db import models

from ..models import RealEstateAuditLog


def _plain(value):
    """JSON-safe version of a model field value."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    if isinstance(value, models.Model):
        return str(value)
    return str(value)


def snapshot(instance, fields=None):
    """Dict of an instance's concrete field values, ready for JSON."""
    if instance is None:
        return None
    out = {}
    for f in instance._meta.concrete_fields:
        if fields is not None and f.name not in fields:
            continue
        # attname gives vendor_id rather than triggering a query for the object.
        out[f.name] = _plain(getattr(instance, f.attname, None))
    return out


def diff(before, after):
    """(before_subset, after_subset) limited to keys whose value changed."""
    before = before or {}
    after = after or {}
    changed = [k for k in set(before) | set(after)
               if before.get(k) != after.get(k)]
    # Bookkeeping columns change on every write and say nothing about intent.
    changed = [k for k in changed if k not in ('updated_at', 'updated_by')]
    if not changed:
        return None, None
    return ({k: before.get(k) for k in changed},
            {k: after.get(k) for k in changed})


def log(entity, action, user, instance=None, before=None, after=None,
        notes='', filename='', counts=None, object_id=None, object_label=''):
    """Write one audit row. Never raises into the caller's transaction path."""
    counts = counts or {}

    if instance is not None:
        object_id = object_id or instance.pk
        object_label = object_label or str(instance)[:255]

    return RealEstateAuditLog.objects.create(
        entity=entity,
        object_id=object_id,
        object_label=object_label,
        action=action,
        performed_by=user if (user and user.is_authenticated) else None,
        before=before,
        after=after,
        notes=notes,
        filename=filename,
        rows_imported=counts.get('imported', 0),
        rows_skipped=counts.get('skipped', 0),
        rows_failed=counts.get('failed', 0),
    )


def log_update(entity, user, instance, before_snapshot):
    """Log an update, or nothing at all when no field actually moved."""
    b, a = diff(before_snapshot, snapshot(instance))
    if b is None:
        return None
    return log(entity, RealEstateAuditLog.ACTION_UPDATE, user,
               instance=instance, before=b, after=a)
