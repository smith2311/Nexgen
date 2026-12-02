"""VendorLink chat: who may read what, and what is stored where.

Written from the 1 Dec 2026 manual test, which found five problems:

1. the per-bid thread stored its messages and files in clear;
2. both threads' files sat under ``media/`` and were served to anyone holding
   the address, with no login;
3. every VendorLink user was listed as a private-message recipient, including
   people who cannot open that request's chat at all — the message was accepted
   and then never seen;
4. a vendor could privately message a competing vendor on the same request;
5. a wrong or missing ``SECRET_KEY`` was silent: the raw token was shown as if
   it were the message, and a retired key could never be read.

Kept as a flat ``tests_*.py`` module because the repository ignores ``tests/``.
"""
import os

from cryptography.fernet import Fernet
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse

from vendorlink import fields as vlfields
from vendorlink.models import (VendorBid, VendorBidMessage, VendorBidMessageAttachment, VendorRegistration,
                               VendorRequest, VendorRequestConversationAttachment,
                               VendorRequestConversationMessage)

SECRET = "test-secret-key-for-chat-encryption"


def _upload(name, text, content_type="text/plain"):
    from django.core.files.uploadedfile import SimpleUploadedFile
    return SimpleUploadedFile(name, text.encode(), content_type=content_type)


# MEDIA_ROOT is deliberately NOT overridden: Django calls a FileField's
# ``storage`` callable once, when the model class is built, so an override here
# could not move the files anyway. The attachments therefore land in the real
# PRIVATE_MEDIA_ROOT — which is the thing being asserted — and tearDown deletes
# every file the test wrote (the rows themselves roll back with the transaction).
@override_settings(SECRET_KEY=SECRET)
class ChatPrivacyTests(TestCase):

    def tearDown(self):
        for model in (VendorRequestConversationAttachment, VendorBidMessageAttachment):
            for attachment in model.objects.all():
                attachment.file.delete(save=False)
        super().tearDown()

    def setUp(self):
        User = get_user_model()

        def user(name, group, email=None):
            u = User.objects.create_user(name, email or f"{name}@merillife.com", "pw")
            u.groups.add(Group.objects.get_or_create(name=group)[0])
            return u

        self.requester = user("buyer", "VendorLink User")
        self.admin = user("vladmin", "VendorLink Admin")
        # A VendorLink user who did NOT raise this request: cannot open its chat.
        self.outsider_staff = user("otherstaff", "VendorLink User")
        self.vendor_a = user("vendora", "VendorUser", email="a@vendor.example")
        self.vendor_b = user("vendorb", "VendorUser", email="b@vendor.example")

        self.request = VendorRequest.objects.create(
            subject="Pallets", country="India", raised_by=self.requester,
            recipients="a@vendor.example,b@vendor.example", recipient_count=2)
        self.bids = {}
        for tag, who in (("a", self.vendor_a), ("b", self.vendor_b)):
            reg = VendorRegistration.objects.create(
                vendor_name=f"Vendor {tag.upper()}", country="India", contact_person="QA",
                email=who.email, status=VendorRegistration.STATUS_APPROVED, reviewed_by=self.admin)
            self.bids[tag] = VendorBid.objects.create(
                vendor_request=self.request, submitted_by=who, vendor_registration=reg,
                currency="INR", storage_cost=100)

        self.data_url = reverse("vendorlink:request_chat_data", args=[self.request.pk])
        self.send_url = reverse("vendorlink:request_chat_send", args=[self.request.pk])

    # ── helpers ──────────────────────────────────────────────────────────
    def _send(self, who, body, recipient=None, upload=None):
        self.client.force_login(who)
        data = {"body": body}
        if recipient is not None:
            data["recipient"] = str(recipient.pk)
        if upload is not None:
            data["attachments"] = upload
        return self.client.post(self.send_url, data, HTTP_X_REQUESTED_WITH="XMLHttpRequest")

    def _chat(self, who):
        self.client.force_login(who)
        return self.client.get(self.data_url)

    # ── 3. the recipient list only holds people who can open this chat ───
    def test_a_staff_member_who_cannot_open_the_chat_is_not_a_participant(self):
        listed = {p["id"] for p in self._chat(self.requester).json()["participants"]}
        self.assertIn(self.admin.pk, listed)
        self.assertIn(self.vendor_a.pk, listed)
        self.assertNotIn(self.outsider_staff.pk, listed)
        self.client.force_login(self.outsider_staff)
        self.assertEqual(self.client.get(self.data_url).status_code, 404)

    def test_a_private_message_to_someone_who_cannot_open_the_chat_is_refused(self):
        response = self._send(self.vendor_a, "hello", recipient=self.outsider_staff)
        self.assertEqual(response.status_code, 400)
        self.assertIn("not part of this request", response.json()["error"])

    # ── 4. vendors may not privately message each other ──────────────────
    def test_a_vendor_cannot_privately_message_a_competing_vendor(self):
        response = self._send(self.vendor_a, "let us agree on a price", recipient=self.vendor_b)
        self.assertEqual(response.status_code, 400)
        self.assertIn("buyer", response.json()["error"].lower())
        self.assertFalse(VendorRequestConversationMessage.objects.filter(recipient=self.vendor_b).exists())

    def test_a_vendor_may_still_privately_message_the_buyer_and_an_admin(self):
        for target in (self.requester, self.admin):
            with self.subTest(target=target.username):
                response = self._send(self.vendor_a, "a question for you", recipient=target)
                self.assertEqual(response.status_code, 200, response.content[:200])
                self.assertTrue(response.json()["message"]["private"])

    def test_the_buyer_may_still_privately_message_one_vendor(self):
        response = self._send(self.requester, "about your bid", recipient=self.vendor_a)
        self.assertEqual(response.status_code, 200, response.content[:200])

    def test_a_vendor_is_offered_only_the_buyer_side_as_a_private_recipient(self):
        people = self._chat(self.vendor_a).json()["participants"]
        offered = {p["id"] for p in people if p["can_receive_private"]}
        self.assertIn(self.requester.pk, offered)
        self.assertIn(self.admin.pk, offered)
        self.assertNotIn(self.vendor_b.pk, offered)          # the competitor is visible, not messageable
        self.assertIn(self.vendor_b.pk, {p["id"] for p in people})
        staff = self._chat(self.requester).json()["participants"]
        self.assertIn(self.vendor_a.pk, {p["id"] for p in staff if p["can_receive_private"]})

    # ── the private message itself stays private (regression guard) ──────
    def test_a_private_message_and_its_file_reach_nobody_else(self):
        secret, secret_file = "PRIVATE-TEXT-X1", "PRIVATE-FILE-X1"
        sent = self._send(self.requester, secret, recipient=self.vendor_a,
                          upload=_upload("secret.txt", secret_file))
        self.assertEqual(sent.status_code, 200, sent.content[:200])
        url = sent.json()["message"]["attachments"][0]["download_url"]
        for who, can_read in ((self.requester, True), (self.vendor_a, True),
                              (self.vendor_b, False), (self.admin, False)):
            with self.subTest(user=who.username):
                self.assertEqual(secret in self._chat(who).content.decode(), can_read)
                self.client.force_login(who)
                self.assertEqual(self.client.get(url).status_code, 200 if can_read else 404)

    # ── 1. the per-bid thread is encrypted, like the request chat ────────
    def test_a_bid_thread_message_is_encrypted_in_the_database(self):
        self.client.force_login(self.vendor_a)
        body = "BID-THREAD-SECRET-X2"
        response = self.client.post(
            reverse("vendorlink:bid_message_send", args=[self.bids["a"].pk]),
            {"body": body, "attachments": _upload("bid.txt", "BID-FILE-SECRET-X2")},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(response.status_code, 200, response.content[:200])

        with connection.cursor() as cursor:
            cursor.execute("select body from vendorlink_vendorbidmessage where id = %s",
                           [VendorBidMessage.objects.get().pk])
            stored = cursor.fetchone()[0]
        self.assertTrue(stored.startswith("gAAAAA"), stored[:40])
        self.assertNotIn(body, stored)
        self.assertEqual(VendorBidMessage.objects.get().body, body)   # reads back correctly

        attachment = VendorBidMessageAttachment.objects.get()
        self.assertTrue(attachment.encrypted)
        with open(attachment.file.path, "rb") as handle:
            raw = handle.read()
        self.assertNotIn(b"BID-FILE-SECRET-X2", raw)
        download = self.client.get(reverse("vendorlink:bid_message_attachment", args=[attachment.pk]))
        self.assertEqual(b"".join(download.streaming_content), b"BID-FILE-SECRET-X2")

    # ── 2. chat files are not reachable from /media/ ─────────────────────
    def test_chat_files_are_stored_privately_and_not_served_from_media(self):
        self._send(self.requester, "see this", recipient=self.vendor_a,
                   upload=_upload("req.txt", "REQ-FILE-SECRET-X3"))
        self.client.force_login(self.vendor_a)
        self.client.post(reverse("vendorlink:bid_message_send", args=[self.bids["a"].pk]),
                         {"body": "x", "attachments": _upload("bid.txt", "BID-FILE-SECRET-X3")},
                         HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        private_root = os.path.realpath(str(settings.PRIVATE_MEDIA_ROOT))
        for attachment in (VendorRequestConversationAttachment.objects.get(),
                           VendorBidMessageAttachment.objects.get()):
            with self.subTest(file=attachment.file.name):
                self.assertTrue(os.path.realpath(attachment.file.path).startswith(private_root),
                                f"{attachment.file.path} is not under PRIVATE_MEDIA_ROOT")
                served = self.client.get(f"/media/{attachment.file.name}")
                self.assertEqual(served.status_code, 404)

    # ── 5. key handling ──────────────────────────────────────────────────
    def test_the_public_default_secret_key_is_refused(self):
        with override_settings(SECRET_KEY="unsafe-default-secret"):
            with self.assertRaises(ImproperlyConfigured):
                vlfields._fernet()
        with override_settings(SECRET_KEY=""):
            with self.assertRaises(ImproperlyConfigured):
                vlfields._fernet()

    def test_a_message_from_a_retired_key_is_still_readable_after_rotation(self):
        self._send(self.requester, "written with the old key")
        message = VendorRequestConversationMessage.objects.get()
        with override_settings(SECRET_KEY="a-brand-new-rotated-key",
                               VENDORLINK_CHAT_FALLBACK_KEYS=[SECRET]):
            self.assertEqual(VendorRequestConversationMessage.objects.get(pk=message.pk).body,
                             "written with the old key")

    def test_an_unreadable_message_says_so_instead_of_showing_the_raw_token(self):
        self._send(self.requester, "written with the old key")
        message = VendorRequestConversationMessage.objects.get()
        with override_settings(SECRET_KEY="a-key-nobody-kept", VENDORLINK_CHAT_FALLBACK_KEYS=[]):
            shown = VendorRequestConversationMessage.objects.get(pk=message.pk).body
        self.assertNotIn("gAAAAA", shown)
        self.assertIn("cannot be read", shown.lower())

    def test_text_written_before_encryption_is_still_shown(self):
        """A row from before migration 0018 is plain text, not a token: show it as-is."""
        self._send(self.requester, "x")
        message = VendorRequestConversationMessage.objects.get()
        with connection.cursor() as cursor:
            cursor.execute("update vendorlink_vendorrequestconversationmessage set body = %s where id = %s",
                           ["a legacy plain-text message", message.pk])
        self.assertEqual(VendorRequestConversationMessage.objects.get(pk=message.pk).body,
                         "a legacy plain-text message")

    def test_a_retired_key_also_opens_an_old_attachment(self):
        sent = self._send(self.requester, "file", recipient=self.vendor_a,
                          upload=_upload("old.txt", "OLD-KEY-FILE-X4"))
        url = sent.json()["message"]["attachments"][0]["download_url"]
        with override_settings(SECRET_KEY="rotated-away", VENDORLINK_CHAT_FALLBACK_KEYS=[SECRET]):
            self.client.force_login(self.vendor_a)
            download = self.client.get(url)
            self.assertEqual(download.status_code, 200)
            self.assertEqual(b"".join(download.streaming_content), b"OLD-KEY-FILE-X4")


class FernetChainTests(TestCase):
    """The reading cipher accepts the current key and any retired key."""

    def test_the_chain_reads_both_and_writes_with_the_current_key(self):
        with override_settings(SECRET_KEY="key-two", VENDORLINK_CHAT_FALLBACK_KEYS=["key-one"]):
            old = Fernet(vlfields._key_from("key-one")).encrypt(b"from the old key")
            new = vlfields._fernet().encrypt(b"from the new key")
            chain = vlfields._fernet_chain()
            self.assertEqual(chain.decrypt(old), b"from the old key")
            self.assertEqual(chain.decrypt(new), b"from the new key")
            # what _fernet() writes must be readable by the current key alone
            self.assertEqual(Fernet(vlfields._key_from("key-two")).decrypt(new), b"from the new key")
