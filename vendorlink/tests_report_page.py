"""The commercial report page (reports/request/<pk>/) and its Compare button.

1. The "Price difference" KPI card never closed its <small>, its own <div> or
   the KPI row. Browsers then put the charts and the Vendor ranking table
   inside the KPI grid: five 1,200 px-tall cards with the charts squeezed into
   80 px columns beside them.
2. An empty "Easy read" panel (a heading with no body) sat above the numbers.
3. Compare, opened from the report, offered "Back to Bid Analytics" - the
   reader lost the report they came from.

Kept as a flat ``tests_*.py`` module because the repository ignores ``tests/``.
"""
import re

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from vendorlink.models import VendorBid, VendorRegistration, VendorRequest


def _user(username, group, email=None):
    user = get_user_model().objects.create_user(username, email or f"{username}@merillife.com", "pw")
    user.groups.add(Group.objects.get_or_create(name=group)[0])
    return user


class ReportPageTests(TestCase):
    def setUp(self):
        self.admin = _user("vladmin", "VendorLink Admin")
        vendor = _user("ops@yusen.example", "VendorUser", email="ops@yusen.example")
        self.request_row = VendorRequest.objects.create(subject="Pallets", country="India", raised_by=self.admin)
        registration = VendorRegistration.objects.create(
            vendor_name="Yusen", country="India", contact_person="QA", email=vendor.email,
            status=VendorRegistration.STATUS_APPROVED, reviewed_by=self.admin)
        VendorBid.objects.create(vendor_request=self.request_row, submitted_by=vendor,
                                 vendor_registration=registration, currency="EUR", storage_cost=100)
        self.client.force_login(self.admin)
        self.report_url = reverse("vendorlink:report_request", args=[self.request_row.pk])

    def _report(self):
        page = self.client.get(self.report_url)
        self.assertEqual(page.status_code, 200)
        return page.content.decode()

    def test_the_kpi_row_closes_before_the_charts(self):
        body = self._report()
        kpis = body[body.index('<div class="vlx-ba-kpis">'):body.index('<div class="vlx-rep-charts')]
        self.assertEqual(len(re.findall(r"<div\b", kpis)), kpis.count("</div>"))
        self.assertEqual(len(re.findall(r"<small\b", kpis)), kpis.count("</small>"))

    def test_there_is_no_empty_easy_read_panel(self):
        self.assertNotIn("Easy read", self._report())

    def test_compare_from_the_report_goes_back_to_the_report(self):
        body = self._report()
        compare = reverse("vendorlink:bid_heatmap", args=[self.request_row.pk]) + "?from=report"
        self.assertIn(f'href="{compare}"', body)
        page = self.client.get(compare)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context["vl_back"], {"url": self.report_url, "label": "Report"})

    def test_compare_on_its_own_still_goes_back_to_bid_analytics(self):
        page = self.client.get(reverse("vendorlink:bid_heatmap", args=[self.request_row.pk]))
        self.assertEqual(page.context["vl_back"]["url"], reverse("vendorlink:bid_analytics"))

    def test_an_unknown_from_value_is_ignored(self):
        url = reverse("vendorlink:bid_heatmap", args=[self.request_row.pk]) + "?from=https://evil.example"
        page = self.client.get(url)
        self.assertEqual(page.context["vl_back"]["url"], reverse("vendorlink:bid_analytics"))
