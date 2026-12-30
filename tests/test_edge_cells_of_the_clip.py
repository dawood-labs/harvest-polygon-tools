"""Tool 1: cells at the border of L1 that a clip of the raster along L1 dropped take the class of the cell beside them, and
nothing else changes (synthetic data only). The clip is made with the centre rule of rasterio (geometry_mask), the expected
result with a plain loop over the cells. Run: python -m pytest -q tests/test_edge_cells_of_the_clip.py"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import pyogrio.raw
import pyproj
import pytest
import rasterio
import shapely
from rasterio.features import geometry_mask
from rasterio.transform import from_origin

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_raster_checks import PX, UTM, X0, Y0, cli, layer, lines, pc, ppr, raster, shapes_of  # noqa: E402

TF = from_origin(X0, Y0, PX, PX)
N = 60
WORD = "at the border of L1 had no class"
RAW = ("--no-filter", "--keep-slivers")


def at(r0, c0, r1, c1, turn=0.0):
    """A rectangle from cell rows / columns (parts of cells allowed), turned around its middle."""
    g = shapely.box(X0 + c0 * PX, Y0 - r1 * PX, X0 + c1 * PX, Y0 - r0 * PX)
    if not turn:
        return g
    m, (s, c) = shapely.get_coordinates(shapely.centroid(g))[0], (np.sin(np.radians(turn)), np.cos(np.radians(turn)))
    return shapely.transform(g, lambda xy: (xy - m) @ np.array([[c, s], [-s, c]]) + m)


def fields():
    """Fields that do not sit on the grid: straight, turned, side by side, overlapping, with a hole, narrow."""
    hole = shapely.difference(at(32.3, 3.4, 50.6, 21.7), at(38.2, 9.3, 43.7, 14.6))
    return [at(3.4, 3.3, 14.45, 18.6), at(3.4, 18.6, 14.45, 27.3), at(5.2, 33.1, 21.7, 51.4, 17), at(17.6, 4.2, 27.4, 22.3, -8),
            hole, at(30.2, 27.4, 47.7, 40.6, 31), at(40.3, 36.2, 54.4, 52.7), at(52.45, 5.2, 53.4, 30.4)]


def grid(n=N, seed=4):
    """Classes 1 (cane), 2 and 3 in patches of 3 x 3 cells."""
    k = np.random.default_rng(seed).choice([1, 1, 1, 2, 3], (n // 3 + 1, n // 3 + 1))
    return np.kron(k, np.ones((3, 3), int))[:n, :n].astype(np.uint8)


def clip(a, l1, empty=0, tf=TF):
    """The cells whose centre lies in L1 keep their class (what the clip of a GIS does)."""
    out = a.copy()
    out[geometry_mask(list(l1), a.shape, tf, all_touched=False)] = empty
    return out


def crop(a, tf=TF, empty=0):
    """Only the rows and columns that still hold a class: (array, transform)."""
    r, c = np.flatnonzero((a != empty).any(1)), np.flatnonzero((a != empty).any(0))
    return a[r[0]:r[-1] + 1, c[0]:c[-1] + 1], tf * rasterio.Affine.translation(c[0], r[0])


def expected(a, l1, tf=TF, empty=0):
    """(cane land, filled cells {(row, col): class}, acres of their cane) by a loop over all cells and one line around them."""
    land, (h, w) = shapely.union_all(l1), a.shape

    def cell(r, c):
        x, y = tf.c + c * tf.a, tf.f + r * tf.e
        return shapely.box(x, y + tf.e, x + tf.a, y)

    def value(r, c):
        return int(a[r, c]) if 0 <= r < h and 0 <= c < w and a[r, c] != empty else None
    got, inside = {}, {(r, c): shapely.contains_properly(land, shapely.centroid(cell(r, c)))
                       for r in range(-2, h + 2) for c in range(-2, w + 2)}
    for r in range(-1, h + 1):
        for c in range(-1, w + 1):
            if value(r, c) is not None or inside[r, c] or shapely.area(shapely.intersection(cell(r, c), land)) < 1e-3:
                continue
            for ways in (((-1, 0), (0, 1), (1, 0), (0, -1)), ((-1, 1), (1, 1), (1, -1), (-1, -1))):
                v = [value(r + i, c + j) for i, j in ways if inside[r + i, c + j] and value(r + i, c + j) is not None]
                if v:
                    rest = Counter(x for x in v if x != 1)
                    got[r, c] = 1 if 2 * v.count(1) > len(v) else min(rest, key=lambda x: (-rest[x], x))
                    break
    cane = [cell(r, c) for r in range(h) for c in range(w) if value(r, c) == 1]
    new = shapely.intersection(shapely.union_all([cell(*k) for k, v in got.items() if v == 1]), land)
    return shapely.union(shapely.intersection(shapely.union_all(cane), land), new), got, shapely.area(new) / pc.ACRE_M2


def written(path):
    g = shapely.from_wkb(pyogrio.raw.read(str(path))[2])
    return shapely.union_all(pc.project_geoms(g, "EPSG:4326", UTM)) if len(g) else shapely.Polygon()


def check(d, name, a, l1, tf=TF, flags=RAW, nodata=0, l1_file=None, make=None):
    """Run the tool and compare the land, the number of cells and the acres with the loop. Returns the text."""
    r = make(d / f"{name}.tif") if make else raster(d / f"{name}.tif", a, nodata, tf=tf)
    code, txt = cli(r, l1_file or layer(d / f"{name}_l1.gpkg", l1), d / f"{name}.gpkg", *flags)
    assert code == 0, txt
    land, got, acres = expected(a, l1, tf)
    assert shapely.area(shapely.symmetric_difference(written(d / f"{name}.gpkg"), land)) < 0.05, name
    line = [x for x in lines(txt, "FIXED") if WORD in x]
    assert len(line) == (1 if got else 0), txt
    if got:
        n, ac = re.search(r"FIXED: ([\d,]+) cells? .*: ([\d.,]+) acres more", line[0]).groups()
        assert int(n.replace(",", "")) == len(got) and abs(float(ac.replace(",", "")) - acres) < 0.002, (line, len(got), acres)
        assert len([x for x in txt.splitlines() if "filled from the cell beside" in x]) == 1, txt
    return txt


# ---------------------------------------------------------------- the rule
@pytest.mark.parametrize("cropped", [False, True])
def test_the_cane_reaches_the_border_of_l1(tmp_path, cropped):
    l1 = fields()
    a, tf = clip(grid(), l1), TF
    if cropped:
        a, tf = crop(a)
        beyond = [k for k in expected(a, l1, tf)[1] if -1 in k or k[0] == a.shape[0] or k[1] == a.shape[1]]
        assert len(beyond) > 10
    check(tmp_path, "r", a, l1, tf)


def test_beside_cane_all_cane_and_beside_other_land_none(tmp_path):
    f = at(5.4, 5.4, 20.4, 25.4, 12)
    whole = clip(np.ones((N, N), np.uint8), [f])
    check(tmp_path, "cane", whole, [f])
    assert shapely.area(shapely.difference(f, written(tmp_path / "cane.gpkg"))) < 0.05
    a = np.ones((N, N), np.uint8)
    a[:13] = 3
    a = clip(a, [f])
    assert 3 in expected(a, [f])[1].values()
    check(tmp_path, "half", a, [f])


@pytest.mark.parametrize("block", [512, 4])
def test_a_cropped_raster_without_any_empty_cell(tmp_path, monkeypatch, block):
    """One straight field, cropped to the kept cells: all four dropped sides and the corners lie beyond the raster."""
    f = at(5.6, 5.7, 20.4, 25.3)
    a = grid(seed=2)
    a[6, 6], a[19, 24] = 1, 3                                             # (two corners)
    a, tf = crop(clip(a, [f]))
    got = expected(a, [f], tf)[1]
    assert a.all() and len(got) == 2 * sum(a.shape) + 4 and {1, 2, 3} <= set(got.values())
    monkeypatch.setattr(pc, "BLOCK", block)
    for name, nodata in (("none", None), ("zero", 0)):
        check(tmp_path, name, a, [f], tf, nodata=nodata)


@pytest.mark.parametrize("cropped", [False, True])
def test_l1_in_degrees(tmp_path, cropped):
    deg = pc.project_geoms(np.array(fields(), dtype=object), UTM, "EPSG:4326")
    l1 = list(pc.project_geoms(deg, "EPSG:4326", UTM))
    a, tf = clip(grid(), l1), TF
    if cropped:
        a, tf = crop(a)
    check(tmp_path, "r", a, l1, tf, l1_file=layer(tmp_path / "deg.gpkg", deg, "EPSG:4326"))


def test_both_in_degrees(tmp_path):
    deg = pc.project_geoms(np.array(fields(), dtype=object), UTM, "EPSG:4326")
    b = shapely.total_bounds(deg)
    tf = from_origin(b[0] - 2e-4, b[3] + 2e-4, 9e-5, 9e-5)
    n = int(max(b[2] - b[0], b[3] - b[1]) / 9e-5) + 6
    a = clip(grid(n), deg, tf=tf)
    r, l1 = raster(tmp_path / "r.tif", a, 0, "EPSG:4326", tf), layer(tmp_path / "l.gpkg", deg, "EPSG:4326")
    code, txt = cli(r, l1, tmp_path / "o.gpkg", *RAW)
    assert code == 0 and WORD in txt
    g = shapely.from_wkb(pyogrio.raw.read(str(tmp_path / "o.gpkg"))[2])
    cane = []
    land = shapely.union_all(deg)
    near = {}
    for y in range(n):
        for x in range(n):
            if a[y, x] == 1:
                cane.append(shapely.box(tf.c + x * tf.a, tf.f + (y + 1) * tf.e, tf.c + (x + 1) * tf.a, tf.f + y * tf.e))
            for i, j in ((0, 1), (1, 0), (0, -1), (-1, 0)):
                if 0 <= y + i < n and 0 <= x + j < n and a[y, x] == 0 and a[y + i, x + j]:
                    near.setdefault((y, x), []).append(a[y + i, x + j] == 1)
    cane += [shapely.box(tf.c + x * tf.a, tf.f + (y + 1) * tf.e, tf.c + (x + 1) * tf.a, tf.f + y * tf.e)
             for (y, x), v in near.items() if 2 * sum(v) > len(v)]
    want = shapely.intersection(shapely.union_all(cane), land)
    # (cells filled over their corners are in the result only)
    assert shapely.area(shapely.difference(want, shapely.union_all(g))) < 1e-6 * shapely.area(want)
    assert shapely.area(shapely.union_all(g)) < 1.005 * shapely.area(want)


def test_a_border_exactly_through_the_cell_centres(tmp_path):
    """The clip keeps the centres on two sides and drops those on the other two: the dropped ones are filled."""
    f = at(5.5, 5.5, 15.5, 20.5)
    a = clip(np.ones((N, N), np.uint8), [f])
    check(tmp_path, "r", a, [f])
    assert shapely.area(shapely.difference(f, written(tmp_path / "r.gpkg"))) < 0.05


def test_overlapping_fields_and_the_count_in_other_units(tmp_path):
    l1 = [at(5.4, 5.4, 15.4, 20.4), at(5.4, 12.4, 15.4, 30.4)]
    a = clip(np.ones((N, N), np.uint8), l1)
    txt = check(tmp_path, "r", a, l1)
    acres = expected(a, l1)[2]
    code, ha = cli(tmp_path / "r.tif", tmp_path / "r_l1.gpkg", tmp_path / "h.gpkg", *RAW, "--unit", "hectares")
    v = float(re.search(r": ([\d.]+) hectares more remaining cane", ha).group(1))
    assert code == 0 and abs(v - acres * pc.ACRE_M2 / 1e4) < 0.001 and "acres more remaining cane" in txt


# ---------------------------------------------------------------- the ways a raster says "empty"
@pytest.mark.parametrize("kind", ["nodata", "signed", "nan", "transparency", "mask", "flag"])
def test_every_kind_of_empty(tmp_path, kind):
    l1, flags = fields(), RAW
    a = clip(grid(), l1)

    def make(path):
        if kind == "nodata":
            return raster(path, np.where(a == 0, 255, a).astype(np.uint8), 255)
        if kind == "signed":
            return raster(path, np.where(a == 0, -9999, a.astype(np.int16)), -9999)
        if kind == "nan":
            return raster(path, np.where(a == 0, np.nan, a).astype(np.float32))
        if kind == "flag":
            return raster(path, a)
        if kind == "transparency":
            with rasterio.open(path, "w", driver="GTiff", count=2, height=N, width=N, dtype="uint8", crs=UTM, transform=TF) as o:
                o.colorinterp = [rasterio.enums.ColorInterp.gray, rasterio.enums.ColorInterp.alpha]
                o.write(np.stack([np.where(a == 0, 4, a), np.where(a == 0, 0, 255)]).astype(np.uint8))
            return path
        with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True):
            with rasterio.open(path, "w", driver="GTiff", count=1, height=N, width=N, dtype="uint8", crs=UTM, transform=TF) as o:
                o.write(np.where(a == 0, 4, a).astype(np.uint8), 1)
                o.write_mask(a != 0)
        return path
    check(tmp_path, "r", a, l1, flags=flags + (("--nodata", "0") if kind == "flag" else ()), make=make)


# ---------------------------------------------------------------- nothing else changes
def plain(txt):
    """The printed text without times, paths, memory and the plan."""
    return [re.sub(r"\d+(\.\d+)? s\b|/\S+", "", x) for x in txt.splitlines()
            if not x.startswith(("Machine", "Plan", "Time", "[", "tiles")) and "(" + "plan" not in x and " s)" not in x]


def test_a_real_hole_stays_as_it_is(tmp_path):
    f = at(5, 5, 45, 45)
    a = np.ones((N, N), np.uint8)
    a[12:22, 14:30] = 0
    r, l1 = raster(tmp_path / "r.tif", a, 0), layer(tmp_path / "l.gpkg", [f])
    texts = []
    for name, flag in (("new", ()), ("old", ("--keep-edge-gaps",))):
        code, txt = cli(r, l1, tmp_path / name / "o.shp", *flag)
        assert code == 0 and WORD not in txt
        texts.append(txt)
    for ext in (".shp", ".shx", ".dbf", ".prj"):
        assert (tmp_path / "new" / f"o{ext}").read_bytes() == (tmp_path / "old" / f"o{ext}").read_bytes()
    assert "have no image data" in texts[0]
    assert [x for x in texts[0].splitlines() if "image data" in x] == [x for x in texts[1].splitlines() if "image data" in x]


def test_a_hole_beside_the_filled_border_stays_empty(tmp_path):
    """The clip dropped the border cells and there is a hole in the middle: only the border is filled, the WARNING counts the hole alone."""
    f = at(5.4, 5.4, 45.4, 45.4)
    a = clip(np.ones((N, N), np.uint8), [f])
    a[12:22, 14:30] = 0
    txt = check(tmp_path, "r", a, [f])
    _, old = cli(tmp_path / "r.tif", tmp_path / "r_l1.gpkg", tmp_path / "old.gpkg", *RAW, "--keep-edge-gaps")
    warned = [x for x in lines(txt, "WARNING") if "image data" in x]
    before = [x for x in lines(old, "WARNING") if "image data" in x]
    assert len(warned) == len(before) == 1 and "WARNING: 3.954 acres" in warned[0]                 # 160 cells
    assert float(before[0].split()[1]) > 4
    gone = shapely.difference(f, written(tmp_path / "r.gpkg"))
    assert abs(shapely.area(gone) - 160 * PX * PX) < 0.05


@pytest.mark.parametrize("nodata", [None, 0])
def test_an_unclipped_raster_has_no_line(tmp_path, nodata):
    r, l1 = raster(tmp_path / "r.tif", grid(), nodata), layer(tmp_path / "l.gpkg", fields())
    code, txt = cli(r, l1, tmp_path / "a" / "o.shp")
    assert cli(r, l1, tmp_path / "b" / "o.shp", "--keep-edge-gaps")[0] == code == 0
    assert WORD not in txt and "filled from" not in txt
    for ext in (".shp", ".shx", ".dbf"):
        assert (tmp_path / "a" / f"o{ext}").read_bytes() == (tmp_path / "b" / f"o{ext}").read_bytes()


def test_the_switch_leaves_the_gaps(tmp_path):
    l1 = [at(5.4, 5.4, 20.4, 25.4)]
    a = clip(np.ones((N, N), np.uint8), l1)
    code, txt = cli(raster(tmp_path / "r.tif", a, 0), layer(tmp_path / "l.gpkg", l1), tmp_path / "o.gpkg", *RAW, "--keep-edge-gaps")
    assert code == 0 and WORD not in txt and "filled from" not in txt
    cane = shapely.intersection(shapely.union_all([at(r, c, r + 1, c + 1) for r, c in np.argwhere(a == 1)]), l1[0])
    assert shapely.area(shapely.symmetric_difference(written(tmp_path / "o.gpkg"), cane)) < 0.05


def test_grid_lines_that_only_touch_are_not_filled(tmp_path):
    """L1 drawn along cell borders: the empty cells beside it hold no part of it."""
    f = at(5, 5, 20, 25)
    a = clip(np.ones((N, N), np.uint8), [f])
    for name, (b, tf) in {"whole": (a, TF), "cropped": crop(a)}.items():
        assert WORD not in check(tmp_path, name, b, [f], tf)


def test_l1_outside_the_raster_counts_only_what_is_still_empty(tmp_path):
    """The raster ends in the middle of one field: that land is still reported; the strips of the other fields are not."""
    l1 = [at(5.4, 5.4, 20.4, 25.4), at(5.4, 30.4, 20.4, 50.4)]
    a, tf = crop(clip(np.ones((N, N), np.uint8), l1))
    a = a[:, :-8]
    txt = check(tmp_path, "r", a, l1, tf)
    out = [x for x in lines(txt, "WARNING") if "lie outside the raster" in x]
    kept = shapely.difference(shapely.union_all(l1), written(tmp_path / "r.gpkg"))
    v = float(re.search(r"([\d.]+) acres of L1", out[0]).group(1))
    assert len(out) == 1 and abs(v - shapely.area(kept) / pc.ACRE_M2) < 0.002


# ---------------------------------------------------------------- tiles, workers, saved work
def same_land(p, q):
    """The same polygons and areas (between tile sizes a point more in the middle of a straight line is allowed)."""
    a, b = (sorted(shapes_of(x), key=lambda y: shapely.bounds(shapely.from_wkb(y[0])).tolist()) for x in (p, q))
    g, h = (shapely.from_wkb([y[0] for y in x]) for x in (a, b))
    return len(g) == len(h) and [y[1] for y in a] == [y[1] for y in b] and shapely.area(shapely.symmetric_difference(g, h)).sum() < 1e-13


@pytest.mark.parametrize("flags", [(), ("--neighbors", "8"), ("--majority-threshold", "half"), ("--no-filter",)])
def test_the_same_result_for_every_layout(tmp_path, flags):
    """Every tile size: the same land; every number of processes and threads: the same points."""
    l1 = fields()
    whole = clip(grid(), l1)
    layer(tmp_path / "l.gpkg", l1)
    for name, (a, tf) in {"whole": (whole, TF), "cropped": crop(whole)}.items():
        r, seen, said = raster(tmp_path / f"{name}.tif", a, 0, tf=tf), {}, set()
        for k, (t, *lay) in enumerate((("500",), ("7", "--processes", "1", "--threads", "4"), ("20", "--workers", "1"),
                                       ("20", "--processes", "2"), ("20", "--processes", "1", "--threads", "3"))):
            out = tmp_path / f"{name}{k}" / "o.gpkg"
            code, txt = cli(r, tmp_path / "l.gpkg", out, *flags, "--keep-slivers", "--clean", "--tile-size", t, *lay)
            assert code == 0, txt
            assert shapes_of(out) == shapes_of(seen.setdefault(t, out)) and same_land(out, seen["500"]), (name, t, lay)
            said |= {x for x in txt.splitlines() if WORD in x or "border cells filled" in x}
        assert len(said) == 2, said


def test_blocks_inside_a_tile(tmp_path, monkeypatch):
    l1 = fields()
    a, tf = crop(clip(grid(), l1))
    r, f = raster(tmp_path / "r.tif", a, 0, tf=tf), layer(tmp_path / "l.gpkg", l1)
    for block in (512, 8, a.shape[0]):
        monkeypatch.setattr(pc, "BLOCK", block)
        code, txt = cli(r, f, tmp_path / f"b{block}.gpkg", "--processes", "1", "--threads", "2", "--clean")
        assert code == 0 and WORD in txt and same_land(tmp_path / f"b{block}.gpkg", tmp_path / "b512.gpkg"), txt


@pytest.mark.parametrize("flags", [(), ("--neighbors", "8"), ("--no-filter",)])
def test_the_same_file_as_from_a_raster_filled_by_hand(tmp_path, flags):
    """Afterwards a filled cell is an ordinary cell: the class written into the raster gives the same points."""
    l1 = fields()
    a = clip(grid(), l1)
    by_hand = a.copy()
    for k, v in expected(a, l1)[1].items():
        by_hand[k] = v
    f = layer(tmp_path / "l.gpkg", l1)
    for name, x in (("a", a), ("b", by_hand)):
        assert cli(raster(tmp_path / f"{name}.tif", x, 0), f, tmp_path / f"{name}.gpkg", *flags, "--clean")[0] == 0
    assert shapes_of(tmp_path / "a.gpkg") == shapes_of(tmp_path / "b.gpkg")


@pytest.mark.parametrize("nb", [4, 8])
def test_the_filter_away_from_the_filled_cells_is_the_same(tmp_path, nb):
    """A cell at the edge of the raster keeps the edge rule when no filled cell lies beside it."""
    a = grid(30, 9)
    a[np.random.default_rng(1).random(a.shape) < 0.3] = 1
    with rasterio.open(raster(tmp_path / "r.tif", a, 0)) as src:
        p = {"cane_value": 1, "do_filter": True, "neighbors": nb, "threshold": "majority"}
        cells = np.array([(0 * 32 + 5 + 1, 1)], dtype=[("at", np.int64), ("class", np.uint8)])             # beyond row 0, column 5
        np.save(tmp_path / "f.npy", cells)
        old = pc.tile_cane(src, (0, 0, 30, 30), p)
        new = pc.tile_cane(src, (-1, -1, 31, 31), dict(p, filled=str(tmp_path / "f.npy")))
        diff = np.argwhere(new[1:-1, 1:-1] != old)
        assert all(r == 0 and abs(c - 5) <= (nb == 8) for r, c in diff) and new[0].sum() <= 1
        for win in ((0, 0, 7, 30), (3, 4, 9, 30), (0, 5, 1, 6)):
            r0, c0, r1, c1 = win
            assert (pc.tile_cane(src, win, dict(p, filled=str(tmp_path / "f.npy"))) == new[r0 + 1:r1 + 1, c0 + 1:c1 + 1]).all()


def test_saved_work(tmp_path):
    """Reused with the same setting (with the same lines); not with the other one, nor from an older version."""
    l1 = [at(5.4, 5.4, 20.4, 25.4)]
    r, f = raster(tmp_path / "r.tif", clip(np.ones((N, N), np.uint8), l1), 0), layer(tmp_path / "l.gpkg", l1)
    out, work = tmp_path / "o.gpkg", tmp_path / "o_work"
    first = cli(r, f, out)[1]
    want = shapes_of(out)
    assert not (work / pc.EDGE_FILE).exists() and WORD in first
    for extra in ((), ("--min-acres", "0.1"), ("--utm", "32N")):
        txt = cli(r, f, out, *extra)[1]
        assert WORD in txt and "Tiles must be recomputed" not in txt and "border cells filled" in txt
        assert not (work / pc.EDGE_FILE).exists()
    other = cli(r, f, tmp_path / "new.gpkg")[1]
    assert "Reusing saved work" in other and WORD in other and shapes_of(tmp_path / "new.gpkg") == want
    txt = cli(r, f, out, "--keep-edge-gaps")[1]
    assert "border cells without a class filled (yes -> no)" in txt and "Tiles must be recomputed" in txt and WORD not in txt
    assert shapes_of(out) != want
    txt = cli(r, f, out)[1]
    assert "Tiles must be recomputed" in txt and shapes_of(out) == want
    man = json.loads((work / "manifest.json").read_text())
    assert man["tiles_items"]["version"] == pc.CACHE_VERSION > 7
    man["tiles_items"]["version"], man["tiles_key"] = 7, "old"
    (work / "manifest.json").write_text(json.dumps(man))
    assert "older version" in cli(r, f, out)[1]


def test_a_stopped_run_goes_on(tmp_path, monkeypatch):
    l1 = fields()
    a, tf = crop(clip(grid(), l1))
    r, f = raster(tmp_path / "r.tif", a, 0, tf=tf), layer(tmp_path / "l.gpkg", l1)
    lay = ("--tile-size", "15", "--processes", "1", "--threads", "1")
    cli(r, f, tmp_path / "whole.gpkg", *lay, "--clean")
    real, n = pc.process_tile, []

    def stops(task):
        n.append(1)
        if len(n) == 6:
            raise KeyboardInterrupt
        return real(task)
    for lost in (False, True):                                            # (also when the file of the cells is gone)
        n.clear()
        out = tmp_path / f"o{lost}.gpkg"
        monkeypatch.setattr(pc, "process_tile", stops)
        cli(r, f, out, *lay)
        monkeypatch.setattr(pc, "process_tile", real)
        path = tmp_path / f"o{lost}_work" / pc.EDGE_FILE
        assert path.exists() and not out.exists()
        if lost:
            pc._filled_file.cache_clear()
            path.unlink()
        code, txt = cli(r, f, out, *lay, "--clean")
        assert code == 0 and "resuming" in txt and WORD in txt and shapes_of(out) == shapes_of(tmp_path / "whole.gpkg")


# ---------------------------------------------------------------- with Tool 2
def harvest(d, name, r, l1, *flags):
    """(Tool 1 text, {class: [acres of its polygons]}) after Tool 1 and Tool 2."""
    code, txt = cli(r, l1, d / f"{name}.gpkg", "--keep-slivers", *flags)
    assert code == 0, txt
    ppr.run(d / f"{name}.gpkg", l1, d / f"{name}_report.gpkg", utm=pyproj.CRS(UTM))
    meta, _, g, f = pyogrio.raw.read(str(d / f"{name}_report.gpkg"))
    cls = np.asarray(f[list(meta["fields"]).index("predicted")]).astype(int)
    ac = shapely.area(pc.project_geoms(shapely.from_wkb(g), "EPSG:4326", UTM)) / pc.ACRE_M2
    return txt, {int(k): sorted(np.round(ac[cls == k], 3).tolist()) for k in np.unique(cls)}


@pytest.mark.parametrize("cropped", [False, True])
@pytest.mark.parametrize("flags", [(), ("--no-filter",)])
def test_a_small_patch_is_not_joined_with_the_strip_of_the_clip(tmp_path, cropped, flags):
    """A patch of 6 cells (0.148 acre) at the lower border, where the clip dropped a strip of 0.4 cell: together they are more
    than 0.2 acre. After the rule the patch has only its own part of the strip and the whole field is remaining cane. A patch of
    12 cells (0.297 acre) stays harvested, with its own part."""
    f = at(5, 5, 25.4, 35)
    for name, wide in (("small", 3), ("large", 6)):
        a = np.ones((N, N), np.uint8)
        a[23:25, 15:15 + wide] = 3
        a, tf = clip(a, [f]), TF
        if cropped:
            a, tf = crop(a)
        r, l1 = raster(tmp_path / f"{name}.tif", a, 0, tf=tf), layer(tmp_path / f"{name}_l1.gpkg", [f])
        area = shapely.area(f) / pc.ACRE_M2
        _, old = harvest(tmp_path, name + "_old", r, l1, "--keep-edge-gaps", *flags)
        txt, new = harvest(tmp_path, name + "_new", r, l1, *flags)
        assert WORD in txt
        if not flags and name == "large":                                 # (the filter may round the corners of the patch)
            assert len(new[82]) == 1 and new[82][0] < old[82][0]
            continue
        strip, patch = 30 * 0.4 * PX ** 2 / pc.ACRE_M2, wide * 2 * PX ** 2 / pc.ACRE_M2
        if not flags:
            assert len(old[82]) == 1 and old[82][0] > 0.2
        else:
            assert old[82] == [pytest.approx(strip + patch, abs=0.002)]
        if name == "small":
            assert set(new) == {81} and sum(new[81]) == pytest.approx(area, abs=0.002)
        else:
            assert new[82] == [pytest.approx(wide * 2.4 * PX ** 2 / pc.ACRE_M2, abs=0.002)]
