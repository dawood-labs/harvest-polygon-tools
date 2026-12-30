"""The saved file of postprocess_remaining.py must be the result the tool computed, after the
projection to EPSG:4326 (run: python tests/test_projection_write.py or pytest).

The pieces are built in a metric working CRS, where they are valid. Some of them touch themselves,
or nearly (pixel corners of a raster layer that meet at a point, hairline spikes along a field edge):
in degrees the outline can cross itself and a repair by make_valid changes the ground they cover.
Every check here reads the SAVED file back: valid single polygons, no overlaps, the same ground as the
union of L1, areas that add up to the L1 area, and a result table that counts what is in the file.
Synthetic coordinates only (open sea).
"""
import contextlib
import io
import sys
import tempfile
from pathlib import Path

import numpy as np
import pyogrio.raw
import pyproj
import shapely
from shapely import STRtree
from shapely.geometry import Polygon, box

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402
from output_checks import assert_clean_output  # noqa: E402

ACRE = 4046.85642
CRS = "EPSG:32628"                     # UTM 28N at 45 degrees north: open sea, curved lines in degrees
X0, Y0 = 300000.0, 5000000.0


def B(x0, y0, x1, y1):
    return box(X0 + x0, Y0 + y0, X0 + x1, Y0 + y1)


def to_geo(g, crs=CRS):
    tr = pyproj.Transformer.from_crs(crs, 4326, always_xy=True)
    return shapely.transform(g, lambda xy: np.column_stack(tr.transform(xy[:, 0], xy[:, 1])))


def case(seed):
    """L1: small adjacent fields (some overlap each other) and two long fields. FINAL (EPSG:4326, as a
    raster tool writes it): one polygon per 10 m pixel, corners that differ in the last digits, plus
    overlapping polygons, a spike, a hole touching its shell and slivers along field edges."""
    rng = np.random.default_rng(seed)
    l1 = [B(i * 60, j * 60, i * 60 + 60, j * 60 + 60) for i in range(8) for j in range(8) if rng.random() < 0.9]
    l1 += [B(30, 30, 100, 80), B(200, 150, 270, 175), B(400, 410, 470, 450)]      # overlapping fields
    l1 += [B(0, -40, 480, 0), B(-40, 0, 0, 480)]                                  # long fields
    tr = pyproj.Transformer.from_crs(CRS, 4326, always_xy=True)
    lon0, lat0 = tr.transform(X0 - 20, Y0 - 50)
    px, py = 1.3e-4, 9e-5                                   # about 10 m pixels at 45 degrees north
    final = []
    for i in range(55):
        for j in range(60):
            if rng.random() < 0.45:
                x, y = lon0 + px * i, lat0 + py * j
                c = np.array([(x, y), (x + px, y), (x + px, y + py), (x, y + py)])
                final.append(Polygon(c + rng.normal(0, 3e-13, c.shape)))
    g = [B(120, 120, 200, 190), B(150, 100, 230, 160)]                        # overlapping
    g.append(Polygon([(X0 + 250, Y0 + 250), (X0 + 330, Y0 + 250), (X0 + 330, Y0 + 300), (X0 + 290, Y0 + 300),
                      (X0 + 470, Y0 + 300.00001), (X0 + 290, Y0 + 300.00002), (X0 + 250, Y0 + 300)]))   # spike
    g.append(Polygon(B(300, 20, 360, 80).exterior.coords,
                     [[(X0 + 300, Y0 + 50), (X0 + 330, Y0 + 40), (X0 + 330, Y0 + 60)]]))   # hole touching the shell
    g += [B(0, 59.999, 480, 60.0004), B(59.9995, 0, 60.0003, 480)]                    # slivers along edges
    final += [to_geo(x) for x in g]
    return final, l1


def write(path, geoms, crs):
    pyogrio.raw.write(str(path), geometry=shapely.to_wkb(np.array(geoms, dtype=object)), field_data=[], fields=[],
                      geometry_type="Unknown", crs=crs, driver="GPKG", layer="x")
    return path


def read_saved(path):
    meta, _, w, fd = pyogrio.raw.read(str(path), columns=["predicted", "area_ac"])
    fd = [fd[list(meta["fields"]).index(k)] for k in ("predicted", "area_ac")]
    g4 = shapely.from_wkb(w)
    tr = pyproj.Transformer.from_crs(4326, CRS, always_xy=True)
    g = shapely.transform(g4, lambda xy: np.column_stack(tr.transform(xy[:, 0], xy[:, 1])))
    return g4, g, np.asarray(fd[0]), np.asarray(fd[1])


def run_cli(final, l1, d):
    f, lp, out = write(d / "f.gpkg", final, "EPSG:4326"), write(d / "l1.gpkg", l1, CRS), d / "out.shp"
    buf = io.StringIO()
    code = 0
    with contextlib.redirect_stdout(buf):
        try:
            ppr.main(["--final", str(f), "--l1", str(lp), "--out", str(out), "--utm", CRS, "--workers", "4",
                      "--max-memory-gb", "2"])
        except SystemExit as e:
            code = e.code
    return code, buf.getvalue(), out


def table(txt):
    rows = {}
    for line in txt.splitlines():
        for key in ("81  Remaining cane", "82  Harvested", "Total (81 + 82)"):
            if line.strip().startswith(key):
                n, a = line.split()[-3:-1]
                rows[key] = (int(n.replace(",", "")), float(a.replace(",", "")))
    return rows


def check_saved(seed):
    final, l1 = case(seed)
    d = Path(tempfile.mkdtemp())
    code, txt, out = run_cli(final, l1, d)
    assert code in (0, None), (seed, code, txt[-1500:])
    assert_clean_output(out)
    g4, g, cls, col = read_saved(out)
    # no overlaps: pairs of saved polygons that share area (measured in the metric CRS). The overlay
    # leaves pairs that share less than the noise size of the tool (0.01 m2); together they stay far
    # below 0.001 acres (4 m2), as do the gaps
    a, b = STRtree(g).query(g, predicate="intersects")
    m = a < b
    inter = shapely.area(shapely.intersection(g[a[m]], g[b[m]]))
    assert (inter <= 0.01).all() and inter.sum() < 0.5, (seed, inter.max(), inter.sum())
    # the same ground as the union of L1, and the areas add up to it
    lu, ug = shapely.union_all(np.array(l1, dtype=object)), shapely.union_all(g)
    assert shapely.area(shapely.symmetric_difference(lu, ug)) < 0.5, seed
    total = shapely.area(g).sum()
    assert abs(total - lu.area) < 0.5, (seed, total - lu.area)
    assert abs(col.sum() - lu.area / ACRE) <= len(col) * 0.0005 + 1e-9, seed
    # the result table counts the polygons in the file
    rows = table(txt)
    assert rows["81  Remaining cane"][0] == int((cls == 81).sum())
    assert rows["82  Harvested"][0] == int((cls == 82).sum())
    assert rows["Total (81 + 82)"][0] == len(g) and abs(rows["Total (81 + 82)"][1] - total / ACRE) < 0.0015
    assert f"({len(g):,} polygons)" in txt
    diff = [x for x in txt.splitlines() if x.strip().startswith("Difference")]
    assert diff and diff[0].rstrip().endswith("%)  EQUAL"), txt
    return txt


def test_saved_file_equals_l1_after_projection():
    txt = " ".join(" ".join(check_saved(seed).split()) for seed in (1, 2, 3))
    assert "in degrees split into valid parts on the same ground" in txt      # the case needs the rebuild


def _summary(saved81, saved82, n81, n82, col81, col82, ul=1000.0):
    st = {"n81": n81, "n82": n82, "acres81": 700.0, "acres82": 300.0, "l1_union_acres": ul, "pieces": 0,
          "touching": 0, "absorbed": 0, "absorbed_acres": 0.0, "noise_overlay": 0, "noise_overlay_m2": 0.0,
          "noise": 0, "l1_overlap_groups": 0, "trimmed_82_pieces": 0}
    wst = {"count": n81 + n82, "n81": n81, "n82": n82, "acres81": col81, "acres82": col82, "col81": col81,
           "col82": col82, "saved81": saved81, "saved82": saved82, "unit": "acres", "repairs": {}}
    ans = {"rule": True, "sliver_acres": 0.2, "classes": "both", "unit": "acres"}
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        ppr.print_summary(st, wst, ans)
    return " ".join(out.getvalue().split())          # one line: wrapped sentences are whole again


def test_rounding_note_and_real_difference_check():
    # rounding only: the column adds up to 1,000.9 acres for 4,000 polygons, the polygons to 1,000.0
    txt = _summary(700.0, 300.0, 3000, 1000, 700.6, 300.3)
    assert "Difference 0.000 (0.0000 %) EQUAL" in txt and "The field area_ac adds up to" in txt
    assert "+0.900" in txt and "never more than 2.000" in txt and "CHECK" not in txt
    # the saved polygons cover 4 acres more than L1: a CHECK, even though 4 acres is less than
    # 9,956 polygons x 0.0005 acres of rounding
    txt = _summary(702.0, 302.0, 3015, 6941, 702.1, 302.06)
    assert "Difference 4.000 (0.4000 %) NOT EQUAL" in txt, txt
    assert "CHECK: adding up the area_ac column" in txt and "is a real difference from L1, not rounding" in txt
    assert "WARNING: the polygons in the saved file differ from the area of L1 by +4.000 acres" in txt
    assert "Final total (81 + 82)" in txt and "1,004.000" in txt


def test_polygons_that_nearly_touch_themselves_keep_their_area():
    """A vertex on a long straight edge (a cut along a cloud edge) leaves a gap of about 1e-12 m. The polygon is
    valid; more vertices on its edges must not cost area (the GEOS densifier returned such polygons empty)."""
    rng, geoms = np.random.default_rng(7), []
    while len(geoms) < 400:
        x, y = rng.uniform(400_000, 600_000), rng.uniform(1_500_000, 1_900_000)
        dx, dy, t = rng.uniform(60, 300), rng.uniform(-90, 90), rng.uniform(0.2, 0.8)
        p = Polygon([(x, y), (x + t * dx, y + t * dy), (x + t * dx + 9, y - 200), (x + dx + 40, y - 200), (x + dx, y + dy)])
        if p.is_valid:
            geoms.append(p)
    g = np.array(geoms, dtype=object)
    for metres in (25, 5):
        d = ppr.densify(g, CRS, metres)
        assert np.abs(shapely.area(d) - shapely.area(g)).max() < 1e-6
        assert shapely.get_num_coordinates(d).min() > 5
    ring = shapely.box(0, 0, 100, 100).difference(shapely.box(20, 20, 50, 50))         # holes stay holes
    d = ppr.densify(np.array([ring, shapely.box(0, 0, 10, 10)], dtype=object), CRS, 25)
    assert shapely.get_num_interior_rings(d).tolist() == [1, 0] and shapely.equals(d[0], ring)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name, flush=True)
