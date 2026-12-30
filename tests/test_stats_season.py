"""Tool 3 against faults of the season: the previous workbook, the earlier layers, less harvest than before, unit and
projection. Synthetic data only."""
import os
import shutil
from pathlib import Path

import openpyxl
import pytest
import shapely

import harvest_stats_excel as hs
import test_field_sheet as tf
from test_harvest_stats_excel import ACRE, B, ask, boundary, cli, crop_squares, harvest_classes, report, run, step_rule
from test_stats_report_date import D1, D2, D3, LV, body, formulas_hold, lines, same_table

LIM = (400, 900, 1500)
SHEETS = ["Dashboard", "Stats", "Pivot", "Chart data", hs.DATA_SHEET]


@pytest.fixture
def season(tmp_path):
    """Three cumulative reports and the three good workbooks (s1, s2, s3)."""
    bp, crops, out, prev = boundary(tmp_path / "b.gpkg"), crop_squares(), [], None
    rps = [report(tmp_path / f"rep_{d}.gpkg", crops, harvest_classes(crops, step_rule(x))) for d, x in zip((D1, D2, D3), LIM)]
    for k, d in enumerate((D1, D2, D3)):
        res, txt, prev = run(tmp_path, bp, LV, rps[k], d, f"s{k + 1}.xlsx", prev)
        assert txt.splitlines()[-1] == "RESULT: OK" and not lines(txt, "FIXED")
        out.append(prev)
    return bp, crops, rps, out


def later(path):
    """The file was saved some time after the workbook was made."""
    t = path.stat().st_mtime + 60
    os.utime(path, (t, t))
    return path


def strip(src, dst):
    """A copy of a workbook without its hidden sheet, as after a merge by hand."""
    wb = openpyxl.load_workbook(src)
    del wb[hs.DATA_SHEET]
    wb.save(dst)
    return dst


@pytest.mark.parametrize("how", ["deleted", "merged"])
def test_history_is_made_again_from_the_earlier_layers(tmp_path, season, how):
    bp, crops, rps, (s1, s2, s3) = season
    want = shutil.copy(s3, tmp_path / "want.xls_")
    lost = tmp_path / f"stats_{D2}.xlsx"
    if how == "merged":
        strip(s2, lost)
    for s in (s1, s2, s3):
        s.unlink()
    (tmp_path / "x").mkdir()
    if how == "deleted":                                  # nothing says which reports the season has: one could be missing
        with pytest.raises(hs.UserError, match="not every earlier report layer may be there. Found: 05-01-2026, 15-01-2026"):
            run(tmp_path / "x", bp, LV, rps[2], D3, "s3.xlsx", lost)
        return
    res, txt, got = run(tmp_path / "x", bp, LV, rps[2], D3, "s3.xlsx", lost)
    f = lines(txt, "FIXED")
    assert any("has no history that can be read" in x and "2 earlier report layers" in x and rps[0].name in x for x in f), txt
    os.rename(want, tmp_path / "want.xlsx")
    same_table(got, tmp_path / "want.xlsx")
    formulas_hold(got)
    # a layer that is needed is gone: no guess
    rps[0].unlink()
    with pytest.raises(hs.UserError, match="not every earlier report layer"):
        run(tmp_path / "x", bp, LV, rps[2], D3, "s4.xlsx", lost)


@pytest.mark.parametrize("how", ["deleted", "merged", "unreadable", "changed"])
def test_another_workbook_is_named_and_never_used(tmp_path, season, how):
    bp, _, rps, (s1, s2, s3) = season
    lost = tmp_path / f"merged_{D2}.xlsx"
    if how == "merged":
        strip(s2, lost)
    elif how == "unreadable":
        lost.write_bytes(b"not a workbook")
    elif how == "changed":
        wb = openpyxl.load_workbook(s2)
        ws = wb[hs.DATA_SHEET]
        ws.cell(row=ws.max_row, column=5).value = "1.0"
        wb.save(lost)
    want = shutil.copy(s3, tmp_path / "want.xls_")
    s3.unlink()
    (tmp_path / "x").mkdir()
    _, txt, got = run(tmp_path / "x", bp, LV, rps[2], D3, "a.xlsx", lost)                  # all layers are there: counted again
    assert any("2 earlier report layers" in x for x in lines(txt, "FIXED")) and "s2.xlsx" not in " ".join(lines(txt, "FIXED"))
    same_table(got, Path(want).rename(tmp_path / "x" / "want.xlsx"))
    rps[0].rename(tmp_path / "x" / "away.gpkg_")                                          # one layer is gone: stop
    code, txt = cli(["--boundary", str(bp), "--levels", "region,block", "--report", str(rps[2]), "--date", D3, "--previous",
                     str(lost), "--utm", "31N", "--out", str(tmp_path / "x" / "b.xlsx")])
    assert code == 2 and "RESULT: NOT OK" in txt and "Probably the right one: s2.xlsx (last report 15-01-2026)" in txt, txt
    assert not (tmp_path / "x" / "b.xlsx").exists()


def test_question_mode_offers_the_named_workbook(tmp_path, season, monkeypatch):
    bp, _, rps, (s1, s2, s3) = season
    s3.unlink()
    rps[0].unlink()
    for f in Path(os.environ["HARVEST_TOOLS_STATE_DIR"]).glob("*"):
        f.unlink()
    lost = strip(s2, tmp_path / "merged.xlsx")
    left = [str(bp), "2", "region", "", "", str(rps[2]), D3, str(lost), "", "", "", "", "", "", ""]
    code, txt = ask(left + [""] * 6)
    assert code == 0 and "Probably the right one: s2.xlsx" in txt and f"[{s2}]" in txt.split("Probably the right one")[1], txt
    meta = hs.read_previous_all(tmp_path / f"rep_{D3}_stats.xlsx")[0]
    assert [r["date"] for r in meta["reports"]] == [D1, D2, D3]


def test_incremental_history_made_again(tmp_path):
    bp = boundary(tmp_path / "b.gpkg")
    crops = crop_squares()
    rps, left = [], list(range(len(crops)))
    for k, (d, lim) in enumerate(zip((D1, D2, D3), LIM)):
        cls = harvest_classes([crops[i] for i in left], step_rule(lim))
        rps.append(report(tmp_path / f"rep_{d}.gpkg", [crops[i] for i in left], cls))
        left = [i for i, c in zip(left, cls) if c == 81]
    prev = None
    for k, d in enumerate((D1, D2, D3)):
        _, _, prev = run(tmp_path, bp, LV, rps[k], d, f"s{k}.xlsx", prev)
    (tmp_path / "x").mkdir()
    keep = tmp_path / "x" / "want.txt"
    shutil.copy(prev, keep)
    lost = strip(tmp_path / "s1.xlsx", tmp_path / f"stats_{D2}.xlsx")
    for k in range(3):
        (tmp_path / f"s{k}.xlsx").unlink()
    _, txt, got = run(tmp_path / "x", bp, LV, rps[2], D3, "s3.xlsx", lost)
    keep = keep.rename(tmp_path / "x" / "want.xlsx")
    same_table(got, keep)


def test_an_earlier_layer_edited_later(tmp_path, season):
    bp, crops, rps, (s1, s2, s3) = season
    later(report(rps[1], crops, harvest_classes(crops, step_rule(1100))))
    (tmp_path / "w").mkdir()
    _, _, w2 = run(tmp_path / "w", bp, LV, rps[1], D2, "w2.xlsx", s1)
    _, _, w3 = run(tmp_path / "w", bp, LV, rps[2], D3, "w3.xlsx", w2)
    (tmp_path / "x").mkdir()
    _, txt, got = run(tmp_path / "x", bp, LV, rps[2], D3, "s3.xlsx", s2)
    f = lines(txt, "FIXED")
    assert len(f) == 1 and f"rep_{D2}.gpkg was changed after the workbook of 15-01-2026" in f[0] and "harvested" in f[0]
    same_table(got, w3)
    # saved again without a change: nothing to say
    later(report(rps[1], crops, harvest_classes(crops, step_rule(LIM[1]))))
    _, txt, got = run(tmp_path / "x", bp, LV, rps[2], D3, "s3.xlsx", s2)
    assert not lines(txt, "FIXED") and not lines(txt, "WARNING")
    same_table(got, s3)
    # quite another area: not taken
    later(report(rps[1], crops[:200], harvest_classes(crops[:200], step_rule(LIM[1]))))
    _, txt, got = run(tmp_path / "x", bp, LV, rps[2], D3, "s3.xlsx", s2)
    assert any("may be another report; the stored numbers are kept" in x for x in lines(txt, "WARNING")), txt
    same_table(got, s3)


def test_less_harvest_than_before_is_kept_and_listed(tmp_path, season):
    bp, crops, rps, (s1, s2, _) = season
    r = report(tmp_path / "back.gpkg", crops, harvest_classes(crops, step_rule(600)))
    (tmp_path / "x").mkdir()
    res, txt, got = run(tmp_path / "x", bp, LV, r, D3, "s3.xlsx", s2)
    head, rows = body(got)
    before = body(s2)[1]
    p, t = head.index("Crop Harvested on 25-01-2026"), head.index("Total Harvested Crop (25-01-2026)")
    t0 = body(s2)[0].index("Total Harvested Crop (15-01-2026)")
    assert all(x[p] == 0 for x in rows) and all(abs(x[t] - y[t0]) < 1e-9 for x, y in zip(rows, before))
    w = [x for x in lines(txt, "WARNING") if "less harvest than before" in x]
    assert len(w) == 1 and "Harvested stays harvested" in w[0] and "Block 1" in w[0]
    assert res["kept_rows"]["Stats"] == w[0].count(" / ") == len([x for x in rows[:-1] if x[t] and x[1]])
    formulas_hold(got)
    assert any("harvested before are not harvested in this report" in x and "Run Tool 2 again" in x
               for x in lines(txt, "WARNING")), txt
    assert openpyxl.load_workbook(got).sheetnames == SHEETS                     # no sheet and no text about it inside
    assert "less harvest" not in " ".join(str(c.value) for row in openpyxl.load_workbook(got, data_only=True)[
        "Dashboard"].iter_rows() for c in row if c.value)
    # the next report, with more harvest: only the real gain is shown
    _, txt, o4 = run(tmp_path / "x", bp, LV, rps[2], "2026-02-05", "s4.xlsx", got)
    h4, r4 = body(o4)
    total = lambda path, rows_, h, d: rows_[-1][h.index(f"Total Harvested Crop ({d})")]      # noqa: E731
    gain = total(o4, r4, h4, "05-02-2026") - before[-1][t0]
    assert abs(r4[-1][h4.index("Crop Harvested on 05-02-2026")] - gain) < 1e-9 and \
        openpyxl.load_workbook(o4).sheetnames == SHEETS


def test_crop_total_and_harvest_above_crop(tmp_path, season):
    bp, crops, rps, (_, s2, _) = season
    gone = harvest_classes(crops, lambda x, y: 82 if x < 700 and y > 1000 else 81)
    keep = [g for g, c in zip(crops, gone) if c == 81]
    assert len(keep) < len(crops)
    r = report(tmp_path / "less.gpkg", keep, harvest_classes(keep, step_rule(1500)))
    (tmp_path / "x").mkdir()
    code, txt = cli(["--boundary", str(bp), "--levels", "region,block", "--report", str(r), "--date", D3, "--previous", str(s2),
                     "--utm", "31N", "--out", str(tmp_path / "x" / "o.xlsx"), "--report-kind", "cumulative"])
    assert code == 0 and txt.splitlines()[-1].startswith("RESULT: OK WITH WARNINGS")
    assert any("more harvest than crop" in x and "North / Block 1" in x for x in lines(txt, "WARNING")), txt


def test_the_last_layer_tells_the_kind(tmp_path, season):
    bp, crops, rps, (s1, _, _) = season
    grown = [g.buffer(4, join_style="mitre") for g in crops]                       # every unit has another area
    r = report(tmp_path / "grown.gpkg", grown, harvest_classes(grown, step_rule(900)))
    (tmp_path / "x").mkdir()
    res, txt, _ = run(tmp_path / "x", bp, LV, r, D2, "s.xlsx", s1)
    assert "NOTE: the areas do not tell the kind of this report, but 100 % of the land harvested before lies in it" in txt
    rps[0].rename(tmp_path / "elsewhere.gp")
    with pytest.raises(hs.UserError, match=r"rows? fits? neither \(.*acres off"):
        run(tmp_path / "x", bp, LV, r, D2, "s.xlsx", s1)


def test_missing_land_under_cloud_is_named(tmp_path):
    bp, crops = boundary(tmp_path / "b.gpkg"), crop_squares()
    cls = harvest_classes(crops, step_rule(500, lambda x, y: 232 if y > 1500 and x > 500 else None))
    r1 = report(tmp_path / "r1.gpkg", crops, cls)
    _, _, o1 = run(tmp_path, bp, LV, r1, D1, "s1.xlsx")
    left = [g for g, c in zip(crops, cls) if c == 81]
    r2 = report(tmp_path / "r2.gpkg", left, harvest_classes(left, step_rule(900)))
    r1.unlink()
    res, txt, _ = run(tmp_path, bp, LV, r2, D2, "s2.xlsx", o1)
    assert any("the land under that cloud is missing in the L1 of Tool 2" in x for x in lines(txt, "WARNING"))
    assert res["total_changed"] and any("the whole crop area changed (gap" in x for x in lines(txt, "WARNING"))
    area = lambda v: f"{v:.3f} acres"                                                    # noqa: E731
    k, now = ("a",), {("a",): 50.0}
    why = hs.unsure_why(now, {k: 100.0}, {k: 20.0}, {k: {D1: {"81": 50.0, "82": 20.0, "232": 30.0}}}, D1, area)
    assert "fits neither (a 30.000 acres off)" in why and "under that cloud is missing" in why


def test_the_unit_of_the_run_is_kept_by_converting(tmp_path, season):
    bp, _, rps, (s1, _, _) = season
    (tmp_path / "x").mkdir()
    _, _, a = run(tmp_path / "x", bp, LV, rps[0], D1, "a.xlsx", unit="rai")
    _, _, want = run(tmp_path / "x", bp, LV, rps[1], D2, "want.xlsx", a, unit="rai")
    _, txt, got = run(tmp_path / "x", bp, LV, rps[1], D2, "got.xlsx", s1, unit="rai")
    f = lines(txt, "FIXED")
    assert len(f) == 1 and "is in acres, this run in rai" in f[0] and " acres = " in f[0]
    same_table(got, want)


def test_the_projection_of_the_season_is_kept(tmp_path, season):
    bp, _, rps, (_, s2, s3) = season
    (tmp_path / "x").mkdir()
    for utm in ("EPSG:32632", "EPSG:3857"):
        _, txt, got = run(tmp_path / "x", bp, LV, rps[2], D3, "s3.xlsx", s2, utm=utm)
        assert len(lines(txt, "FIXED")) == 1 and "the season uses" in lines(txt, "FIXED")[0]
        same_table(got, s3)


def test_a_forgotten_previous_workbook_is_named(tmp_path, season):
    bp, _, rps, (s1, s2, s3) = season
    (tmp_path / "x").mkdir()
    s3.unlink()
    _, txt, _ = run(tmp_path / "x", bp, LV, rps[2], D3, "s.xlsx")
    w = lines(txt, "WARNING")
    assert len(w) == 1 and "no previous workbook was given" in w[0] and "--previous s2.xlsx" in w[0]
    assert len(hs.read_previous_all(tmp_path / "x" / "s.xlsx")[0]["reports"]) == 1             # told only, never used by itself
    assert not lines(run(tmp_path / "x", bp, LV, rps[2], D3, "s.xlsx", first_report=True)[1], "WARNING")


def test_swapped_previous_workbooks(tmp_path):
    bp, fp = boundary(tmp_path / "b.gpkg"), tf.field_layer(tmp_path / "f.gpkg")
    crops = crop_squares()
    r1 = report(tmp_path / "r1.gpkg", crops, harvest_classes(crops, step_rule(400)))
    r2 = report(tmp_path / "r2.gpkg", crops, harvest_classes(crops, step_rule(900)))
    _, _, unit = run(tmp_path, bp, LV, r1, D1, "unit.xlsx")
    _, _, field = run(tmp_path, fp, ["field_id"], r1, D1, "field.xlsx")
    (tmp_path / "x").mkdir()
    _, _, want = run(tmp_path / "x", bp, LV, r2, D2, "want.xlsx", unit)
    _, txt, got = run(tmp_path / "x", bp, LV, r2, D2, "got.xlsx", field)
    assert any("field.xlsx holds other rows" in x and "unit.xlsx next to it is used" in x for x in lines(txt, "FIXED")), txt
    same_table(got, want)
    # the twin comes from another version of the report: used, but said as a warning with the gap
    field.unlink()
    other = report(tmp_path / "r1b.gpkg", crops[:-9], harvest_classes(crops[:-9], step_rule(400)))
    _, _, field = run(tmp_path, fp, ["field_id"], other, D1, "field.xlsx")
    _, txt, _ = run(tmp_path / "x", bp, LV, r2, D2, "got.xlsx", field)
    assert any("different versions of the report" in x and f"{9 * 8100 / ACRE:.3f} acres" in x for x in lines(txt, "WARNING")), txt


def test_two_workbooks_of_one_date_from_two_files(tmp_path, season):
    bp, crops, rps, (s1, _, _) = season
    r = report(tmp_path / "v2.gpkg", crops, harvest_classes(crops, step_rule(500)))
    _, txt, _ = run(tmp_path, bp, ["region"], r, D1, "other.xlsx")
    assert any("s1.xlsx in the same folder is of the same date but was made from another file" in x
               for x in lines(txt, "WARNING")), txt
    (tmp_path / "other.xlsx").unlink()
    copy = report(tmp_path / "copy.gpkg", crops, harvest_classes(crops, step_rule(LIM[0])))    # the same areas: silent
    assert not lines(run(tmp_path, bp, ["region"], copy, D1, "other.xlsx")[1], "WARNING")


# the block at the end counts every warning printed above it
def test_the_warnings_block_is_complete(tmp_path):
    bp, crops = boundary(tmp_path / "b.gpkg"), crop_squares()
    x0, y0 = B(0, 0, 1, 1).bounds[:2]                                         # a shape that must be repaired
    bow = shapely.Polygon([(x0 + x, y0 + y) for x, y in ((3000, 0), (3200, 200), (3200, 0), (3000, 200))])
    polys = crops + [bow]
    r = report(tmp_path / "r.gpkg", polys, harvest_classes(polys, step_rule(700)))
    code, txt = cli(["--boundary", str(bp), "--levels", "region", "--report", str(r), "--date", D1, "--utm", "31N"])
    said = lines(txt, "WARNING")
    block = txt[txt.index("\nWarnings\n"):].split()
    assert code == 0 and any("repair changed the area" in x for x in said)          # printed by the shared part
    assert block[1] == str(len(said)) and txt.splitlines()[-1].startswith(
        f"RESULT: OK WITH WARNINGS: read the {hs.pc.plural(len(said), 'WARNING line')} above")
    warns = []
    tap = hs.WarningTap(open(os.devnull, "w"), warns)
    print("WARNING: a repair of the shared part", file=tap)
    print("  WARNING: inside a line is no warning line of its own", file=tap)
    assert "a repair of the shared part" in warns


def test_thai_workbook_with_kept_harvest(tmp_path, season):
    bp, crops, rps, (_, s2, _) = season
    r = report(tmp_path / "back.gpkg", crops, harvest_classes(crops, step_rule(600)))
    (tmp_path / "x").mkdir()
    _, _, got = run(tmp_path / "x", bp, LV, r, D3, "th.xlsx", s2, language="th")
    assert openpyxl.load_workbook(got).sheetnames == [
        hs.TEXTS[k][1] for k in ("sheet_dashboard", "sheet_stats", "sheet_pivot", "sheet_chart")] + [hs.DATA_SHEET]
    formulas_hold(got)


# question mode: the workbook beside the report is offered; another unit or projection is taken
def test_question_mode_offers_the_previous_workbook(tmp_path, season):
    bp, _, rps, (s1, s2, s3) = season
    s3.unlink()
    for f in Path(os.environ["HARVEST_TOOLS_STATE_DIR"]).glob("*"):                      # no memory of an earlier run
        f.unlink()
    left = [str(bp), "2", "region", "", "", str(rps[2]), D3, "", "", "EPSG:32632", "rai", "", "", "", ""]
    code, txt = ask(left + [""] * 4)
    assert code == 0, txt
    assert "Found next to the report: s2.xlsx (last report 15-01-2026)" in txt
    assert "The season uses" in txt and "will be converted to rai" in txt and "converted (crop" in txt
    meta = hs.read_previous_all(tmp_path / f"rep_{D3}_stats.xlsx")[0]
    assert [r["date"] for r in meta["reports"]] == [D1, D2, D3] and meta["unit"] == "rai" and meta["crs"] == "EPSG:32631"
