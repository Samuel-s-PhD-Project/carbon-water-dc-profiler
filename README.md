# carbon-water-dc-profiler

Carbon-aware and water-aware schedulers need to know, hour by hour, how much carbon and
water a kWh costs in each data center. Operators rarely publish that. They publish at
best a yearly PUE and WUE.

This tool estimates it from what you can easily find out about a data center: where it
is, how it is cooled and roughly how big it is. Give it a list of sites and a period. It
returns, for every site and every hour:

- the **PUE**,
- the **carbon intensity** of the local grid,
- the **water** used on site for cooling, and the water used to produce the grid's
  electricity,
- the local **water stress**, to tell a litre in Quebec from a litre in Arizona.

The output can go straight into
[carbon-water-scheduling-testbed](https://github.com/Samuel-s-PhD-Project/carbon-water-scheduling-testbed).
[carbon-water-dataset](https://github.com/Samuel-s-PhD-Project/carbon-water-dataset) shows
what it produces: the 9 OVHcloud data centers over 2023.

## Getting started

You need Python 3.12 or later and [uv](https://docs.astral.sh/uv/).

```
git clone https://github.com/Samuel-s-PhD-Project/carbon-water-dc-profiler.git
cd carbon-water-dc-profiler
uv sync --extra aqueduct     # without --extra aqueduct if you don't need water stress
uv run pytest                # checks the install, offline
```

You also need three data sources:

- **Electricity Maps**, for the grid mix and carbon intensity. You need an
  [API token](https://www.electricitymaps.com/).
- **Open-Meteo**, for temperature and humidity. It is free and needs no key.
- **WRI Aqueduct 4.0**, for water stress.
  [Download the geodatabase](https://www.wri.org/data/aqueduct-global-maps-40-data)
  once; it is about 2 GB.

Copy `.env.example` to `.env` and fill in the token and the path to the geodatabase.

## A first run

[`examples/sites.csv`](examples/sites.csv) lists the 9 OVHcloud sites. For their first
week of June 2023:

```
uv run dcprofiler --sites examples/sites.csv --start 2023-06-01 --end 2023-06-08 \
    --timezone Europe/Paris --out output/signals.csv
```

You get one row per site and hour (excerpt, rounded):

```
timestamp,                 datacenter_name, energy_efficiency, carbon_intensity, wue_off_site, water_stress, wue_on_site
2023-06-01T14:00:00+02:00, Roubaix,         1.100,             30,               2.15,         2.70,         0.252
2023-06-01T14:00:00+02:00, Hillsboro (OVH), 1.100,             128,              13.07,        0.01,         0.163
```

This excerpt shows why carbon and water have to be looked at together:

- **Roubaix** has the cleaner grid. It is mostly nuclear, with about 30 gCO₂/kWh. Its
  electricity also uses six times less water. But Roubaix draws on an extremely stressed
  watershed, where withdrawals are 2.7 times the available water.
- **Hillsboro** emits four times more carbon. Its electricity costs a lot of water,
  because Oregon relies on hydro and reservoirs evaporate. Yet its local watershed is
  barely stressed.

Which site is "greener" depends on what you weigh.

Then simulate a scheduler on these sites:

```
cd ../carbon-water-scheduling-testbed
uv run cwtestbed --sites ../carbon-water-dc-profiler/examples/sites.csv \
    --signal ../carbon-water-dc-profiler/output/signals.csv --start 2023-06-01
```

Every API response is cached in `./cache` (`--cache-dir`). Running the same period again
needs no network and no token, and takes seconds.

## Describing your data centers

The input is a CSV file, one row per data center. Only three columns are required:

```
name,latitude,longitude
My site,48.85,2.35
```

The more you know, the better the estimate:

| Column | What it is | If missing |
|---|---|---|
| `name`, `latitude`, `longitude` | required | |
| `cooling` | `air`, `free_cooling`, `hybrid`, `evaporative`, `water`, `water_cooled_chiller` or `direct_liquid` | `hybrid` |
| `size` | `small`, `medium`, `large` or `hyperscale` | guessed from `servers` or `building_sqm`, else `medium` |
| `servers`, `building_sqm` | to guess the size: hyperscale from 5,000 servers, otherwise by floor area (small under 500 m², medium up to 4,645 m², large up to 9,290 m²) | |
| `id` | your identifier | row number |
| `zone` | the Electricity Maps zone (`FR`, `US-NW-PGE`...), if the coordinates fall in the wrong one | found from the coordinates |
| `wue_scale` | a factor on on-site water, to match what the operator reports (see below) | 1 |

You don't have to rename your columns. Common variants are accepted (`lat`, `lon`,
`datacenter_name`, `cooling_profile`, `size_profile`...), and case doesn't matter. Any
other column, such as `city`, `country` or `operator`, is copied to the output so you can
group by it later. `--keep` picks which ones to copy.

## What comes out

| Column | Unit | Meaning |
|---|---|---|
| `timestamp` | ISO 8601, with the offset of `--timezone` | start of the hour |
| `datacenter_id`, `datacenter_name` | | from your file, followed by the columns you kept |
| `energy_efficiency` | | PUE: kWh drawn per kWh of IT |
| `carbon_intensity` | gCO₂eq/kWh | life-cycle emissions of grid electricity |
| `wue_off_site` | US gal/kWh | water consumed to produce one kWh on the grid |
| `water_stress` | | Aqueduct baseline water stress of the month, above 0.8 is extremely high (`--no-water-stress` to skip it) |
| `wue_on_site` | L/kWh of IT | water consumed on site for cooling |

`--start` is included and `--end` is excluded, so `--start 2023-01-01 --end 2024-01-01`
is exactly the year 2023. If a source has a gap, the run stops and tells you where.
`--skip-missing` drops those hours instead, and a scheduler reading the file keeps the
previous value. `uv run dcprofiler --help` lists all options.

## How good are these numbers?

The carbon intensity and the grid mix come from Electricity Maps. They are as good as
its data. The rest is **modelled**, not measured. The models are simple, sourced, and
all in [`models.py`](src/dcprofiler/models.py):

- **PUE.** A typical value for the cooling and size, at about 20 °C (Lei & Masanet,
  2022). Hot or humid hours add a small penalty (wet bulb: Stull, 2011).
- **On-site water.** A range of WUE per cooling (Lei & Masanet, 2022; LBNL 2024 for
  direct liquid cooling). Where the site sits in that range depends on how hot and dry
  the air is, since evaporative cooling consumes more on hot, dry hours. Then a size
  factor from the EU data center database (EED Article 12, 2025): larger sites use
  *more* water per kWh, because they trade water for energy efficiency.
- **Water of the electricity.** Each technology's share in the mix times its water
  consumption per MWh (Macknick et al., 2012; hydro: Mekonnen & Hoekstra, 2012).

Two things are worth knowing:

- **Hydro dominates the water footprint wherever it is in the mix.** Its factor counts
  all the evaporation from reservoirs, which is debated, since reservoirs also serve
  irrigation, flood control and leisure. `--hydro-water-scale 0.5` halves it, for
  example. Check that your conclusions survive it.
- **On-site WUE is the weakest estimate.** It depends on design choices you can't see
  from outside. If the operator reports a yearly WUE, set `wue_scale` to the ratio of
  that figure to the model's annual mean. The OVHcloud dataset does this.

## Using it from Python

```python
from datetime import UTC, datetime
from dcprofiler import Sources, compute, hours, read_sites
from dcprofiler.electricitymaps import ElectricityMaps
from dcprofiler.weather import OpenMeteo

sites = read_sites("examples/sites.csv")
times = hours(datetime(2023, 6, 1, tzinfo=UTC), datetime(2023, 6, 2, tzinfo=UTC))
sources = Sources(
    ElectricityMaps(token, "cache/electricitymaps.json"), OpenMeteo("cache/openmeteo_weather.json")
)
signals = compute(sites, times, sources, timezone="Europe/Paris")  # a pandas DataFrame
```

You can plug in another provider. A source is any object with the methods of the
`Electricity`, `Weather` or `WaterStress` protocols in
[`pipeline.py`](src/dcprofiler/pipeline.py).

## Sharing what you compute

Electricity Maps' terms don't allow redistributing its raw data. Publish the signals
this tool derives, not the `cache/` folder. It is already in `.gitignore`. Open-Meteo
and Aqueduct are CC BY 4.0: credit them.

## License

MIT, see [LICENSE](LICENSE). Each data source has its own terms.
