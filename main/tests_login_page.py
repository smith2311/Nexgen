"""The sign-in page: NexGen's story and its illustration on the left, the sign-in card on the right."""

import os
import re

from django.conf import settings
from django.core import signing
from django.test import TestCase
from django.urls import reverse

from .views import SIGNED_OUT_COOKIE

STATIC = os.path.join(str(settings.BASE_DIR), "static", "js", "login-stage.js")


class LoginPageTests(TestCase):
    def page(self):
        return self.client.get(reverse("login")).content.decode()

    def test_the_card_still_signs_people_in(self):
        html = self.page()
        self.assertIn('id="loginFlipCard"', html)
        self.assertIn("Sign in with Zoho SSO", html)
        self.assertIn('name="username"', html)
        self.assertIn('name="password"', html)
        self.assertIn('name="next"', html)

    def test_the_illustration_is_decorative_and_wordless(self):
        html = self.page()
        svg = html[html.index('<svg class="nx-stage-svg"'):]
        svg = svg[:svg.index("</svg>", svg.index('class="nx-packets"'))]
        self.assertIn('aria-hidden="true"', svg[:200])
        self.assertNotIn("<text", svg)                  # no words in the picture
        self.assertIn("js/login-stage.js", html)
        self.assertIn('id="nxPause"', html)             # motion can be paused

    def test_the_four_areas_are_named_beside_it(self):
        html = self.page()
        for area in ("Stock &amp; consignment", "Logistics &amp; exports", "Finance &amp; compliance", "Approvals &amp; people"):
            self.assertIn(area, html)
        self.assertNotIn("AI ", html.split("<body>")[1].split("<script")[0])

    def test_it_still_plays_under_the_sign_out_whirlpool(self):
        self.client.cookies[SIGNED_OUT_COOKIE] = signing.dumps("Dory", salt=SIGNED_OUT_COOKIE)
        html = self.page()
        self.assertIn('id="dbi"', html)
        self.assertIn('id="nxStage"', html)

    def test_the_script_fetches_nothing(self):
        with open(STATIC, encoding="utf-8") as fh:
            code = fh.read()
        for pattern in (r"https?://(?!www\.w3\.org/2000/svg)", r"\bfetch\(", r"XMLHttpRequest", r"\bimport\("):
            self.assertIsNone(re.search(pattern, code), pattern)
