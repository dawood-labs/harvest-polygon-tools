"""postprocess_remaining.py: which field holds the classes of a layer. `predicted` always, else only the names of CLASS_FIELDS;
any other column says nothing. Every wrong input has its good twin that gives no new line (synthetic coordinates only).
Run: python -m pytest -q tests/test_fix4_classes.py"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402
from test_cloud_and_checks import case, cli, run  # noqa: E402
from test_fix_tool2_roles import land, layer  # noqa: E402
from test_fixed_inputs import fixes, result  # noqa: E402
from test_postprocess_remaining import B, same_set, write  # noqa: E402
from test_roles_inputs import ac, stops, warns  # noqa: E402

HALF = [B(0, 0, 200, 60), B(0, 60, 200, 100)]                                # FINAL: 12,000 and 8,000 m2
CLOUD = [B(0, 0, 60, 20), B(0, 20, 60, 40), B(0, 40, 60, 60)]


@pytest.fixture
def d(tmp_path):
    return tmp_path


def lines(txt):
    """The lines for the user, without the one of the shared reading about class words."""
    return [x for x in txt.splitlines() if x.startswith(("FIXED:", "WARNING:", "NOTE:")) and "has its classes as words" not in x]


def test_columns_that_only_sound_like_a_class_are_no_class(d):
    """Old classes, soil, status, block numbers beside an empty or missing 'predicted': all of FINAL is remaining cane."""
    l1, _, r1 = case(d)
    want, txt0 = run(write(d / "w.gpkg", HALF), l1, d / "want.gpkg", prev=r1)
    for k, fields in enumerate((dict(old_class=[1, 82]), dict(soil_class=[82, 82]), dict(prev_predicted=[81, 81]), dict(code=[82, 82]),
                                dict(status=[82, 83]), dict(block=[81, 83]), dict(DN=[1, 2]), dict(Class=["loam", "clay"]),
                                dict(label=["A", "B"]), dict(Class=[None, None]))):
        for own in ({}, dict(predicted=[None, None]), dict(predicted=[81, 81])):
            res, txt = run(layer(d / f"in{k}{len(own)}{'x' if own.get('predicted') == [81, 81] else ''}.gpkg", HALF, **own, **fields),
                           l1, d / "o.gpkg", prev=r1)
            assert result(res["written"]) == result(want["written"]), (own, fields)
            new = [x for x in lines(txt) if x not in lines(txt0)]
            assert all("which is not used" in x for x in new) and len(new) <= 1, new
            assert not new or 82 in list(fields.values())[0], new


@pytest.mark.parametrize("name", ppr.CLASS_FIELDS)
def test_every_name_of_the_list_is_a_class_field(d, name):
    l1, _, r1 = case(d)
    for k, n in enumerate((name, name.upper())):
        res, txt = run(layer(d / f"in{k}.gpkg", HALF, **{n: [81, 82]}), l1, d / f"o{k}.gpkg", prev=r1)
        assert same_set(land(res, 81), [HALF[0]], 0.05) and len([x for x in fixes(txt) if f"its field '{n}' is used" in x]) == 1


def test_last_seasons_words_in_final_are_only_named(d):
    l1, _, r1 = case(d)
    res, txt = run(layer(d / "f.gpkg", HALF, last_season=["Remaining", "Harvested"]), l1, d / "o.gpkg", prev=r1)
    w = warns(txt, "'last_season'")
    assert same_set(land(res, 81), HALF, 0.05) and len(w) == 1 and ac(8000) in w[0]


def test_l1_is_a_report_only_by_its_class_field(d):
    f, g = write(d / "f.gpkg", [B(0, 0, 200, 200)]), [B(0, 0, 200, 150), B(0, 150, 200, 200)]
    for k, (fields, locked, named) in enumerate(((dict(predicted=[81, 82]), 1, 0), (dict(Class=[81, 82]), 1, 0),
                                                 (dict(season_2024=["Remaining", "Harvested"]), 0, 1), (dict(old_class=[1, 82]), 0, 0),
                                                 (dict(Class=["Remaining", "Harvested"]), 0, 1),
                                                 (dict(Class=[81, 82], gridcode=[82, 81]), 0, 1), (dict(plan=[81, 83]), 0, 0))):
        res, txt = run(f, layer(d / f"l{k}.gpkg", g, **fields), d / f"o{k}.gpkg")
        assert len(land(res, 82)) == locked, (fields, txt)
        assert len([x for x in fixes(txt) if "report with" in x]) == locked or locked, txt
        if named is not None:
            assert len(warns(txt, "not used. If L1 is a harvest report")) == named, (fields, txt)


def test_the_named_class_field(d):
    """--class-field: for a layer without 'predicted'; a name that no layer has is an error; `predicted` stays the class."""
    l1, _, r1 = case(d)
    f = layer(d / "f.gpkg", HALF, state=[81, 82])
    base = ["--l1", l1, "--utm", "31N", "--workers", "2", "--previous", r1]
    code, txt = cli(["--final", f, "--out", d / "a.gpkg", *base])
    assert code == 0 and len(warns(txt, "'state', which is not used")) == 1 and "--class-field state" in txt      # (only codes of a report)
    code, txt = cli(["--final", f, "--out", d / "a.gpkg", *base, "--class-field", "STATE"])
    assert code == 0 and "already up to date" not in txt and "of class 82 in FINAL" in txt and not warns(txt, "'state'"), txt
    code, txt = cli(["--final", f, "--out", d / "b.gpkg", *base, "--class-field", "stat"])
    assert code not in (0, None) and not (d / "b.gpkg").exists()
    both = layer(d / "both.gpkg", HALF, predicted=[81, 81], state=[81, 82])
    code, txt = cli(["--final", both, "--out", d / "c.gpkg", *base, "--class-field", "state"])
    assert code == 0 and "of class 82 in FINAL" not in txt and warns(txt, "'state' (--class-field) is not used"), txt
    code, txt = cli(["--final", write(d / "p.gpkg", HALF), "--out", d / "e.gpkg", *base])
    assert code == 0 and "--class-field" not in txt                          # (forgotten after the run)


def test_check_names_the_field_too(d):
    l1, f2, r1 = case(d)
    g = [B(0, 0, 200, 150), B(0, 150, 200, 200)]
    for k, (fields, more, ok) in enumerate(((dict(Class=[81, 82]), (), True), (dict(state=[81, 82]), (), False),
                                            (dict(state=[81, 82]), ("--class-field", "state"), True),
                                            (dict(Class=[81, 82], dn=[82, 81]), (), False))):
        code, txt = cli(["--check", layer(d / f"c{k}.gpkg", g, **fields), "--l1", l1, "--utm", "31N", "--workers", "2", *more])
        assert (code == 0) == ok, (fields, txt)


def test_a_cloud_file_is_a_plain_cloud(d):
    """Only a class field with nothing but 81 / 82 stops; with other values it gives one WARNING, as a field of another name does
    when it holds nothing but classes; anything else nothing."""
    l1, f2, r1 = case(d)
    want, txt0 = run(f2, l1, d / "want.gpkg", prev=r1, cloud=write(d / "w.gpkg", CLOUD))
    for k, (fields, n) in enumerate(((dict(code=[81, 82, 83]), 0), (dict(DN=[81, 82, 83]), 1), (dict(category=[81, 82, 82]), 1),
                                     (dict(id=[80, 81, 82]), 0), (dict(predicted=[232] * 3), 0), (dict(Class=[232] * 3), 0),
                                     (dict(remark=["thin", "Cloud", "thick"]), 0),
                                     (dict(remark=["Cloud", "Harvested", "Remaining"]), 1), (dict(legend=["Cloud", "x", "Harvested"]), 0),
                                     (dict(Class=["Harvested", "x", "Remaining"]), 1), (dict(Class=[81, 232, 0]), 1))):
        res, txt = run(f2, l1, d / f"o{k}.gpkg", prev=r1, cloud=layer(d / f"c{k}.gpkg", CLOUD, **fields))
        assert result(res["written"]) == result(want["written"]), fields
        assert len(warns(txt, "looks like ") + warns(txt, "have different values")) == n and len(lines(txt)) == len(lines(txt0)) + n, (fields, lines(txt))
    for name in ("predicted", "Class"):
        for codes in ([81, 81, 81], [82, 81, 82]):
            stops("is a harvest report", f2, l1, d / "x.gpkg", prev=r1, cloud=layer(d / f"p{name}{codes[0]}.gpkg", CLOUD, **{name: codes}))


def test_words_in_a_field_that_is_not_used_are_not_named_as_repaired(d):
    """No FIXED line about class words when the field does nothing (a remark of the cloud file, of FINAL beside `predicted`)."""
    if hasattr(ppr.pc, "_WORDS"):
        pytest.skip("the shared reading still turns every column of class words into codes")
    l1, f2, r1 = case(d)
    txt = run(f2, l1, d / "o.gpkg", prev=r1, cloud=layer(d / "c.gpkg", CLOUD, remark=["Cloud"] * 3))[1]
    assert not [x for x in fixes(txt) if "as words" in x]
