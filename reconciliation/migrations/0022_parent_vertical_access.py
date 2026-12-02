from django.db import migrations, models


def backfill_parent_codes(apps, schema_editor):
    Assignment = apps.get_model("reconciliation", "ReconUserVertical")
    Master = apps.get_model("reconciliation", "ReconVerticalMaster")
    masters = {row.pk: row.code for row in Master.objects.all().only("pk", "code")}
    seen = set()
    for assignment in Assignment.objects.order_by("user_id", "pk"):
        code = (masters.get(assignment.vertical_id) or assignment.name or "").strip().partition("_")[0].strip().upper()
        key = (assignment.user_id, code)
        if key in seen:
            assignment.delete()
            continue
        seen.add(key)
        Assignment.objects.filter(pk=assignment.pk).update(code=code)


class Migration(migrations.Migration):

    dependencies = [
        ("reconciliation", "0021_reconimportjob_vertical_names"),
    ]

    operations = [
        migrations.AddField(
            model_name="reconimportjob",
            name="vertical_codes",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="reconuservertical",
            name="code",
            field=models.CharField(blank=True, db_index=True, default="", max_length=40),
        ),
        migrations.RunPython(backfill_parent_codes, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="reconuservertical",
            constraint=models.UniqueConstraint(fields=("user", "code"), name="recon_user_vertical_code_unique"),
        ),
    ]
