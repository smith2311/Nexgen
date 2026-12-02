"""
A malformed JSON body is the caller's mistake: 400, never a 500.

The JSON endpoints called ``json.loads`` bare, so a broken body — or valid
JSON that is not an object — raised and came back as a server error.

Kept as a flat ``tests_*.py`` module because the repository ignores
``tests/`` and ``test_*.py``; Django's runner still discovers it.
"""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from reconciliation import roles
from reconciliation.models import ReconRecord, ReconUserAccess


class MalformedBodyTests(TestCase):

    def setUp(self):
        user = get_user_model().objects.create_user("editor", "e@merillife.com")
        user.groups.add(Group.objects.get_or_create(name=roles.ADMIN)[0])
        ReconUserAccess.objects.create(user=user, can_view=True, can_upload=True,
                                       can_export=True)
        self.client.force_login(user)
        record = ReconRecord.objects.create(EntityName="MHPL_GJ", DocumentNumber="D",
                                            DocumentType="Invoice")
        self.urls = [
            reverse("reconciliation:record_save", args=[record.pk]),
            reverse("reconciliation:record_create"),
            reverse("reconciliation:remove_filtered"),
            reverse("reconciliation:sales_type_create"),
            reverse("reconciliation:reason_rule_create"),
            reverse("reconciliation:billing_type_create"),
        ]

    def test_malformed_and_non_object_bodies_are_400(self):
        for body in ("{not json", "[1, 2]", '"text"', "\xff"):
            for url in self.urls:
                with self.subTest(url=url, body=body):
                    response = self.client.post(url, data=body,
                                                content_type="application/json")
                    self.assertEqual(response.status_code, 400)
                    self.assertIs(response.json()["ok"], False)
