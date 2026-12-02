from django.core.files.base import ContentFile
from django.db import migrations


def encrypt_existing_attachments(apps, schema_editor):
    from vendorlink.fields import _fernet

    Attachment = apps.get_model("vendorlink", "VendorRequestConversationAttachment")
    cipher = _fernet()
    for attachment in Attachment.objects.filter(encrypted=False).iterator():
        try:
            raw = attachment.file.read()
        except (FileNotFoundError, OSError, ValueError):
            continue
        name = attachment.file.name.rsplit("/", 1)[-1] + ".enc"
        attachment.file.save(name, ContentFile(cipher.encrypt(raw)), save=False)
        attachment.encrypted = True
        attachment.save(update_fields=["file", "encrypted"])


class Migration(migrations.Migration):
    dependencies = [("vendorlink", "0019_encrypt_request_chat_attachments")]
    operations = [migrations.RunPython(encrypt_existing_attachments, migrations.RunPython.noop)]
