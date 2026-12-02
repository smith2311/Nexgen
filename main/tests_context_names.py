"""
Page-wide template variables stay page-wide.

The project's context processors (TEMPLATES in core/settings.py) put a few
variables on every page; base.html builds the sidebar from `sidebar_nav`. A
view or template that sets a variable of the same name replaces it on that
page. Proctorship's Masters tab once passed its own `nav`, and every app
vanished from the sidebar there. These tests find such a clash in any app.
"""

import os
import re
from importlib import import_module

from django.conf import settings
from django.contrib.auth.models import User
from django.test import RequestFactory, TestCase

BASE = str(settings.BASE_DIR)
SKIP_DIRS = {".git", "node_modules", "staticfiles", "media", "logs", "migrations", "__pycache__", "site-packages", "venv", ".venv"}


def _project_processors():
    """The context processors this project wrote (not Django's or a package's)."""
    for engine in settings.TEMPLATES:
        for dotted in engine.get("OPTIONS", {}).get("context_processors", []):
            module_name, func_name = dotted.rsplit(".", 1)
            module = import_module(module_name)
            if os.path.realpath(module.__file__).startswith(os.path.realpath(BASE) + os.sep):
                yield module, getattr(module, func_name)


def _files(suffix):
    for root, dirs, files in os.walk(BASE):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for name in files:
            if name.endswith(suffix):
                yield os.path.join(root, name)


class PageWideVariablesTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("root", "root@merillife.com", "x")

    def reserved(self):
        """{variable: the context processor's file} for every project context processor."""
        request = RequestFactory().get("/")
        request.user = self.admin
        names = {}
        for module, func in _project_processors():
            for key in func(request):
                names[key] = os.path.realpath(module.__file__)
        return names

    def test_the_sidebar_lists_the_apps_on_proctorships_masters_tab(self):
        self.client.force_login(self.admin)
        page = self.client.get("/proctorship/?tab=masters")
        self.assertEqual(page.status_code, 200)
        for link in ('data-page="proctorship"', 'data-page="threepl"', 'data-page="vendorlink"'):
            self.assertContains(page, link)

    def test_no_view_sets_a_page_wide_variable(self):
        reserved = self.reserved()
        self.assertIn("sidebar_nav", reserved)
        clashes = []
        for path in _files(".py"):
            real = os.path.realpath(path)
            if real in reserved.values() or os.path.basename(path).startswith("test"):
                continue
            with open(path, encoding="utf-8", errors="ignore") as fh:
                for number, line in enumerate(fh, 1):
                    for key in reserved:
                        # A context dict key, or context["key"] = …
                        if re.search(r"""["']%s["']\s*:|\[\s*["']%s["']\s*\]\s*=""" % (key, key), line):
                            clashes.append(f"{os.path.relpath(path, BASE)}:{number} sets {key!r}")
        self.assertEqual(clashes, [], "These replace a variable every page gets from a context processor; rename them.")

    def test_no_template_sets_a_page_wide_variable(self):
        reserved = self.reserved()
        clashes = []
        for path in _files(".html"):
            with open(path, encoding="utf-8", errors="ignore") as fh:
                text = fh.read()
            for tag in re.finditer(r"\{%\s*(with|for)\b(.*?)%\}", text, re.S):
                kind, body = tag.group(1), tag.group(2)
                if kind == "with":
                    assigned = re.findall(r"(\w+)\s*=", body)
                else:  # {% for a, b in … %}: the names before "in"
                    assigned = [n.strip() for n in body.split(" in ", 1)[0].split(",")]
                for name in assigned:
                    if name in reserved:
                        number = text.count("\n", 0, tag.start()) + 1
                        clashes.append(f"{os.path.relpath(path, BASE)}:{number} sets {name!r}")
        self.assertEqual(clashes, [], "These replace a variable every page gets from a context processor; rename them.")
