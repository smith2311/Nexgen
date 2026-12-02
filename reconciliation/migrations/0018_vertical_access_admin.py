import re
from collections import defaultdict

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models
from django.db.models import Q
from django.db.models.functions import Lower


def _normalise(gstin):
    """Upper-case a GSTIN and drop all whitespace — must match 0017."""
    return re.sub(r"\s+", "", gstin or "").upper()


def _flush_deferred_checks(schema_editor):
    """Fire the foreign-key checks the data step queued, before any DDL.

    Django's foreign keys are DEFERRABLE INITIALLY DEFERRED, so every row the
    data step inserts or repoints queues a check until commit. Postgres then
    refuses ALTER TABLE / CREATE INDEX on that table in the same transaction
    ("cannot CREATE INDEX ... because it has pending trigger events") — which
    is what Django's deferred FK indexes and the constraints below do. Setting
    the checks IMMEDIATE runs them now; DEFERRED restores the default.
    """
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        schema_editor.execute("SET CONSTRAINTS ALL DEFERRED")


def normalise_stored_gstins(apps, schema_editor):
    """Rewrite every GSTIN column written so far in normalised form.

    Assignments, jobs and monthly runs are keyed on GSTIN until 0019 re-keys
    them on the vertical name, and 0019 translates by exact match against the
    master. A raw `` 07aahc…`` left here would not translate, and would carry
    on as a "vertical name" that is really a GSTIN.

    Two assignments of one person that differ only in GSTIN spelling are the
    same assignment; the duplicate is dropped so (user, gstin) stays unique.
    """
    Assignment = apps.get_model("reconciliation", "ReconUserVertical")
    seen = set()
    for row in Assignment.objects.order_by("pk"):
        key = _normalise(row.gstin)
        if (row.user_id, key) in seen:
            row.delete()
            continue
        seen.add((row.user_id, key))
        if row.gstin != key:
            row.gstin = key
            row.save(update_fields=["gstin"])
    for model_name in ("ReconImportJob", "ReconMonthlyRun"):
        model = apps.get_model("reconciliation", model_name)
        for value in model.objects.values_list("vertical_gstin", flat=True).distinct():
            key = _normalise(value)
            if key != value:
                model.objects.filter(vertical_gstin=value).update(vertical_gstin=key)


def merge_duplicate_masters(apps, schema_editor):
    """Collapse masters that are one vertical, before names become unique.

    Two cases reach here. A database that ran the original 0017 can hold one
    master per *spelling* of a GSTIN; and any database can hold one master per
    GSTIN for a vertical registered twice under the same name — a second
    state registration, an SEZ unit. The constraint added below would refuse
    both, leaving 0013–0017 applied and 0018 not, and the app unable to start.

    The oldest row in each group is kept; assignments pointing at the others
    are moved onto it before they are deleted. Idempotent.
    """
    Master = apps.get_model("reconciliation", "ReconVerticalMaster")
    Assignment = apps.get_model("reconciliation", "ReconUserVertical")

    def collapse(groups):
        for rows in groups.values():
            keeper, *duplicates = rows
            for duplicate in duplicates:
                Assignment.objects.filter(vertical_id=duplicate.pk).update(
                    vertical_id=keeper.pk)
                keeper.is_active = keeper.is_active or duplicate.is_active
                duplicate.delete()
            yield keeper

    by_gstin = defaultdict(list)
    for row in Master.objects.order_by("pk"):
        by_gstin[_normalise(row.gstin)].append(row)
    for keeper in collapse(by_gstin):
        key = _normalise(keeper.gstin)
        keeper.gstin = key or keeper.gstin
        keeper.save(update_fields=["gstin", "is_active"])

    by_name = defaultdict(list)
    for row in Master.objects.order_by("pk"):
        by_name[(row.name or "").strip().casefold()].append(row)
    for keeper in collapse(by_name):
        keeper.name = (keeper.name or "").strip()
        keeper.save(update_fields=["name", "is_active"])

    # Last data step before the name constraint and the deferred FK indexes.
    # Without this the migration failed on any database with a superuser or a
    # Recon-Admin, because seed_and_link gives each of them an access row.
    _flush_deferred_checks(schema_editor)


def seed_and_link(apps, schema_editor):
    User = apps.get_model(*settings.AUTH_USER_MODEL.split("."))
    Master = apps.get_model("reconciliation", "ReconVerticalMaster")
    Record = apps.get_model("reconciliation", "ReconRecord")
    Job = apps.get_model("reconciliation", "ReconImportJob")
    Assignment = apps.get_model("reconciliation", "ReconUserVertical")
    Access = apps.get_model("reconciliation", "ReconUserAccess")

    verticals = {}
    for gstin, name in Record.objects.exclude(EntityGstin="").values_list(
            "EntityGstin", "EntityName").distinct():
        key = _normalise(gstin)
        if key:
            verticals.setdefault(key, (name or "").strip() or key)
    for gstin, name in Assignment.objects.exclude(gstin="").values_list("gstin", "name"):
        key = _normalise(gstin)
        if key:
            verticals.setdefault(key, (name or "").strip() or key)
    for gstin in Job.objects.exclude(vertical_gstin="").values_list(
            "vertical_gstin", flat=True).distinct():
        key = _normalise(gstin)
        if key:
            verticals.setdefault(key, key)

    for gstin, name in verticals.items():
        Master.objects.get_or_create(gstin=gstin, defaults={"name": name})

    masters = {_normalise(gstin): pk
               for gstin, pk in Master.objects.values_list("gstin", "pk")}
    for assignment in Assignment.objects.filter(vertical__isnull=True).iterator():
        assignment.vertical_id = masters.get(_normalise(assignment.gstin))
        if assignment.vertical_id:
            assignment.save(update_fields=["vertical"])

    admins = User.objects.filter(
        Q(groups__name="Recon-Admin") | Q(is_superuser=True)).distinct()
    for user in admins.iterator():
        Access.objects.update_or_create(
            user_id=user.pk,
            defaults={"can_view": True, "can_upload": True, "can_export": True,
                      "all_verticals": True, "is_revoked": False},
        )

    members = User.objects.filter(groups__name="Recon-User").distinct()
    needing_assignment = list(members.exclude(
        recon_verticals__isnull=False).values_list("email", "username"))
    if needing_assignment:
        print("Reconciliation users needing vertical assignment:")
        for email, username in needing_assignment:
            print(f" - {email or username}")


def reverse_seed(apps, schema_editor):
    Master = apps.get_model("reconciliation", "ReconVerticalMaster")
    Record = apps.get_model("reconciliation", "ReconRecord")
    Assignment = apps.get_model("reconciliation", "ReconUserVertical")
    Access = apps.get_model("reconciliation", "ReconUserAccess")

    Assignment.objects.update(vertical=None)
    Access.objects.update(all_verticals=False, is_revoked=False)
    original = set(Record.objects.exclude(EntityGstin="").values_list(
        "EntityGstin", flat=True))
    original.update(Assignment.objects.exclude(gstin="").values_list("gstin", flat=True))
    Master.objects.exclude(gstin__in=original).delete()
    # The columns this migration added are dropped next, on the same tables.
    _flush_deferred_checks(schema_editor)


class Migration(migrations.Migration):
    dependencies = [
        ("reconciliation", "0017_vertical_master_and_field_label"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="reconverticalmaster", name="code",
            field=models.CharField(blank=True, max_length=40, null=True, unique=True),
        ),
        migrations.AddField(
            model_name="reconverticalmaster", name="created_at",
            field=models.DateTimeField(default=django.utils.timezone.now, auto_now_add=True),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="reconverticalmaster", name="updated_at",
            field=models.DateTimeField(default=django.utils.timezone.now, auto_now=True),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="reconverticalmaster", name="created_by",
            field=models.ForeignKey(blank=True, null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="recon_verticals_created", to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name="reconuseraccess", name="all_verticals",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="reconuseraccess", name="is_revoked",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="reconuseraccess", name="revoked_role",
            field=models.CharField(blank=True, default="", max_length=32),
        ),
        migrations.AddField(
            model_name="reconuseraccess", name="updated_at",
            field=models.DateTimeField(default=django.utils.timezone.now, auto_now=True),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="reconuseraccess", name="updated_by",
            field=models.ForeignKey(blank=True, null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="recon_access_updates", to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name="reconuservertical", name="vertical",
            field=models.ForeignKey(blank=True, null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="user_assignments", to="reconciliation.reconverticalmaster"),
        ),
        migrations.CreateModel(
            name="ReconAccessAudit",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True,
                                           serialize=False, verbose_name="ID")),
                ("field", models.CharField(max_length=40)),
                ("old_value", models.TextField(blank=True, default="")),
                ("new_value", models.TextField(blank=True, default="")),
                ("changed_at", models.DateTimeField(auto_now_add=True)),
                ("changed_by", models.ForeignKey(null=True,
                    on_delete=django.db.models.deletion.SET_NULL,
                    related_name="recon_access_changes", to=settings.AUTH_USER_MODEL)),
                ("target_user", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name="recon_access_audit", to=settings.AUTH_USER_MODEL)),
            ],
            options={"db_table": "recon_access_audit",
                     "ordering": ("-changed_at", "-pk")},
        ),
        migrations.RunPython(normalise_stored_gstins, migrations.RunPython.noop),
        migrations.RunPython(seed_and_link, reverse_seed),
        # After seeding, which can add a master whose name another already has.
        migrations.RunPython(merge_duplicate_masters, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="reconverticalmaster",
            constraint=models.UniqueConstraint(
                Lower("name"), name="recon_vertical_name_ci_unique"),
        ),
    ]
