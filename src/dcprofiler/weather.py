"""
Hourly temperature and relative humidity from the Open-Meteo historical archive (no key
needed; data CC BY 4.0, https://open-meteo.com), one request per (coordinates, year),
cached on disk.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime

import requests

from dcprofiler.cache import DiskCache

BASE_URL = "https://archive-api.open-meteo.com/v1/archive"
CACHE_FILE = "openmeteo_weather.json"
# The variables requested (those of the code this package comes from, so that its cache
# entries hold what a new request would): only the first two are used.
HOURLY_VARIABLES = (
    "temperature_2m",
    "relative_humidity_2m",
    "dew_point_2m",
    "apparent_temperature",
    "precipitation",
    "surface_pressure",
    "cloud_cover",
    "wind_speed_10m",
)
RETRIES = 5
PAUSE_S = 3.0  # between first-time downloads: bursts of full-year requests trip a 429


class OpenMeteo:
    def __init__(self, cache_path: str):
        self._cache = DiskCache(cache_path)
        self._years: dict[str, dict[str, dict[str, float]]] = {}
        self._session = requests.Session()

    def _year(self, latitude: float, longitude: float, year: int) -> dict[str, dict[str, float]]:
        key = f"{latitude},{longitude},{year}"
        if key in self._years:
            return self._years[key]
        weather = self._cache.get(key)
        if weather is None:
            weather = self._download(latitude, longitude, year)
            self._cache.set(key, weather)
        self._years[key] = weather
        return weather

    def _download(self, latitude: float, longitude: float, year: int) -> dict:
        params = {
            "latitude": latitude,
            "longitude": longitude,
            "start_date": f"{year}-01-01",
            "end_date": f"{year}-12-31",
            "hourly": ",".join(HOURLY_VARIABLES),
            "timezone": "UTC",
        }
        for attempt in range(RETRIES):
            response = self._session.get(BASE_URL, params=params, timeout=(5, 60))
            if response.status_code != 429:
                break
            time.sleep(10 * (attempt + 1))
        response.raise_for_status()
        time.sleep(PAUSE_S)
        hourly = response.json()["hourly"]
        return {
            stamp: {v: values[i] for v, values in hourly.items() if v != "time"}
            for i, stamp in enumerate(hourly["time"])
        }

    def temperature_humidity(
        self, latitude: float, longitude: float, when: datetime
    ) -> tuple[float, float]:
        """Dry-bulb temperature (C) and relative humidity (%) at that hour."""
        when = when.astimezone(UTC)
        stamp = when.strftime("%Y-%m-%dT%H:00")
        hour = self._year(latitude, longitude, when.year).get(stamp)
        if hour is None or hour.get("temperature_2m") is None:
            raise LookupError(f"no weather at {stamp} UTC for ({latitude}, {longitude})")
        return float(hour["temperature_2m"]), float(hour["relative_humidity_2m"])

    def flush(self) -> None:
        self._cache.flush()
