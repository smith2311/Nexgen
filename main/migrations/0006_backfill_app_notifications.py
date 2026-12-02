"""Copy the bell entries Product Scanning and MeriTrack already hold into the
shared bell (main.Notification), so switching the navbar over to it loses
nothing anyone was still waiting on. Read state and timestamps are kept.

New rows reach the shared bell through main.notifications.connect_app_mirrors;
this only covers rows written before it existed. Reverse is a no-op: the
source tables are untouched.
"""
from django.db import migrations


def backfill(apps, schema_editor):
    from main.notifications import mirror_url

    Shared = apps.get_model("main", "Notification")
    for app, model_name in (("product_scanning", "Notification"),
                            ("meritrack", "Notification")):
        Source = apps.get_model(app, model_name)
        for row in Source.objects.select_related("session").iterator(chunk_size=500):
            created = Shared.objects.create(
                recipient_id=row.recipient_id, app=app, title=row.title[:255],
                message=row.message or "", url=mirror_url(app, row)[:500],
                is_read=row.is_read,
            )
            # auto_now_add stamped "now"; keep the original time instead.
            Shared.objects.filter(pk=created.pk).update(created_at=row.created_at)


class Migration(migrations.Migration):

    dependencies = [
        ("main", "0005_notification"),
        ("product_scanning", "0034_alter_auditlog_action_session_deleted"),
        ("meritrack", "0025_remove_threepl_moved_to_own_app"),
    ]

    operations = [
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
