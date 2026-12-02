"""The five VendorLink items left open by the 28 Nov - 1 Dec manual testing.

1. Unticking every Zoom invitee still invited everyone: with no box ticked the
   browser sends no ``default_invitees`` field at all, and the server read a
   missing field as "use every recipient on the request".
2. A Zoom meeting could not be cancelled from the screen - the card offered
   Join, Reschedule and Complete only, though the server has handled
   ``action=cancel`` all along.
3. On a vendor's own bid page, Back pointed at Bid Analytics, which a vendor
   may not open: the button led straight to Access Denied.
4. The v2 assessment review carried two different Back controls, to two
   different places.
5. The historical-data Excel export raised AttributeError on ``BidAward.status``,
   a field that model has never had.

Kept as a flat ``tests_*.py`` module because the repository ignores ``tests/``.
"""
import datetime as dt
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from vendorlink.models import (BidAward, VendorBid, VendorRegistration, VendorRequest, ZoomMeeting)


def _user(username, group, email=None, **flags):
    user = get_user_model().objects.create_user(username, email or f"{username}@merillife.com", "pw", **flags)
    if group:
        user.groups.add(Group.objects.get_or_create(name=group)[0])
    return user


class ZoomInviteeTests(TestCase):
    """The form's invitee choice is obeyed, including "nobody"."""

    def setUp(self):
        self.admin = _user("vladmin", "VendorLink Admin")
        self.vendor = _user("ops@yusen.example", "VendorUser", email="ops@yusen.example")
        self.request_row = VendorRequest.objects.create(
            subject="Pallets", country="India", raised_by=self.admin,
            recipients="ops@yusen.example,other@dhl.example", recipient_count=2,
            status=VendorRequest.STATUS_SENT)
        self.url = reverse("vendorlink:zoom_meeting_create", args=[self.request_row.pk])
        self.client.force_login(self.admin)
        self.start = (timezone.localtime() + dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")

    def _post(self, **extra):
        data = {"topic": "Clarification call", "start_time": self.start,
                "timezone": "Asia/Kolkata", "duration": "30"}
        data.update(extra)
        return self.client.post(self.url, data, HTTP_X_REQUESTED_WITH="XMLHttpRequest")

    def test_unticking_every_invitee_refuses_instead_of_inviting_everyone(self):
        response = self._post(invitees_chosen="1")          # the form's marker, no boxes ticked
        self.assertEqual(response.status_code, 400)
        self.assertIn("at least one invitee", response.json()["error"])
        self.assertFalse(ZoomMeeting.objects.exists())

    def test_the_ticked_invitees_are_the_ones_invited(self):
        with mock.patch("vendorlink.zoom_service.create_meeting",
                        return_value={"id": "1", "join_url": "https://zoom.example/j/1", "start_url": "x"}), \
                mock.patch("vendorlink.views._zoom_send_invites", return_value=[]):
            response = self._post(invitees_chosen="1", default_invitees=["ops@yusen.example"])
        self.assertEqual(response.status_code, 200, response.content[:200])
        self.assertEqual(ZoomMeeting.objects.get().invitees, ["ops@yusen.example"])

    def test_a_caller_that_sends_no_marker_still_gets_every_recipient(self):
        """Backwards compatible: only the form knows how to say "nobody"."""
        with mock.patch("vendorlink.zoom_service.create_meeting",
                        return_value={"id": "2", "join_url": "https://zoom.example/j/2", "start_url": "x"}), \
                mock.patch("vendorlink.views._zoom_send_invites", return_value=[]):
            response = self._post()
        self.assertEqual(response.status_code, 200, response.content[:200])
        self.assertIn("ops@yusen.example", ZoomMeeting.objects.get().invitees)


class ZoomCancelTests(TestCase):
    """A scheduled meeting can be cancelled from the screen."""

    def setUp(self):
        self.admin = _user("vladmin", "VendorLink Admin")
        self.request_row = VendorRequest.objects.create(
            subject="Pallets", country="India", raised_by=self.admin,
            recipients="ops@yusen.example", recipient_count=1, status=VendorRequest.STATUS_SENT)
        now = timezone.now()
        self.meeting = ZoomMeeting.objects.create(
            vendor_request=self.request_row, topic="Clarification call",
            start_time=now + dt.timedelta(days=1), end_time=now + dt.timedelta(days=1, minutes=30),
            timezone_name="Asia/Kolkata", zoom_meeting_id="123", join_url="https://zoom.example/j/1",
            invitees=["ops@yusen.example"], created_by=self.admin)
        self.client.force_login(self.admin)

    def test_the_meeting_card_offers_a_cancel_control(self):
        page = self.client.get(reverse("vendorlink:request_detail", args=[self.request_row.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "data-zoom-cancel-form")
        self.assertContains(page, "Cancel meeting")

    def test_cancelling_tells_zoom_and_marks_the_meeting(self):
        with mock.patch("vendorlink.zoom_service.delete_meeting") as drop:
            response = self.client.post(
                reverse("vendorlink:zoom_meeting_action", args=[self.request_row.pk, self.meeting.pk]),
                {"action": "cancel"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(response.status_code, 200, response.content[:200])
        drop.assert_called_once_with("123")
        self.meeting.refresh_from_db()
        self.assertEqual(self.meeting.status, ZoomMeeting.STATUS_CANCELLED)
        self.assertIsNotNone(self.meeting.cancelled_at)


class BackLinkDestinationTests(TestCase):
    """Back never points at a screen the person looking at it may not open."""

    def setUp(self):
        self.admin = _user("vladmin", "VendorLink Admin")
        self.vendor = _user("ops@yusen.example", "VendorUser", email="ops@yusen.example")
        self.request_row = VendorRequest.objects.create(
            subject="Pallets", country="India", raised_by=self.admin)
        registration = VendorRegistration.objects.create(
            vendor_name="Yusen", country="India", contact_person="QA",
            email=self.vendor.email, status=VendorRegistration.STATUS_APPROVED, reviewed_by=self.admin)
        self.bid = VendorBid.objects.create(
            vendor_request=self.request_row, submitted_by=self.vendor,
            vendor_registration=registration, currency="INR", storage_cost=100)

    def test_a_vendors_bid_page_goes_back_somewhere_the_vendor_can_open(self):
        self.client.force_login(self.vendor)
        page = self.client.get(reverse("vendorlink:bid_detail", args=[self.bid.pk]))
        self.assertEqual(page.status_code, 200)
        target = page.context["vl_back"]["url"]
        self.assertEqual(target, reverse("vendorlink:request_list"))
        self.assertEqual(self.client.get(target).status_code, 200)   # used to be 403

    def test_staff_still_go_back_to_bid_analytics(self):
        self.client.force_login(self.admin)
        page = self.client.get(reverse("vendorlink:bid_detail", args=[self.bid.pk]))
        self.assertEqual(page.context["vl_back"]["url"], reverse("vendorlink:bid_analytics"))


class SingleBackControlTests(TestCase):
    """One Back control per screen: the module-wide bar."""

    def setUp(self):
        self.admin = _user("vladmin", "VendorLink Admin")
        self.client.force_login(self.admin)

    def test_the_assessment_review_has_only_the_back_bar(self):
        from vendorlink.models import CapabilityAssessment, Vendor
        vendor = Vendor.objects.create(vendor_name="Yusen", country="India", email="ops@yusen.example")
        assessment = CapabilityAssessment.objects.create(
            vendor=vendor, vendor_email="ops@yusen.example", token="tok123", invited_by=self.admin)
        page = self.client.get(reverse("vendorlink:t4_assessment_review", args=[assessment.pk]))
        self.assertEqual(page.status_code, 200)
        body = page.content.decode()
        self.assertEqual(body.count('class="vlx-backbar"'), 1)
        self.assertNotIn("Back to list", body)
        # and the one that remains points at the assessment list, not the admin console
        self.assertEqual(page.context["vl_back"]["url"], reverse("vendorlink:assessment_list"))


class HistoricalExportTests(TestCase):
    """The historical-data Excel export opens instead of raising."""

    def setUp(self):
        self.admin = _user("vladmin", "VendorLink Admin", is_superuser=True)
        self.vendor = _user("ops@yusen.example", "VendorUser", email="ops@yusen.example")
        request_row = VendorRequest.objects.create(subject="Pallets", country="India", raised_by=self.admin)
        registration = VendorRegistration.objects.create(
            vendor_name="Yusen", country="India", contact_person="QA", email=self.vendor.email,
            status=VendorRegistration.STATUS_APPROVED, reviewed_by=self.admin)
        bid = VendorBid.objects.create(vendor_request=request_row, submitted_by=self.vendor,
                                       vendor_registration=registration, currency="INR", storage_cost=100)
        self.award = BidAward.objects.create(
            vendor_request=request_row, bid=bid, vendor_registration=registration,
            vendor_email=self.vendor.email, vendor_name="Yusen",
            awarded_amount=100, awarded_currency="INR", awarded_by=self.admin)
        self.client.force_login(self.admin)

    def test_the_excel_export_opens(self):
        response = self.client.get(reverse("vendorlink:historical_data_excel"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("spreadsheet", response["Content-Type"])

    def test_the_awards_sheet_says_whether_the_vendor_was_told(self):
        import io

        import openpyxl
        for notified, expected in ((None, "Not sent"), (timezone.now(), "Sent")):
            with self.subTest(notified=bool(notified)):
                BidAward.objects.filter(pk=self.award.pk).update(notified_at=notified)
                response = self.client.get(reverse("vendorlink:historical_data_excel"))
                book = openpyxl.load_workbook(io.BytesIO(b"".join(response.streaming_content)
                                                         if response.streaming else response.content))
                rows = list(book["Awards"].iter_rows(min_row=2, values_only=True))
                self.assertEqual(rows[0][4], expected)
