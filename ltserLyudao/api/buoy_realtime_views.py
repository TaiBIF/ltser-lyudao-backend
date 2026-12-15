from django.conf import settings
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .utils.wqdata_api import (
    BUOY_STATIONS, QUERY_PARAMS, PARAMETER_NAMES_BY_LOCATION, WQDataError, resolve_buoy_location,
    get_latest_device_data, transform_device_data, calcaulate_current_speed_and_direction,
)


class BuoyRealtimeSitesAPIView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        language = request.headers.get("Ltser-User-Language", "zh-tw").lower()
        name_field = "name_en" if language.startswith("en") else "name_zh"
        return Response({"sites": [
            {"id": location, "title": f"{station['site_code']} {station[name_field]}",
             "site_code": station["site_code"], "device_id": QUERY_PARAMS[location]["site"]}
            for location, station in BUOY_STATIONS.items()
        ]})


class GetBuoyRealtimeDataAPIView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        location = resolve_buoy_location(request.query_params.get("locationID"))
        if location is None:
            return Response({"error": "invalid_station", "records": [], "all_records": {}}, status=400)
        config = QUERY_PARAMS[location]
        try:
            rows = get_latest_device_data(config["site"], getattr(settings, "WQDATA_API_KEY", None), config["params"])
            data = calcaulate_current_speed_and_direction(transform_device_data(
                rows, PARAMETER_NAMES_BY_LOCATION[location]))
        except WQDataError as exc:
            return Response({"error": exc.code, "records": [], "all_records": {}}, status=exc.http_status)
        records = []
        for layer in ("2.8", "7.8", "12.8", "17.8", "22.8", "27.8", "32.8", "37.8", "42.8", "47.8"):
            if layer in data:
                records.append({"layer": float(layer), **{
                    key: data[layer][key] for key in (
                        "speed", "speed_knot", "direction_degrees", "direction")
                }})
        return Response({
            "currentPage": 1, "recordsPerPage": 10,
            "totalPages": 1 if records else 0, "totalRecords": len(records),
            "records": records, "all_records": data,
            "locationID": location, "site_code": BUOY_STATIONS[location]["site_code"],
            "device_id": config["site"],
        })
