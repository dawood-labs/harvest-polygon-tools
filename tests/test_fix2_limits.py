"""Tool 3: the limits of its checks, each with a case just above and just below, and the lines nobody looked at before.
Synthetic data only."""
import types

import numpy as np
import pytest
import shapely

import harvest_stats_excel as hs
import preprocess_classified as pc
from test_field_sheet import field_layer
from test_harvest_stats_excel import ACRE, B, boundary, cli, crop_squares, harvest_classes, hidden, report, run, step_rule, write
from test_stats_report_date import D1, D2, D3, LV, lines

WHOLE = 400 * 8100.0                               # m2 of the crop; 100 squares = 810,000 m2 in a unit


def smaller(crops, m2):
    """The crop with one square of the unit North / Block 2 smaller by m2."""
    k = next(i for i, g in enumerate(crops) if g.centroid.x > 501900 and g.centroid.y > 101900)
    x0, y0, x1, y1 = crops[k].bounds
    return crops[:k] + [shapely.box(x0, y0, x1, y1 - m2 / 90)] + crops[k + 1:]


# ---------------------------------------------------------------- crop total from report to report
@pytest.mark.parametrize("share,whole,row", [(6e-4, True, True), (4e-4, False, True), (0.25 * 1.2e-4, False, True),
                                             (0.25 * 0.8e-4, False, False)])
def test_change_of_the_crop_total(tmp_path, share, whole, row):
    """More than 0.05 % of the whole crop, and more than 0.01 % of a row, is said; less is not."""
    bp, crops = boundary(tmp_path / "b.gpkg"), crop_squares()
    _, _, p = run(tmp_path, bp, LV, report(tmp_path / "r1.gpkg", crops, harvest_classes(crops, step_rule(300))), D1, "a.xlsx")
    left = smaller(crops, share * WHOLE)
    r = report(tmp_path / "r2.gpkg", left, harvest_classes(left, step_rule(700)))
    res, txt, _ = run(tmp_path, bp, LV, r, D2, "b.xlsx", p)
    w = lines(txt, "WARNING")
    a = [x for x in w if "the whole crop area changed (gap " in x]
    b = [x for x in w if "the total crop area changed since 05-01-2026 (more than 0.01 %) in 1 row: North / Block 2" in x]
    assert len(a) == whole and len(b) == row and len(w) == whole + row and res["total_changed"] == whole, txt
    gap = share * WHOLE / ACRE
    if whole:
        assert f"(gap {gap:.3f} acres, {100 * share:.2f} %)" in a[0]
    if row:
        assert f"(-{gap:.3f})" in b[0]
    line = next(x for x in txt.splitlines() if "Whole crop in the report before" in x)
    assert line.split()[-1] == ("CHECK" if whole else "OK")
    assert txt.splitlines()[-1].startswith("RESULT: OK WITH WARNINGS" if w else "RESULT: OK")


def test_the_kind_is_not_told_from_a_row_that_does_not_fit(tmp_path):
    """0.06 % off in the only row with earlier harvest: it fits neither kind; 0.04 % off: it does."""
    k, prev, harv = ("a",), {("a",): 1000.0}, {("a",): 300.0}
    for now, sure in ((1000.6, False), (1000.4, True), (699.4, False), (699.6, True)):
        kind, got, _ = hs.detect_kind({k: now}, prev, harv, 0.0005)
        assert got == sure and kind == ("cumulative" if now > 900 else "incremental"), now


@pytest.mark.parametrize("off,code", [(1.2e-4, 3), (0.8e-4, 0)])
def test_table_total_against_the_report_total(tmp_path, monkeypatch, off, code):
    bp, crops = boundary(tmp_path / "b.gpkg"), crop_squares()
    r = report(tmp_path / f"r_{D1}.gpkg", crops, harvest_classes(crops, step_rule(700)))
    real = hs.compute_report

    def wrong(*a, **kw):
        rep = real(*a, **kw)
        rep["totals"] = {c: v * (1 + off) for c, v in rep["totals"].items()}
        return rep
    monkeypatch.setattr(hs, "compute_report", wrong)
    got, txt = cli(["--boundary", str(bp), "--levels", "region,block", "--report", str(r), "--utm", "31N"])
    assert got == code and ("RESULT: NOT OK" in txt) == bool(code), txt
    assert ("the table total differs from the report total" in txt) == bool(code)


# ---------------------------------------------------------------- lines about single rows
def test_more_harvest_than_crop_in_any_row(tmp_path):
    """The first row is right; two later ones have lost crop that was harvested before."""
    bp, crops = boundary(tmp_path / "b.gpkg"), crop_squares()
    _, _, p = run(tmp_path, bp, LV, report(tmp_path / "r1.gpkg", crops, harvest_classes(crops, step_rule(1500))), D1, "a.xlsx")
    left = [g for g in crops if not (g.centroid.y < 101000 and (g.centroid.x - 500000) % 1000 < 800)]
    r = report(tmp_path / "r2.gpkg", left, harvest_classes(left, step_rule(1500)))
    res, txt, _ = run(tmp_path, bp, LV, r, D2, "b.xlsx", p, report_kind="cumulative")
    w = [x for x in lines(txt, "WARNING") if "more harvest than crop" in x]
    q = 8100 / ACRE
    assert len(w) == 1 and w[0].startswith("WARNING: 2 rows of the sheet 'Stats' have more harvest than crop"), txt
    assert f"South / Block 1 harvested {100 * q:.3f} acres, crop {20 * q:.3f} acres" in w[0]
    assert f"South / Block 2 harvested {50 * q:.3f} acres, crop {20 * q:.3f} acres" in w[0] and "North" not in w[0]


@pytest.mark.parametrize("n", [0, 1, 2])
def test_one_stale_area_is_enough(tmp_path, n):
    bp, crops = boundary(tmp_path / "b.gpkg"), crop_squares()
    area = [g.area / ACRE for g in crops]
    area[:n] = [x * 1.02 for x in area[:n]]                                    # 2 % off; the rest within 1 %
    area[n:] = [x * 1.005 for x in area[n:]]
    r = write(tmp_path / "r.gpkg", crops, {"predicted": [int(c) for c in harvest_classes(crops, step_rule(700))], "area_ac": area})
    res, txt, _ = run(tmp_path, bp, LV, r, D1, "a.xlsx")
    said = [x for x in lines(txt, "NOTE") if "does not fit the shape" in x]
    assert len(said) == (n > 0) and (not n or f"the area column 'area_ac' of {n} polygon{'s' * (n > 1)} does" in said[0]), txt
    assert abs(res["file_total"] - WHOLE / ACRE) < 1e-6 and txt.splitlines()[-1] == "RESULT: OK"


def test_the_disk_must_hold_a_row_for_every_unit(tmp_path, monkeypatch):
    """A boundary of a million units needs about 2 GB: with 1 GB free the run stops before the work."""
    free = [10 ** 9]
    monkeypatch.setattr(pc.shutil, "disk_usage", lambda p: types.SimpleNamespace(free=free[0], total=10 ** 12, used=0))
    monkeypatch.setattr(pc, "vector_info", lambda p, layer=None: {"features": 1_000_000})
    with pytest.raises(hs.UserError, match="not enough disk space for the workbook: about .* needed"):
        hs.need_disk(tmp_path / "o.xlsx", [tmp_path / "b.gpkg"], None, False)
    free[0] = 3 * 10 ** 9
    hs.need_disk(tmp_path / "o.xlsx", [tmp_path / "b.gpkg"], None, False)
    with pytest.raises(hs.UserError):                                           # two workbooks
        hs.need_disk(tmp_path / "o.xlsx", [tmp_path / "b.gpkg"], None, True)


# ---------------------------------------------------------------- earlier layers
def test_an_edited_layer_of_an_older_workbook(tmp_path, monkeypatch):
    """A workbook without fingerprints, and a layer of the same size with another time: its areas are looked at."""
    import os
    from test_fix_tool3_history import dbf_edit
    bp, crops, prev = boundary(tmp_path / "b.gpkg"), crop_squares(), None
    real, reps = hs.report_file, []
    with monkeypatch.context() as m:
        m.setattr(hs, "report_file", lambda p, fingerprint=None: {k: v for k, v in real(p, fingerprint).items() if k != "hash"})
        for d, lim in ((D1, 300), (D2, 700)):
            reps.append(report(tmp_path / f"rep_{d}.shp", crops, harvest_classes(crops, step_rule(lim))))
            _, _, prev = run(tmp_path, bp, LV, reps[-1], d, f"w{d}.xlsx", prev)
    assert "hash" not in hidden(prev)[0]["reports"][0]["file"]
    r3 = report(tmp_path / f"rep_{D3}.shp", crops, harvest_classes(crops, step_rule(1100)))
    os.utime(reps[0], (1.7e9, 1.7e9))                                           # only the time is another one: silent
    _, txt, _ = run(tmp_path, bp, LV, r3, D3, "o1.xlsx", prev)
    assert txt.splitlines()[-1] == "RESULT: OK" and not lines(txt, "FIXED"), txt
    dbf_edit(reps[0], b"81", b"82", range(60, 100))
    os.utime(reps[0], (1.7e9, 1.7e9))
    entry = hidden(prev)[0]["reports"][0]
    assert hs.find_layer(entry, [tmp_path], r3)[1] == "maybe"
    _, txt, o = run(tmp_path, bp, LV, r3, D3, "o2.xlsx", prev)
    f = lines(txt, "FIXED")
    assert len(f) == 1 and f"rep_{D1}.shp was changed after the workbook of 05-01-2026 was made" in f[0] and "120.093 -> 200.155" in f[0], txt


# ---------------------------------------------------------------- the report against the boundary
@pytest.mark.parametrize("dx,said", [(0, 0), (20, 1)])
def test_a_report_shifted_against_the_boundary_is_named(tmp_path, dx, said):
    crops = crop_squares()
    bp = write(tmp_path / "b.gpkg", crops, {"region": ["R"] * 400, "block": [f"B{i}" for i in range(400)]})
    r = report(tmp_path / "r.gpkg", list(shapely.transform(np.array(crops, dtype=object), lambda a: a + [dx, 0])),
               harvest_classes(crops, step_rule(700)))
    _, txt, _ = run(tmp_path, bp, LV, r, D1, "o.xlsx")
    w = [x for x in lines(txt, "WARNING") if "looks shifted" in x]
    assert len(w) == said and (not said or "about 20 m to the east against the boundary" in w[0]), txt


# ---------------------------------------------------------------- another unit; names that cannot be read
def test_every_stored_number_is_converted(tmp_path):
    """A season in acres that goes on in rai: rows, fields and report totals equal those of a season in rai."""
    bp, fp, crops, book = boundary(tmp_path / "b.gpkg"), field_layer(tmp_path / "f.gpkg"), crop_squares(), {}
    reps = [report(tmp_path / f"r{d}.gpkg", crops, harvest_classes(crops, step_rule(x))) for d, x in ((D1, 300), (D2, 700), (D3, 1100))]
    for how, unit in (("rai", ["rai"] * 3), ("mixed", ["acres", "acres", "rai"])):
        prev = None
        (tmp_path / how).mkdir()
        for r, d, u in zip(reps, (D1, D2, D3), unit):
            _, txt, prev = run(tmp_path / how, bp, LV, r, d, f"{d}.xlsx", prev, fields=fp, unit=u)
        book[how] = hs.read_previous_all(prev)
    f = lines(txt, "FIXED")
    assert len([x for x in f if "is in acres, this run in rai" in x and "800.621 acres = 2,025.000 rai" in x]) == 1, txt
    a, b = book["rai"], book["mixed"]
    assert a[0]["unit"] == b[0]["unit"] == "rai"
    assert [r["total"] for r in a[0]["reports"]] == pytest.approx([r["total"] for r in b[0]["reports"]])
    for x, y in ((a[1], b[1]), (a[3], b[3])):
        assert x.keys() == y.keys() and x
        for k in x:
            assert x[k].keys() == y[k].keys() and all(x[k][d] == pytest.approx(y[k][d]) for d in x[k]), k


def test_names_with_lost_letters_are_named(tmp_path):
    crops = crop_squares()
    bp = write(tmp_path / "b.gpkg", [B(0, 0, 2000, 1000), B(0, 1000, 2000, 2000)], {"region": ["R", "R"], "block": ["Bl\ufffdck", "Two"]})
    r = report(tmp_path / "r.gpkg", crops, harvest_classes(crops, step_rule(700)))
    _, txt, _ = run(tmp_path, bp, LV, r, D1, "o.xlsx")
    w = [x for x in lines(txt, "WARNING") if "some texts of the column 'block' cannot be read (e.g. 'Bl" in x]
    assert len(w) == 1 and ".cpg" in w[0], txt
