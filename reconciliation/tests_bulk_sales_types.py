"""
Bulk upload for the sales-type master.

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
from reconciliation.models import ReconSalesType, ReconUserAccess
from reconciliation.views import SALES_BULK_COLUMNS, SALES_BULK_SHEET


def upload_file(rows):
    wb = Workbook()
    ws = wb.active
    ws.title = SALES_BULK_SHEET
    ws.append(SALES_BULK_COLUMNS)
    for row in rows:
        ws.append(row)
    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    buffer.name = "sales.xlsx"
    return buffer


class SalesTypeBulkUploadTests(TestCase):

    def setUp(self):
        ReconSalesType.objects.update_or_create(
            code="ZTEST", defaults={"description": "Test", "gstr1_section": "B2B"})
        admin = get_user_model().objects.create_user("admin", "a@merillife.com")
        admin.groups.add(Group.objects.get_or_create(name=roles.ADMIN)[0])
        ReconUserAccess.objects.create(user=admin, can_view=True, can_upload=True)
        self.client.force_login(admin)

    def _upload(self, rows):
        return self.client.post(reverse("reconciliation:sales_type_bulk_upload"),
                                {"file": upload_file(rows)})

    def test_template_holds_the_current_codes(self):
        response = self.client.get(reverse("reconciliation:sales_type_bulk_template"))
        rows = list(load_workbook(io.BytesIO(response.content), read_only=True)
                    [SALES_BULK_SHEET].iter_rows(values_only=True))
        self.assertEqual(rows[0], SALES_BULK_COLUMNS)
        self.assertIn("ZTEST", {row[0] for row in rows[1:]})

    def test_adds_and_updates(self):
        response = self._upload([
            ("ZTEST", "Test v2", "B2CL", "FALSE", "TRUE", "TRUE", ""),
            ("ZEXP", "Exports", "EXPWP", "TRUE", "FALSE", "", "with payment"),
        ])
        self.assertIn("1+added%2C+1+updated", response.url)
        self.assertEqual(ReconSalesType.objects.get(code="ZTEST").gstr1_section, "B2CL")
        self.assertTrue(ReconSalesType.objects.get(code="ZEXP").is_export)

    def test_a_row_without_a_section_saves_nothing(self):
        response = self._upload([
            ("ZONE", "Fine", "B2B", "", "", "", ""),
            ("ZTWO", "No section", "", "", "", "", ""),
        ])
        self.assertIn("Row+3", response.url)
        self.assertFalse(ReconSalesType.objects.filter(code="ZONE").exists())

    def test_the_edit_form_still_applies_the_same_rules(self):
        rule = ReconSalesType.objects.get(code="ZTEST")
        response = self.client.post(
            reverse("reconciliation:sales_type_save", args=[rule.pk]),
            data=json.dumps({"description": "x"}), content_type="application/json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("GSTR-1 section", response.json()["error"])
