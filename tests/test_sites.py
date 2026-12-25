import pytest

from dcprofiler.sites import read_sites, size_from


def write(tmp_path, text):
    path = tmp_path / "sites.csv"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_minimal_file_takes_the_defaults(tmp_path):
    (site,) = read_sites(write(tmp_path, "name,lat,lon\nA,48.85,2.35\n"))
    assert (site.id, site.name, site.latitude, site.longitude) == ("1", "A", 48.85, 2.35)
    assert (site.cooling, site.size, site.zone, site.wue_scale) == ("hybrid", "medium", None, 1)
    assert site.extra == {}


def test_aliases_case_and_extra_columns(tmp_path):
    text = (
        "Datacenter_Name,ID,Latitude,Longitude,Cooling_Profile,SIZE_PROFILE,zone,wue_scale,city\n"
        "Roubaix,90001,50.6942,3.1746,direct_liquid,Hyperscale,FR,1.53,Roubaix\n"
    )
    (site,) = read_sites(write(tmp_path, text))
    assert site.id == "90001" and site.cooling == "direct_liquid" and site.size == "hyperscale"
    assert site.zone == "FR" and site.wue_scale == pytest.approx(1.53)
    assert site.extra == {"city": "Roubaix"}


def test_cooling_aliases(tmp_path):
    text = (
        "name,lat,lon,cooling\na,0,0,free_cooling\nb,0,0,EVAPORATIVE\nc,0,0,water_cooled_chiller\n"
    )
    assert [s.cooling for s in read_sites(write(tmp_path, text))] == ["air", "water", "water"]


def test_size_inferred_from_servers_or_floor_area(tmp_path):
    text = "name,lat,lon,servers,building_sqm\na,0,0,30000,100\nb,0,0,,300\nc,0,0,,8425\nd,0,0,,\n"
    sizes = [s.size for s in read_sites(write(tmp_path, text))]
    assert sizes == ["hyperscale", "small", "large", "medium"]
    assert size_from(None, 4645) == "medium" and size_from(None, 9291) == "hyperscale"
    assert size_from(100, None) is None


@pytest.mark.parametrize(
    "text,message",
    [
        ("name,lon\nA,2\n", "latitude"),
        ("name,lat,lon\nA,95,2\n", "latitude"),
        ("name,lat,lon\nA,x,2\n", "not a number"),
        ("name,lat,lon,cooling\nA,1,2,magic\n", "cooling"),
        ("name,lat,lon,size\nA,1,2,huge\n", "size"),
        ("name,site,lat,lon\nA,B,1,2\n", "keep one"),
        ("id,name,lat,lon\n1,A,1,2\n1,B,1,2\n", "duplicate"),
    ],
)
def test_errors(tmp_path, text, message):
    with pytest.raises(ValueError, match=message):
        read_sites(write(tmp_path, text))
