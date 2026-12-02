"""Reduce the vertical master to one parent code per vertical.

Old master rows were stored as ``CODE_State`` despite permissions already being
parent-code based.  This migration retains one row per code, repoints every
assignment to it, and clears the obsolete state values.  Reconciliation records
are intentionally untouched: their EntityName continues to preserve the exact
source value from the dump.
"""
from django.db import migrations


def _code(value):
    return (value or "").strip().partition("_")[0].strip().upper()


def reduce_to_parent_verticals(apps, schema_editor):
    Master = apps.get_model("reconciliation", "ReconVerticalMaster")
    Assignment = apps.get_model("reconciliation", "ReconUserVertical")

    grouped = {}
    for row in Master.objects.order_by("pk"):
        code = _code(row.code or row.name)
        if code:
            grouped.setdefault(code, []).append(row)
        else:
            # A blank master cannot grant access. Its assignments were already
            # unusable, so remove them before discarding the malformed row.
            Assignment.objects.filter(vertical_id=row.pk).delete()
            Master.objects.filter(pk=row.pk).delete()

    for code, rows in grouped.items():
        parent = next((row for row in rows if (row.name or "").upper() == code), rows[0])
        member_ids = [row.pk for row in rows]
        active = any(row.is_active for row in rows)

        # Point legacy state assignments at the single parent row before the
        # duplicate master rows go away.  The 0022 parent-code constraint has
        # already removed any duplicate user/code assignment.
        Assignment.objects.filter(vertical_id__in=member_ids).update(
            vertical_id=parent.pk, name=code, code=code)
        Assignment.objects.filter(code=code).update(name=code, vertical_id=parent.pk)

        Master.objects.filter(pk=parent.pk).update(
            name=code, code=code, state="", is_active=active)
        Master.objects.filter(pk__in=[pk for pk in member_ids if pk != parent.pk]).delete()


class Migration(migrations.Migration):

    # PostgreSQL cannot create an index on this table while the data migration
    # above still has deferred trigger events pending.  Run the consolidation
    # outside one enclosing transaction; the schema-only follow-up migration
    # can then safely create the index and constraint after this has committed.
    atomic = False

    dependencies = [
        ("reconciliation", "0022_parent_vertical_access"),
    ]

    operations = [
        migrations.RunPython(reduce_to_parent_verticals, migrations.RunPython.noop),
    ]
