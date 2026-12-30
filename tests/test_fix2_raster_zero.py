"""The value 0 in a raster that does not say which value means "no image": one NOTE with its acres in L1, the result as
before; --nodata names the value (synthetic coordinates only). Run: python -m pytest -q tests/test_fix2_raster_zero.py"""
import re
import sys
from pathlib import Path

import numpy as np
import pytest
import rasterio

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_raster_checks import CELL, cli, good, lines, pc, raster, shapes_of  # noqa: E402, F401
from test_units_geometry_formats import piped  # noqa: E402


def zeros(txt):
    return [x for x in lines(txt, "NOTE") if "the value 0" in x]


def test_zero_inside_l1_is_said(good):  # noqa: F811
    d, a, l1, want = good
    b = np.where(a == 4, 0, a).astype(np.uint8)                       # 0 is the other land: the same cane as before
    b[199] = 5                                                        # (whole rows of 0 down to the end are another line)
    inside = int((b[5:195, 5:195] == 0).sum()) * CELL
    code, txt = cli(raster(d / "z.tif", b), l1, d / "z.gpkg")
    assert code == 0 and txt.strip().endswith("RESULT: OK") and shapes_of(d / "z.gpkg") == want
    assert len(zeros(txt)) == 1 and "say --nodata 0" in zeros(txt)[0] and not lines(txt, "WARNING") + lines(txt, "FIXED")
    said = float(re.search(r"NOTE: ([\d,.]+) acres of L1 \(([\d.]+) %\)", zeros(txt)[0]).group(1).replace(",", ""))
    assert abs(said - inside) < 0.05 and f"({100 * inside / (190 * 190 * CELL):.1f} %)" in zeros(txt)[0]
    code, txt = cli(d / "z.tif", l1, d / "again.gpkg")                                        # from the saved work: said again
    assert code == 0 and len(zeros(txt)) == 1


def test_no_line_when_nothing_is_in_doubt(good):  # noqa: F811
    d, a, l1, want = good
    out = a.copy()
    out[:5] = out[:, :5] = 0                                                                  # 0 only outside L1
    few = a.copy()
    few[100, 100] = 0                                                                         # one cell: below 0.2 acre
    z = np.where(a == 4, 0, a).astype(np.uint8)
    other = {"out": raster(d / "out.tif", out), "few": raster(d / "few.tif", few), "nd255": raster(d / "nd255.tif", z, nodata=255),
             "nd0": raster(d / "nd0.tif", z, nodata=0)}
    with rasterio.open(raster(d / "mask.tif", z), "r+") as o:
        o.write_mask(z != 0)
    other["mask"] = d / "mask.tif"
    with rasterio.open(raster(d / "full.tif", z), "r+") as o:
        o.write_mask(np.ones(z.shape, bool))
    other["full"] = d / "full.tif"
    for k, r in other.items():
        code, txt = cli(r, l1, d / f"o_{k}.gpkg")
        assert code == 0 and not zeros(txt), (k, txt)
    code, txt = cli(raster(d / "cane0.tif", np.where(a == 1, 0, 7).astype(np.uint8)), l1, d / "o_c.gpkg", "--cane-value", "0")
    assert code == 0 and not zeros(txt) and shapes_of(d / "o_c.gpkg") == want


@pytest.mark.parametrize("dtype", [np.uint8, np.float32])
def test_nodata_flag_equals_a_raster_that_says_it(good, dtype):  # noqa: F811
    d, a, l1, _ = good
    a = a.astype(dtype)
    a[:, 60:75] = 0                                                                           # a stripe without image
    code, t0 = cli(raster(d / "says.tif", a, nodata=0), l1, d / "says.gpkg")
    code, t1 = cli(raster(d / "flag.tif", a), l1, d / "flag.gpkg", "--nodata", "0")
    assert code == 0 and shapes_of(d / "flag.gpkg") == shapes_of(d / "says.gpkg") and not zeros(t1)
    assert lines(t1, "WARNING") == lines(t0, "WARNING") and "have no image data" in lines(t1, "WARNING")[0]
    code, t2 = cli(d / "flag.tif", l1, d / "flag.gpkg")                    # without the flag: not the saved work of the other
    assert code == 0 and len(zeros(t2)) == 1 and not lines(t2, "WARNING")


def test_nodata_flag_that_cannot_be_right(good):  # noqa: F811
    d, a, l1, want = good
    code, txt = cli(d / "good.tif", l1, d / "a.gpkg", "--nodata", "1")
    assert code == 2 and "--nodata 1 is the cane value" in lines(txt, "ERROR")[0] and not (d / "a.gpkg").exists()
    code, txt = cli(d / "good.tif", l1, d / "b.gpkg", "--nodata", "9")
    assert code == 0 and shapes_of(d / "b.gpkg") == want and "no cell of the raster has the value 9" in lines(txt, "NOTE")[0]


def test_nodata_flag_is_kept_by_the_last_run(good):  # noqa: F811
    d, a, l1, _ = good
    a = a.copy()
    a[:, 60:75] = 0
    cli(raster(d / "f.tif", a), l1, d / "f.gpkg", "--nodata", "0")
    _, txt = piped(pc.main, ["", ""], ["--ask", "--workers", "2", "--max-memory-gb", "1"])
    assert "no image    : the value 0 of the raster" in txt and "already up to date" in txt and not zeros(txt), txt


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
