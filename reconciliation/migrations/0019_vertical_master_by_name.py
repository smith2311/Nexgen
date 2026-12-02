"""Re-key the vertical master off the GSTIN and onto the dump's own name.

Every uploaded row already says which vertical it belongs to: ``EntityName``
carries the house pattern ``<CODE>_<State>`` — ``MHPL_GJ``, ``MHPL_Delhi``.
Keeping a GSTIN in the master as well meant maintaining a second identifier by
hand, and typing it into the master and the user-assignment screen, for no gain.

The name becomes the key. ``code`` and ``state`` are split back out of it, so
the Admin Panel can group states under their vertical without anybody entering
either field.

Dropping the GSTIN column loses nothing recoverable: ``ReconRecord.EntityGstin``
still holds it for every row, which is where it came from, so the mapping can be
rebuilt from the data if this is ever rolled back.

── Rolling back ────────────────────────────────────────────────────────────
Reversing this used to fail with a NotNullViolation: the reverse of dropping
``gstin`` re-adds a NOT NULL column (unique, on the master) before the
backwards step has anything to put in it. The two GSTIN columns are now made
nullable — and the (user, gstin) constraint dropped — *before* the data step,
so on the way back the backwards step fills every row first and only then are
NOT NULL and the unique constraints restored.
"""
import re

from django.db import migrations, models


def _normalise(gstin):
    """Upper-case a GSTIN and drop all whitespace — must match 0017/0018."""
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


def gstin_to_name(apps):
    """``{GSTIN: name}`` from the master, then from the records.

    The records fill in a GSTIN the master no longer holds — 0018 merges two
    registrations that share a name into one master row — so a job uploaded
    under the merged-away GSTIN still translates to its vertical's name.
    """
    Master = apps.get_model("reconciliation", "ReconVerticalMaster")
    Record = apps.get_model("reconciliation", "ReconRecord")
    mapping = {_normalise(gstin): name
               for gstin, name in Master.objects.values_list("gstin", "name")
               if gstin and name}
    for gstin, name in (Record.objects.exclude(EntityGstin="").exclude(EntityName="")
                        .values_list("EntityGstin", "EntityName").distinct()):
        mapping.setdefault(_normalise(gstin), name.strip())
    return mapping


def forwards(apps, schema_editor):
    mapping = gstin_to_name(apps)

    # Assignments already carry a name column; fill the ones that do not, and
    # correct any that drifted, before the GSTIN they were keyed on disappears.
    Assignment = apps.get_model("reconciliation", "ReconUserVertical")
    for row in Assignment.objects.all():
        wanted = (mapping.get(_normalise(row.gstin)) or (row.name or "").strip()
                  or row.gstin)
        if row.name != wanted:
            row.name = wanted
            row.save(update_fields=["name"])

    # Two GSTINs of one vertical were two assignments; keyed by name they are
    # one, and the (user, name) constraint below would refuse the second.
    seen = set()
    for row in Assignment.objects.order_by("pk"):
        if (row.user_id, row.name) in seen:
            row.delete()
        else:
            seen.add((row.user_id, row.name))

    # Jobs and monthly runs hold the vertical they were uploaded for. Translate
    # the stored GSTIN to the name while both still exist.
    for model_name in ("ReconImportJob", "ReconMonthlyRun"):
        model = apps.get_model("reconciliation", model_name)
        for value in model.objects.values_list("vertical_gstin", flat=True).distinct():
            name = mapping.get(_normalise(value))
            if name and name != value:
                model.objects.filter(vertical_gstin=value).update(vertical_gstin=name)
    _flush_deferred_checks(schema_editor)

    # Split the code and state out of each master name.
    Master = apps.get_model("reconciliation", "ReconVerticalMaster")
    for row in Master.objects.all():
        head, _, tail = (row.name or "").strip().partition("_")
        row.code = head.strip().upper()
        row.state = tail.strip()
        row.save(update_fields=["code", "state"])


#: The GSTIN columns this migration restores on the way back are 32 wide.
GSTIN_WIDTH = 32


def backwards(apps, schema_editor):
    """Put the GSTIN back from the records, which never stopped holding it.

    The schema being restored demands a GSTIN on every master (unique) and on
    every assignment (unique per person). A row whose name the records cannot
    map — a vertical created after this migration, or a parent code such as
    ``MHPL`` from 0022 onwards — gets a ``ROLLBACK-<id>`` placeholder instead
    of the empty string that used to violate both constraints. Values longer
    than the restored columns are cut to fit, for the same reason.
    """
    Master = apps.get_model("reconciliation", "ReconVerticalMaster")
    Record = apps.get_model("reconciliation", "ReconRecord")
    names = {}
    for name, gstin in (Record.objects.exclude(EntityName="").exclude(EntityGstin="")
                        .values_list("EntityName", "EntityGstin")):
        names.setdefault(name, _normalise(gstin))

    used = set()
    for row in Master.objects.order_by("pk"):
        gstin = names.get(row.name, "")
        if not gstin or gstin in used:
            gstin = f"ROLLBACK-{row.pk}"
        used.add(gstin)
        row.gstin = gstin
        row.save(update_fields=["gstin"])

    Assignment = apps.get_model("reconciliation", "ReconUserVertical")
    held = set()
    for row in Assignment.objects.order_by("pk"):
        gstin = names.get(row.name, "")
        if not gstin or (row.user_id, gstin) in held:
            gstin = f"ROLLBACK-A{row.pk}"
        held.add((row.user_id, gstin))
        row.gstin = gstin
        row.save(update_fields=["gstin"])

    for model_name in ("ReconImportJob", "ReconMonthlyRun"):
        model = apps.get_model("reconciliation", model_name)
        for value in model.objects.values_list("vertical_gstin", flat=True).distinct():
            restored = (names.get(value) or value or "")[:GSTIN_WIDTH]
            if restored != value:
                model.objects.filter(vertical_gstin=value).update(vertical_gstin=restored)
    _flush_deferred_checks(schema_editor)


class Migration(migrations.Migration):

    dependencies = [("reconciliation", "0018_vertical_access_admin")]

    operations = [
        # ── widen first: a name is longer than a GSTIN ──────────────────────
        migrations.AlterField(
            model_name="reconimportjob",
            name="vertical_gstin",
            field=models.CharField(blank=True, default="", max_length=200),
        ),
        migrations.RemoveIndex(
            model_name="reconmonthlyrun", name="recon_month_lookup_idx",
        ),
        migrations.AlterField(
            model_name="reconmonthlyrun",
            name="vertical_gstin",
            field=models.CharField(max_length=200),
        ),
        migrations.AddField(
            model_name="reconverticalmaster",
            name="state",
            field=models.CharField(blank=True, default="", max_length=80),
        ),
        migrations.AlterField(
            model_name="reconverticalmaster",
            name="code",
            field=models.CharField(blank=True, db_index=True, default="", max_length=40),
        ),

        # ── make the GSTIN columns removable *and restorable* ───────────────
        # Before the data step, so that a rollback re-adds them nullable, lets
        # `backwards` fill every row, and only then restores NOT NULL and the
        # unique constraints. Dropped columns are unaffected going forward.
        migrations.RemoveConstraint(
            model_name="reconuservertical", name="recon_user_vertical_unique",
        ),
        migrations.AlterField(
            model_name="reconuservertical", name="gstin",
            field=models.CharField(blank=True, max_length=32, null=True),
        ),
        migrations.AlterField(
            model_name="reconverticalmaster", name="gstin",
            field=models.CharField(blank=True, max_length=32, null=True, unique=True),
        ),

        # ── translate the data while both identifiers still exist ───────────
        migrations.RunPython(forwards, backwards),

        # ── rename the columns to say what they now hold ────────────────────
        migrations.RenameField(
            model_name="reconimportjob",
            old_name="vertical_gstin", new_name="vertical_name",
        ),
        migrations.RenameField(
            model_name="reconmonthlyrun",
            old_name="vertical_gstin", new_name="vertical_name",
        ),
        migrations.AlterField(
            model_name="reconmonthlyrun",
            name="vertical_name",
            field=models.CharField(db_index=True, max_length=200),
        ),
        migrations.AddIndex(
            model_name="reconmonthlyrun",
            index=models.Index(fields=["vertical_name", "financial_year", "month"],
                               name="recon_month_lookup_idx"),
        ),

        # ── the assignment is keyed by name, and only once per person ───────
        migrations.RemoveField(model_name="reconuservertical", name="gstin"),
        migrations.AlterField(
            model_name="reconuservertical",
            name="name",
            field=models.CharField(db_index=True, max_length=200),
        ),
        migrations.AddConstraint(
            model_name="reconuservertical",
            constraint=models.UniqueConstraint(fields=("user", "name"),
                                               name="recon_user_vertical_unique"),
        ),

        # ── the master itself ───────────────────────────────────────────────
        migrations.RemoveField(model_name="reconverticalmaster", name="gstin"),
        migrations.AlterModelOptions(
            name="reconverticalmaster",
            options={"db_table": "recon_vertical_master",
                     "ordering": ("code", "state", "name")},
        ),
        migrations.AddIndex(
            model_name="reconverticalmaster",
            index=models.Index(fields=["code", "state"], name="recon_vertical_code_idx"),
        ),
        migrations.AlterField(
            model_name="reconverticalmaster",
            name="is_active",
            field=models.BooleanField(db_index=True, default=True),
        ),
    ]
