from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import vendorlink.models


class Migration(migrations.Migration):
    dependencies = [
        ("vendorlink", "0015_vendorbid_conversation"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="VendorRequestConversation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("vendor_request", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="conversation", to="vendorlink.vendorrequest")),
            ],
        ),
        migrations.CreateModel(
            name="VendorRequestConversationMessage",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("sender_name", models.CharField(max_length=200)),
                ("body", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("conversation", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="messages", to="vendorlink.vendorrequestconversation")),
                ("recipient", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="request_chat_messages_received", to=settings.AUTH_USER_MODEL)),
                ("sender", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="request_chat_messages_sent", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["created_at", "pk"]},
        ),
        migrations.CreateModel(
            name="VendorRequestConversationAttachment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("file", models.FileField(upload_to=vendorlink.models.request_chat_attachment_path)),
                ("original_name", models.CharField(max_length=255)),
                ("content_type", models.CharField(blank=True, max_length=150)),
                ("size", models.PositiveBigIntegerField(default=0)),
                ("uploaded_at", models.DateTimeField(auto_now_add=True)),
                ("message", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="attachments", to="vendorlink.vendorrequestconversationmessage")),
            ],
            options={"ordering": ["uploaded_at", "pk"]},
        ),
        migrations.AddIndex(
            model_name="vendorrequestconversationmessage",
            index=models.Index(fields=["conversation", "created_at"], name="vendorlink_rchat_created_idx"),
        ),
    ]
