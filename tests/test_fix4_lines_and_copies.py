"""Tool 3: lines that must be said, polygons that are in a report twice, a repair that comes back as a collection, and names in the
file the tool joined itself. Synthetic data only."""
import time
from pathlib import Path

import numpy as np
import shapely

import harvest_stats_excel as hs
import preprocess_classified as pc
from test_boundary_levels import crop_report, level_files
from test_harvest_stats_excel import B, CRS, UNIT_BOXES, boundary, crop_squares, harvest_classes, quiet, report, run, stats_table, step_rule, write
from test_stats_report_date import D1, LV, lines


# ---------------------------------------------------------------- the lines
def test_a_joined_boundary_with_a_path_too_long_for_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(pc, "WINDOWS", True)
    monkeypatch.setattr(pc, "WINDOWS_PATH", 200)
    long = tmp_path / ("a" * 180) / "o.xlsx"
    path, txt = quiet(hs.joined_path, long)
    f = lines(txt, "FIXED")
    assert len(f) == 1 and "the path of the joined boundary is too long for Windows" in f[0] and str(path) in f[0].replace("\n", ""), txt
    assert path.name.endswith("_boundary_levels.gpkg") and path.parent.is_dir() and len(str(path)) < 200
    short = Path("/t/o.xlsx")
    path, txt = quiet(hs.joined_path, short)
    assert not txt and path == Path("/t/o_boundary_levels.gpkg")
    monkeypatch.setattr(pc, "WINDOWS", False)
    path, txt = quiet(hs.joined_path, long)
    assert not txt and path.parent == long.parent


def test_a_level_field_written_another_way_is_said(tmp_path):
    bp, crops = boundary(tmp_path / "b.gpkg"), crop_squares()
    r = report(tmp_path / "r.gpkg", crops, harvest_classes(crops, step_rule(700)))
    _, txt, good = run(tmp_path, bp, LV, r, D1, "good.xlsx")
    assert not lines(txt, "FIXED")
    _, txt, o = run(tmp_path, bp, ["REGION", "block"], r, D1, "o.xlsx")
    f = lines(txt, "FIXED")
    assert len(f) == 1 and "the boundary layer b.gpkg has no field 'REGION' -> its field 'region' is used" in f[0], txt
    assert stats_table(o)[1] == stats_table(good)[1]


# ---------------------------------------------------------------- polygons that are in the report twice
def by_pairs(crop, codes):
    """drop_copies, one polygon after the other."""
    keep, seen, same, other = [], [], 0.0, 0.0
    for g, c in zip(crop, codes):
        twins = [d for h, d in seen if shapely.equals(g, h)]
        keep.append(c not in twins)
        same, other = same + (g.area if c in twins else 0), other + (g.area if twins and c not in twins else 0)
        if c not in twins:
            seen.append((g, c))
    return keep, same, other


def test_copies_in_any_order_and_class():
    rng = np.random.default_rng(5)
    base = crop_squares(x1=600, y1=600)
    turned = [shapely.Polygon(np.roll(shapely.get_coordinates(g)[:-1], 1, axis=0)) for g in base]          # another first corner
    near = [shapely.Polygon([(g.bounds[0], g.bounds[1]), (g.bounds[2], g.bounds[1]), (g.bounds[2], g.bounds[3])]) for g in base]
    pool = base * 2 + turned + near + near
    crop = np.array([pool[i] for i in rng.permutation(len(pool))], dtype=object)
    codes = rng.integers(0, 3, len(crop))
    keep, same, other = hs.drop_copies(crop, codes)
    k, s, o = by_pairs(crop, codes)
    assert keep.tolist() == k and abs(same - s) < 1e-6 and abs(other - o) < 1e-6 and not all(k)
    keep, same, other = hs.drop_copies(np.array(base, dtype=object), np.zeros(len(base), int))
    assert keep.all() and same == other == 0


def test_copies_of_a_whole_report_take_time_in_line_with_its_size():
    def seconds(n):
        x, y = (np.arange(n) % 400) * 50.0, (np.arange(n) // 400) * 50.0
        g = shapely.box(x, y, x + 45, y + 45)
        g, t = np.concatenate([g, g]), time.process_time()
        assert hs.drop_copies(g, np.ones(2 * n, int))[0].sum() == n
        return time.process_time() - t
    seconds(1000)
    assert seconds(32_000) < 16 * max(seconds(4_000), 0.01)                 # (8 times the polygons; every pair would be 64 times)


# ---------------------------------------------------------------- the repair of a shape that only the projection broke
def test_a_repair_that_leaves_a_loose_line_is_no_fault_of_the_file(monkeypatch):
    """Right in the file, crossed after the projection, and the repair gives polygons and a loose line."""
    g = shapely.Polygon([(3.0, 0.9), (3.01, 0.9), (3.01, 0.91), (3.0, 0.91)])
    real = pc.project_geoms

    def bent(geoms, a, b, workers=1):
        xy = shapely.get_coordinates(real(geoms, a, b, workers))
        x0, y0 = xy.min(axis=0)
        return np.array([shapely.Polygon([(x0, y0), (x0 + 1000, y0), (x0 + 1000, y0 + 1000), (x0 + 500, y0 - 1e-6), (x0, y0 + 1000)])],
                        dtype=object)
    monkeypatch.setattr(pc, "project_geoms", bent)
    monkeypatch.setattr(pc, "repair", lambda x, workers=1, rep=None, **k: np.array([shapely.GeometryCollection(
        [shapely.make_valid(p), shapely.LineString([(0, 0), (1, 1)])]) if not shapely.is_valid(p) else p for p in x], dtype=object))
    rep = {}
    parts, row = hs.clean_projected(np.array([g], dtype=object), "EPSG:4326", CRS, 1, rep)
    assert rep.get("projected") == 1 and not rep.get("invalid") and (shapely.get_type_id(parts) == 3).all() and set(row) == {0}, rep
    assert not lines(quiet(hs.say_shapes, "report", rep, [])[1], "FIXED")


# ---------------------------------------------------------------- the names in the file the tool joined itself
def test_the_joined_boundary_is_not_judged_again(tmp_path, monkeypatch):
    files = level_files(tmp_path / "levels")
    asked = []
    real = hs.thai_text
    monkeypatch.setattr(hs, "thai_text", lambda col: asked.append(1) or real(col))
    r = crop_report(tmp_path)
    _, txt, o = run(tmp_path, [str(f) for f in files], [], r, "2026-01-10", "o.xlsx")
    joined = hs.joined_path(o)
    before = len(asked)
    assert joined.is_file() and before
    data = [np.array(["x"], dtype=object)]
    assert hs.fix_thai(joined, ["part"], data, "boundary") is data and len(asked) == before
    assert hs.fix_thai(write(tmp_path / "other.gpkg", UNIT_BOXES[:1], {"part": ["x"]}), ["part"], data, "boundary") and len(asked) == before + 1
    assert B(0, 0, 1, 1).is_valid
