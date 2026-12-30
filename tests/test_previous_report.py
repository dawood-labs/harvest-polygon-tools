"""Tests of --previous in postprocess_remaining.py: harvested area of the previous report never goes back
to remaining cane (synthetic coordinates only). Run: python -m pytest -q tests/test_previous_report.py"""
import sys
import tempfile
from pathlib import Path

import numpy as np
import pyogrio.raw
import pyproj
import pytest
import shapely
from shapely.geometry import Polygon

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402
from output_checks import assert_clean_output  # noqa: E402
from test_postprocess_remaining import ACRE, CRS, B, check, quiet, random_case, read_out, same_set, write  # noqa: E402

KW = dict(workers=2, max_memory_gb=2, utm="EPSG:32631")


def run(final, l1, out, prev=None, **kw):
    res, txt = quiet(ppr.run, final, l1, out, prev=prev, **dict(KW, **kw))
    assert_clean_output(res["written"])
    assert res["geometry_ok"]
    return res, txt


def first_and_second(d, final2_geoms, final1_geoms=None, l1_geoms=None):
    """Report 1 (no previous) and the inputs of report 2."""
    l1 = write(d / "l1.gpkg", l1_geoms or [B(0, 0, 200, 200)])
    f1 = write(d / "f1.gpkg", final1_geoms or [B(0, 0, 200, 150)])        # report 1: north strip harvested
    run(f1, l1, d / "r1.gpkg")
    f2 = write(d / "f2.gpkg", final2_geoms)
    return l1, f2, d / "r1.gpkg"


def totals_ok(res, l1_area_m2):
    assert abs(res["acres81"] + res["acres82"] - l1_area_m2 / ACRE) < 1e-6


def test_no_previous_is_unchanged():
    """Without a previous report the tool gives exactly the result of the model (as before)."""
    final, l1 = random_case(3)
    check(final, l1, size=0.2)
    d = Path(tempfile.mkdtemp())
    l1p, f2, _ = first_and_second(d, [B(0, 0, 200, 196)])
    _, txt = run(f2, l1p, d / "a.gpkg")
    assert "Previous    : none (first report)" in txt and "Previous report (its harvested" not in txt
    g, cls, _ = read_out(d / "a.gpkg")
    assert list(cls) == [81]                       # the old behaviour: the 0.198 acre strip becomes remaining


def test_previous_sliver_stays_harvested():
    """The strip left of the old harvest is <= 0.2 acres and touches remaining cane: the sliver rule makes it
    81, the previous report makes the whole old harvest 82 again (also the part the checked layer covers)."""
    d = Path(tempfile.mkdtemp())
    l1, f2, r1 = first_and_second(d, [B(0, 0, 200, 196)])
    res, txt = run(f2, l1, d / "r2.gpkg", prev=r1)
    g, cls, ac = read_out(d / "r2.gpkg")
    assert sorted(cls) == [81, 82]
    assert same_set(g[cls == 81], [B(0, 0, 200, 150)], 0.01) and same_set(g[cls == 82], [B(0, 150, 200, 200)], 0.01)
    totals_ok(res, 40000)
    p = res["prev"]
    assert p["prev_changed"] == 1 and abs(p["prev_acres_moved"] - 10000 / ACRE) < 1e-4
    assert "Remaining in this run, made harvested" in txt and "Harvested area never goes back" in txt
    assert "Difference" in txt and [x for x in txt.splitlines() if x.strip().startswith("Difference")][0].endswith("%)  EQUAL")


def test_new_pieces_join_the_harvested_next_to_them():
    """Old harvest under new remaining cane becomes 82 and is dissolved with the 82 it touches."""
    d = Path(tempfile.mkdtemp())
    l1, f2, r1 = first_and_second(d, [shapely.union(B(0, 0, 100, 198), B(100, 0, 200, 100))])
    res, _ = run(f2, l1, d / "r2.gpkg", prev=r1)
    g, cls, _ = read_out(d / "r2.gpkg")
    assert (cls == 81).sum() == 1 and (cls == 82).sum() == 1
    assert same_set(g[cls == 82], [B(0, 150, 200, 200), B(100, 100, 200, 150)], 0.01)
    totals_ok(res, 40000)


def test_totals_and_no_overlaps_on_random_cases():
    """Random fields: 81 + 82 = L1, no overlaps, every previous 82 inside this L1 is 82, nothing else moves."""
    for seed in (1, 2, 5):
        final, l1 = random_case(seed)
        d = Path(tempfile.mkdtemp())
        lp = write(d / "l1.gpkg", l1)
        f1 = write(d / "f1.gpkg", final[::2])                 # report 1: fewer cane blobs
        run(f1, lp, d / "r1.gpkg")
        f2 = write(d / "f2.gpkg", [shapely.buffer(x, 3) for x in final])   # report 2 grows into old harvest
        res0, _ = run(f2, lp, d / "none.gpkg")
        res, _ = run(f2, lp, d / "r2.gpkg", prev=d / "r1.gpkg")
        g0, c0, _ = read_out(d / "none.gpkg")
        g, c, _ = read_out(d / "r2.gpkg")
        g1, c1, _ = read_out(d / "r1.gpkg")
        ul = shapely.union_all([shapely.make_valid(x) for x in l1])
        totals_ok(res, ul.area)
        assert abs((res["acres81"] + res["acres82"]) - (res0["acres81"] + res0["acres82"])) < 1e-6
        old82 = shapely.union_all(g1[c1 == 82]).intersection(ul)
        new81 = shapely.union_all(g[c == 81])
        assert new81.intersection(old82).area < 0.05                       # no old harvest left in 81 (slivers only)
        # only old harvest moved: the new 82 minus the run without the previous report lies inside the old 82
        moved = shapely.union_all(g[c == 82]).difference(shapely.union_all(g0[c0 == 82]))
        assert moved.difference(old82).area < 0.05
        assert abs(moved.area / ACRE - res["prev"]["prev_acres_moved"]) < 1e-3
        assert (shapely.area(g) > 0.01).all()                                # no sliver polygons were made


def test_previous_in_another_crs_and_dirty():
    """Previous report in Web Mercator, with a self-crossing 82 polygon, other classes and a null row."""
    d = Path(tempfile.mkdtemp())
    l1, f2, r1 = first_and_second(d, [B(0, 0, 200, 196)])
    g, cls, _ = read_out(r1)
    tr = pyproj.Transformer.from_crs(CRS, 3857, always_xy=True)
    to3857 = lambda x: shapely.transform(x, lambda xy: np.column_stack(tr.transform(xy[:, 0], xy[:, 1])))  # noqa: E731
    h = g[cls == 82][0]
    x0, y0, x1, y1 = h.bounds
    bow = Polygon([(x0, y0), (x1, y1), (x1, y0), (x0, y1)])                  # self-crossing, inside the old harvest
    geoms = [to3857(x) for x in list(g) + [bow, B(0, 0, 50, 50)]] + [None]
    vals = np.array(list(cls) + [82, 232, 82], dtype=np.int32)
    wkb = np.array([shapely.to_wkb(x) if x is not None else None for x in geoms], dtype=object)
    prev = d / "prev_3857.gpkg"
    pyogrio.raw.write(str(prev), geometry=wkb, field_data=[vals], fields=["predicted"], geometry_type="Unknown",
                      crs="EPSG:3857", driver="GPKG", layer="p")
    res, txt = run(f2, l1, d / "r2.gpkg", prev=prev)
    g2, c2, _ = read_out(d / "r2.gpkg")
    assert same_set(g2[c2 == 82], [B(0, 150, 200, 200)], 0.05) and (c2 == 82).sum() == 1
    totals_ok(res, 40000)
    assert "232: 1" in txt and "only 82 counts as harvested" in txt
    assert "FIXED: previous report:" in txt and "repaired" in txt


def test_bad_previous_files_give_clear_errors():
    d = Path(tempfile.mkdtemp())
    l1, f2, r1 = first_and_second(d, [B(0, 0, 200, 196)])
    for prev, msg in ((write(d / "nofield.gpkg", [B(0, 150, 200, 200)]), "has no field 'predicted'"),
                      (f2, "is the same file as the FINAL layer"),
                      (d / "missing.gpkg", "previous report not found")):
        out = d / "x.gpkg"
        try:
            quiet(ppr.run, f2, l1, out, prev=prev, **KW)
            raise AssertionError("expected an error: " + msg)
        except ppr.UserError as e:
            assert msg in str(e), (msg, str(e))
    far = d / "far.gpkg"                                  # another area
    pyogrio.raw.write(str(far), geometry=np.array([shapely.to_wkb(shapely.box(0, 0, 100, 100))], dtype=object),
                      field_data=[np.array([82], dtype=np.int32)], fields=["predicted"], geometry_type="Polygon",
                      crs="EPSG:32631", driver="GPKG", layer="p")
    try:
        quiet(ppr.run, f2, l1, d / "y.gpkg", prev=far, **KW)
        raise AssertionError("expected an error")
    except ppr.UserError as e:
        assert "do not cover the same place" in str(e)


def test_previous_outside_l1_is_not_used():
    d = Path(tempfile.mkdtemp())
    l1, f2, r1 = first_and_second(d, [B(0, 0, 200, 196)])
    prev = d / "near.gpkg"
    pyogrio.raw.write(str(prev), geometry=shapely.to_wkb(np.array([B(1000, 0, 1100, 100), B(-500, 300, -400, 400)])),
                      field_data=[np.array([82, 82], dtype=np.int32)], fields=["predicted"], geometry_type="Polygon",
                      crs=CRS, driver="GPKG", layer="p")
    try:
        run(f2, l1, d / "r2.gpkg", prev=prev)
        raise AssertionError("expected an error")
    except ppr.UserError as e:
        assert "the report of another area" in str(e)
    edge = d / "edge.gpkg"                              # its 82 only touches L1 along the edge: not on L1 either
    pyogrio.raw.write(str(edge), geometry=shapely.to_wkb(np.array([B(200, 0, 300, 200), B(0, 0, 200, 200)])),
                      field_data=[np.array([82, 81], dtype=np.int32)], fields=["predicted"], geometry_type="Polygon",
                      crs=CRS, driver="GPKG", layer="p")
    res, txt = run(f2, l1, d / "r3.gpkg", prev=edge)
    # this L1 is what that report left standing (its 81), so the harvested land must lie outside: the NOTE only
    said = " ".join(txt.split())
    assert res["prev"]["prev_outside"] == 1 and "an incremental report" in said
    assert "no harvested polygon of the previous report lies on this L1" not in said


def test_second_run_reuses_caches():
    d = Path(tempfile.mkdtemp())
    l1, f2, r1 = first_and_second(d, [B(0, 0, 200, 196)])
    _, txt = run(f2, l1, d / "r2.gpkg")                                  # without the previous report first
    _, txt = run(f2, l1, d / "r2.gpkg", prev=r1)
    assert "A previous report is now used." in txt and "reusing the saved classes" in txt
    assert "stage 1 overlay" not in txt and "previous report:" in txt and "stage 3 write" in txt
    _, txt = run(f2, l1, d / "r2.gpkg", prev=r1)
    assert "already up to date" in txt and "Remaining in this run, made harvested" in txt
    _, txt = run(f2, l1, d / "r2.gpkg", prev=r1, unit="hectares")              # only the writing again
    assert "reusing the saved previous-report step" in txt and "stage 1 overlay" not in txt
    g, cls, _ = read_out_ha(d / "r2.gpkg")
    assert sorted(cls) == [81, 82]
    r1b = d / "r1b.gpkg"                                                  # another previous report
    g1, c1, _ = read_out(r1)
    pyogrio.raw.write(str(r1b), geometry=np.array([shapely.to_wkb(B(0, 180, 200, 200))], dtype=object),
                      field_data=[np.array([82], dtype=np.int32)], fields=["predicted"], geometry_type="Polygon",
                      crs=CRS, driver="GPKG", layer="p")
    res, txt = run(f2, l1, d / "r2.gpkg", prev=r1b)
    assert "A different previous report is used" in txt and "stage 1 overlay" not in txt
    assert "reusing the saved previous-report step" not in txt
    assert abs(res["prev"]["prev_acres_moved"] - 4000 / ACRE) < 1e-4
    _, txt = run(f2, l1, d / "r2.gpkg")                                   # back to no previous report
    assert "No previous report is used now." in txt and "stage 1 overlay" not in txt
    g, cls, _ = read_out(d / "r2.gpkg")
    assert list(cls) == [81]


def read_out_ha(path):
    meta, _, w, fd = pyogrio.raw.read(str(path), columns=["predicted", "area_ha"])
    fd = [fd[list(meta["fields"]).index(k)] for k in ("predicted", "area_ha")]
    return shapely.from_wkb(w), np.asarray(fd[0]), np.asarray(fd[1])


def test_cli_and_question_mode():
    d = Path(tempfile.mkdtemp())
    l1, f2, r1 = first_and_second(d, [B(0, 0, 200, 196)])
    import contextlib
    import io
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        ppr.main(["--final", str(f2), "--l1", str(l1), "--out", str(d / "cli.gpkg"), "--utm", "31N",
                  "--previous", str(r1), "--workers", "2", "--max-memory-gb", "2", "--summary-line"])
    txt = out.getvalue()
    assert "SUMMARY previous_report=" in txt and "kept_harvested=1 polygons cut" in txt
    g, cls, _ = read_out(d / "cli.gpkg")
    assert sorted(cls) == [81, 82]
    last = ppr.load_last_run()
    assert last["prev"] == str(r1.resolve())
    _, scr = quiet(ppr.describe_last, last)
    assert "previous    : " + str(r1.resolve()) in scr
    # question 7: a wrong path is asked again, the output of this run is refused, none = first report
    old = sys.stdin
    sys.stdin = io.StringIO(f"{d / 'nope.gpkg'}\n{d / 'cli.gpkg'}\n{r1}\n")
    try:
        (p, lay), txt = quiet(ppr.ask_previous, None, d / "cli.gpkg")
    finally:
        sys.stdin = old
    assert p == r1 and "File not found" in txt and "That is the output of this run" in txt and "[none]" in txt
    sys.stdin = io.StringIO("none\n")
    try:
        (p, lay), _ = quiet(ppr.ask_previous, str(r1))
    finally:
        sys.stdin = old
    assert p is None


def test_holes_are_never_filled():
    """A previous harvested polygon with a hole (cane that was never cut): the hole stays 81. The two cases
    from a real-size run (local coordinates) broke when snapped; they must keep exactly P x previous."""
    import json
    from concurrent.futures import ThreadPoolExecutor
    tol = ppr.tolerance_of(CRS)
    cases = json.loads((Path(__file__).parent / "data" / "prev_hole_cases.json").read_text())
    with ThreadPoolExecutor(2) as ex:
        for c in cases:
            P, U = shapely.from_wkt(c["P"]), shapely.from_wkt(c["U"])
            (r,), _ = ppr.split_by_previous(np.array([P]), np.array([U]), tol, CRS, pyproj.CRS(CRS), ex, 2)
            assert r is not None and abs(shapely.area(r[1]).sum() - P.intersection(U).area) < 0.01
            assert abs(shapely.area(r[0]).sum() + shapely.area(r[1]).sum() - P.area) < 0.01
    # end to end: report 1 harvests a ring around a block of cane; report 2's checked layer covers everything
    d = Path(tempfile.mkdtemp())
    l1 = write(d / "l1.gpkg", [B(0, 0, 200, 200)])
    ring = shapely.difference(B(20, 20, 180, 180), B(60, 60, 140, 140))
    f1 = write(d / "f1.gpkg", [shapely.difference(B(0, 0, 200, 200), ring)])
    run(f1, l1, d / "r1.gpkg")
    f2 = write(d / "f2.gpkg", [B(0, 0, 200, 200)])
    res, txt = run(f2, l1, d / "r2.gpkg", prev=d / "r1.gpkg")
    g, cls, _ = read_out(d / "r2.gpkg")
    assert same_set(g[cls == 82], [ring], 0.01) and abs(shapely.union_all(g[cls == 81]).area - (40000 - ring.area)) < 0.01
    assert res["prev"]["guard_pieces"] == 0 and "lie outside the previous harvested" not in txt


@pytest.mark.parametrize("dated", [True, False])
def test_question_7_offers_an_earlier_report_for_a_new_one(dated):
    """Report 3 in question mode: Enter takes report 2's result when the names prove that it is earlier; else that result is
    only named. Never report 1's."""
    import contextlib
    import io
    d = Path(tempfile.mkdtemp())
    l1, f2, r1 = first_and_second(d, [B(0, 0, 200, 196)])
    base = ["--workers", "2", "--max-memory-gb", "2", "--utm", "31N"]
    r2, new = (d / "r_2026-01-20.gpkg", "f_2026-01-30.gpkg") if dated else (d / "r2.gpkg", "f3.gpkg")
    with contextlib.redirect_stdout(io.StringIO()):
        ppr.main(["--final", str(f2), "--l1", str(l1), "--out", str(r2), "--previous", str(r1)] + base)
    f3 = write(d / new, [B(0, 0, 200, 100)])
    last = ppr.load_last_run()
    defaults = dict(final=last["final"], l1=last["l1"], out=last["out"], prev=last["prev"], last_out=last["out"])
    old = sys.stdin
    sys.stdin = io.StringIO("".join(x + "\n" for x in [str(f3), str(l1)] + ([""] * 9 if dated else [""] * 7 + ["", "n", ""]) + ["c"]))
    try:
        _, txt = quiet(ppr.interactive, defaults)
    finally:
        sys.stdin = old
    assert (f"Enter = {r2} (an earlier harvest report, 20-01-2026)" in txt) == dated and "Cancelled." in txt
    assert (f"previous    : {r2}" if dated else "previous    : none") in txt
    assert (f"Your last run wrote {r2}." in txt) != dated
    # the remembered previous report was deleted: continuing asks the questions again
    ppr.save_last_run(dict(last, prev=str(d / "gone.gpkg")))
    sys.stdin = io.StringIO("".join(x + "\n" for x in [""] * 13 + ["c"]))
    try:
        _, txt = quiet(ppr.main, ["--ask"])
    finally:
        sys.stdin = old
    assert "is not found any more" in txt and "A previous run was found" not in txt and "7) Previous report" in txt


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name, flush=True)
