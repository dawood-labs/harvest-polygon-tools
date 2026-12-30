"""The previous reports of postprocess_remaining.py: every one of them must be usable, an own result is never proposed
(synthetic coordinates only). Run: python -m pytest -q tests/test_fix_tool2_previous.py"""
import io
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402
from test_cloud_and_checks import case, classed, cli, run  # noqa: E402
from test_fixed_inputs import fixes, result  # noqa: E402
from test_postprocess_remaining import ACRE, B, quiet, same_set, write  # noqa: E402
from test_roles_inputs import ac, field, stops, warns  # noqa: E402
from test_fix_tool2_roles import land  # noqa: E402


@pytest.fixture
def d(tmp_path):
    return tmp_path


def named(d):
    """L1 with two far parts (so that a layer between them meets its box), report of 10 January, FINAL."""
    l1 = write(d / "l1.gpkg", [B(0, 0, 200, 200), B(900, 900, 1000, 1000)])
    r = classed(d / "r_2026-01-10.gpkg", [B(0, 150, 200, 200), B(0, 0, 200, 150), B(900, 900, 1000, 1000)], [82, 81, 81])
    return l1, write(d / "f_2026-01-15.gpkg", [B(0, 0, 200, 100), B(900, 900, 1000, 1000)]), r


# ---------------------------------------------------------------- older reports are judged like the last one
def test_older_report_that_cannot_be_used_stops(d):
    l1, f, r = named(d)
    other = classed(d / "a_2026-01-01.gpkg", [B(400, 400, 500, 500), B(500, 400, 600, 500)], [82, 81])
    rest = classed(d / "b_2026-01-01.gpkg", [B(0, 0, 200, 170)], [81])
    crop = classed(d / "c_2026-01-01.gpkg", [B(0, 0, 200, 200), B(900, 900, 1000, 1000)], [1, 1])
    words = field(d / "w_2026-01-01.gpkg", [B(0, 0, 200, 200), B(900, 900, 1000, 1000)], "predicted", ["Harvest", "Remaining"],
                  dtype=object)
    for k, (p, text) in enumerate(((other, "lies on this L1: it is the report of another area"), (rest, "remaining-cane layer"),
                                   (crop, "no class 81, 82 or 232"), (words, "not known .Harvest."))):
        for prev in ([p, r], [r, p]):                                        # sorted by the date in the names
            stops(f"previous report {p.name} .*{text}", f, l1, d / f"x{k}.gpkg", prev=prev) if k else \
                stops(f"previous report {p.name} {text}", f, l1, d / f"x{k}.gpkg", prev=prev)
        assert not (d / f"x{k}.gpkg").exists()
    run(f, l1, d / "y.gpkg")
    stops("another area", f, l1, d / "y.gpkg", prev=[other, r])              # also when the overlay is saved already


def test_older_report_counts_only_on_l1(d):
    """The FIXED line gives the acres on L1; without any there is no line. Nothing else changes in the map."""
    l1, f, r = named(d)
    one = run(f, l1, d / "one.gpkg", prev=r)[0]
    older = classed(d / "o_2026-01-05.gpkg", [B(0, 140, 200, 150), B(200, 0, 300, 200), B(0, 0, 200, 140), B(0, 150, 200, 200),
                                              B(900, 900, 1000, 1000)], [82, 82, 81, 81, 81])
    res, txt = run(f, l1, d / "two.gpkg", prev=[older, r])
    line = [x for x in fixes(txt) if "harvested in o_2026-01-05" in x]
    assert len(line) == 1 and line[0].startswith(f"FIXED: {ac(2000)} harvested in"), line        # not 22,000 m2
    assert result(res["written"]) == result(one["written"])                 # (y 140-150 is cut in FINAL as well)
    beside = classed(d / "p_2026-01-05.gpkg", [B(200, 0, 300, 200), B(0, 0, 200, 200), B(900, 900, 1000, 1000)], [82, 81, 81])
    assert not [x for x in fixes(run(f, l1, d / "three.gpkg", prev=[beside, r])[1]) if "were not harvested" in x]


def test_older_first_report_without_harvest_is_a_warning(d):
    l1, f, r = named(d)
    first = classed(d / "a_2026-01-01.gpkg", [B(0, 0, 200, 200), B(900, 900, 1000, 1000)], [81, 81])
    res, txt = run(f, l1, d / "o.gpkg", prev=[first, r])
    w = warns(txt, "has no harvested (82) polygons")
    assert len(w) == 1 and first.name in w[0] and abs(res["acres82"] - 20000 / ACRE) < 1e-4
    assert len(warns(run(f, l1, d / "p.gpkg", prev=[first, r])[1], "has no harvested (82) polygons")) == 1


# ---------------------------------------------------------------- a previous report without any 82
def test_layer_without_report_classes_is_refused_everywhere(d):
    l1, f2, r1 = case(d)
    crop = classed(d / "crop.gpkg", [B(0, 0, 200, 200)], [1])                # the crop scan itself: total = L1
    words = field(d / "words.gpkg", [B(0, 0, 200, 150), B(0, 150, 200, 200)], "predicted", ["Remaining", "Harvest"], dtype=object)
    good = run(f2, l1, d / "good.gpkg", prev=r1)[0]["written"]
    for p, text in ((crop, "no class 81, 82 or 232"), (words, "classes that are not known .Harvest.")):
        stops(text, f2, l1, d / "x.gpkg", prev=p)
        code, txt = cli(["--check", good, "--l1", l1, "--utm", "31N", "--previous", p])
        assert code == 2 and "RESULT: NOT OK: the previous report" in txt
    first = classed(d / "first.gpkg", [B(0, 0, 200, 200)], [81])             # a true first report: a WARNING in both
    assert len(warns(run(f2, l1, d / "z.gpkg", prev=first)[1], "has no harvested (82) polygons")) == 1
    code, txt = cli(["--check", good, "--l1", l1, "--utm", "31N", "--previous", first])
    assert code == 0 and len(warns(txt, "has no harvested (82) polygons")) == 1 and "OK WITH WARNINGS" in txt
    code, txt = cli(["--check", good, "--l1", l1, "--utm", "31N", "--previous", r1])
    assert code == 0 and "WARNING" not in txt and "FIXED" not in txt, txt


def test_previous_with_an_empty_predicted_or_two_equal_fields(d):
    from test_fix_tool2_roles import layer
    l1, _, r1 = case(d)
    f = write(d / "f.gpkg", [B(0, 0, 200, 170)])
    g = [B(0, 0, 200, 150), B(0, 150, 200, 200)]
    res, txt = run(f, l1, d / "o0.gpkg", prev=layer(d / "p0.gpkg", g, predicted=[None, None], Class=[81, 82]))
    assert same_set(land(res, 82), [g[1]], 0.05) and len(warns(txt, "Its field 'Class' is used")) == 1        # (a doubt is no FIXED)
    assert "'Class'" not in " ".join(fixes(txt))
    res, txt = run(f, l1, d / "o1.gpkg", prev=layer(d / "p1.gpkg", g, Class=[81, 82], gridcode=[81, 82]))
    assert same_set(land(res, 82), [g[1]], 0.05) and "its field 'Class' is used" in " ".join(fixes(txt))
    stops("no field 'predicted', and its fields 'Class' and 'gridcode' hold different classes.*--class-field", f, l1, d / "x.gpkg",
          prev=layer(d / "two.gpkg", g, Class=[81, 82], gridcode=[82, 81]))
    stops("holds no class, and its fields 'Class' and 'gridcode' do.*--class-field", f, l1, d / "x.gpkg",
          prev=layer(d / "e.gpkg", g, predicted=[None, None], Class=[81, 82], gridcode=[81, 82]))


# ---------------------------------------------------------------- the own result is not the report before
def test_own_result_is_never_proposed(d):
    """Only a report proven to be earlier: by its own name, or by the FINAL it was made from."""
    l1, f2, r1 = case(d)
    r1.unlink()
    run(f2, l1, d / "a.gpkg")
    for clean in (False, True):                                              # with its work folder, and only with the record
        if clean:
            run(f2, l1, d / "a.gpkg", clean=True)
        w = warns(run(f2, l1, d / "a2.gpkg", clean=clean)[1], "no previous report was given")
        assert len(w) == 1 and "Found" not in w[0], w
        (d / "a2.gpkg").unlink()
    new = write(d / "f_2026-01-25.gpkg", [B(0, 0, 200, 50)])                 # the next report: a.gpkg has no date
    assert "Found" not in warns(run(new, l1, d / "b.gpkg")[1], "no previous report was given")[0]
    old = write(d / "f_2026-01-15.gpkg", [B(0, 0, 200, 100)])
    run(old, l1, d / "c.gpkg")                                               # c.gpkg: the record names its FINAL
    w = warns(run(new, l1, d / "e.gpkg")[1], "no previous report was given")[0]
    assert "Found: c.gpkg (15-01-2026). If that is the report before this one" in w


def test_question_7_does_not_offer_the_own_result(d, monkeypatch):
    l1, f2, r1 = case(d)
    (d / "s").mkdir()
    base = ["--workers", "2", "--max-memory-gb", "2", "--utm", "31N"]
    assert cli(["--final", f2, "--l1", l1, "--out", d / "s" / "a.gpkg", "--previous", r1] + base)[0] == 0
    last = ppr.load_last_run()
    defaults = dict(final=last["final"], l1=last["l1"], out=last["out"], prev=last["prev"], last_out=last["out"])
    answers = [str(f2), str(l1), "", "a2"] + [""] * 9 + ["c"]
    monkeypatch.setattr(sys, "stdin", io.StringIO("".join(x + "\n" for x in answers)))
    txt = quiet(ppr.interactive, defaults)[1]
    assert f"Enter = {r1}" in txt and "the result of your last run" not in txt, txt


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
