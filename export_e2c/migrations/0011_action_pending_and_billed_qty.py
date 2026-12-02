"""
"Action Pending" and the quantity view (30 Oct 2026).

* Two new fields on every order line: PFI Qty (Σ billed qty of the PFI
  billing lines) and Billed Qty (Σ billed qty of every other billing line,
  whatever its type — cancellations and returns are billed negative and net
  off). Filled here for every stored dashboard from its own billing upload,
  since generating the same files again is refused.
* "Action Pending", owner NA: step 9 (nothing at all — no PFI, invoice,
  allocation, WIP or TBM) takes the new wording, and a new step 10 takes
  PFIs with nothing allocated away from step 4. Stored lines are re-labelled.

The rule and the billing-type defaults are frozen here (a migration must not
import code that later changes); services/e2e.py is the live copy.
"""
import re
from decimal import ROUND_HALF_UP, Decimal

from django.db import migrations, models

# step, condition, status, reason, owner
RULES = [
    (4, "PFI raised, no invoice, allocated qty > 0 — subsidiary or not",
     "PFI Issued ~ Dispatch Confirmation Pending", "PFI issued, no invoice yet", "BES/Sales Team"),
    (9, "None of the above: no PFI, invoice, dispatch, allocation, WIP or TBM",
     "Action Pending", "No PFI, invoice, allocation, WIP or TBM", "NA"),
    (10, "PFI raised, no invoice, no allocated qty",
     "Action Pending", "PFI issued, nothing allocated", "NA"),
]
CENT = Decimal("0.01")


def _k(value):
    return "" if value is None else str(value).strip().casefold()


def _d2(value):
    return None if value is None else Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def _add(total, value):
    if value is None:
        return total
    return value if total is None else total + value


def _pfi_types(apps):
    cfg = apps.get_model("export_e2c", "E2EConfig").objects.first()
    text = getattr(cfg, "pfi_billing_types", "") or "F5"
    return {t.strip().upper() for t in re.split(r"[\s,;]+", text) if t.strip()} or {"F5"}


def seed_rules(apps, overwrite):
    """Write the three rules; with ``overwrite`` also reset existing ones (the
    migration), else leave them as they are (the setup_e2c command)."""
    Rule = apps.get_model("export_e2c", "E2EStatusRule")
    for step, condition, status, reason, owner in RULES:
        values = dict(condition=condition, status=status, reason=reason, owner=owner)
        if overwrite:
            Rule.objects.update_or_create(step=step, defaults=values)
        else:
            Rule.objects.get_or_create(step=step, defaults=values)


def forwards(apps, schema_editor):
    seed_rules(apps, overwrite=True)
    Rule = apps.get_model("export_e2c", "E2EStatusRule")
    Order = apps.get_model("export_e2c", "E2EOrder")
    Run = apps.get_model("export_e2c", "E2ERun")
    Billing = apps.get_model("export_e2c", "BillingLine")
    texts = {r.step: (r.status, r.reason, r.owner) for r in Rule.objects.all()}
    pfi_types = _pfi_types(apps)

    for run in Run.objects.all():
        qty = {}
        for so, mat, kind, billed in (Billing.objects.filter(upload_id=run.billing_upload_id, is_deleted=False)
                                      .values_list("so_sto", "material", "billing_type", "billed_qty")
                                      .iterator(chunk_size=5000)):
            acc = qty.setdefault((_k(so), _k(mat)), [None, None])
            i = 0 if (kind or "").strip().upper() in pfi_types else 1
            acc[i] = _add(acc[i], _d2(billed))
        batch = []
        for o in Order.objects.filter(run=run).iterator(chunk_size=2000):
            o.pfi_qty, o.billed_qty = qty.get((_k(o.order_number), _k(o.sap_code)), (None, None))
            if o.step == 4 and not (o.allocated_qty is not None and o.allocated_qty > 0):
                o.step = 10
            if o.step in (4, 9, 10):
                o.status, o.reason, o.owner = texts[o.step]
            batch.append(o)
            if len(batch) >= 2000:
                Order.objects.bulk_update(batch, ["pfi_qty", "billed_qty", "step", "status", "reason", "owner"])
                batch = []
        if batch:
            Order.objects.bulk_update(batch, ["pfi_qty", "billed_qty", "step", "status", "reason", "owner"])


class Migration(migrations.Migration):

    dependencies = [
        ("export_e2c", "0010_fill_lob"),
    ]

    operations = [
        migrations.AddField(
            model_name="e2eorder",
            name="pfi_qty",
            field=models.DecimalField(blank=True, decimal_places=4, max_digits=20, null=True),
        ),
        migrations.AddField(
            model_name="e2eorder",
            name="billed_qty",
            field=models.DecimalField(blank=True, decimal_places=4, max_digits=20, null=True),
        ),
        # Not reversible in data: the old rule texts are not kept.
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
