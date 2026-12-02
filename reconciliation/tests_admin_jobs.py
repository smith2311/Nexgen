"""
The Django admin's upload-job list must not lose jobs.

It filtered every viewer, superusers included, on ``vertical_name``. Rule
re-runs have none and older jobs hold a legacy value there, so they vanished.

Kept as a flat ``tests_*.py`` module because the repository ignores
``tests/`` and ``test_*.py``; Django's runner still discovers it.
"""
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import RequestFactory, TestCase

from reconciliation import roles
from reconciliation.admin import ReconImportJobAdmin
from reconciliation.models import (ReconImportJob, ReconUserAccess, ReconUserVertical,
                                   ReconVerticalMaster)

User = get_user_model()


class ImportJobAdminTests(TestCase):

    def setUp(self):
        mhpl = ReconVerticalMaster.objects.create(code="MHPL", name="MHPL")
        ReconVerticalMaster.objects.create(code="MMIPL", name="MMIPL")
        self.member = User.objects.create_user("staffuser", "s@merillife.com", is_staff=True)
        self.member.groups.add(Group.objects.get_or_create(name=roles.USER)[0])
        ReconUserAccess.objects.create(user=self.member, can_view=True, can_upload=True)
        ReconUserVertical.objects.create(user=self.member, vertical=mhpl)
        other = User.objects.create_user("other", "o@merillife.com")

        make = ReconImportJob.objects.create
        self.jobs = {
            "mhpl": make(kind="import", vertical_name="MHPL", created_by=other),
            "legacy_mhpl": make(kind="import", vertical_name="MHPL_GJ", created_by=other),
            "multi": make(kind="import", vertical_name="MMIPL",
                          vertical_codes=["MMIPL", "MHPL"], created_by=other),
            "mmipl": make(kind="import", vertical_name="MMIPL", created_by=other),
            "own_rerun": make(kind="rerun", vertical_name="", created_by=self.member),
            "other_rerun": make(kind="rerun", vertical_name="", created_by=other),
            "gstin_era": make(kind="import", vertical_name="24AAHCM1404G1ZZ",
                              created_by=other),
        }

    def _visible(self, user):
        request = RequestFactory().get("/admin/reconciliation/reconimportjob/")
        request.user = user
        queryset = ReconImportJobAdmin(ReconImportJob, admin.site).get_queryset(request)
        ids = set(queryset.values_list("pk", flat=True))
        return {name for name, job in self.jobs.items() if job.pk in ids}

    def test_superuser_sees_every_job(self):
        root = User.objects.create_superuser("root", "r@merillife.com", None)
        self.assertEqual(self._visible(root), set(self.jobs))

    def test_member_sees_own_verticals_and_own_jobs_only(self):
        self.assertEqual(self._visible(self.member),
                         {"mhpl", "legacy_mhpl", "multi", "own_rerun"})
