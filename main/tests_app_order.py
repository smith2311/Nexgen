"""The dashboard's app tiles and the sidebar's Applications links are in alphabetical order."""

import re

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse


def _sidebar_apps(html):
    group = html.split('sidebar-group-title">Applications</div>', 1)[1].split('<div class="sidebar-group">', 1)[0]
    return re.findall(r"<span>(.*?)</span>", group)


def _sorted(names):
    return sorted(names, key=str.casefold)


class AppOrderTests(TestCase):
    def setUp(self):
        # A superuser sees every app, so every link and tile is in the comparison.
        self.root = User.objects.create_superuser("root", "root@merillife.com", "x")

    def test_dashboard_tiles_are_alphabetical(self):
        self.client.force_login(self.root)
        names = [app["name"] for app in self.client.get(reverse("landing_page")).context["applications"]]
        self.assertGreater(len(names), 15)
        self.assertEqual(names, _sorted(names))

    def test_sidebar_apps_are_alphabetical(self):
        self.client.force_login(self.root)
        names = _sidebar_apps(self.client.get(reverse("landing_page")).content.decode())
        self.assertGreater(len(names), 15)
        self.assertEqual(names, _sorted(names), "Put a new sidebar link where its name falls alphabetically (templates/base.html).")

    def test_an_app_without_any_group_still_shows_in_the_sidebar(self):
        # Each link shows on its own flag; a Meril employee in no group still gets Visa, as on the dashboard.
        staff = User.objects.create_user("asha", "asha@merillife.com", "x")
        self.client.force_login(staff)
        self.assertIn("Visa Management", _sidebar_apps(self.client.get(reverse("landing_page")).content.decode()))
