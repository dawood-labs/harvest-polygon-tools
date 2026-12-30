"""Tool 1, checks of the raster: band choice, mask of the raster, cells that are no number, coordinate system and UTM
zone, one-cell rasters, and lines that say what really happened (synthetic coordinates only).
Run: python -m pytest -q tests/test_fix_tool1_raster.py"""
import re
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest
import rasterio
import shapely
from rasterio.enums import ColorInterp
from rasterio.transform import from_origin

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_raster_checks import (CELL, N, PX, X0, Y0, acres_in, box, cli, good, layer, lines, pc, raster,  # noqa: E402, F401
                                shapes_of)


def acres(path):
    return sum(a for _, a in shapes_of(path))


def codes(a):
    return np.where(a == 1, 81, 82).astype(np.uint8)


def image():
    return np.random.default_rng(0).integers(0, 255, (N, N)).astype(np.uint8)


# ---------------------------------------------------------------- bands
def test_mask_beside_a_class_map_is_not_the_cane(good):  # noqa: F811
    d, a, l1, want = good
    some = np.ones_like(a)
    some[:, :20] = 0
    for k, m in enumerate((np.ones_like(a), some)):
        r = raster(d / f"m{k}.tif", np.stack([codes(a), m]))
        code, txt = cli(r, l1, d / f"m{k}.gpkg")
        e = lines(txt, "ERROR")[0]
        if k:                                              # band 1 has no cell with the value 1, this one can be a map of valid data
            assert code == 2 and "Band 1 holds the values 81, 82" in e and "band 2 holds only 0, 1" in e and not (d / f"m{k}.gpkg").exists()
            continue
        assert code == 2 and "(band 1 of 2) has no cell with the value 1. Values found: " in e and "--cane-value" in e
        assert f"81 ({100 * (a == 1).mean():.1f} %)" in e and "Band 2 has the value 1" in e and not (d / f"m{k}.gpkg").exists()
        code, txt = cli(r, l1, d / f"n{k}.gpkg", "--cane-value", "81")
        assert code == 0 and shapes_of(d / f"n{k}.gpkg") == want
    some[:, :30] = 0
    code, txt = cli(raster(d / "both.tif", np.stack([codes(a), some])), l1, d / "both.gpkg", "--cane-value", "81")
    assert code == 0 and shapes_of(d / "both.gpkg") == want and not lines(txt, "WARNING")


def test_mask_as_the_first_band(good):  # noqa: F811
    d, a, l1, want = good
    ones = np.ones_like(a)
    cli(raster(d / "one.tif", ones), l1, d / "one.gpkg")
    code, txt = cli(raster(d / "a.tif", np.stack([ones, a])), l1, d / "a.gpkg")       # cane in every cell is still band 1
    assert code == 0 and shapes_of(d / "a.gpkg") == shapes_of(d / "one.gpkg") and "band 1 is used" in lines(txt, "WARNING")[0]
    code, txt = cli(raster(d / "b.tif", np.stack([ones, codes(a)])), l1, d / "b.gpkg")
    assert code == 0 and "band 2 looks like a class map (values 81, 82)" in lines(txt, "WARNING")[0] and not lines(txt, "FIXED")
    some = ones.copy()
    some[:9] = 0
    code, txt = cli(raster(d / "c.tif", np.stack([some, codes(a)])), l1, d / "c.gpkg")
    assert code == 0 and "RESULT: OK WITH WARNINGS" in txt and "band 2 looks like a class map (values 81, 82)" in lines(txt, "WARNING")[0]


def test_image_with_a_mask_band(good):  # noqa: F811
    d, a, l1, want = good
    code, txt = cli(raster(d / "a.tif", np.stack([image(), np.ones_like(a)])), l1, d / "a.gpkg")
    assert code == 2 and "looks like an image" in lines(txt, "ERROR")[0]
    cane = (a == 1).astype(np.uint8)                              # a cane map of 0 and 1, or a map of valid data
    code, txt = cli(raster(d / "b.tif", np.stack([image(), cane])), l1, d / "b.gpkg")
    assert code == 2 and "Band 1 holds an image" in lines(txt, "ERROR")[0] and "only a map of valid data" in lines(txt, "ERROR")[0]
    code, txt = cli(raster(d / "c.tif", np.stack([image(), a, np.ones_like(a)])), l1, d / "c.gpkg")
    assert code == 2 and "but bands 2, 3 are" in lines(txt, "ERROR")[0]         # two other bands with the value: never chosen


# ---------------------------------------------------------------- empty cells
def masked(path, a, mask, **kw):
    with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=kw.pop("inside", True)):
        raster(path, a)
        with rasterio.open(path, "r+") as o:
            o.write_mask(mask)
    return path


@pytest.mark.parametrize("flags", [(), ("--no-filter",), ("--tile-size", "37", "--processes", "2", "--threads", "1")])
@pytest.mark.parametrize("inside", [True, False])
def test_mask_of_the_raster_counts_like_nodata(good, inside, flags):  # noqa: F811
    d, a, l1, _ = good
    seen = np.ones((N, N), bool)
    seen[60:90] = False
    seen[20, 20] = False                                                       # a single cell stays empty too
    code, ref = cli(raster(d / "ref.tif", np.where(seen, a, 0).astype(np.uint8), nodata=0), l1, d / "ref.gpkg", *flags)
    w = lines(ref, "WARNING")
    assert len(w) == 1 and abs(acres_in(w[0]) - (30 * 190 + 1) * CELL) < 0.01
    for v in (1, 0):                                                           # cane, or nothing, under the mask
        code, txt = cli(masked(d / f"m{v}.tif", np.where(seen, a, v).astype(np.uint8), seen, inside=inside), l1,
                        d / f"m{v}.gpkg", *flags)
        assert code == 0 and shapes_of(d / f"m{v}.gpkg") == shapes_of(d / "ref.gpkg")
        assert lines(txt, "WARNING") == w and "RESULT: OK WITH WARNINGS" in txt


def test_mask_that_leaves_nothing_out(good):  # noqa: F811
    d, a, l1, want = good
    code, txt = cli(masked(d / "m.tif", a, np.ones((N, N), bool)), l1, d / "m.gpkg")
    assert code == 0 and shapes_of(d / "m.gpkg") == want and "RESULT: OK\n" in txt and not lines(txt, "WARNING")
    code, txt = cli(masked(d / "z.tif", a, np.zeros((N, N), bool)), l1, d / "z.gpkg")
    assert code == 2 and "only empty (no data) cells" in txt


def test_transparency_band(good):  # noqa: F811
    d, a, l1, want = good
    clear = np.full((N, N), 255, np.uint8)
    clear[60:90] = 0

    def make(name, bands):
        p = raster(d / name, np.stack(bands))
        with rasterio.open(p, "r+") as o:
            o.colorinterp = [ColorInterp.gray] + [ColorInterp.undefined] * (len(bands) - 2) + [ColorInterp.alpha]
        return p
    code, txt = cli(make("t.tif", [a, clear]), l1, d / "t.gpkg")
    w = lines(txt, "WARNING")
    assert code == 0 and len(w) == 1 and "have no image data" in w[0] and abs(acres_in(w[0]) - 30 * 190 * CELL) < 0.01
    cli(raster(d / "ref.tif", np.where(clear > 0, a, 0).astype(np.uint8), nodata=0), l1, d / "ref.gpkg")
    assert shapes_of(d / "t.gpkg") == shapes_of(d / "ref.gpkg")
    half = np.where(a == 1, 90, 3).astype(np.uint8)              # partly transparent: there is an image
    code, txt = cli(make("o.tif", [a, half]), l1, d / "o.gpkg")
    assert code == 0 and shapes_of(d / "o.gpkg") == want and not lines(txt, "WARNING")


@pytest.mark.parametrize("nodata", [float("nan"), None])
def test_single_cell_without_a_number_stays_empty(good, nodata):  # noqa: F811
    d, _, l1, _ = good
    b = np.ones((N, N), np.uint8)
    b[150:] = 3
    b[40, 40] = b[70, 90] = 0
    cli(raster(d / "i.tif", b, nodata=0), l1, d / "i.gpkg")
    f = b.astype("float32")
    f[b == 0] = np.nan
    code, txt = cli(raster(d / "f.tif", f, nodata=nodata), l1, d / "f.gpkg")
    assert code == 0 and shapes_of(d / "f.gpkg") == shapes_of(d / "i.gpkg")
    assert abs(acres(d / "f.gpkg") - (145 * 190 - 2) * CELL) < 0.002


def test_threads_never_share_a_prepared_shape(good, monkeypatch):  # noqa: F811
    """Two threads that used the same prepared L1 shape ended the program without a message (many scattered empty cells)."""
    d, a, _, _ = good
    b = a.copy()
    b[np.random.default_rng(1).random(b.shape) < 0.05] = 0
    r, l1 = raster(d / "s.tif", b, nodata=0), np.array([box(5, 5, 195, 195)], dtype=object)
    used, real = [], pc.clip_pieces
    monkeypatch.setattr(pc, "clip_pieces", lambda comps, shapes, tree: used.append(shapes) or real(comps, shapes, tree))
    wins = [(i, j, i + 50, j + 50) for i in range(0, N, 50) for j in range(0, N, 50)]
    got = pc._empty_pieces(r, dict(cane_value=1), l1, wins, from_origin(X0, Y0, PX, PX), 4)
    every = [id(g) for shapes in used for g in shapes] + [id(l1[0])]
    assert len(used) == 16 and len(set(every)) == len(every)
    assert abs(shapely.area(got).sum() / pc.ACRE_M2 - (b[5:195, 5:195] == 0).sum() * CELL) < 1e-6


# ---------------------------------------------------------------- place
def test_two_utm_zones_that_contradict_each_other(good):  # noqa: F811
    d, a, l1, want = good
    fits = layer(d / "l32.gpkg", [box(5, 5, 100, 195), box(100, 5, 195, 195)], "EPSG:32632")
    stray = layer(d / "far.gpkg", [box(10 * i, 5, 10 * i + 9, 195) for i in range(1, 9)] + [
        shapely.transform(box(0, 0, 9, 9), lambda c: c + [-5e5, 3e6])], "EPSG:32632")
    for k, (r, layer1) in enumerate(((raster(d / "z.tif", a, crs="EPSG:32632"), l1), (d / "good.tif", fits), (d / "good.tif", stray))):
        code, txt = cli(r, layer1, d / f"o{k}.gpkg", *(["--utm", "32N"] if k else []))
        w = lines(txt, "WARNING")[0]
        assert code == 0 and "zone 31N" in w and "zone 32N" in w and "nothing here says which one. L1 is trusted" in w
        assert not lines(txt, "FIXED") and (abs(acres(d / f"o{k}.gpkg") - sum(x for _, x in want)) < 0.01 or layer1 == stray)
    real = pc.project_geoms(np.array([box(5, 5, 100, 195), box(100, 5, 195, 195)], dtype=object), pc.pyproj.CRS("EPSG:32631"),
                            pc.pyproj.CRS("EPSG:32632"))
    code, txt = cli(d / "good.tif", layer(d / "ok.gpkg", real, "EPSG:32632"), d / "ok_out.gpkg")
    assert code == 0 and "RESULT: OK\n" in txt and abs(acres(d / "ok_out.gpkg") - sum(x for _, x in want)) < 0.05
    code, txt = cli(d / "good.tif", layer(d / "else.gpkg", [box(5000, 5, 5100, 195)]), d / "p.gpkg")
    assert code == 2 and "do not cover the same place" in txt


def test_raster_with_a_false_label(good):  # noqa: F811
    d, a, l1, want = good
    code, txt = cli(raster(d / "m.tif", a, crs="EPSG:4326"), l1, d / "m.gpkg", "--tile-size", "64", "--processes", "2")
    f = lines(txt, "FIXED")
    assert code == 0 and shapes_of(d / "m.gpkg") == want and len(f) == 1 and "RESULT: OK (1 problem fixed)" in txt
    assert "says it is in degrees, but its coordinates are not degrees -> " in f[0] and "EPSG:32631) of L1 is used" in f[0]
    far = layer(d / "far.gpkg", [box(5000, 5, 5100, 195)])
    code, txt = cli(d / "m.tif", far, d / "x.gpkg")
    e = lines(txt, "ERROR")[0] if lines(txt, "ERROR") else txt
    assert code == 2 and "says it is in degrees" in e and "180 degree" not in txt and "Assign Projection" in e
    # degrees with a label in metres, and with none
    tf = from_origin(4.0, 1.0, 1e-4, 1e-4)
    deg = [shapely.box(4 + 5e-4, 1 - 195e-4, 4 + 195e-4, 1 - 5e-4)]
    ld = layer(d / "deg.gpkg", deg, "EPSG:4326")
    lu = layer(d / "utm.gpkg", pc.project_geoms(shapely.segmentize(np.array(deg, dtype=object), 1e-4), pc.pyproj.CRS(4326),
                                                pc.zone_crs(31, True)))
    assert cli(raster(d / "r.tif", a, crs="EPSG:4326", tf=tf), ld, d / "r.gpkg")[0] == 0
    for k, (crs, layer1) in enumerate((("EPSG:32631", ld), (None, ld), (None, lu), ("EPSG:32631", lu))):
        code, txt = cli(raster(d / f"d{k}.tif", a, crs=crs, tf=tf), layer1, d / f"d{k}.gpkg")
        assert code == 0 and len(lines(txt, "FIXED")) == 1 and "EPSG:4326" in lines(txt, "FIXED")[0], txt
        assert abs(acres(d / f"d{k}.gpkg") - acres(d / "r.gpkg")) < 0.01


# ---------------------------------------------------------------- fields between the cell centres
def narrow():
    return [shapely.box(X0 + (10 * k + 0.6) * PX, Y0 - 190 * PX, X0 + (10 * k + 0.9) * PX, Y0 - 10 * PX) for k in range(1, 19)]


def test_fields_between_the_cell_centres(good):  # noqa: F811
    d, a, _, _ = good
    l1 = layer(d / "n.gpkg", narrow())
    code, txt = cli(raster(d / "r.tif", np.ones((N, N), np.uint8)), l1, d / "o.gpkg")
    want = sum(g.area for g in narrow()) / pc.ACRE_M2
    assert code == 0 and "RESULT: OK\n" in txt and not lines(txt, "WARNING") and abs(acres(d / "o.gpkg") - want) < 0.01
    b = np.ones((N, N), np.uint8)
    b[100:] = 0                                                       # half of these fields has no image: it must be said
    code, txt = cli(raster(d / "e.tif", b, nodata=0), l1, d / "e.gpkg")
    w = lines(txt, "WARNING")
    assert code == 0 and len(w) == 1 and "(50.0 %) have no image data" in w[0] and abs(acres_in(w[0]) - want / 2) < 0.01
    code, txt = cli(raster(d / "none.tif", np.eye(N, dtype=np.uint8) * (np.arange(N) < 60)), layer(d / "f.gpkg", [box(5, 100, 50, 190)]),
                    d / "none.gpkg", "--no-filter")
    for _ in range(2):                                                # also when the file is already up to date
        assert code == 0 and "none of it lies inside L1: the result is empty" in lines(txt, "WARNING")[0]
        code, txt = cli(d / "none.tif", d / "f.gpkg", d / "none.gpkg", "--no-filter")
    assert "already up to date" in txt


# ---------------------------------------------------------------- lines
def test_loss_when_the_filter_adds_cane(good):  # noqa: F811
    d, _, _, _ = good
    b = np.ones((N, N), np.uint8)
    b[::3, ::3] = 2                                                                # single gaps: the filter closes them
    small = [box(r, c, r + 2, c + 2) for r in range(10, 190, 4) for c in range(10, 190, 4)]
    code, txt = cli(raster(d / "b.tif", b), layer(d / "s.gpkg", small + [box(1, 1, 8, 199)]),
                    d / "o.gpkg")
    w = lines(txt, "WARNING")
    assert code == 0 and len(w) == 1 and "--no-filter" not in w[0] and "Use --keep-slivers" in w[0]
    gone, whole, n, added = (float(x.replace(",", "")) for x in re.search(
        r"minimum size removed ([\d,.]+) of ([\d,.]+) acres of cane .* in ([\d,]+) small pieces; the filter had added "
        r"([\d,.]+) acres", w[0]).groups())
    assert n == len(small) and abs(gone - 4 * CELL * n) < 0.01 and added > 0
    assert abs(whole - gone - acres(d / "o.gpkg")) < 0.002


def test_same_raster_again(good):  # noqa: F811
    d, a, l1, _ = good
    said = "this is the same raster as in the run of"
    code, txt = cli(d / "good.tif", l1, d / "r2.gpkg")                              # only the output name is new
    w = lines(txt, "WARNING")
    assert code == 0 and len(w) == 1 and said in w[0] and "(good_out.gpkg); only the output name is new" in w[0]
    assert "RESULT: OK WITH WARNINGS" in txt
    code, txt = cli(d / "good.tif", l1, d / "r3.gpkg", "--min-acres", "0.3")        # a setting changed: it has a reason
    assert not lines(txt, "WARNING") and said in lines(txt, "NOTE")[0] and "RESULT: OK\n" in txt
    shutil.copy(d / "good.tif", d / "new_date.tif")                                 # a copy under the name of a new report
    code, txt = cli(d / "new_date.tif", l1, d / "r4.gpkg")
    assert "new_date.tif is a copy of good.tif" in lines(txt, "WARNING")[0]
    b = a.copy()
    b[150, 150] ^= 5
    code, txt = cli(raster(d / "other.tif", b), l1, d / "r5.gpkg")
    assert said not in txt and "RESULT: OK\n" in txt


# ---------------------------------------------------------------- very small rasters
def test_raster_of_one_cell(good):  # noqa: F811
    d, _, l1, _ = good
    want = 190 * 190 * CELL
    for k, (rows, cols) in enumerate(((1, 1), (1, 3), (3, 3))):
        r = raster(d / f"r{k}.tif", np.ones((rows, cols), np.uint8), tf=from_origin(X0, Y0, N * PX / cols, N * PX / rows))
        code, txt = cli(r, l1, d / f"r{k}.gpkg", "--tile-size", "2")
        assert code == 0 and "Traceback" not in txt and abs(acres(d / f"r{k}.gpkg") - want) < 0.01


def test_parts_of_a_tile():
    for w in ((0, 0, 1, 1), (3, 4, 4, 9), (3, 4, 8, 5), (0, 0, 2, 2), (5, 5, 12, 16)):
        parts = pc.split4(w)
        assert sum((r1 - r0) * (c1 - c0) for r0, c0, r1, c1 in parts) == (w[2] - w[0]) * (w[3] - w[1])
        assert all(r1 > r0 and c1 > c0 for r0, c0, r1, c1 in parts) and len(set(parts)) == len(parts)


def test_row_of_cells_that_does_not_fit_in_memory(good, monkeypatch):  # noqa: F811
    d, _, l1, _ = good
    r = raster(d / "r.tif", np.ones((1, 8), np.uint8), tf=from_origin(X0, Y0, N * PX / 8, N * PX))
    monkeypatch.setenv("PREPROCESS_TEST_MEMFAIL", "0_0_1_8")
    code, txt = cli(r, l1, d / "o.gpkg", "--tile-size", "100")
    assert code == 0 and "2 sub-tile(s)" in txt and abs(acres(d / "o.gpkg") - 190 * 190 * CELL) < 0.01
