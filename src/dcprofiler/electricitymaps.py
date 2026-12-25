"""
Hourly electricity mix and carbon intensity from the Electricity Maps API (v3), cached
on disk.

Requests go by zone: a site's coordinates are resolved to their zone once (from the
first response), so that sites sharing a zone share one cache entry per hour, and a
missing hour fetches the RANGE_DAYS days that start on its day in one `-range` request.
A site may also give its zone directly. The token is only needed for what the cache
lacks: a run whose hours are all cached works offline.

carbon_intensity is the API's default, life-cycle emissions (gCO2eq/kWh). Electricity
Maps' terms do not allow redistributing its raw data: share the signals derived from
it, not the cache.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import requests

from dcprofiler.cache import DiskCache

BASE_URL = "https://api.electricitymaps.com/v3"
MIX_PATH = "/electricity-mix/past"
CARBON_PATH = "/carbon-intensity/past"
RANGE_DAYS = 10  # the most hourly data a `-range` request serves
CACHE_FILE = "electricitymaps.json"


class MissingData(LookupError):
    """The API has no value for that zone and hour."""


def _single_hour(path: str, response: dict, entry: dict) -> dict:
    """One entry of a `-range` response, shaped like the single-hour response."""
    if path == MIX_PATH:
        return {
            "zone": response.get("zone"),
            "temporalGranularity": response.get("temporalGranularity"),
            "unit": response.get("unit"),
            "data": [entry],
        }
    return {
        "zone": response.get("zone"),
        **entry,
        "temporalGranularity": response.get("temporalGranularity"),
    }


class ElectricityMaps:
    def __init__(self, token: str | None, cache_path: str):
        self.token = token
        self._cache = DiskCache(cache_path)
        self._ranges_tried: set[tuple[str, str, str]] = set()
        self._session = requests.Session()

    # The cache keys are those of the code this package comes from, so that its caches
    # can be reused as they are.
    @staticmethod
    def _key(path: str, params: dict) -> str:
        return path + "|" + json.dumps(params, sort_keys=True)

    @staticmethod
    def _zone_key(latitude: float, longitude: float) -> str:
        return f"zone-of|{latitude},{longitude}"

    def _request(self, path: str, params: dict) -> dict:
        if not self.token:
            raise RuntimeError(
                f"Electricity Maps data not in the cache ({path} {params}) and no token: "
                "set ELECTRICITYMAPS_TOKEN or pass --token"
            )
        response = self._session.get(
            BASE_URL + path, headers={"auth-token": self.token}, params=params, timeout=30
        )
        response.raise_for_status()
        return response.json()

    def _get(self, path: str, params: dict) -> dict:
        key = self._key(path, params)
        cached = self._cache.get(key)
        if cached is None:
            cached = self._request(path, params)
            self._cache.set(key, cached)
        return cached

    def _prefetch(self, path: str, zone: str, when: datetime) -> None:
        start = when.replace(hour=0, minute=0, second=0, microsecond=0)
        attempt = (path, zone, start.isoformat())
        if attempt in self._ranges_tried or not self.token:
            return
        self._ranges_tried.add(attempt)
        params = {
            "zone": zone,
            "start": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "end": (start + timedelta(days=RANGE_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        try:
            response = self._request(f"{path}-range", params)
        except requests.HTTPError:
            return  # e.g. a range reaching into the future: hours are fetched one by one
        for entry in response.get("data", []):
            if "datetime" in entry:
                hour = datetime.fromisoformat(entry["datetime"]).astimezone(UTC)
                key = self._key(path, {"zone": zone, "datetime": hour.isoformat()})
                self._cache.set(key, _single_hour(path, response, entry))

    def _hourly(
        self, path: str, latitude: float, longitude: float, zone: str | None, when: datetime
    ) -> dict:
        when = when.astimezone(UTC)
        if zone is None:
            by_coordinates = {"lat": latitude, "lon": longitude, "datetime": when.isoformat()}
            cached = self._cache.get(self._key(path, by_coordinates))
            if cached is not None:
                return cached
            zone = self._cache.get(self._zone_key(latitude, longitude))
            if zone is None:
                data = self._get(path, by_coordinates)
                if data.get("zone"):
                    self._cache.set(self._zone_key(latitude, longitude), data["zone"])
                return data
        by_zone = {"zone": zone, "datetime": when.isoformat()}
        if self._cache.get(self._key(path, by_zone)) is None:
            self._prefetch(path, zone, when)
        return self._get(path, by_zone)

    def mix(
        self, latitude: float, longitude: float, when: datetime, zone: str | None = None
    ) -> dict[str, float | None]:
        """Production per technology (MW) at that hour."""
        data = self._hourly(MIX_PATH, latitude, longitude, zone, when)
        entries = data.get("data") or []
        mix = entries[0].get("mix") if entries else None
        if not mix:
            raise MissingData(f"no electricity mix at {when.isoformat()} for {data.get('zone')}")
        return mix

    def carbon_intensity(
        self, latitude: float, longitude: float, when: datetime, zone: str | None = None
    ) -> float:
        """gCO2eq/kWh (life cycle) at that hour."""
        data = self._hourly(CARBON_PATH, latitude, longitude, zone, when)
        value = data.get("carbonIntensity")
        if value is None:
            raise MissingData(f"no carbon intensity at {when.isoformat()} for {data.get('zone')}")
        return float(value)

    def flush(self) -> None:
        self._cache.flush()
