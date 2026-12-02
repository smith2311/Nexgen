"""
Bulk upload for the billing-type master.

Kept as a flat ``tests_*.py`` module because the repository ignores
``tests/`` and ``test_*.py``; Django's runner still discovers it.
"""
import io
import json

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from openpyxl import Workbook, load_workbook

from reconciliation import roles
from reconciliation.models import ReconBillingType, ReconUserAccess
from reconciliation.views import BILLING_BULK_COLUMNS, BILLING_BULK_SHEET


def upload_file(rows):
    wb = Workbook()
    ws = wb.active
    ws.title = BILLING_BULK_SHEET
    ws.append(BILLING_BULK_COLUMNS)
    for row in rows:
        ws.append(row)
    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    buffer.name = "billing.xlsx"
    return buffer


class BillingTypeBulkUploadTests(TestCase):

    def setUp(self):
        # Migrations seed the real codes, ZF2 among them; set a known state.
        ReconBillingType.objects.update_or_create(
            code="ZF2", defaults={"description": "Domestic sale", "doc_type": "Invoice",
                                  "health": "ok"})
        admin = get_user_model().objects.create_user("admin", "a@merillife.com")
        admin.groups.add(Group.objects.get_or_create(name=roles.ADMIN)[0])
        ReconUserAccess.objects.create(user=admin, can_view=True, can_upload=True)
        self.client.force_login(admin)

    def _upload(self, rows):
        return self.client.post(reverse("reconciliation:billing_type_bulk_upload"),
                                {"file": upload_file(rows)})

    def test_template_holds_the_current_codes(self):
        response = self.client.get(reverse("reconciliation:billing_type_bulk_template"))
        rows = list(load_workbook(io.BytesIO(response.content), read_only=True)
                    [BILLING_BULK_SHEET].iter_rows(values_only=True))
        self.assertEqual(rows[0], BILLING_BULK_COLUMNS)
        by_code = {row[0]: row for row in rows[1:]}
        self.assertEqual(by_code["ZF2"][:3], ("ZF2", "Domestic sale", "Invoice"))
        self.assertEqual(len(by_code), ReconBillingType.objects.count())

    def test_adds_and_updates_with_health_labels(self):
        response = self._upload([
            ("ZF2", "Domestic sale v2", "Invoice", "TRUE", "TRUE", "TRUE",
             "All Field Ok", "", "Clear", "", "TRUE"),
            ("ZNEW", "New code", "Service", "TRUE", "FALSE", "FALSE",
             "All Field Ok-EWB-NA(Services)", "", "Watch", "", ""),
        ])
        self.assertIn("1+added%2C+1+updated", response.url)
        self.assertEqual(ReconBillingType.objects.get(code="ZF2").description, "Domestic sale v2")
        self.assertEqual(ReconBillingType.objects.get(code="ZNEW").health, "warn")

    def test_any_bad_row_saves_nothing(self):
        response = self._upload([
            ("ZOK", "Fine", "Invoice", "TRUE", "TRUE", "TRUE", "", "", "Clear", "", ""),
            ("ZBAD", "Bad health", "Invoice", "TRUE", "TRUE", "TRUE", "", "", "Purple", "", ""),
            ("ZOK", "Duplicate", "Invoice", "TRUE", "TRUE", "TRUE", "", "", "Clear", "", ""),
        ])
        message = response.url.replace("+", " ")
        self.assertIn("Row 3", message)
        self.assertIn("Row 4", message)
        self.assertFalse(ReconBillingType.objects.filter(code="ZOK").exists())

    def test_the_edit_form_still_applies_the_same_rules(self):
        rule = ReconBillingType.objects.get(code="ZF2")
        response = self.client.post(
            reverse("reconciliation:billing_type_save", args=[rule.pk]),
            data=json.dumps({"description": "x", "health": "purple"}),
            content_type="application/json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("Health", response.json()["error"])
