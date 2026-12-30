"""postprocess_remaining.py: a field of another name that looks like the class is named once for every input (L1 and the cloud
file too) and never used; a `predicted` with values ends every question about other fields; rows without a class are remaining
cane in --check as in the run. Every case has its good twin (synthetic data only).
Run: python -m pytest -q tests/test_wave5_pp_classes.py"""
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_cloud_and_checks import by_class, case, classed, cli, run  # noqa: E402
from test_fix_tool2_roles import land, layer  # noqa: E402
from test_fixed_inputs import fixes, result  # noqa: E402
from test_postprocess_remaining import B, same_set, write  # noqa: E402
from test_roles_inputs import ac, stops, warns  # noqa: E402

CANE = [B(0, 0, 200, 150), B(0, 150, 200, 200)]                      # L1 as the last report: 81 and 82
CLOUDS = [B(0, 0, 50, 50), B(60, 0, 100, 50), B(110, 0, 150, 50)]
WORDS = ["Remaining", "Harvested"]


@pytest.fixture
def d(tmp_path):
    return tmp_path


def check(lay, l1, *more):
    return cli(["--check", lay, "--l1", l1, "--utm", "31N", "--workers", "2", *more])


def lines(txt):
    return [x for x in txt.splitlines() if x.startswith(("FIXED:", "WARNING:"))]


def new_lines(txt, before):
    return [x for x in lines(txt) if x not in lines(before)]


# ---------------------------------------------------------------- L1 that is the last report
@pytest.mark.parametrize("fields", [dict(code=[81, 82]), dict(status=WORDS), dict(state=["81 - Remaining", "82 - Harvested"]),
                                    dict(predicted=[None, None], code=[81, 82]), dict(state=["Standing", "Harvested"]),
                                    dict(predicted=[None, None], Class=[82, 82]), dict(remark=[None, "Harvested"])])
def test_l1_names_the_field_that_looks_like_the_class(d, fields):
    f = write(d / "f.gpkg", [B(0, 0, 200, 170)])
    good, txt0 = run(f, write(d / "l1.gpkg", CANE), d / "want.gpkg")
    l1, name = layer(d / "cane.gpkg", CANE, **fields), list(fields)[-1]
    res, txt = run(f, l1, d / "o.gpkg")
    new = new_lines(txt, txt0)
    assert len(new) == 1 and f"the field '{name}' of the L1 layer cane.gpkg" in new[0] and f"--class-field {name}" in new[0], new
    assert result(res["written"]) == result(good["written"])
    code, txt = check(good["written"], l1)
    assert code == 0 and len(lines(txt)) == 1 and lines(txt)[0] == new[0], txt


@pytest.mark.parametrize("values", [[81, 82], WORDS])
def test_the_advice_for_l1_works(d, values):
    """--class-field with a field that only L1 has: its harvested land stays harvested."""
    f, l1 = write(d / "f.gpkg", [B(0, 0, 200, 170)]), layer(d / "cane.gpkg", CANE, state=values)
    res, txt = run(f, l1, d / "o.gpkg", field="State")
    assert same_set(land(res, 82), CANE[1:], 0.05) and not warns(txt, "not used")
    assert len([x for x in fixes(txt) if "is a report with 1 harvested polygon (82)" in x]) == 1
    assert check(res["written"], l1, "--class-field", "state")[0] == 0
    stops("has a field 'nowhere'", f, l1, d / "x.gpkg", field="nowhere")


def test_l1_with_ordinary_fields_gives_no_line(d):
    f = write(d / "f.gpkg", [B(0, 0, 200, 170)])
    want, txt0 = run(f, write(d / "l1.gpkg", CANE), d / "want.gpkg")
    for k, fields in enumerate((dict(predicted=[1, 1], code=[81, 82]), dict(predicted=[1, 1], Class=[81, 82]), dict(predicted=[1, 1], status=WORDS),
                                dict(predicted=[1, None], status=WORDS), dict(block=[82, 83]), dict(status=["Remaining", "Standing"]),
                                dict(note=["Harvested", "by hand"]), dict(predicted=[None, None], plot=[1, 82]), dict(code=[81, 81]))):
        res, txt = run(f, layer(d / f"c{k}.gpkg", CANE, **fields), d / f"o{k}.gpkg")
        assert not new_lines(txt, txt0) and result(res["written"]) == result(want["written"]), (fields, new_lines(txt, txt0))


# ---------------------------------------------------------------- the cloud file
@pytest.mark.parametrize("fields, part", [
    (dict(remark=["Cloud", "Remaining", "Harvested"]), "field 'remark' of the cloud file"), (dict(status=[232, 81, 82]), "field 'status' of the cloud file"),
    (dict(predicted=[None] * 3, status=[232, 81, 82]), "field 'status' of the cloud file"), (dict(state=["Cloud", None, "Standing"]), "field 'state' of the cloud"),
    (dict(a=[232, 81, 82], b=["Cloud", "Harvested", "Cloud"]), "the fields 'a' and 'b' of the cloud file"),
    (dict(DN=[0, 1, 1]), "different values in its field 'DN' (0, 1)"), (dict(gridcode=[232, 232, 0]), "in its field 'gridcode' (0, 232)"),
    (dict(Class=["Clear", "Thin", "Thick"]), "in its field 'Class' (Clear, Thick, Thin)"), (dict(label=[81, 82, 83]), "in its field 'label' (81, 82, 83)")])
def test_doubtful_fields_of_a_cloud_file_are_named_once(d, fields, part):
    l1, f2, r1 = case(d)
    want, txt0 = run(f2, l1, d / "want.gpkg", prev=r1, cloud=write(d / "w.gpkg", CLOUDS))
    good = shutil.copy(want["written"], d / "good.gpkg")
    c = layer(d / "c.gpkg", CLOUDS, **fields)
    res, txt = run(f2, l1, d / "o.gpkg", prev=r1, cloud=c)
    new = new_lines(txt, txt0)
    assert len(new) == 1 and new[0].startswith("WARNING:") and part in new[0] and "all its polygons" in new[0].lower(), new
    assert result(res["written"]) == result(want["written"])                                     # (kept as it was: all of it is cloud)
    code, txt = check(good, l1, "--previous", r1, "--cloud", c)
    assert code == 0 and lines(txt) == new, txt


def test_the_advice_for_the_cloud_file_works(d):
    l1, f2, r1 = case(d)
    c = layer(d / "c.gpkg", CLOUDS, remark=["Cloud", "Remaining", "Harvested"])
    res, txt = run(f2, l1, d / "o.gpkg", prev=r1, cloud=c, field="remark")
    assert same_set(land(res, 232), CLOUDS[:1], 0.05) and not warns(txt, "remark"), txt


def test_a_plain_cloud_file_gives_no_line(d):
    l1, f2, r1 = case(d)
    want, txt0 = run(f2, l1, d / "want.gpkg", prev=r1, cloud=write(d / "w.gpkg", CLOUDS))
    for k, fields in enumerate((dict(DN=[1, 1, 1]), dict(DN=[255, None, 255]), dict(Class=["Cloud"] * 3), dict(type=["Cloud"] * 3), dict(kind=[232, 232, None]),
                                dict(id=[1, 2, 3]), dict(block=[81, 82, 83]), dict(note=["Cloud", "thin", "Remaining"]),
                                dict(predicted=[1, 1, 1], status=[232, 81, 82]), dict(predicted=[232] * 3, DN=[1, 2, 3]))):
        res, txt = run(f2, l1, d / f"o{k}.gpkg", prev=r1, cloud=layer(d / f"c{k}.gpkg", CLOUDS, **fields))
        assert not new_lines(txt, txt0) and result(res["written"]) == result(want["written"]), (fields, new_lines(txt, txt0))


def test_one_polygon_is_not_called_all(d):
    l1, one = write(d / "l1.gpkg", [B(0, 0, 200, 200)]), [B(20, 20, 60, 60)]
    f = write(d / "f.gpkg", one)
    c = layer(d / "c.gpkg", one, id=[1])
    stops("itself: its only polygon is the same", f, l1, d / "x.gpkg", cloud=c)
    two = [B(20, 20, 60, 60), B(80, 20, 120, 60)]
    stops("itself: all its 2 polygons are the same", write(d / "g.gpkg", two), l1, d / "x.gpkg", cloud=layer(d / "e.gpkg", two[::-1], id=[1, 2]))


# ---------------------------------------------------------------- `predicted` has values: no question about other fields
def test_a_filled_predicted_ends_the_question(d):
    l1, _, r1 = case(d)
    g = [B(0, 0, 200, 60), B(0, 60, 200, 100)]
    _, txt0 = run(layer(d / "w.gpkg", g, predicted=[1, 1]), l1, d / "w0.gpkg", prev=r1)
    for k, fields in enumerate((dict(Class=[81, 82]), dict(label=WORDS), dict(status=WORDS), dict(gridcode=[1, 82]))):
        _, txt = run(layer(d / f"in{k}.gpkg", g, predicted=[1, 1], **fields), l1, d / f"o{k}.gpkg", prev=r1)
        new = [x.replace(f"in{k}.gpkg", "w.gpkg") for x in lines(txt)]
        assert new == lines(txt0), (fields, new)
    lay = layer(d / "lay.gpkg", [B(0, 0, 200, 100), B(0, 100, 200, 180), B(0, 180, 200, 200)], predicted=[1] * 3, Classname=[81, 82, 1])
    txt = check(lay, l1, "--out", d / "copy.gpkg")[1]
    assert not warns(txt, "counts as remaining cane") and "Classname" not in txt, txt


def test_two_fields_of_final_are_named_as_two(d):
    l1, _, r1 = case(d)
    g = [B(0, 0, 200, 60), B(0, 60, 200, 100)]
    txt = run(layer(d / "f.gpkg", g, status=WORDS, remark=WORDS), l1, d / "o.gpkg", prev=r1)[1]
    w = warns(txt, "of the FINAL layer")
    assert len(w) == 1 and "in the fields 'status' and 'remark', which are not used" in w[0].replace("'remark' and 'status'", "'status' and 'remark'"), w
    w = warns(run(layer(d / "e.gpkg", g, status=WORDS), l1, d / "p.gpkg", prev=r1)[1], "of the FINAL layer")
    assert len(w) == 1 and "in the field 'status', which is not used" in w[0] and "(or say --class-field status)" in w[0], w


# ---------------------------------------------------------------- --check: rows without a class
@pytest.mark.parametrize("name, empty", [("predicted", None), ("predicted", ""), ("Class", None)])
def test_check_counts_rows_without_a_class_as_cane(d, name, empty):
    l1 = write(d / "l1.gpkg", [B(0, 0, 200, 200)])
    g = [B(0, 0, 200, 50), B(0, 50, 200, 100), B(0, 100, 200, 200)]
    codes = [81, empty, 82] if empty is None else ["81", empty, "82"]
    code, txt = check(layer(d / "lay.gpkg", g, **{name: codes}), l1)
    w = warns(txt, "")
    assert code == 0 and len(w) == 1 and f"1 polygon of the layer ({ac(10000)}" in w[0] and "as remaining cane (81)" in w[0], txt
    assert "none, nothing had to be repaired" in txt and "OK WITH WARNINGS" in txt.splitlines()[-1]
    code, txt = check(layer(d / "good.gpkg", g, **{name: [81, 81, 82]}), l1)
    assert code == 0 and not warns(txt, ""), txt


def test_the_repaired_copy_holds_the_rows_without_a_class(d):
    l1 = write(d / "l1.gpkg", [B(0, 0, 200, 200)])
    prev = classed(d / "p.gpkg", [B(0, 0, 200, 190), B(0, 190, 200, 200)], [81, 82])
    g = [B(0, 0, 200, 50), B(0, 50, 200, 100), B(0, 100, 200, 200)]
    code, txt = check(layer(d / "lay.gpkg", g, predicted=[None, None, 81]), l1, "--previous", prev, "--out", d / "copy.gpkg")
    got = by_class(d / "copy.gpkg")
    assert code == 0 and same_set(got[82], [B(0, 190, 200, 200)], 0.05) and abs(sum(x.area for x in got[81]) - 38000) < 0.1, txt


def test_an_empty_predicted_is_said_once_in_check(d):
    l1 = write(d / "l1.gpkg", [B(0, 0, 200, 200)])
    for k, (fields, part) in enumerate(((dict(predicted=[None, None]), "2 polygons of the layer"),
                                        (dict(predicted=[None, None], status=WORDS), "Its field 'status' holds 82 or 232"))):
        code, txt = check(layer(d / f"lay{k}.gpkg", CANE, **fields), l1)
        w = warns(txt, "")
        assert code == 0 and len(w) == 1 and part in w[0] and "remaining cane" in w[0] and "left out" not in txt, txt


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
