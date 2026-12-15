from django.conf import settings
import requests
from datetime import datetime
import pytz
import math
import re

# API 認證資訊
API_CONFIG = {
    "APIKey": getattr(settings, "WQDATA_API_KEY", None),
}

# Confirmed A6S02 parameter IDs; stable names keep cards working after renames.
SOUTH_PARAMETER_NAMES = {
    '134821': 'Air Temperature',
    '134820': 'Corrected Wind Speed',
    '134819': 'Corrected Wind Direction',
    '134844': 'Precipitation Total',
    '134823': 'Barometric Pressure',
    '134822': 'Relative Humidity',
    '134729': 'EXO Temperature',
    '134736': 'ODO',
    '134733': 'pH',
    '134731': 'Sp Cond',
    '134732': 'Salinity',
    '134749': 'Vel.E (Cell 1)',
    '134750': 'Vel.N (Cell 1)',
    '134755': 'Vel.E (Cell 2)',
    '134756': 'Vel.N (Cell 2)',
    '134761': 'Vel.E (Cell 3)',
    '134762': 'Vel.N (Cell 3)',
    '134767': 'Vel.E (Cell 4)',
    '134768': 'Vel.N (Cell 4)',
    '134773': 'Vel.E (Cell 5)',
    '134774': 'Vel.N (Cell 5)',
    '134779': 'Vel.E (Cell 6)',
    '134780': 'Vel.N (Cell 6)',
    '134785': 'Vel.E (Cell 7)',
    '134786': 'Vel.N (Cell 7)',
    '134791': 'Vel.E (Cell 8)',
    '134792': 'Vel.N (Cell 8)',
    '134797': 'Vel.E (Cell 9)',
    '134798': 'Vel.N (Cell 9)',
    '134803': 'Vel.E (Cell 10)',
    '134804': 'Vel.N (Cell 10)',
}

# Confirmed A6S01 parameter IDs from the supplied 5378 metadata.
NORTH_PARAMETER_NAMES = {
    '141886': 'Air Temperature',
    '141885': 'Corrected Wind Speed',
    '141884': 'Corrected Wind Direction',
    '141909': 'Precipitation Total',
    '141888': 'Barometric Pressure',
    '141887': 'Relative Humidity',
    '141794': 'EXO Temperature',
    '141801': 'ODO',
    '141798': 'pH',
    '141796': 'Sp Cond',
    '141797': 'Salinity',
    '141814': 'Vel.E (Cell 1)',
    '141815': 'Vel.N (Cell 1)',
    '141820': 'Vel.E (Cell 2)',
    '141821': 'Vel.N (Cell 2)',
    '141826': 'Vel.E (Cell 3)',
    '141827': 'Vel.N (Cell 3)',
    '141832': 'Vel.E (Cell 4)',
    '141833': 'Vel.N (Cell 4)',
    '141838': 'Vel.E (Cell 5)',
    '141839': 'Vel.N (Cell 5)',
    '141844': 'Vel.E (Cell 6)',
    '141845': 'Vel.N (Cell 6)',
    '141850': 'Vel.E (Cell 7)',
    '141851': 'Vel.N (Cell 7)',
    '141856': 'Vel.E (Cell 8)',
    '141857': 'Vel.N (Cell 8)',
    '141862': 'Vel.E (Cell 9)',
    '141863': 'Vel.N (Cell 9)',
    '141868': 'Vel.E (Cell 10)',
    '141869': 'Vel.N (Cell 10)',
}

PARAMETER_NAMES_BY_LOCATION = {"GG": NORTH_PARAMETER_NAMES, "GW": SOUTH_PARAMETER_NAMES}

QUERY_PARAMS = {
    "GG": {"site": 5378, "params": {"parameterIds": ",".join(NORTH_PARAMETER_NAMES)}},
    "GW": {"site": 5084, "params": {"parameterIds": ",".join(SOUTH_PARAMETER_NAMES)}},
}

# Keep historical database location IDs; accept the current site codes too.
BUOY_STATIONS = {
    "GG": {"site_code": "A6S01", "name_zh": "北側公館浮標", "name_en": "North Gongguan buoy"},
    "GW": {"site_code": "A6S02", "name_zh": "南側龜灣浮標", "name_en": "South Gueiwan buoy"},
}


def resolve_buoy_location(location):
    candidate = str(location or "").strip().upper()
    if candidate in BUOY_STATIONS:
        return candidate
    return next((key for key, station in BUOY_STATIONS.items()
                 if station["site_code"] == candidate), None)


class WQDataError(Exception):
    def __init__(self, code, http_status=502):
        self.code = code
        self.http_status = http_status
        super().__init__(code)


WIND_DIRECTIONS_16 = [
    ("北", "N"),
    ("北北東", "NNE"),
    ("東北", "NE"),
    ("東北東", "ENE"),
    ("東", "E"),
    ("東南東", "ESE"),
    ("東南", "SE"),
    ("南南東", "SSE"),
    ("南", "S"),
    ("南南西", "SSW"),
    ("西南", "SW"),
    ("西南西", "WSW"),
    ("西", "W"),
    ("西北西", "WNW"),
    ("西北", "NW"),
    ("北北西", "NNW"),
]

LAYER_MAP = {
    1: "2.8",
    2: "7.8",
    3: "12.8",
    4: "17.8",
    5: "22.8",
    6: "27.8",
    7: "32.8",
    8: "37.8",
    9: "42.8",
    10: "47.8",
}


def get_latest_device_data(device_id, api_key, query_params=None):
    """Fetch latest parameters without exposing credentials in errors."""
    if not api_key or not str(api_key).strip():
        raise WQDataError("not_configured", 503)
    url = f"https://www.wqdatalive.com/api/v1/devices/{device_id}/parameters/data/latest"
    params = {"apiKey": api_key, **(query_params or {})}
    try:
        response = requests.get(url, params=params, timeout=(5, 20))
        if response.status_code in (401, 403):
            raise WQDataError("upstream_unauthorized")
        response.raise_for_status()
        payload = response.json()
    except requests.Timeout as exc:
        raise WQDataError("upstream_timeout", 504) from exc
    except (requests.RequestException, ValueError) as exc:
        raise WQDataError("upstream_unavailable") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise WQDataError("invalid_response")
    return payload["data"]


def degrees_to_16_wind_direction_label(degrees):
    index = int((float(degrees) + 11.25) % 360 // 22.5)
    zh_TW, en = WIND_DIRECTIONS_16[index]
    return f"{zh_TW}（{en}）"


def calculate_beaufort_scale(v_ms):
    """用風速計算蒲福風級"""
    try:
        v = float(v_ms)
        if not math.isfinite(v) or v < 0:
            return None
        return str(int(round((v / 0.836) ** (2 / 3))))
    except (TypeError, ValueError):
        return None


CARD_NAMES = [
    "Air Temperature", "Corrected Wind Speed", "Corrected Wind Direction",
    "Precipitation Total", "Barometric Pressure", "Relative Humidity",
    "EXO Temperature", "ODO", "pH", "Sp Cond", "Salinity",
]
CANONICAL_NAMES = {name.casefold(): name for name in CARD_NAMES + [
    f"Vel.{direction} (Cell {cell})" for direction in ("E", "N") for cell in range(1, 11)
]}


def transform_device_data(data_list, parameter_names=None):
    """Normalize site-name prefixes while preserving existing card field names."""
    if not isinstance(data_list, list):
        raise WQDataError("invalid_response")
    result = {}
    for item in data_list:
        if not isinstance(item, dict):
            continue
        name = (parameter_names or {}).get(str(item.get("id")), item.get("name"))
        if not isinstance(name, str):
            continue
        name = re.sub(r"^A6S0[12][\s:_-]+", "", name.strip(), flags=re.I)
        name = re.sub(r"\s+", " ", name)
        name = CANONICAL_NAMES.get(name.casefold(), name)
        if not name:
            continue
        value = item.get("value")
        try:
            number = float(value)
            if isinstance(value, bool) or not math.isfinite(number) or number == -100000:
                value = None
        except (ValueError, TypeError):
            value = None
        timestamp_local = None
        try:
            observed = datetime.fromisoformat(str(item.get("timestamp")).replace("Z", "+00:00"))
            if observed.tzinfo is None:
                observed = pytz.utc.localize(observed)
            timestamp_local = observed.astimezone(pytz.timezone("Asia/Taipei")).strftime("%Y-%m-%d %H:%M:%S")
        except (ValueError, TypeError):
            pass
        entry = {"timestamp": timestamp_local, "value": value, "unit": item.get("unit", "")}
        if name == "Corrected Wind Direction" and value is not None:
            entry["direction"] = degrees_to_16_wind_direction_label(value)
        if name == "Corrected Wind Speed":
            result["Beaufort Scale"] = {
                "timestamp": timestamp_local, "value": calculate_beaufort_scale(value)}
        result[name] = entry
    return result


def calcaulate_current_speed_and_direction(data_dict):
    """Calculate only valid E/N pairs; honor supplied velocity units."""
    for cell, layer in LAYER_MAP.items():
        east = data_dict.get(f"Vel.E (Cell {cell})")
        north = data_dict.get(f"Vel.N (Cell {cell})")
        if not east or not north:
            continue
        try:
            def velocity(reading):
                value = float(reading["value"])
                if not math.isfinite(value) or value == -100000:
                    raise ValueError("invalid velocity")
                unit = str(reading.get("unit") or "mm/s").replace("\\/", "/").casefold()
                if unit not in ("mm/s", "m/s"):
                    raise ValueError("unsupported velocity unit")
                return value / (1000 if unit == "mm/s" else 1)
            vel_e, vel_n = velocity(east), velocity(north)
            speed = math.hypot(vel_e, vel_n)
            degrees = (math.degrees(math.atan2(vel_e, vel_n)) + 360) % 360
            data_dict[layer] = {
                "speed": round(speed, 2), "speed_knot": round(speed * 1.94384, 2),
                "direction_degrees": round(degrees, 1),
                "direction": degrees_to_16_wind_direction_label(degrees),
                "timestamp": east.get("timestamp"),
            }
        except (ValueError, TypeError, KeyError):
            continue
    return data_dict
