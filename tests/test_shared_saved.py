"""The saved file: measured, repaired and measured again (Tool 1 projection, Tool 2 repair, --check of a finished
layer). Synthetic data only. Run: python -m pytest -q tests/test_shared_saved.py"""
import re
import sys
from pathlib import Path

import numpy as np
import pyogrio.raw
import pytest
import rasterio
import shapely
from rasterio.transform import from_origin

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402
import preprocess_classified as pc  # noqa: E402
from output_checks import assert_clean_output  # noqa: E402
from test_cloud_and_checks import base_args, by_class, cli  # noqa: E402
from test_fixed_inputs import clean, fixes, result, save  # noqa: E402,F401,F811
from test_postprocess_remaining import ACRE, CRS, B, write  # noqa: E402
from test_units_geometry_formats import exits, quiet  # noqa: E402

DEG = "EPSG:4326"
GP = dict(driver="GPKG")


# ---------------------------------------------------------------- Tool 1
def test_tool1_measures_the_saved_file(tmp_path, monkeypatch):
    rng = np.random.default_rng(5)
    arr = np.where(rng.random((300, 300)) > 0.45, 1, 4).astype(np.uint8)               # corners touch everywhere
    with rasterio.open(tmp_path / "r.tif", "w", driver="GTiff", height=300, width=300, count=1, dtype="uint8", crs=CRS,
                       transform=from_origin(500000, 103000, 10, 10)) as o:
        o.write(arr, 1)
    l1 = write(tmp_path / "l1.gpkg", [B(0, 0, 3000, 3000)])
    args = ["--raster", str(tmp_path / "r.tif"), "--l1", str(l1), "--no-filter", "--keep-slivers", "--workers", "2",
            "--max-memory-gb", "1", "--out"]
    code, txt = exits(pc.main, args + [str(tmp_path / "o.gpkg")])
    line = next(x for x in txt.split("Area check")[1].splitlines() if "Difference" in x)
    assert code == 0 and line.endswith(" EQUAL") and "NOT EQUAL" not in txt
    got = assert_clean_output(tmp_path / "o.gpkg")
    saved = float(re.search(r"In the saved file\s+([\d,.]+)", txt).group(1).replace(",", ""))
    assert abs(saved - (arr == 1).sum() * 100 / ACRE) < 0.01, got
    # a file that lost land while it was written is found
    real = pc.write_vector

    def loses_one(path, wkb, data, *a):
        return real(path, np.concatenate([wkb[:-1], pc.to_wkb(shapely.buffer(shapely.from_wkb(wkb[-1:]), -1e-5))]), data, *a)
    monkeypatch.setattr(pc, "write_vector", loses_one)
    code, txt = exits(pc.main, args + [str(tmp_path / "bad.gpkg")])
    assert code == 3 and "NOT EQUAL" in txt and "RESULT: NOT OK" in txt


def test_project_safe_keeps_the_ground():
    """A polygon that crosses itself after the projection keeps its area; all others are the plain projection."""
    ok = B(0, 0, 100, 100)
    bow = shapely.Polygon([(500200, 100000), (500300, 100000), (500300, 100100), (500250, 100000.0000001), (500200, 100100)])
    g = np.array([ok, bow, B(400, 0, 500, 100)], dtype=object)
    m2 = shapely.area(g)
    rep = {}
    new, area = pc.project_safe(g, m2, CRS, CRS, 1, rep)
    plain = pc.project_geoms(g, CRS, DEG)
    assert shapely.equals_exact(new[0], plain[0], 0) and shapely.equals_exact(new[-1], plain[-1], 0)
    assert abs(pc.area_m2(pc.repair(new), DEG, CRS).sum() - m2.sum()) < 0.05 and abs(area.sum() - m2.sum()) < 0.05


# ---------------------------------------------------------------- Tool 2
def damage(monkeypatch, change):
    """write_output, and the file it wrote is changed afterwards: change(polygons, classes, areas) -> the same three."""
    real = ppr.write_output

    def broken(*a, **k):
        res, written, note = real(*a, **k)
        w, c, ar = ppr.read_saved(written, pc.get_unit(None))
        g, c, ar = change(shapely.from_wkb(w), c, ar)
        Path(written).unlink()
        pc.write_vector(written, pc.to_wkb(np.array(g, dtype=object)), [np.array(c, np.int32), np.array(ar, float)],
                        ["predicted", "area_ac"], pc.driver_of(written), Path(written).stem, False)
        pc.finish_vector(written, pc.driver_of(written))
        res.update(ppr.saved_numbers(written, pc.get_unit(None), pc.pyproj.CRS(CRS)))
        return res, written, note
    monkeypatch.setattr(ppr, "write_output", broken)


def areas(path):
    return {c: round(sum(x.area for x in v), 1) for c, v in by_class(path).items()}


def go(clean, out):          # noqa: F811
    d, inp, _ = clean
    return cli(base_args(inp["final"], inp["l1"], inp["prev"]) + ["--cloud", inp["cloud"], "--out", d / out])


@pytest.mark.parametrize("what", ["gap", "double", "outside", "class82", "class232"])
def test_damaged_file_is_repaired(clean, monkeypatch, what):          # noqa: F811
    d, _, _ = clean
    want = areas(d / "clean.gpkg")

    def change(g, c, a):
        g, c, a = list(g), list(c), list(a)
        i = c.index(82)
        if what == "gap":
            del g[i], c[i], a[i]
        elif what == "double":                                     # 81 pushed 5 m over its neighbours
            k = c.index(81)
            g[k] = shapely.intersection(shapely.buffer(g[k], 5 / 111_320, join_style="mitre"), shapely.union_all(g))
        elif what == "outside":
            g.append(pc.project_geoms(np.array([B(200, 0, 250, 50)], dtype=object), CRS, DEG)[0])
            c.append(81)
            a.append(0.618)
        else:
            c[c.index(int(what[5:]))] = 81
        return g, c, a
    damage(monkeypatch, change)
    code, txt = go(clean, "o.gpkg")
    say = {"gap": "of L1 had no polygon in the saved layer", "double": "counted twice in the saved file", "outside":
           "lay outside L1", "class82": "harvested before had another class", "class232": "under the cloud had another class"}
    assert code == 0 and say[what] in " ".join(fixes(txt)), txt
    assert "NOT EQUAL" not in txt and "NOT OK" not in txt
    assert_clean_output(d / "o.gpkg")
    got = areas(d / "o.gpkg")
    # an overlap goes to 81 between classes, then the previous report and the cloud take back what is theirs
    if what == "class82":                       # the whole 82 was called 81: only what was harvested before is known
        old = by_class(clean[1]["prev"])[82]
        assert fixes(txt) and abs(got[82] - sum(x.area for x in old)) < 1 and abs(sum(got.values()) - 40000) < 1
        return
    slack = 1200 if what == "double" else 1
    assert all(abs(got[c] - want[c]) < slack for c in want) and abs(sum(got.values()) - 40000) < 1, (got, want)
    before, after = result(d / "clean.gpkg"), result(d / "o.gpkg")
    if what == "gap":
        assert len(set(before) & set(after)) >= len(before) - 1           # all others with the same bytes


def test_what_cannot_be_repaired_is_named_with_places(clean, monkeypatch):          # noqa: F811
    d, _, _ = clean
    damage(monkeypatch, lambda g, c, a: (list(g)[1:], list(c)[1:], list(a)[1:]))
    monkeypatch.setattr(ppr, "write_layer", lambda lay, wkb, col, out, *a: (pc.geometry_check(out), out, None))     # writing fails to help
    code, txt = go(clean, "o.gpkg")
    w = [x for x in txt.splitlines() if x.startswith("WARNING: the saved file is still not right")]
    assert code == ppr.EXIT_NOT_EQUAL and len(w) == 1 and re.search(r"acres at \d+\.\d{5}, \d+\.\d{5} \(no polygon\)", w[0])


# ---------------------------------------------------------------- --check of a layer that was edited by hand
def finished(d):
    """40 cells of 50 x 50 m in 4 classes of rows, made as a finished layer; L1, previous report and cloud beside it."""
    cells = [B(50 * i, 50 * j, 50 * i + 50, 50 * j + 50) for j in range(4) for i in range(10)]
    cls = [82] * 10 + [82] * 5 + [81] * 5 + [81] * 10 + [232] * 3 + [81] * 7
    g = pc.project_geoms(np.array(cells, dtype=object), CRS, DEG)
    l1 = write(d / "l1.gpkg", [B(0, 0, 500, 200)])
    prev = save(d / "prev.gpkg", cells, fields={"predicted": np.array([82] * 10 + [81] * 30, np.int32)}, **GP)
    cloud = write(d / "cloud.gpkg", [B(0, 150, 150, 200)])
    return cells, cls, g, l1, prev, cloud


def layer(path, g, cls, **kw):
    return save(path, g, crs=DEG, fields={"predicted": np.array(cls, np.int32), "area_ac": np.full(len(g), 0.618),
                                          "owner": np.array(["x"] * len(g), dtype=object)}, **dict(GP, **kw))


def check(d, name, l1, *more):
    return cli(["--check", d / name, "--l1", l1, "--utm", "31N", *more])


def test_good_layer_needs_nothing(tmp_path):
    cells, cls, g, l1, prev, cloud = finished(tmp_path)
    layer(tmp_path / "f.gpkg", g, cls)
    code, txt = check(tmp_path, "f.gpkg", l1, "--previous", prev, "--cloud", cloud)
    assert code == 0 and "RESULT: OK" in txt and not fixes(txt) and "WARNING" not in txt, txt
    assert "nothing had to be repaired" in txt and not list(tmp_path.glob("*_checked*"))


@pytest.mark.parametrize("ext", [".gpkg", ".shp"])
def test_deleted_and_moved_polygons(tmp_path, ext):
    cells, cls, g, l1, prev, cloud = finished(tmp_path)
    keep = [i for i in range(40) if i not in (1, 4, 6, 9)]                             # 4 polygons of 82 deleted
    h = [g[i] for i in keep]
    k = keep.index(27)                                                                 # an 81 moved 20 m over its neighbour
    h[k] = pc.project_geoms(np.array([shapely.transform(cells[27], lambda c: c + [20, 0])], dtype=object), CRS, DEG)[0]
    f = layer(tmp_path / f"f{ext}", h, [cls[i] for i in keep], driver="GPKG" if ext == ".gpkg" else "ESRI Shapefile")
    before = f.read_bytes()
    code, txt = check(tmp_path, f.name, l1, "--previous", prev, "--cloud", cloud)
    out = tmp_path / f"f_checked{ext}"
    say = " ".join(fixes(txt))
    assert f.read_bytes() == before and out.is_file() and "covered twice" in say and "put back: 82 from the previous report" in say
    a = areas(out)
    assert a[82] == 15 * 2500 and a[232] == 3 * 2500 and abs(a[81] - (22 * 2500 - 20 * 50)) < 1
    w = [x for x in txt.splitlines() if x.startswith("WARNING:")]                       # the strip it left behind: no guess
    assert code == ppr.EXIT_NOT_EQUAL and len(w) == 1 and "no class is known" in w[0] and "0.247 acres at" in w[0], txt
    assert "RESULT: NOT OK: 0.247 acres less than L1" in txt
    old, new = pyogrio.raw.read(str(f), columns=[])[2], set(pyogrio.raw.read(str(out), columns=[])[2])
    assert sum(w in new for w in old) >= len(old) - 3                                   # the others with the same bytes
    assert_clean_output(out)


def test_lost_82_rows_without_shape_and_without_class(tmp_path):
    cells, cls, g, l1, prev, cloud = finished(tmp_path)
    cls = list(cls)
    cls[2] = 81                                              # harvested before, now 81
    cls[31] = 82                                             # under the cloud, not harvested before
    wkb = shapely.to_wkb(np.array(list(g) + [None], dtype=object))
    val = np.array([float(c) for c in cls] + [82.0])
    val[3] = np.nan                                          # harvested before, class deleted
    pyogrio.raw.write(str(tmp_path / "f.gpkg"), geometry=wkb, field_data=[val], fields=["predicted"], geometry_type="Polygon",
                      crs=DEG, driver="GPKG", layer="f")
    code, txt = check(tmp_path, "f.gpkg", l1, "--previous", prev, "--cloud", cloud, "--out", tmp_path / "c.gpkg")
    say = " ".join(fixes(txt))
    assert "1.236 acres harvested before had another class in 2 places" in say and "0.618 acres under the cloud had another class" in say
    assert "1 row of the layer has no shape" in say and "1 polygon of the layer (0.618 acres) has nothing in the field 'predicted'" in txt
    assert code == 0 and "RESULT: OK WITH WARNINGS" in txt, txt
    assert areas(tmp_path / "c.gpkg") == {81: 22 * 2500.0, 82: 15 * 2500.0, 232: 3 * 2500.0}


@pytest.mark.parametrize("ext", [".gpkg", ".shp", ".geojson"])
def test_the_copy_keeps_every_field(tmp_path, ext):
    """Text, whole numbers, decimals, dates and empty values: kept by every polygon that was in the layer, also by one that
    was cut or got another class; land that is put back has none."""
    cells, cls, g, l1, prev, cloud = finished(tmp_path)
    cls = list(cls)
    cls[2] = 81                                              # harvested before: it gets 82 again
    keep = [i for i in range(40) if i != 25]                 # deleted, not harvested before: no class is known, not put back
    keep.remove(1)                                           # deleted 82: put back
    n = len(keep)
    day = np.array(["2026-01-05"] * n, dtype="datetime64[ms]")
    day[3] = np.datetime64("NaT")
    f = {"owner": np.array([None if i == 7 else f"\u0e0a{i}" for i in keep], dtype=object), "PREDICTED": np.array([cls[i] for i in keep], np.int32),
         "row_no": np.array(keep, np.int64), "kg": np.array([np.nan if i == 8 else i / 7 for i in keep]), "day": day,
         "area_rai": np.full(n, 9.0), "area_ac": np.full(n, 0.618)}
    src = save(tmp_path / "f.gpkg", [g[i] for i in keep], crs=DEG, fields=f, **GP)
    code, txt = check(tmp_path, "f.gpkg", l1, "--previous", prev, "--cloud", cloud, "--out", tmp_path / f"c{ext}")
    out = tmp_path / f"c{ext}"
    meta, _, wkb, data = pyogrio.raw.read(str(out))
    names = [str(x) for x in meta["fields"]]
    assert names == ["owner", "predicted", "row_no", "kg", "day", "area_rai", "area_ac"] and "not the other fields" not in txt, txt
    d = dict(zip(names, data))
    old = {float(k): i for i, k in enumerate(d["row_no"]) if k == k and k is not None}
    assert sorted(old) == keep                                                            # every polygon with its row
    for i in keep:
        k = old[i]
        assert d["owner"][k] == (None if i == 7 else f"\u0e0a{i}")
        assert np.isnan(d["kg"][k]) if i == 8 else d["kg"][k] == pytest.approx(i / 7, abs=1e-12)
        assert np.isnat(np.datetime64(d["day"][k])) if i == keep[3] else str(d["day"][k])[:10].replace("/", "-") == "2026-01-05"
        assert d["predicted"][k] == (82 if i == 2 else cls[i])
    new = [k for k in range(len(wkb)) if k not in old.values()]
    assert len(new) == 1 and d["predicted"][new[0]] == 82 and d["owner"][new[0]] is None and np.isnan(d["kg"][new[0]])
    assert np.allclose(d["area_rai"], 2500 / 1600, atol=0.002) and np.allclose(d["area_ac"], 0.618, atol=0.001)      # measured again
    assert src.is_file()


def test_wrong_use(tmp_path):
    cells, cls, g, l1, prev, cloud = finished(tmp_path)
    layer(tmp_path / "f.gpkg", g, cls)
    code, _ = cli(["--check", tmp_path / "f.gpkg"])
    assert code == 2
    code, txt = check(tmp_path, "l1.gpkg", tmp_path / "f.gpkg")
    assert code == 2 and "RESULT: NOT OK" in txt


# ---------------------------------------------------------------- the land the run works on, not only the files
def incremental(d):
    """L1 = the 81 of the last report; its cloud (232) is not in L1. An older report holds more harvested land."""
    save(d / "r1.gpkg", [B(0, 0, 200, 140), B(0, 140, 200, 200)], crs=CRS, fields={"predicted": np.array([81, 82], np.int32)}, **GP)
    save(d / "r2.gpkg", [B(0, 0, 200, 100), B(0, 100, 200, 160), B(0, 160, 200, 200)], crs=CRS,
         fields={"predicted": np.array([81, 232, 82], np.int32)}, **GP)
    rest = write(d / "rest.gpkg", [B(0, 0, 200, 100)])
    return rest, write(d / "f.gpkg", [B(0, 0, 200, 80), B(0, 100, 200, 160)]), [d / "r1.gpkg", d / "r2.gpkg"]


def test_repair_and_check_keep_the_land_under_the_last_cloud(tmp_path, monkeypatch):
    """The repair and --check see the same land as the run: L1 with the land under the cloud of the last report, and the
    harvested land of all previous reports."""
    d = tmp_path
    rest, f, prevs = incremental(d)
    args = ["--final", f, "--l1", rest, "--utm", "31N", "--workers", "2", "--max-memory-gb", "2", "--previous", *prevs]
    code, txt = cli(args + ["--out", d / "good.gpkg"])
    want = areas(d / "good.gpkg")
    assert code == 0 and want == {81: 24000.0, 82: 8000.0, 232: 0}, (want, txt)         # y 140-160: harvested in the older report only
    with monkeypatch.context() as m:
        damage(m, lambda g, c, a: (list(g), [81] * len(g), list(a)))           # all harvested land lost its class
        code, txt = cli(args + ["--out", d / "bad.gpkg"])
    got = areas(d / "bad.gpkg")
    assert abs(sum(got.values()) - 32000) < 1 and got[82] >= 3999, (got, txt)     # nothing cut as "outside L1"
    assert "outside L1" not in " ".join(fixes(txt)) and "harvested before had another class" in " ".join(fixes(txt))
    base = ["--l1", rest, "--utm", "31N", "--previous", *prevs]
    code, txt = cli(["--check", d / "good.gpkg", *base])
    assert code == 0 and "outside L1" not in " ".join(fixes(txt)) and not (d / "good_checked.gpkg").exists(), txt
    g, c = [], []
    for k, v in by_class(d / "good.gpkg").items():
        g, c = g + list(v), c + [81] * len(v)
    save(d / "hand.gpkg", g, crs=CRS, fields={"predicted": np.array(c, np.int32)}, **GP)
    code, txt = cli(["--check", d / "hand.gpkg", *base])
    assert abs(areas(d / "hand_checked.gpkg")[82] - 4000) < 1, txt               # the older report is used too


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
