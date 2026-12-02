from django.db import migrations, models
import django.db.models.deletion

import logistics_performance.models


STATUS_CHOICES = [
    ("PENDING", "Pending"),
    ("PROCESSING", "Processing"),
    ("COMPLETED", "Completed"),
    ("FAILED", "Failed"),
]

PHASE_CHOICES = [
    ("QUEUED", "Waiting to start"),
    ("READING", "Reading the file"),
    ("PREPARING", "Loading master data"),
    ("VALIDATING", "Checking rows"),
    ("WRITING", "Saving to the database"),
    ("DONE", "Finished"),
]


class Migration(migrations.Migration):

    dependencies = [
        ("logistics_performance", "0027_remove_pincodemaster_uniq_active_pincode_and_more"),
    ]

    operations = [
        migrations.CreateModel(
            name="LPUpload",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True,
                                           serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("created_by", models.CharField(blank=True, max_length=150, null=True)),
                ("updated_by", models.CharField(blank=True, max_length=150, null=True)),
                ("is_deleted", models.BooleanField(default=False)),
                ("deleted_by", models.CharField(blank=True, max_length=150, null=True)),
                ("deleted_at", models.DateTimeField(blank=True, null=True)),
                ("file", models.FileField(
                    storage=logistics_performance.models.private_storage,
                    upload_to="lp_uploads/%Y/%m/")),
                ("original_name", models.CharField(max_length=255)),
                ("status", models.CharField(choices=STATUS_CHOICES, default="PENDING",
                                            max_length=12)),
                ("phase", models.CharField(choices=PHASE_CHOICES, default="QUEUED",
                                           max_length=12)),
                ("total_rows", models.IntegerField(default=0)),
                ("processed_rows", models.IntegerField(default=0)),
                ("progress_pct", models.IntegerField(default=0)),
                ("created_count", models.IntegerField(default=0)),
                ("updated_count", models.IntegerField(default=0)),
                ("duplicate_count", models.IntegerField(default=0)),
                ("error_count", models.IntegerField(default=0)),
                ("message", models.TextField(blank=True, null=True)),
                ("started_at", models.DateTimeField(blank=True, null=True)),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
                ("dry_run", models.BooleanField(
                    default=False,
                    help_text="Validate and report only; write nothing to the database.")),
                ("rejects_file", models.FileField(
                    blank=True, null=True,
                    storage=logistics_performance.models.private_storage,
                    upload_to="lp_rejects/%Y/%m/")),
                ("sample_rows", models.JSONField(blank=True, default=list)),
                ("source_upload", models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.SET_NULL,
                    related_name="commits",
                    to="logistics_performance.lpupload")),
            ],
            options={
                "verbose_name": "Logistics Performance Upload",
                "verbose_name_plural": "Logistics Performance Uploads",
                "ordering": ["-created_at"],
            },
        ),
    ]
