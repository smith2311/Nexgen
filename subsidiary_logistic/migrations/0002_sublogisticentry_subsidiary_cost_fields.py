"""Align SubLogisticEntry with the legacy SubsidiaryLogCost report.

`operational_cost` is RENAMED to `wh_cost`, not dropped and re-added.
makemigrations proposed RemoveField + AddField, which is destructive: it would
have discarded the warehouse cost on every existing row. A rename keeps the
column and its data in place, which is the whole point — that column already
holds the warehouse figure the Overall % formula needs.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("subsidiary_logistic", "0001_initial"),
    ]

    operations = [
        # ── the data-preserving rename ──
        migrations.RenameField(
            model_name="sublogisticentry",
            old_name="operational_cost",
            new_name="wh_cost",
        ),
        migrations.AlterField(
            model_name="sublogisticentry",
            name="wh_cost",
            field=models.DecimalField(
                blank=True, decimal_places=2, max_digits=12, null=True,
                verbose_name="Warehouse Cost",
            ),
        ),

        # ── columns the legacy report has and this model lacked ──
        migrations.AddField(
            model_name="sublogisticentry",
            name="subsidiary_name",
            field=models.CharField(
                blank=True, max_length=200, null=True,
                verbose_name="Name of Subsidiary",
            ),
        ),
        migrations.AddField(
            model_name="sublogisticentry",
            name="import_cha_cost",
            field=models.DecimalField(
                blank=True, decimal_places=2, max_digits=12, null=True,
                verbose_name="Import CHA Cost",
            ),
        ),
        migrations.AddField(
            model_name="sublogisticentry",
            name="wh_type",
            field=models.CharField(
                blank=True, choices=[("Own", "Own"), ("3PL", "3PL")],
                max_length=10, null=True, verbose_name="WH (Own / 3PL)",
            ),
        ),
        migrations.AlterField(
            model_name="sublogisticentry",
            name="ob_logistics_cost",
            field=models.DecimalField(
                blank=True, decimal_places=2, max_digits=12, null=True,
                verbose_name="OB Logistics Cost",
            ),
        ),

        # ── indexes for the dashboard's filters and grouping ──
        migrations.AddIndex(
            model_name="sublogisticentry",
            index=models.Index(fields=["country"], name="sub_log_country_idx"),
        ),
        migrations.AddIndex(
            model_name="sublogisticentry",
            index=models.Index(fields=["period_date"], name="sub_log_period_idx"),
        ),
        migrations.AddIndex(
            model_name="sublogisticentry",
            index=models.Index(fields=["subsidiary_name"],
                               name="sub_log_subsidiary_idx"),
        ),
        migrations.AddIndex(
            model_name="sublogisticentry",
            index=models.Index(fields=["subsidiary_name", "country"],
                               name="sub_log_sub_ctry_idx"),
        ),
    ]
