"""Visa Management is open to every employee in the Zoho directory.

The landing tile and the sidebar link both read visa_management.access, which
uses the Zoho sign-in domains, so an employee on any group domain (merillife.de,
bigstt.in, merilvision.com, ...) sees the module just as one on merillife.com
does, and an outside address does not.
"""

from django.contrib.auth.models import AnonymousUser, User
from django.test import RequestFactory, TestCase
from django.urls import reverse

from core.context_processors import nav_access
from visa_management.access import can_access


class VisaAccessTests(TestCase):
    def _user(self, email):
        return User.objects.create_user(email.split("@")[0], email, "x")

    def test_every_directory_domain_is_allowed(self):
        for email in ("a@merillife.com", "b@merillife.de", "c@bigstt.in", "d@riresearch.in", "f@merilvision.com",
                      "g@skfin.net", "E@MerilLife.De"):
            with self.subTest(email=email):
                self.assertTrue(can_access(self._user(email)))

    def test_other_addresses_are_not(self):
        for email in ("x@gmail.com", "x@merillife.com.evil.io", "x@notmerillife.com", ""):
            with self.subTest(email=email):
                self.assertFalse(can_access(User(username="u", email=email)))
        self.assertFalse(can_access(AnonymousUser()))

    def test_sidebar_and_landing_tile_follow_the_domain(self):
        url = reverse("visa:home")
        for email, expected in (("b@merillife.de", True), ("c@merilgenomics.com", True), ("x@gmail.com", False)):
            with self.subTest(email=email):
                user = self._user(email)
                request = RequestFactory().get("/")
                request.user = user
                self.assertIs(nav_access(request)["sidebar_nav"]["visa"], expected)

                self.client.force_login(user)
                page = self.client.get(reverse("landing_page"))
                self.assertEqual(page.status_code, 200)
                self.assertEqual(f'href="{url}"' in page.content.decode(), expected)
