"""The product is "NexGen Automation", never "NextGen"."""

import os
import re

from django.conf import settings
from django.test import SimpleTestCase

SKIP_DIRS = {".git", "node_modules", "staticfiles", "media", "logs", "__pycache__", "site-packages", "venv", ".venv"}
SUFFIXES = (".html", ".py", ".js", ".css", ".txt", ".md")
# "NextGen", "Next Gen", "next-gen"; not the word "next-generation".
MISSPELT = re.compile(r"\bnext[ -]?gen(?!eration)\b", re.I)


class BrandNameTests(SimpleTestCase):
    def test_nexgen_is_spelt_right(self):
        base = str(settings.BASE_DIR)
        found = []
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
            for name in files:
                if not name.endswith(SUFFIXES) or name == os.path.basename(__file__):
                    continue
                path = os.path.join(root, name)
                with open(path, encoding="utf-8", errors="ignore") as fh:
                    for number, line in enumerate(fh, 1):
                        if MISSPELT.search(line):
                            found.append(f"{os.path.relpath(path, base)}:{number}")
        self.assertEqual(found, [], 'Spell it "NexGen".')
