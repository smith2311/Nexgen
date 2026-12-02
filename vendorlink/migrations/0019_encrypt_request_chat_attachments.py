from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("vendorlink", "0018_encrypt_request_chat_messages")]

    operations = [
        migrations.AddField(
            model_name="vendorrequestconversationattachment",
            name="encrypted",
            field=models.BooleanField(default=False),
        ),
    ]
