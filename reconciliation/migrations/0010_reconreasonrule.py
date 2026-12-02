"""
Add ReconReasonRule — the admin-editable portal rules.

Portal rules run AFTER the hard-coded chain in classify.py and refine the
chain's result. The seed row below installs the "Challan is always NAP"
override so even if the code-level sibling guard in classify.done() is reverted
the override still applies — the business rule survives in data.

Idempotent: ``get_or_create`` on the rule's name keeps a second migrate from
overwriting whatever an admin edited.
"""
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def seed(apps, schema_editor):
    ReconReasonRule = apps.get_model("reconciliation", "ReconReasonRule")
    ReconReasonRule.objects.get_or_create(
        name="Challan is always NAP",
        defaults=dict(
            priority=10,
            document_type="Challan",
            segment="NAP",
            gstr1_section="",   # keep whatever section the chain picked
            reason_remark="",   # same — this is a segment-only override
            health="ok",
            is_active=True,
        ),
    )


def unseed(apps, schema_editor):
    ReconReasonRule = apps.get_model("reconciliation", "ReconReasonRule")
    ReconReasonRule.objects.filter(name="Challan is always NAP").delete()


class Migration(migrations.Migration):

    dependencies = [
        ("reconciliation", "0009_reconrecord_rulesversion"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="ReconReasonRule",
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
                ("name", models.CharField(max_length=120)),
                (
                    "priority",
                    models.PositiveIntegerField(
                        default=100, help_text="Lower runs first."),
                ),
                ("is_active", models.BooleanField(default=True)),
                ("billing_type_code", models.CharField(blank=True, max_length=20)),
                ("document_type", models.CharField(blank=True, max_length=40)),
                (
                    "presence_mask",
                    models.CharField(
                        blank=True,
                        help_text="Exactly three characters from {G, E, W, -}, uppercase.",
                        max_length=3,
                    ),
                ),
                (
                    "gstr1_section_in",
                    models.CharField(
                        blank=True,
                        help_text="Comma-separated GSTR-1 section names the rule applies to.",
                        max_length=80,
                    ),
                ),
                ("gst_txn_type", models.CharField(blank=True, max_length=20)),
                ("is_credit_note", models.BooleanField(blank=True, null=True)),
                (
                    "gst_value_sign",
                    models.CharField(
                        blank=True, default="", max_length=1,
                        choices=[
                            ("+", "Positive"), ("-", "Negative"),
                            ("0", "Zero"), ("", "Any"),
                        ],
                    ),
                ),
                (
                    "condition_expr",
                    models.TextField(
                        blank=True,
                        help_text="Reserved for a future expression DSL — not evaluated yet.",
                    ),
                ),
                (
                    "segment",
                    models.CharField(
                        max_length=20,
                        choices=[
                            ("GST", "GST"), ("NAP", "NAP"),
                            ("GST_Hold", "GST on hold"), ("REVIEW", "Review"),
                            ("GATEPASS", "Gatepass"), ("ITC_REV", "ITC Reversal"),
                        ],
                    ),
                ),
                ("gstr1_section", models.CharField(blank=True, max_length=60)),
                ("reason_remark", models.CharField(blank=True, max_length=200)),
                (
                    "health",
                    models.CharField(
                        default="ok", max_length=10,
                        choices=[
                            ("ok", "Clear"), ("warn", "Watch"),
                            ("bad", "Exception"),
                        ],
                    ),
                ),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True, null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "verbose_name": "reason rule",
                "verbose_name_plural": "Reason Rules",
                "db_table": "recon_reason_rules",
                "ordering": ("priority", "name"),
            },
        ),
        migrations.RunPython(seed, unseed),
    ]
