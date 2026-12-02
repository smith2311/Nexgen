"""SEZ supplies with payment of tax (SEZWP) are filed in B2B, like SEZWOP.

GSTR-1 lists both SEZ invoice types inside its B2B table. An SEZWP row with no
master entry already fell through to the built-in B2B default; this makes the
mapping a visible, editable master row, the same as 0032 did for SEZWOP.

Records are not rewritten. The rule fingerprint changes, so existing records
go through Re-run rules — run the SEZ impact check on the Sales type master
page first.
"""
from django.db import migrations

NOTES = ("SEZ customer invoices are included in B2B, as GSTR-1 files them. Keep the "
         "source SEZWP code and tax amounts; credit/debit notes use their separate "
         "sections.")


def add_sezwp(apps, schema_editor):
    sales_type = apps.get_model("reconciliation", "ReconSalesType")
    manager = sales_type.objects.using(schema_editor.connection.alias)
    row, _ = manager.get_or_create(
        code="SEZWP",
        defaults={"description": "SEZ supply with payment of tax",
                  "gstr1_section": "B2B", "notes": NOTES},
    )
    manager.filter(pk=row.pk).update(gstr1_section="B2B", is_export=False, is_b2c=False)


class Migration(migrations.Migration):
    dependencies = [("reconciliation", "0032_sez_customer_invoices_b2b")]

    # Reversing must not silently undo finance's mapping.
    operations = [migrations.RunPython(add_sezwp, migrations.RunPython.noop)]
