# Hand-written: the delivery-confirmation table becomes the document table of
# the whole flow (proof of delivery, usage form / PO, sales invoice). RenameModel keeps
# the rows; makemigrations would have dropped and re-created the table.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('meritrack', '0020_threepl_manual_entry_and_delivery_confirmation'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RenameModel('ThreePLDeliveryConfirmation', 'ThreePLDocument'),
        migrations.AlterModelOptions(
            name='threepldocument',
            options={'ordering': ['uploaded_at', 'id'], 'verbose_name': '3PL Document',
                     'verbose_name_plural': '3PL Documents'},
        ),
        # Every file stored so far was a delivery confirmation.
        migrations.AddField(
            model_name='threepldocument',
            name='kind',
            field=models.CharField(choices=[('pod', 'Proof of delivery'), ('usage', 'Usage form / PO'), ('invoice', 'Sales invoice')],
                                   default='pod', max_length=10),
            preserve_default=False,
        ),
        migrations.AlterField(
            model_name='threepldocument',
            name='delivery_note',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE,
                                    related_name='documents', to='meritrack.threepldeliverynote'),
        ),
        migrations.AlterField(
            model_name='threepldocument',
            name='uploaded_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                    related_name='mt_threepl_documents', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='threepldocument',
            name='consignee',
            field=models.ForeignKey(blank=True, help_text='Usage form / sales invoice: the hospital', null=True,
                                    on_delete=django.db.models.deletion.PROTECT, related_name='usage_documents',
                                    to='meritrack.threeplconsignee'),
        ),
        migrations.AddField(
            model_name='threepldocument',
            name='usage_date',
            field=models.DateField(blank=True, help_text='Usage form / sales invoice: the day of surgery use', null=True),
        ),
        migrations.AddIndex(
            model_name='threepldocument',
            index=models.Index(fields=['kind', 'usage_date'], name='mt_3pl_doc_kind_date_idx'),
        ),
        migrations.AlterField(
            model_name='threeplupload',
            name='source',
            field=models.CharField(choices=[('excel', 'Excel upload'), ('manual', 'Manual entry'), ('usage', 'Usage sheet')],
                                   default='excel', max_length=10),
        ),
        migrations.AddField(
            model_name='threeplconsumption',
            name='upload',
            field=models.ForeignKey(blank=True, help_text='The usage sheet it came from; empty when typed in', null=True,
                                    on_delete=django.db.models.deletion.SET_NULL, related_name='consumptions',
                                    to='meritrack.threeplupload'),
        ),
    ]
