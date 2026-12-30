"""Shapes and class fields of the inputs: a polygon with a corner that is no number is said with its row and place, a repair gives
polygons only, and only a field that is named like a class is one (synthetic data only). Run: python -m pytest -q tests/test_fix4_shapes.py"""
import re
import sys
from pathlib import Path

import numpy as np
import pytest
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402
import preprocess_classified as pc  # noqa: E402
from test_cloud_and_checks import run, warnings_of  # noqa: E402
from test_fixed_inputs import clean, fixes, result, save  # noqa: E402, F401
from test_postprocess_remaining import B, quiet  # noqa: E402
from test_raster_checks import box, cli, good, layer, lines  # noqa: E402, F401

GP = {"driver": "GPKG"}
CODES = np.array([81, 82, 81, 82], np.int32)
WORDS = np.array(["Remaining Cane", "Harvested", None, "Harvested"], dtype=object)


# ---------------------------------------------------------------- corners that are no numbers
@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_a_field_with_a_corner_that_is_no_number(good, bad):  # noqa: F811
    d, a, l1, _ = good
    ring = shapely.get_coordinates(box(100, 5, 195, 195))
    x, y = (ring.min(axis=0) + ring.max(axis=0)) / 2
    ring[1, 1] = bad
    code, txt = cli(d / "good.tif", layer(d / "n.gpkg", [box(5, 5, 90, 195), shapely.Polygon(ring)]), d / "o.gpkg")
    w = lines(txt, "WARNING")
    assert code == 0 and len(w) == 1 and not lines(txt, "FIXED") and "RESULT: OK WITH WARNINGS" in txt
    assert "row 2" in w[0] and f"near x {x:.0f}" in w[0] and "its land is not in the result" in w[0]


def test_the_same_for_the_other_tool(clean):  # noqa: F811
    d, inp, want = clean
    bad = shapely.Polygon([(500000, 100000), (500100, float("nan")), (500100, 100100)])
    _, txt = run(**dict(inp, final=save(d / "n.gpkg", [B(0, 0, 200, 100), bad], **GP)), out=d / "b.gpkg")
    assert result(d / "b.gpkg") == want and "corner that is not a number" in " ".join(warnings_of(txt)) and re.search(r"(row|number) 2\b", txt)
    assert "not a number" not in " ".join(fixes(txt))


@pytest.mark.parametrize("which", ["first", "last", "both", "middle"])
def test_an_outline_that_begins_at_a_corner_that_is_no_number(good, which):  # noqa: F811
    """The first corner of an outline stands twice in the file: it is said like any other one, whichever of the two is broken."""
    d, a, l1, _ = good
    p = save(d / "f.shp", [box(5, 5, 90, 195), box(100, 5, 195, 195)])
    raw, ring = bytearray(p.read_bytes()), shapely.get_coordinates(pc.from_wkb_safe(pc.vector_read(p)[2])[0][1])
    at = raw.index(ring[0].astype("<f8").tobytes(), len(raw) // 2 + 40)
    for k in dict(first=[0], last=[4], both=[0, 4], middle=[2])[which]:
        raw[at + 16 * k:at + 16 * k + 8] = np.array([np.nan], "<f8").tobytes()
    p.write_bytes(raw)
    code, txt = cli(d / "good.tif", p, d / "o.gpkg")
    w = lines(txt, "WARNING")
    assert code == 0 and len(w) == 1 and not lines(txt, "FIXED") and "row 2, near" in w[0] and "corner that is not a number" in w[0], txt


# ---------------------------------------------------------------- repaired polygons
def test_a_repaired_polygon_is_a_polygon(monkeypatch):
    """The repair of a polygon can leave a line behind: only the polygon parts are kept, with the same area."""
    tie = shapely.Polygon([(0, 0), (10, 10), (10, 0), (0, 10)])
    both = shapely.Polygon([(0, 0), (10, 0), (10, 10), (0, 10), (0, 0), (-5, 0), (0, 0)])                     # with a spike
    drawn = shapely.geometrycollections([shapely.box(0, 0, 1, 1), shapely.LineString([(2, 2), (3, 3)])])
    old = pc._mend
    monkeypatch.setattr(pc, "_mend", lambda x: shapely.geometrycollections([old(x), shapely.LineString([(20, 20), (30, 30)])]))
    got = pc.repair(np.array([tie, both, shapely.box(0, 0, 1, 1), drawn], dtype=object))
    assert [x.geom_type for x in got] == ["MultiPolygon", "Polygon", "Polygon", "GeometryCollection"]
    assert got[0].area == 50 and got[1].area == 100 and got[3] is drawn
    parts, rows = pc.clean_polygons(np.array([tie, both], dtype=object))
    assert len(parts) == 3 and rows.tolist() == [0, 0, 1]


# ---------------------------------------------------------------- the class field
@pytest.mark.parametrize("name, taken", [("Class", 1), ("gridcode", 1), ("DN", 1), ("LABEL", 1), ("old_class", 0), ("block", 0), ("zone", 0),
                                         ("status", 0), ("code", 0), ("prev_predicted", 0)])
def test_only_a_field_named_like_a_class_is_one(tmp_path, name, taken):
    g = [B(50 * i, 0, 50 * i + 50, 50) for i in range(4)]
    for k, v in enumerate((CODES, WORDS)):
        p = save(tmp_path / f"r{k}.gpkg", g, fields={name: v, "id": np.arange(4)}, **GP)
        assert pc.class_field(p) == ((name, "alone") if taken else (None, None))
    other = save(tmp_path / "o.gpkg", g, fields={name: np.array([81, 82, 83, 5], np.int32)}, **GP)
    assert pc.class_field(other) == (None, None)
    two = save(tmp_path / "t.gpkg", g, fields={name: CODES, "classname": CODES[::-1]}, **GP)
    if taken:
        with pytest.raises(pc.UserError, match="hold different classes"):
            pc.class_field(two)
    else:
        assert pc.class_field(two) == ("classname", "alone")


@pytest.mark.parametrize("role, name, said", [("FINAL", "remark", 0), ("FINAL", "class", 1), ("FINAL", "predicted", 1), ("cloud", "remark", 0),
                                              ("cloud", "class", 0), ("previous report", "last_season", 0), ("previous report", "Predicted", 1)])
def test_words_are_only_said_when_they_are_used(tmp_path, role, name, said):
    g = [B(50 * i, 0, 50 * i + 50, 50) for i in range(4)]
    pc.take_fixed()
    l1, x = save(tmp_path / "l1.gpkg", g, **GP), save(tmp_path / "x.gpkg", g, fields={name: WORDS}, **GP)
    look = {"FINAL": ppr.final_roles, "previous report": lambda p: ppr.read_previous(p, pc.pyproj.CRS(pc.vector_crs(l1)))}.get(role, lambda p: None)

    def read():
        pc.settle_crs([(l1, "L1"), (x, role)])
        try:
            look(x)
        except pc.UserError as e:
            assert "--class-field" in str(e)
    _, txt = quiet(read)
    assert len([f for f in fixes(txt) if "classes as words" in f]) == said, txt


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
