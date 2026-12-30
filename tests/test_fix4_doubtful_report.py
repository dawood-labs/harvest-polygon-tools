"""Tool 3: the file of the last earlier report may be another report by now. The harvest that went back is still seen, from the last
earlier report that is sure, and what only rests on the doubtful file is said to. Synthetic data only."""
import numpy as np
import pytest

import harvest_stats_excel as hs
from test_fix4_history import PLAIN, THREE, Names, back, more
from test_fix_tool3_history import SQ, ac, last, periods, season
from test_harvest_stats_excel import B, crop_squares, harvest_classes, report, run, step_rule
from test_stats_report_date import D2, D3, LV, lines, same_table

WENT = "harvested before are not harvested in this report"
MAYBE = "shows as harvested still stand in this report"


def go(d, bp, rule, prev, extra=(), **kw):
    (d / "x").mkdir(exist_ok=True)
    (d / "s3.xlsx").unlink(missing_ok=True)
    crops = crop_squares()
    r = report(d / "HM3.gpkg", crops + list(extra), harvest_classes(crops, rule) + [81] * len(extra))
    _, txt, o = run(d / "x", bp, LV, r, D3, "o.xlsx", prev, **kw)
    return txt, o, lines(txt, "WARNING")


@pytest.mark.parametrize("squares", [4, 20])
@pytest.mark.parametrize("now", [step_rule(900), more(1100, 0, 0), lambda x, y: 82, more(1000, 12, 1000)])
def test_harvest_that_went_back_beside_a_doubtful_file(tmp_path, squares, now):
    """Squares of the first column were harvested in both earlier reports and stand again. The file of report 2 is another one now."""
    bp, reps, outs = season(tmp_path, THREE, names=Names())
    txt, good, w = go(tmp_path, bp, back(1100, squares), outs[1])
    text = f"{squares * SQ:.3f} acres {WENT}"
    assert len(w) == 1 and text in w[0], txt
    crops = crop_squares()
    report(reps[1], crops, harvest_classes(crops, now))
    txt, o, w = go(tmp_path, bp, back(1100, squares), outs[1])
    assert sum(text in x for x in w) == 1 and sum("HM2.gpkg was changed" in x for x in w) == 1 and not lines(txt, "FIXED"), txt
    same_table(o, good)


def test_harvest_that_only_the_doubtful_file_shows(tmp_path):
    """Land that report 2 alone had harvested stands again: neither silent nor said as sure."""
    bp, reps, outs = season(tmp_path, THREE, names=Names())
    crops = crop_squares()
    report(reps[1], crops, harvest_classes(crops, step_rule(900)))
    rule = lambda x, y: 81 if 500 < x < 600 and y < 400 or x >= 1100 else 82          # noqa: E731
    txt, _, w = go(tmp_path, bp, rule, outs[1])
    n = [x for x in lines(txt, "NOTE") if MAYBE in x]
    assert len(w) == 1 and "HM2.gpkg was changed" in w[0] and len(n) == 1 and f"{4 * SQ:.3f} acres that HM2.gpkg" in n[0], txt
    both = lambda x, y: 81 if x < 100 and y < 200 else rule(x, y)          # noqa: E731
    txt, _, w = go(tmp_path, bp, both, outs[1])
    assert any(f"{2 * SQ:.3f} acres {WENT}" in x for x in w) and f"{4 * SQ:.3f} acres that HM2.gpkg {MAYBE}" in txt, txt
    # the mirrors: nothing went back, and a file that is only saved again
    txt, _, w = go(tmp_path, bp, THREE[2], outs[1])
    assert len(w) == 1 and "HM2.gpkg was changed" in w[0] and MAYBE not in txt, txt
    report(reps[1], crops[::-1], harvest_classes(crops[::-1], THREE[1]))
    txt, _, w = go(tmp_path, bp, both, outs[1])
    assert len(w) == 1 and f"{6 * SQ:.3f} acres {WENT}" in w[0], txt
    txt, _, w = go(tmp_path, bp, THREE[2], outs[1])
    assert last(txt) == "RESULT: OK", txt


@pytest.mark.parametrize("lim", [900, 100, 2000])
def test_overlaps_that_rest_on_the_doubtful_file_are_said(tmp_path, lim):
    """81 is drawn over 10 columns, 7 of them harvested before by the stored numbers, 3 by the report that is sure."""
    bp, reps, outs = season(tmp_path, THREE, names=Names())
    over = [B(0, 0, 1000, 2000)]
    crops = crop_squares()
    _, want, w = go(tmp_path, bp, THREE[2], outs[1], over, report_kind="cumulative")
    assert not any("drawn as harvested" in x for x in w)
    report(reps[1], crops, harvest_classes(crops, step_rule(lim)))
    txt, o, w = go(tmp_path, bp, THREE[2], outs[1], over, report_kind="cumulative")
    kept = 20 * max(3, min(10, round(lim / 100)))                          # the harvest of report 1 never gets lost
    said = [x for x in w if "drawn as harvested (82) and as another class" in x]
    assert len(said) == 1 and "HM2.gpkg" in said[0] and f"{200 * SQ:.3f} acres" in said[0] and f"{kept * SQ:.3f} acres stay harvested" in said[0], txt
    f = [x for x in lines(txt, "FIXED") if "overlap each other" in x]
    assert len(f) == 1 and f"but {kept * SQ:.3f} acres harvested in the report before stay 82" in f[0], txt
    assert sum(periods(o)) >= ac(140)[0] - 0.01
    if lim == 900:                                                         # (without overlaps: not a word about them)
        txt, _, w = go(tmp_path, bp, THREE[2], outs[1])
        assert len(w) == 1, txt


def test_both_earlier_files_are_in_doubt(tmp_path):
    """No earlier report is sure: only what the stored numbers cover is said as harvest that went back."""
    bp, reps, outs = season(tmp_path, THREE, names=Names())
    crops = crop_squares()
    for r, lim in zip(reps, (1500, 1600)):
        report(r, crops, harvest_classes(crops, step_rule(lim)))
    txt, _, w = go(tmp_path, bp, back(1100, 4), outs[1])
    assert not lines(txt, "FIXED") and len(w) == 2 and MAYBE in txt, txt
    assert "Traceback" not in txt and PLAIN[D2] == "HM2"


def test_the_harvest_of_two_reports_together():
    a, b = hs.EarlierHarvest("a.gpkg", "p", None), hs.EarlierHarvest("b.gpkg", "p", None)
    a._geoms, b._geoms = np.array([B(0, 0, 100, 100), B(100, 0, 200, 100)]), np.array([B(50, 0, 250, 100), B(400, 0, 500, 100)])
    a._read = b._read = True
    both = a.with_land_of(b)
    assert sorted(round(g.area) for g in both.geoms()) == [5000, 10000, 10000, 10000] and len(a.geoms()) == 2
    a._geoms = None
    assert a.with_land_of(b) is b
    a._geoms, b._geoms = b._geoms, None
    assert a.with_land_of(b) is a
