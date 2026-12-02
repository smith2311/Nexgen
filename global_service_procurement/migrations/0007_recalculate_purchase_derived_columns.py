"""
One-time recalculation of the derived columns on rows that already exist.

Month (from the PO Date), Total Order Value (Order Qty × Negotiate Rate) and
the INR and saving columns are now worked out on every save — see
services/subsidiaries_pricing.py. Rows stored before that keep whatever their
sheet said until they are next edited. This brings them in line once, as part
of ``migrate``, so a deployment needs no manual step.

Same rules as a save, with one difference on Subsidiaries: no exchange rate
is fetched here. A migration must not depend on the network, so a row's own
Exch. Rate is used, and a row without one keeps its INR figures exactly as
`subsidiaries_pricing.apply_derived` does. `gsp_recalc_subsidiaries` remains
the way to fill missing rates.

Rows are written with bulk_update, which neither calls save() nor stamps
updated_by — this is a data correction, not a user's edit.
"""
from django.db import migrations

from global_service_procurement.services import subsidiaries_pricing

DERIVED = ("month", "exch_rate", "total_order_value", "initial_rate_inr",
           "total_order_value_inr", "saving_per_unit_inr", "total_saving_inr",
           "saving_in_percent")
DOMESTIC_FIELDS = DERIVED + ("negotiate_rate_in_inr",)
SUBSIDIARIES_FIELDS = DERIVED + ("negotiate_rate_inr",)
CHUNK = 500


def _recalculate(model, fields, apply):
    changed = []
    for row in model._base_manager.all().iterator(chunk_size=2000):
        before = tuple(getattr(row, f) for f in fields)
        apply(row)
        if tuple(getattr(row, f) for f in fields) != before:
            changed.append(row)
        if len(changed) >= CHUNK:
            model._base_manager.bulk_update(changed, fields)
            changed = []
    if changed:
        model._base_manager.bulk_update(changed, fields)


def forwards(apps, schema_editor):
    _recalculate(apps.get_model("global_service_procurement", "GspDomesticPurchase"),
                 DOMESTIC_FIELDS, subsidiaries_pricing.apply_to_domestic)
    _recalculate(apps.get_model("global_service_procurement", "GspSubsidiariesPurchase"),
                 SUBSIDIARIES_FIELDS, subsidiaries_pricing.apply_derived)


class Migration(migrations.Migration):

    dependencies = [
        ("global_service_procurement", "0006_currency_master_and_exchange_rates"),
    ]

    # Nothing to undo: the previous figures were the sheet's, and the forward
    # step only recomputes them from the row's own inputs.
    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
