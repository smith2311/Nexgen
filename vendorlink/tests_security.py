"""Regression tests for the VendorLink security fixes (local, gitignored)."""
from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from vendorlink.bidviews import _script_json
from vendorlink.models import VendorRequest

EVIL = "</script><script>alert('x')</script>"


class VendorLinkSecurityTests(TestCase):
    def setUp(self):
        self.internal = User.objects.create_user("buyer", "buyer@merillife.com", "pw")
        self.internal.groups.add(Group.objects.get_or_create(name="VendorLink User")[0])

    def test_the_heatmap_workbook_needs_a_login(self):
        response = self.client.get(reverse("vendorlink:quote_heatmap_excel"))
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("spreadsheet", response.get("Content-Type", ""))

    def test_chart_labels_cannot_close_the_script_block(self):
        out = _script_json([EVIL])
        self.assertNotIn("<", out)
        self.assertNotIn(">", out)

    def test_the_analytics_page_still_renders(self):
        self.client.force_login(self.internal)
        self.assertEqual(self.client.get(reverse("vendorlink:analytics_dashboard")).status_code, 200)

    def test_request_scope_is_sanitised_on_the_v2_detail_page(self):
        vr = VendorRequest.objects.create(subject="Pallets", country="India", raised_by=self.internal,
                                          scope_of_work=f"<b>bold</b>{EVIL}")
        self.client.force_login(self.internal)
        page = self.client.get(reverse("vendorlink:t4_request_detail", args=[vr.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "<script>alert(")
        self.assertContains(page, "bold")      # the text survives, the script does not
