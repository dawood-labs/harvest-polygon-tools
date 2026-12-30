"""Tool 2: conditions of automatic repairs, limits just above and just below, the check in small groups, the planner
(synthetic coordinates only). Run: python -m pytest -q tests/test_fix2_limits_and_speed.py"""
import re
import sys
from pathlib import Path

import numpy as np
import pytest
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402

from test_cloud_and_checks import base_args, by_class, case, classed, cli, run  # noqa: E402
from test_fix2_classes_overlaps_edges import check, drawn, last, season, told_all  # noqa: E402
from test_fixed_inputs import fixes  # noqa: E402
from test_postprocess_remaining import ACRE, CRS, B, quiet, same_set, write  # noqa: E402
from test_roles_inputs import ac, warns  # noqa: E402

pc = ppr.pc
UTM = ppr.pyproj.CRS(CRS)


@pytest.fixture
def d(tmp_path):
    return tmp_path


# ---------------------------------------------------------------- repairs that must not happen
@pytest.mark.parametrize("off, added", [(0, True), (3, False)])
def test_cloud_of_the_previous_report_is_added_only_when_l1_is_its_81(d, off, added):
    """L1 = the 81 of the previous report: its cloud land belongs to L1. An L1 that differs is taken as it is."""
    rep = classed(d / "rep.gpkg", [B(0, 0, 200, 100), B(0, 100, 200, 150), B(0, 150, 200, 200)], [81, 232, 82])
    l1 = write(d / "l1.gpkg", [B(0, 0, 200, 100 - off)])
    res, txt = run(write(d / "f.gpkg", [B(0, 0, 200, 80)]), l1, d / "o.gpkg", prev=rep)
    want = 30000 if added else 20000 - 200 * off
    assert abs(res["l1_union_acres"] - want / ACRE) < 1e-3
    assert any("without its cloud" in x for x in fixes(txt)) == added


@pytest.mark.parametrize("covers", [200, 190])
def test_a_final_larger_than_l1_is_used_as_given(d, covers):
    """The larger file fits the previous report: the files are never exchanged, one WARNING says what lies outside L1."""
    prev = classed(d / "prev.gpkg", [B(0, 0, 200, 150), B(0, 150, 200, 200)], [81, 82])
    big = write(d / "big.gpkg", [B(0, 0, 200, 200)])
    off = 200 - covers                                                                   # 190: one of the 20 fields lies beside
    small = write(d / "small.gpkg", [B(x, 0, x + 10, 100) for x in range(off, 200 + off, 10)])
    res, txt = quiet(ppr.run, big, small, d / "o.gpkg", prev=prev, workers=2, max_memory_gb=2, utm="EPSG:32631")
    out = 20000 if covers == 200 else 21000
    w = [x for x in txt.splitlines() if "If the two files were exchanged" in x]
    assert len(w) == 1 and w[0].startswith("WARNING:") and f"{out / ACRE:.3f} acres of it lie outside L1" in w[0].replace("of them", "of it"), txt
    assert abs(res["l1_union_acres"] - 20000 / ACRE) < 1e-3 and "of FINAL lie outside" not in txt


# ---------------------------------------------------------------- limits
def numbers(l1, diff, saved=True):
    st = {"l1_union_acres": l1, "noise_overlay_m2": 0.0, "noise": 0, "n81": 1, "n82": 1, "acres81": l1 / 2, "acres82": l1 / 2}
    wst = {"n81": 1, "n82": 1, "saved81": l1 / 2, "saved82": l1 / 2 + diff} if saved else None
    return ppr.area_check(st, wst, {"unit": "acres", "classes": "both"})


def test_equal_means_one_millionth_of_l1():
    allow = 0.0005 + 1e-6 * 800_000
    for diff, equal in ((0.9 * allow, True), (1.1 * allow, False), (-1.1 * allow, False), (8.0, False), (80.0, False)):
        assert numbers(800_000, diff)["equal"] is equal, diff


def test_rule_check_counts_what_is_shown():
    acres, rai = pc.get_unit("acres"), pc.get_unit("rai")
    for v, ok in ((0.0, True), (0.0004, True), (0.0006, False), (0.4, False)):
        for name in ("not82", "not232", "not_cloud"):
            assert ppr.rules_ok({"rules": {"not82": 0.0, name: v}}, acres) is ok, (name, v)
    assert not ppr.rules_ok({"rules": {"not82": 0.4}}, rai)


@pytest.mark.parametrize("cane, warned", [(151, True), (150.3, True), (150.05, False), (150, False)])
def test_more_cane_than_the_previous_report_left(d, cane, warned):
    """0.1 % more than was left standing is allowed (outlines drawn again), more is named."""
    l1 = write(d / "l1.gpkg", [B(0, 0, 2000, 2000)])
    prev = classed(d / "prev.gpkg", [B(0, 0, 2000, 1500), B(0, 1500, 2000, 2000)], [81, 82])
    _, txt = run(write(d / "f.gpkg", [B(0, 0, 2000, 10 * cane)]), l1, d / "o.gpkg", prev=prev)
    assert bool(warns(txt, "more cane is standing in FINAL")) == warned


@pytest.mark.parametrize("y, warned", [(98, False), (102, True), (116, True)])
def test_cloud_over_half_of_l1(d, y, warned):
    l1, f2, r1 = case(d)
    _, txt = run(f2, l1, d / "o.gpkg", prev=r1, cloud=write(d / "cloud.gpkg", [B(0, 200 - y, 200, 200)]))
    w = warns(txt, "of L1. Check that it is the cloud file")
    assert len(w) == warned and (not warned or f"{y / 2:.1f} %" in w[0])


def test_reports_of_another_area_or_a_later_date_are_not_offered(d):
    l1, _, r1 = case(d)
    r1.unlink()
    f = write(d / "only-remaining_2026-01-15.gpkg", [B(0, 0, 200, 100)])
    good = [B(0, 0, 200, 150), B(0, 150, 200, 200)]
    classed(d / "HM_2026-01-10.gpkg", good, [81, 82])
    classed(d / "HM_2026-02-10.gpkg", good, [81, 82])                                    # later than this report
    classed(d / "HM_2026-01-05.gpkg", [B(900000, 900000, 900200, 900150), B(900000, 900150, 900200, 900200)], [81, 82])
    _, txt = run(f, l1, d / "out_2026-01-15.gpkg")
    w = warns(txt, "no previous report was given")
    assert len(w) == 1 and "HM_2026-01-10" in w[0] and "2026-02-10" not in w[0] and "2026-01-05" not in w[0], w


def test_shifted_previous_report_is_named(d):
    rng = np.random.default_rng(3)
    g = [B(x, y, x + 60 + 30 * rng.random(), y + 60 + 30 * rng.random()) for x in range(0, 1000, 100) for y in range(0, 1000, 100)]
    l1 = write(d / "l1.gpkg", g)
    f = write(d / "f.gpkg", g[:80])
    for k, (dx, named) in enumerate(((20, True), (0, False))):
        prev = classed(d / f"p{k}.gpkg", [shapely.affinity.translate(x, dx, 0) for x in g], [81] * 90 + [82] * 10)
        _, txt = run(f, l1, d / f"o{k}.gpkg", prev=prev)
        assert bool(warns(txt, "the previous report " + prev.name + " looks shifted by about 20 m to the east")) == named, txt


def test_difficult_cuts_are_said_with_their_number(d, monkeypatch):
    l1, f2, r1 = case(d)
    l1 = write(d / "two.gpkg", [B(0, 0, 100, 200), B(100, 0, 200, 200)])

    def fails(real):
        def op(a, b, **kw):
            if "grid_size" not in kw and isinstance(a, shapely.Polygon) and a.area > 15000:
                raise shapely.errors.GEOSException("TopologyException")
            return real(a, b, **kw)
        return op
    monkeypatch.setattr(shapely, "intersection", fails(shapely.intersection))
    res, txt = run(f2, l1, d / "o.gpkg", workers=1, processes=1, threads=1)
    line = [x for x in fixes(txt) if "failed on a difficult shape" in x]
    assert len(line) == 1 and re.search(r"\b2 cuts failed", line[0]) and "repeated on a grid" in line[0], txt
    assert same_set(by_class(d / "o.gpkg")[82], [B(0, 100, 200, 200)], 0.05)


# ---------------------------------------------------------------- --check
def test_check_with_an_l1_that_is_a_report(d):
    l1, _, r1 = case(d)
    bad = drawn(d / "bad.gpkg", [(B(0, 0, 200, 100), 81), (B(0, 100, 200, 160), 82), (B(0, 160, 200, 200), 81)])
    code, txt = check(bad, r1, "--out", d / "copy.gpkg")
    assert code == 0 and "is a report with 1 harvested polygon (82) -> they stay harvested" in " ".join(" ".join(fixes(txt)).split())
    assert any(f"{ac(8000)} harvested before had another class in 1 place" in x for x in fixes(txt)), txt
    assert same_set(by_class(d / "copy.gpkg")[82], [B(0, 100, 200, 200)], 0.05)


@pytest.mark.parametrize("corners", [1, 60, 10 ** 9])
def test_check_of_a_damaged_layer_is_exact_in_any_groups(d, monkeypatch, corners):
    """Fields on a grid with a previous report and a cloud, damaged in every way: the classes of the repaired copy are the
    ones the method gives, computed here with plain polygons."""
    monkeypatch.setattr(ppr, "CHECK_CORNERS", corners)
    rng = np.random.default_rng(11)
    fields = [B(x, y, x + 100, y + 95) for x in range(0, 800, 100) for y in range(0, 800, 100)]
    prev82 = [shapely.box(*np.add(x.bounds, (0, 0, -40, 0))) for x in fields[::5]]
    clouds = [B(130, 130, 460, 300), B(500, 500, 700, 777)]
    l1, U = write(d / "l1.gpkg", fields), shapely.union_all
    prev = classed(d / "prev.gpkg", prev82 + [x.difference(U(prev82)) for x in fields], [82] * len(prev82) + [81] * len(fields))
    now82 = U([shapely.box(*np.add(x.bounds, (0, 0, 0, -50))) for x in fields[3::7]] + prev82)
    c = U(clouds).intersection(U(fields)).difference(U(prev82))
    good = {232: c, 82: now82.difference(c), 81: U(fields).difference(now82).difference(c)}
    rows = [(p, k) for k, v in good.items() for p in shapely.get_parts(v) if p.area > 0.01]
    code, txt = check(drawn(d / "good.gpkg", rows), l1, "--previous", prev, "--cloud", write(d / "cloud.gpkg", clouds))
    assert code == 0 and last(txt) == "RESULT: OK" and "nothing had to be repaired" in txt, txt
    bad, lost = [], []
    for k, (p, cls) in enumerate(rows):
        u = rng.random()
        if u < 0.12:
            lost.append(p)                                             # no polygon
        elif u < 0.24 and cls == 81:
            bad.append((p, 82 if u < 0.18 else 81))                    # another class, not known to be wrong
            good[bad[-1][1]], good[81] = (good[82].union(p), good[81].difference(p)) if u < 0.18 else (good[81], good[81])
        elif u < 0.40 and cls != 81:
            bad.append((p, 81 if cls == 232 or U(prev82).contains(p.buffer(-0.01)) else cls))
        elif u < 0.5:
            bad.append((p.union(p.centroid.buffer(20)), cls))
        else:
            bad.append((p, cls))
    bad.append((B(-50, -50, 40, 40), 81))                              # beside L1, and over another polygon
    bad.append((B(-200, 300, -100, 340), 82))                          # beside L1, alone
    # what the method gives: 82 of the report, cloud, then 81 before 82 before 232; land nobody has stays open
    has = {k: U([p for p, cls in bad if cls == k]).intersection(U(fields)) for k in (81, 82, 232)}
    want = {82: U(prev82), 232: c}
    known = U(prev82).union(c)
    want[81] = has[81].difference(known)
    want[82] = want[82].union(has[82].difference(known).difference(has[81]))
    want[232] = want[232].union(has[232].difference(known).difference(has[81]).difference(has[82]))
    code, txt = check(drawn(d / "bad.gpkg", bad), l1, "--previous", prev, "--cloud", d / "cloud.gpkg", "--out", d / "copy.gpkg")
    got = by_class(d / "copy.gpkg")
    for k in want:
        assert shapely.symmetric_difference(U(got[k]), want[k]).area < 0.5, k
    open_ = U(fields).difference(U(list(want.values()))).area
    assert (code == 0) == (open_ < 1) and told_all(txt) and "outside L1" in txt


def test_check_keeps_to_the_memory_and_threads_given(d, monkeypatch):
    l1, r1, cloud, rows = season(d)
    f = drawn(d / "g.gpkg", rows)
    code, txt = check(f, l1, "--previous", r1, "--cloud", cloud, "--max-memory-gb", "1.5")
    assert code == 0 and "using up to 1.5 GB and 2 threads" in txt and last(txt) == "RESULT: OK"
    monkeypatch.setattr(ppr, "CHECK_BYTES", 1e6)
    code, txt = check(f, l1, "--previous", r1, "--cloud", cloud, "--max-memory-gb", "1.5")
    assert code == 0 and len(warns(txt, "the check may need about")) == 1 and "1.5 GB are allowed" in txt and told_all(txt)


# ---------------------------------------------------------------- speed with the same result
def test_same_shape_is_the_same_land():
    a = B(0, 0, 100, 100)
    more = shapely.segmentize(a, 7)                                                      # corners on straight edges
    turned = shapely.Polygon(np.roll(shapely.get_coordinates(more)[:-1], 5, axis=0)[::-1])
    nw_se = a.difference(B(0, 90, 10, 100)).difference(B(90, 0, 100, 10))                # same area, box, centre and length
    ne_sw = a.difference(B(0, 0, 10, 10)).difference(B(90, 90, 100, 100))
    hole, other = a.difference(B(20, 20, 40, 40)), a.difference(B(20, 60, 40, 80))
    pairs = [(a, more, 1), (a, turned, 1), (nw_se, ne_sw, 0), (nw_se, shapely.reverse(nw_se), 1), (hole, other, 0), (hole, hole, 1),
             (a, hole, 0), (a, shapely.affinity.translate(a, 0.01, 0), 0), (a, B(0, 0, 100, 100.001), 0)]
    x, y = (np.array([p[k] for p in pairs], dtype=object) for k in (0, 1))
    assert ppr._same_shape(x, y, 0.001).tolist() == [bool(p[2]) for p in pairs]
    lon = pc.project_geoms(np.concatenate([x, y]), CRS, 4326)
    got = ppr._same_shape(lon[:len(x)], lon[len(x):], ppr.TOL_DEG)
    assert got.tolist() == [bool(p[2]) for p in pairs]


def test_added_and_removed_are_measured_the_same_way(d):
    """Fields that stayed, one cut, one new, one gone, one split in two: the acres are those of the plain cut."""
    fields = [B(120 * k, 0, 120 * k + 100, 100) for k in range(9)]
    old = [shapely.segmentize(x, 9) for x in fields[:6]] + [fields[6], B(840, 0, 890, 100), B(890, 0, 940, 100)]
    new = fields[:5] + [B(600, 0, 660, 100), fields[7], fields[8]]
    prev = classed(d / "prev.gpkg", old, [81] * 8 + [82])
    l1 = write(d / "l1.gpkg", new)
    res, txt = run(write(d / "f.gpkg", new[:4]), l1, d / "o.gpkg", prev=prev)
    U = shapely.union_all
    want = [U(new).difference(U(old)).area / ACRE, U(old).difference(U(new)).area / ACRE]
    assert f"{want[0]:,.3f} acres added, {want[1]:,.3f} acres removed" in warns(txt, "L1 may have changed")[0]


def test_planner_counts_a_big_final_polygon_once_per_chunk():
    l1 = np.array([B(10 * i, 10 * j, 10 * i + 9, 10 * j + 9) for i in range(40) for j in range(40)], dtype=object)
    fg = np.array([shapely.segmentize(B(0, 0, 400, 400), 0.05)], dtype=object)            # 32,001 corners over everything
    chunks, _, per_worker = ppr.plan_chunks(l1, fg, 6, 12 * 1024 ** 3)
    n = shapely.get_num_coordinates(fg)[0] + 5 * max(len(c) for c in chunks)
    assert len(chunks) > 6 and sorted(np.concatenate(chunks)) == list(range(1600))
    assert per_worker <= ppr.WORKER_BASE_BYTES + n * ppr.BYTES_PER_VERTEX
    p, t = ppr.plan_layout(49, 2_000_000 * ppr.BYTES_PER_VERTEX, int(2.8 * 1024 ** 3), 6, 15)
    assert p * t >= 6                                                                    # 2 million corners per chunk: six fit
