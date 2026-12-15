"""LI-COR latest readings, using the notebook's two-hour UTC query window."""
import math
import time
from datetime import datetime, timedelta, timezone

import requests
from django.conf import settings

URL = "https://api.licor.cloud/v1/data"
LOOKBACK_HOURS = 2
EXPECTED_UPLOAD_MINUTES = 30
STATIONS = {
    "22545218": {"name": "南側氣象站", "name_en": "South weather station"},
    "22545217": {"name": "北側氣象站", "name_en": "North weather station"},
}
MEASUREMENTS = {
    "Temperature": "airTemperature",
    "RH": "RH",
    "Pressure": "pressure",
    "Wind Speed": "windSpeed",
    "Gust Speed": "gustSpeed",
    "Wind Direction": "windDirection",
    "Rain": "precipitation",
    "Solar Radiation": "solarRadiation",
    "PAR": "PAR",
}


class LicorError(Exception):
    def __init__(self, code="unavailable"):
        self.code = code
        super().__init__(code)


def parse_timestamp(value):
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        # LI-COR's query and timestamp conventions are UTC.
        return result.replace(tzinfo=timezone.utc) if result.tzinfo is None else result.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


def normalize_readings(rows, station, start, end):
    latest = {}
    for row in rows:
        if not isinstance(row, dict) or str(row.get("logger_sn")) != station:
            continue
        kind = row.get("sensor_measurement_type")
        # Do not replace current observations with min/max/average aggregates.
        if kind not in MEASUREMENTS or row.get("data_type") != "CURRENT":
            continue
        observed = parse_timestamp(row.get("timestamp"))
        value = row.get("value")
        if observed is None or observed < start or observed > end:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            continue
        channel = (str(row.get("sensor_sn", "")), str(row.get("data_type_id", "")),
                   row.get("data_type"), kind, row.get("unit"))
        if channel in latest and latest[channel][0] >= observed:
            continue
        unit = row.get("unit") or ""
        if kind == "Pressure" and unit.lower() in {"mbar", "hpa"}:
            unit = "hPa"  # 1 mbar = 1 hPa, no numerical conversion.
        latest[channel] = (observed, {
            "key": MEASUREMENTS[kind], "sensor_sn": channel[0],
            "data_type_id": channel[1], "value": value, "unit": unit,
            "observed_at": observed.isoformat(),
        })
    return [reading for _, reading in sorted(latest.values(), key=lambda item: (
        item[1]["key"], item[1]["sensor_sn"], item[1]["data_type_id"]
    ))]


def fetch_latest(station, now):
    token = getattr(settings, "LICOR_API_TOKEN", "").strip()
    if not token:
        raise LicorError("not_configured")
    start = now - timedelta(hours=LOOKBACK_HOURS)
    # Split capped responses, with a bounded request count and shared time budget.
    deadline = time.monotonic() + 60
    remaining_calls = 8

    def query(window_start, window_end):
        nonlocal remaining_calls
        remaining = deadline - time.monotonic()
        if remaining_calls <= 0 or remaining <= 0:
            raise LicorError("incomplete")
        remaining_calls -= 1
        try:
            response = requests.get(URL, params={
                "loggers": station,
                "start_date_time": window_start.strftime("%Y-%m-%d %H:%M:%S"),
                "end_date_time": window_end.strftime("%Y-%m-%d %H:%M:%S"),
            }, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                timeout=min(60, remaining))
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError) as exc:
            # Never include the token or upstream response body in a public error.
            raise LicorError("unavailable") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise LicorError("invalid_response")
        if payload.get("max_results"):
            if window_end - window_start <= timedelta(minutes=5):
                raise LicorError("incomplete")
            midpoint = window_start + (window_end - window_start) / 2
            midpoint = midpoint.replace(microsecond=0)
            return query(midpoint, window_end) + query(window_start, midpoint)
        return payload["data"]

    rows = query(start, now)
    readings = normalize_readings(rows, station, start, now)
    return {
        "station": {"id": station, **STATIONS[station]},
        "query_start": start.isoformat(), "query_end": now.isoformat(),
        "fetched_at": now.isoformat(), "measurements": readings,
        "refresh_status": "ok" if readings else "no_data",
    }
