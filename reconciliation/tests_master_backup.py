"""
Backup downloads for the masters: one per master, and all of them in one file.

Kept as a flat ``tests_*.py`` module because the repository ignores
``tests/`` and ``test_*.py``; Django's runner still discovers it.
"""
import io

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook

from reconciliation import activity, roles
from reconciliation.models import (ReconActivityLog, ReconBillingType, ReconReasonRule,
                                   ReconSalesType, ReconUserAccess, ReconVerticalGstin,
                                   ReconVerticalMaster)
from reconciliation.views import (BILLING_BULK_SHEET, REASON_BULK_SHEET, SALES_BULK_SHEET,
                                  VERTICAL_BULK_COLUMNS, VERTICAL_BULK_SHEET)


def workbook(response):
    return load_workbook(io.BytesIO(b"".join(response.streaming_content)))


class MasterBackupTests(TestCase):

    def setUp(self):
        self.admin = get_user_model().objects.create_user("admin", "a@merillife.com")
        self.admin.groups.add(Group.objects.get_or_create(name=roles.ADMIN)[0])
        ReconUserAccess.objects.create(user=self.admin, can_view=True, can_upload=True)
        self.client.force_login(self.admin)
        vertical = ReconVerticalMaster.objects.create(name="MHPL", created_by=self.admin)
        ReconVerticalGstin.objects.create(vertical=vertical, state="GJ",
                                          gstin="24AAHCM1404G1ZZ")
        ReconVerticalMaster.objects.create(name="NOGST", is_active=False)
        ReconBillingType.objects.update_or_create(code="ZBK1",
                                                  defaults={"description": "=SUM(A1)"})
        ReconReasonRule.objects.create(name="Backup rule", segment="GST")

    def test_each_master_downloads_its_upload_sheet_and_every_field(self):
        for key, sheet in (("verticals", VERTICAL_BULK_SHEET),
                           ("billing-types", BILLING_BULK_SHEET),
                           ("sales-types", SALES_BULK_SHEET),
                           ("reason-rules", REASON_BULK_SHEET)):
            response = self.client.get(reverse("reconciliation:master_backup", args=[key]))
            self.assertEqual(response.status_code, 200, key)
            self.assertIn("_Backup_", response["Content-Disposition"])
            book = workbook(response)
            self.assertIn(sheet, book.sheetnames)
            self.assertEqual(book.sheetnames[0], "Read me")
            self.assertTrue(any(name.endswith("(all fields)") for name in book.sheetnames))

    def test_all_fields_sheet_keeps_what_the_upload_sheet_cannot(self):
        book = workbook(self.client.get(
            reverse("reconciliation:master_backup", args=["verticals"])))
        rows = list(book["Verticals (all fields)"].values)
        self.assertIn("created_by", rows[0])
        codes = {row[rows[0].index("code")] for row in rows[1:]}
        # A vertical with no GSTIN is not on the upload sheet, but it is backed up.
        self.assertIn("NOGST", codes)
        upload = list(book[VERTICAL_BULK_SHEET].values)
        self.assertEqual(upload[0], VERTICAL_BULK_COLUMNS)
        self.assertEqual(upload[1][:3], ("MHPL", "GJ", "24AAHCM1404G1ZZ"))

    def test_text_starting_with_equals_is_not_a_formula(self):
        book = workbook(self.client.get(
            reverse("reconciliation:master_backup", args=["billing-types"])))
        cells = [cell for row in book[BILLING_BULK_SHEET].iter_rows() for cell in row
                 if cell.value == "=SUM(A1)"]
        self.assertTrue(cells)
        self.assertTrue(all(cell.data_type == "s" for cell in cells))

    def test_all_masters_in_one_file(self):
        response = self.client.get(reverse("reconciliation:master_backup", args=["all"]))
        book = workbook(response)
        for sheet in (VERTICAL_BULK_SHEET, BILLING_BULK_SHEET, SALES_BULK_SHEET,
                      REASON_BULK_SHEET, "Reason rules (all fields)"):
            self.assertIn(sheet, book.sheetnames)
        self.assertTrue(ReconActivityLog.objects.filter(
            action=activity.MASTER_BACKUP, target_id="all").exists())

    def test_the_backup_restores_through_the_bulk_upload(self):
        backup = b"".join(self.client.get(
            reverse("reconciliation:master_backup", args=["all"])).streaming_content)
        ReconSalesType.objects.filter(code="B2B").update(gstr1_section="CHANGED")
        file = io.BytesIO(backup)
        file.name = "backup.xlsx"
        response = self.client.post(reverse("reconciliation:sales_type_bulk_upload"),
                                    {"file": file})
        self.assertIn("1+updated", response.url)
        self.assertEqual(ReconSalesType.objects.get(code="B2B").gstr1_section, "B2B")

    def test_unknown_master_is_404_and_users_are_refused(self):
        self.assertEqual(self.client.get(
            reverse("reconciliation:master_backup", args=["nope"])).status_code, 404)
        user = get_user_model().objects.create_user("plain", "p@merillife.com")
        ReconUserAccess.objects.create(user=user, can_view=True)
        self.client.force_login(user)
        response = self.client.get(reverse("reconciliation:master_backup", args=["all"]))
        self.assertIn(response.status_code, (302, 403))

    def test_pages_offer_the_backup(self):
        for name, key in (("reconciliation:verticals", "verticals"),
                          ("reconciliation:billing_types", "billing-types"),
                          ("reconciliation:sales_types", "sales-types"),
                          ("reconciliation:reason_rules", "reason-rules"),
                          ("reconciliation:master_data", "all")):
            page = self.client.get(reverse(name)).content.decode()
            self.assertIn(reverse("reconciliation:master_backup", args=[key]), page, name)
