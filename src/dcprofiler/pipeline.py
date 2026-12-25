"""
Sites + period -> one row per (hour, site) of the signals a scheduler reads:

    energy_efficiency   PUE                                    models.pue
    carbon_intensity    gCO2eq/kWh of grid electricity          Electricity Maps
    wue_off_site        US gal/kWh of grid electricity          models.water_intensity
    water_stress        Aqueduct baseline water stress (month)  water_stress.Aqueduct
    wue_on_site         L/kWh of IT energy, x the site's wue_scale
                                                                models.wue_on_site

the format carbon-water-scheduling-testbed reads (its --signal). Timestamps are the
start of each hour, ISO 8601 with the offset of the chosen time zone.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo

import pandas as pd

from dcprofiler import models
from dcprofiler.sites import Site

log = logging.getLogger(__name__)

SIGNAL_COLUMNS = (
    "energy_efficiency",
    "carbon_intensity",
    "wue_off_site",
    "water_stress",
    "wue_on_site",
)


class Electricity(Protocol):
    def mix(
        self, latitude: float, longitude: float, when: datetime, zone: str | None = None
    ) -> Mapping[str, float | None]: ...

    def carbon_intensity(
        self, latitude: float, longitude: float, when: datetime, zone: str | None = None
    ) -> float: ...


class Weather(Protocol):
    def temperature_humidity(
        self, latitude: float, longitude: float, when: datetime
    ) -> tuple[float, float]: ...


class WaterStress(Protocol):
    def monthly(self, latitude: float, longitude: float, month: int) -> float: ...


@dataclass
class Sources:
    electricity: Electricity
    weather: Weather
    water_stress: WaterStress | None = None  # None: no water_stress column


def hours(start: datetime, end: datetime, step_hours: int = 1) -> list[datetime]:
    """Every step from start (included) to end (excluded); aware datetimes, compared in UTC."""
    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError("start and end need a time zone")
    if step_hours < 1:
        raise ValueError("step_hours must be >= 1")
    out, t = [], start.astimezone(UTC)
    while t < end.astimezone(UTC):
        out.append(t)
        t += timedelta(hours=step_hours)
    return out


def site_signals(
    site: Site,
    when: datetime,
    sources: Sources,
    hydro_water_scale: float = 1.0,
    month: int | None = None,
) -> dict[str, float]:
    """The signals of one site at one hour (aware datetime). month: of the water stress,
    default when's month in UTC."""
    lat, lon = site.latitude, site.longitude
    t_dry, rh = sources.weather.temperature_humidity(lat, lon, when)
    mix = sources.electricity.mix(lat, lon, when, site.zone)
    row = {
        "energy_efficiency": models.pue(site.cooling, site.size, t_dry, rh),
        "carbon_intensity": sources.electricity.carbon_intensity(lat, lon, when, site.zone),
        "wue_off_site": models.water_intensity(mix, hydro_water_scale),
        "wue_on_site": models.wue_on_site(site.cooling, site.size, t_dry, rh) * site.wue_scale,
    }
    if sources.water_stress is not None:
        month = month or when.astimezone(UTC).month
        row["water_stress"] = sources.water_stress.monthly(lat, lon, month)
    return row


def compute(
    sites: Sequence[Site],
    times: Iterable[datetime],
    sources: Sources,
    *,
    timezone: str = "UTC",
    keep: Sequence[str] | None = None,
    hydro_water_scale: float = 1.0,
    skip_missing: bool = False,
    progress: Callable[[int, int], None] | None = None,
) -> pd.DataFrame:
    """One row per (time, site). keep: the sites file's other columns to carry over
    (default all of them). skip_missing: leave out an hour a source has no data for,
    instead of failing (a scheduler reading the file then holds the previous value)."""
    zone = ZoneInfo(timezone)
    times = list(times)
    extra = (
        list(keep) if keep is not None else list(dict.fromkeys(c for s in sites for c in s.extra))
    )
    rows, skipped = [], []
    total = len(times) * len(sites)
    for i, when in enumerate(times):
        local = when.astimezone(zone)
        for j, site in enumerate(sites):
            try:
                signals = site_signals(site, when, sources, hydro_water_scale, month=local.month)
            except LookupError as error:
                if not skip_missing:
                    raise
                skipped.append((site.name, local.isoformat(), str(error)))
                continue
            rows.append(
                {
                    "timestamp": local.isoformat(),
                    "datacenter_id": site.id,
                    "datacenter_name": site.name,
                    **{c: site.extra.get(c, "") for c in extra},
                    **{c: signals[c] for c in SIGNAL_COLUMNS if c in signals},
                }
            )
            if progress is not None:
                progress(i * len(sites) + j + 1, total)
    if skipped:
        log.warning("%d (site, hour) left out for missing data, e.g. %s", len(skipped), skipped[:3])
    columns = ["timestamp", "datacenter_id", "datacenter_name", *extra]
    columns += [
        c for c in SIGNAL_COLUMNS if sources.water_stress is not None or c != "water_stress"
    ]
    return pd.DataFrame(rows, columns=columns)
