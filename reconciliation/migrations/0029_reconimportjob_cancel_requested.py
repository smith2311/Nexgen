"""A cancel that arrives while an upload job runs is recorded, not acted on.

Cancelling used to delete the job's stage file immediately, even mid-run. The
running job now checks this flag at safe points and discards its own stage.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [("reconciliation", "0028_reconimportjob_summary")]

    operations = [
        migrations.AddField(
            model_name="reconimportjob",
            name="cancel_requested",
            field=models.BooleanField(default=False),
        ),
    ]
