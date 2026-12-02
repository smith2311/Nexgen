"""
A vertical always has at least one state with a registered GSTIN.

A new vertical is created together with its first state and GSTIN, and the
last GSTIN of a vertical cannot be deleted.

Kept as a flat ``tests_*.py`` module because the repository ignores
``tests/`` and ``test_*.py``; Django's runner still discovers it.
"""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from reconciliation import roles
from reconciliation.models import ReconUserAccess, ReconVerticalGstin, ReconVerticalMaster


class VerticalRequiresGstinTests(TestCase):

    def setUp(self):
        admin = get_user_model().objects.create_user("admin", "a@merillife.com")
        admin.groups.add(Group.objects.get_or_create(name=roles.ADMIN)[0])
        ReconUserAccess.objects.create(user=admin, can_view=True, can_upload=True)
        self.client.force_login(admin)

    def _create(self, **data):
        return self.client.post(reverse("reconciliation:vertical_create"), data)

    def test_a_vertical_without_a_state_and_gstin_is_refused(self):
        response = self._create(code="MNEW")
        self.assertFalse(ReconVerticalMaster.objects.filter(code="MNEW").exists())
        self.assertIn("first+state", response.url)

    def test_a_vertical_is_created_with_its_first_gstin(self):
        self._create(code="MNEW", state="GJ", gstin="24AAHCM1404G1ZZ")
        vertical = ReconVerticalMaster.objects.get(code="MNEW")
        self.assertEqual(list(vertical.gstins.values_list("state", "gstin")),
                         [("GJ", "24AAHCM1404G1ZZ")])
        self.assertIn("MNEW", roles.registered_vertical_codes())

    def test_a_bad_or_taken_gstin_creates_nothing(self):
        self._create(code="MNEW", state="GJ", gstin="27AAHCM1404G1ZZ")   # 27 is not GJ
        self.assertFalse(ReconVerticalMaster.objects.filter(code="MNEW").exists())
        self._create(code="MONE", state="GJ", gstin="24AAHCM1404G1ZZ")
        self._create(code="MTWO", state="GJ", gstin="24AAHCM1404G1ZZ")   # already MONE's
        self.assertFalse(ReconVerticalMaster.objects.filter(code="MTWO").exists())

    def test_the_last_gstin_cannot_be_deleted(self):
        self._create(code="MNEW", state="GJ", gstin="24AAHCM1404G1ZZ")
        only = ReconVerticalGstin.objects.get(gstin="24AAHCM1404G1ZZ")
        self.client.post(reverse("reconciliation:vertical_gstin_delete", args=[only.pk]))
        self.assertTrue(ReconVerticalGstin.objects.filter(pk=only.pk).exists())

        second = ReconVerticalGstin.objects.create(
            vertical=only.vertical, state="MH", gstin="27AAHCM1404G1Z3")
        self.client.post(reverse("reconciliation:vertical_gstin_delete", args=[second.pk]))
        self.assertFalse(ReconVerticalGstin.objects.filter(pk=second.pk).exists())
