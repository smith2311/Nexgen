"""Background jobs: job-slot timing on import jobs, and the export job table.

Jobs left queued or running by the code before this one had their own thread,
started the moment they were created. Under the job slots (jobs.py) a queued
job is *started* by the dispatcher — so an old row stuck in "queued" would
suddenly run. They are closed off here as interrupted instead.
"""
import django.db.models.deletion
from django.utils import timezone
from django.conf import settings
from django.db import migrations, models


def close_unfinished_jobs(apps, schema_editor):
    job = apps.get_model("reconciliation", "ReconImportJob")
    job.objects.using(schema_editor.connection.alias).filter(
        state__in=("queued", "running")).update(
        state="error", phase="Interrupted", finished_at=timezone.now(),
        message="Stopped by a server update before it finished. Nothing was saved "
                "— please run it again.")


class Migration(migrations.Migration):

    dependencies = [
        ('reconciliation', '0034_vertical_gstin_registration_type'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='reconimportjob',
            name='heartbeat_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='reconimportjob',
            name='started_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.CreateModel(
            name='ReconExportJob',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(choices=[('records', 'Records export'), ('summary', 'Filing summary'), ('trace', 'Classification trace')], max_length=10)),
                ('format', models.CharField(choices=[('excel', 'Excel'), ('pdf', 'PDF')], default='excel', max_length=10)),
                ('params', models.JSONField(blank=True, default=dict)),
                ('state', models.CharField(choices=[('queued', 'Queued'), ('running', 'Running'), ('done', 'Done'), ('error', 'Failed')], default='queued', max_length=10)),
                ('phase', models.CharField(blank=True, default='', max_length=80)),
                ('done', models.IntegerField(default=0)),
                ('total', models.IntegerField(default=0)),
                ('rows', models.IntegerField(default=0)),
                ('message', models.TextField(blank=True, default='')),
                ('cancel_requested', models.BooleanField(default=False)),
                ('result_path', models.CharField(blank=True, default='', max_length=500)),
                ('filename', models.CharField(blank=True, default='', max_length=260)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('started_at', models.DateTimeField(blank=True, null=True)),
                ('heartbeat_at', models.DateTimeField(blank=True, null=True)),
                ('finished_at', models.DateTimeField(blank=True, null=True)),
                ('downloaded_at', models.DateTimeField(blank=True, null=True)),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='recon_export_jobs', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'verbose_name': 'export job',
                'db_table': 'recon_export_jobs',
                'ordering': ['-created_at'],
                'indexes': [models.Index(fields=['state', 'created_at'], name='recon_export_state_idx')],
            },
        ),
        migrations.RunPython(close_unfinished_jobs, migrations.RunPython.noop),
    ]
