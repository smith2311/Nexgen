"""Template comments never show on the page."""

import os
import re

from django.conf import settings
from django.test import SimpleTestCase

SKIP_DIRS = {".git", "node_modules", "staticfiles", "media", "logs", "__pycache__", "site-packages", "venv", ".venv"}


class TemplateCommentTests(SimpleTestCase):
    def test_no_comment_tag_spans_lines(self):
        # Django's {# … #} is single-line only: one that runs onto a second line is printed as text.
        # A longer note goes in {% comment %} … {% endcomment %}.
        base = str(settings.BASE_DIR)
        found = []
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
            for name in files:
                if not name.endswith(".html"):
                    continue
                path = os.path.join(root, name)
                with open(path, encoding="utf-8", errors="ignore") as fh:
                    text = fh.read()
                # {% comment %} blocks may hold anything, including a stray {#
                text = re.sub(r"\{%\s*comment\b.*?%\}.*?\{%\s*endcomment\s*%\}", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)
                for number, line in enumerate(text.split("\n"), 1):
                    if re.search(r"\{#(?!.*#\})", line):
                        found.append(f"{os.path.relpath(path, base)}:{number}")
        self.assertEqual(found, [], "These {# … #} comments run over a line and print on the page; use {% comment %}.")
