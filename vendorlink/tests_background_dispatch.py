"""VendorLink's slow work goes through Manas's core.background dispatcher (local, gitignored)."""
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.test import TestCase, override_settings
from django.urls import reverse


class CeleryTaskTests(TestCase):
    def test_both_tasks_are_registered_under_manas_names(self):
        from core.celery import app

        app.loader.import_default_modules()
        self.assertIn("vendorlink.run_evaluation", app.tasks)
        self.assertIn("vendorlink.discovery_run", app.tasks)

    def test_ai_evaluate_is_dispatched(self):
        from vendorlink import tasks
        from vendorlink.agents.ai_evaluator import evaluator

        with mock.patch("core.background.dispatch") as dispatch:
            evaluator.run_evaluation_async(42)
        dispatch.assert_called_once_with(tasks.run_evaluation_task, 42)

    def test_vendor_discovery_is_dispatched(self):
        from vendorlink import tasks
        from vendorlink.agents.vendor_scraper import discovery

        with mock.patch("core.background.dispatch") as dispatch:
            discovery.start_run(mock.Mock(pk=7))
        dispatch.assert_called_once_with(tasks.discovery_run_task, 7)

    def test_the_tasks_run_the_agent_code(self):
        from vendorlink import tasks

        with mock.patch("vendorlink.agents.ai_evaluator.evaluator.run_evaluation") as run:
            tasks.run_evaluation_task(5)
        run.assert_called_once_with(5)
        with mock.patch("vendorlink.agents.vendor_scraper.discovery.execute_run") as run:
            tasks.discovery_run_task(6)
        run.assert_called_once_with(6)


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
                   CELERY_TASK_ALWAYS_EAGER=True)
class MailerTests(TestCase):
    def test_mail_goes_through_the_dispatcher(self):
        from vendorlink import mailer

        message = EmailMultiAlternatives("Hello", "Body", "noreply@merillife.com", ["v@vendor.example"])
        with mock.patch("core.background.send_email_async") as send:
            mailer.send(message)
        send.assert_called_once()
        self.assertIs(send.call_args.args[0], message)

    def test_mail_is_still_delivered_inline_when_asked(self):
        from vendorlink import mailer

        mailer.send(EmailMultiAlternatives("Now", "Body", "noreply@merillife.com", ["v@vendor.example"]),
                    async_=False)
        self.assertEqual(len(mail.outbox), 1)


class TimeZoneTests(TestCase):
    def test_the_activity_charts_count_in_the_team_time_zone(self):
        from django.conf import settings

        from vendorlink import useractivity

        self.assertEqual(str(useractivity.TEAM_TZ), settings.TIME_ZONE)

    def test_the_insights_page_still_renders(self):
        self.client.force_login(User.objects.create_superuser("root", "root@merillife.com", "pw"))
        self.assertEqual(self.client.get(reverse("vendorlink:admin_insights")).status_code, 200)
