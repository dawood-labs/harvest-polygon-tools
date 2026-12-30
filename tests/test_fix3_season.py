"""Tool 3, the history of the season: a file saved over by a draft, a workbook whose sheets contradict each other, a workbook of
another season, field ids that changed. Every fault is tested beside the good cases that look like it. Synthetic data only."""
import os
import shutil
from pathlib import Path

import numpy as np
import openpyxl
import pyogrio
import pytest

import harvest_stats_excel as hs
from test_field_sheet import field_layer, field_table
from test_fix2_season import ask, flags
from test_fix_tool3_history import CRS, D4, ac, add_layer, last, periods, season, strip
from test_harvest_stats_excel import boundary, cli, crop_squares, harvest_classes, report, run, step_rule
from test_stats_report_date import D1, D2, D3, LV, lines, same_table

THREE = [step_rule(300), step_rule(700), step_rule(1100)]


def draft(lim, back=3):
    """The rule of a report with the last squares of its newest column not harvested yet: a draft of it."""
    return lambda x, y: 81 if x >= lim or x >= lim - 100 and y < back * 100 else 82


def sub(d, name="x"):
    (d / name).mkdir(exist_ok=True)
    return d / name


# ---------------------------------------------------------------- the file of an earlier report holds other numbers
@pytest.mark.parametrize("incremental", [False, True])
def test_a_draft_of_the_next_report_over_the_first_one(tmp_path, incremental):
    bp, crops = boundary(tmp_path / "b.gpkg"), crop_squares()
    r1 = report(tmp_path / "final.gpkg", crops, harvest_classes(crops, THREE[0]))
    _, _, o1 = run(tmp_path, bp, LV, r1, D1, "s1.xlsx")
    left = crops if not incremental else [g for g, c in zip(crops, harvest_classes(crops, THREE[0])) if c != 82]
    report(r1, left, harvest_classes(left, draft(700)))                                 # report 2 was first saved here
    r2 = report(tmp_path / "final2.gpkg", left, harvest_classes(left, THREE[1]))
    _, txt, o2 = run(tmp_path, bp, LV, r2, D2, "s2.xlsx", o1)
    w = lines(txt, "WARNING")
    assert not lines(txt, "FIXED") and len(w) == 1 and "final.gpkg was changed" in w[0] and "stored numbers are kept" in w[0], txt
    assert periods(o2) == ac(60, 80)
    left = crops if not incremental else [g for g, c in zip(crops, harvest_classes(crops, THREE[1])) if c != 82]
    r3 = report(tmp_path / "final3.gpkg", left, harvest_classes(left, THREE[2]))
    _, txt, o3 = run(tmp_path, bp, LV, r3, D3, "s3.xlsx", o2)
    assert not lines(txt, "FIXED") and len(lines(txt, "WARNING")) == 1 and periods(o3) == ac(60, 80, 80), txt


def test_a_file_whose_name_says_nothing_is_not_counted_again(tmp_path):
    """Half way between two reports the numbers tell nothing: the date in a name does (of the file, folder or layer)."""
    bp, crops = boundary(tmp_path / "b.gpkg"), crop_squares()
    cls = lambda lim: harvest_classes(crops, step_rule(lim))          # noqa: E731
    r2 = report(tmp_path / "second.gpkg", crops, cls(700))
    for name, sure in (("final.gpkg", False), (f"rep_{D1}.gpkg", True), (f"{D1}/final.gpkg", True), (f"rep_{D1}_{D2}.gpkg", False)):
        d = sub(tmp_path, "w" + name[:3] + str(len(name)))
        (d / name).parent.mkdir(exist_ok=True)
        r1 = report(d / name, crops, cls(300))
        _, _, o1 = run(d, bp, LV, r1, D1, "s1.xlsx")
        report(r1, crops[::-1], cls(300)[::-1])                              # saved again, nothing changed: not a word
        _, txt, o = run(d, bp, LV, r2, D2, "a.xlsx", o1)
        assert last(txt) == "RESULT: OK" and periods(o) == ac(60, 80), txt
        report(r1, crops, cls(400))
        _, txt, o = run(d, bp, LV, r2, D2, "b.xlsx", o1)
        if sure:
            assert len(lines(txt, "FIXED")) == 1 and not lines(txt, "WARNING") and periods(o) == ac(80, 60), (name, txt)
        else:
            w = lines(txt, "WARNING")
            assert not lines(txt, "FIXED") and len(w) == 1 and "does not say of which date it is" in w[0], (name, txt)
            assert "make the workbook of 05-01-2026 again" in w[0] and periods(o) == ac(60, 80)


def test_the_layer_name_can_say_the_date(tmp_path):
    bp, one = boundary(tmp_path / "b.gpkg"), tmp_path / "season.gpkg"
    for names, sure in ((("HM_" + D1, "HM_" + D2), True), (("HM1", "HM2"), False)):
        one.unlink(missing_ok=True)
        for n, lim in zip(names, (300, 700)):
            add_layer(one, n, step_rule(lim))
        _, _, o1 = run(tmp_path, bp, LV, one, D1, "s1.xlsx", report_layer=names[0])
        one.unlink()
        for n, lim in zip(names, (400, 700)):
            add_layer(one, n, step_rule(lim))
        _, txt, o = run(tmp_path, bp, LV, one, D2, "s2.xlsx", o1, report_layer=names[1])
        assert len(lines(txt, "FIXED")) == sure and len(lines(txt, "WARNING")) == (not sure), txt
        assert periods(o) == (ac(80, 60) if sure else ac(60, 80))


def test_a_draft_over_the_last_report_proves_no_harvest(tmp_path):
    """The file of report 1 now holds a draft with more harvest than this report: no line about land that 'went back'."""
    bp, crops = boundary(tmp_path / "b.gpkg"), crop_squares()
    for name in ("final.gpkg", f"rep_{D1}.gpkg"):
        r1 = report(tmp_path / name, crops, harvest_classes(crops, THREE[0]))
        _, _, o1 = run(tmp_path, bp, LV, r1, D1, "s1.xlsx")
        report(r1, crops, harvest_classes(crops, lambda x, y: 82 if x < 700 or x < 800 and y < 300 else 81))
        r2 = report(tmp_path / "second.gpkg", crops, harvest_classes(crops, THREE[1]))
        _, txt, o2 = run(tmp_path, bp, LV, r2, D2, "s2.xlsx", o1)
        assert len(lines(txt, "WARNING")) == 1 and "not harvested in this report" not in txt and periods(o2) == ac(60, 80), txt
    # the mirror: the real layer of report 1 still shows what went back, in the same row as new harvest
    report(r1, crops, harvest_classes(crops, THREE[0]))
    r2 = report(tmp_path / "second.gpkg", crops, [81 if i < 2 else c for i, c in enumerate(harvest_classes(crops, THREE[1]))])
    _, txt, _ = run(tmp_path, bp, LV, r2, D2, "s3.xlsx", o1)
    assert any("not harvested in this report" in x and "Run Tool 2 again" in x for x in lines(txt, "WARNING")), txt


# ---------------------------------------------------------------- which reports does a workbook without its hidden sheet have?
def cut(src, dst, sheet, text, drop=()):
    wb = openpyxl.load_workbook(src)
    ws = wb[sheet]
    ws.delete_cols(next(c.column for r in ws.iter_rows(max_row=12) for c in r if str(c.value) == text))
    for n in drop:
        del wb[n]
    wb.save(dst)
    return dst


@pytest.mark.parametrize("lang", [0, 1])
def test_a_deleted_column_is_seen_in_the_other_sheets(tmp_path, lang):
    bp, reps, outs = season(tmp_path, THREE, incremental=True, language=("en", "th")[lang])
    x = sub(tmp_path)
    want = shutil.copy(outs[2], x / "want")
    whole = strip(outs[1], tmp_path / "whole.xlsx")
    [o.unlink() for o in outs]
    t = lambda k, **kw: hs.TEXTS[k][lang].format(**kw)          # noqa: E731
    title, st = t("h_period", d="05-01-2026"), t("sheet_stats")
    others = [n for n in openpyxl.load_workbook(whole).sheetnames if n != st]
    assert len(others) == 3 and hs.visible_facts(whole)["dates"] == {D1, D2} and hs.visible_facts(whole)["checked"]
    for keep in others + [None]:                                             # each of the other sheets is enough to see it
        bad = cut(whole, tmp_path / "cut.xlsx", st, title, [n for n in others if n != keep])
        assert hs.visible_facts(bad).get("doubt") == ({D1, D2} if keep else None), keep
        code, txt = cli(flags(bp, reps[2], D3, bad, x / "o.xlsx"))
        assert code == 2 and not (x / "o.xlsx").exists() and "05-01-2026" in txt and "--earlier-reports-complete" in txt, txt
        assert ("do not name the same reports" if keep else "column titles do not name the report of 05-01-2026") in txt
    code, txt = cli(flags(bp, reps[2], D3, bad, x / "o.xlsx", "--earlier-reports-complete"))       # the user says it
    assert code == 0 and periods(x / "o.xlsx") == ac(60, 80, 80) if not lang else code == 0, txt
    away = reps[0].rename(tmp_path / "gone")
    code, txt = cli(flags(bp, reps[2], D3, cut(whole, bad, st, title), x / "p.xlsx", "--earlier-reports-complete"))
    assert code == 2 and "missing: 05-01-2026" in txt, txt
    away.rename(reps[0])
    # the mirror: nothing deleted, or only sheets that are not needed: counted again as before, without a WARNING
    wb = openpyxl.load_workbook(whole)
    for n in others:
        del wb[n]
    wb.save(tmp_path / "only.xlsx")
    for good in (whole, tmp_path / "only.xlsx"):
        _, txt, o = run(x, bp, LV, reps[2], D3, "o.xlsx", good)
        assert not lines(txt, "WARNING") and len(lines(txt, "FIXED")) == 1, txt
    if not lang:
        shutil.copy(want, x / "want.xlsx")
        same_table(o, x / "want.xlsx")


def test_a_layer_that_the_workbook_does_not_name(tmp_path):
    bp, reps, outs = season(tmp_path, THREE)
    crops, x = crop_squares(), sub(tmp_path)
    whole = strip(outs[1], tmp_path / "whole.xlsx")
    older = outs[0].rename(x / "keep")
    [o.unlink() for o in outs[1:]]
    more = report(tmp_path / "rep_2026-01-10.gpkg", crops, harvest_classes(crops, step_rule(500)))
    _, txt, o = run(x, bp, LV, reps[2], D3, "o.xlsx", whole)                       # three sheets agree: used, and said
    w = lines(txt, "WARNING")
    assert len(w) == 1 and "does not name the report of 10-01-2026" in w[0] and periods(o) == ac(60, 80, 80), txt
    more.unlink()
    # another workbook of the season holds a report that the titles do not name
    bad = cut(whole, tmp_path / "cut.xlsx", "Stats", "Crop Harvested on 05-01-2026", ["Dashboard", "Pivot", "Chart data"])
    reps[0].unlink()
    older.rename(tmp_path / "s1.xlsx")
    o.unlink()
    with pytest.raises(hs.UserError, match="missing: 05-01-2026"):
        run(x, bp, LV, reps[2], D3, "p.xlsx", bad)


# ---------------------------------------------------------------- the season of the previous workbook
@pytest.mark.parametrize("dates, now, what", [
    (["2025-11-20", "2025-12-20"], "2026-01-05", ""), (["2025-10-22"], "2026-02-19", ""),            # 120 days
    (["2025-10-22"], "2026-02-20", "maybe"), (["2025-11-01", "2025-12-01"], "2026-06-20", "maybe"),
    (["2025-02-20"], "2026-01-05", "sure"), (["2025-01-05", "2025-04-25"], "2025-12-10", "sure"),      # the same weeks of next year
    (["2025-01-05", "2025-04-25"], "2025-11-01", "maybe"), (["2025-05-01"], "2025-12-28", "sure"),
    ([f"2025-{m:02d}-15" for m in range(1, 13)], "2026-01-05", "")])                                # harvest all the year round
def test_only_the_dates_tell_the_season(dates, now, what):
    assert hs.season_break({"reports": [{"date": d} for d in dates]}, now) == what


@pytest.mark.parametrize("lim", [100, 1100, 1900])
def test_the_workbook_of_last_season_whatever_is_harvested(tmp_path, lim):
    bp, crops = boundary(tmp_path / "b.gpkg"), crop_squares()
    old = report(tmp_path / "a.gpkg", crops, harvest_classes(crops, step_rule(1800)))
    _, _, o = run(tmp_path, bp, LV, old, "2025-02-20", "last.xlsx")
    new = report(tmp_path / "c.gpkg", crops, harvest_classes(crops, step_rule(lim)))
    out = sub(tmp_path) / "o.xlsx"
    code, txt = cli(flags(bp, new, D1, o, out))
    assert code == 2 and not out.exists() and txt.count("ERROR: ") == 1 and "Traceback" not in txt and "RESULT: NOT OK" in txt
    assert "last.xlsx is of another season: its last report is of 20-02-2025, 319 days before" in txt and "Run Tool 2" not in txt
    for day, word in (("2025-08-20", "may be of another season"), ("2025-05-20", None)):                 # 181 and 89 days
        res, txt, _ = run(sub(tmp_path), bp, LV, new, day, f"{day}.xlsx", o)
        w = [x for x in lines(txt, "WARNING") if "season" in x]
        assert len(w) == bool(word) and (not word or word in w[0]), txt
        assert not word or "Run Tool 2 again" not in txt
    if lim == 1900:
        assert last(txt) == "RESULT: OK"


def test_the_right_workbook_is_named(tmp_path):
    bp, reps, outs = season(tmp_path, THREE)
    crops = crop_squares()
    old = report(tmp_path / "a.gpkg", crops, harvest_classes(crops, step_rule(1800)))
    _, _, o = run(sub(tmp_path), bp, LV, old, "2025-02-20", "last.xlsx")
    outs[2].unlink()
    with pytest.raises(hs.UserError, match=r"found: s2.xlsx, last report 15-01-2026"):
        run(tmp_path, bp, LV, reps[2], D3, "o.xlsx", o)
    for f in Path(os.environ["HARVEST_TOOLS_STATE_DIR"]).glob("*"):
        f.unlink()
    code, txt = ask([str(bp), "2", "region", "", "", str(reps[2]), D3, str(o), str(outs[1])] + [""] * 14)
    assert "last.xlsx is of another season" in txt and code == 0 and periods(tmp_path / f"rep_{D3}_stats.xlsx") == ac(60, 80, 80), txt


# ---------------------------------------------------------------- field ids that changed
def renamed(src, dst, names):
    raw = pyogrio.raw.read(str(src))
    cols = dict(zip([str(x) for x in raw[0]["fields"]], raw[3]))
    cols["field_id"] = np.array([names.get(v, v) for v in cols["field_id"]], dtype=object)
    pyogrio.raw.write(str(dst), geometry=raw[2], field_data=list(cols.values()), fields=list(cols), geometry_type="Polygon", crs=CRS)
    return dst


def field_totals(out):
    wb = openpyxl.load_workbook(out, data_only=True)
    got = []
    for name in ("Stats", "Field data"):
        rows = list(wb[name].iter_rows(values_only=True))
        head = next(r for r in rows if "Total Crop Area" in r or "Crop Area in Field" in r)
        i = next(i for i, h in enumerate(head) if h in ("Total Crop Area", "Crop Area in Field"))
        tot = next(r for r in reversed(rows) if r[0] == "Totals")
        got.append([round(x, 6) for x in tot[i:] if isinstance(x, (int, float))])
    return got


@pytest.mark.parametrize("names", [{"FA": "N1"}, {"FA": "N1", "FB": "N2"}])
def test_renamed_field_ids_and_the_totals(tmp_path, names):
    fp = field_layer(tmp_path / "f.gpkg")
    bp, reps, outs = season(tmp_path, THREE, fields=fp)
    f2, x = renamed(fp, tmp_path / "f2.gpkg", names), sub(tmp_path)
    _, _, want = run(x, bp, LV, reps[2], D3, "want.xlsx", outs[1], fields=fp)
    res, txt, o = run(x, bp, LV, reps[2], D3, "o.xlsx", outs[1], fields=f2)
    a, b = field_totals(o)
    assert a == b and any("not in the field survey layer any more" in w for w in lines(txt, "WARNING")), txt
    assert len(lines(txt, "FIXED")) == 1 and "no harvest is counted twice" in lines(txt, "FIXED")[0] and res["fields"]["check_ok"]
    old, new = field_table(want)[2], field_table(o)[2]
    for k in old:                                            # every field has the numbers and dates it has under the old id
        assert k in names or old[k] == new[k]
        assert k not in names or list(old[k])[1:] == list(new[names[k]])[1:]
    # the next report goes on without a second repair
    r4 = report(tmp_path / f"rep_{D4}.gpkg", crop_squares(), harvest_classes(crop_squares(), step_rule(1500)))
    _, txt, o4 = run(x, bp, LV, r4, D4, "o4.xlsx", o, fields=f2)
    a, b = field_totals(o4)
    assert a == b and not lines(txt, "FIXED"), txt
    # a report layer is not there: the numbers stay, and the WARNING says by how much they can be off
    reps[0].unlink()
    res, txt, o = run(x, bp, LV, reps[2], D3, "p.xlsx", outs[1], fields=f2)
    a, b = field_totals(o)
    w = [w for w in lines(txt, "WARNING") if "not in the field survey layer any more" in w]
    off = round(b[-4] - a[-4], 3)
    assert off > 0 and len(w) == 1 and f"can be up to {off:.3f} acres too high" in w[0] and "'Stats' is right" in w[0], (a, b, w)
    assert not lines(txt, "FIXED") and "Run Tool 2 again" not in txt and res["fields"]["check_ok"]


def test_changed_field_ids_that_cost_nothing(tmp_path):
    """An incremental season, an id without harvest, and ids only written another way: the totals are right, no FIXED line."""
    fp = field_layer(tmp_path / "f.gpkg")
    bp, reps, outs = season(tmp_path, THREE, fields=fp, incremental=True)
    x = sub(tmp_path)
    _, txt, o = run(x, bp, LV, reps[2], D3, "o.xlsx", outs[1], fields=renamed(fp, tmp_path / "f2.gpkg", {"FA": "N1"}))
    a, b = field_totals(o)
    assert a == b and not lines(txt, "FIXED") and "too high" not in txt, txt
    d = sub(tmp_path, "c")
    bp, reps, outs = season(d, THREE, fields=fp)
    _, txt, o = run(x, bp, LV, reps[2], D3, "q.xlsx", outs[1], fields=renamed(fp, tmp_path / "f3.gpkg", {"FA": "fa"}))
    a, b = field_totals(o)
    assert a == b and not lines(txt, "FIXED") and "any more" not in txt, txt
    quiet = next(k for k, v in field_table(outs[2])[2].items() if str(k).startswith("F") and "Not Harvested" in v)
    _, txt, o = run(x, bp, LV, reps[2], D3, "r.xlsx", outs[1], fields=renamed(fp, tmp_path / "f4.gpkg", {quiet: "N9"}))
    a, b = field_totals(o)
    assert a == b and not lines(txt, "FIXED") and "any more" in txt and "too high" not in txt, txt
    _, txt, _ = run(x, bp, LV, reps[2], D3, "s.xlsx", outs[1], fields=fp)
    assert last(txt) == "RESULT: OK"
