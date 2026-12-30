"""Where a layer lies: a missing .prj is WGS 84 or the older datum of L1, whichever puts clearly more of it on L1, and the doubt is said; latitude and longitude are exchanged only when the
order in the file is impossible; two UTM zones never stop a run that fits (synthetic data only, open sea).
Run: python -m pytest -q tests/test_fix4_place.py"""
import re
import sys
from pathlib import Path

import numpy as np
import pyproj
import pytest
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import preprocess_classified as pc  # noqa: E402
from test_cloud_and_checks import cli, run, warnings_of  # noqa: E402
from test_fix_shared_place import OLD, SEA, X0, Y0, cells, no_prj, place_lines  # noqa: E402
from test_fixed_inputs import fixes, result, save  # noqa: E402
from test_postprocess_remaining import quiet  # noqa: E402

LEFT = cells(8, keep=lambda i, j: (i + j) % 4)


def to(g, crs, src=SEA):
    return pc.project_geoms(np.array(g, dtype=object), src, crs)


def settle(*roles, known=()):
    pc.take_fixed()
    return quiet(pc.settle_crs, list(roles), list(known))[1]


def turned(g):
    return shapely.transform(np.array(g, dtype=object), lambda c: c[:, ::-1])


def degree_box(lon, lat, d=0.02):
    return shapely.box(lon, lat, lon + d, lat + d)


# ---------------------------------------------------------------- no .prj
@pytest.mark.parametrize("others, said", [(SEA, 0), (OLD, 1), ("EPSG:4240", 1), ("EPSG:32247", 0), ("EPSG:4326", 0)])
@pytest.mark.parametrize("role", ["cloud", "previous report"])
def test_a_missing_prj_is_wgs_84_and_another_datum_is_said(tmp_path, others, said, role):
    """L1 in an older datum: one WARNING with both systems, both shares and the metres between them, and no FIXED line; else one FIXED line."""
    l1 = save(tmp_path / "l1.shp", to(cells(8), others), crs=others)
    c = no_prj(save(tmp_path / "c.shp", to(cells(8)[20:44], 4326), crs="EPSG:4326"))
    txt = settle((l1, "L1"), (c, role))
    assert pyproj.CRS(pc.vector_crs(c)).to_epsg() == 4326 and len(fixes(txt)) == 1 - said, txt
    assert said or "taken as WGS 84 (EPSG:4326)" in fixes(txt)[0], txt
    w = place_lines(txt)
    assert len(w) == said == len(warnings_of(txt)) and "WGS 72" not in txt and "only one" not in txt, txt
    if said:
        assert "Indian 1975" in w[0] and "read in WGS 84" in w[0] and "100.0 % of it lies on L1" in w[0] and 200 < float(re.search(r"about ([\d,]+) m", w[0]).group(1).replace(",", "")) < 1500


@pytest.mark.parametrize("old, own", [(OLD, OLD), (OLD, "EPSG:4240"), ("EPSG:4240", "EPSG:4240")])
@pytest.mark.parametrize("role, outer", [("FINAL", "L1"), ("previous report", "L1"), (pc.CHECKED, "L1"), ("report", "boundary")])
def test_a_missing_prj_beside_an_older_l1(tmp_path, old, own, role, outer):
    """Clearly more of the layer lies in L1 in the older system of L1: taken there, and the WARNING names both. The same layer in WGS 84
    stays, with the same WARNING the other way round."""
    l1 = save(tmp_path / "l1.shp", to(cells(8), old), crs=old)
    x = no_prj(save(tmp_path / "x.shp", to(cells(8)[::2], own), crs=own))
    txt = settle((l1, outer), (x, role))
    w, on = place_lines(txt), "L1" if outer == "L1" else "the boundary"
    assert not fixes(txt) and len(w) == 1 == len(warnings_of(txt)) and "read in Indian 1975" in w[0] and f"100.0 % of it lies on {on}" in w[0], txt
    assert "in WGS 84" in w[0].split("; ")[1], txt
    assert pyproj.CRS(pc.vector_crs(x)).geodetic_crs.to_epsg() == 4240
    new = "EPSG:4326" if pyproj.CRS(own).is_geographic else SEA
    x = no_prj(save(tmp_path / "w.shp", to(cells(8)[::2], new), crs=new))
    txt = settle((l1, outer), (x, role))
    w = place_lines(txt)
    assert not fixes(txt) and len(w) == 1 == len(warnings_of(txt)) and "read in WGS 84" in w[0] and "in Indian 1975" in w[0].split("; ")[1], txt
    assert pyproj.CRS(pc.vector_crs(x)).geodetic_crs.to_epsg() == 4326, txt


def test_an_older_l1_that_does_not_fit_surely_is_said(tmp_path):
    """Part of the layer lies beside L1 in both systems: the one with the larger share is taken, with a WARNING that names the other one."""
    l1 = save(tmp_path / "l1.shp", to(cells(8), OLD), crs=OLD)
    far = [shapely.transform(g, lambda c: c + [6000, 0]) for g in cells(8)[:4]]
    x = no_prj(save(tmp_path / "x.shp", to(cells(8) + far, OLD), crs=OLD))
    txt = settle((l1, "L1"), (x, "FINAL"))
    w = place_lines(txt)
    assert not fixes(txt) and len(w) == 1 and "read in Indian 1975 / UTM zone 47N" in w[0] and "in WGS 84 / UTM zone 47N" in w[0], txt


@pytest.mark.parametrize("others, said", [(SEA, 0), (OLD, 1), ("EPSG:32247", 0)])
def test_the_same_in_metres(tmp_path, others, said):
    l1 = save(tmp_path / "l1.shp", to(cells(8), others), crs=others)
    c = no_prj(save(tmp_path / "c.shp", [cells(8)[20]], crs=SEA))
    txt = settle((l1, "L1"), (c, "cloud"))
    assert pyproj.CRS(pc.vector_crs(c)).to_epsg() == 32647 and len(fixes(txt)) == 1 - said, txt
    assert "WGS 84 / UTM zone 47N (EPSG:32647)" in (place_lines(txt) if said else fixes(txt))[0], txt
    assert len(place_lines(txt)) == said == len(warnings_of(txt)) and "WGS 72" not in txt, txt


def test_a_national_grid_is_kept_for_a_layer_without_prj(tmp_path):
    """Metres that are no UTM zone: the projection of the other layer is the one that fits."""
    l1 = save(tmp_path / "l1.shp", to(cells(8), 3857), crs="EPSG:3857")
    f = no_prj(save(tmp_path / "f.shp", to(LEFT, 3857), crs="EPSG:3857"))
    txt = settle((l1, "L1"), (f, "FINAL"))
    assert pyproj.CRS(pc.vector_crs(f)).to_epsg() == 3857 and not warnings_of(txt), txt


def test_an_l1_without_prj_beside_a_final_in_degrees_is_placed(tmp_path):
    """Metres beside degrees: the one UTM zone that puts L1 on FINAL. When none does, the end of the run names the missing .prj."""
    l1 = no_prj(save(tmp_path / "l1.shp", cells(8), crs=SEA))
    f = save(tmp_path / "f.gpkg", to(LEFT, 4326), crs="EPSG:4326", driver="GPKG")
    code, txt = cli(["--final", f, "--l1", l1, "--out", tmp_path / "o.gpkg", "--workers", "1"])
    assert code == 0 and "the L1 l1.shp has no coordinate system (.prj missing) -> taken as WGS 84 / UTM zone 47N" in " ".join(fixes(txt)), txt
    (tmp_path / "far").mkdir()
    l1 = no_prj(save(tmp_path / "far" / "l1.shp", [shapely.transform(g, lambda c: c + [0, 900000]) for g in cells(8)], crs=SEA))
    code, txt = cli(["--final", f, "--l1", l1, "--out", tmp_path / "p.gpkg", "--workers", "1"])
    last = [x for x in txt.splitlines() if x.startswith("RESULT")][-1]
    assert code == 2 and "L1" in last and ".prj missing" in last and "180 degree" not in txt and "Traceback" not in txt, txt
    settle((f, "FINAL"), (l1, "L1"))
    assert len(pc._OPEN) == 1 and all(x in pc._OPEN[0] for x in ("l1.shp", ".prj missing", "metres"))


# ---------------------------------------------------------------- latitude and longitude exchanged
def test_a_cloud_beside_l1_is_never_mirrored(tmp_path):
    """Near a place with longitude = latitude both orders lie near L1: the one in the file is kept."""
    l1 = save(tmp_path / "l1.gpkg", [degree_box(20.10, 20.20), degree_box(20.12, 20.20)], crs="EPSG:4326", driver="GPKG")
    for k, prj in enumerate((True, False)):
        c = save(tmp_path / f"c{k}.shp", [degree_box(20.21, 20.11)], crs="EPSG:4326")
        txt = settle((l1, "L1"), (c if prj else no_prj(c), "cloud"))
        assert "exchanged" not in txt, txt


@pytest.mark.parametrize("lon, lat, swapped", [(100.0, 10.0, True), (80.0, 12.0, True), (31.0, 28.0, False), (25.0, 18.0, True)])
def test_exchanged_only_when_it_is_far_away(tmp_path, lon, lat, swapped):
    """Beyond the pole, or more than 500 km from everything: exchanged. Nearer: kept as the file says."""
    l1 = save(tmp_path / "l1.gpkg", [degree_box(lon, lat), degree_box(lon + 0.02, lat)], crs="EPSG:4326", driver="GPKG")
    for k, what in enumerate(("cloud", "FINAL")):
        c = save(tmp_path / f"c{k}.gpkg", turned([degree_box(lon, lat)]), crs="EPSG:4326", driver="GPKG")
        txt = settle((l1, "L1"), (c, what))
        assert ("latitude and longitude exchanged" in txt) == swapped == bool(fixes(txt)), txt


# ---------------------------------------------------------------- two UTM zones
@pytest.mark.parametrize("label", ["EPSG:32648", "EPSG:32646", "EPSG:32634", "EPSG:32747"])
def test_a_cloud_with_a_wrong_zone(tmp_path, label):
    """It lies on L1 only in the zone of L1: read there, both zones are named, the result is the one of the right label."""
    l1, f = save(tmp_path / "l1.shp", cells(8), crs=SEA), save(tmp_path / "f.shp", LEFT, crs=SEA)
    drawn = shapely.transform(np.array([cells(8)[20], cells(8)[21]], dtype=object), lambda q: q + [15, 10])       # (no field polygon)
    good, bad = save(tmp_path / "good.shp", drawn, crs=SEA), save(tmp_path / "bad.shp", drawn, crs=label)
    _, t0 = run(f, l1, tmp_path / "a.gpkg", cloud=good, utm="47N")
    _, txt = run(f, l1, tmp_path / "b.gpkg", cloud=bad, utm="47N")
    assert result(tmp_path / "a.gpkg") == result(tmp_path / "b.gpkg")
    zone = pc._zone_label(label)
    w = [x for x in warnings_of(txt) if "zone" in x]
    assert len(w) == 1 and f"zone {zone}" in w[0] and "47N" in w[0] and "zone" not in " ".join(warnings_of(t0)), txt


def test_a_cloud_that_lies_beside_l1_in_its_own_zone_stays(tmp_path):
    l1, f = save(tmp_path / "l1.shp", cells(8), crs=SEA), save(tmp_path / "f.shp", LEFT, crs=SEA)
    c = save(tmp_path / "c.shp", shapely.transform(np.array([cells(8)[20]], dtype=object), lambda q: q + [40000, 0]), crs=SEA)
    txt = settle((l1, "L1"), (f, "FINAL"), (c, "cloud"))
    assert txt == ""


@pytest.mark.parametrize("east", [0, 1000, 1700, 2800])
def test_a_raster_with_a_wrong_zone_never_stops(tmp_path, east):
    """However little of L1 the raster covers: read in the zone of L1, with a WARNING."""
    l1 = save(tmp_path / "l1.gpkg", cells(8), crs=SEA, driver="GPKG")
    b = (X0 + east, Y0, X0 + east + 3200, Y0 + 3200)
    pc.take_fixed()
    moved, txt = quiet(pc.settle_crs, [(l1, "L1")], [("raster", "EPSG:32648", b)])
    w = warnings_of(txt)
    assert pyproj.CRS(moved["raster"]).to_epsg() == 32647 and len(w) == 1 and "48N" in w[0] and "47N" in w[0], txt
    pc.take_fixed()
    assert quiet(pc.settle_crs, [(l1, "L1")], [("raster", SEA, b)]) == ({}, "")
    assert quiet(pc.settle_crs, [(l1, "L1")], [("raster", "EPSG:32648", (X0 + 9000, Y0, X0 + 9900, Y0 + 900))]) == ({}, "")


# ---------------------------------------------------------------- the zone of the areas
@pytest.mark.parametrize("zone, words", [("47N", None), ("48N", None), ("45N", "TOO LARGE by about 5"), ("30N", "TOO LARGE by about a factor")])
def test_a_far_zone_says_how_wrong_the_areas_are(zone, words):
    b = (X0, Y0, X0 + 5000, Y0 + 5000)
    note = pc.area_crs_notes(pyproj.CRS(f"EPSG:326{zone[:2]}"), SEA, b)[1]
    assert (note is None) == (words is None)
    if words:
        true = pyproj.Proj(f"EPSG:326{zone[:2]}").get_factors(*pc.data_centre(SEA, b)[:2]).areal_scale
        said = re.search(r"about (?:a factor )?(\d+\.\d)", note).group(1)
        assert words in note and "zone label is wrong and must be corrected" in note
        assert abs(float(said) - (true if "factor" in note else 100 * (true - 1))) < 0.06


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
