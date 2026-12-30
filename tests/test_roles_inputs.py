"""What each input of postprocess_remaining.py means: wrong classes, exchanged, copied, empty or old files are fixed, named
or refused, and good inputs are left alone (synthetic coordinates only).
Run: python -m pytest -q tests/test_roles_inputs.py"""
import io
import shutil
import sys
from pathlib import Path

import numpy as np
import pyogrio.raw
import pytest
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402
from test_cloud_and_checks import base_args, by_class, case, classed, cli, run  # noqa: E402
from test_fixed_inputs import fixes, result, save  # noqa: E402
from test_postprocess_remaining import ACRE, CRS, B, quiet, read_out, same_set, write  # noqa: E402

KW = dict(workers=2, max_memory_gb=2, utm="EPSG:32631")
ac = lambda m2: f"{m2 / ACRE:,.3f} acres"          # noqa: E731


def warns(txt, text):
    """Lines that start with WARNING and hold the text."""
    return [x for x in txt.splitlines() if x.startswith("WARNING:") and text in x]


def stops(match, *a, **kw):
    with pytest.raises(ppr.UserError, match=match):
        quiet(ppr.run, *a, **dict(KW, **kw))


def field(path, geoms, name, values, **kw):
    return save(path, geoms, fields={name: np.array(values, dtype=kw.pop("dtype", np.int32))}, driver="GPKG", **kw)


@pytest.fixture
def d(tmp_path):
    return tmp_path


# ---------------------------------------------------------------- FINAL: what its rows are
def test_rows_of_class_82_are_not_remaining(d):
    """FINAL is the whole last report (81 and 82): the 82 stays 82, with one line that gives count and area."""
    l1, f2, r1 = case(d)
    want = run(f2, l1, d / "want.gpkg", prev=r1)[0]
    f = classed(d / "f.gpkg", [B(0, 0, 200, 100), B(0, 100, 200, 160), B(0, 160, 200, 200)], [81, 82, 82])
    for prev in (r1, None):
        res, txt = run(f, l1, d / f"o{prev is None}.gpkg", prev=prev)
        assert result(res["written"]) == result(want["written"])
        line = [x for x in fixes(txt) if "class 82 in FINAL" in x]
        assert len(line) == 1 and f"2 polygons / {ac(20000)}" in line[0] and "not used as remaining cane" in line[0]
    for k, (vals, dt) in enumerate((([81.0, 82.0], float), (["81", "82"], object), (["Remaining cane", "HARVESTED"], object))):
        f = field(d / f"v{k}.gpkg", [B(0, 0, 200, 100), B(0, 100, 200, 200)], "predicted", vals, dtype=dt)
        assert result(run(f, l1, d / f"p{k}.gpkg", prev=r1)[0]["written"]) == result(want["written"]), vals


def test_the_sliver_rule_holds_for_drawn_82_rows_too(d):
    """An 82 row of FINAL of 0.2 acres or less that touches remaining cane becomes 81, as every other piece; not when the
    previous report has it as 82."""
    l1 = write(d / "l1.gpkg", [B(0, 0, 200, 200)])
    small, big = B(0, 0, 20, 20), B(100, 0, 200, 100)                               # 0.099 and 2.471 acres
    rest = shapely.difference(B(0, 0, 200, 200), shapely.union_all([small, big]))
    f = classed(d / "f.gpkg", [rest, small, big], [81, 82, 82])
    got = by_class(run(f, l1, d / "o.gpkg")[0]["written"])
    assert same_set(got[82], [big], 0.01) and abs(sum(x.area for x in got[81]) - 30000) < 0.01
    prev = classed(d / "p.gpkg", [shapely.difference(B(0, 0, 200, 200), small), small], [81, 82])
    assert same_set(by_class(run(f, l1, d / "q.gpkg", prev=prev)[0]["written"])[82], [small, big], 0.01)


def test_a_later_run_does_not_reuse_the_old_meaning(d):
    """The file changes from 81 to 82 in one row: the saved overlay of the run before is not used."""
    l1, _, _ = case(d)
    boxes = [B(0, 0, 200, 100), B(0, 100, 200, 200)]
    run(classed(d / "f.gpkg", boxes, [81, 81]), l1, d / "o.gpkg")
    (d / "f.gpkg").unlink()
    run(classed(d / "f.gpkg", boxes, [81, 82]), l1, d / "o.gpkg")
    assert same_set(by_class(d / "o.gpkg")[82], [boxes[1]], 0.01)
    _, txt = run(d / "f.gpkg", l1, d / "o.gpkg")
    assert "already up to date" in txt and any("class 82 in FINAL" in x for x in fixes(txt))      # said again


def test_class_in_another_field(d):
    l1, f2, r1 = case(d)
    want = run(f2, l1, d / "want.gpkg", prev=r1)[0]
    f = field(d / "f.gpkg", [B(0, 0, 200, 100), B(0, 100, 200, 200)], "Class", [81, 82])
    res, txt = run(f, l1, d / "o.gpkg", prev=r1)
    assert result(res["written"]) == result(want["written"]) and "its field 'Class' is used" in " ".join(fixes(txt))


def test_rows_of_class_232_are_cloud(d):
    """232 in FINAL works like a cloud file: without one, and together with one. Harvested before stays 82."""
    l1, f2, r1 = case(d)
    cl = write(d / "c.gpkg", [B(50, 50, 120, 180)])
    want = result(run(f2, l1, d / "want.gpkg", prev=r1, cloud=cl)[0]["written"])
    left = shapely.difference(B(0, 0, 200, 100), B(50, 50, 120, 180))
    f = classed(d / "f.gpkg", [left, B(50, 50, 120, 180)], [81, 232])
    res, txt = run(f, l1, d / "a.gpkg", prev=r1)
    assert result(res["written"]) == want and f"1 polygon / {ac(70 * 130)} of class 232 in FINAL" in " ".join(fixes(txt))
    assert not warns(txt, "no cloud file")
    f = classed(d / "g.gpkg", [left, B(50, 50, 120, 100)], [81, 232])
    res, _ = run(f, l1, d / "b.gpkg", prev=r1, cloud=write(d / "c2.gpkg", [B(50, 90, 120, 180)]))
    assert result(res["written"]) == want
    assert "already up to date" in run(f, l1, d / "b.gpkg", prev=r1, cloud=d / "c2.gpkg")[1]


def test_other_codes_are_remaining_with_a_warning(d):
    l1, _, r1 = case(d)
    f = classed(d / "f.gpkg", [B(0, 0, 200, 60), B(0, 60, 200, 80), B(0, 80, 200, 100)], [81, 1, 4])
    res, txt = run(f, l1, d / "o.gpkg", prev=r1)
    w = warns(txt, "another class")
    assert len(w) == 1 and f"2 polygons / {ac(8000)}" in w[0] and "found: 1, 4" in w[0]
    assert same_set(by_class(res["written"])[81], [B(0, 0, 200, 100)], 0.01)


# ---------------------------------------------------------------- FINAL and L1: exchanged, the same, empty
def test_empty_final_stops(d):
    l1, f2, r1 = case(d)
    nulls = d / "nulls.gpkg"
    pyogrio.raw.write(str(nulls), geometry=np.array([None, None], dtype=object), field_data=[], fields=[],
                      geometry_type="Polygon", crs=CRS, driver="GPKG", layer="x")
    empty, all82 = save(d / "e.shp", []), classed(d / "h.gpkg", [B(0, 0, 200, 200)], [82])
    for k, (f, why) in enumerate(((empty, "has no polygons"), (nulls, "has no polygons"), (all82, "of class 82"))):
        stops(f"{why}.*--all-harvested", f, l1, d / f"x{k}.gpkg", prev=r1)
        assert not (d / f"x{k}.gpkg").exists()
        res, txt = run(f, l1, d / f"y{k}.gpkg", prev=r1, all_harvested=True)
        assert list(read_out(res["written"])[1]) == [82] and not warns(txt, "new harvest is")
        stops(why, f, l1, d / f"y{k}.gpkg", prev=r1)                          # the saved work changes nothing
    off = write(d / "off.gpkg", [B(200, 0, 300, 50)])                          # the boxes touch, nothing lies on L1
    stops("does not cover any part of L1", off, l1, d / "z.gpkg", prev=r1)
    _, txt = run(f2, l1, d / "ok.gpkg", prev=r1, all_harvested=True)          # the option does not hide a real layer
    assert warns(txt, "--all-harvested was given, but") and by_class(d / "ok.gpkg")[81]


def test_flag_and_question(d, monkeypatch):
    l1, _, r1 = case(d)
    empty = save(d / "e.shp", [])
    base = base_args(empty, l1, r1)
    assert cli(base + ["--out", d / "a.gpkg"])[0] == 2 and cli(base + ["--out", d / "a.gpkg", "--all-harvested"])[0] == 0
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"{empty}\n\n"))
    with pytest.raises(SystemExit, match="Stopped: give the checked"):
        quiet(ppr.interactive, {})
    monkeypatch.setattr(sys, "stdin", io.StringIO("".join(x + "\n" for x in [str(empty), "y", str(l1)] + [""] * 9 + ["y"])))
    ans, _ = quiet(ppr.interactive, {})
    assert ans["all_harvested"] is True


def test_final_and_l1_are_the_same_file(d):
    l1, _, r1 = case(d)
    copy = Path(shutil.copy(l1, d / "copy.gpkg"))
    for f in (l1, copy):
        stops("are the same file", f, l1, d / "x.gpkg", prev=r1)


def test_exchanged_final_and_l1(d):
    """Never exchanged by the tool: one WARNING, with a previous report that fits the larger file and without one."""
    l1, f2, r1 = case(d)
    for k, kw in enumerate((dict(prev=r1), dict(prev=r1), {})):                 # (the second one from the saved work)
        res, txt = run(l1, f2, d / f"o{k // 2}.gpkg", **kw)
        assert ("already up to date" in txt) == (k == 1) and not [x for x in fixes(txt) if "exchanged" in x]
        w = warns(txt, "If the two files were exchanged")
        assert len(w) == 1 and ac(20000) in w[0] and result(res["written"])[0][0] == 81 and len(result(res["written"])) == 1, txt


def test_nothing_harvested(d):
    l1, f2, r1 = case(d)
    for k, (f, prev) in enumerate(((write(d / "same.gpkg", [B(0, 0, 200, 200)]), None),
                                   (write(d / "last.gpkg", [B(0, 0, 200, 150)]), r1))):
        assert len(warns(run(f, l1, d / f"o{k}.gpkg", prev=prev)[1], "nothing was harvested since the last report")) == 1
    assert not warns(run(f2, l1, d / "p.gpkg", prev=r1)[1], "nothing was harvested")


def test_part_of_final_outside_l1(d):
    l1, _, r1 = case(d)
    for k, (x1, text) in enumerate(((500, "WARNING: only"), (250, "NOTE: "), (201, None))):
        _, txt = run(write(d / f"f{k}.gpkg", [B(0, 0, x1, 100)]), l1, d / f"o{k}.gpkg", prev=r1)
        lines = [x for x in txt.splitlines() if ("of FINAL lie outside L1" in x or "(FINAL) layer lie on L1" in x)]
        assert (not lines) if text is None else (len(lines) == 1 and lines[0].startswith(text)), (x1, lines)


# ---------------------------------------------------------------- L1
def test_overlapping_l1_gives_the_acres(d):
    l1 = write(d / "l1.gpkg", [B(0, 0, 200, 110), B(0, 100, 200, 200)])
    res, txt = run(write(d / "f.gpkg", [B(0, 0, 200, 100)]), l1, d / "o.gpkg")
    assert f"counted once ({ac(2000)})" in " ".join(fixes(txt)) and abs(res["l1_union_acres"] - 40000 / ACRE) < 1e-6


def test_l1_is_a_report_with_harvested_land(d):
    """L1 = the last report, no previous report given (or the same file given for both): its 82 stays harvested."""
    l1, _, r1 = case(d)
    f = write(d / "f.gpkg", [B(0, 0, 200, 100), B(0, 150, 200, 170)])          # cane drawn on harvested land
    for k, prev in enumerate((None, r1)):
        res, txt = run(f, r1, d / f"o{k}.gpkg", prev=prev)
        got = by_class(res["written"])
        assert same_set(got[82], [B(0, 100, 200, 200)], 0.1) and same_set(got[81], [B(0, 0, 200, 100)], 0.1)   # (degrees)
        assert "is a report with 1 harvested polygon (82)" in " ".join(fixes(txt)) and not warns(txt, "no previous report")
    only82 = classed(d / "l82.gpkg", [B(0, 0, 200, 200)], [82])                 # a left-over class says nothing
    _, txt = run(f, only82, d / "p.gpkg")
    assert not fixes(txt) and by_class(d / "p.gpkg")[81]


def test_l1_changed_gives_added_and_removed(d):
    """One field added and one removed of nearly the same size: both are named, the new L1 is used."""
    old = write(d / "old.gpkg", [B(0, 0, 200, 200), B(300, 0, 400, 100)])
    f1 = write(d / "f1.gpkg", [B(0, 0, 200, 150), B(300, 0, 400, 100)])
    run(f1, old, d / "r1.gpkg")
    new = write(d / "new.gpkg", [B(0, 0, 200, 200), B(300, 200, 400, 310)])
    res, txt = run(write(d / "f2.gpkg", [B(0, 0, 200, 100), B(300, 200, 400, 310)]), new, d / "o.gpkg", prev=d / "r1.gpkg")
    w = warns(txt, "L1 may have changed")
    assert len(w) == 1 and f"{ac(11000)} added, {ac(10000)} removed" in w[0] and "This L1 is used" in w[0]
    assert abs(res["l1_union_acres"] - 51000 / ACRE) < 1e-6


def test_incremental_l1_without_the_cloud_of_the_last_report(d):
    """L1 = the 81 of a report that has cloud: the land under that cloud is added to L1."""
    l1, _, _ = case(d)
    rep = classed(d / "r1c.gpkg", [B(0, 0, 200, 100), B(0, 100, 200, 150), B(0, 150, 200, 200)], [81, 232, 82])
    rest, full = write(d / "rest.gpkg", [B(0, 0, 200, 100)]), write(d / "full.gpkg", [B(0, 0, 200, 100), B(0, 100, 200, 150)])
    f = write(d / "f.gpkg", [B(0, 0, 200, 80), B(0, 100, 200, 120)])
    want = result(run(f, full, d / "want.gpkg", prev=rep)[0]["written"])
    res, txt = run(f, rest, d / "o.gpkg", prev=rep)
    line = [x for x in fixes(txt) if "without its cloud" in x]
    assert result(res["written"]) == want and len(line) == 1 and ac(10000) in line[0]
    assert "already up to date" in run(f, rest, d / "o.gpkg", prev=rep)[1]
    run(f, rest, d / "p.gpkg")                                                 # first without it: the saved overlay is not used
    assert result(run(f, rest, d / "p.gpkg", prev=rep)[0]["written"]) == want


def test_good_inputs_say_nothing_new(d):
    l1, f2, r1 = case(d)
    big = write(d / "big.gpkg", [B(0, 0, 200, 140)])
    _, txt = run(big, l1, d / "o.gpkg", prev=r1, cloud=write(d / "c.gpkg", [B(50, 50, 120, 180)]))
    assert not fixes(txt) and "WARNING" not in txt and "NOTE" not in txt


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
