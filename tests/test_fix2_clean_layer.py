"""Tool 3 on a layer that is right as saved: a polygon that crosses itself only in the projection for the areas is no fault
of the input. Synthetic data only."""
import numpy as np
import pyogrio
import pyogrio.raw
import pytest
import shapely

import harvest_stats_excel as hs
import preprocess_classified as pc
from test_cloud_and_checks import cli as cli2
from test_harvest_stats_excel import ACRE, CRS, hidden, run
from test_stats_report_date import D1, D2, formulas_hold, lines

LV = ["region", "block"]
Y = 5_000_000.0                                      # far enough north that a line in degrees bends by some centimetres


def box(a, b, c, d):
    return shapely.box(500000 + a, Y + b, 500000 + c, Y + d)


def degrees(geoms):
    return pc.project_geoms(np.array(geoms, dtype=object), CRS, "EPSG:4326", 1)


def notched(x0=5, x1=1995, y0=5, y1=95, gap=0.01):
    """A strip in degrees with a cut that ends `gap` metres above its long lower edge: right in degrees; in metres the
    edge is straight and the end of the cut lies below it."""
    a, b, c, d = shapely.get_coordinates(degrees([box(x0, y0, x1, y1)]))[[3, 2, 1, 0]]      # lower left ... lower right
    low = min(a[1], d[1])
    m = (a[0] + d[0]) / 2
    top = max(b[1], c[1])
    g = shapely.Polygon([(a[0], low), (d[0], low), (d[0], top), (m + 1e-4, top), (m, low + gap / 111_130), (m - 1e-4, top), (a[0], top)])
    assert shapely.is_valid(g) and not shapely.is_valid(pc.project_geoms(np.array([g], dtype=object), 4326, CRS)[0])
    return g


def save(path, geoms, fields, crs="EPSG:4326"):
    pyogrio.raw.write(str(path), geometry=shapely.to_wkb(np.array(geoms, dtype=object)), geometry_type="Polygon", crs=crs,
                      field_data=[np.array(v) if isinstance(v[0], int) else np.array(v, dtype=object) for v in fields.values()],
                      fields=list(fields))
    return path


@pytest.fixture
def land(tmp_path):
    units = [box(0, 0, 2000, 1000), box(0, 1000, 2000, 2000)]
    bp = save(tmp_path / "b.gpkg", units, {"region": ["R", "R"], "block": ["low", "high"]}, CRS)
    rest = [box(x + 5, y + 5, x + 95, y + 95) for x in range(0, 2000, 100) for y in range(200, 2000, 100)]
    return bp, [notched()] + list(degrees(rest)), [82] + [82 if g.centroid.x < 500700 else 81 for g in rest]


def short():
    """The same with an edge too short for points in between (hs.EDGE_M)."""
    return notched(5, 165, gap=0.0001)


def acres(g):
    return shapely.make_valid(pc.project_geoms(np.array([g], dtype=object), 4326, CRS)[0]).area / ACRE


@pytest.mark.parametrize("parts", ["", "3"])
def test_a_polygon_that_only_the_projection_breaks_is_no_fault(tmp_path, land, parts, monkeypatch):
    bp, geoms, cls = land
    geoms = [short()] + geoms[1:]
    monkeypatch.setenv(hs.PARTS_ENV, parts)
    assert shapely.is_valid(np.array(geoms, dtype=object)).all()
    r = save(tmp_path / f"rep_{D1}.gpkg", geoms, {"predicted": cls})
    res, txt, out = run(tmp_path, bp, LV, r, D1, "o.xlsx")
    assert not lines(txt, "FIXED") and not lines(txt, "WARNING") and txt.splitlines()[-1] == "RESULT: OK", txt
    assert any("1 polygon is right in the file and crosses itself by a hair only in the projection" in x for x in lines(txt, "NOTE"))
    n = next(x for x in txt.splitlines() if x.startswith("  Crop polygons in the report"))
    assert n.split()[-1] == str(len(geoms)), n
    got = hidden(out)[1][("R", "low")][D1]["82"]
    want = acres(geoms[0]) + 7 * 8 * 8100 / ACRE
    assert abs(got - want) < 1e-4 and abs(res["file_total"] - want - (len(geoms) - 1 - 56) * 8100 / ACRE) < 1e-3
    formulas_hold(out)


def test_a_polygon_that_is_wrong_in_the_file_is_still_said(tmp_path, land):
    bp, geoms, cls = land
    a = shapely.get_coordinates(degrees([box(2105, 5, 2195, 95)]))
    bow = shapely.Polygon(a[[0, 2, 1, 3]])                                          # crosses itself as saved
    assert not shapely.is_valid(bow)
    r = save(tmp_path / f"rep_{D1}.gpkg", geoms + [bow], {"predicted": cls + [81]})
    _, txt, _ = run(tmp_path, bp, LV, r, D1, "o.xlsx")
    f = lines(txt, "FIXED")
    assert len(f) == 1 and "report: shapes with problems -> 1 invalid polygon repaired" in f[0] and "multi-part" not in f[0], txt
    assert "RESULT: OK (1 problem fixed)" in txt or "WARNING" in txt.splitlines()[-1]


def test_the_same_for_the_boundary_and_the_field_survey(tmp_path, land):
    bp, long, cls = land
    for geoms, breaks in ((long, False), ([short()] + long[1:], True)):       # (long edges get points in between in all: nothing breaks)
        same_for_all(tmp_path, geoms, cls, breaks)


def same_for_all(tmp_path, geoms, cls, breaks):
    r = save(tmp_path / f"rep_{D1}.gpkg", geoms, {"predicted": cls})
    f = save(tmp_path / "fields.gpkg", geoms[:40], {"field_id": [f"F{i}" for i in range(40)]})
    b = save(tmp_path / "b2.gpkg", [geoms[0], *degrees([box(0, 100, 2000, 2000)])], {"region": ["R", "R"], "block": ["low", "high"]})
    res, txt, _ = run(tmp_path, b, LV, r, D1, "o.xlsx", fields=f)
    assert not lines(txt, "FIXED") and not lines(txt, "WARNING") and txt.splitlines()[-1] == "RESULT: OK", txt
    for what in ("boundary", "field survey", "report"):
        assert any(x.startswith(f"NOTE: {what}: 1 polygon is right in the file") for x in lines(txt, "NOTE")) == breaks, what
    assert res["fields"]["check_ok"]


def test_the_layer_that_tool_2_writes(tmp_path, land):
    """Tool 2, then Tool 3 on its result, twice (the second report with the first as the previous one)."""
    bp, geoms, _ = land
    l1, prev, before = save(tmp_path / "l1.gpkg", geoms, {"id": list(range(len(geoms)))}), None, []
    for day, limit in ((D1, 500700), (D2, 501200)):
        mid = [pc.project_geoms(np.array([g], dtype=object), 4326, CRS)[0].centroid.x for g in geoms]
        left = [g for g, x in zip(geoms, mid) if x >= limit]
        final = save(tmp_path / f"left_{day}.gpkg", left, {"predicted": [81] * len(left)})
        out = tmp_path / f"final_{day}.gpkg"
        code, txt = cli2(["--final", final, "--l1", l1, "--out", out, "--utm", "31N", *before])
        assert code == 0, txt
        before = ["--previous", out]
        res, txt, prev = run(tmp_path, bp, LV, out, day, f"s_{day}.xlsx", prev)
        assert not lines(txt, "FIXED") and not lines(txt, "WARNING") and txt.splitlines()[-1] == "RESULT: OK", txt
        rows = pyogrio.read_info(str(out))["features"]
        assert f"{rows:,}" == next(x for x in txt.splitlines() if x.startswith("  Crop polygons in the report")).split()[-1]
