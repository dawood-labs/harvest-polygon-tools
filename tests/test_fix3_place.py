"""A layer without .prj: never moved to an older system, in every position over the edge of L1; two UTM zones and two datums at
once (synthetic data only, open sea). Run: python -m pytest -q tests/test_fix3_place.py"""
import sys
from pathlib import Path

import numpy as np
import pyproj
import pytest
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import harvest_stats_excel as hs  # noqa: E402
import preprocess_classified as pc  # noqa: E402
from test_cloud_and_checks import run, warnings_of  # noqa: E402
from test_fix_shared_place import SEA, X0, Y0, cells, land81, no_prj, place_lines  # noqa: E402
from test_fixed_inputs import fixes, result, save  # noqa: E402
from test_postprocess_remaining import quiet  # noqa: E402
from test_units_geometry_formats import exits  # noqa: E402

SIDE = {"W": (-1, 1), "E": (3, 1), "S": (1, -1), "N": (1, 3), "SW": (-1, -1), "SE": (3, -1), "NW": (-1, 3), "NE": (3, 3), "inside": (1, 1)}


def box(x, y, w, h):
    return shapely.box(X0 + x, Y0 + y, X0 + x + w, Y0 + y + h)


@pytest.mark.parametrize("degrees", [False, True])
def test_cloud_over_every_edge(tmp_path, degrees):
    """The same result as with the .prj, no WARNING about the place."""
    l1 = save(tmp_path / "l1.shp", cells(8), crs=SEA)                                                   # 3.2 x 3.2 km
    f = save(tmp_path / "f.shp", cells(8, keep=lambda i, j: (i + j) % 4), crs=SEA)
    for k, (i, j) in SIDE.items():
        g = np.array([box(1050 * i + 550 * (i < 0) + 50, 1050 * j + 550 * (j < 0) + 50, 900, 900)], dtype=object)
        c = save(tmp_path / f"c{k}.shp", pc.project_geoms(g, SEA, 4326) if degrees else g, crs="EPSG:4326" if degrees else SEA)
        a, t0 = run(f, l1, tmp_path / f"a{k}.gpkg", cloud=c, utm="47N")
        b, txt = run(f, l1, tmp_path / f"b{k}.gpkg", cloud=no_prj(c), utm="47N")
        assert result(tmp_path / f"a{k}.gpkg") == result(tmp_path / f"b{k}.gpkg"), k
        assert not place_lines(txt) and warnings_of(txt) == warnings_of(t0), (k, txt)
        assert len([x for x in fixes(txt) if "WGS 84" in x and "which puts it on the other layers" in x and "only one" not in x]) == 1, txt


@pytest.mark.parametrize("dx, dy, said", [(0, 0, 0), (516, -353, 1), (-516, 353, 0), (40, 0, 0)])
def test_final_over_the_edge_stays_where_it_is(tmp_path, dx, dy, said):
    """FINAL must lie in L1: when an older system would do that and this one does not, it is said; it is never moved."""
    l1 = save(tmp_path / "l1.shp", [shapely.box(X0, Y0, X0 + 6000, Y0 + 6000)], crs=SEA)
    g = [shapely.box(X0 + dx + 1500 * i, Y0 + dy + 1500 * j, X0 + dx + 1500 * i + 1500, Y0 + dy + 1500 * j + 1500) for i in range(4) for j in range(4)]
    f = save(tmp_path / "f.shp", g, crs=SEA)
    run(f, l1, tmp_path / "a.gpkg", utm="47N")
    _, txt = run(no_prj(f), l1, tmp_path / "b.gpkg", utm="47N")
    assert result(tmp_path / "a.gpkg") == result(tmp_path / "b.gpkg")
    lines = place_lines(txt)
    assert len(lines) == said and all("Indian" in x and "would lie on the L1" in x for x in lines), txt
    assert not any("Indian" in x for x in fixes(txt))


def test_no_word_about_layers_that_need_not_lie_inside():
    """A cloud, a boundary and a raster hang over the edge of L1 as a rule."""
    inner = {a for a, _ in pc.INSIDE}
    assert inner == {"FINAL", "previous report", pc.CHECKED, "report"}


# ---------------------------------------------------------------- two zones and two datums
def test_two_zones_and_two_datums(tmp_path):
    """L1 in Indian 1975 zone 47, FINAL in WGS 84 with the label of zone 48: the zone of L1, and each its own datum."""
    left = cells(8, keep=lambda i, j: (i + j) % 4)
    l1 = save(tmp_path / "l1.gpkg", pc.project_geoms(np.array(cells(8), dtype=object), SEA, "EPSG:24047"), crs="EPSG:24047", driver="GPKG")
    f = save(tmp_path / "f.gpkg", left, crs="EPSG:32648", driver="GPKG")
    _, txt = run(f, l1, tmp_path / "o.gpkg", utm="47N")
    w = [x for x in warnings_of(txt) if "zone" in x]
    assert len(w) == 1 and "says UTM zone 48N" in w[0] and "read in 47N" in w[0], txt
    assert "two datums (WGS 84 and Indian 1975): each keeps its own" in w[0]
    assert pyproj.CRS(pc.fixed_crs(f)).to_epsg() == 32647
    assert land81(tmp_path / "o.gpkg").symmetric_difference(shapely.union_all(np.array(left, dtype=object))).area < 2000


def test_raster_with_another_zone_and_another_datum(tmp_path):
    l1 = save(tmp_path / "l1.gpkg", pc.project_geoms(np.array(cells(8), dtype=object), SEA, "EPSG:24047"), crs="EPSG:24047", driver="GPKG")
    b = (X0 - 1000, Y0 - 1000, X0 + 4500, Y0 + 4500)
    moved, txt = quiet(pc.settle_crs, [(l1, "L1")], [("raster", "EPSG:32648", b)])
    w = warnings_of(txt)
    assert pyproj.CRS(moved["raster"]).to_epsg() == 32647 and len(w) == 1 and not fixes(txt)
    assert "UTM zone 48N" in w[0] and "UTM zone 47N" in w[0] and "two datums (WGS 84 and Indian 1975)" in w[0] and "on a map" in w[0]
    pc.take_fixed()
    moved, txt = quiet(pc.settle_crs, [(save(tmp_path / "g.gpkg", cells(8), crs=SEA, driver="GPKG"), "L1")], [("raster", "EPSG:32648", b)])
    assert pyproj.CRS(moved["raster"]).to_epsg() == 32647 and "two datums" not in txt and len(warnings_of(txt)) == 1
    pc.take_fixed()
    assert quiet(pc.settle_crs, [(l1, "L1")], [("raster", SEA, b)]) == ({}, "")                       # only two datums: both are right


@pytest.mark.parametrize("report, boundary, line, datums", [(SEA, SEA, 0, 0), (SEA, "EPSG:24047", 0, 0), ("EPSG:32648", SEA, 1, 0), ("EPSG:32648", "EPSG:24047", 1, 1)])
def test_two_zones_in_the_workbook_tool(tmp_path, report, boundary, line, datums):
    g = np.array(cells(8), dtype=object)
    b = save(tmp_path / "b.gpkg", pc.project_geoms(g, SEA, boundary) if boundary != SEA else g, crs=boundary, driver="GPKG",
             fields={"name": np.array([f"U{i}" for i in range(64)], dtype=object)})
    r = save(tmp_path / "r.gpkg", g, crs=report, driver="GPKG", fields={"predicted": np.array([81, 82] * 32, np.int32)})
    code, txt = exits(hs.main, ["--boundary", str(b), "--levels", "name", "--report", str(r), "--date", "2026-01-10", "--out",
                                str(tmp_path / "w.xlsx"), "--workers", "1"])
    w = warnings_of(txt)
    assert code == 0 and len(w) == line == len(fixes(txt)) and ("two datums" in " ".join(w)) == bool(datums), txt
    assert not w or "says UTM zone 47N" in w[0] and "read in 48N" in w[0] and "on a map" in w[0]


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
