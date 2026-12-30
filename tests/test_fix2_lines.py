"""Every repair says what it did, and none runs without its reason: the FIXED / WARNING lines with their numbers, and the
inputs just beside the limits that must stay as they are (synthetic coordinates only).
Run: python -m pytest -q tests/test_fix2_lines.py"""
import pickle
import re
import sys
from pathlib import Path

import numpy as np
import pyogrio.raw
import pytest
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_fixed_inputs import save  # noqa: E402
from test_postprocess_remaining import ACRE, CRS, B, quiet, read_out, write  # noqa: E402
from test_raster_checks import CELL, N, box, cli, good, lines, pc, ppr, raster, shapes_of  # noqa: E402, F401
from test_units_geometry_formats import exits, small_raster  # noqa: E402

DEG = "EPSG:4326"


def number(pattern, text):
    return float(re.search(pattern, text).group(1).replace(",", ""))


# ---------------------------------------------------------------- the saved file is repaired
def groups(tmp_path, monkeypatch, geoms):
    """The pieces of a finished merge, each in its own write group."""
    monkeypatch.setattr(pc, "FINAL_GROUP_BYTES", 1)
    with open(tmp_path / "merged.bin", "wb") as fh:
        for g in geoms:
            pickle.dump(shapely.to_wkb(np.array([g], dtype=object)), fh, protocol=4)
    return tmp_path / "merged.bin"


def test_overlap_in_the_written_file_is_said_with_its_area(tmp_path, monkeypatch):
    """Tool 1: two overlaps between write groups (20 x 100 m and 10 x 100 m) are cut, said and counted once."""
    geoms = [B(0, 0, 100, 100), B(80, 0, 200, 100), B(190, 0, 300, 100), B(400, 0, 500, 100)]
    (st, out, _), txt = quiet(pc.final_stage, groups(tmp_path, monkeypatch, geoms), tmp_path / "o.gpkg", CRS,
                              pc.pyproj.CRS(CRS), 0.2, False, 2)
    f = lines(txt, "FIXED")
    assert len(f) == 1 and "2 pairs of polygons in the written file overlapped -> cut (1 round, area change " in f[0], txt
    assert abs(number(r"area change ([+-][\d.,]+) acres", f[0]) + 3000 / ACRE) < 0.001
    g, _, _ = read_out(out)
    assert abs(shapely.area(g).sum() - 40000) < 0.1 and abs(shapely.union_all(g).area - 40000) < 0.1
    assert st["count"] == len(g) and abs(st["acres_exact"] - 40000 / ACRE) < 1e-4


def test_overlap_of_two_classes_in_the_written_file_is_said(tmp_path, monkeypatch):
    monkeypatch.setattr(pc, "FINAL_GROUP_BYTES", 1)
    with open(tmp_path / "c.bin", "wb") as fh:
        for g, c in ((B(95, -50, 100, 150), 81), (B(0, 0, 200, 100), 82)):
            pickle.dump({"wkb": shapely.to_wkb(np.array([g])), "cls": np.array([c], np.int32), "m2": np.array([g.area])}, fh)
    (_, out, _), txt = quiet(ppr.write_output, tmp_path / "c.bin", tmp_path / "o.gpkg", CRS, (81, 82), 2, unit="acres")
    f = lines(txt, "FIXED")
    assert len(f) == 1 and "1 pair of polygons in the written file overlapped" in f[0] and "written and checked again" in f[0]
    assert abs(number(r"area change ([+-][\d.,]+) acres", f[0]) + 500 / ACRE) < 0.001
    g, c, _ = read_out(out)
    assert abs(shapely.area(g[c == 82]).sum() - 19500) < 0.1 and abs(shapely.area(g[c == 81]).sum() - 1000) < 0.1


def notches(n, seed=0):
    """Polygons with a notch whose tip lies on their own slanted edge (valid in metres)."""
    r = np.random.default_rng(seed)
    x, y, w, h = r.uniform(3e5, 7e5, n), r.uniform(1e5, 2e6, n), r.uniform(40, 3000, n), r.uniform(420, 1300, n)
    dy, t = r.uniform(-300, 300, n), r.uniform(0.1, 0.9, n)
    tx, ty, top = x + t * w, y + t * dy, y + h
    xy = np.stack([np.c_[x, y], np.c_[x + w, y + dy], np.c_[x + w, top], np.c_[tx + 9, top], np.c_[tx, ty], np.c_[tx - 9, top],
                   np.c_[x, top], np.c_[x, y]], axis=1)
    g = shapely.polygons(xy)
    return g[shapely.is_valid(g)]


def test_shape_that_crosses_itself_after_the_projection_is_said(tmp_path, monkeypatch):
    g = notches(30_000)
    bad = g[~shapely.is_valid(pc.project_geoms(g, CRS, DEG))][:2]
    assert len(bad)
    real, asked = pc.repair, []

    def loses_ground(x, *a, **k):                       # what the plain repair can do to such a shape
        asked.append(len(x))
        return np.array([shapely.buffer(q, -1e-6) for q in real(x, *a, **k)], dtype=object)
    for k in range(1, len(bad) + 1):
        d = tmp_path / str(k)
        d.mkdir()
        geoms = [B(0, 0, 100, 100), *bad[:k]]
        monkeypatch.setattr(pc, "FINAL_GROUP_BYTES", 32 * 1024 ** 2)
        with open(d / "merged.bin", "wb") as fh:
            pickle.dump(shapely.to_wkb(np.array(geoms, dtype=object)), fh, protocol=4)
        monkeypatch.setattr(pc, "repair", loses_ground)
        (st, out, _), txt = quiet(pc.final_stage, d / "merged.bin", d / "o.gpkg", CRS, pc.pyproj.CRS(CRS), 0.2, False, 2)
        monkeypatch.setattr(pc, "repair", real)
        said = "1 shape crossed itself" if k == 1 else "2 shapes crossed themselves"
        assert asked and lines(txt, "FIXED") == [f"FIXED: {said} after the projection to degrees -> made again on the same "
                                                 f"ground, difference 0.000 acres"], txt
        assert st["repairs"]["reprojected"] == k and abs(st["acres_saved"] - sum(x.area for x in geoms) / ACRE) < 0.0005
        assert shapely.is_valid(read_out(out)[0]).all()


# ---------------------------------------------------------------- a clean layer in degrees
def hairlines(n=3000, seed=3):
    """Polygons that are valid in degrees and cross themselves by a hair only after the projection to metres, and one more."""
    rng, out = np.random.default_rng(seed), []
    for _ in range(n):
        x, y, w, h, t = *rng.uniform(0, 3000, 2), *rng.uniform(40, 200, 2), rng.uniform(0.2, 0.8)
        dy = rng.uniform(-30, 30)                        # a notch whose tip lies on the edge from (x, y) to (x + w, y + dy)
        tip = (x + t * w, y + t * dy)
        out.append(shapely.Polygon([(x, y), (x + w, y + dy), (x + w, y + h + 40), (tip[0] + 9, y + h + 40), tip,
                                    (tip[0] - 9, y + h + 40), (x, y + h + 40)]))
    g = pc.project_geoms(np.array([shapely.transform(p, lambda c: c + [500000, 100000]) for p in out], dtype=object), CRS, DEG)
    g = g[shapely.is_valid(g)]
    bad = ~shapely.is_valid(pc.project_geoms(g, DEG, CRS))
    assert bad.any()
    return g[bad]


def test_only_faults_of_the_file_are_counted():
    g = hairlines()
    rep = {}
    parts, rows = pc.project_clean(g, DEG, CRS, 2, rep)
    assert not rep and shapely.is_valid(parts).all() and set(rows) == set(range(len(g)))
    old, old_rows = pc.clean_polygons(pc.project_geoms(g, DEG, CRS), 2, {})                   # the same shapes as before
    assert (shapely.to_wkb(old) == shapely.to_wkb(parts)).all() and (old_rows == rows).all()
    bow = shapely.Polygon([(3, 1), (3.001, 1.001), (3.001, 1), (3, 1.0005)])
    for extra, n in (([bow], 1), ([bow, bow, None], 2)):
        rep = {}
        pc.project_clean(np.array(list(g) + extra, dtype=object), DEG, CRS, 2, rep)
        assert rep["invalid"] == n and rep.get("null", 0) == n - 1 and "projection" not in rep, rep


def test_clean_l1_in_degrees_gives_no_line(good):  # noqa: F811
    """What a tool of this folder has written is read again without a word (it is valid as saved)."""
    d, a, _, _ = good
    x0, y0 = 500000 + 60, 200000 - 1900
    g = pc.project_geoms(hairlines(), DEG, CRS)
    g = pc.project_geoms(shapely.transform(g, lambda c: c * [0.4, 0.4] + [500000 * 0.6 + 60, y0 - 0.4 * 100000]), CRS, DEG)
    g = g[shapely.is_valid(g)]
    keep = [i for i in np.flatnonzero(~shapely.is_valid(pc.project_geoms(g, DEG, "EPSG:32631")))]
    assert keep and x0
    code, txt = cli(d / "good.tif", save(d / "deg.gpkg", g[keep], DEG, driver="GPKG"), d / "o.gpkg", "--keep-slivers")
    assert code == 0 and not lines(txt, "FIXED") and txt.strip().endswith("RESULT: OK"), txt


# ---------------------------------------------------------------- repairs that need their reason
@pytest.mark.parametrize("table", [True, False])
@pytest.mark.parametrize("cut", ["4 bytes", "one shape", "half", "nothing left"])
def test_damaged_shx_is_made_again(tmp_path, cut, table):
    """Also without the .dbf, where a missing entry was a polygon lost without a word."""
    r, _ = small_raster(tmp_path)
    many = [shapely.box(4.001 + 0.0025 * i, 0.9860, 4.003 + 0.0025 * i, 0.9990) for i in range(5)]
    l1 = save(tmp_path / "l1.shp", many, DEG)
    args = ["--raster", str(r), "--l1", str(l1), "--workers", "2", "--max-memory-gb", "1", "--out"]
    if not table:
        l1.with_suffix(".dbf").unlink()
    code, txt = exits(pc.main, args + [str(tmp_path / "a.gpkg")])
    said = lines(txt, "FIXED")
    assert code == 0 and len(said) == (not table) and all("has no .dbf file" in q for q in said)
    x = l1.with_suffix(".shx")
    data = x.read_bytes()
    x.write_bytes(data[:{"4 bytes": -4, "one shape": -8, "half": len(data) // 2 + 1, "nothing left": 0}[cut]])
    bad = x.read_bytes()
    code, txt = exits(pc.main, args + [str(tmp_path / "b.gpkg")])
    assert code == 0 and [q for q in lines(txt, "FIXED") if "l1.shp has a damaged .shx file" in q] and len(lines(txt, "FIXED")) == 1 + len(said), txt
    assert shapes_of(tmp_path / "a.gpkg") == shapes_of(tmp_path / "b.gpkg") and x.read_bytes() == bad


def test_several_parts_are_a_note_and_no_fault(good):  # noqa: F811
    d, _, _, want = good
    two = shapely.multipolygons([box(5, 5, 99, 195), box(100, 5, 195, 195)])
    pyogrio.raw.write(str(d / "m.gpkg"), geometry=shapely.to_wkb(np.array([two], dtype=object)), field_data=[], fields=[],
                      geometry_type="MultiPolygon", crs="EPSG:32631", driver="GPKG")
    code, txt = cli(d / "good.tif", d / "m.gpkg", d / "o.gpkg")
    assert code == 0 and shapes_of(d / "o.gpkg") == want and txt.strip().endswith("RESULT: OK")
    assert [x for x in lines(txt, "NOTE") if "L1:" in x] == ["NOTE: L1: 1 multi-part feature split into single polygons."], txt


def test_corners_that_need_more_than_the_memory():
    """With the size per corner that is really used: one corner too many stops, the same polygon in enough memory does not."""
    n = 50_000
    t = np.linspace(0, 2 * np.pi, n)[:-1]
    g = np.array([shapely.Polygon(np.c_[np.cos(t), np.sin(t)]), shapely.box(0, 0, 1, 1)], dtype=object)
    need = int(shapely.get_num_coordinates(g).max()) * ppr.BYTES_PER_CORNER
    pc.check_corners("L1", g, need, ppr.BYTES_PER_CORNER)
    with pytest.raises(pc.UserError, match=r"one polygon of the L1 layer has 50,000 corners and does not fit"):
        pc.check_corners("L1", g, need - 1, ppr.BYTES_PER_CORNER)
    with pytest.raises(pc.UserError, match="does not fit"):
        pc.check_corners("L1", g, 10 ** 6, ppr.BYTES_PER_CORNER)


def test_shift_of_the_previous_report_is_named(tmp_path):
    fields = [B(120 * i, 120 * j, 120 * i + 100, 120 * j + 100) for i in range(12) for j in range(12)]
    l1 = write(tmp_path / "l1.gpkg", fields)
    p = write(tmp_path / "p.gpkg", [shapely.transform(g, lambda c: c + [0, 8]) for g in fields[::2]])
    pc.take_fixed()
    _, txt = quiet(pc.settle_crs, [(p, "previous report"), (l1, "L1")])
    w = lines(txt, "WARNING")
    assert len(w) == 1 and "the previous report p.gpkg looks shifted by about 8 m to the north against the L1" in w[0], txt


@pytest.mark.parametrize("dx, said", [(3, False), (12, True)])
def test_shift_with_nearly_no_gain_is_not_named(tmp_path, dx, said):
    """A part of FINAL lies beside L1, so the two differ by more than 1 %; moving it by 3 m would win back only 0.7 %."""
    fields = [B(500 * i, 500 * j, 500 * i + 400, 500 * j + 400) for i in range(5) for j in range(5)]
    l1 = write(tmp_path / "l1.gpkg", fields)
    away = [B(500 * i, 3000, 500 * i + 400, 3400) for i in range(2)]
    f = write(tmp_path / "f.gpkg", [shapely.transform(g, lambda c: c + [dx, 0]) for g in fields[1:]] + away)
    pc.take_fixed()
    _, txt = quiet(pc.settle_crs, [(f, "FINAL"), (l1, "L1")])
    assert len([x for x in lines(txt, "WARNING") if "looks shifted by about 12 m to the east" in x]) == said and bool(txt) == said, txt


def test_raster_that_changes_during_the_run(good, monkeypatch):  # noqa: F811
    d, a, l1, want = good
    r, real = raster(d / "r.tif", a), pc.merge_stage
    code, txt = cli(r, l1, d / "a.gpkg")
    assert code == 0 and "was changed while" not in txt

    def meanwhile(*x, **k):
        raster(r, np.where(a == 4, 5, a).astype(np.uint8))
        return real(*x, **k)
    monkeypatch.setattr(pc, "merge_stage", meanwhile)
    code, txt = cli(r, l1, d / "b.gpkg", "--neighbors", "8")
    w = [x for x in lines(txt, "WARNING") if "the input r.tif was changed while the tool was running. Run it again" in x]
    assert code == 0 and len(w) == 1 and "RESULT: OK WITH WARNINGS" in txt, txt


# ---------------------------------------------------------------- limits of the lines about the land
def test_cells_that_are_no_number_are_empty(good):  # noqa: F811
    d, a, l1, _ = good
    a = a.astype(np.float32)
    a[20:60, 10:190] = np.nan
    code, txt = cli(raster(d / "nan.tif", a), l1, d / "o.gpkg")
    w = lines(txt, "WARNING")
    assert code == 0 and len(w) == 1 and "have no image data" in w[0] and "RESULT: OK WITH WARNINGS" in txt
    assert abs(number(r"WARNING: ([\d,.]+) acres of L1", w[0]) - 40 * 180 * CELL) < 0.05
    assert abs(sum(v for _, v in shapes_of(d / "o.gpkg")) - (a == 1).sum() * CELL) < 0.05


@pytest.mark.parametrize("cells, word", [(5, None), (30, "NOTE"), (44, "WARNING"), (300, "WARNING")])
def test_limits_of_empty_land(good, cells, word):  # noqa: F811
    """L1 has 36,100 cells: below 0.2 acre (8 cells) nothing, up to 0.1 % (36 cells) a NOTE, above it a WARNING."""
    d, a, l1, _ = good
    a = a.copy()
    at = np.argwhere(a[5:195, 5:195] == 4)[:cells] + 5
    a[tuple(at.T)] = 255
    code, txt = cli(raster(d / "e.tif", a, nodata=255), l1, d / "o.gpkg")
    got = [x for x in txt.splitlines() if "have no image data" in x]
    assert code == 0 and len(got) == (word is not None) and all(x.startswith(word) for x in got), txt
    assert ("OK WITH WARNINGS" in txt) == (word == "WARNING")


@pytest.mark.parametrize("small, said", [(8, False), (14, True)])
def test_limit_of_the_cane_that_is_removed(good, small, said):  # noqa: F811
    """Single fields of 2 x 3 cells (0.148 acre) go with the minimum size: 48 of 588 cells (8 %) are not said, 84 of 624 are."""
    d, _, l1, _ = good
    a = np.full((N, N), 4, np.uint8)
    a[10:28, 10:40] = 1
    for k in range(small):
        a[40:42, 10 + 6 * k:13 + 6 * k] = 1
    code, txt = cli(raster(d / "s.tif", a), l1, d / "o.gpkg", "--no-filter")
    w = [x for x in lines(txt, "WARNING") if "filter and minimum size removed" in x]
    assert code == 0 and len(w) == said and ("OK WITH WARNINGS" in txt) == said, txt
    assert abs(sum(v for _, v in shapes_of(d / "o.gpkg")) - 540 * CELL) < 0.01


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
