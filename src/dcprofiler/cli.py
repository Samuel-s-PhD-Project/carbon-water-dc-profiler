"""dcprofiler: compute hourly carbon and water signals of a list of data centers."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from dcprofiler import electricitymaps, water_stress, weather
from dcprofiler.pipeline import Sources, compute, hours
from dcprofiler.sites import read_sites

TOKEN_VARIABLES = ("ELECTRICITYMAPS_TOKEN", "ELECTRICITY_MAP_API_TOKEN")


def load_dotenv(path: str = ".env") -> None:
    """KEY=value lines of a .env file into the environment, without overriding it."""
    if not os.path.exists(path):
        return
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def parse_time(text: str, zone: ZoneInfo) -> datetime:
    t = datetime.fromisoformat(text)
    return t if t.tzinfo else t.replace(tzinfo=zone)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dcprofiler", description=__doc__)
    p.add_argument("--sites", required=True, help="CSV of the data centers (see README)")
    p.add_argument("--start", required=True, help="first hour, ISO 8601 (e.g. 2023-01-01)")
    p.add_argument("--end", required=True, help="end, excluded (e.g. 2024-01-01)")
    p.add_argument("--out", required=True, help="output CSV")
    p.add_argument(
        "--timezone",
        default="UTC",
        help="time zone of --start/--end without offset and of the output timestamps (default UTC)",
    )
    p.add_argument("--step-hours", type=int, default=1)
    p.add_argument(
        "--keep",
        nargs="*",
        default=None,
        help="columns of the sites file to carry over (default: all; none with --keep)",
    )
    p.add_argument(
        "--hydro-water-scale",
        type=float,
        default=1.0,
        help="multiplies hydro's water factor (sensitivity; default 1)",
    )
    p.add_argument("--default-cooling", default="hybrid")
    p.add_argument("--default-size", default="medium")
    p.add_argument("--no-water-stress", action="store_true", help="leave water stress out")
    p.add_argument(
        "--aqueduct-gdb",
        default=None,
        help="Aqueduct 4.0 geodatabase (default $AQUEDUCT_GDB_PATH)",
    )
    p.add_argument("--cache-dir", default="cache", help="API caches (default ./cache)")
    p.add_argument("--token", default=None, help="Electricity Maps token (default from env)")
    p.add_argument(
        "--skip-missing",
        action="store_true",
        help="leave out the hours a source has no data for, instead of failing",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    load_dotenv()
    zone = ZoneInfo(args.timezone)
    sites = read_sites(args.sites, args.default_cooling, args.default_size)
    times = hours(parse_time(args.start, zone), parse_time(args.end, zone), args.step_hours)
    token = args.token or next((os.environ[v] for v in TOKEN_VARIABLES if os.environ.get(v)), None)
    cache = Path(args.cache_dir)
    electricity = electricitymaps.ElectricityMaps(token, str(cache / electricitymaps.CACHE_FILE))
    meteo = weather.OpenMeteo(str(cache / weather.CACHE_FILE))
    stress = None
    if not args.no_water_stress:
        gdb = args.aqueduct_gdb or os.environ.get("AQUEDUCT_GDB_PATH")
        stress = water_stress.Aqueduct(gdb, str(cache / water_stress.CACHE_FILE))
    print(f"{len(sites)} site(s) x {len(times)} hour(s)", file=sys.stderr)

    def progress(done: int, total: int) -> None:
        if done % 5000 == 0 or done == total:
            print(f"  {done}/{total}", file=sys.stderr)

    try:
        frame = compute(
            sites,
            times,
            Sources(electricity, meteo, stress),
            timezone=args.timezone,
            keep=args.keep,
            hydro_water_scale=args.hydro_water_scale,
            skip_missing=args.skip_missing,
            progress=progress,
        )
    finally:
        for source in (electricity, meteo, stress):
            if source is not None:
                source.flush()
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(args.out, index=False)
    print(f"{len(frame)} rows -> {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
