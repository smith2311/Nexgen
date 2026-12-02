"""The Add record form files a record under its GSTIN's vertical.

The form (templates/reconciliation/records.html) has no vertical field, so it
posts only a GSTIN. ``record_create`` used to refuse a blank vertical before it
looked at the GSTIN, which answered a bare 403 page - "The server returned an
unexpected response (403)" - to EVERY user, an admin and a user's own GSTIN
included. The vertical is now taken from the GSTIN's registration, the same
``<code>_<state>`` name every imported record carries, and the GSTIN rule is the
one that decides.

Kept as a flat ``tests_*.py`` module because the repository ignores ``tests/``.
"""
import json

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from reconciliation import roles
from reconciliation.models import (ReconRecord, ReconUserAccess, ReconUserVertical,
                                   ReconVerticalGstin, ReconVerticalMaster)

OWN = "07AAHCM1406E1ZX"       # registered under MHPL, state Delhi
OTHER = "26AAQCM3278F1Z4"     # registered under MMIPL, state DNH
UNREGISTERED = "29AAACR1234A1Z5"


class AddRecordTests(TestCase):

    def setUp(self):
        User = get_user_model()
        self.mhpl = ReconVerticalMaster.objects.create(name="MHPL")
        self.mmipl = ReconVerticalMaster.objects.create(name="MMIPL")
        ReconVerticalGstin.objects.create(vertical=self.mhpl, state="Delhi", gstin=OWN)
        ReconVerticalGstin.objects.create(vertical=self.mmipl, state="DNH", gstin=OTHER)

        self.limited = User.objects.create_user("limited", "limited@merillife.com")
        self.limited.groups.add(Group.objects.get_or_create(name=roles.USER)[0])
        ReconUserAccess.objects.create(user=self.limited, can_view=True, can_upload=True)
        ReconUserVertical.objects.create(user=self.limited, code="MHPL", name="MHPL", vertical=self.mhpl)

        self.admin = User.objects.create_user("recon-admin", "ra@merillife.com")
        self.admin.groups.add(Group.objects.get_or_create(name=roles.ADMIN)[0])
        ReconUserAccess.objects.create(user=self.admin, can_view=True, can_upload=True)

    def _add(self, user, **fields):
        """POST exactly what the Add record form sends: no EntityName."""
        self.client.force_login(user)
        payload = {"DocumentNumber": "QA-ADD-1", "DocumentType": "Invoice",
                   "GSTBillToTradeName": "Test party", "GSTDocumentValue": "100"}
        payload.update(fields)
        return self.client.post(reverse("reconciliation:record_create"),
                                data=json.dumps(payload), content_type="application/json")

    def test_a_user_adds_a_record_under_their_own_gstin(self):
        response = self._add(self.limited, EntityGstin=OWN)
        self.assertEqual(response.status_code, 200, response.content[:200])
        record = ReconRecord.objects.get(DocumentNumber="QA-ADD-1")
        self.assertEqual(record.EntityName, "MHPL_Delhi")          # <code>_<state>, as imports name it
        self.assertEqual(record.CreatedBy, "limited")

    def test_another_verticals_gstin_is_refused_with_a_clear_message(self):
        response = self._add(self.limited, EntityGstin=OTHER)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response["Content-Type"], "application/json")   # not a bare HTML 403 page
        self.assertIn(f"GSTIN {OTHER} belongs to MMIPL, which is not assigned to you.",
                      response.json()["error"])
        self.assertFalse(ReconRecord.objects.filter(DocumentNumber="QA-ADD-1").exists())

    def test_an_admin_can_add_under_any_registered_gstin(self):
        for gstin, expected in ((OWN, "MHPL_Delhi"), (OTHER, "MMIPL_DNH")):
            with self.subTest(gstin=gstin):
                ReconRecord.objects.filter(DocumentNumber="QA-ADD-1").delete()
                response = self._add(self.admin, EntityGstin=gstin)
                self.assertEqual(response.status_code, 200, response.content[:200])
                self.assertEqual(ReconRecord.objects.get(DocumentNumber="QA-ADD-1").EntityName, expected)

    def test_an_unregistered_gstin_is_refused_with_a_clear_message(self):
        response = self._add(self.admin, EntityGstin=UNREGISTERED)
        self.assertEqual(response.status_code, 403)
        self.assertIn("is not registered in the Vertical Master", response.json()["error"])

    def test_no_gstin_and_no_vertical_asks_for_one(self):
        response = self._add(self.limited)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response["Content-Type"], "application/json")
        self.assertIn("GSTIN", response.json()["error"])

    def test_a_vertical_that_is_sent_is_kept(self):
        response = self._add(self.limited, EntityGstin=OWN, EntityName="MHPL_Delhi")
        self.assertEqual(response.status_code, 200, response.content[:200])
        self.assertEqual(ReconRecord.objects.get(DocumentNumber="QA-ADD-1").EntityName, "MHPL_Delhi")
