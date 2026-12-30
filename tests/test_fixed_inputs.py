"""Input problems the tools fix by themselves: every test gives a bad input and expects one FIXED line and the same
result as with the clean input (synthetic coordinates only). Run: python -m pytest -q tests/test_fixed_inputs.py"""
import json
import os
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import numpy as np
import openpyxl
import pyogrio.raw
import pytest
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402
import preprocess_classified as pc  # noqa: E402
import test_field_sheet as tf  # noqa: E402
import test_harvest_stats_excel as th  # noqa: E402
from test_cloud_and_checks import case, classed, cli, run, warnings_of  # noqa: E402
from test_postprocess_remaining import CRS, B, quiet, read_out, write  # noqa: E402


def fixes(txt):
    return [x for x in txt.splitlines() if x.startswith("FIXED:")]


def save(path, geoms, crs=CRS, fields=None, **kw):
    fields = fields or {}
    pyogrio.raw.write(str(path), geometry=shapely.to_wkb(np.array(geoms, dtype=object)), field_data=list(fields.values()),
                      fields=list(fields), geometry_type="Polygon", crs=crs, **dict(dict(driver="ESRI Shapefile"), **kw))
    return path


def result(path):
    g, cls, _ = read_out(path)
    return sorted((int(c), shapely.to_wkb(shapely.normalize(x))) for x, c in zip(g, cls))


def test_rebuilding_a_shx_leaves_other_shapefiles_alone():
    d = Path(tempfile.mkdtemp())
    a, b = save(d / "a.shp", [B(0, 0, 10, 10)]), save(d / "b.shp", [B(0, 0, 10, 10)])
    a.with_suffix(".shx").unlink()
    before = b.with_suffix(".shx").stat().st_mtime_ns
    time.sleep(0.05)
    q, _ = quiet(pc.open_input, a, "L1")
    assert q.with_suffix(".shx").is_file() and q.parent != d and not a.with_suffix(".shx").exists()
    pc.vector_info(b)
    assert b.with_suffix(".shx").stat().st_mtime_ns == before


@pytest.fixture
def clean():
    d = Path(tempfile.mkdtemp())
    l1, f2, r1 = case(d)
    cl = write(d / "cloud.gpkg", [B(50, 50, 120, 180)])
    _, txt = run(f2, l1, d / "clean.gpkg", prev=r1, cloud=cl)
    assert not fixes(txt) and "Fixed  " not in txt                         # good inputs: nothing is fixed or said
    return d, dict(final=f2, l1=l1, prev=r1, cloud=cl), result(d / "clean.gpkg")


def same(clean, text, n=1, out="o.gpkg", **bad):
    d, inp, want = clean
    res, txt = run(**dict(inp, **bad), out=d / out)
    assert len(fixes(txt)) == n and text in " ".join(fixes(txt)), txt
    assert result(res["written"]) == want
    assert f"Fixed       : {n} input problem" in txt
    return res, txt


def zipped(d, name, files, folder=""):
    with zipfile.ZipFile(d / name, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(f, folder + Path(f).name)
    return d / name


# ---------------------------------------------------------------- the file itself
def test_zip_is_unpacked(clean):
    d = clean[0]
    (d / "s").mkdir()
    save(d / "s" / "f2.shp", [B(0, 0, 200, 100)])
    z = zipped(d, "f2.zip", sorted((d / "s").iterdir()), "../../up/")               # folders in the zip are never used
    same(clean, "is a zip file", final=z)
    assert len(list((d / "o_work" / "inputs").glob("f2_*/f2.shp"))) == 1 and not (d.parent / "up").exists()
    assert not (d / "f2_unzipped").exists()
    same(clean, "is a zip file", final=z, out="again.gpkg")
    two = zipped(d, "two.zip", [clean[1]["l1"], clean[1]["final"]])
    with pytest.raises(pc.UserError, match="holds 2 layers"):
        quiet(ppr.run, two, clean[1]["l1"], d / "x.gpkg")
    (d / "bad.zip").write_bytes(b"no zip")
    with pytest.raises(pc.UserError, match="cannot be opened as a zip"):
        quiet(ppr.run, d / "bad.zip", clean[1]["l1"], d / "x.gpkg")


def test_side_file_missing_ending_and_missing_shx(clean):
    d = clean[0]
    p = save(d / "layer.shp", [B(0, 0, 200, 100)])
    same(clean, "is only a side file", final=p.with_suffix(".dbf"), out="a.gpkg")
    same(clean, "without its file ending", final=d / "layer", out="b.gpkg")
    p.with_suffix(".shx").unlink()
    same(clean, "has no .shx file", final=p, out="c.gpkg")


def test_only_polygon_layer_of_several(clean):
    d = clean[0]
    p = save(d / "many.gpkg", [B(0, 0, 200, 100)], driver="GPKG", layer="fields")
    pyogrio.raw.write(str(p), geometry=np.array([shapely.to_wkb(shapely.Point(500000, 100000))], dtype=object),
                      field_data=[], fields=[], geometry_type="Point", crs=CRS, driver="GPKG", layer="points", append=True)
    same(clean, "its only layer with polygons, 'fields', is used", final=p)


# ---------------------------------------------------------------- coordinate system
def test_missing_and_wrong_crs(clean):
    d = clean[0]
    same(clean, "no coordinate system (.prj missing)", final=save(d / "noprj.shp", [B(0, 0, 200, 100)], crs=None), out="a.gpkg")
    same(clean, "its coordinates are metres", final=save(d / "deg.shp", [B(0, 0, 200, 100)], crs="EPSG:4326"), out="b.gpkg")
    away = save(d / "away.shp", [shapely.box(9e6, 9e6, 9.1e6, 9.1e6)], crs=None)          # fits nothing: no guess
    with pytest.raises(pc.UserError):
        quiet(ppr.run, away, clean[1]["l1"], d / "x.gpkg")


# ---------------------------------------------------------------- previous report and cloud
def test_previous_with_text_classes_other_field_and_copies(clean):
    d, inp, _ = clean
    g, c, _ = read_out(inp["prev"])
    g = shapely.transform(shapely.from_wkb(pyogrio.raw.read(str(inp["prev"]))[2]), lambda x: x)
    kw = dict(crs="EPSG:4326", driver="GPKG")
    text = save(d / "t.gpkg", g, fields={"predicted": np.array([f"{int(x)}.0" for x in c], dtype=object)}, **kw)
    same(clean, "stores its classes as text", prev=text, out="a.gpkg")
    other = save(d / "g.gpkg", g, fields={"gridcode": c.astype(np.int32), "no": np.arange(len(g))}, **kw)
    same(clean, "its field 'gridcode' is used", prev=other, out="b.gpkg")
    twice = save(d / "w.gpkg", list(g) + list(g), fields={"predicted": np.r_[c, c].astype(np.int32)}, **kw)
    _, txt = same(clean, "2 polygons twice", prev=twice, out="c.gpkg")
    assert not warnings_of(txt)
    both = save(d / "b.gpkg", g, fields={"a": c.astype(np.int32), "b": c.astype(np.int32)}, **kw)      # two fit: no guess
    with pytest.raises(pc.UserError, match="has no field 'predicted'"):
        quiet(ppr.run, inp["final"], inp["l1"], d / "x.gpkg", prev=both)


def test_empty_cloud_and_report_given_as_cloud(clean):
    d, inp, _ = clean
    _, _ = run(inp["final"], inp["l1"], d / "nocloud.gpkg", prev=inp["prev"])
    empty = save(d / "none.shp", [])
    res, txt = run(inp["final"], inp["l1"], d / "a.gpkg", prev=inp["prev"], cloud=empty)
    assert "goes on without cloud" in fixes(txt)[0] and result(d / "a.gpkg") == result(d / "nocloud.gpkg")
    rep = classed(d / "rep.gpkg", [B(0, 0, 50, 50), B(0, 180, 50, 200), B(50, 50, 120, 180)], [81, 82, 232])
    _, txt = run(inp["final"], inp["l1"], d / "b.gpkg", cloud=rep)
    assert "only its 1 cloud polygon (232) is used" in " ".join(fixes(txt))
    run(inp["final"], inp["l1"], d / "c.gpkg", cloud=write(d / "one.gpkg", [B(50, 50, 120, 180)]))
    assert result(d / "b.gpkg") == result(d / "c.gpkg")
    rep = classed(d / "rep2.gpkg", [B(0, 0, 50, 50), B(0, 180, 50, 200)], [81, 82])
    with pytest.raises(pc.UserError, match="is a harvest report .* not a cloud layer"):
        quiet(ppr.run, inp["final"], inp["l1"], d / "x.gpkg", cloud=rep)


def test_cloud_with_a_left_over_class(clean):
    """'predicted' = 81 in a cloud file is a harvest report: stop. 0 and 232 beside each other: a WARNING, all is cloud."""
    d, inp, want = clean
    c = [B(50, 50, 120, 100), B(50, 100, 120, 180)]
    with pytest.raises(ppr.UserError, match="is a harvest report"):
        run(inp["final"], inp["l1"], d / "x.gpkg", prev=inp["prev"], cloud=classed(d / "c81.gpkg", c, [81, 81]))
    _, txt = run(inp["final"], inp["l1"], d / "a.gpkg", prev=inp["prev"], cloud=classed(d / "c0.gpkg", c, [0, 232]))
    assert len(warnings_of(txt)) == 1 and "All its polygons are taken as cloud" in txt
    want = run(inp["final"], inp["l1"], d / "b.gpkg", prev=inp["prev"], cloud=write(d / "c.gpkg", c))
    assert result(d / "a.gpkg") == result(d / "b.gpkg")


def test_incremental_l1_is_no_warning(clean):
    d, inp, _ = clean
    _, txt = run(inp["final"], write(d / "rest.gpkg", [B(0, 0, 200, 150)]), d / "i.gpkg", prev=inp["prev"])
    assert not warnings_of(txt) and txt.count("an incremental report") == 1


def test_large_cloud_is_a_warning(clean):
    d, inp, _ = clean
    _, txt = run(inp["final"], inp["l1"], d / "c.gpkg", prev=inp["prev"], cloud=write(d / "c60.gpkg", [B(0, 0, 200, 120)]))
    assert len(warnings_of(txt)) == 2 and "the cloud covers 60.0 % of L1" in txt and "of the remaining cane (100.0 %) become cloud" in txt


# ---------------------------------------------------------------- output, lock, difficult shapes
def test_output_that_cannot_be_used(clean, monkeypatch):
    d, inp, _ = clean
    before = Path(inp["cloud"]).read_bytes()
    res, _ = same(clean, "would replace the cloud file", out="cloud.gpkg")
    assert Path(res["written"]).name == "cloud_new.gpkg" and Path(inp["cloud"]).read_bytes() == before
    same(clean, "the output folder new does not exist", out="new/o.gpkg")
    monkeypatch.setattr(pc, "locked_outputs", lambda out: ["o.gpkg"])
    res, _ = same(clean, "is open in another program", out="lock.gpkg")
    assert Path(res["written"]).name.startswith("lock_new_") and not (d / "lock.gpkg").exists()


def test_result_too_large_for_a_shapefile(clean, monkeypatch):
    monkeypatch.setattr(pc, "SHP_LIMIT", 10)
    res, _ = same(clean, "too large for a shapefile", out="big.shp")
    assert Path(res["written"]).name == "big.gpkg"


def test_disk_too_small_for_the_result_is_said_before_writing(clean, monkeypatch):
    d, inp, _ = clean
    real = ppr._room_for

    def full(source, target):
        with monkeypatch.context() as m:
            m.setattr(ppr.shutil, "disk_usage", lambda p: type("U", (), {"free": 10, "total": 10, "used": 0})())
            return real(source, target)
    monkeypatch.setattr(ppr, "_room_for", full)
    with pytest.raises(pc.UserError, match="only the writing is left"):
        run(**inp, out=d / "full.gpkg")
    assert not (d / "full.gpkg").exists()


def test_lock_of_a_dead_or_reused_process_number(clean):
    d = clean[0]
    run(**clean[1], out=d / "o.gpkg")
    w = d / "o_work"
    (w / pc.LOCK).write_text(json.dumps({"pid": 2 ** 22 + 12345, "started": "x"}))
    same(clean, "still locked by a run that ended early")
    now = lambda t: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))          # noqa: E731
    assert pc._started_later({"pid": os.getpid(), "started": now(time.time() - 9e6)})      # number given to a later program
    assert not pc._started_later({"pid": os.getpid(), "started": now(time.time())})


def test_difficult_shape_is_cut_on_a_grid():
    ppr.take_retries()

    def op(a, b, grid_size=None):
        if grid_size is None or grid_size < 0.005:                               # fails until the coarsest grid
            raise shapely.errors.GEOSException("TopologyException")
        return shapely.intersection(a, b, grid_size=grid_size)
    a, b = np.array([B(0, 0, 10, 10)]), np.array([B(5, 0, 20, 10)])
    assert abs(shapely.area(ppr._overlay(op, a, b, 0.001))[0] - 50) < 1e-6
    assert ppr.take_retries() == 1 and ppr.take_retries() == 0


def test_flags_fix_the_same_problems(clean):
    d, inp, want = clean
    (d / "s").mkdir()
    save(d / "s" / "f2.shp", [B(0, 0, 200, 100)], crs=None)
    z = zipped(d, "f2.zip", sorted((d / "s").iterdir()))
    code, txt = cli(["--final", z, "--l1", inp["l1"], "--previous", inp["prev"], "--cloud", inp["cloud"], "--out",
                     d / "sub" / "o.gpkg", "--utm", "31N", "--workers", "2", "--max-memory-gb", "2"])
    assert code == 0 and len(fixes(txt)) == 3 and "Fixed       : 3 input problems" in txt, txt
    assert result(d / "sub" / "o.gpkg") == want


# ---------------------------------------------------------------- Tool 3
def test_tool3_fixes_its_inputs(tmp_path):
    bp, crops = th.boundary(tmp_path / "b.gpkg"), th.crop_squares()
    cls = np.array(th.harvest_classes(crops, th.step_rule(700)))
    (tmp_path / "s").mkdir()
    good = save(tmp_path / "s" / "r.shp", crops, fields={"predicted": cls.astype(np.int32)})
    _, txt, o = th.run(tmp_path, bp, ["region", "block"], good, "2026-01-10", "good.xlsx")
    want = th.stats_table(o)[:2]
    assert not fixes(txt)
    noprj = save(tmp_path / "noprj.shp", crops, crs=None, fields={"predicted": cls.astype(np.int32)})
    grid = save(tmp_path / "grid.shp", crops, fields={"gridcode": cls.astype(np.int32)})
    z = zipped(tmp_path, "r.zip", sorted((tmp_path / "s").iterdir()))
    for k, (rep, msg) in enumerate(((noprj, "no coordinate system"), (grid, "its field 'gridcode' is used"),
                                    (z, "is a zip file"))):
        _, txt, o = th.run(tmp_path, bp, ["region", "block"], rep, "2026-01-10", f"o{k}.xlsx")
        assert len(fixes(txt)) == 1 and msg in fixes(txt)[0] and "1 input problem" in txt, txt
        assert th.stats_table(o)[:2] == want


def test_tool3_takes_the_right_one_of_two_swapped_workbooks(tmp_path):
    bp, crops = th.boundary(tmp_path / "b.gpkg"), th.crop_squares()
    fp = tf.field_layer(tmp_path / "fields.gpkg", id_name="cane_ID")
    r1 = th.report(tmp_path / "r1.gpkg", crops, th.harvest_classes(crops, th.step_rule(400)))
    r2 = th.report(tmp_path / "r2.gpkg", crops, th.harvest_classes(crops, th.step_rule(800)))
    _, _, unit = th.run(tmp_path, bp, ["region", "block"], r1, "2026-01-05", "Field_wise.xlsx")
    _, _, field = th.run(tmp_path, fp, ["cane_ID"], r1, "2026-01-05", "Boundary_wise.xlsx")
    _, _, good = th.run(tmp_path, bp, ["region", "block"], r2, "2026-01-15", "good.xlsx", unit)
    _, txt, got = th.run(tmp_path, bp, ["region", "block"], r2, "2026-01-15", "got.xlsx", field)
    assert len(fixes(txt)) == 1 and "Field_wise.xlsx next to it is used" in fixes(txt)[0]
    assert th.stats_table(got)[:2] == th.stats_table(good)[:2]
    openpyxl.load_workbook(got)


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
