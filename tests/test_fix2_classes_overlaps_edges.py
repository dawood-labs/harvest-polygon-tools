"""Tool 2 and its --check: the class field whatever its name, every WARNING counted, land that lies in two polygons, long
straight cloud edges (synthetic coordinates only). Run: python -m pytest -q tests/test_fix2_classes_overlaps_edges.py"""
import re
import sys
from pathlib import Path

import numpy as np
import pytest
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402

from test_cloud_and_checks import base_args, case, classed, cli, run  # noqa: E402
from test_fix_tool2_roles import land, layer  # noqa: E402
from test_fixed_inputs import fixes, save  # noqa: E402
from test_postprocess_remaining import ACRE, CRS, B, same_set, write  # noqa: E402
from test_roles_inputs import ac, warns  # noqa: E402

pc = ppr.pc
G = [B(0, 0, 200, 60), B(0, 60, 200, 100)]                # 81 and 232 of the checked layer: 12,000 and 8,000 m2


@pytest.fixture
def d(tmp_path):
    return tmp_path


def last(txt):
    return [x for x in txt.splitlines() if x.strip()][-1]


def told_all(txt):
    """The last line gives the number of WARNINGs that were printed, wherever they stand."""
    n, m = len(re.findall(r"^\s*WARNING:", txt, re.M)), re.search(r"(\d+) WARNING line", last(txt))
    return n == (int(m.group(1)) if m else 0) and (n == 0 or "RESULT: OK (" not in last(txt) and not last(txt).endswith("OK"))


def check(layer_, l1, *more):
    return cli(["--check", layer_, "--l1", l1, "--utm", "31N", "--workers", "2", *more])


def acres(txt, code):
    return float(re.search(rf"^  {code}  \S.*?([\d,]+\.\d{{3}})$", txt, re.M).group(1).replace(",", ""))


# ---------------------------------------------------------------- the class field
@pytest.mark.parametrize("name, values", [
    ("class", ["81 - Remaining cane", "232 - Cloud"]), ("label", ["81 Remaining", "232 Cloud"]),
    ("Class_Name", ["Remaining (81)", "Cloud (232)"]), ("gridcode", [81, 232]), ("DN", ["81", "232"])])
def test_cloud_rows_are_found_in_a_class_field(d, name, values):
    l1, _, r1 = case(d)
    res, txt = run(layer(d / "f.gpkg", G, **{name: values}), l1, d / "o.gpkg", prev=r1)
    assert same_set(land(res, 232), [G[1]], 0.05) and same_set(land(res, 81), [G[0]], 0.05)
    assert f"its field '{name}' is used" in " ".join(fixes(txt)) and f"1 polygon / {ac(8000)} of class 232" in " ".join(fixes(txt))


@pytest.mark.parametrize("name, values, said", [
    ("status", ["81 - Remaining cane", "232 - Cloud"], 1), ("remarks", ["Standing", "Harvested"], 1), ("code", ["Not harvested", "harvested"], 1),
    ("status", ["Remaining", "Cloud"], 1), ("status", [None, "clouds"], 1), ("Class", [0, 232], 1), ("label", ["cane", "232 Cloud"], 1),
    ("state", [81, 82], 1), ("code", ["81", "82.0"], 1), ("block", [None, 82], 1),
    ("status", ["Remaining", "Cloudy"], 0), ("status", ["cane", "Cloud cover"], 0), ("remarks", ["cane", "harvested in May"], 0),
    ("x", [0, 232], 0), ("status", ["81 Cloud", "232 Cloud"], 0), ("status", ["Standing", "standing"], 0), ("block", [82, 83], 0),
    ("block", [81, 81], 0)])
def test_classes_that_are_not_certain_give_one_warning_with_the_area(d, name, values, said):
    """A field of another name is named when every filled row is a class word or a code of a report, and one says harvested or
    cloud; free text and other numbers are not."""
    l1, _, r1 = case(d)
    res, txt = run(layer(d / "f.gpkg", G, **{name: values}), l1, d / "o.gpkg", prev=r1)
    w = warns(txt, "which is not used")
    assert len(w) == said and (not said or f"'{name}'" in w[0] and f"--class-field {name}" in w[0] and "1 polygon / " + ac(8000) in w[0]), txt
    assert same_set(land(res, 81), [B(0, 0, 200, 100)], 0.05)


def test_codes_beside_other_codes_are_named(d):
    """Only in a field whose name says class."""
    l1, _, r1 = case(d)
    g = [B(20 * i, 0, 20 * i + 20, 100) for i in range(10)]
    for name, n in (("label", 1), ("dn", 1), ("code", 0)):                   # (only a field whose name says class)
        _, txt = run(layer(d / f"{name}_in.gpkg", g, **{name: [81, 232, 1, 81, 232, 1, 81, 81, 81, 81]}), l1, d / f"o{name}.gpkg", prev=r1)
        w = warns(txt, "which is not used")
        assert len(w) == n and (not n or "2 polygons / " + ac(4000) in w[0] and f"'{name}'" in w[0]), txt


def test_predicted_without_a_class_beside_another_field(d):
    """`predicted` stays the class field: 0 is remaining cane with a WARNING, the field beside it is named only when all of it is empty."""
    l1, _, r1 = case(d)
    res, txt = run(layer(d / "f.gpkg", G, predicted=[0, 0], Class=[81, 232]), l1, d / "o.gpkg", prev=r1)
    assert "'Class'" not in txt and len(warns(txt, "another class in the field 'predicted'")) == 1
    assert not len(land(res, 232)) and same_set(land(res, 81), G, 0.05)
    _, txt = run(layer(d / "e.gpkg", G, predicted=[None, None], Class=[81, 232]), l1, d / "p.gpkg", prev=r1)
    assert len(warns(txt, "'Class', which is not used")) == 1 and "'Class'" not in " ".join(fixes(txt))


def test_ordinary_fields_give_no_line(d):
    l1, _, r1 = case(d)
    for k, fields in enumerate((dict(report=["Harvest Monitoring", "Harvest Monitoring"]), dict(note=["not harvested", "no cloud"]),
                                dict(farm=[81, 90]), dict(id=[1, 2]), dict(status=["Remaining", "Cloudy"]), dict(remarks=["cane", "harvested in May"]),
                                dict(x=[0, 232]), dict(status=["81 Cloud", "232 Cloud"]), dict(share=[0.0, 40.0]), dict(note=["cane", "82 trees"]))):
        _, txt = run(layer(d / f"in{k}.gpkg", G, **fields), l1, d / f"o{k}.gpkg", prev=r1)
        assert not fixes(txt) and not warns(txt, "FINAL"), (fields, txt)


# ---------------------------------------------------------------- every WARNING is counted
def test_previous_beside_this_l1_is_counted(d):
    l1, f2, _ = case(d)
    prev = classed(d / "beside.gpkg", [B(0, 0, 200, 180), B(210, 0, 400, 200)], [81, 82])
    code, txt = cli(base_args(f2, l1, prev) + ["--out", d / "o.gpkg"])
    assert len(warns(txt, "no harvested polygon of the previous report lies on this L1")) == 1 and told_all(txt), txt
    assert code == 0 and last(txt).startswith("RESULT: OK WITH WARNINGS")


def test_incremental_l1_gives_only_the_note(d):
    f2 = write(d / "f2.gpkg", [B(0, 0, 200, 100)])
    prev = classed(d / "prev.gpkg", [B(0, 0, 200, 150), B(300, 0, 400, 100)], [81, 82])      # the harvested field lies apart
    rest = write(d / "rest.gpkg", [B(0, 0, 200, 150)])
    code, txt = cli(base_args(f2, rest, prev) + ["--out", d / "o.gpkg"])
    assert code == 0 and "lies on this L1" not in " ".join(txt.split()) and txt.count("an incremental report") == 1 and told_all(txt)


def test_warnings_inside_the_block_are_counted(d, monkeypatch):
    l1, f2, r1 = case(d)
    real = ppr.rule_check
    monkeypatch.setattr(ppr, "mend_saved", lambda *a: None)
    monkeypatch.setattr(ppr, "rule_check", lambda *a: dict(real(*a), not82=1.5))
    code, txt = cli(base_args(f2, l1, r1) + ["--out", d / "o.gpkg"])
    assert code == ppr.EXIT_RULE and "breaks a rule above" in txt and "RESULT: NOT OK" in last(txt) and told_all(txt), txt


# ---------------------------------------------------------------- --check: land in two polygons
def season(d):
    """L1 200 x 200 m; harvested before: y > 150; cloud: x < 50, y < 40; new harvest: 100 < y < 150."""
    l1, f2, r1 = case(d)
    cloud = write(d / "cloud.gpkg", [B(0, 0, 50, 40)])
    run(f2, l1, d / "good.gpkg", prev=r1, cloud=cloud)
    return l1, r1, cloud, [(B(0, 0, 200, 100).difference(B(0, 0, 50, 40)), 81), (B(0, 100, 200, 200), 82), (B(0, 0, 50, 40), 232)]


def drawn(path, rows):
    g = pc.project_geoms(np.array([x for x, _ in rows], dtype=object), CRS, 4326)
    m2 = shapely.area(np.array([x for x, _ in rows], dtype=object))
    return save(path, g, fields={"predicted": np.array([c for _, c in rows], np.int32), "area_ac": np.round(m2 / ACRE, 3)},
                driver="GPKG", crs="EPSG:4326")


def test_check_names_the_class_of_land_in_two_polygons(d):
    l1, r1, cloud, rows = season(d)
    code, txt = check(drawn(d / "good2.gpkg", rows), l1, "--previous", r1, "--cloud", cloud)
    assert code == 0 and last(txt) == "RESULT: OK" and "none, nothing had to be repaired" in txt, txt
    bad = drawn(d / "bad.gpkg", rows + [(B(100, 90, 140, 190), 81), (B(10, 10, 40, 30), 81)])
    code, txt = check(bad, l1, "--previous", r1, "--cloud", cloud, "--out", d / "copy.gpkg")
    line = [x for x in fixes(txt) if "covered twice" in x]
    assert len(line) == 1 and ac(4000 + 600) in line[0]
    assert f"{ac(1600)} drawn as 81 and 82 -> 82 (harvested in the previous report)" in line[0]
    assert f"{ac(2000)} drawn as 81 and 82 -> 81" in line[0]
    assert f"{ac(600)} drawn as 81 and 232 -> 232 (under the cloud)" in line[0]
    w = warns(txt, "drawn as harvested (82) and as remaining cane (81)")
    assert len(w) == 1 and ac(2000) in w[0] and "does not have it as harvested" in w[0]
    assert not [x for x in fixes(txt) if "had another class" in x]            # said once, not twice
    assert code == 0 and last(txt).startswith("RESULT: OK WITH WARNINGS") and told_all(txt)
    assert abs(acres(txt, 82) - 18000 / ACRE) < 0.0011 and abs(acres(txt, 232) - 2000 / ACRE) < 0.0011
    res = {"written": d / "copy.gpkg"}
    assert same_set(land(res, 82), [B(0, 100, 200, 200).difference(B(100, 100, 140, 150))], 0.05)
    assert same_set(land(res, 232), [B(0, 0, 50, 40)], 0.05)


def test_check_without_previous_or_cloud_warns_about_both(d):
    l1, r1, cloud, rows = season(d)
    bad = drawn(d / "bad.gpkg", rows + [(B(100, 90, 140, 190), 81), (B(10, 10, 40, 30), 81)])
    code, txt = check(bad, l1, "--out", d / "copy.gpkg")
    assert len(warns(txt, "no previous report was given")) == 1 and ac(3600) in warns(txt, "no previous report was given")[0]
    assert len(warns(txt, "no cloud file was given")) == 1 and ac(600) in warns(txt, "no cloud file was given")[0]
    assert "OK WITH WARNINGS" in last(txt) and told_all(txt)


def test_check_same_class_twice_needs_no_warning(d):
    l1, r1, cloud, rows = season(d)
    code, txt = check(drawn(d / "bad.gpkg", rows + [(B(60, 10, 100, 60), 81), (B(150, 160, 190, 190), 82)]), l1, "--previous", r1,
                      "--cloud", cloud, "--out", d / "copy.gpkg")
    line = [x for x in fixes(txt) if "covered twice" in x]
    assert len(line) == 1 and ac(2000 + 1200) in line[0] and "->" in line[0] and "drawn as" not in line[0]
    assert code == 0 and "WARNING" not in txt and "RESULT: OK (" in last(txt)


# ---------------------------------------------------------------- long straight edges of the cloud
def long_case(d, side="south", km=40):
    """A cloud drawn in degrees as one box of `km`: its south (north) edge is a curve in the projected system. L1 lies
    across the middle of that edge. Returns the inputs and the drawn box."""
    y = shapely.get_coordinates(pc.project_geoms(np.array([shapely.Point(500000 + 60000, 100100 + 4400000)], dtype=object), CRS, 4326))[0]
    half = km / 2 / 85.0
    box = shapely.box(y[0] - half, y[1] - 0.2 * (side == "north"), y[0] + half, y[1] + 0.2 * (side == "south"))
    l1 = write(d / "l1.gpkg", [B(60000, 4400000, 60400, 4400400)])
    f = write(d / "f.gpkg", [B(60000, 4400000, 60400, 4400400)])
    return l1, f, write(d / "cloud.gpkg", [box], crs="EPSG:4326"), box


def beside(path, box):
    """m2 of 232 outside the drawn cloud and m2 of the cloud on L1 that are not 232, measured in degrees."""
    wkb, cls, _ = ppr.read_saved(path, pc.get_unit(None))
    g = shapely.from_wkb(wkb)
    m2 = lambda x: float(pc.area_m2(np.array([x], dtype=object), 4326, CRS)[0])          # noqa: E731
    return (m2(shapely.difference(shapely.union_all(g[cls == 232]), box)),
            m2(shapely.intersection(shapely.union_all(g[cls != 232]), box)))


@pytest.mark.parametrize("side", ["south", "north"])
def test_long_cloud_edge_stays_where_it_was_drawn(d, side):
    l1, f, cloud, box = long_case(d, side)
    res, txt = run(f, l1, d / "o.gpkg", cloud=cloud)
    out, missing = beside(d / "o.gpkg", box)
    assert out < 1 and missing < 1, (out, missing)                            # 400 m of edge: less than 3 mm beside it
    assert "Cloud (232) now, outside the cloud polygons" in txt


@pytest.mark.parametrize("side", ["south", "north"])
def test_rule_check_sees_a_bent_cloud_edge(d, monkeypatch, side):
    """The fault put in again (corners only) is found by the rule check, which reads the cloud on its own."""
    l1, f, cloud, box = long_case(d, side)
    monkeypatch.setattr(ppr, "CLOUD_EDGE_M", 1e9)
    monkeypatch.setattr(ppr, "mend_saved", lambda *a: None)
    code, txt = cli(["--final", f, "--l1", l1, "--utm", "31N", "--workers", "2", "--cloud", cloud, "--out", d / "o.gpkg"])
    assert max(beside(d / "o.gpkg", box)) > 100
    assert code == ppr.EXIT_RULE and "RESULT: NOT OK" in last(txt), txt


def test_drawn_edges_only_touches_long_ones():
    a, b = shapely.box(0.0, 0.0, 0.001, 0.001), shapely.box(0.0, 0.0, 0.5, 0.001)
    hole = shapely.Polygon(shapely.box(0, 0, 1, 1).exterior.coords, [shapely.box(0.2, 0.2, 0.8, 0.8).exterior.coords])
    bow = shapely.Polygon([(0, 0), (1, 1), (1, 0), (0, 1)])
    g = np.array([a, b, shapely.MultiPolygon([a, hole]), None, shapely.Polygon(), bow], dtype=object)
    out = ppr.drawn_edges(g, 4326, 250)
    assert out[0] is a and out[3] is None and shapely.is_empty(out[4])
    assert shapely.get_num_coordinates(out[1]) > 400 and abs(out[1].area - b.area) < 1e-12
    assert abs(out[2].area - g[2].area) < 1e-12 and len(out[2].geoms) == 2
    assert not out[5].is_valid and np.isclose(shapely.length(out[5]), shapely.length(bow))          # still as drawn


def test_ordinary_cloud_gives_the_same_bytes(d, monkeypatch):
    l1, f2, r1 = case(d)
    c = write(d / "c.gpkg", [B(20, 20, 90, 170), B(300, 0, 340, 40)])
    run(f2, l1, d / "a.gpkg", prev=r1, cloud=c)
    monkeypatch.setattr(ppr, "CLOUD_EDGE_M", 1e9)
    run(f2, l1, d / "b.gpkg", prev=r1, cloud=c, clean=True)
    a, b = (ppr.read_saved(d / x, pc.get_unit(None)) for x in ("a.gpkg", "b.gpkg"))
    assert sorted(map(bytes, a[0])) == sorted(map(bytes, b[0]))
