"""
Returns marked on the dashboard, the audit log, edit stamps on consumption, and
the "3PL Consignment Admin" group.

Members of that group (and superusers) may edit a submitted surgery use,
return or hand-entered delivery note (threepl_consignment/access.py). The group
starts empty; IT adds people to it in Django admin. Like 0003, the reverse
leaves the group in place so a rollback never strips anyone silently.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


ADMIN_GROUP = "3PL Consignment Admin"


def create_admin_group(apps, schema_editor):
    apps.get_model("auth", "Group").objects.get_or_create(name=ADMIN_GROUP)


class Migration(migrations.Migration):

    dependencies = [
        ('threepl_consignment', '0006_spain_east_europe_salespeople'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [
        migrations.AddField(
            model_name='consumption',
            name='edited_at',
            field=models.DateTimeField(blank=True, help_text='Last changed by a 3PL admin', null=True),
        ),
        migrations.AddField(
            model_name='consumption',
            name='edited_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='threepl_consumption_edits', to=settings.AUTH_USER_MODEL),
        ),
        migrations.CreateModel(
            name='AuditLog',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('at', models.DateTimeField(auto_now_add=True)),
                ('username', models.CharField(blank=True, default='', help_text='Kept if the user is removed', max_length=150)),
                ('action', models.CharField(choices=[('upload', 'Report or sheet uploaded'), ('upload_deleted', 'Upload deleted'), ('note_entered', 'Delivery note entered'), ('note_edited', 'Delivery note edited'), ('note_salesperson', 'Delivery note salesperson set'), ('account_salesperson', 'Account salesperson set'), ('salesperson_saved', 'Salesperson saved'), ('reminders_sent', 'Reminders sent'), ('documents_added', 'Documents attached'), ('document_removed', 'Document removed'), ('consignee_changed', 'Consignee changed'), ('use_recorded', 'Surgery use recorded'), ('use_edited', 'Surgery use edited'), ('use_voided', 'Surgery use voided'), ('return_marked', 'Return marked'), ('return_edited', 'Return edited'), ('return_voided', 'Return voided'), ('lot_expiry', 'Lot expiry set'), ('report_exported', 'Report downloaded')], max_length=30)),
                ('target', models.CharField(blank=True, default='', help_text='What it was done to', max_length=255)),
                ('summary', models.CharField(blank=True, default='', max_length=500)),
                ('changes', models.JSONField(blank=True, default=dict, help_text='field → [before, after]')),
                ('user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='threepl_audit', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'verbose_name': 'Audit log entry',
                'verbose_name_plural': 'Audit log',
                'ordering': ['-at', '-id'],
                'indexes': [models.Index(fields=['at'], name='threepl_con_at_af0eba_idx'), models.Index(fields=['action', 'at'], name='threepl_con_action_900275_idx'), models.Index(fields=['user', 'at'], name='threepl_con_user_id_50598f_idx')],
            },
        ),
        migrations.CreateModel(
            name='StockReturn',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('item_code', models.CharField(max_length=50)),
                ('item_description', models.CharField(blank=True, default='', max_length=255)),
                ('lot', models.CharField(blank=True, default='', max_length=100)),
                ('serial_number', models.CharField(blank=True, default='', max_length=100)),
                ('quantity', models.PositiveIntegerField(default=1)),
                ('return_date', models.DateField(help_text='Day the hospital handed it back')),
                ('reason', models.CharField(blank=True, default='', max_length=500)),
                ('label_data', models.TextField(blank=True, default='', help_text='Raw GS1 label scan, when one was scanned')),
                ('recorded_at', models.DateTimeField(auto_now_add=True)),
                ('edited_at', models.DateTimeField(blank=True, help_text='Last changed by a 3PL admin', null=True)),
                ('voided', models.BooleanField(default=False)),
                ('void_reason', models.CharField(blank=True, default='', max_length=255)),
                ('voided_at', models.DateTimeField(blank=True, null=True)),
                ('consignee', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='returns', to='threepl_consignment.consignee')),
                ('edited_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='threepl_return_edits', to=settings.AUTH_USER_MODEL)),
                ('recorded_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='threepl_returns', to=settings.AUTH_USER_MODEL)),
                ('voided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='threepl_return_voids', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'verbose_name': 'Return',
                'verbose_name_plural': 'Returns',
                'ordering': ['-return_date', '-id'],
                'indexes': [models.Index(fields=['return_date'], name='threepl_con_return__00e741_idx'), models.Index(fields=['consignee', 'return_date'], name='threepl_con_consign_1a506f_idx'), models.Index(fields=['item_code', 'lot'], name='threepl_con_item_co_4a5514_idx')],
            },
        ),
        migrations.RunPython(create_admin_group, migrations.RunPython.noop),
    ]
