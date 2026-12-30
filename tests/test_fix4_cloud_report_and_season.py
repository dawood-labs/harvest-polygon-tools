"""postprocess_remaining.py: a harvest report given as the cloud, --check with the same rules as the run, a previous report of
another season or place. Every wrong input has its good twin (synthetic coordinates only).
Run: python -m pytest -q tests/test_fix4_cloud_report_and_season.py"""
import shutil
import struct
import sys
from pathlib import Path

import numpy as np
import pyogrio
import pytest
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402
from test_cloud_and_checks import case, classed, cli, run  # noqa: E402
from test_fix_tool2_roles import land, layer  # noqa: E402
from test_fixed_inputs import fixes, result  # noqa: E402
from test_postprocess_remaining import B, CRS, same_set, write  # noqa: E402
from test_roles_inputs import ac, stops, warns  # noqa: E402

REPORT = [B(0, 0, 60, 40), B(60, 0, 200, 40), B(0, 40, 200, 200)]             # one cloud polygon and the rest of a report
WORDS = {81: "Remaining cane", 82: "Harvested", 232: "Cloud"}


@pytest.fixture
def d(tmp_path):
    return tmp_path


def check(lay, l1, *more):
    return cli(["--check", lay, "--l1", l1, "--utm", "31N", "--workers", "2", *more])


def lines(txt):
    return [x for x in txt.splitlines() if x.startswith(("FIXED:", "WARNING:"))]


# ---------------------------------------------------------------- a harvest report as the cloud
@pytest.mark.parametrize("name", ["predicted", "Class", "gridcode"])
@pytest.mark.parametrize("kind", [int, str, WORDS.get])
def test_only_the_cloud_rows_of_a_report_are_cloud(d, name, kind):
    l1, f2, r1 = case(d)
    want, txt0 = run(f2, l1, d / "want.gpkg", prev=r1, cloud=write(d / "w.gpkg", REPORT[:1]))
    good = shutil.copy(want["written"], d / "good.gpkg")
    for k, codes in enumerate(([232, 81, 82], [232, 82, 82], [232, 81, None])):
        c = layer(d / f"c{k}.gpkg", REPORT, **{name: [x and kind(x) for x in codes]})
        res, txt = run(f2, l1, d / f"o{k}.gpkg", prev=r1, cloud=c)
        assert result(res["written"]) == result(want["written"]) and same_set(land(res, 232), REPORT[:1], 0.05)
        new = [x for x in lines(txt) if x not in lines(txt0)]
        assert len(new) == 1 and new[0].startswith("FIXED:") and "only its 1 cloud polygon (232) is used" in new[0], new
        code, txt = check(good, l1, "--previous", r1, "--cloud", c)
        assert code == 0 and "none, nothing had to be repaired" in txt and len(lines(txt)) == 1 and lines(txt)[0] == new[0], txt


@pytest.mark.parametrize("name", ["predicted", "Class", "label"])
@pytest.mark.parametrize("codes", [[81, 81, 82], [82, 82, 82], ["Harvested", "Remaining", "Harvested"]])
def test_a_report_without_cloud_stops(d, name, codes):
    l1, f2, r1 = case(d)
    c = layer(d / "c.gpkg", REPORT, **{name: codes})
    stops(f"harvest report without cloud .*'{name}'.* not a cloud layer", f2, l1, d / "x.gpkg", prev=r1, cloud=c)
    code, txt = check(r1, l1, "--cloud", c)
    assert code == 2 and "harvest report without cloud" in txt and not list(d.glob("*_checked*"))


def test_a_plain_cloud_with_other_values_counts_in_full(d):
    l1, f2, r1 = case(d)
    g = [B(0, 0, 60, 20), B(0, 20, 60, 40), B(0, 40, 60, 60)]
    want, txt0 = run(f2, l1, d / "want.gpkg", prev=r1, cloud=write(d / "w.gpkg", g))
    good = shutil.copy(want["written"], d / "good.gpkg")
    for k, (fields, n) in enumerate(((dict(predicted=[0, 1, 1]), 0), (dict(predicted=[232] * 3), 0), (dict(predicted=[None] * 3), 0),
                                     (dict(DN=[81, 82, 83]), 1), (dict(status=[81, 82, 232]), 1), (dict(Class=["Cloud"] * 3), 0),
                                     (dict(status=["Cloud", "Harvested", "Remaining"]), 1), (dict(name=["Cloud", "x", "Remaining"]), 0),
                                     (dict(Class=[81, 232, 1]), 1), (dict(predicted=[232, 81, 7]), 1))):
        c = layer(d / f"c{k}.gpkg", g, **fields)
        res, txt = run(f2, l1, d / f"o{k}.gpkg", prev=r1, cloud=c)
        assert result(res["written"]) == result(want["written"]) and len(lines(txt)) == len(lines(txt0)) + n, (fields, lines(txt))
        code, txt = check(good, l1, "--previous", r1, "--cloud", c)
        assert code == 0 and "none, nothing had to be repaired" in txt and len(lines(txt)) == n, (fields, txt)


def test_two_class_fields_of_a_report_as_cloud(d):
    l1, f2, r1 = case(d)
    same = layer(d / "s.gpkg", REPORT, Class=[232, 81, 82], label=["Cloud", "Remaining", "Harvested"])
    res, _ = run(f2, l1, d / "o.gpkg", prev=r1, cloud=same)
    assert same_set(land(res, 232), REPORT[:1], 0.05)
    other = layer(d / "t.gpkg", REPORT, Class=[232, 81, 82], label=[81, 232, 82])
    stops("'Class' and 'label' hold different classes", f2, l1, d / "x.gpkg", prev=r1, cloud=other)
    res, _ = run(f2, l1, d / "p.gpkg", prev=r1, cloud=other, field="label")
    assert same_set(land(res, 232), [B(60, 0, 200, 40)], 0.05)


# ---------------------------------------------------------------- --check: the rules of the run
def test_check_refuses_the_cane_as_cloud_and_names_a_big_cloud(d):
    l1 = write(d / "l1.gpkg", [B(0, 0, 200, 200)])
    cane = [B(0, 0, 100, 40), B(100, 0, 200, 40), B(0, 40, 200, 80)]
    lay = classed(d / "lay.gpkg", cane + [B(0, 80, 200, 200)], [81, 81, 81, 82])
    code, txt = check(lay, l1, "--cloud", write(d / "same.gpkg", cane[::-1]))
    assert code == 2 and "is the remaining-cane layer (FINAL) itself" in txt
    _, txt = check(lay, l1, "--cloud", write(d / "most.gpkg", cane[1:] + [B(0, 0, 90, 40)]), "--out", d / "a.gpkg")
    assert len(warns(txt, "of the remaining cane (97.5 %) become cloud (232). 2 of 3 cloud polygons have the shapes")) == 1, txt
    _, txt = check(lay, l1, "--cloud", write(d / "all.gpkg", [B(0, 0, 200, 110)]), "--out", d / "b.gpkg")
    assert len(warns(txt, "the cloud covers 55.0 % of L1")) == 1 and len(warns(txt, "(100.0 %) become cloud")) == 1
    _, txt = check(lay, l1, "--cloud", write(d / "beside.gpkg", [B(300, 0, 400, 100)]))
    assert len(warns(txt, "the cloud does not touch L1")) == 1
    for k, c in enumerate(([B(0, 0, 100, 60)], cane[:2], [B(0, 100, 90, 200)])):               # less than 90 % of the cane: no line
        _, txt = check(lay, l1, "--cloud", write(d / f"c{k}.gpkg", c), "--out", d / f"o{k}.gpkg")
        assert not warns(txt, "cloud"), txt


def nan_corner(g):
    """The WKB of a polygon whose second corner is not a number."""
    w = bytearray(shapely.to_wkb(g, byte_order=1))
    w[13 + 16:13 + 24] = struct.pack("<d", float("nan"))
    return bytes(w)


def test_check_names_a_polygon_with_a_corner_that_is_no_number(d):
    l1, g = write(d / "l1.gpkg", [B(0, 0, 200, 200)]), [B(0, 0, 200, 150), B(0, 150, 200, 200)]
    for k, wkb in enumerate(([shapely.to_wkb(x) for x in g], [shapely.to_wkb(g[0]), nan_corner(g[1])])):
        p = d / f"lay{k}.gpkg"
        pyogrio.raw.write(str(p), geometry=np.array(wkb, dtype=object), field_data=[np.array([81, 82])], fields=["predicted"],
                          geometry_type="Polygon", crs=CRS, driver="GPKG")
        code, txt = check(p, l1)
        w = warns(txt, "1 polygon has a corner that is not a number and is left out: its land is not in the result (row 2, near x")
        assert len(w) == k and (code == 0) == (k == 0) and "no shape" not in txt, txt


# ---------------------------------------------------------------- the class field
def test_words_in_another_text_field_of_final_are_named_once(d):
    l1, _, r1 = case(d)
    g = [B(0, 0, 200, 60), B(0, 60, 200, 100)]
    _, txt0 = run(write(d / "w.gpkg", g), l1, d / "w0.gpkg", prev=r1)
    for k, (fields, n) in enumerate((
            (dict(status=["Remaining", "Harvested"]), 1), (dict(status=["Standing", "Harvested"]), 1), (dict(type=["Not harvested", "Harvested"]), 1),
            (dict(remark=[None, "Cloud"]), 1), (dict(old_class=["81 - Remaining", "82 - Harvested"]), 1),
            (dict(status=["Remaining", "Standing"]), 0), (dict(note=["cloudy", "clear"]), 0), (dict(note=["x", "Harvested"]), 0),
            (dict(block=[81, 82]), 1), (dict(block=[82, 83]), 0), (dict(predicted=[81, 81], status=["Remaining", "Harvested"]), 0),
            (dict(predicted=[81, 81], Class=[81, 82]), 0), (dict(predicted=[None, None], status=["Remaining", "Harvested"]), 1),
            (dict(predicted=[None, None], Class=[81, 82]), 1), (dict(predicted=[None, 81], district=[82, 82]), 0))):
        res, txt = run(layer(d / f"in{k}.gpkg", g, **fields), l1, d / f"o{k}.gpkg", prev=r1)
        new = [x for x in lines(txt) if x not in lines(txt0)]
        assert len(new) == n and same_set(land(res, 81), [B(0, 0, 200, 100)], 0.05), (fields, new)
        assert not n or ac(8000) in new[0] and "--class-field" in new[0], new
    res, _ = run(layer(d / "f.gpkg", g, status=["Remaining", "Harvested"]), l1, d / "o.gpkg", prev=r1, field="status")
    assert same_set(land(res, 81), g[:1], 0.05)


def test_old_classes_in_l1_change_nothing_and_are_named_once(d):
    g = [B(0, 0, 200, 150), B(0, 150, 200, 200)]
    f = write(d / "f.gpkg", [B(0, 0, 200, 170)])
    _, txt0 = run(f, write(d / "l1.gpkg", g), d / "o.gpkg")
    for k, fields in enumerate((dict(old_class=[81, 82]), dict(block=[82, 81]), dict(status=["Remaining", "Harvested"]))):
        new = [x for x in lines(run(f, layer(d / f"cane{k}.gpkg", g, **fields), d / f"o{k}.gpkg")[1]) if x not in lines(txt0)]
        assert len(new) == 1 and f"the field '{list(fields)[0]}' of the L1 layer" in new[0] and "it is not used" in new[0], new


def test_empty_predicted_beside_two_class_fields_stops_and_names_them(d):
    l1, f2, _ = case(d)
    g = [B(0, 0, 200, 150), B(0, 150, 200, 200)]
    p = layer(d / "p.gpkg", g, predicted=[None, None], Class=[81, 82], label=[81, 82])
    stops("holds no class, and its fields 'Class' and 'label' do", f2, l1, d / "x.gpkg", prev=p)
    code, txt = check(p, l1)
    assert code == 2 and "holds no class, and its fields 'Class' and 'label' do" in txt
    assert same_set(land(run(f2, l1, d / "o.gpkg", prev=p, field="Class")[0], 82), [B(0, 100, 200, 200)], 0.05)
    assert check(p, l1, "--class-field", "Class")[0] == 0


# ---------------------------------------------------------------- the previous report: season and place
def test_a_previous_report_of_another_season_stops(d):
    l1, f2, r1 = case(d)
    f = shutil.copy(f2, d / "f_2026-01-15.gpkg")
    old, near = shutil.copy(r1, d / "r_2025-05-19.gpkg"), shutil.copy(r1, d / "r_2025-05-20.gpkg")               # 241 and 240 days
    stops("is 241 days older than this one .* another season", f, l1, d / "x.gpkg", prev=old)
    assert "season" not in run(f, l1, d / "chain.gpkg", prev=[old, near])[1]                                     # one season, step by step
    stops("another season", f2, l1, d / "x_2026-01-15.gpkg", prev=old)                                          # the date of the output
    res, txt = run(f, l1, d / "o.gpkg", prev=near)
    assert "season" not in txt
    run(f2, l1, d / "p.gpkg", prev=old)                                                                          # no date of this report
    lay = shutil.copy(res["written"], d / "lay_2026-01-15.gpkg")
    code, txt = check(lay, l1, "--previous", old)
    assert code == 2 and "another season" in txt
    assert check(lay, l1, "--previous", near)[0] == 0


def test_only_a_report_on_this_l1_is_proposed(d):
    l1, f2, _ = case(d)
    f = shutil.copy(f2, d / "f_2026-01-15.gpkg")
    g = [B(0, 0, 200, 150), B(0, 150, 200, 200)]
    for name, dx, n in (("beside", 200, 0), ("last_2025-01-01", 0, 0), ("here", 0, 1)):
        (d / name).mkdir()
        day = "" if "_" in name else "_2026-01-05"
        classed(d / name / f"{name}{day}.gpkg", [shapely.transform(x, lambda c: c + [dx, 0]) for x in g], [81, 82])
        _, txt = run(f, l1, d / name / "o.gpkg")
        assert len(warns(txt, "Found: ")) == n, (name, txt)


def test_previous_report_of_the_same_size_on_other_land(d):
    l1, f2, r1 = case(d)
    half = classed(d / "half.gpkg", [B(100, 0, 300, 150), B(100, 150, 300, 200)], [81, 82])
    _, txt = run(f2, l1, d / "o.gpkg", prev=half)
    w = warns(txt, "covers other land than this L1")
    assert len(w) == 1 and f"{ac(20000)} added, {ac(20000)} removed" in w[0], txt
    assert not warns(run(f2, l1, d / "p.gpkg", prev=r1)[1], "other land")


def test_the_acres_of_a_changed_l1_add_up(d):
    """L1 without the land harvested before and without a part of the rest: every acre of the difference is named."""
    l1 = write(d / "l1.gpkg", [B(0, 0, 200, 100)])
    r = classed(d / "r.gpkg", [B(0, 0, 200, 150), B(0, 150, 200, 200)], [81, 82])
    _, txt = run(write(d / "f.gpkg", [B(0, 0, 200, 90)]), l1, d / "o.gpkg", prev=r)
    w = warns(txt, "not equal to this L1")
    assert len(w) == 1 and f"is {ac(20000)} smaller" in w[0]
    assert f"0.000 acres added, {ac(10000)} removed, and {ac(10000)} harvested before are not in it" in w[0], w


# ---------------------------------------------------------------- the advice for a missing .prj
def test_assume_crs_is_only_advised_when_it_can_work(d):
    l1, f2, r1 = case(d)
    for what, kw in (("cloud", "cloud"), ("previous", "prev")):
        for x, advice in ((0, True), (5_000_000, False)):
            p = classed(d / f"{kw}{x}.gpkg", [shapely.transform(B(0, 0, 60, 60), lambda c: c + [x, 0])], [232 if kw == "cloud" else 82])
            err = ppr.no_crs(what, p, ppr.layer_crs(l1), ppr.l1_bounds(l1))
            assert ("--assume-crs" in str(err)) == advice and (ppr.pc.SAVE_WITH_CRS in str(err)) != advice


# ---------------------------------------------------------------- the rule check looks at boxes first
@pytest.mark.parametrize("size, crs", [(50, 32631), (40_000, 32631), (40_000, 32661), (0.3, 4326)])
def test_the_quick_look_by_boxes_misses_nothing(size, crs):
    """degree_boxes finds every polygon of a saved file that meets the others in the working system."""
    rng = np.random.default_rng(5)
    x0, y0 = (3.0, 50.0) if crs == 4326 else (500_000.0, 5_500_000.0) if crs == 32631 else (2_300_000.0, 1_700_000.0)
    c = rng.uniform(0, 25 * size, (2, 300, 2)) + [x0, y0]
    a, b = (shapely.box(p[:, 0], p[:, 1], p[:, 0] + size, p[:, 1] + size) for p in c)
    a = shapely.segmentize(a, size / 20)
    saved = ppr.pc.project_geoms(a, crs, 4326, 1)
    exact = set(np.unique(shapely.STRtree(b).query(a, predicate="intersects")[0]))
    found = set(np.unique(ppr.degree_boxes(b, crs).query(shapely.box(*shapely.bounds(saved).T))[0]))
    assert exact <= found and 0 < len(exact) <= len(found) < 300
