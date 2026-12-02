"""Encrypted model fields used for sensitive VendorLink conversation data.

The key is derived from ``SECRET_KEY``. Two rules the 1 Dec 2026 chat test
added, after finding that neither held:

* **A key that is not a secret is refused.** ``core/settings.py`` falls back to
  a literal written in the source when ``SECRET_KEY`` is unset, and data sealed
  with a published key is not encrypted in any useful sense. Encrypting or
  decrypting with it now raises instead of pretending.
* **A key can be retired.** ``VENDORLINK_CHAT_FALLBACK_KEYS`` holds previous
  ``SECRET_KEY`` values: reads try the current key and then each of those, so
  rotating the key does not strand existing conversations. Writes always use
  the current key, so the fallbacks drain as rows are rewritten.

A value that cannot be decrypted with any of them is shown as a short notice.
It used to be returned raw, which put ``gAAAAABk…`` on screen where the message
should be — unreadable either way, but indistinguishable from a real message.
"""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import models

#: What ``core/settings.py`` uses when SECRET_KEY is unset. Published, so useless as a key.
PUBLIC_DEFAULT_SECRET = "unsafe-default-secret"

#: Shown in place of a message no available key can open.
UNREADABLE_NOTICE = "[This message cannot be read: it was encrypted with a different key.]"

#: Every Fernet token starts with this (version byte 0x80 + a zero-padded
#: timestamp). Anything else in the column predates encryption — see migration
#: 0018, which sealed the rows that existed then — and is shown as written.
_TOKEN_PREFIX = "gAAAAA"


def _key_from(secret):
    """The Fernet key for one secret."""
    return base64.urlsafe_b64encode(hashlib.sha256(str(secret).encode("utf-8")).digest())


def _usable_secret():
    secret = getattr(settings, "SECRET_KEY", "") or ""
    if not secret or secret == PUBLIC_DEFAULT_SECRET:
        raise ImproperlyConfigured(
            "VendorLink conversations are encrypted with SECRET_KEY, but SECRET_KEY is "
            f"{'unset' if not secret else 'the placeholder from core/settings.py'}. "
            "Set a real SECRET_KEY (see .env.example) before using VendorLink chat."
        )
    return secret


def _fernet():
    """The cipher used to WRITE: the current key only."""
    return Fernet(_key_from(_usable_secret()))


def _fernet_chain():
    """The cipher used to READ: the current key, then any retired keys.

    ``MultiFernet`` encrypts with the first key and decrypts with any, so this
    is also safe to write with — but writes go through :func:`_fernet` so a
    retired key can never be used to seal something new.
    """
    secret = _usable_secret()
    keys = [Fernet(_key_from(secret))]
    for retired in getattr(settings, "VENDORLINK_CHAT_FALLBACK_KEYS", ()) or ():
        if retired and retired != secret:
            keys.append(Fernet(_key_from(retired)))
    return MultiFernet(keys)


def decrypt_bytes(raw):
    """Plaintext for ``raw``, trying the current key and then the retired ones."""
    return _fernet_chain().decrypt(raw)


class EncryptedTextField(models.TextField):
    """TextField that encrypts values before they are written to the database."""

    description = "Encrypted text"

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        if value in (None, ""):
            return value
        return _fernet().encrypt(str(value).encode("utf-8")).decode("ascii")

    def from_db_value(self, value, expression, connection):
        if value in (None, ""):
            return value
        text = str(value)
        if not text.startswith(_TOKEN_PREFIX):
            # Written before this column was encrypted; show it as it stands.
            return text
        try:
            return decrypt_bytes(text.encode("ascii")).decode("utf-8")
        except (InvalidToken, ValueError, UnicodeError):
            return UNREADABLE_NOTICE
