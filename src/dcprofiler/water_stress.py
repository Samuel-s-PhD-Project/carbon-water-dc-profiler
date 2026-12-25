"""
Monthly baseline water stress (withdrawals over available water; above 0.8 is extremely
high) of a site's watershed, from the WRI Aqueduct 4.0 geodatabase (CC BY 4.0,
https://www.wri.org/data/aqueduct-global-maps-40-data), cached on disk.

The geodatabase (~2 GB, layer baseline_monthly) is downloaded by hand and given by path;
it is only read for sites the cache lacks. Reading it needs the `aqueduct` extra
(geopandas).
"""

from __future__ import annotations

from functools import cached_property
from typing import Any

from dcprofiler.cache import DiskCache

CACHE_FILE = "aqueduct_water_stress.json"
LAYER = "baseline_monthly"
NO_DATA = 9999


class Aqueduct:
    def __init__(self, gdb_path: str | None, cache_path: str):
        self.gdb_path = gdb_path
        self._cache = DiskCache(cache_path)

    @cached_property
    def _layer(self) -> Any:
        if not self.gdb_path:
            raise RuntimeError(
                "water stress not in the cache and no Aqueduct geodatabase: set "
                "AQUEDUCT_GDB_PATH or pass --aqueduct-gdb (or --no-water-stress)"
            )
        try:
            import geopandas as gpd
        except ImportError:
            raise RuntimeError(
                "reading the Aqueduct geodatabase needs geopandas: "
                "pip install 'carbon-water-dc-profiler[aqueduct]'"
            ) from None
        layer = gpd.read_file(self.gdb_path, layer=LAYER)
        layer.sindex  # noqa: B018 -- build the spatial index once
        return layer

    def monthly(self, latitude: float, longitude: float, month: int) -> float:
        key = f"{latitude},{longitude},{month}"
        cached = self._cache.get(key)
        if cached is not None:
            return float(cached)
        from shapely.geometry import Point

        point = Point(longitude, latitude)
        layer = self._layer
        candidates = layer.iloc[list(layer.sindex.intersection(point.bounds))]
        matches = candidates[candidates.contains(point)]
        if matches.empty:
            raise LookupError(f"no Aqueduct watershed at ({latitude}, {longitude})")
        value = float(matches.iloc[0][f"bws_{month:02d}_raw"])
        if value == NO_DATA:
            raise LookupError(f"no water stress for ({latitude}, {longitude}) in month {month}")
        self._cache.set(key, value)
        return value

    def flush(self) -> None:
        self._cache.flush()
