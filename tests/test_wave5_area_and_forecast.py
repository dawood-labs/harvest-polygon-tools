"""Tests of the area notes when areas differ, of the area fields of the inputs, of a latest period with almost no harvest and of
several earlier reports (synthetic coordinates only).
Run: python -m pytest -q tests/test_wave5_area_and_forecast.py"""
import re
import sys
from pathlib import Path

import numpy as np
import openpyxl
import pyogrio.raw
import pytest
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import harvest_stats_excel as hs  # noqa: E402
import postprocess_remaining as ppr  # noqa: E402
import preprocess_classified as pc  # noqa: E402
import test_harvest_stats_excel as th  # noqa: E402
from test_area_notes import acres, flat, layer, notes_of, num  # noqa: E402
from test_cloud_and_checks import run, warnings_of  # noqa: E402
from test_postprocess_remaining import CRS, B, quiet, write  # noqa: E402


# ---------------------------------------------------------------- no cause that was not measured
def test_a_missing_field_inside_the_limit_is_not_called_noise(tmp_path):
    """A small field of L1 that the layer lacks is inside the limit of a very large area: the row says only that."""
    big = [shapely.segmentize(B(i * 5000, 0, i * 5000 + 5000, 20000), 500) for i in range(4)]
    l1, f = write(tmp_path / "l1.gpkg", big), write(tmp_path / "f.gpkg", big[:2])
    run(f, l1, tmp_path / "o.gpkg")
    more = write(tmp_path / "l1b.gpkg", big + [B(-500, 0, -482, 20)])
    res, txt = quiet(ppr.check_layer, tmp_path / "o.gpkg", more, workers=2, utm=CRS)
    assert res["area_equal"] and pc.WITHIN_LIMIT in flat(txt) and "noise of the" not in txt
    assert pc.NOT_ROUNDING not in flat(txt) and pc.NOTES_TITLE in txt


def test_the_three_answers_about_a_difference():
    pc._GAPS.update(seen=False, failed=False)
    assert pc.exact_rows(0.0, True, pc.ACRES) == [] and flat(" ".join(r[0] for r in pc.exact_rows(0.4, True, pc.ACRES))) == pc.WITHIN_LIMIT
    title, rows = pc.area_notes(pc.ACRES, 5.0)
    assert title == pc.NOTES_TITLE and pc.NOT_ROUNDING not in flat(" ".join(r[0] for r in rows))
    assert pc.exact_rows(9.0, False, pc.ACRES) == []
    title, rows = pc.area_notes(pc.ACRES, 5.0)
    assert title == pc.NOTES_TITLE_BAD and flat(" ".join(r[0] for r in rows)).count(pc.NOT_ROUNDING) == 1
    assert pc.area_notes(pc.ACRES, 5.0)[0] == pc.NOTES_TITLE                    # (said once, the next run starts anew)


def test_check_of_a_layer_that_does_not_fit_does_not_calm_the_reader(tmp_path):
    l1, f = write(tmp_path / "l1.gpkg", [B(0, 0, 200, 200)]), write(tmp_path / "f.gpkg", [B(0, 0, 200, 100)])
    run(f, l1, tmp_path / "o.gpkg")
    res, txt = quiet(ppr.check_layer, tmp_path / "o.gpkg", write(tmp_path / "l1b.gpkg", [B(0, 0, 200, 200), B(400, 0, 500, 100)]),
                     workers=2, utm=CRS)
    assert not res["area_equal"] and pc.NOTES_TITLE_BAD in txt and "none of this is an error" not in txt
    assert notes_of(txt).count(pc.NOT_ROUNDING) == 1


def test_more_cane_than_before_is_a_difference_of_the_notes(tmp_path):
    l1 = write(tmp_path / "l1.gpkg", [B(0, 0, 200, 200)])
    run(write(tmp_path / "f1.gpkg", [B(0, 0, 200, 100)]), l1, tmp_path / "o1.gpkg")
    _, txt = run(write(tmp_path / "f2.gpkg", [B(0, 0, 200, 180)]), l1, tmp_path / "o2.gpkg", prev=tmp_path / "o1.gpkg")
    assert any("more cane is standing in FINAL" in w and "Rounding" not in w for w in warnings_of(txt)) and pc.NOT_ROUNDING in notes_of(txt)


# ---------------------------------------------------------------- the area field of an input
def test_overlapping_clouds_are_measured_one_by_one(tmp_path):
    l1, f = write(tmp_path / "l1.gpkg", [B(0, 0, 600, 100)]), write(tmp_path / "f.gpkg", [B(0, 0, 500, 100)])
    cl = [B(0, 0, 150, 100), B(100, 0, 250, 100)]
    right = layer(tmp_path / "c.gpkg", cl, area_ac=np.round(acres(cl), 3))
    text = notes_of(run(f, l1, tmp_path / "o.gpkg", cloud=right)[1])
    assert "Polygons of the cloud file overlap each other: 1.236 acres are counted once." in text and "another way" not in text
    wrong = layer(tmp_path / "w.gpkg", cl, area_ac=acres(cl) * 1.1)
    text = notes_of(run(f, l1, tmp_path / "w_o.gpkg", cloud=wrong)[1])
    assert abs(num(r"cloud file adds up to [\d.]+, its shapes measure ([\d.]+) now", text) - acres(cl).sum()) < 6e-4
    alone = layer(tmp_path / "a.gpkg", cl[:1], area_ac=np.round(acres(cl[:1]), 3))
    assert "cloud file" not in notes_of(run(f, l1, tmp_path / "a_o.gpkg", cloud=alone)[1])


def test_geojson_area_field_is_read_without_the_shapes(tmp_path, monkeypatch):
    g = [B(i * 100, 0, i * 100 + 100, 100) for i in range(4)]
    path = tmp_path / "a.geojson"

    def make(names, cols):
        pyogrio.raw.write(str(path), geometry=shapely.to_wkb(np.array(g, dtype=object)), field_data=cols, fields=names,
                          geometry_type="Polygon", crs="EPSG:4326", driver="GeoJSON")
    make(["note", "area_ha"], [np.array(['"area_ha": 9', "b", None, "d"], dtype=object), np.array([1.5, np.nan, 2.25, 1e-3])])
    monkeypatch.setattr(pc, "vector_read", lambda *a, **k: pytest.fail("the shapes were read again"))
    monkeypatch.setattr(pc, "vector_info", lambda *a, **k: pytest.fail("the file was opened again"))
    assert pc.own_area(path) == {"field": "area_ha", "unit": "hectares", "sum": 3.751, "rows": 3}
    assert pc.own_area(path, np.array([True, True, False, False])) == {"field": "area_ha", "unit": "hectares", "sum": 1.5, "rows": 1}
    make(["area_ac"], [np.array(["2.5", "x", "1", "2"], dtype=object)])
    assert pc.own_area(path) is None
    make(["area"], [np.ones(4)])
    assert pc.own_area(path) is None
    path.write_text(path.read_text().replace('"area": 1.0', '"area_ac": 1.0, "more": { "area_ac": 1.0 }'))
    assert pc.own_area(path) is None                                                     # (the name stands twice: not certain)


def test_two_sums_that_read_the_same():
    own = {"field": "area_ac", "unit": "acres", "sum": 34.1064, "rows": 9}
    assert pc.own_area_note("L1 file", own, 34.1056 * pc.ACRE_M2, pc.ACRES) == \
        "Field area_ac of the L1 file adds up to 34.106, its shapes measure the same at 3 decimals."
    km = {"field": "area_km2", "unit": "km2", "sum": 1.000002, "rows": 1}
    assert "only 0.000001)" in pc.own_area_note("L1 file", km, 1e6, pc.get_unit("km2"))


def test_check_names_the_area_fields_of_l1_and_of_the_previous_report(tmp_path):
    g = [B(0, 0, 200, 100), B(0, 100, 200, 200)]
    l1 = layer(tmp_path / "l1.gpkg", g, area_ac=acres(g) * 1.02)
    prev = layer(tmp_path / "p.gpkg", g, predicted=np.array([82, 81]), area_ac=acres(g) * 1.03)
    done = layer(tmp_path / "o.gpkg", g, predicted=np.array([82, 81]), area_ac=np.round(acres(g), 3))
    _, txt = quiet(ppr.check_layer, done, l1, prev=prev, workers=2, utm=CRS)
    text = notes_of(txt)
    assert "Field area_ac of the L1 file adds up to 10.082" in text and "Field area_ac of the previous report adds up to 10.181" in text


def test_tool3_names_the_area_fields_of_the_boundary_and_the_survey(tmp_path):
    crops = th.crop_squares(size=87)
    units = [B(0, 0, 1000, 2000), B(1000, 0, 2000, 2000)]
    names = np.array(["a", "b"], dtype=object)
    bp = layer(tmp_path / "b.gpkg", units, region=names, area_ac=acres(units) * 1.01)
    fp = layer(tmp_path / "f.gpkg", units, fid_no=names, area_ac=acres(units) * 1.02)
    rp = th.report(tmp_path / "r.gpkg", crops, [81] * len(crops))
    _, txt, _ = th.run(tmp_path, bp, ["region"], rp, "2026-01-05", "s.xlsx", fields=fp, field_id="fid_no")
    text = notes_of(txt)
    assert abs(num(r"Field area_ac of the boundary adds up to ([\d.,]+),", text) - acres(units).sum() * 1.01) < 6e-4
    assert abs(num(r"Field area_ac of the field survey adds up to ([\d.,]+),", text) - acres(units).sum() * 1.02) < 6e-4


def test_dropped_pieces_have_a_line():
    assert pc.dropped_note(0.0, pc.ACRES) == "" and pc.dropped_note(0.0021, pc.ACRES) == "Pieces under 0.01 m2 were dropped: 0.002 acres in all."


# ---------------------------------------------------------------- Tool 3: almost no harvest in the latest period
@pytest.mark.parametrize("m2, finish", [(1, False), (40, False), (40000, True)])
def test_a_finish_date_needs_a_real_harvest(tmp_path, m2, finish):
    crops = th.crop_squares(size=87)
    codes = th.harvest_classes(crops, th.step_rule(400))
    k = codes.index(81)
    a, b, c, d = crops[k].bounds
    if m2 < 87 * 87:
        w = m2 / 87
        two, new = crops[:k] + crops[k + 1:] + [shapely.box(a, b, a + w, d), shapely.box(a + w, b, c, d)], codes[:k] + codes[k + 1:] + [82, 81]
    else:
        two, new = crops, th.harvest_classes(crops, th.step_rule(600))
    bp = th.boundary(tmp_path / "b.gpkg")
    first = th.run(tmp_path, bp, ["region"], th.report(tmp_path / "r0.gpkg", crops, codes), "2026-01-05", "s0.xlsx")[2]
    res, _, out = th.run(tmp_path, bp, ["region"], th.report(tmp_path / "r1.gpkg", two, new), "2026-01-15", "s1.xlsx", first)
    cells = [str(c.value) for row in openpyxl.load_workbook(out)["Dashboard"].iter_rows() for c in row if c.value]
    assert any("no finish date can be estimated" in t for t in cells) != finish
    assert any("At the pace" in t for t in cells) == finish, cells


def test_a_slow_start_keeps_its_date():
    res = {"pace": [None, 1.0], "period": [1, 10], "remaining": 3000.0, "dates": ["05-01-2026", "15-01-2026"], "unit": {"decimals": 3}}
    assert hs.forecast(res)[0] == 3000 and hs.forecast(dict(res, remaining=4000.0)) is None


# ---------------------------------------------------------------- Tool 2: several earlier reports, class numbers of another kind
@pytest.mark.parametrize("first, second, said", [(81, 82, 0), (82, 81, 0), (81, 81, 2)])
def test_a_first_report_without_harvest_is_right_when_a_later_one_has_it(tmp_path, first, second, said):
    g = [B(0, 0, 200, 100), B(0, 100, 200, 200)]
    l1, f = write(tmp_path / "l1.gpkg", g), write(tmp_path / "f.gpkg", g[1:])
    p0 = layer(tmp_path / "HM_2025-12-20.gpkg", g, predicted=np.array([first, 81]))
    p1 = layer(tmp_path / "HM_2026-01-10.gpkg", g, predicted=np.array([second, 81]))
    _, txt = run(f, l1, tmp_path / "HM_2026-01-20.gpkg", prev=[p0, p1])
    assert sum("nothing was kept as harvested" in flat(w) for w in warnings_of(txt)) == said
    assert sum("That is right when it was made before the harvest began" in flat(w) for w in warnings_of(txt)) == (said == 0)
    _, txt = quiet(ppr.check_layer, tmp_path / "HM_2026-01-20.gpkg", l1, prev=[p0, p1], workers=2, utm=CRS)
    assert len(re.findall("nothing was kept as harvested", flat(txt))) == said


@pytest.mark.parametrize("name, numbers, said", [("plot_no", [80, 82, 83, 85], 0), ("plot_no", [81, 82, 81, 81], 1),
                                                  ("class_id", [1, 82, 1, 1], 1), ("class_id", [81, 82, 81, 81], 1)])
def test_other_numbers_give_a_line_only_in_a_field_named_class(tmp_path, name, numbers, said):
    """class_id with 1 and 82: harvested land may be lost there, so it is said."""
    g = [B(i * 100, 0, i * 100 + 100, 100) for i in range(4)]
    l1 = write(tmp_path / "l1.gpkg", g + [B(400, 0, 500, 100)])
    f = layer(tmp_path / "f.gpkg", g, predicted=np.array([None] * 4, dtype=object), **{name: np.array(numbers)})
    _, txt = run(f, l1, tmp_path / "o.gpkg")
    assert sum("which is not used" in w for w in warnings_of(txt)) == said


@pytest.mark.parametrize("m2, same", [(0.02, True), (1.0, False)])
def test_the_same_report_again_is_seen_through_a_hair_of_difference(tmp_path, m2, same):
    """A few square centimetres between two counts of one report are no new harvest; a square metre is."""
    now = {"values": {("a",): {"81": 5.0, "82": 1.0 + m2 / pc.ACRE_M2}}, "outside": {}}
    assert hs.same_areas({("a",): {"2026-01-05": {"81": 5.0, "82": 1.0}}}, "2026-01-05", now, pc.ACRES) == same


def test_the_most_that_rounding_can_change_is_rounded_up():
    assert [pc.most_text(v, pc.ACRES) for v in (0.0002, 0.0012, 0.002)] == [pc.area_text(v, pc.ACRES) for v in (0.001, 0.002, 0.002)]
