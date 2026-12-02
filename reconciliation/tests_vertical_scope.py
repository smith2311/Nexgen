"""
Vertical scoping without scanning every record.

Scoping used to build ``EntityName IN (...)`` from SELECT DISTINCT EntityName
over all of recon_records — no index, several times per request. It is now one
predicate on the parent code inside the query that needs it. These tests hold
the predicate to ``roles.vertical_code`` and keep the scan from coming back.

Kept as a flat ``tests_*.py`` module because the repository ignores
``tests/`` and ``test_*.py``; Django's runner still discovers it.
"""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from reconciliation import roles
from reconciliation.models import (ReconRecord, ReconUserAccess, ReconUserVertical,
                                   ReconVerticalMaster)

NAMES = ("MHPL_GJ", " MHPL _Delhi", "mhpl_mh", "MHPL", "MHPLX_GJ", "MHPL GJ",
         "MMIPL_TN", "", "\tMDPL_GJ ")


class VerticalScopeTests(TestCase):

    def setUp(self):
        for index, name in enumerate(NAMES):
            ReconRecord.objects.create(EntityName=name, DocumentNumber=f"D{index}",
                                       DocumentType="Invoice")
        self.user = get_user_model().objects.create_user("scoped", "s@merillife.com")
        self.user.groups.add(Group.objects.get_or_create(name=roles.USER)[0])
        ReconUserAccess.objects.create(user=self.user, can_view=True, can_export=True)
        ReconUserVertical.objects.create(
            user=self.user,
            vertical=ReconVerticalMaster.objects.create(code="MHPL", name="MHPL"))

    def test_predicate_matches_vertical_code_exactly(self):
        for codes in (["MHPL"], ["mhpl"], ["MMIPL", "MDPL"], [], ["NOPE"]):
            with self.subTest(codes=codes):
                found = set(ReconRecord.objects.filter(
                    roles.vertical_name_q("EntityName", codes))
                    .values_list("EntityName", flat=True))
                wanted = {roles.vertical_code(code) for code in codes}
                expected = {name for name in NAMES
                            if roles.vertical_code(name) and roles.vertical_code(name) in wanted}
                self.assertEqual(found, expected)

    def test_scope_records_for_a_user(self):
        scoped = set(roles.scope_records(self.user, ReconRecord.objects.all())
                     .values_list("EntityName", flat=True))
        self.assertEqual(scoped, {"MHPL_GJ", " MHPL _Delhi", "mhpl_mh", "MHPL"})

    def test_a_page_load_never_scans_distinct_entity_names(self):
        self.client.force_login(self.user)
        with CaptureQueriesContext(connection) as queries:
            for name in ("reconciliation:records", "reconciliation:records_data"):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)
        # The scan itself: a DISTINCT list *of* EntityName. Other DISTINCT
        # queries may mention EntityName in their WHERE — that is the scope
        # predicate doing its job inside the query that needs it.
        scans = [q["sql"] for q in queries
                 if 'SELECT DISTINCT "recon_records"."EntityName"' in q["sql"]]
        self.assertEqual(scans, [], "a full DISTINCT EntityName scan is back")
