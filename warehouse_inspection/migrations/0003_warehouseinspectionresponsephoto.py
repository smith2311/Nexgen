# Generated manually for multiple proof photos per No response.
from django.db import migrations, models
import django.db.models.deletion
import warehouse_inspection.models


class Migration(migrations.Migration):
    dependencies = [
        ('warehouse_inspection', '0002_warehouseinspectionloginlog_and_more'),
    ]

    operations = [
        migrations.CreateModel(
            name='WarehouseInspectionResponsePhoto',
            fields=[
                ('photo_id', models.AutoField(primary_key=True, serialize=False)),
                ('photo', models.ImageField(
                    upload_to='warehouse_inspection/response_photos/%Y/%m/',
                    validators=[warehouse_inspection.models.validate_inspection_photo_size],
                )),
                ('uploaded_by_email', models.EmailField(max_length=254)),
                ('uploaded_at', models.DateTimeField(auto_now_add=True)),
                ('response', models.ForeignKey(
                    blank=True,
                    null=True,
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='photos',
                    to='warehouse_inspection.warehouseinspectionresponse',
                )),
                ('second_response', models.ForeignKey(
                    blank=True,
                    null=True,
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='photos',
                    to='warehouse_inspection.warehouseinspectionsecondresponse',
                )),
            ],
            options={'ordering': ['photo_id']},
        ),
        migrations.AddConstraint(
            model_name='warehouseinspectionresponsephoto',
            constraint=models.CheckConstraint(
                condition=(
                    (models.Q(('response__isnull', False)) & models.Q(('second_response__isnull', True)))
                    | (models.Q(('response__isnull', True)) & models.Q(('second_response__isnull', False)))
                ),
                name='wh_photo_one_response_link',
            ),
        ),
    ]
