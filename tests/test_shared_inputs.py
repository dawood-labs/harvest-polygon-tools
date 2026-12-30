"""The input reader and doctor that all tools share: a bad input is fixed, named or refused (synthetic data only, on
neutral open-sea coordinates). Run: python -m pytest -q tests/test_shared_inputs.py"""
import os
import re
import sys
from pathlib import Path

import numpy as np
import pyogrio.raw
import pyproj
import pytest
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402
import preprocess_classified as pc  # noqa: E402
from test_cloud_and_checks import cli, run, warnings_of  # noqa: E402
from test_fixed_inputs import clean, fixes, result, same, save, zipped  # noqa: E402,F401,F811
from test_postprocess_remaining import CRS, B, quiet, read_out, write  # noqa: E402
from test_units_geometry_formats import L1_BOXES, exits, small_raster  # noqa: E402

DEG = "EPSG:4326"
GP = dict(driver="GPKG")


def degrees(geoms, crs=CRS):
    return pc.project_geoms(np.array(geoms, dtype=object), crs, DEG)


def swapped(geoms):
    return [shapely.transform(g, lambda c: c[:, ::-1]) for g in geoms]


# ---------------------------------------------------------------- Tool 1 with flags reads its L1 like the others
@pytest.fixture
def tool1(tmp_path):
    r, l1 = small_raster(tmp_path, "l1.shp", driver="ESRI Shapefile")
    base = ["--raster", str(r), "--workers", "2", "--max-memory-gb", "1"]

    def go(l1, out, *more):
        code, txt = exits(pc.main, base + ["--l1", str(l1), "--out", str(tmp_path / out), *map(str, more)])
        return code, txt, (read_out(tmp_path / out, DEG) if code == 0 else None)
    code, txt, want = go(l1, "clean.gpkg")
    assert code == 0 and not fixes(txt)

    def like_clean(l1, out, text, *more):
        code, txt, got = go(l1, out, *more)
        assert code == 0 and len(fixes(txt)) == 1 and text in fixes(txt)[0], txt
        assert len(got[0]) == len(want[0]) and shapely.equals_exact(got[0], want[0], 0).all()
        return txt
    return tmp_path, l1, go, like_clean


def test_zip_in_tool1(tool1):
    d, l1, go, like_clean = tool1
    z = zipped(d, "l1.zip", sorted(d.glob("l1.*")))
    before = sorted(p.name for p in d.iterdir())
    like_clean(z, "z.gpkg", "is a zip file")
    new = {p.name for p in d.iterdir()} - set(before)
    assert new <= {"z.gpkg", "z_work"}                                        # nothing is unpacked beside the zip
    code, txt = exits(pc.main, ["--raster", str(d / "r.tif"), "--l1", str(z), "--out", str(d / "zc.gpkg"), "--clean"])
    assert code == 0 and not (d / "zc_work").exists()                         # --clean takes the unpacked copy along


def test_side_file_and_missing_ending_in_tool1(tool1):
    d, l1, go, like_clean = tool1
    like_clean(l1.with_suffix(".dbf"), "a.gpkg", "is only a side file")
    like_clean(l1.with_suffix(""), "b.gpkg", "without its file ending")
    code, txt, _ = go(d / "nothing", "c.gpkg")
    assert code == 2 and "file not found" in txt


def test_missing_crs_in_tool1(tool1):
    d, l1, go, like_clean = tool1
    txt = like_clean(save(d / "deg.shp", L1_BOXES, crs=None), "a.gpkg", "no coordinate system (.prj missing)")
    assert "EPSG:4326" in txt
    utm = save(d / "utm.shp", pc.project_geoms(np.array(L1_BOXES), DEG, "EPSG:32631"), crs=DEG)     # metres called degrees
    code, txt, _ = go(utm, "b.gpkg")
    assert code == 0 and "taken as WGS 84 / UTM zone 31N" in txt          # the one UTM zone that puts it on the raster
    far = save(d / "far.shp", shapely.transform(pc.project_geoms(np.array(L1_BOXES), DEG, "EPSG:32631"), lambda c: c + [0, 900000]), crs=DEG)
    code, txt, _ = go(far, "c.gpkg")
    assert code == 2                                # in no zone does it lie on the raster: no guess


# ---------------------------------------------------------------- files that are not complete
def test_missing_side_files(clean):          # noqa: F811
    d, inp, _ = clean
    ro = d / "ro"
    ro.mkdir()
    p = save(ro / "f.shp", [B(0, 0, 200, 100)])
    p.with_suffix(".shx").unlink()
    os.chmod(ro, 0o555)                                          # a read-only input folder is no reason to stop
    try:
        same(clean, "has no .shx file", final=p, out="a.gpkg")
        assert sorted(x.suffix for x in ro.iterdir()) == [".cpg", ".dbf", ".prj"] + [".shp"]
    finally:
        os.chmod(ro, 0o755)
    l1 = save(d / "l1n.shp", [B(0, 0, 200, 200)])
    l1.with_suffix(".dbf").unlink()
    same(clean, "has no .dbf file", l1=l1, out="b.gpkg")
    fin = save(d / "fn.shp", [B(0, 0, 200, 100)])
    fin.with_suffix(".dbf").unlink()
    _, txt = run(**dict(inp, final=fin), out=d / "c.gpkg")
    assert len(warnings_of(txt)) == 1 and "classes cannot be checked" in txt
    g, c, _ = read_out(inp["prev"], DEG)
    prev = save(d / "pn.shp", g, crs=DEG, fields={"predicted": c.astype(np.int32)})
    prev.with_suffix(".dbf").unlink()
    with pytest.raises(pc.UserError, match="no .dbf file"):
        quiet(ppr.run, inp["final"], inp["l1"], d / "x.gpkg", prev=prev)


def test_half_copied_files_stop(clean):          # noqa: F811
    d, inp, _ = clean
    boxes = [B(i, 0, i + 1, 200) for i in range(200)]
    for k, (ext, cut, what) in enumerate(((".shp", 1000, "the .shp has"), (".dbf", 1000, "the .dbf holds"), (".shp", None, "not a shapefile"))):
        p = save(d / f"cut{k}.shp", boxes, fields={"n": np.arange(200)})
        q = p.with_suffix(ext)
        q.write_bytes(q.read_bytes()[:-cut] if cut else b"x" * 200)
        for role in ("l1", "final"):
            with pytest.raises(pc.UserError, match=f"cut{k}.shp is damaged .*{what}"):
                a = dict(inp, **{role: p})
                quiet(ppr.run, a["final"], a["l1"], d / "x.gpkg")
    a, b = save(d / "n1.shp", boxes), save(d / "n2.shp", boxes[:150])          # the .dbf of another version
    a.with_suffix(".dbf").write_bytes(b.with_suffix(".dbf").read_bytes())
    with pytest.raises(pc.UserError, match="200 shapes and the .dbf 150 rows"):
        quiet(ppr.run, inp["final"], a, d / "x.gpkg")
    g = save(d / "cut.gpkg", boxes, **GP)
    g.write_bytes(g.read_bytes()[:-5000])
    with pytest.raises(pc.UserError, match="cut.gpkg is damaged"):
        quiet(ppr.run, inp["final"], g, d / "x.gpkg")


def test_input_changed_during_the_run(clean, monkeypatch):          # noqa: F811
    d, inp, _ = clean
    args = ["--final", inp["final"], "--l1", inp["l1"], "--previous", inp["prev"], "--utm", "31N", "--workers", "2",
            "--max-memory-gb", "2"]
    real = ppr.finish_classes

    def meanwhile(*a, **k):
        write(inp["final"], [B(0, 0, 200, 90)])
        return real(*a, **k)
    code, txt = cli(args + ["--out", d / "a.gpkg"])
    assert "was changed while" not in txt
    monkeypatch.setattr(ppr, "finish_classes", meanwhile)
    code, txt = cli(args + ["--out", d / "b.gpkg", "--sliver-acres", "0.1"])
    assert code == 0 and txt.count("WARNING: the input f2.gpkg was changed while the tool was running. Run it again") == 1
    assert "RESULT: OK WITH WARNINGS" in txt


def test_two_layers_of_one_file(clean):          # noqa: F811
    d, inp, want = clean
    both = save(d / "both.gpkg", [B(0, 0, 200, 200)], layer="old", **GP)
    save(both, [B(0, 0, 200, 100)], layer="checked", append=True, **GP)
    res, _ = same(clean, "are two layers of one file", l1=both, l1_layer="old", final=both, final_layer="checked")
    code, txt = cli(["--final", both, "--final-layer", "checked", "--l1", both, "--l1-layer", "old", "--previous", inp["prev"],
                     "--cloud", inp["cloud"], "--out", d / "f.gpkg", "--utm", "31N", "--workers", "2", "--max-memory-gb", "2"])
    assert code == 0 and len(fixes(txt)) == 1 and result(d / "f.gpkg") == want


# ---------------------------------------------------------------- where the layers lie
def test_wrong_utm_zone(clean):          # noqa: F811
    d, inp, _ = clean
    wrong = save(d / "z.shp", [B(0, 0, 200, 100)], crs="EPSG:32632")          # the numbers are those of zone 31
    _, txt = same(clean, "only as UTM zone 31N", final=wrong)
    assert "UTM zone" not in " ".join(warnings_of(txt))  # two other layers agree: certain
    _, txt = run(wrong, inp["l1"], d / "two.gpkg")
    assert len(fixes(txt)) == 1 and "only the L1 says which UTM zone" in warnings_of(txt)[0]
    far = save(d / "far.shp", [B(5e5, 0, 5e5 + 200, 100)], crs="EPSG:32632")
    with pytest.raises(pc.UserError):
        quiet(ppr.run, far, inp["l1"], d / "x.gpkg", prev=inp["prev"])


def test_latitude_and_longitude_exchanged(tmp_path):
    """Zone 47: the exchanged numbers are beyond the pole. (Within 500 km of the diagonal of the map nothing is exchanged.)"""
    d, sea = tmp_path, "EPSG:32647"
    l1, f = save(d / "l1.gpkg", [B(0, 0, 200, 200)], crs=sea, **GP), save(d / "f.gpkg", [B(0, 0, 200, 100)], crs=sea, **GP)
    cloud = degrees([B(50, 50, 120, 180)], sea)
    for k, g in (("a0", cloud), ("a", swapped(cloud))):
        _, txt = run(f, l1, d / f"{k}.gpkg", cloud=save(d / f"{k}.geojson", g, crs=DEG, driver="GeoJSON"), utm="47N")
    assert len(fixes(txt)) == 1 and "the cloud a.geojson has latitude and longitude exchanged" in fixes(txt)[0]
    assert result(d / "a.gpkg") == result(d / "a0.gpkg")
    sw = save(d / "swl1.gpkg", swapped(degrees([B(0, 0, 200, 200)], sea)), crs=DEG, **GP)
    res, txt = run(f, sw, d / "b.gpkg", utm="47N")
    assert "the L1 swl1.gpkg has latitude and longitude exchanged" in fixes(txt)[0]
    assert abs(res["acres81"] + res["acres82"] - 40000 / 4046.85642) < 1e-3


@pytest.mark.parametrize("dx, dy, way", [(10, 0, "10 m to the east"), (0, -6, "6 m to the south"), (0, -3, None), (0, 0, None), (1000, 0, None)])
def test_shifted_layer_is_named(tmp_path, dx, dy, way):
    cells = [B(120 * i, 120 * j, 120 * i + 100, 120 * j + 100) for i in range(12) for j in range(12)]
    l1 = write(tmp_path / "l1.gpkg", cells)
    f = write(tmp_path / "f.gpkg", [shapely.transform(g, lambda c: c + [dx, dy]) for g in cells[::2]])
    _, txt = run(f, l1, tmp_path / "o.gpkg")
    w = [x for x in warnings_of(txt) if "looks shifted" in x]
    assert (len(w) == 1 and way in w[0] and "FINAL" in w[0]) if way else not w, txt


def test_stray_polygon_and_corners_that_are_no_numbers(clean):          # noqa: F811
    d, inp, want = clean
    parts = [B(0, 25 * i, 200, 25 * i + 25) for i in range(4)] + [B(0, 0, 100, 10), B(100, 0, 200, 10)]
    zero = shapely.transform(shapely.box(0, 0, 0.001, 0.001), lambda c: c)
    f = save(d / "f.gpkg", list(degrees(parts)) + [zero], crs=DEG, **GP)
    res, txt = run(**dict(inp, final=f), out=d / "a.gpkg")
    w = warnings_of(txt)
    assert len(w) == 1 and "1 polygon of the FINAL f.gpkg lies very far from all the others" in w[0], txt
    assert abs(res["acres81"] + res["acres82"] + res["acres232"] - 40000 / 4046.85642) < 1e-3
    bad = shapely.Polygon([(500000, 100000), (500100, float("nan")), (500100, 100100)])
    n = save(d / "nan.gpkg", [B(0, 0, 200, 100), bad], **GP)
    res, txt = run(**dict(inp, final=n), out=d / "b.gpkg")
    w = warnings_of(txt)
    assert len(w) == 1 and "1 polygon" in w[0] and "has a corner that is not a number" in w[0] and result(d / "b.gpkg") == want


def test_rows_without_a_shape_but_with_an_area(clean):          # noqa: F811
    d, inp, _ = clean
    g = np.array([shapely.to_wkb(B(0, 0, 200, 100)), None, None], dtype=object)
    for k, (area, want) in enumerate((([4.9, 3.2, 1.0], "4.200 acres"), ([4.9, 0.0, 0.0], None))):
        f = d / f"noshape{k}.gpkg"
        pyogrio.raw.write(str(f), geometry=g, field_data=[np.array(area)], fields=["area_ac"], geometry_type="Polygon",
                          crs=CRS, driver="GPKG", layer="x")
        _, txt = run(**dict(inp, final=f), out=d / f"o{k}.gpkg")
        w = warnings_of(txt)
        assert (len(w) == 1 and "2 rows of the FINAL" in w[0] and want in w[0]) if want else not w


def test_polygon_that_cannot_fit_stops_early(clean, monkeypatch):          # noqa: F811
    d, inp, _ = clean
    ang = np.linspace(0, 2 * np.pi, 20_001)[:-1]
    ring = shapely.Polygon(np.c_[500100 + 90 * np.cos(ang), 100100 + 90 * np.sin(ang)])
    f = write(d / "round.gpkg", [ring])
    run(**dict(inp, final=f), out=d / "ok.gpkg")                                # many corners: no reason to stop
    write(f, [ring, B(0, 0, 1, 1)])
    monkeypatch.setattr(ppr, "BYTES_PER_CORNER", 10 ** 6)
    with pytest.raises(pc.UserError, match=r"one polygon of the FINAL layer has 20,\d\d\d corners and does not fit"):
        quiet(ppr.run, f, inp["l1"], d / "x.gpkg", workers=2, max_memory_gb=2, utm="31N")


# ---------------------------------------------------------------- classes
def test_class_field_of_the_final_layer_with_another_name(clean):          # noqa: F811
    d, inp, _ = clean
    f = save(d / "f.gpkg", [B(0, 0, 200, 90), B(0, 90, 200, 100)], fields={"Class": np.array([81, 82], np.int32)}, **GP)
    _, txt = run(**dict(inp, final=f), out=d / "o.gpkg")
    assert "has no field 'predicted' -> its field 'Class' is used" in fixes(txt)[0]
    assert "1 polygon / 0.494 acres of class 82 in FINAL -> not used as remaining cane" in fixes(txt)[1]


def test_previous_report_with_words_and_empty_classes(clean):          # noqa: F811
    d, inp, _ = clean
    g, c, _ = read_out(inp["prev"], DEG)
    for k, words in enumerate(({81: "Remaining Cane", 82: "HARVESTED"}, {81: "remaining", 82: " harvested "},
                               {81: "Remaining_cane", 82: "Harvested"})):
        p = save(d / f"w{k}.gpkg", g, crs=DEG, fields={"Class": np.array([words[int(x)] for x in c], dtype=object)}, **GP)
        _, txt = run(**dict(inp, prev=p), out=d / f"o{k}.gpkg")
        assert any("its classes as words" in x and "= 82" in x for x in fixes(txt)), txt
        assert result(d / f"o{k}.gpkg") == clean[2]
    nul = save(d / "n.gpkg", list(g) + [degrees([B(0, 0, 10, 10)])[0]], crs=DEG, **GP,
               fields={"predicted": np.array([float(x) for x in c] + [np.nan])})
    _, txt = run(**dict(inp, prev=nul), out=d / "n1.gpkg")
    assert any("0.025 acres of the previous report have no class" in x for x in warnings_of(txt)), txt


THAI = ["\u0e2d\u0e49\u0e2d\u0e22", "\u0e19\u0e32\u0e02\u0e49\u0e32\u0e27 12", "\u0e1a\u0e49\u0e32\u0e19 A"]


@pytest.mark.parametrize("enc", ["UTF-8", "cp874"])
def test_thai_names_without_the_code_page(tmp_path, enc):
    p = save(tmp_path / "f.shp", [B(0, 0, 10, 10), B(20, 0, 30, 10), B(40, 0, 50, 10)],
             fields={"name": np.array(THAI, dtype=object)}, encoding=enc)
    p.with_suffix(".cpg").unlink(missing_ok=True)
    dbf = bytearray(p.with_suffix(".dbf").read_bytes())
    dbf[29] = 0                                                       # no code page in the file at all
    p.with_suffix(".dbf").write_bytes(dbf)
    assert pyogrio.raw.read(str(p))[3][0].tolist() != THAI
    assert pc.code_page(pc.dbf_texts(p)) == enc
    _, txt = quiet(pc.settle_crs, [(p, "previous report")])
    assert not fixes(txt)                                             # only layers whose names are used are looked at
    for role in ("boundary", "field survey"):
        _, txt = quiet(pc.settle_crs, [(p, role)])
        assert "code page" in txt and enc in txt and f"the {role}" in fixes(txt)[0]
        assert pc.vector_read(p)[3][0].tolist() == THAI
    latin = save(tmp_path / "l.shp", [B(0, 0, 10, 10)] * 2, fields={"name": np.array(["Ca\u00f1a", "Forêt"], dtype=object)},
                 encoding="ISO-8859-1")
    latin.with_suffix(".cpg").unlink(missing_ok=True)
    pc.take_fixed()
    _, txt = quiet(pc.settle_crs, [(latin, "boundary")])
    assert not fixes(txt) and "WARNING" not in txt                    # accents inside Western words are left alone


def test_l1_without_polygons(tmp_path):
    r, _ = small_raster(tmp_path)
    for k, geoms in enumerate(([], [None, None])):
        e = tmp_path / f"e{k}.gpkg"
        pyogrio.raw.write(str(e), geometry=np.array(geoms, dtype=object), field_data=[], fields=[], geometry_type="Polygon",
                          crs=DEG, driver="GPKG", layer="x")
        code, txt = exits(pc.main, ["--raster", str(r), "--l1", str(e), "--out", str(tmp_path / "o.gpkg")])
        assert code == 2 and "the L1 layer has no polygons" in txt and "RESULT: NOT OK" in txt, txt


def test_saved_work_is_not_reused_for_another_reading_of_the_same_file(tmp_path):
    """The same L1 file read in another coordinate system is another input: its key must differ."""
    p = save(tmp_path / "a.shp", [B(0, 0, 10, 10)], crs=None)
    a = pc._file_sig(p, "l1")
    pc._CRS_FIX[pc._layer_key(p)] = pyproj.CRS("EPSG:32631").to_wkt()
    try:
        assert pc._file_sig(p, "l1") != a
    finally:
        pc._CRS_FIX.pop(pc._layer_key(p))
    assert re.search("read_as", str(a)) is None


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
