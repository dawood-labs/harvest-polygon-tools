"""Tool 3: a previous workbook that was merged by hand or holds the rows of the other kind, with the layers of the earlier reports at
hand; and harvest that went back when the last earlier layer is gone. Synthetic data only."""
import os
import re
import shutil

import openpyxl
import pytest

import harvest_stats_excel as hs
from test_harvest_stats_excel import B, ask, boundary, cli, crop_squares, harvest_classes, report, run, step_rule, write
from test_stats_report_date import D1, D2, D3, LV, formulas_hold, lines, same_table

SURVEY = [B(i * 400, j * 400, (i + 1) * 400, (j + 1) * 400) for i in range(5) for j in range(5)]
PID = ["plot_id"]


def layers(d, names, limits=(400, 900)):
    crops = crop_squares()
    return [report(d / n, crops, harvest_classes(crops, step_rule(x))) for n, x in zip(names, limits)]


@pytest.fixture
def two(tmp_path):
    """Two reports with file names of two kinds, the workbooks of both kinds for the first one, apart from the layers."""
    d, w = tmp_path / "in", tmp_path / "books"
    d.mkdir(), w.mkdir()
    bp = boundary(tmp_path / "b.gpkg")
    fp = write(tmp_path / "f.gpkg", SURVEY, {"plot_id": [f"P{i:02d}" for i in range(25)]})
    r1, r2 = layers(d, (f"First delivery {D1}.gpkg", "HM2_final.gpkg"))
    kw = dict(fields=fp, field_id="plot_id")
    _, _, unit = run(w, bp, LV, r1, D1, "unit.xlsx")
    _, _, field = run(w, fp, PID, r1, D1, "field.xlsx", **kw)
    good = tmp_path / "good"
    good.mkdir()
    _, _, unit2 = run(good, bp, LV, r2, D2, "unit2.xlsx", unit)
    _, _, field2 = run(good, fp, PID, r2, D2, "field2.xlsx", field, **kw)
    return {"dir": d, "b": bp, "f": fp, "r1": r1, "r2": r2, "unit": unit, "field": field, "unit2": unit2, "field2": field2, "kw": kw}


def merged(src, dst, other=None):
    """The visible sheets of a workbook (and those of another one) without the hidden sheet; with `other` the hidden sheet stays."""
    wb = openpyxl.load_workbook(src)
    if other is None:
        del wb[hs.DATA_SHEET]
    else:
        for ws in openpyxl.load_workbook(other, data_only=True):
            if ws.sheet_state == "visible":
                new = wb.create_sheet(ws.title + " (2)")
                for row in ws.iter_rows():
                    for c in row:
                        if c.value is not None:
                            new.cell(c.row, c.column, c.value)
    wb.save(dst)
    return dst


def apart(tmp_path, src):
    """The workbook alone in a folder: the right one is not beside it."""
    p = tmp_path / "alone"
    p.mkdir(exist_ok=True)
    return shutil.copy(src, p / src.name)


def test_a_layer_with_another_kind_of_name_is_taken_when_it_is_proven(tmp_path, two):
    alone = merged(two["unit"], tmp_path / "in" / "merged.xlsx")
    _, txt, got = run(tmp_path, two["b"], LV, two["r2"], D2, "o.xlsx", alone)
    f = lines(txt, "FIXED")
    assert len(f) == 1 and "counted again from 1 earlier report layer" in f[0] and two["r1"].name in f[0], txt
    assert not lines(txt, "WARNING")
    same_table(got, two["unit2"])
    formulas_hold(got)


@pytest.mark.parametrize("how", ["other land", "other classes", "two of them", "no date", "gone"])
def test_a_layer_that_proves_nothing_is_not_taken(tmp_path, two, how):
    alone, r1 = merged(two["unit"], tmp_path / "in" / "merged.xlsx"), two["r1"]
    crops = crop_squares()
    if how == "other land":                              # the same area in all, a good part of it elsewhere
        moved = [B(5000 + 100 * k, 0, 5090 + 100 * k, 90) for k in range(60)]
        report(r1, crops[:-60] + moved, harvest_classes(crops, step_rule(400)))
    elif how == "other classes":
        report(r1, crops, harvest_classes(crops, step_rule(400, lambda x, y: 7 if y > 1500 else None)))
    elif how == "two of them":
        report(r1.with_name(f"draft of {D1}.gpkg"), crops, harvest_classes(crops, step_rule(300)))
    elif how == "no date":
        r1.rename(r1.with_name("First delivery.gpkg"))
    else:
        r1.unlink()
    a = ["--boundary", str(two["b"]), "--levels", "region,block", "--report", str(two["r2"]), "--date", D2, "--utm", "31N",
         "--previous", str(alone), "--out", str(tmp_path / "o.xlsx")]
    code, txt = cli(a)
    assert code == 2 and "Traceback" not in txt and not (tmp_path / "o.xlsx").exists()
    assert "missing: 05-01-2026" in txt and "the class field 'predicted'" in txt and str(two["r2"].parent) in txt, txt
    if how in ("other land", "other classes", "two of them"):
        assert "has this date in its name, but it holds other classes" in txt or "2 different layers have the date 05-01-2026" in txt, txt
    # what the message says works
    name = re.search(r": (HM2_final_2026-01-05\.gpkg)\.", txt)
    assert name, txt
    report(two["r2"].with_name(name.group(1)), crops, harvest_classes(crops, step_rule(400)))
    code, txt = cli(a)
    assert code == 0 and txt.strip().splitlines()[-1] == "RESULT: OK (1 problem fixed)", txt
    same_table(tmp_path / "o.xlsx", two["unit2"])


@pytest.mark.parametrize("name", ["HM2_2026-01-15.shp", "Report 15-01-2026 final.gpkg", "20260115.gpkg", "HM2.shp"])
def test_the_name_in_the_message_is_one_the_tool_finds(name):
    got = hs.layer_file_name("/x/" + name, D1)
    assert hs.name_skeleton(got) == hs.name_skeleton(name)
    assert [d.isoformat() for d in hs.dates_in_name(got)] == [D1]


@pytest.mark.parametrize("kind", ["unit", "field"])
def test_a_workbook_of_the_other_kind_is_counted_again(tmp_path, two, kind):
    """The right workbook is not there, the earlier layer is."""
    wrong = apart(tmp_path, two["field" if kind == "unit" else "unit"])
    place, lv, kw = (two["b"], LV, {}) if kind == "unit" else (two["f"], PID, two["kw"])
    _, txt, got = run(tmp_path, place, lv, two["r2"], D2, "o.xlsx", wrong, **kw)
    f = lines(txt, "FIXED")
    assert len(f) == 1 and "holds only the history of other rows" in f[0] and two["r1"].name in f[0] and "merged" not in f[0], txt
    assert txt.splitlines()[-1] == "RESULT: OK (1 problem fixed)", txt
    if kind == "unit":
        same_table(got, two["unit2"])
    a, b = hs.read_previous_all(got), hs.read_previous_all(two[kind + "2"])
    assert a[1].keys() == b[1].keys()
    for k in a[1]:
        for d in (D1, D2):
            assert a[1][k][d] == pytest.approx(b[1][k][d])
    if kind == "field":
        assert a[3].keys() == b[3].keys() and all(a[3][k][D1] == pytest.approx(b[3][k][D1]) for k in a[3])
    else:
        assert a[3] is None and hs.FIELD_SHEET not in openpyxl.load_workbook(got).sheetnames      # (not the sheet of the other kind)
    formulas_hold(got)


def test_a_workbook_of_the_other_kind_without_the_layer_stops(tmp_path, two):
    wrong = apart(tmp_path, two["field"])
    two["r1"].unlink()
    with pytest.raises(hs.UserError, match=r"field-level data \(plot_id\).*may be swapped.*missing: 05-01-2026.*HM2_final_2026-01-05"):
        run(tmp_path, two["b"], LV, two["r2"], D2, "o.xlsx", wrong)
    # wrong level names of one kind are no such case
    with pytest.raises(hs.UserError, match="The levels must stay the same") as e:
        run(tmp_path, two["b"], LV[::-1], two["r2"], D2, "o.xlsx", two["unit"])
    assert "swapped" not in str(e.value) and "counted again" not in str(e.value)


def test_a_merged_workbook_with_the_hidden_sheet_of_the_other_kind(tmp_path, two):
    (tmp_path / "alone").mkdir()
    both = merged(two["field"], tmp_path / "alone" / "both.xlsx", two["unit"])
    _, txt, got = run(tmp_path, two["b"], LV, two["r2"], D2, "o.xlsx", both)
    f = lines(txt, "FIXED")
    assert len(f) == 1 and "was merged by hand and holds only the history of other rows (plot_id)" in f[0], txt
    same_table(got, two["unit2"])
    two["r1"].unlink()
    with pytest.raises(hs.UserError, match="was merged by hand: of the two histories only the one of the other rows") as e:
        run(tmp_path, two["b"], LV, two["r2"], D2, "p.xlsx", both)
    assert "swapped" not in str(e.value)


def test_the_layer_and_the_other_workbook_of_two_versions(tmp_path, two):
    """The layer was saved again after the workbook of the other kind: it is used, and the gap is said."""
    wrong = apart(tmp_path, two["field"])
    crops = crop_squares()
    report(two["r1"], crops, harvest_classes(crops, step_rule(500)))
    _, txt, _ = run(tmp_path, two["b"], LV, two["r2"], D2, "o.xlsx", wrong)
    w = lines(txt, "WARNING")
    assert len(w) == 1 and "different versions of the report" in w[0] and "of the report of 05-01-2026" in w[0], txt


def test_question_mode_counts_the_other_kind_again(tmp_path, two):
    wrong = apart(tmp_path, two["field"])
    for f in (tmp_path / "state").glob("*"):
        f.unlink()
    code, txt = ask([str(two["b"]), "2", "region", "", "", str(two["r2"]), D2, str(wrong)] + [""] * 14)
    assert "holds only the history of other rows (plot_id)" in txt and code == 0, txt
    out = next(two["r2"].parent.glob("*_stats.xlsx"))
    assert [r["date"] for r in hs.read_previous_all(out)[0]["reports"]] == [D1, D2]


@pytest.mark.parametrize("back", [False, True])
def test_harvest_that_went_back_is_seen_with_an_older_layer(tmp_path, back):
    """The layer of the last report is gone; the one before it still proves what was harvested."""
    bp, crops = boundary(tmp_path / "b.gpkg"), crop_squares()
    r = layers(tmp_path, [f"r_{d}.gpkg" for d in (D1, D2)])
    r3 = report(tmp_path / f"r_{D3}.gpkg", crops, harvest_classes(crops, step_rule(1500, lambda x, y: 81 if back and x < 100 else None)))
    _, _, a = run(tmp_path, bp, LV, r[0], D1, "a.xlsx")
    _, _, b = run(tmp_path, bp, LV, r[1], D2, "b.xlsx", a)
    os.unlink(r[1])
    _, txt, _ = run(tmp_path, bp, LV, r3, D3, "c.xlsx", b)
    w = lines(txt, "WARNING")
    acres = sum(1 for g in crops if g.centroid.x - 500000 < 100) * 8100 / 4046.8564224
    assert (len(w) == 1 and f"{acres:.3f} acres harvested before are not harvested in this report" in w[0]) if back else not w, txt
    assert any("was not found any more" in x for x in lines(txt, "NOTE"))


@pytest.mark.parametrize("name, stops", [("HM2_01-10-2026.gpkg", False), ("HM2.gpkg", True), ("HM2_2026-10-01.gpkg", True)])
def test_a_date_in_a_name_that_can_be_read_two_ways(tmp_path, name, stops):
    """1 October lies in another season, 10 January does not: a WARNING with both readings, no stop. A date that is sure stops."""
    bp, crops = boundary(tmp_path / "b.gpkg"), crop_squares()
    r1 = report(tmp_path / "HM1.gpkg", crops, harvest_classes(crops, step_rule(400)))
    r2 = report(tmp_path / name, crops, harvest_classes(crops, step_rule(900)))
    _, _, a = run(tmp_path, bp, LV, r1, "2025-12-28", "a.xlsx")
    if stops:
        with pytest.raises(hs.UserError, match="is of another season"):
            run(tmp_path, bp, LV, r2, "2026-10-01", "b.xlsx", a)
        return
    _, txt, _ = run(tmp_path, bp, LV, r2, "2026-10-01", "b.xlsx", a)
    w = lines(txt, "WARNING")
    assert len(w) == 1 and all(x in w[0] for x in ("1 October 2026", "10 January 2026", "another season")), txt
