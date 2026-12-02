from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("reconciliation", "0027_backfill_vertical_gstins")]
    operations = [
        migrations.AddField(
            model_name="reconimportjob", name="summary",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
