import uuid

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import vendorlink.models


class Migration(migrations.Migration):
    dependencies = [
        ("vendorlink", "0014_vendorcommercial_submission_token"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="VendorBidMessage",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("sender_name", models.CharField(max_length=200)),
                ("sender_role", models.CharField(max_length=40)),
                ("body", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("bid", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="messages", to="vendorlink.vendorbid")),
                ("sender", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="vendor_bid_messages", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["created_at", "pk"]},
        ),
        migrations.CreateModel(
            name="VendorBidMessageAttachment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("file", models.FileField(upload_to=vendorlink.models.bid_message_attachment_path)),
                ("original_name", models.CharField(max_length=255)),
                ("content_type", models.CharField(blank=True, max_length=150)),
                ("size", models.PositiveBigIntegerField(default=0)),
                ("uploaded_at", models.DateTimeField(auto_now_add=True)),
                ("message", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="attachments", to="vendorlink.vendorbidmessage")),
            ],
            options={"ordering": ["uploaded_at", "pk"]},
        ),
        migrations.AddIndex(
            model_name="vendorbidmessage",
            index=models.Index(fields=["bid", "created_at"], name="vendorlink_v_bid_id_c6c4ba_idx"),
        ),
    ]
