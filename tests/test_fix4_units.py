"""Tool 3: units with other names since the last report, units that exchanged their names, and the kind of a report whose rows cannot
tell it. Every case beside the good one that looks like it. Synthetic data only."""
import numpy as np
import pytest
import shapely

import harvest_stats_excel as hs
from test_fix2_season import NAMES, SQ, as_named, flags, units
from test_fix_tool3_history import ac, last, periods, season
from test_harvest_stats_excel import B, CRS, UNIT_BOXES, cli, crop_squares, harvest_classes, hidden, report, run, step_rule, write
from test_stats_report_date import D3, LV, lines, same_table

THREE = [step_rule(300), step_rule(700), step_rule(1100)]
TWO = [("North", "Mill 7"), ("North", "Block 2"), ("South", "Mill 9"), ("South", "Block 2")]
ALL = [("N", "1"), ("N", "2"), ("S", "3"), ("S", "4")]


def no_centres(monkeypatch):
    """A workbook that was made before the centre points were kept."""
    monkeypatch.setattr(hs, "old_centres", lambda meta: {})


def go(d, *a):
    (d / "x").mkdir(exist_ok=True)
    out = d / "x" / "o.xlsx"
    out.unlink(missing_ok=True)
    code, txt = cli(flags(*a, out))
    assert "Traceback" not in txt
    return code, txt, out


@pytest.mark.parametrize("incremental", [False, True])
@pytest.mark.parametrize("known_by", ["shape", "area"])
@pytest.mark.parametrize("names", [TWO, ALL])
def test_several_units_with_another_name(tmp_path, incremental, known_by, names):
    bp, reps, outs = season(tmp_path, THREE, incremental=incremental)
    [r.unlink() for r in reps[:2]]
    if known_by == "area":
        bp.unlink()                                      # (equal areas: the centre points tell them apart)
    code, txt, o = go(tmp_path, units(tmp_path / "b2.gpkg", names), reps[2], D3, outs[1])
    f, n = lines(txt, "FIXED"), sum(a != b for a, b in zip(names, NAMES))
    assert code == 0 and len(f) == 1 and f"{n} units of the previous workbook have another name" in f[0] and not lines(txt, "WARNING"), txt
    assert ("the same boundary shape" if known_by == "shape" else "the same unit area and the same crop area") in f[0]
    assert "'North / Block 1' is " in f[0] and last(txt) == "RESULT: OK (1 problem fixed)" and periods(o) == ac(60, 80, 80)
    rows = {k: v for k, v in hidden(o)[1].items()}
    want = hidden(outs[2])[1]
    for a, b in zip(NAMES, names):
        for d in want[a]:
            assert rows[b][d] == pytest.approx(want[a][d], abs=1e-6)


@pytest.mark.parametrize("known_by", ["shape", "area"])
def test_not_all_of_them_are_the_same_land(tmp_path, monkeypatch, known_by):
    """One of two units lies elsewhere, or nothing says which is which: no name is carried over, a WARNING, and no stop."""
    bp, reps, outs = season(tmp_path, THREE)
    [r.unlink() for r in reps[:2]]
    shapes = list(UNIT_BOXES)
    if known_by == "shape":
        shapes[2] = B(0, 0, 990, 1000)
    else:
        bp.unlink()
        no_centres(monkeypatch)
    code, txt, o = go(tmp_path, units(tmp_path / "b2.gpkg", TWO, shapes), reps[2], D3, outs[1])
    assert code == 0 and "cannot tell" not in txt and not lines(txt, "FIXED") and o.exists(), txt
    assert any("the boundary has changed since the last report" in w and "2 units gone" in w for w in lines(txt, "WARNING"))
    assert "OK WITH WARNINGS" in last(txt)


def test_the_total_tells_the_kind_only_when_it_agrees(tmp_path):
    bp, reps, outs = season(tmp_path, THREE)
    [r.unlink() for r in reps[:2]]
    shapes = [B(0, 1000, 700, 2000), B(700, 1000, 2000, 2000), B(0, 0, 700, 1000), B(700, 0, 2000, 1000)]
    b2 = units(tmp_path / "b2.gpkg", ALL, shapes)
    code, txt, _ = go(tmp_path, b2, reps[2], D3, outs[1])
    note = [x for x in lines(txt, "NOTE") if "do not tell the kind" in x]
    assert code == 0 and len(note) == 1 and "the whole crop" in note[0] and "cumulative" in note[0] and lines(txt, "WARNING"), txt
    # only what was remaining: incremental
    crops = [g for g, c in zip(crop_squares(), harvest_classes(crop_squares(), THREE[1])) if c != 82]
    r = report(tmp_path / "inc.gpkg", crops, harvest_classes(crops, THREE[2]))
    code, txt, _ = go(tmp_path, b2, r, D3, outs[1])
    note = [x for x in lines(txt, "NOTE") if "do not tell the kind" in x]
    assert code == 0 and "the cane still remaining" in note[0] and "incremental" in note[0], txt
    # a report that is neither still stops
    r = report(tmp_path / "odd.gpkg", crop_squares()[:330], harvest_classes(crop_squares()[:330], THREE[2]))
    code, txt, o = go(tmp_path, b2, r, D3, outs[1])
    assert code == 2 and "cannot tell whether" in txt and not o.exists(), txt


@pytest.mark.parametrize("layers", ["there", "gone"])
def test_units_that_exchanged_their_names(tmp_path, layers, monkeypatch):
    bp, reps, outs = season(tmp_path, THREE)
    if layers == "gone":
        [r.unlink() for r in reps[:2]]
        bp.unlink()
    b2 = units(tmp_path / "b2.gpkg", [NAMES[1], NAMES[0]] + NAMES[2:])
    code, txt, _ = go(tmp_path, b2, reps[2], D3, outs[1])
    w = [x for x in lines(txt, "WARNING") if "exchanged" in x]
    assert code == 0 and len(w) == 1 and "North / Block 1 and North / Block 2" in w[0], txt
    # the mirrors: the same names; a workbook without centre points; the units moved a little, not onto each other
    for names, shapes in ((NAMES, UNIT_BOXES), (NAMES, [shapely.segmentize(g, 100) for g in UNIT_BOXES])):
        code, txt, o = go(tmp_path, units(tmp_path / "b3.gpkg", names, shapes), reps[2], D3, outs[1])
        assert code == 0 and last(txt) == "RESULT: OK", txt
        same_table(o, outs[2])
    no_centres(monkeypatch)
    assert not any("exchanged" in x for x in lines(go(tmp_path, b2, reps[2], D3, outs[1])[1], "WARNING"))


def test_the_centre_points_in_the_workbook(tmp_path):
    bp, reps, outs = season(tmp_path, THREE[:1])
    meta = hs.read_previous(outs[0])[0]
    got = hs.old_centres(meta)
    for k, g in zip(NAMES, UNIT_BOXES):
        assert got[k] == [round(g.centroid.x), round(g.centroid.y)]
    # several polygons of one unit count by their area, and a unit with a hole or around another one is no exchange
    parts = np.array([B(0, 0, 100, 100), B(300, 0, 400, 300)])
    assert np.allclose(hs.unit_centres(parts, np.array([0, 0]), 1), [shapely.union_all(parts).centroid.coords[0]])
    ring = {"unit_areas": [[["a"], 1], [["b"], 1]], "unit_centres": [[5, 5], [5, 5]]}
    assert hs.exchanged_names({"centres": {("a",): (5, 5), ("b",): (5, 5)}}, ring) == []


def test_a_unit_name_that_follows_its_land(tmp_path):
    """One renamed unit whose neighbour has the same area: the history goes with the land, not with the first match."""
    bp, reps, outs = season(tmp_path, THREE)
    [r.unlink() for r in reps[:2]]
    bp.unlink()
    names = [("North", "Block 1"), ("North", "Mill 7")] + NAMES[2:]
    _, txt, o = run(tmp_path, units(tmp_path / "b2.gpkg", names), LV, reps[2], D3, "o.xlsx", outs[1])
    assert "the unit 'North / Block 2' of the previous workbook is called 'North / Mill 7'" in lines(txt, "FIXED")[0], txt
    as_named(outs[2], o, tmp_path, NAMES[1], names[1])
    assert SQ > 0


# ---------------------------------------------------------------- several units that exchanged their names
@pytest.mark.parametrize("layers", ["there", "gone"])
@pytest.mark.parametrize("order", [(1, 2, 0, 3), (1, 2, 3, 0), (1, 0, 3, 2)])
def test_names_that_moved_in_a_ring(tmp_path, layers, order):
    bp, reps, outs = season(tmp_path, THREE)
    if layers == "gone":
        [r.unlink() for r in reps[:2]]
        bp.unlink()
    code, txt, _ = go(tmp_path, units(tmp_path / "b2.gpkg", [NAMES[i] for i in order]), reps[2], D3, outs[1])
    w = [x for x in lines(txt, "WARNING") if "exchanged" in x]
    assert code == 0 and len(w) == 1 and not lines(txt, "FIXED") and "OK WITH WARNINGS" in last(txt), txt
    if order == (1, 0, 3, 2):
        assert "2 pairs of units lie each where the other one lay" in w[0]
    else:
        n = sum(i != k for k, i in enumerate(order))
        assert f"{n} units lie where other ones lay" in w[0] and "North / Block 2 where North / Block 1 lay" in w[0], txt


@pytest.mark.parametrize("layers", ["there", "gone"])
def test_names_exchanged_beside_a_unit_that_changed(tmp_path, layers):
    bp, reps, outs = season(tmp_path, THREE)
    if layers == "gone":
        [r.unlink() for r in reps[:2]]
        bp.unlink()
    shapes = UNIT_BOXES[:3] + [shapely.box(*UNIT_BOXES[3].bounds[:3], UNIT_BOXES[3].bounds[3] - 95)]
    code, txt, _ = go(tmp_path, units(tmp_path / "b2.gpkg", [NAMES[1], NAMES[0]] + NAMES[2:], shapes), reps[2], D3, outs[1])
    w = lines(txt, "WARNING")
    # counted again with the new boundary, the history is right: nothing to say about names
    assert code == 0 and sum("exchanged" in x for x in w) == (layers == "gone"), txt
    assert layers == "there" or any("North / Block 1 and North / Block 2" in x for x in w) and any("with another area" in x for x in w), txt
    # the changed boundary alone: no word about names
    code, txt, _ = go(tmp_path, units(tmp_path / "b3.gpkg", NAMES, shapes), reps[2], D3, outs[1])
    assert code == 0 and not any("exchanged" in x for x in lines(txt, "WARNING")), txt


def test_which_moves_are_an_exchange():
    k = [("a",), ("b",), ("c",), ("d",)]
    old = {"unit_areas": [[list(x), 1e6] for x in k], "unit_centres": [[0, 0], [1000, 0], [2000, 0], [3000, 0]]}
    now = lambda **at: {"centres": {(n,): (x, 0) for n, x in at.items()}, "land": {(n,): 1e6 for n in at}}          # noqa: E731
    assert hs.exchanged_names(now(a=0, b=1000, c=2000, d=3000), old) == []
    assert hs.exchanged_names(now(a=1000, b=2000, x=0, d=3000), old) == [(k[0], k[1]), (k[1], k[2])]            # (c is gone)
    assert hs.exchanged_names(now(a=500, b=1000, c=2000, d=3000), old) == []
    # one unit that took the land around another one lies in its middle, but it is not as large
    grown = now(a=1000, d=3000)
    grown["land"][k[0]] = 3e6
    assert hs.exchanged_names(grown, old) == []


@pytest.mark.parametrize("known_by", ["shape", "area"])
def test_many_renamed_units_take_time_in_line_with_their_number(tmp_path, known_by):
    """Every unit has another name; few pairs are compared, and the right ones are found."""
    n, unit = 30, hs.pc.get_unit("acres")
    x, y = np.meshgrid(np.arange(n) * 100.0, np.arange(n) * 100.0)
    boxes = shapely.box(x.ravel(), y.ravel(), x.ravel() + 100, y.ravel() + 100)
    old, new = [(f"u{i}",) for i in range(n * n)], [(f"v{i}",) for i in range(n * n)]
    crop = [1 + (i % 450) * 0.001 for i in range(n * n)]
    rep = {"land": {k: 1e4 for k in new}, "values": {k: {"81": c} for k, c in zip(new, crop)},
           "centres": {k: (g.centroid.x, g.centroid.y) for k, g in zip(new, boxes)}}
    meta = {"unit_areas": [[list(k), 1e4] for k in old], "unit_centres": [[g.centroid.x, g.centroid.y] for g in boxes],
            "reports": [{"date": D3}], "levels": [{"field": "name"}], "boundary": {}}
    files = [write(tmp_path / f"{f}.gpkg", list(boxes), {"name": [k[0] for k in names]}) for f, names in (("old", old), ("new", new))]
    how, same, near = hs.land_test(old, new, rep, meta, {k: {D3: {"81": c}} for k, c in zip(old, crop)}, files[0] if known_by == "shape" else None,
                                   files[1], ["name"], CRS, 1, None, unit)
    asked = []
    pairs = hs.match_units(old, new, lambda p: asked.append(len(p)) or same(p), near)
    assert how == known_by and pairs == dict(zip(old, new)) and sum(asked) < 12 * n * n
    assert hs.match_units(old, new[1:] + [("w",)], same, lambda a: [] if a == old[0] else near(a)) == {}
