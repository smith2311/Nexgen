"""
Month-wise uploads, vertical scoping and the access matrix.

Converted from the pytest module ``reconciliation/tests/test_monthwise_access.py``
to Django ``TestCase``s, and moved to a flat ``tests_*.py`` module: the old
file sat in a folder with no ``__init__.py`` that ``.gitignore`` also hides, so
``manage.py test reconciliation`` never ran it. Plain ``assert`` is kept for
the bulk of the checks — it reads the same and works under unittest.

Six tests had gone stale and failed under pytest; each is noted where fixed.
"""
import datetime as dt
import importlib
import io
import json
import os
import unittest
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import Http404, HttpResponse
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from reconciliation import exports, filters, importer, pivot, roles
from reconciliation import views
from reconciliation.models import (ReconBillingType, ReconImportJob, ReconMonthlyRun,
                                   ReconRecord, ReconRecordRevision, ReconRunItem,
                                   ReconUserAccess, ReconUserVertical,
                                   ReconVerticalGstin, ReconVerticalMaster)

VERT_A = "MHPL_GJ"
VERT_B = "MDPL_GJ"


def master(vertical):
    """The parent master for a ``CODE_State`` value.

    Masters are keyed by parent code (``MHPL``) since 0023. The old helper
    asked for ``name="MHPL_GJ"``, which save() stores as ``MHPL`` — so the
    second call missed it, created another, and hit the unique constraint.
    """
    code = roles.vertical_code(vertical)
    parent = ReconVerticalMaster.objects.get_or_create(code=code, defaults={"name": code})[0]
    # A vertical is only usable once a GSTIN is registered under it
    # (roles.registered_vertical_codes), so test verticals get one.
    state = vertical.partition("_")[2] or "GJ"
    ReconVerticalGstin.objects.get_or_create(
        vertical=parent, state=state,
        defaults={"gstin": f"24{code[:5]:X<5}{ReconVerticalGstin.objects.count():04d}Z1Z9"})
    return parent


def member(name, role=roles.USER, *, vertical=VERT_A, view=True,
           upload=False, export=True):
    master(vertical)
    user = get_user_model().objects.create_user(username=name, email=f"{name}@example.com")
    user.groups.add(Group.objects.get_or_create(name=role)[0])
    ReconUserAccess.objects.create(user=user, can_view=view, can_upload=upload,
                                   can_export=export)
    ReconUserVertical.objects.create(user=user, name=vertical)
    return user


def saved(vertical, number, date, uploaded):
    return ReconRecord.objects.create(
        EntityName=vertical, EntityGstin=f"GSTIN-{vertical}",
        DocumentNumber=number, DocumentType="Invoice",
        GstDocumentDate=date, UploadedAt=uploaded, Segment="GST",
        Gstr1Section="B2B", ReasonRemark="All Field Ok", Health="ok")


def body(response):
    """A download's bytes. Exports are streamed FileResponses now (they used
    to buffer the whole file in an HttpResponse), so ``.content`` is gone."""
    if getattr(response, "streaming", False):
        return b"".join(response.streaming_content)
    return response.content


class FilteringTests(TestCase):

    def test_financial_gst_and_upload_month_filters_are_combined(self):
        user = member("filteruser")
        april = timezone.make_aware(dt.datetime(2026, 4, 5))
        may = timezone.make_aware(dt.datetime(2026, 5, 5))
        march_invoice = saved(VERT_A, "MARCH", dt.date(2026, 3, 28), april)
        saved(VERT_A, "APRIL", dt.date(2026, 4, 2), may)
        saved(VERT_B, "OTHER", dt.date(2026, 3, 28), april)

        data = {"financial_year": "2025-26", "month": "3", "upload_year": "2026",
                "upload_month": "4", "date_from": "2026-03-01",
                "date_to": "2026-03-31", "upload_from": "2026-04-01",
                "upload_to": "2026-04-30"}
        queryset, _ = filters.filtered_records(data, user=user)
        assert list(queryset) == [march_invoice]
        assert filters.filtered_records({**data, "financial_year": "2026-27"},
                                        user=user)[0].count() == 0
        assert filters.filtered_records({**data, "upload_month": "5"},
                                        user=user)[0].count() == 0


class VerticalScopeTests(TestCase):

    def test_vertical_isolation_and_permission_matrix(self):
        admin = member("viewadmin", roles.ADMIN, upload=False)
        viewer = member("viewer", roles.USER, upload=False)
        uploader = member("uploader", roles.USER, upload=True)
        saved(VERT_A, "ALLOWED", dt.date(2026, 4, 1), timezone.now())
        other = saved(VERT_B, "DENIED", dt.date(2026, 4, 1), timezone.now())

        # An Admin's scope is every vertical: full scope is part of what the
        # role means, not a per-user assignment.
        self.client.force_login(admin)
        assert self.client.get(reverse("reconciliation:records_data")).json()["filtered"] == 2

        # A User sees only their assigned verticals, by every route into the data.
        self.client.force_login(viewer)
        assert self.client.get(reverse("reconciliation:records_data")).json()["filtered"] == 1
        request = RequestFactory().get(reverse("reconciliation:record_detail", args=[other.pk]))
        request.user = viewer
        with self.assertRaises(Http404):
            views.record_detail(request, other.pk)
        create_request = RequestFactory().post(
            reverse("reconciliation:record_create"),
            data=json.dumps({"EntityName": VERT_B, "DocumentNumber": "FORGED"}),
            content_type="application/json")
        create_request.user = uploader
        with self.assertRaises(PermissionDenied):
            views.record_create(create_request)
        exported = self.client.get(reverse("reconciliation:export_records"))
        assert exported.status_code == 200
        workbook = load_workbook(io.BytesIO(body(exported)), read_only=True)
        try:
            rows = list(workbook.active.iter_rows(values_only=True))
            assert len(rows) == 2
            assert rows[1][0] == f"GSTIN-{VERT_A}"
        finally:
            workbook.close()
        upload_url = reverse("reconciliation:upload")
        request = RequestFactory().post(upload_url, {
            "file": SimpleUploadedFile("sample.csv", b"EntityGstin,DocumentNumber\n"),
            "vertical": VERT_A})
        request.user = admin
        with self.assertRaises(PermissionDenied):
            views.upload(request)

        self.client.force_login(uploader)
        assert self.client.post(upload_url, {"file": SimpleUploadedFile("sample.csv", b"x"),
                                             "vertical": VERT_B}).status_code == 403
        with patch("reconciliation.views.importer.start_job"):
            response = self.client.post(upload_url, {
                "file": SimpleUploadedFile("sample.csv", b"EntityGstin,DocumentNumber\n"),
                "vertical": VERT_A})
        assert response.status_code == 200
        assert ReconImportJob.objects.get(pk=response.json()["job"]["id"]).vertical_name == "MHPL"

    def test_multi_vertical_upload_keeps_only_selected_assigned_rows(self):
        user = member("multi-uploader", upload=True)
        master(VERT_B)
        ReconUserVertical.objects.create(user=user, name=VERT_B)
        self.client.force_login(user)

        with patch("reconciliation.views.importer.start_job"):
            response = self.client.post(reverse("reconciliation:upload"), {
                "file": SimpleUploadedFile("all-verticals.csv", b"EntityName\n"),
                "verticals": ["MHPL", "MDPL"],
            })
        assert response.status_code == 200
        job = ReconImportJob.objects.get(pk=response.json()["job"]["id"])
        assert job.selected_vertical_codes == ["MHPL", "MDPL"]

        # The third vertical is registered (an unregistered one now refuses the
        # whole file — see tests_unregistered_upload.py) but not assigned to
        # this user, so its row must be skipped rather than staged.
        master("MMIPL_GJ")
        rows = [{"EntityName": VERT_A}, {"EntityName": VERT_B},
                {"EntityName": "MMIPL_GJ"}]

        def classified(values, **_kwargs):
            return {**values, "ReasonRemark": "All Field Ok", "RulesVersion": "test"}

        with patch("reconciliation.importer.parsing.iter_file", side_effect=lambda *a, **k: iter(rows)), \
             patch("reconciliation.importer.parsing.count_known_headers", return_value=1), \
             patch("reconciliation.importer.parsing.map_row", side_effect=lambda value: dict(value)), \
             patch("reconciliation.importer.netted_einv_only_ids", return_value=set()), \
             patch("reconciliation.importer.load_masters", return_value={}), \
             patch("reconciliation.importer.classify_values", side_effect=classified):
            importer._run_read(job)

        job.refresh_from_db()
        try:
            staged = importer.read_stage(job.stage_path)
            assert [row["EntityName"] for row in staged] == [VERT_A, VERT_B]
            assert "outside the selected verticals were skipped" in job.message
        finally:
            if job.stage_path and os.path.exists(job.stage_path):
                os.remove(job.stage_path)

    def test_empty_upload_selection_defaults_to_the_account_scope(self):
        user = member("default-scope-uploader", upload=True)
        master(VERT_B)
        ReconUserVertical.objects.create(user=user, name=VERT_B)
        self.client.force_login(user)

        with patch("reconciliation.views.importer.start_job"):
            response = self.client.post(reverse("reconciliation:upload"), {
                "file": SimpleUploadedFile("all-verticals.csv", b"EntityName\n"),
            })
        assert response.status_code == 200
        job = ReconImportJob.objects.get(pk=response.json()["job"]["id"])
        assert job.selected_vertical_codes == ["MDPL", "MHPL"]

    def test_parent_vertical_assignment_covers_all_current_and_future_states(self):
        user = member("parent-scope")
        parent = ReconVerticalMaster.objects.get(code="MHPL")
        # The master retains the parent only; raw dump rows retain their own
        # state suffix and are still covered by the one MHPL assignment.
        assert parent.name == "MHPL"
        assert parent.state == ""
        saved(VERT_A, "GUJARAT", dt.date(2026, 4, 1), timezone.now())
        saved("MHPL_MH", "MAHARASHTRA", dt.date(2026, 4, 1), timezone.now())
        saved(VERT_B, "OTHER", dt.date(2026, 4, 1), timezone.now())

        assert roles.assigned_vertical_codes(user) == ["MHPL"]
        assert set(roles.scope_records(user, ReconRecord.objects.all()).values_list(
            "DocumentNumber", flat=True)) == {"GUJARAT", "MAHARASHTRA"}
        assert roles.can_use_vertical(user, "MHPL_NEW_STATE")
        assert not roles.can_use_vertical(user, VERT_B)

    def test_saved_run_detail_is_scoped_to_assigned_vertical(self):
        user = member("runviewer")
        other = ReconMonthlyRun.objects.create(vertical_name=VERT_B,
                                               financial_year="2025-26", month=3)
        request = RequestFactory().get(reverse("reconciliation:monthly_run_detail",
                                               args=[other.pk]))
        request.user = user
        with self.assertRaises(Http404):
            views.monthly_run_detail(request, other.pk)


class AccessAdminTests(TestCase):

    def test_bulk_user_upload_template_and_admin_precedence(self):
        admin = member("bulk-access-admin", roles.ADMIN, upload=True)
        master(VERT_B)
        self.client.force_login(admin)

        template = self.client.get(reverse("reconciliation:recon_users_bulk_template"))
        assert template.status_code == 200
        workbook = load_workbook(io.BytesIO(template.content), read_only=True)
        try:
            assert workbook.sheetnames == ["Users", "Examples", "Read me"]
            assert list(workbook["Examples"].iter_rows(values_only=True))[1:4] == [
                ("anita.admin@example.com", "Anita Admin", "TRUE", "FALSE", None),
                ("ravi.user@example.com", "Ravi User", "FALSE", "TRUE", "MHPL"),
                ("neha.user@example.com", "Neha User", "FALSE", "TRUE", "MHPL, MDPL"),
            ]
        finally:
            workbook.close()

        uploaded = SimpleUploadedFile(
            "users.csv",
            ("Email,Name,Admin,User,Verticals\n"
             "both@example.com,Both True,TRUE,TRUE,\n"
             "member@example.com,Member User,FALSE,TRUE,MHPL\n").encode(),
            content_type="text/csv")
        response = self.client.post(reverse("reconciliation:recon_users_bulk_upload"),
                                    {"file": uploaded})
        assert response.status_code == 302

        both = get_user_model().objects.get(email="both@example.com")
        assert roles.role_of(both) == roles.ADMIN
        assert not both.groups.filter(name=roles.USER).exists()
        member_user = get_user_model().objects.get(email="member@example.com")
        assert roles.role_of(member_user) == roles.USER
        assert list(member_user.recon_verticals.values_list("code", flat=True)) == ["MHPL"]

    def test_billing_type_master_can_create_update_and_delete(self):
        # Was created without Upload. CAPABILITIES grants the master to "Admin
        # and Upload enabled", which roles.can_manage_masters now enforces.
        admin = member("billing-type-admin", roles.ADMIN, upload=True)
        view_only_admin = member("billing-type-viewer", roles.ADMIN, upload=False)
        factory = RequestFactory()

        def post(payload, user=admin):
            request = factory.post("/reconciliation/api/billing-type/new/",
                                   data=json.dumps(payload), content_type="application/json")
            request.user = user
            return request

        payload = {
            "code": "ZF01", "description": "Future billing type", "doc_type": "Invoice",
            "gst_applicable": True, "einv_applicable": True, "ewb_applicable": False,
            "health": "ok", "is_active": True,
        }
        with self.assertRaises(PermissionDenied):
            views.billing_type_save(post(payload, view_only_admin), pk=None)

        created = views.billing_type_save(post(payload), pk=None)
        assert created.status_code == 200
        rule = ReconBillingType.objects.get(code="ZF01")

        updated = views.billing_type_save(post({
            "description": "Updated billing type", "doc_type": "Service",
            "gst_applicable": True, "einv_applicable": False, "ewb_applicable": False,
            "health": "warn", "is_active": False,
        }), pk=rule.pk)
        assert updated.status_code == 200
        rule.refresh_from_db()
        assert (rule.description, rule.doc_type, rule.health, rule.is_active) == (
            "Updated billing type", "Service", "warn", False)

        deleted = views.billing_type_delete(post({}), pk=rule.pk)
        assert deleted.status_code == 200
        assert not ReconBillingType.objects.filter(pk=rule.pk).exists()

    def test_admin_can_assign_vertical_and_make_an_admin_view_only(self):
        operator = member("securityadmin", roles.ADMIN, upload=True)
        master(VERT_B)
        add = RequestFactory().post(reverse("reconciliation:recon_users_add"), {
            "email": "second@example.com", "name": "Second Admin",
            "role": roles.ADMIN, "verticals": [VERT_B],
            "access_flags_present": "1", "can_view": "on", "can_upload": "on",
            "can_export": "on"})
        add.user = operator
        assert views.recon_users_add(add).status_code == 302
        user = get_user_model().objects.get(email="second@example.com")
        # The chosen vertical is recorded against the account; it does not
        # narrow an Admin. Assignments hold parent codes since 0022, so this
        # asserted the state-level name "MDPL_GJ" and had gone stale.
        assert list(ReconUserVertical.objects.filter(user=user)
                    .values_list("code", flat=True)) == ["MDPL"]
        assert roles.has_all_verticals(user)
        assert roles.can_import(user) and roles.can_view(user)

        change = RequestFactory().post(reverse("reconciliation:recon_users_update_access",
                                               args=[user.pk]), {
            "verticals": [VERT_B], "access_flags_present": "1",
            "can_view": "on", "can_export": "on"})
        change.user = operator
        assert views.recon_users_update_access(change, user.pk).status_code == 302
        assert roles.can_view(user) and roles.can_export(user)
        assert not roles.can_import(user)
        upload_only = member("uploadonly", roles.USER, view=False, upload=True,
                             export=False)
        assert roles.can_import(upload_only) and not roles.can_view(upload_only)
        assert not roles.can_export(upload_only)

        own_change = RequestFactory().post(reverse(
            "reconciliation:recon_users_update_access", args=[operator.pk]), {
                "verticals": [VERT_B], "access_flags_present": "1",
                "can_view": "on", "can_upload": "on"})
        own_change.user = operator
        assert views.recon_users_update_access(own_change, operator.pk).status_code == 302
        # Refused: the stored assignment is untouched by an admin editing themselves.
        assert list(ReconUserVertical.objects.filter(user=operator)
                    .values_list("code", flat=True)) == ["MHPL"]

    def test_vertical_assignment_requires_active_master_and_can_be_cleared(self):
        admin = member("masteradmin", roles.ADMIN, upload=True)
        unknown = RequestFactory().post(reverse("reconciliation:recon_users_add"), {
            "email": "unknown@example.com", "name": "Unknown",
            "role": roles.USER, "verticals": [VERT_B],
            "access_flags_present": "1", "can_view": "on"})
        unknown.user = admin
        views.recon_users_add(unknown)
        assert not get_user_model().objects.filter(email="unknown@example.com").exists()
        assert not roles.can_use_vertical(admin, VERT_B)
        access = ReconUserAccess.objects.get(user=admin)
        views._save_access(admin, {"can_view": access.can_view,
                                   "can_upload": access.can_upload,
                                   "can_export": access.can_export}, [])
        assert not ReconUserVertical.objects.filter(user=admin).exists()


class UploadHistoryTests(TestCase):

    def test_latest_upload_reconciles_pending_march_invoice_and_saves_runs(self):
        user = member("operator", roles.ADMIN, upload=True)
        first_job = ReconImportJob.objects.create(kind="import", created_by=user,
                                                  filename="march.csv", vertical_name=VERT_A)
        first = {"EntityName": VERT_A, "DocumentNumber": "MARCH-1",
                 "DocumentType": "Invoice", "GstDocumentDate": dt.date(2026, 3, 25),
                 "GSTDocumentTaxableValue": Decimal("100"),
                 "ReasonRemark": "E-Invoice data missing", "Health": "warn",
                 "Segment": "GST", "Gstr1Section": "B2B"}
        importer._upsert_all(first_job, [first], user.username, first_job.filename,
                             timezone.make_aware(dt.datetime(2026, 3, 31)))
        record = ReconRecord.objects.get(DocumentNumber="MARCH-1")
        assert ReconMonthlyRun.objects.get(upload_job=first_job).financial_year == "2025-26"
        assert ReconRunItem.objects.filter(monthly_run__upload_job=first_job).count() == 1

        second_job = ReconImportJob.objects.create(kind="import", created_by=user,
                                                   filename="april.csv", vertical_name=VERT_A)
        later = {"EntityName": VERT_A, "DocumentNumber": "MARCH-1",
                 "DocumentType": "Invoice", "EINVDocumentDate": dt.date(2026, 4, 2),
                 "EINVDocumentTaxableValue": Decimal("100"),
                 "EWBDocumentDate": dt.date(2026, 4, 2),
                 "EWBDocumentTaxableValue": Decimal("100"), "EwbNumber": "EW-1",
                 "EWBDocumentStatus": "Completed",
                 "ReasonRemark": "Pending", "Health": "warn"}
        importer._upsert_all(second_job, [later], user.username, second_job.filename,
                             timezone.make_aware(dt.datetime(2026, 4, 3)))
        record.refresh_from_db()
        assert ReconRecord.objects.filter(DocumentNumber="MARCH-1").count() == 1
        assert record.GstDocumentDate == dt.date(2026, 3, 25)
        assert record.EINVDocumentTaxableValue == Decimal("100")
        assert record.ReasonRemark == "All Field Ok"
        assert record.Health == "ok"
        assert views._row(record)["EWBDocumentStatus"] == "Completed"
        assert views._row(record)["CreatedBy"] == user.get_username()
        assert record.ReconciledByJob_id == second_job.pk
        assert record.ReconciledAt is not None
        assert ReconRecordRevision.objects.filter(record=record, upload_job=second_job).exists()
        assert ReconMonthlyRun.objects.get(upload_job=second_job).month == 3
        assert ReconRunItem.objects.get(
            monthly_run__upload_job=first_job).snapshot["Health"] == "warn"
        assert filters.filtered_records({"financial_year": "2025-26", "month": "3"},
                                        user=user)[0].get(pk=record.pk)
        run = ReconMonthlyRun.objects.get(upload_job=first_job)
        request = RequestFactory().get(reverse("reconciliation:monthly_run_detail",
                                               args=[run.pk]))
        request.user = user
        with patch.object(views, "render", side_effect=lambda _request, _name, context: context):
            previous = views.monthly_run_detail(request, run.pk)
        assert previous["rows"][0][-1] == "E-Invoice data missing"

    def test_upload_month_history_survives_later_update_and_exports_same_rows(self):
        user = member("historyviewer", roles.ADMIN, upload=True)
        first_job = ReconImportJob.objects.create(kind="import", created_by=user,
                                                  filename="april.csv", vertical_name=VERT_A)
        first = {"EntityName": VERT_A, "DocumentNumber": "OLD-MARCH",
                 "DocumentType": "Invoice", "GstDocumentDate": dt.date(2026, 3, 28),
                 "GSTDocumentTaxableValue": Decimal("100"),
                 "ReasonRemark": "E-Invoice data missing", "Health": "warn"}
        importer._upsert_all(first_job, [first], user.username, first_job.filename,
                             timezone.make_aware(dt.datetime(2026, 4, 8)))
        second_job = ReconImportJob.objects.create(kind="import", created_by=user,
                                                   filename="may.csv", vertical_name=VERT_A)
        later = {"EntityName": VERT_A, "DocumentNumber": "OLD-MARCH",
                 "DocumentType": "Invoice", "GstDocumentDate": dt.date(2026, 3, 28),
                 "EINVDocumentDate": dt.date(2026, 3, 28),
                 "EINVDocumentTaxableValue": Decimal("100")}
        importer._upsert_all(second_job, [later], user.username, second_job.filename,
                             timezone.make_aware(dt.datetime(2026, 5, 2)))
        params = {"financial_year": "2025-26", "month": "3",
                  "upload_year": "2026", "upload_month": "4"}
        items, _ = filters.historical_upload_items(params, user)
        assert len(items) == 1
        assert items[0].monthly_run.upload_job_id == first_job.pk
        assert items[0].snapshot["ReasonRemark"] == "E-Invoice data missing"
        # historical_upload_items returns a lazy QuerySet now, so the paginator
        # slices it in the database; a QuerySet never compares equal to a list.
        assert list(filters.historical_upload_items({**params, "month": "4"}, user)[0]) == []
        request = RequestFactory().get(reverse("reconciliation:month_upload_view"), params)
        request.user = user
        captured = {}

        def capture(_request, _name, context):
            captured.update(context)
            return HttpResponse()
        with patch.object(views, "render", side_effect=capture):
            views.month_upload_view(request)
        assert captured["page"].paginator.count == 1
        assert captured["rows"][0]["values"][-1] == "E-Invoice data missing"
        html_request = RequestFactory().get(reverse("reconciliation:month_upload_view"), params)
        html_request.user = user
        html_response = views.month_upload_view(html_request)
        assert html_response.status_code == 200
        assert b"OLD-MARCH" in html_response.content
        export_request = RequestFactory().get(reverse("reconciliation:export_month_uploads"),
                                              params)
        export_request.user = user
        response = views.export_month_uploads(export_request)
        workbook = load_workbook(io.BytesIO(body(response)), read_only=True)
        try:
            rows = list(workbook.active.iter_rows(values_only=True))
            assert len(rows) == 2
            assert rows[0][-3:] == ("GSTR 1", "SEGMENT", "REASON REMARK")
            assert rows[1][-1] == "E-Invoice data missing"
        finally:
            workbook.close()


class MigrationAndExportTests(TestCase):

    @unittest.skip("Calls the 0014/0016 data-migration internals against the live "
                   "models. Those write the gstin column that 0019 removed, so they "
                   "can only run against a historical schema. The migration chain is "
                   "covered by tests_vertical_migrations.py.")
    def test_data_migration_preserves_existing_roles_and_months(self):
        User = get_user_model()
        admin = User.objects.create_user(username="legacyadmin")
        viewer = User.objects.create_user(username="legacyviewer")
        admin.groups.add(Group.objects.get_or_create(name=roles.ADMIN)[0])
        viewer.groups.add(Group.objects.get_or_create(name=roles.USER)[0])
        saved(VERT_A, "LEGACY", dt.date(2026, 3, 25), timezone.now())
        migration = importlib.import_module(
            "reconciliation.migrations.0014_seed_access_and_months")
        from django.apps import apps
        migration.seed(apps, None)

    def test_vertical_master_seed_and_field_label_migration_are_idempotent(self):
        record = saved(VERT_A, "LABEL", dt.date(2026, 4, 1), timezone.now())
        record.ReasonRemark = "All Filed Ok"
        record.save(update_fields=["ReasonRemark"])
        migration = importlib.import_module(
            "reconciliation.migrations.0017_vertical_master_and_field_label")
        from django.apps import apps
        # seed_verticals() is not exercised here: it writes the gstin column
        # that 0019 removed. The chain itself is covered by
        # tests_vertical_migrations.py.
        migration.correct_label(apps, None)
        migration.correct_label(apps, None)
        record.refresh_from_db()
        assert record.ReasonRemark == "All Field Ok"

    def test_filing_export_keeps_exceptions_in_the_pivot_and_raw_rows_in_data(self):
        # Was written against exports.pivot_workbook, which became
        # filing_summary_workbook; exceptions now stay inside the pivot under
        # their segment instead of moving to an "Exceptions" sheet.
        saved(VERT_A, "MATCHED", dt.date(2026, 4, 1), timezone.now())
        exception = saved(VERT_A, "EXCEPTION", dt.date(2026, 4, 2), timezone.now())
        exception.ReasonRemark = "Amount Mismatch"
        exception.save(update_fields=["ReasonRemark"])
        queryset = ReconRecord.objects.filter(EntityName=VERT_A)
        workbook = exports.filing_summary_workbook(
            pivot.build_pivot(queryset), pivot.letterheads(queryset), queryset,
            include_admin_sheets=True)
        out = io.BytesIO()
        workbook.save(out)
        out.seek(0)
        read_back = load_workbook(out, read_only=True)
        try:
            assert read_back.sheetnames == list(exports.ADMIN_SHEETS)
            summary = read_back[exports.SHEET_SUMMARY]
            # Letterhead rows are shorter than a detail row in a streamed sheet.
            assert any(len(row) > 3 and row[3] == "Amount Mismatch"
                       for row in summary.iter_rows(values_only=True))
            headings = next(read_back[exports.SHEET_DATA].iter_rows(values_only=True))
            assert headings[-3:] == ("GSTR 1", "SEGMENT", "REASON REMARK")
        finally:
            read_back.close()

    def test_classification_trace_can_be_saved_for_an_invoice(self):
        saved(VERT_A, "TRACE", dt.date(2026, 4, 1), timezone.now())
        workbook = exports.classification_trace_workbook(
            ReconRecord.objects.filter(EntityName=VERT_A))
        out = io.BytesIO()
        workbook.save(out)
        out.seek(0)
        read_back = load_workbook(out, read_only=True)
        try:
            rows = list(read_back.active.iter_rows(values_only=True))
            headings = rows[0]
            # Looked up by heading, not position: a "Registered GSTIN" column
            # was added and the fixed indexes this used went stale.
            rule = headings.index("Rule ID")
            assert headings[rule + 1] == "Rule explanation"
            assert rows[1][headings.index("DocumentNumber")] == "TRACE"
        finally:
            read_back.close()
