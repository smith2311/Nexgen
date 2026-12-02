from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("reconciliation", "0020_activity_log_and_created_at"),
    ]

    operations = [
        migrations.AddField(
            model_name="reconimportjob",
            name="vertical_names",
            field=models.JSONField(blank=True, default=list),
        ),
    ]
