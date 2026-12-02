"""AI vendor discovery runs, and the staging table their results land in.

Depends on ``0001_vendorlink_initial`` rather than ``0007_seed_role_groups``:
0001 is a squash whose ``replaces`` covers everything through 0007, so the
loader's graph holds exactly one vendorlink node. Pointing at 0007 would chase
a dependency on 0005, whose file is no longer on disk.

Nothing here touches an existing table — both models are new, so this is
additive and reversible.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("vendorlink", "0001_vendorlink_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="VendorDiscoveryRun",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("service_type", models.CharField(blank=True, max_length=120)),
                ("country", models.CharField(blank=True, max_length=100)),
                ("continent", models.CharField(blank=True, max_length=60)),
                ("brief", models.TextField(blank=True)),
                ("documents_text", models.TextField(blank=True)),
                ("intent_json", models.TextField(blank=True)),
                ("results_json", models.TextField(blank=True)),
                ("source_notes", models.TextField(blank=True)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("pending", "Queued"),
                            ("running", "Running"),
                            ("done", "Done"),
                            ("failed", "Failed"),
                        ],
                        default="pending",
                        max_length=10,
                    ),
                ),
                ("error", models.TextField(blank=True)),
                ("model_used", models.CharField(blank=True, max_length=80)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("started_at", models.DateTimeField(blank=True, null=True)),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True, null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="vendor_discovery_runs",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "request",
                    models.ForeignKey(
                        blank=True, null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="discovery_runs",
                        to="vendorlink.vendorrequest",
                    ),
                ),
            ],
            options={
                "verbose_name": "vendor discovery run",
                "db_table": "vendorlink_discovery_run",
                "ordering": ["-created_at"],
            },
        ),
        migrations.CreateModel(
            name="StagedVendor",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("company_name", models.CharField(max_length=200)),
                ("contact_person", models.CharField(blank=True, max_length=150)),
                ("contact_number", models.CharField(blank=True, max_length=40)),
                ("email", models.EmailField(blank=True, max_length=254)),
                ("website", models.URLField(blank=True, max_length=300)),
                ("country", models.CharField(blank=True, max_length=100)),
                ("continent", models.CharField(blank=True, max_length=60)),
                ("services_offered", models.TextField(blank=True)),
                ("certifications", models.TextField(blank=True)),
                ("ai_confidence_score", models.PositiveSmallIntegerField(default=0)),
                ("ai_rationale", models.TextField(blank=True)),
                ("source_url", models.URLField(blank=True, max_length=500)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("new", "New"),
                            ("approved", "Approved"),
                            ("rejected", "Rejected"),
                        ],
                        default="new",
                        max_length=10,
                    ),
                ),
                ("rejection_reason", models.TextField(blank=True)),
                ("reviewed_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "added_by",
                    models.ForeignKey(
                        blank=True, null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="staged_vendors_added",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "request",
                    models.ForeignKey(
                        blank=True, null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="staged_vendors",
                        to="vendorlink.vendorrequest",
                    ),
                ),
                (
                    "reviewed_by",
                    models.ForeignKey(
                        blank=True, null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="staged_vendors_reviewed",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "run",
                    models.ForeignKey(
                        blank=True, null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="staged_vendors",
                        to="vendorlink.vendordiscoveryrun",
                    ),
                ),
                (
                    "vendor",
                    models.ForeignKey(
                        blank=True, null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="staged_sources",
                        to="vendorlink.vendor",
                    ),
                ),
            ],
            options={
                "verbose_name": "staged vendor",
                "db_table": "vendorlink_staged_vendor",
                "ordering": ["-ai_confidence_score", "company_name"],
            },
        ),
        migrations.AddIndex(
            model_name="vendordiscoveryrun",
            index=models.Index(fields=["status", "-created_at"], name="vl_disc_run_status_idx"),
        ),
        migrations.AddIndex(
            model_name="stagedvendor",
            index=models.Index(fields=["status", "-created_at"], name="vl_staged_status_idx"),
        ),
        migrations.AddIndex(
            model_name="stagedvendor",
            index=models.Index(fields=["email"], name="vl_staged_email_idx"),
        ),
    ]
