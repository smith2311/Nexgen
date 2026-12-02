"""The shared navbar bell: main/notifications.py, its endpoints, and the hooks
that feed it from each app's e-mails."""
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.mail import EmailMultiAlternatives
from django.test import TestCase
from django.urls import reverse

from core.context_processors import nav_access
from main.models import Notification
from main.notifications import APPS, notify, notify_email, site_path, visible_apps


class NotifyTests(TestCase):
    def setUp(self):
        self.alice = User.objects.create_user("alice", "alice@merillife.com", "x")
        self.bob = User.objects.create_user("bob", "Bob@MerilLife.com", "x")
        self.gone = User.objects.create_user("gone", "gone@merillife.com", "x", is_active=False)
        managers, _ = Group.objects.get_or_create(name="PR-Manager")
        self.bob.groups.add(managers)
        self.gone.groups.add(managers)

    def recipients(self):
        return set(Notification.objects.values_list("recipient__username", flat=True))

    def test_users_groups_and_emails_resolve_to_each_person_once(self):
        created = notify(app="pr_tracker", title="t", users=[self.alice], groups=["PR-Manager"],
                         emails=["ALICE@merillife.com", "bob@merillife.com", "vendor@outside.com"])
        self.assertEqual(created, 2)
        self.assertEqual(self.recipients(), {"alice", "bob"})

    def test_inactive_accounts_and_outside_addresses_get_nothing(self):
        notify(app="pr_tracker", title="t", emails=["gone@merillife.com", "nobody@vendor.com"],
               groups=["No-Such-Group"])
        self.assertFalse(Notification.objects.exists())

    def test_dedupe_key_notifies_once(self):
        for _ in range(3):
            notify(app="threepl_consignment", title="r", users=[self.alice], dedupe_key="day-1")
        notify(app="threepl_consignment", title="r", users=[self.alice], dedupe_key="day-2")
        self.assertEqual(Notification.objects.count(), 2)

    def test_a_failure_never_reaches_the_caller(self):
        with mock.patch.object(Notification.objects, "bulk_create", side_effect=RuntimeError("db")):
            self.assertEqual(notify(app="pr_tracker", title="t", users=[self.alice]), 0)
        # The surrounding transaction is still usable afterwards.
        self.assertTrue(User.objects.filter(pk=self.alice.pk).exists())

    def test_notify_email_uses_every_address_and_a_site_path(self):
        notify_email(app="pr_tracker", subject="[PR] closed", to=["alice@merillife.com"],
                     cc=["bob@merillife.com"], url="https://nexgen.e-meril.in/pr/7/")
        rows = Notification.objects.all()
        self.assertEqual({r.recipient.username for r in rows}, {"alice", "bob"})
        self.assertEqual({r.url for r in rows}, {"/pr/7/"})
        self.assertEqual({r.title for r in rows}, {"[PR] closed"})

    def test_site_path_only_keeps_paths(self):
        self.assertEqual(site_path("https://nexgen.e-meril.in/pr/12/?a=1#x"), "/pr/12/?a=1#x")
        self.assertEqual(site_path("/threepl/#tracker"), "/threepl/#tracker")
        self.assertEqual(site_path(""), "")
        self.assertEqual(site_path("javascript:alert(1)"), "")


class BellEndpointTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("pm", "pm@merillife.com", "x")
        self.user.groups.add(Group.objects.get_or_create(name="PR-Member")[0])
        self.other = User.objects.create_user("other", "other@merillife.com", "x")
        self.client.force_login(self.user)

    def test_only_apps_the_person_can_open_are_listed(self):
        notify(app="pr_tracker", title="mine", users=[self.user])
        notify(app="reconciliation", title="no recon role", users=[self.user])
        notify(app="feedback", title="everyone", users=[self.user])
        data = self.client.get(reverse("notifications_api")).json()
        self.assertEqual({d["title"] for d in data}, {"mine", "everyone"})
        entry = next(d for d in data if d["title"] == "mine")
        self.assertEqual((entry["app_label"], entry["app_icon"]), ("PR Tracker", "fa-file-invoice"))
        self.assertEqual(self.client.get(reverse("notifications_unread_count")).json()["count"], 2)

    def test_leaving_the_group_hides_entries_without_deleting_them(self):
        notify(app="pr_tracker", title="mine", users=[self.user])
        self.user.groups.clear()
        self.assertEqual(self.client.get(reverse("notifications_unread_count")).json()["count"], 0)
        self.assertEqual(Notification.objects.count(), 1)

    def test_mark_one_then_all_read(self):
        notify(app="pr_tracker", title="a", users=[self.user])
        notify(app="pr_tracker", title="b", users=[self.user])
        first = Notification.objects.filter(title="a").get()
        resp = self.client.post(reverse("notifications_mark_read"), {"id": first.pk},
                                content_type="application/json")
        self.assertEqual(resp.json()["unread_count"], 1)
        resp = self.client.post(reverse("notifications_mark_read"), {}, content_type="application/json")
        self.assertEqual(resp.json()["unread_count"], 0)

    def test_cannot_touch_someone_elses_entries(self):
        notify(app="pr_tracker", title="theirs", users=[self.other])
        theirs = Notification.objects.get()
        self.client.post(reverse("notifications_mark_read"), {"id": theirs.pk},
                         content_type="application/json")
        theirs.refresh_from_db()
        self.assertFalse(theirs.is_read)
        self.assertEqual(self.client.get(reverse("notifications_api")).json(), [])

    def test_signed_out_is_sent_to_sign_in(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("notifications_api")).status_code, 302)


class AppRegistryTests(TestCase):
    def test_every_app_maps_to_a_real_sidebar_flag(self):
        admin = User.objects.create_superuser("root", "root@merillife.com", "x")
        nav = nav_access(SimpleNamespace(user=admin))["sidebar_nav"]
        for app, (_, _, key) in APPS.items():
            if key is not None:
                self.assertIn(key, nav, f"{app} points at missing sidebar flag {key!r}")
        self.assertEqual(set(visible_apps(admin)), set(APPS))

    def test_every_link_the_hooks_use_resolves(self):
        for name, args in [
            ("vendorlink:index", []), ("vendorlink:registration_list", []),
            ("warehouse_inspection:dashboard", []), ("threepl:home", []),
            ("material_rework:hod_inbox", []), ("material_rework:ppic_review_batch", [1]),
            ("material_rework:om_review_batch", [1]), ("material_rework:production_review_batch", [1]),
            ("material_rework:warehouse", []), ("material_rework:report", []),
            ("material_rework:my_uploads", []),
            ("product_scanning:session_detail", ["k"]), ("meritrack:expiry_alerts", []),
            ("meritrack:orders", []), ("meritrack:transfer_detail", ["k"]),
            ("meritrack:transfer_dashboard", []), ("meritrack:session_detail", ["k"]),
        ]:
            self.assertTrue(reverse(name, args=args).startswith("/"), name)


class AppHookTests(TestCase):
    """Each app's own mail helper puts the same mail in the bell."""

    def setUp(self):
        self.user = User.objects.create_user("ana", "ana@merillife.com", "x")

    def entry(self, app):
        return Notification.objects.get(app=app, recipient=self.user)

    def test_product_scanning_rows_are_mirrored(self):
        from product_scanning.models import Notification as ScanningNotification

        ScanningNotification.objects.create(recipient=self.user, title="Batch in", message="m")
        entry = self.entry("product_scanning")
        self.assertEqual((entry.title, entry.message, entry.url), ("Batch in", "m", "/product_scanning/"))

    def test_pr_tracker(self):
        from pr_tracker import email_utils

        email_utils._send("[PR Tracker] PR Closed: PR-1", "<p>x</p>", ["ana@merillife.com"],
                          url="https://nexgen.e-meril.in/pr/1/")
        self.assertEqual(self.entry("pr_tracker").url, "/pr/1/")

    def test_material_rework_links_to_the_stage_page_not_the_token(self):
        from material_rework.views import _bell

        stage_page = reverse("material_rework:ppic_review_batch", args=[5])
        _bell(EmailMultiAlternatives("[MR PPIC] R-1", "b", to=["ana@merillife.com"]), stage_page)
        self.assertEqual(self.entry("material_rework").url, stage_page)

    def test_warehouse_inspection(self):
        from warehouse_inspection.services import bell

        bell(EmailMultiAlternatives("WI result", "b", to=["x@merillife.com"], cc=["ana@merillife.com"]))
        self.assertEqual(self.entry("warehouse_inspection").url, reverse("warehouse_inspection:dashboard"))

    def test_visa_and_epcg_notify_even_if_the_mail_itself_fails(self):
        from epcg_license.services import notifications as epcg
        from visa_management import email_utils as visa

        visa._send_html("Visa: HOD approval", "no/such/template.html",
                        {"review_url": "https://x/visa/hod/"}, ["ana@merillife.com"])
        self.assertEqual(self.entry("visa_management").url, "/visa/hod/")
        with mock.patch.object(epcg, "_copy_list", return_value=[]):
            epcg._send("[EPCG E-1] Approval required", "no_such_template",
                       {"url": "https://x/epcg/9/"}, to=["ana@merillife.com"])
        self.assertEqual(self.entry("epcg_license").url, "/epcg/9/")

    def test_proctorship_skips_mail_meant_for_a_proctor(self):
        from proctorship import emails
        from proctorship.models import Proctor

        with mock.patch.object(emails, "test_blocked", return_value=False), \
                mock.patch.object(emails, "test_recipients", return_value=[]), \
                mock.patch.object(emails, "render_to_string", return_value="x"), \
                mock.patch.object(EmailMultiAlternatives, "send", return_value=1):
            try:
                emails.send("Offer", "offer", {"page": "/proctorship/o/abc/"},
                            to=["ana@merillife.com"], meant_for=Proctor(email="ana@merillife.com"))
            except Exception:
                pass
            self.assertFalse(Notification.objects.filter(app="proctorship").exists())
            try:
                emails.send("Please approve", "approve", {"page": "https://x/proctorship/r/3/"},
                            to=["ana@merillife.com"])
            except Exception:
                pass
        self.assertEqual(self.entry("proctorship").url, "/proctorship/r/3/")

    def test_every_wired_module_imports(self):
        import importlib

        for module in ("epcg_license.services.notifications", "visa_management.email_utils",
                       "proctorship.emails", "pr_tracker.email_utils", "threepl_consignment.reminders",
                       "warehouse_inspection.services", "warehouse_inspection.tickets",
                       "product_scanning.feedback_notifications", "vendorlink.awards",
                       "vendorlink.views", "material_rework.views"):
            importlib.import_module(module)
