from django.db import migrations, models


class Migration(migrations.Migration):
    """Billed Qty may be negative or decimal, so it is no longer an integer.
    Existing whole numbers convert as they are."""

    dependencies = [
        ("logistics_performance", "0028_lpupload"),
    ]

    operations = [
        migrations.AlterField(
            model_name="logisticsperformance",
            name="billed_qty",
            field=models.DecimalField(blank=True, decimal_places=3, max_digits=14,
                                      null=True),
        ),
    ]
