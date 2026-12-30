"""Checks of the raster in Tool 1: a deviation is found, fixed when that is certain (one FIXED line, same result as with
the clean input), else said in one WARNING line, and the run stops only when no correct result is possible (synthetic
coordinates only). Run: python -m pytest -q tests/test_raster_checks.py"""
import contextlib
import io
import re
import shutil
import sys
from pathlib import Path

import numpy as np
import pyogrio.raw
import pytest
import rasterio
import shapely
from rasterio import features
from rasterio.transform import from_origin

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402
import preprocess_classified as pc  # noqa: E402

UTM = "EPSG:32631"
X0, Y0, PX, N = 500000.0, 200000.0, 10.0, 200
CELL = PX * PX / pc.ACRE_M2                         # acres of one cell


def box(r0, c0, r1, c1):
    """Box from cell rows / columns (may lie outside the raster)."""
    return shapely.box(X0 + c0 * PX, Y0 - r1 * PX, X0 + c1 * PX, Y0 - r0 * PX)


def classes():
    """Fields of cane (1), harvested (3) and other land (4)."""
    a = np.full((N, N), 4, np.uint8)
    for k, r in enumerate(range(10, 190, 30)):
        for m, c in enumerate(range(10, 190, 30)):
            a[r:r + 24, c:c + 24] = 1 if (k + m) % 3 else 3
    return a


def raster(path, a, nodata=None, crs=UTM, tf=None):
    a = a if a.ndim == 3 else a[None]
    with rasterio.open(path, "w", driver="GTiff", count=a.shape[0], height=a.shape[1], width=a.shape[2], dtype=a.dtype,
                       crs=crs, transform=tf or from_origin(X0, Y0, PX, PX), nodata=nodata) as o:
        o.write(a)
    return Path(path)


def layer(path, geoms, crs=UTM):
    pyogrio.raw.write(str(path), geometry=shapely.to_wkb(np.array(geoms, dtype=object)), field_data=[], fields=[],
                      geometry_type="Polygon", crs=crs, driver="GPKG", layer="l1")
    return Path(path)


def cli(r, l1, out, *flags):
    """(exit code, printed text) of a run with flags."""
    buf, code = io.StringIO(), 0
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            pc.main(["--raster", str(r), "--l1", str(l1), "--out", str(out), "--utm", "31N", "--workers", "2",
                     "--max-memory-gb", "1", *flags])
        except SystemExit as e:
            code = e.code
    return code, buf.getvalue()


def lines(txt, word):
    return [x for x in txt.splitlines() if x.startswith(word + ":")]


def shapes_of(path):
    """Shapes and areas of a file (normalised: the first point of a ring may depend on the tiles)."""
    meta, _, g, f = pyogrio.raw.read(str(path))
    return sorted(zip(shapely.to_wkb(shapely.normalize(shapely.from_wkb(g))).tolist(), np.asarray(f[list(meta["fields"]).index("area_ac")]).tolist()))


@pytest.fixture
def good(tmp_path, monkeypatch):
    """A clean raster and L1, their result, and a function that runs a bad input and compares."""
    monkeypatch.setattr(pc, "L1_CACHE_DIR", tmp_path / "home" / "l1_prepared")
    a, l1 = classes(), layer(tmp_path / "l1.gpkg", [box(5, 5, 100, 195), box(100, 5, 195, 195)])
    code, txt = cli(raster(tmp_path / "good.tif", a), l1, tmp_path / "good_out.gpkg")
    assert code == 0 and not lines(txt, "FIXED") and not lines(txt, "WARNING"), txt     # good input: nothing is said
    assert "Fixed  " not in txt and shapes_of(tmp_path / "good_out.gpkg")
    return tmp_path, a, l1, shapes_of(tmp_path / "good_out.gpkg")


def test_no_cane_value(good):
    d, a, l1, _ = good
    b = np.where(a == 1, 3, a).astype(np.uint8)
    b[:80] = 9
    code, txt = cli(raster(d / "b.tif", b), l1, d / "o.gpkg")
    e = lines(txt, "ERROR")
    share = 100 * (b == 9).mean()
    assert code == 2 and "has no cell with the value 1" in e[0] and f"9 ({share:.1f} %)" in e[0] and "--cane-value" in e[0]
    assert not (d / "o.gpkg").exists() and not (d / "o_work").exists()
    b[:80] = a[:80]
    code, txt = cli(raster(d / "c.tif", np.where(a == 1, 7, a).astype(np.uint8)), l1, d / "o.gpkg", "--cane-value", "7")
    assert code == 0 and shapes_of(d / "o.gpkg") == good[3]
    code, txt = cli(raster(d / "e.tif", np.zeros((N, N), np.uint8), nodata=0), l1, d / "p.gpkg")
    assert code == 2 and "only empty (no data) cells" in txt


@pytest.mark.parametrize("flags", [(), ("--no-filter",), ("--tile-size", "37", "--processes", "2", "--threads", "1")])
def test_nodata_value_is_the_cane_value(good, flags):
    d, a, l1, _ = good
    cli(d / "good.tif", l1, d / "want.gpkg", *flags)
    code, txt = cli(raster(d / "b.tif", a, nodata=1), l1, d / "o.gpkg", *flags)
    inside = (a[5:195, 5:195] == 1).sum() * CELL
    assert code == 0 and shapes_of(d / "o.gpkg") == shapes_of(d / "want.gpkg")
    f = lines(txt, "FIXED")
    assert len(f) == 1 and '"no data" -> 1 is read as cane' in f[0], txt
    assert abs(float(re.search(r"cane \(([\d,.]+) acres", f[0])[1].replace(",", "")) - inside) < 0.002 * inside
    assert "Fixed       : 1 input problem" in txt and not lines(txt, "WARNING")


def test_only_the_nodata_value_is_a_stop(good):
    d, _, l1, _ = good
    code, txt = cli(raster(d / "b.tif", np.ones((N, N), np.uint8), nodata=1), l1, d / "o.gpkg")
    assert code == 2 and "has only the value 1" in lines(txt, "ERROR")[0] and not (d / "o.gpkg").exists()


def test_not_a_class_map(good):
    d, a, l1, want = good
    rng = np.random.default_rng(0)
    code, txt = cli(raster(d / "p.tif", rng.random((N, N)).astype("float32")), l1, d / "o.gpkg")
    assert code == 2 and "decimal numbers" in lines(txt, "ERROR")[0]
    code, txt = cli(raster(d / "i.tif", rng.integers(0, 212, (N, N)).astype(np.uint8)), l1, d / "o.gpkg")
    assert code == 2 and "212 different values" in lines(txt, "ERROR")[0]
    code, txt = cli(raster(d / "j.tif", rng.integers(0, 60000, (N, N)).astype(np.uint16)), l1, d / "o.gpkg")
    assert code == 2 and "more than 1,000 different values" in lines(txt, "ERROR")[0]
    assert not (d / "o.gpkg").exists()
    for n, ok in ((30, True), (31, False)):
        b = a.copy()
        b[0, :n] = np.arange(1, n + 1)                               # 1 to n: n different values
        assert (cli(raster(d / f"k{n}.tif", b), l1, d / f"k{n}.gpkg")[0] == 0) == ok
    b = a.astype("float32")                                          # whole numbers in a decimal type are fine
    b[0, :3] = np.nan
    b[1, :3] = -9999
    code, txt = cli(raster(d / "f.tif", b, nodata=-9999), l1, d / "f.gpkg")
    assert code == 0 and shapes_of(d / "f.gpkg") == want and not lines(txt, "FIXED") + lines(txt, "WARNING")


def test_several_bands(good):
    d, a, l1, want = good
    img = np.random.default_rng(0).integers(0, 255, (N, N)).astype(np.uint8)
    for k, (bands, b) in enumerate((([img, a, img], 2), ([a, img], 1))):
        code, txt = cli(raster(d / f"m{k}.tif", np.stack(bands)), l1, d / f"m{k}.gpkg", "--tile-size", "64")
        assert code == 0 and shapes_of(d / f"m{k}.gpkg") == want
        said = [f"has {len(bands)} bands -> band {b} is used" in x for x in lines(txt, "FIXED")]
        assert said == [True] * (b > 1) and not lines(txt, "WARNING")                    # band 1 is the usual one: no line
    other = np.roll(a, 7, axis=1)
    code, txt = cli(raster(d / "w.tif", np.stack([a, other])), l1, d / "w.gpkg")
    assert code == 0 and shapes_of(d / "w.gpkg") == want and "has 2 bands; band 1 is used" in lines(txt, "WARNING")[0]
    code, txt = cli(raster(d / "s.tif", np.stack([img, a, other])), l1, d / "s.gpkg")
    assert code == 2 and "bands 2, 3 are" in lines(txt, "ERROR")[0]
    code, txt = cli(raster(d / "t.tif", np.stack([img, img, img])), l1, d / "t.gpkg")
    assert code == 2 and "looks like an image" in lines(txt, "ERROR")[0]


def acres_in(line):
    return float(re.search(r"WARNING: ([\d,.]+) acres", line)[1].replace(",", ""))


def test_raster_covers_a_part_of_l1(good):
    d, a, _, _ = good
    geoms = [box(5, 5, 60, 195), box(50, 5, 195, 195), box(210, 20, 230, 40), box(20, -25, 40, -5)]      # two overlap
    code, txt = cli(raster(d / "half.tif", a[:100]), layer(d / "l.gpkg", geoms), d / "o.gpkg")
    w = [x for x in lines(txt, "WARNING") if "outside the raster" in x]
    want = shapely.area(shapely.difference(shapely.union_all(geoms), box(0, 0, 100, N))) / pc.ACRE_M2
    assert code == 0 and len(w) == 1 and abs(acres_in(w[0]) - want) < 0.001 * want
    assert w[0].count(" km ") in (4, 6) and "Biggest places: " in w[0] and "west" in w[0] and "top-left corner" in w[0]
    code, txt = cli(d / "half.tif", layer(d / "in.gpkg", [box(5, 5, 95, 195)]), d / "p.gpkg")
    assert code == 0 and "outside the raster" not in txt
    bit = layer(d / "bit.gpkg", [box(-0.1, 5, 195, 195)])                                             # 0.05 %
    code, txt = cli(d / "good.tif", bit, d / "q.gpkg", "--keep-edge-gaps")
    assert code == 0 and not lines(txt, "WARNING") and "lie outside the raster" in lines(txt, "NOTE")[0]
    code, txt = cli(d / "good.tif", bit, d / "q.gpkg")                      # (this strip takes the class of the cells beside it)
    assert code == 0 and "outside the raster" not in txt and "at the border of L1 had no class" in lines(txt, "FIXED")[0]


def stripe(a):
    b = a.copy()
    b[60:90] = 0
    return b


@pytest.mark.parametrize("crs", [UTM, "EPSG:4326"])
def test_empty_cells_are_named_and_count_as_harvested(good, crs):
    d, a, l1, _ = good
    tf = None
    if crs != UTM:                                                   # the same picture in degrees
        tf, l1 = from_origin(4.0, 1.0, 1e-4, 1e-4), d / "deg.gpkg"
        layer(l1, [shapely.box(4 + 5e-4, 1 - 195e-4, 4 + 195e-4, 1 - 5e-4)], crs)
    r = raster(d / "s.tif", stripe(a), nodata=0, crs=crs, tf=tf)
    code, txt = cli(r, l1, d / "o.gpkg", "--tile-size", "70")
    w = lines(txt, "WARNING")
    cell = CELL if crs == UTM else 1e-8 * 111319.49 * 110574.3 / pc.ACRE_M2
    want = 30 * 190 * cell
    assert code == 0 and len(w) == 1 and "count it as harvested unless its cloud file covers it" in w[0]
    assert abs(acres_in(w[0]) - want) < 0.003 * want and 1 <= w[0].count(" east") + w[0].count(" west") <= 3
    assert not list(d.glob("*nodata*"))                                       # no extra file
    code, txt = cli(r, l1, d / "o.gpkg")                                      # up to date: the same line
    assert "already up to date" in txt and lines(txt, "WARNING") == w
    with contextlib.redirect_stdout(io.StringIO()):
        res = ppr.run(d / "o.gpkg", l1, d / "final.gpkg", utm="31N", workers=2, max_memory_gb=1)
    meta, _, g, f = pyogrio.raw.read(str(res["written"]))
    cls, area = (np.asarray(f[list(meta["fields"]).index(k)]) for k in ("predicted", "area_ac"))
    assert set(cls) == {81, 82} and area[cls == 82].sum() > want


def test_empty_cells_without_another_class_and_a_few_only(good):
    d, a, l1, want = good
    code, txt = cli(raster(d / "b.tif", np.where(a == 1, 1, 0).astype(np.uint8), nodata=0), l1, d / "o.gpkg", "--no-filter")
    w = lines(txt, "WARNING")
    assert code == 0 and len(w) == 1 and "count it as harvested unless" in w[0]
    b = a.copy()
    b[100, 100:110] = 0                                                       # 10 of 36,100 cells: 0.03 %
    code, txt = cli(raster(d / "c.tif", b, nodata=0), l1, d / "p.gpkg")
    assert code == 0 and not lines(txt, "WARNING") and "0.247 acres of L1" in lines(txt, "NOTE")[0]


def test_raster_without_coordinate_system(good):
    d, a, l1, want = good
    r = raster(d / "b.tif", a, crs=None)
    code, txt = cli(r, l1, d / "o.gpkg", "--tile-size", "64", "--processes", "2")
    assert code == 0 and shapes_of(d / "o.gpkg") == want
    assert len(lines(txt, "FIXED")) == 1 and "EPSG:32631) of L1 is used" in lines(txt, "FIXED")[0]
    code, txt = cli(r, layer(d / "deg.gpkg", [shapely.box(3.001, 1.792, 3.017, 1.809)], "EPSG:4326"), d / "y.gpkg")
    assert code == 0 and "WGS 84 / UTM zone 31N (EPSG:32631) is used" in lines(txt, "FIXED")[0], txt       # metres beside degrees: its zone
    away = layer(d / "away.gpkg", [shapely.box(3.51, 1.79, 3.52, 1.80)], "EPSG:4326")
    for bad in (away, layer(d / "far.gpkg", [box(5000, 5, 5100, 195)])):
        code, txt = cli(r, bad, d / "x.gpkg")
        assert code == 2 and "does not lie on L1" in txt and not (d / "x.gpkg").exists()
    code, txt = cli(r, layer(d / "none.gpkg", [box(5, 5, 195, 195)], None), d / "x.gpkg", "--assume-l1-crs")
    assert code == 2 and "L1 has none either" in txt


def test_rotated_raster(good):
    d, a, l1, _ = good
    code, txt = cli(raster(d / "b.tif", a, tf=from_origin(X0, Y0, PX, PX) * rasterio.Affine.rotation(10)), l1, d / "o.gpkg")
    assert code == 2 and "north-up" in txt


def test_raster_and_l1_exchanged(good):
    d, _, l1, want = good
    code, txt = cli(l1, d / "good.tif", d / "o.gpkg")
    assert code == 0 and shapes_of(d / "o.gpkg") == want
    assert lines(txt, "FIXED") == ["FIXED: the raster and the L1 layer were exchanged -> good.tif is used as the raster and "
                                   "l1.gpkg as L1"]
    assert "Fixed       : 1 input problem" in txt
    assert cli(d / "good.tif", d / "good.tif", d / "p.gpkg")[0] == 2              # two rasters: nothing to exchange


def steps(txt):
    i = txt.index("Cane (class 81) from the raster to the file")
    return [float(re.split(r"\s{2,}", x.strip())[1].replace(",", "")) for x in txt[i:].splitlines()[1:4]]


def test_cane_removed_by_filter_and_minimum_size(good):
    d, a, l1, _ = good
    b = a.copy()
    b[25:40:3, :] = 1                                                             # rows of cane one cell wide
    b[70:195:3, 5:195:3] = 1                                                      # single cells
    r = raster(d / "b.tif", b)
    code, txt = cli(r, l1, d / "o.gpkg")
    before, after, written = steps(txt)
    m = features.rasterize([box(5, 5, 195, 195)], out_shape=(N, N), transform=from_origin(X0, Y0, PX, PX)).astype(bool)
    flt = pc.majority_cane(b, None, 1, 1)
    assert abs(before - ((b == 1) & m).sum() * CELL) < 0.002 * before             # counted another way
    assert abs(after - (flt & m).sum() * CELL) < 0.002 * after
    w = lines(txt, "WARNING")
    assert len(w) == 1 and "--no-filter / --keep-slivers" in w[0]
    lost, total, by_filter, small = (float(x.replace(",", "")) for x in re.search(
        r"removed ([\d,.]+) of ([\d,.]+) acres.*: ([\d,.]+) by the filter, ([\d,.]+) in", w[0]).groups())
    assert abs(lost - (before - written)) < 0.002 and total == before and abs(by_filter + small - lost) < 0.002
    code, txt = cli(r, l1, d / "p.gpkg", "--no-filter", "--keep-slivers")
    before2, after2, written2 = steps(txt)
    assert before2 == after2 == written2 and abs(before2 - before) < 0.002 * before
    assert not [x for x in lines(txt, "WARNING") if "removed" in x]
    code, txt = cli(r, l1, d / "q.gpkg", "--no-filter")
    assert re.search(r"Removed: slivers below 0.2 acres +[\d,]+ +[\d.]+", txt)       # small standing cane: pieces and acres


def test_same_raster_as_in_the_last_run(good):
    d, a, l1, _ = good
    said = "this is the same raster as in the run of"
    code, txt = cli(d / "good.tif", l1, d / "good_out.gpkg", "--min-acres", "0.3")
    assert said not in txt                                                        # the same output again
    code, txt = cli(d / "good.tif", l1, d / "report_2.gpkg")
    assert f"NOTE: {said}" in txt and "RESULT: OK\n" in txt                        # nothing to warn about
    assert re.search(said + r" \d\d-\d\d-\d{4} \(good_out.gpkg\)", txt) and code == 0
    shutil.copy(d / "good.tif", d / "new_date.tif")
    assert said in cli(d / "new_date.tif", l1, d / "report_3.gpkg")[1]
    b = a.copy()
    b[150, 150] ^= 5
    assert said not in cli(raster(d / "other.tif", b), l1, d / "report_4.gpkg")[1]


def test_l1_without_polygons(good):
    d, _, _, _ = good
    code, txt = cli(d / "good.tif", layer(d / "e.gpkg", []), d / "o.gpkg")
    assert code == 2 and "has no polygons" in lines(txt, "ERROR")[0] and not (d / "o.gpkg").exists()


def test_no_cane_inside_l1(good):
    d, a, l1, _ = good
    b = np.where(a == 1, 3, a).astype(np.uint8)
    b[0:4, 0:50] = 1
    code, txt = cli(raster(d / "b.tif", b), l1, d / "o.gpkg")
    assert code == 0 and "none of it lies inside L1" in lines(txt, "WARNING")[0]


def test_damaged_raster_is_a_plain_stop(good):
    d, _, l1, _ = good
    data = (d / "good.tif").read_bytes()
    (d / "cut.tif").write_bytes(data[:len(data) // 2])
    code, txt = cli(d / "cut.tif", l1, d / "o.gpkg")
    assert code == 2 and "Traceback" not in txt and not (d / "o.gpkg").exists()


def test_area_of_the_saved_file_equals_the_result(good):
    d, _, _, _ = good
    a = np.where(np.random.default_rng(4).random((N, N)) < 0.6, 1, 4).astype(np.uint8)         # shapes touching themselves
    code, txt = cli(raster(d / "b.tif", a), layer(d / "l.gpkg", [box(3.3, 3.3, 196.6, 196.6)]), d / "o.gpkg", "--keep-slivers")
    g = shapely.from_wkb(np.array([x for x, _ in shapes_of(d / "o.gpkg")], dtype=object))
    saved = pc.area_m2(g, "EPSG:4326", pc.zone_crs(31, True)).sum() / pc.ACRE_M2
    assert code == 0 and abs(saved - steps(txt)[2]) < 0.002
    assert abs(saved - steps(txt)[1]) < 0.002                                     # measured before the projection to degrees


def test_cell_centres_in_l1_equal_a_rasterised_l1():
    rng = np.random.default_rng(2)
    geoms = []
    for _ in range(60):
        x, y = rng.random(2) * 140 - 10
        t = np.sort(rng.random(9)) * 2 * np.pi
        rr = rng.random(9) * 20 + 4
        p = shapely.Polygon(np.column_stack([x + rr * np.cos(t), y - rr * np.sin(t)]))
        if p.is_valid:
            geoms.append(p.difference(shapely.Point(x, y).buffer(3)))
    g = pc.polys_only(np.array(geoms, dtype=object))
    g[::2] = shapely.reverse(g[::2])                                              # any ring direction
    for tf in (from_origin(0, 0, 1, 1), rasterio.Affine(1, 0, 0, 0, 1, -120)):    # north-up and south-up
        e = pc.l1_edges(g, tf)
        want = features.rasterize(list(g), out_shape=(120, 120), transform=tf).astype(bool)
        got = np.block([[pc.cells_in_l1(e, (r, c, min(r + 50, 120), min(c + 47, 120))) for c in range(0, 120, 47)]
                        for r in range(0, 120, 50)])
        assert want.any() and (got == want).all()


@pytest.mark.parametrize("dtype", ["int16", "int32", "float64"])
def test_other_cell_types_and_question_of_the_densest_block(good, dtype):
    d, a, l1, want = good
    r = raster(d / f"{dtype}.tif", a.astype(dtype))
    assert cli(r, l1, d / f"{dtype}.gpkg")[0] == 0 and shapes_of(d / f"{dtype}.gpkg") == want
    x = pc.read_classes(r, 1, 3)[0]
    assert x["values"] == {int(v): int(n) for v, n in zip(*np.unique(a, return_counts=True))} and x["cane"] == (a == 1).sum()
