"""One Meril GPT is the same drawer on every VendorLink screen.

Commercial DB and Bid Analytics had the One Meril GPT drawer
(_bid_analytics_gpt_widget.html); bid compare, evaluation, bid detail and the
analytics dashboard had a second, different panel (_vl_chat.html). Those
screens now render the first, and a one-request screen scopes it to that
request -- except bid compare, which carries no AI at all (no Meril GPT, no
AI evaluation link). Also covers Commercial DB's Bid Analytics tab, which
answered 500 (duplicate ``currency`` keyword) and, once it rendered, had no
launcher.
"""
from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from vendorlink.gpt_drawer import drawer_context
from vendorlink.models import VendorBid, VendorRequest

DRAWER = 'id="mgpt-drawer"'
LAUNCHER = "Ask One Meril GPT"
OLD_PANEL = 'id="vlChat"'


def _user(username, group, email=None):
    user = User.objects.create_user(username, email or f"{username}@merillife.com", "pw")
    user.groups.add(Group.objects.get_or_create(name=group)[0])
    return user


class OneMerilGptEverywhereTests(TestCase):

    def setUp(self):
        self.admin = _user("vladmin", "VendorLink Admin")
        self.vendor = _user("ops@yusen.example", "VendorUser", email="ops@yusen.example")
        rival = _user("bids@dhl.example", "VendorUser", email="bids@dhl.example")
        self.vr = VendorRequest.objects.create(subject="Pallets", country="India", raised_by=self.admin)
        self.bid = VendorBid.objects.create(vendor_request=self.vr, submitted_by=self.vendor,
                                            currency="INR", storage_cost=900)
        VendorBid.objects.create(vendor_request=self.vr, submitted_by=rival, currency="INR", storage_cost=500)
        # A second request with its own bid: a focused screen must not read it.
        other = VendorRequest.objects.create(subject="Racking", country="India", raised_by=self.admin)
        VendorBid.objects.create(vendor_request=other, submitted_by=rival, currency="INR", storage_cost=700)
        self.client.force_login(self.admin)

    def _page(self, url):
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200, url)
        return page

    def test_commercial_db_analytics_tab_renders_with_drawer_launcher_and_report_cards(self):
        page = self._page(reverse("vendorlink:commercial_list") + "?source=analytics")
        self.assertContains(page, DRAWER)
        self.assertContains(page, LAUNCHER)
        self.assertContains(page, "vendorlink/js/vendorlink-components.js")
        self.assertContains(page, "vendorlink/css/vl-gptreport.css")

    def test_the_compare_page_has_no_ai_at_all(self):
        # Product decision 2026-11-28: bid compare is a plain cost/capability
        # matrix -- no Meril GPT, no link to the AI evaluation.
        page = self._page(reverse("vendorlink:bid_heatmap", args=[self.vr.pk]))
        self.assertNotContains(page, DRAWER)
        self.assertNotContains(page, LAUNCHER)
        self.assertNotContains(page, OLD_PANEL)
        self.assertNotContains(page, "AI evaluation")
        self.assertNotContains(page, reverse("vendorlink:evaluation_detail", args=[self.vr.pk]))

    def test_one_request_screens_get_the_drawer_scoped_to_their_request(self):
        for name, pk in (("evaluation_detail", self.vr.pk), ("bid_detail", self.bid.pk)):
            with self.subTest(screen=name):
                page = self._page(reverse(f"vendorlink:{name}", args=[pk]))
                self.assertContains(page, DRAWER)
                self.assertContains(page, LAUNCHER)
                self.assertNotContains(page, OLD_PANEL)
                self.assertContains(page, f'data-focus="{self.vr.pk}"')
                # The scope bar reads this request only: 1 request, its 2 bids.
                self.assertContains(page, "<b>1</b> request")
                self.assertContains(page, "<b>2</b> bids")

    def test_the_drawer_script_is_valid_on_every_screen_that_has_it(self):
        """The script reads gpt_files.* as bare template values; left unset they render as
        ``var MGPT_MAX_FILES = ;`` - a syntax error that silently kills the whole drawer."""
        urls = (reverse("vendorlink:evaluation_detail", args=[self.vr.pk]),
                reverse("vendorlink:bid_detail", args=[self.bid.pk]),
                reverse("vendorlink:analytics_dashboard"),
                reverse("vendorlink:bid_analytics"),
                reverse("vendorlink:commercial_list") + "?source=analytics")
        for url in urls:
            with self.subTest(url=url):
                page = self._page(url).content.decode()
                self.assertRegex(page, r"var MGPT_MAX_FILES = \d+;")
                self.assertRegex(page, r"var MGPT_MAX_BYTES = \d+ \* 1024 \* 1024;")
                self.assertRegex(page, r"var MGPT_EXTS = \[[^\]]*\];")

    def test_the_dashboard_gets_the_unscoped_drawer(self):
        page = self._page(reverse("vendorlink:analytics_dashboard"))
        self.assertContains(page, DRAWER)
        self.assertContains(page, LAUNCHER)
        self.assertNotContains(page, OLD_PANEL)
        self.assertNotContains(page, "data-focus=")

    def test_a_vendor_gets_no_drawer_on_their_own_bid(self):
        self.client.force_login(self.vendor)
        page = self._page(reverse("vendorlink:bid_detail", args=[self.bid.pk]))
        self.assertNotContains(page, DRAWER)
        self.assertNotContains(page, LAUNCHER)

    def test_drawer_context_focus_narrows_to_one_request(self):
        request = type("Req", (), {"user": self.admin})()
        everything = drawer_context(request)["mgpt"]
        focused = drawer_context(request, focus=self.vr.pk)["mgpt"]
        self.assertEqual((len(everything["data"]), everything["total_bids_count"]), (2, 3))
        self.assertEqual((len(focused["data"]), focused["total_bids_count"]), (1, 2))
        self.assertEqual(focused["focus"], str(self.vr.pk))
        self.assertEqual(everything["focus"], "")
