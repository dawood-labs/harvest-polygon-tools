"""Tool 3, the season goes on: a unit with a new name, a lost previous workbook whose earlier reports the user confirms, an
earlier layer with a wrong coordinate system. Synthetic data only."""
import os
import shutil
from pathlib import Path

import numpy as np
import pyogrio.raw
import pytest
import shapely

import harvest_stats_excel as hs
import preprocess_classified as pc
from test_field_sheet import field_layer, field_table
from test_fix_tool3_history import SQ, ac, crop_total, last, periods, season, strip
from test_harvest_stats_excel import (B, CRS, LEVEL1, LEVEL2, UNIT_BOXES, ask, boundary, cli, crop_squares, harvest_classes,
                                      hidden, report, run, step_rule, write)
from test_stats_report_date import D1, D2, D3, LV, body, formulas_hold, lines, same_table

THREE = [step_rule(300), step_rule(700), step_rule(1100)]


def units(path, names, shapes=UNIT_BOXES):
    return write(path, shapes, {"region": [n[0] for n in names], "block": [n[1] for n in names]})


NAMES = list(zip(LEVEL1, LEVEL2))
NEW = [("North", "Mill 7")] + NAMES[1:]


def flags(bp, rep, day, prev, out, *more):
    return [str(x) for x in ("--boundary", bp, "--levels", ",".join(LV), "--report", rep, "--date", day, "--previous", prev, "--utm",
                             "31N", "--out", out, *more)]


def as_named(want, got, tmp, old, new):
    """The workbook `want` with one unit called by its new name shows the same numbers as `got`."""
    a, b = hs.read_previous_all(want)[1], hs.read_previous_all(got)[1]
    a = {new if k == old else k: v for k, v in a.items()}
    assert a.keys() == b.keys()
    for k in a:
        assert a[k].keys() == b[k].keys()
        for d in a[k]:
            assert a[k][d].keys() == b[k][d].keys() and all(abs(a[k][d][c] - b[k][d][c]) < 1e-6 for c in a[k][d]), (k, d)


# ---------------------------------------------------------------- one unit has another name
@pytest.mark.parametrize("incremental", [False, True])
@pytest.mark.parametrize("known_by", ["shape", "area"])
@pytest.mark.parametrize("layers", ["there", "gone"])
def test_a_renamed_unit_keeps_its_history(tmp_path, incremental, known_by, layers):
    bp, reps, outs = season(tmp_path, THREE, incremental=incremental)
    if layers == "gone":
        [r.unlink() for r in reps[:2]]
    b2 = units(tmp_path / "b2.gpkg", NEW)
    if known_by == "area":
        bp.unlink()
    (tmp_path / "x").mkdir()
    code, txt = cli(flags(b2, reps[2], D3, outs[1], tmp_path / "x" / "o.xlsx"))
    f = lines(txt, "FIXED")
    assert code == 0 and len(f) == 1 and not lines(txt, "WARNING") and last(txt) == "RESULT: OK (1 problem fixed)", txt
    assert "the unit 'North / Block 1' of the previous workbook is called 'North / Mill 7' in the boundary now" in f[0]
    assert ("the same boundary shape" if known_by == "shape" else "the same unit area and the same crop area") in f[0]
    assert f"{(30 if incremental else 100) * SQ:.3f} acres of crop in this report" in f[0]
    o = tmp_path / "x" / "o.xlsx"
    as_named(outs[2], o, tmp_path, NAMES[0], NEW[0])
    assert periods(o) == ac(60, 80, 80) and crop_total(o) == 800.621 and len(body(o)[1]) == 5
    head, rows = body(o)
    t = dict(zip(head, rows[-1]))
    assert abs(t["Total Harvested Crop (25-01-2026)"] + t["Total Remaining Crop (25-01-2026)"] - t["Total Crop Area"]) < 1e-6
    formulas_hold(o)
    # the report after it knows the new name: nothing to say any more
    crops = [g for g, c in zip(crop_squares(), harvest_classes(crop_squares(), THREE[2])) if c != 82] if incremental else crop_squares()
    r4 = report(tmp_path / "rep_2026-02-04.gpkg", crops, harvest_classes(crops, step_rule(1500)))
    _, txt, o4 = run(tmp_path / "x", b2, LV, r4, "2026-02-04", "o4.xlsx", o)
    assert last(txt) == "RESULT: OK" and not lines(txt, "FIXED") and periods(o4) == ac(60, 80, 80, 80), txt


def test_a_renamed_file_that_was_saved_over(tmp_path):
    """The name was changed in the boundary file itself: the old shapes cannot be read, the areas tell."""
    bp, reps, outs = season(tmp_path, THREE)
    units(bp, NEW)
    os.utime(bp, (1.7e9, 1.7e9))
    (tmp_path / "x").mkdir()
    _, txt, o = run(tmp_path / "x", bp, LV, reps[2], D3, "o.xlsx", outs[1])
    assert len(lines(txt, "FIXED")) == 1 and "the same unit area and the same crop area" in lines(txt, "FIXED")[0], txt
    assert periods(o) == ac(60, 80, 80) and not lines(txt, "WARNING")


def test_a_bigger_unit_with_another_name(tmp_path):
    """One name of the upper level changed: the rows under it are the same land, row by row."""
    bp, reps, outs = season(tmp_path, THREE)
    [r.unlink() for r in reps[:2]]
    b2 = units(tmp_path / "b2.gpkg", [("Upper", "Block 1"), ("Upper", "Block 2")] + NAMES[2:])
    (tmp_path / "x").mkdir()
    _, txt, o = run(tmp_path / "x", b2, LV, reps[2], D3, "o.xlsx", outs[1])
    f = lines(txt, "FIXED")
    assert len(f) == 1 and "the unit 'North' of the previous workbook is called 'Upper'" in f[0] and "2 rows" in f[0], txt
    assert not lines(txt, "WARNING") and periods(o) == ac(60, 80, 80) and crop_total(o) == 800.621


@pytest.mark.parametrize("how", ["other shape", "other area", "other crop", "two units alike"])
def test_what_is_not_surely_a_rename_stays_a_warning(tmp_path, how, monkeypatch):
    bp, reps, outs = season(tmp_path, THREE)
    [r.unlink() for r in reps[:2]]
    shapes, names, rep = list(UNIT_BOXES), list(NEW), reps[2]
    if how == "other shape":                                        # the same areas, on other land
        shapes[0] = shapely.union(B(0, 1000, 999, 2000), B(-1, 1000, 0, 2000))
    elif how == "other area":
        bp.unlink()
        shapes[0] = B(0, 1000, 1000, 2003)
    elif how == "other crop":
        bp.unlink()
        crops = crop_squares()[:-1] + [B(1905, 1905, 1995, 1990)]
        left = [g for g in crops if not (g.centroid.x < 500100 and g.centroid.y > 101900)]
        rep = report(tmp_path / f"new_{D3}.gpkg", left, harvest_classes(left, THREE[2]))
    else:                                # two new names of units with equal areas: nothing says which is which (an older workbook)
        bp.unlink()
        names[1] = ("North", "Mill 8")
        monkeypatch.setattr(hs, "old_centres", lambda meta: {})
    b2 = units(tmp_path / "b2.gpkg", names, shapes)
    (tmp_path / "x").mkdir()
    _, txt, _ = run(tmp_path / "x", b2, LV, rep, D3, "o.xlsx", outs[1], report_kind="cumulative")
    w = lines(txt, "WARNING")
    assert not [x for x in lines(txt, "FIXED") if "is called" in x], txt
    assert any("the boundary has changed since the last report" in x for x in w) and any("no crop in this report" in x for x in w)


def test_a_field_that_is_the_unit_and_has_another_id(tmp_path):
    """The survey is the boundary: both sheets follow the new id."""
    crops, prev, reps = crop_squares(), None, []
    fp = field_layer(tmp_path / "f.gpkg")
    for k, (d, rule) in enumerate(zip((D1, D2), THREE)):
        reps.append(report(tmp_path / f"r{d}.gpkg", crops, harvest_classes(crops, rule)))
        res, txt, prev = run(tmp_path, fp, ["field_id"], reps[-1], d, f"s{k}.xlsx", prev, fields=fp)
    raw = pyogrio.raw.read(str(fp))
    names = [str(x) for x in raw[0]["fields"]]
    cols = dict(zip(names, raw[3]))
    old = next(v for v in cols["field_id"] if list(cols["field_id"]).count(v) == 1)
    cols["field_id"] = np.array(["F new" if v == old else v for v in cols["field_id"]], dtype=object)
    f2 = tmp_path / "f2.gpkg"
    pyogrio.raw.write(str(f2), geometry=raw[2], field_data=list(cols.values()), fields=names, geometry_type="Polygon", crs=CRS)
    r3 = report(tmp_path / "r3.gpkg", crops, harvest_classes(crops, THREE[2]))
    _, _, want = run(tmp_path, fp, ["field_id"], r3, D3, "want.xlsx", prev, fields=fp)
    res, txt, o = run(tmp_path, f2, ["field_id"], r3, D3, "o.xlsx", prev, fields=f2)
    assert [x for x in lines(txt, "FIXED") if f"the unit '{old}'" in x and "'F new'" in x], txt
    assert res["check_ok"] and res["fields"]["check_ok"] and not [x for x in lines(txt, "WARNING") if "not the same file" not in x
                                                                        and "looks shifted" not in x and "outside the boundary" not in x], txt
    a, b = field_table(want)[2], field_table(o)[2]
    assert a.keys() - {old} == b.keys() - {"F new"}
    for x, y in zip(list(a[old])[1:], list(b["F new"])[1:]):
        assert x == y or abs(x - y) < 1e-6


# ---------------------------------------------------------------- the previous workbook is lost, the user knows the reports
@pytest.mark.parametrize("incremental", [False, True])
@pytest.mark.parametrize("how", ["deleted", "damaged"])
def test_the_user_says_that_the_earlier_reports_are_all_there(tmp_path, how, incremental):
    bp, reps, outs = season(tmp_path, THREE, incremental=incremental)
    prev = tmp_path / "lost.xlsx"
    if how == "damaged":
        prev.write_bytes(outs[1].read_bytes()[:9000])
    want = outs[2].rename(tmp_path / "want")
    [o.unlink() for o in outs[:2]]
    crops = crop_squares()
    report(tmp_path / "rep_2025-02-20.gpkg", crops, harvest_classes(crops, step_rule(1800)))          # of last season
    (tmp_path / "x").mkdir()
    out = tmp_path / "x" / "o.xlsx"
    code, txt = cli(flags(bp, reps[2], D3, prev, out))
    assert code == 2 and not out.exists() and "Traceback" not in txt and "RESULT: NOT OK" in txt
    assert "Found: 05-01-2026, 15-01-2026; nothing says" in txt and "run again with --earlier-reports-complete" in txt
    code, txt = cli(flags(bp, reps[2], D3, prev, out, "--earlier-reports-complete"))
    w = [x for x in lines(txt, "WARNING") if "taken to be 05-01-2026, 15-01-2026, as you said" in x]
    assert code == 0 and len(w) == 1 and last(txt).startswith("RESULT: OK WITH WARNINGS"), txt
    assert any("counted again from 2 earlier report layers" in x for x in lines(txt, "FIXED")) and "2025" not in w[0]
    assert len(lines(txt, "WARNING")) == 2 and "the unit of the previous workbook" in " ".join(lines(txt, "WARNING"))
    same_table(out, want.rename(tmp_path / "x" / "want.xlsx"))
    formulas_hold(out)


def test_the_confirmation_does_not_beat_what_the_files_say(tmp_path):
    bp, reps, outs = season(tmp_path, THREE)
    prev, more = tmp_path / f"stats_{D2}.xlsx", "--earlier-reports-complete"
    outs[2].unlink()
    (tmp_path / "x").mkdir()
    code, txt = cli(flags(bp, reps[2], D3, tmp_path / "typo.xlsx", tmp_path / "x" / "o.xlsx"))       # the right one is there
    assert code == 2 and "Probably the right one: s2.xlsx" in txt and "--earlier-reports-complete" not in txt, txt
    outs[1].unlink()
    out = tmp_path / "x" / "o.xlsx"
    away = reps[1].rename(tmp_path / "x" / "gone.gpkg_")                      # the lost workbook was of a report without a layer
    code, txt = cli(flags(bp, reps[2], D3, prev, out, more))
    assert code == 2 and not out.exists() and "there was also a report of 15-01-2026" in txt, txt
    away.rename(reps[1])
    code, txt = cli(flags(bp, reps[2], D3, tmp_path / "lost.xlsx", out))       # s1.xlsx is not the one: it misses a report
    assert code == 2 and "s1.xlsx (last report 05-01-2026), but it does not hold the report of 15-01-2026" in txt, txt
    assert "Probably the right one" not in txt and "run again with --earlier-reports-complete" in txt
    reps[0].unlink()                                                          # s1.xlsx holds the report of a lost layer
    code, txt = cli(flags(bp, reps[2], D3, tmp_path / "lost.xlsx", out, more))
    assert code == 2 and not out.exists() and "there was also a report of 05-01-2026" in txt, txt
    reps[1].unlink()
    outs[0].unlink()                                                          # nothing is there at all
    code, txt = cli(flags(bp, reps[2], D3, tmp_path / "lost.xlsx", out, more))
    assert code == 2 and "not every earlier report layer was found" in txt and "Traceback" not in txt


def test_the_option_where_it_is_not_needed(tmp_path):
    bp, reps, outs = season(tmp_path, THREE)
    (tmp_path / "x").mkdir()
    code, txt = cli(flags(bp, reps[2], D3, outs[1], tmp_path / "x" / "o.xlsx", "--earlier-reports-complete"))
    assert code == 0 and last(txt) == "RESULT: OK" and "NOTE: --earlier-reports-complete was not needed" in txt
    same_table(tmp_path / "x" / "o.xlsx", outs[2])
    code, txt = cli([x for x in flags(bp, reps[2], D3, "p", "o.xlsx", "--earlier-reports-complete") if x not in ("--previous", "p")])
    assert code == 2 and "goes with --previous" in txt


@pytest.mark.parametrize("answer", ["y", ""])
def test_question_mode_lists_the_dates_and_asks(tmp_path, answer):
    bp, reps, outs = season(tmp_path, THREE)
    want = outs[2].rename(tmp_path / "want")
    [o.unlink() for o in outs[:2]]
    for f in Path(os.environ["HARVEST_TOOLS_STATE_DIR"]).glob("*"):
        f.unlink()
    lost = tmp_path / "lost.xlsx"
    code, txt = ask([str(bp), "2", "region", "", "", str(reps[2]), D3, str(lost), answer] + ["0"] * (not answer) + [""] * 14)
    assert "Earlier report layers found: 05-01-2026, 15-01-2026." in txt and "Are these ALL earlier reports of this season?" in txt
    got = tmp_path / f"rep_{D3}_stats.xlsx"
    if answer:
        assert code == 0 and any("taken to be 05-01-2026, 15-01-2026, as you said" in x for x in lines(txt, "WARNING")), txt
        same_table(got, want.rename(tmp_path / "want.xlsx"))
    else:                                                                      # no is the default: nothing is guessed
        assert "nothing says that these are all the reports" in txt and len(hidden(got)[0]["reports"]) == 1
        assert "--earlier-reports-complete" not in txt


def test_question_mode_after_the_last_workbook_was_deleted(tmp_path):
    bp, reps, outs = season(tmp_path, THREE[:2])
    [o.unlink() for o in outs]
    crops = crop_squares()
    r3 = report(tmp_path / f"rep_{D3}.gpkg", crops, harvest_classes(crops, THREE[2]))
    code, txt = ask([str(bp), "", "", "", "", str(r3), D3, str(outs[1]), "y"] + [""] * 14)
    assert f"The workbook of the last run is not there any more: {outs[1]}" in txt, txt
    assert code == 0 and periods(tmp_path / f"rep_{D3}_stats.xlsx") == ac(60, 80, 80), txt


def test_question_mode_goes_on_with_a_merged_workbook(tmp_path):
    """The merged workbook still shows its dates: nothing is asked, its unit is the default."""
    bp, reps, outs = season(tmp_path, THREE, unit="rai")
    want = outs[2].rename(tmp_path / "want")
    lost = strip(outs[1], tmp_path / "merged.xlsx")
    [o.unlink() for o in outs[:2]]
    for f in Path(os.environ["HARVEST_TOOLS_STATE_DIR"]).glob("*"):
        f.unlink()
    code, txt = ask([str(bp), "2", "region", "", "", str(reps[2]), D3, str(lost)] + [""] * 14)
    assert code == 0 and "Are these ALL" not in txt and "counted again from the layers of 05-01-2026, 15-01-2026" in txt, txt
    assert not lines(txt, "WARNING")
    same_table(tmp_path / f"rep_{D3}_stats.xlsx", want.rename(tmp_path / "want.xlsx"))


# ---------------------------------------------------------------- an earlier layer in the wrong place
def spoil(path, how):
    """The layer again with a fault of its coordinate system."""
    crops = crop_squares()
    cls = [int(c) for c in pyogrio.raw.read(str(path))[3][0]]
    g, crs = np.array(crops, dtype=object), {"metres as degrees": "EPSG:4326", "no system": None, "next zone": "EPSG:32632",
                                             "exchanged": "EPSG:4326", "nowhere": "EPSG:4326"}[how]
    if how == "exchanged":
        g = shapely.transform(pc.project_geoms(g, CRS, "EPSG:4326"), lambda a: a[:, ::-1])
    if how == "nowhere":
        g = shapely.transform(g, lambda a: a + 3e6)
    return write(path, list(g), {"predicted": cls}, crs)


WRONG = {"metres as degrees": "has a wrong coordinate system (its coordinates are metres)", "no system": "has no coordinate system",
         "next zone": "only as UTM zone 31N", "exchanged": "has latitude and longitude exchanged"}


@pytest.mark.parametrize("how", list(WRONG))
@pytest.mark.parametrize("why", ["lost workbook", "new boundary", "nothing"])
def test_an_earlier_layer_with_a_wrong_place_is_put_right(tmp_path, how, why, monkeypatch):
    monkeypatch.setattr(pc, "FAR_KM", 100)              # (these fields lie near longitude = latitude: 330 km from their mirror image)
    bp, reps, outs = season(tmp_path, THREE)
    spoil(reps[1 if why == "nothing" else 0], how)
    (tmp_path / "x").mkdir()
    prev = strip(outs[1], tmp_path / "x" / "merged.xlsx") if why == "lost workbook" else outs[1]
    if why == "lost workbook":
        for r in (0, 1):
            shutil.copy(reps[r], tmp_path / "x")
    b = boundary(tmp_path / "b2.gpkg", extra=[(B(3000, 0, 3100, 100), ("East", "Block 9"))]) if why == "new boundary" else bp
    code, txt = cli(flags(b, reps[2], D3, prev, tmp_path / "x" / "o.xlsx"))
    f = [x for x in lines(txt, "FIXED") if WRONG[how] in x]
    name = reps[1 if why == "nothing" else 0].name
    assert code == 0 and len(f) == 1 and f"earlier report {name}" in f[0] and "Traceback" not in txt, txt
    assert not [x for x in lines(txt, "WARNING") if "UTM zone" not in x and "place of" not in x], txt
    o = tmp_path / "x" / "o.xlsx"
    assert periods(o) == ac(60, 80, 80) and crop_total(o) == 800.621
    assert "was not found any more" not in txt


def test_harvest_that_goes_back_is_seen_in_a_layer_that_was_put_right(tmp_path):
    bp, reps, outs = season(tmp_path, [step_rule(500), step_rule(700)])
    crops = crop_squares()
    back = report(tmp_path / "back.gpkg", crops, harvest_classes(crops, step_rule(900, lambda x, y: 81 if x < 200 and y < 200 else None)))
    spoil(reps[1], "metres as degrees")
    _, txt, _ = run(tmp_path, bp, LV, back, D3, "o.xlsx", outs[1])
    assert any(x.startswith("WARNING: 8.006 acres harvested before are not harvested in this report") for x in lines(txt, "WARNING")), txt


def test_an_earlier_layer_that_fits_nowhere(tmp_path):
    bp, reps, outs = season(tmp_path, THREE)
    spoil(reps[0], "nowhere")
    (tmp_path / "x").mkdir()
    out = tmp_path / "x" / "o.xlsx"
    code, txt = cli(flags(bp, reps[2], D3, strip(outs[1], tmp_path / "merged.xlsx"), out))      # its numbers are needed: stop
    assert code == 2 and not out.exists() and f"{reps[0].name} says it is in degrees" in txt and "Traceback" not in txt, txt
    b2 = boundary(tmp_path / "b2.gpkg", extra=[(B(3000, 0, 3100, 100), ("East", "Block 9"))])
    for b, text in ((b2, "could not be counted again (the layer of 05-01-2026 was not found, or it cannot be used)"),
                    (bp, "cannot be read now; the stored numbers are kept")):                    # the workbook holds them: go on
        code, txt = cli(flags(b, reps[2], D3, outs[1], out))
        w = lines(txt, "WARNING")
        assert code == 0 and len(w) == 1 and text in w[0] and "says it is in degrees" in w[0], txt
        assert periods(out) == ac(60, 80, 80)


def test_reports_in_one_geopackage_keep_their_own_system(tmp_path):
    """The layer of this report has a wrong system, the earlier layer of the same file a right one."""
    from test_fix_tool3_history import add_layer
    bp, g = boundary(tmp_path / "b.gpkg"), tmp_path / "season.gpkg"
    for k in (0, 1):
        add_layer(g, f"rep{k}", THREE[k])
    crops = crop_squares()
    pyogrio.raw.write(str(g), geometry=shapely.to_wkb(np.array(crops, dtype=object)), field_data=[np.array(harvest_classes(
        crops, THREE[2]))], fields=["predicted"], geometry_type="Polygon", crs="EPSG:4326", layer="rep2", append=True)
    prev = None
    for k, d in enumerate((D1, D2, D3)):
        _, txt, prev = run(tmp_path, bp, LV, g, d, f"w{k}.xlsx", prev, report_layer=f"rep{k}")
    assert len([x for x in lines(txt, "FIXED") if "wrong coordinate system" in x]) == 1 and "was not found any more" not in txt, txt
    assert periods(prev) == ac(60, 80, 80) and not lines(txt, "WARNING")
