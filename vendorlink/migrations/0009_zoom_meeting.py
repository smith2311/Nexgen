from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("vendorlink", "0008_vendor_discovery_and_staging"),
    ]

    operations = [
        migrations.CreateModel(
            name="ZoomMeeting",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("topic", models.CharField(max_length=255)),
                ("agenda", models.TextField(blank=True)),
                ("start_time", models.DateTimeField()),
                ("end_time", models.DateTimeField()),
                ("timezone_name", models.CharField(default="Asia/Kolkata", max_length=80)),
                ("zoom_meeting_id", models.CharField(blank=True, db_index=True, max_length=80)),
                ("join_url", models.URLField(blank=True)),
                ("host_url", models.URLField(blank=True)),
                ("status", models.CharField(choices=[("scheduled", "Scheduled"), ("completed", "Completed"), ("cancelled", "Cancelled")], default="scheduled", max_length=20)),
                ("invitees", models.JSONField(blank=True, default=list)),
                ("raw_response", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("completed_at", models.DateTimeField(blank=True, null=True)),
                ("cancelled_at", models.DateTimeField(blank=True, null=True)),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="zoom_meetings_created", to=settings.AUTH_USER_MODEL)),
                ("rescheduled_from", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="rescheduled_meetings", to="vendorlink.zoommeeting")),
                ("vendor_request", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="zoom_meetings", to="vendorlink.vendorrequest")),
            ],
            options={"ordering": ["-start_time", "-id"]},
        ),
        migrations.CreateModel(
            name="ZoomMeetingEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("action", models.CharField(max_length=30)),
                ("details", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="zoom_meeting_events", to=settings.AUTH_USER_MODEL)),
                ("meeting", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="events", to="vendorlink.zoommeeting")),
            ],
            options={"ordering": ["-created_at", "-id"]},
        ),
    ]
