"""Where a layer lies when its file does not say it well: no .prj and an older datum, a wrong zone with nothing to prove it,
the shift hint, a far --utm zone (synthetic data only, open sea). Run: python -m pytest -q tests/test_fix_shared_place.py"""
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
import harvest_stats_excel as hs  # noqa: E402
import preprocess_classified as pc  # noqa: E402
from test_cloud_and_checks import cli, run, warnings_of  # noqa: E402
from test_fixed_inputs import fixes, save  # noqa: E402
from test_postprocess_remaining import B, quiet, read_out  # noqa: E402
from test_units_geometry_formats import exits, small_raster  # noqa: E402

SEA, OLD = "EPSG:32647", "EPSG:24047"                      # the same UTM zone in WGS 84 and in Indian 1975 (about 600 m apart)
X0, Y0 = 700000.0, 1100000.0
AC = pc.ACRE_M2


def cells(n, size=400, keep=lambda i, j: True):
    return [shapely.box(X0 + i * size, Y0 + j * size, X0 + (i + 1) * size, Y0 + (j + 1) * size) for i in range(n) for j in range(n)
            if keep(i, j)]


def no_prj(p):
    p.with_suffix(".prj").unlink()
    return p


def place_lines(txt):
    return [x for x in warnings_of(txt) if "is not certain" in x]


def land81(out):
    g, c, _ = read_out(out, SEA)
    return shapely.union_all(g[c == 81])


# ----------------------------------------------------------------
def test_missing_prj_of_an_older_datum_is_said_and_not_guessed(tmp_path):
    """The numbers lie in L1 only in the older system: the usual one is used all the same, and the WARNING names the older."""
    l1 = save(tmp_path / "l1.shp", cells(20), crs=SEA)
    left = cells(20, keep=lambda i, j: (i * 7 + j * 3) % 5 > 1)
    f = no_prj(save(tmp_path / "f.shp", pc.project_geoms(np.array(left, dtype=object), SEA, OLD), crs=OLD))
    res, txt = run(f, l1, tmp_path / "o.gpkg", utm="47N")
    assert "taken as WGS 84 / UTM zone 47N (EPSG:32647), which puts it on the other layers (8" in " ".join(fixes(txt))
    assert len(place_lines(txt)) == 1 and "in Indian 19" in place_lines(txt)[0] and "100.0 % of the FINAL would lie on the L1" in place_lines(txt)[0]
    named = save(tmp_path / "g.shp", pc.project_geoms(np.array(left, dtype=object), SEA, OLD), crs=OLD)       # with its .prj: right
    res, txt = run(named, l1, tmp_path / "g.gpkg", utm="47N")
    want = shapely.union_all(np.array(left, dtype=object))
    assert not place_lines(txt) and not fixes(txt) and abs(res["acres81"] - want.area / AC) < 0.5
    assert land81(tmp_path / "g.gpkg").symmetric_difference(want).area < 2000                    # 0.5 acre of 9,000: rounding


def test_missing_prj_in_the_right_place_is_certain(tmp_path):
    """Good shapes that lie on L1: the FIXED line says how much, and there is no warning."""
    l1 = save(tmp_path / "l1.shp", cells(12), crs=SEA)
    left = cells(12, keep=lambda i, j: (i * 7 + j * 3) % 5 > 1)
    f = no_prj(save(tmp_path / "f.shp", left, crs=SEA))
    _, txt = run(f, l1, tmp_path / "o.gpkg", utm="47N")
    assert "which puts it on the other layers (100.0 % of the smaller of the two lies on the L1)" in fixes(txt)[0]
    assert not warnings_of(txt)
    assert land81(tmp_path / "o.gpkg").symmetric_difference(shapely.union_all(np.array(left, dtype=object))).area < 1
    deg = no_prj(save(tmp_path / "d.shp", pc.project_geoms(np.array(left, dtype=object), SEA, 4326), crs="EPSG:4326"))
    _, txt = run(deg, l1, tmp_path / "d.gpkg", utm="47N")
    assert "taken as WGS 84 (EPSG:4326)" in fixes(txt)[0] and not warnings_of(txt)
    old = no_prj(save(tmp_path / "e.shp", pc.project_geoms(np.array(left, dtype=object), SEA, "EPSG:4240"), crs="EPSG:4240"))
    _, txt = run(old, l1, tmp_path / "e.gpkg", utm="47N")
    assert "taken as WGS 84 (EPSG:4326)" in fixes(txt)[0] and len(place_lines(txt)) == 1 and "in Indian 19" in place_lines(txt)[0]


def test_missing_prj_with_only_a_raster_needs_no_warning(tmp_path):
    """The box of a raster proves nothing for or against an older system: the FIXED line says which system is used."""
    with rasterio.open(tmp_path / "r.tif", "w", driver="GTiff", height=400, width=400, count=1, dtype="uint8", crs=SEA,
                       transform=from_origin(X0 - 1000, Y0 + 3000, 10, 10)) as o:
        o.write(np.ones((400, 400), np.uint8), 1)
    l1 = save(tmp_path / "l1.shp", cells(4), crs=SEA)
    args = ["--raster", str(tmp_path / "r.tif"), "--l1", str(l1), "--workers", "2", "--max-memory-gb", "1", "--out"]
    code, txt = exits(pc.main, args + [str(tmp_path / "a.gpkg")])
    assert code == 0 and txt.strip().endswith("RESULT: OK") and not place_lines(txt)
    code, txt = exits(pc.main, args + [str(tmp_path / "b.gpkg")]) if no_prj(l1) else None
    assert code == 0 and not warnings_of(txt) and len(fixes(txt)) == 1 and "taken as WGS 84 / UTM zone 47N (EPSG:32647)" in fixes(txt)[0]
    assert shapely.equals_exact(land81(tmp_path / "a.gpkg"), land81(tmp_path / "b.gpkg"), 0)


# ---------------------------------------------------------------- the raster and L1 name two zones
def test_raster_in_another_zone_does_not_move_l1(tmp_path):
    with rasterio.open(tmp_path / "r.tif", "w", driver="GTiff", height=400, width=400, count=1, dtype="uint8", crs="EPSG:32648",
                       transform=from_origin(X0 - 1000, Y0 + 3000, 10, 10)) as o:
        o.write(np.ones((400, 400), np.uint8), 1)
    l1 = save(tmp_path / "l1.shp", cells(4), crs=SEA)
    code, txt = exits(pc.main, ["--raster", str(tmp_path / "r.tif"), "--l1", str(l1), "--out", str(tmp_path / "a.gpkg")])
    w = warnings_of(txt)
    assert code == 0 and not fixes(txt) and len(w) == 1 and "zone 47N" in w[0] and "zone 48N" in w[0] and "on a map" in w[0]
    assert txt.strip().endswith("RESULT: OK WITH WARNINGS: read the 1 WARNING line above")
    g, _, _ = read_out(tmp_path / "a.gpkg", SEA)
    assert shapely.union_all(g).symmetric_difference(shapely.union_all(np.array(cells(4), dtype=object))).area < 1   # where L1 lies


# ----------------------------------------------------------------
def layer(p, g):
    b = shapely.bounds(np.array([g], dtype=object))
    return {"path": p, "crs": SEA, "what": "x", "fids": np.array([0]), "b": b, "box": pc.lonlat_box(SEA, b[0])}


@pytest.mark.parametrize("w, h", [(2000, 1000), (4000, 1500), (900, 3000)])
@pytest.mark.parametrize("turn", [0, 7])
def test_shift_of_one_big_field(tmp_path, w, h, turn):
    """One large field along the grid: a shift inside the search range is named right, a larger one is not named at all."""
    g = shapely.affinity.rotate(shapely.box(X0, Y0, X0 + w, Y0 + h), turn)
    y = layer(save(tmp_path / "y.shp", [g], crs=SEA), g)
    for dx, dy in ((0, 0), (12, 0), (0, -20), (30, 0), (60, 0), (100, 0), (200, 0), (300, 0), (0, 500)):
        q = shapely.transform(g, lambda c: c + [dx, dy])
        s = pc.find_shift(layer(save(tmp_path / f"x{dx}_{dy}.shp", [q], crs=SEA), q), y)
        near = 0 < max(abs(dx), abs(dy)) <= 30
        whole = abs(dx) / w + abs(dy) / h > 0.011 + 0.01 * bool(turn)            # (less than 1 % is not looked at)
        if s is not None:
            assert near and np.hypot(s[0] - dx, s[1] - dy) <= 3, (dx, dy, s)
        elif near:
            assert not whole or turn or max(abs(dx), abs(dy)) > 29, (dx, dy)


# ----------------------------------------------------------------
def test_far_utm_zone_is_a_warning_in_all_tools(tmp_path):
    r, l1 = small_raster(tmp_path)
    code, txt = exits(pc.main, ["--raster", str(r), "--l1", str(l1), "--out", str(tmp_path / "a.gpkg"), "--utm", "34N", "--workers", "2"])
    assert code == 0 and txt.count("WARNING: UTM zone 34") == 1 and "OK WITH WARNINGS" in txt
    l1 = save(tmp_path / "b.shp", [B(0, 0, 100, 200), B(100, 0, 200, 200)], fields={"name": np.array(["a", "b"], dtype=object)})
    f = save(tmp_path / "f.gpkg", [B(0, 0, 200, 190)], driver="GPKG")
    code, txt = cli(["--final", f, "--l1", l1, "--out", tmp_path / "r.gpkg", "--utm", "34N", "--workers", "2"])
    assert code == 0 and len([x for x in warnings_of(txt) if "UTM zone 34" in x]) == 1
    code, txt = exits(hs.main, ["--boundary", str(l1), "--levels", "name", "--report", str(tmp_path / "r.gpkg"), "--date", "2026-01-10",
                                "--out", str(tmp_path / "w.xlsx"), "--utm", "34N", "--workers", "2"])
    assert code == 0 and "UTM zone 34" in txt and "TypeError" not in txt and (tmp_path / "w.xlsx").is_file()
    assert quiet(pc.resolve_area_crs, "34N", pyproj.CRS("EPSG:32631"), (5e5, 1e5, 6e5, 2e5), say=False)[1] == ""


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
