from django.db import migrations, models


class Migration(migrations.Migration):
    """An Admin in the User Master needs no Collective Number; a Buyer still does."""

    dependencies = [
        ("global_service_procurement", "0004_masters_and_attachments"),
    ]

    operations = [
        migrations.AlterField(
            model_name="gspusermaster",
            name="collective_number",
            field=models.CharField(
                blank=True, max_length=50, null=True, unique=True,
                verbose_name="Collective Number",
            ),
        ),
    ]
