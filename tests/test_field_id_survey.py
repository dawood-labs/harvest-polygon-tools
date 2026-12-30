"""Tests for the field id of a field survey (one column, or two columns when the id starts again in each group) and
for a field survey given as the boundary layer (harvest_stats_excel.py).

Synthetic data only: square fields of 100 x 100 m in two groups ('mills') far apart, one crop square of 90 x 90 m in
every field. The expected numbers are written here on their own from that layout.
"""
import openpyxl
import pytest
import shapely.affinity

import harvest_stats_excel as hs
from test_field_sheet import sheet_cells
from test_harvest_stats_excel import ACRE, B, cli, close, report, run, stats_table, typed, write

N_PER_MILL = 110                      # 2 x 110 = 220 polygons: enough to look like a field survey
MILLS = (("M1", 0), ("M2", 5000))     # name, x offset (m): the mills lie 5 km apart
D1, D2 = "2026-01-05", "2026-01-15"
CROP = 90 * 90 / ACRE                 # crop of every field (acres)


def field_xy(mill_x, fid):
    """Lower-left corner (local metres) of a field: 11 fields per row, 50 m apart."""
    i, j = (fid - 1) % 11, (fid - 1) // 11
    return mill_x + 150 * i, 150 * j


def field_box(mill_x, fid):
    x, y = field_xy(mill_x, fid)
    return B(x, y, x + 100, y + 100)


def crop_box(mill_x, fid):
    x, y = field_xy(mill_x, fid)
    return B(x + 5, y + 5, x + 95, y + 95)


def harvested_on(mill, fid):
    """0 = harvested by the first report, 1 = by the second, 2 = not harvested (differs between the mills, so
    fields of the two mills merged into one row would show)."""
    return (fid + (1 if mill == "M2" else 0)) % 3


def survey(path, with_mill=True):
    """field_id starts again at 1 in each mill; 'variety' differs from field to field; 'area' has decimals.
    with_mill=False: no mill column and the same variety for both fields of an id (so only the distance of 5 km
    tells them apart)."""
    geoms, cols = [], {"field_id": [], "variety": [], "area": []}
    if with_mill:
        cols["mill"] = []
    for mill, x in MILLS:
        for fid in range(1, N_PER_MILL + 1):
            geoms.append(field_box(x, fid))
            cols["field_id"].append(fid)
            shift = 7 if mill == "M2" and with_mill else 0       # without the mill: the same in both places
            cols["variety"].append(f"V{(fid + shift) % 5}")
            cols["area"].append(1.0 + fid / 7.0)
            if with_mill:
                cols["mill"].append(mill)
    return write(path, geoms, cols)


def reports(d):
    """Report 1 holds every crop square; report 2 (incremental) only the ones remaining after report 1."""
    g1, c1, g2, c2 = [], [], [], []
    for mill, x in MILLS:
        for fid in range(1, N_PER_MILL + 1):
            h = harvested_on(mill, fid)
            g1.append(crop_box(x, fid))
            c1.append(82 if h == 0 else 81)
            if h != 0:
                g2.append(crop_box(x, fid))
                c2.append(82 if h == 1 else 81)
    return report(d / f"r_{D1}.gpkg", g1, c1), report(d / f"r_{D2}.gpkg", g2, c2)


def admin(path):
    return write(path, [B(-100, -100, 2000, 2000), B(4900, -100, 7000, 2000)], {"region": ["West", "East"]})


def field_rows(out):
    ws = openpyxl.load_workbook(out, data_only=True)[hs.FIELD_SHEET]
    rows = list(ws.iter_rows(values_only=True))
    hr = next(i for i, r in enumerate(rows) if r[0] in ("mill", "field_id", hs.POLY_ID))
    body = [r for r in rows[hr + 1:] if r[0] not in ("Totals", hs.F_OUTSIDE)]
    return list(rows[hr]), body, ws


# ---------------------------------------------------------------- the id rule
def test_id_that_starts_again_in_each_mill_gives_a_pair(tmp_path):
    sp = survey(tmp_path / "survey.gpkg")
    src = hs.read_field_layer(sp)
    assert not hs.id_check(src, ["field_id"])["ok"]                       # 110 ids, each in two places
    assert hs.pick_field_id(src) == (None, [])                            # 'area' (decimals) is never the id
    assert hs.find_field_id(src) == (["mill", "field_id"], [])
    assert hs.id_check(src, ["mill", "field_id"]) == {"ids": 220, "multi": 0, "doubtful": 0, "ok": True}


def test_pair_one_row_per_polygon_and_history_over_two_reports(tmp_path):
    sp, bp = survey(tmp_path / "survey.gpkg"), admin(tmp_path / "admin.gpkg")
    r1, r2 = reports(tmp_path)
    res1, txt1, o1 = run(tmp_path, bp, ["region"], r1, D1, "s1.xlsx", fields=sp)
    res2, txt2, o2 = run(tmp_path, bp, ["region"], r2, D2, "s2.xlsx", o1)
    assert res2["kind"] == "incremental" and res2["fields"]["check_ok"] and res2["fields"]["fields"] == 220
    assert "probably" not in txt1 + txt2
    header, body, ws = field_rows(o2)
    assert header[:2] == ["mill", "field_id"] and len(body) == 220
    assert len({(r[0], r[1]) for r in body}) == 220
    assert ws.freeze_panes == "C6"                                        # both id columns stay in view
    col = {h: i for i, h in enumerate(header)}
    for r in body:
        h = harvested_on(r[0], r[1])
        assert close(r[col["Crop Area in Field"]], CROP, 1e-9)
        assert close(r[col["Survey Area"]], 100 * 100 / ACRE, 1e-9)
        assert close(r[col[f"Crop Harvested on {hs.dmy(D1)}"]], CROP if h == 0 else 0.0, 1e-9)
        assert close(r[col[f"Crop Harvested on {hs.dmy(D2)}"]], CROP if h == 1 else 0.0, 1e-9)
        assert r[col["Harvest Status"]] == ("Not Harvested" if h == 2 else "Harvested")
    meta, _, _, fvalues = hs.read_previous_all(o2)
    assert meta["fields"]["id"] == ["mill", "field_id"] and ("M2", 7) in fvalues
    # the id must stay the same for the season
    with pytest.raises(hs.UserError, match="must stay the same for the whole season"):
        run(tmp_path, bp, ["region"], r2, "2026-01-25", "s3.xlsx", o2, field_id="field_id")
    assert hs.id_match_key(("M2", 7)) == hs.id_match_key(("m2", "7.0"))


def test_genuine_multi_polygon_field_stays_one_row(tmp_path):
    """A field drawn as two touching polygons with the same attributes keeps its single id column; the same
    polygons far apart and in different mills make the pair."""
    geoms, ids, mills = [], [], []
    for fid in range(1, 31):
        geoms.append(field_box(0, fid))
        ids.append(fid)
        mills.append("M1")
        if fid <= 10:                                                   # 10 fields of two touching halves
            x, y = field_xy(0, fid)
            geoms.append(B(x + 100, y, x + 140, y + 100))
            ids.append(fid)
            mills.append("M1")
    sp = write(tmp_path / "multi.gpkg", geoms, {"field_id": ids, "mill": mills})
    src = hs.read_field_layer(sp)
    chk = hs.id_check(src, ["field_id"])
    assert chk == {"ids": 30, "multi": 10, "doubtful": 0, "ok": True} and hs.find_field_id(src)[0] == ["field_id"]
    rp = report(tmp_path / "r.gpkg", [crop_box(0, f) for f in range(1, 31)], [81] * 30)
    bp = admin(tmp_path / "admin.gpkg")
    res, txt, out = run(tmp_path, bp, ["region"], rp, D1, "m.xlsx", fields=sp)
    header, body, _ = field_rows(out)
    assert header[0] == "field_id" and len(body) == 30 and "WARNING: field survey" not in txt
    assert "10 field ids are drawn as several polygons" in " ".join(txt.split())
    # the second halves moved 3 km away into another mill: no longer one field each
    far = [g if k < 1 or ids[k] != ids[k - 1] else shapely.affinity.translate(g, 3000, 0)
           for k, g in enumerate(geoms)]
    mills2 = [m if k < 1 or ids[k] != ids[k - 1] else "M2" for k, m in enumerate(mills)]
    sp2 = write(tmp_path / "far.gpkg", far, {"field_id": ids, "mill": mills2})
    src2 = hs.read_field_layer(sp2)
    assert hs.id_check(src2, ["field_id"])["doubtful"] == 10 and hs.find_field_id(src2)[0] == ["mill", "field_id"]


def test_nothing_identifies_the_fields_flag_error_and_one_question(tmp_path, monkeypatch, capsys, _state_dir):
    sp = survey(tmp_path / "nomill.gpkg", with_mill=False)
    src = hs.read_field_layer(sp)
    assert hs.find_field_id(src) == (None, [])
    bp = admin(tmp_path / "admin.gpkg")
    r1, _ = reports(tmp_path)
    code, txt = cli(["--boundary", str(bp), "--levels", "region", "--report", str(r1), "--fields", str(sp),
                     "--out", str(tmp_path / "x.xlsx")])
    flat = " ".join(txt.split())
    assert code == 2 and "no column and no pair of columns is clearly the field id" in flat
    assert "--field-id GROUP_COLUMN,ID_COLUMN" in flat
    # question mode: one question; 0 = each polygon is one field
    left = typed(monkeypatch, [str(bp), "", str(r1), "", "", str(sp), "0", "", "32631", "", str(tmp_path), "q",
                               "", "", ""])
    hs.main(["--ask"])
    text = capsys.readouterr().out
    assert list(left) == [], text
    assert "no column and no pair of columns tells the fields apart" in text
    assert "or 0 when each polygon is one field (numbered in file order)" in text
    header, body, _ = field_rows(tmp_path / "q.xlsx")
    assert header[0] == hs.POLY_ID and [r[0] for r in body] == list(range(1, 221))


def test_field_id_flag_with_two_columns_and_a_warning_for_a_bad_column(tmp_path):
    sp, bp = survey(tmp_path / "survey.gpkg"), admin(tmp_path / "admin.gpkg")
    r1, _ = reports(tmp_path)
    code, txt = cli(["--boundary", str(bp), "--levels", "region", "--report", str(r1), "--fields", str(sp),
                     "--field-id", "MILL,field_id", "--out", str(tmp_path / "a.xlsx")])
    assert code == 0, txt
    header, body, _ = field_rows(tmp_path / "a.xlsx")
    assert header[:2] == ["mill", "field_id"] and len(body) == 220
    code, txt = cli(["--boundary", str(bp), "--levels", "region", "--report", str(r1), "--fields", str(sp),
                     "--field-id", "field_id", "--out", str(tmp_path / "b.xlsx")])
    flat = " ".join(txt.split())
    assert code == 0, txt
    assert "WARNING: field survey: the id column field_id probably does not identify the fields: 110 of the 110 " \
           "ids drawn as several polygons look like different fields" in flat
    assert "--field-id GROUP_COLUMN,ID_COLUMN" in flat
    assert len(field_rows(tmp_path / "b.xlsx")[1]) == 110                  # what the user asked for, warned
    code, txt = cli(["--boundary", str(bp), "--levels", "region", "--report", str(r1), "--fields", str(sp),
                     "--field-id", "mill,nothing", "--out", str(tmp_path / "c.xlsx")])
    assert code == 2 and "has no column 'nothing'" in txt


# ---------------------------------------------------------------- the field survey given as the boundary
def test_looks_like_survey(tmp_path):
    assert hs.looks_like_survey(hs.read_field_layer(survey(tmp_path / "survey.gpkg")))
    big = [B(1000 * i, 1000 * j, 1000 * i + 1000, 1000 * j + 1000) for i in range(15) for j in range(14)]
    ap = write(tmp_path / "districts.gpkg", big, {"district": [f"D{k}" for k in range(len(big))]})
    assert not hs.looks_like_survey(hs.read_field_layer(ap))              # 210 units of 1 km2: not fields


def test_survey_as_boundary_question_mode_equals_flag_mode(tmp_path, monkeypatch, capsys, _state_dir):
    sp = survey(tmp_path / "survey.gpkg")
    r1, _ = reports(tmp_path)
    (tmp_path / "q").mkdir()
    (tmp_path / "f").mkdir()
    left = typed(monkeypatch, [str(sp), "", "", str(r1), "", "", "32631", "", str(tmp_path / "q"), "s", "", "", ""])
    hs.main(["--ask"])
    text = capsys.readouterr().out
    assert list(left) == [], text
    assert "   This layer looks like a field survey (220 fields, id: mill + field_id).\n" \
           "   Make the field-wise workbook, one row per field? [Y/n]: " in text
    assert "How many levels" not in text and "5b)" not in text
    assert "Columns carried into the sheet (2): variety, area" in text
    code, txt = cli(["--boundary", str(sp), "--fields", str(sp), "--report", str(r1), "--utm", "32631",
                     "--out", str(tmp_path / "f" / "s.xlsx")])
    assert code == 0, txt
    assert "levels = the field id (mill > field_id)" in " ".join(txt.split())
    q, f = sheet_cells(tmp_path / "q" / "s.xlsx"), sheet_cells(tmp_path / "f" / "s.xlsx")
    assert q == f
    h, stats, _ = stats_table(tmp_path / "f" / "s.xlsx")
    assert h[:2] == ("mill", "field_id") and len([r for r in stats if r[0] in ("M1", "M2")]) == 220
    # the Dashboard charts the first level (2 mills), not the 220 fields
    cd = openpyxl.load_workbook(tmp_path / "f" / "s.xlsx", data_only=True)["Chart data"]
    assert cd.cell(4, 1).value == "mill" and {cd.cell(5, 1).value, cd.cell(6, 1).value} == {"M1", "M2"}
    assert cd.cell(7, 1).value is None


def test_survey_as_boundary_answer_no_gives_the_old_questions(tmp_path, monkeypatch, capsys, _state_dir):
    sp = survey(tmp_path / "survey.gpkg")
    r1, _ = reports(tmp_path)
    left = typed(monkeypatch, [str(sp), "n", "2", "mill", "", "field_id", "", str(r1), "", "", "", "32631", "",
                               str(tmp_path), "s", "", "", ""])
    hs.main(["--ask"])
    text = capsys.readouterr().out
    assert list(left) == [], text
    assert "A level is a column whose values make the rows, e.g. province, district. Most workbooks have 1 to 4." \
        in text
    assert "2) How many levels do you want statistics for? [1]: " in text
    assert "5b) Field survey layer for a field-wise sheet (Enter = none): " in text
    assert hs.FIELD_SHEET not in openpyxl.load_workbook(tmp_path / "s.xlsx").sheetnames


def test_too_many_levels_are_asked_again(monkeypatch, capsys):
    fields = [(f"c{i}", 3) for i in range(1, 21)]
    left = typed(monkeypatch, ["20", "1", "c1", ""])
    levels = hs.ask_levels(fields, {})
    text = capsys.readouterr().out
    assert list(left) == [] and levels == [{"field": "c1", "title": "c1"}]
    assert "20 levels is too many: a level is one column whose values make the rows" in text
    assert "Type a number from 1 to 6; most workbooks have 1 to 4." in text
