from django.db import migrations

from vendorlink.fields import EncryptedTextField


def encrypt_existing_messages(apps, schema_editor):
    from vendorlink.fields import _fernet

    Message = apps.get_model("vendorlink", "VendorRequestConversationMessage")
    cipher = _fernet()
    for message in Message.objects.exclude(body="").iterator():
        message.body = cipher.encrypt(message.body.encode("utf-8")).decode("ascii")
        message.save(update_fields=["body"])


class Migration(migrations.Migration):
    dependencies = [("vendorlink", "0017_alter_vendorrequestconversation_options_and_more")]

    operations = [
        migrations.RunPython(encrypt_existing_messages, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="vendorrequestconversationmessage",
            name="body",
            field=EncryptedTextField(blank=True),
        ),
    ]
