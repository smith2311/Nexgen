from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("epcg_license", "0014_machinery_material_code"),
    ]

    operations = [
        migrations.CreateModel(
            name="EPCGHsnRate",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True,
                                           serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("created_by", models.CharField(blank=True, max_length=150, null=True)),
                ("updated_by", models.CharField(blank=True, max_length=150, null=True)),
                ("is_deleted", models.BooleanField(default=False)),
                ("deleted_by", models.CharField(blank=True, max_length=150, null=True)),
                ("deleted_at", models.DateTimeField(blank=True, null=True)),
                ("hsn_code", models.CharField(max_length=20)),
                ("country", models.CharField(blank=True, default="", max_length=120)),
                ("bcd_percent", models.DecimalField(decimal_places=3, max_digits=7)),
                ("sws_percent", models.DecimalField(decimal_places=3, max_digits=7)),
                ("igst_percent", models.DecimalField(decimal_places=3, max_digits=7)),
                ("eidc_percent", models.DecimalField(blank=True, decimal_places=3,
                                                     max_digits=7, null=True)),
            ],
            options={
                "verbose_name": "EPCG HSN Rate",
                "verbose_name_plural": "EPCG HSN Rates",
                "db_table": "epcg_hsn_rate",
                "ordering": ["hsn_code", "country"],
                "constraints": [models.UniqueConstraint(
                    condition=models.Q(("is_deleted", False)),
                    fields=("hsn_code", "country"),
                    name="epcg_hsn_rate_unique_live")],
            },
        ),
    ]
