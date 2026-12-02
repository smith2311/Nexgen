from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("epcg_license", "0013_part_ii_and_asset_code"),
    ]

    operations = [
        migrations.AddField(
            model_name="epcgmachineryrequirement",
            name="material_code",
            field=models.CharField(blank=True, max_length=60),
        ),
    ]
