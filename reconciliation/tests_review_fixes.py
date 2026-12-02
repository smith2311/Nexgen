"""
Regression tests for the reconciliation pre-production review.

Each class pins one fix so it cannot quietly come back:

* CrossVerticalUploadTests — an upload could overwrite, re-home or
  soft-delete another vertical's records.
* BulkUserUploadTests — bulk upload and add-by-email reactivated and renamed
  accounts outside the module.
* EditCapabilityTests — View-only accounts could create, edit, delete and
  restore records; a view-only Admin could edit the masters.
* RestoreGuardTests — "restoring" an active Admin demoted them, on
  anyone, including yourself and platform administrators.
* RoleDefaultTests — an access row created with all-False defaults locked a
  promoted user out of the module.

The migration fix has its own module (tests_vertical_migrations.py), as does
the pivot/drill-down spelling fix (tests_pivot_drilldown.py).

Kept as a flat ``tests_*.py`` module because the repository ignores
``tests/`` and ``test_*.py``; Django's runner still discovers it.
"""
import datetime as dt
import io
import json
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import Workbook

from reconciliation import importer, roles, views
from reconciliation.models import (ReconBillingType, ReconImportJob, ReconRecord,
                                   ReconUserAccess, ReconUserVertical,
                                   ReconVerticalGstin, ReconVerticalMaster)

User = get_user_model()


def vertical(code):
    master = ReconVerticalMaster.objects.get_or_create(code=code, defaults={"name": code})[0]
    # A vertical is only usable once a GSTIN is registered under it
    # (roles.registered_vertical_codes), so test verticals get one.
    ReconVerticalGstin.objects.get_or_create(
        vertical=master, state="TEST",
        defaults={"gstin": f"99{code[:5]:X<5}{ReconVerticalGstin.objects.count():04d}Z1Z9"})
    return master


def account(name, role=None, *, verticals=("MHPL",), **flags):
    user = User.objects.create_user(username=name, email=f"{name}@merillife.com")
    if role:
        user.groups.add(Group.objects.get_or_create(name=role)[0])
    if flags:
        ReconUserAccess.objects.create(user=user, **flags)
    for code in verticals:
        ReconUserVertical.objects.create(user=user, vertical=vertical(code))
    return user


class CrossVerticalUploadTests(TestCase):
    """An MMIPL upload must never touch an MHPL record."""

    GSTIN = "07AAHCM1406E1ZX"

    def setUp(self):
        self.uploader = account("uploader", roles.USER, verticals=("MMIPL",),
                                can_view=True, can_upload=True, can_export=True)
        mhpl = vertical("MHPL")
        vertical("MMIPL")
        self.victim = ReconRecord.objects.create(
            EntityName="MHPL_Delhi", EntityGstin=self.GSTIN, DocumentNumber="INV-1",
            DocumentType="Invoice", GstDocumentDate=dt.date(2026, 9, 1),
            GSTDocumentTaxableValue=Decimal("100"), ReasonRemark="All Field Ok",
            Health="ok", SourceFile="mhpl.xlsx")
        self.mhpl = mhpl

    def _upload(self, rows):
        job = ReconImportJob.objects.create(
            kind=ReconImportJob.KIND_IMPORT, created_by=self.uploader,
            filename="mmipl.xlsx", vertical_name="MMIPL", vertical_codes=["MMIPL"],
            summary={})
        return importer._upsert_all(job, rows, "uploader", "mmipl.xlsx", timezone.now())

    def _row(self, **values):
        base = {"EntityName": "MMIPL_Delhi", "EntityGstin": self.GSTIN,
                "DocumentNumber": "INV-1", "DocumentType": "Invoice",
                "GstDocumentDate": dt.date(2026, 9, 1),
                "GSTDocumentTaxableValue": Decimal("999"),
                "ReasonRemark": "All Field Ok", "Health": "ok"}
        base.update(values)
        return base

    def _victim_unchanged(self):
        self.victim.refresh_from_db()
        self.assertEqual((self.victim.EntityName, self.victim.SourceFile,
                          self.victim.GSTDocumentTaxableValue, self.victim.IsDeleted),
                         ("MHPL_Delhi", "mhpl.xlsx", Decimal("100.00"), False))

    def test_another_verticals_document_is_refused_not_overwritten(self):
        summary = self._upload([self._row()])
        self._victim_unchanged()
        self.assertEqual(summary["skipped_out_of_scope"], 1)
        self.assertEqual(summary["added"] + summary["updated"], 0)
        self.assertIn("MHPL_Delhi", summary["out_of_scope_rows"][0]["reason"])

    def test_a_gstin_registered_to_another_vertical_is_refused(self):
        ReconVerticalGstin.objects.create(vertical=self.mhpl, state="Delhi", gstin=self.GSTIN)
        summary = self._upload([self._row(DocumentNumber="BRAND-NEW")])
        self.assertEqual(summary["skipped_out_of_scope"], 1)
        self.assertFalse(ReconRecord.objects.filter(DocumentNumber="BRAND-NEW").exists())
        self.assertIn("registered to MHPL", summary["out_of_scope_rows"][0]["reason"])

    def test_superseded_duplicates_of_another_vertical_are_not_soft_deleted(self):
        # Historic append-mode duplicates: the old upsert archived all but the
        # newest, wherever they belonged.
        twin = ReconRecord.objects.create(
            EntityName="MHPL_Delhi", EntityGstin=self.GSTIN, DocumentNumber="INV-1",
            DocumentType="Invoice", GstDocumentDate=dt.date(2026, 9, 1),
            ReasonRemark="All Field Ok", Health="ok")
        self._upload([self._row()])
        twin.refresh_from_db()
        self.assertFalse(twin.IsDeleted)
        self._victim_unchanged()

    def test_own_vertical_rows_still_import(self):
        summary = self._upload([self._row(EntityGstin="33AAACM1234B1ZQ",
                                          DocumentNumber="MMIPL-1")])
        self.assertEqual(summary["added"], 1)
        self.assertEqual(summary["skipped_out_of_scope"], 0)


class BulkUserUploadTests(TestCase):
    """A Recon-Admin may grant module access — nothing at the account level."""

    def setUp(self):
        vertical("MHPL")
        self.admin = account("bulkadmin", roles.ADMIN,
                             can_view=True, can_upload=True, can_export=True)
        self.leaver = User.objects.create_user(
            username="leaver", email="leaver@merillife.com", first_name="Original",
            is_active=False)
        self.leaver.groups.add(Group.objects.get_or_create(name="OtherModule-Admin")[0])
        self.colleague = User.objects.create_user(
            username="colleague", email="colleague@merillife.com", first_name="Keep Me")
        self.client.force_login(self.admin)

    def _bulk(self, *rows):
        wb = Workbook()
        sheet = wb.active
        sheet.title = "Users"
        sheet.append(views.BULK_USER_COLUMNS)
        for row in rows:
            sheet.append(row)
        buffer = io.BytesIO()
        wb.save(buffer)
        buffer.seek(0)
        buffer.name = "users.xlsx"
        return self.client.post(reverse("reconciliation:recon_users_bulk_upload"),
                                {"file": buffer})

    def test_bulk_upload_skips_inactive_accounts_and_renames_nobody(self):
        response = self._bulk(
            ("leaver@merillife.com", "Renamed", "FALSE", "TRUE", "MHPL"),
            ("colleague@merillife.com", "Renamed Too", "FALSE", "TRUE", "MHPL"))
        self.leaver.refresh_from_db()
        self.colleague.refresh_from_db()
        self.assertFalse(self.leaver.is_active)
        self.assertEqual(self.leaver.first_name, "Original")
        self.assertIsNone(roles.role_of(self.leaver))
        self.assertEqual(self.colleague.first_name, "Keep Me")
        self.assertEqual(roles.role_of(self.colleague), roles.USER)
        self.assertIn("skipped", response.url)
        self.assertIn("leaver%40merillife.com", response.url)

    def test_add_by_email_refuses_an_inactive_account_and_renames_nobody(self):
        url = reverse("reconciliation:recon_users_add")
        self.client.post(url, {"email": "leaver@merillife.com", "name": "Renamed",
                               "role": roles.USER, "verticals": ["MHPL"],
                               "access_flags_present": "1", "can_view": "on"})
        self.leaver.refresh_from_db()
        self.assertFalse(self.leaver.is_active)
        self.assertIsNone(roles.role_of(self.leaver))

        self.client.post(url, {"email": "colleague@merillife.com", "name": "Renamed",
                               "role": roles.USER, "verticals": ["MHPL"],
                               "access_flags_present": "1", "can_view": "on"})
        self.colleague.refresh_from_db()
        self.assertEqual(self.colleague.first_name, "Keep Me")
        self.assertEqual(roles.role_of(self.colleague), roles.USER)


class EditCapabilityTests(TestCase):
    """Editing needs Upload; the masters need Admin and Upload — as CAPABILITIES says."""

    def setUp(self):
        self.record = ReconRecord.objects.create(
            EntityName="MHPL_GJ", EntityGstin="24AAHCM1404G1ZZ", DocumentNumber="DOC",
            DocumentType="Invoice", ReasonRemark="All Field Ok", Health="ok")
        self.rule = ReconBillingType.objects.create(code="ZT01", description="Test")

    def _attempts(self, user):
        self.client.force_login(user)
        json_post = {"data": json.dumps({}), "content_type": "application/json"}
        return [
            self.client.post(reverse("reconciliation:record_save",
                                     args=[self.record.pk]), **json_post).status_code,
            self.client.post(reverse("reconciliation:record_delete",
                                     args=[self.record.pk])).status_code,
            self.client.post(reverse("reconciliation:record_restore",
                                     args=[self.record.pk])).status_code,
            self.client.post(reverse("reconciliation:record_create"), **json_post).status_code,
            self.client.post(reverse("reconciliation:billing_type_save",
                                     args=[self.rule.pk]), **json_post).status_code,
        ]

    def test_view_only_user_cannot_change_records(self):
        viewer = account("viewer", roles.USER, can_view=True, can_upload=False,
                         can_export=True)
        self.assertFalse(roles.can_edit(viewer))
        self.assertFalse(roles.permissions_for(viewer)["edit"])
        self.assertEqual(self._attempts(viewer), [403] * 5)

    def test_view_only_admin_cannot_change_records_or_masters(self):
        admin = account("roadmin", roles.ADMIN, can_view=True, can_upload=False,
                        can_export=True)
        self.assertFalse(roles.can_manage_masters(admin))
        self.assertEqual(self._attempts(admin), [403] * 5)

    def test_upload_enabled_admin_can(self):
        admin = account("rwadmin", roles.ADMIN, can_view=True, can_upload=True,
                        can_export=True)
        self.assertTrue(roles.can_edit(admin) and roles.can_manage_masters(admin))
        codes = self._attempts(admin)
        self.assertNotIn(403, codes, codes)


class RestoreGuardTests(TestCase):

    def setUp(self):
        vertical("MHPL")
        self.admin = account("restorer", roles.ADMIN,
                             can_view=True, can_upload=True, can_export=True)
        self.other_admin = account("otheradmin", roles.ADMIN,
                                   can_view=True, can_upload=True, can_export=True)
        self.client.force_login(self.admin)

    def _restore(self, user):
        return self.client.post(reverse("reconciliation:recon_users_restore", args=[user.pk]))

    def test_restoring_an_active_admin_changes_nothing(self):
        response = self._restore(self.other_admin)
        self.assertEqual(roles.role_of(self.other_admin), roles.ADMIN)
        self.assertIn("not+revoked", response.url)

    def test_self_restore_is_refused(self):
        response = self._restore(self.admin)
        self.assertEqual(roles.role_of(self.admin), roles.ADMIN)
        self.assertIn("your+own", response.url)

    def test_platform_admin_is_refused(self):
        root = User.objects.create_superuser("root", "root@merillife.com", None)
        self.assertEqual(self._restore(root).status_code, 403)

    def test_a_revoked_user_comes_back_with_access(self):
        user = account("comeback", roles.USER)          # no access row at all
        self.client.post(reverse("reconciliation:recon_users_revoke", args=[user.pk]))
        self.assertIsNone(roles.role_of(user))
        self._restore(user)
        self.assertEqual(roles.role_of(user), roles.USER)
        self.assertTrue(roles.can_access(user))


class RoleDefaultTests(TestCase):

    def setUp(self):
        vertical("MHPL")
        self.admin = account("promoter", roles.ADMIN,
                             can_view=True, can_upload=True, can_export=True)
        self.client.force_login(self.admin)

    def _promote(self, user):
        self.client.post(reverse("reconciliation:recon_users_set_role", args=[user.pk]),
                         {"role": roles.ADMIN})

    def test_promoting_a_user_without_an_access_row_grants_admin_defaults(self):
        user = account("fresh", roles.USER)
        self._promote(user)
        self.assertTrue(roles.can_access(user))
        self.assertTrue(roles.can_import(user))

    def test_promoting_a_user_with_an_all_off_row_heals_it(self):
        user = account("stale", roles.USER, can_view=False, can_upload=False,
                       can_export=False)
        self._promote(user)
        self.assertTrue(roles.can_access(user))

    def test_a_deliberately_view_only_admin_is_left_view_only(self):
        user = account("viewonly", roles.USER, can_view=True, can_upload=False,
                       can_export=False)
        self._promote(user)
        self.assertTrue(roles.can_view(user))
        self.assertFalse(roles.can_import(user))


class RecordCreateGstinOwnershipTests(TestCase):
    OTHER_GSTIN = "24AAHCM1406E1Z1"
    MINE_GSTIN = "33AAACM1234B1ZQ"

    def setUp(self):
        mine = vertical("MMIPL")
        owner = vertical("MHPL")
        ReconVerticalGstin.objects.create(vertical=owner, state="GJ", gstin=self.OTHER_GSTIN)
        ReconVerticalGstin.objects.create(vertical=mine, state="TN", gstin=self.MINE_GSTIN)
        self.user = account(
            "manual", roles.USER, verticals=("MMIPL",),
            can_view=True, can_upload=True, can_export=True,
        )
        self.client.force_login(self.user)

    def _create(self, gstin):
        return self.client.post(
            reverse("reconciliation:record_create"),
            data=json.dumps({
                "EntityName": "MMIPL_TN",
                "EntityGstin": gstin,
                "DocumentNumber": "MANUAL-1",
                "DocumentType": "Invoice",
            }),
            content_type="application/json",
        )

    def test_cannot_create_against_another_verticals_gstin(self):
        response = self._create(self.OTHER_GSTIN)
        self.assertEqual(response.status_code, 403)
        self.assertIn("belongs to MHPL", response.json()["error"])
        self.assertFalse(ReconRecord.objects.filter(DocumentNumber="MANUAL-1").exists())

    def test_cannot_create_against_an_unregistered_gstin(self):
        response = self._create("27AAHCM1404G1ZT")
        self.assertEqual(response.status_code, 403)
        self.assertIn("not registered", response.json()["error"])
        self.assertFalse(ReconRecord.objects.filter(DocumentNumber="MANUAL-1").exists())

    def test_can_create_against_the_assigned_verticals_gstin(self):
        response = self._create(self.MINE_GSTIN)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(ReconRecord.objects.filter(
            DocumentNumber="MANUAL-1", EntityGstin=self.MINE_GSTIN).exists())
