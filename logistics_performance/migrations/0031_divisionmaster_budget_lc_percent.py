"""Give DivisionMaster a budget LC% again.

The old Division table carried a per-division budget (seeded in 0005); it was
dropped in 0008 and every division has since fallen back to 0.86%. This adds
the column back and restores the 0005 figures for divisions that still exist.
"""
from decimal import Decimal

from django.db import migrations, models

# Same figures as 0005_seed_divisions.SEED. MICRO was MILSPL's display name.
PREVIOUS_BUDGETS = {
    "MEPL":   Decimal("0.93"),
    "MDPL":   Decimal("3.10"),
    "MHPL":   Decimal("0.56"),
    "MLSPL":  Decimal("0.86"),
    "MLSIPL": Decimal("0.60"),
    "MILSPL": Decimal("0.93"),
    "MICRO":  Decimal("0.93"),
    "ROBO":   Decimal("0.56"),
}


def restore_budgets(apps, schema_editor):
    DivisionMaster = apps.get_model("logistics_performance", "DivisionMaster")
    for row in DivisionMaster.objects.filter(budget_lc_percent__isnull=True):
        budget = PREVIOUS_BUDGETS.get((row.division or "").strip().upper())
        if budget is not None:
            row.budget_lc_percent = budget
            row.save(update_fields=["budget_lc_percent"])


class Migration(migrations.Migration):

    dependencies = [
        ("logistics_performance", "0030_statemaster_zone"),
    ]

    operations = [
        migrations.AddField(
            model_name="divisionmaster",
            name="budget_lc_percent",
            field=models.DecimalField(
                blank=True, decimal_places=2, max_digits=5, null=True,
                help_text="Budget Logistics-Cost % used in the Cost report.",
            ),
        ),
        migrations.RunPython(restore_budgets, migrations.RunPython.noop),
    ]
