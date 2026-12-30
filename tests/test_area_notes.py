"""Tests of the area notes (why two area numbers can differ a little) of the three tools: every line is a measured number,
rounding never makes a WARNING or a NOT EQUAL, a real difference still does (synthetic coordinates only).
Run: python -m pytest -q tests/test_area_notes.py"""
import re
import sys
import tempfile
from pathlib import Path

import numpy as np
import openpyxl
import pyogrio.raw
import pyproj
import pytest
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402
import preprocess_classified as pc  # noqa: E402
import test_harvest_stats_excel as th  # noqa: E402
from test_cloud_and_checks import case, run, warnings_of  # noqa: E402
from test_postprocess_remaining import CRS, B, quiet, random_case, write  # noqa: E402
from test_preprocess_classified import _small_case  # noqa: E402

UTM = pyproj.CRS(CRS)


def flat(txt):
    return " ".join(txt.split())


def notes_of(txt):
    """The area notes of a result block, as one line."""
    m = re.search(r"^Area notes \(.*?(?=\n\n|\n====)", txt, re.S | re.M)
    assert m, txt
    return flat(m.group(0))


def num(pattern, text):
    m = re.search(pattern, text)
    assert m, (pattern, text)
    return float(m.group(1).replace(",", ""))


def layer(path, geoms, crs=CRS, **fields):
    pyogrio.raw.write(str(path), geometry=shapely.to_wkb(np.array(geoms, dtype=object)), field_data=[np.asarray(v) for v in fields.values()],
                      fields=list(fields), geometry_type="Polygon", crs=crs, driver="GPKG", layer="p")
    return path


def acres(geoms):
    return shapely.area(np.array(geoms, dtype=object)) / pc.ACRE_M2


# ---------------------------------------------------------------- the shared helper
def test_excel_round_shows_what_a_cell_shows():
    assert [pc.excel_round(v, 2) for v in (0.125, 1.005, 2.675, -0.001, 797029.596343)] == [0.13, 1.01, 2.68, 0.0, 797029.6]
    assert str(pc.excel_round(-0.001, 2)) == "0.0" and pc.excel_round(2.5, 0) == 3.0


@pytest.mark.parametrize("epsg", [32631, 32731])
def test_ellipsoid_area_agrees_with_geodesic_area(epsg):
    """1 part in 100,000 for fields all over a zone and beyond its edge."""
    rng = np.random.default_rng(4)
    g = []
    for x, y in zip(rng.uniform(150_000, 850_000, 60), rng.uniform(300_000, 7_000_000, 60)):
        a, r = np.sort(rng.uniform(0, 2 * np.pi, 9)), rng.uniform(40, 900, 9)
        p = shapely.Polygon(np.column_stack([x + r * np.cos(a), y + r * np.sin(a)]))
        if p.is_valid:
            g.append(p)
    g, geod = np.array(g, dtype=object), pyproj.Geod(ellps="WGS84")
    ll = pc.project_geoms(g, epsg, 4326)
    for one, deg in zip(g, ll):
        true = abs(geod.geometry_area_perimeter(deg)[0])
        got = pc.ellipsoid_m2(np.array([one], dtype=object), np.array([one.area]), pyproj.CRS(epsg))
        assert abs(got / true - 1) < 1e-5
    m2, ell = pc.flat_and_ellipsoid(ll, 4326, pyproj.CRS(epsg), 3)
    true = sum(abs(geod.geometry_area_perimeter(x)[0]) for x in ll)
    assert abs(ell / true - 1) < 1e-5 and abs(m2 - pc.area_m2(ll, 4326, pyproj.CRS(epsg)).sum()) < 1e-6
    assert pc.flat_and_ellipsoid(g[:0], 4326, pyproj.CRS(epsg)) == (0.0, 0.0)


def test_no_ellipsoid_line_without_a_scale():
    """Far outside the zone the map has no usable scale: no number is made up."""
    far = np.array([shapely.box(9e7, 9e7, 9.1e7, 9.1e7)], dtype=object)
    assert pc.ellipsoid_m2(far, shapely.area(far), UTM) is None
    text = flat("\n".join(r[0] for r in pc.area_notes(pc.ACRES, 5.0, UTM, None, None, 1.0)[1]))
    assert "Measured on the flat map of UTM zone 31N." in text and "ellipsoid" not in text


@pytest.mark.parametrize("unit, total, first, excel", [
    ("acres", 1234.5678912, "1,234.567891 acres", "with 2 decimals the same total reads 1,234.57."),
    ("m2", 1234.5678912, "1,234.567891 square metres", "with 2 decimals the same total reads 1,234.57."),
    ("km2", 1.2345678912, "1.234567891 square kilometres", "with 6 decimals the same total reads 1.234568.")])
def test_lines_in_every_unit(unit, total, first, excel):
    u = pc.get_unit(unit)
    text = flat("\n".join(r[0] for r in pc.area_notes(u, total, UTM, (u.field, round(total, u.decimals), 7))[1]))
    assert f"Total with all decimals: {first}." in text and excel in text
    bound = {"acres": "0.004", "m2": "0.4", "km2": "0.000004"}[unit]                 # (rounded up: never below a change it allows)
    assert f"each of the 7 polygons to {pc.plural(u.decimals, 'decimal')}" in text and f"(never more than {bound})" in text


def test_own_area_reads_only_the_fields_of_these_tools(tmp_path):
    g = [B(0, 0, 100, 100), B(100, 0, 200, 100)]
    assert pc.own_area(layer(tmp_path / "a.gpkg", g, area_ha=[1.0, np.nan])) == {"field": "area_ha", "unit": "hectares", "sum": 1.0, "rows": 1}
    assert pc.own_area(layer(tmp_path / "b.gpkg", g, area=[1.0, 1.0], acres=[2.0, 2.0])) is None
    assert pc.own_area(layer(tmp_path / "c.gpkg", g, area_ac=np.array(["2.5", "x"], dtype=object))) is None
    assert pc.own_area(tmp_path / "missing.gpkg") is None
    own = {"field": "area_ac", "unit": "acres", "sum": 10.0004, "rows": 2}
    assert pc.own_area_note("L1", own, 10 * pc.ACRE_M2, pc.ACRES) == ""                 # (reads the same)
    assert pc.own_area_note("L1", None, 10 * pc.ACRE_M2, pc.ACRES) == ""
    inside = pc.own_area_note("L1", dict(own, sum=10.001), 10 * pc.ACRE_M2, pc.ACRES)
    assert "(+0.001; rounding can make up to 0.001)." in inside
    assert "rounding can make only 0.001). The field may have been measured in another way" in pc.own_area_note("L1", dict(own, sum=10.02), 10 * pc.ACRE_M2, pc.ACRES)


# ---------------------------------------------------------------- Tool 2
def test_tool2_notes_are_the_numbers_of_the_file():
    d = Path(tempfile.mkdtemp())
    final, l1 = random_case(3)
    res, txt = run(write(d / "f.gpkg", final), write(d / "l1.gpkg", l1), d / "o.gpkg")
    text = notes_of(txt)
    _, _, wkb, data = pyogrio.raw.read(str(d / "o.gpkg"))
    g, col = shapely.from_wkb(wkb), data[1]
    m2, geod = pc.area_m2(g, 4326, UTM), pyproj.Geod(ellps="WGS84")
    total, ell = m2.sum() / pc.ACRE_M2, sum(abs(geod.geometry_area_perimeter(x)[0]) for x in g) / pc.ACRE_M2
    assert abs(num(r"Total with all decimals: ([\d,.]+) acres", text) - total) < 1e-6
    assert abs(num(r"field area_ac adds up to ([\d,.]+):", text) - col.sum()) < 6e-4
    assert abs(num(r"changes the total by ([+-]?[\d.]+)", text) - (col.sum() - total)) < 6e-4
    assert abs(num(r"never more than ([\d.]+)\)", text) - len(g) * 0.0005) < 6e-4
    assert abs(num(r"same total reads ([\d,.]+)\.", text) - total) <= 0.005 + 1e-9
    assert abs(num(r"give about ([\d,.]+) \(", text) - ell) < max(1e-5 * ell, 6e-4)
    assert "Measured on the flat map of UTM zone 31N." in text
    both = sum(shapely.area(np.array(l1, dtype=object))) - shapely.union_all(l1).area             # (two of them lie on others)
    assert abs(num(r"L1 polygons overlap; adding them one by one gives \+([\d.]+) ", text) - both / pc.ACRE_M2) < 6e-4
    assert "Field area" not in text and txt.index("Area check") < txt.index("Area notes") < txt.index("Settings used")


def test_tool2_clean_input_has_only_the_fixed_lines_and_a_rerun_the_same():
    d = Path(tempfile.mkdtemp())
    l1, f = write(d / "l1.gpkg", [B(0, 0, 200, 200)]), write(d / "f.gpkg", [B(0, 0, 200, 100)])
    _, one = run(f, l1, d / "o.gpkg")
    _, two = run(f, l1, d / "o.gpkg")
    assert "already up to date" in two and notes_of(one) == notes_of(two)
    text = notes_of(one)
    assert "overlap" not in text and "dropped" not in text and "Field area" not in text and text.count("total") == 2
    assert "Rounding explains none" not in flat(one)


def test_tool2_one_class_only_is_named():
    d = Path(tempfile.mkdtemp())
    l1, f = write(d / "l1.gpkg", [B(0, 0, 200, 200)]), write(d / "f.gpkg", [B(0, 0, 200, 100)])
    _, txt = quiet(ppr.run, f, l1, d / "o.gpkg", classes="81", utm=CRS, workers=2)
    text = notes_of(txt)
    assert abs(num(r"Class 81 with all decimals: ([\d.]+) acres", text) - 20000 / pc.ACRE_M2) < 1e-4 and "rounding the only polygon to 3 decimals" in text


def test_tool2_area_fields_of_the_inputs():
    """Rounded areas are explained by rounding; areas of another zone are more than rounding. Neither is a WARNING."""
    d = Path(tempfile.mkdtemp())
    l1g = [B(x * 37.3, 0, x * 37.3 + 37.3, 91.7) for x in range(30)]
    fg = [B(x * 37.3 + 3, 0, x * 37.3 + 30.1, 80.3) for x in range(30)]
    l1 = layer(d / "l1.gpkg", l1g, area_ac=np.round(acres(l1g), 3))
    f = layer(d / "f.gpkg", fg, area_ac=np.round(acres(fg) * 1.01, 3))
    _, txt = run(f, l1, d / "o.gpkg")
    text = notes_of(txt)
    gap = np.round(acres(l1g), 3).sum() - acres(l1g).sum()
    assert abs(num(r"Field area_ac of the L1 file adds up to [\d.,]+, its shapes measure [\d.,]+ now \(([+-][\d.]+);", text) - gap) < 6e-4
    assert "rounding can make up to 0.015)." in text
    assert "Field area_ac of the FINAL file" in text and "rounding can make only 0.015). The field" in text
    assert not warnings_of(txt)


def test_tool2_previous_and_cloud_fields_and_the_warning_about_another_l1():
    d = Path(tempfile.mkdtemp())
    l1, f2, r1 = case(d)
    cl = layer(d / "cloud.gpkg", [B(50, 50, 120, 400)], area_ha=[2.45 * 1.02])
    _, txt = run(f2, l1, d / "r2.gpkg", prev=r1, cloud=cl)
    assert "Field area_ha of the cloud file adds up to" in notes_of(txt) and not warnings_of(txt)
    big = write(d / "l1b.gpkg", [B(0, 0, 220, 200)])                       # a real gap still is a WARNING, and says why
    _, txt = run(f2, big, d / "r3.gpkg", prev=r1)
    said = [w for w in warnings_of(txt) if "the previous report is not equal to this L1" in w]
    assert said and "Rounding" not in said[0] and notes_of(txt).count(pc.NOT_ROUNDING) == 1 and txt.count("ounding explains none") == 1


def test_tool2_not_equal_keeps_its_check_line(monkeypatch):
    d = Path(tempfile.mkdtemp())
    l1, f = write(d / "l1.gpkg", [B(0, 0, 200, 200)]), write(d / "f.gpkg", [B(0, 0, 200, 100)])
    real = ppr.write_output

    def short(*a, **k):
        wst, written, note = real(*a, **k)
        return dict(wst, saved82=wst["saved82"] - 1.0), written, note
    monkeypatch.setattr(ppr, "write_output", short)
    monkeypatch.setattr(ppr, "mend_saved", lambda *a, **k: None)
    res, txt = quiet(ppr.run, f, l1, d / "o.gpkg", utm=CRS, workers=2)
    assert not res["area_equal"] and "NOT EQUAL" in txt
    assert "is a real difference from L1, not rounding" in flat(txt) and pc.NOT_ROUNDING in notes_of(txt)
    assert pc.NOTES_TITLE_BAD in txt and "none of this is an error" not in txt


def test_check_mode_has_the_notes():
    d = Path(tempfile.mkdtemp())
    l1, f = write(d / "l1.gpkg", [B(0, 0, 200, 200)]), write(d / "f.gpkg", [B(0, 0, 200, 100)])
    run(f, l1, d / "o.gpkg")
    res, txt = quiet(ppr.check_layer, d / "o.gpkg", l1, workers=2, utm=CRS)
    text = notes_of(txt)
    assert res["area_equal"] and res["written"] is None
    assert "Total with all decimals: 9.88" in text and "On the ellipsoid" in text and "changes the total" not in text
    _, wkb, data = (pyogrio.raw.read(str(d / "o.gpkg"))[i] for i in (0, 2, 3))
    layer(d / "bad.gpkg", shapely.from_wkb(wkb), "EPSG:4326", predicted=data[0], area_ac=data[1] * np.array([1, 2]))
    res, txt = quiet(ppr.check_layer, d / "bad.gpkg", l1, workers=2, utm=CRS)
    assert "(rounding explains at most 0.001)" in flat(txt) and "changes the total by" in notes_of(txt) and res["written"]


# ---------------------------------------------------------------- Tool 1
def test_tool1_notes():
    d = Path(tempfile.mkdtemp())
    r, l1 = _small_case(d)
    g = shapely.from_wkb(pyogrio.raw.read(str(l1))[2])
    m2 = pc.area_m2(g, 4326, UTM)
    own = layer(d / "own.gpkg", g, "EPSG:4326", area_rai=np.round(m2 / 1600 * 1.02, 3))
    res, txt = quiet(pc.run, r, own, d / "o.gpkg", utm=CRS, workers=2)
    text = notes_of(txt)
    col = pyogrio.raw.read(str(d / "o.gpkg"))[3][1]
    assert abs(num(r"field area_ac adds up to ([\d,.]+):", text) - col.sum()) < 6e-4
    assert abs(num(r"Total with all decimals: ([\d,.]+) acres", text) - res["area"]) < 1e-6
    assert "Field area_rai of the L1 file adds up to" in text and "can make only" in text and "On the ellipsoid" in text
    assert "Note: adding up" not in txt and txt.count("WARNING") == 1            # (that one is about the edge of the raster)
    _, again = quiet(pc.run, r, own, d / "o.gpkg", utm=CRS, workers=2)
    assert "already up to date" in again and notes_of(again) == text


# ---------------------------------------------------------------- Tool 3
def season(d, limits=(400, 900), **kw):
    bp, crops, prev, got = th.boundary(d / "b.gpkg"), th.crop_squares(size=87), None, []
    for i, limit in enumerate(limits):
        rp = th.report(d / f"r{i}.gpkg", crops, th.harvest_classes(crops, th.step_rule(limit)))
        got.append(th.run(d, bp, ["region", "block"], rp, f"2026-01-{5 + 10 * i:02d}", f"s{i}.xlsx", prev, **kw))
        prev = got[-1][2]
    return got


def test_tool3_notes_are_the_shown_numbers(tmp_path):
    res, txt, out = season(tmp_path)[-1]
    text = notes_of(txt)
    _, rows, _ = th.stats_table(out)
    shown = [pc.excel_round(r[2], 2) for r in rows[:-1]]
    assert abs(num(r"Report layer, total with all decimals: ([\d,.]+) acres", text) - res["file_total"]) < 1e-6
    assert abs(num(r"shows the total ([\d,.]+) with 2 decimals", text) - pc.excel_round(rows[-1][2], 2)) < 1e-9
    assert abs(num(r"by hand gives ([\d,.]+):", text) - sum(shown)) < 1e-6 and "the 4 shown rows" in text
    assert abs(num(r"changes the total by ([+-]?[\d.]+)", text) - (sum(shown) - rows[-1][2])) < 6e-4 and "(never more than 0.020)" in text
    assert "On the ellipsoid" in text and "outside" not in text
    assert txt.rstrip().splitlines()[-1].startswith("RESULT: OK") and txt.index("Area notes") > txt.index("Files")


def test_tool3_workbook_says_nothing_of_it(tmp_path):
    out = season(tmp_path)[-1][2]
    for ws in openpyxl.load_workbook(out):
        for row in ws.iter_rows(values_only=True):
            assert not [v for v in row if isinstance(v, str) and re.search("ellipsoid|all decimals|by hand", v)]


def test_tool3_outside_and_area_field(tmp_path):
    crops = th.crop_squares(size=87) + [th.B(5000, 0, 5100, 100)]
    ac = np.round(acres(crops), 3)
    rp = layer(tmp_path / "r.gpkg", crops, predicted=np.full(len(crops), 81), area_ac=ac)
    _, txt, _ = th.run(tmp_path, th.boundary(tmp_path / "b.gpkg"), ["region"], rp, "2026-01-05", "s.xlsx")
    text = notes_of(txt)
    assert "2.471 acres of crop lie outside every boundary unit: in the total, but in no unit." in text
    assert abs(num(r"Field area_ac of the report adds up to [\d.,]+, its shapes measure [\d.,]+ now \(([+-][\d.]+);", text)
               - (ac.sum() - acres(crops).sum())) < 6e-4 and "rounding can make up to" in text
    assert "does not fit the shape" not in txt


def test_tool3_rounding_is_no_warning_and_a_real_gap_is(tmp_path):
    """Every polygon 0.0001 acres larger than before (less than its area field can show): no WARNING. One field gone: a WARNING."""
    bp, crops = th.boundary(tmp_path / "b.gpkg"), th.crop_squares(size=87)
    codes = th.harvest_classes(crops, th.step_rule(400))
    one = th.report(tmp_path / "r0.gpkg", crops, codes)
    _, _, first = th.run(tmp_path, bp, ["region"], one, "2026-01-05", "s0.xlsx")
    side = np.sqrt(87 ** 2 + 0.0001 * pc.ACRE_M2) - 87
    grown = [shapely.box(*(g.bounds[:2]), g.bounds[2] + side, g.bounds[3] + side) for g in crops]
    assert abs(acres(grown).sum() - acres(crops).sum()) < len(crops) * 0.0005
    two = th.report(tmp_path / "r1.gpkg", grown, codes)
    res, txt, _ = th.run(tmp_path, bp, ["region"], two, "2026-01-15", "s1.xlsx", first)
    assert not res["warnings"], res["warnings"]
    assert pc.NOT_ROUNDING in notes_of(txt) and pc.NOTES_TITLE in txt
    lost = th.report(tmp_path / "r2.gpkg", crops[:-9], codes[:-9])
    res, txt, _ = th.run(tmp_path, bp, ["region"], lost, "2026-01-15", "s2.xlsx", first, report_kind="cumulative")
    assert any("total crop area changed" in w for w in res["warnings"]) and not any("Rounding explains" in w for w in res["warnings"])
    assert notes_of(txt).count(pc.NOT_ROUNDING) == 1 and txt.count("ounding explains none") == 1 and pc.NOTES_TITLE_BAD in txt


def test_tool3_incremental_report_says_what_the_total_holds(tmp_path):
    bp, crops = th.boundary(tmp_path / "b.gpkg"), th.crop_squares(size=87)
    codes = th.harvest_classes(crops, th.step_rule(400))
    _, _, first = th.run(tmp_path, bp, ["region"], th.report(tmp_path / "r0.gpkg", crops, codes), "2026-01-05", "s0.xlsx")
    left = [g for g, c in zip(crops, codes) if c == 81]
    two = th.report(tmp_path / "r1.gpkg", left, th.harvest_classes(left, th.step_rule(900)))
    res, txt, _ = th.run(tmp_path, bp, ["region"], two, "2026-01-15", "s1.xlsx", first)
    text = notes_of(txt)
    assert res["kind"] == "incremental" and "with 2 decimals (with the harvest before this report). Adding the 2 shown rows" in text
    assert abs(num(r"Report layer, total with all decimals: ([\d,.]+) acres", text) - acres(left).sum()) < 1e-6
