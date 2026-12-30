"""postprocess_remaining.py: number fields that are no class, an older report of the area beside, class 232 from the checked
layer in --check, a real cloud over standing cane, and the own earlier result. Every case has its good twin that must give no
new line (synthetic coordinates only). Run: python -m pytest -q tests/test_fix3_classes_reports_cloud.py"""
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402
from test_cloud_and_checks import case, classed, cli, run  # noqa: E402
from test_fix_tool2_previous import named  # noqa: E402
from test_fix_tool2_roles import land, layer  # noqa: E402
from test_fixed_inputs import fixes, result  # noqa: E402
from test_postprocess_remaining import ACRE, B, same_set, write  # noqa: E402
from test_roles_inputs import ac, stops, warns  # noqa: E402

pc = ppr.pc
HALF = [B(0, 0, 200, 60), B(0, 60, 200, 100)]                                # FINAL: 12,000 and 8,000 m2


@pytest.fixture
def d(tmp_path):
    return tmp_path


def lines(txt):
    return [x for x in txt.splitlines() if x.startswith(("FIXED:", "WARNING:", "NOTE:"))]


def check(path, l1, *more):
    return cli(["--check", path, "--l1", l1, "--utm", "31N", "--workers", "2", *more])


# ---------------------------------------------------------------- FINAL: a number field is a class only by its name
@pytest.mark.parametrize("own, said", [({}, 1), (dict(predicted=[None, None]), 1), (dict(predicted=[81, None]), 0), (dict(predicted=[81, 81]), 0)])
def test_numbers_81_and_82_in_another_field_are_no_class(d, own, said):
    """Never used. One WARNING names the field when it holds only codes of a report and no row of `predicted` is filled."""
    l1, _, r1 = case(d)
    want = result(run(write(d / "plain.gpkg", HALF), l1, d / "want.gpkg", prev=r1)[0]["written"])
    for k, fields in enumerate((dict(block=[81, 82]), dict(district=[82, 82]), dict(zone=[82, 232]), dict(block=[81, 82], zone=[82, 82]))):
        res, txt = run(layer(d / f"t{k}.gpkg", HALF, **own, **fields), l1, d / f"o{k}.gpkg", prev=r1)
        assert result(res["written"]) == want and not fixes(txt), (fields, txt)
        w = warns(txt, "FINAL layer")
        assert len(w) == said and all("which is not used" in x and "--class-field" in x or len(fields) > 1 for x in w), (fields, txt)


def test_an_empty_predicted_stays_the_class_field(d):
    """`predicted` without a value = remaining cane, whatever stands beside it; a class field with 82 is named once."""
    l1, _, r1 = case(d)
    want = result(run(write(d / "w.gpkg", HALF), l1, d / "want.gpkg", prev=r1)[0]["written"])
    for k, (name, named) in enumerate({"Class": 1, "GRIDCODE": 1, "class_name": 1, "old_class": 0, "block_status": 0}.items()):
        vals = [81, 82] if named else [1, 82]
        res, txt = run(layer(d / f"t{k}.gpkg", HALF, predicted=[None, None], **{name: vals}), l1, d / f"o{k}.gpkg", prev=r1)
        w = warns(txt, "which is not used")
        assert result(res["written"]) == want and len(w) == named and not [x for x in fixes(txt) if name in x], txt
        assert not named or f"'{name}'" in w[0] and ac(8000) in w[0]


def test_ordinary_numbers_beside_the_class_give_no_line(d):
    """With its classes in 'predicted', or with numbers that go on after 82, the layer is a good one: no new line."""
    l1, _, r1 = case(d)
    g = [B(25 * i, 0, 25 * i + 25, 100) for i in range(8)]
    want = lines(run(write(d / "plain.gpkg", g), l1, d / "w.gpkg", prev=r1)[1])
    for k, fields in enumerate((dict(predicted=[81] * 8, block=[81, 82] * 4), dict(predicted=[81] * 8, zone=[82] * 8),
                                dict(block=[80, 81, 82, 83] * 2), dict(plot=list(range(78, 86))),
                                dict(predicted=[None] * 8, block=[79, 80, 81, 82] * 2))):
        assert lines(run(layer(d / f"t{k}.gpkg", g, **fields), l1, d / f"o{k}.gpkg", prev=r1)[1]) == want, fields


# ---------------------------------------------------------------- the cloud file
def test_plain_cloud_with_class_like_numbers_in_another_field(d):
    l1, f2, r1 = case(d)
    g = [B(0, 0, 90, 50), B(100, 20, 150, 120)]
    res, txt = run(f2, l1, d / "want.gpkg", prev=r1, cloud=write(d / "c.gpkg", g))
    want = result(res["written"]), lines(txt)
    for k, fields in enumerate((dict(id=[81, 83]), dict(num=[80, 232]), dict(block=[81, 81]))):
        res, txt = run(f2, l1, d / f"o{k}.gpkg", prev=r1, cloud=layer(d / f"c{k}.gpkg", g, **fields))
        assert (result(res["written"]), lines(txt)) == want, (fields, txt)


@pytest.mark.parametrize("name", ["predicted", "Class", "gridcode", "Status"])
@pytest.mark.parametrize("other", [1, 0, "No data"])
def test_report_as_cloud_with_one_more_value(d, name, other):
    """A class field with 81 or 82 and a value that is no class: a plain cloud with one WARNING; any other field nothing."""
    l1, f2, r1 = case(d)
    g, codes = [B(0, 0, 200, 40), B(0, 40, 200, 90), B(0, 90, 100, 200), B(100, 90, 200, 200)], [81, 232, 82, other]
    codes = [str(c) for c in codes] if isinstance(other, str) else codes
    for k in (4, 3):                                                         # the whole report, and only a part of it
        c = layer(d / f"r{k}.gpkg", g[-k:], **{name: codes[-k:]})
        want = result(run(f2, l1, d / f"want{k}.gpkg", prev=r1, cloud=write(d / f"c{k}.gpkg", g[-k:]))[0]["written"])
        res, txt = run(f2, l1, d / f"o{k}.gpkg", prev=r1, cloud=c)
        assert result(res["written"]) == want, txt
        assert len(warns(txt, "looks like a harvest report")) == (name in ("Class", "gridcode"))
        assert len(warns(txt, "are not 232 in its field 'predicted'")) == (name == "predicted")


def test_numbers_in_other_fields_of_the_cloud_change_nothing(d):
    l1, f2, r1 = case(d)
    g = [B(0, 0, 60, 20), B(0, 20, 60, 40), B(0, 40, 60, 60)]
    want = run(f2, l1, d / "want.gpkg", prev=r1, cloud=write(d / "w.gpkg", g))
    for k, (f, n) in enumerate(((dict(block=[81, 82, 83]), 0), (dict(klass=[81, 82, 82]), 1), (dict(DN=[80, 81, 82]), 1), (dict(plot=[80, 81, 82]), 0))):
        res, txt = run(f2, l1, d / f"o{k}.gpkg", prev=r1, cloud=layer(d / f"c{k}.gpkg", g, **f))
        assert result(res["written"]) == result(want[0]["written"]) and len(lines(txt)) == len(lines(want[1])) + n, txt


# ---------------------------------------------------------------- L1 and the previous report
def test_l1_with_block_numbers_is_no_report(d):
    f = write(d / "f.gpkg", [B(0, 0, 200, 170)])
    g = [B(0, 150, 200, 200), B(0, 0, 200, 150)]
    for k, (fields, n) in enumerate(((dict(block=[82, 81]), 1), (dict(old_class=[82, 81]), 1), (dict(zone=[82, 82]), 1), (dict(block=[82, 83]), 0),
                                     (dict(Class=["Harvested", "Remaining"]), 1))):
        res, txt = run(f, layer(d / f"l{k}.gpkg", g, **fields), d / f"o{k}.gpkg")
        assert same_set(land(res, 81), [B(0, 0, 200, 170)], 0.05) and not fixes(txt), txt
        assert len(warns(txt, "not certain that it is the class, so it is not used")) == n


def test_previous_report_must_have_classes(d):
    """A report without 'predicted': only a field whose name says class is used; any other one is named by the user."""
    l1, _, r1 = case(d)
    f, g = write(d / "f.gpkg", [B(0, 0, 200, 170)]), [B(0, 0, 200, 150), B(0, 150, 200, 200)]
    p = layer(d / "p.gpkg", g, result=[81, 82])
    stops("has no field 'predicted'.*'result'.*--class-field", f, l1, d / "x.gpkg", prev=p)
    stops("has no field 'predicted'", f, l1, d / "x.gpkg", prev=layer(d / "z.gpkg", g, zone=[82, 82]))
    for k in (0, 1):                                                         # named: new, and from the saved work
        res, txt = run(f, l1, d / "o.gpkg", prev=p, field="Result")
        assert same_set(land(res, 82), [g[1]], 0.05) and "'result'" not in " ".join(lines(txt)), txt
    shutil.copy(p, d / "again.gpkg")
    code, txt = check(res["written"], l1, "--previous", d / "again.gpkg", "--class-field", "result")
    assert code == 0, txt
    res, txt = run(f, l1, d / "c.gpkg", prev=layer(d / "q.gpkg", g, Class=[81, 82], block=[82, 81]))
    assert same_set(land(res, 82), [g[1]], 0.05) and not warns(txt, "block"), txt


# ---------------------------------------------------------------- an older report of the area beside
def test_older_report_that_meets_l1_only_with_a_strip_stops(d):
    l1, f, r = named(d)
    beside = classed(d / "n_2026-01-01.gpkg", [B(198, 0, 600, 200), B(600, 0, 900, 200)], [82, 81])
    good = run(f, l1, d / "good.gpkg", prev=r)[0]["written"]
    for prev in ([beside, r], [r, beside], [beside]):
        stops("previous report n_2026-01-01.gpkg lie on this L1 .*another area", f, l1, d / "x.gpkg", prev=prev)
    assert not (d / "x.gpkg").exists()
    code, txt = check(good, l1, "--previous", beside, r)
    assert code == 2 and "another area" in txt, txt


def test_older_report_of_a_part_or_of_more_than_l1_is_used(d):
    l1, f, r = named(d)
    want = lines(run(f, l1, d / "w.gpkg", prev=r)[1])
    part = classed(d / "a_2026-01-01.gpkg", [B(0, 198, 20, 200), B(0, 194, 20, 198)], [82, 81])      # 0.24 % of L1, all on it
    more = classed(d / "b_2026-01-01.gpkg", [B(0, 160, 200, 200), B(0, 0, 200, 160), B(900, 900, 1000, 1000),
                                             B(200, 0, 899, 899)], [82, 81, 81, 81])     # L1 is a small part of that area
    for k, p in enumerate((part, more)):
        res, txt = run(f, l1, d / f"o{k}.gpkg", prev=[p, r])
        assert lines(txt) == want and abs(res["acres82"] - 20000 / ACRE) < 1e-4, txt


def test_older_report_mostly_beside_l1_is_a_warning(d):
    l1, f, r = named(d)
    p = classed(d / "a_2026-01-01.gpkg", [B(160, 0, 200, 200), B(200, 0, 600, 200)], [81, 82])
    for k in (0, 1):
        w = warns(run(f, l1, d / "o.gpkg", prev=[p, r])[1], "of the previous report a_2026-01-01.gpkg lie on this L1")
        assert len(w) == 1 and f"only {ac(8000)} of the {ac(88000)}" in w[0]
    assert len(warns(check(d / "o.gpkg", l1, "--previous", p, r)[1], "a_2026-01-01.gpkg lie on this L1")) == 1


# ---------------------------------------------------------------- --check: class 232 that came from the checked layer
def test_check_knows_the_cloud_rows_of_final(d):
    l1, _, r1 = case(d)
    f = layer(d / "f.gpkg", HALF, predicted=[81, 232])
    cloud = write(d / "cloud.gpkg", [B(0, 0, 50, 40)])
    o = run(f, l1, d / "o.gpkg", prev=r1, cloud=cloud)[0]["written"]
    code, txt = check(o, l1, "--previous", r1, "--cloud", cloud)
    assert code == 0 and not lines(txt) and txt.rstrip().endswith("RESULT: OK"), txt
    shutil.copy(o, d / "moved.gpkg")                                         # without the work folder nobody knows: a NOTE
    code, txt = check(d / "moved.gpkg", l1, "--previous", r1, "--cloud", cloud)
    assert code == 0 and not warns(txt, "") and txt.rstrip().endswith("RESULT: OK"), txt
    assert len(lines(txt)) == 1 and lines(txt)[0].startswith("NOTE:") and ac(8000) in lines(txt)[0]


@pytest.mark.parametrize("codes", [[81, 232], [81, 81]])
def test_check_finds_232_painted_by_hand(d, codes):
    """The work folder of the run says which land its cloud came from: 232 anywhere else was painted later."""
    l1, _, r1 = case(d)
    cloud = write(d / "cloud.gpkg", [B(0, 0, 50, 40)])
    o = run(layer(d / "f.gpkg", HALF, predicted=codes), l1, d / "o.gpkg", prev=r1, cloud=cloud)[0]["written"]
    rows = [(B(0, 0, 50, 40), 232), (B(0, 60, 200, 100), codes[1]), (B(50, 0, 200, 40), 81), (B(0, 40, 100, 60), 81),
            (B(100, 40, 200, 60), 232), (B(0, 100, 200, 200), 82)]
    g = pc.project_geoms(np.array([x for x, _ in rows], dtype=object), "EPSG:32631", 4326)
    Path(o).unlink()
    from test_fixed_inputs import save
    save(o, g, crs="EPSG:4326", fields={"predicted": np.array([c for _, c in rows], np.int32)}, driver="GPKG")
    code, txt = check(o, l1, "--previous", r1, "--cloud", cloud)
    w = warns(txt, "of class 232 lie outside the cloud polygons")
    assert code == 0 and len(w) == 1 and ac(2000) in w[0] and "1 place" in w[0], txt


# ---------------------------------------------------------------- a cloud that is the cane, and one that only lies on it
def test_real_cloud_over_standing_cane_is_no_copy(d):
    l1 = write(d / "l1.gpkg", [B(100 * i, 100 * j, 100 * i + 96, 100 * j + 96) for i in range(8) for j in range(4)])
    cane = [B(100 * i, 100 * j, 100 * i + 96, 100 * j + 96) for i in range(6) for j in range(4)]
    f = write(d / "f.gpkg", cane)
    clouds = {"box": [B(-20, -20, 370, 420)], "in one part": [B(0, 0, 350, 396)], "over all": [B(0, 0, 596, 396)]}
    for k, (name, c) in enumerate(clouds.items()):
        txt = run(f, l1, d / f"o{k}.gpkg", cloud=write(d / f"c{k}.gpkg", c))[1]
        assert not warns(txt, "have the shapes"), name
    stops("is the remaining-cane layer .* itself", f, l1, d / "x.gpkg", cloud=write(d / "same.gpkg", cane[::-1]))


# ---------------------------------------------------------------- the own earlier result
def test_own_result_is_no_proposal_without_a_date(d):
    """A result without a date in its name, or in that of the FINAL it was made from, is never proposed as the report before."""
    l1 = write(d / "l1.gpkg", [B(0, 0, 200, 200)])
    f1, f2 = write(d / "f1.gpkg", [B(0, 0, 200, 150)]), write(d / "f2.gpkg", [B(0, 0, 200, 100)])
    run(f1, l1, d / "a.gpkg", clean=True)
    run(f2, l1, d / "m.gpkg")
    for final, out in ((f1, "a2.gpkg"), (write(d / "f3_2026-02-01.gpkg", [B(0, 0, 200, 50)]), "n.gpkg")):
        w = warns(run(final, l1, d / out)[1], "no previous report was given")
        assert len(w) == 1 and "Found" not in w[0], w


# ---------------------------------------------------------------- the threads give the same result
def test_check_is_the_same_with_one_and_with_many_threads(d):
    l1 = write(d / "l1.gpkg", [B(50 * i, 50 * j, 50 * i + 49, 50 * j + 49) for i in range(20) for j in range(20)])
    f = write(d / "f.gpkg", [B(50 * i, 50 * j, 50 * i + 49, 50 * j + 49) for i in range(20) for j in range(20) if (i + j) % 3])
    good = run(f, l1, d / "o.gpkg")[0]["written"]
    wkb, cls, col = ppr.read_saved(good, pc.get_unit(None))
    keep = np.arange(len(wkb)) % 7 != 0
    bad = d / "bad.gpkg"
    from test_fixed_inputs import save
    save(bad, shapely.from_wkb(wkb[keep]), crs="EPSG:4326", fields={"predicted": cls[keep].astype(np.int32), "area_ac": col[keep]},
         driver="GPKG")
    prev = classed(d / "p.gpkg", [B(0, 0, 330, 1000), B(330, 0, 1000, 1000)], [82, 81])
    got = []
    for n in ("1", "6"):
        code, txt = cli(["--check", bad, "--l1", l1, "--utm", "31N", "--workers", n, "--previous", prev, "--out", d / f"c{n}.gpkg"])
        got.append((code, result(d / f"c{n}.gpkg"), [x for x in lines(txt) if not x.startswith("NOTE:")]))
    assert got[0] == got[1] and got[0][1]


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
