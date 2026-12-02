from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("payment_tracker", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="paymentrecord",
            name="bill_date",
            field=models.DateField(blank=True, db_index=True, null=True),
        ),
        migrations.AddField(
            model_name="paymentrecord",
            name="currency",
            field=models.CharField(blank=True, max_length=3),
        ),
        migrations.AddField(
            model_name="paymentrecord",
            name="local_amount",
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=18, null=True),
        ),
        migrations.AddField(
            model_name="paymentrecord",
            name="fx_rate_to_inr",
            field=models.DecimalField(blank=True, decimal_places=8, max_digits=18, null=True),
        ),
        migrations.AddField(
            model_name="paymentrecord",
            name="fx_rate_date",
            field=models.DateField(blank=True, null=True),
        ),
    ]
