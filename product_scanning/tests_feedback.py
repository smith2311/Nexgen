"""Feedback & Support: the portal and inbox pages, and the API they run on."""

from django.contrib.auth.models import User
from django.test import TestCase

from .feedback_notifications import _build_reply_email, _build_submission_email
from .models import Feedback, FeedbackReply

API = "/product_scanning/api/feedback/"


class FeedbackPagesTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("rep", "rep@merillife.com", "x")
        self.admin = User.objects.create_user("lead", "lead@merillife.com", "x", is_staff=True)

    def test_portal_sits_on_the_dashboard_backdrop(self):
        self.client.force_login(self.user)
        page = self.client.get("/feedback/")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'id="bd"', count=1)
        self.assertContains(page, "js/dashboard-backdrop.js", count=1)
        self.assertContains(page, "css/dashboard-backdrop.css", count=1)
        self.assertContains(page, 'id="fbPortal"')
        self.assertNotContains(page, "/feedback/inbox/")  # no Inbox button for a non-admin

    def test_inbox_is_for_admins_only(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get("/feedback/inbox/").status_code, 403)
        self.client.force_login(self.admin)
        page = self.client.get("/feedback/inbox/")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'id="fbInbox"')
        self.assertContains(page, 'id="bd"', count=1)
        self.assertContains(page, 'id="fbStatusChoices"')

    def test_the_admin_portal_badge_counts_unread_tickets(self):
        Feedback.objects.create(title="t", description="d", submitted_by=self.user)
        self.client.force_login(self.admin)
        page = self.client.get("/feedback/")
        self.assertContains(page, "/feedback/inbox/")
        self.assertEqual(page.context["unread_count"], 1)

    def test_the_dashboard_still_has_its_backdrop_once(self):
        self.client.force_login(self.user)
        page = self.client.get("/dashboard/")
        self.assertContains(page, 'id="bd"', count=1)
        self.assertContains(page, "js/dashboard-backdrop.js", count=1)


class FeedbackApiTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("rep", "rep@merillife.com", "x")
        self.admin = User.objects.create_user("lead", "lead@merillife.com", "x", is_staff=True)
        self.theirs = Feedback.objects.create(title="Export broken", description="d", submitted_by=self.user)
        self.own = Feedback.objects.create(title="Admin's own", description="d", submitted_by=self.admin)

    def ids(self, url):
        return {row["id"] for row in self.client.get(url).json()["results"]}

    def test_my_tickets_means_my_tickets_for_an_admin_too(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.ids(API), {self.theirs.id, self.own.id})   # the inbox
        self.assertEqual(self.ids(API + "?mine=1"), {self.own.id})      # the portal

    def test_a_user_sees_only_their_own(self):
        self.client.force_login(self.user)
        self.assertEqual(self.ids(API), {self.theirs.id})
        self.assertEqual(self.ids(API + "?mine=1"), {self.theirs.id})

    def test_internal_notes_stay_with_the_team(self):
        FeedbackReply.objects.create(feedback=self.theirs, replied_by=self.admin, message="note", is_internal=True)
        FeedbackReply.objects.create(feedback=self.theirs, replied_by=self.user, message="any news?")

        self.client.force_login(self.user)
        ticket = self.client.get(f"{API}{self.theirs.id}/").json()
        self.assertEqual([r["message"] for r in ticket["replies"]], ["any news?"])
        self.assertEqual(ticket["reply_count"], 1)
        self.assertEqual(ticket["replies"][0]["replied_by"], self.user.id)  # the pages tell sides apart by it

        self.client.force_login(self.admin)
        ticket = self.client.get(f"{API}{self.theirs.id}/").json()
        self.assertEqual(len(ticket["replies"]), 2)
        self.assertEqual(ticket["reply_count"], 1)

    def test_a_status_change_answers_with_the_whole_ticket(self):
        self.client.force_login(self.admin)
        res = self.client.patch(f"{API}{self.theirs.id}/status/", {"status": "closed"}, content_type="application/json")
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["status"], "closed")
        self.assertIn("replies", body)  # the inbox redraws the ticket from it
        self.theirs.refresh_from_db()
        self.assertIsNotNone(self.theirs.resolved_at)

    def test_submitting_with_a_screenshot_field_left_out(self):
        self.client.force_login(self.user)
        res = self.client.post(API, {"title": "t", "description": "d", "category": "ux", "severity": "low", "module": "other"})
        self.assertEqual(res.status_code, 201, res.content)
        self.assertTrue(Feedback.objects.filter(title="t", submitted_by=self.user, category="ux").exists())


class FeedbackEmailLinkTests(TestCase):
    def test_each_email_links_to_its_own_ticket(self):
        user = User.objects.create_user("rep", "rep@merillife.com", "x")
        admin = User.objects.create_user("lead", "lead@merillife.com", "x", is_staff=True)
        fb = Feedback.objects.create(title="t", description="d", submitted_by=user)

        _, text, html = _build_submission_email(fb)
        self.assertIn(f"/feedback/inbox/?ticket={fb.feedback_id}", text + html)

        reply = FeedbackReply.objects.create(feedback=fb, replied_by=admin, message="on it")
        _, text, html = _build_reply_email(reply)
        self.assertIn(f"/feedback/?ticket={fb.feedback_id}", text + html)


class FeedbackAppListTests(TestCase):
    """The form's App dropdown lists every project app with pages, by name, with nobody registering it."""

    def setUp(self):
        self.user = User.objects.create_user("rep2", "rep2@merillife.com", "x")

    def choices(self):
        from .feedback_registry import get_choices_for_user
        return dict(get_choices_for_user(self.user))

    def test_every_project_app_is_listed_by_its_name(self):
        listed = self.choices()
        self.assertEqual(listed["threepl_consignment"], "3PL Consignment")
        self.assertEqual(listed["proctorship"], "Proctorship")
        self.assertEqual(listed["logistics_performance"], "Logistics Performance")  # Django's default name, underscores read as spaces
        self.assertEqual(listed["main"], "Dashboard & Profile")
        self.assertEqual(listed["other"], "Other / General")

    def test_only_apps_people_use_and_each_once(self):
        from .feedback_registry import get_all_choices
        values = [v for v, _ in get_all_choices()]
        self.assertEqual(len(values), len(set(values)))
        for absent in ("ui", "admin", "auth", "contenttypes", "rest_framework", "social_django"):
            self.assertNotIn(absent, values)
        # Apps that register themselves are not listed a second time under their label.
        self.assertIn("translator", values)
        self.assertNotIn("rs2t", values)
        self.assertIn("stock_audit", values)
        self.assertNotIn("product_scanning", values)

    def test_a_new_app_shows_up_without_registering(self):
        import os
        from types import SimpleNamespace
        from unittest import mock

        from django.apps import apps
        from django.conf import settings

        from . import feedback_registry as reg

        new_app = SimpleNamespace(label="shiny_new", name="proctorship",  # borrows proctorship's urls.py
                                  path=os.path.join(str(settings.BASE_DIR), "shiny_new"), verbose_name="Shiny_New App")
        saved = (list(reg._registry), reg._discovered)
        try:
            reg._discovered = False  # a fresh look: apps already listed are skipped, the new one is added
            with mock.patch.object(apps, "get_app_configs", return_value=list(apps.get_app_configs()) + [new_app]):
                self.assertEqual(self.choices()["shiny_new"], "Shiny New App")
        finally:
            reg._registry[:], reg._discovered = saved

    def test_the_portal_offers_them(self):
        self.client.force_login(self.user)
        page = self.client.get("/feedback/")
        self.assertContains(page, 'value="threepl_consignment"')
        self.assertContains(page, 'value="proctorship"')
