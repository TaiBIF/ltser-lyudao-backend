from unittest.mock import Mock, patch
import json
from pathlib import Path

import requests
from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIRequestFactory

from .buoy_realtime_views import BuoyRealtimeSitesAPIView, GetBuoyRealtimeDataAPIView
from .utils.wqdata_api import (
    QUERY_PARAMS, NORTH_PARAMETER_NAMES, SOUTH_PARAMETER_NAMES, WQDataError, resolve_buoy_location, get_latest_device_data,
    transform_device_data, calcaulate_current_speed_and_direction,
)


def reading(name='Air Temperature', value='24.5', unit='C'):
    return {'id': 900001, 'name': name, 'value': value, 'unit': unit,
            'timestamp': '2026-12-15 05:05:17'}


@override_settings(WQDATA_API_KEY='test-only')
class BuoyRealtimeTests(SimpleTestCase):
    def request(self, station):
        return GetBuoyRealtimeDataAPIView.as_view()(
            APIRequestFactory().get('/api/data/buoy-realtime/', {'locationID': station}))

    @patch('api.buoy_realtime_views.get_latest_device_data', return_value=[reading()])
    def test_new_device_ids_and_both_site_code_aliases(self, fetch):
        for alias, location, device in [('A6S01', 'GG', 5378), ('A6S02', 'GW', 5084),
                                        ('GG', 'GG', 5378), ('GW', 'GW', 5084)]:
            with self.subTest(alias=alias):
                response = self.request(alias)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data['locationID'], location)
                self.assertEqual(response.data['device_id'], device)
                fetch.assert_called_with(device, 'test-only', QUERY_PARAMS[location]['params'])

    def test_sites_have_confirmed_names_and_do_not_require_historical_rows(self):
        response = BuoyRealtimeSitesAPIView.as_view()(APIRequestFactory().get('/sites'))
        self.assertEqual([(s['id'], s['title'], s['device_id']) for s in response.data['sites']],
                         [('GG', 'A6S01 北側公館浮標', 5378), ('GW', 'A6S02 南側龜灣浮標', 5084)])

    @patch('api.buoy_realtime_views.get_latest_device_data')
    def test_unknown_or_missing_station_returns_400(self, fetch):
        self.assertEqual(self.request('').status_code, 400)
        self.assertEqual(self.request('A6S03').status_code, 400)
        fetch.assert_not_called()
        self.assertEqual(resolve_buoy_location(' a6s02 '), 'GW')

    @override_settings(WQDATA_API_KEY='')
    @patch('api.utils.wqdata_api.requests.get')
    def test_missing_key_returns_503_instead_of_parser_500(self, get):
        response = self.request('A6S01')
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.data['error'], 'not_configured')
        self.assertEqual(response.data['all_records'], {})
        get.assert_not_called()

    @patch('api.utils.wqdata_api.requests.get')
    def test_confirmed_north_parameter_ids_are_requested(self, get):
        get.return_value = Mock(status_code=200)
        get.return_value.json.return_value = {'data': [reading()]}
        response = self.request('A6S01')
        self.assertEqual(response.status_code, 200)
        self.assertIn('/devices/5378/parameters/data/latest', get.call_args.args[0])
        self.assertEqual(get.call_args.kwargs['params'], {
            'apiKey': 'test-only', 'parameterIds': ','.join(NORTH_PARAMETER_NAMES)})
        self.assertEqual(get.call_args.kwargs['timeout'], (5, 20))
        self.assertEqual(response.data['all_records']['Air Temperature']['value'], '24.5')

    @patch('api.utils.wqdata_api.requests.get')
    def test_upstream_auth_failure_is_sanitized(self, get):
        for status in (401, 403):
            get.return_value = Mock(status_code=status)
            response = self.request('A6S01')
            self.assertEqual(response.status_code, 502)
            self.assertEqual(response.data['error'], 'upstream_unauthorized')
            self.assertNotIn('test-only', str(response.data))

    @patch('api.utils.wqdata_api.requests.get', side_effect=requests.Timeout('private URL'))
    def test_timeout_returns_504(self, get):
        self.assertEqual(self.request('GG').status_code, 504)

    @patch('api.utils.wqdata_api.requests.get')
    def test_malformed_response_returns_502(self, get):
        get.return_value = Mock(status_code=200)
        get.return_value.json.return_value = {'data': {'error': 'not a list'}}
        response = self.request('GG')
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.data['error'], 'invalid_response')

    @patch('api.buoy_realtime_views.get_latest_device_data', return_value=[])
    def test_empty_data_is_a_completed_empty_response(self, fetch):
        response = self.request('GG')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['totalRecords'], 0)
        self.assertEqual(response.data['all_records'], {})

    def test_site_prefix_case_spacing_and_new_parameter_ids(self):
        result = transform_device_data([reading('a6s02 -  AIR  TEMPERATURE')])
        self.assertIn('Air Temperature', result)
        self.assertEqual(result['Air Temperature']['timestamp'], '2026-12-15 13:05:17')

    def test_bad_sensor_values_do_not_become_physical_measurements(self):
        for value in ('-100000', None, 'nan', 'invalid', float('inf')):
            result = transform_device_data([reading('Corrected Wind Direction', value)])
            self.assertIsNone(result['Corrected Wind Direction']['value'])
            self.assertNotIn('direction', result['Corrected Wind Direction'])

    def test_zero_is_preserved(self):
        result = transform_device_data([reading('Corrected Wind Speed', '0')])
        self.assertEqual(result['Corrected Wind Speed']['value'], '0')
        self.assertEqual(result['Beaufort Scale']['value'], '0')

    def test_invalid_list_cannot_be_silently_parsed_as_error_rows(self):
        with self.assertRaises(WQDataError):
            transform_device_data({'error': 'upstream failed'})

    def test_current_velocity_units_and_missing_components(self):
        for unit, east, north in [('mm/s', '300', '400'), ('m/s', '.3', '.4')]:
            rows = [reading('Vel.E (Cell 1)', east, unit), reading('Vel.N (Cell 1)', north, unit)]
            result = calcaulate_current_speed_and_direction(transform_device_data(rows))
            self.assertEqual(result['2.8']['speed'], .5)
        self.assertNotIn('2.8', calcaulate_current_speed_and_direction(
            transform_device_data([reading('Vel.E (Cell 1)', '300', 'mm/s')])))

    @patch('api.buoy_realtime_views.get_latest_device_data')
    def test_bad_current_pairs_do_not_crash_or_count_as_valid_layers(self, fetch):
        fetch.return_value = [reading('Vel.E (Cell 1)', '-100000', 'mm/s'),
                              reading('Vel.N (Cell 1)', '400', 'mm/s')]
        response = self.request('GG')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['records'], [])
        self.assertEqual(response.data['totalRecords'], 0)


    def test_south_parameter_ids_match_supplied_metadata_including_all_ten_current_pairs(self):
        supplied = json.loads((Path(__file__).parent / 'test_data/buoy_a6s02_parameters.json').read_text())
        metadata = {str(row['id']): row for row in supplied['parameters']}
        selected = QUERY_PARAMS['GW']['params']['parameterIds'].split(',')
        self.assertEqual(len(selected), 31)
        self.assertEqual(len(set(selected)), 31)
        for parameter_id in selected:
            self.assertEqual(SOUTH_PARAMETER_NAMES[parameter_id], metadata[parameter_id]['name'])
        self.assertIn('134844', selected)
        for cell in range(1, 11):
            self.assertIn(f'Vel.E (Cell {cell})', SOUTH_PARAMETER_NAMES.values())
            self.assertIn(f'Vel.N (Cell {cell})', SOUTH_PARAMETER_NAMES.values())

    def test_south_cards_use_confirmed_ids_even_when_display_names_change(self):
        renamed = {**reading('renamed sensor field'), 'id': 134821}
        data = transform_device_data([renamed], SOUTH_PARAMETER_NAMES)
        self.assertEqual(data['Air Temperature']['value'], '24.5')
        self.assertNotIn('renamed sensor field', data)


    @patch('api.buoy_realtime_views.get_latest_device_data', return_value=[])
    def test_registered_realtime_route_accepts_new_site_code(self, fetch):
        response = self.client.get('/api/data/buoy-realtime/', {'locationID': 'A6S02'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['device_id'], 5084)

    def test_registered_site_list_route_does_not_query_historical_database(self):
        response = self.client.get('/api/data/buoy-realtime/sites/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['sites'][0]['site_code'], 'A6S01')


    def test_north_parameter_ids_match_supplied_metadata_including_all_current_pairs(self):
        supplied = json.loads((Path(__file__).parent / 'test_data/buoy_a6s01_parameters.json').read_text())
        metadata = {str(row['id']): row for row in supplied['parameters']}
        selected = QUERY_PARAMS['GG']['params']['parameterIds'].split(',')
        self.assertEqual(len(selected), 31)
        self.assertEqual(len(set(selected)), 31)
        for parameter_id in selected:
            self.assertEqual(NORTH_PARAMETER_NAMES[parameter_id], metadata[parameter_id]['name'])
            self.assertFalse(metadata[parameter_id]['isCalculated'])
        self.assertIn('141909', selected)
        for cell in range(1, 11):
            self.assertIn(f'Vel.E (Cell {cell})', NORTH_PARAMETER_NAMES.values())
            self.assertIn(f'Vel.N (Cell {cell})', NORTH_PARAMETER_NAMES.values())
        self.assertTrue(set(selected).isdisjoint(SOUTH_PARAMETER_NAMES))

    @patch('api.buoy_realtime_views.get_latest_device_data')
    def test_north_route_maps_new_ids_even_after_display_name_changes(self, fetch):
        fetch.return_value = [{**reading('renamed north temperature'), 'id': 141886}]
        response = self.request('A6S01')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['device_id'], 5378)
        self.assertEqual(response.data['all_records']['Air Temperature']['value'], '24.5')
        self.assertNotIn('renamed north temperature', response.data['all_records'])
