"""The output step that all tools share: folder, lock, name of an input, long path, disk, 2 GB, two runs (synthetic
data only). Run: python -m pytest -q tests/test_shared_output.py"""
import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402
import preprocess_classified as pc  # noqa: E402
from test_fixed_inputs import clean, fixes, same  # noqa: E402,F401
from test_postprocess_remaining import quiet, read_out  # noqa: E402
from test_units_geometry_formats import exits, small_raster  # noqa: E402

DEG = "EPSG:4326"


@pytest.fixture
def t1(tmp_path):
    r, l1 = small_raster(tmp_path, "l1.shp", driver="ESRI Shapefile")

    def go(out, *more):
        code, txt = exits(pc.main, ["--raster", str(r), "--l1", str(l1), "--out", str(out), "--workers", "2", "--max-memory-gb", "1", *more])
        return code, txt
    return tmp_path, l1, go


def test_missing_folders_are_made(t1, clean):          # noqa: F811
    d, _, go = t1
    code, txt = go(d / "a" / "b" / "o.gpkg")
    assert code == 0 and len(fixes(txt)) == 1 and "the output folder b does not exist -> it was made" in fixes(txt)[0]
    assert (d / "a" / "b" / "o.gpkg").is_file()
    same(clean, "does not exist -> it was made", out="x/y/o.gpkg")


def test_output_open_in_another_program(t1, monkeypatch):
    d, _, go = t1
    assert go(d / "o.shp")[0] == 0
    before = {p.name: p.read_bytes() for p in d.glob("o.*")}
    monkeypatch.setattr(pc, "locked_outputs", lambda out: ["o.dbf"] if Path(out).name == "o.shp" else [])
    code, txt = go(d / "o.shp")
    assert code == 0 and "already up to date" in txt and not fixes(txt)               # nothing to write: nothing is said
    code, txt = go(d / "o.shp", "--min-acres", "0.3")
    assert code == 0 and "the output o.shp is open in another program" in fixes(txt)[0]
    assert len(list(d.glob("o_new_*.shp"))) == 1 and before == {p.name: p.read_bytes() for p in d.glob("o.*")}


def test_output_with_the_name_of_an_input(t1):
    d, l1, go = t1
    before = {p.name: p.read_bytes() for p in d.glob("l1.*")}
    code, txt = go(l1)
    assert code == 0 and "the output l1.shp would replace the L1 layer -> the result is written as l1_new.shp" in fixes(txt)[0]
    assert (d / "l1_new.shp").is_file() and before == {p.name: p.read_bytes() for p in d.glob("l1.*")}
    p = d / "x.shp"
    assert pc._same_file(p, d / "x.dbf") and pc._same_file(p, d / "x") and not pc._same_file(p, d / "x.gpkg")


def test_path_too_long_for_windows(clean, monkeypatch):          # noqa: F811
    d, inp, _ = clean
    monkeypatch.setattr(pc, "WINDOWS", True)
    monkeypatch.setattr(pc, "WINDOWS_PATH", len(str(d.resolve() / "o.gpkg")) + 30)
    same(clean, "the work folder is made in the temporary folder")
    assert not (d / "o_work").exists()
    w = pc.work_folder(d.resolve() / "o.gpkg")
    assert w.is_dir() and w.is_relative_to(tempfile.gettempdir()) and ppr.made_by_this_tool(d.resolve() / "o.gpkg")
    ppr.clean_work(w, 1, remove_folder=True)
    monkeypatch.setattr(pc, "WINDOWS_PATH", 20)
    with pytest.raises(pc.UserError, match="too long for Windows"):
        quiet(ppr.run, inp["final"], inp["l1"], d / "o2.gpkg")


def test_disk(tmp_path, monkeypatch):
    pc.need_disk(10, tmp_path)
    monkeypatch.setattr(pc.shutil, "disk_usage", lambda p: type("U", (), {"free": 1000, "total": 1000, "used": 0})())
    with pytest.raises(pc.DiskSpaceError, match="2.0 KB needed|needed, "):
        pc.need_disk(2048, tmp_path, "the workbook")


def test_tool1_result_too_large_for_a_shapefile(t1, monkeypatch):
    d, _, go = t1
    assert go(d / "ok.shp")[0] == 0
    want = read_out(d / "ok.shp", DEG)
    monkeypatch.setattr(pc, "SHP_LIMIT", 2000)
    code, txt = go(d / "big.shp")
    assert code == 0 and [x for x in fixes(txt) if "too large for a shapefile" in x and "big.gpkg" in x], txt
    got = read_out(d / "big.gpkg", DEG)
    assert not list(d.glob("big*.shp")) and len(got[0]) == len(want[0]) and (got[2] == want[2]).all()


def test_lock_of_another_computer(clean):          # noqa: F811
    d, inp, _ = clean
    ppr.open_work(d / "o_work")
    lock = d / "o_work" / pc.LOCK
    lock.write_text(json.dumps({"pid": 2 ** 22 + 5, "started": "x", "host": "another-pc"}))
    with pytest.raises(pc.UserError, match="in use by a run on another computer .another-pc"):
        quiet(ppr.run, inp["final"], inp["l1"], d / "o.gpkg")
    lock.write_text(json.dumps({"pid": 2 ** 22 + 5, "started": "x", "host": pc.platform.node()}))
    same(clean, "still locked by a run that ended early")


def test_two_runs_write_the_same_file(tmp_path):
    out = tmp_path / "a.xlsx"
    (a, la), _ = quiet(pc.claim_output, out)
    (b, lb), txt = quiet(pc.claim_output, out)
    (c, lc), _ = quiet(pc.claim_output, out)
    assert (a.name, b.name, c.name) == ("a.xlsx", "a_new.xlsx", "a_new2.xlsx")
    assert "another run is writing a.xlsx -> this result is written as a_new.xlsx" in txt
    for lock in (la, lb, lc):
        pc.release_lock(lock)
    assert not os.listdir(tmp_path)
    assert quiet(pc.claim_output, out)[0][0] == out


def test_rows_of_an_excel_sheet():
    pc.check_excel_rows(1_048_575)
    with pytest.raises(pc.UserError, match="1,048,576 units do not fit on an Excel sheet"):
        pc.check_excel_rows(1_048_576)
    with pytest.raises(pc.UserError, match="Use a bigger level"):
        pc.check_excel_rows(100, other=4, limit=100)


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
