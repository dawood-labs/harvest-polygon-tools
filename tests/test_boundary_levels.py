"""Tests for a boundary given as several files (one per level), a folder, or one file of stacked layers
(harvest_stats_excel.py). Synthetic data only, made with the helpers of test_harvest_stats_excel.py: every result
is compared with the same boundary given the old way, as ONE layer holding all the level fields."""
import json
from pathlib import Path

import numpy as np
import pyogrio.raw
import pytest
import shapely
from shapely.geometry import box

import harvest_stats_excel as hs
import preprocess_classified as pc
from test_harvest_stats_excel import (B, CRS, LEVEL1, LEVEL2, LEVEL3, UNIT_BOXES, boundary, cli, crop_squares,
                                      harvest_classes, hidden, report, run, stats_table, step_rule, typed, write)

LEVELS = ["region", "block", "part"]


def halves():
    """The 8 smallest units of boundary(three=True), in the same order, with their three names."""
    geoms, names = [], []
    for g, a, b in zip(UNIT_BOXES, LEVEL1, LEVEL2):
        x0, y0, x1, y1 = g.bounds
        for k, h in enumerate((box(x0, y0, (x0 + x1) / 2, y1), box((x0 + x1) / 2, y0, x1, y1))):
            geoms.append(h)
            names.append((a, b, LEVEL3[k]))
    return geoms, names


def to_degrees(geoms):
    g = np.asarray(geoms, dtype=object)
    return list(pc.project_geoms(g, CRS, "EPSG:4326"))


def level_files(d, fmts=(".shp", ".geojson", ".gpkg")):
    """The three levels of boundary(three=True) as three files: regions (2 polygons, metres), blocks (4, in
    degrees) and parts (8, metres), each with one name field."""
    d = Path(d)
    d.mkdir(parents=True, exist_ok=True)
    regions = [B(0, 1000, 2000, 2000), B(0, 0, 2000, 1000)]
    r = write(d / ("regions" + fmts[0]), regions, {"region": ["North", "South"]})
    blocks = write(d / ("blocks" + fmts[1]), to_degrees(UNIT_BOXES), {"block": LEVEL2}, crs="EPSG:4326")
    geoms, names = halves()
    parts = write(d / ("parts" + fmts[2]), geoms, {"part": [n[2] for n in names]})
    return r, blocks, parts


def crop_report(tmp_path, name="r_2026-01-10.gpkg", limit=700):
    crops = crop_squares()
    return report(tmp_path / name, crops, harvest_classes(crops, step_rule(limit)))


def same_tables(a, b):
    ha, ra, _ = stats_table(a)
    hb, rb, _ = stats_table(b)
    assert ha == hb
    assert ra == rb
    ma, va = hidden(a)
    mb, vb = hidden(b)
    assert va == vb
    assert [x["field"] for x in ma["levels"]] == [x["field"] for x in mb["levels"]]


def wkb_of(path, layer=None):
    _, _, wkb, _ = pyogrio.raw.read(str(path), layer=layer)
    return list(wkb)


# ---------------------------------------------------------------- B: files, one per level
def test_files_one_per_level_equal_the_joined_layer(tmp_path):
    rp = crop_report(tmp_path)
    joined = boundary(tmp_path / "joined.gpkg", three=True)
    _, _, ref = run(tmp_path, joined, LEVELS, rp, "2026-01-10", "ref.xlsx")
    r, b, p = level_files(tmp_path / "levels")                 # .shp in metres, .geojson in degrees, .gpkg in metres
    for k, order in enumerate(([p, r, b], [b, p, r], [r, b, p])):        # any order: the tool finds it
        res, txt, out = run(tmp_path, order, [], rp, "2026-01-10", f"multi{k}.xlsx")
        same_tables(ref, out)
        assert "boundary: every unit lies inside one bigger unit." in txt
        saved = hs.joined_path(out)
        assert saved.is_file() and res["joined"] == str(saved)
        assert wkb_of(saved) == wkb_of(p)                         # the smallest units, not one vertex changed
        _, _, _, data = pyogrio.raw.read(str(saved))
        assert [list(c) for c in data] == [list(x) for x in zip(*[n for n in halves()[1]])]
        meta, _ = hidden(out)
        assert [s["field"] for s in meta["boundary_sources"]] == LEVELS
        assert meta["boundary"]["name"] == saved.name
    assert "Boundary : " in " ".join(txt.split()) and "_boundary_levels.gpkg" in txt
    # flags: no --levels at all, or the fields in level order (matched to the files by name), give the same table
    code, txt = cli(["--boundary", str(b), str(p), str(r), "--report", str(rp), "--utm", "EPSG:32631",
                     "--out", str(tmp_path / "cli_auto.xlsx")])
    assert code == 0, txt
    same_tables(ref, tmp_path / "cli_auto.xlsx")
    code, txt = cli(["--boundary", f"{p};{r}, {b}", "--levels", "region,block,part", "--level-titles", "R,B,P",
                     "--report", str(rp), "--utm", "EPSG:32631", "--out", str(tmp_path / "cli_lv.xlsx")])
    assert code == 0, txt
    h, rows, _ = stats_table(tmp_path / "cli_lv.xlsx")
    assert h[:3] == ("R", "B", "P") and rows == stats_table(ref)[1]
    # --levels in another order is taken as it is, with a NOTE
    code, txt = cli(["--boundary", str(r), str(b), str(p), "--levels", "part,block,region", "--report", str(rp),
                     "--utm", "EPSG:32631", "--out", str(tmp_path / "cli_odd.xlsx")])
    assert code == 0, txt
    assert "the levels are used in the order you gave" in " ".join(txt.split())
    assert stats_table(tmp_path / "cli_odd.xlsx")[0][:3] == ("part", "block", "region")


def test_same_field_name_in_every_file_titles_from_the_file_names(tmp_path):
    rp = crop_report(tmp_path)
    d = tmp_path / "lv"
    d.mkdir()
    geoms, names = halves()
    files = [write(d / "area_Region_v2.shp", [B(0, 1000, 2000, 2000), B(0, 0, 2000, 1000)],
                   {"name": ["North", "South"]}),
             write(d / "area_Block_v2.shp", UNIT_BOXES, {"name": LEVEL2}),
             write(d / "area_Part_v2.shp", geoms, {"name": [n[2] for n in names]})]
    res, txt, out = run(tmp_path, list(reversed(files)), [], rp, "2026-01-10", "s.xlsx")
    h, rows, _ = stats_table(out)
    assert h[:3] == ("Region", "Block", "Part")
    _, _, ref = run(tmp_path, boundary(tmp_path / "j.gpkg", three=True), LEVELS, rp, "2026-01-10", "ref.xlsx")
    assert rows == stats_table(ref)[1]


def test_paths_in_one_answer():
    d = Path(__file__).resolve().parent
    a, b = d / "conftest.py", d / "output_checks.py"
    for text in (f"{a};{b}", f"{a}, {b}", f'"{a}" "{b}"', f"'{a}';'{b}'", f'"{a}",{b}'):
        assert hs.split_paths(text) == [str(a), str(b)], text
    assert hs.split_paths(f'"{a}"') == [str(a)]
    assert hs.split_paths("") == []


# ---------------------------------------------------------------- the name field of each file
def test_name_field_picked_or_asked(tmp_path, monkeypatch, capsys, _state_dir):
    g2 = [B(0, 1000, 2000, 2000), B(0, 0, 2000, 1000)]
    one = {"path": Path("x.shp"), "layer": None, "fields": ["n"], "cols": {"n": np.array(["a", "b"], dtype=object)}}
    assert hs.pick_field(one) == "n"                                       # the only field
    src = {"path": Path("units_Zone_2026.shp"), "layer": None, "fields": ["id", "zone", "label"],
           "cols": {"id": np.array([1, 2], dtype=object), "zone": np.array(["N", "S"], dtype=object),
                    "label": np.array(["x", "y"], dtype=object)}}
    assert hs.pick_field(src) == "zone"                                    # named like a word of the file name
    src = dict(src, path=Path("units.shp"), fields=["id", "label", "area"],
               cols={"id": np.array([1, 2], dtype=object), "label": np.array(["x", "y"], dtype=object),
                     "area": np.array([1.5, 2.5], dtype=object)})
    assert hs.pick_field(src) == "label"                                   # the only text field, all different
    src["fields"].append("code")
    src["cols"]["code"] = np.array(["c1", "c2"], dtype=object)
    assert hs.pick_field(src) is None                                      # two such fields: not clear
    # flag mode: a clear message; with --levels it works
    rp = crop_report(tmp_path)
    d = tmp_path / "lv"
    d.mkdir()
    r = write(d / "big.gpkg", g2, {"label": ["North", "South"], "code": ["N1", "S1"]})
    b = write(d / "blocks.gpkg", UNIT_BOXES, {"block": LEVEL2})
    with pytest.raises(hs.UserError, match=r"cannot tell which field holds the unit names in big.gpkg \(fields: "
                                           r"label, code\)"):
        run(tmp_path, [r, b], [], rp, "2026-01-10", "x.xlsx")
    res, _, out = run(tmp_path, [r, b], ["label", "block"], rp, "2026-01-10", "y.xlsx")
    assert stats_table(out)[0][:2] == ("label", "block")
    _, _, ref = run(tmp_path, boundary(tmp_path / "j.gpkg"), ["region", "block"], rp, "2026-01-10", "ref.xlsx")
    assert stats_table(out)[1] == stats_table(ref)[1]
    # question mode: ONE question for that file, then the summary
    (_state_dir / "last_run_stats.json").unlink()                   # a new season: no "add the next report?"
    left = typed(monkeypatch, [f"{r}; {b}", "1", "", str(rp), "", "", "", "32631", "", str(tmp_path), "q", "", "", ""])
    hs.main(["--ask"])
    text = capsys.readouterr().out
    assert list(left) == []
    assert "big.gpkg has 2 fields and the tool cannot tell which one holds the unit names:" in text
    assert "1) label (2 values, e.g. North, South)" in text
    assert "Levels found: label (2 polygons) > block (4)" in text
    assert stats_table(tmp_path / "q.xlsx")[1] == stats_table(ref)[1]


# ---------------------------------------------------------------- C: a folder
def test_folder_skips_the_report_and_layers_that_are_no_boundary(tmp_path):
    folder = tmp_path / "boundary"
    r, b, p = level_files(folder, (".gpkg", ".geojson", ".shp"))
    rp = crop_report(folder)                                              # the report of this run, in the folder
    crops = crop_squares()
    report(folder / "older_report.shp", crops, harvest_classes(crops, step_rule(300)))     # another report
    pts = shapely.points([[X, Y] for X, Y in ((500000, 100000), (500100, 100100))])
    pyogrio.raw.write(str(folder / "wells.gpkg"), geometry=shapely.to_wkb(pts), field_data=[np.array(["a", "b"],
                      dtype=object)], fields=["well"], geometry_type="Point", crs=CRS, driver="GPKG")
    (folder / "settings.json").write_text(json.dumps({"not": "a layer"}))
    (folder / "notes.txt").write_text("not a layer")
    res, txt, out = run(tmp_path, folder, [], rp, "2026-01-10", "s.xlsx")
    flat = " ".join(txt.split())
    assert "boundary: left out " in flat
    for name, why in (("r_2026-01-10.gpkg", "the harvest report"),
                      ("older_report.shp", "holds the classes 81 / 82: a harvest report"),
                      ("wells.gpkg", "no polygons"), ("settings.json", "not a readable vector layer")):
        assert f"{name} ({why})" in flat, name
    assert "notes.txt" not in flat
    _, _, ref = run(tmp_path, boundary(tmp_path / "j.gpkg", three=True), LEVELS, rp, "2026-01-10", "ref.xlsx")
    same_tables(ref, out)
    # the joined file written next to the output in the same folder is skipped the next time
    res2, txt2, out2 = run(folder, folder, [], rp, "2026-01-10", "again.xlsx")
    assert (folder / "again_boundary_levels.gpkg").is_file()
    res3, txt3, out3 = run(folder, folder, [], rp, "2026-01-10", "third.xlsx")
    assert "again_boundary_levels.gpkg (made by this tool in an earlier run" in " ".join(txt3.split())
    same_tables(ref, out3)


# ---------------------------------------------------------------- D: one file of stacked layers
def test_stacked_file_is_split_and_joined(tmp_path):
    rp = crop_report(tmp_path)
    regions = [B(0, 1000, 2000, 2000), B(0, 0, 2000, 1000)]
    geoms, names = halves()
    stacked = write(tmp_path / "stacked.gpkg", regions + geoms,
                    {"region": ["North", "South"] + [None] * 8,
                     "part": [None, None] + [f"{a}-{c}" for a, _, c in names],
                     "layer": ["regions"] * 2 + ["parts"] * 8})          # a field filled in every row is no level
    joined = write(tmp_path / "joined.gpkg", geoms, {"region": [n[0] for n in names],
                                                     "part": [f"{a}-{c}" for a, _, c in names]})
    _, _, ref = run(tmp_path, joined, ["region", "part"], rp, "2026-01-10", "ref.xlsx")
    res, txt, out = run(tmp_path, stacked, ["region", "part"], rp, "2026-01-10", "s.xlsx")
    same_tables(ref, out)
    assert "stacked one under the other" in " ".join(txt.split())
    assert wkb_of(hs.joined_path(out)) == wkb_of(stacked)[2:]
    code, txt = cli(["--boundary", str(stacked), "--report", str(rp), "--utm", "EPSG:32631", "--out",
                     str(tmp_path / "auto.xlsx")])                       # no --levels: found from the file
    assert code == 0, txt
    same_tables(ref, tmp_path / "auto.xlsx")


# ---------------------------------------------------------------- how well the units fit
def test_split_units_and_units_without_a_bigger_unit(tmp_path):
    rp = crop_report(tmp_path)
    big = write(tmp_path / "zones.shp", [B(0, 0, 1050, 2000), B(1050, 0, 2000, 1900)], {"zone": ["West", "East"]})
    geoms, names = halves()
    geoms = geoms + [B(2100, 0, 2200, 100)]                               # a unit outside both zones
    small = write(tmp_path / "parts.shp", geoms, {"part": [f"{a}/{b}/{c}" for a, b, c in names] + ["Lonely"]})
    res, txt, out = run(tmp_path, [small, big], [], rp, "2026-01-10", "s.xlsx")
    flat = " ".join(txt.split())
    # the levels cross: the two parts that lie 10 % in West and 90 % in East are cut along the zone line, and the
    # parts of the top row that reach above East (10 % and more) get a piece of their own without a zone
    assert ("boundary: 2 part units lie in two or more zone units: they are cut along the zone boundary, so the "
            "table has one row per part and zone piece (13 rows) and every name appears.") in flat
    assert ("boundary: 2 part units lie partly outside every zone unit: the part outside is a row of its own, "
            "shown as '(no value)' under zone.") in flat
    assert "boundary: 1 part unit lie in no zone unit; shown as '(no value)'." in flat
    _, _, wkb, data = pyogrio.raw.read(str(hs.joined_path(out)))
    zone, part = list(data[0]), list(data[1])
    got = {(z, p): shapely.area(g) for z, p, g in zip(zone, part, shapely.from_wkb(wkb))}
    assert len(got) == len(zone) == 13
    for p in {p for _, p in got}:
        if p == "Lonely":
            continue
        assert abs(sum(a for (z, q), a in got.items() if q == p) - 500_000) < 1e-3       # no land lost or doubled
    cut = [p for (z, p) in got if z == "West" and ("East", p) in got]
    assert len(cut) == 2 and all(abs(got[("West", p)] - 50_000) < 1e-3 for p in cut)
    assert got[(None, "Lonely")] == pytest.approx(10_000)
    h, rows, _ = stats_table(out)
    assert hs.NO_VALUE in [r[0] for r in rows]                            # the lonely unit: a zero row
    assert res["check_ok"]


def test_layers_that_do_not_belong_together(tmp_path):
    rp = crop_report(tmp_path)
    geoms, names = halves()
    small = write(tmp_path / "parts.shp", geoms, {"part": [n[2] + n[0] for n in names]})
    far = write(tmp_path / "far.shp", [shapely.affinity.translate(B(0, 0, 2000, 2000), 300_000, 0)], {"zone": ["Z"]})
    with pytest.raises(hs.UserError, match="do not belong together: .* do not cover the same place"):
        run(tmp_path, [small, far], [], rp, "2026-01-10", "far.xlsx")
    half = write(tmp_path / "half.shp", [B(0, 0, 1000, 2000)], {"zone": ["Z"]})
    with pytest.raises(hs.UserError, match=r"do not belong together: 50 % of the area of the part units"):
        run(tmp_path, [small, half], [], rp, "2026-01-10", "half.xlsx")
    with pytest.raises(hs.UserError, match="--levels has 1 field for 2 boundary files"):
        run(tmp_path, [small, half], ["nofield"], rp, "2026-01-10", "lv.xlsx")


# ---------------------------------------------------------------- question mode and the next report
def test_question_mode_needs_two_answers_for_the_boundary_and_the_next_report_only_the_report(
        tmp_path, monkeypatch, capsys, _state_dir):
    folder = tmp_path / "levels"
    r, b, p = level_files(folder)
    crops = crop_squares()
    r1 = report(tmp_path / "r_2026-01-05.gpkg", crops, harvest_classes(crops, step_rule(400)))
    r2 = report(tmp_path / "r_2026-01-15.gpkg", crops, harvest_classes(crops, step_rule(900)))
    joined = boundary(tmp_path / "j.gpkg", three=True)            # the reference: one layer with all the fields
    _, _, ref1 = run(tmp_path, joined, LEVELS, r1, "2026-01-05", "ref1.xlsx")
    _, _, ref2 = run(tmp_path, joined, LEVELS, r2, "2026-01-15", "ref2.xlsx", ref1)
    (_state_dir / "last_run_stats.json").unlink()                   # a new season
    # boundary: the folder and Enter at the summary; nothing else is asked about the levels
    left = typed(monkeypatch, [str(folder), "",                       # 1) boundary, "Is this right?"
                               str(r1), "", "",                       # report, date (from the name), first report
                               "",                                    # no field survey
                               "32631", "", str(tmp_path), "one",     # projection, unit, output folder and name
                               "", "", ""])                           # language, Start, close
    hs.main(["--ask"])
    text = capsys.readouterr().out
    assert list(left) == []
    assert "Levels found: region (2 polygons) > block (4) > part (8)" in text
    assert "Files used: regions.shp (field region); blocks.geojson (field block); parts.gpkg (field part)" in text
    assert "Every unit lies inside one bigger unit." in text
    assert "How many levels" not in text and "Field for level" not in text
    same_tables(ref1, tmp_path / "one.xlsx")
    rec = hs.load_last_run()
    assert rec["boundary"].endswith("one_boundary_levels.gpkg") and rec["boundary_sources"] == [str(folder)]
    # next report: only the report; the joined boundary is used without questions
    left = typed(monkeypatch, ["", str(r2), "", str(tmp_path), "two", "", "", "", ""])     # Start, kind, close
    hs.main(["--ask"])
    text = capsys.readouterr().out
    assert list(left) == []
    assert "This folder already holds a season" in text and "one_boundary_levels.gpkg" in text
    assert "levels      : region > block > part" in text
    same_tables(ref2, tmp_path / "two.xlsx")
    # flag mode for a later report: the same files again (the rows stay the same)
    r3 = report(tmp_path / "r_2026-01-25.gpkg", crops, harvest_classes(crops, step_rule(1300)))
    code, txt = cli(["--boundary", str(folder), "--report", str(r3), "--previous", str(tmp_path / "two.xlsx"),
                     "--out", str(tmp_path / "three.xlsx")])
    assert code == 0, txt
    _, _, ref3 = run(tmp_path, joined, LEVELS, r3, "2026-01-25", "ref3.xlsx", ref2)
    same_tables(ref3, tmp_path / "three.xlsx")


def test_question_mode_change_at_the_summary(tmp_path, monkeypatch, capsys):
    r, b, p = level_files(tmp_path / "levels")
    rp = crop_report(tmp_path)
    # 'e' at the summary: leave the blocks out (order 1,3) and give titles; then the summary again
    left = typed(monkeypatch, [f'"{p}" "{b}" "{r}"', "e", "1,3", "Region", "Part", "",
                               str(rp), "", "", "", "32631", "", str(tmp_path), "e2", "", "", ""])
    hs.main(["--ask"])
    text = capsys.readouterr().out
    assert list(left) == []
    assert "Levels found: Region (2 polygons) > Part (8)" in text
    assert "blocks.geojson (left out by you)" in text
    h, rows, _ = stats_table(tmp_path / "e2.xlsx")
    assert h[:2] == ("Region", "Part")
    _, _, ref = run(tmp_path, boundary(tmp_path / "j.gpkg", three=True), ["region", "part"], rp, "2026-01-10",
                    "ref.xlsx")
    assert [r_[2:] for r_ in rows] == [r_[2:] for r_ in stats_table(ref)[1]]


# ---------------------------------------------------------------- cases found in review
def test_a_unit_stored_as_several_polygons(tmp_path):
    """A bigger unit drawn as several polygons (an exploded multi-part shape) is still one unit: for the share of
    each small unit, and for the level order even when the bigger level has more polygons than the smaller one."""
    rp = crop_report(tmp_path)
    units = write(tmp_path / "units.shp", [B(0, 0, 600, 2000), B(600, 0, 1000, 2000), B(1000, 0, 2000, 2000)],
                  {"unit": ["U1", "U2", "U3"]})
    zones = write(tmp_path / "zones.shp", [B(0, 0, 300, 2000), B(300, 0, 1000, 2000), B(1000, 0, 1500, 2000),
                                           B(1500, 0, 2000, 2000)], {"zone": ["X", "X", "Y", "Y"]})
    res, txt, out = run(tmp_path, [units, zones], [], rp, "2026-01-10", "s.xlsx")
    assert wkb_of(hs.joined_path(out)) == wkb_of(units)                   # the units give the rows, not the zones
    _, _, _, data = pyogrio.raw.read(str(hs.joined_path(out)))
    assert list(data[0]) == ["X", "X", "Y"] and list(data[1]) == ["U1", "U2", "U3"]
    assert "boundary: every unit lies inside one bigger unit." in txt
    # the share is counted per name: U1 lies 30 % + 30 % in two X polygons and 40 % in Y, so it belongs to X
    zones2 = write(tmp_path / "zones2.shp", [B(0, 0, 300, 2000), B(300, 0, 600, 2000), B(600, 0, 2000, 2000)],
                   {"zone": ["X", "X", "Y"]})
    units2 = write(tmp_path / "units2.shp", [B(0, 0, 1000, 2000), B(1000, 0, 2000, 2000)], {"unit": ["U1", "U2"]})
    res, txt, out = run(tmp_path, [zones2, units2], ["zone", "unit"], rp, "2026-01-10", "t.xlsx")
    _, _, wkb, data = pyogrio.raw.read(str(hs.joined_path(out)))
    # U1 lies 60 % in X (two polygons) and 40 % in Y: it is cut in two pieces, the X piece is one feature
    assert list(data[0]) == ["X", "Y", "Y"] and list(data[1]) == ["U1", "U1", "U2"]
    assert list(shapely.area(shapely.from_wkb(wkb))) == pytest.approx([1_200_000, 800_000, 2_000_000])
    assert "1 unit unit lie in two or more zone units: they are cut along the zone boundary" in " ".join(txt.split())


def test_layer_of_a_geopackage_and_an_ordinary_layer_with_notes(tmp_path):
    import geopandas as gpd
    rp = crop_report(tmp_path)
    geoms, names = halves()
    f = tmp_path / "many.gpkg"
    gpd.GeoDataFrame({"region": ["North", "South"] + [None] * 8, "part": [None, None] + ["-".join(n) for n in names]},
                     geometry=[B(0, 1000, 2000, 2000), B(0, 0, 2000, 1000)] + geoms, crs=CRS).to_file(
        f, layer="aaa_stacked", driver="GPKG")
    gpd.GeoDataFrame({"region": ["ALL"], "part": ["WHOLE"]}, geometry=[B(0, 0, 2000, 2000)], crs=CRS).to_file(
        f, layer="proper", driver="GPKG")
    res, txt, out = run(tmp_path, f, ["region", "part"], rp, "2026-01-10", "proper.xlsx", boundary_layer="proper")
    assert "stacked" not in txt and [r[:2] for r in stats_table(out)[1]] == [("ALL", "WHOLE"), ("Totals", None)]
    res, txt, out = run(tmp_path, f, ["region", "part"], rp, "2026-01-10", "stk.xlsx", boundary_layer="aaa_stacked")
    assert "stacked one under the other" in " ".join(txt.split()) and len(stats_table(out)[1]) == 9
    # an ordinary layer (all level fields filled) with two note fields that fill each other's gaps is NOT stacked
    ordinary = write(tmp_path / "ordinary.gpkg", geoms, {"region": [a for a, _, _ in names],
                                                         "part": [c for _, _, c in names],
                                                         "note": ["n"] * 4 + [None] * 4,
                                                         "alias": [None] * 4 + ["a"] * 4})
    assert hs.plan_boundary([ordinary]) is None
    code, txt = cli(["--boundary", str(ordinary), "--report", str(rp), "--out", str(tmp_path / "o.xlsx")])
    assert code == 2 and "choose the level fields of the boundary layer ordinary.gpkg (--levels)" in txt


def test_left_over_temporary_file_is_not_a_level(tmp_path):
    folder = tmp_path / "lv"
    r, b, p = level_files(folder)
    (folder / ("old" + hs.JOINED_SUFFIX + ".tmp.gpkg")).write_bytes(p.read_bytes())
    rp = crop_report(tmp_path)
    res, txt, out = run(tmp_path, folder, [], rp, "2026-01-10", "s.xlsx")
    assert "old_boundary_levels.tmp.gpkg (made by this tool in an earlier run" in " ".join(txt.split())
    assert not list(tmp_path.glob("*.tmp.gpkg"))


def test_boundary_with_a_date_that_does_not_exist(tmp_path):
    """A shapefile whose date field holds 00000000 (a date that does not exist) must still be usable: the date
    field is not needed, so the layer is read without it."""
    import geopandas as gpd
    import pandas as pd
    g = gpd.GeoDataFrame({"region": ["North", "North", "South", "South"], "block": ["A", "B", "C", "D"],
                          "planted": pd.to_datetime(["2026-01-05"] * 4)},
                         geometry=[B(0, 0, 1000, 1000), B(1000, 0, 2000, 1000), B(0, 1000, 1000, 2000),
                                   B(1000, 1000, 2000, 2000)], crs="EPSG:32631")
    bp = tmp_path / "dated.shp"
    g.to_file(bp)
    raw = (tmp_path / "dated.dbf").read_bytes()
    assert raw.count(b"20260105") == 4
    (tmp_path / "dated.dbf").write_bytes(raw.replace(b"20260105", b"00000000"))
    crops = crop_squares()
    rp = report(tmp_path / "r.gpkg", crops, harvest_classes(crops, step_rule(700)))
    res, txt, out = run(tmp_path, bp, ["region", "block"], rp, "2026-01-10", "s.xlsx")
    ref = boundary(tmp_path / "b.gpkg")
    res0, _, out0 = run(tmp_path, ref, ["region", "block"], rp, "2026-01-10", "s0.xlsx")
    assert res["check_ok"] and [r[2:] for r in stats_table(out)[1]] == [r[2:] for r in stats_table(out0)[1]]
