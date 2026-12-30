"""Tool 3, the history of the season: files saved over, layers of one GeoPackage, edited layers, a previous workbook
without its hidden sheet, another season. Synthetic data only."""
import os
import shutil

import numpy as np
import openpyxl
import pyogrio
import pytest
import shapely

import harvest_stats_excel as hs
import test_field_sheet as tf
from test_harvest_stats_excel import ACRE, B, CRS, boundary, cli, crop_squares, harvest_classes, report, run, step_rule
from test_stats_report_date import D1, D2, D3, LV, body, formulas_hold, lines, same_table

D4 = "2026-02-04"
SQ = 8100 / ACRE                                   # one crop square; 20 columns of 20 squares


def periods(out):
    head, rows = body(out)
    return [round(rows[-1][i], 3) for i, h in enumerate(head) if str(h).startswith("Crop Harvested on")]


def crop_total(out):
    head, rows = body(out)
    return round(rows[-1][head.index("Total Crop Area")], 3)


def ac(*n):
    return [round(k * SQ, 3) for k in n]


def last(txt):
    return txt.splitlines()[-1]


def season(d, rules, incremental=False, ext="gpkg", names="rep_{}", **kw):
    """Reports of the rules and their workbooks; an incremental report covers only what was remaining before."""
    bp, crops, prev, reps, outs = boundary(d / "b.gpkg"), crop_squares(), None, [], []
    for rule, day, k in zip(rules, (D1, D2, D3, D4), range(9)):
        cls = harvest_classes(crops, rule)
        reps.append(report(d / f"{names.format(day)}.{ext}", crops, cls))
        _, _, prev = run(d, bp, LV, reps[-1], day, f"s{k + 1}.xlsx", prev, **(kw if not k else {}))
        outs.append(prev)
        if incremental:
            crops = [g for g, c in zip(crops, cls) if c != 82]
    return bp, reps, outs


# ---------------------------------------------------------------- a file name that is used again
@pytest.mark.parametrize("ext", ["gpkg", "shp"])
def test_a_layer_saved_over_by_a_later_report_is_not_an_edited_one(tmp_path, ext):
    bp, crops, prev = boundary(tmp_path / "b.gpkg"), crop_squares(), None
    for k, (d, lim, name) in enumerate(((D1, 300, "final"), (D2, 700, "final"), (D3, 1100, "final3"))):
        r = report(tmp_path / f"{name}.{ext}", crops, harvest_classes(crops, step_rule(lim)))
        os.utime(r, (1.7e9 + 100 * k,) * 2)
        _, txt, prev = run(tmp_path, bp, LV, r, d, f"w{k}.xlsx", prev)
        assert not lines(txt, "FIXED") and not lines(txt, "WARNING") and last(txt) == "RESULT: OK", txt
    assert periods(prev) == ac(60, 80, 80)
    # the report before is gone: the check inside a unit cannot be made, and that is said
    r = report(tmp_path / f"final3.{ext}", crops, harvest_classes(crops, step_rule(1500)))
    _, txt, o = run(tmp_path, bp, LV, r, D4, "w3.xlsx", prev)
    assert periods(o) == ac(60, 80, 80, 80) and "report of 25-01-2026 was not found any more, or another report was saved" in txt


def test_another_file_with_the_areas_of_a_later_report(tmp_path):
    """Saved again (other bytes) under the name of the first report: no fingerprint knows it, its areas tell."""
    bp, reps, outs = season(tmp_path, [step_rule(300), step_rule(700), step_rule(1100)], names="r{}")
    crops = crop_squares()
    (tmp_path / "x").mkdir()
    for lim, why in ((700, "exactly the areas of the report of 15-01-2026"), (1100, "exactly the areas of this report"),
                     (1300, "240.186 acres more harvest than the report after it")):
        report(reps[0], crops[::-1], harvest_classes(crops[::-1], step_rule(lim)))
        _, txt, o = run(tmp_path / "x", bp, LV, reps[2], D3, "o.xlsx", outs[1])
        w = lines(txt, "WARNING")
        assert len(w) == 1 and why in w[0] and "stored numbers are kept" in w[0] and not lines(txt, "FIXED"), txt
        assert periods(o) == ac(60, 80, 80)
    report(reps[0], crops, harvest_classes(crops, step_rule(400)))                       # a real correction is still taken
    _, txt, o = run(tmp_path / "x", bp, LV, reps[2], D3, "o.xlsx", outs[1])
    assert len(lines(txt, "FIXED")) == 1 and "120.093 -> 160.124" in lines(txt, "FIXED")[0] and periods(o) == ac(80, 60, 80)
    report(reps[0], crops, harvest_classes(crops, step_rule(900)))           # a smaller part is not in report 2: taken, and said
    _, txt, o = run(tmp_path / "x", bp, LV, reps[2], D3, "o.xlsx", outs[1])
    w = lines(txt, "WARNING")
    assert len(lines(txt, "FIXED")) == 1 and len(w) == 1 and "It holds 80.062 acres more harvest than the report after it" in w[0], txt
    assert periods(o) == ac(180, 0, 40)
    report(reps[0], crops, harvest_classes(crops, step_rule(400)))
    # the same with another boundary, where every report is counted again
    b2 = boundary(tmp_path / "b2.gpkg", extra=[(B(3000, 0, 3100, 100), ("East", "Block 9"))])
    _, txt, o = run(tmp_path / "x", b2, LV, reps[2], D3, "o.xlsx", outs[1])
    f = lines(txt, "FIXED")
    assert len(f) == 2 and "120.093 -> 160.124" in f[0] and "boundary has changed" in f[1] and periods(o) == ac(80, 60, 80)
    report(reps[0], crops, harvest_classes(crops, step_rule(700)))
    _, txt, o = run(tmp_path / "x", b2, LV, reps[2], D3, "o.xlsx", outs[1])
    assert not lines(txt, "FIXED") and any("could not be counted again" in x for x in lines(txt, "WARNING"))
    assert periods(o) == ac(60, 80, 80)


def dbf_edit(shp, old, new, rows):
    """What a table editor does: only the bytes of the .dbf change, the .shp and all sizes stay."""
    q = shp.with_suffix(".dbf")
    raw = bytearray(q.read_bytes())
    head, width = int.from_bytes(raw[8:10], "little"), int.from_bytes(raw[10:12], "little")
    for i in rows:
        raw[head + i * width:head + (i + 1) * width] = raw[head + i * width:head + (i + 1) * width].replace(old, new)
    q.write_bytes(raw)


def test_a_table_edit_of_an_earlier_shapefile_is_noticed(tmp_path):
    bp, reps, outs = season(tmp_path, [step_rule(300), step_rule(700), step_rule(1100)], ext="shp")
    t = reps[1].stat().st_mtime_ns
    dbf_edit(reps[1], b"81", b"82", range(140, 180))                                   # two more columns are harvested
    assert reps[1].stat().st_mtime_ns == t
    (tmp_path / "x").mkdir()
    _, txt, o = run(tmp_path / "x", bp, LV, reps[2], D3, "o.xlsx", outs[1])
    f = lines(txt, "FIXED")
    assert len(f) == 1 and "harvested 280.218 -> 360.280 acres" in f[0] and periods(o) == ac(60, 120, 40), txt


# ---------------------------------------------------------------- layers of one GeoPackage
def add_layer(path, name, rule, geoms=None, field="predicted"):
    g = geoms or crop_squares()
    pyogrio.raw.write(str(path), geometry=shapely.to_wkb(np.array(g, dtype=object)), field_data=[np.array(
        harvest_classes(g, rule))], fields=[field], geometry_type="Polygon", crs=CRS, layer=name, append=path.exists())


@pytest.mark.parametrize("with_boundary", [False, True])
@pytest.mark.parametrize("all_first", [False, True])
def test_reports_as_layers_of_one_geopackage(tmp_path, with_boundary, all_first):
    """The same lines and numbers as with separate files: a good season is silent, harvest that goes back is seen."""
    rules = [step_rule(500), step_rule(700), step_rule(900, lambda x, y: 81 if x < 200 and y < 200 else None)]
    g, prev = tmp_path / "season.gpkg", None
    bp = boundary(tmp_path / "b.gpkg")
    if with_boundary:
        _, _, wkb, data = pyogrio.raw.read(str(bp))
        pyogrio.raw.write(str(g), geometry=wkb, field_data=data, fields=LV, geometry_type="Polygon", crs=CRS, layer="units")
        bp = g
    kw = {"boundary_layer": "units"} if with_boundary else {}
    if all_first:
        for k, rule in enumerate(rules):
            add_layer(g, f"rep{k}", rule)
    for k, d in enumerate((D1, D2, D3)):
        if not all_first:
            add_layer(g, f"rep{k}", rules[k])
        _, txt, prev = run(tmp_path, bp, LV, g, d, f"w{k}.xlsx", prev, report_layer=f"rep{k}", **kw)
        w = lines(txt, "WARNING")
        if k < 2:
            assert not w and "was not found any more" not in txt, txt
        else:
            assert len(w) == 1 and w[0].startswith("WARNING: 8.006 acres harvested before are not harvested in this report"), txt
        assert not [x for x in lines(txt, "FIXED") if "two layers of one file" not in x]
    meta = hs.read_previous_all(prev)[0]
    assert [r["file"]["layer"] for r in meta["reports"]] == ["rep0", "rep1", "rep2"]
    # a renamed unit: all three are counted again, each from its own layer
    b2 = boundary(tmp_path / "b2.gpkg", extra=[(B(3000, 0, 3100, 100), ("East", "Block 9"))])
    add_layer(g, "rep3", step_rule(1100))
    _, txt, o = run(tmp_path, b2, LV, g, D4, "w3.xlsx", prev, report_layer="rep3")
    assert any("3 earlier reports" in x for x in lines(txt, "FIXED")), txt
    want = periods(run(tmp_path, bp, LV, g, D4, "w4.xlsx", prev, report_layer="rep3", **kw)[2])
    assert periods(o) == want and want[:2] == ac(100, 40)


def test_the_same_layer_again_is_still_said(tmp_path):
    g = tmp_path / "season.gpkg"
    bp = boundary(tmp_path / "b.gpkg")
    for k in (0, 1):
        add_layer(g, f"rep{k}", step_rule(500 + 200 * k))
    _, _, p = run(tmp_path, bp, LV, g, D1, "a.xlsx", report_layer="rep0")
    _, txt, _ = run(tmp_path, bp, LV, g, D2, "b.xlsx", p, report_layer="rep0")
    assert len(lines(txt, "WARNING")) == 1 and "it is the same file" in txt


# ---------------------------------------------------------------- counted again: by the same rules, and it must fit
def test_overlap_rule_holds_when_reports_are_counted_again(tmp_path):
    bp, crops = boundary(tmp_path / "b.gpkg"), crop_squares()
    r1 = report(tmp_path / "r1.gpkg", crops, harvest_classes(crops, step_rule(500)))
    over = crops + [B(0, 0, 200, 1000)]                                      # 81 over land that was 82 in report 1
    r2 = report(tmp_path / "r2.gpkg", over, harvest_classes(crops, step_rule(700)) + [81])
    r3 = report(tmp_path / "r3.gpkg", crops, harvest_classes(crops, step_rule(900)))
    _, _, o1 = run(tmp_path, bp, LV, r1, D1, "o1.xlsx")
    _, _, o2 = run(tmp_path, bp, LV, r2, D2, "o2.xlsx", o1, report_kind="cumulative")
    _, _, o3 = run(tmp_path, bp, LV, r3, D3, "o3.xlsx", o2)
    b2 = boundary(tmp_path / "b2.gpkg", extra=[(B(3000, 0, 3100, 100), ("East", "Block 9"))])
    _, txt, o4 = run(tmp_path, b2, LV, r3, D3, "o4.xlsx", o2)
    assert any("counted again from the layers with the new boundary" in x for x in lines(txt, "FIXED"))
    assert periods(o3) == periods(o4) == ac(100, 40, 40)
    # report 2 is edited and the layer of report 1 is gone: who has the double land is not known, nothing is guessed
    r1.unlink()
    report(r2, over, harvest_classes(crops, step_rule(700, lambda x, y: 81 if x > 600 and y < 100 else None)) + [81])
    _, txt, o5 = run(tmp_path, bp, LV, r3, D3, "o5.xlsx", o2)
    assert not lines(txt, "FIXED") and any("Polygons of two classes overlap in it" in x for x in lines(txt, "WARNING")), txt
    assert periods(o5) == periods(o3)


def test_an_edited_layer_that_no_longer_fits_the_next_report(tmp_path):
    bp, reps, outs = season(tmp_path, [step_rule(x) for x in (300, 700, 1100, 1500)], incremental=True)
    crops = crop_squares()
    report(reps[0], crops, harvest_classes(crops, step_rule(300, lambda x, y: 81 if x < 300 and y < 200 else None)))
    (tmp_path / "x").mkdir()
    _, txt, o = run(tmp_path / "x", bp, LV, reps[3], D4, "o.xlsx", outs[2])
    w = lines(txt, "WARNING")
    assert len(lines(txt, "FIXED")) == 1 and len(w) == 1, txt
    assert "12.009 acres of the crop of 05-01-2026 are not in the report of 15-01-2026" in w[0]
    assert "was 800.621 acres and is now 788.612 acres" in w[0] and last(txt).startswith("RESULT: OK WITH WARNINGS")
    assert crop_total(o) == 788.612
    # cumulative: only the classes changed, the crop fits, so no warning
    (tmp_path / "c").mkdir()
    bp, reps, outs = season(tmp_path / "c", [step_rule(x) for x in (300, 700, 1100)])
    report(reps[0], crops, harvest_classes(crops, step_rule(200)))
    _, txt, o = run(tmp_path / "x", bp, LV, reps[2], D3, "c.xlsx", outs[1])
    assert len(lines(txt, "FIXED")) == 1 and not lines(txt, "WARNING") and periods(o) == ac(40, 100, 80)


# ---------------------------------------------------------------- the previous workbook without its hidden sheet
def strip(src, dst):
    wb = openpyxl.load_workbook(src)
    del wb[hs.DATA_SHEET]
    wb.save(dst)
    return dst


@pytest.mark.parametrize("how", ["deleted", "half", "merged"])
def test_a_missing_first_report_is_never_overlooked(tmp_path, how):
    bp, reps, outs = season(tmp_path, [step_rule(x) for x in (300, 700, 1100, 1500)], incremental=True)
    prev = tmp_path / f"rep_{D3}_stats.xlsx"
    if how == "merged":
        strip(outs[2], prev)
    elif how == "half":
        prev.write_bytes(outs[2].read_bytes()[:9000])
    for o in outs:
        o.unlink()
    (tmp_path / "old").mkdir()
    away = tmp_path / "old" / reps[0].name
    reps[0].rename(away)                                                     # the first report lies somewhere else
    args = ["--boundary", bp, "--levels", ",".join(LV), "--report", reps[3], "--date", D4, "--previous", prev, "--utm", "31N",
            "--out", tmp_path / "o.xlsx"]
    code, txt = cli([str(a) for a in args])
    assert code == 2 and not (tmp_path / "o.xlsx").exists() and "not every earlier report layer" in txt and "Traceback" not in txt
    assert ("missing: 05-01-2026" if how == "merged" else "Found: 15-01-2026, 25-01-2026") in txt, txt
    away.rename(reps[0])                                                     # all are there: only the merged one says so
    code, txt = cli([str(a) for a in args])
    if how == "merged":
        assert code == 0 and "counted again from 3 earlier report layers" in txt and not lines(txt, "WARNING"), txt
        assert periods(tmp_path / "o.xlsx") == ac(60, 80, 80, 80) and crop_total(tmp_path / "o.xlsx") == 800.621
        formulas_hold(tmp_path / "o.xlsx")
    else:
        assert code == 2 and "nothing says that these are all the reports" in txt


def test_a_layer_of_last_season_is_not_counted_again(tmp_path):
    bp, reps, outs = season(tmp_path, [step_rule(x) for x in (300, 700, 1100)])
    crops = crop_squares()
    report(tmp_path / "rep_2025-02-20.gpkg", crops, harvest_classes(crops, step_rule(1800)))
    prev = strip(outs[1], tmp_path / "merged.xlsx")
    want = shutil.copy(outs[2], tmp_path / "want")
    for o in outs:
        o.unlink()
    (tmp_path / "x").mkdir()
    _, txt, o = run(tmp_path / "x", bp, LV, reps[2], D3, "o.xlsx", prev)
    assert any("2 earlier report layers" in x and "2025" not in x for x in lines(txt, "FIXED")) and not lines(txt, "WARNING")
    os.rename(want, tmp_path / "want.xlsx")
    same_table(o, tmp_path / "want.xlsx")
    # sheets of two seasons in one workbook, or a column taken out: its titles do not say one season, so it stops
    wb = openpyxl.load_workbook(prev)
    ws = wb.copy_worksheet(wb["Stats"])
    ws["D2"] = "Crop Harvested on 20-02-2025"
    wb.save(tmp_path / "two.xlsx")
    wb = openpyxl.load_workbook(prev)
    wb["Stats"].delete_cols(4 if wb["Stats"]["D2"].value.endswith("15-01-2026") else 5)
    wb.save(tmp_path / "cut.xlsx")
    for name in ("two.xlsx", "cut.xlsx"):
        assert not hs.visible_facts(tmp_path / name).get("dates")
        with pytest.raises(hs.UserError, match="nothing says that these are all the reports"):
            run(tmp_path / "x", bp, LV, reps[2], D3, "p.xlsx", tmp_path / name)


@pytest.mark.parametrize("beside", [False, True])
def test_counted_again_in_the_unit_and_language_of_the_season(tmp_path, beside):
    """A merged workbook still shows unit, language, decimals and titles; its field survey is asked for (or known from
    another workbook of the same report)."""
    fp = tf.field_layer(tmp_path / "f.gpkg")
    bp, reps, outs = season(tmp_path, [step_rule(x) for x in (300, 700, 1100)], unit="rai", language="th", fields=fp,
                            decimals=1, titles=["Zone", "Block"])
    prev = strip(outs[1], tmp_path / "merged.xlsx")
    want = shutil.copy(outs[2], tmp_path / "want")
    for o in outs if not beside else [outs[2]]:
        o.unlink()
    (tmp_path / "x").mkdir()
    _, txt, o = run(tmp_path / "x", bp, LV, reps[2], D3, "o.xlsx", prev, season_titles=True)
    os.rename(want, tmp_path / "want.xlsx")
    a, b = openpyxl.load_workbook(o, data_only=True), openpyxl.load_workbook(tmp_path / "want.xlsx", data_only=True)
    w = lines(txt, "WARNING")
    if beside:
        assert not w and a.sheetnames == b.sheetnames, txt
    else:
        assert len(w) == 1 and "has the sheet 'Field data'" in w[0] and "--fields" in w[0], txt
        assert [n for n in b.sheetnames if n != hs.TEXTS["sheet_fields"][1]] == a.sheetnames
    for name in a.sheetnames:
        if name == hs.TEXTS["sheet_stats"][1] or beside and name == hs.TEXTS["sheet_fields"][1]:
            for x, y in zip(a[name].iter_rows(), b[name].iter_rows()):
                for p, q in zip(x, y):
                    assert p.number_format == q.number_format
                    assert p.value == q.value or abs(p.value - q.value) < 1e-6, (name, p.coordinate, p.value, q.value)
    assert "areas in rai" in txt and "Thai" in txt


# ---------------------------------------------------------------- another season, smaller crop, renamed unit
def test_the_workbook_of_last_season(tmp_path):
    bp, crops = boundary(tmp_path / "b.gpkg"), crop_squares()
    old = report(tmp_path / "rep_2025-02-20.gpkg", crops, harvest_classes(crops, step_rule(1800)))
    _, _, last_one = run(tmp_path, bp, LV, old, "2025-02-20", "last.xlsx")
    new = report(tmp_path / f"rep_{D1}.gpkg", crops, harvest_classes(crops, step_rule(300)))
    _, txt, _ = run(tmp_path, bp, LV, new, D1, "n1.xlsx")
    assert last(txt) == "RESULT: OK" and "last.xlsx in the folder ends on 20-02-2025, 319 days before" in txt and "--previous" not in txt
    (tmp_path / "x").mkdir()
    with pytest.raises(hs.UserError, match="last.xlsx is of another season: its last report is of 20-02-2025, 319 days before"):
        run(tmp_path / "x", bp, LV, new, D1, "n2.xlsx", last_one)
    # a long break: it may be one season, so the run goes on, and one line says what to look at
    more = report(tmp_path / "rep_2026-06-20.gpkg", crops, harvest_classes(crops, step_rule(1900)))
    _, _, one = run(tmp_path / "x", bp, LV, new, D1, "m1.xlsx", first_report=True)
    _, txt, _ = run(tmp_path / "x", bp, LV, more, "2026-06-20", "m2.xlsx", one)
    w = lines(txt, "WARNING")
    assert len(w) == 1 and "may be of another season" in w[0] and "166 days older" in w[0] and "Run Tool 2 again" not in txt


def test_harvest_above_crop_says_by_how_much_the_totals_are_too_high(tmp_path):
    bp, reps, outs = season(tmp_path, [step_rule(300), step_rule(700), step_rule(1100)])
    for r in reps[:2]:
        r.unlink()
    raw = pyogrio.raw.read(str(bp))
    names = raw[3][1].copy()
    names[0] = "New name"
    b2 = tmp_path / "b2.gpkg"
    shapes = raw[2].copy()                                          # (one metre narrower: not only another name)
    shapes[0] = shapely.to_wkb(B(0, 1000, 999, 2000))
    pyogrio.raw.write(str(b2), geometry=shapes, field_data=[raw[3][0], names], fields=LV, geometry_type="Polygon", crs=CRS)
    (tmp_path / "x").mkdir()
    _, txt, o = run(tmp_path / "x", b2, LV, reps[2], D3, "o.xlsx", outs[1])
    w = lines(txt, "WARNING")
    assert any("(kept: 140.109 acres harvested there before stay in the totals): North / Block 1" in x for x in w), txt
    assert any("harvested + remaining is 140.109 acres more than the crop" in x for x in w) and "kept with zeros" not in txt
    head, rows = body(o)
    t = dict(zip(head, rows[-1]))
    extra = t["Total Harvested Crop (25-01-2026)"] + t["Total Remaining Crop (25-01-2026)"] - t["Total Crop Area"]
    assert abs(extra - 70 * SQ) < 1e-6


# ---------------------------------------------------------------- harvest that goes back
@pytest.mark.parametrize("decimals", [0, 2])
def test_a_drop_is_said_whatever_decimals_are_shown(tmp_path, decimals):
    crops = crop_squares()
    bp, r1 = boundary(tmp_path / "b.gpkg"), report(tmp_path / "a.gpkg", crops, harvest_classes(crops, step_rule(500)))
    x0, y0 = crops[19].bounds[:2]
    piece = shapely.box(x0, y0, x0 + 40, y0 + 40)                                       # 0.395 acre goes back
    geoms = crops[:19] + [crops[19].difference(piece)] + crops[20:] + [piece]
    r2 = report(tmp_path / "c.gpkg", geoms, harvest_classes(crops, step_rule(500)) + [81])
    _, _, p = run(tmp_path, bp, LV, r1, D1, "a.xlsx", decimals=decimals)
    r1.unlink()
    res, txt, o = run(tmp_path, bp, LV, r2, D2, "c.xlsx", p)
    w = lines(txt, "WARNING")
    assert len(w) == 1 and "has 0.395 acres less harvest than before" in w[0] and res["kept_rows"]["Stats"] == 1, txt
    assert periods(o)[1] == 0 and "Negative harvest: none shown" in txt


def test_the_gap_between_stats_and_field_data_is_said(tmp_path):
    bp, fp, crops = boundary(tmp_path / "b.gpkg"), tf.field_layer(tmp_path / "f.gpkg"), crop_squares()
    r1 = report(tmp_path / "a.gpkg", crops, harvest_classes(crops, step_rule(500)))
    good = report(tmp_path / "g.gpkg", crops, harvest_classes(crops, step_rule(900)))
    back = report(tmp_path / "c.gpkg", crops, harvest_classes(crops, step_rule(900, lambda x, y: 81 if x < 400 and y < 400 else None)))
    _, _, p = run(tmp_path, bp, LV, r1, D1, "a.xlsx", fields=fp)
    res, txt, _ = run(tmp_path, bp, LV, good, D2, "g.xlsx", p)
    assert not lines(txt, "WARNING") and res["fields"]["gap"] == 0 and "every report date" in txt
    res, txt, o = run(tmp_path, bp, LV, back, D2, "c.xlsx", p)
    from test_harvest_stats_excel import stats_table
    head, rows, _ = stats_table(o)
    fh, _, frows = tf.field_table(o)[:3]
    gap = res["fields"]["gap"]
    assert gap > 1 and any(f"the sheet 'Field data' shows {gap:.3f} acres more harvested on 15-01-2026" in x
                           for x in lines(txt, "WARNING")), txt
    line = next(x for x in txt.splitlines() if "Same totals as 'Stats'" in x)
    assert "CHECK" in line and "OK" not in line and res["fields"]["check_ok"] and last(txt).startswith("RESULT: OK WITH WARNINGS")
