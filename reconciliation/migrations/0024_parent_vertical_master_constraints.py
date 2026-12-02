"""Add parent-code guarantees after the master consolidation has committed."""
from django.db import migrations, models
from django.db.models.functions import Lower


class Migration(migrations.Migration):

    dependencies = [
        ("reconciliation", "0023_parent_vertical_master_only"),
    ]

    operations = [
        migrations.RemoveIndex(
            model_name="reconverticalmaster",
            name="recon_vertical_code_idx",
        ),
        migrations.AddIndex(
            model_name="reconverticalmaster",
            index=models.Index(fields=["code"], name="recon_vertical_parent_idx"),
        ),
        migrations.AddConstraint(
            model_name="reconverticalmaster",
            constraint=models.UniqueConstraint(Lower("code"), name="recon_vertical_code_ci_unique"),
        ),
    ]
