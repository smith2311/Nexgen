import uuid

from django.db import migrations, models


def populate_tokens(apps, schema_editor):
    Model = apps.get_model("vendorlink", "VendorCommercial")
    for row in Model.objects.filter(submission_token__isnull=True).only("pk").iterator():
        Model.objects.filter(pk=row.pk).update(submission_token=uuid.uuid4())


class Migration(migrations.Migration):

    dependencies = [
        ("vendorlink", "0013_vendorcommercial_updated_by"),
    ]

    operations = [
        migrations.AddField(
            model_name="vendorcommercial",
            name="submission_token",
            field=models.UUIDField(blank=True, editable=False, null=True),
        ),
        migrations.RunPython(
            populate_tokens,
            migrations.RunPython.noop,
        ),
        migrations.AlterField(
            model_name="vendorcommercial",
            name="submission_token",
            field=models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
        ),
    ]
