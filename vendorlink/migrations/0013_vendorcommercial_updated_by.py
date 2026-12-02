from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("vendorlink", "0012_zoommeeting_url_fields"),
    ]

    operations = [
        migrations.AddField(
            model_name="vendorcommercial",
            name="updated_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=models.SET_NULL,
                related_name="vendor_commercials_updated",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
    ]
