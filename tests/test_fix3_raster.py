"""Tool 1, the raster: transparency bands of every number type, the band that is used, a replaced raster with the same size and
date, an end that was never written (synthetic data only). Run: python -m pytest -q tests/test_fix3_raster.py"""
import os
import sys
from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.enums import ColorInterp

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_fix_tool1_raster import acres  # noqa: E402
from test_raster_checks import N, cli, good, lines, pc, raster, shapes_of  # noqa: E402, F401

OK = "RESULT: OK\n"


def tif(path, a, **kw):
    a = a if a.ndim == 3 else a[None]
    with rasterio.open(path.parent / "good.tif") as g, rasterio.open(path, "w", driver="GTiff", count=a.shape[0], height=N, width=N,
                                                                                    dtype=a.dtype, crs=g.crs, transform=g.transform, **kw) as o:
        o.write(a)
    return path


def with_alpha(path, bands, **kw):
    p = raster(path, np.stack(bands), **kw)
    with rasterio.open(p, "r+") as o:
        o.colorinterp = [ColorInterp.gray] + [ColorInterp.undefined] * (len(bands) - 2) + [ColorInterp.alpha]
    return p


# ---------------------------------------------------------------- transparency
@pytest.mark.parametrize("flags", [(), ("--tile-size", "37", "--processes", "2", "--threads", "1")])
@pytest.mark.parametrize("dtype, top", [("uint8", 255), ("uint8", 1), ("uint16", 65535), ("int16", 32767), ("int16", 255), ("float32", 255), ("float32", 1)])
def test_transparency_band_counts_like_nodata(good, dtype, top, flags):  # noqa: F811
    d, a, l1, _ = good
    seen = np.ones((N, N), bool)
    seen[60:90] = False
    code, ref = cli(raster(d / "ref.tif", np.where(seen, a, 0).astype(np.uint8), nodata=0), l1, d / "ref.gpkg", *flags)
    for v in (1, 0):                                                           # cane, or nothing, where there is no image
        r = with_alpha(d / f"t{v}.tif", [np.where(seen, a, v).astype(dtype), (seen * top).astype(dtype)])
        code, txt = cli(r, l1, d / f"t{v}.gpkg", *flags)
        assert code == 0 and shapes_of(d / f"t{v}.gpkg") == shapes_of(d / "ref.gpkg")
        assert lines(txt, "WARNING") == lines(ref, "WARNING") and len(lines(txt, "WARNING")) == 1 and "no image data" in txt


def test_transparency_band_that_hides_nothing_or_is_none(good):  # noqa: F811
    d, a, l1, want = good
    full = np.ones((N, N))
    conf = (np.arange(N * N).reshape(N, N) % 90)
    part = conf + 1                                                                              # partly transparent, 0 nowhere
    for k, b in enumerate(([a.astype("int16"), (full * 32767).astype("int16")], [a.astype("float32"), (full * 255).astype("float32")],
                           [a.astype("int16"), part.astype("int16")])):
        code, txt = cli(with_alpha(d / f"f{k}.tif", b), l1, d / f"f{k}.gpkg")
        assert code == 0 and shapes_of(d / f"f{k}.gpkg") == want and not lines(txt, "WARNING"), txt
    four = np.stack([conf, conf, a, (a == 1)]).astype(np.uint8)                     # four byte bands: the last is called transparency by itself
    bands = pc.read_classes(raster(d / "four.tif", four), 1, 2)
    assert pc._transparency(d / "four.tif", bands) == (None, 3)


# ---------------------------------------------------------------- the band in use
def test_cane_band_with_a_second_band_is_trusted(good):  # noqa: F811
    d, a, l1, _ = good
    cane = (a == 1).astype(np.uint8)
    code, one = cli(raster(d / "one.tif", cane, nodata=0), l1, d / "one.gpkg")
    many = (np.arange(N * N).reshape(N, N) % 97).astype(np.uint8)
    prob = np.random.default_rng(1).random((N, N)).astype("float32")
    for k, other in enumerate((many, prob, a * 50)):
        code, txt = cli(raster(d / f"c{k}.tif", np.stack([cane.astype(other.dtype), other]), nodata=0), l1, d / f"c{k}.gpkg")
        assert code == 0 and shapes_of(d / f"c{k}.gpkg") == shapes_of(d / "one.gpkg")
        w = [x for x in lines(txt, "WARNING") if x not in lines(one, "WARNING")]
        assert len(w) == (k == 2) and all("band 2 looks like a class map (values 50, 150, 200)" in x for x in w), txt      # three values: may be one
        assert len(lines(txt, "WARNING")) == len(w) + len(lines(one, "WARNING")) and not lines(txt, "FIXED"), txt
    code, txt = cli(raster(d / "p.tif", np.stack([a.astype("float32"), prob])), l1, d / "p.gpkg")
    assert code == 0 and not lines(txt, "WARNING") and not lines(txt, "FIXED")


def test_bare_map_beside_another_first_band_is_still_named(good):  # noqa: F811
    d, a, l1, _ = good
    m = np.ones_like(a)
    m[:, :20] = 0
    code, txt = cli(raster(d / "s.tif", np.stack([np.where(a == 1, 81, 82).astype(np.uint8), m])), l1, d / "s.gpkg")
    assert code == 2 and "band 2 holds only 0, 1: that can be the cane or only a map of valid data" in lines(txt, "ERROR")[0]
    code, txt = cli(raster(d / "w.tif", np.stack([m, np.where(a == 1, 81, 82).astype(np.uint8)])), l1, d / "w.gpkg")
    assert code == 0 and "band 2 looks like a class map (values 81, 82)" in lines(txt, "WARNING")[0]


# ---------------------------------------------------------------- saved work
def test_replaced_raster_with_the_same_size_and_date(good):  # noqa: F811
    d, a, l1, _ = good
    big = np.kron(a, np.ones((6, 6), np.uint8))                                     # large enough that a sample misses a few rows
    px = {"transform": rasterio.Affine(*(np.array(rasterio.open(d / "good.tif").transform)[:6] / [6, 1, 1, 1, 6, 1]))}
    r, out = d / "r.tif", d / "o.gpkg"

    def put(x):
        with rasterio.open(r, "w", driver="GTiff", height=6 * N, width=6 * N, count=1, dtype="uint8", crs="EPSG:32631", **px) as o:
            o.write(x, 1)
        os.utime(r, (1.7e9, 1.7e9))
    put(big)
    sample = pc._content_sample(r)
    cli(r, l1, out)
    first = shapes_of(out)
    code, txt = cli(r, l1, out)
    assert code == 0 and "already up to date" in txt and shapes_of(out) == first           # nothing changed: the saved work is used
    for row in range(600, 1100):                                                    # two rows between the samples
        x = big.copy()
        x[row:row + 2] = 5
        put(x)
        if pc._content_sample(r) == sample:
            break
    assert pc._content_sample(r) == sample and (x != big).any()
    code, txt = cli(r, l1, out)
    got = shapes_of(out)
    assert code == 0 and got != first and "already up to date" not in txt and "has other content than at the last run" in txt
    cli(r, l1, d / "fresh.gpkg", "--tile-size", "300")
    assert got == shapes_of(d / "fresh.gpkg")
    code, txt = cli(r, l1, d / "new_name.gpkg")
    assert "this is the same raster" in txt


# ---------------------------------------------------------------- an end that was never written
def cut(p, share=0.5):
    b = bytearray(p.read_bytes())
    k = int(len(b) * share) // 512 * 512                                           # a copy stops at a block of the disk
    b[k:] = bytes(len(b) - k)
    p.write_bytes(b)
    return p


@pytest.mark.parametrize("kw", [{}, {"dtype": "float32"}, {"dtype": "int16"}, {"tiled": True, "blockxsize": 64, "blockysize": 64}])
def test_uncompressed_raster_with_an_empty_end(good, kw):  # noqa: F811
    d, a, l1, want = good
    kw = dict(kw)
    b = a.astype(kw.pop("dtype", "uint8"))
    b[199, 199] = 7                                                                   # (not the raster of the fixture)
    r = tif(d / "u.tif", b, **kw)
    code, txt = cli(r, l1, d / "u.gpkg")
    assert code == 0 and shapes_of(d / "u.gpkg") == want and OK in txt and not lines(txt, "WARNING")
    code, txt = cli(cut(r), l1, d / "u2.gpkg")
    w = [x for x in lines(txt, "WARNING") if "the end of the raster is empty from row" in x]
    assert code == 0 and len(w) == 1 and "copy it again" in w[0] and acres(d / "u2.gpkg") < 0.8 * sum(x for _, x in want)


def test_zeros_that_belong_to_the_map(good):  # noqa: F811
    """Only whole empty rows down to the end are said, also when 0 is somewhere else in the map; a corner or a single 0 is not."""
    d, a, l1, _ = good
    end, edge, more = a.copy(), a.copy(), a.copy()
    end[150:] = 0                                                                 # whole rows: the edge of an image
    edge[150:, 40:] = 0                                                              # a corner
    more[150:] = 0
    more[140, 5:] = 0
    more[20, 30] = 0                                                               # 0 is a value of this map
    for k, x in enumerate((end, edge, more, np.where(a == 4, 0, a).astype(np.uint8))):
        for kw in ({}, {"tiled": True, "blockxsize": 64, "blockysize": 64}):
            code, txt = cli(tif(d / "m.tif", x, **kw), l1, d / f"m{k}.gpkg")
            assert code == 0 and txt.count("the end of the raster is empty from row 151 on") == (k in (0, 2)), (k, kw, txt)


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
