"""Tests for the sheet 'Field data' of harvest_stats_excel.py (one row per field id of a field survey layer).

Synthetic data only, made with the helpers of test_harvest_stats_excel.py. Every number of the sheet is compared with
a hand computation written here on its own: plain shapely, the union of the polygons of each field id, intersected
with every crop square; the status and the dates follow the written rule.
"""
import datetime as dt
import importlib.util
import math
import shutil
import subprocess
import sys
from pathlib import Path

import openpyxl
import pytest

import harvest_stats_excel as hs
from test_harvest_stats_excel import (ACRE, B, boundary, cli, close, crop_squares, harvest_classes, quiet, report,
                                      run, stats_table, step_rule, typed, write)

DATES = ["2026-01-05", "2026-01-15", "2026-01-25"]
LIMITS = [400, 900, 1500]            # report k: crop squares left of x = limit are harvested (82)
# (field id, polygon, zone, variety); FE and FF are drawn as two polygons (FE: overlapping, different zones)
FIELDS = [("FA", B(0, 0, 300, 300), "Z1", "V1"),
          ("FB", B(700, 0, 1100, 300), "Z1", "V2"),
          ("FC", B(1600, 0, 2000, 300), "Z2", "V1"),
          ("FD", B(3000, 3000, 3100, 3100), "Z3", "V3"),          # no crop, outside every boundary unit
          ("FE", B(0, 1000, 300, 1300), "Z4", "V1"),
          ("FE", B(200, 1000, 600, 1300), "Z5", "V1"),           # the larger polygon of FE: its zone is taken
          ("FF", B(1200, 1200, 1400, 1400), "Z6", "V2"),
          ("FF", B(1400, 1200, 1600, 1400), "Z6", "V2")]
IDS = ["FA", "FB", "FC", "FD", "FE", "FF"]


def field_layer(path, rows=FIELDS, id_name="field_id"):
    return write(path, [r[1] for r in rows], {id_name: [r[0] for r in rows], "zone": [r[2] for r in rows],
                                              "variety": [r[3] for r in rows], "layer": ["x"] * len(rows),
                                              "note": [None] * len(rows)})


def reports(d, incremental=False):
    """Three reports of the crop squares; incremental = each one holds only the squares that remained before."""
    crops = crop_squares()
    out, left = [], crops
    for k, limit in enumerate(LIMITS):
        geoms = left if incremental else crops
        out.append(report(Path(d) / f"r{'i' if incremental else 'c'}_{DATES[k]}.gpkg", geoms,
                          harvest_classes(geoms, step_rule(limit))))
        left = [g for g in left if g.centroid.x - 500000.0 >= limit]
    return out


def chain(d, bp, rps, name, fields=None, **kw):
    prev, res = None, None
    for k, rp in enumerate(rps):
        res, txt, out = run(d, bp, ["region", "block"], rp, DATES[k], f"{name}{k}.xlsx", prev, fields=fields, **kw)
        prev = out
    return res, txt, out


def field_table(out):
    """(note lines, header, {first cell: row}, outside row, totals row) of the sheet 'Field data'."""
    ws = openpyxl.load_workbook(out, data_only=True)[hs.FIELD_SHEET]
    rows = list(ws.iter_rows(values_only=True))
    hr = next(i for i, r in enumerate(rows) if r[0] in ("field_id", "fid", "plot_id", "name"))
    body = rows[hr + 1:]
    by = {r[0]: r for r in body if r[0] not in ("Totals", hs.F_OUTSIDE)}
    return [r[0] for r in rows[:hr]], list(rows[hr]), by, body[-2], body[-1], ws


def hand(rows=FIELDS):
    """Per field id and report: (crop, cumulative harvested) in acres, and the survey area, with plain shapely."""
    crops = crop_squares()
    unions = {}
    for fid, g, _, _ in rows:
        unions[fid] = g if fid not in unions else unions[fid].union(g)
    out = {}
    for fid, u in unions.items():
        per = []
        for limit in LIMITS:
            crop = harv = 0.0
            for sq in crops:
                a = sq.intersection(u).area / ACRE
                crop += a
                if sq.centroid.x - 500000.0 < limit:
                    harv += a
            per.append((crop, harv))
        out[fid] = {"survey": u.area / ACRE, "per": per}
    return out


def hand_status(per):
    """The written rule, computed here on its own: P = round(100 * harvested / crop) half up."""
    ps = [None if c <= 0 else math.floor(100 * h / c + 0.5) for c, h in per]
    if ps[-1] is None:
        return "No Sugarcane Detected", None, None
    status = "Not Harvested" if ps[-1] == 0 else "Harvested" if ps[-1] == 100 else "Being Harvested"
    start = next((DATES[i] for i, p in enumerate(ps) if p is not None and p >= 1), None)
    done = next((DATES[i] for i, p in enumerate(ps) if p == 100), None)
    as_date = lambda s: dt.datetime.fromisoformat(s) if s else None          # noqa: E731
    return (status, as_date(start) if status != "Not Harvested" else None,
            as_date(done) if status == "Harvested" else None)


def check_sheet(out, n_reports=3, levels=True):
    notes, header, by, outside, totals, ws = field_table(out)
    want = hand()
    last = hs.dmy(DATES[n_reports - 1])
    lv = ["region", "block"] if levels else []
    first = 3 - n_reports
    assert header == (["field_id", "zone", "variety"] + lv + ["Survey Area", "Crop Area in Field"]
                      + [f"Crop Harvested on {hs.dmy(d)}" for d in DATES[first:]]
                      + [f"Total Harvested Crop ({last})", f"Total Remaining Crop ({last})",
                         f"Total Harvested Crop % ({last})", f"Total Remaining Crop % ({last})",
                         "Harvest Status", "Harvest Start Date", "Harvest Completion Date"])
    assert sorted(by) == IDS
    col = {h: i for i, h in enumerate(header)}
    for fid in IDS:
        r, w = by[fid], want[fid]
        crop, harv = w["per"][-1]
        assert close(r[col["Survey Area"]], w["survey"], 1e-6), fid
        assert close(r[col["Crop Area in Field"]], crop, 1e-6), fid
        cum = [h for _, h in w["per"]]
        for i, d in enumerate(DATES[first:], first):
            got = r[col[f"Crop Harvested on {hs.dmy(d)}"]]
            assert close(got, cum[i] - (cum[i - 1] if i > first else 0.0), 1e-6), (fid, d)
        assert close(r[col[f"Total Harvested Crop ({last})"]], harv, 1e-6)
        assert close(r[col[f"Total Remaining Crop ({last})"]], crop - harv, 1e-6)
        if crop > 0:
            assert close(r[col[f"Total Harvested Crop % ({last})"]], harv / crop, 1e-9)
        status, start, done = hand_status(w["per"][first:] if first else w["per"])
        assert (r[col["Harvest Status"]], r[col["Harvest Start Date"]], r[col["Harvest Completion Date"]]) == \
            (status, start, done), fid
    # crop outside every field: its own row; fields + outside = the whole report
    whole = sum(sq.area for sq in crop_squares()) / ACRE
    in_fields = sum(w["per"][-1][0] for w in want.values())
    assert outside[0] == hs.F_OUTSIDE and close(outside[col["Crop Area in Field"]], whole - in_fields, 1e-6)
    assert totals[0] == "Totals" and close(totals[col["Crop Area in Field"]], whole, 1e-6)
    assert totals[col["Harvest Status"]] is None
    assert close(totals[col["Survey Area"]], sum(w["survey"] for w in want.values()), 1e-6)
    return notes, header, by, ws


# ---------------------------------------------------------------- numbers, status and dates
def test_field_sheet_equals_hand_computation_cumulative_and_incremental(tmp_path):
    bp = boundary(tmp_path / "b.gpkg")
    fp = field_layer(tmp_path / "fields.gpkg")
    res_c, txt_c, out_c = chain(tmp_path, bp, reports(tmp_path), "c", fp)
    res_i, txt_i, out_i = chain(tmp_path, bp, reports(tmp_path, incremental=True), "i", fp)
    assert res_i["kind"] == "incremental" and res_c["kind"] == "cumulative"
    _, _, by_c, ws = check_sheet(out_c)
    _, _, by_i, _ = check_sheet(out_i)
    for fid in IDS:                                       # the same sheet from both kinds of reports
        for a, b in zip(by_c[fid], by_i[fid]):
            assert a == b or (isinstance(a, float) and close(a, b, 1e-6)), fid
    statuses = {r[-3] for r in by_c.values()}
    assert statuses == {"Harvested", "Being Harvested", "Not Harvested", "No Sugarcane Detected"}
    for res, txt in ((res_c, txt_c), (res_i, txt_i)):
        f = res["fields"]
        assert f["check_ok"] and f["fields"] == 6 and f["no_crop"] == 1
        assert f["status"] == {"Harvested": 3, "Being Harvested": 1, "Not Harvested": 1, "No Sugarcane Detected": 1,
                               "Not in the field survey": 0}
        assert f["cross_ok"]
        assert "Field data check" in txt and "(outside the field survey)" in txt
    assert "+ harvested before this report (carried over)" in txt_i.split("Field data check")[1]
    # layout: after Stats, visible, frozen, filtered, real dates
    wb = openpyxl.load_workbook(out_c, data_only=True)
    assert wb.sheetnames == ["Dashboard", "Stats", hs.FIELD_SHEET, "Pivot", "Chart data", hs.DATA_SHEET]
    assert wb[hs.FIELD_SHEET].sheet_state == "visible"
    hr = 6                                                # 4 note lines, then the header in row 5: data from row 6
    assert ws.freeze_panes == f"B{hr}" and ws.auto_filter.ref.startswith(f"A{hr - 1}:")
    date_cells = [c for row in ws.iter_rows(min_row=hr) for c in row if isinstance(c.value, dt.datetime)]
    assert date_cells and all(c.number_format == "dd-mm-yyyy" for c in date_cells)


def test_level_columns_from_the_largest_share_and_a_field_outside_every_unit(tmp_path):
    bp = boundary(tmp_path / "b.gpkg")
    fp = field_layer(tmp_path / "fields.gpkg")
    res, txt, out = run(tmp_path, bp, ["region", "block"], reports(tmp_path)[0], DATES[0], "s.xlsx", fields=fp)
    _, header, by, _, _, _ = field_table(out)
    c1, c2 = header.index("region"), header.index("block")
    # FB (x 700-1100) lies 300 m in Block 1 and 100 m in Block 2 of the South: Block 1 holds the largest share
    assert (by["FB"][c1], by["FB"][c2]) == ("South", "Block 1")
    assert (by["FF"][c1], by["FF"][c2]) == ("North", "Block 2")
    assert (by["FD"][c1], by["FD"][c2]) == (hs.NO_VALUE, hs.NO_VALUE)       # outside every unit
    assert by["FE"][header.index("zone")] == "Z5"                             # from the larger polygon


def test_fields_that_are_the_boundary_layer_itself(tmp_path):
    rows = [(f"P{i}", g, z, "V") for i, (g, z) in enumerate(zip(
        [B(0, 0, 1000, 1000), B(1000, 0, 2000, 1000), B(0, 1000, 1000, 2000), B(1000, 1000, 2000, 2000)],
        ["South", "South", "North", "North"]))]
    fp = field_layer(tmp_path / "survey.gpkg", rows)
    rp = reports(tmp_path)[0]
    res, txt, out = run(tmp_path, fp, ["field_id"], rp, DATES[0], "s.xlsx", fields=fp)
    _, header, by, _, totals, _ = field_table(out)
    assert header[:4] == ["field_id", "zone", "variety", "Survey Area"]          # no level columns
    h, stats, _ = stats_table(out)
    srows = {r[0]: r for r in stats if r[0] not in ("Totals",)}
    for fid, r in by.items():                     # each row of Stats is one field: the same numbers
        assert close(r[header.index("Crop Area in Field")], srows[fid][1], 1e-9)
    _, _, plain = run(tmp_path, fp, ["field_id"], rp, DATES[0], "plain.xlsx")
    assert stats_table(plain)[1] == stats


# ---------------------------------------------------------------- the field layer as it comes
def test_several_polygons_per_id_and_notes(tmp_path):
    bp = boundary(tmp_path / "b.gpkg")
    fp = field_layer(tmp_path / "fields.gpkg", FIELDS + [(None, B(1800, 1800, 1900, 1900), "Z9", "V9")])
    res, txt, out = run(tmp_path, bp, ["region", "block"], reports(tmp_path)[0], DATES[0], "s.xlsx", fields=fp)
    flat = " ".join(txt.split())
    assert "2 field ids are drawn as several polygons (4 polygons)" in flat
    assert "1 of these ids has different attribute values in their polygons" in flat
    assert "1 polygon has no field id; together they are the row '(no value)'" in flat
    assert "polygons overlap each other (" in flat                         # FE's two polygons share 100 x 300 m
    _, header, by, _, _, _ = field_table(out)
    assert hs.NO_VALUE in by and "Polygons" not in header
    assert close(by["FE"][header.index("Survey Area")], 600 * 300 / ACRE, 1e-9)    # the overlap counted once
    assert "WARNING" not in txt


def test_field_id_picked_or_asked(tmp_path, monkeypatch, capsys, _state_dir):
    import numpy as np
    n = 4
    src = {"n": n, "fields": ["name", "zone", "field_id", "layer"],
           "cols": {"name": np.array(["a", "b", "c", "d"], dtype=object), "zone": np.array(["z"] * n, dtype=object),
                    "field_id": np.array(["a", "b", "c", "d"], dtype=object),
                    "layer": np.array(["x", "y", "z", "w"], dtype=object)}}
    assert hs.pick_field_id(src) == ("field_id", ["name", "field_id"])       # the same values: the id-named one
    cols, out = hs.default_field_columns(src, "field_id")
    assert cols == ["zone"] and out == {"made by GIS programs": ["layer"], "the same as the id": ["name"]}
    src = {"n": n, "fields": src["fields"],
           "cols": dict(src["cols"], name=np.array(["p", "q", "r", "s"], dtype=object))}
    assert hs.pick_field_id(src)[0] is None                                    # two different candidates
    # flag mode: a clear message; --field-id settles it
    bp = boundary(tmp_path / "b.gpkg")
    rows = [(f"F{i}", g, z, v) for i, (_, g, z, v) in enumerate(FIELDS)]
    fp = write(tmp_path / "two_ids.gpkg", [r[1] for r in rows], {"plot_id": [r[0] for r in rows],
                                                                 "farm_id": [r[2] + r[0] for r in rows],
                                                                 "zone": [r[2] for r in rows]})
    rp = report(tmp_path / "r_2026-01-05.gpkg", crop_squares(), harvest_classes(crop_squares(), step_rule(400)))
    with pytest.raises(hs.UserError, match=r"cannot tell which column of the field survey layer two_ids.gpkg holds "
                                           r"the field id: several columns could be the field id \(plot_id, farm_id\)"):
        run(tmp_path, bp, ["region", "block"], rp, DATES[0], "x.xlsx", fields=fp)
    code, txt = cli(["--boundary", str(bp), "--levels", "region,block", "--report", str(rp), "--fields", str(fp),
                     "--out", str(tmp_path / "x.xlsx")])
    assert code == 2 and "Give it with --field-id COLUMN" in txt
    code, txt = cli(["--boundary", str(bp), "--levels", "region,block", "--report", str(rp), "--fields", str(fp),
                     "--field-id", "plot_id", "--field-columns", "zone", "--out", str(tmp_path / "y.xlsx")])
    assert code == 0, txt
    _, header, by, _, _, _ = field_table(tmp_path / "y.xlsx")
    assert header[:3] == ["plot_id", "zone", "region"] and len(by) == len(rows)
    code, txt = cli(["--boundary", str(bp), "--levels", "region,block", "--report", str(rp), "--fields", str(fp),
                     "--field-id", "plot_id", "--field-columns", "zone,nothing", "--out", str(tmp_path / "z.xlsx")])
    assert code == 2 and "has no column 'nothing'" in txt
    # question mode: one question for the id (only because it is not clear) and one for the columns
    (_state_dir / "last_run_stats.json").unlink()                   # a new season: no "add the next report?"
    left = typed(monkeypatch, [str(bp), "2", "region", "", "", str(rp), "", "",      # boundary .. first report
                               str(fp), "1",                                         # field survey, id = plot_id
                               "farm_id",                                            # leave farm_id out
                               "32631", "", str(tmp_path), "q", "", "", ""])
    hs.main(["--ask"])
    text = capsys.readouterr().out
    assert list(left) == [], text
    assert "5b) Field survey layer for a field-wise sheet (Enter = none):" in text
    assert "The tool cannot tell which column holds the field id (plot_id, farm_id could all be it)" in text
    assert "Columns carried into the sheet (2): farm_id, zone" in text
    _, header, _, _, _, _ = field_table(tmp_path / "q.xlsx")
    assert header[:3] == ["plot_id", "zone", "region"]


# ---------------------------------------------------------------- history from report to report
def test_previous_workbook_without_field_data(tmp_path):
    bp = boundary(tmp_path / "b.gpkg")
    fp = field_layer(tmp_path / "fields.gpkg")
    rps = reports(tmp_path)
    _, _, o1 = run(tmp_path, bp, ["region", "block"], rps[0], DATES[0], "s1.xlsx")
    res, txt, o2 = run(tmp_path, bp, ["region", "block"], rps[1], DATES[1], "s2.xlsx", o1, fields=fp)
    flat = " ".join(txt.split())
    assert "WARNING: the previous workbook has no field data: the sheet 'Field data' starts with this report " \
           "(15-01-2026)" in flat
    notes, header, by, _, _, _ = field_table(o2)
    assert any("The previous workbook had no field data" in t for t in notes)
    assert "Crop Harvested on 05-01-2026" not in header and "Crop Harvested on 15-01-2026" in header
    # FA was fully harvested on 05-01; the sheet knows it only from 15-01 on, so both dates are 15-01
    assert by["FA"][-3:] == ("Harvested", dt.datetime(2026, 1, 15), dt.datetime(2026, 1, 15))
    assert res["fields"]["check_ok"] and res["fields"]["first_date"] == DATES[1]
    # the next report goes on with the stored layer and keeps the start of the sheet
    res3, txt3, o3 = run(tmp_path, bp, ["region", "block"], rps[2], DATES[2], "s3.xlsx", o2)
    assert "the field survey layer of the previous workbook is used" in " ".join(txt3.split())
    _, header3, by3, _, _, _ = field_table(o3)
    assert "Crop Harvested on 15-01-2026" in header3 and "Crop Harvested on 05-01-2026" not in header3
    assert by3["FB"][-3:] == ("Harvested", dt.datetime(2026, 1, 15), dt.datetime(2026, 1, 25))
    meta, values, _, fvalues = hs.read_previous_all(o3)
    assert meta["fields"]["first_date"] == DATES[1] and set(d for v in fvalues.values() for d in v) == set(DATES[1:])


def test_next_report_asks_nothing_new_and_missing_or_changed_layer(tmp_path, monkeypatch, capsys):
    bp = boundary(tmp_path / "b.gpkg")
    fp = field_layer(tmp_path / "fields.gpkg")
    rps = reports(tmp_path)
    run(tmp_path, bp, ["region", "block"], rps[0], DATES[0], "one.xlsx", fields=fp)
    # the short way: the same answers as a season without fields
    left = typed(monkeypatch, ["", str(rps[1]), "", str(tmp_path), "two", "", "", "", ""])     # Start, kind, close
    hs.main(["--ask"])
    text = capsys.readouterr().out
    assert list(left) == [], text
    assert f"fields      : {fp} (id column field_id)" in text
    _, header, _, _, _, _ = field_table(tmp_path / "two.xlsx")
    assert "Crop Harvested on 15-01-2026" in header
    # the field layer is moved away: flag mode stops with a clear message, the short way asks for its new place
    moved = tmp_path / "moved"
    moved.mkdir()
    shutil.move(str(fp), str(moved / fp.name))
    code, txt = cli(["--boundary", str(bp), "--levels", "region,block", "--report", str(rps[2]), "--previous",
                     str(tmp_path / "two.xlsx"), "--out", str(tmp_path / "x.xlsx")])
    flat = " ".join(txt.split())
    assert code == 2 and "the previous workbook has the sheet 'Field data', made from the field survey layer " \
                         "fields.gpkg, but that file is not found any more at" in flat and "Give the field" in flat
    left = typed(monkeypatch, ["", str(moved / fp.name), str(rps[2]), "", str(tmp_path), "three", "", "", "", ""])
    hs.main(["--ask"])
    text = capsys.readouterr().out
    assert list(left) == [], text
    assert "but that file is not found any more at" in " ".join(text.split())
    _, _, by, _, _, _ = field_table(tmp_path / "three.xlsx")
    assert by["FB"][-3:] == ("Harvested", dt.datetime(2026, 1, 15), dt.datetime(2026, 1, 25))
    # a changed field layer (one field more, one gone): a WARNING, fields matched by id
    rows = [r for r in FIELDS if r[0] != "FC"] + [("FG", B(1700, 1700, 1900, 1900), "Z7", "V1")]
    changed = field_layer(tmp_path / "changed.gpkg", rows)
    rp4 = report(tmp_path / "r_2026-02-05.gpkg", crop_squares(), harvest_classes(crop_squares(), step_rule(1700)))
    res, txt, o4 = run(tmp_path, bp, ["region", "block"], rp4, "2026-02-05", "four.xlsx", tmp_path / "three.xlsx",
                       fields=changed)
    flat = " ".join(txt.split())
    assert "the field survey layer is not the same file as for the previous report" in flat
    assert "1 field id of the previous workbook is not in the field survey layer any more" in flat
    _, _, by4, _, _, _ = field_table(o4)
    assert "FC" in by4 and "FG" in by4 and res["fields"]["check_ok"]
    with pytest.raises(hs.UserError, match="must stay the same for the whole season"):
        run(tmp_path, bp, ["region", "block"], rp4, "2026-02-05", "five.xlsx", tmp_path / "three.xlsx",
            fields=changed, field_id="zone")


def test_hidden_field_data_is_protected_and_old_workbooks_read(tmp_path):
    bp = boundary(tmp_path / "b.gpkg")
    fp = field_layer(tmp_path / "fields.gpkg")
    rp = reports(tmp_path)[0]
    _, _, plain = run(tmp_path, bp, ["region", "block"], rp, DATES[0], "plain.xlsx")
    meta, values, _, fvalues = hs.read_previous_all(plain)                    # an old-format workbook
    assert fvalues is None and "fields" not in meta and meta["format_version"] == 1
    _, _, out = run(tmp_path, bp, ["region", "block"], rp, DATES[0], "f.xlsx", fields=fp)
    meta, values2, _, fvalues = hs.read_previous_all(out)
    assert meta["format_version"] == hs.FIELD_FORMAT_VERSION and values2 == values
    assert set(fvalues) == {("FA",), ("FB",), ("FC",), ("FE",), ("FF",), hs.OUTSIDE_KEY}
    wb = openpyxl.load_workbook(out)
    ws = wb[hs.DATA_SHEET]
    rows = [r for r in ws.iter_rows() if r[0].value == "f"]
    assert len(rows) == 6                                                     # one hidden row per field
    rows[0][2].value = rows[0][2].value.replace("1", "2", 1)                  # one field number changed by hand
    wb.save(tmp_path / "edited.xlsx")
    with pytest.raises(hs.UserError, match="damaged"):
        hs.read_previous(tmp_path / "edited.xlsx")


def test_a_date_that_does_not_exist_in_the_field_layer(tmp_path):
    import geopandas as gpd
    import pandas as pd
    g = gpd.GeoDataFrame({"field_id": IDS[:3], "planted": pd.to_datetime(["2026-01-07"] * 3),
                          "surveyed": pd.to_datetime(["2025-11-03", "2025-11-04", "2025-11-05"])},
                         geometry=[r[1] for r in FIELDS[:3]], crs="EPSG:32631")
    fp = tmp_path / "dated.shp"
    g.to_file(fp)
    raw = (tmp_path / "dated.dbf").read_bytes()
    (tmp_path / "dated.dbf").write_bytes(raw.replace(b"20260107", b"00000000"))
    bp = boundary(tmp_path / "b.gpkg")
    res, txt, out = run(tmp_path, bp, ["region", "block"], reports(tmp_path)[0], DATES[0], "s.xlsx", fields=fp,
                        field_columns=["planted", "surveyed"])
    _, header, by, _, _, _ = field_table(out)
    assert header[:3] == ["field_id", "planted", "surveyed"]
    assert by["FA"][1] is None and by["FA"][2] == dt.datetime(2025, 11, 3)


def test_report_overlaps_inside_a_field_are_warned(tmp_path):
    bp = boundary(tmp_path / "b.gpkg")
    fp = field_layer(tmp_path / "fields.gpkg")
    crops = crop_squares()
    extra = [B(0, 0, 300, 300)]                                   # the whole of FA once more, over its squares
    rp = report(tmp_path / "r.gpkg", crops + extra, harvest_classes(crops, step_rule(400)) + [81])
    res, txt, out = run(tmp_path, bp, ["region", "block"], rp, DATES[0], "s.xlsx", fields=fp)
    flat = " ".join(txt.split())                                  # counted once: no field holds more than its area
    assert "FIXED: polygons of the report overlap each other" in flat and "more crop in this report" not in flat
    assert res["fields"]["too_much"] == 0 and res["fields"]["check_ok"]


# ---------------------------------------------------------------- nothing changes without a field survey
PRE_FEATURE = "956858c"           # the version before the field sheet existed


def sheet_cells(path):
    wb = openpyxl.load_workbook(path)
    out = {}
    for ws in wb.worksheets:
        out[ws.title] = [[c.value for c in row] for row in ws.iter_rows()
                         if not (ws.title == hs.DATA_SHEET and row[0].value == "meta" and row[1].value == "written")]
    return out


def table_numbers(path):
    """What the reader sees in the table: titles, row names, areas (2 decimals) and shares. The version before the
    field sheet wrote typed numbers, titles in other words and an empty cell for no share; today's cells are formulas."""
    ws = openpyxl.load_workbook(path, data_only=True)["Stats"]
    rows = list(ws.iter_rows(min_row=3, values_only=True))
    return [[round(v, 6) if isinstance(v, (int, float)) else (v or None) for v in r] for r in rows]


def test_without_fields_the_workbook_is_as_before(tmp_path):
    """Protects: a season without a field survey is not touched by the field sheet. The numbers of the table and the
    stored history equal those of the version before it (the look of the workbook has been changed on purpose since:
    formulas, languages, 2 decimals), and a field survey changes nothing on the other sheets."""
    repo = Path(hs.__file__).resolve().parent
    try:
        src = subprocess.run(["git", "-C", str(repo), "show", f"{PRE_FEATURE}:harvest_stats_excel.py"],
                             capture_output=True, text=True, check=True).stdout
    except Exception:
        pytest.skip("the version before the field sheet is not available (no git history)")
    (tmp_path / "old").mkdir()
    old_file = tmp_path / "old" / "hs_old.py"
    old_file.write_text(src)
    spec = importlib.util.spec_from_file_location("hs_old", old_file)
    old = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(repo))
    spec.loader.exec_module(old)
    bp = boundary(tmp_path / "b.gpkg")
    rps = reports(tmp_path)
    prev_new = prev_old = None
    for d in ("new", "old_out", "wf", "nf"):              # the same file names in each folder (the Dashboard
        (tmp_path / d).mkdir()                            # names the previous workbook)
    for k, rp in enumerate(rps):
        lv = [{"field": "region", "title": "Region"}, {"field": "block", "title": "block"}]
        new_out, old_out = tmp_path / "new" / f"s{k}.xlsx", tmp_path / "old_out" / f"s{k}.xlsx"
        quiet(hs.run, bp, lv, rp, DATES[k], new_out, prev_new, utm="EPSG:32631", workers=2)
        quiet(old.run, bp, lv, rp, DATES[k], old_out, prev_old, utm="EPSG:32631", workers=2)
        assert table_numbers(new_out) == table_numbers(old_out)
        new_rows, old_rows = ([r for r in sheet_cells(x)[hs.DATA_SHEET] if r[0] == "v"] for x in (new_out, old_out))
        assert new_rows == old_rows and hs.FIELD_SHEET not in openpyxl.load_workbook(new_out).sheetnames
        prev_new, prev_old = new_out, old_out
    # ... and with a field survey, every other sheet is the same as without it
    fp = field_layer(tmp_path / "fields.gpkg")
    _, _, with_f = chain(tmp_path / "wf", bp, rps, "s", fp)
    a, b = sheet_cells(with_f), sheet_cells(chain(tmp_path / "nf", bp, rps, "s")[2])
    for name in ("Dashboard", "Stats", "Pivot", "Chart data"):
        assert a[name] == b[name], name
    assert [r for r in a[hs.DATA_SHEET] if r[0] == "v"] == [r for r in b[hs.DATA_SHEET] if r[0] == "v"]


def test_field_status_rule_edges():
    class T:                                                     # a Table3 stand-in: dates and (crop, harvested)
        def __init__(self, per):
            self.dates, self.per = DATES[:len(per)], per

        def at(self, key, d, code=None):
            c, h = self.per[self.dates.index(d)]
            return h if code == hs.HARVEST else c
    eps = 0.0005
    assert hs.field_status(T([(10, 0.04)]), None, eps) == ("Not Harvested", None, None)        # 0.4 % -> 0
    assert hs.field_status(T([(10, 0.05)]), None, eps)[0] == "Being Harvested"                  # 0.5 % -> 1
    assert hs.field_status(T([(10, 9.95)]), None, eps)[0] == "Harvested"                        # 99.5 % -> 100
    assert hs.field_status(T([(10, 9.94)]), None, eps)[0] == "Being Harvested"
    assert hs.field_status(T([(0.0001, 0.0)]), None, eps)[0] == "No Sugarcane Detected"
    # a report with less harvest than before: harvested stays harvested, so the first dates stay
    d = [dt.date.fromisoformat(x) for x in DATES]
    assert hs.field_status(T([(10, 10), (10, 9), (10, 10)]), None, eps) == ("Harvested", d[0], d[0])
    assert hs.field_status(T([(10, 5), (10, 0), (10, 2)]), None, eps) == ("Being Harvested", d[0], None)


# ---------------------------------------------------------------- cases found in review
def test_ids_written_another_way_keep_their_history(tmp_path):
    """An id saved as a number in one report and as text in the next, or in another letter case and order, is the
    same field: its history goes on."""
    bp = boundary(tmp_path / "b.gpkg")
    rps = reports(tmp_path)
    nums = [(101 + i, g, z, v) for i, (_, g, z, v) in enumerate(FIELDS[:3])]
    f1 = write(tmp_path / "f1.gpkg", [r[1] for r in nums], {"field_id": [r[0] for r in nums]})
    f2 = write(tmp_path / "f2.gpkg", [r[1] for r in nums[::-1]], {"field_id": [str(r[0]) + ".0" for r in nums[::-1]]})
    _, _, o1 = run(tmp_path, bp, ["region", "block"], rps[0], DATES[0], "s1.xlsx", fields=f1)
    res, txt, o2 = run(tmp_path, bp, ["region", "block"], rps[1], DATES[1], "s2.xlsx", o1, fields=f2)
    _, header, by, _, _, _ = field_table(o2)
    assert len(by) == 3 and "not in the field survey layer any more" not in txt and res["fields"]["check_ok"]
    fa = by["101.0"]
    assert fa[header.index("Crop Harvested on 05-01-2026")] > 0             # the first report is still there
    assert fa[-3:] == ("Harvested", dt.datetime(2026, 1, 5), dt.datetime(2026, 1, 5))
    up = [("FA", FIELDS[0][1]), ("fb", FIELDS[1][1])]
    g1 = write(tmp_path / "g1.gpkg", [g for _, g in up], {"field_id": [i for i, _ in up]})
    g2 = write(tmp_path / "g2.gpkg", [g for _, g in up[::-1]], {"field_id": ["FB", "fa"]})
    _, _, p1 = run(tmp_path, bp, ["region", "block"], rps[0], DATES[0], "c1.xlsx", fields=g1)
    _, _, p2 = run(tmp_path, bp, ["region", "block"], rps[1], DATES[1], "c2.xlsx", p1, fields=g2)
    _, _, by2, _, _, _ = field_table(p2)
    assert sorted(by2) == ["FB", "fa"] and by2["fa"][-3] == "Harvested"


def test_a_gone_id_is_marked_and_the_checks_hold(tmp_path):
    bp = boundary(tmp_path / "b.gpkg")
    fp = field_layer(tmp_path / "fields.gpkg")
    for incremental in (False, True):
        rps = reports(tmp_path, incremental)
        _, _, o1 = run(tmp_path, bp, ["region", "block"], rps[0], DATES[0], "g1.xlsx", fields=fp)
        _, _, o2 = run(tmp_path, bp, ["region", "block"], rps[1], DATES[1], "g2.xlsx", o1)
        renamed = field_layer(tmp_path / "renamed.gpkg", [("FB2" if r[0] == "FB" else r[0],) + r[1:] for r in FIELDS])
        res, txt, o3 = run(tmp_path, bp, ["region", "block"], rps[2], DATES[2], "g3.xlsx", o2, fields=renamed)
        _, header, by, _, _, _ = field_table(o3)
        assert by["FB"][-3:] == ("Not in the field survey", None, None)
        assert "with the status 'Not in the field survey' and no dates" in " ".join(txt.split())
        f = res["fields"]
        assert f["check_ok"] and f["cross_ok"] and f["status"]["Not in the field survey"] == 1


def test_late_start_with_an_incremental_report_is_refused(tmp_path):
    bp = boundary(tmp_path / "b.gpkg")
    fp = field_layer(tmp_path / "fields.gpkg")
    rps = reports(tmp_path, incremental=True)
    _, _, o1 = run(tmp_path, bp, ["region", "block"], rps[0], DATES[0], "s1.xlsx")
    rps[0].unlink()                              # (with the layer of the first report the tool counts the fields itself)
    with pytest.raises(hs.UserError, match="the previous workbook has no field data and this report is incremental"):
        run(tmp_path, bp, ["region", "block"], rps[1], DATES[1], "s2.xlsx", o1, fields=fp)


def test_the_field_check_can_fail(tmp_path, monkeypatch):
    """The check compares the sheet with the Stats totals of every date: a field number lost on the way is caught."""
    bp = boundary(tmp_path / "b.gpkg")
    fp = field_layer(tmp_path / "fields.gpkg")
    real = hs.field_history

    def losing(*a, **kw):
        fs = real(*a, **kw)
        fs["values"][("FA",)][DATES[0]][hs.HARVEST] -= 1.0
        return fs
    monkeypatch.setattr(hs, "field_history", losing)
    res, txt, out = run(tmp_path, bp, ["region", "block"], reports(tmp_path)[0], DATES[0], "s.xlsx", fields=fp)
    assert not res["fields"]["check_ok"] and not res["fields"]["cross_ok"]
    assert "do not give the same totals" in txt and "CHECK" in txt.split("Field data check")[1]
