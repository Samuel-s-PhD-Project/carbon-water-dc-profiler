"""
Models turning the weather and the grid mix into the signals of a data center:
PUE, on-site WUE and the water intensity of its electricity. Pure functions, no I/O.

    pue           nominal PUE of (cooling, size) at ~20 C, plus a penalty for hot and
                  for humid air (dry bulb above 20 C, wet bulb above 15 C)
    wue_on_site   L/kWh of IT energy: a range per cooling, positioned by a weather
                  index (vapour pressure deficit and wet-bulb depression), times a
                  size factor
    water_intensity
                  US gal/kWh of grid electricity: the mix's shares times a water
                  consumption factor per technology

Coolings: air (air-cooled and free cooling), hybrid, water (evaporative and water-cooled
chillers), direct_liquid (closed-loop direct-to-chip or immersion). Sizes: small, medium,
large, hyperscale.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

COOLINGS = ("air", "hybrid", "water", "direct_liquid")
SIZES = ("small", "medium", "large", "hyperscale")

# Names accepted in the sites file -> model cooling. Free cooling is air-based (negligible
# extra water); evaporative cooling consumes water like a water-cooled chiller.
COOLING_ALIASES = {
    "air": "air",
    "air_cooled": "air",
    "free_cooling": "air",
    "hybrid": "hybrid",
    "water": "water",
    "evaporative": "water",
    "water_cooled_chiller": "water",
    "direct_liquid": "direct_liquid",
    "liquid": "direct_liquid",
    "dlc": "direct_liquid",
}

# Nominal PUE at ~20 C, typical of modern data centers (after Lei & Masanet, 2022).
# direct_liquid reuses the water-cooled values: liquid cooling is reported to decouple
# WUE from PUE (good PUE without evaporative water), not to change PUE much.
BASE_PUE = {
    "air": {"small": 1.50, "medium": 1.35, "large": 1.28, "hyperscale": 1.22},
    "hybrid": {"small": 1.40, "medium": 1.28, "large": 1.20, "hyperscale": 1.15},
    "water": {"small": 1.35, "medium": 1.22, "large": 1.15, "hyperscale": 1.10},
    "direct_liquid": {"small": 1.35, "medium": 1.22, "large": 1.15, "hyperscale": 1.10},
}
PUE_DRY_PENALTY = 0.005  # per C of dry bulb above 20 C
PUE_WET_PENALTY = 0.003  # per C of wet bulb above 15 C

# Range of on-site WUE (L/kWh IT) per cooling, after Lei & Masanet (2022). direct_liquid
# is LBNL's 0.1-0.3 L/kWh for hyperscale liquid cooling rejecting heat through a
# waterside economizer (2024 United States Data Center Energy Usage Report, p. 46):
# liquid cooling with dry coolers would be near zero, but that is a design choice, not
# implied by liquid cooling.
WUE_RANGE = {
    "air": (0.00, 0.05),
    "hybrid": (0.10, 0.80),
    "water": (0.50, 3.50),
    "direct_liquid": (0.10, 0.30),
}
# Relative WUE per size, normalized to medium, from the EU EED Article 12 database (EY,
# AIT, Borderstep, "Assessment of the energy performance and sustainability of data
# centres in EU", first technical report, July 2025, Fig. 12, n = 458): larger sites use
# more water per kWh, as they trade water for energy through evaporative cooling.
WUE_SIZE_FACTOR = {"small": 0.40, "medium": 1.00, "large": 1.02, "hyperscale": 1.45}


def wet_bulb(t_dry: float, rh: float) -> float:
    """Wet-bulb temperature (C) from the dry bulb (C) and relative humidity (%)
    (Stull, 2011, J. Appl. Meteor. Climatol. 50(11))."""
    return (
        t_dry * math.atan(0.151977 * math.sqrt(rh + 8.313659))
        + math.atan(t_dry + rh)
        - math.atan(rh - 1.676331)
        + 0.00391838 * rh**1.5 * math.atan(0.023101 * rh)
        - 4.686035
    )


def vapour_pressure_deficit(t_dry: float, rh: float) -> float:
    """kPa (Tetens' saturation vapour pressure)."""
    saturation = 0.6108 * math.exp(17.27 * t_dry / (t_dry + 237.3))
    return saturation * (1 - rh / 100.0)


def _check(cooling: str, size: str) -> None:
    if cooling not in COOLINGS:
        raise ValueError(f"unknown cooling {cooling!r}, expected one of {COOLINGS}")
    if size not in SIZES:
        raise ValueError(f"unknown size {size!r}, expected one of {SIZES}")


def pue(cooling: str, size: str, t_dry: float, rh: float) -> float:
    _check(cooling, size)
    value = BASE_PUE[cooling][size]
    value += max(0.0, t_dry - 20.0) * PUE_DRY_PENALTY
    value += max(0.0, wet_bulb(t_dry, rh) - 15.0) * PUE_WET_PENALTY
    return round(value, 3)


def weather_index(t_dry: float, rh: float) -> float:
    """0 (cool, humid) to 1 (hot, dry): how hard the air makes evaporative cooling work."""
    depression = max(0.0, t_dry - wet_bulb(t_dry, rh))
    vpd = vapour_pressure_deficit(t_dry, rh)
    return 0.6 * min(vpd / 2.5, 1.0) + 0.4 * min(depression / 15.0, 1.0)


def wue_on_site(cooling: str, size: str, t_dry: float, rh: float) -> float:
    _check(cooling, size)
    low, high = WUE_RANGE[cooling]
    return (low + weather_index(t_dry, rh) * (high - low)) * WUE_SIZE_FACTOR[size]


@dataclass(frozen=True)
class WaterFactor:
    gal_per_mwh: float  # water consumed per MWh generated
    source: str
    note: str = ""


# Electricity Maps technology names -> water consumption factor. Technologies missing
# here (unknown, storage discharge) are left out of the mix, shares included: storage
# would count the water of the electricity it stored a second time.
WATER_FACTORS: dict[str, WaterFactor] = {
    "nuclear": WaterFactor(670, "Macknick et al., 2012", "median across cooling systems"),
    "coal": WaterFactor(530, "Macknick et al., 2012"),
    "gas": WaterFactor(210, "Macknick et al., 2012"),
    "biomass": WaterFactor(480, "Macknick et al., 2012"),
    "oil": WaterFactor(500, "Macknick et al., 2012"),
    "geothermal": WaterFactor(700, "Macknick et al., 2012"),
    "solar": WaterFactor(30, "Macknick et al., 2012", "utility-scale PV"),
    "wind": WaterFactor(5, "Macknick et al., 2012"),
    "hydro": WaterFactor(
        18000,
        "Mekonnen & Hoekstra, 2012",
        "all reservoir evaporation attributed to electricity (see hydro_water_scale)",
    ),
}


def water_intensity(mix_mw: Mapping[str, float | None], hydro_water_scale: float = 1.0) -> float:
    """US gal/kWh of the mix: sum over its technologies of share x factor.
    hydro_water_scale multiplies hydro's factor only, a sensitivity knob on the contested
    attribution of all reservoir evaporation to electricity."""
    counted = {
        tech: power
        for tech, power in mix_mw.items()
        if tech in WATER_FACTORS and power is not None and power > 0
    }
    total = sum(counted.values())
    if total <= 0:
        raise ValueError(f"no production of a known technology in the mix {dict(mix_mw)}")
    gal_per_mwh = sum(
        power
        / total
        * WATER_FACTORS[tech].gal_per_mwh
        * (hydro_water_scale if tech == "hydro" else 1)
        for tech, power in counted.items()
    )
    return gal_per_mwh / 1000.0
