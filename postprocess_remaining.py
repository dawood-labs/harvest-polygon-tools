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
  7. Output: EPSG:4326, fields predicted (81 / 82) and ONE area field in the --unit: area_ac
     (acres, 3 decimals, default), area_ha, area_rai (1 rai = 1,600 m2), area_m2 or area_km2.
     Pieces below 0.01 m2 (numerical noise) are dropped. All of the work above is done in the
     working CRS (the CRS of L1). For writing, edges longer than 25 m get extra vertices (a straight
     line of a projected CRS is curved in degrees) and the polygons are projected to EPSG:4326; a
     polygon that touches itself (or nearly) can cross itself after the projection: it is rebuilt
     from its own outline on the same ground, split into single polygons where it touched itself.
     Check: the polygons of the SAVED file (counts and areas in the result table) add up to the area
     of the union of L1; a difference above numerical noise (half of the last decimal shown, the
     noise pieces removed and one millionth of the area) is a CHECK. The sum of the rounded area
     column is shown with the change made by the rounding.
  7b. Previous report (optional, --previous; leave it out for the first report): the result of the
     previous report (this tool's output, field predicted). Reports are cumulative, so harvested area
     never goes back to remaining cane: after the sliver rule, every remaining (81) polygon is cut by the
     previous report's harvested (82) polygons and the shared area becomes 82 (the new 82 pieces and the
     82 polygons they touch are dissolved). Previous 82 outside this L1 is not used; other classes of the
     previous report (81, cloud, no data) are not used. Parts narrower than 1 cm on average (two layers
     whose edges do not match exactly) are not moved, so no slivers are made; 81 + 82 stays L1.
  8. Quality gate before writing and a check of the saved file (read back), as in
     preprocess_classified.py: single valid 2D polygons only, no null / empty / zero-area shapes,
     no repeated vertices, no overlaps (same class: dissolved; 81 and 82: 81 wins). Exit code 3
     when a problem is left. Dirty inputs (null, lines, points, Z values, self-intersections,
     multi-parts, overlaps) are accepted: polygon parts only, one NOTE per layer with counts.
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
classification stage; adding or changing the previous report reruns only that step and the writing;
changing only the unit, the classes to write or the output format reruns only the writing. Question
mode always writes both classes (--classes is for flag mode). A run with a new output name reads the
saved stages of the previous run in place (nothing there is changed) when its inputs and stage
settings match. The work folder holds a marker file; the script only ever deletes its own files.

Run without arguments (or with --ask) for a question-and-answer mode; all choices are also
available as flags:
    python postprocess_remaining.py --final qc.shp --l1 l1.shp --out result.shp [--sliver-acres 0.2]
        [--unit acres|hectares|rai|m2|km2] [--sliver-area A] [--final-layer NAME] [--l1-layer NAME]
        [--no-sliver-rule] [--classes both|81|82] [--utm 47N | EPSG:32647] [--allow-non-utm]
        [--assume-crs] [--workers N] [--processes P] [--threads T] [--max-memory-gb G]
        [--memory-buffer-gb B] [--clean] [--summary-line] [--previous prev_result.shp] [--previous-layer NAME]
"""
import argparse
import json
import os
import re
import shutil
import sys
import time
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

CACHE_VERSION = 2                     # bump whenever saved chunk results change meaning
PREV_VERSION = 2                      # bump whenever the previous-report step changes its result
SLIVER_TOLS = 10                      # previous-report step: parts narrower than 10 x tolerance are slivers
WRITE_VERSION = 2                     # bump whenever the writing step changes the saved file
SEGMENT_M = 25.0                      # longest edge (metres) before the projection to EPSG:4326, see densify
FINE_SEGMENT_M = 5.0                  # ... for a polygon that is invalid after the projection, see fix_projected
DEEP_DEG = 1e-8                       # a face point closer than this (degrees, about 1 mm) to the outline is moved
REBUILD_GRIDS = (None, 1e-12, 1e-10)  # noding grids (degrees; None = full precision) tried in turn, see fix_projected
ACRE_M2 = 4046.85642
REMAIN, HARVEST = 81, 82
NOISE_M2 = 0.01                       # pieces below this area are numerical noise, always dropped
TOL_DEG = 8.983152841195215e-09       # default XY tolerance of the model for geographic data
TOL_M = 0.001                         # default XY tolerance of the model for projected data (metres)
BYTES_PER_VERTEX = 400                # planning figure for the overlay work of one chunk
WORKER_BASE_BYTES = pc.WORKER_BASE_BYTES
MARKER = "postprocess_remaining.workfolder"
LOCK = pc.LOCK
CLASS_CHOICES = {"both": (REMAIN, HARVEST), "81": (REMAIN,), "82": (HARVEST,)}
_OURS = re.compile(r"^(manifest\.json|chunks\.bin|clusters\.bin|classified\.bin|classified_prev\.bin|"
                   r"(l1|final)_valid(\.tmp)?\.gpkg(-wal|-shm|-journal)?)(\.tmp)?$")
_CHUNK = re.compile(r"^c\d{6}\.s[12](\.tmp)?$")
_VALID = re.compile(r"^(l1|final)_valid(\.tmp)?\.gpkg(-wal|-shm|-journal)?(\.tmp)?$")
UserError = pc.UserError
DiskSpaceError = pc.DiskSpaceError
tick = pc.tick


# ---------------------------------------------------------------- small helpers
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


def _overlay(op, a, b, tol):
    """op(a, b); on a topology error retry on repaired inputs snapped to a grid of tol / 10."""
    try:
        return op(a, b)
    except shapely.errors.GEOSException:
        return op(shapely.make_valid(a), shapely.make_valid(b), grid_size=tol / 10)


def _union(geoms, tol, snap=False):
    geoms = np.asarray(geoms, dtype=object)
    if len(geoms) == 1 and not snap:
        return geoms[0]
    try:
        return shapely.union_all(geoms, grid_size=tol / 10 if snap else None)
    except shapely.errors.GEOSException:
        return shapely.union_all(shapely.make_valid(geoms), grid_size=tol / 10)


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
    """(xmin, ymin, xmax, ymax) of the features of a layer that have a geometry; None when there are none."""
    _, lb = pc.vector_bounds(path)
    lb = np.asarray(lb).T
    lb = lb[np.isfinite(lb).all(axis=1)] if len(lb) else lb
    if len(lb) == 0:
        return None
    return (lb[:, 0].min(), lb[:, 1].min(), lb[:, 2].max(), lb[:, 3].max())


def working_crs(final_path, l1_path, assume_crs=False):
    """Working CRS = the CRS of L1 (else of FINAL when L1 has none and --assume-crs is given)."""
    lc, fc = layer_crs(l1_path), layer_crs(final_path)
    if lc and fc:
        return pyproj.CRS(lc)
    if not lc and not fc:
        raise UserError("neither the L1 layer nor the FINAL layer has a coordinate system (.prj missing)")
    if not assume_crs:
        which = "L1 layer" if not lc else "FINAL layer"
        raise UserError(f"the {which} has no coordinate system (.prj missing). Add one, or add --assume-crs to "
                        f"treat it as being in the coordinate system of the other layer")
    return pyproj.CRS(lc or fc)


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
    w = shapely.get_num_coordinates(l1).astype(np.int64)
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
    biggest = max(int(w[c].sum()) for c in chunks)
    return chunks, boxes, WORKER_BASE_BYTES + biggest * BYTES_PER_VERTEX


# ---------------------------------------------------------------- stage 1: overlay (runs in workers)
def chunk_overlay(task):
    try:
        return _chunk_overlay(task)
    except MemoryError:
        return "memory"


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
            sel = shapely.dwithin(dp, rm, tol)
        seam_d, seam_r = np.zeros(len(dp), dtype=bool), np.zeros(len(rp), dtype=bool)
        nb = ltree.query(L, predicate="dwithin", distance=tol)
        for j in nb[nb != k]:
            lj = lg[j]
            near = shapely.dwithin(dp, lj, tol) if len(dp) else np.zeros(0, dtype=bool)
            seam_d |= near
            if len(rp):
                seam_r |= shapely.dwithin(rp, lj, tol)
            if shapely.relate_pattern(L, lj, "T********"):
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
                        sel[need] |= shapely.dwithin(dp[need], rjm, tol)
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
           "h_sel": cat(hsel_out, bool), "overlaps": overlaps, "lids": np.asarray(task["lids"], dtype=np.int64)}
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
          "noise_overlay": int((~hk).sum() + (~rk).sum()), "noise_overlay_m2": float(hm2[~hk].sum() + rm2[~rk].sum())}
    h, hl, hs, sel, hm2 = h[hk], hl[hk], hs[hk], sel[hk], hm2[hk]
    r, rl, rs = r[rk], rl[rk], rs[rk]
    absorbed = np.zeros(len(h), dtype=bool)
    st["touching"] = int(sel.sum())
    if sel.any():
        ac = hm2[sel] / ACRE_M2
        st["touching_acres"] = float(ac.sum())
        if task["rule"]:
            small = dbf_value(ac) <= task["sliver_acres"]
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
    tree = STRtree(geoms)
    a, b = tree.query(geoms, predicate="dwithin", distance=tol)
    m = (a < b) & (lids[a] != lids[b])
    a, b = a[m], b[m]
    if len(a) == 0:
        return a, b, np.zeros(0, dtype=bool)

    def rel(ix):
        ga, gb = geoms[a[ix]], geoms[b[ix]]
        return shapely.relate_pattern(ga, gb, "T********") | shapely.relate_pattern(ga, gb, "****1****")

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
        ov = shapely.relate_pattern(g82[i82], g81[i81], "T********")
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
def _class_code(v):
    """82, 81, 232 ... from a class value of any field type (82, 82.0, '82'); None when it is no number."""
    try:
        f = float(str(v).strip())
    except (TypeError, ValueError):
        return None
    return int(f) if np.isfinite(f) and f == int(f) else None


def read_previous(path, wcrs, workers=1, assume_crs=False):
    """Harvested (82) polygons of the previous report in the working CRS: polygon parts only, invalid
    shapes repaired, multi-parts split. Returns (polygons, info) - info: polygon counts, area in acres,
    the other classes found and what was repaired."""
    path = Path(path)
    try:
        info = pc.vector_info(path)
    except Exception as e:
        raise UserError(f"cannot read the previous report {path.name}: {e}")
    names = [str(n) for n in info.get("fields", [])]
    cf = next((n for n in names if n.casefold() == "predicted"), None)
    if cf is None:
        raise UserError(f"the previous report {path.name} has no field 'predicted', so its harvested area (82) "
                        f"cannot be found. Give the result file of the previous report (made by this tool), or "
                        f"leave the previous report out for the first report.")
    try:
        meta, _, wkb, fd = pc.vector_read(path, read_geometry=True, columns=[cf])
    except Exception as e:
        raise UserError(f"cannot read the previous report {path.name}: {str(e).splitlines()[0][:200]}")
    codes = np.array([_class_code(v) for v in fd[0]], dtype=object) if len(fd) else np.zeros(0, dtype=object)
    is82 = np.array([c == HARVEST for c in codes], dtype=bool)
    others = {}
    for c in codes[~is82]:
        if c == REMAIN:
            continue
        k = "no value" if c is None else str(c)
        others[k] = others.get(k, 0) + 1
    crs = meta.get("crs") or ("EPSG:4326" if pc.is_geojson(path) else None)
    if crs is None and not assume_crs:
        raise UserError(f"the previous report {path.name} has no coordinate system (.prj missing). Add one, or add "
                        f"--assume-crs to treat it as being in the coordinate system of L1")
    g, bad = pc.from_wkb_safe(wkb[is82]) if is82.any() else (empty(), 0)
    rep = {"unreadable": bad} if bad else {}
    keep = ~shapely.is_missing(g)
    keep[keep] = ~shapely.is_empty(g[keep])
    if crs and keep.any() and pyproj.CRS(crs) != pyproj.CRS(wcrs):
        g = g.copy()
        g[keep] = pc.project_geoms(g[keep], crs, wcrs, workers)
    g = pc.clean_polygons(g, workers, rep)[0] if len(g) else empty()
    return g, {"rows": int(len(codes)), "rows82": int(is82.sum()), "others": others, "repairs": rep,
               "crs_other": bool(crs) and pyproj.CRS(crs) != pyproj.CRS(wcrs)}


def _real_parts(geoms, tol, wcrs, area_crs):
    """True for the parts that are real area, False for slivers: below NOISE_M2, or on average narrower than
    SLIVER_TOLS x the tolerance (1 cm in metres): such a part comes from two layers whose edges do not
    match exactly (other vertices, a projection round trip), not from a real piece of the field."""
    if len(geoms) == 0:
        return np.zeros(0, dtype=bool)
    per = shapely.length(geoms)
    width = np.divide(2 * shapely.area(geoms), per, out=np.zeros(len(geoms)), where=per > 0)
    return (area_m2(geoms, wcrs, area_crs) >= NOISE_M2) & (width >= SLIVER_TOLS * tol)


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
        if len(prev):    # vertices that only follow a projected line (densified edges) are not real corners
            prev = _vmap(ex, workers, lambda x: shapely.simplify(x, tol, preserve_topology=True), prev)
            bad = ~shapely.is_valid(prev)
            if bad.any():
                prev[bad] = shapely.make_valid(prev[bad])
            prev = pc.polys_only(prev)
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
            ov = np.concatenate(list(ex.map(lambda ix: shapely.relate_pattern(g[a[ix]], prev[b[ix]], "T********"),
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
            pieces = np.concatenate([res[k][1] for k in rows])
            owner = np.repeat(np.arange(len(rows)), [len(res[k][1]) for k in rows])
            ub = _vmap(ex, workers, lambda u: shapely.buffer(u, 2 * SLIVER_TOLS * tol, quad_segs=2), U[rows])
            extra = area_m2(_vmap(ex, workers, lambda x, y: _cut(shapely.difference, x, y, tol), pieces, ub[owner]),
                            wcrs, area_crs)
            bad = extra > NOISE_M2
            st["guard_pieces"], st["guard_acres"] = int(bad.sum()), float(extra[bad].sum()) / ACRE_M2
    finally:
        ex.shutdown()
    changed = {at: r for at, r in zip(hit_at, res) if r is not None}
    new82 = np.concatenate([r[1] for r in changed.values()]) if changed else empty()
    st["prev_changed"], st["prev_pieces"] = len(changed), int(len(new82))
    st["prev_acres_moved"] = float(area_m2(new82, wcrs, area_crs).sum()) / ACRE_M2
    tree82 = STRtree(new82) if len(new82) else None
    acc = {REMAIN: [0, 0.0], HARVEST: [0, 0.0]}
    noise = [0]
    pulled = []
    import pickle

    def dump(fh, wkb, cls, m2):
        ok = m2 >= NOISE_M2
        noise[0] += int((~ok).sum())
        wkb, cls, m2 = wkb[ok], cls[ok], m2[ok]
        for c in (REMAIN, HARVEST):
            acc[c][0] += int((cls == c).sum())
            acc[c][1] += float(m2[cls == c].sum()) / ACRE_M2
        if len(wkb):
            pickle.dump({"wkb": wkb, "cls": cls, "m2": m2}, fh, protocol=4)

    tmp = Path(str(dst) + ".tmp")
    with open(tmp, "wb") as fh:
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
            dump(fh, d["wkb"][keep], d["cls"][keep], d["m2"][keep])
            if rows81:
                g81 = np.concatenate([changed[(ci, row)][0] for row in rows81])
                if len(g81):
                    dump(fh, pc.to_wkb(g81), np.full(len(g81), REMAIN, dtype=np.int32), area_m2(g81, wcrs, area_crs))
        grp = np.concatenate([new82] + pulled) if len(new82) else empty()
        if len(grp):
            g82 = dissolve(grp, np.arange(len(grp), dtype=np.int64), tol, workers, "82", budget)
            dump(fh, pc.to_wkb(g82), np.full(len(g82), HARVEST, dtype=np.int32), area_m2(g82, wcrs, area_crs))
    os.replace(tmp, dst)
    st.update(n81=acc[REMAIN][0], acres81=acc[REMAIN][1], n82=acc[HARVEST][0], acres82=acc[HARVEST][1],
              prev_noise=noise[0])
    return st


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
        for name in ("classified.bin", "classified_prev.bin"):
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


def stage_keys(final_path, l1_path, out, area_crs, a, prev=None):
    """Cache keys: overlay = inputs only; classes = + projection and sliver rule; previous-report step =
    classes + the previous report; write = + classes, output (+ the previous report, only when one is
    given: a run without it keeps the keys of earlier versions). Returns (k1, k2, k3, kp or None)."""
    k1 = {"version": CACHE_VERSION, "final": pc._file_sig(final_path, "l1"), "l1": pc._file_sig(l1_path, "l1"),
          "assume_crs": bool(a["assume_crs"])}
    k2 = {"overlay": pc._hash(k1), "epsg": area_crs.to_epsg() or area_crs.to_wkt(), "rule": bool(a["rule"]),
          "sliver_acres": a["sliver_acres"] if a["rule"] else None}
    k3 = {"version": WRITE_VERSION, "classes": a["classes"], "out": str(Path(out).resolve()),
          "classes_key": pc._hash(k2), "unit": pc.get_unit(a.get("unit")).key}
    kp = None
    if prev is not None:
        kp = {"version": PREV_VERSION, "classes_key": pc._hash(k2), "previous": pc._file_sig(prev, "l1"),
              "assume_crs": bool(a["assume_crs"])}
        k3["previous"] = kp["previous"]
        k3["previous_step"] = pc._hash(kp)          # also changes with PREV_VERSION
    return k1, k2, k3, kp


KEY_NAMES = {"classes": "classes", "classes_key": "classification", "out": "output file", "final": "FINAL file",
             "l1": "L1 file", "assume_crs": "assume coordinate system", "epsg": "projection",
             "rule": "sliver rule", "sliver_acres": "sliver size", "overlay": "overlay stage", "unit": "unit",
             "previous": "previous report", "previous_step": "previous-report step"}


def describe_changes(old, new):
    return pc.describe_changes(old, new, KEY_NAMES)


# ---------------------------------------------------------------- run
def run(final, l1_path, out, sliver_acres=0.2, rule=True, utm=None, classes="both", workers=None,
        max_memory_gb=None, memory_buffer_gb=None, clean=False, allow_non_utm=False, assume_crs=False,
        max_chunk_polygons=None, summary_line=False, processes=None, threads=None, memory_mode=None, unit=None,
        final_layer=None, l1_layer=None, prev=None, prev_layer=None):
    """sliver_acres is the sliver size in acres (the physical size); unit = unit of the area field and of
    everything shown (default acres). prev = the result of the previous report (None for the first
    report): its harvested (82) area stays harvested in this report."""
    final, l1_path, out = Path(final).resolve(), Path(l1_path).resolve(), Path(out).resolve()
    prev = Path(prev).resolve() if prev not in (None, "") else None
    unit = pc.get_unit(unit)
    pc.start_clock()
    if out.suffix.lower() not in pc.VECTOR_EXTS:
        raise UserError("the output must end with .shp, .gpkg, .geojson or .json")
    if not out.parent.is_dir():
        raise UserError(f"output folder does not exist: {out.parent}")
    if not pc.folder_writable(out.parent):
        raise UserError(f"cannot write in the output folder {out.parent}")
    if classes not in CLASS_CHOICES:
        raise UserError("classes must be both, 81 or 82")
    layers = {}
    roles = [(final, "FINAL", "--final-layer", final_layer), (l1_path, "L1", "--l1-layer", l1_layer)]
    if prev is not None:
        if not prev.is_file():
            raise UserError(f"previous report not found: {prev}")
        if prev == out:
            raise UserError(f"the output {out.name} would replace the previous report. Choose another output name: "
                            f"the previous report must stay as it is.")
        if prev in (final, l1_path):
            raise UserError(f"the previous report {prev.name} is the same file as the "
                            f"{'FINAL' if prev == final else 'L1'} layer. Give the result file of the previous report.")
        roles.append((prev, "previous report", "--previous-layer", prev_layer))
    for p, what, flag, lay in roles:
        if p.suffix.lower() not in pc.VECTOR_EXTS:
            raise UserError(f"the {what} layer must be a vector file. {pc.FORMAT_HINT}")
        layers[what] = pc.choose_layer(p, lay, what, flag)
        try:
            pc.vector_info(p)
        except Exception as e:
            raise UserError(f"cannot read the {what} layer {p}: {e}")
    try:                                   # a class field in the checked layer: every polygon is still remaining
        names = [str(n) for n in pc.vector_info(final).get("fields", [])]
        cf = next((n for n in names if n.casefold() == "predicted"), None)
        if cf:
            vals = pc.vector_read(final, read_geometry=False, columns=[cf])[3][0]
            other = [v for v in vals if v is not None and str(v).strip() not in ("81", "81.0", "")]
            if other:
                kinds = sorted({str(v).strip() for v in other})[:5]
                print(f"WARNING: the FINAL layer has a field '{cf}' with {pc.plural(len(other), 'polygon')} that "
                      f"{'is' if len(other) == 1 else 'are'} not 81 (found: {', '.join(kinds)}). This tool takes EVERY "
                      f"polygon of the FINAL layer as remaining cane, whatever that field says. If those polygons "
                      f"are harvested, delete them from the FINAL layer and run again.")
    except UserError:
        raise
    except Exception:
        pass
    wcrs = working_crs(final, l1_path, assume_crs)
    bounds = l1_bounds(l1_path)
    if bounds is None:
        raise UserError("the L1 layer has no polygons")
    lcrs = layer_crs(l1_path) or wcrs
    fcrs = layer_crs(final) or wcrs
    fb = l1_bounds(final)
    pc.check_degrees("L1 layer", l1_path.name, lcrs, bounds, declared=bool(layer_crs(l1_path)))
    if fb is not None:
        pc.check_degrees("FINAL layer", final.name, fcrs, fb, declared=bool(layer_crs(final)))
        pc.check_same_place("FINAL layer", final.name, fcrs, fb, "L1 layer", l1_path.name, lcrs, bounds)
    if prev is not None:
        pcrs = layer_crs(prev) or (wcrs if assume_crs else None)
        if pcrs is None:
            raise UserError(f"the previous report {prev.name} has no coordinate system (.prj missing). Add one, or "
                            f"add --assume-crs to treat it as being in the coordinate system of L1")
        pb = l1_bounds(prev)
        if pb is None:
            raise UserError(f"the previous report {prev.name} has no polygons")
        pc.check_degrees("previous report", prev.name, pcrs, pb, declared=bool(layer_crs(prev)))
        pc.check_same_place("previous report", prev.name, pcrs, pb, "L1 layer", l1_path.name, lcrs, bounds)
    area_crs = pc.resolve_area_crs(utm, lcrs, bounds, allow_non_utm)
    bad = pc.locked_outputs(out)
    if bad:
        raise UserError(f"the output {out.name} is open in another program ({', '.join(bad)}). "
                        f"Close it in ArcMap/QGIS and run again, or choose another output name.")
    ans = {"rule": bool(rule), "sliver_acres": float(sliver_acres), "classes": classes, "assume_crs": bool(assume_crs),
           "unit": unit.key}
    work = out.parent / (out.stem + "_work")
    prev_last = load_last_run()     # read before it is replaced: its work folder may be reusable
    last = {"final": str(final), "l1": str(l1_path), "out": str(out),
            "utm": f"EPSG:{area_crs.to_epsg()}" if area_crs.to_epsg() else area_crs.to_wkt(),
            "work": str(work), "data_work": str(work), "answers": ans, "started": time.strftime("%Y-%m-%d %H:%M:%S"),
            "status": "running", "progress": "starting", "pid": os.getpid(), "allow_non_utm": bool(allow_non_utm),
            "final_layer": layers["FINAL"], "l1_layer": layers["L1"],
            "prev": str(prev) if prev is not None else None, "prev_layer": layers.get("previous report")}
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
                             processes, threads, prev_last, memory_mode, prev)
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
                prev_last=None, memory_mode=None, prev=None):
    k1i, k2i, k3i, kpi = stage_keys(final, l1_path, out, area_crs, ans, prev)
    k1, k2, k3 = pc._hash(k1i), pc._hash(k2i), pc._hash(k3i)
    kp = pc._hash(kpi) if kpi else None
    man_path = work / "manifest.json"
    man = _read_manifest(man_path) if man_path.exists() else None
    if man is None or man.get("k1") != k1:
        if man is not None or any(_OURS.match(f.name) or f.name in ("s1", "s2") for f in work.iterdir()):
            if man is None:
                print("The saved work in this folder cannot be read; everything is recomputed.")
            else:
                older, why = pc.explain_changes(man.get("k1_items"), k1i, KEY_NAMES)
                if older:
                    print("This work folder was made by an older version of the tool; its saved results cannot be "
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
    if man.get("overlay_done"):
        remove_valid_inputs(work)          # left by an older version of the tool
    tol = tolerance_of(wcrs)
    cores, avail, buf, budget, want, mode, rss_at_budget = plan_machine(workers, max_memory_gb, memory_buffer_gb,
                                                                        memory_mode)
    print(f"Machine: {cores} cores, {avail / 1024 ** 3:.1f} GB memory free -> using up to {budget / 1024 ** 3:.1f} GB "
          f"(memory mode: {mode}, {buf / 1024 ** 3:.1f} GB kept free)")
    times, notes = {}, []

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
            and (kp is None or (man.get("kp") == kp and man.get("prev_stats"))):
        print(f"The output {out.name} was already up to date for these settings; nothing was written again.")
        progress("finished (up to date)", "finished")
        shown = man.get("prev_stats") if kp else man["stats"]
        return _finish(shown or man["stats"], man.get("written_stats", {}), ans, out, work, clean, times, notes,
                       area_crs, summary_line)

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
            free = shutil.disk_usage(out.parent).free
            if need + 50 * 1024 ** 2 > free:
                e = DiskSpaceError(f"not enough disk space next to the output: about {need / 1024 ** 3:.2f} GB "
                                   f"needed, {free / 1024 ** 3:.2f} GB free in {out.parent}")
                e.needed, e.free = need, free
                raise e
            progress("reading inputs")
            rl, rf = {}, {}
            l1 = pc.load_l1(l1_path, wcrs, workers=want, report=rl)
            fg = pc.load_l1(final, wcrs, workers=want, report=rf)
            if len(fg) > 1:                  # overlapping checked polygons: dissolved by the overlay (counted only)
                tol_a = pc.NOISE_M2 if not pyproj.CRS(wcrs).is_geographic else pc.min_area_deg(fg)
                k = len(pc._real_overlaps(fg, tol_a))
                if k:
                    rf["overlaps"] = k
            if len(l1) == 0:
                raise UserError("the L1 layer has no usable polygons"
                                + (f" ({pc.report_text(rl)})" if pc.report_text(rl) else ""))
            for what, r in (("L1", rl), ("FINAL", rf)):
                if pc.input_note(what, r):
                    print(f"NOTE: {pc.input_note(what, r)}")
            man["input_notes"] = [x for x in (pc.input_note("L1", rl), pc.input_note("FINAL", rf)) if x]
            stage("read", f"inputs read, reprojected to the working CRS and made valid: {len(l1):,} L1 polygons, "
                          f"{len(fg):,} FINAL polygons")
            if not chunks_bin.exists():
                chunks, boxes, per_worker = plan_chunks(l1, fg, want, budget, max_chunk_polygons)
                pc._save({"chunks": chunks, "boxes": boxes, "per_worker": per_worker, "n_l1": len(l1)}, chunks_bin)
            write_valid(l1v, l1, wcrs, lid=True)
            write_valid(fv, fg, wcrs)
            del l1, fg
        cinfo = pc._load(chunks_bin)
        p, t = show_plan(cinfo)
        s1.mkdir(exist_ok=True)
        tasks = [{"l1": str(l1v), "final": str(fv), "lids": c, "bbox": bx, "tol": tol,
                  "path": str(s1 / f"c{i:06d}.s1")} for i, (c, bx) in enumerate(zip(cinfo["chunks"], cinfo["boxes"]))]
        progress("overlay")
        run_pool(chunk_overlay, tasks, p, t, buf, "overlay", mode, progress)
        pairs = []
        for task in tasks:
            pairs += pc._load(task["path"])["overlaps"]
        pc._save(l1_clusters(l1v, pairs, tol), work / "clusters.bin")
        man["overlay_done"] = True
        pc._write_json(man_path, man)
        remove_valid_inputs(work)          # only stage 1 reads them; a rerun of stage 1 makes them again
        stage("overlay", "stage 1 overlay (clip, erase, touches remaining)")
    elif not have_classes and src is None:
        print("reusing the saved overlay (stage 1)")

    # ---- stage 2: classes, dissolve, areas
    if not have_classes:
        cinfo = pc._load(chunks_bin)
        man["k2"], man["k2_items"] = k2, k2i
        for k in ("k3", "stats", "kp", "kp_items", "prev_stats"):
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
        stage("dissolve", f"dissolve of pieces on L1 seams: {stats['seam_in']:,} pieces -> {stats['seam_out']:,}")
        man["stats"] = stats
        pc._write_json(man_path, man)
        _clean_dir(s2)
    elif classified.parent == work:
        why = []
        if man.get("k3_items") and man.get("k3") != k3:
            old = man["k3_items"]
            skip = ("previous", "previous_step")
            why = pc.explain_changes({k: v for k, v in old.items() if k not in skip},
                                     {k: v for k, v in k3i.items() if k not in skip}, KEY_NAMES)[1]
            if "previous" in old and "previous" in k3i:
                why += pc.explain_changes({"version": 1, "previous": old["previous"]},
                                          {"version": 1, "previous": k3i["previous"]}, KEY_NAMES)[1]
            elif "previous" in k3i:
                why.append("A previous report is now used.")
            elif "previous" in old:
                why.append("No previous report is used now.")
        if why:
            print(" ".join(why) + (" Only the previous-report step and the writing run again."
                                   if kp is not None and man.get("kp") != kp else " Only the last step runs again."))
        print("reusing the saved classes (stage 2)")

    # ---- previous report: its harvested area stays harvested (only when one is given)
    source, stats2 = classified, stats         # stats2: the classes stage alone (saved as such)
    if kp is not None:
        prev_bin = work / "classified_prev.bin"
        if man.get("kp") == kp and prev_bin.exists() and man.get("prev_stats"):
            print("reusing the saved previous-report step")
            stats = man["prev_stats"]
        else:
            progress("previous report")
            pg, pinfo = read_previous(prev, wcrs, want, ans["assume_crs"])
            if pc.input_note("previous report", pinfo["repairs"]):
                print(f"NOTE: {pc.input_note('previous report', pinfo['repairs'])}")
            pst = apply_previous(classified, pg, prev_bin, wcrs, area_crs, tol, want, budget)
            stats = dict(stats, n81=pst["n81"], acres81=pst["acres81"], n82=pst["n82"], acres82=pst["acres82"],
                         noise=stats.get("noise", 0) + pst["prev_noise"],
                         prev=dict({k: v for k, v in pst.items() if k.startswith(("prev_", "guard_"))}, file=str(prev),
                                   rows=pinfo["rows"], rows82=pinfo["rows82"], others=pinfo["others"]))
            man["kp"], man["kp_items"], man["prev_stats"] = kp, kpi, stats
            pc._write_json(man_path, man)
            p = stats["prev"]
            stage("prev", f"previous report: {p['prev_acres_moved']:,.3f} acres of its harvested area were remaining "
                          f"cane in this run and are harvested again ({pc.plural(p['prev_changed'], 'polygon')} cut)")
        source = prev_bin

    # ---- stage 3: write
    progress("writing output")
    wst, written, note = write_output(source, out, wcrs, CLASS_CHOICES[ans["classes"]], want, unit=ans.get("unit"),
                                      area_crs=area_crs)
    stage("write", f"stage 3 write {written}")
    if note:
        notes.append(note)
    if written == out:
        man["k3"], man["k3_items"], man["written_stats"], man["stats"] = k3, k3i, wst, stats2
        man["out_sig"] = pc._file_sig(out, "l1")      # "up to date" only while the file is the one written here
        pc._write_json(man_path, man)
    return _finish(stats, wst, ans, written, work, clean, times, notes, area_crs, summary_line,
                   classified.parent if classified.parent != work else None)


def _finish(stats, wst, ans, written, work, clean, times, notes, area_crs, summary_line, reused_from=None):
    print_summary(stats, wst, ans, out=written, work=work, clean=clean, times=times, notes=notes,
                  total_s=pc.run_seconds(), area_crs=area_crs, summary_line=summary_line, reused_from=reused_from)
    res = dict(stats)
    res.update(written=str(written), written_stats=wst,
               geometry_ok=pc.geometry_ok(wst["geom"]) if wst and wst.get("geom") else True)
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
          "l1_m2_sum": 0.0, "noise_overlay": 0, "noise_overlay_m2": 0.0}
    seam_w, seam_c, seam_l = [], [], []
    nbytes = 0
    for t in tasks:
        d = pc._load(t["path"])
        for k in ("pieces", "touching", "touching_acres", "absorbed", "absorbed_acres", "noise_overlay",
                  "noise_overlay_m2"):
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
    st["l1_overlap_groups"] = len(cl["members"])
    sw = shapely.from_wkb(np.concatenate(seam_w)) if seam_w else empty()
    sc = np.concatenate(seam_c) if seam_c else np.zeros(0, dtype=np.int32)
    sl = np.concatenate(seam_l) if seam_l else np.zeros(0, dtype=np.int64)
    st["seam_in"] = int(len(sw))
    g81 = dissolve(sw[sc == REMAIN], sl[sc == REMAIN], tol, workers, "81", budget)
    g82, l82, st["trimmed_82_pieces"] = trim_harvested(g81, sw[sc == HARVEST], sl[sc == HARVEST], tol)
    g82 = dissolve(g82, l82, tol, workers, "82", budget)
    st["seam_out"] = int(len(g81) + len(g82))
    tmp = work / "classified.bin.tmp"
    acc = {REMAIN: [0, 0.0], HARVEST: [0, 0.0]}
    noise = [0]
    import pickle

    def dump(fh, wkb, cls, m2):
        ok = m2 >= NOISE_M2
        noise[0] += int((~ok).sum())
        wkb, cls, m2 = wkb[ok], cls[ok], m2[ok]
        for c in (REMAIN, HARVEST):
            acc[c][0] += int((cls == c).sum())
            acc[c][1] += float(m2[cls == c].sum()) / ACRE_M2
        if len(wkb):
            pickle.dump({"wkb": wkb, "cls": cls, "m2": m2}, fh, protocol=4)

    with open(tmp, "wb") as fh:
        for t in tasks:
            d = pc._load(t["path"])
            dump(fh, d["fin_wkb"], d["fin_cls"], d["fin_m2"])
        for g, c in ((g81, REMAIN), (g82, HARVEST)):
            if len(g):
                dump(fh, pc.to_wkb(g), np.full(len(g), c, dtype=np.int32), area_m2(g, wcrs, area_crs))
    os.replace(tmp, work / "classified.bin")
    st.update(n81=acc[REMAIN][0], acres81=acc[REMAIN][1], n82=acc[HARVEST][0], acres82=acc[HARVEST][1],
              noise=noise[0])
    return st


def densify(geoms, crs, metres=None):
    """Edges longer than `metres` (default SEGMENT_M) get extra vertices (a geographic CRS: no change).
    A straight edge of the working CRS is a slightly curved line in degrees (measured in a UTM zone at
    mid latitudes: 1.3 mm off the straight line over 466 m, 0.06 mm over 100 m, 0.004 mm over 25 m,
    growing with the square of the length): where one polygon has a long edge and its neighbour has
    vertices along the same line, the two would overlap or leave a gap after the projection to
    EPSG:4326, and a vertex that lies a hair from an edge of its own polygon can end up on the other
    side of it."""
    crs = pyproj.CRS(crs)
    if crs.is_geographic or len(geoms) == 0:
        return geoms
    f = crs.axis_info[0].unit_conversion_factor if crs.axis_info else 1.0
    return shapely.segmentize(geoms, (metres or SEGMENT_M) / (f or 1.0))


def _node_self(lines, grid):
    """Every boundary noded with itself (grid: snap-rounding grid in degrees, None = full precision);
    None where GEOS fails."""
    try:
        return shapely.union(lines, lines, grid_size=grid)
    except shapely.errors.GEOSException:
        out = np.empty(len(lines), dtype=object)
        for k, x in enumerate(lines):
            try:
                out[k] = shapely.union(x, x, grid_size=grid)
            except shapely.errors.GEOSException:
                out[k] = None
        return out


def _union_faces(faces, grid):
    if len(faces) == 1:
        return faces[0]
    try:
        return shapely.coverage_union_all(faces)        # faces of one noded outline share their edges exactly
    except (shapely.errors.GEOSException, AttributeError):
        try:
            return shapely.union_all(faces, grid_size=grid)
        except shapely.errors.GEOSException:
            return None


def _deep_points(faces):
    """A point inside each face, away from its outline: the point GEOS picks inside a polygon can lie
    a hair from the outline (a face with a long thin spike); then the centre of the largest triangle
    of the face is taken (shapely 2.1 or newer)."""
    pts = shapely.point_on_surface(faces)
    near = shapely.distance(pts, shapely.boundary(faces)) < DEEP_DEG
    if near.any() and hasattr(shapely, "constrained_delaunay_triangles"):
        ix = np.flatnonzero(near)
        tri, ti = shapely.get_parts(shapely.constrained_delaunay_triangles(faces[ix]), return_index=True)
        if len(tri):
            order = np.lexsort((-shapely.area(tri), ti))
            first = order[np.r_[True, np.diff(ti[order]) != 0]]
            pts = pts.copy()
            pts[ix[ti[first]]] = shapely.centroid(tri[first])
    return pts


def rebuild_projected(g4, src, src_crs, grid=None):
    """Valid polygons for polygons that became invalid in EPSG:4326 (g4) although they are valid in
    the working CRS (src). Such a polygon touches itself, or nearly (a pinch between two lobes, a
    hairline spike); the projection moves its vertices by rounding amounts and the outline then
    crosses itself. The outline is noded with itself and cut into its faces; a face is kept when a
    point well inside it lies inside the polygon in the working CRS (where the polygon is valid). So
    the result covers the same ground; it is split into single polygons where it only touched itself.
    grid: noding grid in degrees (None = full precision, which keeps near touches apart as they were).
    Returns one array of polygons per input (empty when nothing could be rebuilt)."""
    n = len(g4)
    out = [np.array([], dtype=object) for _ in range(n)]
    if n == 0:
        return out
    noded = _node_self(shapely.boundary(g4), grid)
    have = np.flatnonzero(~shapely.is_missing(noded))
    lines, li = shapely.get_parts(noded[have], return_index=True)
    cuts = np.flatnonzero(np.diff(li)) + 1
    cols = np.array([shapely.polygonize(x) for x in np.split(lines, cuts)], dtype=object)
    faces, fi = shapely.get_parts(cols, return_index=True)
    owner = have[li[np.concatenate([[0], cuts])][fi]] if len(lines) else np.zeros(0, dtype=np.int64)
    m = shapely.get_type_id(faces) == 3
    faces, owner = faces[m], owner[m]
    if len(faces) == 0:
        return out
    pts = _deep_points(faces)
    xy = shapely.get_coordinates(pts)
    x, y = pyproj.Transformer.from_crs(4326, src_crs, always_xy=True).transform(xy[:, 0], xy[:, 1])
    keep = shapely.contains_xy(src[owner], x, y)
    faces, owner = faces[keep], owner[keep]
    order = np.argsort(owner, kind="stable")
    faces, owner = faces[order], owner[order]
    grp = np.split(np.arange(len(faces)), np.flatnonzero(np.diff(owner)) + 1) if len(faces) else []
    if not grp:
        return out
    merged = np.array([_union_faces(faces[x], grid) for x in grp], dtype=object)
    parts, pi = shapely.get_parts(merged, return_index=True)
    m = (shapely.get_type_id(parts) == 3) & ~shapely.is_empty(parts)
    parts, pi = parts[m], pi[m]
    who = owner[[x[0] for x in grp]][pi]                  # sorted: groups are in owner order
    for x in np.split(np.arange(len(parts)), np.flatnonzero(np.diff(who)) + 1):
        if len(x):
            out[who[x[0]]] = parts[x]
    return out


def fix_projected(g4, src, cls, m2, src_crs, area_crs, workers, rep, orig=None):
    """Polygons that the projection to EPSG:4326 made invalid: first projected again from `orig` (the
    polygons before densify) with edges of at most FINE_SEGMENT_M (same polygon, more vertices); those
    still invalid are rebuilt (rebuild_projected) in parallel threads. A rebuilt polygon can become
    several polygons (each gets the class of its source and its own area); parts below NOISE_M2 are
    dropped. Polygons that stay invalid are left to the quality gate. Returns (geoms, classes, m2)."""
    n = len(g4)
    if n == 0:
        return g4, cls, m2
    with ThreadPoolExecutor(max(1, workers)) as ex:
        valid = np.concatenate(list(ex.map(lambda ix: shapely.is_valid(g4[ix]), pc._chunks(n, workers))))
        todo = np.flatnonzero(~valid)
        if len(todo) == 0:
            return g4, cls, m2
        if orig is not None and not pyproj.CRS(src_crs).is_geographic:
            g4, src = g4.copy(), src.copy()
            s2 = densify(orig[todo], src_crs, FINE_SEGMENT_M)
            p2 = pc.project_geoms(s2, src_crs, 4326, workers)
            ok = shapely.is_valid(p2)
            g4[todo[ok]], src[todo] = p2[ok], s2
            todo = todo[~ok]
            if len(todo) == 0:
                return g4, cls, m2
        crs = pyproj.CRS(src_crs)
        f = 1.0 if crs.is_geographic or not crs.axis_info else (crs.axis_info[0].unit_conversion_factor or 1.0)
        noise = 0.0 if crs.is_geographic else NOISE_M2 / f ** 2
        done, best = {}, {}
        for grid in REBUILD_GRIDS:       # full precision first; a grid only where that fails
            k = max(1, min(workers, len(todo) // 20))
            ixs = [ix for ix in np.array_split(todo, k) if len(ix)]
            res = [p for r in ex.map(lambda ix: rebuild_projected(g4[ix], src[ix], src_crs, grid), ixs) for p in r]
            cnt = np.array([len(p) for p in res], dtype=np.int64)
            allp = np.concatenate(res) if cnt.sum() else empty()
            pa = np.bincount(np.repeat(np.arange(len(res)), cnt), shapely.area(pc.project_geoms(allp, 4326, crs)),
                             minlength=len(res)) if len(allp) else np.zeros(len(res))
            sa = shapely.area(src[todo])
            for j, (i, p) in enumerate(zip(todo, res)):  # valid, and the area of the polygon in the working CRS
                if len(p) and shapely.is_valid(p).all():
                    err = abs(pa[j] - sa[j])
                    if err <= noise + 1e-6 * sa[j]:
                        done[int(i)] = p
                    elif int(i) not in best or err < best[int(i)][0]:
                        best[int(i)] = (err, p)
            todo = np.array([i for i in todo if int(i) not in done], dtype=np.int64)
            if len(todo) == 0:
                break
        for i in todo:                   # no grid gave the same area: the closest result
            if int(i) in best:
                done[int(i)] = best[int(i)][1]
    if not done:
        return g4, cls, m2
    bad = np.array(sorted(done), dtype=np.int64)
    res = [done[int(i)] for i in bad]
    cnt = np.ones(n, dtype=np.int64)
    cnt[bad] = [len(p) for p in res]
    rows = np.repeat(np.arange(n), cnt)
    start = np.concatenate([[0], np.cumsum(cnt)[:-1]])
    g, a, new = g4[rows].copy(), m2[rows].copy(), np.zeros(len(rows), dtype=bool)
    for i, p in zip(bad, res):
        s = start[i]
        g[s:s + len(p)] = p
        new[s:s + len(p)] = True
    a[new] = area_m2(g[new], pyproj.CRS(4326), area_crs)
    keep = ~new | (a >= NOISE_M2)
    rep["rebuilt"] = rep.get("rebuilt", 0) + len(bad)
    if (~keep).any():
        rep["rebuilt_noise"] = rep.get("rebuilt_noise", 0) + int((~keep).sum())
    return g[keep], cls[rows][keep], a[keep]


def write_output(classified, out, wcrs, classes, workers, batch=200_000, unit=None, area_crs=None):
    """Write the classes; the area field is in the unit (area_ac, area_ha, ...). Long edges are densified
    and the polygons are projected to EPSG:4326; polygons that the projection made invalid are rebuilt
    on the same ground (fix_projected). Every batch then passes the quality gate (pc.gate) in the form
    it is written; the saved file is read back and checked. The returned counts and areas are those of
    the saved features (exact areas and the sums of the rounded area column)."""
    out = Path(out)
    unit = pc.get_unit(unit)
    tmp = out.with_name(out.stem + "__partial" + out.suffix)
    for x in pc.file_set(tmp, pc.out_exts(out)).values():
        if x.exists():
            x.unlink()
    driver = pc.driver_of(out)
    layer = None if driver == "ESRI Shapefile" else out.stem
    st = {"count": 0, "first": True, REMAIN: [0, 0.0, 0.0, 0.0], HARVEST: [0, 0.0, 0.0, 0.0]}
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
        g = shapely.from_wkb(wkb)
        if to4326:
            src = densify(g, wcrs)
            g4 = pc.project_geoms(src, wcrs, 4326, workers)
            g, cls, m2 = fix_projected(g4, src, cls, m2, wcrs, area_crs or wcrs, workers, repairs, orig=g)
            wkb = pc.to_wkb(g)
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
        for c in (REMAIN, HARVEST):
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
    written, note = pc.install_output(tmp, out)
    res = {"count": st["count"], "n81": st[REMAIN][0], "acres81": st[REMAIN][1], "n82": st[HARVEST][0],
           "acres82": st[HARVEST][1], "unit": unit.key, "col81": st[REMAIN][2], "col82": st[HARVEST][2],
           "saved81": st[REMAIN][3], "saved82": st[HARVEST][3], "repairs": repairs,
           "geom": pc.geometry_check(written)}
    return res, written, note


def _folder_size(p):
    total = 0
    for f in Path(p).rglob("*"):
        try:
            if f.is_file():
                total += f.stat().st_size
        except OSError:
            pass
    return total


def _summary_lines(st, wst, ans):
    unit = pc.unit_of_record(ans)
    f = lambda v: pc.from_acres(v, unit)          # noqa: E731
    w, d = unit.word, unit.decimals
    st = dict(st)
    if wst and "saved81" in wst:                  # the polygons really in the saved file (written classes)
        for c in CLASS_CHOICES[ans["classes"]]:
            st[f"n{c}"], st[f"acres{c}"] = wst[f"n{c}"], wst[f"saved{c}"]
    a81, a82, ul = f(st["acres81"]), f(st["acres82"]), f(st["l1_union_acres"])
    diff = a81 + a82 - ul
    pct = 100 * diff / ul if ul else 0.0
    rule = f"on, <= {pc.size_number(ans['sliver_acres'], unit)} {w}" if ans["rule"] else "off"
    print(f"SUMMARY sliver_rule={rule} harvested_pieces={st['pieces']:,} touching_remaining={st['touching']:,} "
          f"turned_to_81={st['absorbed']:,} ({f(st['absorbed_acres']):,.{d}f} {w}) "
          f"noise_pieces_removed={st['noise_overlay'] + st['noise']:,} "
          f"({f(st['noise_overlay_m2'] / ACRE_M2):.{d + 1}f} {w}) "
          f"overlapping_L1_groups={st['l1_overlap_groups']:,} harvested_pieces_cut_by_81={st['trimmed_82_pieces']:,}")
    print(f"SUMMARY class 81: {st['n81']:,} polygons, {a81:,.{d}f} {w} | class 82: {st['n82']:,} polygons, "
          f"{a82:,.{d}f} {w} | 81 + 82 = {a81 + a82:,.{d}f} {w} | union of L1 = {ul:,.{d}f} {w} | "
          f"difference {diff:,.{d}f} {w} ({pct:.4f} %)")
    p = st.get("prev")
    if p:
        print(f"SUMMARY previous_report={p['file']} harvested_in_previous={p['prev_polys']:,} "
              f"({f(p['prev_acres']):,.{d}f} {w}; on L1 {f(p.get('prev_acres_in', p['prev_acres'])):,.{d}f} {w}) "
              f"new_82_outside_previous={p.get('guard_pieces', 0)} kept_harvested={p['prev_changed']:,} polygons cut, "
              f"{f(p['prev_acres_moved']):,.{d}f} {w} moved from 81 to 82 "
              f"previous_harvested_outside_L1={p['prev_outside']:,}")
    else:
        print("SUMMARY previous_report=none")
    if wst:
        c81, c82 = wst.get("col81", wst["acres81"]), wst.get("col82", wst["acres82"])
        print(f"SUMMARY written ({ans['classes']}): {wst['count']:,} polygons "
              f"(81: {wst['n81']:,}, {c81:,.{d}f} {w}; 82: {wst['n82']:,}, {c82:,.{d}f} {w}; "
              f"sums of the rounded {unit.field})")


def print_summary(st, wst, ans, out=None, work=None, clean=False, times=None, notes=(), total_s=None, area_crs=None,
                  summary_line=False, reused_from=None):
    """NOTE lines, the RESULT block and, with --summary-line, the SUMMARY lines. Lines about reused
    work are printed while the run goes, not repeated here. Areas are held in acres and shown in the
    unit of the run; the area check compares in that unit with the same relative tolerance (0.01 %)."""
    for x in notes or ():
        print(f"NOTE: {x}")
    unit = pc.unit_of_record(ans)
    classes = CLASS_CHOICES[ans["classes"]]
    ul = st["l1_union_acres"]
    count = {REMAIN: st["n81"], HARVEST: st["n82"]}
    area = {REMAIN: st["acres81"], HARVEST: st["acres82"]}
    saved = bool(wst) and "saved81" in wst
    if saved:                                    # the polygons really in the saved file (written classes)
        for c in classes:
            count[c], area[c] = wst[f"n{c}"], wst[f"saved{c}"]
    a81, a82 = area[REMAIN], area[HARVEST]
    diff = a81 + a82 - ul
    pct = 100 * diff / ul if ul else 0.0
    q = 10 ** -unit.decimals                      # last decimal shown, in the unit
    rep = (wst or {}).get("repairs") or {}
    # numerical noise: half of the last decimal shown, the noise pieces removed (each below NOISE_M2) and
    # one millionth of the area (rounding in the overlay and the projection)
    allow = (pc.to_acres(q / 2, unit) + st["noise_overlay_m2"] / ACRE_M2
             + (st.get("noise", 0) + rep.get("rebuilt_noise", 0)) * NOISE_M2 / ACRE_M2 + 1e-6 * ul)
    ok = abs(diff) <= allow if saved else abs(pct) <= 0.01
    n = lambda v: f"{v:,}"          # noqa: E731
    ac = lambda v: pc.area_text(pc.from_acres(v, unit), unit)          # noqa: E731
    share = lambda v: pc.pct_text(v, a81 + a82).rjust(9)              # noqa: E731
    table = [("Class", "Polygons", unit.header, "% of area"),
             ("  81  Remaining cane", n(count[REMAIN]), ac(a81), share(a81)),
             ("  82  Harvested", n(count[HARVEST]), ac(a82), share(a82)),
             ("  Total (81 + 82)", n(count[REMAIN] + count[HARVEST]), ac(a81 + a82), share(a81 + a82))]
    if wst:
        w_sum = sum(wst.get(f"col{c}", wst[f"acres{c}"]) for c in classes)
        exact = pc.from_acres(sum(area[c] for c in classes), unit)
        nw = sum(count[c] for c in classes)
        rnd, most = w_sum - exact, nw * q / 2    # change made by the rounding; the most it can ever be
        if abs(rnd) > q or not ok:
            dec = f"{unit.decimals} decimal{'s' if unit.decimals != 1 else ''}"
            head = (f"adding up the {unit.field} column of the file gives {pc.area_text(w_sum, unit)} {unit.text}; "
                    f"rounding each of the {nw:,} polygons to {dec} changes the total by {rnd:+,.{unit.decimals}f} "
                    f"(never more than {most:,.{unit.decimals}f})")
            if ok:
                table.extend(pc.wrap_rows(f"Note: {head}."))
            else:
                table.extend(pc.wrap_rows(f"CHECK: {head}; the rest, {pc.from_acres(diff, unit):+,.{unit.decimals}f}, "
                                          f"is a real difference from L1, not rounding."))
    check = [("  L1 area", "", ac(ul))]
    if saved:
        check.append(("  Saved file", "", ac(a81 + a82)))
    check.append(("  Difference", "", ac(diff), f"({abs(pct):.4f} %)  {'OK' if ok else 'CHECK'}"))
    if not ok:
        what = "the polygons in the saved file differ" if saved else "81 + 82 differs"
        limit = f"more than numerical noise, {ac(allow)} {unit.text}" if saved else "more than 0.01 %"
        by = f"{pc.from_acres(diff, unit):+,.{unit.decimals}f} {unit.text}"
        check.extend(pc.wrap_rows(f"WARNING: {what} from the area of L1 by {by} ({pct:.4f} %; {limit})."))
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
        if p["prev_polys"] and p["prev_outside"] == p["prev_polys"]:
            rows.extend(pc.wrap_rows("WARNING: no harvested polygon of the previous report lies on this L1. Is it the "
                                     "previous report of the same area?"))
        if p.get("rows82") == 0:
            rows.extend(pc.wrap_rows("WARNING: the previous report has no harvested (82) polygons."))
        if p.get("others"):
            kinds = ", ".join(f"{k}: {v:,}" for k, v in sorted(p["others"].items(), key=lambda kv: str(kv[0])))
            rows.extend(pc.wrap_rows(f"Other classes of the previous report are not used (class: polygons - "
                                     f"{kinds}); only 82 counts as harvested."))
        small.append(("Previous report (its harvested area stays harvested)", rows))
    crs_txt = pc.crs_label(area_crs) if area_crs is not None else "?"
    settings = [("  Sliver rule : " + (f"on, pieces of {size} or smaller" if ans["rule"] else "off"),),
                ("  Previous    : " + (p["file"] if p else "none (first report)"),),
                (f"  Projection  : {crs_txt}",),
                (f"  Unit        : {unit.text} (field {unit.field})",),
                ("  Classes     : " + {"both": "both (81 and 82)", "81": "81 only", "82": "82 only"}[ans["classes"]],)]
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
                                       "rule, the projection, the previous report, the unit, the classes or the "
                                       "output name reuses it. "
                                       "Safe to delete." + big))
    sections = [("", table), ("Area check (remaining + harvested must equal L1)", check)] + small
    if wst and wst.get("geom"):
        sections.append((f"Geometry check (the saved file was read back, {wst['geom'].get('seconds', 0):.1f} s)",
                         pc.geometry_rows(wst["geom"], wst.get("repairs"))))
    sections += [("Settings used", settings), ("Files", files)]
    if total_s is not None:
        names = (("plan", "plan"), ("read", "read"), ("overlay", "overlay"), ("rule", "rule and areas"),
                 ("dissolve", "dissolve"), ("prev", "previous report"), ("write", "write"))
        sections.append(("", [(pc.time_line(times, total_s, names),)]))
    pc.print_result_block("RESULT", sections)
    if summary_line:
        _summary_lines(st, wst, ans)


# ---------------------------------------------------------------- interactive mode
def made_by_this_tool(p):
    p = Path(p)
    if (p.parent / (p.stem + "_work") / MARKER).exists():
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
    final_layer = pc.ask_layer(final, "FINAL layer")
    l1 = pc.ask_text("2) L1 layer (.shp / .gpkg / .geojson)", defaults.get("l1"), pc._file_check(exts, "L1 layer"))
    l1_layer = pc.ask_layer(l1, "L1")
    assume = False
    try:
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
    out = ask_output(final.parent, final.stem + "_harvest_final",
                     pc.output_defaults(defaults.get("out"), defaults.get("final"), final))
    crs = pyproj.CRS(lc or fc)
    bounds = l1_bounds(l1)
    if bounds is None:
        raise UserError("the L1 layer has no polygons")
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
    prev_def, why = defaults.get("prev"), None
    last_out = pc._existing(defaults.get("last_out"))
    if not defaults.get("prev_set") and last_out and Path(last_out).resolve() != Path(out).resolve():
        prev_def, why = last_out, "the result of your last run"     # a new report: the one before is the last output
    elif prev_def and prev_def != "none":
        why = "the previous report of your last run"
    prev, prev_layer = ask_previous(prev_def, out, why)
    classes = "both"                      # question mode always writes both classes (--classes in flag mode)
    print("\nYour answers:")
    fl, ll = (f" (layer {x})" if pc.layer_kw(p) else "" for x, p in ((final_layer, final), (l1_layer, l1)))
    print(f"  FINAL       : {final}{fl}\n  L1 layer    : {l1}{ll}\n  output      : {out}")
    print(f"  projection  : {utm.name} (EPSG:{utm.to_epsg()})")
    print(f"  unit        : {unit.text} (field {unit.field})")
    print(f"  sliver rule : {'pieces <= ' + pc.size_in_unit(sliver, unit) + ' touching remaining -> 81' if rule else 'off'}")
    print(f"  previous    : {prev_text(prev, prev_layer)}")
    choice = pc.ask_start()
    if choice == "cancel":
        print("Cancelled.")
        return None
    if choice == "edit":
        epsg = utm.to_epsg()
        raise pc.EditAnswers(dict(final=str(final), l1=str(l1), out=str(out), rule=rule, sliver_acres=sliver,
                                  unit=unit.key, utm=f"EPSG:{epsg}" if epsg else None,
                                  prev=str(prev) if prev else "none", prev_set=True))
    return dict(final=final, l1_path=l1, out=out, sliver_acres=sliver, rule=rule, utm=utm, classes=classes,
                allow_non_utm=allow, assume_crs=assume, unit=unit, final_layer=final_layer, l1_layer=l1_layer,
                prev=prev, prev_layer=prev_layer)


def prev_text(prev, layer=None):
    if not prev:
        return "none (first report)"
    lay = f" (layer {layer})" if layer and pc.layer_kw(prev) else ""
    return f"{prev}{lay} (its harvested area stays harvested)"


def ask_previous(default, out=None, why=None):
    """Question 7: the result of the previous report (None = the first report). Returns (path, layer)."""
    print("7) Previous report: its harvested (82) area stays harvested in this report.")
    print("   Give the result file of the previous report, or type none for the first report.")
    if default and default != "none" and why:
        print(f"   Enter = {default} ({why}). Type none for the first report.")
    exts = pc.VECTOR_EXTS
    file_ok = pc._file_check(exts, "previous report")

    def check(a):
        if a.strip().lower() in ("none", "no", "n", "-", "0", "first"):
            return "none", None
        p, hint = file_ok(a)
        if hint is None and out is not None and Path(p).resolve() == Path(out).resolve():
            return None, "That is the output of this run. Give the result file of the PREVIOUS report."
        return p, hint
    ans = pc.ask_text("   Previous report result (.shp / .gpkg / .geojson, or none)", default or "none", check)
    if ans == "none":
        return None, None
    return Path(ans), pc.ask_layer(ans, "previous report")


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
    if ans.get("classes", "both") != "both":          # only a flag-mode run can write one class
        print(f"  classes     : {ans['classes']} only")
    extra = f" ({d} of {n} overlay chunks saved)" if n and state != "finished" else ""
    print(f"  status      : {pc.status_text(state, last.get('progress', ''))}{extra}, started {last.get('started', '?')}")


def _validate_cli(a, ap):
    roles = [("final", "FINAL"), ("l1", "L1")] + ([("previous", "previous report")] if a.previous else [])
    for name, what in roles:
        p = Path(pc.clean_path(getattr(a, name)))
        if not p.is_file():
            ap.error(f"--{name}: file not found: {p}")
        if p.suffix.lower() not in pc.VECTOR_EXTS:
            ap.error(f"--{name}: {p.name} is not a vector file. {pc.FORMAT_HINT}")
        try:
            pc.choose_layer(p, getattr(a, name + "_layer"), what, f"--{name}-layer")
        except UserError as e:
            ap.error(f"--{name}: {e}")
    out = Path(pc.clean_path(a.out))
    if out.suffix.lower() not in pc.VECTOR_EXTS:
        ap.error("--out must end with .shp, .gpkg, .geojson or .json")
    if not out.parent.is_dir():
        ap.error(f"--out: folder does not exist: {out.parent}")
    for name in ("workers", "processes", "threads"):
        v = getattr(a, name)
        if v is not None and v < 1:
            ap.error(f"--{name} must be 1 or more")
    if a.max_memory_gb is not None and a.max_memory_gb <= 0:
        ap.error("--max-memory-gb must be more than 0")
    if a.memory_buffer_gb is not None and a.memory_buffer_gb < 0:
        ap.error("--memory-buffer-gb must be 0 or more")
    try:
        l1p = pc.clean_path(a.l1)
        crs = layer_crs(l1p) or layer_crs(pc.clean_path(a.final))
        bounds = l1_bounds(l1p)
    except Exception as e:
        ap.error(f"cannot read the layers ({e})")
    if crs is None:
        ap.error("neither layer has a coordinate system")
    if bounds is None:
        ap.error("--l1 has no polygons")
    try:
        return pc.resolve_area_crs(a.utm, crs, bounds, a.allow_non_utm, warn=False)
    except UserError as e:
        ap.error(f"--utm: {e}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--final", help="checked remaining-cane layer (.shp, .gpkg, .geojson or .json)")
    ap.add_argument("--final-layer", default=None, help="layer of the FINAL file when it has several (a GeoPackage)")
    ap.add_argument("--l1", help="L1 layer: area that had cane before this report (.shp, .gpkg, .geojson or .json)")
    ap.add_argument("--l1-layer", default=None, help="layer of the L1 file when it has several (a GeoPackage)")
    ap.add_argument("--out", help="output .shp, .gpkg, .geojson or .json")
    ap.add_argument("--previous", default=None,
                    help="result of the previous report (made by this tool, field predicted): its harvested (82) "
                         "area stays harvested; leave out for the first report")
    ap.add_argument("--previous-layer", default=None, help="layer of the --previous file when it has several")
    ap.add_argument("--sliver-acres", type=float, default=None,
                    help="harvested pieces touching remaining cane with area <= this many acres become 81, whatever "
                         "--unit is (default 0.2)")
    ap.add_argument("--sliver-area", type=float, default=None,
                    help="the same size in the unit of --unit (default: the same size as 0.2 acres)")
    ap.add_argument("--unit", default="acres",
                    help="unit of the area field and of the result: acres (area_ac, default), hectares (area_ha), "
                         "rai (area_rai), m2 (area_m2) or km2 (area_km2); a list number 1-5 or a name also work")
    ap.add_argument("--no-sliver-rule", action="store_true", help="keep every harvested piece as 82")
    ap.add_argument("--classes", choices=sorted(CLASS_CHOICES), default="both", help="classes to write")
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
    ap.add_argument("--ask", action="store_true", help="question-and-answer mode")
    a = ap.parse_args(argv)
    ask = a.ask or len(sys.argv if argv is None else argv) <= (1 if argv is None else 0)
    common = dict(workers=a.workers, max_memory_gb=a.max_memory_gb, memory_buffer_gb=a.memory_buffer_gb, clean=a.clean,
                  processes=a.processes, threads=a.threads,
                  memory_mode=None if a.memory_mode == "auto" else a.memory_mode)
    if ask:
        try:
            last = load_last_run()
            ans = None
            defaults = dict(final=a.final, l1=a.l1, out=a.out, prev=a.previous)
            if last and last.get("prev") and not Path(last["prev"]).is_file():
                print(f"The previous report of the last run is not found any more: {last['prev']}. "
                      f"Answer the questions again.\n")
            if last and not pc.last_inputs_exist(last, ("final", "l1") + (("prev",) if last.get("prev") else ())):
                la = last.get("answers", {})
                defaults = dict(final=a.final or pc._existing(last.get("final")), l1=a.l1 or pc._existing(last.get("l1")),
                                out=last["out"], rule=la.get("rule", True), sliver_acres=la.get("sliver_acres", 0.2),
                                utm=last.get("utm"), unit=pc.unit_of_record(la).key,
                                prev=a.previous or pc._existing(last.get("prev")), last_out=last.get("out"))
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
                               l1_layer=last.get("l1_layer"), prev=last.get("prev"), prev_layer=last.get("prev_layer"))
                else:
                    epsg = pyproj.CRS(last["utm"]).to_epsg()
                    defaults = dict(final=last["final"], l1=last["l1"], out=last["out"], rule=la.get("rule", True),
                                    sliver_acres=la.get("sliver_acres", 0.2), unit=pc.unit_of_record(la).key,
                                    utm=f"EPSG:{epsg}" if epsg else None, prev=pc._existing(last.get("prev")),
                                    last_out=last.get("out"))
                    print()
            if ans is None:
                ans = pc.ask_all(interactive, defaults)
            while ans:
                try:
                    run(**ans, **common)
                    break
                except DiskSpaceError as e:
                    print(f"\n{e}")
                    if not pc.ask_yes_no("Choose another output path?", True):
                        break
                    ans["out"] = ask_output(Path(ans["out"]).parent, Path(ans["out"]).stem, {})
        except KeyboardInterrupt:
            print("\nStopped.")
        except SystemExit as e:
            print(f"\n{e}" if e.code not in (None, 0) else "\nStopped.")
        except UserError as e:
            print(f"\nERROR: {e}")
        except Exception as e:  # keep the window readable, no traceback for the analyst
            print(f"\nERROR: {type(e).__name__}: {e}")
        try:
            input("\nPress Enter to close")
        except EOFError:
            pass
        return
    if not (a.final and a.l1 and a.out):
        ap.error("--final, --l1 and --out are required (or run without arguments for questions)")
    utm = _validate_cli(a, ap)
    unit, sliver, given = pc.cli_size(a.unit, a.sliver_acres, a.sliver_area, "--sliver-acres", "--sliver-area", ap)
    if sliver > pc.LARGE_ACRES and not a.no_sliver_rule:
        print(f"NOTE: {given} is large: harvested pieces up to {pc.size_in_unit(sliver, unit)} that "
              f"touch remaining cane become remaining cane.")
    try:
        res = run(Path(pc.clean_path(a.final)), Path(pc.clean_path(a.l1)), Path(pc.clean_path(a.out)), sliver,
                  not a.no_sliver_rule, utm, a.classes, allow_non_utm=a.allow_non_utm, assume_crs=a.assume_crs,
                  summary_line=a.summary_line, unit=unit, final_layer=a.final_layer, l1_layer=a.l1_layer,
                  prev=Path(pc.clean_path(a.previous)) if a.previous else None, prev_layer=a.previous_layer,
                  **common)
        if res and not res.get("geometry_ok", True):
            sys.exit(3)                     # the file is written, but the geometry check found a problem
    except UserError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
        sys.exit(130)


if __name__ == "__main__":
    main()
