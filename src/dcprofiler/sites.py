"""
The sites file: one row per data center, with what is easy to know about it.

    name        required (or datacenter_name, site)
    latitude    required (or lat)
    longitude   required (or lon, lng)
    id          optional (or datacenter_id); default: the row number
    cooling     optional (or cooling_profile): air, free_cooling, hybrid, evaporative,
                water, water_cooled_chiller, direct_liquid; default hybrid
    size        optional (or size_profile): small, medium, large, hyperscale; default
                from servers / building_sqm (size_from), else medium
    servers, building_sqm
                optional, only to infer the size
    zone        optional: the Electricity Maps zone (FR, US-NW-PGE...); default: the
                zone of the coordinates
    wue_scale   optional: multiplies the modelled on-site WUE, to calibrate it on what
                the operator reports; default 1

Column names are matched case-insensitively. Any other column is carried over to the
output as is (city, country, operator...), unless the caller picks which to keep.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

import pandas as pd

from dcprofiler.models import COOLING_ALIASES, SIZES

ALIASES: dict[str, tuple[str, ...]] = {
    "name": ("name", "datacenter_name", "site"),
    "id": ("id", "datacenter_id"),
    "latitude": ("latitude", "lat"),
    "longitude": ("longitude", "lon", "lng"),
    "cooling": ("cooling", "cooling_profile"),
    "size": ("size", "size_profile"),
    "servers": ("servers",),
    "building_sqm": ("building_sqm",),
    "zone": ("zone", "electricitymaps_zone"),
    "wue_scale": ("wue_scale",),
}
REQUIRED = ("name", "latitude", "longitude")

# Floor-area thresholds of the size classes (m2: 5,000 / 50,000 / 100,000 sq ft), and the
# server count from which a site is hyperscale whatever its floor area.
SMALL_MAX_SQM = 500.0
MEDIUM_MAX_SQM = 4645.0
LARGE_MAX_SQM = 9290.0
HYPERSCALE_SERVERS = 5000


@dataclass(frozen=True)
class Site:
    id: str
    name: str
    latitude: float
    longitude: float
    cooling: str = "hybrid"  # a models.COOLINGS value
    size: str = "medium"  # a models.SIZES value
    zone: str | None = None
    wue_scale: float = 1.0
    extra: Mapping[str, str] = field(default_factory=dict)  # other columns of the row


def size_from(servers: float | None, building_sqm: float | None) -> str | None:
    """Size class from the server count or the floor area; None if neither tells."""
    if servers is not None and servers >= HYPERSCALE_SERVERS:
        return "hyperscale"
    if building_sqm is None:
        return None
    if building_sqm < SMALL_MAX_SQM:
        return "small"
    if building_sqm <= MEDIUM_MAX_SQM:
        return "medium"
    if building_sqm <= LARGE_MAX_SQM:
        return "large"
    return "hyperscale"


def _number(value: str, column: str, row: int) -> float | None:
    if value == "":
        return None
    try:
        return float(value)
    except ValueError:
        raise ValueError(f"row {row}: {column} {value!r} is not a number") from None


def read_sites(
    path: str, default_cooling: str = "hybrid", default_size: str = "medium"
) -> list[Site]:
    frame = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    by_lower = {column.strip().lower(): column for column in frame.columns}
    found: dict[str, str] = {}  # field -> column of the file
    for name, aliases in ALIASES.items():
        matches = [by_lower[a] for a in aliases if a in by_lower]
        if len(matches) > 1:
            raise ValueError(f"{path}: columns {matches} all mean {name!r}, keep one")
        if matches:
            found[name] = matches[0]
    missing = [name for name in REQUIRED if name not in found]
    if missing:
        raise ValueError(
            f"{path}: no column for {missing} (accepted: "
            + "; ".join(f"{m}: {', '.join(ALIASES[m])}" for m in missing)
            + ")"
        )
    used = set(found.values())
    sites = []
    for i, record in enumerate(frame.to_dict("records"), start=1):
        row = i + 1  # line of the file, after the header

        def get(name: str, record: dict = record) -> str:
            return str(record[found[name]]).strip() if name in found else ""

        latitude = _number(get("latitude"), "latitude", row)
        longitude = _number(get("longitude"), "longitude", row)
        if latitude is None or not -90 <= latitude <= 90:
            raise ValueError(f"row {row}: latitude {get('latitude')!r} not in [-90, 90]")
        if longitude is None or not -180 <= longitude <= 180:
            raise ValueError(f"row {row}: longitude {get('longitude')!r} not in [-180, 180]")
        cooling_name = (get("cooling") or default_cooling).lower()
        if cooling_name not in COOLING_ALIASES:
            raise ValueError(
                f"row {row}: unknown cooling {cooling_name!r}, expected one of "
                f"{sorted(COOLING_ALIASES)}"
            )
        size = (
            get("size").lower()
            or size_from(
                _number(get("servers"), "servers", row),
                _number(get("building_sqm"), "building_sqm", row),
            )
            or default_size
        )
        if size not in SIZES:
            raise ValueError(f"row {row}: unknown size {size!r}, expected one of {SIZES}")
        wue_scale = _number(get("wue_scale"), "wue_scale", row)
        sites.append(
            Site(
                id=get("id") or str(i),
                name=get("name"),
                latitude=latitude,
                longitude=longitude,
                cooling=COOLING_ALIASES[cooling_name],
                size=size,
                zone=get("zone") or None,
                wue_scale=1.0 if wue_scale is None else wue_scale,
                extra={c: str(record[c]) for c in frame.columns if c not in used},
            )
        )
    ids = [site.id for site in sites]
    duplicates = sorted({x for x in ids if ids.count(x) > 1})
    if duplicates:
        raise ValueError(f"{path}: duplicate ids {duplicates}")
    return sites
