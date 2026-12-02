"""
Bulk upload for the reason rules. ID identifies a rule; blank ID adds one.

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
from reconciliation.models import ReconReasonRule, ReconUserAccess
from reconciliation.views import REASON_BULK_COLUMNS, REASON_BULK_SHEET


def upload_file(rows):
    wb = Workbook()
    ws = wb.active
    ws.title = REASON_BULK_SHEET
    ws.append(REASON_BULK_COLUMNS)
    for row in rows:
        ws.append(row)
    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    buffer.name = "rules.xlsx"
    return buffer


def row(**values):
    defaults = {"ID": "", "Name": "", "Priority": 100, "Active": "TRUE",
                "Billing type code": "", "Document type": "", "Presence mask": "",
                "GSTR-1 section in": "", "GST transaction type": "", "Credit note": "",
                "GST value sign": "", "Advanced conditions": "", "Segment": "GST",
                "GSTR-1 section": "", "Reason remark": "", "Health": "Clear"}
    defaults.update(values)
    return tuple(defaults[column] for column in REASON_BULK_COLUMNS)


class ReasonRuleBulkUploadTests(TestCase):

    def setUp(self):
        admin = get_user_model().objects.create_user("admin", "a@merillife.com")
        admin.groups.add(Group.objects.get_or_create(name=roles.ADMIN)[0])
        ReconUserAccess.objects.create(user=admin, can_view=True, can_upload=True)
        self.client.force_login(admin)
        self.rule = ReconReasonRule.objects.create(name="Existing", segment="GST",
                                                   priority=50, created_by=admin)

    def _upload(self, rows):
        return self.client.post(reverse("reconciliation:reason_rule_bulk_upload"),
                                {"file": upload_file(rows)})

    def test_template_carries_each_rules_id(self):
        response = self.client.get(reverse("reconciliation:reason_rule_bulk_template"))
        rows = list(load_workbook(io.BytesIO(response.content), read_only=True)
                    [REASON_BULK_SHEET].iter_rows(values_only=True))
        self.assertEqual(rows[0], REASON_BULK_COLUMNS)
        self.assertIn(self.rule.pk, {r[0] for r in rows[1:]})

    def test_id_updates_and_blank_id_adds(self):
        before = ReconReasonRule.objects.count()
        response = self._upload([
            row(ID=self.rule.pk, Name="Existing renamed", Priority=40, Health="Watch"),
            row(Name="Brand new", **{"Presence mask": "GE-", "Credit note": "TRUE",
                                     "Reason remark": "All Field Ok"}),
        ])
        self.assertIn("1+added%2C+1+updated", response.url)
        self.rule.refresh_from_db()
        self.assertEqual((self.rule.name, self.rule.priority, self.rule.health),
                         ("Existing renamed", 40, "warn"))
        new = ReconReasonRule.objects.get(name="Brand new")
        self.assertEqual((new.presence_mask, new.is_credit_note), ("GE-", True))
        self.assertEqual(ReconReasonRule.objects.count(), before + 1)

    def test_bad_rows_save_nothing(self):
        response = self._upload([
            row(Name="Fine"),
            row(ID=999999, Name="Unknown id"),
            row(Name="Bad mask", **{"Presence mask": "GX"}),
            row(Name="Bad segment", Segment="Nowhere"),
            row(Name="Bad json", **{"Advanced conditions": "{not json"}),
        ])
        message = response.url.replace("+", " ")
        for number in (3, 4, 5, 6):
            self.assertIn(f"Row {number}", message)
        self.assertFalse(ReconReasonRule.objects.filter(name="Fine").exists())

    def test_reuploading_the_template_changes_nothing(self):
        template = self.client.get(reverse("reconciliation:reason_rule_bulk_template")).content
        file = io.BytesIO(template)
        file.name = "rules.xlsx"
        response = self.client.post(reverse("reconciliation:reason_rule_bulk_upload"),
                                    {"file": file})
        self.assertIn("0+added%2C+0+updated", response.url)
