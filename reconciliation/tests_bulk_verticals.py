"""
Bulk upload for the Vertical Master — one row per GSTIN.

Kept as a flat ``tests_*.py`` module because the repository ignores
``tests/`` and ``test_*.py``; Django's runner still discovers it.
"""
import io

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from openpyxl import Workbook, load_workbook

from reconciliation import roles
from reconciliation.models import (ReconActivityLog, ReconUserAccess, ReconVerticalGstin,
                                   ReconVerticalMaster)
from reconciliation.views import VERTICAL_BULK_COLUMNS, VERTICAL_BULK_SHEET


def upload_file(rows, columns=VERTICAL_BULK_COLUMNS):
    wb = Workbook()
    ws = wb.active
    ws.title = VERTICAL_BULK_SHEET
    ws.append(columns)
    for row in rows:
        ws.append(row)
    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    buffer.name = "verticals.xlsx"
    return buffer


class VerticalBulkUploadTests(TestCase):

    def setUp(self):
        self.mhpl = ReconVerticalMaster.objects.create(code="MHPL", name="MHPL")
        ReconVerticalGstin.objects.create(vertical=self.mhpl, state="GJ",
                                          gstin="24AAHCM1406E1Z1")
        self.admin = get_user_model().objects.create_user("admin", "a@merillife.com")
        self.admin.groups.add(Group.objects.get_or_create(name=roles.ADMIN)[0])
        ReconUserAccess.objects.create(user=self.admin, can_view=True, can_upload=True)
        self.client.force_login(self.admin)

    def _upload(self, rows):
        return self.client.post(reverse("reconciliation:vertical_bulk_upload"),
                                {"file": upload_file(rows)})

    def test_template_holds_the_current_gstins(self):
        response = self.client.get(reverse("reconciliation:vertical_bulk_template"))
        wb = load_workbook(io.BytesIO(response.content), read_only=True)
        rows = list(wb[VERTICAL_BULK_SHEET].iter_rows(values_only=True))
        self.assertEqual(rows[0], VERTICAL_BULK_COLUMNS)
        self.assertEqual(rows[1], ("MHPL", "GJ", "24AAHCM1406E1Z1", "TRUE", "Regular"))
        self.assertIn("Read me", wb.sheetnames)

    def test_a_new_vertical_and_its_states_are_added(self):
        response = self._upload([
            ("MHPL", "GJ", "24AAHCM1406E1Z1", "TRUE"),            # unchanged
            ("MLSIPL", "Gujarat", "24AAACI5124Q1ZG", "TRUE"),
            ("MLSIPL", "Tamil Nadu", "33AAACI5124Q1ZH", ""),      # blank = TRUE
        ])
        self.assertIn("2+GSTIN", response.url)
        mlsipl = ReconVerticalMaster.objects.get(code="MLSIPL")
        self.assertEqual(sorted(mlsipl.gstins.values_list("state", flat=True)),
                         ["Gujarat", "Tamil Nadu"])
        self.assertIn("MLSIPL", roles.registered_vertical_codes())
        self.assertTrue(ReconActivityLog.objects.filter(action="masters.bulk_upload").exists())

    def test_any_bad_row_saves_nothing_and_names_the_rows(self):
        response = self._upload([
            ("MLSIPL", "Gujarat", "24AAACI5124Q1ZG", "TRUE"),      # fine on its own
            ("MLSIPL_GJ", "Gujarat", "24AAACI5124Q1ZG", "TRUE"),   # state in the code
            ("MDPL", "Gujarat", "27AAHCM1404G1ZT", "TRUE"),        # 27 is not Gujarat
            ("MMIPL", "GJ", "24AAHCM1406E1Z1", "TRUE"),            # MHPL's GSTIN
            ("MLSIPL", "Kerala", "32AAACI5124Q1ZJ", "maybe"),      # bad Active
        ])
        message = response.url.replace("+", " ")
        for row in ("Row 3", "Row 4", "Row 5", "Row 6"):
            self.assertIn(row, message)
        self.assertFalse(ReconVerticalMaster.objects.filter(code="MLSIPL").exists())

    def test_a_vertical_cannot_be_left_without_an_active_gstin(self):
        response = self._upload([("MHPL", "GJ", "24AAHCM1406E1Z1", "FALSE")])
        self.assertIn("at+least+one+active+GSTIN", response.url)
        self.assertTrue(ReconVerticalGstin.objects.get(gstin="24AAHCM1406E1Z1").is_active)

    def test_reuploading_the_template_changes_nothing(self):
        template = self.client.get(reverse("reconciliation:vertical_bulk_template")).content
        file = io.BytesIO(template)
        file.name = "verticals.xlsx"
        response = self.client.post(reverse("reconciliation:vertical_bulk_upload"),
                                    {"file": file})
        self.assertIn("0+GSTIN%28s%29+added%2C+0+updated%2C+1+unchanged", response.url)

    def test_only_admins_may_bulk_upload(self):
        user = get_user_model().objects.create_user("viewer", "v@merillife.com")
        user.groups.add(Group.objects.get_or_create(name=roles.USER)[0])
        ReconUserAccess.objects.create(user=user, can_view=True, can_upload=True)
        self.client.force_login(user)
        self.assertEqual(self.client.get(
            reverse("reconciliation:vertical_bulk_template")).status_code, 403)
        self.assertEqual(self._upload([("MLSIPL", "Gujarat", "24AAACI5124Q1ZG", "")])
                         .status_code, 403)
