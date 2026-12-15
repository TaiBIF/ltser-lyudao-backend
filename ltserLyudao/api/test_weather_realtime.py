import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import requests
from django.core.cache import cache
from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIRequestFactory

from .utils.licor_api import LicorError, fetch_latest, normalize_readings
from .weather_realtime_views import WeatherRealtimeAPIView, with_freshness

NOW = datetime(2026, 12, 11, 2, tzinfo=timezone.utc)
START = NOW - timedelta(hours=2)
SAMPLE = json.loads((Path(__file__).parent / 'test_data/licor_weather.json').read_text())


def response(payload):
    result = Mock()
    result.json.return_value = payload
    return result


@override_settings(LICOR_API_TOKEN='test-only-token')
class LicorDataTests(SimpleTestCase):
    def test_sample_latest_nine_weather_fields_and_units(self):
        data = normalize_readings(list(reversed(SAMPLE['data'])), '22545217', START, NOW)
        readings = {row['key']: row for row in data}
        self.assertEqual(len(readings), 9)
        self.assertAlmostEqual(readings['airTemperature']['value'], 24.357045404805717)
        self.assertEqual(readings['precipitation']['value'], 0)
        self.assertEqual(readings['pressure']['unit'], 'hPa')
        self.assertEqual(readings['PAR']['unit'], 'uE')
        self.assertEqual({r['observed_at'] for r in data}, {'2026-12-11T02:00:00+00:00'})
        self.assertEqual(normalize_readings(SAMPLE['data'], '22545218', START, NOW), [])

    def test_sensor_identity_is_preserved_and_bad_or_aggregated_data_is_ignored(self):
        latest = deepcopy(next(r for r in SAMPLE['data'] if r['sensor_measurement_type'] == 'Temperature'))
        other = {**latest, 'sensor_sn': 'another-sensor', 'value': 20}
        invalid = [
            {**latest, 'timestamp': 'invalid'}, {**latest, 'value': None},
            {**latest, 'value': float('nan')}, {**latest, 'value': True},
            {**latest, 'data_type': 'MAX', 'value': 99},
            {**latest, 'timestamp': '2026-12-12 02:00:00Z'},
        ]
        result = normalize_readings([latest, other, *invalid], '22545217', START, NOW)
        self.assertEqual(len(result), 2)
        self.assertEqual({r['sensor_sn'] for r in result}, {latest['sensor_sn'], 'another-sensor'})

    @patch('api.utils.licor_api.requests.get')
    def test_request_uses_notebook_utc_window_and_server_token(self, get):
        get.return_value = response(SAMPLE)
        data = fetch_latest('22545217', NOW)
        params = get.call_args.kwargs
        self.assertEqual(params['params'], {'loggers': '22545217',
            'start_date_time': '2026-12-11 00:00:00', 'end_date_time': '2026-12-11 02:00:00'})
        self.assertEqual(params['headers']['Authorization'], 'Bearer test-only-token')
        self.assertLessEqual(params['timeout'], 60)
        self.assertEqual(data['refresh_status'], 'ok')
        self.assertNotIn('test-only-token', json.dumps(data))

    @patch('api.utils.licor_api.requests.get')
    def test_truncated_response_is_split_before_latest_readings_are_returned(self, get):
        get.side_effect = [response({'max_results': True, 'data': []}), response(SAMPLE),
                           response({'max_results': False, 'data': []})]
        self.assertEqual(len(fetch_latest('22545217', NOW)['measurements']), 9)
        self.assertEqual(get.call_count, 3)
        self.assertEqual(get.call_args_list[1].kwargs['params']['start_date_time'], '2026-12-11 01:00:00')

    @patch('api.utils.licor_api.requests.get')
    def test_persistently_truncated_data_fails_without_claiming_it_is_latest(self, get):
        get.return_value = response({'max_results': True, 'data': []})
        with self.assertRaises(LicorError) as error:
            fetch_latest('22545217', NOW)
        self.assertEqual(error.exception.code, 'incomplete')
        self.assertLessEqual(get.call_count, 8)

    @patch('api.utils.licor_api.requests.get')
    def test_upstream_errors_and_bad_json_are_sanitized(self, get):
        for failure in [requests.Timeout('private details'), ValueError('private response')]:
            get.side_effect = failure
            with self.assertRaises(LicorError) as error:
                fetch_latest('22545217', NOW)
            self.assertEqual(str(error.exception), 'unavailable')

    @override_settings(LICOR_API_TOKEN='')
    @patch('api.utils.licor_api.requests.get')
    def test_missing_token_does_not_send_a_request(self, get):
        with self.assertRaises(LicorError) as error:
            fetch_latest('22545217', NOW)
        self.assertEqual(error.exception.code, 'not_configured')
        get.assert_not_called()


@override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
class WeatherRealtimeAPITests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.request = APIRequestFactory()
        self.payload = {
            'station': {'id': '22545217', 'name': '北側氣象站', 'name_en': 'North weather station'},
            'fetched_at': NOW.isoformat(), 'measurements': normalize_readings(SAMPLE['data'], '22545217', START, NOW),
            'refresh_status': 'ok',
        }

    def get(self, station='22545217'):
        return WeatherRealtimeAPIView.as_view()(self.request.get('/api/data/weather-realtime/', {'station': station}))

    @patch('api.weather_realtime_views.fetch_latest')
    def test_requests_share_cache_and_other_station_does_not_reuse_it(self, fetch):
        fetch.return_value = self.payload
        self.assertEqual(self.get().status_code, 200)
        self.assertEqual(self.get().status_code, 200)
        self.assertEqual(fetch.call_count, 1)
        self.get('22545218')
        self.assertEqual(fetch.call_count, 2)

    @patch('api.weather_realtime_views.fetch_latest')
    def test_invalid_station_is_rejected_before_query(self, fetch):
        self.assertEqual(self.get('not-a-station').status_code, 400)
        fetch.assert_not_called()

    @patch('api.weather_realtime_views.fetch_latest', side_effect=LicorError('unavailable'))
    def test_query_failure_keeps_last_success_and_original_observation_time(self, fetch):
        cache.set('licor:weather:v1:22545217:last_success', self.payload)
        data = self.get().data
        self.assertEqual(data['refresh_status'], 'unavailable')
        self.assertEqual(data['observed_at'], NOW.isoformat())
        self.assertEqual(len(data['measurements']), 9)

    @patch('api.weather_realtime_views.fetch_latest', side_effect=LicorError('not_configured'))
    def test_missing_configuration_returns_safe_error_without_fake_values(self, fetch):
        result = self.get()
        self.assertEqual(result.status_code, 503)
        self.assertEqual(result.data, {'error': 'not_configured'})

    @patch('api.weather_realtime_views.fetch_latest')
    def test_empty_window_is_explicit_and_cached(self, fetch):
        fetch.return_value = {**self.payload, 'measurements': [], 'refresh_status': 'no_data'}
        data = self.get().data
        self.assertEqual(data['measurements'], [])
        self.assertIsNone(data['observed_at'])
        self.get()
        self.assertEqual(fetch.call_count, 1)

    def test_freshness_is_recalculated_without_mutating_cached_readings(self):
        fresh = with_freshness(self.payload, NOW + timedelta(minutes=30))
        delayed = with_freshness(self.payload, NOW + timedelta(minutes=61))
        self.assertEqual({r['status'] for r in fresh['measurements']}, {'fresh'})
        self.assertEqual({r['status'] for r in delayed['measurements']}, {'delayed'})
        self.assertNotIn('status', self.payload['measurements'][0])

    @patch('api.weather_realtime_views.fetch_latest')
    def test_concurrent_refresh_uses_last_success_without_another_upstream_call(self, fetch):
        key = 'licor:weather:v1:22545217'
        cache.set(f'{key}:refreshing', True)
        cache.set(f'{key}:last_success', self.payload)
        self.assertEqual(self.get().data['refresh_status'], 'updating')
        fetch.assert_not_called()
