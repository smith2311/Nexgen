"""
Add ReconRecord.RulesVersion — the stale-rules guard.

Stores the SHA-256 fingerprint of the classifier (classify.py +
billing_types.py + sales_types.py + the active master rows + the B2CL
threshold) that was in force when the row was last classified. A NULL means
"last touched before this column existed", which counts as stale on the
dashboard until the next re-run picks it up.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("reconciliation", "0008_upload_date_and_pending_remark"),
    ]

    operations = [
        migrations.AddField(
            model_name="reconrecord",
            name="RulesVersion",
            field=models.CharField(blank=True, max_length=64, null=True),
        ),
    ]
