"""Tool 1, the raster: transparency beside a no-data value or a mask, an empty end when 0 is the cane value, a copy that was cut inside
a cell (synthetic data only). Run: python -m pytest -q tests/test_wave5_pc_raster.py"""
import sys
from pathlib import Path

import numpy as np
import pytest
import rasterio

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_fix3_raster import tif, with_alpha  # noqa: E402
from test_raster_checks import N, cli, good, lines, raster, shapes_of  # noqa: E402, F401

CONF = (np.arange(N * N).reshape(N, N) % 97).astype(np.uint8)


def four(path, a, seen, **kw):
    return raster(path, np.stack([a, CONF, CONF, seen]), **kw)


@pytest.mark.parametrize("nodata", [None, 255, 0])
def test_the_fourth_byte_band_is_a_mask_whatever_no_data_says(good, nodata):  # noqa: F811
    d, a, l1, want = good
    full = np.full_like(a, 255)
    code, txt = cli(four(d / "full.tif", a, full, nodata=nodata), l1, d / "full.gpkg")
    assert code == 0 and shapes_of(d / "full.gpkg") == want and not lines(txt, "WARNING") and not lines(txt, "FIXED"), txt
    seen = full.copy()
    seen[60:90] = 0
    cli(raster(d / "ref.tif", np.where(seen, a, 0).astype(np.uint8), nodata=0), l1, d / "ref.gpkg")
    code, txt = cli(four(d / "part.tif", a, seen, nodata=nodata), l1, d / "part.gpkg")
    w = lines(txt, "WARNING")
    assert code == 0 and shapes_of(d / "part.gpkg") == shapes_of(d / "ref.gpkg") != want and len(w) == 1 and "no image data" in w[0], txt


@pytest.mark.parametrize("nodata", [None, 255])
def test_a_fourth_band_that_is_no_mask_is_said_with_its_values(good, nodata):  # noqa: F811
    d, a, l1, want = good
    x = np.full_like(a, 255)
    x[60:90], x[100:110] = 0, 7
    code, txt = cli(four(d / "x.tif", a, x, nodata=nodata), l1, d / "x.gpkg")
    w = lines(txt, "WARNING")
    assert code == 0 and shapes_of(d / "x.gpkg") == want and len(w) == 1 and "does not look like one (values 0, 7, 255)" in w[0], txt


@pytest.mark.parametrize("some", [255, 128])
def test_transparency_and_a_mask_together(good, some):  # noqa: F811
    """A cell that either of the two hides is no image."""
    d, a, l1, want = good
    clear, mask = np.full_like(a, some), np.ones((N, N), bool)
    clear[60:90], mask[:, 40:70] = 0, False

    def both(name, alpha, own):
        p = with_alpha(d / name, [a, alpha])
        with rasterio.open(p, "r+") as o:
            o.write_mask(own)
        return p
    seen = (clear > 0) & mask
    cli(raster(d / "ref.tif", np.where(seen, a, 0).astype(np.uint8), nodata=0), l1, d / "ref.gpkg")
    code, txt = cli(both("b.tif", clear, mask), l1, d / "b.gpkg")
    assert code == 0 and shapes_of(d / "b.gpkg") == shapes_of(d / "ref.gpkg") and len(lines(txt, "WARNING")) == 1, txt
    code, txt = cli(both("m.tif", np.full_like(a, 255), mask), l1, d / "m.gpkg")                     # a full transparency hides nothing
    cli(raster(d / "ref2.tif", np.where(mask, a, 0).astype(np.uint8), nodata=0), l1, d / "ref2.gpkg")
    assert code == 0 and shapes_of(d / "m.gpkg") == shapes_of(d / "ref2.gpkg")
    code, txt = cli(both("n.tif", np.full_like(a, 255), np.ones((N, N), bool)), l1, d / "n.gpkg")
    assert code == 0 and shapes_of(d / "n.gpkg") == want and not lines(txt, "WARNING") and not lines(txt, "FIXED"), txt


def test_an_empty_end_when_0_is_the_cane_value(good):  # noqa: F811
    d, a, l1, want = good
    x = np.where(a == 1, 0, 5).astype(np.uint8)
    x[-1] = 5
    code, txt = cli(tif(d / "w.tif", x), l1, d / "w.gpkg", "--cane-value", "0")
    assert code == 0 and not lines(txt, "WARNING") and not lines(txt, "FIXED"), txt
    x[130:] = 0
    code, txt = cli(tif(d / "c.tif", x), l1, d / "c.gpkg", "--cane-value", "0")
    w = [q for q in lines(txt, "WARNING") if "the end of the raster is empty from row 131 on" in q]
    assert code == 0 and len(w) == 1 and "count as cane" in w[0] and "copy it again" in w[0], txt


@pytest.mark.parametrize("part", [1, 2, 3])
def test_a_float_raster_cut_inside_a_cell(good, part):  # noqa: F811
    d, a, l1, _ = good
    p = tif(d / "f.tif", np.ones((N, N), "float32"))
    raw = p.read_bytes()
    at = raw.rindex(np.float32(1).tobytes() * 10) + 40 - 4 * (N * 50 + 77)
    p.write_bytes(raw[:at + part] + b"\0" * (len(raw) - at - part))
    code, txt = cli(p, l1, d / "f.gpkg")
    said = lines(txt, "ERROR") if code else lines(txt, "WARNING")
    assert len(said) == 1 and "copy " in said[0] and "again" in said[0] and "probability" not in txt, txt
    prob = (np.arange(N * N).reshape(N, N) % 100 / 100).astype("float32")                             # decimals everywhere: an image
    prob[150:] = 0
    code, txt = cli(tif(d / "p.tif", prob), l1, d / "p.gpkg")
    assert code == 2 and "looks like a probability" in lines(txt, "ERROR")[0]


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
