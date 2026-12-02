from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("vendorlink", "0011_vendorpoc_designation"),
    ]

    operations = [
        migrations.AlterField(
            model_name="zoommeeting",
            name="join_url",
            field=models.TextField(blank=True),
        ),
        migrations.AlterField(
            model_name="zoommeeting",
            name="host_url",
            field=models.TextField(blank=True),
        ),
    ]
