"""
Only verticals with a registered GSTIN can be picked, uploaded to or assigned.

A vertical counts when it is active in the Vertical Master and has at least
one active GSTIN. Location lists (``MHPL_GJ``) also need that state's GSTIN.
Records elsewhere stay visible; this governs what can be chosen.

Kept as a flat ``tests_*.py`` module because the repository ignores
``tests/`` and ``test_*.py``; Django's runner still discovers it.
"""
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from reconciliation import roles
from reconciliation.models import (ReconRecord, ReconUserAccess, ReconUserVertical,
                                   ReconVerticalGstin, ReconVerticalMaster)


class RegisteredVerticalTests(TestCase):

    def setUp(self):
        master = ReconVerticalMaster.objects.create
        self.mhpl = master(code="MHPL", name="MHPL")
        ReconVerticalGstin.objects.create(vertical=self.mhpl, state="GJ",
                                          gstin="24AAHCM1404G1ZZ")
        self.mdpl = master(code="MDPL", name="MDPL")                 # no GSTIN at all
        msx = master(code="MSX", name="MSX")                         # GSTIN switched off
        ReconVerticalGstin.objects.create(vertical=msx, state="GJ",
                                          gstin="24AAACM9999X1Z1", is_active=False)
        old = master(code="MOLD", name="MOLD", is_active=False)      # vertical switched off
        ReconVerticalGstin.objects.create(vertical=old, state="GJ", gstin="24AAACM8888Y1Z2")

        for name in ("MHPL_GJ", "MHPL_MH", "MDPL_GJ"):
            ReconRecord.objects.create(EntityName=name, DocumentNumber=name,
                                       DocumentType="Invoice")

        self.admin = get_user_model().objects.create_user("admin", "a@merillife.com")
        self.admin.groups.add(Group.objects.get_or_create(name=roles.ADMIN)[0])
        ReconUserAccess.objects.create(user=self.admin, can_view=True, can_upload=True,
                                       can_export=True)
        self.client.force_login(self.admin)

    def test_only_registered_verticals_are_usable(self):
        self.assertEqual(roles.registered_vertical_codes(), ["MHPL"])
        self.assertEqual(roles.available_vertical_codes(self.admin), ["MHPL"])
        self.assertTrue(roles.can_use_vertical_code(self.admin, "MHPL"))
        for code in ("MDPL", "MSX", "MOLD"):
            self.assertFalse(roles.can_use_vertical_code(self.admin, code), code)

    def test_location_lists_need_that_states_gstin(self):
        options = self.client.get(reverse("reconciliation:filter_options")).json()["options"]
        vendors = [option["value"] for option in options["vendors"]]
        self.assertEqual(vendors, ["MHPL_GJ"])          # MHPL_MH has no GSTIN; MDPL none
        export = self.client.get(reverse("reconciliation:export_options")).json()
        self.assertEqual([loc["value"] for loc in export["locations"]], ["MHPL_GJ"])

    def test_records_from_unregistered_verticals_stay_visible(self):
        visible = set(roles.scope_records(self.admin, ReconRecord.objects.all())
                      .values_list("EntityName", flat=True))
        self.assertEqual(visible, {"MHPL_GJ", "MHPL_MH", "MDPL_GJ"})

    def test_upload_to_an_unregistered_vertical_is_refused(self):
        with patch("reconciliation.views.importer.start_job") as start:
            response = self.client.post(reverse("reconciliation:upload"), {
                "file": SimpleUploadedFile("x.csv", b"EntityName\n"), "vertical": "MDPL"})
        self.assertIn(response.status_code, (400, 403))
        start.assert_not_called()

    def test_assigning_an_unregistered_vertical_is_refused(self):
        add = self.client.post(reverse("reconciliation:recon_users_add"), {
            "email": "new@merillife.com", "name": "New", "role": roles.USER,
            "verticals": ["MDPL"], "access_flags_present": "1", "can_view": "on"})
        self.assertIn("GSTIN", add.url.replace("+", " "))
        self.assertFalse(get_user_model().objects.filter(email="new@merillife.com").exists())

        member = get_user_model().objects.create_user("member", "m@merillife.com")
        member.groups.add(Group.objects.get_or_create(name=roles.USER)[0])
        ReconUserVertical.objects.create(user=member, vertical=self.mhpl)
        self.client.post(reverse("reconciliation:recon_users_bulk_assign"),
                         {"vertical": "MDPL", "member_ids": [member.pk]})
        self.assertFalse(ReconUserVertical.objects.filter(user=member, code="MDPL").exists())
