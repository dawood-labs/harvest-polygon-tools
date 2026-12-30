"""postprocess_remaining.py: a cloud file made of the cane polygons, FINAL larger than L1, a rule check that never trusts one
wrong intersection, a cloud in the wrong zone, lost corners, incremental seasons, land covered twice in --check. Every bad
input has its good twin without a new line (synthetic coordinates only). Run: python -m pytest -q tests/test_fix4_cloud_and_l1.py"""
import sys
from pathlib import Path

import numpy as np
import pyogrio.raw
import pyproj
import pytest
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402
from test_cloud_and_checks import case, classed, cli, run  # noqa: E402
from test_fix_tool2_roles import land  # noqa: E402
from test_fixed_inputs import fixes, result  # noqa: E402
from test_postprocess_remaining import ACRE, B, same_set, write  # noqa: E402
from test_roles_inputs import ac, stops, warns  # noqa: E402

pc = ppr.pc


@pytest.fixture
def d(tmp_path):
    return tmp_path


def lines(txt):
    """The lines for the user, without the one about a large new harvest (these small layers are cut quickly)."""
    return [x for x in txt.splitlines() if x.startswith(("FIXED:", "WARNING:", "NOTE:")) and "of the standing cane" not in x]


def fields(n, x0=0):
    return [B(x0 + 100 * i, 100 * j, x0 + 100 * i + 96, 100 * j + 96) for i in range(n // 4) for j in range(4)]


def test_only_the_cane_layer_itself_is_refused_as_cloud(d):
    """Every polygon of both files has its twin: stop, also from a saved overlay. Picked fields, a cloud cut to the fields, or the
    cane layer before some fields were removed: used as cloud, with one WARNING only when nearly all cane becomes cloud."""
    g = fields(40)
    l1, f = write(d / "l1.gpkg", g), write(d / "f.gpkg", g[:20])
    same = write(d / "same.gpkg", g[:20][::-1])
    text = "is the remaining-cane layer .* itself"
    stops(text, f, l1, d / "o.gpkg", cloud=same)
    run(f, l1, d / "o.gpkg", cloud=write(d / "c0.gpkg", [B(0, 0, 150, 150)]))              # and from a saved overlay
    stops(text, f, l1, d / "o.gpkg", cloud=same)
    a, shapes = 96 * 96, "cloud polygons have the shapes of the remaining-cane layer"
    for k, (c, share, twins) in enumerate((
            (g[:21], "100.0", "20 of 21"), (g[:18], "90.0", "18 of 18"), (g[:17], None, None), (g[:4], None, None),
            ([shapely.buffer(x, -1.0, join_style="mitre") for x in g[:20]], "95.9", ""), ([B(-50, -50, 520, 400)], "100.0", ""),
            ([B(-50, -50, 480, 210)], None, None), (g[20:], None, None))):
        res, txt = run(f, l1, d / f"o{k}.gpkg", cloud=write(d / f"c{k + 1}.gpkg", c))
        w = [x for x in warns(txt, "of the remaining cane") if "become cloud (232)" in x]
        assert len(w) == (share is not None), (k, txt)
        assert not w or f"({share} %)" in w[0] and (f"{twins} {shapes}" if twins else shapes) in w[0] + ("" if twins else shapes), w
        assert not w or twins or shapes not in w[0], w
        assert k != 2 or abs(res["acres232"] - 17 * a / ACRE) < 1e-2


def test_twins_are_found_within_one_centimetre(d):
    a = np.array(fields(8), dtype=object)
    near = shapely.transform(a, lambda xy: xy + 0.004)
    assert ppr.twin_polygons(a, near[::-1], ppr.TOL_M) == (8, 8)
    assert ppr.twin_polygons(a, shapely.transform(a, lambda xy: xy + 0.05), ppr.TOL_M) == (0, 0)
    assert ppr.twin_polygons(a, shapely.convex_hull(shapely.buffer(a, -1)), ppr.TOL_M) == (0, 0)
    turned = np.array([shapely.Polygon([(0, 0), (90, 0), (90, 60)])], dtype=object)       # the same box, another shape
    other = np.array([shapely.Polygon([(0, 0), (90, 60), (0, 60)])], dtype=object)
    assert ppr.twin_polygons(turned, other, ppr.TOL_M) == (0, 0)


def test_a_large_cloud_is_only_measured_on_l1(d):
    """A cloud file that is larger than L1 is normal; one that covers most of L1 is named."""
    l1, f2, r1 = case(d)
    txt = run(f2, l1, d / "a.gpkg", prev=r1, cloud=write(d / "c.gpkg", [B(-3000, -3000, 60, 60)]))[1]
    assert not warns(txt, "Check that it is the cloud file")
    txt = run(f2, l1, d / "b.gpkg", prev=r1, cloud=write(d / "c2.gpkg", [B(-3000, -3000, 190, 190)]))[1]
    assert len(warns(txt, "of L1. Check that it is the cloud file")) == 1


def test_land_taken_out_of_l1_does_not_come_back(d):
    """L1 was made smaller and nothing was cut: FINAL is as large as the old L1 and equal to the report. No exchange."""
    l1, _, r1 = case(d)
    small = write(d / "small.gpkg", [B(0, 0, 200, 120)])
    res, txt = run(write(d / "f.gpkg", [B(0, 0, 200, 200)]), small, d / "o.gpkg", prev=r1)
    w = warns(txt, "If the two files were exchanged")
    assert len(w) == 1 and ac(200 * 80) in w[0] and same_set(land(res, 81), [B(0, 0, 200, 120)], 0.05) and not len(land(res, 82))
    f = write(d / "f1.gpkg", [B(-0.2, -0.2, 200.2, 100)])                    # a thin rim beside L1 is normal
    assert not warns(run(f, l1, d / "p.gpkg", prev=r1)[1], "exchanged")
    twice = write(d / "f2.gpkg", [B(0, 0, 200, 200), B(0, 0, 200, 60)])      # larger only because it is drawn twice
    assert not warns(run(twice, l1, d / "q.gpkg")[1], "exchanged")


def wrong_intersection(monkeypatch):
    """shapely.intersection as the overlay code calls it, wrong for every pair: it gives back the whole first polygon."""
    real = ppr._cut

    def cut(op, a, b, tol):
        return a if op is shapely.intersection else real(op, a, b, tol)
    monkeypatch.setattr(ppr, "_cut", cut)


def test_rule_check_does_not_trust_one_intersection(monkeypatch):
    a, c = np.array([B(0, 0, 100, 100)], dtype=object), np.array([B(100, 0, 200, 100), B(99.99, 40, 160, 41)], dtype=object)
    with ppr.ThreadPoolExecutor(1) as ex:
        true = ppr.confirmed(np.array([5000.0]), np.array([5000.0]), a, np.array([B(50, 0, 200, 100)], dtype=object), 1e-3, ex)
        assert abs(true[0] - 5000) < 1e-6                                    # a real overlap keeps its size
        wrong = ppr.confirmed(np.array([10000.0]), np.array([10000.0]), a, c[:1], 1e-3, ex)
        assert wrong[0] == 0.0                                               # polygons that only touch: nothing is left of it
        assert ppr.confirmed(np.array([10000.0]), np.array([10000.0]), a, c[1:], 1e-3, ex)[0] < 0.1
        left = ppr._really_left(np.array([B(0, 0, 100, 100)] * 2, dtype=object), np.array([B(0, 0, 100, 100)], dtype=object),
                                1e-3, ex, 1)
        assert np.allclose(left, 0)
        assert abs(ppr._really_left(a, np.array([B(0, 0, 100, 30), B(0, 20, 50, 40)], dtype=object), 1e-3, ex, 1)[0] - 6500) < 1e-6


def test_the_rule_check_of_a_saved_file(d, monkeypatch):
    """A strip of 0.3 mm beside the report and the cloud is nothing, also when the intersection comes back as the whole field;
    a real strip is still found."""
    p, m = d / "p.gpkg", pyproj.CRS(32631)
    measure = lambda y: ppr.rule_check(p, np.array([B(0, y, 200, 200)], dtype=object), None, m, m, ppr.TOL_M, 1)   # noqa: E731
    g = pc.project_geoms(np.array([B(0, 0, 200, 100)], dtype=object), m, 4326)
    pyogrio.raw.write(str(p), geometry=shapely.to_wkb(g), field_data=[np.array([81])], fields=["predicted"], crs="EPSG:4326",
                         geometry_type="Polygon", driver="GPKG", layer="p")
    assert measure(99.9997)["not82"] == 0.0 and abs(measure(90)["not82"] - 2000 / ACRE) < 1e-3
    wrong_intersection(monkeypatch)
    assert measure(99.9997)["not82"] < 1e-4 and abs(measure(90)["not82"] - 2000 / ACRE) < 1e-3


def test_a_good_result_is_not_refused_for_a_wrong_intersection(d, monkeypatch):
    """The rule check of a finished run: right with a broken intersection, and it still finds land that is really wrong."""
    l1, f2, r1 = case(d)
    zero = np.array(B(0, 0, 1, 1).bounds[:2])                                # (saved edges cross the drawn ones by a hair)
    slanted = shapely.Polygon(zero + [(50, 50), (93, 61), (88, 97), (47, 90)])
    run(f2, l1, d / "o.gpkg", prev=r1, cloud=write(d / "c.gpkg", [slanted]))
    base = ["--l1", l1, "--utm", "31N", "--workers", "2", "--previous", r1, "--cloud", d / "c.gpkg"]
    wrong_intersection(monkeypatch)
    code, txt = cli(["--check", d / "o.gpkg", *base])
    assert code == 0, txt
    monkeypatch.undo()
    bad = classed(d / "bad.gpkg", [B(0, 0, 200, 100), B(0, 100, 200, 200)], [81, 82])      # the cloud is still 81
    code, txt = cli(["--check", bad, *base])
    assert f"{ac(slanted.area)} under the cloud had another class" in txt, txt


def test_the_repair_does_not_paint_a_field_for_a_wrong_intersection(d, monkeypatch):
    """--check: harvested land of the previous report covers 0.3 mm of a field; the broken intersection says all of it."""
    l1 = write(d / "l1.gpkg", [B(0, 0, 200, 200)])
    p = classed(d / "p.gpkg", [B(0, 0, 200, 100), B(0, 100, 200, 200)], [81, 82])
    r = classed(d / "r.gpkg", [B(0, 99.9997, 200, 200), B(0, 0, 200, 99.9997)], [82, 81])
    argv = ["--check", p, "--l1", l1, "--utm", "31N", "--workers", "2", "--previous", r]
    want = cli(argv)
    assert want[0] == 0 and "nothing had to be repaired" in want[1], want[1]
    wrong_intersection(monkeypatch)
    code, txt = cli(argv)
    assert code == 0 and "nothing had to be repaired" in txt, txt


def test_a_cloud_of_the_wrong_zone(d):
    """The file says zone 32N, its numbers are those of L1's zone 31N: read there, with one WARNING; nothing else is moved."""
    l1, f2, r1 = case(d)
    c = [B(50, 50, 90, 90)]
    want = run(f2, l1, d / "want.gpkg", prev=r1, cloud=write(d / "c.gpkg", c))
    bad = write(d / "bad.gpkg", c, crs="EPSG:32632")
    for k in (0, 1):                                                         # new and again
        res, txt = run(f2, l1, d / "o.gpkg", prev=r1, cloud=bad)
        w = warns(txt, "32N")
        assert result(res["written"]) == result(want[0]["written"]) and len(w) == 1 and "31N" in w[0], txt
        assert not warns(txt, "does not touch L1: no 232")
    code, txt = cli(["--check", d / "o.gpkg", "--l1", l1, "--utm", "31N", "--workers", "2", "--previous", r1, "--cloud", bad])
    assert code == 0 and len(warns(txt, "32N")) == 1, txt
    tr = pyproj.Transformer.from_crs(32631, 32632, always_xy=True)           # the good twin: really drawn in zone 32N
    good = shapely.transform(np.array(c, dtype=object), lambda xy: np.column_stack(tr.transform(xy[:, 0], xy[:, 1])))
    res, txt = run(f2, l1, d / "g.gpkg", prev=r1, cloud=write(d / "good.gpkg", list(good), crs="EPSG:32632"))
    assert len(lines(txt)) == len(lines(want[1])) and same_set(land(res, 232), c, 0.5)
    txt = run(f2, l1, d / "h.gpkg", prev=r1, cloud=write(d / "far.gpkg", [B(9000, 9000, 9100, 9100)], crs="EPSG:32632"))[1]
    assert warns(txt, "does not touch L1") and not warns(txt, "It is read in zone")       # in no zone on L1: left alone


def test_a_corner_that_is_no_number(d):
    """That polygon is lost: a WARNING with its row, no FIXED line."""
    g = [B(0, 0, 200, 200), B(300, 0, 500, 200)]
    lost = shapely.transform(g[1], lambda xy: np.where(np.arange(len(xy))[:, None] == 1, np.nan, xy))
    f = write(d / "f.gpkg", [B(0, 0, 200, 100)])
    for k in (0, 1):                                                         # new, and from the saved work
        res, txt = run(f, write(d / "l1.gpkg", [g[0], lost]) if k == 0 else d / "l1.gpkg", d / "o.gpkg")
        w = warns(txt, "not a number")
        assert len(w) == 1 and "its land is not in the result" in w[0] and "row 2, near" in w[0] and not fixes(txt), txt
    w = warns(run(write(d / "f2.gpkg", [B(0, 0, 200, 100), lost]), write(d / "l2.gpkg", g), d / "p.gpkg")[1], "not a number")
    assert len(w) == 1 and w[0].startswith("WARNING: FINAL: 1 polygon")
    c = write(d / "c.gpkg", [B(20, 20, 60, 60), lost])
    w = warns(run(f, write(d / "l3.gpkg", g[:1]), d / "q.gpkg", cloud=c)[1], "not a number")
    assert len(w) == 1 and "not made cloud" in w[0]


def test_metres_without_a_coordinate_system(d):
    """L1 without .prj in metres and FINAL in degrees: L1 is placed in the one UTM zone that puts it on FINAL. Metres that lie on it in
    no zone: the message names the missing coordinate system."""
    tr = pyproj.Transformer.from_crs(32631, 4326, always_xy=True)
    f = write(d / "f.gpkg", list(shapely.transform(np.array([B(0, 0, 200, 100)], dtype=object),
                                                   lambda xy: np.column_stack(tr.transform(xy[:, 0], xy[:, 1])))), crs="EPSG:4326")
    def l1(north):
        pyogrio.raw.write(str(d / "l1.shp"), geometry=shapely.to_wkb(np.array([B(0, north, 200, north + 200)], dtype=object)),
                          field_data=[np.array([1])], fields=["id"], geometry_type="Polygon", crs=None, driver="ESRI Shapefile")
    l1(0)
    code, txt = cli(["--final", f, "--l1", d / "l1.shp", "--out", d / "ok.gpkg", "--utm", "31N"])
    assert code in (0, None) and "taken as WGS 84 / UTM zone 31N" in txt, txt
    l1(900000)
    for more in ((), ("--assume-crs",)):
        import contextlib
        import io
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code, txt = cli(["--final", f, "--l1", d / "l1.shp", "--out", d / "o.gpkg", "--utm", "31N", *more])
        said = err.getvalue() + txt + str(code)
        assert code not in (0, None) and "180" not in said and ("coordinate system" in said), said
        if not more:
            assert "the L1 layer l1.shp has no coordinate system (.prj missing), and its coordinates are metres" in said and "add --assume-crs" not in said


def test_incremental_season_with_all_earlier_reports(d):
    """Report 2 and L1 are what the report before left standing. All reports given: no false WARNING."""
    r1 = classed(d / "r1_2026-01-05.gpkg", [B(0, 0, 200, 150), B(0, 150, 200, 200)], [81, 82])
    r2 = classed(d / "r2_2026-01-15.gpkg", [B(0, 0, 200, 100), B(0, 100, 200, 150)], [81, 82])
    l1, f = write(d / "l1.gpkg", [B(0, 0, 200, 100)]), write(d / "f_2026-01-25.gpkg", [B(0, 0, 200, 60)])
    c = write(d / "c.gpkg", [B(20, 20, 60, 50)])
    for k, prevs in enumerate((r2, [r1, r2])):
        txt = run(f, l1, d / f"o{k}.gpkg", prev=prevs, cloud=c)[1]
        assert not [x for x in lines(txt) if x.startswith("WARNING:")], txt
    other = classed(d / "far_2026-01-15.gpkg", [B(0, 0, 200, 100), B(0, 100, 200, 190)], [81, 82])
    assert warns(run(write(d / "f3_2026-01-25.gpkg", [B(0, 0, 200, 50)]), write(d / "l3.gpkg", [B(0, 0, 200, 130)]), d / "w.gpkg",
                     prev=other)[1], "is not equal to this L1")


@pytest.mark.parametrize("codes, prev", [((81, 82), False), ((232, 82), False), ((81, 82), True)])
def test_land_covered_twice_without_a_previous_report(d, codes, prev):
    """--check: the text names a previous report only when one was given, and every place once."""
    l1 = write(d / "l1.gpkg", [B(0, 0, 200, 200)])
    p = classed(d / "p.gpkg", [B(0, 0, 200, 150), B(0, 100, 200, 200)], list(codes))
    more = ("--previous", classed(d / "r.gpkg", [B(0, 0, 200, 100), B(0, 100, 200, 200)], [81, 82])) if prev else ()
    _, txt = cli(["--check", p, "--l1", l1, "--utm", "31N", "--workers", "2", *more])
    two = [x for x in fixes(txt) if "covered twice" in x]
    assert len(two) == 1 and two[0].count(f"{50 * 200 / ACRE:.3f} acres drawn as") == 1, txt
    assert ("(harvested in the previous report)" in two[0]) == prev
    if not prev:
        text = [x.split("twice")[0] for x in txt.splitlines() if x.startswith("WARNING:") and "drawn" in x]
        assert len(text) == len(set(text)) <= 1, txt
