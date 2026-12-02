"""Dates and times in each person's zone: their device's (the nx_tz cookie), or the one they chose."""

from datetime import datetime, timezone as dt_timezone
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.db.models.functions import TruncDate
from django.template import Context, Template
from django.test import RequestFactory, TestCase
from django.urls import reverse

from . import timezones
from .models import UserProfile


class TimezoneTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("pat", "pat@merillife.com", "x")
        self.profile = UserProfile.objects.get_or_create(user=self.user)[0]
        self.factory = RequestFactory()

    def request(self, cookie=None):
        request = self.factory.get("/")
        request.user = self.user
        if cookie is not None:
            request.COOKIES[timezones.COOKIE] = cookie
        return request

    def test_the_device_zone_unless_the_profile_picks_one(self):
        self.assertEqual(self.profile.timezone, "auto")  # the default: nothing to set
        self.assertEqual(timezones.choice(self.request("Europe%2FBrussels")), ("Europe/Brussels", "device"))
        self.assertEqual(timezones.choice(self.request("Mars%2FOlympus")), ("Asia/Kolkata", "default"))  # not a zone
        self.assertEqual(timezones.choice(self.request()), ("Asia/Kolkata", "default"))
        self.profile.timezone = "Asia/Dubai"
        self.profile.save()
        self.user.refresh_from_db()
        self.assertEqual(timezones.choice(self.request("Europe%2FBrussels")), ("Asia/Dubai", "profile"))

    def test_an_old_zone_name_becomes_the_one_the_database_knows(self):
        # Chrome reports India as Asia/Calcutta. Python knows the old name, Postgres on Debian 13 doesn't: every page
        # that groups by day failed with 'time zone "Asia/Calcutta" not recognized' (Meril-V, Warehouse Inspection).
        self.assertEqual(timezones.choice(self.request("Asia%2FCalcutta")), ("Asia/Kolkata", "device"))
        self.assertEqual(timezones.valid("Europe/Kiev"), "Europe/Kyiv")
        self.assertEqual(timezones.valid("US/Eastern"), "America/New_York")
        self.client.force_login(self.user)
        self.client.cookies[timezones.COOKIE] = "Asia%2FCalcutta"
        self.assertContains(self.client.get(reverse("profile")), 'data-tz="Asia/Kolkata"')
        from django.utils import timezone

        with timezone.override(ZoneInfo(timezones.choice(self.request("Asia%2FCalcutta"))[0])):
            self.assertTrue(list(User.objects.annotate(day=TruncDate("date_joined")).values_list("day", flat=True)))

    def test_every_page_renders_in_that_zone_and_says_so(self):
        self.client.force_login(self.user)
        self.client.cookies[timezones.COOKIE] = "Europe%2FBrussels"
        page = self.client.get(reverse("profile"))
        self.assertContains(page, 'data-tz="Europe/Brussels"')
        self.assertContains(page, "Brussels time")  # the user menu shows it
        self.assertContains(page, "this device")
        # Django's own date rendering follows the active zone: 09:00 UTC is 10:00 in Brussels in winter.
        from django.utils import timezone

        moment = datetime(2026, 11, 20, 9, 0, tzinfo=dt_timezone.utc)
        with timezone.override("Europe/Brussels"):
            self.assertEqual(Template('{{ m|date:"H:i T" }}').render(Context({"m": moment})), "10:00 CET")

    def test_every_countrys_zones_can_be_picked(self):
        offered = dict(timezones.choices())
        self.assertEqual(list(offered)[:2], [timezones.AUTO, "UTC"])
        self.assertEqual(offered["Asia/Kolkata"], "India — Kolkata (UTC+05:30)")
        self.assertEqual(offered["Asia/Kathmandu"], "Nepal — Kathmandu (UTC+05:45)")
        self.assertIn("Indianapolis, Indiana", offered["America/Indiana/Indianapolis"])
        self.assertGreater(len({label.split(" — ")[0] for label in offered.values()}), 200)  # countries, A–Z
        self.client.force_login(self.user)
        self.assertContains(self.client.get(reverse("profile")), "Mexico — Mexico City")
        for zone in ("Africa/Cairo", "Pacific/Auckland", "America/Mexico_City"):
            self.client.post(reverse("settings_update"), {"timezone": zone})
            self.profile.refresh_from_db()
            self.assertEqual(self.profile.timezone, zone)
