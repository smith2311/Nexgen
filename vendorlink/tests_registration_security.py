"""Public registration: Turnstile, rate limits and code handling (local, gitignored).

Cloudflare is never called: ``requests.post`` is mocked. The email checks that
look up DNS are mocked too, and the cache is a fresh in-memory one per test.
"""
import re
import time
from unittest import mock

from django.core import mail
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import NoReverseMatch, reverse

from vendorlink import views
from vendorlink.models import Vendor

SEND = "vendorlink:send_otp"
VERIFY = "vendorlink:verify_otp"


def _cloudflare(success=True):
    response = mock.Mock()
    response.json.return_value = {"success": success}
    return mock.patch("requests.post", return_value=response)


@override_settings(
    CLOUDFLARE_TURNSTILE_SITE_KEY="site-key-for-tests",
    CLOUDFLARE_SECRET_KEY="secret-for-tests",
    TURNSTILE_SITE_KEY="",
    TURNSTILE_SECRET_KEY="",
    VENDORLINK_TRUSTED_PROXY_HOPS="1",
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                        "LOCATION": "vendorlink-registration-tests"}},
)
class RegistrationSecurityTests(TestCase):
    def setUp(self):
        cache.clear()
        patcher = mock.patch("vendorlink.forms.validate_vendor_email", return_value=(True, None, None))
        patcher.start()
        self.addCleanup(patcher.stop)

    def _send(self, email="new@vendor.example", client=None, ip="203.0.113.7", token="tok"):
        client = client or self.client
        return client.post(reverse(SEND), {"email": email, "cf-turnstile-response": token},
                           HTTP_X_FORWARDED_FOR=ip, REMOTE_ADDR="10.0.0.2")

    def _code(self):
        return re.search(r"\b(\d{6})\b", mail.outbox[-1].body).group(1)

    # ── Turnstile ────────────────────────────────────────────────────────────
    def test_no_email_when_cloudflare_says_no(self):
        with _cloudflare(success=False):
            response = self._send()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(mail.outbox, [])

    def test_no_email_when_cloudflare_is_unreachable(self):
        with mock.patch("requests.post", side_effect=OSError("timed out")):
            response = self._send()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(mail.outbox, [])

    def test_no_email_and_no_call_without_a_token_or_a_secret(self):
        with _cloudflare() as post:
            self._send(token="")
            with override_settings(CLOUDFLARE_SECRET_KEY=""):
                self._send(email="other@vendor.example")
        post.assert_not_called()
        self.assertEqual(mail.outbox, [])

    def test_the_token_is_checked_server_side_with_the_client_ip_and_a_timeout(self):
        with _cloudflare() as post:
            response = self._send(ip="198.51.100.1, 203.0.113.9")
        self.assertEqual(response.status_code, 200)
        args, kwargs = post.call_args
        self.assertEqual(args[0], views.TURNSTILE_VERIFY_URL)
        self.assertEqual(kwargs["data"]["response"], "tok")
        self.assertEqual(kwargs["data"]["remoteip"], "203.0.113.9")     # right-most, one hop
        self.assertTrue(kwargs["data"]["secret"])
        self.assertLessEqual(kwargs["timeout"], 10)
        self.assertEqual(len(mail.outbox), 1)

    # ── codes ────────────────────────────────────────────────────────────────
    def test_the_session_keeps_only_a_hash_of_the_code(self):
        with _cloudflare():
            self._send()
        stored = self.client.session["reg_otp"]
        self.assertNotIn(self._code(), str(stored))
        self.assertEqual(stored["code_hash"], views._code_hash(self._code()))

    def test_five_wrong_codes_throw_the_code_away(self):
        with _cloudflare():
            self._send()
        code = self._code()
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(5):
            self.client.post(reverse(VERIFY), {"code": wrong})
        response = self.client.post(reverse(VERIFY), {"code": code}).json()
        self.assertFalse(response["ok"])
        self.assertIn("No active code", response["error"])

    def test_a_code_expires_after_ten_minutes(self):
        with _cloudflare():
            self._send()
        code = self._code()
        with mock.patch("vendorlink.views.time.time", return_value=time.time() + 601):
            response = self.client.post(reverse(VERIFY), {"code": code}).json()
        self.assertFalse(response["ok"])
        self.assertIn("expired", response["error"])

    def test_a_code_works_once(self):
        with _cloudflare():
            self._send()
        code = self._code()
        self.assertTrue(self.client.post(reverse(VERIFY), {"code": code}).json()["ok"])
        self.assertTrue(self.client.session["reg_otp"]["verified"])
        again = self.client.post(reverse(VERIFY), {"code": code}).json()
        self.assertFalse(again["ok"])

    # ── rate limits ──────────────────────────────────────────────────────────
    def test_three_codes_per_email_per_hour_whatever_the_session(self):
        with _cloudflare():
            for n in range(3):
                self.assertEqual(self._send(client=Client(), ip=f"203.0.113.{n}").status_code, 200)
            blocked = self._send(client=Client(), ip="203.0.113.50")
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(len(mail.outbox), 3)

    def test_ten_codes_per_ip_per_hour(self):
        with _cloudflare():
            for n in range(10):
                self.assertEqual(self._send(email=f"v{n}@vendor.example", client=Client()).status_code, 200)
            blocked = self._send(email="v99@vendor.example", client=Client())
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(len(mail.outbox), 10)

    def test_the_ip_limit_is_checked_before_cloudflare_is_asked(self):
        with _cloudflare(success=False) as post:
            for n in range(11):
                self._send(email=f"x{n}@vendor.example", client=Client())
        self.assertEqual(post.call_count, 10)

    # ── no account probing ───────────────────────────────────────────────────
    def test_a_registered_address_gets_the_same_answer_and_no_code(self):
        Vendor.objects.create(vendor_name="Known", country="India", email="known@vendor.example",
                              is_active=True)
        with _cloudflare():
            new = self._send(client=Client()).json()
            known_client = Client()
            known = self._send(email="known@vendor.example", client=known_client).json()
        self.assertEqual(new, known)
        self.assertNotIn("reg_otp", known_client.session)
        self.assertIsNone(re.search(r"\b\d{6}\b", mail.outbox[-1].body))

    # ── client IP ────────────────────────────────────────────────────────────
    def test_the_client_ip_honours_the_configured_hops(self):
        request = mock.Mock(META={"HTTP_X_FORWARDED_FOR": "1.1.1.1, 2.2.2.2", "REMOTE_ADDR": "10.0.0.2"})
        self.assertEqual(views._client_ip(request), "2.2.2.2")
        with override_settings(VENDORLINK_TRUSTED_PROXY_HOPS="0"):
            self.assertEqual(views._client_ip(request), "10.0.0.2")
        with override_settings(VENDORLINK_TRUSTED_PROXY_HOPS="2"):
            self.assertEqual(views._client_ip(request), "1.1.1.1")

    # ── the page ─────────────────────────────────────────────────────────────
    def test_the_form_shows_turnstile_and_no_arithmetic_captcha(self):
        page = self.client.get(reverse("vendorlink:vendor_register"))
        self.assertContains(page, 'class="cf-turnstile')
        self.assertContains(page, "site-key-for-tests")
        self.assertContains(page, "challenges.cloudflare.com/turnstile")
        self.assertNotContains(page, "captcha_answer")
        self.assertNotContains(page, "secret-for-tests")
        for name in ("captcha_image", "check_captcha"):
            with self.assertRaises(NoReverseMatch):
                reverse(f"vendorlink:{name}")

    def test_without_a_site_key_the_form_says_verification_is_unavailable(self):
        with override_settings(CLOUDFLARE_TURNSTILE_SITE_KEY=""):
            page = self.client.get(reverse("vendorlink:vendor_register"))
        self.assertNotContains(page, 'class="cf-turnstile')
        self.assertContains(page, "Email verification is unavailable right now")

    def test_submitting_still_requires_a_verified_address(self):
        response = self.client.post(reverse("vendorlink:vendor_register"), {"email": "new@vendor.example"})
        self.assertContains(response, "Please verify your email address before submitting.")


@override_settings(CLOUDFLARE_TURNSTILE_SITE_KEY="", CLOUDFLARE_SECRET_KEY="",
                   TURNSTILE_SITE_KEY="old-site", TURNSTILE_SECRET_KEY="old-secret")
class OlderKeyNamesTests(TestCase):
    def test_the_older_names_still_work_as_a_fallback(self):
        self.assertEqual(views.turnstile_site_key(), "old-site")
        self.assertEqual(views._turnstile_secret(), "old-secret")
