"""The shared repair of invalid shapes (preprocess_classified.repair): a hole stays a hole, no land is added or removed
without a word, valid shapes are not touched (synthetic coordinates only). Run: python -m pytest -q tests/test_repair.py"""
import sys
import tempfile
from pathlib import Path

import numpy as np
import pytest
import shapely
from shapely.geometry import MultiPolygon, Polygon

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402
import preprocess_classified as pc  # noqa: E402
import test_harvest_stats_excel as th  # noqa: E402
from test_cloud_and_checks import by_class, classed, run  # noqa: E402
from test_postprocess_remaining import ACRE, CRS, B, read_out, write  # noqa: E402


def holes_along_the_shell(n=3000, seed=3):
    """Quadrangles with a hole that runs along a slanted shell edge, both edges cut into steps of another length: the
    rounding of the vertices makes them cross by about 1e-10 m, as after a reprojection. Only the invalid ones."""
    rng, out = np.random.default_rng(seed), []
    step = lambda a, b, k: [tuple(a + (b - a) * t) for t in np.linspace(0, 1, k + 1)[:-1]]          # noqa: E731
    while len(out) < n:
        o = rng.uniform((3e5, 1.6e6), (8e5, 1.9e6))
        q = o + np.array([(0, 0), (90, rng.uniform(-8, 8)), (110, 60), (rng.uniform(-9, 9), 55)])
        t0, t1, u = rng.uniform(0, .3), rng.uniform(.6, 1), rng.uniform(.2, .8)
        top0, top1 = q[2] + (q[3] - q[2]) * t0, q[2] + (q[3] - q[2]) * t1
        side = q[1] + (q[2] - q[1]) * u
        mid = o + (45, 25)
        shell = [p for a, b in zip(q, np.roll(q, -1, axis=0)) for p in step(a, b, int(rng.integers(2, 6)))]
        ring = [q[2], top1, mid, side] if rng.random() < .5 else [top0, top1, mid, side]
        ring = [p for a, b in zip(ring, ring[1:] + ring[:1]) for p in step(np.array(a), np.array(b), int(rng.integers(2, 6)))]
        p = Polygon(shell, [ring])
        if not p.is_valid:
            out.append(p)
    return np.array(out, dtype=object)


def test_hole_along_the_shell_is_not_filled():
    g = holes_along_the_shell()
    drawn = shapely.area(g)
    assert (np.abs(shapely.area(shapely.make_valid(g)) - drawn) > 1).sum() > 0          # plain make_valid adds land here
    rep = {}
    r = pc.repair(g, 4, rep)
    assert shapely.is_valid(r).all() and np.abs(shapely.area(r) - drawn).max() < 1e-3
    assert "repair_big" not in rep and abs(rep["repair_m2"]) < 1e-3
    assert "(area unchanged)" in pc.report_text({**rep, "invalid": len(g)})


def test_bow_tie_overlapping_holes_and_overlapping_parts_are_named(capsys):
    bow = Polygon([(0, 0), (100, 100), (100, 0), (0, 100)])                                    # as drawn: area 0
    two = Polygon([(200, 0), (300, 0), (300, 100), (200, 100)],
                  [[(220, 20), (260, 20), (260, 60), (220, 60)], [(240, 40), (280, 40), (280, 80), (240, 80)]])
    multi = MultiPolygon([shapely.box(400, 0, 500, 100), shapely.box(450, 0, 550, 100)])
    ok = shapely.box(600, 0, 700, 100)
    g = np.array([shapely.transform(x, lambda c: c + (5e5, 1e5)) for x in (bow, two, multi, ok)], dtype=object)
    rep = {}
    r = pc.repair(g, 1, rep)
    assert np.allclose(shapely.area(r), [5000, 10000 - 2800, 15000, 10000]) and r[3] is g[3]
    assert rep["repair_big"] == 3 and [round(x[0]) for x in rep["repair_worst"]] == [5000, -5000, 400]
    pc.set_report_unit("acres")
    pc.say_repairs("L1", {**rep, "invalid": 3})
    out = capsys.readouterr().out
    assert "changed the area of 3 shapes by more than 1 m2" in out and f"{5000 / ACRE:+.3f} acres at x 500050, y 100050" in out
    assert f"3 invalid polygons repaired (area change {400 / ACRE:+.3f} acres)" in out


def test_valid_shapes_and_single_geometries():
    g = np.array([shapely.box(0, 0, 1, 1), None, Polygon()], dtype=object)
    assert pc.repair(g) is g
    p = Polygon([(0, 0), (1, 1), (1, 0), (0, 1)])
    assert pc.repair(g[0]) is g[0] and abs(pc.repair(p).area - 0.5) < 1e-9


def test_degrees_are_measured_in_m2():
    d = 100 / 111_320
    rep = {}
    pc.repair(np.array([Polygon([(10, 0), (10 + d, d), (10 + d, 0), (10, d)])], dtype=object), 1, rep)
    assert abs(rep["repair_m2"] - 5000) < 1


def test_gate_keeps_every_part_of_a_cut_polygon():
    """A polygon cut in two by a polygon of a lower class keeps both parts (the smaller one was lost)."""
    a, b = shapely.box(100, 0, 101, 1), shapely.box(100.4, -1, 100.5, 2)
    g, rows, changed = pc.gate(np.array([b, a], dtype=object), np.array([81, 82]))
    assert len(g) == 3 and rows.tolist() == [0, 1, 1] and changed.tolist() == [False, True, True]
    assert abs(shapely.area(g).sum() - (0.3 + 0.9)) < 1e-9


@pytest.mark.parametrize("order", [(0, 1, 2), (0, 2, 1), (2, 1, 0), (1, 0, 2)])
def test_gate_compares_the_smaller_part_with_later_overlaps(order):
    """A 81 strip cuts a 82 bar in two; another 81 square lies on the bar's smaller part. Any order: nothing overlaps
    and the union keeps its area."""
    s = 1e-3                                                                            # degrees: about 100 m
    g = np.array([shapely.box(10 + 6 * s, 9.99, 10 + 7 * s, 10.01), shapely.box(10 + 8 * s, 10 - s, 10 + 9 * s, 10 + s / 2),
                  shapely.box(10, 10, 10 + 10 * s, 10 + s)], dtype=object)[list(order)]
    cls = np.array([81, 81, 82])[list(order)]
    want, rep = shapely.area(shapely.union_all(g)), {}
    out, rows, _ = pc.gate(g, cls, rep)
    assert len(pc._real_overlaps(out, pc.min_area_deg(out))) == 0
    assert abs(shapely.area(out).sum() - want) < 1e-12 and abs(shapely.area(shapely.union_all(out)) - want) < 1e-12
    assert abs(shapely.area(out)[cls[rows] == 82].sum() - (10 - 1 - 0.5) * s * s) < 1e-12
    assert rep["overlap_rounds"] <= 2


@pytest.mark.parametrize("ext", ["shp", "gpkg", "geojson"])
def test_overlap_between_write_groups_is_cut_in_the_saved_file(ext):
    """The gate sees one group at a time: overlapping polygons of two groups are found in the written file, cut there
    and the file is written again."""
    import pickle
    d = Path(tempfile.mkdtemp())
    geoms = [B(95, -50, 100, 150), B(110, 0, 120, 60), B(0, 0, 200, 100), B(300, 0, 400, 100)]          # 81, 81, 82, 82
    old, pc.FINAL_GROUP_BYTES = pc.FINAL_GROUP_BYTES, 1                                        # every chunk its own group
    try:
        with open(d / "c.bin", "wb") as fh:
            for g, c in zip(geoms, (81, 81, 82, 82)):
                pickle.dump({"wkb": shapely.to_wkb(np.array([g])), "cls": np.array([c], np.int32),
                             "m2": np.array([g.area])}, fh)
        res, written, _ = ppr.write_output(d / "c.bin", d / f"o.{ext}", CRS, (81, 82), 2, unit="acres")
    finally:
        pc.FINAL_GROUP_BYTES = old
    g, c, col = read_out(written)
    assert res["geom"]["overlaps"] == 0 and pc.geometry_ok(res["geom"]) and res["count"] == len(g)
    want = shapely.union_all(np.array(geoms)).area
    m2 = shapely.area(g)
    assert abs(m2.sum() - want) < 0.01 and abs(shapely.union_all(g).area - want) < 0.01
    for k in (81, 82):
        assert res[f"n{k}"] == (c == k).sum() and abs(res[f"saved{k}"] - m2[c == k].sum() / ACRE) < 1e-5
        assert abs(res[f"acres{k}"] - np.asarray(col)[c == k].sum()) < 1e-9


@pytest.mark.parametrize("seed", [3, 4])
def test_island_of_the_other_class_is_counted_once(seed):
    """82 with a hole along its edge (previous report, invalid as saved) and remaining cane inside the hole: the classes
    add up to L1 and the hole stays remaining cane."""
    g = holes_along_the_shell(400, seed)
    bad = g[np.abs(shapely.area(shapely.make_valid(g)) - shapely.area(g)) > 1]
    assert len(bad)
    p = bad[0]
    d = Path(tempfile.mkdtemp())
    shell = shapely.buffer(shapely.box(*p.bounds), 20)
    l1 = write(d / "l1.gpkg", [shell])
    final = write(d / "f.gpkg", [shell])                                               # all of it remaining cane
    prev = classed(d / "prev.gpkg", [p], [82])
    res, txt = run(final, l1, d / "o.gpkg", prev=prev)
    got = by_class(d / "o.gpkg")
    assert abs(sum(shapely.area(got[82])) - p.area) < 0.05
    assert abs(sum(shapely.area(got[82])) + sum(shapely.area(got[81])) - shell.area) < 0.05
    assert "FIXED: previous report" in txt and "(area unchanged)" in txt


def test_overlap_check_finds_the_same_pairs_as_relate():
    rng = np.random.default_rng(5)
    x, y, w, h = rng.uniform(0, 60, (4, 1500)) * np.array([[1], [1], [.05], [.05]])
    g = shapely.box(np.round(x), np.round(y), np.round(x) + np.ceil(w), np.round(y) + np.ceil(h))          # many only touch
    got = {tuple(p) for p in pc._real_overlaps(g, 1e-9).tolist()}
    i, j = shapely.STRtree(g).query(g)
    want = {(a, b) for a, b in zip(i.tolist(), j.tolist()) if a < b and shapely.relate(g[a], g[b])[0] == "2"}
    assert got == want and got


def test_tool3_counts_the_hole_only_once(tmp_path):
    p = next(x for x in holes_along_the_shell(400, 3) if abs(shapely.make_valid(x).area - x.area) > 1)
    q = shapely.transform(p, lambda c: c - np.floor(p.bounds[:2]) + (500100, 100100))
    if q.is_valid:                                         # (moved, the rounding is another one: use the shape in place)
        q = p
    bp = th.write(tmp_path / "b.gpkg", [shapely.buffer(shapely.box(*q.bounds), 500)], {"region": ["North"]})
    rp = th.report(tmp_path / "r.gpkg", [q, B(900, 900, 950, 950)] if q is not p else [q, shapely.buffer(
        shapely.box(*q.bounds), 60).difference(shapely.buffer(shapely.box(*q.bounds), 50))], [82, 81])
    _, _, o = th.run(tmp_path, bp, ["region"], rp, "2026-01-10", "s.xlsx")
    head, rows = th.stats_table(o)[:2]
    k = next(i for i, x in enumerate(head) if "Harvested" in str(x) and "10-01-2026" in str(x))
    assert abs(rows[0][k] - q.area / ACRE) < 1e-3
