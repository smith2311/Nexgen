"""
A second GSTIN in a state, entered by hand, says what kind of registration it is.

Kept as a flat ``tests_*.py`` module because the repository ignores
``tests/`` and ``test_*.py``; Django's runner still discovers it.
"""
import io

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from openpyxl import Workbook

from reconciliation import roles
from reconciliation.models import ReconUserAccess, ReconVerticalGstin, ReconVerticalMaster
from reconciliation.views import VERTICAL_BULK_COLUMNS, VERTICAL_BULK_SHEET

FIRST = "24AAHCM1404G1ZZ"
SECOND = "24AAHCM1406E1Z1"


class RegistrationTypeTests(TestCase):

    def setUp(self):
        self.admin = get_user_model().objects.create_user("admin", "a@merillife.com")
        self.admin.groups.add(Group.objects.get_or_create(name=roles.ADMIN)[0])
        ReconUserAccess.objects.create(user=self.admin, can_view=True, can_upload=True)
        self.client.force_login(self.admin)
        self.vertical = ReconVerticalMaster.objects.create(name="MDPL")
        self.first = ReconVerticalGstin.objects.create(
            vertical=self.vertical, state="GJ", gstin=FIRST)

    def _add(self, gstin, registration=None, state="GJ"):
        data = {"vertical": self.vertical.pk, "state": state, "gstin": gstin}
        if registration is not None:
            data["registration_type"] = registration
        return self.client.post(reverse("reconciliation:vertical_gstin_create"), data)

    def test_second_gstin_in_the_same_state_marked_sez(self):
        response = self._add(SECOND, "sez_unit")
        self.assertIn("2+GSTINs+in+GJ", response.url)
        second = ReconVerticalGstin.objects.get(gstin=SECOND)
        self.assertEqual(second.registration_type, ReconVerticalGstin.SEZ_UNIT)
        self.first.refresh_from_db()
        self.assertEqual(self.first.registration_type, ReconVerticalGstin.REGULAR)

    def test_single_gstin_states_are_untouched(self):
        self.assertEqual(self.first.registration_type, ReconVerticalGstin.REGULAR)
        page = self.client.get(reverse("reconciliation:verticals")).content.decode()
        self.assertNotIn("· SEZ unit", page)
        self._add(SECOND, "sez_unit")
        page = self.client.get(reverse("reconciliation:verticals")).content.decode()
        self.assertIn("· SEZ unit", page)

    def test_duplicate_gstin_and_bad_format_are_refused(self):
        self.assertIn("already+registered", self._add(FIRST, "sez_unit").url)
        self.assertIn("tone=bad", self._add("24ABC", "sez_unit").url)
        self.assertIn("tone=bad", self._add(SECOND, "sez_unit", state="Delhi").url)
        self.assertIn("tone=bad", self._add(SECOND, "made-up").url)
        self.assertFalse(ReconVerticalGstin.objects.filter(gstin=SECOND).exists())

    def test_editing_without_the_field_keeps_the_type(self):
        self._add(SECOND, "sez_unit")
        second = ReconVerticalGstin.objects.get(gstin=SECOND)
        self.client.post(reverse("reconciliation:vertical_gstin_save", args=[second.pk]),
                         {"state": "GJ", "gstin": SECOND})
        second.refresh_from_db()
        self.assertEqual(second.registration_type, ReconVerticalGstin.SEZ_UNIT)

    def test_users_cannot_add_gstins(self):
        user = get_user_model().objects.create_user("plain", "p@merillife.com")
        ReconUserAccess.objects.create(user=user, can_view=True)
        self.client.force_login(user)
        self._add(SECOND, "sez_unit")
        self.assertFalse(ReconVerticalGstin.objects.filter(gstin=SECOND).exists())

    def test_bulk_upload_sets_and_keeps_the_type(self):
        def upload(rows):
            wb = Workbook()
            ws = wb.active
            ws.title = VERTICAL_BULK_SHEET
            ws.append(VERTICAL_BULK_COLUMNS)
            for row in rows:
                ws.append(row)
            buffer = io.BytesIO()
            wb.save(buffer)
            buffer.seek(0)
            buffer.name = "v.xlsx"
            return self.client.post(reverse("reconciliation:vertical_bulk_upload"),
                                    {"file": buffer})

        upload([("MDPL", "GJ", FIRST, "TRUE", ""),
                ("MDPL", "GJ", SECOND, "TRUE", "SEZ unit")])
        self.assertEqual(ReconVerticalGstin.objects.get(gstin=SECOND).registration_type,
                         ReconVerticalGstin.SEZ_UNIT)
        self.assertEqual(ReconVerticalGstin.objects.get(gstin=FIRST).registration_type,
                         ReconVerticalGstin.REGULAR)
        # Blank keeps what is there.
        upload([("MDPL", "GJ", SECOND, "TRUE", "")])
        self.assertEqual(ReconVerticalGstin.objects.get(gstin=SECOND).registration_type,
                         ReconVerticalGstin.SEZ_UNIT)
        response = upload([("MDPL", "GJ", SECOND, "TRUE", "Branch")])
        self.assertIn("Registration+must+be", response.url)
