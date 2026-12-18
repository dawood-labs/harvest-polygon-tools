"""Boundary levels that cross (harvest_stats_excel.py): a smaller unit lies in two or more units of a bigger level.
The units are cut into the pieces of the overlay of all levels: every name of every level appears, each name's
total is exact, edge slivers are merged, land inside a bigger level but in no smaller unit is not 'outside'.
Synthetic data only (made-up names)."""
from pathlib import Path

import numpy as np
import pyogrio.raw
import pytest
import shapely

import harvest_stats_excel as hs
from test_harvest_stats_excel import ACRE, B, harvest_classes, hidden, report, run, stats_table, step_rule, write

VILLAGES = ["Oak", "Pine", "Elm", "Ash"]                   # 2 x 2 grid: Oak top left, Pine top right, Elm, Ash
LV = ["name", "village", "strip"]                          # (3 strips, 4 villages: the order is given)


def grid(d, top_y=2000):
    """Three levels as three files: one top unit, a 2 x 2 grid of villages and three vertical strips that cross
    the grid. Strip Mid reaches 0.4 m over the village line at x = 1000 (an edge sliver); between Strip Mid and
    Strip East there is a 0.2 m gap (a sliver of village land in no strip)."""
    d = Path(d)
    d.mkdir(parents=True, exist_ok=True)
    top = write(d / "top.shp", [B(0, 0, 2000, top_y)], {"name": ["Riverside"]})
    villages = write(d / "villages.shp", [B(0, 1000, 1000, 2000), B(1000, 1000, 2000, 2000), B(0, 0, 1000, 1000),
                                         B(1000, 0, 2000, 1000)], {"village": VILLAGES})
    strips = write(d / "strips.shp", [B(0, 0, 600, 2000), B(600, 0, 1000.4, 2000), B(1000.6, 0, 2000, 2000)],
                   {"strip": ["Strip West", "Strip Mid", "Strip East"]})
    return top, villages, strips


def squares(x0, y0, x1, y1, step=100, size=80):
    """Crop squares 10 m away from every 100 m line (none touches the sliver or the gap near x = 1000)."""
    return [B(x + 10, y + 10, x + 10 + size, y + 10 + size)
            for x in np.arange(x0, x1, step) for y in np.arange(y0, y1, step)]


def direct(layer, field, crops):
    """Crop area (acres) per name of one boundary file, by a plain overlay (shapely only)."""
    _, _, wkb, data = pyogrio.raw.read(str(layer))
    out = {}
    for name, g in zip(data[0], shapely.from_wkb(wkb)):
        out[name] = out.get(name, 0.0) + float(shapely.area(shapely.intersection(crops, g)).sum()) / ACRE
    return out


def by_level(values, date, j):
    out = {}
    for k, v in values.items():
        if k != hs.OUTSIDE_KEY and date in v:
            out[k[j]] = out.get(k[j], 0.0) + sum(v[date].values())
    return out


def test_crossing_levels_every_name_exact_totals_sliver_merged(tmp_path):
    top, villages, strips = grid(tmp_path / "lv")
    crops = squares(0, 0, 2000, 2000)
    rp = report(tmp_path / "r_2026-01-10.gpkg", crops, harvest_classes(crops, step_rule(700)))
    res, txt, out = run(tmp_path, [strips, top, villages], LV, rp, "2026-01-10", "s.xlsx")
    flat = " ".join(txt.split())
    assert ("boundary: 3 strip units lie in two or more village units: they are cut along the village boundary, "
            "so the table has one row per strip and village piece (6 rows) and every name appears.") in flat
    assert "boundary: thin edge slivers where the boundary files do not match exactly (4 pieces" in flat
    assert "outside the boundary" not in flat
    assert res["check_ok"] and res["rows"] == 6
    _, values = hidden(out)
    keys = [k for k in values if k != hs.OUTSIDE_KEY]
    assert {k[1] for k in keys} == set(VILLAGES)
    assert {k[2] for k in keys} == {"Strip West", "Strip Mid", "Strip East"}
    assert {k[0] for k in keys} == {"Riverside"}
    arr = np.array(crops, dtype=object)
    for j, (layer, field) in ((1, (villages, "village")), (2, (strips, "strip"))):
        ref = direct(layer, field, arr)
        got = by_level(values, "2026-01-10", j)
        assert got == pytest.approx(ref, abs=1e-6)
    assert sum(by_level(values, "2026-01-10", 0).values()) == pytest.approx(res["file_total"], abs=1e-6)
    # the joined layer: one feature per piece, the slivers are inside the pieces next to them
    _, _, wkb, data = pyogrio.raw.read(str(hs.joined_path(out)))
    assert len(wkb) == 6 and None not in set(data[1]) | set(data[2])
    area = {(v, s): a for v, s, a in zip(data[1], data[2], shapely.area(shapely.from_wkb(wkb)))}
    assert area[("Pine", "Strip East")] == pytest.approx(999.4 * 1000 + 0.2 * 1000)    # + the gap sliver
    assert sum(area.values()) == pytest.approx(2000 * 2000)
    # the pivot sheet: village totals = the sum of their pieces
    h, rows, _ = stats_table(out)
    assert sum(1 for r in rows if r[0] == "Riverside") == 6


def test_land_inside_the_top_level_but_in_no_smaller_unit_is_not_outside(tmp_path):
    top, villages, strips = grid(tmp_path / "lv", top_y=2300)            # the top unit is 300 m taller
    crops = squares(0, 0, 2000, 2300) + [B(2100, 0, 2180, 80)]          # + one square outside everything
    rp = report(tmp_path / "r_2026-01-10.gpkg", crops, harvest_classes(crops, step_rule(700)))
    res, txt, out = run(tmp_path, [top, villages, strips], LV, rp, "2026-01-10", "s.xlsx")
    flat = " ".join(txt.split())
    assert ("1 piece of land inside the boundary lie in no strip unit (13.04 % of the area): each is a row of its "
            "own, named by the levels that hold it ('(no value)' for the others)") in flat
    _, values = hidden(out)
    d = "2026-01-10"
    band = (None, None)
    key = [k for k in values if k != hs.OUTSIDE_KEY and k[1:] == band]
    assert key == [("Riverside", None, None)]
    assert sum(values[key[0]][d].values()) == pytest.approx(20 * 3 * 80 * 80 / ACRE)
    assert sum(values[hs.OUTSIDE_KEY][d].values()) == pytest.approx(80 * 80 / ACRE)     # only the far square
    inside_top = sum(sum(v[d].values()) for k, v in values.items() if k != hs.OUTSIDE_KEY and k[0] == "Riverside")
    assert inside_top == pytest.approx(len(crops[:-1]) * 80 * 80 / ACRE)
    h, rows, _ = stats_table(out)
    assert ("Riverside", hs.NO_VALUE, hs.NO_VALUE) in [r[:3] for r in rows]
    assert res["check_ok"]


def test_nested_levels_with_an_edge_sliver_unchanged(tmp_path):
    """Levels that nest (a unit reaches 2 m into the next zone) give exactly the result of the plain
    join: the joined layer holds the smallest units unchanged, one name per unit."""
    d = tmp_path / "lv"
    d.mkdir()
    big = write(d / "zones.shp", [B(0, 0, 1000, 2000), B(1000, 0, 2000, 2000)], {"zone": ["West", "East"]})
    small = write(d / "units.shp", [B(0, 0, 1002, 1000), B(1002, 0, 2000, 1000), B(0, 1000, 1000, 2000),
                                    B(1000, 1000, 2000, 2000)], {"unit": ["U1", "U2", "U3", "U4"]})
    crops = squares(0, 0, 2000, 2000)
    rp = report(tmp_path / "r_2026-01-10.gpkg", crops, harvest_classes(crops, step_rule(700)))
    res, txt, out = run(tmp_path, [small, big], [], rp, "2026-01-10", "s.xlsx")
    flat = " ".join(txt.split())
    assert ("boundary: 1 unit unit of 4 reach into a second zone unit only with thin edge slivers; each takes the "
            "name of the zone unit that holds it.") in flat
    _, _, wkb, data = pyogrio.raw.read(str(hs.joined_path(out)))
    assert list(wkb) == list(pyogrio.raw.read(str(small))[2])            # not one vertex changed
    assert list(data[0]) == ["West", "East", "West", "East"] and list(data[1]) == ["U1", "U2", "U3", "U4"]
    # the same table as the boundary given the old way: one layer with both level fields
    one = write(tmp_path / "one.gpkg", [B(0, 0, 1002, 1000), B(1002, 0, 2000, 1000), B(0, 1000, 1000, 2000),
                                        B(1000, 1000, 2000, 2000)],
                {"zone": ["West", "East", "West", "East"], "unit": ["U1", "U2", "U3", "U4"]})
    _, _, ref = run(tmp_path, one, ["zone", "unit"], rp, "2026-01-10", "ref.xlsx")
    assert stats_table(out)[1] == stats_table(ref)[1]
    assert hidden(out)[1] == hidden(ref)[1]


def test_crossing_levels_next_report_from_the_joined_layer_or_the_files(tmp_path):
    top, villages, strips = grid(tmp_path / "lv")
    crops = squares(0, 0, 2000, 2000)
    r1 = report(tmp_path / "r_2026-01-10.gpkg", crops, harvest_classes(crops, step_rule(700)))
    r2 = report(tmp_path / "r_2026-01-20.gpkg", crops, harvest_classes(crops, step_rule(1500)))
    res1, _, out1 = run(tmp_path, [top, villages, strips], LV, r1, "2026-01-10", "s1.xlsx")
    joined = hs.joined_path(out1)
    _, vals1 = hidden(out1)
    # the next report with the joined layer (what the short question mode does) and with the files again
    meta1, _ = hidden(out1)
    fields = [x["field"] for x in meta1["levels"]]
    res2, txt2, out2 = run(tmp_path, joined, fields, r2, "2026-01-20", "s2.xlsx", previous=out1)
    res3, txt3, out3 = run(tmp_path, [top, villages, strips], LV, r2, "2026-01-20", "s3.xlsx", previous=out1)
    for res, txt, out in ((res2, txt2, out2), (res3, txt3, out3)):
        assert res["check_ok"] and not res["warnings"], res["warnings"]
        _, vals = hidden(out)
        assert set(vals) == set(vals1)                                   # the same rows (name combinations)
        assert sum(vals[k]["2026-01-20"].get("82", 0.0) for k in vals) == pytest.approx(
            sum(g.area for g, c in zip(crops, harvest_classes(crops, step_rule(1500))) if c == 82) / ACRE)
    assert stats_table(out2)[1] == stats_table(out3)[1]


def test_crossing_levels_pieces_without_crop_kept_or_dropped(tmp_path):
    top, villages, strips = grid(tmp_path / "lv")
    crops = squares(0, 1000, 2000, 2000) + squares(0, 0, 1000, 1000)    # nothing in the village Ash
    rp = report(tmp_path / "r_2026-01-10.gpkg", crops, harvest_classes(crops, step_rule(700)))
    res, _, out = run(tmp_path, [top, villages, strips], LV, rp, "2026-01-10", "keep.xlsx", empty_units="keep")
    rows = stats_table(out)[1]
    assert res["rows"] == 6 and res["no_crop"] == 1
    assert ("Riverside", "Ash", "Strip East") in [r[:3] for r in rows]
    res, _, out = run(tmp_path, [top, villages, strips], LV, rp, "2026-01-10", "drop.xlsx", empty_units="drop")
    assert res["rows"] == 5 and "Ash" not in [r[1] for r in stats_table(out)[1]]


def test_nested_levels_with_a_wider_top_level_unchanged(tmp_path):
    """A top level drawn a little wider than the units (2 m all round, as a separately drawn area often is) leaves
    only thin land outside the units: the levels still nest and the result is the plain join, unchanged."""
    d = tmp_path / "lv"
    d.mkdir()
    units = [B(0, 0, 1000, 1000), B(1000, 0, 2000, 1000), B(0, 1000, 1000, 2000), B(1000, 1000, 2000, 2000)]
    top = write(d / "area.shp", [B(-2, -2, 2002, 2002)], {"area": ["Riverside"]})
    small = write(d / "units.shp", units, {"unit": ["U1", "U2", "U3", "U4"]})
    crops = squares(0, 0, 2000, 2000) + [B(-1.5, 500, 0.5, 520)]          # a little crop in the 2 m margin too
    rp = report(tmp_path / "r_2026-01-10.gpkg", crops, harvest_classes(crops, step_rule(700)))
    res, txt, out = run(tmp_path, [small, top], [], rp, "2026-01-10", "s.xlsx")
    assert "boundary: every unit lies inside one bigger unit." in txt and "slivers" not in txt
    _, _, wkb, data = pyogrio.raw.read(str(hs.joined_path(out)))
    assert list(wkb) == list(pyogrio.raw.read(str(small))[2])            # the units, not one vertex changed
    one = write(tmp_path / "one.gpkg", units, {"area": ["Riverside"] * 4, "unit": ["U1", "U2", "U3", "U4"]})
    _, _, ref = run(tmp_path, one, ["area", "unit"], rp, "2026-01-10", "ref.xlsx")
    assert stats_table(out)[1] == stats_table(ref)[1]
    assert hidden(out)[1] == hidden(ref)[1]


def test_dashboard_counts_units_not_pieces(tmp_path):
    top, villages, strips = grid(tmp_path / "lv")
    crops = squares(0, 0, 2000, 2000)
    rp = report(tmp_path / "r_2026-01-10.gpkg", crops, harvest_classes(crops, step_rule(700)))
    _, _, out = run(tmp_path, [top, villages, strips], LV, rp, "2026-01-10", "s.xlsx")
    import openpyxl
    text = " ".join(str(c) for r in openpyxl.load_workbook(out, data_only=True)["Dashboard"].iter_rows(values_only=True)
                    for c in r if c)
    assert "Of the 3 strip units with crop" in text                    # 3 strips, not 6 pieces
