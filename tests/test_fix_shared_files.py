"""Input files that look complete and are not, files that were replaced, and files of other programs (synthetic data only).
Run: python -m pytest -q tests/test_fix_shared_files.py"""
import os
import sqlite3
import struct
import sys
import zipfile
from pathlib import Path

import numpy as np
import pyogrio.raw
import pytest
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import preprocess_classified as pc  # noqa: E402
from test_cloud_and_checks import cli, run, warnings_of  # noqa: E402
from test_fixed_inputs import clean, fixes, save  # noqa: E402,F401
from test_postprocess_remaining import CRS, B, quiet  # noqa: E402
from test_units_geometry_formats import exits, small_raster  # noqa: E402

GP = dict(driver="GPKG")
AC = pc.ACRE_M2
SIDES = (".shp", ".shx", ".dbf", ".prj", ".cpg")
CELLS = [B(20 * i, 0, 20 * i + 20, 200) for i in range(10)]


def dated_zip(z, shp):
    """A zip in which every file has the same date, whatever its content (as many programs write them)."""
    with zipfile.ZipFile(z, "w") as f:
        for e in SIDES:
            if shp.with_suffix(e).is_file():
                f.writestr(zipfile.ZipInfo(shp.stem + e, (1980, 1, 1, 0, 0, 0)), shp.with_suffix(e).read_bytes())
    return z


def zero(path, start, end=None):
    b = bytearray(path.read_bytes())
    end = len(b) if end is None else end
    b[start:end] = bytes(end - start)
    path.write_bytes(b)


# ----------------------------------------------------------------
def test_replaced_zip_is_read_again(tmp_path):
    (tmp_path / "a").mkdir(), (tmp_path / "b").mkdir()
    l1 = save(tmp_path / "l1.gpkg", CELLS, **GP)
    a = save(tmp_path / "a" / "f.shp", CELLS, fields={"predicted": np.array([81] * 5 + [82] * 5, np.int32)})
    b = save(tmp_path / "b" / "f.shp", CELLS, fields={"predicted": np.array([81] * 2 + [82] * 8, np.int32)})
    assert [a.with_suffix(e).stat().st_size for e in SIDES[:3]] == [b.with_suffix(e).stat().st_size for e in SIDES[:3]]
    z = tmp_path / "f.zip"
    for out in ("o.gpkg", "o.gpkg", "other.gpkg"):                    # the same output again, and a new one
        for src, n82 in ((a, 5), (b, 8)):
            dated_zip(z, src)
            res, _ = run(z, l1, tmp_path / out)
            assert abs(res["acres82"] - n82 * 4000 / AC) < 1e-3
    for src, n82 in ((a, 5), (b, 8)):                                 # copies in the temporary folder (Tool 3, --check)
        p, _ = quiet(pc.open_input, dated_zip(z, src), "report")
        assert (pc.vector_read(p)[3][0] == 82).sum() == n82


def test_few_changed_classes_in_a_big_table_change_the_signature(tmp_path):
    """Same size, same date, and the change lies between the pieces that a content sample reads."""
    n = 9000
    p = save(tmp_path / "a.shp", [B(i, 0, i + 1, 1) for i in range(n)], fields={"predicted": np.full(n, 81, np.int32),
                                                                              "t": np.array(["x" * 20] * n, dtype=object)})
    dbf = p.with_suffix(".dbf")
    st, old, sample = dbf.stat(), pc._file_sig(p, "l1"), pc._content_sample(dbf)
    b = bytearray(dbf.read_bytes())
    head, row = struct.unpack("<HH", b[8:12])
    at = head + 4000 * row
    b[at:at + row] = b[at:at + row].replace(b"81", b"82", 1)
    dbf.write_bytes(b)
    os.utime(dbf, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert pc._content_sample(dbf) == sample and pc._file_sig(p, "l1") != old


def test_shx_is_made_again_for_a_replaced_shapefile_with_the_same_date(tmp_path):
    p, q = save(tmp_path / "a.shp", CELLS[:3]), save(tmp_path / "b.shp", [B(0, 0, 5, 5)] * 3)
    for x in (p, q):
        x.with_suffix(".shx").unlink()
        os.utime(x, ns=(10 ** 18, 10 ** 18))
    first, _ = quiet(pc.open_input, p, "L1")
    assert np.allclose(shapely.area(shapely.from_wkb(pc.vector_read(first)[2])), 4000)
    for e in (".shp", ".dbf"):
        os.replace(q.with_suffix(e), p.with_suffix(e))
    again, _ = quiet(pc.open_input, p, "L1")
    assert np.allclose(shapely.area(shapely.from_wkb(pc.vector_read(again)[2])), 25)


# ----------------------------------------------------------------
def offsets(p):
    ix = np.fromfile(p.with_suffix(".shx"), dtype=">i4", offset=100).reshape(-1, 2) * 2
    return [(int(a), int(a + 8 + n)) for a, n in ix]


@pytest.fixture
def layer(tmp_path):
    ang = np.linspace(0, 2 * np.pi, 400)[:-1]
    big = shapely.Polygon(np.c_[501000 + 90 * np.cos(ang), 100100 + 90 * np.sin(ang)])
    return save(tmp_path / "l1.shp", CELLS + [big, B(300, 0, 320, 200)], fields={"predicted": np.array([81, 82] * 6, np.int32)})


@pytest.mark.parametrize("what", ["end", "middle of a shape", "last corner", "inside a big shape", "dbf", "dbf middle"])
def test_file_of_full_size_with_zeros_stops(layer, what):
    at, p = offsets(layer), layer
    dbf = p.with_suffix(".dbf")
    head, row = struct.unpack("<HH", dbf.read_bytes()[8:12])
    say = "damaged or was not copied completely"
    if what == "end":
        zero(p, at[7][0])
        say += ".*5 shapes of the .shp are empty, the first is number 8"
    elif what == "middle of a shape":
        zero(p, at[11][0] + 70)
        say += ".*shape number 12 of the .shp is not complete"
    elif what == "last corner":
        zero(p, p.stat().st_size - 16)
        say += ".*shape number 12 of the .shp is not complete"
    elif what == "inside a big shape":
        start = (at[10][0] // 512 + 3) * 512
        assert start + 1024 < at[10][1]
        zero(p, start, start + 1024)
        say += ".*shape number 11 of the .shp is not complete"
    elif what == "dbf":
        zero(dbf, head + 6 * row + 3)
        say += ".*5 rows of the .dbf are empty, the first is row 8"
    else:
        zero(dbf, head + 3 * row, head + 5 * row)
        say += ".*2 rows of the .dbf are empty, the first is row 4"
    for role in ("L1 layer", "FINAL layer", "report", "boundary"):
        with pytest.raises(pc.UserError, match=say):
            quiet(pc.open_input, p, role)


def test_zeros_in_the_last_row_only_are_named(layer):
    dbf = layer.with_suffix(".dbf")
    good = dbf.read_bytes()
    head, row = struct.unpack("<HH", good[8:12])
    for start in (len(good) - 4, head + 11 * row + 1):              # inside the last number, and all of it (with the end mark)
        dbf.write_bytes(good)
        zero(dbf, start)
        with pytest.raises(pc.UserError, match="the last row of the .dbf is not complete"):
            quiet(pc.open_input, layer, "FINAL layer")
    dbf.write_bytes(good)
    zero(dbf, head + 11 * row + 1, len(good) - 1)                    # the end mark is there: a program may write "no number" so
    _, txt = quiet(pc.open_input, layer, "FINAL layer")
    assert len(warnings_of(txt)) == 1 and "the last row of its table has no number in predicted" in txt


def test_zeros_in_the_shx_are_repaired(layer):
    want = pc.vector_read(layer)[2].tolist()
    zero(layer.with_suffix(".shx"), 140)
    p, txt = quiet(pc.open_input, layer, "L1 layer")
    assert len(fixes(txt)) == 1 and "has a damaged .shx file" in txt and pc.vector_read(p)[2].tolist() == want
    p, txt = quiet(pc.open_input, layer, "L1 layer")            # and said again at the next look
    assert len(fixes(txt)) == 0 or "damaged .shx" in txt
    assert pc.vector_read(p)[2].tolist() == want
    zero(layer, offsets(p)[8][0])                               # both files cut: nothing can be made from it
    layer.with_suffix(".dbf").unlink()
    with pytest.raises(pc.UserError, match="damaged"):
        quiet(pc.open_input, layer, "L1 layer")


def test_whole_run_stops_on_zeros(tmp_path):
    r, l1 = small_raster(tmp_path, "l1.shp", driver="ESRI Shapefile")
    zero(l1, offsets(l1)[1][0])
    code, txt = exits(pc.main, ["--raster", str(r), "--l1", str(l1), "--out", str(tmp_path / "o.gpkg")])
    assert code == 2 and "l1.shp is damaged" in txt and "RESULT: NOT OK" in txt and "Traceback" not in txt


def test_geopackage_with_zeros_stops(tmp_path):
    p = save(tmp_path / "a.gpkg", [B(i, 0, i + 1, 200) for i in range(3000)], **GP)
    assert quiet(pc.open_input, p, "L1 layer") == (p, "")
    zero(p, p.stat().st_size // 4096 // 2 * 4096)
    with pytest.raises(pc.UserError, match="a.gpkg is damaged"):
        quiet(pc.open_input, p, "L1 layer")


def test_good_files_are_not_accused(tmp_path):
    hole = shapely.Polygon(B(0, 0, 100, 100).exterior.coords, [B(10, 10, 20, 20).exterior.coords])
    at0 = [shapely.box(-1, -1, 0, 0), shapely.box(0, 0, 1, 1), shapely.Polygon([(0, 0), (0, 2), (2, 2), (0, 0)])]
    flat = [shapely.force_3d(shapely.Point(5e5, 1e5).buffer(900, quad_segs=200), 0.0)] * 3                  # all heights are 0
    many = [shapely.MultiPolygon([B(0, 0, 9, 9), B(20, 0, 29, 9)]), None, hole]
    for k, (g, crs, kind) in enumerate(((at0, "EPSG:4326", "Polygon"), (flat, CRS, "Polygon Z"), (many, CRS, "MultiPolygon"), ([None], CRS, "Polygon"),
                                        ([], CRS, "Polygon"))):
        for ext in (".shp", ".gpkg"):
            p = tmp_path / f"g{k}{ext}"
            pyogrio.raw.write(str(p), geometry=shapely.to_wkb(np.array(g, dtype=object)), field_data=[np.arange(len(g))], fields=["n"],
                              geometry_type=kind, crs=crs, driver=pc.driver_of(p))
            assert quiet(pc.open_input, p, "report") == (p, ""), p


# ----------------------------------------------------------------
def test_geopackage_left_open_is_not_touched(clean):          # noqa: F811
    d, inp, _ = clean
    f = save(d / "in" / "f.gpkg", [B(0, 0, 200, 90), B(0, 90, 200, 100)], fields={"predicted": np.array([81, 81], np.int32)},
             layer="f", **GP) if (d / "in").mkdir() is None else None
    db = sqlite3.connect(f)
    db.execute("pragma journal_mode=wal")
    for (t,) in db.execute("select name from sqlite_master where type='trigger'").fetchall():
        db.execute(f'drop trigger "{t}"')
    db.commit()
    db.execute("pragma wal_checkpoint(truncate)")
    db.execute("update f set predicted = 82 where fid = 2")          # an edit that is only in the -wal file
    db.commit()
    before = {q.name: q.read_bytes() for q in (d / "in").iterdir()}
    assert len(before["f.gpkg-wal"]) > 0
    keep = {n: b for n, b in before.items()}
    db.close()
    for q in (d / "in").iterdir():
        q.unlink()
    for n, b in keep.items():                                        # as a program that was killed leaves it
        (d / "in" / n).write_bytes(b)
    code, txt = cli(["--final", f, "--l1", inp["l1"], "--previous", inp["prev"], "--cloud", inp["cloud"], "--out", d / "o.gpkg",
                     "--workers", "2", "--utm", "31N"])
    assert code == 0 and "1 polygon / 0.494 acres of class 82 in FINAL" in txt
    assert "was changed while" not in txt and txt.count("NOTE: f.gpkg is open in another program") == 1
    assert {q.name: q.read_bytes() for q in (d / "in").iterdir()} == before


# ----------------------------------------------------------------
def open_ring(g):
    """The WKB of a polygon without the closing point of its shell."""
    w = shapely.to_wkb(g)
    n, = struct.unpack_from("<I", w, 9)
    return w[:9] + struct.pack("<I", n - 1) + w[13:13 + 16 * (n - 1)]


def raw_layer(p, wkb):
    pyogrio.raw.write(str(p), geometry=np.array(wkb, dtype=object), field_data=[], fields=[], geometry_type="Unknown", crs=CRS,
                      driver=pc.driver_of(p))
    return p


@pytest.mark.parametrize("ext", [".gpkg", ".geojson"])
def test_ring_that_is_not_closed_is_closed(tmp_path, ext):
    """The same result with every shapely version."""
    a, b = B(0, 0, 200, 100), B(0, 100, 200, 200)
    if ext == ".geojson":
        a, b = pc.project_geoms(np.array([a, b], dtype=object), CRS, 4326)
    p = tmp_path / f"l1{ext}"
    pyogrio.raw.write(str(p), geometry=np.array([shapely.to_wkb(a), open_ring(b)], dtype=object), field_data=[], fields=[],
                      geometry_type="Unknown", crs="EPSG:4326" if ext == ".geojson" else CRS, driver=pc.driver_of(p))
    f = save(tmp_path / "f.gpkg", [B(0, 0, 200, 50)], **GP)
    res, txt = run(f, p, tmp_path / "o.gpkg", utm="31N")
    assert abs(res["acres81"] + res["acres82"] - 40000 / AC) < 1e-3
    assert "FIXED: L1: shapes with problems -> 1 open polygon outline closed" in txt
    assert "null" not in txt and not [x for x in warnings_of(txt) if "cannot be read" in x]


def test_closing_rings_and_lost_shapes():
    p = B(0, 0, 10, 10)
    two = struct.pack("<BIIIdddd", 1, 3, 1, 2, 0, 0, 5, 5)                                  # an outline of two points
    good = shapely.to_wkb(p)
    hole = good[:5] + struct.pack("<I", 2) + good[9:] + two[9:]                              # a good shell, a hole of two points
    multi = struct.pack("<BII", 1, 6, 2) + good + open_ring(B(20, 0, 30, 10))
    z = shapely.to_wkb(shapely.force_3d(p, 7.0), output_dimension=3, flavor="iso")
    z = z[:9] + struct.pack("<I", 4) + z[13:-24]
    curve = struct.pack("<BII", 1, 10, 0) + b"xx"
    g, n = pc.from_wkb_safe(np.array([good, None, open_ring(p), hole, multi, z, curve, good[:40]], dtype=object))
    assert (int(n), n.lost) == (6, 2) and [shapely.is_missing(x) for x in g] == [False, True, False, False, False, False, True, True]
    assert [round(float(x)) for x in shapely.area(g[[0, 2, 3, 4, 5]])] == [100, 100, 100, 200, 100]
    rep = {"unreadable": n}
    parts, _ = pc.clean_polygons(g, 1, rep)
    assert len(parts) == 6 and rep["null"] == 1 and rep["unreadable"] == 2 and rep["unclosed"] == 4
    _, txt = quiet(pc.say_repairs, "L1", rep)
    assert "WARNING: L1: 2 shapes cannot be read and are left out. Their land is missing" in txt and "FIXED: L1" in txt
    pc.take_fixed()


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
