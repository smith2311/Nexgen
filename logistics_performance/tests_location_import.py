"""
Bulk Location Master import — the background job behind large uploads.

Weighted towards what actually broke in production: a sheet big enough that
the old flow could not finish it inside a request, and a progress row that has
to stay truthful because it is the only thing the user can see.

The import runs inline here (LOCATION_ASYNC_UPLOAD=False) — a worker thread
would race the test transaction, and what is worth asserting is what the
import does, not which thread did it.
"""
import io
import json

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from openpyxl import Workbook

from .models import (
    CourierMaster, LocationUpload, ModeMaster, PincodeMaster, StateMaster,
    ZoneMaster,
)
from .services.location_import import process_location_upload

User = get_user_model()

HEADERS = ['name', 'state', 'zone', 'pincode',
           'courier_code', 'courier_name', 'mode', 'rate', 'tat',
           'oda_nonoda', 'min_weight', 'service_type', 'is_active']


def sheet(rows):
    """A Location Master workbook, in memory."""
    book = Workbook()
    ws = book.active
    ws.append(HEADERS)
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    book.save(buf)
    buf.seek(0)
    return buf


def row(pincode='380001', name='VAPI', courier='BBLSPL',
        courier_name='Busybees', mode='Surface', rate='12.5', tat='6',
        state='Gujarat', zone='West', min_weight='10'):
    return [name, state, zone, pincode, courier,
            courier_name, mode, rate, tat, 'Non ODA', min_weight,
            'PAN INDIA', 'TRUE']


@override_settings(LOCATION_ASYNC_UPLOAD=False, LOCATION_SYNC_MAX_ROWS=3)
class LocationImportTests(TestCase):

    def setUp(self):
        CourierMaster.objects.create(courier_code='BBLSPL', courier_name='Busybees')
        ZoneMaster.objects.create(zone='West')
        ModeMaster.objects.create(mode='Surface')
        StateMaster.objects.create(state='Gujarat')

    def _run(self, rows, username='tester'):
        upload = LocationUpload.objects.create(
            original_name='test.xlsx', total_rows=len(rows))
        upload.file.save('test.xlsx', SimpleUploadedFile(
            'test.xlsx', sheet(rows).read()), save=True)
        process_location_upload(upload, username=username)
        upload.refresh_from_db()
        return upload

    # ═══ it imports ══════════════════════════════════════════════════════

    def test_a_clean_sheet_is_imported(self):
        upload = self._run([row('380001'), row('380002'), row('380003')])

        self.assertEqual(upload.status, LocationUpload.Status.COMPLETED)
        self.assertEqual(upload.created_count, 3)
        self.assertEqual(PincodeMaster.objects.count(), 3)

    def test_the_job_finishes_at_a_hundred_percent(self):
        """
        The bar is the only thing the user can see. A job that completes but
        leaves the bar at 60% reads as hung.
        """
        upload = self._run([row('380001')])

        self.assertEqual(upload.progress_pct, 100)
        self.assertEqual(upload.phase, LocationUpload.Phase.DONE)
        self.assertEqual(upload.processed_rows, upload.total_rows)
        self.assertIsNotNone(upload.finished_at)

    def test_rows_are_stamped_with_who_uploaded_them(self):
        """bulk_create skips Model.save(), so the audit stamp must be explicit."""
        self._run([row('380001')], username='kailash')
        self.assertEqual(PincodeMaster.objects.get().created_by, 'kailash')

    # ═══ the rules are the preview screen's rules ════════════════════════

    def test_a_bad_pincode_is_rejected_in_the_same_words(self):
        upload = self._run([row('38'), row('380002')])

        self.assertEqual(upload.error_count, 1)
        self.assertEqual(upload.created_count, 1)
        self.assertIn('must be exactly 6 digits', upload.message)

    def test_a_courier_not_in_the_master_is_rejected(self):
        upload = self._run([row(courier='NOPE', courier_name='Nobody')])

        self.assertEqual(upload.error_count, 1)
        self.assertIn('not in Courier Master', upload.message)

    def test_a_misspelt_courier_name_is_corrected_not_rejected(self):
        """The code identifies the courier; the name is whatever the master
        says. An uploader typing 'Busy Bees' should not lose the row."""
        upload = self._run([row(courier_name='Busy Bees')])

        self.assertEqual(upload.error_count, 0)
        self.assertEqual(upload.created_count, 1)
        self.assertEqual(
            PincodeMaster.objects.get().courier_name, 'Busybees')

    def test_corrected_courier_names_are_reported_not_silent(self):
        upload = self._run([row(courier_name='BUSYBEES')])

        self.assertIn('courier name(s) were corrected', upload.message)

    def test_a_blank_courier_name_is_filled_from_the_code(self):
        upload = self._run([row(courier_name='')])

        self.assertEqual(upload.error_count, 0)
        self.assertEqual(
            PincodeMaster.objects.get().courier_name, 'Busybees')

    def test_a_missing_courier_code_is_rejected(self):
        upload = self._run([row(courier='')])

        self.assertEqual(upload.error_count, 1)
        self.assertIn('Missing courier code', upload.message)

    # ═══ the zone follows the state (State & Zone Master) ════════════════

    def test_the_zone_is_taken_from_the_state(self):
        """A blank zone column is filled from the state's zone."""
        StateMaster.objects.filter(state='Gujarat').update(zone='West')
        upload = self._run([row(zone='')])

        self.assertEqual(upload.error_count, 0)
        self.assertEqual(PincodeMaster.objects.get().zone, 'West')

    def test_the_state_zone_overrides_the_sheet(self):
        StateMaster.objects.filter(state='Gujarat').update(zone='West')
        ZoneMaster.objects.create(zone='North')
        upload = self._run([row(zone='North')])

        self.assertEqual(upload.error_count, 0)
        self.assertEqual(PincodeMaster.objects.get().zone, 'West')

    def test_a_state_without_a_zone_keeps_the_sheet_zone(self):
        """Until a state is given its zone, rows behave as they always did."""
        upload = self._run([row(zone='West')])

        self.assertEqual(upload.error_count, 0)
        self.assertEqual(PincodeMaster.objects.get().zone, 'West')

    def test_a_state_without_a_zone_and_a_blank_zone_is_rejected(self):
        upload = self._run([row(zone='')])

        self.assertEqual(upload.error_count, 1)
        self.assertIn('Missing zone', upload.message)

    def test_the_preview_applies_the_same_zone_rule(self):
        from .views import _build_location_preview
        StateMaster.objects.filter(state='Gujarat').update(zone='West')
        raw = dict(zip(HEADERS, [str(v) for v in row(zone='')]))

        preview = _build_location_preview([raw])

        self.assertEqual(preview[0]['status'], 'ok')
        self.assertEqual(preview[0]['data']['zone'], 'West')



    def test_a_code_under_two_names_is_rejected_rather_than_guessed(self):
        """unique_together is (code, name), so one code can carry several
        names. There is then no answer to 'what is this code called', and
        picking one at random would silently rename people's rows."""
        CourierMaster.objects.create(courier_code='BBLSPL',
                                     courier_name='Busy Bees Ltd')
        upload = self._run([row()])

        self.assertEqual(upload.error_count, 1)
        self.assertIn('more than one name', upload.message)

    def test_zone_mode_and_state_are_checked_against_their_masters(self):
        upload = self._run([
            row('380001', zone='Atlantis'),
            row('380002', mode='Teleport'),
            row('380003', state='Narnia'),
        ])

        self.assertEqual(upload.error_count, 3)
        for phrase in ('not in Zone Master', 'not in Mode Master',
                       'not in State Master'):
            self.assertIn(phrase, upload.message)

    def test_an_excel_numeric_pincode_is_tolerated(self):
        """Excel turns 380001 into 380001.0; that is formatting, not bad data."""
        upload = self._run([row('380001.0')])

        self.assertEqual(upload.error_count, 0)
        self.assertEqual(PincodeMaster.objects.get().pincode, '380001')

    # ═══ duplicates ══════════════════════════════════════════════════════

    def test_a_duplicate_within_the_file_is_counted_once(self):
        """Key is name + pincode + courier_name + mode, as the control defines it."""
        upload = self._run([row('380001'), row('380001'), row('380001')])

        self.assertEqual(upload.created_count, 1)
        self.assertEqual(upload.duplicate_count, 2)
        self.assertEqual(PincodeMaster.objects.count(), 1)

    def test_a_row_matching_a_stored_record_updates_it(self):
        self._run([row('380001', rate='12.5')])
        upload = self._run([row('380001', rate='99.0')])

        self.assertEqual(upload.updated_count, 1)
        self.assertEqual(upload.created_count, 0)
        self.assertEqual(PincodeMaster.objects.count(), 1)
        self.assertEqual(float(PincodeMaster.objects.get().rate), 99.0)

    def test_re_uploading_the_same_file_changes_nothing(self):
        """
        The common case after a correction: most rows are identical and must
        not be rewritten, or every upload churns the whole table.
        """
        self._run([row('380001'), row('380002')])
        upload = self._run([row('380001'), row('380002')])

        self.assertEqual(upload.unchanged_count, 2)
        self.assertEqual(upload.updated_count, 0)
        self.assertEqual(upload.created_count, 0)

    # ═══ failure is visible ══════════════════════════════════════════════

    def test_a_broken_file_fails_the_job_rather_than_raising(self):
        """
        Nobody is watching a worker. An exception there would leave the bar
        stuck whereever it was, with no way to tell a hang from a crash.
        """
        upload = LocationUpload.objects.create(original_name='junk.xlsx')
        upload.file.save('junk.xlsx',
                         SimpleUploadedFile('junk.xlsx', b'not a workbook'),
                         save=True)

        process_location_upload(upload, username='tester')
        upload.refresh_from_db()

        self.assertEqual(upload.status, LocationUpload.Status.FAILED)
        self.assertIn('Import failed', upload.message)
        self.assertIsNotNone(upload.finished_at)

    # ═══ which rows were rejected, and why ═══════════════════════════════
    def test_every_rejected_row_lands_in_a_downloadable_file(self):
        """
        A count is not actionable and 39,000 reasons in a text box is not
        either. The whole list goes to a workbook the uploader can open.
        """
        upload = self._run([row('38'), row('380002'), row('999')])

        self.assertEqual(upload.error_count, 2)
        self.assertTrue(upload.rejects_file)

        from openpyxl import load_workbook
        book = load_workbook(upload.rejects_file.path)
        rows = list(book.active.iter_rows(values_only=True))

        self.assertEqual(rows[0][0], 'Row')
        self.assertEqual(rows[0][1], 'Reason')
        self.assertEqual(len(rows) - 1, 2)              # header + 2 rejects
        # The reason travels with the row, not in a separate report.
        self.assertIn('6 digits', rows[1][1])
        # And the uploader's own values are there to fix in place.
        self.assertIn('38', [str(c) for c in rows[1]])

    def test_a_clean_file_produces_no_rejects_file(self):
        upload = self._run([row('380001')])
        self.assertFalse(upload.rejects_file)

    def test_the_message_points_at_the_download_when_there_are_many(self):
        upload = self._run([row('%d' % i) for i in range(1, 30)])

        self.assertIn('Examples of rejected rows', upload.message)
        self.assertIn('are in the download below', upload.message)

    # ═══ checking without importing ══════════════════════════════════════

    def test_a_dry_run_writes_nothing(self):
        """The question the old preview answered, for a file too big to preview."""
        upload = LocationUpload.objects.create(
            original_name='check.xlsx', total_rows=2, dry_run=True)
        upload.file.save('check.xlsx', SimpleUploadedFile(
            'check.xlsx', sheet([row('380001'), row('38')]).read()), save=True)
        process_location_upload(upload, username='tester')
        upload.refresh_from_db()

        self.assertEqual(upload.status, LocationUpload.Status.COMPLETED)
        self.assertEqual(PincodeMaster.objects.count(), 0)   # nothing written
        self.assertEqual(upload.created_count, 1)            # but counted
        self.assertEqual(upload.error_count, 1)
        self.assertIn('nothing was written', upload.message)
        self.assertTrue(upload.rejects_file)                 # still reported

    # ═══ the files must not be reachable by URL ══════════════════════════

    def test_uploaded_files_are_not_reachable_by_url(self):
        """
        /media/ is routed unconditionally and django.views.static.serve has no
        authentication, so anything under MEDIA_ROOT is public to whoever
        guesses the path — except media/private/, which core/urls.py refuses.
        A freight rate card and a rejects report full of commercial rows must
        live there: the download view is the only way in.
        """
        import os

        from django.conf import settings

        upload = self._run([row('38')])          # one reject, so both files exist
        self.assertTrue(upload.file)
        self.assertTrue(upload.rejects_file)

        private = os.path.realpath(str(settings.PRIVATE_MEDIA_ROOT))
        media = os.path.realpath(str(settings.MEDIA_ROOT))
        for field in (upload.file, upload.rejects_file):
            path = os.path.realpath(field.path)
            self.assertTrue(
                path.startswith(private + os.sep),
                '%s is not under PRIVATE_MEDIA_ROOT' % path)
            if path.startswith(media + os.sep):
                url = '/media/' + os.path.relpath(path, media).replace(os.sep, '/')
                self.assertEqual(
                    self.client.get(url).status_code, 404,
                    '%s is served at %s' % (path, url))


@override_settings(LOCATION_ASYNC_UPLOAD=False, LOCATION_SYNC_MAX_ROWS=3)
class LocationUploadRoutingTests(TestCase):
    """Which path an upload takes, and what the page can poll."""

    def setUp(self):
        CourierMaster.objects.create(courier_code='BBLSPL', courier_name='Busybees')
        ZoneMaster.objects.create(zone='West')
        ModeMaster.objects.create(mode='Surface')
        StateMaster.objects.create(state='Gujarat')
        self.user = User.objects.create_superuser(
            'lp.admin', 'lp@merillife.com', 'pw')
        self.client = Client()
        self.client.force_login(self.user)

    def _post(self, rows):
        return self.client.post('/logistics/api/location/upload/', {
            'file': SimpleUploadedFile(
                'big.xlsx', sheet(rows).read(),
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
        })

    def test_a_small_sheet_still_gets_the_preview(self):
        """Under the threshold nothing changes — people reviewing a small
        correction still see it before it is applied."""
        response = self._post([row('380001'), row('380002')])
        data = response.json()

        self.assertTrue(data['success'])
        self.assertNotEqual(data.get('mode'), 'background')
        self.assertIn('rows', data)
        self.assertEqual(PincodeMaster.objects.count(), 0)   # not yet imported

    def test_a_large_sheet_becomes_a_background_job(self):
        response = self._post([row('38000%d' % i) for i in range(1, 6)])
        data = response.json()

        self.assertEqual(data['mode'], 'background')
        self.assertIn('upload_id', data)
        self.assertNotIn('rows', data)          # no 260 MB payload
        self.assertEqual(LocationUpload.objects.count(), 1)

    def test_the_page_can_poll_the_job(self):
        upload_id = self._post(
            [row('38000%d' % i) for i in range(1, 6)]).json()['upload_id']

        response = self.client.get(
            '/logistics/api/location/upload-status/%d/' % upload_id)
        data = response.json()

        self.assertTrue(data['success'])
        self.assertEqual(data['status'], LocationUpload.Status.COMPLETED)
        self.assertEqual(data['progress_pct'], 100)
        self.assertFalse(data['running'])
        self.assertEqual(data['created'], 5)

    def test_polling_an_unknown_job_is_a_404_not_a_crash(self):
        response = self.client.get(
            '/logistics/api/location/upload-status/999999/')
        self.assertEqual(response.status_code, 404)


class LocationSingleEntryCourierTests(TestCase):
    """The add/edit form follows the same courier rule as the upload."""

    def setUp(self):
        CourierMaster.objects.create(courier_code='BBLSPL', courier_name='Busybees')
        ZoneMaster.objects.create(zone='West')
        ModeMaster.objects.create(mode='Surface')
        StateMaster.objects.create(state='Gujarat')
        self.user = User.objects.create_superuser(
            'lp.admin2', 'lp2@merillife.com', 'pw')
        self.client = Client()
        self.client.force_login(self.user)

    def _create(self, **overrides):
        body = {
            'name': 'VAPI', 'state': 'Gujarat', 'zone': 'West',
            'pincode': '380001', 'courier_code': 'BBLSPL',
            'mode': 'Surface', 'rate': '12.5', 'tat': '6',
            'oda_nonoda': 'Non ODA',
        }
        body.update(overrides)
        return self.client.post(
            '/logistics/api/location/create/', json.dumps(body),
            content_type='application/json')

    def test_a_row_saves_without_a_courier_name(self):
        response = self._create()

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            PincodeMaster.objects.get().courier_name, 'Busybees')

    def test_a_misspelt_courier_name_is_replaced_not_stored(self):
        response = self._create(courier_name='Busy Bees')

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            PincodeMaster.objects.get().courier_name, 'Busybees')

    def test_a_missing_courier_code_is_refused(self):
        response = self._create(courier_code='')

        self.assertEqual(response.status_code, 400)
        self.assertIn('courier_code', response.json()['errors'])

    def test_an_unknown_courier_code_is_refused(self):
        response = self._create(courier_code='NOPE')

        self.assertEqual(response.status_code, 400)
        self.assertIn('not in Courier Master',
                      response.json()['errors']['courier_code'][0])

    def test_a_code_under_two_names_is_refused(self):
        CourierMaster.objects.create(courier_code='BBLSPL',
                                     courier_name='Busy Bees Ltd')
        response = self._create()

        self.assertEqual(response.status_code, 400)
        self.assertIn('more than one name',
                      response.json()['errors']['courier_code'][0])


class LocationPreviewExcelPincodeTests(TestCase):
    """
    The preview screen must reach the same verdict as the import.

    Excel stores a pincode column of numbers as floats, so the reader hands
    over '380001.0'. Validation has always tolerated that, and the import
    stores the stripped '380001' — but the preview used to build its duplicate
    key and its existing-record lookup from the raw value, which matches no
    stored row. Every such line was drawn as a new record while the import
    then quietly updated an existing one.
    """

    def setUp(self):
        CourierMaster.objects.create(courier_code='BBLSPL',
                                     courier_name='Busybees')
        ZoneMaster.objects.create(zone='West')
        ModeMaster.objects.create(mode='Surface')
        StateMaster.objects.create(state='Gujarat')
        self.stored = PincodeMaster.objects.create(
            name='VAPI', location='VAPI', state='Gujarat',
            state_name='Gujarat', zone='West', pincode='380001',
            courier_code='BBLSPL', courier_name='Busybees', mode='Surface',
            service_type='PAN INDIA', tat=6, rate='12.50', min_weight='10.00',
            oda_nonoda='Non ODA', is_active=True,
        )

    def _preview(self, pincode, rate='12.5'):
        from .views import _build_location_preview
        return _build_location_preview([{
            'name': 'VAPI', 'state': 'Gujarat', 'zone': 'West',
            'pincode': pincode, 'courier_code': 'BBLSPL',
            'courier_name': 'Busybees', 'mode': 'Surface', 'rate': rate,
            'tat': '6', 'oda_nonoda': 'Non ODA', 'min_weight': '10',
            'service_type': 'PAN INDIA', 'is_active': 'TRUE',
        }])[0]

    def test_an_excel_float_pincode_finds_the_stored_row(self):
        """'380001.0' against a stored '380001' with a new rate is an update."""
        self.assertEqual(self._preview('380001.0', rate='99')['status'],
                         'update')

    def test_a_plain_pincode_still_finds_it(self):
        self.assertEqual(self._preview('380001', rate='99')['status'],
                         'update')

    def test_an_unchanged_excel_float_row_is_not_drawn_as_new(self):
        preview = self._preview('380001.0')

        self.assertEqual(preview['status'], 'duplicate')
        self.assertEqual(preview['message'], 'Already exists (no change)')

    def test_the_cleaned_pincode_is_what_the_screen_shows(self):
        self.assertEqual(self._preview('380001.0')['data']['pincode'],
                         '380001')

    def test_a_repeat_inside_the_file_still_collides_across_both_spellings(self):
        """'380001' and '380001.0' are one location, so the second is a dup."""
        from .views import _build_location_preview
        rows = [
            {'name': 'VAPI', 'state': 'Gujarat', 'zone': 'West',
             'pincode': p, 'courier_code': 'BBLSPL',
             'courier_name': 'Busybees', 'mode': 'Surface', 'rate': '99',
             'tat': '6', 'oda_nonoda': 'Non ODA', 'min_weight': '10',
             'service_type': 'PAN INDIA', 'is_active': 'TRUE'}
            for p in ('380001', '380001.0')
        ]
        preview = _build_location_preview(rows)

        self.assertEqual(preview[0]['status'], 'update')
        self.assertEqual(preview[1]['status'], 'duplicate')
        self.assertEqual(preview[1]['message'], 'Duplicate row in file')


@override_settings(LOCATION_ASYNC_UPLOAD=False, LOCATION_SYNC_MAX_ROWS=3)
class LocationCheckThenImportTests(TestCase):
    """
    A large sheet is checked before it is written, and only written when asked.

    It used to import itself the moment the upload finished, which made the
    one flow where a mistake is most expensive — hundreds of thousands of rows
    — the only flow with no chance to look first.
    """

    def setUp(self):
        CourierMaster.objects.create(courier_code='BBLSPL',
                                     courier_name='Busybees')
        ZoneMaster.objects.create(zone='West')
        ModeMaster.objects.create(mode='Surface')
        StateMaster.objects.create(state='Gujarat')
        self.user = User.objects.create_superuser(
            'lp.admin', 'lp@merillife.com', 'pw')
        self.client = Client()
        self.client.force_login(self.user)

    def _upload(self, rows):
        return self.client.post('/logistics/api/location/upload/', {
            'file': SimpleUploadedFile(
                'big.xlsx', sheet(rows).read(),
                content_type='application/vnd.openxmlformats-officedocument'
                             '.spreadsheetml.sheet'),
        }).json()

    def _big(self, n=5):
        return [row('38000%d' % i) for i in range(1, n + 1)]

    def _status(self, pk):
        return self.client.get(
            '/logistics/api/location/upload-status/%d/' % pk).json()

    def _commit(self, pk):
        return self.client.post('/logistics/api/location/commit/%d/' % pk)

    # ═══ the check writes nothing ════════════════════════════════════════

    def test_a_large_sheet_is_checked_not_imported(self):
        data = self._upload(self._big())

        self.assertEqual(data['mode'], 'background')
        self.assertTrue(data['dry_run'])
        self.assertEqual(PincodeMaster.objects.count(), 0)

    def test_the_check_reports_what_it_would_have_written(self):
        pk = self._upload(self._big())['upload_id']
        status = self._status(pk)

        self.assertEqual(status['created'], 5)
        self.assertEqual(status['writable'], 5)
        self.assertTrue(status['can_commit'])
        self.assertEqual(PincodeMaster.objects.count(), 0)

    # ═══ import happens only when asked ══════════════════════════════════

    def test_committing_the_check_writes_the_rows(self):
        pk = self._upload(self._big())['upload_id']

        body = self._commit(pk).json()

        self.assertTrue(body['success'])
        self.assertEqual(PincodeMaster.objects.count(), 5)

    def test_the_import_is_a_second_job_linked_to_the_check(self):
        pk = self._upload(self._big())['upload_id']
        job_id = self._commit(pk).json()['upload_id']

        job = LocationUpload.objects.get(pk=job_id)
        self.assertFalse(job.dry_run)
        self.assertEqual(job.source_upload_id, pk)
        self.assertNotEqual(job_id, pk)

    def test_the_same_file_is_reused_rather_than_uploaded_again(self):
        pk = self._upload(self._big())['upload_id']
        job_id = self._commit(pk).json()['upload_id']

        check = LocationUpload.objects.get(pk=pk)
        job = LocationUpload.objects.get(pk=job_id)
        self.assertEqual(job.file.name, check.file.name)

    # ═══ it cannot be imported twice ═════════════════════════════════════

    def test_a_second_commit_is_refused(self):
        """A double-click must not import the same sheet twice."""
        pk = self._upload(self._big())['upload_id']
        self._commit(pk)

        second = self._commit(pk)

        self.assertEqual(second.status_code, 409)
        self.assertEqual(PincodeMaster.objects.count(), 5)

    def test_a_committed_check_stops_offering_the_button(self):
        pk = self._upload(self._big())['upload_id']
        self._commit(pk)

        self.assertFalse(self._status(pk)['can_commit'])

    def test_committing_an_import_rather_than_a_check_is_refused(self):
        pk = self._upload(self._big())['upload_id']
        job_id = self._commit(pk).json()['upload_id']

        response = self._commit(job_id)

        self.assertEqual(response.status_code, 400)
        self.assertIn('already an import', response.json()['message'])

    def test_committing_an_unknown_upload_is_a_404(self):
        self.assertEqual(self._commit(999999).status_code, 404)

    def test_commit_refuses_a_get(self):
        response = self.client.get('/logistics/api/location/commit/1/')
        self.assertEqual(response.status_code, 405)

    # ═══ the problem rows reach the screen ═══════════════════════════════

    def test_rejected_rows_are_listed_for_the_review_table(self):
        rows = self._big(4) + [row('BADPIN')]
        pk = self._upload(rows)['upload_id']

        status = self._status(pk)
        rejected = [r for r in status['sample_rows'] if r['status'] == 'error']

        self.assertEqual(len(rejected), 1)
        self.assertIn('6 digits', rejected[0]['message'])
        self.assertEqual(rejected[0]['data']['pincode'], 'BADPIN')

    def test_duplicate_rows_are_listed_for_the_review_table(self):
        rows = self._big(4) + [row('380001')]      # repeats the first row
        pk = self._upload(rows)['upload_id']

        status = self._status(pk)
        dups = [r for r in status['sample_rows'] if r['status'] == 'duplicate']

        self.assertEqual(len(dups), 1)
        self.assertEqual(dups[0]['message'], 'Duplicate row in file')

    def test_a_clean_sheet_lists_no_problem_rows(self):
        pk = self._upload(self._big())['upload_id']
        self.assertEqual(self._status(pk)['sample_rows'], [])

    def test_the_listed_rows_are_capped(self):
        """
        A sheet can reject every one of its rows. The table is for scanning,
        so the list stops — the workbook still holds all of them.
        """
        from .services.location_import import SAMPLE_LIMIT

        bad = [row('BADPIN')] * (SAMPLE_LIMIT + 25)
        pk = self._upload(bad)['upload_id']
        status = self._status(pk)

        self.assertEqual(len(status['sample_rows']), SAMPLE_LIMIT)
        self.assertEqual(status['sample_total'], SAMPLE_LIMIT + 25)
        self.assertEqual(status['errors'], SAMPLE_LIMIT + 25)

    def test_a_running_job_offers_no_rows_yet(self):
        """Half a list reads as a result. It is only published when final."""
        upload = LocationUpload.objects.create(
            original_name='x.xlsx', total_rows=5, dry_run=True,
            status=LocationUpload.Status.PROCESSING,
            sample_rows=[{'row': 2, 'status': 'error', 'message': 'x',
                          'data': {}}],
        )
        self.assertEqual(self._status(upload.pk)['sample_rows'], [])


@override_settings(LOCATION_ASYNC_UPLOAD=False, LOCATION_SYNC_MAX_ROWS=3)
class LocationDuplicateKeyTests(TestCase):
    """
    A location is identified by name + pincode + COURIER CODE + mode.

    The name used to be in the key, which tied a stored row's identity to
    display text the Courier Master is free to restyle.
    """

    def setUp(self):
        CourierMaster.objects.create(courier_code='BBLSPL',
                                     courier_name='Busybees')
        ZoneMaster.objects.create(zone='West')
        ModeMaster.objects.create(mode='Surface')
        StateMaster.objects.create(state='Gujarat')

    def _run(self, rows, username='tester'):
        upload = LocationUpload.objects.create(
            original_name='t.xlsx', total_rows=len(rows))
        upload.file.save('t.xlsx', SimpleUploadedFile(
            't.xlsx', sheet(rows).read()), save=True)
        process_location_upload(upload, username=username)
        upload.refresh_from_db()
        return upload

    # ═══ the code is the identity ════════════════════════════════════════

    def test_two_codes_sharing_one_name_are_two_locations(self):
        """
        Two couriers can be written the same way. Keyed on the name they
        collided and the second row was thrown away as a duplicate; keyed on
        the code they are what they are — two different couriers.
        """
        CourierMaster.objects.create(courier_code='OTHER',
                                     courier_name='Busybees')

        upload = self._run([
            row('380001', courier='BBLSPL'),
            row('380001', courier='OTHER'),
        ])

        self.assertEqual(upload.created_count, 2)
        self.assertEqual(upload.duplicate_count, 0)
        self.assertEqual(PincodeMaster.objects.count(), 2)

    def test_one_code_spelt_two_ways_is_still_one_location(self):
        """The name on the row is display text — the code decides."""
        upload = self._run([
            row('380001', courier='BBLSPL', courier_name='Busybees'),
            row('380001', courier='BBLSPL', courier_name='BUSY BEES'),
        ])

        self.assertEqual(upload.created_count, 1)
        self.assertEqual(upload.duplicate_count, 1)

    def test_renaming_the_courier_does_not_orphan_stored_rows(self):
        """
        The reason for the change. While the name was in the key, restyling a
        courier in its master re-keyed every row that used it, so the very
        next upload of the same sheet matched nothing and inserted a second
        copy of the whole file.
        """
        self._run([row('380001'), row('380002')])
        self.assertEqual(PincodeMaster.objects.count(), 2)

        courier = CourierMaster.objects.get(courier_code='BBLSPL')
        courier.courier_name = 'Busy Bees Logistics'
        courier.save()

        again = self._run([row('380001'), row('380002')])

        self.assertEqual(again.created_count, 0)
        self.assertEqual(again.updated_count, 2)
        self.assertEqual(PincodeMaster.objects.count(), 2)

    def test_the_rename_still_reaches_the_stored_name(self):
        """Re-keying must not stop the master owning how a courier is spelt."""
        self._run([row('380001')])
        courier = CourierMaster.objects.get(courier_code='BBLSPL')
        courier.courier_name = 'Busy Bees Logistics'
        courier.save()

        self._run([row('380001')])

        self.assertEqual(PincodeMaster.objects.get().courier_name,
                         'Busy Bees Logistics')

    # ═══ the other three fields still count ══════════════════════════════

    def test_a_different_code_is_a_different_location(self):
        CourierMaster.objects.create(courier_code='DTDC01',
                                     courier_name='DTDC')

        upload = self._run([
            row('380001', courier='BBLSPL'),
            row('380001', courier='DTDC01', courier_name='DTDC'),
        ])

        self.assertEqual(upload.created_count, 2)

    def test_the_code_is_matched_regardless_of_case(self):
        upload = self._run([
            row('380001', courier='BBLSPL'),
            row('380001', courier='bblspl'),
        ])

        self.assertEqual(upload.created_count, 1)
        self.assertEqual(upload.duplicate_count, 1)

    def test_a_different_mode_is_still_a_different_location(self):
        ModeMaster.objects.create(mode='Air')

        upload = self._run([
            row('380001', mode='Surface'),
            row('380001', mode='Air'),
        ])

        self.assertEqual(upload.created_count, 2)

    # ═══ the preview screen agrees with the import ═══════════════════════

    def test_the_preview_keys_on_the_code_too(self):
        CourierMaster.objects.create(courier_code='OTHER',
                                     courier_name='Busybees')
        from .views import _build_location_preview

        preview = _build_location_preview([
            {'name': 'VAPI', 'state': 'Gujarat', 'zone': 'West',
             'pincode': '380001', 'courier_code': c,
             'courier_name': 'Busybees', 'mode': 'Surface', 'rate': '12.5',
             'tat': '6', 'oda_nonoda': 'Non ODA', 'min_weight': '10',
             'service_type': 'PAN INDIA', 'is_active': 'TRUE'}
            for c in ('BBLSPL', 'OTHER')
        ])

        self.assertEqual([r['status'] for r in preview], ['ok', 'ok'])

    def test_the_preview_finds_a_row_stored_under_a_renamed_courier(self):
        self._run([row('380001')])
        courier = CourierMaster.objects.get(courier_code='BBLSPL')
        courier.courier_name = 'Busy Bees Logistics'
        courier.save()

        from .views import _build_location_preview
        preview = _build_location_preview([{
            'name': 'VAPI', 'state': 'Gujarat', 'zone': 'West',
            'pincode': '380001', 'courier_code': 'BBLSPL',
            'courier_name': 'Busybees', 'mode': 'Surface', 'rate': '99',
            'tat': '6', 'oda_nonoda': 'Non ODA', 'min_weight': '10',
            'service_type': 'PAN INDIA', 'is_active': 'TRUE',
        }])

        self.assertEqual(preview[0]['status'], 'update')


@override_settings(LOCATION_ASYNC_UPLOAD=False, LOCATION_SYNC_MAX_ROWS=3)
class LocationFourFieldRuleTests(TestCase):
    """
    The rule, stated once and checked field by field.

    A row is a duplicate only when ALL FOUR of name, pincode, courier_code and
    mode match. Change any single one of them and it is a different location.
    """

    BASE = dict(pincode='380001', name='VAPI', courier='BBLSPL',
                mode='Surface')

    def setUp(self):
        CourierMaster.objects.create(courier_code='BBLSPL',
                                     courier_name='Busybees')
        CourierMaster.objects.create(courier_code='DTDC01',
                                     courier_name='DTDC')
        ZoneMaster.objects.create(zone='West')
        ModeMaster.objects.create(mode='Surface')
        ModeMaster.objects.create(mode='Air')
        StateMaster.objects.create(state='Gujarat')

    def _run(self, rows):
        upload = LocationUpload.objects.create(
            original_name='t.xlsx', total_rows=len(rows))
        upload.file.save('t.xlsx', SimpleUploadedFile(
            't.xlsx', sheet(rows).read()), save=True)
        process_location_upload(upload, username='tester')
        upload.refresh_from_db()
        return upload

    def _pair(self, **changed):
        """The base row, then the same row with one field changed."""
        second = dict(self.BASE)
        second.update(changed)
        return self._run([row(**self.BASE), row(**second)])

    # ═══ all four identical -> duplicate ═════════════════════════════════

    def test_all_four_identical_is_a_duplicate(self):
        upload = self._run([row(**self.BASE), row(**self.BASE)])

        self.assertEqual(upload.created_count, 1)
        self.assertEqual(upload.duplicate_count, 1)
        self.assertEqual(PincodeMaster.objects.count(), 1)

    # ═══ any one of the four differs -> NOT a duplicate ══════════════════

    def test_a_different_name_is_not_a_duplicate(self):
        upload = self._pair(name='SURAT')

        self.assertEqual(upload.created_count, 2)
        self.assertEqual(upload.duplicate_count, 0)

    def test_a_different_pincode_is_not_a_duplicate(self):
        upload = self._pair(pincode='380002')

        self.assertEqual(upload.created_count, 2)
        self.assertEqual(upload.duplicate_count, 0)

    def test_a_different_courier_code_is_not_a_duplicate(self):
        upload = self._pair(courier='DTDC01', courier_name='DTDC')

        self.assertEqual(upload.created_count, 2)
        self.assertEqual(upload.duplicate_count, 0)

    def test_a_different_mode_is_not_a_duplicate(self):
        upload = self._pair(mode='Air')

        self.assertEqual(upload.created_count, 2)
        self.assertEqual(upload.duplicate_count, 0)

    # ═══ nothing outside the four splits a location ══════════════════════

    def test_other_columns_differing_is_still_a_duplicate(self):
        """
        Rate, TAT, zone, state, service type, min weight, ODA — none of them
        are part of the key, so changing them cannot create a second row.
        """
        upload = self._pair(rate='999', tat='99', min_weight='77',
                            zone='West', state='Gujarat')

        self.assertEqual(upload.created_count, 1)
        self.assertEqual(upload.duplicate_count, 1)

    def test_the_courier_name_column_does_not_split_a_location(self):
        """The code decides; the name it carries is overwritten from master."""
        upload = self._pair(courier_name='COMPLETELY DIFFERENT')

        self.assertEqual(upload.created_count, 1)
        self.assertEqual(upload.duplicate_count, 1)

    # ═══ the same rule applies against rows already stored ═══════════════

    def test_the_rule_holds_against_the_database_too(self):
        self._run([row(**self.BASE)])
        self.assertEqual(PincodeMaster.objects.count(), 1)

        again = self._run([
            row(**self.BASE),                                   # all 4 match
            row(**dict(self.BASE, name='SURAT')),               # name differs
            row(**dict(self.BASE, pincode='380002')),           # pincode
            row(**dict(self.BASE, courier='DTDC01',
                       courier_name='DTDC')),                   # code
            row(**dict(self.BASE, mode='Air')),                 # mode
        ])

        self.assertEqual(again.created_count, 4)      # the four that differ
        self.assertEqual(again.unchanged_count, 1)    # the one that matched
        self.assertEqual(PincodeMaster.objects.count(), 5)


class StateZoneMasterTests(TestCase):
    """The State & Zone Master's own upload rules."""

    def setUp(self):
        StateMaster.objects.create(state='Gujarat', zone='West')

    def test_preview_marks_new_changed_and_unchanged_states(self):
        from .views import _build_state_preview
        rows = _build_state_preview([
            {'state': 'Kerala', 'zone': 'South'},
            {'state': 'Gujarat', 'zone': 'Central'},
            {'state': 'gujarat', 'zone': 'West'},
            {'state': 'Goa', 'zone': ''},
        ])

        self.assertEqual([r['status'] for r in rows],
                         ['ok', 'update', 'duplicate', 'error'])
        self.assertIn('Missing zone', rows[3]['message'])

    def test_a_new_zone_is_added_to_the_zone_list(self):
        """Other checks still read ZoneMaster, so a state's zone must be in it."""
        from .views import _ensure_zone
        self.assertEqual(_ensure_zone('North-East'), 'North-East')
        self.assertTrue(ZoneMaster.objects.filter(zone='North-East').exists())

    def test_ensure_zone_keeps_the_existing_spelling(self):
        from .views import _ensure_zone
        ZoneMaster.objects.create(zone='West')
        self.assertEqual(_ensure_zone('WEST'), 'West')
        self.assertEqual(ZoneMaster.objects.filter(zone__iexact='west').count(), 1)
