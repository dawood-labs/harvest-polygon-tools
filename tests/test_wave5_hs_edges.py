"""Tool 3: long edges of layers in degrees. The same in-between points for the units, the crop and the field survey; no row outside the
units on good files; one survey counts the same in both sheets; one fault of a file given in two roles is said once. Synthetic data."""
import numpy as np
import pyproj
import pytest
import shapely

import harvest_stats_excel as hs
import preprocess_classified as pc
from test_field_sheet import field_table
from test_harvest_stats_excel import ACRE, CRS, hidden, run, stats_table, write
from test_stats_report_date import D1, D2, lines

DEG = "EPSG:4326"
X0, Y0 = 600000.0, 1700000.0


def sq(x, y, w, h=None):
    return shapely.box(X0 + x, Y0 + y, X0 + x + w, Y0 + y + (h or w))


def deg(geoms):
    """Drawn in metres, saved in degrees with their corners only."""
    tr = pyproj.Transformer.from_crs(CRS, DEG, always_xy=True)
    return [shapely.transform(g, lambda c: np.column_stack(tr.transform(c[:, 0], c[:, 1]))) for g in geoms]


def crop(size, n=10, wide=2):
    s = size / n
    cells = [(i, j) for i in range(wide * n) for j in range(n)]
    return [sq(i * s, j * s, s) for i, j in cells], [82 if j < 3 else 81 for i, j in cells]


@pytest.mark.parametrize("size", [1000, 2000, 10000])
@pytest.mark.parametrize("crop_in", ["metres", "degrees"])
def test_no_row_outside_for_units_that_hold_the_crop(tmp_path, size, crop_in):
    geoms, cls = crop(size)
    bp = write(tmp_path / "b.gpkg", deg([sq(0, 0, size), sq(size, 0, size)]), {"unit": ["A", "B"]}, crs=DEG)
    rp = write(tmp_path / "r.gpkg", geoms if crop_in == "metres" else deg(geoms), {"predicted": cls},
               crs=CRS if crop_in == "metres" else DEG)
    _, txt, out = run(tmp_path, bp, ["unit"], rp, D1, "o.xlsx")
    assert txt.splitlines()[-1] == "RESULT: OK" and "lie outside" not in txt and "new in this report" not in txt, txt
    values = hidden(out)[1]
    assert {k for k, v in values.items() if sum(v[D1].values()) > 0.001} == {("A",), ("B",)}
    for v in values.values():                                      # (nothing is counted twice either)
        assert sum(v[D1].values()) == pytest.approx(size * size / ACRE, rel=1e-4) or sum(v[D1].values()) < 0.001


def test_crop_really_outside_is_still_said(tmp_path):
    geoms, cls = crop(2000)
    bp = write(tmp_path / "b.gpkg", deg([sq(0, 0, 2000), sq(2000, 0, 2000)]), {"unit": ["A", "B"]}, crs=DEG)
    rp = write(tmp_path / "r.gpkg", geoms + [sq(0, 2000, 100, 50)], {"predicted": cls + [81]})
    _, txt, out = run(tmp_path, bp, ["unit"], rp, D1, "o.xlsx")
    assert any("lie outside every boundary polygon" in x for x in lines(txt, "NOTE")), txt
    assert sum(hidden(out)[1][hs.OUTSIDE_KEY][D1].values()) == pytest.approx(5000 / ACRE, abs=0.02)


def test_edges_of_all_three_layers_get_the_same_points(tmp_path):
    """One polygon given as the unit, the crop and the field: every reader makes the same shape of it."""
    g = [shapely.box(3.0, 20.0, 3.05, 20.03)]
    p = write(tmp_path / "x.gpkg", g, {"predicted": [81]}, crs=DEG)
    crs = pyproj.CRS(CRS)
    got = {what: hs.read_polygons(p, ["predicted"], crs, what)[0] for what in ("boundary", "report", "report before")}
    survey = hs.clean_projected(np.array(g, dtype=object), DEG, crs, edges=True)[0]
    assert shapely.get_num_coordinates(survey[0]) > 40
    for what, parts in got.items():
        if what != "boundary":
            assert shapely.to_wkb(parts[0]) == shapely.to_wkb(survey[0]), what
    assert shapely.difference(survey[0], got["boundary"][0]).area < 1e-6             # (the unit: with the land of its straight edges)


def test_one_survey_gives_the_same_areas_in_both_sheets(tmp_path):
    geoms, cls = crop(4000, 8)
    fields = [sq(x, y, 1000) for x in range(0, 8000, 1000) for y in range(0, 4000, 1000)]
    ids = [f"P{i:02d}" for i in range(len(fields))]
    fp = write(tmp_path / "f.gpkg", deg(fields), {"plot_id": ids}, crs=DEG)
    rp = write(tmp_path / "r.gpkg", geoms, {"predicted": cls})
    _, txt, out = run(tmp_path, fp, ["plot_id"], rp, D1, "o.xlsx", fields=fp, field_id="plot_id")
    assert txt.splitlines()[-1] == "RESULT: OK" and "lie outside" not in txt and "new in this report" not in txt, txt
    meta, values, _, by_field = hs.read_previous_all(out)
    for i in ids:
        a, b = values[(i,)][D1], by_field[(i,)][D1]
        assert set(a) == set(b) and all(abs(a[c] - b[c]) < 1e-9 for c in a), (i, a, b)
    _, head, rows, *_ = field_table(out)                           # the area of the survey itself is not made larger
    k = head.index(next(h for h in head if h and str(h).startswith("Survey")))
    assert all(rows[i][k] == pytest.approx(1e6 / ACRE, abs=0.004) for i in ids)


def test_layers_without_long_edges_come_back_as_they_are(tmp_path):
    crs = pyproj.CRS(CRS)
    for geoms, system in ((deg([sq(0, 0, 200), sq(200, 0, 200)]), DEG), ([sq(0, 0, 9000)], CRS)):
        g = np.array(geoms, dtype=object)
        parts, row = hs.clean_projected(g, system, crs, edges=True)
        got = hs.with_edge_land(parts, row, g, system, crs)
        assert got[0] is parts and got[1] is row


def test_land_beside_an_edge_never_leaves_its_unit():
    """The strips fill no other unit and overlap nothing; the parts stay in the order of the rows."""
    crs = pyproj.CRS(CRS)
    g = np.array(deg([sq(i * 3000, j * 3000, 3000) for i in range(3) for j in range(3)]), dtype=object)
    first, row = hs.clean_projected(g, DEG, crs, edges=True)
    parts, rows = hs.with_edge_land(first, row, g, DEG, crs)
    assert len(parts) == len(first) and (np.diff(rows) >= 0).all() and shapely.area(parts).sum() > shapely.area(first).sum() + 1
    assert abs(shapely.area(parts).sum() - shapely.union_all(parts).area) < 0.05
    plain = shapely.union_all(pc.project_geoms(g, DEG, crs, 1))
    assert shapely.difference(plain, shapely.union_all(parts)).area < 0.1


def test_one_fault_of_a_layer_in_two_roles_is_said_once(tmp_path):
    bow = shapely.Polygon([(X0, Y0), (X0 + 900, Y0 + 900), (X0 + 900, Y0), (X0, Y0 + 900)])
    fields = [bow, sq(1000, 0, 900), sq(1800, 0, 900), sq(3000, 0, 900)]
    fp = write(tmp_path / "f.gpkg", fields, {"plot_id": ["P1", "P2", "P3", "p3 "], "zone": list("aabb")})
    rp = write(tmp_path / "r.gpkg", [sq(1000, 0, 900), sq(3000, 0, 900)], {"predicted": [81, 82]})
    _, txt, _ = run(tmp_path, fp, ["plot_id"], rp, D1, "o.xlsx", fields=fp, field_id="plot_id")
    said = [x for x in txt.splitlines() if x.startswith(("FIXED: ", "WARNING: ", "NOTE: "))]
    for words in ("overlap each other", "more than one way", "cross"):
        assert len([x for x in said if words in x]) <= 1, (words, said)
    shapes = [x for x in said if "field survey" in x or "boundary" in x]
    kinds = [x.replace("field survey", "").replace("boundary", "") for x in shapes]
    assert len(kinds) == len(set(kinds)) and any("field survey" in x for x in shapes), said
    # two files: each says its own fault
    b2 = write(tmp_path / "b.gpkg", fields, {"unit": list("abcd")})
    _, txt, _ = run(tmp_path, b2, ["unit"], rp, D2, "p.xlsx", fields=fp, field_id="plot_id")
    assert len([x for x in lines(txt, "FIXED") + lines(txt, "WARNING") if "field survey" in x]) >= 1
    assert len([x for x in lines(txt, "FIXED") + lines(txt, "WARNING") if "boundary" in x]) >= 2, txt


@pytest.mark.parametrize("words, said", [(["Coração", "São João", "Açaí"], "read as UTF-8 (3 names)"),
                                         (["หนองบัว", "บ้านใหม่", "ก้าวหน้า"], "read as Thai (UTF-8) (3 names)")])
def test_the_line_about_letters_names_what_was_read(tmp_path, words, said):
    wrong = [w.encode("utf-8").decode("cp1252", "replace") for w in words]
    if any("\ufffd" in w for w in wrong):
        wrong = [w.encode("utf-8").decode("latin-1") for w in words]
    bp = write(tmp_path / "b.gpkg", [sq(i * 1000, 0, 1000) for i in range(3)], {"unit": wrong})
    rp = write(tmp_path / "r.gpkg", [sq(100, 100, 2700, 500)], {"predicted": [81]})
    _, txt, out = run(tmp_path, bp, ["unit"], rp, D1, "o.xlsx")
    assert len(lines(txt, "FIXED")) == 1 and said in lines(txt, "FIXED")[0], txt
    assert {k[0] for k in hidden(out)[1]} == set(words)
    assert stats_table(out)[1]


@pytest.mark.parametrize("fault", ["letters", "no system"])
def test_letters_and_place_of_a_layer_in_two_roles_are_said_once(tmp_path, fault):
    names = ["Coração", "São João", "Açaí"]
    if fault == "letters":
        names = [w.encode("utf-8").decode("latin-1") for w in names]
    units = [sq(i * 1000, 0, 1000) for i in range(3)]
    fp = write(tmp_path / "f.gpkg", units if fault == "letters" else deg(units), {"plot_id": names}, crs=CRS if fault == "letters" else None)
    rp = write(tmp_path / "r.gpkg", [sq(100, 100, 2700, 300), sq(100, 500, 2700, 300)], {"predicted": [81, 82]})
    for _ in range(2):                                            # (a second run in the same program says it again)
        _, txt, out = run(tmp_path, fp, ["plot_id"], rp, D1, "o.xlsx", fields=fp, field_id="plot_id")
        assert len(lines(txt, "FIXED")) == 1 and not lines(txt, "WARNING"), txt
    assert {k[0] for k in hidden(out)[1] if k != hs.OUTSIDE_KEY} == {"Coração", "São João", "Açaí"}


def test_crop_that_is_the_field_is_taken_whole(tmp_path):
    """Fields that stand alone and are the crop themselves: nothing is left over, not even a rest of the reckoning."""
    fields = deg([sq(x + 20, y + 20, 960) for x in range(0, 4000, 1000) for y in range(0, 3000, 1000)])
    fp = write(tmp_path / "f.gpkg", fields, {"plot_id": [f"P{i:02d}" for i in range(12)]}, crs=DEG)
    rp = write(tmp_path / "r.gpkg", fields, {"predicted": [81, 82] * 6}, crs=DEG)
    _, _, out = run(tmp_path, fp, ["plot_id"], rp, D1, "o.xlsx", fields=fp, field_id="plot_id")
    _, values, _, by_field = hs.read_previous_all(out)
    assert len(values) == len(by_field) == 12 and hs.OUTSIDE_KEY not in values and hs.OUTSIDE_KEY not in by_field
