"""State-wise GSTIN master, and the role an upload was performed under.

Two unrelated additions in one migration because they land together: the
Vertical Master gains a child table of per-state registrations, and
ReconImportJob starts recording which role its uploader held.
"""
import django.db.models.deletion
import django.db.models.functions.text
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("reconciliation", "0025_alter_reconverticalmaster_options"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="reconimportjob",
            name="created_by_role",
            field=models.CharField(blank=True, default="", max_length=32),
        ),
        migrations.CreateModel(
            name="ReconVerticalGstin",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "state",
                    models.CharField(
                        help_text=(
                            "The state token as the dump spells it, for "
                            "example GJ or Delhi."
                        ),
                        max_length=80,
                    ),
                ),
                ("gstin", models.CharField(max_length=15)),
                ("is_active", models.BooleanField(db_index=True, default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="recon_vertical_gstins_created",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "vertical",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="gstins",
                        to="reconciliation.reconverticalmaster",
                    ),
                ),
            ],
            options={
                "db_table": "recon_vertical_gstins",
                "ordering": ("vertical__code", "state"),
                "verbose_name": "vertical GSTIN",
            },
        ),
        migrations.AddIndex(
            model_name="reconverticalgstin",
            index=models.Index(
                fields=["gstin"], name="recon_vertical_gstin_idx"
            ),
        ),
        migrations.AddConstraint(
            model_name="reconverticalgstin",
            constraint=models.UniqueConstraint(
                models.F("vertical"),
                django.db.models.functions.text.Lower("state"),
                name="recon_vertical_state_unique",
            ),
        ),
        migrations.AddConstraint(
            model_name="reconverticalgstin",
            constraint=models.UniqueConstraint(
                django.db.models.functions.text.Lower("gstin"),
                name="recon_vertical_gstin_unique",
            ),
        ),
    ]
