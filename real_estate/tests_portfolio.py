"""The portfolio half of the Real Estate dashboard — handler client,
aggregation and endpoints. The handler itself is never called: requests is
patched, so these run without the .NET service."""
from datetime import date, timedelta
from io import BytesIO
from unittest import mock

import requests
from openpyxl import load_workbook
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.http import QueryDict
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import portfolio_columns as PC
from .models import RealEstateMaster
from .services import portfolio, portfolio_local
from .services import portfolio_source as source

TODAY = date(2026, 1, 1)


def raw(**over):
    row = {
        'rId': 1, 'uniqueCode': 'MLSPL-001', 'landLordName': 'Chandumal & Sons',
        'stateId': '22', 'cityId': '2707', 'division': 2,
        'propertyType': 'Office', 'agreementStatus': 'Live',
        'agreementStartDate': '2025-11-01 00:00:00',
        'agreementEndDate': '2030-10-31 00:00:00',
        'leaseType': 'Leave & License', 'rent': '81562.5', 'totalArea': '563',
        'region': 'India', 'country': '101', 'currency': 'INR',
        'continent': None, 'agreementType': None,
        'contactPersonNamePremises': 'NA',
    }
    row.update(over)
    return row


def rows(*raws):
    return [source.normalise(r, TODAY) for r in raws]


def spec(name):
    return {d['name']: d for d in PC.PORTFOLIO_DIMENSIONS}[name]


class NormaliseTests(TestCase):
    def test_types_and_blanks(self):
        r = source.normalise(raw(totalArea='10,000'), TODAY)
        self.assertEqual(r['rent'], 81562.5)
        self.assertEqual(r['area'], 10000.0)
        self.assertEqual(r['division'], '2')
        self.assertEqual(r['end_date'], date(2030, 10, 31))
        self.assertEqual(r['end_year'], '2030')
        self.assertEqual(r['contact_person'], '')     # "NA"
        self.assertEqual(r['continent'], '')          # null

    def test_unreadable_numbers_and_dates(self):
        r = source.normalise(raw(rent='abc', agreementEndDate='soon'), TODAY)
        self.assertEqual(r['rent'], 0.0)
        self.assertIsNone(r['end_date'])
        self.assertEqual(r['expiry_bucket'], '')

    def test_expiry_buckets(self):
        def bucket(days):
            end = (TODAY + timedelta(days=days)).isoformat()
            return source.normalise(raw(agreementEndDate=end), TODAY)['expiry_bucket']
        self.assertEqual(bucket(-1), 'Expired')
        self.assertEqual(bucket(0), '≤ 90 days')
        self.assertEqual(bucket(120), '91–180 days')
        self.assertEqual(bucket(300), '181–365 days')
        self.assertEqual(bucket(400), '> 365 days')


class AggregateTests(TestCase):
    def setUp(self):
        self.rows = rows(
            raw(rId=1),
            raw(rId=2, propertyType='Warehouse', rent='1000', stateId='12'),
            raw(rId=3, propertyType='Warehouse', rent='500',
                agreementStatus='Terminated', region='Subsidiaries',
                country='202', continent='Africa'),
        )

    def test_filters_or_within_and_across(self):
        q = QueryDict('property_type=warehouse&property_type=Office'
                      '&agreement_status=Live')
        got = portfolio.apply_filters(self.rows, q, PC.PORTFOLIO_FILTERS)
        self.assertEqual([r['id'] for r in got], [1, 2])

    def test_panel_groups_every_metric(self):
        data = portfolio.panel(self.rows, spec('property_type'), order='value')
        self.assertEqual([g['name'] for g in data['rows']], ['Office', 'Warehouse'])
        warehouse = data['rows'][1]
        self.assertEqual(warehouse['rows'], 2)
        self.assertEqual(warehouse['value'], '1500.00')
        self.assertEqual(warehouse['area'], '1126.00')
        self.assertEqual(data['group_count'], 2)

    def test_limit_keeps_group_count(self):
        data = portfolio.panel(self.rows, spec('property_type'), order='rows', limit=1)
        self.assertEqual([g['name'] for g in data['rows']], ['Warehouse'])
        self.assertEqual(data['group_count'], 2)

    def test_blank_label_keeps_blanks(self):
        data = portfolio.panel(self.rows, spec('continent'))
        self.assertEqual({g['name']: g['rows'] for g in data['rows']},
                         {PC.NOT_SET: 2, 'Africa': 1})

    def test_natural_order(self):
        data = portfolio.panel(self.rows, spec('state'), order='chrono')
        self.assertEqual([g['name'] for g in data['rows']], ['12', '22'])

    def test_cards(self):
        with mock.patch.object(timezone, 'localdate', return_value=date(2030, 1, 1)):
            c = portfolio.cards(self.rows)
        self.assertEqual(c['row_count'], 3)
        self.assertEqual(c['extra']['live'], 2)
        self.assertEqual(c['extra']['expiring_12m'], 2)   # both live end 2030-10-31
        self.assertEqual(c['extra']['live_past_end'], 0)
        self.assertEqual(c['extra']['rent'], '83062.50')
        self.assertEqual(c['extra']['countries'], 2)

    def test_filter_options(self):
        opts = portfolio.filter_options(self.rows, PC.PORTFOLIO_FILTERS)
        self.assertEqual(opts['state'], ['12', '22'])
        self.assertEqual(opts['agreement_status'], ['Live', 'Terminated'])
        self.assertEqual(opts['labels'], {})

    LOOKUPS = {'country': {'101': 'India', '202': 'South Africa'},
               'state': {'22': 'Maharashtra'}}

    def test_panel_labels_names_but_keeps_ids(self):
        data = portfolio.panel(self.rows, spec('country'), lookups=self.LOOKUPS)
        self.assertEqual([(g['name'], g['label']) for g in data['rows']],
                         [('101', 'India'), ('202', 'South Africa')])

    def test_unknown_id_has_no_label(self):
        data = portfolio.panel(self.rows, spec('state'), order='chrono',
                               lookups=self.LOOKUPS)
        self.assertEqual([(g['name'], g['label']) for g in data['rows']],
                         [('12', ''), ('22', 'Maharashtra')])

    def test_filter_options_carry_names_sorted_by_name(self):
        opts = portfolio.filter_options(self.rows, PC.PORTFOLIO_FILTERS,
                                        lookups=self.LOOKUPS)
        self.assertEqual(opts['country'], ['101', '202'])
        self.assertEqual(opts['labels']['country'],
                         {'101': 'India', '202': 'South Africa'})
        self.assertEqual(opts['labels']['state'], {'22': 'Maharashtra'})
        # Filtering is still on the id.
        got = portfolio.apply_filters(self.rows, QueryDict('country=202'),
                                      PC.PORTFOLIO_FILTERS)
        self.assertEqual([r['id'] for r in got], [3])

    def test_table_rows_name_ids_and_leave_cache_alone(self):
        table = portfolio.table_rows(self.rows, self.LOOKUPS)
        first = next(r for r in table if r['id'] == 1)
        self.assertEqual((first['country'], first['state']), ('India', 'Maharashtra'))
        self.assertEqual(first['end_date'], '2030-10-31')
        # An id no master knows shows as itself; the source rows keep ids.
        self.assertIn('12', [r['state'] for r in table])
        self.assertEqual(self.rows[0]['country'], '101')

    def test_filter_options_link_states_to_their_country(self):
        lookups = dict(self.LOOKUPS, state_parent={'22': '101', '12': '202'})
        opts = portfolio.filter_options(self.rows, PC.PORTFOLIO_FILTERS,
                                        lookups=lookups)
        self.assertEqual(opts['parents']['state'],
                         {'filter': 'country', 'values': {'22': '101', '12': '202'}})

    def test_filter_options_link_countries_to_their_region(self):
        # India's rows say India, the subsidiary country's say Subsidiaries,
        # so ticking a Region lists only its own countries.
        opts = portfolio.filter_options(self.rows, PC.PORTFOLIO_FILTERS,
                                        lookups=self.LOOKUPS)
        self.assertEqual(opts['parents']['country'],
                         {'filter': 'region',
                          'values': {'101': 'India', '202': 'Subsidiaries'}})

    def test_master_link_wins_over_the_rows(self):
        # State 12's only row is in country 101, but the master says 202.
        lookups = dict(self.LOOKUPS, state_parent={'12': '202'})
        opts = portfolio.filter_options(self.rows, PC.PORTFOLIO_FILTERS,
                                        lookups=lookups)
        self.assertEqual(opts['parents']['state']['values'],
                         {'12': '202', '22': '101'})

    def test_live_columns_are_normalised_fields(self):
        fields = set(rows(raw())[0])
        self.assertEqual([c['key'] for c in PC.LIVE_COLUMNS if c['key'] not in fields], [])


def response(body):
    resp = mock.Mock()
    resp.json.return_value = body
    resp.raise_for_status.return_value = None
    return resp


@override_settings(REAL_ESTATE_API_USERNAME='u', REAL_ESTATE_API_PASSWORD='p',
                   REAL_ESTATE_API_BASE_URL='http://re.test',
                   REAL_ESTATE_API_HOST_HEADER='', REAL_ESTATE_API_TIMEOUT=15,
                   REAL_ESTATE_API_CACHE_SECONDS=300)
class SourceTests(TestCase):
    def setUp(self):
        cache.clear()

    @mock.patch.object(source.requests, 'request')
    def test_fetch_caches_rows_and_sid(self, req):
        req.side_effect = [response({'success': True, 'sid': 'S1'}),
                           response({'success': True, 'data': [raw()]})]
        self.assertEqual(len(source.fetch_rows()), 1)
        self.assertEqual(len(source.fetch_rows()), 1)       # from cache
        self.assertEqual(req.call_count, 2)
        self.assertEqual(req.call_args.kwargs['headers'], {'SID': 'S1'})

    @mock.patch.object(source.requests, 'request')
    def test_invalid_sid_is_renewed_once(self, req):
        cache.set(source.SID_CACHE_KEY, 'OLD', None)
        req.side_effect = [response({'success': False, 'error': 'Invalid SID'}),
                           response({'success': True, 'sid': 'NEW'}),
                           response({'success': True, 'data': [raw()]})]
        self.assertEqual(len(source.fetch_rows()), 1)
        self.assertEqual(cache.get(source.SID_CACHE_KEY), 'NEW')

    @override_settings(REAL_ESTATE_API_HOST_HEADER='localhost:56368')
    @mock.patch.object(source.requests, 'request')
    def test_host_header_override(self, req):
        req.side_effect = [response({'success': True, 'sid': 'S1'}),
                           response({'success': True, 'data': []})]
        source.fetch_rows()
        self.assertEqual(req.call_args.kwargs['headers'],
                         {'SID': 'S1', 'Host': 'localhost:56368'})

    @mock.patch.object(source.requests, 'request',
                       side_effect=requests.ConnectionError())
    def test_unreachable(self, _req):
        with self.assertRaisesMessage(source.PortfolioSourceError, 'not reachable'):
            source.fetch_rows()

    @mock.patch.object(source.requests, 'request')
    def test_lookups(self, req):
        req.side_effect = [
            response({'success': True, 'sid': 'S1'}),
            response({'success': True, 'data': [{'id': 101, 'name': 'India'},
                                                {'id': 82, 'name': 'Germany'}]}),
            response({'success': True, 'data': [
                {'id': 22, 'name': 'Maharashtra', 'countryId': 101}]}),
            # CompaniesHandler.ashx sends the bare list, no success/data.
            response([{'cId': 2, 'companyName': 'Meril Life Sciences Pvt. Ltd.'}]),
        ]
        self.assertEqual(source.fetch_lookups(),
                         {'country': {'101': 'India', '82': 'Germany'},
                          'state': {'22': 'Maharashtra'},
                          'state_parent': {'22': '101'},
                          'division': {'2': 'Meril Life Sciences Pvt. Ltd.'}})

    @mock.patch.object(source.requests, 'request')
    def test_missing_lookup_handler_falls_back_to_ids(self, req):
        not_found = mock.Mock()
        not_found.raise_for_status.side_effect = requests.HTTPError('404')
        req.side_effect = [response({'success': True, 'sid': 'S1'}),
                           not_found, not_found, not_found]
        self.assertEqual(source.fetch_lookups(),
                         {'country': {}, 'state': {}, 'state_parent': {},
                          'division': {}})

    @mock.patch.object(source.requests, 'request')
    def test_failed_lookup_falls_back_to_last_good_names(self, req):
        last = {'country': {'101': 'India'}, 'state': {}, 'division': {}}
        cache.set(source.LAST_LOOKUPS_CACHE_KEY, last, None)
        req.side_effect = requests.ConnectionError('down')
        self.assertEqual(source.fetch_lookups(), last)
        # One connection attempt: the service is then known to be down, and
        # the other masters are not each waited for.
        self.assertEqual(req.call_count, 1)

    @mock.patch.object(source.requests, 'request')
    def test_unreachable_service_fails_fast_until_fresh(self, req):
        req.side_effect = requests.ConnectionError('down')
        for _ in range(3):
            with self.assertRaises(source.PortfolioSourceError):
                source.fetch_rows()
        self.assertEqual(req.call_count, 1)
        with self.assertRaises(source.PortfolioSourceError):
            source.fetch_rows(fresh=True)
        self.assertEqual(req.call_count, 2)

    @override_settings(REAL_ESTATE_API_PASSWORD='')
    def test_missing_credentials(self):
        with self.assertRaisesMessage(source.PortfolioSourceError, 'not configured'):
            source.fetch_rows()


class EndpointTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client.force_login(get_user_model().objects.create_superuser(
            're-admin', 're@example.com', 'x'))
        patcher = mock.patch.object(source, 'fetch_rows', return_value=rows(
            raw(rId=1), raw(rId=2, propertyType='Warehouse')))
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(source, 'fetch_lookups', return_value={
            'country': {'101': 'India'}, 'state': {}})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_page_renders_both_halves(self):
        resp = self.client.get(reverse('real_estate:dashboard'))
        self.assertContains(resp, 'id="gspFilterGrid"')
        self.assertContains(resp, 'id="reExposureBody"')
        self.assertContains(resp, 'gsp_dashboard.js')

    def test_cards_filtered(self):
        resp = self.client.get(reverse('real_estate:portfolio_cards'),
                               {'property_type': 'Office'})
        self.assertEqual(resp.json()['cards']['row_count'], 1)

    def test_panel(self):
        resp = self.client.get(reverse('real_estate:portfolio_panel'),
                               {'dimension': 'property_type', 'limit': '10'})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['group_count'], 2)

    def test_panel_refuses_unknown_dimension(self):
        resp = self.client.get(reverse('real_estate:portfolio_panel'),
                               {'dimension': 'email'})
        self.assertEqual(resp.status_code, 400)

    def test_filters(self):
        resp = self.client.get(reverse('real_estate:portfolio_filters'))
        self.assertEqual(resp.json()['property_type'], ['Office', 'Warehouse'])
        self.assertEqual(resp.json()['labels'], {'country': {'101': 'India'}})

    def test_panel_country_names(self):
        resp = self.client.get(reverse('real_estate:portfolio_panel'),
                               {'dimension': 'country'})
        self.assertEqual(resp.json()['rows'][0]['name'], '101')
        self.assertEqual(resp.json()['rows'][0]['label'], 'India')

    def test_source_error_is_502_with_message(self):
        with mock.patch.object(source, 'fetch_rows',
                               side_effect=source.PortfolioSourceError('down')):
            resp = self.client.get(reverse('real_estate:portfolio_cards'))
        self.assertEqual(resp.status_code, 502)
        self.assertEqual(resp.json()['detail'], 'down')

    def test_requires_login(self):
        self.client.logout()
        resp = self.client.get(reverse('real_estate:portfolio_cards'))
        self.assertNotEqual(resp.status_code, 200)

    def _upload(self, **over):
        fields = dict(country='India', city='Pune', subsidiary='MLS',
                      property_type='Office', landlord_vendor='Uploaded LL',
                      lease_end_date=date(2099, 1, 1), monthly_rent=1000,
                      currency='INR', space_area=50)
        fields.update(over)
        return RealEstateMaster.objects.create(**fields)

    def test_dashboard_merges_uploaded_rows(self):
        self._upload()
        resp = self.client.get(reverse('real_estate:portfolio_cards'))
        self.assertEqual(resp.json()['cards']['row_count'], 3)
        resp = self.client.get(reverse('real_estate:portfolio_cards'),
                               {'source': 'uploaded'})
        self.assertEqual(resp.json()['cards']['row_count'], 1)
        resp = self.client.get(reverse('real_estate:portfolio_cards'),
                               {'source': 'live'})
        self.assertEqual(resp.json()['cards']['row_count'], 2)

    def test_uploaded_country_joins_the_register_country(self):
        self._upload()
        resp = self.client.get(reverse('real_estate:portfolio_panel'),
                               {'dimension': 'country'})
        groups = resp.json()['rows']
        self.assertEqual([(g['name'], g['rows']) for g in groups], [('101', 3)])

    def test_dashboard_has_source_switch(self):
        resp = self.client.get(reverse('real_estate:dashboard'))
        for choice in ('all', 'live', 'uploaded'):
            self.assertContains(resp, 'data-source="{}"'.format(choice))
        self.assertContains(resp, 're_source.js')

    def test_filter_options_cover_every_source(self):
        self._upload(property_type='Own WH')
        resp = self.client.get(reverse('real_estate:portfolio_filters'),
                               {'source': 'live'})
        self.assertIn('Own WH', resp.json()['property_type'])

    def test_uploaded_works_with_the_register_down(self):
        self._upload(currency='EUR', monthly_rent=10)
        cache.set(portfolio_local.RATES_CACHE_KEY, {'EUR': 90.0, 'INR': 1.0}, None)
        with mock.patch.object(source, 'fetch_rows',
                               side_effect=source.PortfolioSourceError('down')):
            resp = self.client.get(reverse('real_estate:portfolio_cards'),
                                   {'source': 'uploaded'})
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.json()['cards']['row_count'], 1)
            self.assertEqual(resp.json()['cards']['extra']['rent'], '900.00')
            resp = self.client.get(reverse('real_estate:portfolio_cards'))
            self.assertEqual(resp.status_code, 502)

    def test_live_tab_excludes_uploaded_rows(self):
        self._upload()
        self.assertEqual(self.client.get(reverse('real_estate:master_live')).json()['count'], 2)

    def test_uploaded_rent_converted_at_register_rate(self):
        live = rows(raw(currency='EUR', rent='9000', rentInLocalCurrency='100'))
        rates = portfolio_local.inr_rates(live)
        self.assertEqual(rates, {'EUR': 90.0, 'INR': 1.0})
        self._upload(currency='EUR', monthly_rent=10)
        self._upload(currency='USD', monthly_rent=10)
        got = {r['currency']: r['rent'] for r in portfolio_local.rows(rates=rates)}
        # No register rate for USD: left out of the INR totals, not guessed.
        self.assertEqual(got, {'EUR': 900.0, 'USD': 0.0})

    def test_state_names_come_from_state_master(self):
        self.assertEqual(source.LOOKUP_HANDLERS['state'][0], 'StateMaster1Handler.ashx')

    def test_master_page_has_live_and_uploaded_tabs(self):
        resp = self.client.get(reverse('real_estate:master'))
        self.assertContains(resp, 'id="rePaneLive"')
        self.assertContains(resp, 'id="rePaneUploaded"')
        self.assertContains(resp, 're_live.js')
        self.assertContains(resp, 'id="re-live-columns"')

    def test_master_live_returns_named_rows(self):
        resp = self.client.get(reverse('real_estate:master_live'))
        body = resp.json()
        self.assertEqual(body['count'], 2)
        self.assertEqual(body['data'][0]['country'], 'India')
        self.assertEqual(body['data'][0]['start_date'], '2025-11-01')

    def test_master_live_source_error_is_502(self):
        with mock.patch.object(source, 'fetch_rows',
                               side_effect=source.PortfolioSourceError('down')):
            resp = self.client.get(reverse('real_estate:master_live'))
        self.assertEqual(resp.status_code, 502)
        self.assertEqual(resp.json()['detail'], 'down')

    def test_master_live_export_is_xlsx(self):
        resp = self.client.get(reverse('real_estate:master_live_export'))
        self.assertEqual(resp.status_code, 200)
        self.assertIn('real_estate_live_', resp['Content-Disposition'])
        # A streamed FileResponse: getvalue() joins its chunks.
        self.assertTrue(resp.getvalue().startswith(b'PK'))

    def _sheet(self, url, params=None):
        """The exported workbook's header and data rows."""
        resp = self.client.get(reverse(url), params or {})
        self.assertEqual(resp.status_code, 200)
        ws = load_workbook(BytesIO(resp.getvalue())).active
        head, *body = [r for r in ws.iter_rows(values_only=True) if any(r)]
        return head, [dict(zip(head, r)) for r in body]

    def test_live_export_without_filters_holds_whole_register(self):
        _head, body = self._sheet('real_estate:master_live_export')
        self.assertEqual(len(body), 2)

    def test_live_export_follows_ticked_filters_search_and_sort(self):
        _head, body = self._sheet('real_estate:master_live_export',
                                  {'f_property_type': 'Warehouse'})
        self.assertEqual([r['Property Type'] for r in body], ['Warehouse'])

        _head, body = self._sheet('real_estate:master_live_export',
                                  {'search': 'warehouse'})
        self.assertEqual(len(body), 1)

        _head, body = self._sheet('real_estate:master_live_export',
                                  {'sort': 'property_type', 'dir': 'desc'})
        self.assertEqual([r['Property Type'] for r in body], ['Warehouse', 'Office'])

    def test_uploaded_export_follows_filters_or_holds_everything(self):
        self._upload(country='India')
        self._upload(country='Spain', property_type='Warehouse')
        _head, body = self._sheet('real_estate:master_export')
        self.assertEqual(len(body), 2)

        _head, body = self._sheet('real_estate:master_export', {'country': 'Spain'})
        self.assertEqual([r['Country'] for r in body], ['Spain'])

        _head, body = self._sheet('real_estate:master_export', {'search': 'india'})
        self.assertEqual([r['Country'] for r in body], ['India'])

    def test_both_exports_offered_on_either_tab(self):
        html = self.client.get(reverse('real_estate:master')).content.decode()
        for button in ('id="reLiveExport"', 'id="reExport"'):
            tag = html[html.index(button):].split('>', 1)[0]
            self.assertNotIn('hidden', tag)
            self.assertNotIn('data-pane-action', tag)


class LiveFilterTests(TestCase):
    COLS = [{'key': 'code', 'type': 'text', 'filter': True},
            {'key': 'rent', 'type': 'money'}]
    ROWS = [{'code': 'A10', 'rent': 5.0}, {'code': 'A2', 'rent': 30.0},
            {'code': 'B1', 'rent': None}]

    def _codes(self, **kw):
        return [r['code'] for r in portfolio.filter_table_rows(self.ROWS, self.COLS, **kw)]

    def test_nothing_set_keeps_every_row_in_order(self):
        self.assertEqual(self._codes(), ['A10', 'A2', 'B1'])

    def test_text_sorts_digits_as_numbers_and_money_as_numbers(self):
        self.assertEqual(self._codes(sort='code'), ['A2', 'A10', 'B1'])
        self.assertEqual(self._codes(sort='rent', direction='desc'), ['A2', 'A10', 'B1'])

    def test_search_matches_whole_floats_as_the_page_shows_them(self):
        self.assertEqual(self._codes(search='30'), ['A2'])
        self.assertEqual(self._codes(search='30.0'), [])

    def test_filter_keeps_ticked_values_and_empty_list_is_no_filter(self):
        self.assertEqual(self._codes(filters={'code': ['B1', 'A2']}), ['A2', 'B1'])
        self.assertEqual(self._codes(filters={'code': []}), ['A10', 'A2', 'B1'])
