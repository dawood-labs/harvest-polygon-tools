"""Tool 1, the raster: which band is the class map, partly transparent cells, an empty end, and saved work that follows the header
(synthetic data only). Run: python -m pytest -q tests/test_fix4_raster.py"""
import os
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_fix3_raster import tif, with_alpha  # noqa: E402
from test_raster_checks import N, cli, good, lines, raster, shapes_of  # noqa: E402, F401

GRADE = (np.add.outer(np.arange(N) // 40, np.arange(N) // 50) % 4 + 1).astype(np.uint8)        # 1 to 4
CONF = (np.arange(N * N).reshape(N, N) % 97).astype(np.uint8)                                  # more than 20 values


def same(d, name, bands, want, l1, fixed=0, warned=0, *flags):
    """The result of a raster of several bands is `want`, with so many FIXED and WARNING lines."""
    code, txt = cli(raster(d / f"{name}.tif", np.stack(bands)), l1, d / f"{name}.gpkg", *flags)
    assert code == 0 and shapes_of(d / f"{name}.gpkg") == want, txt
    assert (len(lines(txt, "FIXED")), len(lines(txt, "WARNING"))) == (fixed, warned), txt
    return txt


# ---------------------------------------------------------------- the band
def test_band_1_is_used_when_it_has_cane(good):  # noqa: F811
    d, a, l1, want = good
    ones, cane = np.ones_like(a), (a == 1).astype(np.uint8)
    cli(raster(d / "r1.tif", ones), l1, d / "r1.gpkg")
    all_cane = shapes_of(d / "r1.gpkg")
    assert "band 1 is used" in same(d, "grade", [ones, GRADE], all_cane, l1, 0, 1)          # every cell cane: still the class band
    assert same(d, "other", [a, np.where(a == 1, 5, 6).astype(np.uint8)], want, l1)         # classes in band 1: nothing to say
    cli(raster(d / "r2.tif", cane), l1, d / "r2.gpkg")
    bare = shapes_of(d / "r2.gpkg")
    txt = same(d, "map", [cane, np.where(a == 1, 81, 82).astype(np.uint8)], bare, l1, 0, 1)
    assert "band 2 looks like a class map (values 81, 82)" in txt and "--cane-value" in txt


@pytest.mark.parametrize("top", [1, 255])
def test_a_mask_beside_the_class_band_needs_no_line(good, top):  # noqa: F811
    """A second band of 0 and 1, or 0 and 255, is a map of valid data, whatever band 1 holds."""
    d, a, l1, want = good
    seen = np.full_like(a, top)
    seen[:15] = 0
    same(d, "m", [a, seen], want, l1)
    cane = (a == 1).astype(np.uint8)
    cli(raster(d / "r.tif", cane), l1, d / "r.gpkg")
    same(d, "n", [cane, seen], shapes_of(d / "r.gpkg"), l1)


@pytest.mark.parametrize("second", ["many values", "decimals", "whole numbers as decimals"])
def test_cane_and_confidence_need_no_line(good, second):  # noqa: F811
    d, a, l1, _ = good
    cane = (a == 1).astype(np.uint8)
    cli(raster(d / "r.tif", cane), l1, d / "r.gpkg")
    want = shapes_of(d / "r.gpkg")
    if second == "many values":
        same(d, "c", [cane, CONF], want, l1)
    else:
        same(d, "c", [cane.astype("float32"), (CONF / 97 if second == "decimals" else a * 3).astype("float32")], want, l1)


def test_another_band_only_when_band_1_has_no_cane(good):  # noqa: F811
    d, a, l1, want = good
    none = np.where(a == 1, 3, 2).astype(np.uint8)
    assert "band 2 is used" in same(d, "a", [none, a], want, l1, 1, 0)
    cane = (a == 1).astype(np.uint8)
    cli(raster(d / "r.tif", cane), l1, d / "r.gpkg")
    maybe = "only a map of valid data"                                    # 0 and 1, or 0 and 255: nothing says that it is the cane
    code, txt = cli(raster(d / "b255.tif", np.stack([none, cane * 255])), l1, d / "b255.gpkg", "--cane-value", "255")
    assert code == 2 and maybe in lines(txt, "ERROR")[0]
    code, txt = cli(raster(d / "b81.tif", np.stack([none, cane * 81])), l1, d / "b81.gpkg", "--cane-value", "81")
    assert code == 0 and "band 2 is used" in lines(txt, "FIXED")[0] and shapes_of(d / "b81.gpkg") == shapes_of(d / "r.gpkg")
    for k, (bands, text) in enumerate((([none, cane], maybe), ([none, a, a], "bands 2, 3 are"), ([none, none], "no cell with the value 1"),
                                       ([none, np.ones_like(a)], "no cell with the value 1"))):
        code, txt = cli(raster(d / f"s{k}.tif", np.stack(bands)), l1, d / f"s{k}.gpkg")
        assert code == 2 and text in lines(txt, "ERROR")[0] and "Traceback" not in txt


# ---------------------------------------------------------------- transparency
@pytest.mark.parametrize("dtype, some", [("uint8", 7), ("uint16", 100), ("int16", 1), ("float32", 0.4)])
def test_partly_transparent_cells_have_an_image(good, dtype, some):  # noqa: F811
    d, a, l1, _ = good
    top = 1.0 if dtype == "float32" else np.iinfo(dtype).max
    clear = np.full((N, N), top, dtype)
    clear[60:90] = 0
    ref = cli(with_alpha(d / "ref.tif", [a.astype(dtype), clear]), l1, d / "ref.gpkg")[1]
    clear[100:110] = some
    code, txt = cli(with_alpha(d / "p.tif", [a.astype(dtype), clear]), l1, d / "p.gpkg")
    assert code == 0 and shapes_of(d / "p.gpkg") == shapes_of(d / "ref.gpkg")
    assert lines(txt, "WARNING") == lines(ref, "WARNING") and len(lines(txt, "WARNING")) == 1 and "no image data" in txt


def test_four_byte_bands_with_classes_in_the_last(good):  # noqa: F811
    """The fourth of four byte bands is called transparency by itself: with 0 and 1 in it, it is a band like the others."""
    d, a, l1, _ = good
    cane = (a == 1).astype(np.uint8)
    cane[60:70] = 2
    cli(raster(d / "r.tif", cane), l1, d / "r.gpkg")
    same(d, "four", [CONF, CONF, CONF, cane], shapes_of(d / "r.gpkg"), l1, 1, 0)
    seen = np.full_like(a, 255)
    seen[60:90] = 0
    code, txt = cli(raster(d / "rgba.tif", np.stack([a, CONF, CONF, seen])), l1, d / "rgba.gpkg")
    assert code == 0 and "no image data" in txt


# ---------------------------------------------------------------- an empty end
@pytest.mark.parametrize("kw", [{}, {"interleave": "band"}, {"interleave": "pixel"}, {"tiled": True, "blockxsize": 64, "blockysize": 64}])
def test_an_empty_end_is_said_also_when_0_is_a_class(good, kw):  # noqa: F811
    d, a, l1, _ = good
    x = np.where(a == 4, 0, a).astype(np.uint8)
    x[199] = 5
    bands = np.stack([x, CONF + 1]) if "interleave" in kw else x
    code, txt = cli(tif(d / "whole.tif", bands, **kw), l1, d / "whole.gpkg")
    assert code == 0 and "the end of the raster" not in txt
    bands = bands.copy()
    bands[..., 130:, :] = 0
    if kw.get("interleave") == "band":                       # the second band stands behind the first one: nothing of it was written
        bands[1] = 0
    cut = tif(d / "cut.tif", bands, **kw)
    code, txt = cli(cut, l1, d / "cut.gpkg")
    w = [q for q in lines(txt, "WARNING") if "the end of the raster is empty from row " in q]
    assert code == 0 and len(w) == 1 and "copy it again" in w[0], txt
    code, txt = cli(cut, l1, d / "nd.gpkg", "--nodata", "0")                                    # 0 = no image: said already
    assert code == 0 and "the end of the raster" not in txt and "no image data" in txt


def test_an_empty_end_that_can_be_no_cut_copy(good):  # noqa: F811
    d, a, l1, _ = good
    x = a.copy()
    x[130:] = 0
    for k, (r, said) in enumerate(((tif(d / "z.tif", x, compress="lzw"), 0), (tif(d / "n.tif", x, nodata=0), 0),
                                   (tif(d / "i.tif", np.stack([x, CONF + 1]), interleave="band"), 0), (tif(d / "u.tif", x), 1))):
        code, txt = cli(r, l1, d / f"e{k}.gpkg")
        assert code == 0 and txt.count("the end of the raster is empty") == said, (k, txt)


# ---------------------------------------------------------------- saved work
def test_a_changed_no_data_mark_is_new_work(good):  # noqa: F811
    d, a, l1, _ = good
    r, out = d / "r.tif", d / "o.gpkg"
    raster(r, a, nodata=0)
    os.utime(r, (1.7e9, 1.7e9))
    cli(r, l1, out)
    code, txt = cli(r, l1, out)
    assert "already up to date" in txt
    size = r.stat().st_size
    raster(r, a, nodata=4)
    os.utime(r, (1.7e9, 1.7e9))
    assert r.stat().st_size == size
    code, txt = cli(r, l1, out)
    assert code == 0 and "already up to date" not in txt
    fresh = cli(r, l1, d / "fresh.gpkg")[1]
    assert [x for x in lines(txt, "WARNING") if "image" in x] == [x for x in lines(fresh, "WARNING") if "image" in x]


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
