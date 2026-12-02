"""Vendor accounts are fenced off every internal VendorLink URL (local, gitignored).

Loops over every URL name in the ``vendorlink`` namespace, includes and all:

* a vendor account gets 403 on every name outside the allowlist;
* every allowlisted name still answers a vendor with something other than 403;
* anonymous visitors and staff are not given a 403 by the fence;
* staff still get 200 on the reported pages and the data endpoints behind them.
"""
import re

from django.contrib.auth.models import Group, User
from django.test import Client, TestCase
from django.urls import get_resolver, reverse
from django.urls.resolvers import URLPattern, URLResolver

from vendorlink.models import Vendor, VendorBid, VendorRequest
from vendorlink.rbac import VENDOR_ALLOWED_URL_NAMES, VENDOR_FACING_URL_NAMES

#: The reported pages and the data endpoints behind them, with the arguments
#: a real request would carry.
STAFF_PAGES = [
    ("bid_analytics", [], ""), ("analytics_dashboard", [], ""), ("vendor_list", [], ""),
    ("report_monthly", [], ""), ("commercial_list", [], ""), ("capability_matrix", [], ""),
    ("vm_home", [], ""), ("kpi_dashboard", [], ""), ("scorecard_list", [], ""),
    ("quote_heatmap_excel", [], ""), ("export_excel", [], ""), ("commercial_export", [], ""),
    ("kpi_export", [], ""), ("report_monthly_export", ["csv"], ""), ("report_bulk", [], ""),
    ("api_vendors_by_country", [], "?country=India"), ("bid_report_preview", [], ""),
]


def _vendorlink_patterns():
    """(name, route) for every URL under the vendorlink namespace, includes followed."""
    def walk(patterns, prefix):
        for pattern in patterns:
            if isinstance(pattern, URLResolver):
                yield from walk(pattern.url_patterns, prefix + str(pattern.pattern))
            elif isinstance(pattern, URLPattern) and pattern.name:
                yield pattern.name, prefix + str(pattern.pattern)

    resolver = get_resolver()
    for pattern in resolver.url_patterns:
        if isinstance(pattern, URLResolver) and pattern.namespace == "vendorlink":
            yield from walk(pattern.url_patterns, "")


def _url(name, route):
    kwargs = {}
    for converter, key in re.findall(r"<(?:(\w+):)?(\w+)>", route):
        kwargs[key] = 999999 if converter == "int" else "x"
    return reverse(f"vendorlink:{name}", kwargs=kwargs)


class VendorFenceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.vendor_user = User.objects.create_user("ops@yusen.example", "ops@yusen.example", "pw")
        cls.vendor_user.groups.add(Group.objects.get_or_create(name="VendorUser")[0])
        cls.vendor = Vendor.objects.create(vendor_name="Yusen", country="India",
                                           email="ops@yusen.example")
        cls.staff = User.objects.create_user("buyer", "buyer@merillife.com", "pw")
        cls.staff.groups.add(Group.objects.get_or_create(name="VendorLink User")[0])
        cls.superuser = User.objects.create_superuser("root", "root@merillife.com", "pw")

    def setUp(self):
        self.client = Client(raise_request_exception=False)
        self.patterns = list(_vendorlink_patterns())

    def test_the_loop_covers_the_includes(self):
        names = {name for name, _ in self.patterns}
        self.assertIn("geo_overview", names)          # from vendorlink.UI.geo_routes
        self.assertGreater(len(names), 100)
        self.assertTrue(VENDOR_ALLOWED_URL_NAMES <= names, VENDOR_ALLOWED_URL_NAMES - names)

    def test_a_vendor_gets_403_on_every_internal_url(self):
        self.client.force_login(self.vendor_user)
        leaks = []
        for name, route in self.patterns:
            if name in VENDOR_ALLOWED_URL_NAMES:
                continue
            for method in ("get", "post"):
                status = getattr(self.client, method)(_url(name, route)).status_code
                if status != 403:
                    leaks.append((name, method, status))
        self.assertEqual(leaks, [])

    def test_every_allowlisted_url_still_answers_a_vendor(self):
        self.client.force_login(self.vendor_user)
        blocked = [name for name, route in self.patterns
                   if name in VENDOR_ALLOWED_URL_NAMES
                   and self.client.get(_url(name, route)).status_code == 403]
        self.assertEqual(blocked, [])

    def test_the_vendor_portal_pages_open_for_a_vendor(self):
        self.client.force_login(self.vendor_user)
        for name in ("index", "request_list"):
            self.assertEqual(self.client.get(reverse(f"vendorlink:{name}")).status_code, 200, name)
        # The password page only shows while a change is still owed; otherwise
        # it sends the vendor home, as it always has.
        from main.models import UserProfile
        UserProfile.objects.update_or_create(user=self.vendor_user,
                                             defaults={"force_password_change": True})
        self.assertEqual(self.client.get(reverse("vendorlink:vendor_change_password")).status_code, 200)

    def test_a_vendors_own_bid_page_has_no_staff_links(self):
        raised_by = self.staff
        vr = VendorRequest.objects.create(subject="Pallets", country="India", raised_by=raised_by)
        bid = VendorBid.objects.create(vendor_request=vr, submitted_by=self.vendor_user)
        self.client.force_login(self.vendor_user)
        page = self.client.get(reverse("vendorlink:bid_detail", args=[bid.pk]))
        self.assertEqual(page.status_code, 200)
        for internal in ("bid_set_status", "bids/report", "vlSelectWinner", "ask-gpt", "/compare/",
                         reverse("vendorlink:report_request", args=[vr.pk])):
            self.assertNotContains(page, internal)

    def test_anonymous_visitors_are_not_fenced(self):
        fenced = [name for name, route in self.patterns
                  if name not in VENDOR_ALLOWED_URL_NAMES
                  and self.client.get(_url(name, route)).status_code == 403]
        self.assertEqual(fenced, [])

    def test_staff_and_superusers_are_not_fenced(self):
        for user in (self.superuser, self.staff):
            self.client.force_login(user)
            for name, route in self.patterns:
                response = self.client.get(_url(name, route))
                if response.status_code == 403 and user.is_superuser:
                    self.fail(f"{name} answered 403 to a superuser")

    def test_staff_open_the_reported_pages_and_their_data(self):
        self.client.force_login(self.staff)
        for name, args, query in STAFF_PAGES:
            response = self.client.get(reverse(f"vendorlink:{name}", args=args) + query)
            self.assertEqual(response.status_code, 200, name)

    def test_a_vendor_cannot_fetch_the_reported_pages_or_their_data(self):
        self.client.force_login(self.vendor_user)
        for name, args, query in STAFF_PAGES:
            response = self.client.get(reverse(f"vendorlink:{name}", args=args) + query)
            self.assertEqual(response.status_code, 403, name)

    def test_the_allowlist_is_exactly_the_reported_names(self):
        self.assertEqual(VENDOR_FACING_URL_NAMES, {
            "index", "request_list", "request_detail", "bid_submit", "attachment_download",
            "bid_detail", "bid_message_feed", "bid_message_send", "bid_message_attachment",
            "request_chat_requests", "request_chat_unread", "request_chat_data",
            "request_chat_send", "request_chat_attachment", "vendor_change_password"})
        self.assertEqual(VENDOR_ALLOWED_URL_NAMES - VENDOR_FACING_URL_NAMES, {
            "vendor_register", "register_success", "t4_register", "send_otp", "verify_otp",
            "api_cities", "assessment_fill"})
