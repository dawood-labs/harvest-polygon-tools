"""Previous reports, cloud and the new harvest in postprocess_remaining.py (synthetic
coordinates only). Run: python -m pytest -q tests/test_roles_reports.py"""
import datetime
import sys
from pathlib import Path

import numpy as np
import pyogrio.raw
import pytest
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402
from test_cloud_and_checks import by_class, case, classed, cli, run  # noqa: E402
from test_fixed_inputs import fixes, result  # noqa: E402
from test_postprocess_remaining import ACRE, CRS, B, quiet, same_set, write  # noqa: E402
from test_roles_inputs import ac, field, stops, warns  # noqa: E402


@pytest.fixture
def d(tmp_path):
    return tmp_path


# ---------------------------------------------------------------- the previous report
def test_dates_in_names():
    day = datetime.date(2026, 1, 15)
    for name in ("HM_2026-01-15.shp", "x_20260115_y.shp", "a 15-01-2026.gpkg", "15012026.shp", "r_15-jan-26.shp",
                 "10m_2026_2026-01-15_HM3.shp", "r_2569-01-15.shp"):
        assert ppr.name_date(name) == day, name
    for name in ("HM3.shp", "a_2026.shp", "2026-01-15_2026-01-10.shp", "2026-13-40.shp"):
        assert ppr.name_date(name) is None, name


def test_no_previous_report_is_a_loud_last_line(d):
    (d / "a").mkdir()
    l1, f2, r1 = case(d / "a")
    r1 = r1.rename(d / "a" / "r_2026-01-10.gpkg")                            # (its name proves that it is earlier)
    f = write(d / "f_2026-01-20.gpkg", [B(0, 0, 200, 100)])
    _, txt = run(f, l1, d / "o.gpkg")
    w = warns(txt, "no previous report was given")
    assert len(w) == 1 and "Found: r_2026-01-10.gpkg (10-01-2026)" in w[0] and txt.index(w[0]) > txt.index("= RESULT =")      # after the block
    _, txt = run(f2, l1, d / "p.gpkg", prev=r1)
    assert not warns(txt, "no previous report")


def test_words_and_rows_without_a_class(d):
    l1, f2, r1 = case(d)
    want = result(run(f2, l1, d / "want.gpkg", prev=r1)[0]["written"])
    boxes = [B(0, 0, 200, 150), B(0, 150, 200, 200)]
    for k, words in enumerate((["remaining cane", "harvested"], ["Remaining", "Harvested"], ["REMAINING CANE", " HARVESTED "])):
        prev = field(d / f"w{k}.gpkg", boxes, "predicted", words, dtype=object)
        res, txt = run(f2, l1, d / f"o{k}.gpkg", prev=prev)
        assert result(res["written"]) == want and "has its classes as words" in " ".join(fixes(txt)) and "= 82" in txt
    prev = field(d / "n.gpkg", [B(0, 0, 200, 140), B(0, 140, 200, 150), B(0, 150, 200, 200)], "predicted",
                 ["81", None, "82"], dtype=object)
    assert ac(2000) in warns(run(f2, l1, d / "n_o.gpkg", prev=prev)[1], "have no class")[0]


def test_no_class_field_or_no_82(d):
    l1, f2, r1 = case(d)
    stops("has no field 'predicted'", f2, l1, d / "x.gpkg", prev=write(d / "nofield.gpkg", [B(0, 0, 200, 150)]))
    rest = classed(d / "rest.gpkg", [B(0, 0, 200, 150)], [81])                 # a remaining-cane layer: 82 must exist
    stops("has no harvested land", f2, l1, d / "x.gpkg", prev=rest)
    run(f2, l1, d / "y.gpkg")
    stops("has no harvested land", f2, l1, d / "y.gpkg", prev=rest)            # also with a saved overlay
    first = classed(d / "first.gpkg", [B(0, 0, 200, 200)], [81])                # equal to L1: nothing was cut until then
    assert len(warns(run(f2, l1, d / "z.gpkg", prev=first)[1], "has no harvested (82) polygons")) == 1


def test_previous_is_final(d):
    l1, f2, r1 = case(d)
    stops("same file as the FINAL", f2, l1, d / "x.gpkg", prev=f2)
    stops("same file as the L1", f2, l1, d / "x.gpkg", prev=l1)                 # (L1 without classes; an L1 with 82 has its own test)


def test_previous_of_another_area(d):
    """The boxes meet, but no polygon lies on L1."""
    l1 = write(d / "l1.gpkg", [B(0, 0, 100, 100), B(900, 900, 1000, 1000)])
    f = write(d / "f.gpkg", [B(0, 0, 100, 50), B(900, 900, 1000, 1000)])
    other = classed(d / "other.gpkg", [B(300, 300, 400, 400), B(500, 500, 600, 600)], [81, 82])
    stops("the report of another area", f, l1, d / "x.gpkg", prev=other)
    run(f, l1, d / "y.gpkg")
    stops("the report of another area", f, l1, d / "y.gpkg", prev=other)


def test_old_harvest_drawn_as_cane_is_listed(d):
    """One acre of old harvest is remaining cane in FINAL: 82 again, one line, and the place in the check layer."""
    l1, _, r1 = case(d)
    side = ACRE ** 0.5
    f = write(d / "f.gpkg", [B(0, 0, 200, 100), B(20, 151, 20 + side, 151 + side * 0.7)])
    res, txt = run(f, l1, d / "o.gpkg", prev=r1)
    line = [x for x in fixes(txt) if "came out as remaining cane" in x]
    assert len(line) == 1 and "1 patch (0.700 acres) over 0.200 acres" in line[0]
    assert same_set(by_class(res["written"])[82], [B(0, 100, 200, 200)], 0.01)
    p = d / "o_work" / "check_harvested_before.gpkg"
    assert str(p) in line[0] and abs(pyogrio.raw.read(str(p))[3][0][0] - 0.7) < 1e-3
    _, txt = run(f, l1, d / "o.gpkg", prev=r1)                                 # up to date: said again
    assert any("came out as remaining cane" in x for x in fixes(txt))
    run(f, l1, d / "c.gpkg", prev=r1, clean=True)                              # --clean leaves nothing behind
    assert not (d / "c_work").exists() and not list(d.glob("check_*"))


def test_several_previous_reports(d):
    """Harvested in report 3, painted as cloud in report 4: with both reports it stays harvested."""
    l1 = write(d / "l1.gpkg", [B(0, 0, 200, 200)])
    r3 = classed(d / "HM_2026-01-10.gpkg", [B(0, 0, 200, 150), B(0, 150, 200, 200)], [81, 82])
    r4 = classed(d / "HM_2026-01-20.gpkg", [B(0, 0, 200, 130), B(0, 130, 200, 170), B(0, 170, 200, 200)], [81, 232, 82])
    f = write(d / "check_2026-01-30.gpkg", [B(0, 0, 200, 160)])
    one, _ = run(f, l1, d / "one.gpkg", prev=r4)
    assert same_set(by_class(one["written"])[82], [B(0, 170, 200, 200), B(0, 160, 200, 170)], 0.01)
    for k, prev in enumerate(([r3, r4], [r4, r3])):                            # the order does not matter: dates
        res, txt = run(f, l1, d / f"two{k}.gpkg", prev=prev)
        assert same_set(by_class(res["written"])[82], [B(0, 150, 200, 200)], 0.01)
        line = [x for x in fixes(txt) if "harvested in HM_2026-01-10.gpkg" in x]
        assert len(line) == 1 and f"{ac(4000)} harvested in" in line[0] and f"({ac(4000)} of them under its cloud)" in line[0]
        assert abs(res["prev"]["prev_acres"] - 10000 / ACRE) < 1e-6           # nothing counted twice
    w = warns(run(f, l1, d / "old.gpkg", prev=r3)[1], "a later one exists")
    assert len(w) == 1 and "HM_2026-01-20.gpkg (20-01-2026)" in w[0] and "Give both" in w[0]
    code, txt = cli(["--final", f, "--l1", l1, "--utm", "31N", "--workers", "2", "--max-memory-gb", "2", "--out",
                     d / "c.gpkg", "--previous", r4, r3])
    assert code == 0 and result(d / "c.gpkg") == result(d / "two0.gpkg")
    last = ppr.load_last_run()
    assert last["prev"] == str(r4) and last["prev_older"] == [str(r3)] and "(older report)" in quiet(ppr.describe_last, last)[1]
    assert cli(["--final", f, "--l1", l1, "--out", d / "c.gpkg", "--previous", r4, d / "no.gpkg"])[0] == 2


def test_previous_is_later(d):
    l1, f2, r1 = case(d)
    late = classed(d / "HM_2026-02-20.gpkg", [B(0, 0, 200, 150), B(0, 150, 200, 200)], [81, 82])
    f = write(d / "check_2026-01-10.gpkg", [B(0, 0, 200, 100)])
    assert len(warns(run(f, l1, d / "a.gpkg", prev=late)[1], "is not earlier than this one (10-01-2026)")) == 1
    f = write(d / "more.gpkg", [B(0, 0, 200, 190)])                            # no dates: more cane than was left
    assert len(warns(run(f, l1, d / "b.gpkg", prev=r1)[1], "more cane is standing in FINAL")) == 1
    assert not warns(run(f2, l1, d / "c.gpkg", prev=r1)[1], "more cane is standing")


def test_outlines_that_differ(d):
    """The previous report is shifted by 5 m: the strip stays harvested and its area is named."""
    l1 = write(d / "l1.gpkg", [B(0, 0, 2000, 200)])
    prev = classed(d / "p.gpkg", [B(0, 0, 2000, 95), B(0, 95, 2000, 200)], [81, 82])
    res, txt = run(write(d / "f.gpkg", [B(0, 0, 2000, 100)]), l1, d / "o.gpkg", prev=prev)
    assert f"NOTE: {ac(10000)} of strips thinner than 10 m" in txt and not fixes(txt)
    assert same_set(by_class(res["written"])[82], [B(0, 95, 2000, 200)], 0.01)


# ---------------------------------------------------------------- the new harvest and the cloud
def test_unusually_large_new_harvest(d):
    l1, _, r1 = case(d)                                                        # 150 m of 200 m are standing
    for k, (y, share) in enumerate(((105, "30.0"), (138, None))):
        f = write(d / f"f{k}.gpkg", [B(0, 0, 200, y)])
        for cached in range(2):
            _, txt = run(f, l1, d / f"o{k}.gpkg", prev=r1)
            w = warns(txt, "new harvest is")
            assert len(w) == (1 if share else 0), (y, cached)
        if share:
            assert f"new harvest is {share} % of the standing cane ({ac(9000)} of {ac(30000)} since the last report)" in w[0]
            assert "Was a cloud file left out?" in w[0] and f"{ac(9000)} at x" in w[0]
            assert (d / f"o{k}_work" / "check_new_harvest.gpkg").exists()
    # with the cloud given, the land under it is no new harvest
    f, cl = d / "f0.gpkg", write(d / "c.gpkg", [B(0, 110, 200, 150)])
    assert not warns(run(f, l1, d / "c_o.gpkg", prev=r1, cloud=cl)[1], "new harvest is")


def test_no_cloud_file_is_said(d):
    l1, f2, r1 = case(d)
    _, txt = run(f2, l1, d / "a.gpkg", prev=r1)
    w = warns(txt, "no cloud file was given")
    assert len(w) == 1 and txt.index(w[0]) > txt.index("= RESULT =")
    _, txt = run(f2, l1, d / "b.gpkg", prev=r1, cloud=write(d / "c.gpkg", [B(0, 0, 20, 20)]))
    assert not warns(txt, "no cloud file")


def test_old_harvest_under_cloud_is_taken_as_given(d):
    """A delivered report is never corrected: its 82 under a cloud stays 82, without a word about it."""
    l1, f2, r1 = case(d)
    res, txt = run(f2, l1, d / "o.gpkg", prev=r1, cloud=write(d / "c.gpkg", [B(0, 140, 200, 200)]))
    assert same_set(by_class(res["written"])[82], [B(0, 100, 200, 140), B(0, 150, 200, 200)], 0.01) and not fixes(txt)


def test_cloud_without_a_usable_shape(d):
    l1, f2, r1 = case(d)
    want = result(run(f2, l1, d / "want.gpkg", prev=r1)[0]["written"])
    nulls = d / "nulls.gpkg"
    pyogrio.raw.write(str(nulls), geometry=np.array([None, None], dtype=object), field_data=[], fields=[],
                      geometry_type="Polygon", crs=CRS, driver="GPKG", layer="x")
    lines = write(d / "lines.gpkg", [shapely.LineString([B(0, 0, 1, 1).bounds[:2], B(0, 0, 90, 90).bounds[2:]])])
    for k, c in enumerate((nulls, lines)):
        res, txt = run(f2, l1, d / f"o{k}.gpkg", prev=r1, cloud=c)
        assert result(res["written"]) == want and "goes on without cloud" in " ".join(fixes(txt))
        assert warns(txt, "no cloud file was given")


def test_cloud_of_another_date(d):
    l1, _, r1 = case(d)
    f = write(d / "check_2026-01-30.gpkg", [B(0, 0, 200, 140)])
    for day, n in (("2026-01-20", 1), ("2026-01-30", 0)):
        cl = write(d / f"cloud_{day}.gpkg", [B(0, 0, 50, 50)])
        assert len(warns(run(f, l1, d / f"o{n}.gpkg", prev=r1, cloud=cl)[1], "has another date than this report")) == n


def test_sliver_rule_is_by_size_only(d):
    """The team's rule: a wide piece and a thin strip of up to 0.2 acres are both changed; count and area are printed."""
    l1 = write(d / "l1.gpkg", [B(0, 0, 400, 200)])
    wide, strip, over = B(0, 0, 24.6, 24.6), B(100, 0, 104, 150), B(200, 0, 230, 30)       # 0.15, 0.148 and 0.222 acres
    f = write(d / "f.gpkg", [shapely.difference(B(0, 0, 400, 200), shapely.union_all([wide, strip, over]))])
    res, txt = run(f, l1, d / "o.gpkg")
    assert res["absorbed"] == 2 and abs(res["absorbed_acres"] - (24.6 ** 2 + 600) / ACRE) < 1e-6
    assert same_set(by_class(res["written"])[82], [over], 0.01)
    row = next(x for x in txt.splitlines() if "Changed to remaining cane" in x).split()
    assert row[4] == "2" and row[5] == f"{(24.6 ** 2 + 600) / ACRE:.3f}"


# ---------------------------------------------------------------- the same result with shapely 2.0
@pytest.mark.parametrize("old", [False, True])
def test_point_inside_a_face_with_a_hairline_spike(monkeypatch, old):
    """Half way up, the face is only a hairline: a point there is lost in the projection and the face with it (up to
    76 m2 of one L1 polygon). Shapely 2.0 has no triangles that stay inside a face, so it needs its own way."""
    if old:
        monkeypatch.delattr(shapely, "constrained_delaunay_triangles", raising=False)
    e, h = 1e-4, 1e-12                                                          # degrees: about 10 m, and a hairline
    spike = shapely.Polygon([(0, 0), (e, 0), (e, e), (e / 2 + h, e), (e / 2, 9 * e), (e / 2 - h, e), (0, e)])
    faces = np.array([spike, shapely.box(0, 0, e, e), shapely.Polygon([(0, 0), (e, 0), (e, 9 * e)])], dtype=object)
    d = shapely.distance(ppr.pc._deep_points(faces), shapely.boundary(faces))
    assert shapely.contains_properly(faces, ppr.pc._deep_points(faces)).all() and (d > e / 20).all(), d


def test_relate_goes_on_when_geos_fails(monkeypatch):
    """One pair that GEOS cannot compare: it is compared on a grid, the other pairs keep their answer."""
    a = np.array([B(0, 0, 10, 10)] * 3, dtype=object)
    b = np.array([B(5, 0, 20, 10), B(10, 0, 20, 10), B(30, 0, 40, 10)], dtype=object)
    want, real = shapely.relate_pattern(a, b, "T********"), shapely.relate_pattern

    def sick(x, y, pattern):
        if np.ndim(x) or shapely.get_precision(x) == 0 and shapely.bounds(y)[0] == bad:
            raise shapely.errors.GEOSException("TopologyException: side location conflict")
        return real(x, y, pattern)
    bad = shapely.bounds(b[0])[0]
    monkeypatch.setattr(shapely, "relate_pattern", sick)
    assert ppr.pc.relate(a, b, "T********").tolist() == want.tolist() == [True, False, False]
    assert ppr.pc.relate(a[0], b[0], "T********") is True


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
