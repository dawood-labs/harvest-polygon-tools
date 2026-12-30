"""Shared input reading: another reading is taken only when the one of the file is impossible, a doubt is one WARNING, and the good
twin of every wrong input gives its plain result without a new line (synthetic data only).
Run: python -m pytest -q tests/test_fix4_impossible_readings.py"""
import sys
from pathlib import Path

import numpy as np
import pyproj
import pytest
import rasterio
import shapely
from rasterio.enums import ColorInterp

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import preprocess_classified as pc  # noqa: E402
from test_cloud_and_checks import run, warnings_of  # noqa: E402
from test_fix_shared_place import OLD, SEA, X0, Y0, cells, no_prj, place_lines  # noqa: E402
from test_fixed_inputs import fixes, result, save  # noqa: E402
from test_fix4_letters import THAI, WEST, read  # noqa: E402
from test_fix4_place import LEFT, degree_box, settle, to, turned  # noqa: E402
from test_fix4_raster import CONF  # noqa: E402
from test_raster_checks import N, cli, good, lines, raster, shapes_of  # noqa: E402, F401

GP = dict(driver="GPKG")
WIDE = ["UTF-16", "utf-16le", "UTF-32", "1200", "UTF-7"]


# ---------------------------------------------------------------- letters: a name cut by the width of its field
@pytest.mark.parametrize("cut, left", [("Fazenda S\u00e3o".encode()[:10], "Fazenda S"), ("Zone 1 \u0e40\u0e02\u0e15".encode()[:8], "Zone 1"),
                                       ("Zone 1 \u0e40\u0e02\u0e15".encode()[:9], "Zone 1")])
@pytest.mark.parametrize("others", [["North", "South"], ["\u0e40\u0e02\u0e15", "\u0e41\u0e14\u0e07"], ["Regi\u00e3o", "S\u00e3o"]])
@pytest.mark.parametrize("full", [True, False])
def test_a_name_cut_inside_its_first_letter_beyond_ascii(tmp_path, cut, left, others, full):
    texts = ["x" * (len(cut) if full else 14)] + others + ["y" * (len(cut) if full else 14)]
    texts = [t if len(t.encode()) <= len(cut) or not full else t[:1] for t in texts]
    want = [left] + texts[1:]
    got, txt = read(tmp_path / "cut", texts, "UTF-8", "UTF-8", raw={0: cut})
    assert got == want and not fixes(txt) and not warnings_of(txt) and txt.count("NOTE:") == 1 and "cut inside the last letter" in txt, txt
    assert read(tmp_path / "whole", want, "UTF-8", "UTF-8") == (want, "")


@pytest.mark.parametrize("name", ["Caf\u00e9", "IRM\u00c3", "Pont\u00ea", "Vis\u00e3", "Per\u00fa", "Zone \u00c9"])
@pytest.mark.parametrize("cpg", ["UTF-8", "1252", None])
def test_a_western_name_that_ends_in_an_accent_is_no_cut_name(tmp_path, name, cpg):
    """Kept as it is. Behind a capital or a space the accent is proper Thai as well: a file without a code page gets one WARNING."""
    doubt = cpg is None and name in ("IRM\u00c3", "Zone \u00c9")
    texts = ["North", name, "South field"]
    got, txt = read(tmp_path, texts, "cp1252", cpg)
    assert got == texts and "cut inside" not in txt and len(warnings_of(txt)) == doubt and len(fixes(txt)) == (cpg == "UTF-8"), txt


@pytest.mark.parametrize("cpg", ["874", None])
def test_a_thai_name_cut_behind_a_leading_vowel(tmp_path, cpg):
    """The value fills its field and its last letter is a vowel that needs the next letter. It is Thai all the same."""
    long = "\u0e1a\u0e49\u0e32\u0e19" * 24 + "\u0e40"
    texts = [long, "\u0e40\u0e02\u0e15", "\u0e41\u0e14\u0e07"]
    got, txt = read(tmp_path, texts, "cp874", cpg)
    assert got == texts and not warnings_of(txt) and len(fixes(txt)) == (cpg is None), txt


# ---------------------------------------------------------------- letters: the page of the file, and a doubt
def test_one_western_sign_under_a_thai_page_is_said(tmp_path):
    for k, (name, said) in enumerate((("\u00c7A", 1), ("\u0e01A", 0), ("\u0e42\u0e0b\u0e19A", 0))):
        enc = "cp1252" if said else "cp874"
        got, txt = read(tmp_path / str(k), ["North", name, "South"], enc, "874")
        assert not fixes(txt) and len(warnings_of(txt)) == said, (name, txt)
        assert got[1] == name.encode(enc).decode("cp874")


@pytest.mark.parametrize("cpg", ["850", "437", "OEM 850"])
def test_an_old_page_over_western_names(tmp_path, cpg):
    enc = "cp" + cpg[-3:]
    got, txt = read(tmp_path / "bad", ["Jos\u00e9", "Regi\u00e3o", "North"], "cp1252", cpg)
    assert len(warnings_of(txt)) == 1 and not fixes(txt) and got[2] == "North", txt
    names = ["Jos\u00e9", "Caf\u00e9", "\u00c9t\u00e9"] if enc == "cp850" else ["Jos\u00e9", "Caf\u00e9", "M\u00fcller"]
    assert read(tmp_path / "good", names, enc, cpg) == (names, "")


@pytest.mark.parametrize("cpg", WIDE)
@pytest.mark.parametrize("role", ["boundary", "field survey", "L1", "FINAL", "previous report", "cloud", pc.CHECKED])
def test_a_page_that_no_table_can_have(tmp_path, cpg, role):
    """Never a stop: the page is not used, one WARNING says so; without the wrong file the same names come out."""
    names = ["Unit A", "Unit B"]
    got, txt = read(tmp_path / "bad", names, "UTF-8", cpg, role=role)
    assert got == names and len(warnings_of(txt)) == 1 and cpg in warnings_of(txt)[0] and "not used" in txt, txt
    assert read(tmp_path / "good", names, "UTF-8", "UTF-8", role=role) == (names, "")


# ---------------------------------------------------------------- letters saved wrong in the other formats
@pytest.mark.parametrize("page", ["cp1252", "latin-1", "cp874"])
@pytest.mark.parametrize("kind", ["words", "zone", "district", "one"])
def test_thai_names_saved_wrong(page, kind):
    right = THAI[kind] + ["North", None]
    wrong = [t if t is None else t.encode("UTF-8").decode(page, "ignore" if page == "cp1252" else "surrogateescape") for t in right]
    if any(t is not None and t.encode(page, "replace") != r.encode("UTF-8") for t, r in zip(wrong, right)):
        wrong = [t if t is None else "".join(bytes([b]).decode(page, "replace").replace("\ufffd", chr(b)) for b in t.encode("UTF-8")) for t in right]
    col, enc = pc.thai_text(np.array(wrong, dtype=object))
    assert col.tolist() == right and enc == "UTF-8" and enc.thai and enc.count == sum(not t.isascii() for t in right[:-1])
    col, enc = pc.thai_text(np.array(right, dtype=object))
    assert enc is None and col.tolist() == right and len(pc.unsure_letters(np.array(right, dtype=object))) == 0


@pytest.mark.parametrize("page", ["cp1252", "latin-1"])
@pytest.mark.parametrize("kind", sorted(WEST))
def test_western_names_saved_wrong(page, kind):
    right = WEST[kind]
    wrong = ["".join(bytes([b]).decode(page, "replace").replace("\ufffd", chr(b)) for b in t.encode("UTF-8")) for t in right]
    col, enc = pc.thai_text(np.array(wrong, dtype=object))
    assert col.tolist() == right and enc == "UTF-8" and not enc.thai, wrong
    col, enc = pc.thai_text(np.array(right, dtype=object))
    assert enc is None and col.tolist() == right and len(pc.unsure_letters(np.array(right, dtype=object))) == 0


def test_one_name_saved_wrong_among_right_ones_is_only_said():
    for good_ones, one in ((WEST["names"], "\u00c1gua"), (THAI["words"], "\u0e40\u0e02\u0e15")):
        wrong = one.encode().decode("latin-1")
        col = np.array(list(good_ones) + [wrong], dtype=object)
        assert pc.thai_text(col)[1] is None and list(pc.unsure_letters(col)) == [wrong]
    col = np.array(THAI["words"] + ["\u0e40\u0e02\u0e15".encode("cp874").decode("cp1252")], dtype=object)
    assert pc.thai_text(col)[1] is None and len(pc.unsure_letters(col)) == 1


def test_other_letters_saved_wrong_are_only_said():
    for right in (["\u0e9a\u0ec9\u0eb2\u0e99", "North"], ["\u0645\u0644\u062a\u0627\u0646", "\u0644\u0627\u06c1\u0648\u0631"]):
        wrong = np.array([t.encode().decode("latin-1") for t in right], dtype=object)
        assert pc.thai_text(wrong)[1] is None and len(pc.unsure_letters(wrong)) == sum(not t.isascii() for t in right)
        assert pc.thai_text(np.array(right, dtype=object))[1] is None and len(pc.unsure_letters(np.array(right, dtype=object))) == 0


# ---------------------------------------------------------------- place: a datum that is in doubt
def test_a_final_that_fits_both_ways_is_said(tmp_path):
    """L1 in an older system: far from its edge a FINAL without .prj lies in L1 in both systems. WGS 84 stays, and it is said."""
    for k, (crs, said) in enumerate(((OLD, 1), (SEA, 0))):
        l1 = save(tmp_path / f"l{k}.shp", to(cells(12), crs), crs=crs)
        f = no_prj(save(tmp_path / f"f{k}.shp", cells(12, keep=lambda i, j: 4 <= i < 7 and 4 <= j < 7), crs=SEA))
        txt = settle((f, "FINAL"), (l1, "L1"))
        assert pyproj.CRS(pc.vector_crs(f)).to_epsg() == 32647 and len(place_lines(txt)) == said == len(warnings_of(txt)), txt


def test_a_raster_without_a_system_beside_an_older_l1(tmp_path):
    """It is read in WGS 84, where more of L1 lies on it. L1 in the older datum: one WARNING with both systems and no FIXED line."""
    b = (X0, Y0, X0 + 3200, Y0 + 3200)
    for k, (crs, said) in enumerate(((OLD, 1), (SEA, 0))):
        l1 = save(tmp_path / f"l{k}.gpkg", to(cells(8), crs), crs=crs, **GP)
        r = tmp_path / f"r{k}.tif"
        with rasterio.open(r, "w", driver="GTiff", count=1, height=32, width=32, dtype="uint8",
                           transform=rasterio.transform.from_bounds(*b, 32, 32)) as o:
            o.write(np.ones((1, 32, 32), np.uint8))
        code, txt = cli(r, l1, tmp_path / f"o{k}.gpkg")
        assert code == 0 and "WGS 84 / UTM zone 47N" in " ".join(lines(txt, "WARNING" if said else "FIXED")), txt
        assert len([w for w in lines(txt, "FIXED") if "r0.tif" in w or "r1.tif" in w]) == 1 - said, txt
        assert len([w for w in lines(txt, "WARNING") if "Indian 1975" in w]) == said, txt


# ---------------------------------------------------------------- place: latitude and longitude exchanged
@pytest.mark.parametrize("prj", [True, False])
@pytest.mark.parametrize("which", [("cloud",), ("FINAL",), ("FINAL", "cloud"), ("FINAL", "previous report", "cloud")])
def test_every_exchanged_layer_is_put_in_order(tmp_path, which, prj):
    """One or several layers with a latitude of 100, also a cloud beside L1: each is put in order by itself against L1."""
    l1 = save(tmp_path / "l1.shp", cells(8), crs=SEA)
    beside = [shapely.transform(g, lambda c: c + [9000, 0]) for g in cells(2)]
    for good_one in (False, True):
        asked = [(l1, "L1")]
        for k, what in enumerate(("FINAL", "previous report", "cloud")):
            g = to(LEFT if what == "FINAL" else cells(8) if what != "cloud" else beside, 4326)
            p = save(tmp_path / f"{good_one}{k}.shp", turned(g) if what in which and not good_one else g, crs="EPSG:4326")
            asked.append((p if prj or what not in which or good_one else no_prj(p), what))
        txt = settle(*asked)
        assert not warnings_of(txt) and "Traceback" not in txt, txt
        assert sum("exchanged" in x for x in fixes(txt)) == (0 if good_one else len(which)) and (not good_one or txt == ""), txt
        for p, what in asked[1:]:
            x, y = shapely.get_coordinates(shapely.from_wkb(pc.vector_read(p)[2])).mean(axis=0)
            assert x > 90 > 20 > y


def test_a_final_in_the_zone_beside(tmp_path):
    """Metres without .prj that fit L1 only in the neighbouring zone are read there; in the own zone nothing changes."""
    l1 = save(tmp_path / "l1.shp", cells(8), crs=SEA)
    f = no_prj(save(tmp_path / "f.shp", to(LEFT, 32648), crs="EPSG:32648"))
    txt = settle((l1, "L1"), (f, "FINAL"))
    assert pyproj.CRS(pc.vector_crs(f)).to_epsg() == 32648 and "zone 48N" in fixes(txt)[0] and not warnings_of(txt), txt
    f = no_prj(save(tmp_path / "g.shp", LEFT, crs=SEA))
    assert "zone 47N" in settle((l1, "L1"), (f, "FINAL")) and pyproj.CRS(pc.vector_crs(f)).to_epsg() == 32647


def test_a_cloud_without_prj_beside_l1_goes_on(tmp_path):
    """It can only be WGS 84 or the zone of the others; that it does not touch L1 is said by the tool, not a stop."""
    l1, f = save(tmp_path / "l1.shp", cells(8), crs=SEA), save(tmp_path / "f.shp", LEFT, crs=SEA)
    beside = [shapely.transform(g, lambda c: c + [9000, 0]) for g in cells(2)]
    _, t0 = run(f, l1, tmp_path / "w.gpkg", cloud=save(tmp_path / "w.shp", beside, crs=SEA), utm="47N")
    for k, crs in enumerate(("EPSG:4326", SEA)):
        c = no_prj(save(tmp_path / f"c{k}.shp", to(beside, crs) if k == 0 else beside, crs=crs))
        _, txt = run(f, l1, tmp_path / f"o{k}.gpkg", cloud=c, utm="47N")
        assert len(warnings_of(txt)) == len(warnings_of(t0)) and "does not touch L1" in txt, txt
        assert result(tmp_path / f"o{k}.gpkg") == result(tmp_path / "w.gpkg")


# ---------------------------------------------------------------- place: a layer that is wider is not moved
def notched():
    return [g for g in cells(16, 100) if not (g.bounds[0] < X0 + 400 and g.bounds[1] > Y0 + 1100) and not g.bounds[1] < Y0 + 100]


@pytest.mark.parametrize("wider, move, said", [(10, (0, 0), 0), (25, (0, 0), 0), (0, (12, 0), 1), (0, (-14, 14), 1), (0, (0, 0), 0)])
def test_a_wider_layer_is_not_called_shifted(tmp_path, wider, move, said):
    land = [g for i, g in enumerate(notched()) if i % 5]
    l1 = save(tmp_path / "l1.gpkg", land, crs=SEA, **GP)
    g = shapely.transform(shapely.buffer(np.array(land, dtype=object), wider, join_style="mitre"), lambda c: c + list(move))
    if wider:
        g = shapely.get_parts(shapely.union_all(g))
    txt = settle((l1, "L1"), (save(tmp_path / "f.gpkg", g, crs=SEA, **GP), "FINAL"))
    assert txt.count("looks shifted") == said, txt


# ---------------------------------------------------------------- fields that perhaps hold the classes
@pytest.mark.parametrize("fields, named", [
    (dict(state=["standing", "not harvested", "harvested"]), ["state"]), (dict(remark=["Harvested", None, "Cloud"]), ["remark"]),
    (dict(remark=["Harvested", "see note", "Cloud"]), []), (dict(remark=["standing", "standing", None]), []),
    (dict(block=[81, 82, 232]), ["block"]), (dict(old_class=[82, None, 82]), ["old_class"]), (dict(cloud=[0, 232, 1]), []),
    (dict(gridcode=[82, 83, 84]), ["gridcode"]), (dict(status=[82, 83, 84]), []), (dict(gridcode=[1, 2, 3]), []), (dict(predicted=[81, 81, 81], remark=["Harvested"] * 3), []),
    (dict(predicted=[81, 81, 81], Class=[82, 81, 81]), []), (dict(predicted=[None, 81, None], block=[82, 81, 82]), []),
    (dict(predicted=[None] * 3, block=[82, 81, 82]), ["block"]), (dict(predicted=["", "", ""], state=["Unharvested", "Standing cane", "82"]), ["state"]),
    (dict(predicted=[0, 0, 0], block=[82, 81, 82]), []), (dict(predicted=[None] * 3, Class=[1, 82, 81]), ["Class"]),
    (dict(dn=[1, 2, 3], block=[82, 81, 82]), [])])
def test_only_class_words_and_class_names_are_named(tmp_path, fields, named):
    p = save(tmp_path / "x.gpkg", cells(8)[:3], crs=SEA, fields={k: np.array(v, dtype=object) for k, v in fields.items()}, **GP)
    assert list(pc.class_hints(p)) == named


# ---------------------------------------------------------------- the raster: four byte bands, alpha first, constant bands
def coloured(path, bands, kinds):
    p = raster(path, np.stack(bands))
    with rasterio.open(p, "r+") as o:
        o.colorinterp = [ColorInterp[k] for k in kinds]
    return p


def test_the_fourth_byte_band_is_a_mask_only_when_it_looks_like_one(good):  # noqa: F811
    d, a, l1, want = good
    part = np.full_like(a, 255)
    part[60:90] = 0
    code, ref = cli(raster(d / "ref.tif", np.where(part > 0, a, 0).astype(np.uint8), nodata=0), l1, d / "ref.gpkg")
    for k, (last, warned, land) in enumerate(((np.full_like(a, 255), 0, want), (part, 1, shapes_of(d / "ref.gpkg")),
                                              (np.where(part > 0, 200, 0).astype(np.uint8), 1, want))):
        code, txt = cli(raster(d / f"r{k}.tif", np.stack([a, CONF, CONF, last])), l1, d / f"o{k}.gpkg")
        assert code == 0 and shapes_of(d / f"o{k}.gpkg") == land and len(lines(txt, "WARNING")) == warned, txt
        assert ("does not look like one" in txt) == (k == 2) and ("band 4" in " ".join(lines(txt, "NOTE"))) == (k == 1), txt


def test_transparency_as_the_first_band(good):  # noqa: F811
    d, a, l1, want = good
    clear = np.full_like(a, 255)
    code, txt = cli(coloured(d / "f.tif", [clear, a], ["alpha", "gray"]), l1, d / "f.gpkg")
    assert code == 0 and shapes_of(d / "f.gpkg") == want, txt
    code, txt = cli(coloured(d / "l.tif", [a, clear], ["gray", "alpha"]), l1, d / "l.gpkg")
    assert code == 0 and shapes_of(d / "l.gpkg") == want and not lines(txt, "WARNING"), txt


def test_two_other_bands_with_cane_stop(good):  # noqa: F811
    """Band 1 has no cane: one other band with it is used, two of them are a question for the user."""
    d, a, l1, want = good
    none = np.full_like(a, 7)
    code, txt = cli(raster(d / "one.tif", np.stack([none, a])), l1, d / "one.gpkg")
    assert code == 0 and shapes_of(d / "one.gpkg") == want and len(lines(txt, "FIXED")) == 1, txt
    code, txt = cli(raster(d / "two.tif", np.stack([none, a, np.ones_like(a)])), l1, d / "two.gpkg")
    assert code == 2 and "Traceback" not in txt and not (d / "two.gpkg").exists(), txt


def test_an_empty_end_beside_a_mask(good):  # noqa: F811
    d, a, l1, _ = good
    x = np.where(a == 4, 5, a).astype(np.uint8)
    seen = np.full((N, N), 255, np.uint8)
    seen[20:30] = 0
    for name, end, said in (("whole", N, 0), ("cut", 130, 1)):
        y = x.copy()
        y[end:] = 0
        with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True):
            p = raster(d / f"{name}.tif", y)
            with rasterio.open(p, "r+") as o:
                o.write_mask(seen)
        code, txt = cli(p, l1, d / f"{name}.gpkg")
        assert code == 0 and txt.count("the end of the raster is empty") == said, txt


# ---------------------------------------------------------------- long edges in degrees
def test_neighbours_keep_their_common_edge():
    """Two degree polygons with a common edge of 40 km, drawn in opposite directions: no gap and no overlap in metres, and the
    corners lie on the drawn line. Fields without a long edge come back as they are."""
    a = shapely.Polygon([(98.0, 9.0), (98.4, 9.1), (98.4, 9.3), (98.0, 9.3)])
    b = shapely.Polygon([(98.4, 9.1), (98.0, 9.0), (98.0, 8.8), (98.4, 8.8)])
    g = pc.drawn_edges(np.array([a, b], dtype=object), "EPSG:4326", 250)
    assert np.allclose(shapely.area(g), shapely.area([a, b]), rtol=1e-9) and max(np.diff(shapely.get_coordinates(g[0])[:, 0])) < 0.0024
    m = pc.project_geoms(g, "EPSG:4326", SEA)
    assert shapely.area(shapely.intersection(m[0], m[1])) == 0 and shapely.union_all(m).geom_type == "Polygon"
    assert abs(shapely.area(shapely.union_all(m)) - shapely.area(m).sum()) < 1e-3 and not len(shapely.get_rings(shapely.union_all(m))) > 1
    small = np.array([degree_box(98.0, 9.0, 0.001), degree_box(98.001, 9.0, 0.001)], dtype=object)
    assert all(shapely.equals_exact(x, y, 0) and shapely.get_num_coordinates(x) == 5
               for x, y in zip(pc.drawn_edges(small, "EPSG:4326", 250), small))
    metres = np.array([shapely.box(X0, Y0, X0 + 200, Y0 + 200)], dtype=object)
    assert shapely.get_num_coordinates(pc.drawn_edges(metres, SEA, 250)[0]) == 5


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
