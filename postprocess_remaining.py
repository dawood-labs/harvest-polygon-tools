"""Remaining cane (81) and harvested (82) polygons from the checked remaining-cane layer and L1.

Fast replacement of the post-processing model (Clip, Erase, Select by Location, sliver rule,
Merge, Dissolve, area). Dependencies: the same as preprocess_classified.py (it is imported
from the same folder): pip install numpy rasterio shapely pyogrio pyproj   (optional: psutil)

Inputs
  FINAL : remaining-cane polygons after the analyst's check (may be edited by hand: new
          polygons, overlaps, invalid shapes are all accepted).
  L1    : the area that had cane before this report (any fields; every polygon counts).
Steps (same result as the model)
  1. Remaining = FINAL clipped to L1                                   -> class 81.
  2. Harvested pieces = every L1 polygon minus FINAL, split into single parts. The pieces are
     made per L1 polygon (a harvested area that spans two L1 polygons gives two pieces).
  3. A piece "touches remaining" when it intersects the remaining cane (edge or corner contact,
     within the default XY tolerance of the model: 0.001 m, or 8.98e-9 degrees).
  4. Piece area in acres = m2 / 4046.85642 in the chosen projected CRS (default: UTM zone of the
     data centre). The value is compared as the model stores it (12 significant digits).
  5. Pieces that touch remaining AND have area <= --sliver-acres (default 0.2; or --sliver-area
     in the --unit, the same physical size) become 81 (switch off with --no-sliver-rule); all
     other pieces are 82.
  6. Dissolve by class and split into single parts: neighbouring pieces of one class that
     share an edge (not just a corner) or overlap become one polygon.
  Every point of the union of L1 ends up in exactly one class: where L1 polygons overlap and
  the model would give both classes, 81 is kept (the model's class-81 layer is unchanged) and
  82 is cut back.
  7. Output: EPSG:4326, fields predicted (81 / 82, and 232 with --cloud) and ONE area field in the --unit: area_ac
     (acres, 3 decimals, default), area_ha, area_rai (1 rai = 1,600 m2), area_m2 or area_km2.
     Pieces below 0.01 m2 (numerical noise) are dropped. All of the work above is done in the
     working CRS (the CRS of L1). For writing, edges longer than 25 m get extra vertices (a straight
     line of a projected CRS is curved in degrees) and the polygons are projected to EPSG:4326; a
     polygon that touches itself (or nearly) can cross itself after the projection: it is rebuilt
     from its own outline on the same ground, split into single polygons where it touched itself.
     Check: the polygons of the SAVED file (counts and areas in the result table) add up to the area
     of the union of L1; a difference above numerical noise (half of the last decimal shown, the
     noise pieces removed and one millionth of the area) is NOT EQUAL (exit code 4). The sum of the rounded area
     column is shown with the change made by the rounding (Area notes).
  7b. Previous report (optional, --previous; leave it out for the first report): the result of the
     previous report (this tool's output, field predicted). Reports are cumulative, so harvested area
     never goes back to remaining cane: after the sliver rule, every remaining (81) polygon is cut by the
     previous report's harvested (82) polygons and the shared area becomes 82 (the new 82 pieces and the
     82 polygons they touch are dissolved). Previous 82 outside this L1 is not used; other classes of the
     previous report (81, cloud, no data) are not used. Parts narrower than 1 cm on average (two layers
     whose edges do not match exactly) are not moved, so no slivers are made; 81 + 82 stays L1.
     Without it the tool says in one NOTE that this rule was not applied.
  7c. Cloud (optional, --cloud): polygons of the cloud on the image of this report (every polygon counts,
     no attributes needed; of a harvest report given here only the 232 polygons count). It is the last step, after the sliver rule and the previous report, so
     neither can change it afterwards. Inside the cloud, what was harvested (82) in the previous report
     stays 82 and everything else on L1 (81 or newly harvested) becomes class 232, Cloud; without a
     previous report everything under the cloud becomes 232. Outside the cloud nothing changes (a rest of
     a harvested piece beside the cloud stays 82, however small). The 232 pieces are dissolved and split
     into single parts like the other classes; the 1 cm rule of 7b holds here too. 81 + 82 + 232 = L1.
  7d. Rule check: the saved file is compared with the polygons of the previous report and of the cloud as they
     were given: harvested before but not 82 now, and under the cloud but neither harvested before nor 232, must
     both be 0 (strips of up to 2 cm along the edges are not counted); else NOT OK and exit code 5.
     Inputs that look wrong (no 82 in the previous report, a previous report that is not equal to L1, remaining
     cane mostly outside L1, a cloud over most of L1 or not on it) give one WARNING line each.
  8. Quality gate before writing and a check of the saved file (read back), as in
     preprocess_classified.py: single valid 2D polygons only, no null / empty / zero-area shapes,
     no repeated vertices, no overlaps (same class: dissolved; 81 and 82: 81 wins; 232 is cut last). Exit code 3
     when a problem is left. Dirty inputs (null, lines, points, Z values, self-intersections,
     multi-parts, overlaps) are accepted: polygon parts only, one line per layer with counts.
  9. Input problems that are certain and safe to fix are fixed, with one line "FIXED: <problem> -> <what was
     done>" each (list in README.md); uncertain ones give a WARNING and the run goes on.
Formats: inputs and output can be Shapefile, GeoPackage or GeoJSON (.geojson / .json); a GeoPackage
with several layers needs --final-layer / --l1-layer unless it has only one polygon layer.

How it scales: the machine (cores, free memory) is read first; the L1 polygons are cut into
spatial chunks sized from the memory budget (available memory minus a buffer of 20 % of it, at
least 0.5 GB and at most 1 GB) and processed by P worker processes x T threads, planned like the
tiles of preprocess_classified.py: as many processes as the budget holds (about 200 MB each), the
other cores as threads (1 process = threads inside this program, on small budgets). --workers sets
the number of chunks in parallel; --processes / --threads fix the layout. Each finished chunk is
saved in <output stem>_work/, so an interrupted run resumes where it stopped. The repaired copies
of the inputs that only the overlay stage reads are deleted as soon as that stage is saved.
Stage caches: changing only the sliver rule, its size or the projection reruns only the
classification stage; adding or changing the previous report or the cloud file reruns only that step
(and what follows it) and the writing;
changing only the unit, the classes to write or the output format reruns only the writing. Question
mode always writes all classes (--classes is for flag mode). A run with a new output name reads the
saved stages of the previous run in place (nothing there is changed) when its inputs and stage
settings match. The work folder holds a marker file; the script only ever deletes its own files.

Run without arguments (or with --ask) for a question-and-answer mode; all choices are also
available as flags:
    python postprocess_remaining.py --final qc.shp --l1 l1.shp --out result.shp [--sliver-acres 0.2]
        [--unit acres|hectares|rai|m2|km2] [--sliver-area A] [--final-layer NAME] [--l1-layer NAME]
        [--no-sliver-rule] [--classes both|81|82] [--utm 47N | EPSG:32647] [--allow-non-utm]
        [--assume-crs] [--workers N] [--processes P] [--threads T] [--max-memory-gb G]
        [--memory-buffer-gb B] [--clean] [--summary-line] [--previous prev_result.shp] [--previous-layer NAME]
        [--cloud cloud.shp] [--cloud-layer NAME] [--class-field NAME]
A finished layer that was edited by hand is checked (and repaired in a copy) with
    python postprocess_remaining.py --check final.shp --l1 l1.shp [--previous prev.shp] [--cloud cloud.shp] [--out copy.shp]
        [--workers N] [--max-memory-gb G]
The last line of every run is RESULT: OK / OK WITH WARNINGS / NOT OK; a saved file that does not add up to L1 or breaks a
rule is repaired and measured again first (mend_saved).
"""
import argparse
import datetime
import filecmp
import json
import os
import pickle
import re
import shutil
import sys
import tempfile
import threading
import time
import warnings
from collections import deque
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import preprocess_classified as pc  # noqa: E402  (checks numpy, shapely, pyogrio, pyproj)
except ModuleNotFoundError as _e:
    if _e.name != "preprocess_classified":
        raise
    sys.exit("ERROR: preprocess_classified.py was not found. Put preprocess_classified.py in the same folder "
             "as this file.")

import numpy as np  # noqa: E402
import pyogrio  # noqa: E402
import pyogrio.raw  # noqa: E402
import pyproj  # noqa: E402
import shapely  # noqa: E402
from shapely import STRtree  # noqa: E402

VERSION = 18                          # of the tool set: the same number in all three scripts
CACHE_VERSION = 2                     # bump whenever saved chunk results change meaning
PREV_VERSION = 4                      # bump whenever the previous-report step changes its result
CLOUD_VERSION = 4                     # bump whenever the cloud step changes its result
SLIVER_TOLS = 10                      # previous-report and cloud step: parts narrower than 10 x tolerance are slivers
CLOUD_CHECK_M = 50.0                  # the same for the rule check, which measures against the cloud as it was drawn
CLOUD_EDGE_M = 250.0                  # longest cloud edge projected without extra corners (at most a few mm beside it)
WRITE_VERSION = 3                     # bump whenever the writing step changes the saved file
ACRE_M2 = 4046.85642
REMAIN, HARVEST, CLOUD = 81, 82, 232
CLASS_NAMES = {REMAIN: "Remaining cane", HARVEST: "Harvested", CLOUD: "Cloud"}
# the file is written, but the geometry check / the area check / the rule check found a problem
EXIT_GEOMETRY, EXIT_NOT_EQUAL, EXIT_RULE = 3, 4, 5
SEGMENT_M, densify, fix_projected, rebuild_projected = pc.SEGMENT_M, pc.densify, pc.fix_projected, pc.rebuild_projected
NONE_WORDS = ("none", "no", "n", "-", "0")
NOISE_M2 = 0.01                       # pieces below this area are numerical noise, always dropped
TOL_DEG = 8.983152841195215e-09       # default XY tolerance of the model for geographic data
TOL_M = 0.001                         # default XY tolerance of the model for projected data (metres)
BYTES_PER_VERTEX = 120                # memory of the overlay per corner of a chunk (measured: 30 to 56, twice that is planned)
BYTES_PER_CORNER = 600                # memory one very big polygon needs per corner, all steps
WORKER_BASE_BYTES = pc.WORKER_BASE_BYTES
MARKER = "postprocess_remaining.workfolder"
LOCK = pc.LOCK
CLASS_CHOICES = {"both": (REMAIN, HARVEST, CLOUD), "81": (REMAIN,), "82": (HARVEST,)}
_OURS = re.compile(r"^(manifest\.json|chunks\.bin|clusters\.bin|classified\.bin|classified_(prev|cloud)\.bin|"
                   r"check_\w+(\.tmp)?\.gpkg(-wal|-shm|-journal)?|"
                   r"(l1|final)_valid(\.tmp)?\.gpkg(-wal|-shm|-journal)?)(\.tmp)?$")
_CHUNK = re.compile(r"^c\d{6}\.s[12](\.tmp)?$")
_VALID = re.compile(r"^(l1|final)_valid(\.tmp)?\.gpkg(-wal|-shm|-journal)?(\.tmp)?$")
CLASS_FIELDS = pc.CLASS_FIELDS
UserError = pc.UserError
DiskSpaceError = pc.DiskSpaceError
tick = pc.tick


CODE_ID = pc.code_print(__file__)     # of this program and the shared one: saved work of any other code is never used


# ---------------------------------------------------------------- small helpers
def give_back_memory():
    """Memory of shapes that are not needed any more goes back to the system (glibc keeps it in the program otherwise: GBs
    while the worker processes need them). Nothing happens on other systems."""
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        pass


def look_ahead(paths, workers):
    """The hash of every input file (pc keeps it), all files at the same time instead of one after the other."""
    files = [q for p in paths for q in pc._sig_paths(p, "l1") if q.exists()]
    with ThreadPoolExecutor(max(1, min(workers, len(files) or 1))) as ex:
        list(ex.map(pc._content_whole, files))


def tree_pairs(tree, g, ex, workers, predicate=None):
    """tree.query(g, predicate) in parallel threads: the same pairs in the same order."""
    if workers < 2 or len(g) < 256:
        return tree.query(g, predicate=predicate)
    at = np.linspace(0, len(g), min(len(g) // 128, workers * 8) + 1).astype(int)
    got = list(ex.map(lambda k: tree.query(g[at[k]:at[k + 1]], predicate=predicate), range(len(at) - 1)))
    return np.concatenate([x[0] + a for x, a in zip(got, at)]), np.concatenate([x[1] for x in got])


def tolerance_of(crs):
    """XY tolerance of the model in the units of the working CRS."""
    crs = pyproj.CRS(crs)
    if crs.is_geographic:
        return TOL_DEG
    f = crs.axis_info[0].unit_conversion_factor if crs.axis_info else 1.0
    return TOL_M / (f or 1.0)


def dbf_value(acres):
    """The area as the model stores it in a shapefile Double field (19.11 = 12 significant digits)."""
    return np.array([float("%.11e" % v) for v in np.asarray(acres, dtype=float)])


def empty():
    return np.array([], dtype=object)


_RETRIES, _RETRY_LOCK = [0], threading.Lock()     # operations of this process that needed _on_grids


def _on_grids(fn, tol):
    """fn(grid) on a grid of tol / 10, then tol, then 10 x tol (0.1 mm, 1 mm, 1 cm): a shape GEOS cannot handle at
    one precision never ends the run while a coarser one works."""
    with _RETRY_LOCK:
        _RETRIES[0] += 1
    for grid in (tol / 10, tol):
        try:
            return fn(grid)
        except shapely.errors.GEOSException:
            pass
    return fn(10 * tol)


def take_retries():
    """Operations repeated on a grid since the last call (in this process)."""
    with _RETRY_LOCK:
        n, _RETRIES[0] = _RETRIES[0], 0
    return n


def _overlay(op, a, b, tol):
    """op(a, b); on a topology error retry on repaired inputs snapped to a grid (_on_grids)."""
    try:
        return op(a, b)
    except shapely.errors.GEOSException:
        a, b = pc.repair(a), pc.repair(b)
        return _on_grids(lambda grid: op(a, b, grid_size=grid), tol)


def _union(geoms, tol, snap=False):
    geoms = np.asarray(geoms, dtype=object)
    if len(geoms) == 1 and not snap:
        return geoms[0]
    try:
        return shapely.union_all(geoms, grid_size=tol / 10 if snap else None)
    except shapely.errors.GEOSException:
        geoms = pc.repair(geoms)
        return _on_grids(lambda grid: shapely.union_all(geoms, grid_size=grid), tol)


def hilbert_order(x, y, bits=16):
    """Order of points along a Hilbert curve (spatially compact chunks)."""
    n = 1 << bits
    x0, x1, y0, y1 = np.nanmin(x), np.nanmax(x), np.nanmin(y), np.nanmax(y)
    xi = ((x - x0) / ((x1 - x0) or 1) * (n - 1)).astype(np.int64)
    yi = ((y - y0) / ((y1 - y0) or 1) * (n - 1)).astype(np.int64)
    d = np.zeros(len(x), dtype=np.int64)
    s = n >> 1
    while s > 0:
        rx = (xi & s) > 0
        ry = (yi & s) > 0
        d += s * s * ((3 * rx) ^ ry)
        flip = ~ry
        swap_x = np.where(flip & rx, n - 1 - xi, xi)
        swap_y = np.where(flip & rx, n - 1 - yi, yi)
        xi, yi = np.where(flip, swap_y, swap_x), np.where(flip, swap_x, swap_y)
        s >>= 1
    return np.argsort(d, kind="stable")


def area_m2(geoms, work_crs, area_crs):
    if len(geoms) == 0:
        return np.zeros(0)
    return pc.area_m2(geoms, work_crs, area_crs, 1)


# ---------------------------------------------------------------- inputs
def layer_crs(path):
    """CRS of an input layer (the chosen layer of a GeoPackage; GeoJSON without crs = EPSG:4326)."""
    return pc.vector_crs(path)


def l1_bounds(path):
    """(xmin, ymin, xmax, ymax) of the features of a layer that have a geometry; None when there are none. Kept for the
    file as it is (reading all boxes of a big layer takes seconds)."""
    try:
        st = os.stat(path)
        key = (str(path), st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino, str(pc.layer_kw(path)), pc.fixes_of(path),
               len(pc._STRAY.get(pc._layer_key(path), ())))
    except OSError:
        key = None
    if key is None or key not in _BOUNDS:
        _, lb = pc.vector_bounds(path)
        lb = np.asarray(lb).T
        lb = lb[np.isfinite(lb).all(axis=1)] if len(lb) else lb
        _BOUNDS[key] = None if len(lb) == 0 else (lb[:, 0].min(), lb[:, 1].min(), lb[:, 2].max(), lb[:, 3].max())
    return _BOUNDS[key]


_BOUNDS = {}


def working_crs(final_path, l1_path, assume_crs=False):
    """Working CRS = the CRS of L1 (else of FINAL when L1 has none and --assume-crs is given)."""
    lc, fc = layer_crs(l1_path), layer_crs(final_path)
    if lc and fc:
        return pyproj.CRS(lc)
    if not lc and not fc:
        raise UserError("neither the L1 layer nor the FINAL layer has a coordinate system (.prj missing)")
    if not assume_crs:
        if lc:
            raise no_crs("FINAL layer", final_path, lc, l1_bounds(l1_path))
        raise no_crs("L1 layer", l1_path, fc, l1_bounds(final_path), "the FINAL layer")
    return pyproj.CRS(lc or fc)


def no_crs(what, path, wcrs, box, on="L1"):
    """The end of the run for a layer without a coordinate system. --assume-crs is only advised when the coordinates can lie on
    the other layer (on; its bounds `box` in its system wcrs) in the system of that layer."""
    b, start = l1_bounds(path), f"the {what} {Path(path).name} has no coordinate system (.prj missing)"
    if b is None or box is None or b[0] <= box[2] and box[0] <= b[2] and b[1] <= box[3] and box[1] <= b[3]:
        return UserError(f"{start}. Add one, or add --assume-crs to treat it as being in the coordinate system of {on}")
    unit = "" if pc._is_degrees(b) and pyproj.CRS(wcrs).is_geographic else "degrees and " if pc._is_degrees(b) else "metres and "
    return UserError(f"{start}, and its coordinates are {unit}not on {on} in the coordinate system of {on} (x from {b[0]:,.3f} to {b[2]:,.3f}, "
                     f"y from {b[1]:,.3f} to {b[3]:,.3f}). {pc.SAVE_WITH_CRS}")


def write_valid(path, geoms, crs, lid=False):
    path = Path(path)
    tmp = path.with_name(path.stem + ".tmp.gpkg")
    for q in pc.file_set(tmp, pc.GPKG_SIDECARS).values():
        if q.exists():
            q.unlink()
    fd, fields = ([np.arange(len(geoms), dtype=np.int64)], ["lid"]) if lid else ([], [])
    pyogrio.raw.write(str(tmp), geometry=pc.to_wkb(geoms), field_data=fd, fields=fields, geometry_type="Polygon",
                      crs=pyproj.CRS(crs).to_wkt(), driver="GPKG", layer="v")
    os.replace(tmp, path)


def read_valid(path, bbox=None, lid=False):
    kw = {"bbox": tuple(float(v) for v in bbox)} if bbox is not None else {}
    _, _, wkb, fd = pyogrio.raw.read(str(path), columns=["lid"] if lid else [], **kw)
    g = shapely.from_wkb(wkb) if len(wkb) else empty()
    if lid:
        return g, (np.asarray(fd[0], dtype=np.int64) if len(wkb) else np.zeros(0, dtype=np.int64))
    return g


def plan_chunks(l1, fg, workers, budget, max_per_chunk=None):
    """Split the L1 polygons into spatially compact chunks whose overlay work fits one worker.
    Returns (list of lid arrays, list of bboxes, per-worker byte estimate of the biggest chunk)."""
    n = len(l1)
    if n == 0:
        return [], [], 0
    b = shapely.bounds(l1)
    own = shapely.get_num_coordinates(l1).astype(np.int64)
    w, li, fi = own.copy(), np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64)
    if len(fg):
        ftree = STRtree(fg)
        li, fi = ftree.query(shapely.box(b[:, 0], b[:, 1], b[:, 2], b[:, 3]))
        np.add.at(w, li, shapely.get_num_coordinates(fg)[fi])
    order = hilbert_order((b[:, 0] + b[:, 2]) / 2, (b[:, 1] + b[:, 3]) / 2)
    per_worker = max(budget / max(workers, 1) - WORKER_BASE_BYTES, 32 * 1024 ** 2)
    cap = max(1, int(per_worker / BYTES_PER_VERTEX))
    cap = min(cap, max(2000, int(w.sum() / (max(workers, 1) * 8))))   # several chunks per worker
    chunks, cur, s = [], [], 0
    for i in order:
        if cur and (s + w[i] > cap or (max_per_chunk and len(cur) >= max_per_chunk)):
            chunks.append(np.array(cur, dtype=np.int64))
            cur, s = [], 0
        cur.append(int(i))
        s += int(w[i])
    if cur:
        chunks.append(np.array(cur, dtype=np.int64))
    boxes = [(float(b[c, 0].min()), float(b[c, 1].min()), float(b[c, 2].max()), float(b[c, 3].max())) for c in chunks]
    # w counts a FINAL polygon once per L1 polygon it meets (that is the work); in memory a chunk holds it once
    at = np.zeros(n, dtype=np.int64)
    for k, c in enumerate(chunks):
        at[c] = k
    held = np.bincount(at, own, minlength=len(chunks))
    if len(li):
        once = np.unique(np.stack([at[li], fi]), axis=1)
        held += np.bincount(once[0], shapely.get_num_coordinates(fg)[once[1]], minlength=len(chunks))
    biggest = int(held.max())
    return chunks, boxes, WORKER_BASE_BYTES + biggest * BYTES_PER_VERTEX


# ---------------------------------------------------------------- stage 1: overlay (runs in workers)
def chunk_overlay(task):
    try:
        return _chunk_overlay(task)
    except MemoryError:
        return "memory"


def _near(a, b, tol):
    """shapely.dwithin(a, b, tol). GEOS compares every edge with every edge there: 300,000 corners take 9 s, two million
    minutes. Big polygons are asked first whether they touch (indexed, a second): then they are near for certain."""
    if len(a) == 0 or shapely.get_num_coordinates(b) + shapely.get_num_coordinates(a).max() < 20_000:
        return shapely.dwithin(a, b, tol)
    shapely.prepare(b)
    out = shapely.intersects(b, a)
    if not out.all():
        out[~out] = shapely.dwithin(a[~out], b, tol)
    return out


def _chunk_overlay(task):
    """Per L1 polygon: remaining part (L1 intersected with FINAL) and harvested pieces (L1 minus FINAL,
    single parts) with the flags 'touches remaining' and 'near another L1 polygon' (seam)."""
    tol = task["tol"]
    x0, y0, x1, y1 = task["bbox"]
    m = 4 * tol
    lg, llid = read_valid(task["l1"], (x0 - m, y0 - m, x1 + m, y1 + m), lid=True)
    fg = read_valid(task["final"], (x0 - m, y0 - m, x1 + m, y1 + m))
    pos = {int(v): k for k, v in enumerate(llid)}
    shapely.prepare(fg)
    ftree, ltree = STRtree(fg), STRtree(lg)
    r_out, rl_out, rs_out, h_out, hl_out, hs_out, hsel_out, overlaps = [], [], [], [], [], [], [], []
    for lid in task["lids"]:
        k = pos[int(lid)]
        L = lg[k]
        fi = ftree.query(L, predicate="intersects")
        if len(fi) == 0:
            rp, dp = empty(), np.array([L], dtype=object)
        else:
            uf = _union(fg[fi], tol)
            rp = pc.polys_only(np.array([_overlay(shapely.intersection, L, uf, tol)], dtype=object))
            dp = pc.polys_only(np.array([_overlay(shapely.difference, L, uf, tol)], dtype=object))
        sel = np.zeros(len(dp), dtype=bool)
        if len(dp) and len(rp):
            rm = rp[0] if len(rp) == 1 else shapely.multipolygons(rp)
            shapely.prepare(rm)
            sel = _near(dp, rm, tol)
        seam_d, seam_r = np.zeros(len(dp), dtype=bool), np.zeros(len(rp), dtype=bool)
        nb = ltree.query(L, predicate="dwithin", distance=tol)
        for j in nb[nb != k]:
            lj = lg[j]
            near = _near(dp, lj, tol) if len(dp) else np.zeros(0, dtype=bool)
            seam_d |= near
            if len(rp):
                seam_r |= _near(rp, lj, tol)
            if pc.relate(L, lj, "T********"):
                overlaps.append((int(lid), int(llid[j])))
            need = near & ~sel
            if need.any():   # remaining cane of the neighbour polygon next to these pieces
                bb = shapely.bounds(dp[need])
                box = shapely.box(bb[:, 0].min() - 2 * tol, bb[:, 1].min() - 2 * tol,
                                  bb[:, 2].max() + 2 * tol, bb[:, 3].max() + 2 * tol)
                fj = ftree.query(box, predicate="intersects")
                if len(fj):
                    lc = _overlay(shapely.intersection, lj, box, tol)
                    rj = pc.polys_only(np.array([_overlay(shapely.intersection, lc, _union(fg[fj], tol), tol)],
                                                dtype=object))
                    if len(rj):
                        rjm = rj[0] if len(rj) == 1 else shapely.multipolygons(rj)
                        sel[need] |= _near(dp[need], rjm, tol)
        r_out.append(rp)
        rl_out.append(np.full(len(rp), lid, dtype=np.int64))
        rs_out.append(seam_r)
        h_out.append(dp)
        hl_out.append(np.full(len(dp), lid, dtype=np.int64))
        hs_out.append(seam_d)
        hsel_out.append(sel)
    cat = lambda xs, dt: np.concatenate(xs) if xs else np.zeros(0, dtype=dt)  # noqa: E731
    r, h = cat(r_out, object), cat(h_out, object)
    res = {"r_wkb": pc.to_wkb(r), "r_lid": cat(rl_out, np.int64), "r_seam": cat(rs_out, bool),
           "h_wkb": pc.to_wkb(h), "h_lid": cat(hl_out, np.int64), "h_seam": cat(hs_out, bool),
           "h_sel": cat(hsel_out, bool), "overlaps": overlaps, "lids": np.asarray(task["lids"], dtype=np.int64),
           "retries": take_retries()}
    pc._save(res, task["path"])
    return "ok"


# ---------------------------------------------------------------- stage 2: classes (runs in workers)
def chunk_classes(task):
    try:
        return _chunk_classes(task)
    except MemoryError:
        return "memory"


def _chunk_classes(task):
    """Sliver rule, per-L1-polygon union of class 81, areas of the pieces that need no dissolve."""
    d = pc._load(task["s1"])
    tol, wcrs, acrs = task["tol"], pyproj.CRS(task["work_crs"]), pyproj.CRS(task["area_crs"])
    h = shapely.from_wkb(d["h_wkb"]) if len(d["h_wkb"]) else empty()
    r = shapely.from_wkb(d["r_wkb"]) if len(d["r_wkb"]) else empty()
    hl, hs, sel = d["h_lid"], d["h_seam"], d["h_sel"]
    rl, rs = d["r_lid"], d["r_seam"]
    # pieces below 0.01 m2 are numerical noise of the overlay: dropped here, so they never change
    # class and never bridge two polygons that only touch at a corner
    hm2_all, rm2_all = area_m2(h, wcrs, acrs), area_m2(r, wcrs, acrs)
    hm2, rm2 = hm2_all, rm2_all
    hk, rk = hm2 >= NOISE_M2, rm2 >= NOISE_M2
    st = {"pieces": int(hk.sum()), "touching": 0, "absorbed": 0, "absorbed_acres": 0.0, "touching_acres": 0.0,
          "noise_overlay": int((~hk).sum() + (~rk).sum()), "noise_overlay_m2": float(hm2[~hk].sum() + rm2[~rk].sum()),
          "final_on_l1": float(rm2.sum()) / ACRE_M2}
    h, hl, hs, sel, hm2 = h[hk], hl[hk], hs[hk], sel[hk], hm2[hk]
    r, rl, rs = r[rk], rl[rk], rs[rk]
    absorbed = np.zeros(len(h), dtype=bool)
    st["touching"] = int(sel.sum())
    if sel.any():
        ac = hm2[sel] / ACRE_M2
        st["touching_acres"] = float(ac.sum())
        if task["rule"]:
            small = dbf_value(ac) <= dbf_value([task["sliver_acres"]])[0]      # (a limit typed in rai or m2 is converted)
            absorbed[np.flatnonzero(sel)[small]] = True
            st["absorbed"], st["absorbed_acres"] = int(small.sum()), float(ac[small].sum())
    g81, s81, l81 = [], [], []
    ab_lids = np.unique(hl[absorbed])
    keep_r = ~np.isin(rl, ab_lids)
    g81.append(r[keep_r])
    s81.append(rs[keep_r])
    l81.append(rl[keep_r])
    for lid in ab_lids:
        mr, mh = rl == lid, absorbed & (hl == lid)
        parts = pc.polys_only(np.array([_union(np.concatenate([r[mr], h[mh]]), tol)], dtype=object))
        g81.append(parts)
        s81.append(np.full(len(parts), bool(rs[mr].any() or hs[mh].any())))
        l81.append(np.full(len(parts), lid, dtype=np.int64))
    g81, s81, l81 = np.concatenate(g81), np.concatenate(s81), np.concatenate(l81)
    g82, s82, l82 = h[~absorbed], hs[~absorbed], hl[~absorbed]
    geoms = np.concatenate([g81, g82])
    cls = np.concatenate([np.full(len(g81), REMAIN, dtype=np.int32), np.full(len(g82), HARVEST, dtype=np.int32)])
    seam = np.concatenate([s81, s82])
    lids = np.concatenate([l81, l82])
    fin = geoms[~seam]
    # every L1 polygon is split by the overlay into its remaining and harvested pieces, so the sum of
    # all piece areas (noise included) is the area of the chunk's L1 polygons
    l1m2 = float(hm2_all.sum() + rm2_all.sum())
    st["retries"] = take_retries()
    res = {"fin_wkb": pc.to_wkb(fin), "fin_cls": cls[~seam], "fin_m2": area_m2(fin, wcrs, acrs),
           "seam_wkb": pc.to_wkb(geoms[seam]), "seam_cls": cls[seam], "seam_lid": lids[seam],
           "l1_m2": l1m2, "stats": st}
    pc._save(res, task["path"])
    return "ok"


# ---------------------------------------------------------------- dissolve of seam pieces (main process)
def _edge_pairs(geoms, lids, tol, workers):
    """Pairs (a, b) of pieces of different L1 polygons that share an edge or overlap. Pieces that are
    only within the tolerance of each other count when their boundaries run together for more than
    10 x tolerance (not a corner contact). Returns (a, b, tolerance_only flags)."""
    bb = shapely.bounds(geoms)
    a, b = STRtree(geoms).query(shapely.box(bb[:, 0] - tol, bb[:, 1] - tol, bb[:, 2] + tol, bb[:, 3] + tol))
    m = (a < b) & (lids[a] != lids[b])
    a, b = a[m], b[m]

    def near_enough(ix):                       # (every a belongs to one thread only: prepared shapes are not shared)
        if len(ix) == 0:
            return np.zeros(0, dtype=bool)
        own = np.unique(a[ix])
        shapely.prepare(geoms[own])
        hit = shapely.dwithin(geoms[a[ix]], geoms[b[ix]], tol)
        shapely.destroy_prepared(geoms[own])
        return hit

    if len(a):                                 # the distance test takes the time: in threads, cut where a changes
        cuts = np.searchsorted(a, a[np.linspace(0, len(a) - 1, workers * 16 + 1).astype(int)[1:-1]])
        with ThreadPoolExecutor(max(1, workers)) as ex:
            m = np.concatenate(list(ex.map(near_enough, np.split(np.arange(len(a)), np.unique(cuts)))))
        a, b = a[m], b[m]
    if len(a) == 0:
        return a, b, np.zeros(0, dtype=bool)

    def rel(ix):
        ga, gb = geoms[a[ix]], geoms[b[ix]]
        return pc.relate(ga, gb, "T********") | pc.relate(ga, gb, "****1****")

    parts = np.array_split(np.arange(len(a)), max(1, min(len(a) // 2000, workers * 4)))
    with ThreadPoolExecutor(max(1, workers)) as ex:
        exact = np.concatenate(list(ex.map(rel, parts)))
    near = np.flatnonzero(~exact)
    loose = np.zeros(len(a), dtype=bool)
    if len(near):
        ba, bb = shapely.bounds(geoms[a[near]]), shapely.bounds(geoms[b[near]])
        box = shapely.box(np.maximum(ba[:, 0], bb[:, 0]) - 2 * tol, np.maximum(ba[:, 1], bb[:, 1]) - 2 * tol,
                          np.minimum(ba[:, 2], bb[:, 2]) + 2 * tol, np.minimum(ba[:, 3], bb[:, 3]) + 2 * tol)
        la = shapely.intersection(shapely.boundary(geoms[a[near]]), box)
        lb = shapely.intersection(shapely.boundary(geoms[b[near]]), box)
        shared = shapely.length(shapely.intersection(la, shapely.buffer(lb, tol, quad_segs=2)))
        loose[near] = shared > 10 * tol
    keep = exact | loose
    return a[keep], b[keep], loose[keep]


def dissolve(geoms, lids, tol, workers, label, budget=None):
    """Union pieces that share an edge or overlap (connected groups only, never one union over
    everything), split to single parts."""
    n = len(geoms)
    if n == 0:
        return empty()
    a, b, loose = _edge_pairs(geoms, lids, tol, workers)
    parent = np.arange(n)

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for x, y in zip(a.tolist(), b.tolist()):
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[ry] = rx
    roots = np.fromiter((find(i) for i in range(n)), dtype=np.int64, count=n)
    snap_roots = set(roots[a[loose]].tolist()) if loose.any() else set()
    order = np.argsort(roots, kind="stable")
    groups = np.split(order, np.flatnonzero(np.diff(roots[order])) + 1)
    single = np.array([g[0] for g in groups if len(g) == 1], dtype=np.int64)
    multi = sorted((g for g in groups if len(g) > 1), key=len, reverse=True)
    out = [geoms[single]]
    total, done, last = len(multi), [0], [time.time()]

    def report():
        if time.time() - last[0] > 10:
            print(f"  dissolve {label}: {done[0]:,} of {total:,} groups", flush=True)
            last[0] = time.time()

    def union_groups(gs):
        res = []
        for g in gs:
            res.append(_union(geoms[g], tol, roots[g[0]] in snap_roots))
            done[0] += 1
        return res

    res = []
    for g in [g for g in multi if len(g) > 256]:   # a very large polygon: parallel tree reduction
        nv = int(shapely.get_num_coordinates(geoms[g]).sum())
        if budget and nv * 16 * 8 > budget:
            raise UserError(f"one output polygon is too large for the memory budget ({nv:,} vertices); "
                            f"raise --max-memory-gb")
        snap = roots[g[0]] in snap_roots
        cur = geoms[g][pc._spatial_order(geoms[g])]
        with ThreadPoolExecutor(max(1, workers)) as ex:
            while len(cur) > 1:
                cur = np.array(list(ex.map(lambda c: _union(c, tol, snap), [cur[i:i + 16] for i in range(0, len(cur), 16)])),
                               dtype=object)
                report()
        res.append(cur[0])
        done[0] += 1
    small = [g for g in multi if len(g) <= 256]
    if small:
        k = max(1, workers * 8)
        with ThreadPoolExecutor(max(1, workers)) as ex:
            futs = [ex.submit(union_groups, small[i::k]) for i in range(k)]
            while True:
                _, nd = wait(futs, timeout=2)
                report()
                if not nd:
                    break
            for f in futs:
                res.extend(f.result())
    if res:
        out.append(pc.polys_only(np.array(res, dtype=object)))
    return np.concatenate(out)


def trim_harvested(g81, g82, l82, tol):
    """82 minus 81 where they overlap (only possible where L1 polygons overlap). Returns (pieces, lids, n cut)."""
    if len(g81) == 0 or len(g82) == 0:
        return g82, l82, 0
    tree = STRtree(g81)
    i82, i81 = tree.query(g82, predicate="intersects")
    if len(i82):
        ov = pc.relate(g82[i82], g81[i81], "T********")
        i82, i81 = i82[ov], i81[ov]
    if len(i82) == 0:
        return g82, l82, 0
    hit = np.unique(i82)
    keep = np.ones(len(g82), dtype=bool)
    keep[hit] = False
    gs, ls = [g82[keep]], [l82[keep]]
    for k in hit:
        parts = pc.polys_only(np.array([_overlay(shapely.difference, g82[k], _union(g81[i81[i82 == k]], tol), tol)],
                                       dtype=object))
        gs.append(parts)
        ls.append(np.full(len(parts), l82[k], dtype=np.int64))
    return np.concatenate(gs), np.concatenate(ls), len(hit)


# ---------------------------------------------------------------- previous report (harvested stays harvested)
_class_code, _codes_of, class_columns, drawn_edges = pc.class_code, pc.codes_of, pc.class_columns, pc.drawn_edges
_ASKED = [None]                       # the field named with --class-field


def class_field(path, report=False):
    """The field with the classes of a layer by the one rule of all tools (pc.class_field): (name, class codes per row, the
    values, how), or (None, None, None, None). report = the layer must hold classes."""
    name, how = pc.class_field(path, report, _ASKED[0])
    if name is None:
        return None, None, None, None
    asked = _ASKED[0] and next((n for n in pc.vector_info(path)["fields"] if n.casefold() == _ASKED[0].casefold()), None)
    if how == "own" and asked and asked != name:
        warn(f"the layer {Path(path).name} has a field '{name}': it is the class, and '{asked}' (--class-field) is not used.")
    vals = pc.vector_read(path, read_geometry=False, columns=[name])[3][0]
    return name, _codes_of(vals)[0], vals, how


def ask_class_field(name, paths):
    """--class-field for this run (None = not given): one of the layers (L1 too: it can be the last report) must have such a field."""
    _ASKED[0] = name or None
    files = [p for p in paths if Path(p).is_file() and Path(p).suffix.lower() in pc.VECTOR_EXTS]
    if name and not any(str(n).casefold() == name.casefold() for p in files for n in pc.vector_info(p).get("fields", [])):
        raise UserError(f"--class-field: no layer that holds classes has a field '{name}'")


def say_class_field(who, found, say=None):
    """The lines about the class field that is used (found = class_field(path)): when it is not `predicted`, and when it holds
    words."""
    cf, _, vals, how = found
    say = say or say_line
    pc.say_class_field(who, cf, how, say)
    words = {str(v).strip(): pc.word_code(v) for v in set(np.asarray(vals, dtype=object).tolist()) if pc.word_code(v)} \
        if vals is not None else {}
    if words:
        say(f"{who} has its classes as words",
            ", ".join(f"{w} = {c}" for w, c in sorted(words.items(), key=lambda t: (t[1], t[0]))[:8]))


def read_previous(path, wcrs, workers=1, assume_crs=False, area_crs=None, quiet=False):
    """Harvested (82) polygons of the previous report in the working CRS: polygon parts only, invalid
    shapes repaired, multi-parts split. Returns (polygons, info) - info: polygon counts, the
    other classes found, what was repaired and, with area_crs, the acres of ALL its polygons (all_acres). quiet = its lines
    are only kept (info['said'])."""
    path = Path(path)
    try:
        info = pc.vector_info(path)
    except Exception as e:
        raise UserError(f"cannot read the previous report {path.name}: {e}")
    said = []                                                    # (these lines belong to the saved work too)

    def fixed(problem, action):                                  # (action None: a WARNING)
        said.append([problem, action])
        if not quiet:
            say_line(problem, action)
    try:
        found = cf, _, _, _ = class_column(path)
    except UserError:
        raise
    except Exception as e:
        raise UserError(f"cannot read the previous report {path.name}: {str(e).splitlines()[0][:200]}")
    say_class_field(f"the previous report {path.name}", found, fixed)
    if cf is None:
        raise pc.no_class_field(f"the previous report {path.name}", path)
    if found[3] == "own":
        pc.say_unused_classes(f"the previous report {path.name}", path, cf, fixed)
    try:
        meta, _, wkb, fd = pc.vector_read(path, read_geometry=True, columns=[cf])
    except Exception as e:
        raise UserError(f"cannot read the previous report {path.name}: {str(e).splitlines()[0][:200]}")
    codes = np.array([_class_code(v) for v in fd[0]], dtype=object) if len(fd) else np.zeros(0, dtype=object)
    is82 = np.array([c == HARVEST for c in codes], dtype=bool)
    if is82.any() and isinstance(next(v for v, m in zip(fd[0], is82) if m), str) \
            and not any(pc.word_code(v) for v in set(fd[0].tolist())):
        fixed(f"the previous report {path.name} stores its classes as text", "they are read as numbers")
    seen, once = set(), np.ones(len(wkb), dtype=bool)
    for i, k in enumerate(zip(wkb, is82)):
        once[i] = k[0] is None or k not in seen
        seen.add(k)
    at = np.flatnonzero(once)
    if not once.all():
        fixed(f"the previous report {path.name} holds {pc.plural(int((~once).sum()), 'polygon')} twice",
              "each is counted once")
        wkb, codes, is82, fd = wkb[once], codes[once], is82[once], [fd[0][once]]
    unknown = sorted({str(v).strip() for v, c in zip(fd[0], codes) if c is None and not pc.is_blank(v)}) if len(fd) else []
    others = {}
    for c in codes[~is82]:
        if c == REMAIN:
            continue
        k = "no value" if c is None else str(c)
        others[k] = others.get(k, 0) + 1
    g, rep, crs_other = _polygons_in(path, "previous report", meta, wkb[is82], wcrs, workers, assume_crs, None, at[is82])
    info = {"rows": int(len(codes)), "rows82": int(is82.sum()), "others": others, "repairs": rep,
            "crs_other": crs_other, "said": said, "unknown": unknown, "name": path.name, "path": path}
    if area_crs is not None:
        rest, by = np.flatnonzero(~is82), {str(HARVEST): float(area_m2(g, wcrs, area_crs).sum())}

        def part(ix):                                            # area per class, and a few points for the place check
            p = [(k, _polygons_in(path, "previous report", meta, wkb[jx], wcrs, 1, assume_crs)[0]) for k, jx in
                 ((k, ix[[codes[i] == k for i in ix]]) for k in set(codes[ix].tolist()))]
            pts = [shapely.point_on_surface(q[::max(1, len(q) // 10)]) for _, q in p if len(q)]
            return [(k, float(area_m2(q, wcrs, area_crs).sum())) for k, q in p], pts
        points = [empty()]
        with ThreadPoolExecutor(max(1, workers)) as ex:          # in parts: never all polygons in memory at once
            for sums, pts in ex.map(part, [ix for ix in np.array_split(rest, max(1, len(rest) // 2000)) if len(ix)]):
                points += pts
                for k, m2 in sums:
                    k = "no value" if k is None else str(k)
                    by[k] = by.get(k, 0.0) + m2
        info["all_acres"] = sum(by.values()) / ACRE_M2
        info["acres_by"] = {k: v / ACRE_M2 for k, v in by.items()}
        info["points"] = np.concatenate(points)
        info["rest"] = lambda: rows_polygons(path, "previous report", np.array([_class_code(v) != HARVEST for v in fd[0]]),
                                             wcrs, workers, assume_crs)
    return g, info


def _polygons_in(path, what, meta, wkb, wcrs, workers, assume_crs, edges=None, rows=None):
    """Polygon parts of the rows read from a layer, repaired, in the working CRS: (polygons, repairs, True when
    the layer is in another CRS). edges = longest edge in metres that is projected without extra corners (None: any).
    rows = the numbers of these rows in the file when they are not all of it (for the lines about them)."""
    crs = meta.get("crs") or ("EPSG:4326" if pc.is_geojson(path) else None)
    if crs is None and not assume_crs:
        raise UserError(f"the {what} {path.name} has no coordinate system (.prj missing). Add one, or add "
                        f"--assume-crs to treat it as being in the coordinate system of L1")
    g, bad = pc.from_wkb_safe(wkb) if len(wkb) else (empty(), 0)
    rep = {"unreadable": bad} if bad else {}
    keep = ~shapely.is_missing(g)
    keep[keep] = ~shapely.is_empty(g[keep])
    other = bool(crs) and pyproj.CRS(crs) != pyproj.CRS(wcrs)
    if other and keep.any():
        g = g.copy()
        g[keep] = drawn_edges(g[keep], crs, edges) if edges else g[keep]
    if len(g) and rows is not None:
        rep["row_ids"] = rows
    g = pc.project_clean(g, crs if other else None, wcrs, workers, rep)[0] if len(g) else empty()
    return g, rep, other


_CLOUD_ROWS = {}                      # cloud file that is a harvest report -> its rows of class 232 (look_at_cloud)


def cloud_rows(path):
    """The rows of the cloud file that are cloud: all of them, or those of class 232 (see look_at_cloud)."""
    return _CLOUD_ROWS.get(Path(path), slice(None))


def look_at_cloud(path):
    """A cloud file is a plain cloud layer: all its polygons count. It is a harvest report when its class field (`predicted`,
    else a field whose name says class, CLASS_FIELDS) holds nothing but 81, 82 and 232, as numbers or words, with 81 or 82
    among them: then only its rows of class 232 are cloud, and without any the run stops. Such a field with other values that
    differ is a WARNING, and so is a field of another name that looks like the class (pc.class_hints) and says of some polygons
    that they are no cloud. Anything else in the fields says nothing. Used by the run and by --check."""
    path = Path(path)
    _CLOUD_ROWS.pop(path, None)
    names = [str(n) for n in pc.vector_info(path).get("fields", [])]
    own = next((n for n in names if n.casefold() == "predicted"), None)
    asked = next((n for n in names if n != own and n.casefold() == (_ASKED[0] or "").casefold()), None)
    cols = {n: _codes_of(col) for n, col in pc.read_columns(path, [n for n in names if n in (own, asked) or n.casefold() in CLASS_FIELDS]).items()}
    if own and cols[own][1] - {None}:                           # (it has values: no other field is asked)
        cols = {own: cols[own]}
    elif asked:
        cols = {asked: cols[asked]}
    kinds = {n: k - {None} for n, (_, k) in cols.items()}
    reports = {n: np.array([c == CLOUD for c in cols[n][0]], dtype=bool) for n, k in kinds.items()
               if k <= set(CLASS_NAMES) and k & {REMAIN, HARVEST}}
    if reports:
        name, rows = max(reports.items(), key=lambda x: x[1].any())
        if not rows.any():
            raise UserError(f"the cloud file {path.name} is a harvest report without cloud (its field '{name}' holds 81 or 82 and no 232), "
                            f"not a cloud layer. Give the polygons drawn around the clouds, or leave the cloud out.")
        two = [n for n, x in reports.items() if x.any() and (x != rows).any()]
        if two:
            raise UserError(f"the cloud file {path.name} is a harvest report, and its fields '{name}' and '{two[0]}' hold different "
                            f"classes. Name the right one with --class-field, or rename it to 'predicted'.")
        _CLOUD_ROWS[path] = rows
        pc.fixed(f"the cloud file {path.name} is a harvest report (its field '{name}' holds 81 / 82 / 232)",
                 f"only its {pc.plural(int(rows.sum()), 'cloud polygon')} (232) {'is' if rows.sum() == 1 else 'are'} used")
        return
    if own in cols:
        codes = cols[own][0]
        n = sum(c != CLOUD for c in codes)
        if n and (n < len(codes) or kinds[own] & {REMAIN, HARVEST}):
            warn(f"{n:,} of the {len(codes):,} polygons of the cloud file {path.name} are not 232 in its field '{own}'. All its "
                 f"polygons are taken as cloud. Check that it is the cloud file.")
            return
    looks = [n for n, k in kinds.items() if n != own and k & {REMAIN, HARVEST} and (
        {str(x) for x in k} <= pc.CLASS_CODES or CLOUD in k and len(k) <= 10
        or pc.worded(pc.read_columns(path, [n])[n]))]
    if looks:
        warn(f"the cloud file {path.name} looks like a harvest report: its field{'s' if len(looks) > 1 else ''} "
             f"{', '.join(repr(n) for n in looks)} {'hold' if len(looks) > 1 else 'holds'} the classes 81, 82 or 232. All its polygons are taken as "
             f"cloud. If it is a report, give the polygons drawn around the clouds.")
        return
    for n in cols:                                              # (a cloud mask with its clear ground, a scale, ...)
        found = {v for v in pc.read_columns(path, [n])[n].tolist() if not pc.is_blank(v)} if n != own else ()
        found = sorted({str(v).strip() if isinstance(v, str) or _class_code(v) is None else str(_class_code(v)) for v in found})
        if len(found) > 1:
            warn(f"the polygons of the cloud file {path.name} have different values in its field '{n}' ({', '.join(found[:5])}"
                 f"{', ...' if len(found) > 5 else ''}). All its polygons count as cloud. If some of them are not cloud, delete them from the file.")
            return
    hints = [n for n in pc.class_hints(path, own) if n not in cols and _codes_of(pc.read_columns(path, [n])[n])[1] - {None, CLOUD}]
    if hints:
        many = len(hints) > 1
        warn(f"the field{'s' if many else ''} {_names(hints)} of the cloud file {path.name} look{'' if many else 's'} like the class of a harvest "
             f"report, but it is not certain, so {'they are' if many else 'it is'} not used: all its polygons are taken as cloud. If only some of "
             f"them are cloud, name the {'right ' if many else ''}field with --class-field{'' if many else ' ' + hints[0]}, or delete the others from the file.")


def _names(fields):
    """'a' / 'a' and 'b' / 'a', 'b' and 'c'"""
    q = [repr(n) for n in fields]
    return " and ".join([", ".join(q[:-1]), q[-1]] if len(q) > 1 else q)


def refuse_copies(cloud, others):
    """Stop when the cloud file is a copy of another input; others = [(file, what it is)]."""
    for p, what in others:
        if same_input(cloud, p, shapes=True):
            raise UserError(f"the cloud file {cloud.name} is a copy of the {what} {p.name}. Give the file with the cloud polygons.")


def read_cloud(path, wcrs, workers=1, assume_crs=False, edges=None):
    """Cloud polygons in the working CRS (the rows of cloud_rows), invalid shapes repaired; long
    edges stay where they were drawn (edges = longest one in metres without extra corners, see drawn_edges). Returns (polygons, repairs)."""
    path = Path(path)
    try:
        meta, _, wkb, _ = pc.vector_read(path, read_geometry=True, columns=[])
    except UserError:
        raise
    except Exception as e:
        raise UserError(f"cannot read the cloud file {path.name}: {str(e).splitlines()[0][:200]}")
    rows = cloud_rows(path)
    g, rep, _ = _polygons_in(path, "cloud file", meta, wkb[rows], wcrs, workers, assume_crs, edges or CLOUD_EDGE_M, np.arange(len(wkb))[rows])
    if len(g) == 0:
        raise UserError(f"the cloud file {path.name} has no usable polygons. Leave it out when there is no cloud.")
    return g, rep


def _real_parts(geoms, tol, wcrs, area_crs):
    """True for the parts that are real area, False for slivers: below NOISE_M2, or on average narrower than
    SLIVER_TOLS x the tolerance (1 cm in metres): such a part comes from two layers whose edges do not
    match exactly (other vertices, a projection round trip), not from a real piece of the field. A narrow strip with
    a wider piece on it (something is left when 1 cm is taken off all around) is real."""
    if len(geoms) == 0:
        return np.zeros(0, dtype=bool)
    per = shapely.length(geoms)
    width = np.divide(2 * shapely.area(geoms), per, out=np.zeros(len(geoms)), where=per > 0)
    big, wide = area_m2(geoms, wcrs, area_crs) >= NOISE_M2, width >= SLIVER_TOLS * tol
    for i in np.flatnonzero(big & ~wide):
        core = shapely.buffer(geoms[i], -SLIVER_TOLS * tol)
        wide[i] = not shapely.is_empty(core) and area_m2(np.array([core]), wcrs, area_crs)[0] >= NOISE_M2
    return big & wide


def _vmap(ex, workers, fn, *arrays):
    """fn over equal-length geometry arrays, in parallel threads (shapely frees the GIL); one result array."""
    n = len(arrays[0])
    if n == 0:
        return np.zeros(0, dtype=object)
    ixs = [ix for ix in np.array_split(np.arange(n), max(1, min(n // 64, workers * 4))) if len(ix)]
    return np.concatenate(list(ex.map(lambda ix: fn(*(x[ix] for x in arrays)), ixs)))


def _fit_to(U, P, tol):
    """U with its vertices moved onto the vertices and edges of P where they are within SLIVER_TOLS x the
    tolerance (1 cm): the edges of the previous report then run exactly along the edges of this run, so
    the cut makes no hairline slivers or spikes (they could cross themselves after the projection to
    EPSG:4326). U was simplified by the tolerance before (extra vertices of a projection removed).
    Snapping can break a shape (a hole that touches the outline): then, or when the area changes by more
    than 1 cm along the outline, the unsnapped U is kept (never repaired: a repair can drop a hole and
    make cane that was never harvested look harvested)."""
    m = 2 * SLIVER_TOLS * tol                # only the part of P near U (a big field: far fewer vertices);
    b = shapely.bounds(U)                      # the clip edges lie beyond the snap distance from U
    near = P.copy()
    big = shapely.get_num_coordinates(P) > 2000
    if big.any():
        box = shapely.box(b[big, 0] - m, b[big, 1] - m, b[big, 2] + m, b[big, 3] + m)
        try:
            near[big] = shapely.intersection(P[big], box)
        except shapely.errors.GEOSException:
            pass
    try:
        s = shapely.snap(U, near, SLIVER_TOLS * tol)
    except shapely.errors.GEOSException:
        return U
    ok = shapely.is_valid(s) & np.isin(shapely.get_type_id(s), (3, 6))
    ok &= np.abs(shapely.area(s) - shapely.area(U)) <= SLIVER_TOLS * tol * shapely.length(U)
    return np.where(ok, s, U)


def _cut(op, P, U, tol):
    try:
        return op(P, U)
    except shapely.errors.GEOSException:
        return np.array([_overlay(op, p, u, tol) for p, u in zip(P, U)], dtype=object)


def _shared_again(a, b, tol):
    """The area two polygons share, without an intersection: area a + area b - area of the union, and the same with both
    on a grid of 1 mm; the smaller of the two (units of the coordinate system)."""
    out = np.inf
    for grid in (None, tol):
        try:
            x, y = (a, b) if grid is None else (shapely.set_precision(a, grid), shapely.set_precision(b, grid))
            out = min(out, shapely.area(x) + shapely.area(y) - shapely.area(shapely.union(x, y, grid_size=grid)))
        except shapely.errors.GEOSException:                       # (the other way decides)
            pass
    return max(0.0, out)


def confirmed(m2, size, a, b, tol, ex):
    """The m2 of land that pairs of polygons share, as far as a second way of measuring confirms it: GEOS can give a wrong
    intersection of two valid polygons without an error. m2 = measured from the intersection, size = the same in the units of
    the coordinate system; both per pair, > 0."""
    again = np.array(list(ex.map(lambda k: _shared_again(a[k], b[k], tol), range(len(a)))), dtype=float)
    out = m2 * np.minimum(1.0, again / size)
    return np.where(out >= NOISE_M2, out, 0.0)


def even_parts(size, n):
    """Rows split into at most n parts of nearly equal total size (the biggest ones are spread over the parts)."""
    order = np.argsort(-np.asarray(size), kind="stable")
    return [np.sort(order[k::n]) for k in range(min(n, len(order)))]


def _parts(g):
    """Polygon parts of each geometry and the row each part comes from."""
    parts, ix = shapely.get_parts(g, return_index=True)
    m = (shapely.get_type_id(parts) == 3) & ~shapely.is_empty(parts)
    if (~m).any():                         # collections: their polygon parts
        sub, si = shapely.get_parts(parts[~m], return_index=True)
        sm = (shapely.get_type_id(sub) == 3) & ~shapely.is_empty(sub)
        parts = np.concatenate([parts[m], sub[sm]])
        ix = np.concatenate([ix[m], ix[~m][si[sm]]])
    return parts, ix


def _moments(g):
    """Area and second moments (xx, yy, xy) of single polygons about the corner of their box: holes count as holes."""
    b = shapely.bounds(g)
    rings, gi = shapely.get_rings(g, return_index=True)
    xy, ri = shapely.get_coordinates(rings, return_index=True)
    xy = xy - b[gi[ri], :2]
    x0, y0, x1, y1 = xy[:-1, 0], xy[:-1, 1], xy[1:, 0], xy[1:, 1]
    c = np.where(ri[1:] == ri[:-1], x0 * y1 - x1 * y0, 0.0)
    v = [c / 2, c * (x0 * x0 + x0 * x1 + x1 * x1) / 12, c * (y0 * y0 + y0 * y1 + y1 * y1) / 12,
         c * (x0 * y1 + 2 * x0 * y0 + 2 * x1 * y1 + x1 * y0) / 24]
    per_ring = np.stack([np.bincount(ri[1:], w, minlength=len(rings)) for w in v], 1)
    shell = np.ones(len(rings), dtype=bool)
    shell[1:] = gi[1:] != gi[:-1]
    per_ring *= (np.sign(per_ring[:, 0]) * np.where(shell, 1, -1))[:, None]
    return np.stack([np.bincount(gi, per_ring[:, k], minlength=len(g)) for k in range(4)], 1)


def _same_shape(a, b, tol):
    """True where two single polygons are the same land, whatever corners lie on their straight edges: same box and centre
    (1 mm), same area (half the noise size), same length (1 cm), same second moments. Much faster than cutting them."""
    m = tol / TOL_M                                          # units of the coordinate system per metre
    ok = (np.abs(shapely.bounds(a) - shapely.bounds(b)) <= tol).all(axis=1)
    for f, lim in ((shapely.area, NOISE_M2 / 2 * m * m), (shapely.length, 0.01 * m)):
        k = np.flatnonzero(ok)
        ok[k] = np.abs(f(a[k]) - f(b[k])) <= lim
    k = np.flatnonzero(ok)
    if len(k):
        ok[k] = shapely.distance(shapely.centroid(a[k]), shapely.centroid(b[k])) <= tol
        k = np.flatnonzero(ok)
    if len(k):
        p, box = _moments(a[k]), shapely.bounds(a[k])
        size = np.hypot(box[:, 2] - box[:, 0], box[:, 3] - box[:, 1])
        ok[k] = (np.abs(p - _moments(b[k]))[:, 1:] <= NOISE_M2 * m * m * size[:, None] ** 2).all(axis=1)
    return ok


def shared_land(p, others, tree, tol):
    """Pairs of the polygons p and `others` (tree = their STRtree) that share land: (rows of p, rows of others, the shared
    land; None = the two are the same shape). `others` must not overlap each other. One thread; the callers split the work."""
    i, j = tree.query(p)
    if len(i) == 0:
        return i, j, empty()
    same = _same_shape(p[i], others[j], tol)
    i0, j0 = i[same], j[same]
    done = np.zeros(len(p), dtype=bool)
    done[i0] = True
    left = np.flatnonzero(~done)
    i, j = tree.query(p[left], predicate="intersects")
    i = left[i]
    land = _cut(shapely.intersection, p[i], others[j], tol) if len(i) else empty()
    none = np.full(len(i0), None, dtype=object)
    return np.concatenate([i0, i]), np.concatenate([j0, j]), np.concatenate([none, land])


def split_by_previous(P, U, tol, wcrs, area_crs, ex, workers):
    """Remaining (81) polygons P against U, for each the union of the previous harvested polygons it shares
    area with. Per polygon: (parts that stay 81, parts that become 82), or None when no real part changes.
    U is first fitted to the edges of P (_fit_to). The 81 parts are P minus U (slivers of the cut joined
    to them, slivers of the rest given to 82); the 82 part is then P minus those 81 parts, so 81 and 82
    share the same vertices along the cut (no hairline overlap) and together cover P.
    Returns (results, U fitted)."""
    out = [None] * len(P)
    if len(P) == 0:
        return out, U
    U = _vmap(ex, workers, lambda u, p: _fit_to(u, p, tol), U, P)
    cut, ci = _parts(_vmap(ex, workers, lambda p, u: _cut(shapely.intersection, p, u, tol), P, U))
    real = _real_parts(cut, tol, wcrs, area_crs)
    rows = np.unique(ci[real])
    if len(rows) == 0:
        return out, U
    rem, ri = _parts(_vmap(ex, workers, lambda p, u: _cut(shapely.difference, p, u, tol), P[rows], U[rows]))
    ri = rows[ri]
    keep = _real_parts(rem, tol, wcrs, area_crs)
    g81s = {}
    for r in rows:
        mc, mr = ci == r, ri == r
        g81 = rem[mr & keep]
        if len(g81):                       # slivers of the cut stay remaining
            g81s[r] = np.concatenate([g81, cut[mc & ~real]])
        else:                              # nothing real stays remaining: all of P becomes 82
            out[r] = (empty(), np.array([P[r]], dtype=object))
    if g81s:
        rr = np.array(sorted(g81s), dtype=np.int64)
        g81u = np.empty(len(rr), dtype=object)
        g81u[:] = list(ex.map(lambda r: _union(g81s[r], tol), rr))
        g82, i82 = _parts(_vmap(ex, workers, lambda p, q: _cut(shapely.difference, p, q, tol), P[rr], g81u))
        g81p, i81 = _parts(g81u)
        for k, r in enumerate(rr):
            out[r] = (g81p[i81 == k], g82[i82 == k])
    return out, U


def _real_corners(geoms, tol, ex, workers):
    """Polygons without the vertices that only follow a projected line (densified edges)."""
    if len(geoms) == 0:
        return geoms
    given, geoms = geoms, _vmap(ex, workers, lambda x: shapely.simplify(x, tol, preserve_topology=True), geoms)
    bad = ~shapely.is_valid(geoms)
    if bad.any():
        geoms[bad] = given[bad]                 # with all its vertices it is valid: nothing to repair
    return pc.polys_only(geoms)


def _guard(pieces, U, tol, wcrs, area_crs, ex, workers):
    """Every new piece must lie inside the polygon it was cut with (+ the snap distance). pieces = one array per
    row of U. Returns (number of pieces that do not, their acres outside)."""
    owner = np.repeat(np.arange(len(pieces)), [len(p) for p in pieces])
    ub = _vmap(ex, workers, lambda u: shapely.buffer(u, 2 * SLIVER_TOLS * tol, quad_segs=2), U)
    extra = area_m2(_vmap(ex, workers, lambda x, y: _cut(shapely.difference, x, y, tol), np.concatenate(pieces),
                          ub[owner]), wcrs, area_crs)
    bad = extra > NOISE_M2
    return int(bad.sum()), float(extra[bad].sum()) / ACRE_M2


class ClassFile:
    """A classes file (classified.bin and its later steps): chunks of polygons with class and area, pieces below
    NOISE_M2 left out, counted per class. Written under a temporary name, moved into place at the end."""

    def __init__(self, dst):
        self.dst, self.tmp = Path(dst), Path(str(dst) + ".tmp")
        self.count, self.acres, self.noise = dict.fromkeys(CLASS_NAMES, 0), dict.fromkeys(CLASS_NAMES, 0.0), 0

    def __enter__(self):
        self.fh = open(self.tmp, "wb")
        return self

    def __exit__(self, kind, *_):
        self.fh.close()
        if kind is None:
            os.replace(self.tmp, self.dst)

    def dump(self, wkb, cls, m2):
        ok = m2 >= NOISE_M2
        self.noise += int((~ok).sum())
        wkb, cls, m2 = wkb[ok], cls[ok], m2[ok]
        for c in CLASS_NAMES:
            self.count[c] += int((cls == c).sum())
            self.acres[c] += float(m2[cls == c].sum()) / ACRE_M2
        if len(wkb):
            pickle.dump({"wkb": wkb, "cls": cls, "m2": m2}, self.fh, protocol=4)

    def add(self, geoms, c, wcrs, area_crs):
        if len(geoms):
            self.dump(pc.to_wkb(geoms), np.full(len(geoms), c, dtype=np.int32), area_m2(geoms, wcrs, area_crs))


def apply_previous(classified, prev, dst, wcrs, area_crs, tol, workers, budget=None):
    """Every remaining (81) polygon is cut by the harvested (82) polygons of the previous report: the area
    they share becomes 82 (harvested area never returns to remaining cane). The new 82 pieces and the 82
    polygons they touch are dissolved again. The result is saved like classified.bin (dst).
    Returns the counts of this step."""
    st = {"prev_polys": 0, "prev_acres": float(area_m2(prev, wcrs, area_crs).sum()) / ACRE_M2,
          "prev_outside": 0, "prev_changed": 0, "prev_pieces": 0, "prev_acres_moved": 0.0, "prev_acres_in": 0.0,
          "guard_pieces": 0, "guard_acres": 0.0}
    ex = ThreadPoolExecutor(max(1, workers))
    try:
        prev = _real_corners(prev, tol, ex, workers)
        st["prev_polys"] = int(len(prev))
        tree = STRtree(prev) if len(prev) else None
        inside = np.zeros(len(prev), dtype=bool)
        hit_g, hit_u, hit_at = [], [], []             # 81 polygons that share area with previous 82
        in_m2 = 0.0
        for ci, d in enumerate(pc._iter_chunks(classified)):
            if tree is None or len(d["wkb"]) == 0:
                continue
            g = shapely.from_wkb(d["wkb"])
            a, b = tree.query(g, predicate="intersects")
            if len(a) == 0:
                continue
            parts = np.array_split(np.arange(len(a)), max(1, min(len(a) // 500, workers * 4)))
            ov = np.concatenate(list(ex.map(lambda ix: pc.relate(g[a[ix]], prev[b[ix]], "T********"),
                                            parts)))
            a, b = a[ov], b[ov]                   # shared area, not only a shared edge
            inside[b] = True
            if len(a):                            # previous harvest on this L1 (output polygons never overlap)
                inter = _vmap(ex, workers, shapely.intersection, g[a], prev[b])
                in_m2 += float(area_m2(inter, wcrs, area_crs).sum())
            a81 = d["cls"][a] == REMAIN
            a, b = a[a81], b[a81]
            if len(a) == 0:
                continue
            order = np.argsort(a, kind="stable")
            a, b = a[order], b[order]
            rows, start = np.unique(a, return_index=True)
            for row, grp in zip(rows, np.split(b, start[1:])):
                hit_g.append(g[row])
                hit_u.append(grp)
                hit_at.append((ci, int(row)))
        st["prev_outside"] = int((~inside).sum())
        one = np.array([len(u) == 1 for u in hit_u], dtype=bool)
        U = np.empty(len(hit_u), dtype=object)
        U[one] = prev[[int(u[0]) for u, o in zip(hit_u, one) if o]] if one.any() else U[one]
        many = np.flatnonzero(~one)
        if len(many):
            U[many] = list(ex.map(lambda k: _union(prev[hit_u[k]], tol), many))
        st["prev_acres_in"] = in_m2 / ACRE_M2
        res, _ = split_by_previous(np.array(hit_g, dtype=object), U, tol, wcrs, area_crs, ex, workers)
        # guard: every new 82 piece must lie inside the previous harvest (+ the snap distance)
        rows = [k for k, r in enumerate(res) if r is not None and len(r[1])]
        if rows:
            st["guard_pieces"], st["guard_acres"] = _guard([res[k][1] for k in rows], U[rows], tol, wcrs, area_crs,
                                                           ex, workers)
    finally:
        ex.shutdown()
    changed = {at: r for at, r in zip(hit_at, res) if r is not None}
    new82 = np.concatenate([r[1] for r in changed.values()]) if changed else empty()
    st["prev_changed"], st["prev_pieces"] = len(changed), int(len(new82))
    st["prev_acres_moved"] = float(area_m2(new82, wcrs, area_crs).sum()) / ACRE_M2
    st["_moved"] = new82
    tree82 = STRtree(new82) if len(new82) else None
    pulled = []
    with ClassFile(dst) as out:
        for ci, d in enumerate(pc._iter_chunks(classified)):
            keep = np.ones(len(d["wkb"]), dtype=bool)
            rows81 = [row for (c, row) in changed if c == ci]
            keep[rows81] = False
            if tree82 is not None:             # 82 polygons next to a new 82 piece: dissolved with it below
                i82 = np.flatnonzero(d["cls"] == HARVEST)
                if len(i82):
                    g82 = shapely.from_wkb(d["wkb"][i82])
                    near = np.unique(tree82.query(g82, predicate="dwithin", distance=tol)[0])
                    if len(near):
                        pulled.append(g82[near])
                        keep[i82[near]] = False
            out.dump(d["wkb"][keep], d["cls"][keep], d["m2"][keep])
            if rows81:
                out.add(np.concatenate([changed[(ci, row)][0] for row in rows81]), REMAIN, wcrs, area_crs)
        grp = np.concatenate([new82] + pulled) if len(new82) else empty()
        if len(grp):
            g82 = dissolve(grp, np.arange(len(grp), dtype=np.int64), tol, workers, "82", budget)
            out.add(g82, HARVEST, wcrs, area_crs)
    st.update(n81=out.count[REMAIN], acres81=out.acres[REMAIN], n82=out.count[HARVEST], acres82=out.acres[HARVEST],
              prev_noise=out.noise)
    return st


# ---------------------------------------------------------------- cloud
def _cloud_mask(p, clouds, old82, tol):
    """The part of the cloud near polygon p that was not harvested before (clouds minus old82, cut to the box
    of p plus a margin wider than the snap distance of _fit_to), or None; and the area p shares with the cloud."""
    b, m = shapely.bounds(p), 4 * SLIVER_TOLS * tol
    box = shapely.box(b[0] - m, b[1] - m, b[2] + m, b[3] + m)

    def near(geoms):
        parts = pc.polys_only(np.array([_overlay(shapely.intersection, x, box, tol) for x in geoms], dtype=object))
        return _union(parts, tol) if len(parts) else None

    cloud = near(clouds)
    if cloud is None:
        return None, shapely.Polygon()
    under = _overlay(shapely.intersection, p, cloud, tol)
    old = near(old82) if len(old82) else None
    if old is not None:
        cloud = _overlay(shapely.difference, cloud, old, tol)
    parts = pc.polys_only(np.array([cloud], dtype=object))
    return (shapely.multipolygons(parts) if len(parts) else None), under


def degree_boxes(geoms, wcrs):
    """STRtree of the boxes of polygons in degrees (EPSG:4326), a little too large: a quick look which polygons of a saved file can
    meet them, without projecting the others. The edges of a box are bent in degrees: far less than the 2 % added here."""
    x0, y0, x1, y1 = shapely.bounds(geoms).T
    corners = pc.project_geoms(shapely.multipoints(np.stack([np.stack([x0, x1, x1, x0], 1), np.stack([y0, y0, y1, y1], 1)], 2)), wcrs, 4326, 1)
    a, b, c, d = shapely.bounds(corners).T
    m = 1e-5 + 0.02 * np.maximum(c - a, d - b)
    return STRtree(shapely.box(a - m, b - m, c + m, d + m))


def rule_check(path, prev, cloud, wcrs, area_crs, tol, workers):
    """Read the saved file back and measure, against the polygons as they were given: `not82` = acres that were
    harvested (82) in the previous report and are 81 or 232 now; `not232` = acres under the cloud that were not
    harvested before and are 81 or 82 now; `not_cloud` = acres of 232 outside the cloud. All must be 0. Strips narrower than 2 cm on average are not counted
    (the cut follows edges within 1 cm, see _fit_to). prev / cloud: polygons in the working CRS or None."""
    meta, _, wkb, fd = pc.vector_read(path, read_geometry=True, columns=["predicted"])
    cls = np.asarray(fd[0]).astype(np.int64) if len(wkb) else np.zeros(0, dtype=np.int64)
    out = {}
    with ThreadPoolExecutor(max(1, workers)) as ex:
        ptree = STRtree(prev) if prev is not None and len(prev) else None

        def left(geoms, against):
            """Acres of the real parts the geometries share, pair by pair."""
            if len(geoms) == 0:
                return 0.0
            parts, at = _parts(_vmap(ex, workers, lambda x, y: _cut(shapely.intersection, x, y, tol), geoms, against))
            real = _real_parts(parts, 2 * tol, wcrs, area_crs)
            parts, at = parts[real], at[real]
            if len(at) == 0:
                return 0.0
            pairs, k = np.unique(at, return_inverse=True)        # (never from one raw intersection)
            m2 = confirmed(np.bincount(k, area_m2(parts, wcrs, area_crs)), np.bincount(k, shapely.area(parts)), geoms[pairs],
                           against[pairs], tol, ex)
            return float(m2.sum()) / ACRE_M2

        def saved(m, tree, others):
            """The saved polygons of rows m that meet the tree (of the polygons `others`), in the working CRS."""
            ix = np.flatnonzero(m)
            if len(ix) == 0:
                return empty()
            boxes = degree_boxes(others, wcrs)

            # (a saved polygon can touch itself back in metres: repaired, or the cuts below would be wrong)
            def near(k):                                 # (only what meets the tree is kept: memory)
                g = shapely.from_wkb(wkb[k])
                g = g[np.unique(boxes.query(shapely.box(*shapely.bounds(g).T))[0])]
                g = pc.repair(pc.project_geoms(g, 4326, wcrs, 1)) if len(g) else g
                return g[np.unique(tree.query(g, predicate="intersects")[0])]
            return np.concatenate(list(ex.map(near, [k for k in np.array_split(ix, max(1, len(ix) // 500)) if len(k)])))

        if prev is not None:
            out["not82"] = 0.0
            if ptree is not None:
                g = saved(cls != HARVEST, ptree, prev)
                a, b = ptree.query(g, predicate="intersects") if len(g) else (np.zeros(0, int), np.zeros(0, int))
                out["not82"] = left(g[a], prev[b])
        if cloud is not None:
            cloud = pc.polys_only(np.array([_union(cloud, tol)], dtype=object))
            ctree, old = STRtree(cloud), prev if prev is not None else empty()
            g = saved(cls != CLOUD, ctree, cloud)
            masks = list(ex.map(lambda p: _cloud_mask(p, cloud[ctree.query(p, predicate="intersects")], old[
                ptree.query(p, predicate="intersects")] if ptree is not None else empty(), tol)[0], g))
            k = np.array([i for i, m in enumerate(masks) if m is not None], dtype=np.int64)
            U = np.empty(len(k), dtype=object)
            U[:] = [masks[i] for i in k]
            out["not232"] = left(g[k], U)
            ix = np.flatnonzero(cls == CLOUD)

            def not_covered(k):                          # (by area first: only these are cut)
                g = pc.repair(pc.project_geoms(shapely.from_wkb(wkb[k]), 4326, wcrs, 1))
                i, _, land = shared_land(g, cloud, ctree, tol)
                m2 = shapely.area(land)
                m2[np.equal(land, None)] = shapely.area(g[i[np.equal(land, None)]])
                return g[shapely.area(g) - np.bincount(i, m2, minlength=len(g)) >= NOISE_M2 / 2 * (tol / TOL_M) ** 2]
            g = np.concatenate([empty()] + list(ex.map(not_covered, np.array_split(ix, max(1, len(ix) // 500)))))
            beside = _minus(g, cloud, tol, wcrs, area_crs, ex, workers)[0] if len(g) else g
            out["not_cloud"] = float(area_m2(beside, wcrs, area_crs).sum()) / ACRE_M2
    return out


def apply_cloud(classified, cloud, prev, dst, wcrs, area_crs, tol, workers, budget=None):
    """The last step of the classes: every polygon, 81 or 82, is cut by the cloud minus the harvested (82)
    polygons of the previous report (prev; None without one). The area they share becomes 232, the rest keeps its
    class. The new pieces are dissolved. Returns the counts of this step."""
    ex = ThreadPoolExecutor(max(1, workers))
    try:
        one_by_one = float(area_m2(cloud, wcrs, area_crs).sum()) / ACRE_M2
        cloud = _real_corners(cloud, tol, ex, workers)
        cloud = pc.polys_only(np.array([_union(cloud, tol)], dtype=object))      # clouds may overlap each other
        tree = STRtree(cloud)
        prev = prev if prev is not None else empty()
        if len(prev):
            prev = _real_corners(prev[np.unique(tree.query(prev, predicate="intersects")[0])], tol, ex, workers)
        ptree = STRtree(prev) if len(prev) else None
        used = np.zeros(len(cloud), dtype=bool)
        at, polys, cls, near_c = [], [], [], []
        for ci, d in enumerate(pc._iter_chunks(classified)):
            if len(d["wkb"]) == 0:
                continue
            g = shapely.from_wkb(d["wkb"])
            a, b = tree.query(g, predicate="intersects")
            if len(a) == 0:
                continue
            order = np.argsort(a, kind="stable")
            rows, start = np.unique(a[order], return_index=True)
            for row, grp in zip(rows, np.split(b[order], start[1:])):
                at.append((ci, int(row)))
                polys.append(g[row])
                cls.append(int(d["cls"][row]))
                near_c.append(grp)
        P, cls = np.array(polys, dtype=object), np.array(cls, dtype=np.int32)
        near_p = [np.zeros(0, dtype=np.int64)] * len(P)
        if ptree is not None and len(P):
            i, j = ptree.query(P, predicate="dwithin", distance=4 * SLIVER_TOLS * tol)
            order = np.argsort(i, kind="stable")
            rows, start = np.unique(i[order], return_index=True)
            for row, grp in zip(rows, np.split(j[order], start[1:])):
                near_p[row] = grp
        masks = list(ex.map(lambda k: _cloud_mask(P[k], cloud[near_c[k]], prev[near_p[k]], tol), range(len(P)),
                            chunksize=1))
        under = area_m2(np.array([x[1] for x in masks], dtype=object), wcrs, area_crs)
        for k in np.flatnonzero(under > 0):
            used[near_c[k]] = True
        hit = np.array([k for k, x in enumerate(masks) if x[0] is not None and under[k] > 0], dtype=np.int64)
        U = np.empty(len(hit), dtype=object)
        U[:] = [masks[k][0] for k in hit]
        res, U = split_by_previous(P[hit], U, tol, wcrs, area_crs, ex, workers)
        rows = [k for k, r in enumerate(res) if r is not None and len(r[1])]
        guard = _guard([res[k][1] for k in rows], U[rows], tol, wcrs, area_crs, ex, workers) if rows else (0, 0.0)
    finally:
        ex.shutdown()
    changed = {at[hit[k]]: (int(cls[hit[k]]), res[k][0]) for k in rows}
    moved = {c: float(area_m2(np.concatenate([empty()] + [res[k][1] for k in rows if cls[hit[k]] == c]), wcrs,
                              area_crs).sum()) / ACRE_M2 for c in (REMAIN, HARVEST)}
    new = np.concatenate([res[k][1] for k in rows]) if rows else empty()
    with ClassFile(dst) as out:
        for ci, d in enumerate(pc._iter_chunks(classified)):
            mine = [(row, v) for (c, row), v in changed.items() if c == ci]
            keep = np.ones(len(d["wkb"]), dtype=bool)
            keep[[row for row, _ in mine]] = False
            out.dump(d["wkb"][keep], d["cls"][keep], d["m2"][keep])
            for c in (REMAIN, HARVEST):
                left = [v[1] for _, v in mine if v[0] == c]
                if left:
                    out.add(np.concatenate(left), c, wcrs, area_crs)
        if len(new):
            new = dissolve(new, np.arange(len(new), dtype=np.int64), tol, workers, "232", budget)
            out.add(new, CLOUD, wcrs, area_crs)
    st = {f"{k}{c}": v[c] for k, v in (("n", out.count), ("acres", out.acres)) for c in CLASS_NAMES}
    st.update(cloud_polys=int(len(cloud)), cloud_sum_acres=one_by_one, cloud_outside=int((~used).sum()), noise=out.noise,
              cloud_acres=float(area_m2(cloud, wcrs, area_crs).sum()) / ACRE_M2,
              cloud_acres_in=float(under.sum()) / ACRE_M2, cloud_from81=moved[REMAIN], cloud_from82=moved[HARVEST],
              cloud_kept82=max(0.0, float(under[cls == HARVEST].sum()) / ACRE_M2 - moved[HARVEST]) if len(P) else 0.0,
              guard_pieces=guard[0], guard_acres=guard[1])
    return st


# ---------------------------------------------------------------- roles: what every input really is
NEW_HARVEST_WARN = 0.15               # new harvest above this share of the standing cane: WARNING (cloud left out?)
NOTHING_NEW = 0.0001                  # new harvest below this share: WARNING (the layer of the last report again?)
NO82_GAP = 0.01                       # a previous report without 82 that misses more than this share of L1: no final report
LARGER = 1.01                         # FINAL with more than this times the land of L1: WARNING (files exchanged?)
PIXEL_M = 10.0                        # one image pixel: thinner strips are outlines that differ, not land
PATCH_ACRES = 0.2                     # pieces up to this size are the work of the sliver rule
CANE_UNDER_CLOUD = 0.9                 # more than this share of the remaining cane becomes 232: WARNING
NEIGHBOUR = 0.05                      # a previous report with less than this share on L1, and of L1, is of another area
SEASON_DAYS = 240                     # a previous report that is more days older is of another season (as in Tool 3): stop
STRIP_ACRES = 1.0                     # thin strips against the previous report below this sum are not mentioned




class Redo(Exception):
    """The inputs have to be used in another way, known only after reading them: run() starts again with it."""

    def __init__(self, do, key, acres=0.0):
        super().__init__(do)
        self.redo = {"do": do, "key": key, "acres": acres}


def warn(text):
    pc.warn(text, once=True)


warn_in_block = pc.warn_in_block


def in_unit(acres, unit):
    """'1,210.500 acres'"""
    return f"{pc.area_text(pc.from_acres(acres, unit), unit)} {unit.text}"


def path_list(p):
    """One path, a list of paths or nothing -> a list without repeats."""
    p = [] if p is None or (isinstance(p, str) and not p) else list(p) if isinstance(p, (list, tuple)) else [p]
    return list(dict.fromkeys(p))


def name_date(path):
    """_name_date of the file, or of the zip it came in."""
    return _name_date(path) or _name_date(pc.original(path))


def name_days(path):
    """Every date the name of a file can mean, the usual reading first: 01-10-2026 is 1 October, but also 10 January where the
    month is written first. One date when only one reading is possible, none without a date."""
    for p in (path, pc.original(path)):
        days = [d for d in (_name_date(p), _name_date(p, True)) if d]
        if days:
            return list(dict.fromkeys(days))
    return []


def _name_date(path, month_first=False):
    """The one date in a file name (2026-01-15, 20260115, 15-01-2026, 15012026, 15-jan-26); None when there is none
    or more than one. A Buddhist year (2500 to 2600) is changed to the common one. month_first: 01-15-2026."""
    s, found = Path(path).stem.lower(), set()
    months = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                          "dec"), 1)}
    sep, y4, dmy = r"[-_. ]", r"(?:20|25)\d\d", (2, 0, 1) if month_first else (2, 1, 0)
    for pat, order in ((rf"(?<!\d)({y4}){sep}(\d\d?){sep}(\d\d?)(?!\d)", (0, 1, 2)),
                       (rf"(?<!\d)({y4})(\d\d)(\d\d)(?!\d)", (0, 1, 2)),
                       (rf"(?<!\d)(\d\d?){sep}(\d\d?){sep}({y4})(?!\d)", dmy),
                       (rf"(?<!\d)(\d\d)(\d\d)({y4})(?!\d)", dmy),
                       (rf"(?<!\d)(\d\d?){sep}?({'|'.join(months)})[a-z]*{sep}?({y4}|\d\d)(?!\d)", (2, 1, 0))):
        for m in re.finditer(pat, s):
            y, mo, d = (m.groups()[k] for k in order)
            y, mo, d = int(y), months.get(mo) or int(mo), int(d)
            y += 2000 if y < 100 else -543 if y >= 2500 else 0
            try:
                found.add(datetime.date(y, mo, d))
            except ValueError:
                pass
    return found.pop() if len(found) == 1 else None


def with_date(path):
    d = name_date(path)
    return Path(path).name + (f" ({d:%d-%m-%Y})" if d else "")


def same_content(a, b, shapes=False):
    """True when two input files are one file or hold the same bytes (a copy under another name). A shapefile keeps its
    table in the .dbf: it counts too, unless only the shapes are asked for."""
    a, b = Path(a), Path(b)
    if a == b:
        return True
    if a.suffix.lower() != b.suffix.lower():
        return False
    pairs = [(a, b)]
    if a.suffix.lower() == ".shp" and not shapes:
        tables = [pc.file_set(p, (".dbf",))[".dbf"] for p in (a, b)]
        if tables[0].is_file() != tables[1].is_file():
            return False
        pairs += [tuple(tables)] if tables[0].is_file() else []
    return all(x.stat().st_size == y.stat().st_size and pc._content_sample(x) == pc._content_sample(y)
               for x, y in pairs) and all(filecmp.cmp(x, y, shallow=False) for x, y in pairs)


def same_input(a, b, shapes=False):
    """same_content of two inputs whose layers are chosen (two layers of one GeoPackage are two inputs)."""
    return pc.layer_kw(a) == pc.layer_kw(b) and same_content(a, b, shapes)


def class_column(path):
    """class_field of a layer that must hold classes: (field, class codes, values, how)."""
    return class_field(path, report=True)


def final_roles(path):
    """What the rows of the checked layer (FINAL) are. No class, 81 or any other code = remaining cane; 82 = not
    remaining; 232 = cloud. Returns {field, keep, cloud: row masks or None when every row is remaining cane,
    others: {value: rows}, hints: {(fields): rows that are 82 or 232 in fields that are not used}}."""
    out = {"field": None, "keep": None, "cloud": None, "harvested": None, "others": {}, "hints": {}}
    try:
        found = cf, codes, vals, _ = class_field(path)
        told = pc.class_hints(path, cf)
    except UserError:
        raise
    except Exception as e:                            # no readable attributes: every polygon is remaining cane
        why = str(e).splitlines()[0][:120] if str(e) else type(e).__name__
        warn(f"the attributes of the FINAL layer {Path(path).name} cannot be read ({why}): all its polygons are counted as "
             f"remaining cane, also those of class 82 or 232.")
        return out
    if told:                                          # (a WARNING only, one line for all of them)
        out["hints"] = {tuple(told): np.any(list(told.values()), axis=0)}
    if cf is None:
        return out
    out["field"] = cf
    h, c = np.array([x == HARVEST for x in codes], dtype=bool), np.array([x == CLOUD for x in codes], dtype=bool)
    say_class_field(f"the FINAL layer {Path(path).name}", found if h.any() or c.any() else (*found[:3], "own"))
    if h.any() or c.any():
        out.update(keep=~(h | c), cloud=c if c.any() else None, harvested=h if h.any() else None)
    for i, (v, x) in enumerate(zip(vals, codes)):
        if x not in (REMAIN, HARVEST, CLOUD) and not pc.is_blank(v):
            out["others"].setdefault(str(x if x is not None else str(v).strip()), []).append(i)
    return out


def rows_polygons(path, what, rows, wcrs, workers=1, assume_crs=True, report=None, edges=None):
    """Clean polygons of some rows (mask or indices) of an input layer, in the working CRS."""
    meta, _, wkb, _ = pc.vector_read(path, read_geometry=True, columns=[])
    g, rep, _ = _polygons_in(Path(path), what, meta, wkb[rows], wcrs, workers, assume_crs, edges, np.arange(len(wkb))[rows])
    if report is not None:
        report.update(rep)
    return g


def twin_polygons(cane, cloud, tol):
    """(polygons of `cane` that have a twin in `cloud`, polygons of `cloud` that are one): the same shape within 1 cm, by box,
    centre and area."""
    if len(cane) == 0 or len(cloud) == 0:
        return 0, 0
    i, j = STRtree(cloud).query(cane)
    cm = SLIVER_TOLS * tol
    same = (np.abs(shapely.bounds(cane[i]) - shapely.bounds(cloud[j])) <= cm).all(axis=1)
    i, j = i[same], j[same]
    same = (np.abs(shapely.area(cane[i]) - shapely.area(cloud[j])) <= cm * shapely.length(cane[i])) \
        & (shapely.distance(shapely.centroid(cane[i]), shapely.centroid(cloud[j])) <= cm)
    return len(np.unique(i[same])), len(np.unique(j[same]))


def judge_cloud(cane, cloud_file, wcrs, tol, workers, assume_crs):
    """Stops when the cloud file is the remaining-cane layer (`cane`) itself: every polygon of each has its twin in the other.
    Single twins prove nothing: a cloud can be cut to the field outlines, or be picked fields.
    Returns [cloud polygons with a twin in cane, cloud polygons]."""
    cloud = rows_polygons(cloud_file, "cloud file", cloud_rows(cloud_file), wcrs, workers, assume_crs)
    n, m = twin_polygons(cane, cloud, tol)
    if n and n == len(cane) and m == len(cloud):
        raise UserError(f"the cloud file {Path(cloud_file).name} is the remaining-cane layer (FINAL) itself: "
                        f"{'its only polygon is' if m == 1 else f'all its {m:,} polygons are'} the same. "
                        f"All remaining cane would become cloud. Give the polygons drawn around the "
                        f"clouds, or leave the cloud out.")
    return [m, len(cloud)]


def load_final(path, wcrs, workers, report, keep=None):
    """FINAL as pc.load_l1 reads it; with keep only those rows."""
    if keep is None:
        return pc.load_l1(path, wcrs, workers=workers, report=report)
    return rows_polygons(path, "FINAL layer", keep, wcrs, workers, True, report)


def say_final_roles(path, r, wcrs, area_crs, unit, workers, sliver=None):
    """One line, with count and area, for the rows of FINAL that are not plain remaining cane. sliver = the size of the
    sliver rule in acres (None = off): it also takes the small ones of class 82."""
    if r["harvested"] is None and r["cloud"] is None and not r["others"] and not r["hints"]:
        return
    ac = lambda rows: float(area_m2(rows_polygons(path, "FINAL layer", rows, wcrs, workers), wcrs, area_crs).sum()) \
        / ACRE_M2                                                                                    # noqa: E731
    small = f" (a harvested piece of up to {pc.size_in_unit(sliver, unit)} that touches remaining cane still becomes 81 by " \
            f"the sliver rule)" if sliver else ""
    for k, code, action in (("harvested", HARVEST, "not used as remaining cane" + small),
                            ("cloud", CLOUD, "used as cloud (232), not as remaining cane")):
        if r[k] is not None:
            pc.fixed(f"{pc.plural(int(r[k].sum()), 'polygon')} / {in_unit(ac(r[k]), unit)} of class {code} in FINAL", action)
    for told, hit in r["hints"].items():
        one, many = hit.sum() == 1, len(told) > 1
        warn(f"{pc.plural(int(hit.sum()), 'polygon')} / {in_unit(ac(hit), unit)} of the FINAL layer {'is' if one else 'are'} 82 "
             f"or 232 in the field{'s' if many else ''} {_names(told)}, which {'are' if many else 'is'} not used"
             + f" (it is not certain that {'one of them' if many else 'it'} is the class). {'It is' if one else 'They are'} counted as remaining cane. If that is wrong, put the classes into the field "
               f"'predicted' (or {'name the right one with --class-field' if many else f'say --class-field {told[0]}'}) and run again.")
    if r["others"]:
        kinds = sorted(r["others"], key=lambda k: -len(r["others"][k]))
        rows = np.array(sorted(i for k in kinds for i in r["others"][k]), dtype=np.int64)
        one = len(rows) == 1
        warn(f"{pc.plural(len(rows), 'polygon')} / {in_unit(ac(rows), unit)} of the FINAL layer {'has' if one else 'have'} "
             f"another class in the field '{r['field']}' (found: {', '.join(kinds[:5])}). {'It is' if one else 'They are'} "
             f"counted as remaining cane. If that is wrong, delete {'it' if one else 'them'} from FINAL and run again.")


def empty_final_error(name, r, why=None):
    """The checked layer holds no remaining cane."""
    why = why or ("has no polygons" if r is None or r["keep"] is None else "has no remaining cane: all its polygons are of class "
                  + " or ".join(str(c) for k, c in (("harvested", HARVEST), ("cloud", CLOUD)) if r[k] is not None))
    return UserError(f"the FINAL layer {name} {why}. Everything would come out as harvested. Give the checked "
                     f"remaining-cane layer. If really ALL cane is harvested, add --all-harvested (question mode asks).")


def has_cane(path, keep=None):
    """True when a layer (its rows `keep`) holds a polygon with an area, also one that has to be repaired first."""
    wkb = pc.vector_read(path, read_geometry=True, columns=[])[2]
    g = pc.from_wkb_safe(wkb if keep is None else wkb[keep])[0] if len(wkb) else empty()
    g = g[~shapely.is_missing(g)] if len(g) else g
    if len(g) and (np.isin(shapely.get_type_id(g), (3, 6)) & (shapely.area(g) > 0) & shapely.is_valid(g)).any():
        return True
    return len(g) > 0 and len(pc.clean_polygons(g, 1, {})[0]) > 0


def check_still_cane(st, roles, name):
    """Stop when nothing of FINAL lies on L1: the result would be 100 % harvested, and EQUAL."""
    if st.get("final_on_l1") is not None and st["final_on_l1"] <= 0 and not roles.get("all_harvested"):
        raise empty_final_error(name, None, "does not cover any part of L1")


def report_date(path, read=name_date):
    """The date of a harvest report: in its own name, or in the name of the FINAL layer it was made from (the record in its
    work folder, when that is of this file). None = not known. read = name_days: every date it can mean."""
    d = read(path)
    if not d:
        layer = Path(pc.original(path)).resolve()
        man = _read_manifest(pc.work_folder(layer) / "manifest.json") or {}
        if (man.get("k3_items") or {}).get("out") == str(layer):
            d = read(((man.get("k1_items") or {}).get("final") or {}).get("path") or "")
    return d


def season_break(this, dates, most=SEASON_DAYS):
    """The first step of more than `most` days on the way back from this report (its date) through the earlier ones:
    (the date before the step, the date after it), or None when all of them are one season."""
    at = this
    for d in sorted({d for d in dates if d <= this}, reverse=True):
        if (at - d).days > most:
            return d, at
        at = d
    return None


def check_season(this, prevs):
    """Stop when a previous report (prevs) surely belongs to another season than this one (this = the dates its name can
    mean, see name_days): the last of them is more than SEASON_DAYS older than this one, or one of them than the next one.
    A WARNING when a date can be read in two ways and only the usual reading says so, or when a report without a
    date can stand between."""
    days = {p: report_date(p, name_days) for p in prevs}
    dated = {p: d for p, d in days.items() if d}
    gap = season_break(this[0], [d[0] for d in dated.values()]) if this else None
    if gap is None:
        return
    p = next(p for p, d in dated.items() if d[0] == gap[0])
    text = f"the previous report {pc.original(p).name} ({gap[0]:%d-%m-%Y}) is {(gap[1] - gap[0]).days} days older than " \
           f"{'this one' if gap[1] == this[0] else 'the report after it'} ({gap[1]:%d-%m-%Y})"
    every, most = [d for x in dated.values() for d in x], SEASON_DAYS * (1 + len(days) - len(dated))
    sure = [season_break(t, every, most) for t in this]          # (in no reading of the dates are all of them one season)
    if all(b and any(max(x) <= b[0] for x in dated.values()) for b in sure):
        raise UserError(f"{text}: its harvested land belongs to another season. Give the previous report of this season, or none when "
                        f"this is the first one.")
    two = [("this report", this)] * (len(this) > 1) + [(pc.original(q).name, x) for q, x in dated.items() if len(x) > 1]
    why = [f"{n} can be of {x[0]:%d %b %Y} or of {x[1]:%d %b %Y}" for n, x in two[:3]] \
        + ([f"{pc.plural(len(days) - len(dated), 'report')} without a date in the name"] if len(days) > len(dated) else [])
    warn(f"{text}, so its harvested land can belong to another season. That is not certain ({'; '.join(why)}): the run goes on. If it is "
         f"of another season, leave it out.")


def lies_on(path, l1_path, n=4, rows=50):
    """True when a report surely has land on L1: points of up to n x rows of its polygons, against the polygons of L1 there.
    (A look for a proposal only: what cannot be read does not lie there.)"""
    try:
        info, wkb = pyogrio.read_info(str(path)), []
        for k in np.unique(np.linspace(0, max(0, info["features"] - rows), n).astype(int)):
            wkb.append(pyogrio.raw.read(str(path), columns=[], skip_features=int(k), max_features=rows)[2])
        g = pc.from_wkb_safe(np.concatenate(wkb))[0]
        g = shapely.point_on_surface(g[~shapely.is_missing(g)])
        g = pc.project_geoms(g[~shapely.is_empty(g)], info["crs"], layer_crs(l1_path) or info["crs"], 1)
        fids, box = pc.vector_bounds(l1_path)
        x, y = shapely.get_x(g), shapely.get_y(g)
        near = np.zeros(len(fids), dtype=bool)
        for a, b in zip(x, y):
            near |= (box[0] <= a) & (a <= box[2]) & (box[1] <= b) & (b <= box[3])
        l1 = pc.from_wkb_safe(pc.vector_read(l1_path, columns=[], fids=np.asarray(fids)[near])[2])[0] if near.any() else empty()
        return _inside_share(g, pc.clean_polygons(l1, 1, {})[0]) >= NEIGHBOUR
    except Exception:
        return False


def earlier_reports(folders, skip, crs, bounds, this, l1_path):
    """find_reports that are proven to be earlier than this report (its date `this`), of this season and on this L1: only these are
    ever proposed."""
    return [(p, d) for p, d in find_reports(folders, skip, crs, bounds)
            if this and d and 0 < (this - d).days <= SEASON_DAYS and lies_on(p, l1_path)]


def sort_reports(paths):
    """Oldest first by the date in the names; the order given when a name has no date."""
    dates = [name_date(p) for p in paths]
    return [p for _, p in sorted(zip(dates, paths), key=lambda x: x[0])] if all(dates) else list(paths)


def find_reports(folders, skip, crs=None, bounds=None, most=12):
    """Harvest reports beside the inputs: [(path, date)], newest first. A report is a .shp or .gpkg whose field
    `predicted` holds 82 and that lies on this area. Only a look for a WARNING: nothing found is no proof."""
    seen, out = {str(Path(q).resolve()) for p in skip if p for q in (p, pc.original(p))}, []
    files = []
    for d in dict.fromkeys(Path(f) for f in folders):
        try:
            files += [f for f in sorted(d.iterdir())[:400] if f.suffix.lower() in (".shp", ".gpkg") and f.is_file()]
        except OSError:
            pass
    looked = 0
    with warnings.catch_warnings():                             # (a file with several layers is no news for the user)
        warnings.simplefilter("ignore")
        for f in files:
            if str(f.resolve()) in seen or looked >= most:
                continue
            seen.add(str(f.resolve()))
            try:
                info = pyogrio.read_info(str(f))
                cf = next((str(n) for n in info.get("fields", []) if str(n).casefold() == "predicted"), None)
                if cf is None:
                    continue
                looked += 1
                if crs is not None and info.get("crs") and info.get("total_bounds") is not None:
                    pc.check_same_place("a", "a", info["crs"], info["total_bounds"], "b", "b", crs, bounds)
                vals = pyogrio.raw.read(str(f), columns=[cf], read_geometry=False)[3][0]
                if any(_class_code(v) == HARVEST for v in np.unique(np.asarray(vals).astype(str))):
                    out.append((f, report_date(f)))
            except Exception:                                  # unreadable, or of another area
                continue
    return sorted(out, key=lambda x: (x[1] or datetime.date.min, x[0].stat().st_mtime), reverse=True)


def file_warnings(final, l1, out, prevs, cloud, has_cloud, last, crs, bounds):
    """What the names and the neighbours of the inputs say. Returns the lines for the end of the run."""
    late, this = [], name_date(final) or name_date(out)
    given = [p for p in prevs if p != l1]
    more = [(last or {}).get("out")] if (last or {}).get("final") != str(pc.original(final)) else []
    more = [Path(p) for p in more if p and Path(p).is_file()]
    found = earlier_reports([pc.original(final).parent, out.parent, pc.original(l1).parent]
                            + [pc.original(p).parent for p in more + given], [final, l1, out, cloud] + prevs, crs, bounds, this, l1)
    if not prevs:
        names = ", ".join(f"{p.name} ({d:%d-%m-%Y})" for p, d in found[:3])
        late.append("no previous report was given (--previous): the rule 'harvested never goes back to remaining cane' was "
                    "NOT applied. This is right only for the first report; else harvested land can come back as remaining "
                    "cane." + (f" Found: {names}. If that is the report before this one, give it and "
                                 f"run again." if found else ""))
    elif given:
        latest = given[-1]
        d = report_date(latest)
        if d and this and d >= this:
            warn(f"the previous report {with_date(latest)} is not earlier than this one ({this:%d-%m-%Y}). Check the files.")
        newer = [(p, x) for p, x in found if d and x > d]
        if newer:
            late.append(f"{with_date(latest)} was given as the previous report, but a later one exists: "
                        f"{newer[0][0].name} ({newer[0][1]:%d-%m-%Y}). What was harvested in it can come back as remaining cane. Give both: "
                        f"--previous {latest.name} {newer[0][0].name}")
    if cloud is not None and name_date(cloud) and this and name_date(cloud) != this:
        warn(f"the cloud file {with_date(cloud)} has another date than this report ({this:%d-%m-%Y}). Check that it is "
             f"the cloud of this report's image.")
    if not has_cloud:
        late.append("no cloud file was given (--cloud). Land under cloud, if any, is counted as harvested, and harvested "
                    "land never comes back.")
    return late


def _inside_share(points, geoms):
    """Share of the points that lie in one of the polygons."""
    if len(points) == 0 or len(geoms) == 0:
        return 0.0
    return len(np.unique(STRtree(geoms).query(points, predicate="intersects")[0])) / len(points)


def _meet(a, b):
    """True when polygons of a and b share area."""
    if len(a) == 0 or len(b) == 0:
        return False
    i, j = STRtree(b).query(a, predicate="intersects")
    return bool(len(i)) and bool(pc.relate(a[i], b[j], "T********").any())


def no82_text(name="", kept=False):
    """kept: another previous report of this run has harvested land, which is kept."""
    if kept:
        return (f"the previous report{' ' + name if name else ''} has no harvested (82) polygons. That is right when it was made "
                f"before the harvest began; else give the final result (81 and 82) of that report.")
    return (f"the previous report{' ' + name if name else ''} has no harvested (82) polygons, so nothing was kept as "
            f"harvested. It looks like a remaining-cane or L1 layer: give the final result (81 and 82) of the report before.")


def land_on(g, l1, wcrs, area_crs, workers):
    """Acres of the polygons g that lie on the polygons l1."""
    with ThreadPoolExecutor(max(1, workers)) as ex:
        on = _outside(g, l1, tolerance_of(wcrs), wcrs, area_crs, ex, workers, shapely.intersection)
    return float(area_m2(on, wcrs, area_crs).sum()) / ACRE_M2 if len(on) else 0.0


def land_outside(g, l1, wcrs, area_crs, workers):
    """Acres of the land of the polygons g beside the polygons l1; land that lies in two of them counts once."""
    tol = tolerance_of(wcrs)
    with ThreadPoolExecutor(max(1, workers)) as ex:
        out = _outside(g, l1, tol, wcrs, area_crs, ex, workers)
    return float(area_m2(l1_once(out, tol), wcrs, area_crs).sum()) / ACRE_M2 if len(out) else 0.0


def judge_previous(info, harvested, name, l1, l1_acres, unit, on_l1, totals=None):
    """Before the long work: is the previous report a final report of this area, and are L1 and FINAL what they are
    said to be? Stops (UserError), or returns 'add_cloud' or None. l1 = the L1 polygons, on_l1 = the acres of
    polygons that lie on L1 (functions, called only when needed). A report that lies
    on L1 only with a narrow strip along its edge is of the area beside it. totals = the acres of the other reports, for an older
    report: only 'can it be used' is asked then."""
    words = ", ".join(info["unknown"][:5])
    if info["rows82"] == 0 and (info["unknown"] or not {str(REMAIN), str(CLOUD)} & set(info["acres_by"])):
        raise UserError(f"the previous report {name} "
                        + (f"has no harvested land (82) and classes that are not known ({words})" if words else
                           "has no class 81, 82 or 232: it is not a harvest report")
                        + ". Give the final result (81 and 82) of the report before.")
    by, total = info["acres_by"], info["all_acres"]
    old82, old81, old232 = (by.get(str(c), 0.0) for c in (HARVEST, REMAIN, CLOUD))
    noise = 0.001 + 5e-6 * max(l1_acres, total)
    is_l1 = min(abs(total - l1_acres), abs(total - old82 - l1_acres)) <= noise       # cumulative or incremental
    points = np.concatenate([info["points"], shapely.point_on_surface(harvested[::max(1, len(harvested) // 1000)])])
    share = _inside_share(points, l1())
    if share == 0 and not _meet(harvested, l1()) and not _meet(info["rest"](), l1()):
        raise UserError(f"no polygon of the previous report {name} lies on this L1: it is the report of another area. "
                        f"Give the previous report of this area.")
    if share < 0.9:                                          # (else it is sure that it lies on L1, without measuring)
        on = on_l1(np.concatenate([harvested, info["rest"]()]))
        if on < NEIGHBOUR * total and on < NEIGHBOUR * l1_acres:
            raise UserError(f"only {in_unit(on, unit)} of the {in_unit(total, unit)} of the previous report {name} lie on this "
                            f"L1 ({in_unit(l1_acres, unit)}): it is the report of another area. Give the previous report of "
                            f"this area.")
        info["partly"] = on < 0.99 * min(total, l1_acres)       # (other land, also when the two totals are the same)
        if on < 0.5 * total and on < 0.5 * l1_acres:
            info["beside"] = [on, total]
    if not is_l1 and not any(abs(total - t) <= noise for t in totals or ()):
        if info["rows82"] == 0 and total < (1 - NO82_GAP) * l1_acres:
            raise UserError(f"the previous report {name} has no harvested land (82) and holds only {in_unit(total, unit)} of "
                            f"the {in_unit(l1_acres, unit)} of L1: it looks like a remaining-cane layer. Give the final "
                            f"result (81 and 82) of the report before.")
        if totals is None and old232 > noise and abs(old81 - l1_acres) <= noise:
            return "add_cloud"
    return None


def no_class_acres(info, l1_path):
    """Acres of a previous report without a class (in an L1 that is used as a report they are remaining cane)."""
    return 0.0 if info["path"] == l1_path else info.get("acres_by", {}).get("no value", 0.0)


def older_notes(info, l1_path):
    """What has to be said about the older reports, for the saved numbers of the run."""
    each = [x for x, _ in info.get("older_reports", ())]
    any82 = any(x["rows82"] for x in [info] + each)            # (then something was kept as harvested)
    return {"said": info["said"] + [y for x in each for y in x["said"]],
            "older_repairs": as_json([[x["name"], x["repairs"]] for x in each]),
            "older_no_class": [[x["name"], no_class_acres(x, l1_path)] for x in each if no_class_acres(x, l1_path)],
            "older_no82": [x["name"] for x in each if x["rows82"] == 0], "any82": any82,
            "older_beside": [[x["name"], *x["beside"]] for x in each if x.get("beside")]}


def judge_all(info, harvested, name, l1, l1_acres, unit, on_l1):
    """judge_previous of the last report and of every older one: a file that cannot be used stops the run, it is never
    left out without a word."""
    do = judge_previous(info, harvested, name, l1, l1_acres, unit, on_l1)
    if do is None:
        every = info["older_reports"]
        for k, (x, g82) in enumerate(every):
            judge_previous(x, g82, x["name"], l1, l1_acres, unit, on_l1,
                           [info["all_acres"]] + [y["all_acres"] for i, (y, _) in enumerate(every) if i != k])
    return do


def _outside(old, new, tol, wcrs, area_crs, ex, workers, op=shapely.difference):
    """The real parts of the polygons `old` that are not in the polygons `new`; op = shapely.intersection: those that are."""
    cut = op is shapely.difference
    if len(old) == 0 or len(new) == 0:
        return old if cut else empty()
    a, b = STRtree(new).query(old, predicate="intersects")
    order = np.argsort(a, kind="stable")
    rows, start = np.unique(a[order], return_index=True)
    alone = np.ones(len(old), dtype=bool)
    alone[rows] = False
    if len(rows) == 0:
        return old if cut else empty()
    U = np.empty(len(rows), dtype=object)
    U[:] = list(ex.map(lambda ix: _union(new[ix], tol), np.split(b[order], start[1:])))
    U = _vmap(ex, workers, lambda u, p: _fit_to(u, p, tol), U, old[rows])
    parts, _ = _parts(_vmap(ex, workers, lambda p, u: _cut(op, p, u, tol), old[rows], U))
    return np.concatenate([old[alone] if cut else empty(), parts[_real_parts(parts, tol, wcrs, area_crs)]])


def read_harvested(prevs, wcrs, workers=1, assume_crs=False, area_crs=None, l1=None, last=None):
    """Harvested (82) polygons of all the previous reports (oldest first): those of the last one, and the land that
    only an older one has as 82 (hidden under its cloud or turned back since). Returns (polygons, info of the last
    report; info['older'] = [[name, acres kept from it, of them under cloud in the last report]], measured on the polygons
    l1() only; info['older_reports'] = [(info, its 82)] for judge_all). last = a function that gives the last report when it
    was read already."""
    g, info = last() if last else read_previous(prevs[-1], wcrs, workers, assume_crs, area_crs)
    info["older"], info["older_reports"] = [], []
    if len(prevs) > 1:
        tol, acrs = tolerance_of(wcrs), area_crs or wcrs
        with ThreadPoolExecutor(max(1, workers)) as ex:
            for p in reversed(prevs[:-1]):
                g82, one = read_previous(p, wcrs, workers, assume_crs, area_crs)
                info["older_reports"].append((one, g82))
                add = _outside(g82, g, tol, wcrs, acrs, ex, workers)
                if len(add) == 0:
                    continue
                on = _outside(add, l1(), tol, wcrs, acrs, ex, workers, shapely.intersection) \
                    if area_crs is not None and l1 is not None else add
                if area_crs is not None and len(on):
                    cloud = rows_polygons(prevs[-1], "previous report", [c == CLOUD for c in class_column(prevs[-1])[1]],
                                          wcrs, workers, assume_crs)
                    i, j = STRtree(cloud).query(on, predicate="intersects") if len(cloud) else ([], [])
                    under = area_m2(_vmap(ex, workers, lambda x, y: _cut(shapely.intersection, x, y, tol), on[i], cloud[j]),
                                    wcrs, acrs).sum() if len(i) else 0.0
                    info["older"].append([Path(p).name, float(area_m2(on, wcrs, acrs).sum()) / ACRE_M2,
                                          float(under) / ACRE_M2])
                g = np.concatenate([g, add])
    return g, info


def read_clouds(cloud, final, rows, wcrs, workers=1, assume_crs=False, edges=None):
    """The cloud file (None = none) and the rows of FINAL that are cloud (None = none). edges: see read_cloud."""
    g, rep = read_cloud(cloud, wcrs, workers, assume_crs, edges) if cloud is not None and cloud != final else (empty(), {})
    if rows is not None:
        more, rep = {}, dict(rep, final_from=len(g))              # (the polygons from here on are those of FINAL)
        g = np.concatenate([g, rows_polygons(final, "FINAL layer", rows, wcrs, workers, assume_crs, more,
                                                edges or CLOUD_EDGE_M)])
        rep = dict(rep, final_rows=more)
    return g, rep


def _sig_key(sig):
    """What makes two input files the same one, whatever their folder and name are."""
    return sorted([f[1], f[3], Path(f[0]).suffix.lower()] for f in sig["files"])


def cloud_of_final(layer, cloud, wcrs, workers):
    """The rows of class 232 of FINAL that the run which wrote `layer` used as cloud beside the cloud file: its polygons
    (none when it used only the cloud file). None when that is not known: no work folder of that run is left, or it had another cloud."""
    layer = Path(pc.original(layer))
    man = _read_manifest(pc.work_folder(layer) / "manifest.json") or {}
    st, k3 = (man.get("cloud_stats") or {}).get("cloud"), man.get("k3_items") or {}
    if not st or not isinstance(k3.get("cloud"), dict) or k3.get("out") != str(layer.resolve()) \
            or _sig_key(k3["cloud"]) != _sig_key(pc._file_sig(cloud, "l1")):
        return None
    if "final_rows" not in (st.get("repairs") or {}):
        return empty()
    try:
        return rows_polygons(st["final_rows_file"], "cloud", slice(None), wcrs, workers, False)
    except Exception:                                      # (the file is not there any more)
        return None


def say_cloud_repairs(rep):
    pc.say_repairs("cloud", {k: v for k, v in rep.items() if k not in ("final_rows", "final_from")})
    pc.say_repairs("the rows of class 232 in FINAL", rep.get("final_rows"))


def say_line(problem, action):
    """FIXED: problem -> action, or a WARNING when there is no action."""
    warn(problem) if action is None else pc.fixed(problem, action)


def say_previous_repairs(p):
    """The lines about the previous reports as they were read (stats['prev'])."""
    for problem, action in p.get("said", ()):
        say_line(problem, action)
    pc.say_repairs("previous report", p.get("repairs"))
    for name, rep in p.get("older_repairs", ()):
        pc.say_repairs(f"previous report {name}", rep)


def as_json(x):
    """Counts and places as plain numbers, for the manifest."""
    return json.loads(json.dumps(x, default=float))


def places(geoms, acres, wcrs, n):
    """[[acres, x, y]] (degrees) of the n biggest polygons."""
    ix = np.argsort(-np.asarray(acres), kind="stable")[:n]
    if len(ix) == 0:
        return []
    p = shapely.get_coordinates(shapely.point_on_surface(np.asarray(geoms, dtype=object)[ix]))
    xy = np.column_stack(pyproj.Transformer.from_crs(wcrs, 4326, always_xy=True).transform(p[:, 0], p[:, 1]))
    return [[float(np.asarray(acres)[i]), float(x), float(y)] for i, (x, y) in zip(ix, xy)]


def places_text(rows, unit, n=3):
    return "; ".join(f"{in_unit(a, unit)} at x {x:.6f}, y {y:.6f}" for a, x, y in rows[:n])


def save_places(path, geoms, acres, wcrs):
    """Polygons to look at, as a layer in the work folder (never beside the result). Returns the path or None."""
    tmp = Path(path).with_name(Path(path).stem + ".tmp.gpkg")
    try:
        pyogrio.raw.write(str(tmp), geometry=pc.to_wkb(pc.project_geoms(np.asarray(geoms, dtype=object), wcrs, 4326)),
                          field_data=[np.round(np.asarray(acres, dtype=float), 3)], fields=["area_ac"], crs="EPSG:4326",
                          geometry_type="Polygon", driver="GPKG", layer="check")
        os.replace(tmp, path)
        return str(path)
    except Exception:                                     # only a help for the eye: never a reason to fail
        return None


def moved_land(moved, tol, wcrs, area_crs, work):
    """Land that was harvested before and remaining in this run: solid patches (over PATCH_ACRES and one pixel wide:
    drawn or classified as cane) are listed, strips thinner than a pixel are only added up."""
    if len(moved) == 0:
        return {}
    ac = area_m2(moved, wcrs, area_crs) / ACRE_M2
    wide = ~shapely.is_empty(shapely.buffer(moved, -PIXEL_M / 2 * 1000 * tol, quad_segs=2))   # (the tolerance is 1 mm)
    solid = wide & (ac > PATCH_ACRES)
    out = {"prev_strips": float(ac[~wide].sum()), "prev_patches": int(solid.sum()), "prev_patch_acres": float(ac[solid].sum())}
    if solid.any():
        out["prev_places"] = places(moved[solid], ac[solid], wcrs, 3)
        out["prev_file"] = save_places(Path(work) / "check_harvested_before.gpkg", moved[solid], ac[solid], wcrs)
    return out


def l1_change(prev, info, inside, classified, wcrs, area_crs, tol, workers, assume_crs):
    """(acres of L1 that are not in the previous report, acres of the previous report that are not in L1, acres of its harvested
    land that are not in L1 and not counted in the second), measured polygon by polygon. With an incremental L1 (the old
    harvest lies outside it) only what was left standing counts."""
    total, old82, rows = info["all_acres"], 0.0, slice(None)
    if inside < 0.01 * info["acres_by"].get(str(HARVEST), 0.0):
        old82 = info["acres_by"][str(HARVEST)]
        total -= old82
        rows = np.array([c != HARVEST for c in class_column(prev)[1]], dtype=bool)
    g, m2, l1 = rows_polygons(prev, "previous report", rows, wcrs, workers, assume_crs), 0.0, 0.0
    if len(g) == 0:
        return 0.0, 0.0, old82
    tree = STRtree(g)

    def both(wkb, own):
        """m2 that polygons of this run share with the previous report; a polygon that is the same in both is not cut."""
        i, _, land = shared_land(shapely.from_wkb(wkb), g, tree, tol)
        same = np.equal(land, None)
        return float(own[i[same]].sum() + area_m2(land[~same], wcrs, area_crs).sum())

    def batches(limit=64 * 1024 ** 2):
        """The polygons of this run in portions worth the threads (many tiny tasks only wait for each other)."""
        hold, size = [], 0
        for d in pc._iter_chunks(classified):
            if len(d["wkb"]):
                hold.append((d["wkb"], d["m2"]))
                size += sum(len(w) for w in d["wkb"])
            if size > limit:
                yield [np.concatenate(x) for x in zip(*hold)]
                hold, size = [], 0
        if hold:
            yield [np.concatenate(x) for x in zip(*hold)]

    with ThreadPoolExecutor(max(1, workers)) as ex:
        for wkb, own in batches():
            parts = even_parts([len(w) for w in wkb], workers * 2)
            m2 += sum(ex.map(lambda ix: both(wkb[ix], own[ix]), parts))
            l1 += float(own.sum())
    return max(0.0, (l1 - m2) / ACRE_M2), max(0.0, total - m2 / ACRE_M2), old82


def new_harvest(st, wst, ans):
    """(acres harvested since the previous report, acres of cane that were standing then) in the saved file."""
    before = min((st.get("prev") or {}).get("prev_acres_in", 0.0), st["l1_union_acres"])
    return max(0.0, area_check(st, wst, ans)["area"][HARVEST] - before), st["l1_union_acres"] - before


def new_harvest_places(source, prev, tol, wcrs, area_crs, workers, work, n=10):
    """The n biggest patches of new harvest (82 now, not 82 in the previous report), also saved for a look."""
    wkb, m2 = [empty()], [np.zeros(0)]
    for d in pc._iter_chunks(source):
        m = d["cls"] == HARVEST
        wkb.append(d["wkb"][m])
        m2.append(d["m2"][m])
    wkb, m2 = np.concatenate(wkb), np.concatenate(m2)
    g = shapely.from_wkb(wkb[np.argsort(-m2, kind="stable")[:20 * n]])
    with ThreadPoolExecutor(max(1, workers)) as ex:
        g = _outside(g, prev, tol, wcrs, area_crs, ex, workers) if prev is not None and len(g) else g
    if len(g) == 0:
        return []
    ac = area_m2(g, wcrs, area_crs) / ACRE_M2
    top = np.argsort(-ac, kind="stable")[:n]
    save_places(Path(work) / "check_new_harvest.gpkg", g[top], ac[top], wcrs)
    return places(g, ac, wcrs, n)


def say_roles(st, unit):
    """The lines about the previous reports and L1 that belong to a result (printed also when it is reused)."""
    p = st.get("prev") or {}
    for name, acres, under in p.get("older", ()):
        pc.fixed(f"{in_unit(acres, unit)} harvested in {name} were not harvested in the last report"
                 + (f" ({in_unit(under, unit)} of them under its cloud)" if under > 0.0005 else ""), "they stay harvested")
    if p.get("prev_patches"):
        pc.fixed(f"{in_unit(p['prev_acres_moved'], unit)} harvested before came out as remaining cane", f"harvested again. "
                 f"{pc.plural(p['prev_patches'], 'patch', 'patches')} ({in_unit(p['prev_patch_acres'], unit)}) over "
                 f"{in_unit(PATCH_ACRES, unit)}, the biggest: {places_text(p['prev_places'], unit)}"
                 + (f"; all of them: {p['prev_file']}" if p.get("prev_file") and Path(p["prev_file"]).is_file() else ""))
    if p.get("prev_strips", 0) >= STRIP_ACRES:
        print(f"NOTE: {in_unit(p['prev_strips'], unit)} of strips thinner than {PIXEL_M:g} m were harvested before and "
              f"remaining in this run: the outlines of the two reports differ. They stay harvested.")
    say_classless(p, unit)


def say_classless(p, unit):
    """Land without a class and reports without harvested land (stats['prev'])."""
    for name, acres in [("", p.get("no_class_acres"))] + list(p.get("older_no_class", ())):
        if acres:
            warn(f"{in_unit(acres, unit)} of the previous report{' ' + name if name else ''} have no class. They are not "
                 f"counted as harvested.")
    for name in p.get("older_no82", ()):
        warn(no82_text(name, p.get("any82")))
    for name, on, total in p.get("older_beside", ()):
        warn(f"only {in_unit(on, unit)} of the {in_unit(total, unit)} of the previous report {name} lie on this L1. Check that it "
             f"is a report of this area: what was harvested in it stays harvested.")


def last_words(st, wst, ans, late, all_harvested=False, has_cloud=False):
    """The WARNING lines that stand last on the screen."""
    unit, out = pc.unit_of_record(ans), []
    new, stood = new_harvest(st, wst, ans)
    if stood > 0 and not all_harvested and new > NEW_HARVEST_WARN * stood:
        since = "since the last report" if st.get("prev") else "in this report"
        at = (wst or {}).get("new_places")
        out.append(f"new harvest is {100 * new / stood:.1f} % of the standing cane ({in_unit(new, unit)} of "
                   f"{in_unit(stood, unit)} {since}). " + ("Does the cloud file hold every cloud?" if has_cloud else
                                                           "Was a cloud file left out?")
                   + " Harvested land never comes back: check the biggest places before you send it"
                   + (f": {places_text(at, unit)}." if at else "."))
    return out + list(late)


def nothing_new(st, wst, ans):
    new, stood = new_harvest(st, wst, ans)
    return stood > 0 and new + ((st.get("cloud") or {}).get("cloud_from82") or 0.0) < NOTHING_NEW * stood


# ---------------------------------------------------------------- work folder
def open_work(work):
    work = Path(work)
    if work.exists():
        if not (work / MARKER).exists():
            raise UserError(f"the folder {work} already exists and was not made by this script. "
                            f"Rename or move it, or choose another output name.")
        return
    work.mkdir(parents=True)
    (work / MARKER).write_text("work folder of postprocess_remaining.py; safe to delete when no run is active\n")


def _clean_dir(d):
    d = Path(d)
    if d.is_dir():
        for f in list(d.iterdir()):
            if f.is_file() and _CHUNK.match(f.name):
                f.unlink()
        try:
            d.rmdir()
        except OSError:
            pass


def remove_valid_inputs(work):
    """Delete the repaired copies of the inputs (only stage 1 reads them) once stage 1 is saved."""
    for f in list(Path(work).iterdir()):
        if f.is_file() and _VALID.match(f.name):
            try:
                f.unlink()
            except OSError:
                pass   # open elsewhere (Windows): removed by a later run


def clean_work(work, stage=1, remove_folder=False):
    """Delete only this script's own files: stage 1 = everything, 2 = classification and later."""
    work = Path(work)
    if not (work / MARKER).exists():
        return
    if stage <= 2:
        _clean_dir(work / "s2")
        for name in ("classified.bin", "classified_prev.bin", "classified_cloud.bin"):
            if (work / name).exists():
                (work / name).unlink()
    if stage <= 1:
        _clean_dir(work / "s1")
        for f in list(work.iterdir()):
            if f.is_file() and _OURS.match(f.name):
                f.unlink()
    if remove_folder:
        if (work / LOCK).exists():
            pc.release_lock(work / LOCK)
        try:
            left = [f.name for f in work.iterdir()]
        except OSError:
            left = ["?"]
        if left == [MARKER]:
            (work / MARKER).unlink()
            try:
                work.rmdir()
            except OSError:
                pass


def s1_complete(work):
    """True when every overlay chunk result of a work folder is saved."""
    try:
        n = len(pc._load(Path(work) / "chunks.bin")["chunks"])
        return all((Path(work) / "s1" / f"c{i:06d}.s1").exists() for i in range(n))
    except Exception:
        return False


# ---------------------------------------------------------------- machine and pool
def plan_machine(workers, max_memory_gb, memory_buffer_gb, memory_mode=None):
    """(cores, available, buffer, budget, parallel chunk tasks wanted, memory mode, own memory then)."""
    cores, (avail, total) = pc.n_cpus(), pc.memory_status()
    buf = pc.memory_buffer_bytes(total, memory_buffer_gb, avail)
    budget = int(max_memory_gb * 1024 ** 3) if max_memory_gb else max(avail - buf, 256 * 1024 ** 2)
    want = max(1, min(workers or cores, 61 if os.name == "nt" else (workers or cores)))
    mode = memory_mode if memory_mode in ("desktop", "container") else pc.memory_mode()
    return cores, avail, buf, budget, want, mode, pc.process_rss()


def plan_layout(n_chunks, task_bytes, budget, want, cores, processes=None, threads=None):
    """(processes, threads) for the chunk stages, like the tile layout of preprocess_classified.py:
    as many worker processes (WORKER_BASE_BYTES each, measured) as the budget holds next to the chunk
    tasks (task_bytes per thread): P x base + P x T x task <= budget; 1 process = threads inside
    this program. `budget` is what is left after this program's own memory."""
    k = max(1, min(want, n_chunks or 1))
    if processes and threads:
        return processes, threads
    if processes:
        return processes, max(1, -(-k // processes))
    if threads:
        return max(1, -(-k // threads)), threads
    while k > 1 and k * task_bytes > budget:
        k -= 1
    fit = int(max(0, budget - k * task_bytes) // WORKER_BASE_BYTES)
    return pc.choose_layout(k, fit if fit >= 2 else 1, max(cores, k))


def run_pool(fn, tasks, procs, threads, buffer, label, mode="container", on_progress=None):
    """Run the tasks whose result file is missing on procs x threads (pc.TilePool); resume-safe.
    A chunk that runs out of memory is retried with fewer chunks at a time; a dead worker process is
    restarted and its chunks are retried."""
    todo = [t for t in tasks if not Path(t["path"]).exists()]
    ndone = len(tasks) - len(todo)
    if ndone:
        print(f"resuming: {ndone} of {len(tasks)} {label} chunks already done", flush=True)
    if not todo:
        return
    stop_after = int(os.environ.get("POSTPROCESS_TEST_STOP_AFTER", "0") or 0)
    queue, fails, finished, last = deque(todo), {}, 0, time.time()
    limit = max(1, min(procs * threads, len(todo)))
    pool = pc.TilePool(procs, threads)
    live, held, held_since = {}, 0.0, None
    try:
        while queue or live:
            while queue and len(live) < limit:
                if live and pc._hold_new_task(mode, buffer, held_since):   # others need the RAM: wait
                    held_since = held_since or time.time()
                    if time.time() - held > 30:
                        print("  waiting: free memory is low", flush=True)
                        held = time.time()
                    break
                held_since = None
                t = queue.popleft()
                live[pool.submit(dict(t, fn=fn))] = t
            for kind, tid, val in pool.wait(2.0):
                if kind == "lost":
                    lost = [live.pop(x) for x in tid if x in live]
                    again = [t for t in lost if not Path(t["path"]).exists()]
                    finished += len(lost) - len(again)
                    for t in again:
                        fails[t["path"]] = fails.get(t["path"], 0) + 1
                        if fails[t["path"]] >= 3:
                            raise UserError(f"a worker died three times on the same {label} chunk (out of memory?); "
                                            f"free memory or raise --max-memory-gb")
                    queue = deque(again + list(queue))
                    print(f"a worker process died (probably out of memory): it is restarted; "
                          f"{pc.plural(len(again), 'chunk')} retried", flush=True)
                    continue
                if tid not in live:
                    continue
                t = live.pop(tid)
                if kind == "error":
                    raise RuntimeError(f"a {label} chunk failed: {val}")
                if kind == "stopped":
                    raise KeyboardInterrupt
                if val == "memory":
                    fails[t["path"]] = fails.get(t["path"], 0) + 1
                    if fails[t["path"]] >= 2:
                        raise UserError(f"a {label} chunk does not fit in memory even alone; free memory or "
                                        f"raise --max-memory-gb")
                    queue.append(t)
                    if limit > 1:
                        limit = max(1, limit // 2)
                        print(f"  out of memory: continuing with {pc.plural(limit, 'chunk')} at a time", flush=True)
                    continue
                finished += 1
                if stop_after and label == "overlay" and finished >= stop_after:
                    raise KeyboardInterrupt("test stop")
            if time.time() - last > 10:
                print(f"  {label}: {ndone + finished} of {len(tasks)} chunks", flush=True)
                if on_progress:
                    on_progress(f"{label}: {ndone + finished} of {len(tasks)} chunks")
                last = time.time()
    finally:
        pool.close()


# ---------------------------------------------------------------- last run / cache keys
def last_run_file():
    return pc._record_places(__file__, "postprocess", ".postprocess_remaining")[0]


def save_last_run(info):
    pc.save_record(__file__, "postprocess", ".postprocess_remaining", info)


def load_last_run():
    d = pc.load_record(__file__, "postprocess", ".postprocess_remaining")
    return d if d and d.get("final") and d.get("l1") and d.get("out") else None


def stage_keys(final_path, l1_path, out, area_crs, a, prev=None, cloud=None, roles=None):
    """Cache keys: overlay = inputs only; classes = + projection and sliver rule; previous-report step =
    classes + the previous report; cloud step = classes + previous-report step + the cloud file; write = +
    classes, output (+ the previous report and the cloud, only when given: a run without them keeps the keys of
    earlier versions). Returns (k1, k2, k3, kp or None, kc or None)."""
    k1 = {"version": CACHE_VERSION, "code": CODE_ID, "final": pc._file_sig(final_path, "l1"),
          "l1": pc._file_sig(l1_path, "l1"), "assume_crs": bool(a["assume_crs"])}
    roles = roles or {}
    if a.get("field"):
        k1["class_field"] = a["field"].casefold()
    if roles.get("keep") is not None:
        k1["final_rows"] = "rows of class 82 and 232 are not remaining cane"
    if roles.get("add_l1"):
        k1["l1_added"] = pc._file_sig(roles["add_l1"], "l1")
    k2 = {"overlay": pc._hash(k1), "epsg": area_crs.to_epsg() or area_crs.to_wkt(), "rule": bool(a["rule"]),
          "sliver_acres": a["sliver_acres"] if a["rule"] else None}
    k3 = {"version": WRITE_VERSION, "classes": a["classes"], "out": str(Path(out).resolve()),
          "classes_key": pc._hash(k2), "unit": pc.get_unit(a.get("unit")).key}
    kp = None
    if prev is not None:
        kp = {"version": PREV_VERSION, "classes_key": pc._hash(k2), "previous": pc._file_sig(prev, "l1"),
              "assume_crs": bool(a["assume_crs"])}
        if len(roles.get("prevs") or ()) > 1:
            kp["previous_older"] = [pc._hash(pc._file_sig(p, "l1")) for p in roles["prevs"][:-1]]
        k3["previous"] = kp["previous"]
        k3["previous_step"] = pc._hash(kp)          # also changes with PREV_VERSION
    kc = None
    if cloud is not None:
        kc = {"version": CLOUD_VERSION, "classes_key": pc._hash(k2), "previous_step": pc._hash(kp) if kp else None,
              "cloud": pc._file_sig(cloud, "l1"), "assume_crs": bool(a["assume_crs"])}
        if roles.get("cloud") is not None:
            kc["final_cloud"] = True                # the rows of class 232 in FINAL
        k3["cloud"], k3["cloud_step"] = kc["cloud"], pc._hash(kc)
    return k1, k2, k3, kp, kc


KEY_NAMES = {"classes": "classes", "classes_key": "classification", "out": "output file", "final": "FINAL file",
             "l1": "L1 file", "assume_crs": "assume coordinate system", "epsg": "projection",
             "rule": "sliver rule", "sliver_acres": "sliver size", "overlay": "overlay stage", "unit": "unit",
             "previous": "previous report", "previous_step": "previous-report step",
             "cloud": "cloud file", "cloud_step": "cloud step", "final_rows": "classes in FINAL",
             "l1_added": "report whose cloud land was added to L1", "class_field": "class field (--class-field)"}


def describe_changes(old, new):
    return pc.describe_changes(old, new, KEY_NAMES)


# ---------------------------------------------------------------- run
def open_inputs(out, final, l1_path, prev=None, cloud=None, final_layer=None, l1_layer=None, prev_layer=None,
                cloud_layer=None):
    """The inputs as files that can be read (pc.open_input; copies go to the work folder of the output) and two layers
    of one GeoPackage as two files (pc.own_layers). prev = one path, a list or None. Returns (FINAL, L1, previous reports
    from the oldest to the last, cloud or None)."""
    prevs = path_list(prev)
    pc.set_input_home(pc.work_folder(out), open_work)
    try:
        roles = [(pc.open_input(p, what), role, layer) for p, what, role, layer in [
            (final, "FINAL layer", "FINAL", final_layer), (l1_path, "L1 layer", "L1", l1_layer)]
            + [(p, "previous report", "previous report", prev_layer if len(prevs) == 1 else None) for p in prevs]
            + [(cloud, "cloud file", "cloud", cloud_layer)] if p not in (None, "")]
        got = [p.resolve() for p in pc.own_layers(roles)]
    finally:
        pc.set_input_home()
    has_cloud = cloud not in (None, "")
    return got[0], got[1], sort_reports(path_list(got[2:len(got) - has_cloud])), got[-1] if has_cloud else None


def area_crs_of(utm, crs, bounds, allow_non_utm=False):
    """pc.resolve_area_crs, with the WARNING about a zone far from the data said here (once)."""
    acrs = pc.resolve_area_crs(utm, crs, bounds, allow_non_utm, False)
    far = pc.area_crs_notes(acrs, crs, bounds)[1] if utm not in (None, "") else None
    if far:
        warn(far)
    return acrs


def marked(path):
    """True when rows of a layer are marked as harvested or cloud in its class field."""
    codes = class_field(path)[1]
    return codes is not None and any(c in (HARVEST, CLOUD) for c in codes)


def l1_as_report(l1_path):
    """The number of harvested polygons (82) when L1 is itself a harvest report, else 0: only by its field `predicted`, by
    a field that says class (CLASS_FIELDS) and holds class codes, not words, or by the field named with --class-field when it holds
    only class codes or words (with other values beside them, a serial number: a WARNING, not a report). Rows
    without a class are remaining cane, as in FINAL. 82 alone or beside codes of another kind says nothing certain (a left-over
    class): it is not used, with a WARNING. When `predicted` has no value in any row, the same for a field that says class and holds
    82 beside another class, and for a field of any other name that looks like the class (pc.class_hints)."""
    name = Path(l1_path).name
    try:
        names = [str(n) for n in pc.vector_info(l1_path).get("fields", [])]
        own = next((n for n in names if n.casefold() == "predicted"), None)
        cols = {} if own else class_columns(l1_path)
        asked = any(n != own and n.casefold() == (_ASKED[0] or "").casefold() for n in names)
        sure = bool(own) or asked or bool(cols) and not any(w for _, w in cols.values()) and pc.same_classes(c for c, _ in cols.values())
        cf, codes, vals, how = class_field(l1_path) if sure else (None, np.zeros(0, dtype=object), [], None)
        if how == "asked" and any(c in CLASS_NAMES for c in codes):       # (named for FINAL, it can be a serial number here)
            other = [str(v if c is None else c).strip() for v, c in zip(vals, codes) if str(c) not in pc.CLASS_CODES and not pc.is_blank(v)]
            if other:
                warn(f"the field '{cf}' (--class-field) of the L1 layer {name} also holds other values than 81, 82 and 232 "
                     f"({', '.join(list(dict.fromkeys(other))[:3])}), so L1 is not read as a harvest report. If land was harvested before, "
                     f"give the previous report with --previous.")
                return 0
        if not any(c in CLASS_NAMES for c in codes):
            empty_own = own is None or not pc.codes_of(pc.read_columns(l1_path, [own])[own])[1] - {None}
            says = [n for n, (c, _) in class_columns(l1_path).items() if {HARVEST} < set(c.tolist()) - {None}] if empty_own else []
            odd = list(dict.fromkeys(says + [n for n in pc.class_hints(l1_path, own) if own or n.casefold() not in CLASS_FIELDS]))
            if odd:
                many = len(odd) > 1
                warn(f"the field{'s' if many else ''} {_names(odd)} of the L1 layer {name} {'hold' if many else 'holds'} the classes of a harvest "
                     f"report, but it is not certain that {'one of them is' if many else 'it is'} the class, so {'they are' if many else 'it is'} not "
                     f"used. If L1 is a harvest report, name the {'right ' if many else ''}field with --class-field{'' if many else ' ' + odd[0]}, or give the "
                     f"report before with --previous.")
    except Exception as e:
        warn(f"the attributes of the L1 layer {name} cannot be read ({type(e).__name__}): it is not known "
             f"whether it is a harvest report.")
        return 0
    n = sum(c == HARVEST for c in codes) if cf else 0
    if not n:
        return 0
    odd = sorted({str(v).strip() for v, c in zip(vals, codes) if c not in CLASS_NAMES and not pc.is_blank(v)})
    if any(c in (REMAIN, CLOUD) for c in codes) or (not odd and n < len(codes)):
        return n
    warn(f"{pc.plural(n, 'polygon')} of the L1 layer {name} {'has' if n == 1 else 'have'} the class 82 in the "
         f"field '{cf}', {'but the others have ' + ', '.join(odd[:3]) if odd else 'and there is no other class'}: it does not "
         f"look like a harvest report, so this 82 is not used. If this land was harvested before, give the report before with "
         f"--previous.")
    return 0


def whole_l1(path, wcrs, workers, add=None, assume_crs=False, report=None):
    """The polygons of L1; add = the previous report whose cloud land (232) is missing in it."""
    g = pc.load_l1(path, wcrs, workers=workers, report=report)
    if add is None:
        return g
    return np.concatenate([g, rows_polygons(add, "previous report", np.array([c == CLOUD for c in class_column(add)[1]],
                                                                             dtype=bool), wcrs, workers, assume_crs)])


def run(final, l1_path, out, sliver_acres=0.2, rule=True, utm=None, classes="both", workers=None,
        max_memory_gb=None, memory_buffer_gb=None, clean=False, allow_non_utm=False, assume_crs=False,
        max_chunk_polygons=None, summary_line=False, processes=None, threads=None, memory_mode=None, unit=None,
        final_layer=None, l1_layer=None, prev=None, prev_layer=None, cloud=None, cloud_layer=None,
        all_harvested=False, field=None, _redo=None):
    """sliver_acres is the sliver size in acres (the physical size); unit = unit of the area field and of
    everything shown (default acres). prev = the result of the previous report (None for the first
    report): its harvested (82) area stays harvested in this report. cloud = the cloud polygons of this report
    (None = no cloud): what they cover becomes 232, except area harvested in the previous report. prev can be a list
    (several earlier reports: the harvested land of all of them stays harvested). all_harvested = an empty FINAL is
    meant: all cane is harvested. field = the field with the classes in a layer without
    `predicted` (--class-field). _redo: set by run() itself when it starts again (class Redo)."""
    unit = pc.get_unit(unit)
    pc.set_report_unit(unit)
    pc.start_clock()
    if _redo is None:                                    # (a run that starts again keeps its lines and their count)
        pc.enter_run()
    if classes not in CLASS_CHOICES:
        raise UserError("classes must be both, 81 or 82")
    out = pc.settle_output(out, [(final, "FINAL layer"), (l1_path, "L1 layer"), (cloud, "cloud file")]
                           + [(p, "previous report") for p in path_list(prev)])
    final, l1_path, prevs, cloud = open_inputs(out, final, l1_path, prev, cloud, final_layer, l1_layer, prev_layer,
                                               cloud_layer)
    look_ahead([p for p in [final, l1_path, cloud] + prevs if p is not None], pc.n_cpus() if workers is None else workers)
    ask_class_field(field, [final, l1_path] + prevs + ([cloud] if cloud is not None else []))
    prev = prevs[-1] if prevs else None
    given_prevs = list(prevs)
    layers = {}
    roles = [(final, "FINAL", "--final-layer", final_layer), (l1_path, "L1", "--l1-layer", l1_layer)]
    two = final_layer and l1_layer and final_layer != l1_layer or \
        final != l1_path and pc.original(final) == pc.original(l1_path)                     # two layers of one file
    if not two and final.is_file() and l1_path.is_file() and same_content(final, l1_path, shapes=True) and (
            same_content(final, l1_path) or not marked(final)):             # (a copy of L1 with the classes typed in is fine)
        raise UserError(f"FINAL ({final.name}) and L1 ({l1_path.name}) are the same file: that can only give 100 % remaining "
                        f"cane. Give the checked remaining-cane layer as FINAL.")
    l1_82 = 0                              # L1 is a harvest report itself: its 82 was harvested before
    if l1_path.is_file() and l1_path.suffix.lower() in pc.VECTOR_EXTS:
        pc.choose_layer(l1_path, l1_layer, "L1", "--l1-layer")
        l1_82 = l1_as_report(l1_path)
    if l1_82:
        prevs = [l1_path] + [p for p in prevs if p != l1_path]
        prev = prevs[-1]
        pc.fixed(f"L1 {l1_path.name} is a report with {pc.plural(l1_82, 'harvested polygon')} (82)",
                 "they stay harvested")
    for prev in prevs:
        if not prev.is_file():
            raise UserError(f"previous report not found: {prev}")
        if prev == l1_path and l1_82:
            continue
        if prev in (final, l1_path):
            raise UserError(f"the previous report {prev.name} is the same file as the "
                            f"{'FINAL' if prev == final else 'L1'} layer. Give the result file of the previous report.")
        lay = prev_layer if len(given_prevs) == 1 or prev_layer in [x[0] for x in pc.list_layers(prev)] else None
        roles.append((prev, "previous report", "--previous-layer", lay))
    if cloud is not None:
        if not cloud.is_file():
            raise UserError(f"cloud file not found: {cloud}")
        for p, what in [(final, "FINAL layer"), (l1_path, "L1 layer")] + [(p, "previous report") for p in prevs]:
            if cloud == p:
                raise UserError(f"the cloud file {cloud.name} is the same file as the {what}. Give the file with the "
                                f"cloud polygons.")
        roles.append((cloud, "cloud", "--cloud-layer", cloud_layer))
    for p, what, flag, lay in roles:
        if p.suffix.lower() not in pc.VECTOR_EXTS:
            raise UserError(f"the {what} layer must be a vector file. {pc.FORMAT_HINT}")
        layers[what] = pc.choose_layer(p, lay, what, flag)
        try:
            pc.vector_info(p)
        except Exception as e:
            raise UserError(f"cannot read the {what} layer {p}: {e}")
    if cloud is not None and not pc.vector_info(cloud).get("features"):
        pc.fixed(f"the cloud file {cloud.name} is empty", "the run goes on without cloud")
        cloud = None
    if cloud is not None:                      # (a wrong file is refused here, before the long work)
        refuse_copies(cloud, [(final, "FINAL layer"), (l1_path, "L1 layer")] + [(p, "previous report") for p in prevs])
        look_at_cloud(cloud)
    check_season(name_days(final) or name_days(out), given_prevs)
    pc.settle_crs([(p, what) for p, what, _, _ in roles if what != "cloud" or cloud is not None])
    fin = final_roles(final)
    wcrs = working_crs(final, l1_path, assume_crs)
    bounds = l1_bounds(l1_path)
    if bounds is None:
        raise UserError("the L1 layer has no polygons")
    lcrs = layer_crs(l1_path) or wcrs
    fcrs = layer_crs(final) or wcrs
    fb = l1_bounds(final)
    if (fb is None or (fin["keep"] is not None and not fin["keep"].any())) and not all_harvested:
        raise empty_final_error(final.name, fin if fb is not None else None)
    cane = all_harvested and fb is not None and (fin["keep"] is None or fin["keep"].any()) and has_cane(final, fin["keep"])
    pc.check_degrees("L1 layer", l1_path.name, lcrs, bounds, declared=bool(layer_crs(l1_path)))
    if fb is not None:
        pc.check_degrees("FINAL layer", final.name, fcrs, fb, declared=bool(layer_crs(final)))
        pc.check_same_place("FINAL layer", final.name, fcrs, fb, "L1 layer", l1_path.name, lcrs, bounds)
    if cane:                                             # --all-harvested, but FINAL holds polygons
        n = min(8, pc.n_cpus())
        if _meet(load_final(final, wcrs, n, {}, fin["keep"]), pc.load_l1(l1_path, wcrs, workers=n)):
            warn("--all-harvested was given, but the FINAL layer holds remaining cane: the layer counts.")
            all_harvested = False
        else:
            warn(f"no polygon of the FINAL layer {final.name} lies on L1. They are not used: with --all-harvested all cane "
                 f"counts as harvested.")
    for prev in prevs:
        pcrs = layer_crs(prev) or (wcrs if assume_crs else None)
        if pcrs is None:
            raise no_crs("previous report", prev, wcrs, bounds)
        pb = l1_bounds(prev)
        if pb is None:
            raise UserError(f"the previous report {prev.name} has no polygons")
        pc.check_degrees("previous report", prev.name, pcrs, pb, declared=bool(layer_crs(prev)))
        pc.check_same_place("previous report", prev.name, pcrs, pb, "L1 layer", l1_path.name, lcrs, bounds)
    if cloud is not None:
        ccrs = layer_crs(cloud) or (wcrs if assume_crs else None)
        if ccrs is None:
            raise no_crs("cloud file", cloud, wcrs, bounds)
        cb = l1_bounds(cloud)
        if cb is not None:
            pc.check_degrees("cloud file", cloud.name, ccrs, cb, declared=bool(layer_crs(cloud)))
        if cb is None or (pc.vector_info(cloud).get("features", 0) <= 5000
                          and len(rows_polygons(cloud, "cloud file", cloud_rows(cloud), wcrs, 4)) == 0):
            pc.fixed(f"the cloud file {cloud.name} holds no polygon with an area", "the run goes on without cloud")
            cloud = None
    area_crs = area_crs_of(utm, lcrs, bounds, allow_non_utm)
    say_final_roles(final, fin, wcrs, area_crs, unit, min(8, pc.n_cpus()), sliver_acres if rule else None)
    prev_last = load_last_run()     # read before it is replaced: its work folder may be reusable
    how = {"prevs": prevs, "keep": fin["keep"], "cloud": fin["cloud"], "all_harvested": all_harvested,
           "cloud_file": cloud,
           "redo": _redo, "add_l1": prev if (_redo or {}).get("do") == "add_cloud" else None}
    how["late"] = file_warnings(final, l1_path, out, prevs, cloud, cloud is not None or fin["cloud"] is not None, prev_last,
                                lcrs, bounds)
    ans = {"rule": bool(rule), "sliver_acres": float(sliver_acres), "classes": classes, "assume_crs": bool(assume_crs),
           "unit": unit.key, **({"field": field} if field else {})}
    work = pc.work_folder(out, say=True)
    last = {"final": str(pc.original(final)), "l1": str(pc.original(l1_path)), "out": str(out),
            "utm": f"EPSG:{area_crs.to_epsg()}" if area_crs.to_epsg() else area_crs.to_wkt(),
            "work": str(work), "data_work": str(work), "answers": ans, "started": time.strftime("%Y-%m-%d %H:%M:%S"),
            "status": "running", "progress": "starting", "pid": os.getpid(), "allow_non_utm": bool(allow_non_utm),
            "final_layer": layers["FINAL"], "l1_layer": layers["L1"],
            "prev": str(pc.original(given_prevs[-1])) if given_prevs else None, "prev_layer": layers.get("previous report"),
            "prev_older": [str(pc.original(p)) for p in given_prevs[:-1]], "all_harvested": bool(all_harvested),
            "cloud": str(pc.original(cloud)) if cloud is not None else None, "cloud_layer": layers.get("cloud")}
    save_last_run(last)

    def progress(msg, status="running", data_work=None):
        if data_work is not None:   # the folder that really holds the saved stage results
            last["data_work"] = str(data_work)
        last.update(progress=msg, status=status, updated=time.strftime("%Y-%m-%d %H:%M:%S"))
        save_last_run(last)

    open_work(work)
    lock = pc.acquire_lock(work)
    try:
        result = _run_locked(final, l1_path, out, work, wcrs, area_crs, ans, workers, max_memory_gb,
                             memory_buffer_gb, clean, progress, max_chunk_polygons, summary_line,
                             processes, threads, prev_last, memory_mode, prev,
                             final if cloud is None and fin["cloud"] is not None else cloud, how)
    except Redo as e:                       # known only after reading the inputs: start again with them in the right roles
        pc.release_lock(lock)
        pc.release_foreign_locks()
        return run(final, l1_path, out, sliver_acres, rule, area_crs, classes, workers, max_memory_gb, memory_buffer_gb, clean, True,
                   assume_crs, max_chunk_polygons, summary_line, processes, threads, memory_mode, unit, final_layer, l1_layer,
                   given_prevs, prev_layer, cloud, cloud_layer, all_harvested, field, e.redo)
    except KeyboardInterrupt:
        pc.release_lock(lock)
        pc.release_foreign_locks()
        progress("stopped by the user", "interrupted")
        raise
    except BaseException as e:
        pc.release_lock(lock)
        pc.release_foreign_locks()
        progress(f"{type(e).__name__}: {e}"[:300], "failed")
        raise
    pc.release_lock(lock)
    pc.release_foreign_locks()
    if clean and result.get("written") == str(out):
        pc.clean_inputs(work)
        clean_work(work, 1, remove_folder=True)
    progress("finished", "finished")
    return result


def _read_manifest(path):
    try:
        return json.loads(Path(path).read_text())
    except Exception:
        return None


def _run_locked(final, l1_path, out, work, wcrs, area_crs, ans, workers, max_memory_gb, memory_buffer_gb,
                clean, progress, max_chunk_polygons, summary_line=False, processes=None, threads=None,
                prev_last=None, memory_mode=None, prev=None, cloud=None, roles=None):
    roles = roles or {"prevs": [prev] if prev is not None else [], "late": []}
    unit = pc.unit_of_record(ans)
    k1i, k2i, k3i, kpi, kci = stage_keys(final, l1_path, out, area_crs, ans, prev, cloud, roles)
    k1, k2, k3 = pc._hash(k1i), pc._hash(k2i), pc._hash(k3i)
    kp = pc._hash(kpi) if kpi else None
    kc = pc._hash(kci) if kci else None
    man_path = work / "manifest.json"
    man = _read_manifest(man_path) if man_path.exists() else None
    redo, redo_key = roles.get("redo"), pc._hash([k1i, [pc._file_sig(p, "l1") for p in roles["prevs"]]])
    if man and not redo and (man.get("redo") or {}).get("key") == redo_key:       # found out in an earlier run
        raise Redo(man["redo"]["do"], redo_key, man["redo"].get("acres", 0.0))
    if man is None or man.get("k1") != k1:
        if man is not None or any(_OURS.match(f.name) or f.name in ("s1", "s2") for f in work.iterdir()):
            if man is None:
                print("The saved work in this folder cannot be read; everything is recomputed.")
            else:
                older, why = pc.explain_changes(man.get("k1_items"), k1i, KEY_NAMES)
                older = older or (man.get("k1_items") or {}).get("code") != CODE_ID
                if older:
                    print("This work folder was made by another version of the tool; its saved results cannot be "
                          "reused.")
                else:
                    print("Inputs changed since the saved overlay: " + " ".join(why) + " Everything is recomputed.")
        clean_work(work, 1)
        man = {"k1": k1, "k1_items": k1i}
        pc._write_json(man_path, man)
    elif man.get("k2") != k2:
        if man.get("k2"):
            _, why = pc.explain_changes(man.get("k2_items"), k2i, KEY_NAMES)
            print(" ".join(why) + " Only the last steps run again (the saved overlay is reused).")
        clean_work(work, 2)
    if redo and man.get("redo") != redo:
        man["redo"] = redo
        pc._write_json(man_path, man)
    say_redo(redo, final, l1_path, unit)
    if man.get("overlay_done"):
        remove_valid_inputs(work)          # left by an older version of the tool
    tol = tolerance_of(wcrs)
    cores, avail, buf, budget, want, mode, rss_at_budget = plan_machine(workers, max_memory_gb, memory_buffer_gb,
                                                                        memory_mode)
    print(f"Machine: {cores} cores, {avail / 1024 ** 3:.1f} GB memory free -> using up to {budget / 1024 ** 3:.1f} GB "
          f"(memory mode: {mode}, {buf / 1024 ** 3:.1f} GB kept free)")
    times, notes = {}, []
    heard = set()                          # inputs whose repairs were said in this run
    seen = [None, None]                    # the previous reports as read before the overlay: polygons, info

    def judge(info, harvested, l1_polys, l1_acres):
        """See judge_previous: stops, or starts the run again with the inputs in their right roles."""
        do = judge_all(info, harvested, prev.name, l1_polys, l1_acres, unit,
                       lambda g: land_on(g, l1_polys(), wcrs, area_crs, want))
        if do and not redo:
            clean_work(work, 1)
            raise Redo(do, redo_key, info["acres_by"].get(str(CLOUD), 0.0))
        info["older_notes"] = older_notes(info, l1_path)
        info.pop("older_reports", None)                    # (their polygons are not needed any more, nor all rows of the last)
        info.pop("rest", None)
        man["judged"], man["beside"], man["partly"] = pc._hash(kpi), info["older_notes"]["older_beside"], bool(info.get("partly"))
        pc._write_json(man_path, man)

    def say_inputs(reps):
        """What was repaired in L1 and FINAL: said in every run, also when their saved overlay is used again."""
        for what, rep in (reps or {}).items():
            if what not in heard:
                heard.add(what)
                pc.say_repairs(what, rep)

    def stage(key, msg):
        times[key] = times.get(key, 0.0) + tick(msg)

    def show_plan(cinfo):
        """Plan line (once) and the layout of the chunk stages."""
        if "layout" not in times_plan:
            task_b = max(int(cinfo["per_worker"]) - WORKER_BASE_BYTES, 1)
            room = max(budget - pc.main_overhead(bool(max_memory_gb), rss_at_budget), 128 * 1024 ** 2)
            p, t = plan_layout(len(cinfo["chunks"]), task_b, room, want, cores, processes, threads)
            k = max(1, min(p * t, len(cinfo["chunks"]) or 1))
            lay = f"{p} process{'es' if p > 1 else ''} x {t} thread{'s' if t > 1 else ''}"
            print(f"Plan: {lay} = {pc.plural(k, 'chunk')} at a time, {pc.plural(len(cinfo['chunks']), 'chunk')} "
                  f"of L1 polygons (biggest chunk about {cinfo['per_worker'] / 1024 ** 3:.2f} GB)")
            if p < min(k, cores) and not (processes or threads):
                print(f"NOTE: {pc.memory_note(bool(max_memory_gb), p)}")
            times_plan["layout"] = (p, t)
        return times_plan["layout"]

    times_plan = {}
    stage("plan", "plan (inputs and work folder checked)")

    # ---- nothing to do: the output is up to date
    if man.get("k3") == k3 and out.exists() and man.get("stats") and man.get("out_sig") == pc._file_sig(out, "l1") \
            and (kp is None or (man.get("kp") == kp and man.get("prev_stats"))) \
            and (kc is None or (man.get("kc") == kc and man.get("cloud_stats"))):
        print(f"The output {out.name} was already up to date for these settings; nothing was written again.")
        progress("finished (up to date)", "finished")
        shown = man.get("cloud_stats") if kc else man.get("prev_stats") if kp else man["stats"]
        check_still_cane(man["stats"], roles, final.name)
        say_inputs(man.get("input_repairs"))
        if kp is not None:
            say_previous_repairs((shown or {}).get("prev") or {})
        if kc is not None:
            say_cloud_repairs(((shown or {}).get("cloud") or {}).get("repairs") or {})
        return _finish(shown or man["stats"], man.get("written_stats", {}), ans, out, work, clean, times, notes,
                       area_crs, summary_line, roles=roles, paths=(l1_path, final, prev, cloud))

    # ---- where the saved stage results are: this folder, or the folder of an earlier run
    classified = work / "classified.bin"
    have_classes = man.get("k2") == k2 and classified.exists() and bool(man.get("stats"))
    src = None
    if not have_classes and not man.get("overlay_done") and not (work / "s1").is_dir() \
            and not (work / "chunks.bin").exists():
        src = pc.find_reusable_work(work, k1, None, [man.get("overlay_from"), (prev_last or {}).get("data_work"),
                                                     (prev_last or {}).get("work")],
                                    key_name="k1", needed=("chunks.bin", "clusters.bin"), marker=MARKER,
                                    check=lambda c, m: bool(m.get("overlay_done")) and s1_complete(c))
        if src is not None:
            print(f"Reusing saved work from {src}")
            progress("reusing saved work", data_work=src)
            man["overlay_from"] = str(src)
            pc._write_json(man_path, man)
    stats = man.get("stats") if have_classes else None
    if not have_classes and src is not None:
        # saved classes for these settings: in the folder that holds the overlay, or in the previous
        # run's own folder (which may have read its overlay from there)
        for c in dict.fromkeys([src, Path((prev_last or {}).get("work") or src).resolve()]):
            sman = _read_manifest(c / "manifest.json") or {}
            if c != work.resolve() and (c / MARKER).exists() and sman.get("k1") == k1 and sman.get("k2") == k2 \
                    and (c / "classified.bin").exists() and sman.get("stats"):
                if c != src:
                    try:
                        pc._FOREIGN_LOCKS.append(pc.acquire_lock(c))
                    except UserError:
                        continue
                classified, stats, have_classes = c / "classified.bin", sman["stats"], True
                break
    if have_classes and classified.parent != work and man.get("k2") != k2:
        man["k2"], man["k2_items"] = k2, k2i      # this folder's later steps (previous report) belong to these classes
        pc._write_json(man_path, man)
    home = src or work                     # folder that holds chunks.bin, clusters.bin and s1/
    s1 = home / "s1"
    chunks_bin = home / "chunks.bin"

    # ---- stage 1: prepare + overlay
    if not have_classes and src is None and not man.get("overlay_done"):
        l1v, fv = work / "l1_valid.gpkg", work / "final_valid.gpkg"
        if not (chunks_bin.exists() and l1v.exists() and fv.exists()):
            in_bytes = sum(q.stat().st_size for p in (final, l1_path) for q in pc._sig_paths(p, "l1") if q.exists())
            need = int(in_bytes * (4 + (pc.GEOJSON_BYTES_RATIO if pc.is_geojson(out) else 0)))
            if pc.is_geojson(out) and in_bytes * pc.GEOJSON_BYTES_RATIO > pc.GEOJSON_NOTE_BYTES:
                print(f"NOTE: the GeoJSON result may be about {in_bytes * pc.GEOJSON_BYTES_RATIO / 1024 ** 3:.1f} GB "
                      f"of text; a GeoPackage (.gpkg) is about {pc.GEOJSON_BYTES_RATIO:.0f} times smaller and opens "
                      f"faster.")
            if in_bytes * 4.5 > budget:            # measured: 2 GB of shapefiles peak at 8 GB while they are read
                pc.warn(f"the inputs may need about {pc.human_size(in_bytes * 4.5)} of memory and "
                        f"{pc.human_size(budget)} are free. Close other programs if the run stops or gets slow.")
            free = shutil.disk_usage(out.parent).free
            if need + 50 * 1024 ** 2 > free:
                e = DiskSpaceError(f"not enough disk space next to the output: about {need / 1024 ** 3:.2f} GB "
                                   f"needed, {free / 1024 ** 3:.2f} GB free in {out.parent}")
                e.needed, e.free = need, free
                raise e
            progress("reading inputs")
            rl, rf = {}, {}
            l1 = whole_l1(l1_path, wcrs, want, roles.get("add_l1"), ans["assume_crs"], rl)
            fg = load_final(final, wcrs, want, rf, roles.get("keep"))
            if len(fg) == 0 and not roles.get("all_harvested"):
                raise empty_final_error(final.name, None, "has no usable polygons")
            if len(fg) > 1:                  # overlapping checked polygons: dissolved by the overlay (counted only)
                tol_a = pc.NOISE_M2 if not pyproj.CRS(wcrs).is_geographic else pc.min_area_deg(fg)
                k = len(pc._real_overlaps(fg, tol_a))
                if k:
                    rf["overlaps"] = k
            if len(l1) == 0:
                raise UserError("the L1 layer has no usable polygons"
                                + (f" ({pc.report_text(rl)})" if pc.report_text(rl) else ""))
            say_inputs({"L1": rl, "FINAL": rf})
            if roles.get("cloud_file") is not None:            # (a copy of FINAL is refused before the long work)
                man["twins"] = [kc, *judge_cloud(fg, roles["cloud_file"], wcrs, tol, want, ans["assume_crs"])]
            pc.check_corners("L1", l1, budget, BYTES_PER_CORNER)
            pc.check_corners("FINAL", fg, budget, BYTES_PER_CORNER)
            if prev is not None:             # a wrong previous report is said now, not after the long work
                pg0, info0 = read_harvested(roles["prevs"], wcrs, want, ans["assume_crs"], area_crs, lambda: l1)
                judge(info0, pg0, lambda: l1, float(pc.area_m2(l1, wcrs, area_crs, want).sum()) / ACRE_M2)
                seen = [pg0 if shapely.get_num_coordinates(pg0).sum() < 4_000_000 else None, info0]       # (64 MB)
                del pg0
            # the whole layer, on L1 or not
            man["final_acres"] = float(pc.area_m2(fg, wcrs, area_crs, want).sum()) / ACRE_M2 if len(fg) else 0.0
            man["final_outside"] = land_outside(fg, l1, wcrs, area_crs, want) if man["final_acres"] > LARGER * float(
                pc.area_m2(l1, wcrs, area_crs, want).sum()) / ACRE_M2 else None
            man["input_repairs"] = as_json({"L1": rl, "FINAL": rf})
            pc._write_json(man_path, man)               # (a stopped run goes on from here without reading them again)
            stage("read", f"inputs read, reprojected to the working CRS and made valid: {len(l1):,} L1 polygons, "
                          f"{len(fg):,} FINAL polygons")
            if not chunks_bin.exists():
                chunks, boxes, per_worker = plan_chunks(l1, fg, want, budget, max_chunk_polygons)
                pc._save({"chunks": chunks, "boxes": boxes, "per_worker": per_worker, "n_l1": len(l1)}, chunks_bin)
            write_valid(l1v, l1, wcrs, lid=True)
            write_valid(fv, fg, wcrs)
            del l1, fg
            give_back_memory()
        cinfo = pc._load(chunks_bin)
        p, t = show_plan(cinfo)
        s1.mkdir(exist_ok=True)
        tasks = [{"l1": str(l1v), "final": str(fv), "lids": c, "bbox": bx, "tol": tol,
                  "path": str(s1 / f"c{i:06d}.s1")} for i, (c, bx) in enumerate(zip(cinfo["chunks"], cinfo["boxes"]))]
        progress("overlay")
        run_pool(chunk_overlay, tasks, p, t, buf, "overlay", mode, progress)
        pairs, man["retries"] = [], 0
        for task in tasks:
            d = pc._load(task["path"])
            pairs += d["overlaps"]
            man["retries"] += d.get("retries", 0)
        pc._save(l1_clusters(l1v, pairs, tol), work / "clusters.bin")
        man["overlay_done"] = True
        pc._write_json(man_path, man)
        remove_valid_inputs(work)          # only stage 1 reads them; a rerun of stage 1 makes them again
        stage("overlay", "stage 1 overlay (clip, erase, touches remaining)")
    elif not have_classes and src is None:
        print("reusing the saved overlay (stage 1)")

    if src is not None and "input_repairs" not in man:
        man["input_repairs"] = (_read_manifest(src / "manifest.json") or {}).get("input_repairs")
        pc._write_json(man_path, man)
    say_inputs(man.get("input_repairs"))

    # ---- stage 2: classes, dissolve, areas
    if not have_classes:
        cinfo = pc._load(chunks_bin)
        man["k2"], man["k2_items"] = k2, k2i
        for k in ("k3", "stats", "kp", "kp_items", "prev_stats", "kc", "cloud_stats"):
            man.pop(k, None)
        pc._write_json(man_path, man)
        s2 = work / "s2"
        s2.mkdir(exist_ok=True)
        tasks = [{"s1": str(s1 / f"c{i:06d}.s1"), "tol": tol, "work_crs": wcrs.to_wkt(), "area_crs": area_crs.to_wkt(),
                  "rule": ans["rule"], "sliver_acres": ans["sliver_acres"], "path": str(s2 / f"c{i:06d}.s2")}
                 for i in range(len(cinfo["chunks"]))]
        p, t = show_plan(cinfo)
        progress("classes")
        run_pool(chunk_classes, tasks, p, t, buf, "classes", mode, progress)
        stage("rule", "stage 2 sliver rule and areas per chunk")
        progress("dissolve")
        stats = finish_classes(tasks, work, home / "clusters.bin", wcrs, area_crs, tol, want, budget)
        first = man if home == work else _read_manifest(home / "manifest.json") or {}
        stats["final_acres"], stats["final_outside"] = first.get("final_acres"), first.get("final_outside")
        stats["retries"] += (first.get("retries") or 0) + take_retries()
        stage("dissolve", f"dissolve of pieces on L1 seams: {stats['seam_in']:,} pieces -> {stats['seam_out']:,}")
        man["stats"] = stats
        pc._write_json(man_path, man)
        _clean_dir(s2)
    elif classified.parent == work:
        why = []
        if man.get("k3_items") and man.get("k3") != k3:
            old = man["k3_items"]
            skip = ("previous", "previous_step", "cloud", "cloud_step")
            why = pc.explain_changes({k: v for k, v in old.items() if k not in skip},
                                     {k: v for k, v in k3i.items() if k not in skip}, KEY_NAMES)[1]
            for k, now, gone in (("previous", "A previous report is now used.", "No previous report is used now."),
                                 ("cloud", "A cloud file is now used.", "No cloud file is used now.")):
                if k in old and k in k3i:
                    why += pc.explain_changes({"version": 1, k: old[k]}, {"version": 1, k: k3i[k]}, KEY_NAMES)[1]
                elif k in k3i:
                    why.append(now)
                elif k in old:
                    why.append(gone)
        if why:
            again = (["the previous-report step"] if kp is not None and man.get("kp") != kp else []) \
                + (["the cloud step"] if kc is not None and man.get("kc") != kc else [])
            print(" ".join(why) + (f" Only {', '.join(again)} and the writing run again."
                                   if again else " Only the last step runs again."))
        print("reusing the saved classes (stage 2)")

    check_still_cane(stats, roles, final.name)

    # ---- previous report: its harvested area stays harvested (only when one is given)
    source, stats2 = classified, stats         # stats2: the classes stage alone (saved as such)
    cloud_bin = work / "classified_cloud.bin"
    have_cloud = kc is not None and man.get("kc") == kc and cloud_bin.exists() and bool(man.get("cloud_stats"))
    pg = cg = None
    if kp is not None and not have_cloud:
        prev_bin = work / "classified_prev.bin"
        if man.get("kp") == kp and prev_bin.exists() and man.get("prev_stats"):
            print("reusing the saved previous-report step")
            stats = man["prev_stats"]
            say_previous_repairs(stats["prev"])
        else:
            progress("previous report")
            pg, pinfo = seen

            def l1_again():
                """The land of L1 in the saved classes."""
                return np.concatenate([empty()] + [shapely.from_wkb(d["wkb"]) for d in pc._iter_chunks(classified)
                                                   if len(d["wkb"])])
            if pg is None:
                pg, more = read_harvested(roles["prevs"], wcrs, want, ans["assume_crs"], None if pinfo else area_crs,
                                          l1_again)
                pinfo = pinfo or more
            if man.get("judged") != kp:                # the overlay is older than this previous report
                judge(pinfo, pg, l1_again, stats["l1_union_acres"])
            older = pinfo.get("older_notes") or dict(older_notes(pinfo, l1_path), older_beside=man.get("beside") or [])
            pst = apply_previous(classified, pg, prev_bin, wcrs, area_crs, tol, want, budget)
            pst.update(moved_land(pst.pop("_moved"), tol, wcrs, area_crs, work))
            stats = dict(stats, n81=pst["n81"], acres81=pst["acres81"], n82=pst["n82"], acres82=pst["acres82"],
                         noise=stats.get("noise", 0) + pst["prev_noise"],
                         prev=dict({k: v for k, v in pst.items() if k.startswith(("prev_", "guard_"))}, file=str(prev),
                                   rows=pinfo["rows"], rows82=pinfo["rows82"], others=pinfo["others"],
                                   all_acres=pinfo["all_acres"], acres_by=pinfo["acres_by"], older=pinfo["older"],
                                   no_class_acres=no_class_acres(pinfo, l1_path), repairs=as_json(pinfo["repairs"]),
                                   **older))
            say_previous_repairs(stats["prev"])
            beside = man.get("partly") or pst["prev_acres"] - pst["prev_acres_in"] > 0.01 * stats["l1_union_acres"]
            if l1_differs(stats, ans) or beside and pinfo["rows82"] and not incremental_l1(stats, ans):
                stats["prev"]["l1_added"], stats["prev"]["l1_removed"], stats["prev"]["l1_old82"] = l1_change(
                    prev, pinfo, pst["prev_acres_in"], classified, wcrs, area_crs, tol, want, ans["assume_crs"])
            man["kp"], man["kp_items"], man["prev_stats"] = kp, kpi, stats
            pc._write_json(man_path, man)
            p = stats["prev"]
            stage("prev", f"previous report: {p['prev_acres_moved']:,.3f} acres of its harvested area were remaining "
                          f"cane in this run and are harvested again ({pc.plural(p['prev_changed'], 'polygon')} cut)")
        source = prev_bin

    # ---- cloud: the last step of the classes, so nothing can change 232 afterwards
    if have_cloud:
        print("reusing the saved cloud step")
        source, stats = cloud_bin, man["cloud_stats"]
        if kp is not None:
            say_previous_repairs(stats["prev"])
        say_cloud_repairs(stats["cloud"].get("repairs") or {})
    elif kc is not None:
        progress("cloud")
        twins = None
        if roles.get("cloud_file") is not None:           # (a saved overlay with a new cloud file: FINAL is read once more)
            twins = man["twins"][1:] if (man.get("twins") or [None])[0] == kc else judge_cloud(
                load_final(final, wcrs, want, {}, roles.get("keep")), roles["cloud_file"], wcrs, tol, want, ans["assume_crs"])
        cg, repairs = read_clouds(cloud, final, roles.get("cloud"), wcrs, want, ans["assume_crs"])
        say_cloud_repairs(repairs)
        if prev is not None and pg is None:           # the previous-report step was reused: read its 82 again
            pg = read_harvested(roles["prevs"], wcrs, want, ans["assume_crs"])[0]
        cst = apply_cloud(source, cg, pg, cloud_bin, wcrs, area_crs, tol, want, budget)
        rows232 = cg[repairs.pop("final_from", len(cg)):]
        if roles.get("cloud") is not None:                 # (for --check, which sees only the cloud file)
            cst["final_rows_file"] = save_places(work / "check_cloud_of_final.gpkg", rows232,
                                                 area_m2(rows232, wcrs, area_crs) / ACRE_M2, wcrs)
        cst["twins"] = twins
        stats = dict(stats, noise=stats.get("noise", 0) + cst.pop("noise"),
                     **{f"{k}{c}": cst.pop(f"{k}{c}") for k in ("n", "acres") for c in CLASS_NAMES},
                     cloud=dict(cst, file=str(cloud), repairs=as_json(repairs)))
        source = cloud_bin
        man["kc"], man["cloud_stats"] = kc, stats
        pc._write_json(man_path, man)
        stage("cloud", f"cloud: {stats['acres232']:,.3f} acres of L1 became class 232 "
                       f"({pc.plural(stats['n232'], 'polygon')})")

    # ---- stage 3: write
    progress("writing output")
    target = _room_for(source, pc.free_output(out))
    wst, written, note = write_output(source, target, wcrs, CLASS_CHOICES[ans["classes"]], want, unit=ans.get("unit"),
                                      area_crs=area_crs)
    stage("write", f"stage 3 write {written}")
    if kp is not None or kc is not None:
        progress("rule check")
        if prev is not None and pg is None:           # steps reused: the polygons as given are read again
            pg = read_harvested(roles["prevs"], wcrs, want, ans["assume_crs"])[0]
        # (the cloud is read once more, with more corners on its long edges: a check must not repeat what the step did)
        drawn = read_clouds(cloud, final, roles.get("cloud"), wcrs, want, ans["assume_crs"], CLOUD_CHECK_M)[0] \
            if cloud is not None else None
        cg = drawn if cg is None else cg
        wst["rules"] = rule_check(written, pg, drawn, wcrs, area_crs, tol, want)
        stage("check", "rule check on the saved file")
    else:
        drawn = None
    if ans["classes"] == "both" and not saved_right(stats, wst, ans):
        progress("repair of the saved file")
        if prev is not None and pg is None:
            pg = read_harvested(roles["prevs"], wcrs, want, ans["assume_crs"])[0]
        better = mend_saved(written, lambda: whole_l1(l1_path, wcrs, want, roles.get("add_l1"), ans["assume_crs"]), source,
                            pg, cg, stats, wst, ans, wcrs, area_crs, tol, want, drawn, budget)
        wst = better or wst
        stage("check", "saved file repaired and measured again" if better else "saved file looked at again")
    new, stood = new_harvest(stats, wst, ans)
    if new > NEW_HARVEST_WARN * stood and not roles.get("all_harvested"):
        if prev is not None and pg is None:
            pg = read_harvested(roles["prevs"], wcrs, want, ans["assume_crs"])[0]
        wst["new_places"] = new_harvest_places(source, pg, tol, wcrs, area_crs, want, work)
    if note:
        notes.append(note)
    if written == out:
        man["k3"], man["k3_items"], man["written_stats"], man["stats"] = k3, k3i, wst, stats2
        man["out_sig"] = pc._file_sig(out, "l1")      # "up to date" only while the file is the one written here
        pc._write_json(man_path, man)
    return _finish(stats, wst, ans, written, work, clean, times, notes, area_crs, summary_line,
                   classified.parent if classified.parent != work else None, roles=roles, paths=(l1_path, final, prev, cloud))


def _room_for(source, target):
    """Before the writing: the disk must hold the result, and a shapefile must stay below its size limit (else a
    GeoPackage is written beside it). Returns the file to write."""
    size = Path(source).stat().st_size                # close to the size of the .shp
    target = pc.too_large_for_shp(target, size) or target
    need = int(size * (1.8 if target.suffix.lower() in (".shp", ".gpkg") else 2 * pc.GEOJSON_BYTES_RATIO))
    free = shutil.disk_usage(target.parent).free
    if need > free:
        e = DiskSpaceError(f"not enough disk space to write the result: about {pc.human_size(need)} needed, "
                           f"{pc.human_size(free)} free in {target.parent}. The finished work is saved: free some space "
                           f"and run the same command again, only the writing is left")
        e.needed, e.free = need, free
        raise e
    return target


def l1_differs(st, ans):
    """True when the previous report is neither equal to this L1 nor what an incremental L1 leaves (see area_check)."""
    p = st["prev"]
    return bool(p.get("rows82")) and not incremental_l1(st, ans) and abs(
        st["l1_union_acres"] - p["all_acres"]) > 2 * area_check(st, None, ans)["allow"]


def say_redo(redo, final, l1_path, unit):
    """The line about inputs that are used in another way than they were given."""
    if redo and redo["do"] == "add_cloud":
        pc.fixed(f"L1 {l1_path.name} is only the remaining cane (81) of the previous report, without its cloud (232)",
                 f"the land under that cloud was added to L1 ({in_unit(redo['acres'], unit)})")


def input_area_notes(st, unit, roles, paths):
    """The lines about the area fields of the inputs (pc.own_area_note), each against the area of the same rows, measured one by
    one. Left out where the run used other land than the rows of the file."""
    l1, final, prev, cloud = paths
    p, c = st.get("prev") or {}, st.get("cloud") or {}
    ac = [("L1 file", l1, None if roles.get("add_l1") or st.get("l1_m2_sum") is None else st["l1_m2_sum"] / ACRE_M2, None),
          ("FINAL file", final, st.get("final_acres"), roles.get("keep")),
          ("previous report", prev, p.get("all_acres"), None),
          ("cloud file", cloud, None if roles.get("cloud") is not None else c.get("cloud_sum_acres"), None)]
    out = []
    for who, path, acres, rows in ac:
        own = pc.own_area(path, cloud_rows(path) if who == "cloud file" else rows) if path is not None and acres is not None else None
        out.append(pc.own_area_note(who, own, (acres or 0.0) * ACRE_M2, unit))
        twice = pc.from_acres(acres - c["cloud_acres"], unit) if own and who == "cloud file" else 0.0
        if round(twice, unit.decimals) > 0:
            out.append(f"Polygons of the cloud file overlap each other: {pc.area_text(twice, unit)} {unit.text} are counted once.")
    return out


def _finish(stats, wst, ans, written, work, clean, times, notes, area_crs, summary_line, reused_from=None, roles=None,
            paths=None):
    roles = roles or {}
    say_roles(stats, pc.unit_of_record(ans))
    pc.warn_repairs("the polygons before saving", (wst or {}).get("repairs"))
    if stats.get("retries"):
        pc.fixed(f"{pc.plural(stats['retries'], 'cut')} failed on a difficult shape",
                 "repeated on a grid of 0.1 mm to 1 cm; the area check covers them")
    if stats.get("l1_overlap_groups"):
        pc.fixed(f"L1 polygons overlap each other in {pc.plural(stats['l1_overlap_groups'], 'place')}",
                 "the overlap is counted once" + (f" ({in_unit(stats['l1_overlap_acres'], pc.unit_of_record(ans))})"
                                                  if stats.get("l1_overlap_acres") is not None else ""))
    print_summary(stats, wst, ans, out=written, work=work, clean=clean, times=times, notes=notes,
                  total_s=pc.run_seconds(), area_crs=area_crs, summary_line=summary_line, reused_from=reused_from,
                  inputs=input_area_notes(stats, pc.unit_of_record(ans), roles, paths) if paths else ())
    for x in last_words(stats, wst, ans, roles.get("late", ()), roles.get("all_harvested"), bool(stats.get("cloud"))):
        warn(x)
    res = dict(stats)
    res.update(written=str(written), written_stats=wst,
               geometry_ok=pc.geometry_ok(wst["geom"]) if wst and wst.get("geom") else True,
               area_equal=area_check(stats, wst, ans)["equal"], rules_ok=rules_ok(wst, pc.unit_of_record(ans)))
    return res


def l1_clusters(l1_valid, pairs, tol):
    """Groups of overlapping L1 polygons and their unions (for the area of the union of L1)."""
    if not pairs:
        return {"members": [], "wkb": empty()}
    ids = sorted({x for p in pairs for x in p})
    parent = {x: x for x in ids}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in pairs:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra
    groups = {}
    for x in ids:
        groups.setdefault(find(x), []).append(x)
    _, _, wkb, fd = pyogrio.raw.read(str(l1_valid), columns=["lid"], where=f"lid IN ({','.join(map(str, ids))})")
    geo = dict(zip(np.asarray(fd[0]).tolist(), shapely.from_wkb(wkb)))
    members = list(groups.values())
    unions = [_union(np.array([geo[x] for x in g], dtype=object), tol) for g in members]
    return {"members": members, "wkb": pc.to_wkb(np.array(unions, dtype=object)), "geoms_wkb":
            [pc.to_wkb(np.array([geo[x] for x in g], dtype=object)) for g in members]}


def finish_classes(tasks, work, clusters_path, wcrs, area_crs, tol, workers, budget):
    """Collect the chunk results, dissolve the seam pieces, drop noise and save classified.bin."""
    st = {"pieces": 0, "touching": 0, "touching_acres": 0.0, "absorbed": 0, "absorbed_acres": 0.0,
          "l1_m2_sum": 0.0, "noise_overlay": 0, "noise_overlay_m2": 0.0, "final_on_l1": 0.0,
          "retries": 0}
    seam_w, seam_c, seam_l = [], [], []
    nbytes = 0
    for t in tasks:
        d = pc._load(t["path"])
        for k in ("pieces", "touching", "touching_acres", "absorbed", "absorbed_acres", "noise_overlay",
                  "noise_overlay_m2", "final_on_l1", "retries"):
            st[k] += d["stats"][k]
        st["l1_m2_sum"] += d["l1_m2"]
        if len(d["seam_wkb"]):
            seam_w.append(d["seam_wkb"])
            seam_c.append(d["seam_cls"])
            seam_l.append(d["seam_lid"])
            nbytes += sum(len(x) for x in d["seam_wkb"])
    if budget and nbytes * 8 > budget:
        raise UserError(f"the pieces on L1 seams need about {nbytes * 8 / 1024 ** 3:.1f} GB to dissolve, more than "
                        f"the memory budget; raise --max-memory-gb")
    cl = pc._load(clusters_path)
    l1_m2 = st["l1_m2_sum"]
    for g_wkb, u_wkb in zip(cl.get("geoms_wkb", []), cl["wkb"]):   # union of overlapping L1 = sum - overlaps
        members = float(area_m2(shapely.from_wkb(g_wkb), wcrs, area_crs).sum())
        l1_m2 += float(area_m2(np.array([shapely.from_wkb(u_wkb)], dtype=object), wcrs, area_crs).sum()) - members
    st["l1_union_acres"] = l1_m2 / ACRE_M2
    st["l1_overlap_acres"] = max(0.0, st["l1_m2_sum"] - l1_m2) / ACRE_M2
    st["l1_overlap_groups"] = len(cl["members"])
    sw = shapely.from_wkb(np.concatenate(seam_w)) if seam_w else empty()
    sc = np.concatenate(seam_c) if seam_c else np.zeros(0, dtype=np.int32)
    sl = np.concatenate(seam_l) if seam_l else np.zeros(0, dtype=np.int64)
    st["seam_in"] = int(len(sw))
    g81 = dissolve(sw[sc == REMAIN], sl[sc == REMAIN], tol, workers, "81", budget)
    g82, l82, st["trimmed_82_pieces"] = trim_harvested(g81, sw[sc == HARVEST], sl[sc == HARVEST], tol)
    g82 = dissolve(g82, l82, tol, workers, "82", budget)
    st["seam_out"] = int(len(g81) + len(g82))
    with ClassFile(work / "classified.bin") as out:
        for t in tasks:
            d = pc._load(t["path"])
            out.dump(d["fin_wkb"], d["fin_cls"], d["fin_m2"])
        out.add(g81, REMAIN, wcrs, area_crs)
        out.add(g82, HARVEST, wcrs, area_crs)
    st.update(n81=out.count[REMAIN], acres81=out.acres[REMAIN], n82=out.count[HARVEST], acres82=out.acres[HARVEST],
              noise=out.noise)
    return st


def write_output(classified, out, wcrs, classes, workers, batch=200_000, unit=None, area_crs=None):
    """Write the classes; the area field is in the unit (area_ac, area_ha, ...). Long edges are densified
    and the polygons are projected to EPSG:4326; polygons that the projection made invalid are rebuilt
    on the same ground (fix_projected). Every batch then passes the quality gate (pc.gate) in the form
    it is written; the saved file is read back and checked. The returned counts and areas are those of
    the saved features (exact areas and the sums of the rounded area column)."""
    out = Path(out)
    unit = pc.get_unit(unit)
    tmp = pc.temp_output(out)
    driver = pc.driver_of(out)
    layer = None if driver == "ESRI Shapefile" else out.stem
    st = {"count": 0, "first": True, **{c: [0, 0.0, 0.0, 0.0] for c in CLASS_NAMES}}
    repairs = {}
    to4326 = pyproj.CRS(wcrs) != pyproj.CRS(4326)
    buf = []

    def flush():
        if not buf:
            return
        w = np.concatenate([b[0] for b in buf])
        c = np.concatenate([b[1] for b in buf])
        a = np.concatenate([b[2] for b in buf])
        pc.write_vector(tmp, w, [c.astype("int32"), a], ["predicted", unit.field], driver, layer, not st["first"])
        st["first"] = False
        buf.clear()

    n = [0]

    def process(group):
        wkb = np.concatenate([x[0] for x in group])
        cls = np.concatenate([x[1] for x in group])
        m2 = np.concatenate([x[2] for x in group])
        with ThreadPoolExecutor(max(1, workers)) as ex:       # (one thread would read, project and write the shapes in turn)
            g = _vmap(ex, workers, shapely.from_wkb, wkb)
            if to4326:
                src = _vmap(ex, workers, lambda x: densify(x, wcrs), g)
                g4 = _vmap(ex, workers, lambda x: pc.project_geoms(x, wcrs, 4326, 1), src)
        if to4326:
            g, cls, m2 = fix_projected(g4, src, cls, m2, wcrs, area_crs or wcrs, workers, repairs, orig=g)
            with ThreadPoolExecutor(max(1, workers)) as ex:
                wkb = _vmap(ex, workers, pc.to_wkb, g)
        g2, rows, changed = pc.gate(g, cls, repairs)       # the features exactly as they are written
        if changed.any() or len(g2) != len(g):
            wkb, cls, m2 = wkb[rows], cls[rows], m2[rows].copy()
            if changed.any():
                wkb[changed] = pc.to_wkb(g2[changed])
                m2[changed] = area_m2(g2[changed], pyproj.CRS(4326), area_crs or wcrs)
            ok = m2 >= NOISE_M2
            if not ok.all():
                repairs["collapsed"] = repairs.get("collapsed", 0) + int((~ok).sum())
            wkb, cls, m2 = wkb[ok], cls[ok], m2[ok]
        a_ac = np.round(m2 / ACRE_M2, 3)
        a = a_ac if unit.key == "acres" else np.round(m2 / unit.m2, unit.decimals)
        for c in CLASS_NAMES:
            st[c][0] += int((cls == c).sum())
            st[c][1] += float(a_ac[cls == c].sum())
            st[c][2] += float(a[cls == c].sum())
            st[c][3] += float(m2[cls == c].sum()) / ACRE_M2
        buf.append((wkb, cls, a))
        n[0] += len(wkb)
        st["count"] += len(wkb)
        if n[0] >= batch:
            flush()
            n[0] = 0

    # the saved chunks are small: they are taken in groups (one projection, repair and gate per group)
    group, n_group, b_group = [], 0, 0
    for d in pc._iter_chunks(classified):
        m = np.isin(d["cls"], classes)
        if not m.any():
            continue
        group.append((d["wkb"][m], d["cls"][m], d["m2"][m]))
        n_group += int(m.sum())
        b_group += sum(map(len, group[-1][0]))
        if n_group >= 100_000 or b_group >= pc.FINAL_GROUP_BYTES:
            process(group)
            group, n_group, b_group = [], 0, 0
    if group:
        process(group)
    flush()
    if st["first"]:
        pc.write_vector(tmp, empty(), [np.zeros(0, dtype="int32"), np.zeros(0)], ["predicted", unit.field], driver,
                        layer, False)
    pc.finish_vector(tmp, driver)
    n_read = pc.feature_count(tmp)
    if n_read != st["count"]:
        raise RuntimeError(f"output check failed: wrote {st['count']} polygons but the file has {n_read}")
    geom, more = pc.finish_checked(tmp, driver, layer, area_crs or wcrs, unit, repairs)       # the saved file, read back
    for c, d in more.items():
        st["count"] += d[0]
        st[c] = [x + y for x, y in zip(st[c], d)]
    written, note = pc.install_output(tmp, out)
    res = {"count": st["count"], "unit": unit.key, "repairs": repairs, "geom": geom}
    for c in CLASS_NAMES:
        res.update({f"n{c}": st[c][0], f"acres{c}": st[c][1], f"col{c}": st[c][2], f"saved{c}": st[c][3]})
    return res, written, note


# ---------------------------------------------------------------- repair of a saved layer (after the run, and --check)
MEND_ROUNDS = 2
CHECK_CORNERS = 150_000             # corners of the layer looked at in one piece of work of --check
CHECK_BYTES = 2.5                   # memory --check needs per byte of its input files (measured)
PLACES = 5                          # how many places are named when something is left


class Layer:
    """A saved layer while it is repaired: polygons in the working CRS, class, and the row of the file they come from
    (-1 = new or changed). Rows that are not touched are written again with the same bytes. src = the row whose other
    fields a polygon keeps, also when it was changed (-1 = land that had no polygon)."""

    def __init__(self, g4, cls, row, wcrs, workers, src=None):
        self.wcrs = wcrs
        same = pyproj.CRS(wcrs) == pyproj.CRS(4326)
        g = g4.copy() if same else pc.project_geoms(g4, 4326, wcrs, workers)
        self.g, self.cls, self.row = pc.repair(g, workers), np.asarray(cls, dtype=np.int64), np.asarray(row, dtype=np.int64)
        self.src = self.row if src is None else np.asarray(src, dtype=np.int64)
        self.look = np.ones(len(self.g), dtype=bool)         # False: known to be right, only there as a neighbour

    def swap(self, rows, pieces):
        """Rows out; pieces = [(polygons, class, row whose fields they keep)] in."""
        stay = np.ones(len(self.g), dtype=bool)
        stay[rows] = False
        new = [(pc.polys_only(np.asarray(p, dtype=object)), c, k) for p, c, k in pieces if len(p)]
        self.look = np.concatenate([self.look[stay], np.ones(sum(len(p) for p, _, _ in new), dtype=bool)])
        self.g = np.concatenate([self.g[stay]] + [p for p, _, _ in new])
        self.cls = np.concatenate([self.cls[stay]] + [np.full(len(p), c, dtype=np.int64) for p, c, _ in new])
        self.row = np.concatenate([self.row[stay]] + [np.full(len(p), -1, dtype=np.int64) for p, _, _ in new])
        self.src = np.concatenate([self.src[stay]] + [np.full(len(p), k, dtype=np.int64) for p, _, k in new])


def l1_once(l1, tol):
    """L1 with every place in one polygon only: polygons that overlap are joined."""
    pairs = np.array(list(pc._real_overlaps(l1, NOISE_M2 if tol != TOL_DEG else pc.min_area_deg(l1))), dtype=np.int64).reshape(-1, 2) if len(l1) > 1 \
        else np.zeros((0, 2), np.int64)
    if len(pairs) == 0:
        return l1
    ix = np.unique(pairs)
    return np.concatenate([np.delete(l1, ix), pc.polys_only(np.array([_union(l1[ix], tol)], dtype=object))])


def _near_unions(g, others, tol, ex, workers):
    """For each polygon of g the union of what `others` has on it (rows without any are left out): (rows, unions)."""
    a, b = tree_pairs(STRtree(others), g, ex, workers, "intersects") if len(others) and len(g) else (np.zeros(0, int),) * 2
    if len(a) == 0:
        return np.zeros(0, int), empty()
    order = np.argsort(a, kind="stable")
    a, b = a[order], b[order]
    parts = _vmap(ex, workers, lambda x, y: _cut(shapely.intersection, x, y, tol), others[b], g[a])
    rows, at = np.unique(a, return_index=True)
    out = np.empty(len(rows), dtype=object)
    out[:] = list(ex.map(lambda p: _union(pc.polys_only(p), tol), np.split(parts, at[1:])))
    ok = np.array([u is not None and not shapely.is_empty(u) for u in out], dtype=bool)
    return rows[ok], out[ok]


def _really_left(g, others, tol, ex, workers):
    """For each polygon of g its area that no polygon of `others` covers, measured without an intersection: area of the
    union of all of them - area of the union of the others, and the same on a grid of 1 mm; the smaller one (units of the
    coordinate system)."""
    a, b = STRtree(others).query(g, predicate="intersects") if len(others) else (np.zeros(0, int),) * 2

    def one(k):
        near, out = others[b[a == k]], np.inf
        for grid in (None, tol):
            try:
                x = np.concatenate([near, g[[k]]])
                x = x if grid is None else shapely.set_precision(x, grid)
                out = min(out, shapely.area(shapely.union_all(x, grid_size=grid)) - shapely.area(shapely.union_all(x[:-1], grid_size=grid)))
            except shapely.errors.GEOSException:                   # (the other way decides)
                pass
        return max(0.0, out)
    return np.array(list(ex.map(one, range(len(g)))), dtype=float)


def _minus(g, others, tol, wcrs, area_crs, ex, workers):
    """Real parts of g that `others` does not cover, and the row of g each comes from. What is left of a polygon counts only
    when a second way of measuring finds it too (_really_left)."""
    rows, u = _near_unions(g, others, tol, ex, workers)
    left = g.copy()
    # covered to the noise size by area: nothing real can be left, the slow difference (thousands of hairlines) is saved
    full = area_m2(g[rows], wcrs, area_crs) - area_m2(u, wcrs, area_crs) < NOISE_M2 if len(rows) else np.zeros(0, bool)
    left[rows[full]] = shapely.Polygon()
    rows, u = rows[~full], u[~full]
    if len(rows):
        left[rows] = _vmap(ex, workers, lambda x, y: _cut(shapely.difference, x, y, tol), g[rows], u)
    parts, ix = _parts(left)
    real = _real_parts(parts, 2 * tol, wcrs, area_crs)
    parts, ix = parts[real], ix[real]
    if len(ix) and len(others):
        at, per = np.unique(ix, return_inverse=True)
        sure = _really_left(g[at], others, tol, ex, workers) >= NOISE_M2 / 2 * (tol / TOL_M) ** 2
        parts, ix = parts[sure[per]], ix[sure[per]]
    return parts, ix


def mend(lay, l1, prev, cloud, source, tol, area_crs, workers, change=True, l1_look=None):
    """Find what is wrong in a layer (class Layer) and, with change, put it right: land outside L1 is cut, land that
    was harvested before is 82, land under the cloud is 232, land of L1 that is missing gets its class from the
    previous report, the cloud or `source` = (polygons, classes) of the run. l1 = l1_once(...). Polygons that overlap
    were cut before (pc.gate). Returns (found, left): found = {kind: [places, acres]}, left = [(acres, kind, lon,
    lat)] of everything found (change=False) or of the land no class is known for. Only the polygons lay.look and the
    polygons of L1 l1_look (None = all) are looked at: see repair_layer."""
    wcrs, found, left = lay.wcrs, {}, []

    def say(kind, parts, keep=False):
        if len(parts) == 0:
            return
        ac = area_m2(parts, wcrs, area_crs) / ACRE_M2
        f = found.setdefault(kind, [0, 0.0])
        f[0], f[1] = f[0] + len(parts), f[1] + float(ac.sum())
        if keep or not change:
            pts = pc.project_geoms(shapely.point_on_surface(parts), wcrs, 4326, 1)
            left.extend((float(a), kind, float(shapely.get_x(p)), float(shapely.get_y(p))) for a, p in zip(ac, pts))

    with ThreadPoolExecutor(max(1, workers)) as ex:
        def by_mask(polys, masks_of):
            """Polygons cut by a mask each: [(row, rest, part inside the mask)] of those that change."""
            rows, U = masks_of(polys)
            res = split_by_previous(polys[rows], U, tol, wcrs, area_crs, ex, workers)[0] if len(rows) else []
            out = []
            for r, x in zip(rows, res):
                if x is not None:
                    real = _real_parts(x[1], 2 * tol, wcrs, area_crs)
                    if real.any():
                        out.append((r, x[0], x[1]))
            return out

        def prev_mask(polys):
            return _near_unions(polys, prev, tol, ex, workers)

        def cloud_mask(polys):
            a, b = tree_pairs(STRtree(cloud), polys, ex, workers, "intersects")
            ptree = STRtree(prev) if prev is not None and len(prev) else None
            rows = np.unique(a)
            m = list(ex.map(lambda r: _cloud_mask(polys[r], cloud[b[a == r]], prev[ptree.query(
                polys[r], predicate="intersects")] if ptree is not None else empty(), tol)[0], rows))
            ok = np.array([x is not None for x in m], dtype=bool)
            U = np.empty(int(ok.sum()), dtype=object)
            U[:] = [x for x in m if x is not None]
            return rows[ok], U

        # 1. outside L1 (a polygon inside one polygon of L1 needs no look)
        inside = np.zeros(len(lay.g), dtype=bool)
        if len(lay.g):
            inside[tree_pairs(STRtree(l1), lay.g, ex, workers, "covered_by")[0]] = True
        look = np.flatnonzero(~inside & lay.look)
        parts, ix = _minus(lay.g[look], l1, tol, wcrs, area_crs, ex, workers)
        say("outside", parts)
        if change and len(parts):
            rows, U = np.unique(ix), []
            for r in rows:
                U.append(_overlay(shapely.difference, lay.g[look[r]], _union(parts[ix == r], tol), tol))
            lay.swap(look[rows], [([u], lay.cls[look[r]], lay.src[look[r]]) for u, r in zip(U, rows)])
        # 2. harvested before, 3. under the cloud
        for kind, code, mask in (("prev", HARVEST, prev_mask if prev is not None and len(prev) else None),
                                 ("cloud", CLOUD, cloud_mask if cloud is not None and len(cloud) else None)):
            if mask is None:
                continue
            look = np.flatnonzero((lay.cls != code) & lay.look)
            cut = by_mask(lay.g[look], mask)
            if cut:
                say(kind, np.concatenate([x[2] for x in cut]))
                if change:
                    lay.swap(look[[x[0] for x in cut]], [(x[1], lay.cls[look[x[0]]], lay.src[look[x[0]]])
                                                                  for x in cut]
                             + [(x[2], code, lay.src[look[x[0]]]) for x in cut])
        # 4. land of L1 without a polygon
        gaps = _minus(l1 if l1_look is None else l1[l1_look], lay.g, tol, wcrs, area_crs, ex, workers)[0]
        say("gap", gaps)
        fill = []
        for code, mask in ((HARVEST, prev_mask if prev is not None and len(prev) else None),
                           (CLOUD, cloud_mask if cloud is not None and len(cloud) else None)):
            if mask is None or len(gaps) == 0:
                continue
            cut = by_mask(gaps, mask)
            if cut:
                fill.append((np.concatenate([x[2] for x in cut]), code))
                gaps = np.concatenate([np.delete(gaps, [x[0] for x in cut])] + [x[1] for x in cut])
        if source is not None and len(gaps):
            for code in np.unique(source[1]):
                rows, u = _near_unions(gaps, source[0][source[1] == code], tol, ex, workers)
                if len(rows):
                    fill.append((_parts(u)[0], int(code)))
            gaps = _minus(gaps, source[0], tol, wcrs, area_crs, ex, workers)[0]
        if change:
            if fill:
                lay.swap([], [([_union(p, tol)], c, -1) for p, c in fill])
            say("unknown", gaps, keep=True)
    return found, sorted(left, reverse=True)


class Fixed:
    """What repair_layer returns: lay = the whole layer (its unchanged rows without their polygon: they are written from
    the bytes of the file), m2 = area per row of the file, found and left of mend, double = acres that were covered twice,
    twice = [(two classes, class it got, acres, polygons)] of the land with two classes, painted = land of 232 outside the
    cloud, cut = True when polygons were cut or cleaned before."""


def _chunks_of(bounds, weight, cap):
    """Rows in spatially compact groups of about `cap` corners (weight = corners per row)."""
    if len(bounds) == 0:
        return []
    order = hilbert_order((bounds[:, 0] + bounds[:, 2]) / 2, (bounds[:, 1] + bounds[:, 3]) / 2)
    at = np.cumsum(weight[order]) // max(1, cap)
    return np.split(order, np.flatnonzero(np.diff(at)) + 1)


def repair_layer(wkb, codes, use, l1, prev, cloud, source, wcrs, area_crs, tol, workers, rep, budget=None, change=True,
                 facts=None):
    """Repair of a finished layer (wkb in EPSG:4326, class codes, use = rows that count): overlaps are cut (pc.gate), then
    mend. The layer is first looked at in small groups of neighbours, in parallel threads: areas of the shapes and of the
    land they share with L1, the previous report and the cloud show which polygons are right; only the others and their
    neighbours go through the exact repair. So the memory needed is the bytes of the file and the other layers, not
    several copies of all the shapes. Returns Fixed."""
    n, out = len(wkb), Fixed()
    facts = facts or row_facts(wkb, use, area_crs, workers)
    cap = CHECK_CORNERS
    if budget:
        free = max(budget - (pc.process_rss() or 0), 64 * 1024 ** 2)
        workers = max(1, min(workers, int(free // (cap * BYTES_PER_VERTEX * 4))))       # (a group and its neighbours)
    m2, noise = facts["m2"], NOISE_M2 / 2 * (tol / TOL_M) ** 2                          # (units of the working system)
    plain = np.zeros(n, dtype=bool)
    plain[use] = facts["plain"][use]
    groups = _chunks_of(facts["bounds"][use], facts["corners"][use], cap)
    groups = [use[k] for k in groups]
    with ThreadPoolExecutor(max(1, workers)) as ex:
        # 1. polygons that overlap each other: cut, like in the gate of every output
        b = facts["bounds"]
        boxes = STRtree(shapely.box(b[use, 0], b[use, 1], b[use, 2], b[use, 3])) if len(use) else None
        lim = pc.NOISE_M2 / (111_320.0 ** 2 * max(np.cos(np.radians(np.nanmean(b[use][:, [1, 3]]))), 0.01)) if len(use) else 0.0

        def overlaps(rows):
            k, j = boxes.query(shapely.box(b[rows, 0], b[rows, 1], b[rows, 2], b[rows, 3]))
            i, j = rows[k], use[j]
            i, j = i[i < j], j[i < j]
            if len(i) == 0:
                return np.zeros((0, 2), dtype=np.int64)
            need = np.unique(np.concatenate([i, j]))
            g, at = pc.clean_polygons(shapely.from_wkb(wkb[need]), 1, {}) if not plain[need].all() \
                else (shapely.from_wkb(wkb[need]), np.arange(len(need)))
            if len(at) != len(need) or (at != np.arange(len(need))).any():               # (several parts: one shape again)
                one = np.full(len(need), shapely.Polygon(), dtype=object)
                for r in np.unique(at):
                    one[r] = g[at == r][0] if (at == r).sum() == 1 else shapely.multipolygons(g[at == r])
                g = one
            x, y = g[np.searchsorted(need, i)], g[np.searchsorted(need, j)]
            try:
                hit = np.flatnonzero(pc.relate(x, y, "2********"))
                hit = hit[shapely.area(shapely.intersection(x[hit], y[hit])) > lim]
            except shapely.errors.GEOSException:                                        # (the gate decides)
                hit = np.flatnonzero(shapely.intersects(x, y))
            return np.stack([i[hit], j[hit]], 1)
        pairs = np.concatenate([np.zeros((0, 2), dtype=np.int64)] + list(ex.map(overlaps, groups)))
        sub = np.unique(np.concatenate([pairs.ravel(), use[~plain[use]]])).astype(np.int64)
        g4, rows, changed = pc.gate(shapely.from_wkb(wkb[sub]), codes[sub], rep)
        single = np.bincount(rows, minlength=len(sub))[rows] == 1
        kept = np.zeros(n, dtype=bool)                                                  # rows that stay with their bytes
        kept[use] = True
        kept[sub] = False
        same = ~changed & single
        kept[sub[rows[same]]] = True
        g4, rows = g4[~same], sub[rows[~same]]
        out.cut = bool(len(g4) or kept.sum() != len(use))
        before = pc.clean_polygons(shapely.from_wkb(wkb[sub[~kept[sub]]]), workers, {})[0] if len(sub) else empty()
        out.double = float(area_m2(before, 4326, area_crs).sum() - area_m2(g4, 4326, area_crs).sum()) / ACRE_M2
        two = pairs[codes[pairs[:, 0]] != codes[pairs[:, 1]]]
        clouds = pc.polys_only(np.array([_union(cloud, tol)], dtype=object)) if cloud is not None and len(cloud) else empty()
        out.twice = _twice(wkb, codes, two, prev, clouds, wcrs, area_crs, tol, ex, workers) if change and len(two) else []

        # 2. which polygons are right: the land shared with L1, the previous report and the cloud, by area
        trees = [(g, STRtree(g)) if g is not None and len(g) else None for g in (l1, prev, clouds)]
        size = shapely.area(l1)

        def shared(g, which, rows):
            """Area each polygon g[rows] shares with a layer, and the pairs (row of g, row of the layer, area)."""
            total = np.zeros(len(g))
            if trees[which] is None or len(rows) == 0:
                return total, (rows[:0], rows[:0], np.zeros(0))
            i, j, land = shared_land(g[rows], *trees[which], tol)
            whole = np.equal(land, None)
            a = np.zeros(len(i))
            a[whole], a[~whole] = shapely.area(g[rows][i[whole]]), shapely.area(land[~whole])
            np.add.at(total, rows[i], a)
            return total, (rows[i], j, a)

        def look(k):
            """(polygons to look at, 232 beside the cloud, pairs with L1) of a group; k = rows, or None: the cut ones."""
            g = pc.repair(pc.project_geoms(g4 if k is None else shapely.from_wkb(wkb[k]), 4326, wcrs, 1))
            c, a = codes[rows if k is None else k], shapely.area(g)
            on, pairs = shared(g, 0, np.arange(len(g)))
            was, _ = shared(g, 1, np.flatnonzero(c != HARVEST))
            under, _ = shared(g, 2, np.arange(len(g)))
            wrong = (a - on >= noise) | ((c != HARVEST) & (was >= noise)) | ((c != CLOUD) & (under >= noise))
            return wrong, (c == CLOUD) & (a - under >= noise) & (trees[2] is not None), pairs
        groups = [k[kept[k]] for k in groups]
        groups = [k for k in groups if len(k)] + ([None] if len(g4) else [])
        wrong, beside, cover = np.zeros(n, dtype=bool), np.zeros(n, dtype=bool), np.zeros(len(l1))
        near_i, near_j = [], []
        for k, (w, p, (i, j, a)) in zip(groups, ex.map(look, groups)):
            np.add.at(cover, j, a)
            if k is not None:
                wrong[k], beside[k] = w, p
                near_i.append(k[i[a > 0]])
                near_j.append(j[a > 0])
        gap = size - cover >= noise
        near_i, near_j = np.concatenate([use[:0]] + near_i), np.concatenate([use[:0]] + near_j)

    # 3. the exact repair of the others; their neighbours are only there to be measured against
    ix = np.flatnonzero(kept & (wrong | beside | np.isin(np.arange(n), near_i[gap[near_j]])))
    lay = Layer(np.concatenate([shapely.from_wkb(wkb[ix]) if len(ix) else empty(), g4]), np.concatenate([codes[ix], codes[rows]]),
                np.concatenate([ix, np.full(len(g4), -1)]), wcrs, workers, src=np.concatenate([ix, rows]))
    lay.look = np.concatenate([wrong[ix] | beside[ix], np.ones(len(g4), dtype=bool)])
    out.found, out.left = mend(lay, l1, prev, cloud, source, tol, area_crs, workers, change, l1_look=np.flatnonzero(gap))
    painted = lay.g[(lay.cls == CLOUD) & lay.look]
    if len(painted) and len(clouds):
        with ThreadPoolExecutor(max(1, workers)) as ex:
            painted = _outside(painted, cloud, tol, wcrs, area_crs, ex, workers)
        painted = painted[_real_parts(painted, 2 * tol, wcrs, area_crs)] if len(painted) else painted
    out.painted = painted if len(clouds) else empty()

    # 4. the whole layer again: rows as they are (in the order of the file), then the new polygons
    kept[ix] = False
    old = np.concatenate([np.flatnonzero(kept), lay.row[lay.row >= 0]])
    old, new = np.sort(old), lay.row < 0
    whole = Layer.__new__(Layer)
    whole.wcrs, whole.g = wcrs, np.concatenate([np.full(len(old), None, dtype=object), lay.g[new]])
    whole.cls = np.concatenate([codes[old], lay.cls[new]])
    whole.row = np.concatenate([old, np.full(int(new.sum()), -1, dtype=np.int64)])
    whole.src = np.concatenate([old, lay.src[new]])
    out.lay, out.m2, out.area = whole, m2, np.concatenate([m2[old], area_m2(lay.g[new], wcrs, area_crs)])
    return out


def row_facts(wkb, use, area_crs, workers):
    """Per row of a layer (EPSG:4326): bounds, corners, area in m2, and plain = a valid single 2D polygon without repeated
    corners, which every output is; ellipsoid = m2 of all of them on the ellipsoid (None: not known). Read in slices, so the
    shapes are never all in memory."""
    n, on_ellipsoid = len(wkb), []
    out = {"bounds": np.full((n, 4), np.nan), "corners": np.zeros(n, dtype=np.int64), "m2": np.zeros(n),
           "plain": np.zeros(n, dtype=bool)}

    def one(k):
        g = shapely.from_wkb(wkb[k])
        ok = (shapely.get_type_id(g) == 3) & ~shapely.has_z(g) & shapely.is_valid(g)
        out["corners"][k] = shapely.get_num_coordinates(g)
        ok &= shapely.get_num_coordinates(shapely.remove_repeated_points(g, 0.0)) == out["corners"][k]
        for i in np.flatnonzero(~ok):
            p = pc.clean_polygons(g[[i]], 1, {})[0]
            g[i] = shapely.multipolygons(p) if len(p) else shapely.Polygon()
        proj = g if pyproj.CRS(area_crs) == pyproj.CRS(4326) else pc.project_geoms(g, 4326, area_crs, 1)
        out["bounds"][k], out["m2"][k], out["plain"][k] = shapely.bounds(g), shapely.area(proj), ok & (out["corners"][k] > 0)
        on_ellipsoid.append(pc.ellipsoid_m2(proj, out["m2"][k], area_crs))
    if len(use):
        with ThreadPoolExecutor(max(1, workers)) as ex:
            list(ex.map(one, np.array_split(use, max(1, len(use) // 500))))
    out["ellipsoid"] = None if None in on_ellipsoid else sum(on_ellipsoid)
    empty_box = ~np.isfinite(out["bounds"]).all(axis=1)
    out["bounds"][empty_box] = 0.0
    return out


def _twice(wkb, codes, pairs, prev, clouds, wcrs, area_crs, tol, ex, workers):
    """Land that lies in two polygons of different classes, and the class it gets by the order of the method: harvested in
    the previous report = 82, then the cloud = 232, then the remaining cane (81) before the harvested land.
    [((class, class), class it got, acres, polygons)]."""
    need = np.unique(pairs)
    g, at = pc.clean_polygons(shapely.from_wkb(wkb[need]), workers, {})
    g = pc.repair(pc.project_geoms(g, 4326, wcrs, workers), workers)
    out, done = [], empty()
    kinds = np.sort(codes[pairs], axis=1)
    for lo, hi in sorted({tuple(k) for k in kinds.tolist()}):
        land = [empty()]
        for a, b in pairs[(kinds == (lo, hi)).all(axis=1)]:
            x, y = g[at == np.searchsorted(need, a)], g[at == np.searchsorted(need, b)]
            i, j = (k.ravel() for k in np.meshgrid(np.arange(len(x)), np.arange(len(y))))
            land.append(_parts(_cut(shapely.intersection, x[i], y[j], tol))[0])
        land = np.concatenate(land)
        land = _parts(np.array([_union(land, tol)], dtype=object))[0] if len(land) else land
        land = _outside(land, done, tol, wcrs, area_crs, ex, workers)
        done = np.concatenate([done, land])
        given = [(new, layer) for new, layer in ((HARVEST, prev), (CLOUD, clouds)) if layer is not None and len(layer)]
        for new, layer in given + [(lo, None)]:                 # (None: all the rest)
            if layer is not None:
                got = _outside(land, layer, tol, wcrs, area_crs, ex, workers, shapely.intersection)
                land = _outside(land, layer, tol, wcrs, area_crs, ex, workers)
            else:
                got = land
            got = got[_real_parts(got, tol, wcrs, area_crs)] if len(got) else got
            if len(got):
                out.append(((int(lo), int(hi)), int(new), float(area_m2(got, wcrs, area_crs).sum()) / ACRE_M2, got))
    return out


def say_twice(fix, unit, wcrs, area_crs, prev, cloud):
    """The FIXED line about land that was covered twice, with the class it got, and a WARNING where that is not certain."""
    a = lambda v: f"{pc.area_text(pc.from_acres(v, unit), unit)} {unit.text}"          # noqa: E731
    if fix.double <= NOISE_M2 / ACRE_M2:
        return
    why = {HARVEST: "harvested in the previous report", CLOUD: "under the cloud"}
    by = [f"{a(ac)} drawn as {two[0]} and {two[1]} -> {new}" + (f" ({why[new]})" if new != two[0] else "")
          for two, new, ac, _ in fix.twice]
    pc.fixed(f"{a(fix.double)} are covered twice by polygons that overlap", "cut, each place is counted once"
             + (f": {'; '.join(by)}" if by else ""))
    for two, new, ac, g in fix.twice:
        text = None
        if new == two[0] and two == (REMAIN, HARVEST):
            text = ("the previous report does not have it as harvested" if prev is not None else "no previous report was given",
                    "If it was harvested, cut it out of the 81 polygon and check again")
        elif new == two[0] and two[1] == CLOUD and cloud is None:
            text = "no cloud file was given (--cloud)", "If it lies under the cloud, give the cloud file and check again"
        if text and round(pc.from_acres(ac, unit), unit.decimals):
            pc.warn(f"{a(ac)} drawn as {CLASS_NAMES[two[1]].lower()} ({two[1]}) and as {CLASS_NAMES[new].lower()} ({new}) at the "
                    f"same time count as {CLASS_NAMES[new].lower()} ({new}): {text[0]}. {text[1]}. The biggest: "
                    f"{places_text(places(g, area_m2(g, wcrs, area_crs) / ACRE_M2, wcrs, 3), unit)}")


def after_twice(found, twice):
    """`found` of mend without the land the line about overlaps has named already."""
    out = {k: list(v) for k, v in found.items()}
    for kind, code in (("prev", HARVEST), ("cloud", CLOUD)):
        named = [t for t in twice if t[1] == code and t[0][0] != code]
        if kind in out and named:
            out[kind] = [max(1, out[kind][0] - sum(len(t[3]) for t in named)), out[kind][1] - sum(t[2] for t in named)]
            if out[kind][1] < 0.0005:
                del out[kind]
    return out


KINDS = {"outside": "outside L1", "prev": "harvested before, not 82", "cloud": "under the cloud, not 232",
         "gap": "no polygon", "unknown": "no polygon, class not known"}


def say_mended(found, unit, by_run=True):
    """FIXED lines of mend; by_run = the missing land got the class this run had computed."""
    a = lambda v: f"{pc.area_text(pc.from_acres(v, unit), unit)} {unit.text}"          # noqa: E731
    p = lambda n: pc.plural(n, "place")          # noqa: E731
    known = [found["gap"][i] - found.get("unknown", [0, 0.0])[i] for i in (0, 1)] if "gap" in found else [0, 0.0]
    if "outside" in found:
        pc.fixed(f"{a(found['outside'][1])} of the saved layer lay outside L1 in {p(found['outside'][0])}", "cut")
    if "prev" in found:
        pc.fixed(f"{a(found['prev'][1])} harvested before had another class in {p(found['prev'][0])}", "82 again")
    if "cloud" in found:
        pc.fixed(f"{a(found['cloud'][1])} under the cloud had another class in {p(found['cloud'][0])}", "232")
    if known[1] > 0 and ("unknown" not in found or known[1] > NOISE_M2 / ACRE_M2):
        pc.fixed(f"{a(known[1])} of L1 had no polygon in the saved layer",
                 "filled with the class this run computed" if by_run else
                 "put back: 82 from the previous report, 232 under the cloud")


def say_places(left, unit, what):
    """One WARNING with the biggest places that are left (area, kind, longitude and latitude)."""
    if left:
        t = "; ".join(f"{pc.area_text(pc.from_acres(a, unit), unit)} {unit.text} at {x:.5f}, {y:.5f} ({KINDS[k]})"
                      for a, k, x, y in left[:PLACES])
        pc.warn(f"{what} in {pc.plural(len(left), 'place')}. {'The biggest: ' if len(left) > 1 else ''}{t} (longitude, "
                f"latitude)")


def saved_numbers(path, unit, area_crs, workers=1):
    """What a saved file holds, measured in it: the numbers write_output gives (per class: polygons, sum of the
    acres with 3 decimals, sum of the area column, exact acres)."""
    wkb, cls, col = read_saved(path, unit)
    with ThreadPoolExecutor(max(1, workers)) as ex:
        m2 = np.concatenate([np.zeros(0)] + list(ex.map(lambda w: area_m2(shapely.from_wkb(w), 4326, area_crs),
                                                        [w for w in np.array_split(wkb, max(1, len(wkb) // 1000)) if len(w)])))
    out = {"count": len(wkb)}
    for c in CLASS_NAMES:
        m = cls == c
        out.update({f"n{c}": int(m.sum()), f"acres{c}": float(np.round(m2[m] / ACRE_M2, 3).sum()),
                    f"col{c}": float(col[m].sum()), f"saved{c}": float(m2[m].sum()) / ACRE_M2})
    return out


def _taken(col, rows):
    """(values, rows without a value) of a column for the rows of a layer; -1 = no row, so no value."""
    col, none = np.asarray(col), rows < 0
    if len(col) == 0:
        return np.full(len(rows), None, dtype=object), np.ones(len(rows), dtype=bool)
    v = col[np.where(none, 0, rows)]
    if col.dtype.kind == "O":
        v[none] = None
        return v, np.array([x is None for x in v.tolist()], dtype=bool)
    return v, none | (np.isnat(v) if col.dtype.kind == "M" else np.isnan(v) if col.dtype.kind == "f" else False)


def write_layer(lay, wkb, col, out, area_crs, unit, workers, repairs, fields=None, known=None):
    """Write a repaired layer: rows that were not touched with their bytes and area as they are (wkb, col = None: the
    area is known = m2 per row of the file), the others projected as in write_output. fields = [(name, 'class', unit of an area column or the
    values of the file)] when the layer has more fields than ours: a changed polygon keeps the values of its row, new
    land has none. Checked like every output. Returns (geometry check, path written, note)."""
    out = Path(out)
    tmp, driver = pc.temp_output(out), pc.driver_of(out)
    layer = None if driver == "ESRI Shapefile" else out.stem
    old = lay.row >= 0
    g, m2 = lay.g[~old], area_m2(lay.g[~old], lay.wcrs, area_crs)
    ok = m2 >= NOISE_M2
    g, at, m2 = g[ok], np.flatnonzero(~old)[ok], m2[ok]            # at = the polygon of `lay` behind each new one
    if len(g) and pyproj.CRS(lay.wcrs) != pyproj.CRS(4326):
        src = densify(g, lay.wcrs)
        g, at, m2 = fix_projected(pc.project_geoms(src, lay.wcrs, 4326, workers), src, at, m2, lay.wcrs, area_crs,
                                  workers, repairs, orig=g)
    if len(g):
        g, rows, changed = pc.gate(g, lay.cls[at], repairs)
        at, m2 = at[rows], np.where(changed, area_m2(g, pyproj.CRS(4326), area_crs), m2[rows])
    keep = lay.row[old]
    kept = wkb[keep]
    m2_old = known[keep] if col is None else None
    order, names, values, masks = np.concatenate([np.flatnonzero(old), at]), [], [], []
    for name, what in fields or [("predicted", "class"), (unit.field, unit)]:
        none = None
        if isinstance(what, str):
            v = lay.cls[order].astype("int32")
        elif isinstance(what, pc.Unit):
            v = np.concatenate([col[keep] if m2_old is None else pc.area_column(m2_old, what), pc.area_column(m2, what)])
        else:
            v, none = _taken(what, lay.src[order])
        names.append(name)
        values.append(v)
        masks.append(none)
    pc.write_vector(tmp, np.concatenate([kept, pc.to_wkb(g)]) if len(g) else kept, values, names, driver, layer, False,
                    masks if fields else None)
    pc.finish_vector(tmp, driver)
    geom, _ = pc.finish_checked(tmp, driver, layer, area_crs, unit, repairs)
    return (geom, *pc.install_output(tmp, out))


def read_saved(path, unit):
    """(wkb, classes, area column) of a layer this tool wrote."""
    meta, _, wkb, data = pyogrio.raw.read(str(path))
    d = dict(zip([str(n) for n in meta["fields"]], data))
    return wkb, np.asarray(d["predicted"]).astype(np.int64), np.asarray(d[unit.field], dtype=float)


def mend_saved(path, read_l1, source, prev, cloud, stats, wst, ans, wcrs, area_crs, tol, workers, drawn=None, budget=None):
    """A saved file whose classes do not add up to L1, or that breaks a rule, is repaired and measured
    again, at most MEND_ROUNDS times. Returns the new written-file numbers, or None when nothing was found to repair
    (then the numbers of the run stay as they are). read_l1() = the L1 polygons of the run (whole_l1), prev and cloud =
    the land of all previous reports and all clouds of the run, drawn = the clouds for the rule check."""
    unit, done = pc.unit_of_record(ans), None
    l1 = l1_once(read_l1(), tol)
    parts = [(shapely.from_wkb(d["wkb"]), d["cls"]) for d in pc._iter_chunks(source)]
    src = (np.concatenate([p[0] for p in parts]), np.concatenate([p[1] for p in parts])) if parts else None
    for turn in range(MEND_ROUNDS + 1):
        wkb, cls, col = read_saved(path, unit)
        rep = dict((done or wst).get("repairs") or {})
        fix = repair_layer(wkb, cls, np.arange(len(wkb)), l1, prev, cloud, src, wcrs, area_crs, tol, workers, rep, budget,
                           change=turn < MEND_ROUNDS)
        lay, found, left = fix.lay, fix.found, fix.left
        if turn == MEND_ROUNDS:
            say_places(left, unit, "the saved file is still not right")
            break
        if not found and not fix.cut:
            break
        if fix.cut:
            pc.fixed(f"{pc.area_text(pc.from_acres(fix.double, unit), unit)} {unit.text} were counted twice in the saved file",
                     "cut")
        say_mended(found, unit)
        geom, path, _ = write_layer(lay, wkb, col, path, area_crs, unit, workers, rep)
        done = dict(wst, **saved_numbers(path, unit, area_crs, workers), repairs=rep, geom=geom)
        if prev is not None or cloud is not None:
            done["rules"] = rule_check(path, prev, cloud if drawn is None else drawn, wcrs, area_crs, tol, workers)
        if area_check(stats, done, ans)["equal"] and rules_ok(done, unit):
            say_places(left, unit, "no class is known for land of L1")
            break
    return done


# ---------------------------------------------------------------- --check: a finished layer, for example edited by hand
def check_layer(layer, l1_path, prev=None, cloud=None, out=None, unit=None, utm=None, workers=None, layer_name=None,
                l1_layer=None, prev_layer=None, cloud_layer=None, allow_non_utm=False, max_memory_gb=None,
                memory_buffer_gb=None, processes=None, threads=None, field=None):
    """Check a finished layer (81 / 82 / 232) against L1, the previous report (or a list of them) and the cloud. The
    work runs in `workers` (or processes x threads) threads of this program, see repair_layer. The layer is never changed: what could be repaired goes into a copy. Returns a dict (written = None when nothing had to be done)."""
    pc.start_clock()
    pc.enter_run()
    prevs = sort_reports(path_list(prev))
    given = [(layer, pc.CHECKED, pc.CHECKED, layer_name), (l1_path, "L1 layer", "L1", l1_layer),
             (prevs[-1] if prevs else None, "previous report", "previous report", prev_layer),
             (cloud, "cloud file", "cloud", cloud_layer)]
    given = [x for x in given if x[0] not in (None, "")]
    if out is not None:                                    # (without --out a place is looked for when a copy is needed)
        out = pc.settle_output(out, [(x[0], x[1]) for x in given] + [(p, "previous report") for p in prevs[:-1]])
    paths = {}
    for p, what, role, _ in given:
        paths[role] = pc.open_input(p, what)
        if not paths[role].is_file():
            raise UserError(f"{what} not found: {p}")
        if paths[role].suffix.lower() not in pc.VECTOR_EXTS:
            raise UserError(f"the {what} must be a vector file. {pc.FORMAT_HINT}")
    paths = dict(zip(paths, pc.own_layers([(paths[r], r, lay) for _, _, r, lay in given])))
    for _, _, role, lay in given:
        pc.choose_layer(paths[role], lay, role, {pc.CHECKED: "--check-layer", "L1": "--l1-layer", "cloud": "--cloud-layer"}
                        .get(role, "--previous-layer"))
    older = [pc.open_input(p, "previous report") for p in prevs[:-1]]
    for p in older:
        if not p.is_file():
            raise UserError(f"previous report not found: {p}")
        pc.choose_layer(p, None, "previous report", "--previous-layer")
    look_ahead(list(paths.values()) + older, workers or (processes or 1) * (threads or 1) if workers or processes or threads
               else pc.n_cpus())
    ask_class_field(field, list(paths.values()) + older)
    if "cloud" in paths:                                   # (a wrong cloud file is refused by the same rules as in the run)
        refuse_copies(paths["cloud"], [(p, "L1 layer" if r == "L1" else r) for r, p in paths.items() if r != "cloud"]
                      + [(p, "previous report") for p in older])
        look_at_cloud(paths["cloud"])
    check_season(report_date(paths[pc.CHECKED], name_days), older + [p for r, p in paths.items() if r == "previous report"])
    pc.settle_crs([(p, r) for r, p in paths.items()] + [(p, "previous report") for p in older])
    rp, lp, pp, cp = (paths.get(r) for r in (pc.CHECKED, "L1", "previous report", "cloud"))
    lcrs, lb = layer_crs(lp), l1_bounds(lp)
    if lcrs is None:
        raise UserError(f"the L1 layer {lp.name} has no coordinate system (.prj missing). Add one")
    if lb is None:
        raise UserError("the L1 layer has no polygons")
    for r, p in list(paths.items()) + [("previous report", p) for p in older]:
        c, b = layer_crs(p), l1_bounds(p)
        if c is None or b is None:
            raise UserError(f"the {r} {p.name} has no {'coordinate system (.prj missing)' if c is None else 'polygons'}")
        pc.check_degrees(r, p.name, c, b, declared=True)
        if r not in ("L1", "cloud"):
            pc.check_same_place(r, p.name, c, b, "L1 layer", lp.name, lcrs, lb)
    wcrs, area_crs = pyproj.CRS(lcrs), area_crs_of(utm, lcrs, lb, allow_non_utm)
    info = pc.vector_info(rp)
    names = [str(n) for n in info["fields"]]
    found = cf, _, _, _ = class_column(rp)
    if cf is None:
        raise pc.no_class_field(f"the {pc.CHECKED} {rp.name}", rp)
    say_class_field(f"the {pc.CHECKED} {rp.name}", found)
    told = found[3] == "own" and pc.say_unused_classes(f"the {pc.CHECKED} {rp.name}", rp, cf)
    unit = pc.get_unit(unit) if unit else next((pc.area_unit(n) for n in names if pc.area_unit(n)), pc.get_unit(None))
    pc.set_report_unit(unit)
    workers = workers or (processes or 1) * (threads or 1) if workers or processes or threads else None
    cores, avail, _, budget, workers, _, _ = plan_machine(workers, max_memory_gb, memory_buffer_gb)
    tol = tolerance_of(wcrs)
    print(f"Machine: {cores} cores, {avail / 1024 ** 3:.1f} GB memory free -> using up to {budget / 1024 ** 3:.1f} GB and "
          f"{pc.plural(workers, 'thread')}")
    need = CHECK_BYTES * sum(q.stat().st_size for p in list(paths.values()) + older for q in pc._sig_paths(p, "l1") if q.exists())
    if need > budget:
        pc.warn(f"the check may need about {pc.human_size(need)} of memory and {pc.human_size(budget)} are "
                f"{'allowed (--max-memory-gb)' if max_memory_gb else 'free'}. Close other programs if it stops or gets slow.")
    a = lambda v: f"{pc.area_text(pc.from_acres(v, unit), unit)} {unit.text}"          # noqa: E731

    def cane():
        """The remaining cane (81) of the layer as it was given."""
        return pc.project_clean(shapely.from_wkb(wkb[use[codes[use] == REMAIN]]), 4326, wcrs, workers, {})[0]

    def cloud_facts(new232):
        """What cloud_warnings asks; only what can matter is measured. new232 = acres that became 232 now."""
        inside = acres[CLOUD] - float(area_m2(fix.painted, wcrs, area_crs).sum()) / ACRE_M2
        most = float(area_m2(cg, wcrs, area_crs).sum()) / ACRE_M2
        if inside <= NOISE_M2 / ACRE_M2 or inside <= 0.5 * ul < min(most, inside + acres[HARVEST]):       # (harvested before stays 82)
            inside = land_on(l1, cg, wcrs, area_crs, workers)
        from81 = twins = None
        if new232 and new232 >= CANE_UNDER_CLOUD * (new232 + acres[REMAIN]):
            g = cane()
            from81 = min(new232, land_on(g, cg, wcrs, area_crs, workers))
            twins = twin_polygons(g, cg, tol)[1], len(cg)
        return {"cloud_acres_in": inside, "cloud_from81": from81 or 0.0, "twins": twins}

    # L1 and the last report are read in the background while the layer itself is read and measured: most of the work is
    # done without the Python lock, but reading a file uses one core only. Their lines are printed at the usual place.
    l1_rep = {}
    jobs = [lambda: pc.load_l1(lp, wcrs, workers=workers, report=l1_rep)] \
        + ([lambda: read_previous(pp, wcrs, workers, False, area_crs, True)] if pp else [])
    if workers > 1 and need < 0.8 * budget:
        behind = ThreadPoolExecutor(len(jobs))
        jobs = [behind.submit(f).result for f in jobs]
        behind.shutdown(wait=False)

    meta, _, wkb, data = pc.vector_read(rp)
    data = dict(zip([str(n) for n in meta["fields"]], data))
    blank = np.array([pc.is_blank(v) for v in data[cf]], dtype=bool)                              # remaining cane, as in FINAL
    codes = np.array([REMAIN if e else _class_code(v) or 0 for v, e in zip(data[cf], blank)], dtype=np.int64)
    rcrs, wkb = pyproj.CRS(layer_crs(rp)), np.array(wkb, dtype=object)
    none = np.zeros(len(wkb), dtype=bool)
    odd_corner = []                                        # rows with a corner that is not a number: [row, x, y]

    def readable(k):
        """Rows without a shape are marked, others brought to EPSG:4326; slice by slice, so the shapes are never all in
        memory. Returns (rows GEOS could not read, those that are lost)."""
        g, bad = pc.from_wkb_safe(wkb[k])
        xy, at = shapely.get_coordinates(g, return_index=True)
        for i in np.unique(at[~np.isfinite(xy).all(axis=1)]):
            odd_corner.append(pc._where_finite(k[i], g[i]))
            g[i] = None
        none[k] = shapely.is_missing(g) | shapely.is_empty(np.where(shapely.is_missing(g), shapely.Point(), g))
        there = ~none[k]
        if rcrs != pyproj.CRS(4326) and there.any():
            wkb[k[there]] = pc.to_wkb(pc.project_geoms(shapely.force_2d(g[there]), rcrs, 4326, 1))
        elif bad:
            closed = there & shapely.is_missing(shapely.from_wkb(wkb[k], on_invalid="ignore"))
            wkb[k[closed]] = pc.to_wkb(g[closed])
        return int(bad), bad.lost if bad else 0

    with ThreadPoolExecutor(workers) as ex:
        bad, lost = np.array([(0, 0)] + list(ex.map(readable, np.array_split(np.arange(len(wkb)), max(1, len(wkb) // 500)))),
                             dtype=int).sum(axis=0).tolist()
    if bad:                                                       # (closed outlines are FIXED, lost shapes a WARNING)
        pc.say_repairs(f"the {pc.CHECKED} {rp.name}", {k: v for k, v in (("unreadable", lost), ("unclosed", bad - lost)) if v})
    if odd_corner:
        pc.say_repairs(f"the {pc.CHECKED} {rp.name}", {"nonfinite": len(odd_corner), "nonfinite_at": sorted(odd_corner)[:5]})
    n = int(none.sum()) - lost - len(odd_corner)
    if n:
        pc.fixed(f"{pc.plural(n, 'row')} of the layer {'has' if n == 1 else 'have'} no shape",
                 "left out")
    size = lambda rows: float(area_m2(pc.clean_polygons(shapely.from_wkb(wkb[rows]), workers, {})[0], pyproj.CRS(4326),      # noqa: E731
                                      area_crs).sum()) / ACRE_M2
    blank &= ~none
    if blank.any() and not told:
        one = blank.sum() == 1
        pc.warn(f"{pc.plural(int(blank.sum()), 'polygon')} of the layer ({a(size(blank))}) {'has' if one else 'have'} nothing in the field "
                f"'{cf}': {'it counts' if one else 'they count'} as remaining cane (81)")
    odd = ~none & ~np.isin(codes, list(CLASS_NAMES))
    if odd.any():
        ac = size(odd)
        pc.warn(f"{pc.plural(int(odd.sum()), 'polygon')} of the layer ({a(ac)}) {'has' if odd.sum() == 1 else 'have'} no "
                f"class 81, 82 or 232. They are left out, their land is treated as land without a polygon")
    use = np.flatnonzero(~none & ~odd)
    facts = row_facts(wkb, use, area_crs, workers)
    l1 = jobs[0]()
    if len(l1) == 0:
        raise UserError("the L1 layer has no usable polygons")
    pc.say_repairs("L1", l1_rep)
    prevs, l1_82, pg, do, info = older + ([pp] if pp else []), l1_as_report(lp), None, None, None
    if l1_82:
        pc.fixed(f"L1 {lp.name} is a report with {pc.plural(l1_82, 'harvested polygon')} (82)", "they stay harvested")
        prevs = [lp] + prevs
    if prevs:
        def last():
            g, one = jobs[1]()
            for line in one["said"]:
                say_line(*line)
            return g, one
        pg, info = read_harvested(prevs, wcrs, workers, False, area_crs, lambda: l1, last if pp else None)
        older = older_notes(info, lp)
        say_previous_repairs(dict(older, repairs=info["repairs"]))
        l1_acres = float(area_m2(l1, wcrs, area_crs).sum()) / ACRE_M2
        do = judge_all(info, pg, prevs[-1].name, lambda: l1, l1_acres, unit,
                       lambda g: land_on(g, l1, wcrs, area_crs, workers))
        older = older_notes(info, lp)
        info.pop("rest", None)                             # (all rows of the report, not needed any more)
        info.pop("older_reports", None)
        say_classless(dict(older, no_class_acres=no_class_acres(info, lp),
                           older_no82=older["older_no82"] + ([prevs[-1].name] if info["rows82"] == 0 else [])), unit)
        if do == "add_cloud":
            l1 = whole_l1(lp, wcrs, workers, prevs[-1])
            say_redo({"do": "add_cloud", "acres": info["acres_by"].get(str(CLOUD), 0.0)}, rp, lp, unit)
    one_by_one = float(area_m2(l1, wcrs, area_crs).sum()) / ACRE_M2
    fields_of = [(what, pc.own_area(p), x) for what, p, x in (
        ("L1 file", lp, None if do == "add_cloud" else one_by_one), ("previous report", pp, info["all_acres"] if pp else None)) if p and x is not None]
    l1 = l1_once(l1, tol)
    cg, crep = read_cloud(cp, wcrs, workers) if cp else (None, {})
    say_cloud_repairs(crep)
    if cp and (codes[use] == REMAIN).any():                        # (a copy of the remaining cane has the same outer bounds)
        x, y = facts["bounds"][use[codes[use] == REMAIN]], shapely.total_bounds(pc.project_geoms(cg, wcrs, 4326, 1))
        if (np.abs(np.concatenate([x[:, :2].min(axis=0), x[:, 2:].max(axis=0)]) - y) < 1e-6).all():
            judge_cloud(cane(), cp, wcrs, tol, workers, False)
    drawn = read_cloud(cp, wcrs, workers, edges=CLOUD_CHECK_M)[0] if cp else None
    if pg is None:
        print("NOTE: no previous report was given (--previous): harvested land that was lost cannot be put back.")
    ul, rep = float(area_m2(l1, wcrs, area_crs).sum()) / ACRE_M2, {}
    jobs = None
    give_back_memory()
    fix = repair_layer(wkb, codes, use, l1, pg, cg, None, wcrs, area_crs, tol, workers, rep, budget, facts=facts)
    lay, found, left = fix.lay, fix.found, fix.left
    acres = {c: float(fix.area[lay.cls == c].sum()) / ACRE_M2 for c in CLASS_NAMES}
    say_twice(fix, unit, wcrs, area_crs, pg, cg)
    say_mended(after_twice(found, fix.twice), unit, by_run=False)
    say_places(left, unit, "the layer has no polygon, and no class is known, for land of L1")
    touched = bool(set(found) - {"unknown"} and set(found) != {"gap", "unknown"} or none.any() or bad or odd.any() or fix.cut)
    if set(found) == {"gap", "unknown"} and found["gap"][1] - found["unknown"][1] > NOISE_M2 / ACRE_M2:
        touched = True
    new232 = found.get("cloud", [0, 0.0])[1]
    if cg is not None:
        for line in cloud_warnings(cloud_facts(new232), acres[REMAIN], ul, a):
            warn(line)
    n232, painted = int((lay.cls == CLOUD).sum()), fix.painted
    if n232 and cg is None:
        print(f"NOTE: the layer holds {pc.plural(n232, 'polygon')} of class 232 and no cloud file was given (--cloud): "
              f"whether they lie under a cloud was not checked.")
    elif len(painted):
        of_final = cloud_of_final(rp, cp, wcrs, workers)
        if of_final is not None and len(of_final):
            with ThreadPoolExecutor(max(1, workers)) as ex:
                painted = _outside(painted, of_final, tol, wcrs, area_crs, ex, workers)
            painted = painted[_real_parts(painted, 2 * tol, wcrs, area_crs)] if len(painted) else painted
    if n232 and cg is not None and len(painted):
        pac = area_m2(painted, wcrs, area_crs) / ACRE_M2
        text = (f"{a(float(pac.sum()))} of class 232 lie outside the cloud polygons in {pc.plural(len(painted), 'place')}. "
                + ("" if of_final is not None else "That is right where the checked remaining layer (FINAL) had rows of class "
                                                   "232, else they were drawn by hand. ")
                + f"Their class is not changed. The biggest: {places_text(places(painted, pac, wcrs, 3), unit)}.")
        warn(text) if of_final is not None else print(f"NOTE: {text}")
    stale = stale_areas(data, names, facts["m2"][use], use)
    for n, had, has, rows_n in stale:
        u = pc.area_unit(n)
        pc.fixed(f"the area column '{n}' does not fit the shapes in {pc.plural(rows_n, 'polygon')}: it adds up to "
                 f"{pc.area_text(had, u)} {u.text}, the shapes to {pc.area_text(has, u)} {u.text} (rounding explains at most "
                 f"{pc.area_text(len(use) * 10 ** -u.decimals / 2, u)})", "measured again in the copy")
    touched = touched or bool(stale)
    stats = {"l1_union_acres": ul, "noise_overlay_m2": 0.0, "noise": 0, "cloud": True,
             **{f"n{c}": int((lay.cls == c).sum()) for c in CLASS_NAMES},
             **{f"acres{c}": acres[c] for c in CLASS_NAMES}}
    ans, wst, written = {"unit": unit.key, "classes": "both"}, None, None
    if touched:
        out = out or copy_place(pc.original(rp), [x[0] for x in given] + prevs)
        fields = [("predicted", "class") if n == cf else (n, pc.area_unit(n) or data[n]) for n in names
                  if n == cf or n.casefold() != "predicted"]
        if unit not in [f for _, f in fields if isinstance(f, pc.Unit)]:
            fields.append((unit.field, unit))
        if pc.driver_of(out) == "GPKG":                          # (names a GeoPackage keeps for itself)
            fields = [(n + "_1" if n.casefold() in ("fid", "geom") else n, f) for n, f in fields]
        if cf != "predicted":
            print(f"NOTE: the class field '{cf}' is called 'predicted' in the copy.")
        give_back_memory()
        geom, written, note = write_layer(lay, wkb, None, pc.free_output(out), area_crs, unit, workers, rep, fields, fix.m2)
        if note:
            print(f"NOTE: {note}")
        wst = dict(saved_numbers(written, unit, area_crs, workers), geom=geom, repairs=rep)
        wst["rules"] = rule_check(written, pg, drawn, wcrs, area_crs, tol, workers)
        wst["rules"].pop("not_cloud", None)                      # (232 drawn outside the cloud: the WARNING above, not changed)
    ch = area_check(stats, wst, ans)
    ch["equal"] = abs(ch["diff"]) <= ch["allow"]
    ac = lambda v: pc.area_text(pc.from_acres(v, unit), unit)          # noqa: E731
    table = [("Class", "Polygons", unit.header)] + [(f"  {c}  {CLASS_NAMES[c]}", f"{ch['count'][c]:,}", ac(ch["area"][c]))
                                                    for c in ch["classes"]]
    table += [("  Total", f"{sum(ch['count'].values()):,}", ac(ch["total"])), ("  L1 total", "", ac(ul)),
              ("  Difference", "", ac(ch["diff"]), "EQUAL" if ch["equal"] else "NOT EQUAL")]
    table += pc.exact_rows(pc.from_acres(ch["diff"], unit), ch["equal"], unit)
    if wst:
        flat, ell = wst["geom"].get("acres", 0.0) * ACRE_M2, wst["geom"].get("ellipsoid_m2")
        column, own = (unit.field, sum(wst[f"col{c}"] for c in CLASS_NAMES), wst["count"]), ""
    else:
        flat, ell = float(facts["m2"][use].sum()), facts["ellipsoid"]
        column, own = None, pc.own_area_note("checked layer", pc.own_area(rp, use), flat, unit)
    notes = pc.area_notes(unit, pc.from_acres(ch["total"], unit), area_crs, column, ell, flat,
                          [own, *(pc.own_area_note(what, x, ac_ * ACRE_M2, unit) for what, x, ac_ in fields_of),
                           overlap_note(one_by_one - ul, unit)])
    sections = [("", table), notes]
    if wst:
        sections.append(("Geometry check (the repaired copy was read back)", pc.geometry_rows(wst["geom"], rep)))
    sections.append(("Files", [(f"  Checked : {pc.original(rp)} (not changed)",),
                               (f"  Copy    : {written}" if written else "  Copy    : none, nothing had to be repaired",)]))
    pc.print_result_block("CHECK", sections)
    return {"written": str(written) if written else None, "geometry_ok": pc.geometry_ok(wst["geom"]) if wst else True,
            "area_equal": ch["equal"], "rules_ok": rules_ok(wst, unit), "found": found, "left": left,
            "area_text": f"{a(abs(ch['diff']))} {'more' if ch['diff'] > 0 else 'less'} than L1", "check": ch}


def stale_areas(data, names, m2, use):
    """The area columns that do not fit the shapes of the rows `use` (m2 = their areas): [(name, sum of the column, sum measured, polygons)].
    Another projection changes all areas by nearly the same small factor (1 % in the next UTM zone, 5 % two zones away):
    that is no fault."""
    out = []
    for n in names:
        u = pc.area_unit(n)
        if u is None or len(use) == 0:
            continue
        try:
            col = np.array([np.nan if pc.is_blank(v) else float(v) for v in np.asarray(data[n], dtype=object)[use]])
        except (TypeError, ValueError):
            continue                                           # (texts: not an area column of these tools)
        has, step = m2 / u.m2, 10.0 ** -u.decimals
        big = has > 100 * step
        k = float(np.median((col / np.where(big, has, 1))[big])) if big.any() else 1.0
        k = k if abs(k - 1) <= 0.06 else 1.0
        bad = ~(np.abs(col - k * has) <= (0.003 if abs(k - 1) <= 0.002 else 0.02) * has + 2 * step)
        if bad.any():
            out.append((n, float(np.nansum(col)), float(has.sum()), int(bad.sum())))
    return out


def copy_place(layer, inputs):
    """Where the repaired copy of a checked layer goes without --out: <layer>_checked beside it, never in place of a file
    that is there (_checked_2, _3 ...); in the temporary folder when the folder of the layer cannot be written."""
    layer = Path(layer)
    ext, home = layer.suffix if layer.suffix.lower() in pc.VECTOR_EXTS else ".shp", layer.parent
    if not pc.folder_writable(home):
        home = Path(tempfile.gettempdir()) / "harvest_tools"
        home.mkdir(parents=True, exist_ok=True)
        pc.fixed(f"the folder {layer.parent} cannot be written", f"the repaired copy goes to {home}")
    for k in range(1, 10_000):
        out = home / f"{layer.stem}_checked{'' if k == 1 else f'_{k}'}{ext}"
        if not any(q.exists() for q in pc.file_set(out, pc.out_exts(out)).values()):
            break
    return pc.settle_output(out, [(p, "input") for p in inputs])


def check_main(a, ap):
    """postprocess_remaining.py --check LAYER --l1 L1 [--previous P] [--cloud C] [--out COPY]"""
    pc.start_run("Tool 2, check of a finished layer", __file__, VERSION)
    if not a.l1:
        ap.error("--check needs --l1 (and, when there are any, --previous and --cloud)")
    clean = lambda v: pc.clean_path(v) if v else None          # noqa: E731
    try:
        res = check_layer(clean(a.check), clean(a.l1), [clean(p) for p in a.previous_older + path_list(a.previous)], clean(a.cloud), clean(a.out),
                          a.unit if a.unit != "acres" else None, a.utm, a.workers, a.check_layer, a.l1_layer,
                          a.previous_layer, a.cloud_layer, a.allow_non_utm, a.max_memory_gb, a.memory_buffer_gb, a.processes,
                          a.threads, a.class_field)
    except (KeyboardInterrupt, Exception) as e:
        sys.exit(pc.stop_run(e))
    problems, code = result_problems(res)
    if pc.end_run(problems, code):
        sys.exit(code)


def _folder_size(p):
    total = 0
    for f in Path(p).rglob("*"):
        try:
            if f.is_file():
                total += f.stat().st_size
        except OSError:
            pass
    return total


def saved_right(stats, wst, ans):
    """True when the saved file adds up to L1, breaks no rule and holds the area that was written into it."""
    ch = area_check(stats, wst, ans)
    there = (wst.get("geom") or {}).get("acres")
    return ch["equal"] and rules_ok(wst, pc.unit_of_record(ans)) and (
        there is None or abs(there - sum(wst[f"saved{c}"] for c in CLASS_NAMES)) <= ch["allow"])


def rules_ok(wst, unit):
    """False when the rule check of the saved file found an area (as shown in the unit) that breaks a rule."""
    return all(round(pc.from_acres(v, unit), unit.decimals) == 0 for v in ((wst or {}).get("rules") or {}).values())


def incremental_l1(st, ans):
    """True when L1 is what the last previous report left standing (its 81 + 232): then the previous total is not equal to
    this L1, as it should be."""
    p = st.get("prev")
    if not (p and p.get("rows82") and p.get("all_acres") is not None):
        return False
    own82 = {p["prev_acres"], (p.get("acres_by") or {}).get(str(HARVEST), p["prev_acres"])}     # (prev_acres: of all the reports)
    return any(abs(p["all_acres"] - x - st["l1_union_acres"]) <= 2 * area_check(st, None, ans)["allow"] for x in own82)


def larger_than_l1(st):
    """True when FINAL covers more land than L1: the two may have been exchanged, or L1 was made smaller."""
    return st.get("final_outside") is not None and st.get("final_on_l1") is not None \
        and st["final_on_l1"] + st["final_outside"] > LARGER * st["l1_union_acres"]


def input_warnings(st, ans):
    """One plain line for every input that looks wrong or swapped, measured on what the run read."""
    unit = pc.unit_of_record(ans)
    a = lambda v: f"{pc.area_text(pc.from_acres(v, unit), unit)} {unit.text}"          # noqa: E731
    out, ul, p, c = [], st["l1_union_acres"], st.get("prev"), st.get("cloud")
    allf, onl1 = st.get("final_acres"), st.get("final_on_l1")
    if allf and onl1 is not None and onl1 < 0.5 * allf and not (larger_than_l1(st) and onl1 >= 0.9 * ul):
        out.append(f"only {a(onl1)} of the {a(allf)} of the remaining-cane (FINAL) layer lie on L1. Check that the "
                   f"two files belong together.")
    elif larger_than_l1(st):
        out.append(f"the FINAL layer covers more land than L1 ({a(ul)}): {a(st['final_outside'])} of it lie outside L1 and are not "
                   f"used. If the two files were exchanged, give them the other way round (--final, --l1) and run again.")
    if nothing_new(st, None, ans):
        out.append("nothing was harvested since the last report. Is this the checked layer of the new date?")
    if p and p.get("acres_by") and onl1 is not None and not p.get("l1_added"):
        left = p["acres_by"].get(str(REMAIN), 0.0) + p["acres_by"].get(str(CLOUD), 0.0)
        if left and onl1 > 1.001 * left + 2 * area_check(st, None, ans)["allow"]:
            out.append(f"more cane is standing in FINAL ({a(onl1)}) than was left in the previous report ({a(left)}). Is the "
                       f"previous report later than this one?"); pc.area_gap()
    if p and p.get("rows82") == 0:
        out.append(no82_text(kept=p.get("any82")))
    if p and p["prev_polys"] and p["prev_outside"] == p["prev_polys"] and not incremental_l1(st, ans):
        out.append("no harvested polygon of the previous report lies on this L1. Is it the previous report of the same area?")
    if p and p.get("all_acres") is not None and p.get("rows82") and not incremental_l1(st, ans):
        gap = ul - p["all_acres"]
        change = "" if p.get("l1_added") is None else f"{a(p['l1_added'])} added, {a(p['l1_removed'])} removed" + (
            f", and {a(p['l1_old82'])} harvested before are not in it" if p.get("l1_old82") else "")
        if abs(gap) > 2 * area_check(st, None, ans)["allow"]:            # two files, each with its own noise
            out.append(f"the previous report is not equal to this L1: {a(p['all_acres'])} against {a(ul)} (L1 is "
                       f"{a(abs(gap))} {'larger' if gap > 0 else 'smaller'}). L1 may have changed since that report"
                       + (f": {change}" if change else "") + ". This L1 is used."); pc.area_gap()
        elif change and p["l1_added"] > 0.01 * ul:
            out.append(f"the previous report covers other land than this L1, although the two are of the same size ({a(ul)}): {change}. What "
                       f"was harvested on the added land is not known. Check that it is the previous report of this area.")
    return out + (cloud_warnings(c, st["acres81"], ul, a) if c else [])


def cloud_warnings(c, left81, ul, a):
    """The lines about a cloud that does not touch L1, covers most of it, or takes nearly all remaining cane (the run and
    --check). c = cloud_acres_in, cloud_from81 and twins; left81 = the acres of 81 that are left, ul = those of L1."""
    out = []
    if c["cloud_acres_in"] <= 0:
        out.append("the cloud does not touch L1: no 232 made. Check that it is the cloud file of this report.")
    elif c["cloud_acres_in"] > 0.5 * ul:
        out.append(f"the cloud covers {pc.pct_text(c['cloud_acres_in'], ul)} % of L1. Check that it is the cloud file.")
    cane = c["cloud_from81"] + left81
    if cane and c["cloud_from81"] >= CANE_UNDER_CLOUD * cane:
        m, of = c.get("twins") or (0, 0)
        out.append(f"{a(c['cloud_from81'])} of the remaining cane ({pc.pct_text(c['cloud_from81'], cane)} %) become cloud (232)"
                   + (f". {m:,} of {of:,} cloud polygons have the shapes of the remaining-cane layer" if m and 2 * m >= of else "")
                   + ". Check that it is the cloud file.")
    return out


def area_check(st, wst, ans):
    """L1 against the final total. Polygons and acres per class (those really in the saved file, for the written
    classes), their total, the difference, the allowed numerical noise and the verdict (all areas in acres).
    Class 232 is counted only in a run with a cloud file."""
    unit = pc.unit_of_record(ans)
    shown = [REMAIN, HARVEST] + ([CLOUD] if st.get("cloud") else [])
    count = {c: st[f"n{c}"] for c in shown}
    area = {c: st[f"acres{c}"] for c in shown}
    saved = bool(wst) and "saved81" in wst
    written = [c for c in CLASS_CHOICES[ans["classes"]] if c in shown]
    if saved:
        for c in written:
            count[c], area[c] = wst[f"n{c}"], wst[f"saved{c}"]
    ul, total = st["l1_union_acres"], sum(area.values())
    diff = total - ul
    pct = 100 * diff / ul if ul else 0.0
    rep = (wst or {}).get("repairs") or {}
    # numerical noise: half of the last decimal shown, the noise pieces removed (each below NOISE_M2) and
    # one millionth of the area (rounding in the overlay and the projection)
    allow = (pc.to_acres(10 ** -unit.decimals / 2, unit) + st["noise_overlay_m2"] / ACRE_M2
             + (st.get("noise", 0) + rep.get("rebuilt_noise", 0)) * NOISE_M2 / ACRE_M2 + 1e-6 * ul)
    return {"classes": shown, "written": written, "count": count, "area": area, "total": total, "l1": ul, "diff": diff,
            "pct": pct, "allow": allow, "saved": saved, "equal": abs(diff) <= allow if saved else abs(pct) <= 0.01,
            "sum_text": " + ".join(map(str, shown))}


def _summary_lines(st, wst, ans):
    unit = pc.unit_of_record(ans)
    f = lambda v: pc.from_acres(v, unit)          # noqa: E731
    w, d = unit.word, unit.decimals
    ch = area_check(st, wst, ans)
    rule = f"on, <= {pc.size_number(ans['sliver_acres'], unit)} {w}" if ans["rule"] else "off"
    print(f"SUMMARY sliver_rule={rule} harvested_pieces={st['pieces']:,} touching_remaining={st['touching']:,} "
          f"turned_to_81={st['absorbed']:,} ({f(st['absorbed_acres']):,.{d}f} {w}) "
          f"noise_pieces_removed={st['noise_overlay'] + st['noise']:,} "
          f"({f(st['noise_overlay_m2'] / ACRE_M2):.{d + 1}f} {w}) "
          f"overlapping_L1_groups={st['l1_overlap_groups']:,} harvested_pieces_cut_by_81={st['trimmed_82_pieces']:,}")
    print("SUMMARY " + " | ".join(f"class {c}: {ch['count'][c]:,} polygons, {f(ch['area'][c]):,.{d}f} {w}"
                                  for c in ch["classes"])
          + f" | {ch['sum_text']} = {f(ch['total']):,.{d}f} {w} | union of L1 = {f(ch['l1']):,.{d}f} {w} | "
          f"difference {f(ch['diff']):,.{d}f} {w} ({ch['pct']:.4f} %) {'EQUAL' if ch['equal'] else 'NOT EQUAL'}")
    p = st.get("prev")
    if p:
        print(f"SUMMARY previous_report={p['file']} harvested_in_previous={p['prev_polys']:,} "
              f"({f(p['prev_acres']):,.{d}f} {w}; on L1 {f(p.get('prev_acres_in', p['prev_acres'])):,.{d}f} {w}) "
              f"new_82_outside_previous={p.get('guard_pieces', 0)} kept_harvested={p['prev_changed']:,} polygons cut, "
              f"{f(p['prev_acres_moved']):,.{d}f} {w} moved from 81 to 82 "
              f"previous_harvested_outside_L1={p['prev_outside']:,}")
    else:
        print("SUMMARY previous_report=none")
    c = st.get("cloud")
    if c:
        print(f"SUMMARY cloud={c['file']} cloud_on_L1={f(c['cloud_acres_in']):,.{d}f} {w} "
              f"kept_harvested={f(c['cloud_kept82']):,.{d}f} {w} 81_to_232={f(c['cloud_from81']):,.{d}f} {w} "
              f"82_to_232={f(c['cloud_from82']):,.{d}f} {w} new_232_outside_cloud={c['guard_pieces']}")
    else:
        print("SUMMARY cloud=none")
    if wst:
        per = "; ".join(f"{c}: {wst[f'n{c}']:,}, {wst.get(f'col{c}', wst[f'acres{c}']):,.{d}f} {w}"
                        for c in ch["classes"])
        print(f"SUMMARY written ({ans['classes']}): {wst['count']:,} polygons ({per}; "
              f"sums of the rounded {unit.field})")


def overlap_note(acres, unit):
    """The line about L1 polygons that lie on each other ('' when their shared land does not show)."""
    v = pc.from_acres(acres or 0.0, unit)
    return f"L1 polygons overlap; adding them one by one gives +{pc.area_text(v, unit)} (counted once here)." \
        if round(v, unit.decimals) else ""


def print_summary(st, wst, ans, out=None, work=None, clean=False, times=None, notes=(), total_s=None, area_crs=None,
                  summary_line=False, reused_from=None, inputs=()):
    """NOTE lines, the RESULT block and, with --summary-line, the SUMMARY lines. Lines about reused
    work are printed while the run goes, not repeated here. Areas are held in acres and shown in the
    unit of the run; the area check compares in that unit with the same relative tolerance (0.01 %).
    inputs = the lines about the area fields of the inputs (input_area_notes)."""
    for x in notes or ():
        print(f"NOTE: {x}")
    if incremental_l1(st, ans):
        print("NOTE: L1 is equal to what was not harvested in the previous report: an incremental report. The area "
              "harvested before lies outside this L1 and is not in the result.")
    allf, onl1 = st.get("final_acres"), st.get("final_on_l1")
    if allf and onl1 is not None and 0.5 * allf <= onl1 < 0.98 * allf and not larger_than_l1(st):
        u = pc.unit_of_record(ans)
        print(f"NOTE: {in_unit(allf - onl1, u)} of the {in_unit(allf, u)} of FINAL lie outside L1 or overlap; they are not used.")
    for x in input_warnings(st, ans):
        pc.warn(x)
    unit = pc.unit_of_record(ans)
    ch = area_check(st, wst, ans)
    classes, count, area, ul, total = ch["written"], ch["count"], ch["area"], ch["l1"], ch["total"]
    diff, pct, ok, saved = ch["diff"], ch["pct"], ch["equal"], ch["saved"]
    q = 10 ** -unit.decimals                      # last decimal shown, in the unit
    n = lambda v: f"{v:,}"          # noqa: E731
    ac = lambda v: pc.area_text(pc.from_acres(v, unit), unit)          # noqa: E731
    share = lambda v: pc.pct_text(v, total).rjust(9)              # noqa: E731
    table = [("Class", "Polygons", unit.header, "% of area")]
    table += [(f"  {c}  {CLASS_NAMES[c]}".replace("  232  ", "  232 "), n(count[c]), ac(area[c]), share(area[c]))
              for c in ch["classes"]]
    table.append((f"  Total ({ch['sum_text']})", n(sum(count.values())), ac(total), share(total)))
    exact, column = pc.from_acres(sum(area[c] for c in classes), unit), None
    if wst:
        w_sum = sum(wst.get(f"col{c}", wst[f"acres{c}"]) for c in classes)
        nw = sum(count[c] for c in classes)
        column = unit.field, w_sum, nw
        rnd, most = w_sum - exact, nw * q / 2    # change made by the rounding; the most it can ever be
        if not ok:
            dec = f"{unit.decimals} decimal{'s' if unit.decimals != 1 else ''}"
            head = (f"adding up the {unit.field} column of the file gives {pc.area_text(w_sum, unit)} {unit.text}; "
                    f"rounding each of the {nw:,} polygons to {dec} changes the total by {rnd:+,.{unit.decimals}f} "
                    f"(never more than {most:,.{unit.decimals}f})")
            table.extend(pc.wrap_rows(f"CHECK: {head}; the rest, {pc.from_acres(diff, unit):+,.{unit.decimals}f}, "
                                      f"is a real difference from L1, not rounding."))
    check = [("  L1 total", "", ac(ul))]
    check += [(f"  Class {c} ({CLASS_NAMES[c].lower()})", "", ac(area[c])) for c in ch["classes"]]
    check.append((f"  Final total ({ch['sum_text']})", "", ac(total)))
    check.append(("  Difference", "", ac(diff), f"({abs(pct):.4f} %)  {'EQUAL' if ok else 'NOT EQUAL'}"))
    check.extend(pc.exact_rows(pc.from_acres(diff, unit), ok, unit))
    if not ok:
        what = "the polygons in the saved file differ" if saved else f"{ch['sum_text']} differs"
        limit = f"more than numerical noise, {ac(ch['allow'])} {unit.text}" if saved else "more than 0.01 %"
        by = f"{pc.from_acres(diff, unit):+,.{unit.decimals}f} {unit.text}"
        check.extend(warn_in_block(f"{what} from the area of L1 by {by} ({pct:.4f} %; {limit})."))
    if st["l1_overlap_groups"]:
        g = st["l1_overlap_groups"]
        check.extend(pc.wrap_rows(f"L1 polygons overlap each other in {pc.plural(g, 'place')}; the overlap is "
                                  f"counted once, as remaining cane where both classes meet."))
    if st["trimmed_82_pieces"]:
        k = st["trimmed_82_pieces"]
        check.extend(pc.wrap_rows(f"{pc.plural(k, 'harvested piece')} {'was' if k == 1 else 'were'} cut back where "
                                  f"{'it' if k == 1 else 'they'} overlapped remaining cane."))
    noise = ("  Numerical noise removed", n(st["noise_overlay"] + st["noise"]), ac(st["noise_overlay_m2"] / ACRE_M2))
    size = pc.size_in_unit(ans["sliver_acres"], unit)
    if ans["rule"]:
        small = [(f"Small harvested pieces (rule: {size} or smaller AND touching remaining cane)",
                  [("  Harvested pieces found", n(st["pieces"])),
                   ("  Touching remaining cane", n(st["touching"])),
                   ("  Changed to remaining cane", n(st["absorbed"]), ac(st["absorbed_acres"]),
                    f"({pc.pct_text(st['absorbed_acres'], ul)} % of L1)"), noise])]
    else:
        small = [("Cleaning (sliver rule is off)", [noise])]
    p = st.get("prev")
    if p:
        moved = p["prev_acres_moved"]
        a_in = p.get("prev_acres_in", p["prev_acres"])
        rows = [("  Harvested before, on this L1", n(p["prev_polys"] - p["prev_outside"]), ac(a_in)),
                ("  Remaining in this run, made harvested", n(p["prev_changed"]), ac(moved),
                 f"({pc.pct_text(moved, ul)} % of L1)")]
        if p["prev_outside"] or p["prev_acres"] - a_in > 0.0005:
            rows.insert(1, ("  Harvested before, outside this L1 (not used)", n(p["prev_outside"]),
                            ac(max(p["prev_acres"] - a_in, 0.0))))
        if p.get("guard_pieces"):
            rows.extend(pc.wrap_rows(f"CHECK: {pc.plural(p['guard_pieces'], 'new harvested piece')} "
                                     f"({ac(p['guard_acres'])} {unit.text}) lie outside the previous harvested "
                                     f"area. This should not happen: send a screenshot."))
        if moved > 0:
            rows.extend(pc.wrap_rows(f"{ac(moved)} {unit.text} that were harvested in the previous report came out "
                                     f"as remaining cane in this run (sliver rule or the checked layer); they are "
                                     f"harvested (82) again. Harvested area never goes back to remaining cane."))
        else:
            rows.extend(pc.wrap_rows("No harvested area of the previous report came out as remaining cane in this "
                                     "run; nothing was changed."))
        if p.get("others"):
            kinds = ", ".join(f"{k}: {v:,}" for k, v in sorted(p["others"].items(), key=lambda kv: str(kv[0])))
            rows.extend(pc.wrap_rows(f"Other classes of the previous report are not used (class: polygons - "
                                     f"{kinds}); only 82 counts as harvested."))
        small.append(("Previous report (its harvested area stays harvested)", rows))
    cl = st.get("cloud")
    if cl:
        rows = [("  Cloud on this L1", n(cl["cloud_polys"] - cl["cloud_outside"]), ac(cl["cloud_acres_in"])),
                ("  Cloud outside this L1 (not used)", "", ac(max(0.0, cl["cloud_acres"] - cl["cloud_acres_in"]))),
                ("  Harvested in the previous report, stays 82", "", ac(cl["cloud_kept82"])),
                ("  Remaining cane (81) made cloud (232)", "", ac(cl["cloud_from81"])),
                ("  New harvested (82) made cloud (232)", "", ac(cl["cloud_from82"]))]
        if not p:
            rows.extend(pc.wrap_rows("No previous report was given, so everything under the cloud became cloud (232)."))
        if cl["guard_pieces"] and round(pc.from_acres(cl["guard_acres"], unit), unit.decimals):
            rows.extend(pc.wrap_rows(f"CHECK: {pc.plural(cl['guard_pieces'], 'cloud piece')} ({ac(cl['guard_acres'])} "
                                     f"{unit.text}) lie outside the cloud polygons or on area harvested before. This "
                                     f"should not happen: send a screenshot."))
        small.append(("Cloud (applied last; harvested before stays harvested)", rows))
    rules = (wst or {}).get("rules")
    if rules:
        names = {"not82": "  Harvested before, not harvested (82) now",
                 "not232": "  Under cloud, not harvested before, not 232 now",
                 "not_cloud": "  Cloud (232) now, outside the cloud polygons"}
        rows = [(names[k], "", ac(v), "OK" if rules_ok({"rules": {k: v}}, unit) else "NOT OK") for k, v in rules.items()]
        if not rules_ok(wst, unit):
            rows.extend(warn_in_block("the saved file breaks a rule above; every number must be 0. Do not use "
                                     "it; send a screenshot."))
        small.append(("Rule check (measured in the saved file, must be 0)", rows))
    crs_txt = pc.crs_label(area_crs) if area_crs is not None else "?"
    settings = [("  Sliver rule : " + (f"on, pieces of {size} or smaller" if ans["rule"] else "off"),),
                ("  Previous    : " + (p["file"] if p else "none (first report)"),),
                ("  Cloud       : " + (cl["file"] if cl else "none"),),
                (f"  Projection  : {crs_txt}",),
                (f"  Unit        : {unit.text} (field {unit.field})",),
                ("  Classes     : " + {"both": "81, 82 and 232" if cl else "both (81 and 82)", "81": "81 only",
                                      "82": "82 only"}[ans["classes"]],)] + pc.fixed_row(pc.take_fixed())
    files = []
    if out is not None:
        cnt = f"{wst['count']:,} polygons" if wst else "polygons not counted"
        if ans["classes"] != "both":
            cnt += f", class {ans['classes']} only"
        files.append((f"  Output : {out}   ({cnt})",))
        if reused_from is not None:
            files.append((f"  Cache  : read from {reused_from} ({pc.human_size(_folder_size(reused_from))}); "
                          f"that folder was not changed.",))
        elif clean:
            files.append(("  Cache  : removed after the run (--clean)",))
        elif work is not None:
            size_b = _folder_size(work)
            big = " It is large; delete it when you no longer need quick reruns." if size_b > 500 * 1024 ** 2 else ""
            files.extend(pc.cache_rows("Cache ", work, pc.human_size(size_b), "A rerun that only changes the sliver "
                                       "rule, the projection, the previous report, the cloud, the unit, the classes "
                                       "or the output name reuses it. "
                                       "Safe to delete." + big))
    geom = (wst or {}).get("geom") or {}
    small.insert(0, pc.area_notes(
        unit, exact, area_crs, column, geom.get("ellipsoid_m2"), geom.get("acres", 0.0) * ACRE_M2,
        [overlap_note(st.get("l1_overlap_acres"), unit), pc.dropped_note(st["noise_overlay_m2"] / ACRE_M2, unit), *inputs],
        "Total" if classes == ch["classes"] else f"Class {classes[0]}" if classes else "Total"))
    sections = [("", table), (f"Area check ({ch['sum_text']} must equal L1)", check)] + small
    if wst and wst.get("geom"):
        sections.append((f"Geometry check (the saved file was read back, {wst['geom'].get('seconds', 0):.1f} s)",
                         pc.geometry_rows(wst["geom"], wst.get("repairs"))))
    sections += [("Settings used", settings), ("Files", files)]
    if total_s is not None:
        names = (("plan", "plan"), ("read", "read"), ("overlay", "overlay"), ("rule", "rule and areas"),
                 ("dissolve", "dissolve"), ("prev", "previous report"), ("cloud", "cloud"), ("write", "write"),
                 ("check", "rule check"))
        sections.append(("", [(pc.time_line(times, total_s, names),)]))
    pc.print_result_block("RESULT", sections)
    if summary_line:
        _summary_lines(st, wst, ans)


# ---------------------------------------------------------------- interactive mode
def made_by_this_tool(p):
    p = Path(p)
    if (pc.work_folder(p) / MARKER).exists():
        return True
    last = load_last_run()
    try:
        return bool(last) and Path(last["out"]).resolve() == p.resolve()
    except Exception:
        return False


def ask_output(default_dir, default_stem, defaults):
    """Output folder, name (no extension) and format: the shared questions of preprocess_classified.py
    (an existing output of an earlier run of THIS tool is offered for replacement)."""
    return pc.ask_output(default_dir, default_stem, defaults, made_by=made_by_this_tool)


def _classes_check(a):
    a = a.strip().lower()
    return (a, None) if a in CLASS_CHOICES else (None, "Type both, 81 or 82.")


def interactive(defaults):
    print("Remaining cane (81) and harvested (82) from the checked layer and L1 - answer the questions, "
          "Enter keeps the [default].\n")
    exts = pc.VECTOR_EXTS
    final = pc.ask_text("1) Checked remaining-cane layer (FINAL, .shp / .gpkg / .geojson)", defaults.get("final"),
                        pc._file_check(exts, "FINAL layer"))
    final, final_layer = pc.ask_own_layer(final, "FINAL")
    r, all_harvested = final_roles(final), False
    if l1_bounds(final) is None or (r["keep"] is not None and not r["keep"].any()) or not has_cane(final, r["keep"]):
        print("   This layer holds no remaining cane: everything would come out as harvested.")
        if not pc.ask_yes_no("   Is really ALL cane harvested?", False):
            raise SystemExit("Stopped: give the checked remaining-cane layer.")
        all_harvested = True
    l1 = pc.ask_text("2) L1 layer (.shp / .gpkg / .geojson)", defaults.get("l1"), pc._file_check(exts, "L1 layer"))
    l1, l1_layer = pc.ask_own_layer(l1, "L1")
    assume = False
    try:
        pc.settle_crs([(final, "FINAL"), (l1, "L1")])
        fc, lc = layer_crs(final), layer_crs(l1)
    except Exception as e:
        raise UserError(f"cannot read the layers: {e}")
    if not fc and not lc:
        raise SystemExit("Stopped: neither layer has a coordinate system (.prj missing).")
    if not fc or not lc:
        which, other = ("FINAL", "L1") if not fc else ("L1", "FINAL")
        print(f"   The {which} layer has no coordinate system (.prj missing).")
        if not pc.ask_yes_no(f"   Assume it uses the same coordinate system as the {other} layer?", False):
            raise SystemExit(f"Stopped: give the {which} layer a coordinate system and run again.")
        assume = True
    given = pc.original(final)
    out = ask_output(given.parent, given.stem + "_harvest_final",
                     pc.output_defaults(defaults.get("out"), defaults.get("final"), given))
    crs = pyproj.CRS(lc or fc)
    bounds = l1_bounds(l1)
    if bounds is None:
        raise UserError("the L1 layer has no polygons")
    pc.check_degrees("L1 layer", Path(l1).name, crs, bounds, bool(lc))
    opts = pc.utm_options(crs, bounds)
    north = pc.data_centre(crs, bounds)[1] >= 0
    if opts:
        print("4) Projection used to calculate areas (detected from the data extent):")
        for i, (c, label, note) in enumerate(opts, 1):
            print(f"   {i}) {label}  EPSG:{c.to_epsg()}  ({note})")
    else:
        print("4) The data cross the 180 degree meridian: no UTM zone can be suggested.")
    allow = False
    dflt = pc.default_area_crs(defaults.get("utm"), crs, bounds, opts)
    pc.say_earlier_choice(dflt)
    while True:
        utm = pc.ask_text("   Choose number, zone (e.g. 47N) or EPSG code" if opts else "   Type a zone (e.g. 1S) or EPSG code",
                          dflt,
                          lambda a: pc.parse_crs_msg(a, north, opts))
        is_utm, far = pc.area_crs_notes(utm, crs, bounds)
        if not is_utm:
            print(f"   {pc.NON_UTM_NOTE}")
            if not pc.ask_yes_no(f"   Use {utm.name} anyway?", False):
                continue
            allow = True
        if far:
            print(f"   {far}")
            if not pc.ask_yes_no("   Use it anyway?", False):
                continue
        break
    unit = pc.ask_unit("5)", defaults.get("unit"))
    rule = pc.ask_yes_no("6) Turn small harvested pieces that touch remaining cane into remaining cane?",
                         defaults.get("rule", True))
    sliver = defaults.get("sliver_acres", 0.2)
    if rule:
        sliver = pc.ask_size("   Largest piece size", unit, sliver,
                             lambda t: f"   That is large: pieces up to {t} will become remaining cane. Use it?",
                             " (pieces <= this size change)")
    prev_def, why, maybe = defaults.get("prev"), None, None
    # the cloud and the previous report of the last run belong to its checked layer: they are offered only for the same one
    same = defaults.get("final") and Path(defaults["final"]).resolve() == Path(given).resolve()
    if not defaults.get("prev_set"):                            # (else: the answer that is being edited)
        if prev_def and same:
            why = "the previous report of your last run"
        else:                                                   # only a report proven to be earlier than this one
            prev_def, last_out = None, pc._existing(defaults.get("last_out"))
            near = earlier_reports([pc.original(final).parent, out.parent, pc.original(l1).parent]
                                   + ([Path(last_out).parent] if last_out else []), [final, l1, out], crs, bounds,
                                   name_date(final) or name_date(out), l1)
            if near:
                prev_def, why = str(near[0][0]), f"an earlier harvest report, {near[0][1]:%d-%m-%Y}"
            elif last_out and Path(last_out).resolve() != Path(out).resolve() and not same:
                maybe = last_out
    prev, prev_layer = ask_previous(prev_def, out, why, maybe)
    cloud, cloud_layer = ask_cloud(defaults.get("cloud") if same else None, out)
    classes = "both"                      # question mode always writes all classes (--classes in flag mode)
    print("\nYour answers:")
    fl, ll = (f" (layer {x})" if pc.layer_kw(p) else "" for x, p in ((final_layer, final), (l1_layer, l1)))
    print(f"  FINAL       : {final}{fl}\n  L1 layer    : {l1}{ll}\n  output      : {out}")
    print(f"  projection  : {utm.name} (EPSG:{utm.to_epsg()})")
    print(f"  unit        : {unit.text} (field {unit.field})")
    print(f"  sliver rule : {'pieces <= ' + pc.size_in_unit(sliver, unit) + ' touching remaining -> 81' if rule else 'off'}")
    print(f"  previous    : {prev_text(prev, prev_layer)}")
    print(f"  cloud       : {cloud_text(cloud, cloud_layer)}")
    choice = pc.ask_start()
    if choice == "cancel":
        print("Cancelled.")
        return None
    if choice == "edit":
        epsg = utm.to_epsg()
        raise pc.EditAnswers(dict(final=str(given), l1=str(pc.original(l1)), out=str(out), rule=rule, sliver_acres=sliver,
                                  unit=unit.key, utm=f"EPSG:{epsg}" if epsg else None,
                                  prev=str(pc.original(prev)) if prev else "none", prev_set=True,
                                  cloud=str(pc.original(cloud)) if cloud else None))
    return dict(final=final, l1_path=l1, out=out, sliver_acres=sliver, rule=rule, utm=utm, classes=classes,
                allow_non_utm=allow, assume_crs=assume, unit=unit, final_layer=final_layer, l1_layer=l1_layer,
                prev=prev, prev_layer=prev_layer, cloud=cloud, cloud_layer=cloud_layer, all_harvested=all_harvested)


def prev_text(prev, layer=None):
    if not prev:
        return "none (first report)"
    lay = f" (layer {layer})" if layer and pc.layer_kw(prev) else ""
    return f"{prev}{lay} (its harvested area stays harvested)"


def ask_previous(default, out=None, why=None, maybe=None):
    """Question 7: the result of the previous report (None = the first report). maybe = the output of the last run, which
    nothing proves to be the report before: it needs a typed answer, never a bare Enter. Returns (path, layer)."""
    print("7) Previous report: its harvested (82) area stays harvested in this report.")
    print("   Give the result file of the previous report, or type none for the first report.")
    if default and default != "none" and why:
        print(f"   Enter = {default} ({why}). Type none for the first report.")
    if maybe:
        print(f"   Your last run wrote {maybe}. Is that the report before this one?")
        print("   Type y = yes, use it; n = none, this is the first report; or the path of another file.")
    exts = pc.VECTOR_EXTS
    file_ok = pc._file_check(exts, "previous report")

    def check(a):
        if a.strip().lower() in NONE_WORDS + ("first",):
            return "none", None
        p, hint = file_ok(str(maybe) if maybe and a.strip().lower() in ("y", "yes") else a)
        if hint is None and out is not None and Path(p).resolve() == Path(out).resolve():
            return None, "That is the output of this run. Give the result file of the PREVIOUS report."
        return p, hint
    ans = pc.ask_text("   Previous report result (y, n or a path)" if maybe else
                      "   Previous report result (.shp / .gpkg / .geojson, or none)", None if maybe else default or "none", check)
    if ans == "none":
        return None, None
    return pc.ask_own_layer(Path(ans), "previous report")


def cloud_text(cloud, layer=None):
    if not cloud:
        return "none"
    lay = f" (layer {layer})" if layer and pc.layer_kw(cloud) else ""
    return f"{cloud}{lay} (becomes 232; harvested before stays 82)"


def ask_cloud(default=None, out=None):
    """Question 8: the cloud polygons of this report (None = no cloud). Returns (path, layer)."""
    print("8) Cloud polygons of this report: what they cover becomes class 232 (Cloud);")
    print("   area harvested in the previous report stays harvested (82).")
    file_ok = pc._file_check(pc.VECTOR_EXTS, "cloud")

    def check(a):
        if a.strip().lower() in NONE_WORDS:
            return "none", None
        p, hint = file_ok(a)
        if hint is None and out is not None and Path(p).resolve() == Path(out).resolve():
            return None, "That is the output of this run. Give the file with the cloud polygons."
        return p, hint
    ans = pc.ask_text("   Cloud file (.shp / .gpkg / .geojson, or none)", default or "none", check)
    if ans == "none":
        return None, None
    return pc.ask_own_layer(Path(ans), "cloud")


def chunks_progress(work):
    try:
        n = len(pc._load(Path(work) / "chunks.bin")["chunks"])
        man = json.loads((Path(work) / "manifest.json").read_text())
        if man.get("overlay_done"):
            return n, n
        return sum(1 for f in (Path(work) / "s1").iterdir() if f.name.endswith(".s1")), n
    except Exception:
        return 0, 0


def describe_last(last):
    ans = last.get("answers", {})
    d, n = chunks_progress(last.get("work", ""))
    state = last.get("status", "?")
    if state == "running" and pc._pid_alive(last.get("pid")) is False:
        state = "interrupted"
    print("A previous run was found:")
    print(f"  (remembered for this folder: {pc.last_run_home(__file__)})")
    fl, ll = (f" (layer {last[k]})" if last.get(k) else "" for k in ("final_layer", "l1_layer"))
    print(f"  FINAL       : {last['final']}{fl}\n  L1 layer    : {last['l1']}{ll}\n  output      : {last['out']}")
    unit = pc.unit_of_record(ans)
    size = pc.size_in_unit(ans.get("sliver_acres", 0.2), unit)
    rule = f"pieces <= {size} touching remaining -> 81" if ans.get("rule", True) else "off"
    print(f"  projection  : {pc.crs_label(last.get('utm'))}")
    print(f"  unit        : {unit.text}")
    print(f"  sliver rule : {rule}")
    print(f"  previous    : {prev_text(last.get('prev'), last.get('prev_layer'))}")
    for p in last.get("prev_older") or ():
        print(f"                {p} (older report)")
    print(f"  cloud       : {cloud_text(last.get('cloud'), last.get('cloud_layer'))}")
    if ans.get("classes", "both") != "both":          # only a flag-mode run can write one class
        print(f"  classes     : {ans['classes']} only")
    extra = f" ({d} of {n} overlay chunks saved)" if n and state != "finished" else ""
    print(f"  status      : {pc.status_text(state, last.get('progress', ''))}{extra}, started {last.get('started', '?')}")


def _validate_cli(a, ap):
    names = [("final", "FINAL", "FINAL layer"), ("l1", "L1", "L1 layer"), ("previous", "previous report", "previous report"),
             ("cloud", "cloud", "cloud file")]
    names = [x for x in names if getattr(a, x[0])]
    paths = {n: Path(pc.clean_path(getattr(a, n))) for n, _, _ in names}
    older = [Path(pc.clean_path(p)) for p in a.previous_older]
    layer_of = {n: getattr(a, n + "_layer") for n, _, _ in names}
    try:
        out = pc.settle_output(pc.clean_path(a.out), [(paths[n], what) for n, _, what in names]
                               + [(p, "previous report") for p in older])
    except UserError as e:
        ap.error(re.sub("^the output", "--out", str(e)) if str(e).startswith("the output") else f"--out: {e}")
    a.out, name = str(out), "final"
    pc.set_input_home(pc.work_folder(out), open_work)
    try:
        name = "previous"
        for i, p in enumerate(older):
            older[i] = p = pc.open_input(p, "previous report")
            if not p.is_file():
                ap.error(f"--previous: file not found: {p}")
            if p.suffix.lower() not in pc.VECTOR_EXTS:
                ap.error(f"--previous: {p.name} is not a vector file. {pc.FORMAT_HINT}")
        a.previous_older = [str(p) for p in older]
        for name, _, what in names:
            paths[name] = p = pc.open_input(paths[name], what)
            if not p.is_file():
                ap.error(f"--{name}: file not found: {p}")
            if p.suffix.lower() not in pc.VECTOR_EXTS:
                ap.error(f"--{name}: {p.name} is not a vector file. {pc.FORMAT_HINT}")
        if older and a.previous_layer and a.previous_layer not in [x[0] for x in pc.list_layers(paths["previous"])]:
            layer_of["previous"] = None                            # (the layer of one of the older reports)
        for (name, role, _), p in zip(names, pc.own_layers([(paths[n], role, layer_of[n]) for n, role, _ in names])):
            pc.choose_layer(p, layer_of[name], role, f"--{name}-layer")
            setattr(a, name, str(p))
    except UserError as e:
        ap.error(f"--{name}: {e}")
    finally:
        pc.set_input_home()
    roles = [(n, role) for n, role, _ in names]
    for name in ("workers", "processes", "threads"):
        v = getattr(a, name)
        if v is not None and v < 1:
            ap.error(f"--{name} must be 1 or more")
    if a.max_memory_gb is not None and a.max_memory_gb <= 0:
        ap.error("--max-memory-gb must be more than 0")
    if a.memory_buffer_gb is not None and a.memory_buffer_gb < 0:
        ap.error("--memory-buffer-gb must be 0 or more")
    try:
        pc.settle_crs([(Path(pc.clean_path(getattr(a, n))), w) for n, w in roles])
        l1p = pc.clean_path(a.l1)
        crs, given = layer_crs(l1p) or layer_crs(pc.clean_path(a.final)), bool(layer_crs(l1p))
        bounds = l1_bounds(l1p)
    except Exception as e:
        if not isinstance(pc.cannot_read(e, ""), UserError):          # (no memory, a full disk: not the layers)
            raise
        ap.error(f"cannot read the layers ({e})")
    if crs is None:
        ap.error("neither layer has a coordinate system")
    if bounds is None:
        ap.error("--l1 has no polygons")
    try:                                                      # (before the zone: its message would name a wrong reason)
        working_crs(pc.clean_path(a.final), l1p, a.assume_crs)
        pc.check_degrees("L1 layer", Path(l1p).name, crs, bounds, given)
    except UserError as e:                                     # (a fault of a layer, not of a flag: the lines of any other stop)
        sys.exit(pc.stop_run(e))
    try:
        return pc.resolve_area_crs(a.utm, crs, bounds, a.allow_non_utm, False)
    except UserError as e:
        ap.error(f"--utm: {e}")


def result_problems(res):
    """(reasons why the result must not be used, exit code) of a finished run, for the last line."""
    out = []
    if res and not res.get("geometry_ok", True):
        out.append((EXIT_GEOMETRY, "the saved file has geometry problems (see the geometry check)"))
    if res and not res.get("area_equal", True):
        out.append((EXIT_NOT_EQUAL, res.get("area_text") or "the classes do not add up to L1"))
    if res and not res.get("rules_ok", True):
        out.append((EXIT_RULE, "the saved file breaks a rule (see the rule check)"))
    return [t for _, t in out], out[0][0] if out else 0


def main(argv=None):
    ap = pc.Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--final", help="checked remaining-cane layer (.shp, .gpkg, .geojson or .json)")
    ap.add_argument("--final-layer", default=None, help="layer of the FINAL file when it has several (a GeoPackage)")
    ap.add_argument("--l1", help="L1 layer: area that had cane before this report (.shp, .gpkg, .geojson or .json)")
    ap.add_argument("--l1-layer", default=None, help="layer of the L1 file when it has several (a GeoPackage)")
    ap.add_argument("--out", help="output .shp, .gpkg, .geojson or .json")
    ap.add_argument("--previous", default=None, nargs="+",
                    help="result of the previous report (made by this tool, field predicted): its harvested (82) "
                         "area stays harvested; leave out for the first report. Several earlier reports can be given: the "
                         "harvested area of all of them stays harvested")
    ap.add_argument("--previous-layer", default=None, help="layer of the --previous file when it has several")
    ap.add_argument("--cloud", default=None,
                    help="cloud polygons of this report (every polygon counts): what they cover becomes class 232, "
                         "except area harvested (82) in the previous report, which stays 82; leave out without cloud")
    ap.add_argument("--cloud-layer", default=None, help="layer of the --cloud file when it has several")
    ap.add_argument("--class-field", default=None, metavar="NAME",
                    help="the field with the classes (81, 82, 232) in a layer that has no field 'predicted' (FINAL, L1, a "
                         "previous report, the cloud file, the --check layer)")
    ap.add_argument("--all-harvested", action="store_true",
                    help="an empty --final layer is meant: all cane of L1 is harvested")
    ap.add_argument("--sliver-acres", type=float, default=None,
                    help="harvested pieces touching remaining cane with area <= this many acres become 81, whatever "
                         "--unit is (default 0.2)")
    ap.add_argument("--sliver-area", type=float, default=None,
                    help="the same size in the unit of --unit (default: the same size as 0.2 acres)")
    ap.add_argument("--unit", default="acres",
                    help="unit of the area field and of the result: acres (area_ac, default), hectares (area_ha), "
                         "rai (area_rai), m2 (area_m2) or km2 (area_km2); a list number 1-5 or a name also work")
    ap.add_argument("--no-sliver-rule", action="store_true", help="keep every harvested piece as 82")
    ap.add_argument("--classes", choices=sorted(CLASS_CHOICES), default="both",
                    help="classes to write (both = all: 81, 82 and, with --cloud, 232)")
    ap.add_argument("--utm", default=None, help="projected CRS for areas: 47N, 32647 or EPSG:32647 (default: auto)")
    ap.add_argument("--allow-non-utm", action="store_true", help="accept a projected CRS that is not a UTM zone")
    ap.add_argument("--assume-crs", action="store_true",
                    help="a layer without coordinate system is taken to be in the other layer's system")
    ap.add_argument("--workers", type=int, default=None, help="chunks processed in parallel (default: all cores)")
    ap.add_argument("--processes", type=int, default=None,
                    help="worker processes (default: planned from the memory budget; 1 = threads inside this program)")
    ap.add_argument("--threads", type=int, default=None,
                    help="threads per process (default: planned; processes x threads = parallel chunks)")
    ap.add_argument("--memory-mode", choices=("auto", "desktop", "container"), default="auto",
                    help="auto: container when a cgroup memory limit or MEM_GUARANTEE is set, else desktop")
    ap.add_argument("--max-memory-gb", type=float, default=None,
                    help="memory budget (default: available memory minus the buffer)")
    ap.add_argument("--memory-buffer-gb", type=float, default=None,
                    help="memory kept free (default: 20%% of the available memory, between 0.5 and 1 GB)")
    ap.add_argument("--clean", action="store_true", help="remove the work folder after success")
    ap.add_argument("--summary-line", action="store_true",
                    help="also print the machine-readable SUMMARY key=value lines after the result block")
    ap.add_argument("--check", default=None, metavar="LAYER",
                    help="check a finished layer (81 / 82 / 232), for example after it was edited by hand, against --l1 "
                         "and, when given, --previous and --cloud: gaps, overlaps, rows without a shape, lost harvested "
                         "land. The layer is not changed; a repaired copy is written (--out, default "
                         "<layer>_checked) when something could be repaired")
    ap.add_argument("--check-layer", default=None, help="layer of the --check file when it has several")
    ap.add_argument("--ask", action="store_true", help="question-and-answer mode")
    pc.safe_output()
    a = ap.parse_args(argv)
    a.previous = sort_reports(a.previous or [])
    a.previous, a.previous_older = a.previous[-1] if a.previous else None, a.previous[:-1]
    if a.check:
        return check_main(a, ap)
    pc.start_run("Tool 2 (checked layer to final layer)", __file__, VERSION)
    ask = a.ask or len(sys.argv if argv is None else argv) <= (1 if argv is None else 0)
    common = dict(workers=a.workers, max_memory_gb=a.max_memory_gb, memory_buffer_gb=a.memory_buffer_gb, clean=a.clean,
                  processes=a.processes, threads=a.threads,
                  memory_mode=None if a.memory_mode == "auto" else a.memory_mode)
    if ask:
        res, problems, code = None, [], 0
        try:
            last = load_last_run()
            ans = None
            defaults = dict(final=a.final, l1=a.l1, out=a.out, prev=a.previous, cloud=a.cloud)
            if last and last.get("prev") and not Path(last["prev"]).is_file():
                print(f"The previous report of the last run is not found any more: {last['prev']}. "
                      f"Answer the questions again.\n")
            if last and last.get("cloud") and not Path(last["cloud"]).is_file():
                print(f"The cloud file of the last run is not found any more: {last['cloud']}. "
                      f"Answer the questions again.\n")
            if last and not pc.last_inputs_exist(last, ("final", "l1") + tuple(k for k in ("prev", "cloud")
                                                                               if last.get(k))):
                la = last.get("answers", {})
                defaults = dict(final=a.final or pc._existing(last.get("final")), l1=a.l1 or pc._existing(last.get("l1")),
                                out=last["out"], rule=la.get("rule", True), sliver_acres=la.get("sliver_acres", 0.2),
                                utm=last.get("utm"), unit=pc.unit_of_record(la).key,
                                prev=a.previous or pc._existing(last.get("prev")), last_out=last.get("out"),
                                cloud=a.cloud or pc._existing(last.get("cloud")))
                last = None    # its input files are gone: straight to the questions
            if last:
                describe_last(last)
                la = last.get("answers", {})
                if pc.ask_yes_no("Continue the last run with these settings?", True):
                    ans = dict(final=Path(last["final"]), l1_path=Path(last["l1"]), out=Path(last["out"]),
                               sliver_acres=la.get("sliver_acres", 0.2), rule=la.get("rule", True),
                               utm=pyproj.CRS(last["utm"]), classes=la.get("classes", "both"),
                               allow_non_utm=last.get("allow_non_utm", False), assume_crs=la.get("assume_crs", False),
                               unit=pc.unit_of_record(la), final_layer=last.get("final_layer"),
                               l1_layer=last.get("l1_layer"), prev_layer=last.get("prev_layer"),
                               prev=list(last.get("prev_older") or ()) + path_list(last.get("prev")),
                               cloud=last.get("cloud"), cloud_layer=last.get("cloud_layer"),
                               all_harvested=last.get("all_harvested", False), field=la.get("field"))
                else:
                    epsg = pyproj.CRS(last["utm"]).to_epsg()
                    defaults = dict(final=last["final"], l1=last["l1"], out=last["out"], rule=la.get("rule", True),
                                    sliver_acres=la.get("sliver_acres", 0.2), unit=pc.unit_of_record(la).key,
                                    utm=f"EPSG:{epsg}" if epsg else None, prev=pc._existing(last.get("prev")),
                                    last_out=last.get("out"), cloud=pc._existing(last.get("cloud")))
                    print()
            if ans is None:
                ans = pc.ask_all(interactive, defaults)
            while ans:
                try:
                    res = run(**ans, **common)
                    break
                except DiskSpaceError as e:
                    print(f"\n{e}")
                    if not pc.ask_yes_no("Choose another output path?", True):
                        problems, code = [e], 2
                        break
                    ans["out"] = ask_output(Path(ans["out"]).parent, Path(ans["out"]).stem, {})
        except (KeyboardInterrupt, SystemExit, UserError, Exception) as e:       # no traceback for the analyst
            problems, code = pc.say_stop(e)
        if res:
            problems, code = result_problems(res)
        pc.close_window(res, problems, code)
        return
    if not (a.final and a.l1 and a.out):
        ap.error("--final, --l1 and --out are required (or run without arguments for questions)")
    try:
        utm = _validate_cli(a, ap)
    except (KeyboardInterrupt, Exception) as e:
        sys.exit(pc.stop_run(e))
    unit, sliver, given = pc.cli_size(a.unit, a.sliver_acres, a.sliver_area, "--sliver-acres", "--sliver-area", ap)
    if sliver > pc.LARGE_ACRES and not a.no_sliver_rule:
        print(f"NOTE: {given} is large: harvested pieces up to {pc.size_in_unit(sliver, unit)} that "
              f"touch remaining cane become remaining cane.")
    try:
        res = run(Path(pc.clean_path(a.final)), Path(pc.clean_path(a.l1)), Path(pc.clean_path(a.out)), sliver,
                  not a.no_sliver_rule, utm, a.classes, allow_non_utm=a.allow_non_utm, assume_crs=a.assume_crs,
                  summary_line=a.summary_line, unit=unit, final_layer=a.final_layer, l1_layer=a.l1_layer,
                  prev=[Path(pc.clean_path(p)) for p in a.previous_older + path_list(a.previous)],
                  prev_layer=a.previous_layer, all_harvested=a.all_harvested, field=a.class_field,
                  cloud=Path(pc.clean_path(a.cloud)) if a.cloud else None, cloud_layer=a.cloud_layer, **common)
    except (KeyboardInterrupt, Exception) as e:
        sys.exit(pc.stop_run(e))
    problems, code = result_problems(res)
    if pc.end_run(problems, code):
        sys.exit(code)


if __name__ == "__main__":
    main()
