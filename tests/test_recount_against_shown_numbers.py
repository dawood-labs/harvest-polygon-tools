"""Tool 3: the history of a workbook without its hidden sheet is counted again from the earlier layers; the harvest that its visible
sheets still show is compared with it. Also unit names with a raised digit. Synthetic data only."""
import re

import openpyxl
import pytest

import harvest_stats_excel as hs
import preprocess_classified as pc
from test_fix_tool3_history import SQ, ac, last, periods, season, strip
from test_harvest_stats_excel import B, boundary, crop_squares, harvest_classes, report, run, step_rule, write
from test_stats_report_date import D1, D2, D3, LV, body, lines

RULES = [step_rule(400), step_rule(900), step_rule(1300)]          # 80, 180, 260 squares
RAI = pc.ACRE_M2 / 1600


def said(txt):
    return [w for w in lines(txt, "WARNING") if "were made from different versions of the report of" in w]


def values_only(src, dst, change=lambda title, row, col, v, head: v):
    """The visible sheets as numbers, without the hidden ones: merged by hand."""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for ws in openpyxl.load_workbook(src, data_only=True):
        if ws.sheet_state != "visible":
            continue
        new, head = wb.create_sheet(ws.title), {}
        for row in ws.iter_rows():
            if any(c.value in hs.TEXTS["h_total"] for c in row):
                head = {c.column: str(c.value) for c in row}
            for c in row:
                v = change(ws.title, c.row, c.column, c.value, head.get(c.column, ""))
                if v is not None:
                    new.cell(c.row, c.column, v).number_format = c.number_format
    wb.save(dst)
    return dst


def save_again(path, lim, crops=None, extra=None):
    crops = crops or crop_squares()
    return report(path, crops, harvest_classes(crops, step_rule(lim, extra)))


def again(d, bp, rp, day, prev, levels=LV, **kw):
    x = d / "out"
    x.mkdir(exist_ok=True)
    _, txt, o = run(x, bp, levels, rp, day, "o.xlsx", prev, **kw)
    assert any("has no history that can be read -> the history was counted again" in f for f in lines(txt, "FIXED")), txt
    return txt, o


@pytest.mark.parametrize("make", [strip, values_only])              # formulas that were never calculated / numbers
def test_a_layer_of_another_version_is_said(tmp_path, make):
    bp, reps, outs = season(tmp_path, RULES[:2])
    prev = make(outs[0], tmp_path / "merged.xlsx")
    outs[0].unlink(), outs[1].unlink()
    txt, o = again(tmp_path, bp, reps[1], D2, prev)                              # the same version: not a word
    assert not lines(txt, "WARNING") and last(txt).startswith("RESULT: OK (") and periods(o) == ac(80, 100), txt
    save_again(reps[0], 600)
    txt, o = again(tmp_path, bp, reps[1], D2, prev)
    w = said(txt)
    assert len(w) == 1 and reps[0].name in w[0] and "05-01-2026" in w[0] and "The layer is used" in w[0], txt
    assert f"harvested {80 * SQ:.3f} acres in the workbook, {120 * SQ:.3f} acres in the layer" in w[0], txt
    assert f"({40 * SQ:.3f} acres apart" in w[0] and last(txt).startswith("RESULT: OK WITH WARNINGS"), txt
    assert periods(o) == ac(120, 60)


@pytest.mark.parametrize("incremental", [False, True])
@pytest.mark.parametrize("which", [None, 0, 1])
def test_only_the_layer_that_differs_is_named(tmp_path, incremental, which):
    bp, reps, outs = season(tmp_path, RULES, incremental=incremental)
    prev = values_only(outs[1], tmp_path / "merged.xlsx")
    [o.unlink() for o in outs]
    if which == 0:                                       # (one square less: the reports still fit each other)
        save_again(reps[0], 400, extra=lambda x, y: 81 if x < 100 and y < 100 else None)
    elif which == 1:
        crops = [g for g in crop_squares() if not incremental or g.bounds[0] >= B(400, 0, 401, 1).bounds[0]]
        save_again(reps[1], 800, crops)
    txt, _ = again(tmp_path, bp, reps[2], D3, prev, report_kind="incremental" if incremental else "cumulative")
    w = said(txt)
    assert len(w) == (which is not None) and all(reps[which].name in x for x in w), txt


@pytest.mark.parametrize("unit, language", [("rai", "en"), ("acre", "th"), ("ha", "th"), ("rai", "th")])
def test_other_units_and_the_thai_workbook(tmp_path, unit, language):
    bp, reps, outs = season(tmp_path, RULES[:2], unit=unit, language=language)
    prev = values_only(outs[0], tmp_path / "merged.xlsx")
    outs[0].unlink(), outs[1].unlink()
    txt, _ = again(tmp_path, bp, reps[1], D2, prev)
    assert not lines(txt, "WARNING"), txt
    save_again(reps[0], 600)
    txt, _ = again(tmp_path, bp, reps[1], D2, prev)
    u = pc.get_unit(unit)
    f = pc.ACRE_M2 / u.m2
    a, b = (pc.area_text(n * SQ * f, u) for n in (80, 120))
    assert len(said(txt)) == 1 and f"harvested {a} {u.text} in the workbook, {b} {u.text} in the layer" in said(txt)[0], txt
    # the run in another unit than the workbook: the shown number is converted
    save_again(reps[0], 400)
    txt, _ = again(tmp_path, bp, reps[1], D2, prev, unit="ha" if unit != "ha" else "acre")
    assert not said(txt), txt


def test_cloud_is_no_harvest(tmp_path):
    cloud = lambda x, y: 232 if x > 1500 and y < 500 else None          # noqa: E731
    bp, reps, outs = season(tmp_path, [step_rule(400, cloud), RULES[1]])
    prev = values_only(outs[0], tmp_path / "merged.xlsx")
    outs[0].unlink(), outs[1].unlink()
    txt, _ = again(tmp_path, bp, reps[1], D2, prev)
    assert not said(txt), txt
    save_again(reps[0], 600, extra=cloud)
    txt, _ = again(tmp_path, bp, reps[1], D2, prev)
    assert len(said(txt)) == 1 and f"harvested {80 * SQ:.3f} acres in the workbook, {120 * SQ:.3f} acres" in said(txt)[0], txt


# ---------------------------------------------------------------- harvest that went back in a row: the tables keep it
def went_back(kind):
    """The rules of three reports; in the second one a row holds less harvest than in the first (80 squares)."""
    back = {"cloud": lambda x, y: 232 if x < 300 and y < 1000 else None,             # cloud over old harvest
            "cell": lambda x, y: 81 if x < 100 and y < 100 else None,                # one square is remaining again
            "unit": lambda x, y: 232 if x < 900 and y < 1000 else None}[kind]        # a whole unit without its harvest
    return [RULES[0], step_rule(900, back), RULES[2]], back


def plots(path):
    return write(path, [B(i * 200, j * 200, (i + 1) * 200, (j + 1) * 200) for i in range(10) for j in range(10)],
                 {"plot_id": [f"P{i}{j}" for i in range(10) for j in range(10)]})


def back_season(d, kind, field_rows):
    """(boundary layer, its levels, reports, the shown periods, the second workbook merged by hand)."""
    rules, back = went_back(kind)
    crops = crop_squares()
    bp, lv = (plots(d / "plots.gpkg"), ["plot_id"]) if field_rows else (boundary(d / "b.gpkg"), LV)
    reps, o = [report(d / f"rep_{x}.gpkg", crops, harvest_classes(crops, r)) for x, r in zip((D1, D2, D3), rules)], None
    for i, x in enumerate((D1, D2)):
        old, (_, _, o) = o, run(d, bp, lv, reps[i], x, f"s{i}.xlsx", o)
        old and old.unlink()
    prev, shown_now = values_only(o, d / "merged.xlsx"), periods(o)
    o.unlink()
    return bp, lv, reps, shown_now, prev, back


@pytest.mark.parametrize("kind, field_rows, second", [("cloud", True, 100), ("cell", True, 100), ("unit", True, 50), ("unit", False, 50),
                                                      ("cell", False, 99)])
def test_harvest_that_went_back_is_no_other_version(tmp_path, kind, field_rows, second):
    bp, lv, reps, before, prev, _ = back_season(tmp_path, kind, field_rows)
    txt, o = again(tmp_path, bp, reps[2], D3, prev, lv)
    assert not lines(txt, "WARNING") and last(txt) == "RESULT: OK (1 problem fixed)", txt
    assert before == ac(80, second) == periods(o)[:2]


@pytest.mark.parametrize("field_rows", [False, True])
def test_another_version_of_the_first_report_and_a_row_that_went_back(tmp_path, field_rows):
    """Only the report that differs is named, also when the tables keep harvest in the report after it."""
    bp, lv, reps, _, prev, _ = back_season(tmp_path, "unit", field_rows)
    for lim, n in ((300, 60), (600, 120)):
        save_again(reps[0], lim)
        txt, o = again(tmp_path, bp, reps[2], D3, prev, lv)
        w = said(txt)
        assert len(w) == 1 and reps[0].name in w[0] and last(txt).startswith("RESULT: OK WITH WARNINGS"), txt
        assert f"({abs(80 - n) * SQ:.3f} acres apart in one class; harvested {80 * SQ:.3f} acres in the workbook, " \
               f"{n * SQ:.3f} acres in the layer)" in w[0] and periods(o)[0] == ac(n)[0], txt


def test_another_version_of_the_report_with_the_row_that_went_back(tmp_path):
    bp, lv, reps, before, prev, back = back_season(tmp_path, "unit", False)
    save_again(reps[1], 1100, extra=back)
    txt, o = again(tmp_path, bp, reps[2], D3, prev, lv)
    w = said(txt)
    assert before == ac(80, 50) and periods(o)[:2] == ac(80, 80)            # (the unit keeps its 40; 100 + 20 in the others)
    assert len(w) == 1 and reps[1].name in w[0] and f"harvested {50 * SQ:.3f} acres in that period in the workbook, " \
                                                    f"{80 * SQ:.3f} acres in the layer" in w[0], txt
    save_again(reps[0], 300)                                                             # both reports: both are named
    txt, o = again(tmp_path, bp, reps[2], D3, prev, lv)
    w = said(txt)
    assert len(w) == 2 and reps[0].name in w[0] and reps[1].name in w[1], txt
    assert f"harvested {80 * SQ:.3f} acres in the workbook, {60 * SQ:.3f} acres in the layer" in w[0], txt
    assert f"harvested {50 * SQ:.3f} acres in that period in the workbook, {80 * SQ:.3f} acres in the layer" in w[1], txt


def test_a_workbook_with_other_rows(tmp_path):
    """The rows of plots keep more harvest than those of units: no other version, as long as the land that went back explains it."""
    fp, _, reps, before, prev, back = back_season(tmp_path, "cloud", True)
    bp = boundary(tmp_path / "b.gpkg")
    txt, o = again(tmp_path, bp, reps[2], D3, prev)
    assert not said(txt) and before == ac(80, 100) and periods(o)[:2] == ac(80, 70), txt
    save_again(reps[1], 600, extra=back)                          # 90 + the 30 that went back: less than the 180 of the workbook
    txt, _ = again(tmp_path, bp, reps[2], D3, prev)
    assert len(said(txt)) == 1 and reps[1].name in said(txt)[0], txt
    save_again(reps[1], 900, extra=back)
    save_again(reps[0], 300)
    txt, _ = again(tmp_path, bp, reps[2], D3, prev)
    assert len(said(txt)) == 1 and reps[0].name in said(txt)[0], txt


@pytest.mark.parametrize("off, warned", [(0.0049, False), (0.02, True)])
def test_rounding_of_many_rows_is_no_difference(tmp_path, off, warned):
    """100 rows, each off by less than half of the last shown decimal: together more than the plain tolerance."""
    fp = write(tmp_path / "f.gpkg", [B(i * 200, j * 200, (i + 1) * 200, (j + 1) * 200) for i in range(10) for j in range(10)],
               {"name": [f"Unit {k}" for k in range(100)]})
    crops = crop_squares()
    r1, r2 = (report(tmp_path / f"rep_{d}.gpkg", crops, harvest_classes(crops, r)) for d, r in zip((D1, D2), RULES))
    _, _, o = run(tmp_path, fp, ["name"], r1, D1, "w.xlsx")
    n = 100 * off
    assert n > max(hs.TOTAL_TOL_ABS, hs.CHECK_TOL_REL * 400 * SQ)

    def change(title, row, col, v, head):
        if title != "Stats" or not head.startswith("Crop Harvested on") or not isinstance(v, (int, float)):
            return v
        return v + (n if row == 103 else off)                                    # (titles in row 2, 100 rows, totals)
    prev = values_only(o, tmp_path / "merged.xlsx", change)
    assert body(prev)[1][-1][0] == "Totals" and body(prev)[1][-1][2] == pytest.approx(80 * SQ + n, abs=1e-6)
    o.unlink()
    txt, _ = again(tmp_path, fp, r2, D2, prev, levels=["name"])
    assert len(said(txt)) == warned, txt


@pytest.mark.parametrize("how", ["number", "text", "row"])
def test_no_number_no_line(tmp_path, how):
    bp, reps, outs = season(tmp_path, RULES[:2])

    def change(title, row, col, v, head):
        if title != "Stats":
            return v
        if how == "row":
            return None if row == 7 else v                                       # (the totals row)
        return v if not isinstance(v, (int, float)) or not head.startswith("Crop Harvested on") else None if how == "number" else "n/a"
    prev = values_only(outs[0], tmp_path / "merged.xlsx", change)
    outs[0].unlink(), outs[1].unlink()
    save_again(reps[0], 600)
    txt, o = again(tmp_path, bp, reps[1], D2, prev)
    assert not lines(txt, "WARNING") and last(txt).startswith("RESULT: OK (") and periods(o) == ac(120, 60), txt


def test_a_file_that_is_no_workbook_shows_nothing(tmp_path):
    p = tmp_path / "x.xlsx"
    p.write_bytes(b"no workbook")
    assert hs.shown_harvest(p) == [] == hs.shown_harvest(tmp_path / "gone.xlsx")


# ---------------------------------------------------------------- unit names with a raised digit
def test_a_raised_digit_in_a_unit_name(tmp_path):
    names = ["Area 10", "Area 1\u00b2", "Area 2", "Area 1"]
    bp = write(tmp_path / "b.gpkg", [B(0, k * 500, 2000, (k + 1) * 500) for k in range(4)], {"name": names})
    crops = crop_squares()
    r = report(tmp_path / f"rep_{D1}.gpkg", crops, harvest_classes(crops, RULES[0]))
    _, txt, o = run(tmp_path, bp, ["name"], r, D1, "o.xlsx")
    assert last(txt) == "RESULT: OK" and [x[0] for x in body(o)[1]] == ["Area 1", "Area 1\u00b2", "Area 2", "Area 10", "Totals"], txt


def test_plain_names_keep_their_order():
    before = lambda v: tuple((0, int(p)) if p.isdigit() else (1, p) for p in re.split(r"(\d+)", v.casefold()) if p)   # noqa: E731
    names = ["Block 10", "Block 2", "block 1", "2", "10", "A", "A1B12", "A1B2", "007", "\u0e40\u0e02\u0e15 \u0e51\u0e50",
             "\u0e40\u0e02\u0e15 \u0e52", "", "Unit-3"]
    assert sorted(names, key=hs.natural_key) == sorted(names, key=before)


def test_the_hidden_sheet_and_the_visible_one_say_it_once(tmp_path):
    """The hidden sheet holds the rows of the fields, the visible sheets also those of the boundary: one line for the date."""
    bp, reps, outs = season(tmp_path, RULES[:2])
    fp = write(tmp_path / "f.gpkg", [B(i * 400, 0, (i + 1) * 400, 2000) for i in range(5)], {"plot_id": [f"P{i}" for i in range(5)]})
    _, _, field = run(tmp_path, fp, ["plot_id"], reps[0], D1, "field.xlsx")
    wb, visible = openpyxl.load_workbook(field), openpyxl.load_workbook(outs[0], data_only=True)["Stats"]
    ws = wb.create_sheet("Stats (2)")
    for row in visible.iter_rows():
        for c in row:
            ws.cell(c.row, c.column, c.value)
    (tmp_path / "alone").mkdir()
    prev = tmp_path / "alone" / "both.xlsx"
    wb.save(prev)
    [o.unlink() for o in (*outs, field)]
    for lim, n in ((400, 0), (600, 1)):
        save_again(reps[0], lim)
        _, txt, _ = run(tmp_path / "alone", bp, LV, reps[1], D2, "o.xlsx", prev)
        assert any("holds only the history of other rows" in f for f in lines(txt, "FIXED")) and len(said(txt)) == n, txt
