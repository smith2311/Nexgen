"""The Warehouse page's script survives a page with nothing pending.

``warehouse.js`` wired its submit handler with
``document.getElementById('whForm').addEventListener(...)``. That form is inside
``{% if pending_groups %}``, so on a day with nothing to receive the element is
absent and the whole file died on load — "Cannot read properties of null" —
taking the rest of the page's behaviour with it. Every other lookup in the file
is already guarded; this one was not.

Kept as a flat ``tests_*.py`` module because the repository ignores ``tests/``.
"""
import re
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

SCRIPT = Path(settings.BASE_DIR) / "static" / "js" / "material-rework" / "warehouse.js"


class WarehouseScriptTests(TestCase):

    def test_no_document_lookup_is_wired_up_without_a_guard(self):
        """``document.getElementById(x).addEventListener`` throws whenever x is absent.

        Searching the whole document means the element may legitimately not be
        there (``whForm`` lives behind ``{% if pending_groups %}``). Either check
        the result first, or — when the script just built the element itself —
        look it up inside that element, which cannot be missing.
        """
        source = SCRIPT.read_text(encoding="utf-8")
        unguarded = re.findall(r"document\.(?:getElementById|querySelector)\([^)]*\)\.\s*addEventListener", source)
        self.assertEqual(unguarded, [], f"unguarded element lookups: {unguarded}")

    def test_the_page_opens_when_there_is_nothing_pending(self):
        user = get_user_model().objects.create_user("wh", "wh@merillife.com", "pw")
        user.groups.add(Group.objects.get_or_create(name="MR Warehouse")[0])
        self.client.force_login(user)
        page = self.client.get(reverse("material_rework:warehouse"))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'id="whForm"')     # nothing pending, so the form is absent
