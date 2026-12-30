"""Tool 3: which field of the report holds the classes. `predicted` always; without it only a field whose whole name says class.
A number column (block, zone, code) that happens to hold 81 and 82 is never the class. Synthetic data only."""
import pytest

import harvest_stats_excel as hs
from test_fix2_season import ask
from test_harvest_stats_excel import boundary, cli, crop_squares, harvest_classes, report, run, step_rule, write
from test_stats_report_date import D1, D2, LV, lines, same_table

WORDS = {82: "Harvested", 81: "Remaining cane", 232: "Cloud"}


@pytest.fixture
def base(tmp_path):
    bp, crops = boundary(tmp_path / "b.gpkg"), crop_squares()
    cls = harvest_classes(crops, step_rule(700))
    _, txt, good = run(tmp_path, bp, LV, report(tmp_path / "good.gpkg", crops, cls), D1, "good.xlsx")
    assert txt.splitlines()[-1] == "RESULT: OK" and not lines(txt, "FIXED")
    (tmp_path / "x").mkdir()
    return tmp_path, bp, crops, cls, good


def flags(bp, r, out, *more):
    return [str(x) for x in ("--boundary", bp, "--levels", ",".join(LV), "--report", r, "--date", D1, "--utm", "31N", "--out", out, *more)]


def go(base, fields, *more):
    d, bp, crops, _, _ = base
    out = d / "x" / "o.xlsx"
    out.unlink(missing_ok=True)
    code, txt = cli(flags(bp, write(d / "r.gpkg", crops, fields), out, *more))
    assert "Traceback" not in txt
    return code, txt, out


@pytest.mark.parametrize("name, words", [(n, i % 2 == 1) for i, n in enumerate([*hs.CLASS_FIELDS, "Class", "GRIDCODE", "Class_Name", "DN"])])
def test_a_field_whose_name_says_class(base, name, words):
    cls = base[3]
    code, txt, o = go(base, {"id": list(range(len(cls))), name: [WORDS[c] for c in cls] if words else cls})
    f = lines(txt, "FIXED")
    assert code == 0 and f"its field '{name}' is used" in f[0] and len(f) == 1 + words and not lines(txt, "WARNING"), txt
    same_table(o, base[4])


@pytest.mark.parametrize("name", ["block", "zone", "code", "status", "category", "id", "old_class", "soil_class", "prev_predicted",
                                  "subclass", "class_2024"])
def test_any_other_field_is_never_the_class(base, name):
    cls = base[3]
    for values in (cls, [WORDS[c] for c in cls]):
        code, txt, o = go(base, {name: values})
        assert code == 2 and not o.exists() and "--class-field" in txt and name in txt and not lines(txt, "FIXED"), txt
    code, txt, o = go(base, {name: cls}, "--class-field", name)                          # the user says it
    assert code == 0, txt
    same_table(o, base[4])
    # beside the real field it says nothing, whatever it holds
    other = [81 + i % 2 for i in range(len(cls))]
    for real in ("predicted", "PREDICTED", "Class") if name in ("block", "code", "old_class") else ("predicted",):
        code, txt, o = go(base, {name: other, real: cls})
        assert code == 0 and name not in " ".join(lines(txt, "FIXED") + lines(txt, "WARNING")), txt
        assert len(lines(txt, "FIXED")) == (real == "Class") and not lines(txt, "WARNING")
        same_table(o, base[4])


def test_a_first_report_without_harvest(base):
    """Everything is 81: the number column with an 82 in it is not taken instead."""
    d, bp, crops, cls, _ = base
    n = len(cls)
    _, _, want = run(d, bp, LV, report(d / "all.gpkg", crops, [81] * n), D1, "want.xlsx")
    code, txt, o = go(base, {"Class": [81] * n, "zone": [82] * n})
    assert code == 0 and "its field 'Class' is used" in lines(txt, "FIXED")[0], txt
    same_table(o, want)


def test_two_fields_that_say_class(base):
    cls = base[3]
    code, txt, o = go(base, {"Class": cls, "gridcode": [163 - c for c in cls]})
    assert code == 2 and "'Class' and 'gridcode'" in txt and "--class-field" in txt and not o.exists(), txt
    code, txt, o = go(base, {"Class": cls, "gridcode": [163 - c for c in cls]}, "--class-field", "class")
    assert code == 0 and not lines(txt, "FIXED"), txt
    same_table(o, base[4])
    code, txt, o = go(base, {"Class": cls, "Class_Name": [WORDS[c] for c in cls]})                      # they agree
    assert code == 0 and "its field 'Class' is used" in txt and not lines(txt, "WARNING"), txt
    same_table(o, base[4])
    code, txt, o = go(base, {"Class": cls, "gridcode": [i % 7 for i in range(len(cls))]})                # no class at all
    assert code == 0 and "its field 'Class' is used" in txt, txt
    code, txt, o = go(base, {"Class": [7 if i == 3 else c for i, c in enumerate(cls)]})                 # other codes in it
    assert code == 2 and "--class-field" in txt


@pytest.mark.parametrize("empty", ["", None, 0])
def test_predicted_without_any_class(base, empty):
    cls = base[3]
    n = len(cls)
    pred = {"predicted": [empty] * n}
    code, txt, o = go(base, dict(pred, Class=cls))
    w = lines(txt, "WARNING")
    assert code == 0 and len(w) == 1 and "'predicted'" in w[0] and "'Class'" in w[0] and not lines(txt, "FIXED"), txt
    same_table(o, base[4])
    # nothing that says class: `predicted` stays the class. The other field is named only when no row of `predicted` is filled
    for more in ({"zone": [82] * n}, {"old_class": cls}):
        code, txt, o = go(base, dict(pred, **more))
        assert not lines(txt, "FIXED") and lines(txt, "WARNING") and all(
            len([x for x in lines(txt, "WARNING") if f"--class-field {k}" in x]) == (empty != 0) for k in more), txt
        assert code == 0 and "Harvested so far (82)                                  0.000" in txt, txt


@pytest.mark.parametrize("more, named", [
    (lambda cls: {"Class": cls, "label": [("Harvested", "Remaining")[i % 2] for i in range(len(cls))]}, ["Class", "label"]),
    (lambda cls: {"Class": [1 if i < 4 else c for i, c in enumerate(cls)], "zone": [82] * len(cls)}, ["Class"])])
def test_predicted_without_any_class_beside_fields_that_are_not_used(base, more, named):
    """Two fields that say class and disagree, or one with other codes in it: not used, but the user learns where the 82 are."""
    cls = base[3]
    fields = dict({"predicted": [None] * len(cls)}, **more(cls))
    code, txt, o = go(base, fields)
    w = [x for x in lines(txt, "WARNING") if "--class-field" in x]
    assert code == 0 and len(w) == 1 and all(f"'{k}'" in w[0] for k in named) and f"--class-field {named[0]}" in w[0] and not lines(txt, "FIXED"), txt
    assert "counts as remaining cane" in w[0] and "Harvested so far (82)                                  0.000" in txt
    if len(named) == 2:
        code, txt, o = go(base, fields, "--class-field", named[0])
        assert code == 0 and not any("--class-field" in x for x in lines(txt, "WARNING")), txt
        same_table(o, base[4])


def test_predicted_that_has_classes_stays(base):
    d, bp, crops, cls, _ = base
    n = len(cls)
    code, txt, o = go(base, {"predicted": cls, "Class": [82] * n, "dn": [81] * n})
    assert code == 0 and txt.splitlines()[-1] == "RESULT: OK", txt
    same_table(o, base[4])
    one = [82 if i == 0 else None for i in range(n)]                      # a single class is enough; empty = remaining cane
    code, txt, _ = go(base, {"predicted": [None if c is None else str(c) for c in one], "Class": cls})
    assert code == 0 and "'Class'" not in txt and "2.002" in txt, txt
    # other codes that the user names: they are the classes
    pred = [332 if c == 82 else 333 for c in cls]
    code, txt, o = go(base, {"predicted": pred, "Class": [82] * n}, "--harvested-code", "332", "--remaining-code", "333")
    assert code == 0 and "'Class'" not in txt, txt
    same_table(o, base[4])


def test_the_season_goes_on_with_the_field(base, monkeypatch):
    """The next report reads the first one again with the field that was used, also in question mode."""
    d, bp, crops, cls, good = base
    d = d / "x"
    monkeypatch.setenv("HARVEST_TOOLS_STATE_DIR", str(d / "state"))
    r = write(d / f"rep_{D1}.gpkg", crops, {"predicted": [""] * len(cls), "Class": cls})
    code, txt = ask([str(bp), "2", "region", "", "", str(r), D1, ""] + [""] * 14)
    assert code == 0 and "Class field: Class" in txt, txt
    first = d / f"rep_{D1}_stats.xlsx"
    same_table(first, good)
    r2 = report(d / "r2.gpkg", crops, harvest_classes(crops, step_rule(1100)))
    _, txt, o = run(d, bp, LV, r2, D2, "o2.xlsx", first)
    assert txt.splitlines()[-1] == "RESULT: OK", txt
