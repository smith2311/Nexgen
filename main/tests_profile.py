"""The profile page: what it shows (and doesn't), and each thing on it that saves."""

import io
import shutil
import tempfile

from django.contrib.auth.models import Group, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from PIL import Image
from social_django.models import UserSocialAuth

from .models import UserProfile


def png_bytes():
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (0, 118, 200)).save(buf, format="PNG")
    return buf.getvalue()


class ProfileTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            "pat", "pat@merillife.com", "Old-pass-1234", first_name="Pat", last_name="Lee"
        )
        self.client.force_login(self.user)

    def profile(self):
        return UserProfile.objects.get(user=self.user)

    def make_sso(self):
        UserSocialAuth.objects.create(user=self.user, provider="zoho", uid="pat@merillife.com")


class ProfilePageTests(ProfileTestCase):
    def test_roles_are_not_shown(self):
        self.user.groups.add(*(Group.objects.get_or_create(name=n)[0] for n in ("PS Warehouse", "Recon-Admin")))
        for tab in ("profile", "settings", "security"):
            page = self.client.get(reverse("profile") + f"?tab={tab}")
            self.assertEqual(page.status_code, 200)
            self.assertNotContains(page, "PS Warehouse")
            self.assertNotContains(page, "Recon-Admin")
            self.assertNotContains(page, "Assigned Roles")

    def test_tab_names_old_and_unknown(self):
        self.assertEqual(self.client.get(reverse("profile") + "?tab=notifications").context["active_tab"], "settings")
        self.assertEqual(self.client.get(reverse("profile") + "?tab=nonsense").context["active_tab"], "profile")

    def test_sso_account_gets_no_name_fields_and_no_password_form(self):
        self.make_sso()
        self.user.set_unusable_password()
        self.user.save()
        self.client.force_login(self.user)  # a new password hash ends the old session
        page = self.client.get(reverse("profile"))
        self.assertNotIn("first_name", page.context["details_form"].fields)
        self.assertIsNone(page.context["password_form"])
        self.assertContains(page, "From your Zoho account.")


class ProfileUpdateTests(ProfileTestCase):
    def post(self, **data):
        base = {"phone": "", "designation": "", "department": "", "location": "", "bio": ""}
        return self.client.post(reverse("profile_update"), {**base, **data})

    def test_saves_details(self):
        response = self.post(first_name="Patricia", last_name="Lee", phone="+91 98765 43210", designation="Planner",
                             department="Supply Chain", location="Vapi", bio="Plans stock.")
        self.assertRedirects(response, reverse("profile") + "?tab=profile", fetch_redirect_response=False)
        p = self.profile()
        self.assertEqual((p.phone, p.designation, p.department, p.location, p.bio),
                         ("+91 98765 43210", "Planner", "Supply Chain", "Vapi", "Plans stock."))
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, "Patricia")

    def test_email_cannot_be_changed_here(self):
        # Several modules decide access from the email's domain; it must not be self-service.
        self.post(email="someone@else.com")
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "pat@merillife.com")

    def test_too_long_or_odd_values_are_refused_not_a_crash(self):
        response = self.post(phone="1" * 21)
        self.assertEqual(response.status_code, 400)
        self.assertTrue(response.context["details_form"].errors["phone"])
        response = self.post(phone="call me maybe")
        self.assertEqual(response.status_code, 400)
        response = self.post(designation="x" * 101)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.profile().phone, "")

    def test_sso_name_is_left_to_zoho(self):
        self.make_sso()
        self.post(first_name="Changed", last_name="Name", designation="Planner")
        self.user.refresh_from_db()
        self.assertEqual((self.user.first_name, self.user.last_name), ("Pat", "Lee"))
        self.assertEqual(self.profile().designation, "Planner")


class PreferencesTests(ProfileTestCase):
    def test_saves_time_zone_and_switches(self):
        response = self.client.post(reverse("settings_update"), {"timezone": "Asia/Dubai", "notif_email": "on"})
        self.assertRedirects(response, reverse("profile") + "?tab=settings", fetch_redirect_response=False)
        p = self.profile()
        self.assertEqual(p.timezone, "Asia/Dubai")
        self.assertTrue(p.notif_email)
        self.assertFalse(p.notif_browser)  # unticked boxes aren't posted: off
        self.assertFalse(p.notif_shipment)

    def test_unknown_time_zone_is_refused(self):
        # It lands in <html data-tz> on every page, where an invalid zone breaks the date formatting.
        response = self.client.post(reverse("settings_update"), {"timezone": "Mars/Olympus_Mons"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.profile().timezone, "auto")  # Automatic: the device's zone


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="pf-media-"))
class AvatarTests(ProfileTestCase):
    @classmethod
    def tearDownClass(cls):
        from django.conf import settings
        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)
        super().tearDownClass()

    def upload(self, name, content, content_type="image/png"):
        return self.client.post(reverse("profile_avatar"), {"avatar": SimpleUploadedFile(name, content, content_type)})

    def test_upload_then_remove(self):
        response = self.upload("me.png", png_bytes())
        self.assertEqual(response.status_code, 302)
        avatar = self.profile().avatar
        self.assertTrue(avatar.name.startswith("avatars/"))
        self.assertNotIn("me", avatar.name)  # stored under a name of our own
        self.client.post(reverse("profile_avatar"), {"remove": "1"})
        self.assertFalse(self.profile().avatar)

    def test_not_an_image_is_refused(self):
        # /media/ is served from this site, so a page dressed up as a photo would run as one.
        response = self.upload("me.png", b"<script>alert(1)</script>")
        self.assertEqual(response.status_code, 400)
        response = self.upload("me.html", png_bytes(), "text/html")
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.profile().avatar)


class PasswordTests(ProfileTestCase):
    def test_change_password_keeps_this_session(self):
        response = self.client.post(reverse("profile_password"), {
            "old_password": "Old-pass-1234", "new_password1": "Brand-new-5678", "new_password2": "Brand-new-5678",
        })
        self.assertRedirects(response, reverse("profile") + "?tab=security", fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("Brand-new-5678"))
        self.assertEqual(self.client.get(reverse("profile")).status_code, 200)  # still signed in

    def test_wrong_current_password(self):
        response = self.client.post(reverse("profile_password"), {
            "old_password": "nope", "new_password1": "Brand-new-5678", "new_password2": "Brand-new-5678",
        })
        self.assertEqual(response.status_code, 400)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("Old-pass-1234"))

    def test_sso_only_account_has_no_password_to_change(self):
        self.user.set_unusable_password()
        self.user.save()
        self.client.force_login(self.user)
        response = self.client.post(reverse("profile_password"), {
            "old_password": "", "new_password1": "Brand-new-5678", "new_password2": "Brand-new-5678",
        })
        self.assertEqual(response.status_code, 302)
        self.user.refresh_from_db()
        self.assertFalse(self.user.has_usable_password())


class SignOutOtherSessionsTests(ProfileTestCase):
    def test_other_sessions_end_and_this_one_stays(self):
        other = Client()
        other.force_login(self.user)
        self.assertEqual(other.get(reverse("profile")).status_code, 200)

        self.client.post(reverse("profile_signout_others"))

        self.assertEqual(self.client.get(reverse("profile")).status_code, 200)
        self.assertEqual(other.get(reverse("profile")).status_code, 302)  # sent to sign in
