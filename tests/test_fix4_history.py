"""Tool 3: the layer of an earlier report was changed and its name does not say its date; the workbook of last season without its hidden
sheet. Every fault beside the good case that looks like it. Synthetic data only."""
import openpyxl
import pytest

import harvest_stats_excel as hs
from test_fix2_season import ask, flags
from test_fix_tool3_history import SQ, ac, crop_total, last, periods, season, strip
from test_harvest_stats_excel import B, boundary, cli, crop_squares, harvest_classes, report, run, step_rule
from test_stats_report_date import D1, D2, D3, LV, lines

THREE = [step_rule(300), step_rule(700), step_rule(1100)]
PLAIN = {D1: "HM1", D2: "HM2", D3: "HM3"}


class Names:
    def format(self, day):
        return PLAIN[day]


def more(lim, n, x0):
    """A rule with n more squares of the column at x0 harvested."""
    return lambda x, y: 82 if x < lim or x0 < x < x0 + 100 and y < n * 100 else 81


def back(lim, n):
    """A rule where n squares of the first column are not harvested any more."""
    return lambda x, y: 81 if x < 100 and y < n * 100 or x >= lim else 82


@pytest.mark.parametrize("incremental", [False, True])
@pytest.mark.parametrize("which", [0, 1])
def test_a_small_edit_is_counted_again(tmp_path, incremental, which):
    bp, reps, outs = season(tmp_path, THREE, incremental=incremental, names=Names())
    x = tmp_path / "x"
    x.mkdir()
    lim, d = (300, D1) if not which else (700, D2)
    crops = crop_squares() if not (which and incremental) else [
        g for g, c in zip(crop_squares(), harvest_classes(crop_squares(), THREE[0])) if c != 82]
    report(reps[which], crops, harvest_classes(crops, more(lim, 1, lim)))
    _, txt, o = run(x, bp, LV, reps[2], D3, "o.xlsx", outs[1])
    f = lines(txt, "FIXED")
    assert len(f) == 1 and f"HM{which + 1}.gpkg was changed" in f[0] and "counted again from the layer" in f[0], txt
    if not incremental:
        assert not lines(txt, "WARNING") and periods(o) == (ac(61, 79, 80) if not which else ac(60, 81, 79)) and crop_total(o) == 800.621
    # saved again without a change: not a word
    report(reps[which], crops[::-1], harvest_classes(crops[::-1], THREE[which]))
    _, txt, o = run(x, bp, LV, reps[2], D3, "p.xlsx", outs[1])
    assert last(txt) == "RESULT: OK" and periods(o) == ac(60, 80, 80), txt


def test_a_file_of_another_report_or_between_two(tmp_path):
    bp, reps, outs = season(tmp_path, THREE, names=Names())
    crops, x = crop_squares(), tmp_path / "x"
    x.mkdir()
    for rule, why in ((more(600, 15, 600), "nearer to the report of 15-01-2026"), (more(1000, 12, 1000), "nearer to this report"),
                      (step_rule(400), "between those of two reports"), (step_rule(200), "between those of two reports")):
        report(reps[0], crops, harvest_classes(crops, rule))
        _, txt, o = run(x, bp, LV, reps[2], D3, "o.xlsx", outs[1])
        w = lines(txt, "WARNING")
        assert not lines(txt, "FIXED") and len(w) == 1 and why in w[0] and "stored numbers are kept" in w[0], txt
        assert "make the workbook of 05-01-2026 again" in w[0] and periods(o) == ac(60, 80, 80)


@pytest.mark.parametrize("lim, trusted", [(700, True), (900, False), (1100, False)])
def test_the_earlier_harvest_always_counts_in_the_new_report(tmp_path, lim, trusted):
    """81 is drawn over land that was harvested before. Whatever the changed file of report 2 is now, it never takes harvest away."""
    bp, reps, outs = season(tmp_path, THREE, names=Names())
    crops, x = crop_squares(), tmp_path / "x"
    x.mkdir()
    over = report(tmp_path / "HM3.gpkg", crops + [B(0, 0, 300, 1000)], harvest_classes(crops, THREE[2]) + [81])
    _, _, want = run(x, bp, LV, over, D3, "want.xlsx", outs[1], report_kind="cumulative")
    assert periods(want) == ac(60, 80, 80)
    report(reps[1], crops, harvest_classes(crops, more(lim, 1, lim) if trusted else step_rule(lim)))
    _, txt, o = run(x, bp, LV, over, D3, "o.xlsx", outs[1], report_kind="cumulative")
    assert sum(periods(o)) == pytest.approx(220 * SQ, abs=0.002) and len(lines(txt, "FIXED")) == 1 + trusted, txt
    assert any("HM2.gpkg was changed" in w for w in lines(txt, "WARNING")) == (not trusted)


@pytest.mark.parametrize("edited", [False, True])
def test_harvest_that_went_back_is_still_seen(tmp_path, edited):
    bp, reps, outs = season(tmp_path, THREE, names=Names())
    crops, x = crop_squares(), tmp_path / "x"
    x.mkdir()
    if edited:
        report(reps[1], crops, harvest_classes(crops, more(700, 1, 700)))
    r = report(tmp_path / "HM3.gpkg", crops, harvest_classes(crops, back(1100, 4)))
    _, txt, _ = run(x, bp, LV, r, D3, "o.xlsx", outs[1])
    w = [w for w in lines(txt, "WARNING") if "harvested before are not harvested in this report" in w]
    assert len(w) == 1 and w[0].startswith(f"WARNING: {4 * SQ:.3f} acres") and len(lines(txt, "FIXED")) == edited, txt


@pytest.mark.parametrize("drawn, said", [(4, True), (0, False)])
def test_a_doubtful_file_says_only_what_the_stored_numbers_hold(tmp_path, drawn, said):
    """The file of report 2 is in doubt (10 columns): its harvest beyond the stored numbers is no earlier harvest."""
    bp, reps, outs = season(tmp_path, THREE, names=Names())
    crops, x = crop_squares(), tmp_path / "x"
    x.mkdir()
    less = lambda px, py: 81 if 600 < px < 700 and py > 1000 else 82 if px < 700 else 81          # noqa: E731
    # fewer squares than stored, between the reports: what it shows as harvested was harvested
    report(reps[1], crops, harvest_classes(crops, less if said else more(1100, 5, 1100)))
    r = report(tmp_path / "HM3.gpkg", crops, harvest_classes(crops, back(1100, drawn)))
    _, txt, _ = run(x, bp, LV, r, D3, "o.xlsx", outs[1])
    assert any("harvested before are not harvested" in w for w in lines(txt, "WARNING")) == said, txt


# ---------------------------------------------------------------- the workbook of last season, its hidden sheet is gone
def last_season(d, rule=step_rule(1800), day="2025-02-20", name="rep_{}.gpkg"):
    bp, crops = boundary(d / "b.gpkg"), crop_squares()
    old = report(d / name.format(day), crops, harvest_classes(crops, rule))
    _, _, o = run(d, bp, LV, old, day, "w.xlsx")
    return bp, crops, strip(o, d / "merged.xlsx"), o


def keep_only(src, dst, *sheets):
    wb = openpyxl.load_workbook(src)
    for n in wb.sheetnames:
        if n not in sheets:
            del wb[n]
    wb.save(dst)
    return dst


@pytest.mark.parametrize("lim", [100, 1900])
@pytest.mark.parametrize("complete", [[], ["--earlier-reports-complete"]])
def test_last_season_without_the_hidden_sheet(tmp_path, lim, complete):
    bp, crops, merged, o = last_season(tmp_path)
    o.unlink()
    new = report(tmp_path / f"rep_{D1}.gpkg", crops, harvest_classes(crops, step_rule(lim)))
    out = tmp_path / "o.xlsx"
    for prev in (merged, keep_only(merged, tmp_path / "stats.xlsx", "Stats"), keep_only(merged, tmp_path / "dash.xlsx", "Dashboard"),
                 tmp_path / "deleted_2025-02-20.xlsx"):
        code, txt = cli(flags(bp, new, D1, prev, out, *complete))
        assert code == 2 and not out.exists() and not lines(txt, "FIXED") and "Traceback" not in txt, txt
        assert "is of another season: its last report is of 20-02-2025, 319 days before" in txt or prev.name == "dash.xlsx", txt
    code, txt = ask([str(bp), "2", "region", "", "", str(new), D1, str(merged)] + [""] * 14)
    assert "is of another season" in txt and not lines(txt, "FIXED") and code == 0, txt


def test_a_season_that_goes_on_or_may_be_another_one(tmp_path):
    """The mirrors: 100 days is one season, 181 days is only a WARNING, and last season's layer beside a good workbook is no stop."""
    bp, crops, merged, o = last_season(tmp_path, day="2025-07-08")
    o.unlink()
    x = tmp_path / "x"
    x.mkdir()
    for day, word in (("2025-10-16", None), ("2026-01-05", "may be of another season")):
        new = report(tmp_path / f"rep_{day}.gpkg", crops, harvest_classes(crops, step_rule(1900)))
        _, txt, got = run(x, bp, LV, new, day, f"{day}.xlsx", merged)
        w = [w for w in lines(txt, "WARNING") if "season" in w]
        assert len(lines(txt, "FIXED")) == 1 and len(w) == bool(word) and (not word or word in w[0]), txt
        new.unlink()
        got.unlink()
    d = tmp_path / "good"
    d.mkdir()
    bp, reps, outs = season(d, THREE)
    report(d / "rep_2025-02-20.gpkg", crops, harvest_classes(crops, step_rule(1800)))
    prev = strip(outs[1], d / "merged.xlsx")
    [p.unlink() for p in outs]
    _, txt, got = run(x, bp, LV, reps[2], D3, "o.xlsx", prev)
    assert periods(got) == ac(60, 80, 80) and len(lines(txt, "FIXED")) == 1 and not lines(txt, "WARNING"), txt


def test_two_seasons_in_one_sheet_take_the_last_date(tmp_path):
    bp, crops, merged, _ = last_season(tmp_path)
    assert hs.visible_facts(merged)["shown"] == {"2025-02-20"}
    wb = openpyxl.load_workbook(merged)
    ws = wb.copy_worksheet(wb["Stats"])
    for r in ws.iter_rows(max_row=6):
        for c in r:
            if isinstance(c.value, str) and "20-02-2025" in c.value:
                c.value = c.value.replace("20-02-2025", "05-01-2026")
    wb.save(tmp_path / "two.xlsx")
    assert hs.visible_facts(tmp_path / "two.xlsx")["shown"] == {"2025-02-20", D1}
    new = report(tmp_path / f"rep_{D2}.gpkg", crops, harvest_classes(crops, step_rule(400)))
    code, txt = cli(flags(bp, new, D2, tmp_path / "two.xlsx", tmp_path / "x.xlsx"))
    assert "is of another season: its last report" not in txt and code == 2, txt
