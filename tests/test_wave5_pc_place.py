"""Where an input without a coordinate system lies when two readings are possible: the share on L1 decides, FIXED alone only when the
other reading is ruled out, metres beside degrees take the one UTM zone that fits, vectors and rasters alike; and the shift line
(synthetic data only, open sea). Run: python -m pytest -q tests/test_wave5_pc_place.py"""
import re
import sys
from pathlib import Path

import numpy as np
import pyproj
import pytest
import rasterio
import shapely
from rasterio.transform import from_origin

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import preprocess_classified as pc  # noqa: E402
from test_cloud_and_checks import warnings_of  # noqa: E402
from test_fix4_place import settle, to, turned  # noqa: E402
from test_fix_shared_place import OLD, SEA, X0, Y0, cells, no_prj, place_lines  # noqa: E402
from test_fixed_inputs import fixes, save  # noqa: E402
from test_postprocess_remaining import quiet  # noqa: E402

DEG, OLD_DEG = "EPSG:4326", "EPSG:4240"


def over_the_edge(out, side="E"):
    """Three fields of 400 x 300 m of which the part `out` lies beside the block of cells(8) (3,200 m) on one side."""
    x = X0 + (3200 - 400 * (1 - out) if side == "E" else -400 * out)
    return [shapely.box(x, Y0 + 400 * j, x + 400, Y0 + 400 * j + 300) for j in range(3)]


def placed(x):
    return pyproj.CRS(pc.vector_crs(x)).to_epsg()


# ---------------------------------------------------------------- WGS 84 or the older datum of L1
@pytest.mark.parametrize("role", ["FINAL", "previous report", pc.CHECKED])
@pytest.mark.parametrize("out", [0.75, 0.5, 0.25, 0.1])
def test_a_layer_across_the_edge_of_an_older_l1(tmp_path, out, role):
    """WGS 84 puts (nearly) nothing of it on L1, the datum of L1 a part: that one, FIXED alone only under 10 %; never a stop."""
    l1 = save(tmp_path / "l1.shp", to(cells(8), OLD), crs=OLD)
    f = no_prj(save(tmp_path / "f.shp", to(over_the_edge(out), OLD), crs=OLD))
    txt = settle((l1, "L1"), (f, role))
    assert placed(f) == 24047 and len(fixes(txt)) == 1 and not warnings_of(txt), txt
    assert "taken in the system of L1: Indian 1975" in fixes(txt)[0], txt


@pytest.mark.parametrize("out", [0.1, 0.5])
def test_two_readings_that_both_fit_are_said(tmp_path, out):
    """In WGS 84 it overhangs L1, in the older datum it lies inside: the larger share is taken, and one WARNING names both."""
    l1 = save(tmp_path / "l1.shp", to(cells(8), OLD), crs=OLD)
    f = no_prj(save(tmp_path / "f.shp", over_the_edge(out), crs=SEA))
    txt = settle((l1, "L1"), (f, "FINAL"))
    w = place_lines(txt)
    assert placed(f) == 24047 and not fixes(txt) and len(w) == 1 == len(warnings_of(txt)), txt
    assert "read in Indian 1975 / UTM zone 47N (EPSG:24047), where 100.0 % of it lies on L1; in WGS 84 / UTM zone 47N (EPSG:32647), about " in w[0]
    assert f"{100 - 100 * out:.1f} % of it would lie on L1" in w[0] and 400 < float(re.search(r"about ([\d,]+) m", w[0])[1].replace(",", "")) < 800, w


def test_shares_within_five_points_stay_in_wgs_84(tmp_path):
    l1 = save(tmp_path / "l1.shp", to(cells(20), OLD), crs=OLD)
    inner = [g for g in cells(20) if X0 + 2000 <= g.bounds[0] <= X0 + 5000 and Y0 + 2000 <= g.bounds[1] <= Y0 + 5000]
    for name, g, crs, want in (("f", to(inner, OLD), OLD, 32647), ("d", to(inner, OLD_DEG), OLD_DEG, 4326)):
        f = no_prj(save(tmp_path / f"{name}.shp", g, crs=crs))
        txt = settle((l1, "L1"), (f, "FINAL"))
        assert placed(f) == want and not fixes(txt) and len(place_lines(txt)) == 1 == len(warnings_of(txt)), txt


def test_a_cloud_beside_an_older_l1_is_never_moved_silently(tmp_path):
    l1 = save(tmp_path / "l1.shp", to(cells(8), OLD), crs=OLD)
    c = no_prj(save(tmp_path / "c.shp", [shapely.box(X0 + 3300, Y0, X0 + 3900, Y0 + 900)], crs=SEA))
    txt = settle((l1, "L1"), (c, "cloud"))
    assert not fixes(txt) and len(place_lines(txt)) == 1 and "0.0 % of it would lie on L1" in place_lines(txt)[0], txt


@pytest.mark.parametrize("crs", [SEA, DEG])
def test_a_good_l1_gives_no_new_line(tmp_path, crs):
    """L1 in WGS 84: one FIXED line for the missing .prj as before. With their .prj, all inputs in the older datum: not a line."""
    l1 = save(tmp_path / "l1.shp", cells(8), crs=SEA)
    f = no_prj(save(tmp_path / "f.shp", to(cells(8)[::2], crs), crs=crs))
    txt = settle((l1, "L1"), (f, "FINAL"))
    assert len(fixes(txt)) == 1 and "taken as WGS 84" in fixes(txt)[0] and not warnings_of(txt), txt
    l1 = save(tmp_path / "o.shp", to(cells(8), OLD), crs=OLD)
    f = save(tmp_path / "g.shp", to(cells(8)[::2], OLD), crs=OLD)
    assert settle((l1, "L1"), (f, "FINAL")) == ""


# ---------------------------------------------------------------- metres beside degrees
@pytest.mark.parametrize("role, others", [("FINAL", "L1"), ("cloud", "L1"), ("L1", "FINAL"), ("boundary", "report"), ("field survey", "report")])
@pytest.mark.parametrize("prj", [True, False])
def test_metres_beside_degrees_take_the_zone_that_fits(tmp_path, role, others, prj):
    """Also when the layer in degrees has no .prj either: degrees can only be WGS 84."""
    y = save(tmp_path / "y.shp", to(cells(8), 4326), crs=DEG)
    y = y if prj else no_prj(y)
    x = no_prj(save(tmp_path / "x.shp", cells(8), crs=SEA))
    for order in (((x, role), (y, others)), ((y, others), (x, role))):
        txt = settle(*order)
        assert placed(x) == 32647 and placed(y) == 4326 and len(fixes(txt)) == 2 - prj and not warnings_of(txt), txt


def test_all_inputs_in_degrees_without_a_system(tmp_path):
    l1, f = (no_prj(save(tmp_path / f"{n}.shp", to(g, 4326), crs=DEG)) for n, g in (("l1", cells(8)), ("f", cells(8)[::2])))
    txt = settle((f, "FINAL"), (l1, "L1"))
    assert placed(l1) == placed(f) == 4326 and len(fixes(txt)) == 2 and not warnings_of(txt), txt


def test_metres_beside_an_older_l1_in_degrees(tmp_path):
    l1 = save(tmp_path / "l1.shp", to(cells(8), OLD_DEG), crs=OLD_DEG)
    f = no_prj(save(tmp_path / "f.shp", to(over_the_edge(0.5), OLD), crs=OLD))
    txt = settle((l1, "L1"), (f, "FINAL"))
    assert placed(f) == 24047 and "taken in the system of L1" in fixes(txt)[0] and not warnings_of(txt), txt


def test_a_cloud_beside_layers_of_two_zones(tmp_path):
    """It lies beside L1 in one of the two zones and 600 km away in the other: the near one, no stop."""
    l1 = save(tmp_path / "l1.shp", to(cells(8), "EPSG:32648"), crs="EPSG:32648")
    f = save(tmp_path / "f.shp", cells(8)[::2], crs=SEA)
    c = no_prj(save(tmp_path / "c.shp", [shapely.box(X0 + 3400, Y0, X0 + 4000, Y0 + 900)], crs=SEA))
    txt = settle((l1, "L1"), (f, "FINAL"), (c, "cloud"))
    assert placed(c) == 32647 and len(fixes(txt)) == 1, txt


# ---------------------------------------------------------------- the raster
def raster_case(tmp_path, l1, bounds, crs=None):
    pc.take_fixed()
    pc._SETTLED.clear()
    p = tmp_path / "r.tif"
    got, txt = quiet(pc.raster_crs, p, l1, crs and rasterio.crs.CRS.from_string(crs), rasterio.coords.BoundingBox(*bounds))
    return got.to_epsg(), txt


BOX = (X0, Y0, X0 + 3200, Y0 + 3200)


def in_crs(box, crs):
    return tuple(to([shapely.box(*box)], crs)[0].bounds)


@pytest.mark.parametrize("label", [None, DEG])
def test_a_raster_in_metres_beside_an_l1_in_degrees(tmp_path, label):
    l1 = save(tmp_path / "l1.shp", to(cells(8), 4326), crs=DEG)
    got, txt = raster_case(tmp_path, l1, BOX, label)
    assert got == 32647 and len(fixes(txt)) == 1 and "WGS 84 / UTM zone 47N (EPSG:32647) is used" in fixes(txt)[0] and not warnings_of(txt), txt
    with pytest.raises(pc.UserError, match="does not lie on L1"):
        raster_case(tmp_path, l1, (X0, Y0 + 900000, X0 + 3200, Y0 + 903200), label)


@pytest.mark.parametrize("l1_crs", [OLD, OLD_DEG])
def test_a_raster_in_the_older_datum_of_l1(tmp_path, l1_crs):
    """All of L1 lies on it in that datum, 80 % in WGS 84: read there, one WARNING. In WGS 84 it stays, with the same doubt."""
    l1 = save(tmp_path / "l1.shp", to(cells(8), l1_crs), crs=l1_crs)
    for box, want, other in ((in_crs(BOX, OLD), 24047, "WGS 84"), (BOX, 32647, "Indian 1975")):
        got, txt = raster_case(tmp_path, l1, box)
        w = warnings_of(txt)
        assert got == want and not fixes(txt) and len(w) == 1 and "the place of the raster r.tif is not certain" in w[0], txt
        assert "% of L1 lies on it; in " + other in w[0] and "about " in w[0] and "% of L1 would lie on it" in w[0], txt


def test_a_small_raster_on_a_large_l1(tmp_path):
    l1 = save(tmp_path / "l1.shp", to(cells(30), 4326), crs=DEG)
    got, txt = raster_case(tmp_path, l1, (X0 + 410, Y0 + 410, X0 + 790, Y0 + 790))
    assert got == 32647 and not warnings_of(txt), txt


@pytest.mark.parametrize("l1_deg, r_deg, turn", [(True, True, False), (True, False, False), (False, True, False), (True, False, True), (True, True, True)])
def test_neither_the_raster_nor_l1_has_a_system(tmp_path, l1_deg, r_deg, turn):
    """One of the two is in degrees: both have one place. (turn: L1 with latitude and longitude exchanged as well.)"""
    g = to(cells(8), 4326) if l1_deg else cells(8)
    l1 = no_prj(save(tmp_path / "l1.shp", turned(g) if turn else g, crs=DEG if l1_deg else SEA))
    got, txt = raster_case(tmp_path, l1, in_crs(BOX, DEG) if r_deg else BOX)
    assert got == (4326 if r_deg else 32647) and len(fixes(txt)) == 1 and not warnings_of(txt), txt
    txt = settle((l1, "L1"), known=[("raster", f"EPSG:{got}", in_crs(BOX, DEG) if r_deg else BOX)])
    assert placed(l1) == (4326 if l1_deg else 32647) and not warnings_of(txt), txt


def test_both_in_metres_without_a_system_stop(tmp_path):
    l1 = no_prj(save(tmp_path / "l1.shp", cells(8), crs=SEA))
    with pytest.raises(pc.UserError, match="L1 has none either"):
        raster_case(tmp_path, l1, BOX)


def test_an_l1_in_metres_beside_a_raster_in_degrees(tmp_path):
    """The whole tool: L1 without .prj is placed; when no zone fits, the end of the run never advises an option that cannot work."""
    x0, y0, x1, y1 = in_crs((X0 - 500, Y0 - 500, X0 + 3700, Y0 + 3700), DEG)
    with rasterio.open(tmp_path / "r.tif", "w", driver="GTiff", height=300, width=300, count=1, dtype="uint8", crs=DEG,
                       transform=from_origin(x0, y1, (x1 - x0) / 300, (y1 - y0) / 300)) as o:
        o.write(np.ones((300, 300), np.uint8), 1)

    def go(g, out):
        l1 = no_prj(save(tmp_path / "l1.shp", g, crs=SEA))
        try:
            return "", quiet(pc.run, tmp_path / "r.tif", l1, tmp_path / out, workers=2, max_memory_gb=1)[1]
        except pc.UserError as e:
            return str(e), ""
    err, txt = go(cells(8), "a.gpkg")
    assert not err and "taken as WGS 84 / UTM zone 47N" in " ".join(fixes(txt)) and not warnings_of(txt), err + txt
    err, _ = go([shapely.transform(g, lambda c: c + [0, 900000]) for g in cells(8)], "b.gpkg")
    assert ".prj missing" in err and "--assume-l1-crs" not in err and "Set CRS of Layer" in err, err


# ---------------------------------------------------------------- the shift line
@pytest.mark.parametrize("m, said", [(0, False), (3, False), (4, False), (6, True), (12, True)])
def test_a_shift_is_said_from_five_metres(tmp_path, m, said):
    l1 = save(tmp_path / "l1.shp", [g.buffer(-20) for g in cells(8)], crs=SEA)
    f = save(tmp_path / "f.shp", [shapely.transform(g.buffer(-20), lambda c: c + [m, 0]) for g in cells(8)[::2]], crs=SEA)
    w = [x for x in warnings_of(settle((l1, "L1"), (f, "FINAL"))) if "looks shifted" in x]
    assert len(w) == said and (not said or f"about {m} m to the east" in w[0]), w


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
