"""Regression tests for the review fixes: private attachments, list ordering
and paging, filtered exports, bad input, query counts, and the import's
duplicate check."""
import json
import shutil
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.base import ContentFile
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from . import constants as C
from . import roles
from .models import RealEstateAttachment, RealEstateMaster, RealEstatePayment
from .services import dashboard, importer

MEDIA = tempfile.mkdtemp(prefix='re-test-media-')


def _master(**over):
    fields = dict(country='India', city='Pune', landlord_vendor='Landlord',
                  lease_end_date=date(2030, 1, 1), currency='INR')
    fields.update(over)
    return RealEstateMaster.objects.create(**fields)


def _payment(vendor, **over):
    fields = dict(vendor=vendor, country='India', invoice_no='INV-1',
                  invoice_date=date(2026, 1, 1), due_amount=Decimal('100'),
                  currency='INR', payment_status=C.STATUS_PAID)
    fields.update(over)
    return RealEstatePayment.objects.create(**fields)


@override_settings(MEDIA_ROOT=MEDIA)
class ReviewFixTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        self.admin = get_user_model().objects.create_superuser('re-admin', 're@x.com', 'x')
        self.client.force_login(self.admin)

    def _attach(self, owner):
        attachment = RealEstateAttachment(
            kind=RealEstateAttachment.KIND_PROPERTY, estate=owner,
            original_name='lease.pdf', content_type='application/pdf')
        attachment.file.save('lease.pdf', ContentFile(b'%PDF-1.4 lease'), save=True)
        return attachment

    # ── attachments are private ────────────────────────────────────────────
    def test_attachment_is_stored_private_and_served_only_through_the_view(self):
        attachment = self._attach(_master())
        self.assertTrue(attachment.file.name.startswith('private/real_estate/'))

        listed = self.client.get(reverse('real_estate:master_detail', args=[attachment.estate_id]))
        url = listed.json()['data']['attachment_list'][0]['url']
        self.assertEqual(url, reverse('real_estate:attachment_download', args=[attachment.pk]))

        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.getvalue(), b'%PDF-1.4 lease')

        # Neither the new path nor the old public one is served by /media/.
        self.assertEqual(self.client.get('/media/' + attachment.file.name).status_code, 404)
        self.assertEqual(self.client.get('/media/real_estate/property/lease.pdf').status_code, 404)

    def test_download_needs_the_module(self):
        attachment = self._attach(_master())
        outsider = get_user_model().objects.create_user('outsider', 'o@x.com', 'x')
        self.client.force_login(outsider)
        response = self.client.get(reverse('real_estate:attachment_download', args=[attachment.pk]))
        self.assertNotEqual(response.status_code, 200)

        viewer = get_user_model().objects.create_user('viewer', 'v@x.com', 'x')
        viewer.groups.add(Group.objects.get_or_create(name=roles.GROUP_VIEWER)[0])
        self.client.force_login(viewer)
        response = self.client.get(reverse('real_estate:attachment_download', args=[attachment.pk]))
        self.assertEqual(response.status_code, 200)

    def test_deleting_a_property_removes_its_files(self):
        prop = _master()
        attachment = self._attach(prop)
        storage, name = attachment.file.storage, attachment.file.name
        self.assertTrue(storage.exists(name))
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse('real_estate:master_delete', args=[prop.pk]))
        self.assertFalse(RealEstateAttachment.objects.exists())
        self.assertFalse(storage.exists(name))

    # ── ordering and paging ────────────────────────────────────────────────
    def test_payment_list_opens_newest_first(self):
        vendor = _master()
        _payment(vendor, invoice_no='OLD', invoice_date=date(2025, 1, 1))
        _payment(vendor, invoice_no='NEW', invoice_date=date(2026, 6, 1))
        data = self.client.get(reverse('real_estate:payment_list')).json()['data']
        self.assertEqual([row['invoice_no'] for row in data], ['NEW', 'OLD'])

    def test_paging_a_column_with_ties_never_repeats_or_skips_rows(self):
        for i in range(7):
            _master(city='City{}'.format(i), landlord_vendor='L{}'.format(i))
        seen = []
        for page in (1, 2, 3, 4):
            data = self.client.get(reverse('real_estate:master_list'), {
                'sort': 'country', 'page': page, 'page_size': 2}).json()['data']
            seen += [row['id'] for row in data]
        self.assertEqual(sorted(seen), sorted(RealEstateMaster.objects.values_list('pk', flat=True)))

    # ── queries ────────────────────────────────────────────────────────────
    def test_list_query_count_does_not_grow_with_rows(self):
        for i in range(3):
            self._attach(_master(city='C{}'.format(i), landlord_vendor='L{}'.format(i)))
        with CaptureQueriesContext(connection) as small:
            self.client.get(reverse('real_estate:master_list'))
        for i in range(3, 12):
            self._attach(_master(city='C{}'.format(i), landlord_vendor='L{}'.format(i)))
        with CaptureQueriesContext(connection) as large:
            rows = self.client.get(reverse('real_estate:master_list')).json()['data']
        self.assertEqual(len(large), len(small))
        self.assertTrue(all(row['attachments'] == 1 for row in rows))

    def test_import_checks_duplicates_in_one_query(self):
        _master(country='India', city='Pune', landlord_vendor='Acme')
        rows = [{'row_no': n, 'errors': [], 'data': {
            'country': 'india', 'city': 'PUNE' if n == 2 else 'City{}'.format(n),
            'landlord_vendor': 'acme' if n == 2 else 'L{}'.format(n)}} for n in range(2, 40)]
        with CaptureQueriesContext(connection) as queries:
            importer.validate_master_rows(rows)
        self.assertEqual(len(queries), 1)
        self.assertIn('already in the Real Estate Master', rows[0]['errors'][0])
        self.assertEqual(rows[1]['errors'], [])

    # ── exports ────────────────────────────────────────────────────────────
    def test_payment_export_follows_the_screens_filters(self):
        vendor = _master()
        _payment(vendor, invoice_no='EUR-1', currency='EUR')
        _payment(vendor, invoice_no='INR-1', currency='INR')
        response = self.client.get(reverse('real_estate:payment_export'), {'currency': 'EUR'})
        ws = load_workbook(BytesIO(response.getvalue())).active
        invoices = [r[4] for r in ws.iter_rows(min_row=2, values_only=True) if any(r)]
        self.assertEqual(invoices, ['EUR-1'])
        self.assertEqual(ws.freeze_panes, 'A2')

    # ── overdue: one rule ──────────────────────────────────────────────────
    def test_overdue_filter_and_badge_agree(self):
        vendor = _master()
        late = _payment(vendor, invoice_no='LATE', payment_status=C.STATUS_PENDING,
                        payment_due_date=timezone.localdate() - timedelta(days=1))
        _payment(vendor, invoice_no='SOON', payment_status=C.STATUS_PENDING,
                 payment_due_date=timezone.localdate() + timedelta(days=5))
        data = self.client.get(reverse('real_estate:payment_list'),
                               {'status': C.BUCKET_OVERDUE}).json()['data']
        self.assertEqual([row['invoice_no'] for row in data], ['LATE'])
        self.assertTrue(data[0]['is_overdue'])
        self.assertEqual(list(RealEstatePayment.objects.overdue()), [late])

    # ── bad input is a 400 or ignored, never a 500 ────────────────────────
    def test_bad_input_does_not_crash(self):
        response = self.client.post(reverse('real_estate:payment_bulk_delete'),
                                    json.dumps({'ids': ['x', 'y']}),
                                    content_type='application/json')
        self.assertEqual(response.status_code, 400)

        response = self.client.post(reverse('real_estate:payment_create'),
                                    json.dumps({'vendor_id': 'abc'}),
                                    content_type='application/json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('vendor_id', response.json()['errors'])

        response = self.client.get(reverse('real_estate:audit'), {'object_id': 'abc'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['data'], [])

        self.assertEqual(dashboard.parse_filters({'lease_from': '2026-13-01'})['lease_from'], '')
        self.assertEqual(self.client.get(reverse('real_estate:dashboard_api'),
                                         {'lease_from': '2026-13-01'}).status_code, 200)
