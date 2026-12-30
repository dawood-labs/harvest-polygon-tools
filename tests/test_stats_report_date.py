"""Tool 3 against faults of the report and its date: every fault is put into a good made-up report and the result is
compared with the workbook of the good one. Synthetic data only."""
import datetime as dt

import numpy as np
import pytest
import shapely

import formula_eval as fe
import harvest_stats_excel as hs
import test_harvest_stats_excel as th
from test_harvest_stats_excel import ACRE, B, boundary, cli, crop_squares, harvest_classes, quiet, report, run, step_rule, write

LV = ["region", "block"]
D1, D2, D3 = "2026-01-05", "2026-01-15", "2026-01-25"


def lines(txt, word):
    return [x for x in txt.splitlines() if x.startswith(word + ": ")]


def body(out):
    head, rows, _ = th.stats_table(out)
    return head, rows


def same_table(a, b, tol=1e-6):
    (ha, ra), (hb, rb) = body(a), body(b)
    assert ha == hb and len(ra) == len(rb)
    for x, y in zip(ra, rb):
        assert x[:2] == y[:2]
        assert all((p in (None, "") and q in (None, "")) or abs(p - q) <= tol for p, q in zip(x[2:], y[2:])), (x, y)


def formulas_hold(out):
    """Every formula of the workbook gives the number the tool computed and saved with it."""
    got, saved = fe.evaluate_workbook(out), fe.cached_values(out)
    n = 0
    for sheet, cells in got.items():
        for c, v in cells.items():
            assert fe.same(v, saved[sheet][c]), (sheet, c, v, saved[sheet][c])
            n += 1
    assert n
    return n


@pytest.fixture
def base(tmp_path):
    bp, crops = boundary(tmp_path / "b.gpkg"), crop_squares()
    cls = harvest_classes(crops, step_rule(700, lambda x, y: 232 if y > 1900 else None))
    good = report(tmp_path / "good.gpkg", crops, cls)
    _, txt, out = run(tmp_path, bp, LV, good, D1, "good.xlsx")
    assert not lines(txt, "FIXED") and not lines(txt, "WARNING") and txt.splitlines()[-1] == "RESULT: OK"
    return bp, crops, cls, out


def test_classes_written_as_words(tmp_path, base):
    bp, crops, cls, good = base
    words = {82: "Harvested", 81: "remaining CANE", 232: " Cloud"}
    for field in ("predicted", "Class_Name"):
        r = write(tmp_path / f"w_{field}.gpkg", crops, {field: [words[c] for c in cls]})
        (tmp_path / field).mkdir()
        _, txt, out = run(tmp_path / field, bp, LV, r, D1, "w.xlsx")
        same_table(out, good)
        fixed = lines(txt, "FIXED")
        assert any("classes as words" in x and "Harvested = 82" in x and "acres" in x for x in fixed), txt
        assert (field != "predicted") == any("its field 'Class_Name' is used" in x for x in fixed)


def test_polygons_without_a_class_are_remaining_cane(tmp_path, base):
    bp, crops, cls, good = base
    null = [None if c == 81 and k % 5 == 0 else str(c) for k, c in enumerate(cls)]
    n = null.count(None)
    r = write(tmp_path / "null.gpkg", crops, {"predicted": null})
    (tmp_path / "x").mkdir()
    _, txt, out = run(tmp_path / "x", bp, LV, r, D1, "n.xlsx")
    same_table(out, good)
    w = lines(txt, "WARNING")
    assert len(w) == 1 and f"{n} polygons / {n * 8100 / ACRE:.3f} acres of the report have no class" in w[0]
    assert "remaining cane" in w[0]


def test_an_unknown_class_keeps_its_own_column(tmp_path, base):
    bp, crops, cls, _ = base
    r = report(tmp_path / "u.gpkg", crops, [7 if k < 4 else c for k, c in enumerate(cls)])
    (tmp_path / "x").mkdir()
    _, txt, out = run(tmp_path / "x", bp, LV, r, D1, "u.xlsx")
    w = [x for x in lines(txt, "WARNING") if "class 7" in x]
    assert len(w) == 1 and f"{4 * 8100 / ACRE:.3f} acres" in w[0] and "7 on 05-01-2026" in body(out)[0]
    _, txt, _ = run(tmp_path / "x", bp, LV, r, D1, "u.xlsx", class_names={"7": "Bare"})
    assert not [x for x in lines(txt, "WARNING") if "class 7" in x]                 # a name says that it is meant


def test_copies_of_one_class_are_counted_once(tmp_path, base):
    bp, crops, cls, good = base
    r = report(tmp_path / "c.gpkg", crops + crops[:9], cls + cls[:9])
    (tmp_path / "x").mkdir()
    _, txt, out = run(tmp_path / "x", bp, LV, r, D1, "c.xlsx")
    same_table(out, good)
    assert len(lines(txt, "FIXED")) == 1 and f"{9 * 8100 / ACRE:.3f} acres" in lines(txt, "FIXED")[0]


def test_overlaps_are_counted_once_and_remaining_wins(tmp_path):
    bp = boundary(tmp_path / "b.gpkg")
    a, b, thin = B(0, 0, 400, 400), B(300, 0, 700, 400), B(0, 399.5, 400, 800)           # 100 m and 0.5 m of overlap
    for first in (0, 1):                                                                 # the order does not matter
        polys, cls = [a, b, thin], [81, 82, 82]
        k = [0, 1, 2] if first == 0 else [2, 1, 0]
        r = report(tmp_path / "o.gpkg", [polys[i] for i in k], [cls[i] for i in k])
        res, txt, out = run(tmp_path, bp, LV, r, D1, "o.xlsx")
        whole = shapely.union_all(polys).area / ACRE
        assert abs(res["file_total"] - whole) < 1e-6 and abs(res["totals"]["total"] - whole) < 1e-6
        assert abs(res["totals"]["remaining"] - a.area / ACRE) < 1e-6
        f = lines(txt, "FIXED")
        assert len(f) == 1 and "overlap" in f[0] and "(3 pairs" in f[0] and "remaining cane (81) before harvested" in f[0]
        formulas_hold(out)


def test_overlap_stays_harvested_when_the_last_report_says_so(tmp_path):
    bp = boundary(tmp_path / "b.gpkg")
    a, b = B(0, 0, 400, 400), B(300, 0, 700, 400)
    old = [B(0, 0, 300, 400), B(300, 0, 350, 400), B(350, 0, 700, 400)]
    r1 = report(tmp_path / "r1.gpkg", old, [81, 82, 81])                        # 50 of the 100 m were harvested before
    r2 = report(tmp_path / "r2.gpkg", [a, b], [81, 82])
    _, _, o1 = run(tmp_path, bp, LV, r1, D1, "s1.xlsx")
    res, txt, _ = run(tmp_path, bp, LV, r2, D2, "s2.xlsx", o1)
    assert abs(res["totals"]["harvested"] - 350 * 400 / ACRE) < 1e-6
    assert abs(res["totals"]["total"] - 700 * 400 / ACRE) < 1e-6
    assert "but 4.942 acres harvested in the report before stay 82" in txt
    assert "harvested before" not in " ".join(lines(txt, "WARNING"))


def test_a_stale_area_column_is_said_and_not_used(tmp_path, base):
    bp, crops, cls, good = base
    area = [round(8100 / ACRE, 3) * (3 if k < 8 else 1) for k in range(len(crops))]
    path = tmp_path / "a.gpkg"
    hs.pyogrio.raw.write(str(path), geometry=shapely.to_wkb(np.array(crops, dtype=object)),
                         field_data=[np.array(cls), np.array(area)], fields=["predicted", "area_ac"],
                         geometry_type="Polygon", crs=th.CRS)
    (tmp_path / "x").mkdir()
    _, txt, out = run(tmp_path / "x", bp, LV, path, D1, "a.xlsx")
    same_table(out, good)
    assert len(lines(txt, "NOTE")) == 1 and "'area_ac' of 8 polygons does not fit the shape" in txt


@pytest.mark.parametrize("code, words", [(81, "no harvested land (82)"), (82, "no remaining cane (81)")])
def test_a_report_of_one_class_is_warned(tmp_path, code, words):
    bp, crops = boundary(tmp_path / "b.gpkg"), crop_squares()
    _, txt, _ = run(tmp_path, bp, LV, report(tmp_path / "r.gpkg", crops, [code] * len(crops)), D1, "s.xlsx")
    assert len(lines(txt, "WARNING")) == 1 and words in lines(txt, "WARNING")[0]
    assert txt.splitlines()[-1] == "RESULT: OK WITH WARNINGS: read the 1 WARNING line above"


def test_same_report_again_and_no_new_harvest(tmp_path):
    bp, crops = boundary(tmp_path / "b.gpkg"), crop_squares()
    cls = harvest_classes(crops, step_rule(600))
    r1 = report(tmp_path / "r1.gpkg", crops, cls)
    _, _, o1 = run(tmp_path, bp, LV, r1, D1, "s1.xlsx")
    _, txt, _ = run(tmp_path, bp, LV, r1, D2, "same.xlsx", o1)                              # the same file, a new date
    assert "exactly the areas of the report of 05-01-2026 (it is the same file)" in txt
    copy = report(tmp_path / "copy.gpkg", crops[::-1], cls[::-1])                           # other file, same areas
    _, txt, _ = run(tmp_path, bp, LV, copy, D2, "copy.xlsx", o1)
    assert "exactly the areas of the report of 05-01-2026. Is it the new one?" in txt
    left = [k for k, c in enumerate(cls) if c == 81]
    inc = report(tmp_path / "inc.gpkg", [crops[k] for k in left], [81] * len(left))         # nothing was cut since
    _, txt, _ = run(tmp_path, bp, LV, inc, D2, "inc.xlsx", o1)
    assert "NOTE: nothing was harvested since 05-01-2026." in txt and "exactly the areas" not in txt


def test_buddhist_years(tmp_path, base):
    hs.pc.take_fixed()
    (d, hint), txt = quiet(hs.parse_date, "15-01-2569")
    assert (d, hint) == (dt.date(2026, 1, 15), None) and "FIXED: the date 15-01-2569 is a Buddhist year -> 15-01-2026" in txt
    assert quiet(hs.parse_date, "2567-02-29")[0][0] == dt.date(2024, 2, 29)                 # a leap day
    for name in ("rep_25690115.shp", "rep_15-01-2569.shp", "rep_2569_01_15.shp"):
        assert quiet(hs.dates_in_name, name)[0] == [dt.date(2026, 1, 15)], name
    assert hs.dates_in_name("id_25100312.shp") == [] and hs.dates_in_name("rep_20260115.shp") == [dt.date(2026, 1, 15)]
    bp, crops, cls, good = base
    (tmp_path / "x").mkdir()
    r = report(tmp_path / "x" / "r_25690105.gpkg", crops, cls)
    code, txt = cli(["--boundary", str(bp), "--levels", "region,block", "--report", str(r), "--utm", "31N"])
    assert code == 0 and "Buddhist year" in txt
    same_table(tmp_path / "x" / "r_25690105_stats.xlsx", good)


def test_dates_that_cannot_be_a_report(tmp_path, monkeypatch):
    monkeypatch.setattr(hs, "today", lambda: dt.date(2026, 1, 20))
    assert hs.parse_date("2026-01-20")[0] and "in the future" in hs.parse_date("2026-01-21")[1]
    assert "in the future" in hs.parse_date("15-01-2062")[1] and "before the year 2000" in hs.parse_date("0026-01-15")[1]
    bp, crops = boundary(tmp_path / "b.gpkg"), crop_squares()
    r = report(tmp_path / "r.gpkg", crops, harvest_classes(crops, step_rule(500)))
    code, txt = cli(["--boundary", str(bp), "--levels", "region", "--report", str(r), "--date", "15-01-2062"])
    assert code == 2 and "15-01-2062 is in the future" in txt and not list(tmp_path.glob("*.xlsx"))
    with pytest.raises(hs.UserError, match="in the future"):
        run(tmp_path, bp, ["region"], r, "2026-01-21", "s.xlsx")


def test_day_and_month_exchanged(tmp_path):
    assert hs.swapped_day_month("2026-12-05", ["2026-04-20", "2026-05-02"]) == dt.date(2026, 5, 12)
    assert hs.swapped_day_month("2026-02-01", ["2026-01-05", "2026-01-20"]) is None                 # a usual gap
    assert hs.swapped_day_month("2026-12-15", ["2026-05-02"]) is None and hs.swapped_day_month("2026-12-05", []) is None
    bp, crops = boundary(tmp_path / "b.gpkg"), crop_squares()
    o = None
    for k, (d, lim) in enumerate((("2026-04-20", 400), ("2026-05-02", 800))):
        _, _, o = run(tmp_path, bp, LV, report(tmp_path / f"r{k}.gpkg", crops, harvest_classes(crops, step_rule(lim))), d,
                      f"s{k}.xlsx", o)
    r = report(tmp_path / "r2.gpkg", crops, harvest_classes(crops, step_rule(1200)))
    _, txt, _ = run(tmp_path, bp, LV, r, "05-12-2026", "s2.xlsx", o)
    assert "read as 5 December 2026. If you mean 12 May 2026" in lines(txt, "WARNING")[0] and "type 2026-05-12" in txt
    _, txt, _ = run(tmp_path, bp, LV, r, "2026-05-12", "s3.xlsx", o)
    assert "Report date : 12 May 2026" in txt and not lines(txt, "WARNING")
    with pytest.raises(hs.UserError, match="read as 5 January 2026; if you mean 1 May"):
        run(tmp_path, bp, LV, r, "2026-01-05", "s4.xlsx", tmp_path / "s0.xlsx")
