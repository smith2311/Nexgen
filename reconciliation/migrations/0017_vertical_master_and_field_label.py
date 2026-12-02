"""Approve existing verticals and correct the current filing verdict label."""

import re

from django.db import migrations, models
from django.db.models import F, Value
from django.db.models.functions import Replace


def _normalise(gstin):
    """Upper-case a GSTIN and drop all whitespace.

    The same rule as ``reconciliation.gstins.normalise`` and migration 0018,
    restated rather than imported because a migration must not change when the
    app code does. Seeding the raw value used to store `` 07aahc…`` and
    ``07AAHC…`` as two masters; 0018 normalises, so the two then collided on
    the name constraint and 0018 could not be applied.
    """
    return re.sub(r"\s+", "", gstin or "").upper()


def seed_verticals(apps, schema_editor):
    Master = apps.get_model("reconciliation", "ReconVerticalMaster")
    Record = apps.get_model("reconciliation", "ReconRecord")
    Assignment = apps.get_model("reconciliation", "ReconUserVertical")
    names = {}
    for gstin, name in Assignment.objects.exclude(gstin="").values_list("gstin", "name"):
        key = _normalise(gstin)
        if key:
            names.setdefault(key, (name or "").strip() or key)
    for gstin, name in Record.objects.exclude(EntityGstin="").values_list(
            "EntityGstin", "EntityName").distinct():
        key = _normalise(gstin)
        if key:
            names[key] = (name or "").strip() or names.get(key) or key
    # One master per GSTIN here; two GSTINs under one name (a second state
    # registration, an SEZ unit) are merged by 0018 before it makes names unique.
    Master.objects.bulk_create([
        Master(gstin=gstin, name=name) for gstin, name in names.items()
    ], ignore_conflicts=True)


def correct_label(apps, schema_editor):
    for model_name, field in (("ReconRecord", "ReasonRemark"),
                              ("ReconBillingType", "final_remark"),
                              ("ReconBillingType", "pending_remark"),
                              ("ReconReasonRule", "reason_remark")):
        model = apps.get_model("reconciliation", model_name)
        model.objects.filter(**{f"{field}__contains": "All Filed Ok"}).update(
            **{field: Replace(F(field), Value("All Filed Ok"), Value("All Field Ok"))})


class Migration(migrations.Migration):
    dependencies = [("reconciliation", "0016_backfill_month_snapshots")]
    operations = [
        migrations.CreateModel(
            name="ReconVerticalMaster",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True,
                                           serialize=False, verbose_name="ID")),
                ("gstin", models.CharField(max_length=32, unique=True)),
                ("name", models.CharField(max_length=200)),
                ("is_active", models.BooleanField(default=True)),
            ],
            options={"db_table": "recon_vertical_master", "ordering": ("name", "gstin")},
        ),
        migrations.RunPython(seed_verticals, migrations.RunPython.noop),
        migrations.RunPython(correct_label, migrations.RunPython.noop),
    ]
