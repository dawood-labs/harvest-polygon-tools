"""Tool 3 against faults of the boundary layer and the field survey. Synthetic data only."""
import numpy as np
import pytest
import shapely

import harvest_stats_excel as hs
import test_field_sheet as tf
import test_harvest_stats_excel as th
from test_harvest_stats_excel import ACRE, B, boundary, crop_squares, harvest_classes, report, run, step_rule, write
from test_stats_report_date import D1, D2, D3, LV, formulas_hold, lines, same_table

LONG = ["PROVINCE_NAME", "SUBDISTRICT"]
THAI = ["เมืองเหนือ", "บ้านใต้", "ทุ่งกว้าง", "หนองน้ำ"]


@pytest.fixture
def season(tmp_path):
    bp, crops = boundary(tmp_path / "b.gpkg"), crop_squares()
    rps = [report(tmp_path / f"r{k}.gpkg", crops, harvest_classes(crops, step_rule(x))) for k, x in enumerate((400, 900, 1500))]
    _, _, o1 = run(tmp_path, bp, LV, rps[0], D1, "s1.xlsx")
    _, txt, o2 = run(tmp_path, bp, LV, rps[1], D2, "s2.xlsx", o1)
    assert txt.splitlines()[-1] == "RESULT: OK"
    return bp, crops, rps, o1, o2


def test_a_unit_that_stands_for_no_name(tmp_path):
    crops = crop_squares()
    r = report(tmp_path / "r.gpkg", crops, harvest_classes(crops, step_rule(700)))
    small = [B(1500 + 40 * i, 0, 1540 + 40 * i, 2000) for i in range(12)]
    bp = write(tmp_path / "b.gpkg", [B(0, 0, 1500, 2000)] + small, {"unit": ["Rest"] + [f"U{i}" for i in range(12)]})
    _, txt, _ = run(tmp_path, bp, ["unit"], r, D1, "s.xlsx")
    assert any("the unit 'Rest' (level unit) holds 76 % of the boundary" in x for x in lines(txt, "WARNING")), txt
    bp = write(tmp_path / "c.gpkg", [B(0, 0, 1500, 2000), B(1500, 0, 2000, 2000)], {"unit": ["Good", "No  Name"]})
    _, txt, _ = run(tmp_path, bp, ["unit"], r, D1, "t.xlsx")
    assert any("the unit 'No Name' (level unit) holds 25 %" in x for x in lines(txt, "WARNING")), txt
    bp = write(tmp_path / "d.gpkg", [B(0, 0, 1500, 2000), B(1500, 0, 2000, 2000)], {"unit": ["Good", "Nona"]})
    assert "RESULT: OK" == run(tmp_path, bp, ["unit"], r, D1, "u.xlsx")[1].splitlines()[-1]     # two units: normal


def test_overlapping_units_are_named(tmp_path):
    bp = write(tmp_path / "b.gpkg", [B(0, 0, 1000, 2000), B(900, 0, 2000, 2000)], {"zone": ["First", "Second"]})
    crops = crop_squares()
    res, txt, _ = run(tmp_path, bp, ["zone"], report(tmp_path / "r.gpkg", crops, harvest_classes(crops, step_rule(700))), D1,
                      "s.xlsx")
    f = lines(txt, "FIXED")
    assert len(f) == 1 and f"First and Second {100 * 2000 / ACRE:.3f} acres" in f[0] and "counted once" in f[0]
    assert abs(res["table_total"] - sum(g.area for g in crops) / ACRE) < 1e-6


def test_crop_outside_the_boundary_warns_above_five_percent(tmp_path):
    bp, crops = boundary(tmp_path / "b.gpkg"), crop_squares()
    for n, warned in ((4, False), (400, True)):
        extra = [B(5000 + 100 * (i // 20), 100 * (i % 20), 5090 + 100 * (i // 20), 100 * (i % 20) + 90) for i in range(n)]
        r = report(tmp_path / "r.gpkg", crops + extra, harvest_classes(crops + extra, step_rule(700)))
        _, txt, _ = run(tmp_path, bp, LV, r, D1, "s.xlsx")
        w = [x for x in lines(txt, "WARNING") if "outside the boundary. Is it the right file?" in x]
        assert bool(w) == warned and "lie outside every boundary polygon" in txt
        assert not warned or "50.0 % of the crop" in w[0]


def test_a_moved_border_counts_the_season_again(tmp_path, season):
    bp, crops, rps, o1, o2 = season
    moved = [B(0, 1000, 1200, 2000), B(1200, 1000, 2000, 2000), th.UNIT_BOXES[2], th.UNIT_BOXES[3]]
    new = write(tmp_path / "new.gpkg", moved, {"region": th.LEVEL1, "block": th.LEVEL2})
    (tmp_path / "want").mkdir()
    prev = None
    for k, d in enumerate((D1, D2, D3)):
        _, _, prev = run(tmp_path / "want", new, LV, rps[k], d, f"w{k}.xlsx", prev)
    (tmp_path / "x").mkdir()
    res, txt, got = run(tmp_path / "x", new, LV, rps[2], D3, "s3.xlsx", o2)
    f = [x for x in lines(txt, "FIXED") if "the boundary has changed" in x]
    assert len(f) == 1 and "2 units with another area" in f[0] and "05-01-2026, 15-01-2026" in f[0]
    same_table(got, prev)
    formulas_hold(got)
    assert res["check_ok"] and not res["total_changed"]
    # a layer is gone: the old numbers stay, said aloud
    rps[0].unlink()
    _, txt, _ = run(tmp_path / "x", new, LV, rps[2], D3, "s3.xlsx", o2)
    w = [x for x in lines(txt, "WARNING") if "the boundary has changed" in x]
    assert len(w) == 1 and "the layer of 05-01-2026 was not found" in w[0]


def test_unit_names_written_another_way(tmp_path, season):
    bp, crops, rps, o1, o2 = season
    _, _, good = run(tmp_path, bp, LV, rps[2], D3, "good.xlsx", o2)
    up = write(tmp_path / "up.gpkg", th.UNIT_BOXES, {"region": [x.upper() + " " for x in th.LEVEL1], "block": th.LEVEL2})
    (tmp_path / "x").mkdir()
    _, txt, got = run(tmp_path / "x", up, LV, rps[2], D3, "s3.xlsx", o2)
    f = lines(txt, "FIXED")
    assert len(f) == 1 and "4 unit names are written another way" in f[0] and "acres of crop" in f[0], txt
    assert not lines(txt, "WARNING")
    same_table(got, good)
    # two old names that differ only in case cannot be matched: left as they are
    assert hs.unit_renames([("NORTH",)], [("North",), ("north",)]) == {}
    assert hs.unit_renames([("NORTH",), ("South",)], [("North",), ("South",)]) == {("NORTH",): ("North",)}
    assert hs.unit_renames([("101",)], [(101,)]) == {("101",): (101,)}


def test_level_fields_cut_to_ten_letters_or_in_other_case(tmp_path):
    crops = crop_squares()
    vals = {LONG[0]: th.LEVEL1, LONG[1]: th.LEVEL2}
    gp = write(tmp_path / "b.gpkg", th.UNIT_BOXES, vals)
    sh = write(tmp_path / "short.shp", th.UNIT_BOXES, {"PROVINCE_N": th.LEVEL1, "SUBDISTRIC": th.LEVEL2})
    rps = [report(tmp_path / f"r{k}.gpkg", crops, harvest_classes(crops, step_rule(x))) for k, x in enumerate((400, 900))]
    _, _, o1 = run(tmp_path, gp, LONG, rps[0], D1, "s1.xlsx")
    _, _, good = run(tmp_path, gp, LONG, rps[1], D2, "good.xlsx", o1)
    for levels in (["PROVINCE_N", "SUBDISTRIC"], LONG, ["province_name", "subdistrict"]):
        (tmp_path / "x").mkdir(exist_ok=True)
        _, txt, got = run(tmp_path / "x", sh, levels, rps[1], D2, "s2.xlsx", o1, season_titles=True)
        assert any("is written 'SUBDISTRICT' in the previous workbook" in x for x in lines(txt, "FIXED")), txt
        assert th.stats_table(got)[1] == th.stats_table(good)[1]
    # two fields cut to the same letters: not guessed
    assert hs.match_field("SUBDISTRICT_EN", ["SUBDISTRIC", "SUBDISTR_1"]) is None
    assert hs.match_field("SUBDISTRICT", ["SUBDISTRIC", "x"]) == "SUBDISTRIC" and hs.match_field("zone", ["ZONE"]) == "ZONE"
    assert not hs.same_levels(["region", "block"], ["block", "region"])


@pytest.mark.parametrize("enc", ["utf-8", "cp874"])
def test_thai_names_without_their_code_page(tmp_path, enc):
    crops = crop_squares()
    r = report(tmp_path / "r.gpkg", crops, harvest_classes(crops, step_rule(700)))
    good = write(tmp_path / "g.gpkg", th.UNIT_BOXES, {"unit": THAI})
    _, _, want = run(tmp_path, good, ["unit"], r, D1, "g.xlsx")
    path = tmp_path / "t.shp"
    hs.pyogrio.raw.write(str(path), geometry=shapely.to_wkb(np.array(th.UNIT_BOXES, dtype=object)),
                         field_data=[np.array(THAI, dtype=object)], fields=["unit"], geometry_type="Polygon", crs=th.CRS,
                         encoding=enc)
    path.with_suffix(".cpg").unlink()
    (tmp_path / "x").mkdir()
    _, txt, got = run(tmp_path / "x", path, ["unit"], r, D1, "t.xlsx")
    assert {x[0] for x in th.stats_table(got)[1]} == set(THAI) | {"Totals"}
    same_table(got, want)
    assert len([x for x in lines(txt, "FIXED") if "wrong code page" in x]) == 1, txt


def test_latin_names_are_never_changed():
    for col in (["Müller", "Café"], ["North"], [None, "a"], THAI):
        a = np.array(col, dtype=object)
        assert hs.thai_text(a)[1] is None and list(hs.thai_text(a)[0]) == col


def test_a_survey_added_in_an_incremental_season(tmp_path):
    bp, fp = boundary(tmp_path / "b.gpkg"), tf.field_layer(tmp_path / "fields.gpkg")
    rps = tf.reports(tmp_path, incremental=True)
    _, _, good = tf.chain(tmp_path, bp, rps, "good", fp)
    _, _, o = tf.chain(tmp_path, bp, rps[:2], "plain")
    (tmp_path / "x").mkdir()
    res, txt, got = run(tmp_path / "x", bp, LV, rps[2], tf.DATES[2], "s.xlsx", o, fields=fp)
    assert any("the previous workbook has no field data" in x for x in lines(txt, "FIXED"))
    assert res["fields"]["check_ok"]
    a, b = tf.field_table(got), tf.field_table(good)
    assert a[1] == b[1] and a[2].keys() == b[2].keys()
    for k in a[2]:
        assert all(x == y or abs(x - y) < 1e-6 for x, y in zip(a[2][k], b[2][k])), k


def test_more_rows_than_a_sheet_holds(tmp_path, monkeypatch):
    bp = write(tmp_path / "b.gpkg", [B(20 * i, 0, 20 * i + 20, 2000) for i in range(100)], {"unit": [f"U{i}" for i in range(100)]})
    crops = crop_squares()
    r = report(tmp_path / "r.gpkg", crops, harvest_classes(crops, step_rule(700)))
    monkeypatch.setattr(hs.pc, "EXCEL_ROWS", 100)
    with pytest.raises(hs.UserError, match="100 units do not fit on an Excel sheet.*Use a bigger level"):
        run(tmp_path, bp, ["unit"], r, D1, "s.xlsx")
    assert not (tmp_path / "s.xlsx").exists()
