"""Tests of --cloud (class 232), the EQUAL / NOT EQUAL area check, the rule check of the saved file, the warnings
about odd inputs, the null-attribute rule and the reminder about --previous in postprocess_remaining.py, and of the
negative-harvest line, the default name of class 232 and the messages about a wrong previous workbook in
harvest_stats_excel.py (synthetic coordinates only). Run: python -m pytest -q tests/test_cloud_and_checks.py"""
import contextlib
import io
import re
import sys
import tempfile
from pathlib import Path

import numpy as np
import openpyxl
import pyogrio.raw
import pyproj
import pytest
import shapely
from shapely.geometry import LineString, Polygon

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402
import test_field_sheet as tf  # noqa: E402
import test_harvest_stats_excel as th  # noqa: E402
from output_checks import assert_clean_output  # noqa: E402
from test_postprocess_remaining import ACRE, CRS, B, quiet, random_case, read_out, same_set, write  # noqa: E402

KW = dict(workers=2, max_memory_gb=2, utm="EPSG:32631")


def run(final, l1, out, **kw):
    res, txt = quiet(ppr.run, final, l1, out, **dict(KW, **kw))
    assert_clean_output(res["written"])
    assert res["geometry_ok"] and res["area_equal"] and res["rules_ok"], txt
    return res, txt


def by_class(path):
    g, cls, _ = read_out(path)
    return {c: list(g[cls == c]) for c in (81, 82, 232)}


def case(d, final2=None):
    """L1 = 200 x 200 m. Report 1: y > 150 harvested. Report 2: y > 100 harvested (or final2)."""
    l1 = write(d / "l1.gpkg", [B(0, 0, 200, 200)])
    f1 = write(d / "f1.gpkg", [B(0, 0, 200, 150)])
    run(f1, l1, d / "r1.gpkg")
    return l1, write(d / "f2.gpkg", final2 or [B(0, 0, 200, 100)]), d / "r1.gpkg"


def totals_ok(res, l1_m2):
    assert abs(res["acres81"] + res["acres82"] + res["acres232"] - l1_m2 / ACRE) < 1e-6


def classed(path, geoms, codes):
    pyogrio.raw.write(str(path), geometry=shapely.to_wkb(np.array(geoms, dtype=object)),
                      field_data=[np.array(codes, dtype=np.int32)], fields=["predicted"], geometry_type="Polygon",
                      crs=CRS, driver="GPKG", layer="p")
    return path


# ---------------------------------------------------------------- cloud
def test_cloud_with_previous_partly_outside_l1():
    """Under the cloud: harvested in report 1 stays 82, remaining and newly harvested become 232."""
    d = Path(tempfile.mkdtemp())
    l1, f2, r1 = case(d)
    cl = write(d / "cloud.gpkg", [B(50, 50, 120, 400), B(300, 300, 320, 320)])
    res, txt = run(f2, l1, d / "r2.gpkg", prev=r1, cloud=cl)
    got = by_class(d / "r2.gpkg")
    assert same_set(got[232], [B(50, 50, 120, 150)], 0.01) and len(got[232]) == 1       # one piece over 81 and 82
    assert same_set(got[81], [B(0, 0, 200, 50), B(0, 50, 50, 100), B(120, 50, 200, 100)], 0.01)
    assert same_set(got[82], [B(0, 150, 200, 200), B(0, 100, 50, 150), B(120, 100, 200, 150)], 0.01)
    totals_ok(res, 40000)
    c = res["cloud"]
    assert c["cloud_outside"] == 1 and c["guard_pieces"] == 0
    for k, m2 in (("cloud_acres_in", 70 * 150), ("cloud_kept82", 70 * 50), ("cloud_from81", 70 * 50),
                  ("cloud_from82", 70 * 50)):
        assert abs(c[k] - m2 / ACRE) < 1e-4, k
    assert "Area check (81 + 82 + 232 must equal L1)" in txt and "Final total (81 + 82 + 232)" in txt
    assert "232 Cloud" in txt and "NOTE: no previous report" not in txt and not warnings_of(txt)


def test_cloud_without_previous():
    d = Path(tempfile.mkdtemp())
    l1, f2, _ = case(d)
    cl = write(d / "cloud.gpkg", [B(50, 50, 120, 400)])
    res, txt = run(f2, l1, d / "r2.gpkg", cloud=cl)
    assert same_set(by_class(d / "r2.gpkg")[232], [B(50, 50, 120, 200)], 0.01)
    totals_ok(res, 40000)
    assert "everything under the cloud became cloud (232)" in " ".join(txt.split())


def test_cloud_in_another_crs_and_dirty():
    """Web Mercator, a self-crossing polygon, two overlapping polygons, a line and a null row, other attributes."""
    d = Path(tempfile.mkdtemp())
    l1, f2, r1 = case(d)
    tr = pyproj.Transformer.from_crs(CRS, 3857, always_xy=True)
    x0, y0 = B(0, 0, 1, 1).bounds[:2]
    bow = Polygon([(x0, y0), (x0 + 40, y0 + 40), (x0 + 40, y0), (x0, y0 + 40)])
    geoms = [B(50, 50, 100, 180), B(80, 50, 120, 180), bow, LineString([(x0, y0), (x0 + 9, y0 + 9)]), None]
    wkb = np.array([None if g is None else shapely.to_wkb(
        shapely.transform(g, lambda xy: np.column_stack(tr.transform(xy[:, 0], xy[:, 1])))) for g in geoms], dtype=object)
    cl = d / "cloud_3857.gpkg"
    pyogrio.raw.write(str(cl), geometry=wkb, field_data=[np.array([81, 82, 0, 1, 2], dtype=np.int32)],
                      fields=["kind"], geometry_type="Unknown", crs="EPSG:3857", driver="GPKG", layer="c")
    res, txt = run(f2, l1, d / "r2.gpkg", prev=r1, cloud=cl)
    assert same_set(by_class(d / "r2.gpkg")[232], [B(50, 50, 120, 150), shapely.make_valid(bow)], 0.05)
    totals_ok(res, 40000)
    assert "cloud: " in txt and "repaired" in txt


def test_sliver_rule_never_undoes_cloud():
    d = Path(tempfile.mkdtemp())
    # the 4 m strip (0.198 acres) becomes 81 by the sliver rule; under the cloud it is 232 all the same
    l1, f2, _ = case(d, [B(0, 0, 200, 196)])
    cl = write(d / "cloud.gpkg", [B(0, 180, 100, 300)])
    run(f2, l1, d / "a.gpkg", cloud=cl)
    got = by_class(d / "a.gpkg")
    assert same_set(got[232], [B(0, 180, 100, 200)], 0.01) and not got[82]
    # the cloud covers most of a big harvested piece: the small rest beside it touches 81 and stays 82
    f3 = write(d / "f3.gpkg", [B(0, 0, 200, 100)])
    cl2 = write(d / "cloud2.gpkg", [B(-10, 102, 210, 210)])
    run(f3, l1, d / "b.gpkg", cloud=cl2)
    got = by_class(d / "b.gpkg")
    assert same_set(got[82], [B(0, 100, 200, 102)], 0.01) and same_set(got[232], [B(0, 102, 200, 200)], 0.01)


def test_cloud_on_random_cases_against_plain_shapely():
    for seed in (1, 2, 5):
        final, l1 = random_case(seed)
        d = Path(tempfile.mkdtemp())
        lp = write(d / "l1.gpkg", l1)
        run(write(d / "f1.gpkg", final[::2]), lp, d / "r1.gpkg")
        f2 = write(d / "f2.gpkg", [shapely.buffer(x, 3) for x in final])
        ul = shapely.union_all([shapely.make_valid(x) for x in l1])
        x0, y0, x1, y1 = ul.bounds
        w, h = x1 - x0, y1 - y0
        cloud = [Polygon([(x0 - 50, y0 + .3 * h), (x0 + .6 * w, y0 + .1 * h), (x0 + .55 * w, y0 + .8 * h)]),
                 shapely.Point(x0 + .8 * w, y0 + .8 * h).buffer(.15 * w)]
        cl = write(d / "cloud.gpkg", cloud)
        run(f2, lp, d / "none.gpkg", prev=d / "r1.gpkg")
        res, _ = run(f2, lp, d / "r2.gpkg", prev=d / "r1.gpkg", cloud=cl)
        before, got = by_class(d / "none.gpkg"), by_class(d / "r2.gpkg")
        mask = shapely.union_all(cloud).difference(shapely.union_all(by_class(d / "r1.gpkg")[82]))
        totals_ok(res, ul.area)
        assert res["cloud"]["guard_pieces"] == 0
        assert same_set(got[232], [ul.intersection(mask)], 0.2), seed
        for c in (81, 82):
            assert same_set(got[c], [shapely.union_all(before[c]).difference(mask)], 0.2), (seed, c)


def test_hairline_with_a_wide_end_is_real():
    """A strip of 4 mm x 400 m with a 2 m2 triangle at its end is narrow on average, but the triangle is land."""
    strip, tri = B(0, 0, 400, 0.004), Polygon([B(0, 0, 1, 1).bounds[:2], B(4, 0, 5, 1).bounds[:2], B(0, 1, 1, 2).bounds[:2]])
    g = np.array([strip, shapely.union(strip, tri), B(0, 0, 400, 0.02)], dtype=object)
    assert ppr._real_parts(g, 0.001, CRS, CRS).tolist() == [False, True, True]


def test_cloud_caches():
    d = Path(tempfile.mkdtemp())
    l1, f2, r1 = case(d)
    c1, c2 = write(d / "c1.gpkg", [B(50, 50, 120, 250)]), write(d / "c2.gpkg", [B(0, 0, 20, 20)])
    out = d / "r2.gpkg"
    run(f2, l1, out, prev=r1)
    _, txt = run(f2, l1, out, prev=r1, cloud=c1)
    assert "A cloud file is now used. Only the cloud step and the writing run again." in txt
    assert "reusing the saved previous-report step" in txt and "stage 1 overlay" not in txt
    _, txt = run(f2, l1, out, prev=r1, cloud=c1)
    assert "already up to date" in txt and "Cloud on this L1" in txt and "Rule check (measured" in txt
    _, txt = run(f2, l1, out, prev=r1, cloud=c1, unit="hectares")
    assert "reusing the saved cloud step" in txt
    _, txt = run(f2, l1, out, prev=r1, cloud=c2)                     # another cloud file: never the old result
    assert "A different cloud file is used" in txt and "reusing the saved cloud step" not in txt
    assert same_set(by_class(out)[232], [B(0, 0, 20, 20)], 0.01)
    write(c2, [B(0, 0, 30, 30)])                                        # the same name with other polygons
    run(f2, l1, out, prev=r1, cloud=c2)
    assert same_set(by_class(out)[232], [B(0, 0, 30, 30)], 0.01)
    run(f2, l1, out, cloud=c1)                                          # without the previous report
    assert same_set(by_class(out)[232], [B(50, 50, 120, 200)], 0.01)
    _, txt = run(f2, l1, out, prev=r1)
    assert "No cloud file is used now." in txt and not by_class(out)[232]


def test_bad_cloud_files_give_clear_errors():
    d = Path(tempfile.mkdtemp())
    l1, f2, r1 = case(d)
    lines = write(d / "lines.gpkg", [LineString([(500000, 100000), (500100, 100100)])])
    for cl, out, msg in ((d / "missing.gpkg", "x.gpkg", "cloud file not found"), (l1, "x.gpkg", "same file as the L1"),
                         (r1, "x.gpkg", "same file as the previous report")):
        with pytest.raises(ppr.UserError, match=msg):
            quiet(ppr.run, f2, l1, d / out, prev=r1, cloud=cl, **KW)
    _, txt = run(f2, l1, d / "x.gpkg", prev=r1, cloud=lines)                 # no polygon: nothing can be under cloud
    assert "goes on without cloud" in txt and not by_class(d / "x.gpkg")[232]


def cli(argv):
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            ppr.main([str(a) for a in argv])
        return 0, out.getvalue()
    except SystemExit as e:
        return e.code, out.getvalue()


def base_args(f2, l1, r1):
    return ["--final", f2, "--l1", l1, "--utm", "31N", "--workers", "2", "--max-memory-gb", "2", "--previous", r1]


def test_cloud_flags_and_question():
    d = Path(tempfile.mkdtemp())
    l1, f2, r1 = case(d)
    cl = write(d / "cloud.gpkg", [B(50, 50, 120, 250)])
    base = base_args(f2, l1, r1)
    code, txt = cli(base + ["--out", d / "a.gpkg", "--cloud", cl, "--summary-line"])
    assert code == 0 and "SUMMARY cloud=" in txt and "| class 232: 1 polygons" in txt and txt.count(" EQUAL") >= 2
    _, scr = quiet(ppr.describe_last, ppr.load_last_run())
    assert f"cloud       : {cl.resolve()}" in scr
    code, txt = cli(base + ["--out", d / "b.gpkg", "--cloud", cl, "--classes", "81"])        # one class only
    assert code == 0 and set(read_out(d / "b.gpkg")[1]) == {81}
    assert cli(base + ["--out", d / "c.gpkg", "--cloud", d / "nope.gpkg"])[0] == 2
    old = sys.stdin
    try:
        sys.stdin = io.StringIO(f"{d / 'nope.gpkg'}\n{d / 'a.gpkg'}\n{cl}\n")
        (p, _), txt = quiet(ppr.ask_cloud, None, d / "a.gpkg")
        assert p == cl and "File not found" in txt and "That is the output of this run" in txt and "[none]" in txt
        # the same checked layer: the cloud of the last run is offered; another one: never
        for final, shown in ((f2, str(cl)), (write(d / "f3.gpkg", [B(0, 0, 200, 90)]), "none")):
            sys.stdin = io.StringIO("".join(x + "\n" for x in [str(final), str(l1)] + [""] * 9 + ["c"]))
            _, txt = quiet(ppr.interactive, dict(final=str(f2), l1=str(l1), prev=str(r1), cloud=str(cl)))
            assert f"or none) [{shown}]" in txt.split("8) Cloud")[1]
    finally:
        sys.stdin = old


# ---------------------------------------------------------------- area check and rule check
def test_equal_and_not_equal_exit_codes(monkeypatch):
    d = Path(tempfile.mkdtemp())
    l1, f2, r1 = case(d)
    base = base_args(f2, l1, r1)
    code, txt = cli(base + ["--out", d / "ok.gpkg"])
    line = next(x for x in txt.splitlines() if x.strip().startswith("Difference"))
    assert code == 0 and line.endswith("%)  EQUAL")
    for label in ("L1 total", "Class 81 (remaining cane)", "Class 82 (harvested)", "Final total (81 + 82)"):
        assert label in txt
    real = ppr.write_output

    def one_acre_lost(*a, **k):
        res, written, note = real(*a, **k)
        res["saved82"] -= 1.0
        return res, written, note
    monkeypatch.setattr(ppr, "write_output", one_acre_lost)
    code, txt = cli(base + ["--out", d / "bad.gpkg"])
    line = next(x for x in txt.splitlines() if x.strip().startswith("Difference"))
    assert code == ppr.EXIT_NOT_EQUAL and (d / "bad.gpkg").exists()
    assert "-1.000" in line and line.endswith("NOT EQUAL")


def test_rule_check_measures_the_saved_file(monkeypatch):
    """Both numbers are 0 in a good run; a file that breaks a rule is found, with the right area."""
    d = Path(tempfile.mkdtemp())
    l1, f2, r1 = case(d, [B(0, 0, 200, 170)])
    cl = write(d / "cloud.gpkg", [B(50, 50, 120, 400)])
    base = base_args(f2, l1, r1) + ["--cloud", cl]
    code, txt = cli(base + ["--out", d / "ok.gpkg"])
    rows = [x.split() for x in txt.split("Rule check")[1].splitlines()[1:3]]
    assert code == 0 and [r[-2:] for r in rows] == [["0.000", "OK"]] * 2
    real = ppr.apply_cloud
    monkeypatch.setattr(ppr, "mend_saved", lambda *a: None)       # (the repair has its own test, test_shared_saved.py)
    with monkeypatch.context() as m:                              # the cloud step also takes old harvest
        m.setattr(ppr, "apply_cloud", lambda c, cloud, prev, *a: real(c, cloud, None, *a))
        code, txt = cli(base + ["--out", d / "bad1.gpkg"])
        assert code == ppr.EXIT_RULE and f"{70 * 50 / ACRE:.3f}  NOT OK" in txt.split("Rule check")[1]
    with monkeypatch.context() as m:                              # the cloud step uses a smaller cloud
        m.setattr(ppr, "apply_cloud", lambda c, cloud, *a: real(c, np.array([B(50, 50, 120, 100)]), *a))
        code, txt = cli(base + ["--out", d / "bad2.gpkg"])
        assert code == ppr.EXIT_RULE and f"{70 * 50 / ACRE:.3f}  NOT OK" in txt.split("Rule check")[1]


# ---------------------------------------------------------------- odd inputs, null attributes, reminder
def warnings_of(txt):
    """WARNING lines about the inputs; the reminders of every such small case (large new harvest, no previous report, no
    cloud file) have their own tests in test_roles_reports.py."""
    return [x for x in txt.splitlines() if x.startswith("WARNING:") and not x.startswith(
        ("WARNING: new harvest is", "WARNING: no cloud file was given", "WARNING: no previous report was given"))]


def test_odd_inputs_are_named():
    d = Path(tempfile.mkdtemp())
    l1, f2, r1 = case(d)
    _, txt = run(f2, l1, d / "good.gpkg", prev=r1, cloud=write(d / "c0.gpkg", [B(0, 0, 50, 50)]))
    assert not warnings_of(txt)
    no82 = classed(d / "no82.gpkg", [B(0, 0, 200, 200)], [81])
    _, txt = run(f2, l1, d / "a.gpkg", prev=no82)
    assert len(warnings_of(txt)) == 1 and "has no harvested (82) polygons" in txt
    short = classed(d / "short.gpkg", [B(0, 0, 200, 100), B(0, 100, 200, 180)], [81, 82])    # L1 grew since then
    _, txt = run(f2, l1, d / "b.gpkg", prev=short)
    w = warnings_of(txt)
    assert len(w) == 1 and "not equal to this L1" in w[0] and f"{4000 / ACRE:.3f} acres larger" in w[0]
    _, txt = run(f2, l1, d / "c.gpkg", prev=r1, cloud=write(d / "big.gpkg", [B(100, -300, 500, 300)]))
    assert not warnings_of(txt)                                      # larger than L1 is normal; what counts is its share of L1
    _, txt = run(f2, l1, d / "c2.gpkg", prev=r1, cloud=write(d / "big2.gpkg", [B(80, -300, 500, 300)]))
    assert len(warnings_of(txt)) == 1 and "60.0 % of L1" in txt
    l2 = write(d / "l2.gpkg", [B(0, 0, 200, 200), B(500, 500, 600, 600)])        # the cloud lies between two fields
    res, txt = run(f2, l2, d / "e.gpkg", cloud=write(d / "gap.gpkg", [B(300, 300, 400, 400)]))
    assert "the cloud does not touch L1: no 232 made" in txt and res["n232"] == 0
    away = write(d / "away.gpkg", [B(0, 0, 50, 50), B(200, 0, 600, 200)])
    _, txt = run(away, l1, d / "f.gpkg", prev=r1)
    assert len(warnings_of(txt)) == 1 and "of the remaining-cane (FINAL) layer lie on L1" in txt


def test_null_attributes_give_no_warning():
    d = Path(tempfile.mkdtemp())
    l1 = write(d / "l1.gpkg", [B(0, 0, 200, 200)])
    for k, (vals, dt, warned) in enumerate((([81.0, np.nan, 81.0], float, None), (["81", None, "", " "], object, None),
                                            ([81.0, np.nan, 82.0], float, "82"), (["81", None, "cane"], object, "cane"))):
        f = d / f"f{k}.gpkg"
        boxes = np.array([B(20 * i, 0, 20 * i + 20, 100) for i in range(len(vals))], dtype=object)
        pyogrio.raw.write(str(f), geometry=shapely.to_wkb(boxes), field_data=[np.array(vals, dtype=dt)],
                          fields=["predicted"], geometry_type="Polygon", crs=CRS, driver="GPKG", layer="f")
        res, txt = run(f, l1, d / f"o{k}.gpkg")
        n = sum(v != 82.0 for v in vals)                        # every polygon is remaining cane, but not a clear 82
        assert abs(res["acres81"] - 20 * 100 * n / ACRE) < 1e-4
        assert ("of another class" in txt or "another class" in txt) == (warned == "cane")
        assert ("class 82 in FINAL" in txt) == (warned == "82") and "nan" not in txt


def test_reminder_without_previous():
    d = Path(tempfile.mkdtemp())
    l1, f2, r1 = case(d)
    _, txt = run(f2, l1, d / "a.gpkg")
    assert len([x for x in txt.splitlines() if x.startswith("WARNING: no previous report") and "NOT applied" in x]) == 1
    _, txt = run(f2, l1, d / "b.gpkg", prev=r1)
    assert "no previous report was given" not in txt


# ---------------------------------------------------------------- Tool 3
def test_negative_line_and_exit_code(tmp_path):
    bp, crops = th.boundary(tmp_path / "b.gpkg"), th.crop_squares()
    fp = tf.field_layer(tmp_path / "fields.gpkg")
    r = [th.report(tmp_path / f"r_2026-01-{10 + k}.gpkg", crops, th.harvest_classes(crops, th.step_rule(lim)))
         for k, lim in enumerate((900, 1500, 600))]                       # the third report goes DOWN

    def go(rp, out, prev=None):
        return th.cli(["--boundary", str(bp), "--levels", "region,block", "--report", str(rp), "--out", str(out),
                       "--fields", str(fp)] + (["--previous", str(prev)] if prev else []))
    code, txt = go(r[0], tmp_path / "s0.xlsx")
    assert code == 0 and "Negative harvest: none" in txt
    code, txt = go(r[1], tmp_path / "s1.xlsx", tmp_path / "s0.xlsx")
    assert code == 0 and "Negative harvest: none" in txt
    code, txt = go(r[2], tmp_path / "s2.xlsx", tmp_path / "s1.xlsx")
    assert code == 0 and (tmp_path / "s2.xlsx").exists()
    _, head, by, outside, _, _ = tf.field_table(tmp_path / "s2.xlsx")
    c = head.index("Crop Harvested on 12-01-2026")
    assert all(v[c] >= 0 for v in list(by.values()) + [outside])                # harvested stays harvested
    said = " ".join(x for x in txt.splitlines() if x.startswith("WARNING: "))
    n_f, n_s = (int(re.search(rf"(\d+) rows of the sheet '{x}' have [\d.,]+ acres less harvest than before", said).group(1))
                for x in ("Field data", "Stats"))
    assert openpyxl.load_workbook(tmp_path / "s2.xlsx").sheetnames == ["Dashboard", "Stats", "Field data", "Pivot",
                                                                       "Chart data", th.hs.DATA_SHEET]
    s_head, s_rows, _ = th.stats_table(tmp_path / "s2.xlsx")
    assert all(v[s_head.index("Crop Harvested on 12-01-2026")] >= 0 for v in s_rows)
    assert n_f > 1 and n_s > 1
    last = [x for x in txt.splitlines() if x.startswith("Negative harvest:")]
    assert len(last) == 1 and last[0].startswith(f"Negative harvest: none shown; {n_f + n_s} rows")
    assert f"{n_s} on the sheet 'Stats'" in last[0] and f"{n_f} on the sheet 'Field data'" in last[0]


def test_report_with_232_is_named_cloud(tmp_path):
    """Class 232 keeps its own column, inside the remaining area; only its default name is Cloud."""
    bp, crops = th.boundary(tmp_path / "b.gpkg"), th.crop_squares()
    rule = th.step_rule(600, lambda x, y: 232 if y > 1500 else None)
    rp = th.report(tmp_path / "r.gpkg", crops, th.harvest_classes(crops, rule))
    res, txt, out = th.run(tmp_path, bp, ["region"], rp, "2026-01-10", "s.xlsx")
    header, rows, _ = th.stats_table(out)
    assert "Cloud on 10-01-2026" in header and "Negative harvest: none" in txt
    assert abs(rows[-1][header.index("Cloud on 10-01-2026")] - 100 * 8100 / ACRE) < 1e-3            # 20 x 5 squares
    t = res["totals"]
    assert abs(t["remaining"] - (t["total"] - t["harvested"])) < 1e-9
    _, _, out2 = th.run(tmp_path, bp, ["region"], rp, "2026-01-10", "t.xlsx", class_names={"232": "Haze"})
    assert "Haze on 10-01-2026" in th.stats_table(out2)[0]                              # a name given wins


def test_wrong_previous_workbooks_are_explained(tmp_path):
    bp, crops = th.boundary(tmp_path / "b.gpkg"), th.crop_squares()
    fp = tf.field_layer(tmp_path / "fields.gpkg", id_name="cane_ID")
    r1 = th.report(tmp_path / "r1.gpkg", crops, th.harvest_classes(crops, th.step_rule(400)))
    r2 = th.report(tmp_path / "r2.gpkg", crops, th.harvest_classes(crops, th.step_rule(800)))
    _, _, by_unit = th.run(tmp_path, bp, ["region", "block"], r1, "2026-01-05", "unit.xlsx")
    (tmp_path / "f").mkdir()                                                        # apart: no pair to swap to
    _, _, by_field = th.run(tmp_path / "f", fp, ["cane_ID"], r1, "2026-01-05", "field.xlsx")
    r1.unlink()                                                                     # (with its layer at hand it is counted again)
    with pytest.raises(th.pc.UserError, match=r"field-level data \(cane_ID\); you gave boundary levels \(region, block\)"
                                              r": the previous workbooks may be swapped"):
        th.run(tmp_path, bp, ["region", "block"], r2, "2026-01-15", "x.xlsx", by_field)
    with pytest.raises(th.pc.UserError, match=r"boundary-level data \(region, block\); you gave field levels"):
        th.run(tmp_path, fp, ["cane_ID"], r2, "2026-01-15", "x.xlsx", by_unit)
    with pytest.raises(th.pc.UserError) as e:                                       # only another order: no such hint
        th.run(tmp_path, bp, ["block", "region"], r2, "2026-01-15", "x.xlsx", by_unit)
    assert "swapped" not in str(e.value)
    wb = openpyxl.load_workbook(by_unit)                                            # saved again by hand
    del wb[th.hs.DATA_SHEET]
    wb.save(tmp_path / "f" / "merged.xlsx")                                         # (nothing beside it can replace it)
    (tmp_path / "g").mkdir()
    r2.rename(tmp_path / "g" / "r2.gpkg")
    with pytest.raises(th.pc.UserError, match="merged or saved again by hand.*original workbook.*--fields together"):
        th.run(tmp_path / "g", bp, ["region", "block"], tmp_path / "g" / "r2.gpkg", "2026-01-15", "x.xlsx",
               tmp_path / "f" / "merged.xlsx")


def test_changed_crop_total_says_the_gap(tmp_path):
    bp, crops = th.boundary(tmp_path / "b.gpkg"), th.crop_squares()
    r1 = th.report(tmp_path / "r1.gpkg", crops, th.harvest_classes(crops, th.step_rule(400)))
    r2 = th.report(tmp_path / "r2.gpkg", crops[:-20], th.harvest_classes(crops[:-20], th.step_rule(800)))
    _, _, o1 = th.run(tmp_path, bp, ["region"], r1, "2026-01-05", "s1.xlsx")
    _, txt, _ = th.run(tmp_path, bp, ["region"], r2, "2026-01-15", "s2.xlsx", o1, report_kind="cumulative")
    w = next(x for x in txt.splitlines() if "the whole crop area changed" in x)
    assert f"(gap {20 * 8100 / ACRE:.3f} acres, 5.00 %)" in w


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
