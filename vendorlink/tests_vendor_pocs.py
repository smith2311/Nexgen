"""Adding, editing and removing a vendor's points of contact after onboarding,
and the move of every OpenAI agent into vendorlink/agents/<agent>/."""

import importlib
from unittest import mock

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from vendorlink.models import Vendor, VendorPOC, VendorRegistration


def _user(username, group=None, email=None):
    user = User.objects.create_user(username=username, email=email or f"{username}@merillife.com", password="pw")
    if group:
        user.groups.add(Group.objects.get_or_create(name=group)[0])
    return user


CONTACT = {
    "name": "Anita Rao", "department": "Finance", "designation": "Head",
    "email": "Anita.Rao@yusen.example", "phone": "+91 99999 00000",
}


class VendorContactTests(TestCase):
    def setUp(self):
        self.vendor = Vendor.objects.create(vendor_name="Yusen Logistics", country="India")
        VendorPOC.objects.create(vendor=self.vendor, name="Ravi", department="Operations",
                                 designation="Manager", email="ravi@yusen.example")
        VendorPOC.objects.create(vendor=self.vendor, name="Meena", department="Quality",
                                 designation="Lead", email="meena@yusen.example")
        self.admin = _user("vladmin", "VendorLink Admin")
        self.editor = _user("vleditor", "VendorLink User")
        self.viewer = _user("vlviewer", "VendorLink Viewer")
        self.vendor_user = _user("vendor1", "VendorUser", email="ops@yusen.example")
        self.save_url = reverse("vendorlink:vendor_poc_save", args=[self.vendor.pk])
        self.detail_url = reverse("vendorlink:vendor_detail", args=[self.vendor.pk])

    def test_a_third_contact_can_be_added_after_onboarding(self):
        self.client.force_login(self.editor)
        response = self.client.post(self.save_url, CONTACT)
        self.assertRedirects(response, self.detail_url + "#contacts", fetch_redirect_response=False)
        self.assertEqual(self.vendor.departmental_pocs.count(), 3)
        added = self.vendor.departmental_pocs.get(name="Anita Rao")
        self.assertEqual(added.email, "anita.rao@yusen.example")   # stored lower-case

    def test_the_same_email_twice_is_refused_whatever_its_case(self):
        self.client.force_login(self.editor)
        self.client.post(self.save_url, dict(CONTACT, email="RAVI@yusen.example"))
        self.assertEqual(self.vendor.departmental_pocs.count(), 2)

    def test_a_missing_required_field_is_refused(self):
        self.client.force_login(self.editor)
        self.client.post(self.save_url, dict(CONTACT, designation=""))
        self.client.post(self.save_url, dict(CONTACT, email="not-an-email"))
        self.assertEqual(self.vendor.departmental_pocs.count(), 2)

    def test_a_contact_can_be_edited(self):
        poc = self.vendor.departmental_pocs.get(name="Ravi")
        self.client.force_login(self.editor)
        self.client.post(self.save_url, dict(CONTACT, poc_id=poc.pk, email="ravi@yusen.example",
                                             name="Ravi Kumar"))
        poc.refresh_from_db()
        self.assertEqual((poc.name, poc.department), ("Ravi Kumar", "Finance"))
        self.assertEqual(self.vendor.departmental_pocs.count(), 2)

    def test_another_vendors_contact_cannot_be_edited_through_this_vendor(self):
        other = Vendor.objects.create(vendor_name="DHL", country="India")
        theirs = VendorPOC.objects.create(vendor=other, name="X", department="Ops",
                                          designation="M", email="x@dhl.example")
        self.client.force_login(self.editor)
        response = self.client.post(self.save_url, dict(CONTACT, poc_id=theirs.pk))
        self.assertEqual(response.status_code, 404)

    def test_only_an_admin_can_remove_a_contact(self):
        poc = self.vendor.departmental_pocs.get(name="Meena")
        url = reverse("vendorlink:vendor_poc_delete", args=[self.vendor.pk, poc.pk])
        self.client.force_login(self.editor)
        self.client.post(url)
        self.assertTrue(VendorPOC.objects.filter(pk=poc.pk).exists())
        self.client.force_login(self.admin)
        self.client.post(url)
        self.assertFalse(VendorPOC.objects.filter(pk=poc.pk).exists())

    def test_viewers_and_vendor_accounts_cannot_add(self):
        for user in (self.viewer, self.vendor_user):
            self.client.force_login(user)
            self.client.post(self.save_url, dict(CONTACT, email=f"{user.username}@yusen.example"))
        self.assertEqual(self.vendor.departmental_pocs.count(), 2)

    def test_the_vendor_page_offers_add_only_to_people_who_may_add(self):
        self.client.force_login(self.editor)
        self.assertContains(self.client.get(self.detail_url), "Add contact")
        self.client.force_login(self.viewer)
        page = self.client.get(self.detail_url)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "Add contact")

    def test_approving_a_registration_keeps_contacts_added_since(self):
        VendorPOC.objects.create(vendor=self.vendor, **dict(CONTACT, email="anita.rao@yusen.example"))
        reg = VendorRegistration.objects.create(
            vendor_name="Yusen Logistics", country="India", contact_person="Ravi",
            email="newlogin@yusen.example",
            departmental_pocs=[
                {"name": "Ravi", "department": "Operations", "designation": "Manager", "email": "RAVI@yusen.example"},
                {"name": "Sam", "department": "IT", "designation": "Lead", "email": "sam@yusen.example"},
            ],
        )
        self.client.force_login(self.admin)
        with mock.patch("vendorlink.views._send_vendor_credentials_async", create=True), \
                mock.patch("vendorlink.mailer.send_async", create=True):
            self.client.post(reverse("vendorlink:approve_registration", args=[reg.pk]))
        emails = sorted(self.vendor.departmental_pocs.values_list("email", flat=True))
        self.assertEqual(emails, ["anita.rao@yusen.example", "meena@yusen.example",
                                  "ravi@yusen.example", "sam@yusen.example"])


class AgentLayoutTests(TestCase):
    """Every OpenAI agent lives in its own folder under vendorlink/agents/."""

    def test_each_agent_imports_from_its_folder(self):
        for module in (
            "vendorlink.agents.shared.openai_client",
            "vendorlink.agents.shared.gptfiles",
            "vendorlink.agents.vendor_scraper.discovery",
            "vendorlink.agents.report_writer.narrative",
            "vendorlink.agents.ai_evaluator.evaluator",
            "vendorlink.agents.meril_gpt.assistant",
            "vendorlink.agents.meril_gpt.gptrag",
        ):
            importlib.import_module(module)

    def test_the_old_flat_modules_are_gone(self):
        for module in ("vendorlink.ai_evaluator", "vendorlink.discovery",
                       "vendorlink.gptfiles", "vendorlink.gptrag"):
            with self.assertRaises(ModuleNotFoundError):
                importlib.import_module(module)

    def test_every_agent_reads_the_one_shared_client(self):
        from vendorlink.agents.shared import openai_client
        from vendorlink.agents.ai_evaluator import evaluator
        from vendorlink.agents.meril_gpt import assistant
        from vendorlink.agents.report_writer import narrative
        from vendorlink.agents.vendor_scraper import discovery
        for module in (evaluator, assistant, narrative, discovery):
            self.assertIs(module._get_client, openai_client._get_client)
            self.assertEqual(module.DEFAULT_MODEL, openai_client.DEFAULT_MODEL)

    def test_no_key_means_no_client(self):
        from vendorlink.agents.shared import openai_client
        with mock.patch.dict("os.environ", {"TEST_OPENAI_API_KEY": ""}):
            self.assertIsNone(openai_client._get_client())
