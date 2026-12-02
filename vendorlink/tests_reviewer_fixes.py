"""Regression tests for the VendorLink review fixes.

1. Filtering the request list by continent or country answered 500: order_by()
   ran on a Python list.
2. A vendor saw "Price rank N of M" on their own bid.
3. VendorLink events stopped reaching the navbar bell.
4. A vendor saw how many vendors were invited ("Vendors invited N",
   "Sent to N vendors") and a "Bids received" tile on request_detail.
5. No VendorLink screen showed its Back control: base.html never rendered
   ``vl_back``, though the context processor computed it.
"""
import datetime as dt

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from main.models import Notification
from vendorlink.models import VendorBid, VendorRegistration, VendorRequest


def _user(username, group, email=None, **flags):
    user = User.objects.create_user(username, email or f"{username}@merillife.com", "pw", **flags)
    if group:
        user.groups.add(Group.objects.get_or_create(name=group)[0])
    return user


class RequestListFilterTests(TestCase):
    """A requester and an admin filter their list by continent, then country."""

    def setUp(self):
        self.admin = _user("vladmin", "VendorLink Admin")
        now = timezone.now()
        rows = [("Pallets India old", "India", 5), ("Pallets India new", "India", 1),
                ("Cold chain Germany", "Germany", 2), ("Racking Japan", "Japan", 3)]
        self.requests = {}
        for subject, country, days_ago in rows:
            vr = VendorRequest.objects.create(subject=subject, country=country, raised_by=self.admin)
            VendorRequest.objects.filter(pk=vr.pk).update(created_at=now - dt.timedelta(days=days_ago))
            self.requests[subject] = vr
        self.client.force_login(self.admin)

    def _listed(self, **query):
        response = self.client.get(reverse("vendorlink:request_list"), query)
        self.assertEqual(response.status_code, 200)
        return [item for group in response.context["grouped_requests"] for item in group["requests"]]

    def test_filter_by_continent_answers_200_newest_first(self):
        listed = self._listed(continent="AS")
        self.assertEqual([r.subject for r in listed],
                         ["Pallets India new", "Racking Japan", "Pallets India old"])

    def test_filter_by_country_answers_200_newest_first(self):
        listed = self._listed(continent="AS", country="India")
        self.assertEqual([r.subject for r in listed], ["Pallets India new", "Pallets India old"])

    def test_country_alone_answers_200(self):
        self.assertEqual([r.subject for r in self._listed(country="Germany")], ["Cold chain Germany"])

    def test_the_count_matches_the_filtered_rows(self):
        response = self.client.get(reverse("vendorlink:request_list"), {"continent": "EU"})
        self.assertEqual(response.context["request_count"], 1)

    def test_a_requester_sees_only_their_own_filtered_requests(self):
        requester = _user("requester", "VendorLink User")
        mine = VendorRequest.objects.create(subject="Mine in India", country="India", raised_by=requester)
        self.client.force_login(requester)
        listed = self._listed(continent="AS")
        self.assertEqual([r.pk for r in listed], [mine.pk])


class VendorBidRankTests(TestCase):
    """The price rank is staff information; a vendor never receives it."""

    def setUp(self):
        self.admin = _user("vladmin", "VendorLink Admin")
        self.vendor = _user("ops@yusen.example", "VendorUser", email="ops@yusen.example")
        rival = _user("bids@dhl.example", "VendorUser", email="bids@dhl.example")
        self.vr = VendorRequest.objects.create(subject="Pallets", country="India", raised_by=self.admin)
        self.bid = VendorBid.objects.create(vendor_request=self.vr, submitted_by=self.vendor,
                                            currency="INR", storage_cost=900)
        VendorBid.objects.create(vendor_request=self.vr, submitted_by=rival, currency="INR", storage_cost=500)
        self.url = reverse("vendorlink:bid_detail", args=[self.bid.pk])

    def test_a_vendor_sees_no_rank_and_gets_no_rank_data(self):
        self.client.force_login(self.vendor)
        page = self.client.get(self.url)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "Price rank")
        self.assertNotContains(page, " of 2")
        self.assertIsNone(page.context["rank"])
        self.assertEqual(page.context["rank_of"], 0)
        self.assertEqual(page.context["sibling_count"], 0)

    def test_staff_still_see_the_rank(self):
        self.client.force_login(self.admin)
        page = self.client.get(self.url)
        self.assertContains(page, "Price rank")
        self.assertEqual((page.context["rank"], page.context["rank_of"]), (2, 2))


class BellNotificationTests(TestCase):
    """Awarding a bid reaches the winning vendor's navbar bell, end to end."""

    def setUp(self):
        self.admin = _user("vladmin", "VendorLink Admin")
        self.vendor = _user("ops@yusen.example", "VendorUser", email="ops@yusen.example")
        self.vr = VendorRequest.objects.create(subject="Pallets", country="India", raised_by=self.admin)
        self.bid = VendorBid.objects.create(vendor_request=self.vr, submitted_by=self.vendor,
                                            currency="INR", storage_cost=900)

    def test_an_award_puts_an_unread_entry_in_the_vendors_bell(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("vendorlink:award_create", args=[self.bid.pk]))
        self.assertIn(response.status_code, (200, 302))
        entry = Notification.objects.get(recipient=self.vendor, app="vendorlink")
        self.assertIn("selected", entry.title)

        self.client.force_login(self.vendor)
        count = self.client.get(reverse("notifications_unread_count")).json()
        self.assertGreaterEqual(count["count"], 1)
        listed = self.client.get(reverse("notifications_api")).json()
        self.assertIn(entry.title, str(listed))

    def test_a_losing_bidder_gets_a_regret_entry_in_their_bell(self):
        rival = _user("bids@dhl.example", "VendorUser", email="bids@dhl.example")
        VendorBid.objects.create(vendor_request=self.vr, submitted_by=rival, currency="INR", storage_cost=950)
        self.client.force_login(self.admin)
        self.client.post(reverse("vendorlink:award_create", args=[self.bid.pk]))
        self.assertTrue(Notification.objects.filter(recipient=rival, app="vendorlink").exists())
        self.assertFalse(Notification.objects.filter(recipient=rival, title__icontains="selected").exists())


class VendorRequestCountsTests(TestCase):
    """How many vendors were invited, and how many bid, is staff information."""

    def setUp(self):
        self.admin = _user("vladmin", "VendorLink Admin")
        self.vendor = _user("ops@yusen.example", "VendorUser", email="ops@yusen.example")
        VendorRegistration.objects.create(
            vendor_name="Yusen Logistics", country="India", contact_person="Ravi",
            email="ops@yusen.example", status=VendorRegistration.STATUS_APPROVED,
        )
        rival = _user("bids@dhl.example", "VendorUser", email="bids@dhl.example")
        self.vr = VendorRequest.objects.create(
            subject="Pallets", country="India", raised_by=self.admin,
            recipients="ops@yusen.example,bids@dhl.example,cargo@kn.example",
            recipient_count=3, status=VendorRequest.STATUS_SENT,
        )
        VendorBid.objects.create(vendor_request=self.vr, submitted_by=rival, currency="INR", storage_cost=500)
        self.url = reverse("vendorlink:request_detail", args=[self.vr.pk])

    def test_a_vendor_is_not_told_how_many_vendors_were_invited_or_bid(self):
        self.client.force_login(self.vendor)
        page = self.client.get(self.url)
        self.assertEqual(page.status_code, 200)
        self.assertTrue(page.context["is_vendor"])
        for leak in ("Vendors invited", "Sent to 3", "Bids received", "No recipients"):
            self.assertNotContains(page, leak)

    def test_staff_still_see_the_counts(self):
        self.client.force_login(self.admin)
        page = self.client.get(self.url)
        self.assertContains(page, "Vendors invited")
        self.assertContains(page, "Sent to 3 vendors")
        self.assertContains(page, "Bids received")


class BackLinkTests(TestCase):
    """Every VendorLink screen renders the Back control the context processor computes."""

    def setUp(self):
        self.admin = _user("vladmin", "VendorLink Admin")
        self.vr = VendorRequest.objects.create(subject="Pallets", country="India", raised_by=self.admin)
        self.client.force_login(self.admin)

    def test_request_detail_links_back_to_the_request_list(self):
        page = self.client.get(reverse("vendorlink:request_detail", args=[self.vr.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'class="vlx-backbar"')
        self.assertContains(page, f'href="{reverse("vendorlink:request_list")}" class="vlx-backbar__btn"')
        self.assertContains(page, "vendorlink/css/vl-backbar.css")

    def test_back_renders_on_every_screen_from_the_report(self):
        for name in ("vendor_list", "registration_list", "commercial_list"):
            with self.subTest(name=name):
                page = self.client.get(reverse(f"vendorlink:{name}"))
                self.assertEqual(page.status_code, 200)
                self.assertContains(page, 'class="vlx-backbar"')
                self.assertContains(page, "Back to ")
