"""
PFI Qty is the PFI's own quantity (31 Oct 2026).

0011 added PFI Qty as the sum of every PFI (F5) line, so a re-issued PFI —
same order line, same units, a new number — counted twice (129 of 685 lines
with a PFI in the review session showed more PFI qty than was ordered). Like
the PFI's date and value, its quantity now comes from the highest-numbered
PFI alone, its lines summed. This recomputes it on every stored dashboard
from the dashboard's own billing upload, each upload read once.

The rule is frozen here (a migration must not import code that later
changes); services/e2e.py is the live copy.
"""
import re
from decimal import ROUND_HALF_UP, Decimal

from django.db import migrations

CENT = Decimal("0.01")


def _k(value):
    return "" if value is None else str(value).strip().casefold()


def _d2(value):
    return None if value is None else Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def _add(total, value):
    if value is None:
        return total
    return value if total is None else total + value


def _doc_number_key(doc):
    text = (doc or "").strip()
    return (0, int(text), "") if text.isdigit() else (1, 0, text)


def _pfi_types(apps):
    cfg = apps.get_model("export_e2c", "E2EConfig").objects.first()
    text = getattr(cfg, "pfi_billing_types", "") or "F5"
    return {t.strip().upper() for t in re.split(r"[\s,;]+", text) if t.strip()} or {"F5"}


def _pfi_qty_by_line(billing_model, upload_id, pfi_types):
    """(SO, material) → the highest-numbered PFI's total billed qty."""
    docs = {}
    for so, mat, doc, kind, qty in (billing_model.objects.filter(upload_id=upload_id, is_deleted=False)
                                    .values_list("so_sto", "material", "billing_doc", "billing_type", "billed_qty")
                                    .iterator(chunk_size=5000)):
        if (kind or "").strip().upper() not in pfi_types:
            continue
        per_doc = docs.setdefault((_k(so), _k(mat)), {})
        per_doc[doc] = _add(per_doc.get(doc), _d2(qty))
    return {key: per_doc[max(per_doc, key=_doc_number_key)] for key, per_doc in docs.items()}


def forwards(apps, schema_editor):
    Order = apps.get_model("export_e2c", "E2EOrder")
    Run = apps.get_model("export_e2c", "E2ERun")
    Billing = apps.get_model("export_e2c", "BillingLine")
    pfi_types = _pfi_types(apps)
    by_upload = {}
    for run in Run.objects.all():
        if run.billing_upload_id not in by_upload:
            by_upload[run.billing_upload_id] = _pfi_qty_by_line(Billing, run.billing_upload_id, pfi_types)
        qty = by_upload[run.billing_upload_id]
        batch = []
        for o in Order.objects.filter(run=run).only("pk", "order_number", "sap_code", "pfi_qty") \
                .iterator(chunk_size=2000):
            new = qty.get((_k(o.order_number), _k(o.sap_code)))
            if new != o.pfi_qty:
                o.pfi_qty = new
                batch.append(o)
            if len(batch) >= 2000:
                Order.objects.bulk_update(batch, ["pfi_qty"])
                batch = []
        if batch:
            Order.objects.bulk_update(batch, ["pfi_qty"])


class Migration(migrations.Migration):

    dependencies = [
        ("export_e2c", "0011_action_pending_and_billed_qty"),
    ]

    operations = [
        # Not reversible in data: 0011's summed quantities are not kept.
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
