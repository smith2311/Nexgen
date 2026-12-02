"""Record when a row was created, and log what people do in the module.

``CreatedAt`` is not the same as ``UploadedAt``: the latter moves forward to
the newest file that touched a row on every upsert, so it cannot answer "when
did this document first arrive". For rows that already exist the honest answer
is the upload stamp they still carry, so that is what the backfill uses; rows
with no upload stamp are left null rather than invented.
"""
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def backfill_created_at(apps, schema_editor):
    Record = apps.get_model("reconciliation", "ReconRecord")
    Record.objects.filter(CreatedAt=None).exclude(UploadedAt=None).update(
        CreatedAt=models.F("UploadedAt"))


def forget_created_at(apps, schema_editor):
    """Nothing to undo: the column itself goes with this migration."""


class Migration(migrations.Migration):

    dependencies = [
        ("reconciliation", "0019_vertical_master_by_name"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="reconrecord",
            name="CreatedAt",
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
        migrations.RunPython(backfill_created_at, forget_created_at),
        migrations.CreateModel(
            name="ReconActivityLog",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True,
                                           serialize=False, verbose_name="ID")),
                ("action", models.CharField(db_index=True, max_length=100)),
                ("target_type", models.CharField(blank=True, default="", max_length=100)),
                ("target_id", models.CharField(blank=True, default="", max_length=100)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.SET_NULL,
                    related_name="recon_activity",
                    to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "verbose_name": "activity log entry",
                "verbose_name_plural": "activity log",
                "db_table": "recon_activity_log",
                "ordering": ("-created_at", "-pk"),
            },
        ),
        migrations.AddIndex(
            model_name="reconactivitylog",
            index=models.Index(fields=["-created_at"], name="recon_activity_time_idx"),
        ),
        migrations.AddIndex(
            model_name="reconactivitylog",
            index=models.Index(fields=["actor", "-created_at"],
                               name="recon_activity_actor_idx"),
        ),
    ]
