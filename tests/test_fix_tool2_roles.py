"""What the inputs of postprocess_remaining.py are: classes in another field, copies given as the cloud, an L1 that is a
report, --all-harvested (synthetic coordinates only). Run: python -m pytest -q tests/test_fix_tool2_roles.py"""
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402

from test_cloud_and_checks import case, classed, run  # noqa: E402
from test_fixed_inputs import fixes, result, save  # noqa: E402
from test_postprocess_remaining import ACRE, B, same_set, write  # noqa: E402
from test_roles_inputs import ac, stops, warns  # noqa: E402

FOUR = [B(0, 0, 100, 100), B(100, 0, 200, 60), B(100, 60, 200, 100), B(0, 100, 200, 130)]


@pytest.fixture
def d(tmp_path):
    return tmp_path


def layer(path, geoms, **fields):
    """A layer with several fields; None in a list = empty."""
    cols = {k: np.array([np.nan if x is None else x for x in v], dtype=float) if not any(isinstance(x, str) for x in v)
            else np.array(v, dtype=object) for k, v in fields.items()}
    return save(path, geoms, fields=cols, driver={".shp": "ESRI Shapefile"}.get(path.suffix, "GPKG"))


def land(res, code):
    g, cls = ppr.read_saved(res["written"], ppr.pc.get_unit(None))[:2]
    g = shapely.from_wkb(g)[cls == code]
    return shapely.transform(g, lambda xy: np.column_stack(ppr.pyproj.Transformer.from_crs(4326, 32631, always_xy=True)
                                                           .transform(xy[:, 0], xy[:, 1])))


# ---------------------------------------------------------------- a cloud file that is the cane
@pytest.mark.parametrize("ext", [".gpkg", ".shp"])
def test_cloud_that_is_a_copy_of_another_input_stops(d, ext):
    l1, _, r1 = case(d)
    f = save(d / f"f{ext}", [B(0, 0, 200, 100)], driver={".shp": "ESRI Shapefile"}.get(ext, "GPKG"))
    for q in d.glob("f.*"):
        shutil.copy(q, d / f"cloud{q.suffix}")
    stops("cloud.* is a copy of the FINAL layer", f, l1, d / "x.gpkg", prev=r1, cloud=d / f"cloud{ext}")
    if ext == ".gpkg":
        shutil.copy(l1, d / "l1b.gpkg")
        shutil.copy(r1, d / "r1b.gpkg")
        stops("is a copy of the L1 layer", f, l1, d / "x.gpkg", prev=r1, cloud=d / "l1b.gpkg")
        older = classed(d / "older.gpkg", [B(0, 180, 200, 200), B(0, 0, 200, 180)], [82, 232])
        shutil.copy(older, d / "olderb.gpkg")
        stops("is a copy of the previous report older", f, l1, d / "x.gpkg", prev=[older, r1], cloud=d / "olderb.gpkg")


def test_cloud_with_the_shapes_of_final_in_another_format_stops(d):
    l1, _, r1 = case(d)
    parts = [B(0, 0, 100, 100), B(100, 0, 200, 60), B(100, 60, 200, 100)]
    f = write(d / "f.gpkg", parts)
    c = save(d / "c.shp", parts[::-1], fields={"note": np.array([1, 2, 3])}, driver="ESRI Shapefile")
    stops("is the remaining-cane layer .* itself", f, l1, d / "x.gpkg", prev=r1, cloud=c)


def test_cloud_over_all_the_cane_is_no_copy(d):
    """A cloud may lie on all the cane: no copy, one WARNING when nearly all of it becomes cloud."""
    l1, _, r1 = case(d)
    f = write(d / "f.gpkg", [B(0, 0, 200, 80)])
    for k, c in enumerate((B(0, 0, 200, 79.5), B(50, 20, 150, 180), B(-10, -10, 210, 85))):
        txt = run(f, l1, d / f"a{k}.gpkg", prev=r1, cloud=write(d / f"c{k}.gpkg", [c]))[1]
        assert len(warns(txt, "Check that it is the cloud file")) == (k != 1) and not warns(txt, "have the shapes"), txt


# ---------------------------------------------------------------- the class of FINAL
def test_final_classes_in_another_field(d):
    """FINAL without 'predicted': 81 / 82 / 232 in 'Class', in two fields that agree, and 232 without any 82."""
    l1, _, r1 = case(d)
    codes = [81, 82, 232, 82]
    want = run(layer(d / "w.gpkg", FOUR, predicted=codes), l1, d / "want.gpkg", prev=r1)[0]["written"]
    for k, fields in enumerate((dict(Class=codes), dict(Class=codes, gridcode=codes),
                                dict(Class=[None, 82, 232, 82]), dict(Class=["Remaining", "harvested", "Cloud", "HARVESTED"]))):
        res, txt = run(layer(d / f"in{k}.gpkg", FOUR, **fields), l1, d / f"o{k}.gpkg", prev=r1)
        assert result(res["written"]) == result(want), fields
        t = " ".join(fixes(txt))
        assert "its field 'Class' is used" in t and f"2 polygons / {ac(12000)} of class 82" in t and "of class 232" in t
        assert not warns(txt, "which is not used")
    res, txt = run(layer(d / "c.gpkg", [B(0, 0, 200, 60), B(0, 60, 200, 100)], Class=[81, 232]), l1, d / "c_o.gpkg", prev=r1)
    assert same_set(land(res, 232), [B(0, 60, 200, 100)], 0.05) and same_set(land(res, 81), [B(0, 0, 200, 60)], 0.05)


def test_final_classes_that_are_not_certain_are_named(d):
    """An empty 'predicted' beside a class field, other codes beside 82; two class fields that say different things stop."""
    l1, _, r1 = case(d)
    g = [B(0, 0, 200, 60), B(0, 60, 200, 100)]
    for k, fields in enumerate((dict(predicted=[None, None], Class=[81, 82]), dict(Class=[1, 82]))):
        res, txt = run(layer(d / f"in{k}.gpkg", g, **fields), l1, d / f"o{k}.gpkg", prev=r1)
        w = warns(txt, "which is not used")
        assert len(w) == 1 and "'Class'" in w[0], txt
        assert ac(8000) in w[0] and same_set(land(res, 81), [B(0, 0, 200, 100)], 0.05)
    two = layer(d / "two.gpkg", g, Class=[81, 82], gridcode=[82, 81])
    stops("'Class' and 'gridcode' hold different classes.*--class-field", two, l1, d / "x.gpkg", prev=r1)
    res, txt = run(two, l1, d / "named.gpkg", prev=r1, field="class")
    assert same_set(land(res, 81), [g[0]], 0.05), txt


def test_numbers_that_are_no_class_give_no_line(d):
    l1, _, r1 = case(d)
    g = [B(0, 0, 200, 60), B(0, 60, 200, 100)]
    want = result(run(write(d / "plain.gpkg", g), l1, d / "want.gpkg", prev=r1)[0]["written"])
    for k, fields in enumerate((dict(fid2=[1, 82], area=[82.0, 240.5]), dict(predicted=[81, 81], farm=[82, 82]), dict(predicted=[81, 81], Class=[81, 82]),
                                dict(predicted=[81, None], note=["82 trees", "b"]), dict(num=[83, 232]))):
        res, txt = run(layer(d / f"in{k}.gpkg", g, **fields), l1, d / f"o{k}.gpkg", prev=r1)
        assert result(res["written"]) == want and not fixes(txt) and not warns(txt, "not used"), (fields, txt)


def test_drawn_82_line_does_not_promise_what_the_sliver_rule_changes(d):
    l1 = write(d / "l1.gpkg", [B(0, 0, 200, 200)])
    g = [B(0, 0, 200, 100), B(0, 100, 20, 140), B(20, 100, 200, 200), B(0, 140, 20, 200)]
    f = layer(d / "f.gpkg", g, predicted=[81, 82, 81, 81])                   # 0.198 acres of 82 inside the cane
    res, txt = run(f, l1, d / "o.gpkg")
    assert not len(land(res, 82))                                            # the rule makes it 81
    line = [x for x in fixes(txt) if "class 82 in FINAL" in x]
    assert len(line) == 1 and "this land is harvested" not in line[0] and "still becomes 81 by the sliver rule" in line[0]
    res, txt = run(f, l1, d / "p.gpkg", rule=False)
    assert abs(shapely.area(land(res, 82)).sum() - 800) < 0.1 and "sliver rule)" not in " ".join(fixes(txt))


# ---------------------------------------------------------------- a report given as the cloud
@pytest.mark.parametrize("ext", [".gpkg", ".shp"])
def test_report_as_cloud_with_any_class_field(d, ext):
    l1, _, r1 = case(d)
    f = write(d / "f.gpkg", [B(0, 0, 200, 100)])
    g, codes = [B(0, 0, 200, 60), B(0, 60, 200, 90), B(0, 90, 200, 200)], [81, 232, 82]
    want = result(run(f, l1, d / "want.gpkg", prev=r1, cloud=write(d / "c.gpkg", g))[0]["written"])
    rows = result(run(f, l1, d / "rows.gpkg", prev=r1, cloud=write(d / "c1.gpkg", g[1:2]))[0]["written"])
    for name in ("predicted", "Class", "gridcode"):                          # 232 beside 81 or 82, numbers or texts of numbers: its 232
        for k, v in enumerate((codes, [str(x) for x in codes], [82, 232, None], ["Remaining", "Cloud", "Harvested"])):
            res, txt = run(f, l1, d / f"r_{name}{k}.gpkg", prev=r1, cloud=layer(d / f"c_{name}{k}{ext}", g, **{name: v}))
            assert result(res["written"]) == rows and "only its 1 cloud polygon (232) is used" in " ".join(fixes(txt))
    for k, (fields, n) in enumerate(((dict(Class=[81, 82, 1]), 0), (dict(Class=[81, 232, 5]), 1), (dict(dn=[0, 1, 1]), 0),
                                     (dict(DN=[80, 81, 82]), 0), (dict(klass=codes), 0), (dict(Class=[232] * 3), 0))):
        res, txt = run(f, l1, d / f"o{k}.gpkg", prev=r1, cloud=layer(d / f"d{k}{ext}", g, **fields))
        assert result(res["written"]) == want and len(warns(txt, "looks like a harvest report")) == n, (fields, txt)
    for name in ("predicted", "Class"):
        stops("not a cloud layer", f, l1, d / "x.gpkg", cloud=layer(d / f"no{name}{ext}", g, **{name: [81, 81, 82]}))


def test_plain_cloud_with_a_number_field_and_a_half_marked_one(d):
    l1, f2, r1 = case(d)
    want = result(run(f2, l1, d / "want.gpkg", prev=r1, cloud=write(d / "c.gpkg", [B(0, 0, 90, 50), B(100, 20, 150, 120)]))[0]
                  ["written"])
    g = [B(0, 0, 90, 50), B(100, 20, 150, 120)]
    for k, (fields, n) in enumerate(((dict(num=[82, 82]), 1), (dict(id=[81, 7]), 0), (dict(predicted=[232, None]), 1),
                                     (dict(Class=[81, 7]), 0))):
        res, txt = run(f2, l1, d / f"o{k}.gpkg", prev=r1, cloud=layer(d / f"c{k}.gpkg", g, **fields))
        assert result(res["written"]) == want and len(warns(txt, "taken as cloud")) == n, fields


# ---------------------------------------------------------------- L1 is a report
def test_l1_with_82_and_rows_without_a_class(d):
    """Empty beside 82 is remaining cane: the same result as 82 beside 81."""
    f = write(d / "f.gpkg", [B(0, 0, 200, 170)])                             # 20 m of the old harvest came back
    g, got = [B(0, 150, 200, 200), B(0, 0, 200, 150)], []
    for k, codes in enumerate(([82, 81], [82, None], ["Harvested", ""])):
        res, txt = run(f, layer(d / f"l{k}.gpkg", g, predicted=codes), d / f"o{k}.gpkg")
        got.append(result(res["written"]))
        assert "is a report with 1 harvested polygon (82) -> they stay harvested" in " ".join(fixes(txt))
        assert not warns(txt, "have no class")
        assert same_set(land(res, 82), [g[0]], 0.05) and same_set(land(res, 81), [g[1]], 0.05)
    assert got[0] == got[1] == got[2]


def test_l1_with_a_left_over_82_is_a_warning(d):
    f = write(d / "f.gpkg", [B(0, 0, 200, 170)])
    g = [B(0, 150, 200, 200), B(0, 0, 200, 150)]
    for k, codes in enumerate(([82, 82], [82, 1])):
        res, txt = run(f, layer(d / f"l{k}.gpkg", g, predicted=codes), d / f"o{k}.gpkg")
        w = warns(txt, "this 82 is not used")
        assert len(w) == 1 and f"{2 - k} polygon" in w[0] and same_set(land(res, 81), [B(0, 0, 200, 170)], 0.05)
    assert not warns(run(f, layer(d / "crop.gpkg", g, predicted=[1, 1]), d / "p.gpkg")[1], "82 is not used")


# ---------------------------------------------------------------- FINAL is L1 with the classes typed in
def test_final_is_a_copy_of_l1_with_classes_in_its_table(d):
    g = [B(0, 0, 200, 100), B(0, 100, 200, 200)]
    l1 = layer(d / "l1.shp", g, name=[1, 2])
    want = run(layer(d / "f.gpkg", g, predicted=[81, 82]), l1, d / "want.gpkg")[0]["written"]
    res, txt = run(layer(d / "f.shp", g, predicted=[81, 82]), l1, d / "o.gpkg")
    assert result(res["written"]) == result(want) and f"1 polygon / {ac(20000)} of class 82" in " ".join(fixes(txt))
    for k, fields in enumerate((dict(name=[1, 2]), dict(predicted=[81, 81]), dict(name=[5, 6]))):      # no 82: nothing to use
        stops("are the same file", layer(d / f"c{k}.shp", g, **fields), l1, d / "x.gpkg")


# ---------------------------------------------------------------- --all-harvested
def test_all_harvested_with_a_layer_that_holds_no_cane(d):
    l1, _, r1 = case(d)
    x, y = shapely.get_coordinates(B(0, 0, 200, 100))[0]
    line = write(d / "line.gpkg", [shapely.LineString([(x, y), (x - 9, y - 9)])])
    out = write(d / "beside.gpkg", [B(-50, 0, 0, 50), B(0, 200, 10, 210)])   # touches L1, no cane on it
    for k, f in enumerate((line, out)):
        stops("add --all-harvested", f, l1, d / f"s{k}.gpkg", prev=r1)
        res, txt = run(f, l1, d / f"o{k}.gpkg", prev=r1, all_harvested=True)
        assert same_set(land(res, 82), [B(0, 0, 200, 200)], 0.05) and not len(land(res, 81))
        assert not warns(txt, "the layer counts") and len(warns(txt, "lies on L1")) == k
    res, txt = run(write(d / "cane.gpkg", [B(0, 0, 200, 100)]), l1, d / "c.gpkg", prev=r1, all_harvested=True)
    assert len(warns(txt, "the layer counts")) == 1 and abs(res["acres81"] - 20000 / ACRE) < 1e-4
