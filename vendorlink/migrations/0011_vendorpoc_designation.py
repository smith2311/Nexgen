from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("vendorlink", "0010_vendor_departmental_pocs")]

    operations = [
        migrations.AddField(
            model_name="vendorpoc",
            name="designation",
            field=models.CharField(default="", max_length=120),
            preserve_default=False,
        ),
    ]
