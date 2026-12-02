"""Conversation files move out of public media; the per-bid thread is encrypted.

Found by the 1 Dec 2026 chat test:

* Both threads' attachments were written under ``MEDIA_ROOT``, which
  ``core/urls.py`` serves to anyone holding the address — no login — so the
  download views' access checks could be stepped around entirely. They now use
  ``private_storage`` (``PRIVATE_MEDIA_ROOT``), which that route refuses.
* The per-bid thread kept its messages and files in clear, while the request
  chat has been encrypted since 0018-0020. It now matches.

Files already written are moved to the private root and sealed here, so the
column, the bytes on disk and the ``encrypted`` flag stay in step.
"""
import os

from django.core.files.base import ContentFile
from django.db import migrations, models

import vendorlink.fields
import vendorlink.models


def _move_to_private(attachment, encrypt):
    """Re-save one attachment through its (now private) storage; True when moved."""
    from vendorlink.fields import _fernet

    try:
        raw = attachment.file.read()
    except (FileNotFoundError, OSError, ValueError):
        return False
    old_path = getattr(attachment.file, "path", None)
    name = attachment.file.name.rsplit("/", 1)[-1]
    if encrypt:
        raw = _fernet().encrypt(raw)
        if not name.endswith(".enc"):
            name += ".enc"
    attachment.file.save(name, ContentFile(raw), save=False)
    if encrypt:
        attachment.encrypted = True
    attachment.save(update_fields=["file", "encrypted"] if encrypt else ["file"])
    if old_path and os.path.isfile(old_path) and os.path.realpath(old_path) != os.path.realpath(attachment.file.path):
        try:
            os.remove(old_path)
        except OSError:
            pass
    return True


def move_existing_files(apps, schema_editor):
    """Request-chat files are already encrypted (0019/0020); bid files are not."""
    for label, encrypt in (("VendorRequestConversationAttachment", False), ("VendorBidMessageAttachment", True)):
        model = apps.get_model("vendorlink", label)
        for attachment in model.objects.iterator():
            if encrypt and getattr(attachment, "encrypted", False):
                continue
            _move_to_private(attachment, encrypt)


def encrypt_existing_bid_messages(apps, schema_editor):
    from vendorlink.fields import _fernet

    Message = apps.get_model("vendorlink", "VendorBidMessage")
    cipher = _fernet()
    for message in Message.objects.exclude(body="").iterator():
        if str(message.body).startswith("gAAAAA"):
            continue
        message.body = cipher.encrypt(str(message.body).encode("utf-8")).decode("ascii")
        message.save(update_fields=["body"])


class Migration(migrations.Migration):
    dependencies = [("vendorlink", "0020_encrypt_existing_request_chat_attachments")]

    operations = [
        migrations.AddField(
            model_name="vendorbidmessageattachment",
            name="encrypted",
            field=models.BooleanField(default=False),
        ),
        migrations.RunPython(encrypt_existing_bid_messages, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="vendorbidmessage",
            name="body",
            field=vendorlink.fields.EncryptedTextField(blank=True),
        ),
        migrations.AlterField(
            model_name="vendorbidmessageattachment",
            name="file",
            field=models.FileField(storage=vendorlink.models.private_storage,
                                   upload_to=vendorlink.models.bid_message_attachment_path),
        ),
        migrations.AlterField(
            model_name="vendorrequestconversationattachment",
            name="file",
            field=models.FileField(storage=vendorlink.models.private_storage,
                                   upload_to=vendorlink.models.request_chat_attachment_path),
        ),
        migrations.RunPython(move_existing_files, migrations.RunPython.noop),
    ]
