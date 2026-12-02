"""
"All Field Ok" is the only spelling, in live data and in saved history.

Kept as a flat ``tests_*.py`` module because the repository ignores
``tests/`` and ``test_*.py``; Django's runner still discovers it.
"""
import importlib

from django.apps import apps
from django.test import TestCase
from django.utils import timezone

from reconciliation.models import (ReconMonthlyRun, ReconRecord, ReconRecordRevision,
                                   ReconRunItem)

migration = importlib.import_module("reconciliation.migrations.0031_all_field_ok_everywhere")


class AllFieldOkTests(TestCase):

    def setUp(self):
        self.record = ReconRecord.objects.create(
            EntityName="MHPL_GJ", DocumentNumber="D1", DocumentType="Invoice",
            ReasonRemark="All Filed Ok-EWB-NA(Services)")
        run = ReconMonthlyRun.objects.create(vertical_name="MHPL_GJ",
                                             financial_year="2026-27", month=9)
        self.item = ReconRunItem.objects.create(
            monthly_run=run, record=self.record, uploaded_at=timezone.now(),
            snapshot={"ReasonRemark": "All Filed Ok", "DocumentNumber": "D1"})
        self.revision = ReconRecordRevision.objects.create(
            record=self.record, previous_values={"ReasonRemark": "All Filed Ok-EWB-NA-CN",
                                                 "Health": "ok"})

    def test_live_rows_and_history_are_renamed(self):
        migration.rename(apps, None)
        self.record.refresh_from_db()
        self.item.refresh_from_db()
        self.revision.refresh_from_db()
        self.assertEqual(self.record.ReasonRemark, "All Field Ok-EWB-NA(Services)")
        self.assertEqual(self.item.snapshot["ReasonRemark"], "All Field Ok")
        self.assertEqual(self.revision.previous_values["ReasonRemark"],
                         "All Field Ok-EWB-NA-CN")
        # Only the label changes.
        self.assertEqual(self.item.snapshot["DocumentNumber"], "D1")
        self.assertEqual(self.revision.previous_values["Health"], "ok")

    def test_running_it_twice_changes_nothing_more(self):
        migration.rename(apps, None)
        migration.rename(apps, None)
        self.item.refresh_from_db()
        self.assertEqual(self.item.snapshot["ReasonRemark"], "All Field Ok")
