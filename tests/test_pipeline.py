import json
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from dcprofiler import models
from dcprofiler.cli import main
from dcprofiler.electricitymaps import CARBON_PATH, MIX_PATH, ElectricityMaps, MissingData
from dcprofiler.pipeline import Sources, compute, hours
from dcprofiler.sites import Site

PARIS = ZoneInfo("Europe/Paris")
MIX = {"nuclear": 70.0, "wind": 20.0, "hydro": 10.0}


class FakeElectricity:
    def __init__(self, missing=()):
        self.missing = set(missing)
        self.zones = []

    def mix(self, latitude, longitude, when, zone=None):
        self.zones.append(zone)
        if when in self.missing:
            raise MissingData("gap")
        return MIX

    def carbon_intensity(self, latitude, longitude, when, zone=None):
        return 30.0 + when.hour


class FakeWeather:
    def temperature_humidity(self, latitude, longitude, when):
        return 10.0 + when.hour, 60.0


class FakeStress:
    def __init__(self):
        self.months = []

    def monthly(self, latitude, longitude, month):
        self.months.append(month)
        return 0.1 * month


SITES = [
    Site("1", "A", 50.0, 3.0, "direct_liquid", "hyperscale", wue_scale=2.0, extra={"city": "a"}),
    Site("2", "B", 45.0, -122.0, "air", "small", zone="US-NW-PGE", extra={"city": "b"}),
]


def test_hours_excludes_the_end_and_needs_time_zones():
    start = datetime(2023, 3, 26, 0, tzinfo=PARIS)  # daylight saving starts at 02:00
    times = hours(start, datetime(2023, 3, 26, 4, tzinfo=PARIS))
    assert len(times) == 3 and times[0] == datetime(2023, 3, 25, 23, tzinfo=UTC)
    with pytest.raises(ValueError):
        hours(datetime(2023, 1, 1), datetime(2023, 1, 2))


def test_compute_rows_columns_and_values():
    times = hours(datetime(2023, 1, 31, 23, tzinfo=UTC), datetime(2023, 2, 1, 1, tzinfo=UTC))
    stress = FakeStress()
    electricity = FakeElectricity()
    frame = compute(
        SITES, times, Sources(electricity, FakeWeather(), stress), timezone="Europe/Paris"
    )
    assert list(frame.columns) == [
        "timestamp",
        "datacenter_id",
        "datacenter_name",
        "city",
        "energy_efficiency",
        "carbon_intensity",
        "wue_off_site",
        "water_stress",
        "wue_on_site",
    ]
    assert len(frame) == 4
    assert list(frame["timestamp"][:3:2]) == [
        "2023-02-01T00:00:00+01:00",
        "2023-02-01T01:00:00+01:00",
    ]
    first = frame.iloc[0]  # site A, 23:00 UTC: 33 C, 60 %
    assert first["carbon_intensity"] == 53.0
    assert first["energy_efficiency"] == models.pue("direct_liquid", "hyperscale", 33.0, 60.0)
    assert first["wue_on_site"] == pytest.approx(
        2 * models.wue_on_site("direct_liquid", "hyperscale", 33.0, 60.0)
    )
    assert first["wue_off_site"] == pytest.approx(models.water_intensity(MIX))
    assert stress.months == [2, 2, 2, 2]  # the month in the output's time zone
    assert electricity.zones == [None, "US-NW-PGE"] * 2


def test_keep_and_no_water_stress():
    times = hours(datetime(2023, 1, 1, tzinfo=UTC), datetime(2023, 1, 1, 1, tzinfo=UTC))
    frame = compute(SITES, times, Sources(FakeElectricity(), FakeWeather()), keep=[])
    assert "city" not in frame.columns and "water_stress" not in frame.columns
    assert str(frame.at[0, "timestamp"]) == "2023-01-01T00:00:00+00:00"


def test_missing_data_fails_or_is_skipped():
    times = hours(datetime(2023, 1, 1, tzinfo=UTC), datetime(2023, 1, 1, 3, tzinfo=UTC))
    sources = Sources(FakeElectricity(missing=[times[1]]), FakeWeather())
    with pytest.raises(MissingData):
        compute(SITES, times, sources)
    assert len(compute(SITES, times, sources, skip_missing=True)) == 4


def test_electricitymaps_works_offline_from_its_cache(tmp_path):
    when = datetime(2023, 6, 1, 12, tzinfo=UTC)
    key = {"zone": "FR", "datetime": when.isoformat()}
    cache = {
        "zone-of|50.0,3.0": "FR",
        MIX_PATH + "|" + json.dumps(key, sort_keys=True): {"zone": "FR", "data": [{"mix": MIX}]},
        CARBON_PATH + "|" + json.dumps(key, sort_keys=True): {"zone": "FR", "carbonIntensity": 21},
    }
    path = tmp_path / "em.json"
    path.write_text(json.dumps(cache))
    client = ElectricityMaps(None, str(path))
    assert client.mix(50.0, 3.0, when.astimezone(PARIS)) == MIX
    assert client.carbon_intensity(50.0, 3.0, when) == 21.0
    with pytest.raises(RuntimeError, match="token"):
        client.carbon_intensity(50.0, 3.0, datetime(2023, 6, 1, 13, tzinfo=UTC))


def test_cli_end_to_end_from_caches(tmp_path):
    when = datetime(2023, 6, 1, 0, tzinfo=UTC)
    key = {"zone": "FR", "datetime": when.isoformat()}
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "electricitymaps.json").write_text(
        json.dumps(
            {
                "zone-of|50.0,3.0": "FR",
                MIX_PATH + "|" + json.dumps(key, sort_keys=True): {"data": [{"mix": MIX}]},
                CARBON_PATH + "|" + json.dumps(key, sort_keys=True): {"carbonIntensity": 21},
            }
        )
    )
    (cache_dir / "openmeteo_weather.json").write_text(
        json.dumps(
            {
                "50.0,3.0,2023": {
                    "2023-06-01T00:00": {"temperature_2m": 15.0, "relative_humidity_2m": 80}
                }
            }
        )
    )
    (cache_dir / "aqueduct_water_stress.json").write_text(json.dumps({"50.0,3.0,6": 0.67}))
    sites = tmp_path / "sites.csv"
    sites.write_text("name,lat,lon,cooling,size,country\nA,50.0,3.0,water,large,France\n")
    out = tmp_path / "out" / "signals.csv"
    argv = ["--sites", str(sites), "--start", "2023-06-01T02:00", "--end", "2023-06-01T03:00"]
    argv += ["--timezone", "Europe/Paris", "--out", str(out), "--cache-dir", str(cache_dir)]
    assert main(argv) == 0
    row = pd.read_csv(out).iloc[0]
    assert row["timestamp"] == "2023-06-01T02:00:00+02:00" and row["country"] == "France"
    assert row["carbon_intensity"] == 21 and row["water_stress"] == 0.67
    assert row["energy_efficiency"] == models.pue("water", "large", 15.0, 80)
