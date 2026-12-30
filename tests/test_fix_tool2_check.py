"""postprocess_remaining.py: --check of a finished layer, plain stop lines, a far UTM zone and the size of the sliver rule in
other units (synthetic coordinates only). Run: python -m pytest -q tests/test_fix_tool2_check.py"""
import errno
import os
import shutil
import sys
from pathlib import Path

import numpy as np
import pyogrio.raw
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402
from test_cloud_and_checks import case, cli, run  # noqa: E402
from test_fixed_inputs import fixes, save  # noqa: E402
from test_postprocess_remaining import ACRE, B, quiet, write  # noqa: E402
from test_roles_inputs import warns  # noqa: E402
from test_shared_saved import DEG, areas, check, finished, layer  # noqa: E402


@pytest.fixture
def d(tmp_path):
    return tmp_path


# ---------------------------------------------------------------- class 232 away from the cloud
def test_class_232_outside_the_cloud_is_named(d):
    """Without the work folder of the run nobody knows whether FINAL itself had class 232 there (right) or it was drawn later:
    a NOTE with the places, no doubt about the layer. With the work folder: test_fix3_classes_reports_cloud.py."""
    cells, cls, g, l1, prev, cloud = finished(d)
    bad = list(cls)
    bad[17] = bad[38] = 232                                                  # two cells far from the cloud
    layer(d / "f.gpkg", g, bad)
    code, txt = check(d, "f.gpkg", l1, "--previous", prev, "--cloud", cloud)
    w = [x for x in txt.splitlines() if x.startswith("NOTE:") and "of class 232 lie outside the cloud polygons" in x]
    assert code == 0 and len(w) == 1 and "1.236 acres" in w[0] and "2 places" in w[0], txt
    assert not warns(txt, "") and "RESULT: OK\n" in txt, txt
    layer(d / "good.gpkg", g, cls)
    for more, n in ((["--cloud", cloud], 0), ([], 1)):                       # no cloud file: said, but no fault of the layer
        code, txt = check(d, "good.gpkg", l1, "--previous", prev, *more)
        assert code == 0 and "RESULT: OK\n" in txt and txt.count("whether they lie under a cloud was not checked") == n, txt


def test_check_with_a_cloud_file_that_is_no_cloud(d):
    cells, cls, g, l1, prev, cloud = finished(d)
    layer(d / "f.gpkg", g, cls)
    for name, what in ((prev, "previous report"), (l1, "L1 layer")):
        shutil.copy(name, d / "copy.gpkg")
        code, txt = check(d, "f.gpkg", l1, "--previous", prev, "--cloud", d / "copy.gpkg")
        assert code == 2 and f"is a copy of the {what}" in txt, txt
    cane = write(d / "cane.gpkg", [c for c, k in zip(cells, cls) if k != 82])
    code, txt = check(d, "f.gpkg", l1, "--previous", prev, "--cloud", cane)
    assert len(warns(txt, "of the remaining cane (100.0 %) become cloud (232)")) == 1 and "OK WITH WARNINGS" in txt, txt


# ---------------------------------------------------------------- the area column
@pytest.mark.parametrize("ext", [".gpkg", ".shp"])
def test_area_column_that_does_not_fit_is_measured_again(d, ext):
    cells, cls, g, l1, prev, cloud = finished(d)
    kw = dict(driver={".shp": "ESRI Shapefile"}.get(ext, "GPKG"))
    area = np.full(40, 0.618)
    area[5], area[21], area[30] = 1.236, 0.0, np.nan                         # merged, cut and drawn by hand
    fields = {"predicted": np.array(cls, np.int32), "area_ac": area, "owner": np.array(["x"] * 40, dtype=object)}
    save(d / f"f{ext}", g, crs=DEG, fields=fields, **kw)
    code, txt = check(d, f"f{ext}", l1, "--previous", prev, "--cloud", cloud)
    line = [x for x in fixes(txt) if "area column 'area_ac'" in x]
    assert code == 0 and len(line) == 1 and "in 3 polygons" in line[0], txt
    assert f"adds up to {area[~np.isnan(area)].sum():.3f} acres" in line[0] and f"the shapes to {100000 / ACRE:.3f} acres" in line[0]
    meta, _, _, data = pyogrio.raw.read(str(d / f"f_checked{ext}"))
    got = dict(zip([str(x) for x in meta["fields"]], data))
    assert np.allclose(got["area_ac"].astype(float), 0.618, atol=0.001) and sorted(got["predicted"]) == sorted(cls)
    code, txt = check(d, f"f_checked{ext}", l1, "--previous", prev, "--cloud", cloud)
    assert code == 0 and "RESULT: OK\n" in txt and not fixes(txt)


def test_area_column_of_another_projection_is_no_fault(d):
    """The layer was made with the areas of the next UTM zone: all of them differ by the same small factor."""
    l1, f2, r1 = case(d)
    res = run(f2, l1, d / "o.gpkg", prev=r1, utm="EPSG:32632", unit="m2")[0]
    code, txt = cli(["--check", res["written"], "--l1", l1, "--utm", "31N", "--previous", r1])
    assert code == 0 and "RESULT: OK\n" in txt and not (d / "o_checked.gpkg").exists(), txt


# ---------------------------------------------------------------- where the copy goes
def test_copy_never_replaces_a_file_that_is_there(d):
    cells, cls, g, l1, prev, cloud = finished(d)
    bad = list(cls)
    bad[2] = 81
    layer(d / "f.gpkg", g, bad)
    mine = d / "f_checked.gpkg"
    shutil.copy(cloud, mine)
    before = mine.read_bytes()
    code, txt = check(d, "f.gpkg", l1, "--previous", prev, "--cloud", cloud)
    assert code == 0 and mine.read_bytes() == before and "f_checked_2.gpkg" in txt
    assert areas(d / "f_checked_2.gpkg")[82] == 15 * 2500


def test_check_in_a_folder_that_cannot_be_written(d, monkeypatch):
    cells, cls, g, l1, prev, cloud = finished(d)
    layer(d / "good.gpkg", g, cls)
    bad = list(cls)
    bad[2] = 81
    layer(d / "bad.gpkg", g, bad)
    real = ppr.pc.folder_writable
    monkeypatch.setattr(ppr.pc, "folder_writable", lambda p: Path(p).resolve() != d.resolve() and real(p))
    monkeypatch.setattr(ppr.tempfile, "gettempdir", lambda: str(d / "t"))
    code, txt = check(d, "good.gpkg", l1, "--previous", prev, "--cloud", cloud)
    assert code == 0 and "RESULT: OK\n" in txt and not (d / "t").exists()
    code, txt = check(d, "bad.gpkg", l1, "--previous", prev, "--cloud", cloud)
    assert code == 0 and "cannot be written -> the repaired copy goes to" in txt
    assert areas(d / "t" / "harvest_tools" / "bad_checked.gpkg")[82] == 15 * 2500


def test_check_says_what_was_repaired_in_the_other_inputs(d):
    import shapely
    cells, cls, g, _, prev, cloud = finished(d)
    layer(d / "f.gpkg", g, cls)
    b = B(0, 0, 500, 200).bounds
    twice = shapely.Polygon([(b[0], b[1]), (b[2], b[1]), (b[2], b[3]), (b[0], b[3]), (b[0], b[1])],
                            [B(50, 0, 100, 60).exterior])                    # its hole lies along the shell
    l1 = write(d / "bad_l1.gpkg", [twice, B(50, 0, 100, 60)])
    code, txt = check(d, "f.gpkg", l1, "--previous", prev, "--cloud", cloud)
    assert code == 0 and [x for x in fixes(txt) if x.startswith("FIXED: L1: shapes with problems")], txt


# ---------------------------------------------------------------- one plain line, never a traceback
def plain(code, txt, err, want):
    text = txt + err
    assert code == want and "Traceback" not in text and txt.strip().splitlines()[-1].startswith("RESULT: NOT OK: "), text
    assert len([x for x in err.splitlines() if x.startswith("ERROR: ")]) == 1, text
    return text


def test_problems_of_the_computer_end_with_one_line(d, monkeypatch, capsys):
    l1, f2, r1 = case(d)
    base = ["--final", f2, "--l1", l1, "--utm", "31N", "--workers", "2", "--max-memory-gb", "2", "--previous", r1]
    code, txt = cli(base + ["--out", d / ("x" * 245 + ".gpkg")])
    assert code == 2 and "RESULT: NOT OK: --out: the name of the output is too long (250 letters)" in txt
    with pytest.raises(ppr.UserError, match="too long"):
        quiet(ppr.run, f2, l1, d / ("\u0e01" * 84 + ".gpkg"))                  # 84 letters, 252 bytes
    capsys.readouterr()
    monkeypatch.setattr(ppr.tempfile, "gettempdir", lambda: str(d))
    for e, text in ((OSError(errno.ENOSPC, "No space left on device"), "the disk is full"), (MemoryError(), "not enough memory"),
                    (OSError(errno.EACCES, "Permission denied", "a.shp"), "cannot be opened or written (a.shp): no permission"),
                    (KeyError("k"), "the run stopped on an unexpected error (KeyError: 'k')")):
        def fail(*a, _e=e, **k):
            raise _e
        for name, args in (("write_output", base + ["--out", d / "o.gpkg"]), ("check_layer", ["--check", r1, "--l1", l1]),
                           ("_validate_cli", base + ["--out", d / "o.gpkg"])):
            with monkeypatch.context() as m:
                m.setattr(ppr, name, fail)
                code, txt = cli(args)
            assert text in plain(code, txt, capsys.readouterr().err, 1), (name, e)
    details = [q.read_text() for q in d.glob("harvest_tools_error_*.txt")]
    assert any("KeyError" in t and "Traceback" in t for t in details) and not (d / "o.gpkg").exists()


# ---------------------------------------------------------------- a UTM zone far from the data
def test_far_zone_is_a_warning_and_the_run_goes_on(d):
    l1, f2, r1 = case(d)
    base = ["--final", f2, "--l1", l1, "--workers", "2", "--max-memory-gb", "2", "--previous", r1]
    code, txt = cli(base + ["--out", d / "far.gpkg", "--utm", "33N"])
    assert code == 0 and len(warns(txt, "UTM zone 33 is 2 zones away")) == 1 and "EPSG:32633" in txt, txt
    code, txt = cli(["--check", d / "far.gpkg", "--l1", l1, "--utm", "33N", "--previous", r1])
    assert code == 0 and len(warns(txt, "UTM zone 33 is 2 zones away")) == 1, txt
    for zone in ("31N", "32N"):
        code, txt = cli(base + ["--out", d / f"{zone}.gpkg", "--utm", zone])
        assert code == 0 and "zones away" not in txt


# ---------------------------------------------------------------- the size of the sliver rule
@pytest.mark.parametrize("unit,size,m2", [("rai", 0.5, 800), ("rai", 0.25, 400), ("hectares", 0.08, 800), ("m2", 800, 800),
                                          ("m2", 600, 600), ("km2", 0.0008, 800), ("acres", 0.2, 800)])
def test_a_piece_of_exactly_the_chosen_size_is_covered(d, unit, size, m2):
    """'This size or smaller' in every unit; a piece one square metre larger stays harvested."""
    for extra, want in ((0, 1), (0 if unit == "acres" else 1 / 20, 0)):
        h = m2 / 20 + extra
        l1 = write(d / "l1.gpkg", [B(0, 0, 200, 100 + h)])
        f = write(d / "f.gpkg", [B(0, 0, 200, 100), B(20, 99, 200, 100 + h)])
        code, txt = cli(["--final", f, "--l1", l1, "--out", d / "o.gpkg", "--utm", "31N", "--workers", "2", "--max-memory-gb", "2",
                         "--unit", unit, "--sliver-area", size])
        row = [x for x in txt.splitlines() if "Changed to remaining cane" in x][0].split()
        assert code == 0 and row[4] == str(want if unit != "acres" else 1), (extra, row)


if __name__ == "__main__":
    os.chdir(Path(__file__).parent)
    sys.exit(pytest.main(["-q", __file__]))
