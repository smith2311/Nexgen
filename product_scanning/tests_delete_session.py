"""
Product Scanning — Delete session (Product Scanner role)
─────────────────────────────────────────────────────────────────────────────
Delete removes an Ongoing/Awaiting session with everything scanned in it, so
these check the guard rails rather than the happy path alone:

  1. Only Product Scanner (or superuser) may delete; warehouse users may not.
  2. A reason is required; Completed (closed) sessions cannot be deleted.
  3. After delete: products gone, one audit row kept, mail sent with the reason.
  4. A bare REST DELETE cannot sidestep any of the above.
"""
from django.contrib.auth.models import Group, User
from django.core import mail
from django.test import TestCase, override_settings

from . import notification_service
from .models import AuditLog, Batch, Hospital, Notification, ScannedProduct, ScanningSession

URL = "/product_scanning/api/sessions/delete_session/"


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", SITE_URL="http://testserver")
class DeleteSessionTests(TestCase):
    def setUp(self):
        # Send mail inline so the test can read the outbox
        self._async = notification_service._send_emails_async
        notification_service._send_emails_async = notification_service._do_send

        self.scanner = User.objects.create_user("ps", "ps@merillife.com", "x")
        self.scanner.groups.add(Group.objects.create(name="Product Scanner"))
        self.warehouse = User.objects.create_user("wh", "wh@merillife.com", "x")
        self.warehouse.groups.add(Group.objects.create(name="PS Warehouse"))
        self.rep = User.objects.create_user("rep", "rep@merillife.com", "x", first_name="Ravi", last_name="Rep")
        self.rep.groups.add(Group.objects.create(name="PS Salesperson"))

        hospital = Hospital.objects.create(name="City Hospital", sap_code="H001")
        batch = Batch.objects.create(batch_id="031126-RE-H001", hospital=hospital, created_by=self.rep)
        self.session = ScanningSession.objects.create(
            batch=batch, hospital=hospital, scanned_by=self.rep, session_key="sess-del", status="completed"
        )
        ScannedProduct.objects.create(
            scanning_session=self.session, serial_number="CM30BMB31019",
            qr_data="01189042249013361727031021CM30BMB31019",
        )

    def tearDown(self):
        notification_service._send_emails_async = self._async

    def post(self, user, **data):
        self.client.force_login(user)
        return self.client.post(URL, {"session_key": "sess-del", **data}, content_type="application/json")

    def test_product_scanner_deletes_with_reason(self):
        resp = self.post(self.scanner, reason="Duplicate <b>session</b>")
        self.assertEqual(resp.status_code, 200, resp.content)

        self.assertFalse(ScanningSession.objects.filter(session_key="sess-del").exists())
        self.assertEqual(ScannedProduct.objects.count(), 0)

        log = AuditLog.objects.get(action="session_deleted")
        self.assertIsNone(log.session)
        self.assertEqual((log.performed_by, log.old_status, log.new_status), (self.scanner, "completed", "deleted"))
        self.assertIn("031126-RE-H001", log.description)
        self.assertIn("Duplicate <b>session</b>", log.description)

        recipients = {r for m in mail.outbox for r in m.to}
        self.assertTrue({"wh@merillife.com", "rep@merillife.com"} <= recipients)
        msg = mail.outbox[0]
        self.assertIn("Session Deleted", msg.subject)
        self.assertIn("Duplicate <b>session</b>", msg.body)
        html = msg.alternatives[0][0]
        self.assertIn("Duplicate &lt;b&gt;session&lt;/b&gt;", html)     # reason is escaped in the HTML mail
        self.assertIn("Ravi Rep", html)

        self.assertTrue(Notification.objects.filter(recipient=self.rep, title__startswith="Session deleted").exists())

    def test_ongoing_and_on_hold_can_be_deleted(self):
        for st in ("active", "on_hold"):
            ScanningSession.objects.filter(pk=self.session.pk).update(status=st)
            resp = self.post(self.scanner, reason="Wrong hospital")
            self.assertEqual(resp.status_code, 200, (st, resp.content))
            self.session.pk = None
            self.session.status = "completed"
            self.session.save()

    def test_other_roles_cannot_delete(self):
        resp = self.post(self.warehouse, reason="Duplicate")
        self.assertEqual(resp.status_code, 403)
        self.assertTrue(ScanningSession.objects.filter(session_key="sess-del").exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_reason_is_required(self):
        resp = self.post(self.scanner, reason="   ")
        self.assertEqual(resp.status_code, 400)
        self.assertTrue(ScanningSession.objects.filter(session_key="sess-del").exists())

    def test_closed_session_cannot_be_deleted(self):
        ScanningSession.objects.filter(pk=self.session.pk).update(status="closed")
        resp = self.post(self.scanner, reason="Duplicate")
        self.assertEqual(resp.status_code, 400)
        self.assertTrue(ScanningSession.objects.filter(session_key="sess-del").exists())

    def test_bare_rest_delete_is_blocked(self):
        self.client.force_login(self.warehouse)
        resp = self.client.delete(f"/product_scanning/api/sessions/{self.session.pk}/")
        self.assertEqual(resp.status_code, 405)
        self.assertTrue(ScanningSession.objects.filter(pk=self.session.pk).exists())

    def test_dashboard_shows_delete_only_to_product_scanner(self):
        self.client.force_login(self.scanner)
        self.assertContains(self.client.get("/product_scanning/dashboard/"), '"canDeleteSessions":true')
        self.client.force_login(self.warehouse)
        self.assertContains(self.client.get("/product_scanning/dashboard/"), '"canDeleteSessions":false')
