from copy import deepcopy
from datetime import timezone as dt_timezone

from django.core.cache import cache
from django.utils import timezone
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .utils.licor_api import (
    EXPECTED_UPLOAD_MINUTES, STATIONS, LicorError, fetch_latest, parse_timestamp,
)

CACHE_SECONDS = 300
LAST_SUCCESS_SECONDS = 86400


def with_freshness(payload, now):
    result = deepcopy(payload)
    result["checked_at"] = now.isoformat()
    for reading in result["measurements"]:
        age = (now - parse_timestamp(reading["observed_at"])).total_seconds() / 60
        reading["age_minutes"] = round(age, 1)
        reading["status"] = "time_anomaly" if age < 0 else (
            "fresh" if age <= EXPECTED_UPLOAD_MINUTES * 2 else "delayed")
    result["observed_at"] = max(
        (r["observed_at"] for r in result["measurements"]), default=None)
    return result


class WeatherRealtimeAPIView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        station = request.query_params.get("station", "22545218")
        if station not in STATIONS:
            return Response({"error": "invalid_station"}, status=400)
        now = timezone.now().astimezone(dt_timezone.utc)
        key = f"licor:weather:v1:{station}"
        saved = cache.get(key)
        if saved is not None:
            return Response(with_freshness(saved, now))

        previous = cache.get(f"{key}:last_success")
        # Only one worker fetches this station at a time.
        lock = f"{key}:refreshing"
        if not cache.add(lock, True, timeout=90):
            if previous:
                previous["refresh_status"] = "updating"
                return Response(with_freshness(previous, now))
            return Response({"error": "updating"}, status=503)
        try:
            try:
                payload = fetch_latest(station, now)
            except LicorError as exc:
                if not previous:
                    return Response({"error": exc.code}, status=503 if exc.code == "not_configured" else 502)
                payload = previous
                payload["refresh_status"] = "unavailable"
                cache.set(key, payload, timeout=60)
                return Response(with_freshness(payload, timezone.now()))

            if payload["measurements"]:
                cache.set(f"{key}:last_success", payload, timeout=LAST_SUCCESS_SECONDS)
            elif previous:
                payload = previous
                payload["refresh_status"] = "no_data"
            cache.set(key, payload, timeout=CACHE_SECONDS)
            return Response(with_freshness(payload, timezone.now()))
        finally:
            cache.delete(lock)
