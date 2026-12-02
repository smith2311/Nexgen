"""Include SEZ customer invoices in B2B in the reconciliation report.

Update the existing master as well as the defaults used by fresh installs.
Do not rewrite invoices, tax amounts, manual classifications or saved history.
The rule fingerprint changes, so existing records must go through Re-run rules
before a normal filing-summary export is permitted.
"""
from django.db import migrations


def update_sez_mapping(apps, schema_editor):
    sales_type = apps.get_model("reconciliation", "ReconSalesType")
    manager = sales_type.objects.using(schema_editor.connection.alias)
    row, _ = manager.get_or_create(
        code="SEZWOP",
        defaults={"description": "SEZ supply without payment of tax",
                  "gstr1_section": "B2B"},
    )
    manager.filter(pk=row.pk).update(
        gstr1_section="B2B", is_export=False, is_b2c=False,
        notes="SEZ customer invoices are included in B2B. Keep the source SEZWOP "
              "code and tax amounts; credit/debit notes use their separate sections.",
    )


class Migration(migrations.Migration):
    dependencies = [("reconciliation", "0031_all_field_ok_everywhere")]

    # Reversing a schema migration must not silently undo finance's mapping.
    operations = [migrations.RunPython(update_sez_mapping, migrations.RunPython.noop)]
