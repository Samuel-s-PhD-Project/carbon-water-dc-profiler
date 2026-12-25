import pytest

from dcprofiler import models

# (cooling, size, t_dry, rh, pue, wue_on_site) computed by the code this package comes
# from (water-elec, PUEService and WUEOnSiteService): the models must not drift.
REFERENCE = [
    ("air", "small", 5, 90, 1.5, 0.0009548951921906503),
    ("air", "small", 28, 35, 1.549, 0.017194017869285004),
    ("air", "hyperscale", 35, 20, 1.308, 0.0725),
    ("hybrid", "small", 5, 90, 1.4, 0.0533685326906691),
    ("hybrid", "hyperscale", 28, 35, 1.199, 1.0175964068662138),
    ("water", "small", 35, 20, 1.438, 1.4000000000000001),
    ("water", "hyperscale", 28, 35, 1.149, 4.464698886569487),
    ("direct_liquid", "small", 5, 90, 1.35, 0.043819580768762606),
    ("direct_liquid", "hyperscale", 28, 35, 1.149, 0.39431325910463255),
    ("direct_liquid", "hyperscale", 35, 20, 1.188, 0.435),
]


@pytest.mark.parametrize("cooling,size,t,rh,pue,wue", REFERENCE)
def test_pue_and_wue_match_the_reference(cooling, size, t, rh, pue, wue):
    assert models.pue(cooling, size, t, rh) == pytest.approx(pue, abs=1e-12)
    assert models.wue_on_site(cooling, size, t, rh) == pytest.approx(wue, rel=1e-12)


def test_wet_bulb_is_below_dry_bulb_and_equal_when_saturated():
    assert models.wet_bulb(30, 40) < 30
    assert models.wet_bulb(20, 100) == pytest.approx(20, abs=0.5)


def test_hot_dry_air_costs_more_water_and_energy():
    for cooling in models.COOLINGS:
        assert models.wue_on_site(cooling, "medium", 35, 20) > models.wue_on_site(
            cooling, "medium", 5, 90
        )
        assert models.pue(cooling, "medium", 35, 20) > models.pue(cooling, "medium", 5, 90)


def test_weather_index_bounds():
    assert models.weather_index(-10, 100) == pytest.approx(0, abs=0.02)
    assert models.weather_index(45, 5) == pytest.approx(1)


def test_unknown_cooling_or_size():
    with pytest.raises(ValueError, match="cooling"):
        models.pue("evaporative", "medium", 20, 50)  # an alias, resolved by sites.py
    with pytest.raises(ValueError, match="size"):
        models.wue_on_site("air", "huge", 20, 50)


MIX = {
    "nuclear": 40000,
    "hydro": 5000,
    "wind": 6000,
    "solar": 1000,
    "gas": 3000,
    "unknown": 100,
    "hydro discharge": 800,
    "coal": 0,
}


def test_water_intensity_matches_the_reference():
    assert models.water_intensity(MIX) == pytest.approx(2.1361818181818184, rel=1e-12)
    assert models.water_intensity(MIX, hydro_water_scale=0.5) == pytest.approx(1.318, rel=1e-12)


def test_water_intensity_ignores_storage_unknown_and_missing_values():
    base = models.water_intensity({"wind": 1, "gas": 1})
    assert models.water_intensity({"wind": 1, "gas": 1, "battery discharge": 5}) == base
    assert models.water_intensity({"wind": 1, "gas": 1, "unknown": 5, "oil": None}) == base
    assert base == pytest.approx((5 + 210) / 2 / 1000)


def test_water_intensity_of_an_empty_mix():
    with pytest.raises(ValueError):
        models.water_intensity({"unknown": 10, "hydro discharge": 3})
