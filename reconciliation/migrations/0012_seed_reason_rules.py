"""
Seed the production ReconReasonRule rows.

Portal rules RUN AFTER classify.py's hard-coded chain and REFINE its result —
a blank output field keeps whatever the chain picked. The rows seeded here are
defensive formalisations of the chain's existing intent for the common billing
types (ZCPU, ZSP, ZFC) plus the EWB-cancelled band. Each rule is gated on the
chain's own ``gstr1_section`` via ``gstr1_section_in`` so a row that fell into
a hard exception (``gst-cancelled``, ``part-b``, portal mismatches) is never
overridden by a billing-type rule firing on its criteria alone.

Idempotent: ``get_or_create`` on ``name`` means a second ``migrate`` leaves
admin-edited rows alone.

(Note on filename: the task asked for 0011_seed_reason_rules but 0011 was
already taken by ``0011_alter_reconbillingtype_description_and_more``, so this
is 0012.)
"""
from django.db import migrations


SEED_ROWS = [
    # ── ZCPU — Consignment Pick-Up (happy path, EWB present) ─────────────────
    # classify._document_type_rules.ZCPU/pick-up: GST+EWB present, EINV not
    # applicable → NAP, CONSG (from _section_for_challan), ZCPU master's
    # final_remark "All Filed Ok-EWB-Consign. Pick-up", ok.
    dict(
        name="[20] ZCPU consignment pick-up with EWB",
        priority=20,
        billing_type_code="ZCPU",
        document_type="Challan",
        presence_mask="G-W",
        gstr1_section_in="CONSG",
        segment="NAP",
        gstr1_section="CONSG",
        reason_remark="All Filed Ok-EWB-Consign. Pick-up",
        health="ok",
    ),

    # ── ZSP — Job-work challan with its mandatory EWB ────────────────────────
    # classify._document_type_rules.ZSP/ewb-present: EWB present and the one
    # comparable source trivially matches → NAP, JOBWORK, "All Filed Ok-EWB-
    # Jobwork", ok.
    dict(
        name="[30] ZSP job-work with EWB",
        priority=30,
        billing_type_code="ZSP",
        document_type="Challan",
        presence_mask="--W",
        gstr1_section_in="JOBWORK",
        segment="NAP",
        gstr1_section="JOBWORK",
        reason_remark="All Filed Ok-EWB-Jobwork",
        health="ok",
    ),

    # ── ZSP — Job-work challan missing its mandatory EWB ─────────────────────
    # classify._document_type_rules.ZSP/ewb-missing: rule.ewb_applicable=True
    # and ctx.w=False → NAP, JOBWORK, "EWAY MISSING - MANDATORY - JOBWORK",
    # bad.
    dict(
        name="[31] ZSP job-work missing EWB",
        priority=31,
        billing_type_code="ZSP",
        document_type="Challan",
        presence_mask="G--",
        gstr1_section_in="JOBWORK",
        segment="NAP",
        gstr1_section="JOBWORK",
        reason_remark="EWAY MISSING - MANDATORY - JOBWORK",
        health="bad",
    ),

    # ── ZFC — FOC sample on a delivery challan (ITC reversal) ────────────────
    # classify._document_type_rules.ZFC/itc-reversal: challan with GST present
    # → ITC_REV, ITC_REV, "All Filed Ok-EWB-ITC_REV", ok. (Chain segment is
    # ITC_REV, not NAP — adjusted from the task's hint.)
    dict(
        name="[40] ZFC free-sample ITC reversal",
        priority=40,
        billing_type_code="ZFC",
        document_type="Challan",
        presence_mask="G-W",
        gstr1_section_in="ITC_REV",
        segment="ITC_REV",
        gstr1_section="ITC_REV",
        reason_remark="All Filed Ok-EWB-ITC_REV",
        health="ok",
    ),

    # ── ZFC — Challan missing GST ────────────────────────────────────────────
    # classify._by_master.missing-mandatory for ZFC Challan --W (when the row
    # did NOT divert to the EWBTransactionType=B2B ITC-reversal carve-out).
    # Gated on gstr1_section_in="LBT" so the ITC_REV diversion is excluded.
    dict(
        name="[41] ZFC free-sample missing GST",
        priority=41,
        billing_type_code="ZFC",
        document_type="Challan",
        presence_mask="--W",
        gstr1_section_in="LBT",
        segment="NAP",
        gstr1_section="LBT",
        reason_remark="Missing GST - billing type ZFC requires it",
        health="bad",
    ),

    # ── EWB-cancelled-only band ──────────────────────────────────────────────
    # classify._hard_exceptions.ewb-cancelled-only: chain already sets NAP,
    # "EWB CANCELLED", "EWB Cancelled - <reason>", warn. This rule is a
    # segment+health confirmation; remark and section are left blank so the
    # chain's dynamic reason string survives.
    dict(
        name="[80] EWB cancelled band confirmation",
        priority=80,
        gstr1_section_in="EWB CANCELLED",
        segment="NAP",
        gstr1_section="",
        reason_remark="",
        health="warn",
    ),
]


def seed(apps, schema_editor):
    ReconReasonRule = apps.get_model("reconciliation", "ReconReasonRule")
    for row in SEED_ROWS:
        name = row["name"]
        defaults = {k: v for k, v in row.items() if k != "name"}
        defaults.setdefault("is_active", True)
        ReconReasonRule.objects.get_or_create(name=name, defaults=defaults)


def unseed(apps, schema_editor):
    # No-op on reverse: rules may have been edited by hand.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("reconciliation", "0011_alter_reconbillingtype_description_and_more"),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
