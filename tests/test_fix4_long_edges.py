"""Tool 3: a boundary in degrees with long straight edges. The crop beside such an edge belongs to the unit on its side of the line as
it is drawn in the file; layers without such edges and layers in metres are not touched. Synthetic data only."""
import numpy as np
import pyproj
import pytest
import shapely

import harvest_stats_excel as hs
import preprocess_classified as pc
from test_harvest_stats_excel import ACRE, B, CRS, UNIT_BOXES, hidden, quiet, run, write
from test_stats_report_date import D1, lines

DEG = "EPSG:4326"
X, Y = 3.05, 20.0                                         # (degrees; zone 31)


def to_metres(g):
    tr = pyproj.Transformer.from_crs(DEG, CRS, always_xy=True)
    return shapely.transform(g, lambda c: np.column_stack(tr.transform(c[:, 0], c[:, 1])))


def two_units(width, high=0.03):
    """Two units, one above the other; the common edge has no corner in between."""
    return [shapely.box(X, Y - high, X + width, Y), shapely.box(X, Y, X + width, Y + high)]


@pytest.mark.parametrize("width", [0.05, 0.2])
@pytest.mark.parametrize("files", [1, 2])
def test_crop_beside_a_long_edge(tmp_path, width, files):
    units = two_units(width)
    crops = [shapely.box(x, Y - 0.001, x + 0.0016, Y + 0.001) for x in np.arange(X + 0.0002, X + width - 0.002, 0.002)]
    if files == 1:
        bp, levels = write(tmp_path / "b.gpkg", units, {"unit": ["S", "N"]}, crs=DEG), ["unit"]
        r = write(tmp_path / "r.gpkg", crops, {"predicted": [81, 82] * (len(crops) // 2) + [81] * (len(crops) % 2)}, crs=DEG)
        _, txt, o = run(tmp_path, bp, levels, r, D1, "o.xlsx")
        assert txt.splitlines()[-1] == "RESULT: OK", txt
        got = {k[0]: sum(v[D1].values()) for k, v in hidden(o)[1].items()}
    else:                                                  # the same rule where the boundary comes as several files
        src = {"wkb": shapely.to_wkb(np.array(units, dtype=object)), "crs": DEG, "n": 2}
        parts, row = hs._project_clean(src, pyproj.CRS(CRS), 1)
        got = {"SN"[i]: shapely.area(shapely.intersection(to_metres(np.array(crops)), parts[row == i][0])).sum() / ACRE for i in (0, 1)}
    for name, u in zip("SN", units):
        true = sum(to_metres(shapely.segmentize(shapely.intersection(c, u), 1e-4)).area for c in crops) / ACRE
        assert got[name] == pytest.approx(true, abs=0.002), (name, got, true)


def test_neighbours_get_the_same_points():
    """Edges drawn in both directions, in polygons with holes and in several parts: no gap, no overlap, no other shape."""
    rng = np.random.default_rng(3)
    xs, ys = X + np.cumsum(rng.uniform(0.004, 0.05, 6)), Y + np.cumsum(rng.uniform(0.004, 0.05, 6))
    p = np.array([[(x + rng.uniform(-0.0015, 0.0015), y + rng.uniform(-0.0015, 0.0015)) for y in ys] for x in xs])
    cells = [shapely.Polygon([p[i, j], p[i + 1, j], p[i + 1, j + 1], p[i, j + 1]]) for i in range(5) for j in range(5)]
    cells = [shapely.reverse(c) if k % 2 else c for k, c in enumerate(cells)]
    inner = cells[12]
    ring = shapely.Polygon(shapely.union_all(cells).exterior, [inner.exterior])
    two = shapely.MultiPolygon([cells[0], cells[24]])
    geoms = np.array(cells + [ring, two], dtype=object)
    before = shapely.to_wkb(geoms)
    out = hs.drawn_edges(geoms, DEG)
    assert (shapely.to_wkb(geoms) == before).all() and shapely.get_type_id(out).tolist() == [3] * 26 + [6]
    assert np.allclose(shapely.area(out), shapely.area(geoms), rtol=1e-9, atol=0) and shapely.is_valid(out).all()
    corners = [set(map(tuple, shapely.get_coordinates(g).tolist())) for g in out]
    assert all(set(map(tuple, shapely.get_coordinates(a).tolist())) <= c for a, c in zip(geoms, corners))
    assert corners[12] <= corners[25] and corners[26] == corners[0] | corners[24]
    m = to_metres(out)
    a, b = STR_pairs(m[:25])
    assert len(a) and shapely.area(shapely.intersection(m[a], m[b])).max() < 1e-6
    whole = shapely.union_all(m[:25])
    assert abs(shapely.area(m[:25]).sum() - whole.area) < 1e-4 and len(whole.interiors) == 0
    # no piece is longer than 250 m, and every point lies on the drawn line
    xy, at = shapely.get_coordinates(shapely.get_exterior_ring(m[:25]), return_index=True)
    step = np.hypot(*np.diff(xy, axis=0).T)[at[1:] == at[:-1]]
    assert 200 < step.max() < 251.5
    assert shapely.distance(shapely.points(shapely.get_coordinates(out[3])), geoms[3].exterior).max() < 1e-13


def test_both_directions_of_an_edge_give_the_very_same_numbers():
    c = np.random.default_rng(1).uniform(-0.3, 0.3, (40, 3, 2))                       # (near 0 / 0 the last digits differ most)
    g = shapely.polygons(c)
    for a, b in zip(hs.drawn_edges(g, DEG), hs.drawn_edges(shapely.reverse(g), DEG)):
        a, b = (sorted(map(tuple, shapely.get_coordinates(x)[1:].tolist())) for x in (a, b))
        assert a == b and len(a) > 50


def STR_pairs(g):
    a, b = shapely.STRtree(g).query(g, predicate="intersects")
    return a[a < b], b[a < b]


def test_layers_without_long_edges_are_not_touched():
    short = np.array([shapely.box(X + i * 0.002, Y, X + i * 0.002 + 0.002, Y + 0.002) for i in range(5)] + [None, shapely.Polygon()], dtype=object)
    assert hs.drawn_edges(short, DEG) is short
    metres = np.array([B(0, 0, 90000, 50000)], dtype=object)
    assert hs.drawn_edges(metres, CRS) is metres
    mixed = np.append(short, two_units(0.05)[0])
    out = hs.drawn_edges(mixed, DEG)
    assert (shapely.to_wkb(out[:5]) == shapely.to_wkb(short[:5])).all() and shapely.get_num_coordinates(out[-1]) > 40


def test_a_boundary_in_metres_counts_as_before(tmp_path, monkeypatch):
    bp = write(tmp_path / "b.gpkg", UNIT_BOXES, {"unit": list("abcd")})
    r = write(tmp_path / "r.gpkg", [B(100, 100, 1900, 1900)], {"predicted": [81]})
    _, _, a = run(tmp_path, bp, ["unit"], r, D1, "a.xlsx")
    monkeypatch.setattr(hs, "drawn_edges", lambda g, crs: g)
    _, _, b = run(tmp_path, bp, ["unit"], r, D1, "b.xlsx")
    assert hidden(a)[1] == hidden(b)[1]


def test_exchanged_degrees_are_called_so(tmp_path, monkeypatch):
    """When a layer cannot be put right, the stop gives the real reason."""
    p = write(tmp_path / "r.gpkg", [shapely.box(16.0, 101.0, 16.1, 101.1)], {"predicted": [81]}, crs=DEG)
    with pytest.raises(pc.UserError, match="latitude and longitude are exchanged") as e:
        quiet(hs.read_polygons, p, ["predicted"], pyproj.CRS(CRS), "report")
    assert "metres" not in str(e.value) and not lines(str(e.value), "FIXED")
    p = write(tmp_path / "m.gpkg", [B(0, 0, 100, 100)], {"predicted": [81]}, crs=DEG)
    with pytest.raises(pc.UserError, match="they look like metres"):
        quiet(hs.read_polygons, p, ["predicted"], pyproj.CRS(CRS), "report")
