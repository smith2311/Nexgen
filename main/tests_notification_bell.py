"""The navbar bell shows for an account that has no profile record.

base.html hid the bell unless ``user.profile.notif_browser`` was true. An account
with no ``UserProfile`` row has no ``user.profile`` at all, which the template
read as "off" - so 48 of 73 accounts (every Zoho sign-in that never opened its
profile page) could never see a notification. ``notif_browser`` defaults to ON,
so a missing profile now means on; an explicit opt-out is still honoured.
"""
from django.contrib.auth.models import User
from django.test import TestCase

from main.models import UserProfile


def _bell_flag(response):
    page = response.content.decode()
    marker = 'data-notif-enabled="'
    start = page.index(marker) + len(marker)
    return page[start:page.index('"', start)]


class BellProfileTests(TestCase):

    def _signed_in(self, username):
        user = User.objects.create_user(username, f"{username}@merillife.com", "pw")
        self.client.force_login(user)
        return user

    def test_an_account_with_no_profile_gets_the_bell(self):
        user = self._signed_in("noprofile")
        self.assertFalse(UserProfile.objects.filter(user=user).exists())
        response = self.client.get("/dashboard/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(_bell_flag(response), "true")

    def test_an_account_with_the_default_profile_gets_the_bell(self):
        user = self._signed_in("defaultprofile")
        UserProfile.objects.create(user=user)
        self.assertEqual(_bell_flag(self.client.get("/dashboard/")), "true")

    def test_an_explicit_opt_out_is_still_honoured(self):
        user = self._signed_in("optedout")
        UserProfile.objects.create(user=user, notif_browser=False)
        self.assertEqual(_bell_flag(self.client.get("/dashboard/")), "false")
