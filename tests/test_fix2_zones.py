"""The raster and L1 name two UTM zones and only one of the labels can be true: L1 is trusted, never moved, and one WARNING
names both zones (synthetic coordinates only). Run: python -m pytest -q tests/test_fix2_zones.py"""
import sys
from pathlib import Path

import numpy as np
import pyproj
import pytest
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_fixed_inputs import save  # noqa: E402
from test_postprocess_remaining import B, quiet, write  # noqa: E402
from test_raster_checks import (N, PX, X0, Y0, box, cli, good, layer, lines, pc, ppr, raster, shapes_of)  # noqa: E402, F401
from test_units_geometry_formats import piped  # noqa: E402

FIELDS = [box(5, 5, 100, 195), box(100, 5, 195, 195)]
GP = {"driver": "GPKG"}
BOUNDS = (X0, Y0 - N * PX, X0 + N * PX, Y0)


def one_warning(txt, *words):
    w = lines(txt, "WARNING")
    assert len(w) == 1 and all(x in w[0] for x in words) and "on a map" in w[0], txt
    assert not lines(txt, "FIXED") and not lines(txt, "ERROR") and txt.strip().endswith("RESULT: OK WITH WARNINGS: read the 1 WARNING line above"), txt


@pytest.mark.parametrize("wrong", ["EPSG:32632", "EPSG:32630", "EPSG:32731", "EPSG:32635"])
def test_wrong_zone_of_the_raster(good, wrong):  # noqa: F811
    """The zone beside it, the other half of the earth, and one far away: the result is the one of the right label."""
    d, a, l1, want = good
    before = l1.read_bytes()
    code, txt = cli(raster(d / "z.tif", a, crs=wrong), l1, d / "o.gpkg")
    assert code == 0 and shapes_of(d / "o.gpkg") == want and l1.read_bytes() == before
    one_warning(txt, f"({wrong})", "(EPSG:32631)", "L1 is trusted")


def test_wrong_zone_of_l1_also_trusts_l1(good):  # noqa: F811
    """Nothing says that L1 is the wrong one: the result lies where L1 says, and the line tells to look."""
    d, a, _, want = good
    for k, geoms in enumerate((FIELDS, FIELDS + [shapely.transform(box(0, 0, 9, 9), lambda c: c + [-5e5, 3e6])])):
        l1 = layer(d / f"l32_{k}.gpkg", geoms, "EPSG:32632")
        code, txt = cli(d / "good.tif", l1, d / f"o{k}.gpkg", "--utm", "32N")
        assert code == 0 and "says WGS 84 / UTM zone 31N (EPSG:32631) and the L1" in txt and not lines(txt, "FIXED"), txt
        got = shapely.from_wkb([g for g, _ in shapes_of(d / f"o{k}.gpkg")])
        x0, _, x1, _ = shapely.total_bounds(got)
        assert 8.9 < x0 < x1 < 9.1                                                    # zone 32, not 3 degrees (zone 31)
        assert abs(sum(v for _, v in shapes_of(d / f"o{k}.gpkg")) - sum(v for _, v in want)) < 0.01
        if k == 0:
            one_warning(txt, "zone 31N", "zone 32N")


def test_area_zone_without_the_flag_is_the_one_of_l1(good, monkeypatch):  # noqa: F811
    d, a, l1, want = good
    from test_units_geometry_formats import exits
    code, txt = exits(pc.main, ["--raster", str(raster(d / "z.tif", a, crs="EPSG:32632")), "--l1", str(l1), "--out",
                                str(d / "o.gpkg"), "--workers", "2", "--max-memory-gb", "1"])
    assert code == 0 and "Projection      : WGS 84 / UTM zone 31N (EPSG:32631)" in txt and shapes_of(d / "o.gpkg") == want


def test_l1_as_shapefile_and_in_degrees(good):  # noqa: F811
    d, a, _, want = good
    r = raster(d / "z.tif", a, crs="EPSG:32632")
    code, txt = cli(r, save(d / "l.shp", FIELDS, "EPSG:32631"), d / "s.gpkg")
    assert code == 0 and shapes_of(d / "s.gpkg") == want
    one_warning(txt, "zone 31N", "zone 32N")
    deg = pc.project_geoms(np.array(FIELDS, dtype=object), "EPSG:32631", "EPSG:4326")
    code, txt = cli(r, save(d / "l.geojson", deg, "EPSG:4326", driver="GeoJSON"), d / "g.gpkg")
    assert code == 0 and abs(sum(v for _, v in shapes_of(d / "g.gpkg")) - sum(v for _, v in want)) < 0.01
    one_warning(txt, "says WGS 84 / UTM zone 32N", "only as UTM zone 31N")


def test_two_zones_that_really_meet_need_no_line(good):  # noqa: F811
    d, a, l1, want = good
    real = pc.project_geoms(np.array(FIELDS, dtype=object), "EPSG:32631", "EPSG:32632")
    code, txt = cli(d / "good.tif", layer(d / "ok.gpkg", real, "EPSG:32632"), d / "ok_out.gpkg")
    assert code == 0 and txt.strip().endswith("RESULT: OK") and not lines(txt, "WARNING") + lines(txt, "FIXED")
    assert abs(sum(v for _, v in shapes_of(d / "ok_out.gpkg")) - sum(v for _, v in want)) < 0.05


def test_another_area_still_stops(good):  # noqa: F811
    d, a, l1, _ = good
    for k, (geoms, crs, text) in enumerate((([box(5000, 5, 5100, 195)], "EPSG:32632", "do not cover the same place"),
                                            ([box(5000, 5, 5100, 195)], "EPSG:32631", "do not cover the same place"))):
        code, txt = cli(d / "good.tif", layer(d / f"e{k}.gpkg", geoms, crs), d / "p.gpkg")
        assert code == 2 and text in txt.strip().splitlines()[-1] and not lines(txt, "FIXED") and not (d / "p.gpkg").exists(), txt
        assert "Traceback" not in txt
    # its numbers meet L1 in the zone of L1 and not at all in its own: read there, and the WARNING says how little it is
    code, txt = cli(d / "good.tif", layer(d / "e9.gpkg", [box(-3000, 190, 5000, 9000)], "EPSG:32632"), d / "p.gpkg")
    w = lines(txt, "WARNING")[0]
    assert "zone 31N" in w and "zone 32N" in w and "L1 is trusted" in w and "% of them meet" in w and "Traceback" not in txt


def test_raster_that_covers_a_part_of_l1(good):  # noqa: F811
    """Half of L1 under the raster is enough to see that the numbers fit; the land outside is said as always."""
    d, a, _, _ = good
    l1 = layer(d / "wide.gpkg", FIELDS + [box(5, 205, 195, 700)])
    code, txt = cli(raster(d / "z.tif", a, crs="EPSG:32632"), l1, d / "o.gpkg")
    w = lines(txt, "WARNING")
    assert code == 0 and len(w) == 2 and "L1 is trusted" in w[0] and "outside the raster" in w[1]


def test_shared_check_never_moves_l1(good):  # noqa: F811
    """settle_crs called directly with the wrong raster: L1 keeps its zone and the caller gets the one for the raster."""
    d, _, l1, _ = good
    for wrong in ("EPSG:32632", "EPSG:32630"):
        moved, txt = quiet(pc.settle_crs, [(l1, "L1")], [("raster", wrong, BOUNDS)])
        assert pyproj.CRS(moved["raster"]).to_epsg() == 32631 and pyproj.CRS(pc.vector_crs(l1)).to_epsg() == 32631
        assert len(lines(txt, "WARNING")) == 1 and not lines(txt, "FIXED") and pc.fixed_crs(l1) is None
    assert quiet(pc.settle_crs, [(l1, "L1")], [("raster", "EPSG:32631", BOUNDS)]) == ({}, "")


def test_questions_use_the_zone_of_l1(good, monkeypatch):  # noqa: F811
    d, a, l1, want = good
    r = raster(d / "z.tif", a, crs="EPSG:32632")
    (_, txt) = piped(pc.main, ["n", str(r), str(l1)] + [""] * 14, ["--ask", "--workers", "2", "--max-memory-gb", "1"])
    assert txt.count("L1 is trusted") == 1 and "UTM 31N" in txt, txt
    made = [q for q in d.glob("*.gpkg") if q.name not in ("l1.gpkg", "good_out.gpkg")] or [d / "good_out.gpkg"]
    assert shapes_of(made[0]) == want, txt


def test_one_other_layer_in_tool_2_names_both_zones(tmp_path):
    l1, f = write(tmp_path / "l1.gpkg", [B(0, 0, 200, 200)]), save(tmp_path / "f.gpkg", [B(0, 0, 200, 100)], crs="EPSG:32632", **GP)
    _, txt = quiet(ppr.run, f, l1, tmp_path / "o.gpkg", utm="31N", workers=2, max_memory_gb=2)
    w = [x for x in lines(txt, "WARNING") if "zone" in x]
    assert len(w) == 1 and "says UTM zone 32N" in w[0] and "read in 31N" in w[0] and "only the L1 says" in w[0] and "map" in w[0]


@pytest.mark.parametrize("inside, moved", [(100, True), (92, True), (80, True), (0, False)])
def test_zone_needs_nearly_the_whole_layer(tmp_path, inside, moved):
    """The zone of the others is taken when the layer lies on them there and not at all in its own; less than 90 % is said."""
    l1 = write(tmp_path / "l1.gpkg", [B(0, 0, 200, 200)])
    f = save(tmp_path / "f.gpkg", [B(0, 0, 2 * inside, 100) if inside else B(3000, 0, 3200, 100), B(1000, 0, 1000 + 200 - 2 * inside + 1e-6, 100)][:1 if inside == 100 else 2],
             crs="EPSG:32632", **GP)
    pc.take_fixed()                                        # (a line is printed once per run)
    _, txt = quiet(pc.settle_crs, [(f, "FINAL"), (l1, "L1")])
    assert bool(lines(txt, "FIXED")) == moved == bool(pc.fixed_crs(f)), txt
    assert len(lines(txt, "WARNING")) == moved
    if not moved:
        assert txt == ""
        with pytest.raises(pc.UserError, match="do not cover the same place"):
            quiet(ppr.run, f, l1, tmp_path / "o.gpkg", utm="31N", workers=2, max_memory_gb=2)


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
