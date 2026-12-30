"""Fast classified raster -> remaining-cane polygons (one command, tiled, resumable).

Dependencies (one command):
    pip install numpy rasterio shapely pyogrio pyproj          (optional: psutil)
    (or: conda install -c conda-forge numpy rasterio shapely pyogrio pyproj psutil)
Needs shapely >= 2.0.

Steps
  0. Cells at the border of L1 that a clip of the raster along L1 dropped (no class, centre outside L1, a part inside
     it) take the class of the cell beside them (find_edge_cells); --keep-edge-gaps leaves them empty.
  1. Optional majority filter, one pass over the original values (Esri rules).
     Counts: MAJORITY = 3 of 4 (FOUR) or 5 of 8 (EIGHT) neighbours with the same value;
     HALF = 2 of 4 or 4 of 8. The agreeing neighbours must be contiguous: EIGHT = one
     unbroken run around the ring of 8; FOUR = neighbours next to each other in the ring
     N-E-S-W (so N+S or E+W alone never count).
     Raster edge cells: FOUR needs two such adjacent equal neighbours; EIGHT needs three
     contiguous equal neighbours including one along the edge (corner: all three).
     Note on FOUR edge cells, two possible readings of the Esri text:
       a) two equal neighbours that touch each other (used here), or
       b) any two equal neighbours (W+E on a top edge would also count).
     Only the outermost row/column of the raster can differ; not verified against ArcMap.
     HALF tie (two values qualify): the centre is kept. Nodata centres stay nodata and
     nodata never votes; cells outside the raster never match.
  2. cane = (value == --cane-value); other classes are dropped.
  3. Polygonise the cane class (exact cell edges, 4-connectivity, no simplification), in
     blocks of at most BLOCK x BLOCK cells so that cane with many holes stays fast.
  4. Keep the part inside the L1 layer, everything dissolved, split to single parts.
     Result = explode(union(cane cells) intersected with union(L1)). Each block piece is
     clipped to L1 at once; pieces of neighbouring blocks/tiles that share a boundary
     segment (not just a corner) are unioned afterwards. Vertices that the block seams add
     where an L1 edge crosses a seam are removed again, so the result equals a run
     without blocks or tiles.
  5. Area in the chosen projected CRS (default: UTM zone of the data centre); the written
     geometry is never round-tripped through that CRS. Pieces below 0.01 m2 (numerical noise)
     are always removed.
  6. Drop slivers smaller than --min-acres (acres) or --min-area (in --unit); default 0.2 acres,
     the same physical size in every unit. Output: EPSG:4326, fields predicted (81) and ONE area
     field in the --unit: area_ac (acres = m2 / 4046.85642, 3 decimals, default), area_ha
     (hectares, 3), area_rai (rai = 1,600 m2, 3), area_m2 (1) or area_km2 (6).
  7. Quality gate before writing (the features as they are written, in EPSG:4326): every feature
     is one valid 2D Polygon (GEOS rules; repaired ring by ring, multi-parts split, points,
     lines, null, empty and zero-area shapes dropped, repeated consecutive vertices removed) and
     no two polygons share area (they would be dissolved into one). The saved file is then read
     back and checked again; the RESULT block shows the counts (exit code 3 when a problem is left).
Inputs and output: Shapefile (.shp), GeoPackage (.gpkg) or GeoJSON (.geojson / .json). A GeoJSON
file without a crs member is EPSG:4326 (RFC 7946). A GeoPackage with several layers: the only
polygon layer is used, else --l1-layer NAME (question mode lists the layers). Dirty L1 polygons
(null, lines, points, Z values, self-intersections, multi-parts) are accepted: the polygon parts are
used and a NOTE counts what was repaired or ignored. GeoJSON output: exterior rings counter-
clockwise (RFC 7946 order), coordinates written with 17 significant digits (not rounded).

How it scales: the machine (cores, free memory) is read first. Memory budget = available memory
minus a buffer of 20 % of it (at least 0.5 GB, at most 1 GB); --max-memory-gb / --memory-buffer-gb
override. Memory mode (printed in the plan line): "container" when a cgroup memory limit or
MEM_GUARANTEE is set - strict planning (2 x the measured worst case per cell), new tiles wait while
free memory is below the buffer, because going over the limit kills the run; "desktop" (Windows,
macOS, plain Linux) - the measured memory plus a modest margin, new tiles wait only below 0.3 GB free
and never long, because a shortage there means paging; a rare heavy tile is split in 4 and retried.
Layout: P worker processes x T threads (P x T = parallel tiles, all cores by default). Every process
costs about 200 MB of its own, so as many processes as the budget comfortably holds are used and the
remaining cores run as threads (down to 1 process x N threads = threads inside this program, nothing
spawned, on small budgets). Every thread opens the raster and its part of L1 itself. --workers sets
the number of parallel tiles; --processes / --threads fix the layout. The raster is processed tile by
tile (window reads only, one-cell halo for the filter). Finished tiles are saved in
<output stem>_work/ so an interrupted run resumes where it stopped; a run with a new output
name reads the saved tiles of the previous run in place when its inputs and tile settings match.
Each stage deletes its inputs only after its own result is saved, and the output is written under a
temporary name and swapped in at the end. The prepared L1 (reprojected, repaired) is kept in a cache folder in the user's home
(.preprocess_classified/l1_prepared, at most 2 GB, least recently used first out; only files this
tool created are deleted) so the next report date with the same L1 skips that step. Shapefile output
is limited to 2 GB by the format; use .gpkg for very large results. The work folder holds a marker
file; the script only ever deletes its own files. The end of a run prints a RESULT block; add
--summary-line for the old one-line "SUMMARY key=value" output for scripts.

Run without arguments (or with --ask) for a question-and-answer mode; all choices are also
available as flags for unattended runs:
    python preprocess_classified.py --raster in.tif --l1 l1.shp --out out.shp [--min-acres 0.2]
        [--unit acres|hectares|rai|m2|km2] [--min-area A] [--l1-layer NAME]
        [--utm 47N | EPSG:32647] [--allow-non-utm] [--assume-l1-crs] [--cane-value 1] [--nodata 0]
        [--keep-edge-gaps] [--workers N] [--processes P] [--threads T] [--memory-mode auto|desktop|container]
        [--keep-slivers] [--no-filter] [--neighbors 4|8] [--majority-threshold majority|half]
        [--max-memory-gb G] [--memory-buffer-gb G] [--tile-size T] [--clean] [--summary-line]
In question mode the output is asked as folder, name and format (1 shapefile, 2 GeoPackage,
3 GeoJSON); the unit is asked after the projection. Changing only the unit, the sliver size, the
projection, the output name or format reruns only the last step.
"""
import argparse
import codecs
import contextlib
import errno
import filecmp
import functools
import hashlib
import importlib
import json
import math
import mmap
import multiprocessing
import os
import pickle
import platform
import re
import shutil
import sqlite3
import struct
import sys
import tempfile
import threading
import time
import traceback
import warnings
import zipfile
import zlib
from bisect import bisect_left
from collections import deque
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, wait
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from urllib.parse import unquote, urlparse

_PIP = {"numpy": "numpy", "rasterio": "rasterio", "shapely": "shapely",
        "pyogrio": "pyogrio", "pyproj": "pyproj"}
for _mod, _pkg in _PIP.items():
    try:
        importlib.import_module(_mod)
    except ImportError:
        sys.exit(f"ERROR: python package '{_pkg}' is missing. Install it with: "
                 f"pip install {_pkg}   (or: conda install -c conda-forge {_pkg})")

import numpy as np  # noqa: E402
import pyogrio  # noqa: E402
import pyogrio.raw  # noqa: E402
import pyproj  # noqa: E402
import pyproj.aoi  # noqa: E402
import pyproj.database  # noqa: E402
import pyproj.enums  # noqa: E402
import rasterio  # noqa: E402
import shapely  # noqa: E402
from rasterio import features  # noqa: E402
from rasterio.enums import Interleaving, MaskFlags  # noqa: E402
from rasterio.windows import Window  # noqa: E402
from shapely import STRtree  # noqa: E402

if int(shapely.__version__.split(".")[0]) < 2:
    sys.exit("ERROR: shapely >= 2.0 is required (pip install -U shapely)")
# polygonising an in-memory mask has no georeference by design (global filter: thread-safe)
warnings.filterwarnings("ignore", category=rasterio.errors.NotGeoreferencedWarning)

VERSION = 18                          # of the tool set: the same number in all three scripts (say_version compares them)
CACHE_VERSION = 8                     # bump whenever saved tiles/merge results change meaning


def code_print(*files):
    """Fingerprint of the program text (this file and the given ones; line ends do not count) and of the libraries that
    make the shapes. It is part of the name of all saved work: work saved by any other code is never used again."""
    h = hashlib.sha1("|".join([shapely.__version__, shapely.geos_version_string, rasterio.__version__, pyogrio.__version__,
                               pyproj.__version__, np.__version__]).encode())
    for f in (__file__, *files):
        try:
            h.update(b"\0" + Path(f).read_bytes().replace(b"\r\n", b"\n"))
        except OSError:                                    # (no program text beside the running program)
            h.update(f"\0{Path(f).name} {VERSION}".encode())
    return h.hexdigest()[:16]


CODE_PRINT = code_print()             # of the code that is running (read once, when the program starts)
ACRE_M2 = 4046.85642
PREDICTED = 81
FINAL_GROUP_BYTES = 32 * 1024 ** 2   # final stage works on groups of about this much WKB (main process memory)
SHP_WARN_BYTES = int(1.5 * 1024 ** 3)  # estimated result size above which a shapefile output gets a NOTE
NOISE_M2 = 0.01                       # pieces below this area are numerical noise, always dropped
EDGE_FILE = "edge_cells.npy"           # in the work folder: the border cells that got the class of the cell beside them
BLOCK = int(os.environ.get("PREPROCESS_TEST_BLOCK", 512))   # largest block polygonised in one call (cells)
BASE_FALLBACK_BYTES = (320 if os.name == "nt" else 220) * 1024 ** 2   # when the own memory cannot be read


def process_rss():
    """Resident memory of this process in bytes (psutil, else the Windows API, else /proc), or None."""
    try:
        import psutil
        return int(psutil.Process().memory_info().rss)
    except Exception:
        pass
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class PMC(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                            ("PeakPagefileUsage", ctypes.c_size_t)]
            pmc = PMC()
            pmc.cb = ctypes.sizeof(PMC)
            k = ctypes.windll.kernel32
            k.GetCurrentProcess.restype = wintypes.HANDLE
            if ctypes.windll.psapi.GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
                return int(pmc.WorkingSetSize)
        except Exception:
            pass
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) * 1024
    except Exception:
        pass
    return None


def _measured_base():
    """Memory of one worker process = this process right after loading the libraries (every spawned
    worker loads the same ones), +15 %. Resident memory counts the shared library pages in full for
    every process: on Linux some of them are really shared, on Windows hardly any, so this errs on
    the safe side."""
    m = process_rss()
    return int(max(m * 1.15, 150 * 1024 ** 2)) if m else BASE_FALLBACK_BYTES


WORKER_BASE_BYTES = _measured_base()   # per worker process: interpreter + numpy, GDAL, GEOS, PROJ (measured)
TASK_BASE_BYTES = 32 * 1024 ** 2      # per tile task besides its cells: L1 part, trees, buffers
DESKTOP_HOLD_BYTES = int(0.3 * 1024 ** 3)   # desktop mode: hold new tasks only below this much free memory
DESKTOP_HOLD_MAX_S = 10.0             # ... and never longer than this per task
MARKER = "preprocess_classified.workfolder"
LOW_MEMORY_NOTE = ("Free memory is low: closing other programs (QGIS, browser tabs) lets the tool use more "
                   "cores at full speed.")


def memory_note(explicit_budget, procs):
    """NOTE when the planner used fewer worker processes than parallel tasks because of memory."""
    if explicit_budget:
        return (f"The memory budget holds {plural(procs, 'worker process', 'worker processes')}; the other "
                f"tasks run as threads (a larger --max-memory-gb allows more processes).")
    return LOW_MEMORY_NOTE


LOCK = "run.lock"
SHP_SIDECARS = (".shp", ".shx", ".dbf", ".prj", ".cpg", ".sbn", ".sbx", ".qix", ".fbn", ".fbx",
                ".ain", ".aih", ".atx", ".ixs", ".mxs", ".shp.xml")
GPKG_SIDECARS = (".gpkg", ".gpkg-wal", ".gpkg-shm", ".gpkg-journal")
L1_SIG = {".shp": (".shp", ".shx", ".dbf", ".prj", ".cpg"), ".gpkg": (".gpkg", ".gpkg-wal", ".gpkg-shm"),
          ".geojson": (".geojson",), ".json": (".json",)}
NON_UTM_NOTE = ("Areas are exact only in an equal-area or local UTM projection; in other projected "
                "systems (e.g. Web Mercator EPSG:3857) acres can be badly wrong.")
_T0 = [time.time()]
_TILE_RE = re.compile(r"^\d+_\d+_\d+_\d+\.(edge|fin)(\.tmp)?$")


class UserError(Exception):
    """A problem the user can fix (shown without a traceback)."""


class DiskSpaceError(UserError):
    pass


class TileStopped(Exception):
    """Raised inside a tile task when the run is being stopped (Ctrl+C)."""


_STOP = threading.Event()   # set when the run stops: tile threads of this process end at the next block


_START = [time.time()]   # start of the run clock (moved forward by the time spent on questions)


def start_clock():
    _T0[0] = _START[0] = time.time()


def pause_clock(seconds):
    """Leave `seconds` (time spent waiting for an answer) out of the stage times and the total."""
    _T0[0] += seconds
    _START[0] += seconds


def run_seconds():
    return time.time() - _START[0]


def asked(fn, *args):
    """Call a question function; the time the user needs to answer is not counted as run time."""
    t = time.time()
    try:
        return fn(*args)
    finally:
        pause_clock(time.time() - t)


def tick(msg):
    """Print a progress line with the seconds since the previous one; returns those seconds."""
    now = time.time()
    dt = now - _T0[0]
    print(f"[{dt:7.1f}s] {msg}", flush=True)
    _T0[0] = now
    return dt


def acres_text(v):
    """Acres with 3 decimals and thousands separators; never a negative zero."""
    return f"{round(float(v), 3) + 0.0:,.3f}"


# ---------------------------------------------------------------- units of area
class Unit:
    """One unit of area. key: stored in records and cache keys; name: shown in the list; text: used in
    sentences; short: short code; field: output attribute; m2: square metres per unit; decimals: of the
    output values; header: column header of the result tables; forms: extra accepted spellings."""

    def __init__(self, key, name, text, short, field, m2, decimals, header, forms=()):
        self.key, self.name, self.text, self.short, self.field = key, name, text, short, field
        self.m2, self.decimals, self.header, self.forms = float(m2), int(decimals), header, tuple(forms)

    @property
    def word(self):
        """The unit inside a table row: the text when short, else the short code ('m2', 'km2')."""
        return self.text if len(self.text) <= 8 else self.short

    def __repr__(self):
        return f"Unit({self.key})"


#            key         list name            sentence text        short  field       m2 per unit  dec  column header
UNITS = (Unit("acres", "Acres", "acres", "ac", "area_ac", ACRE_M2, 3, "Acres", ("acre",)),
         Unit("hectares", "Hectares", "hectares", "ha", "area_ha", 10_000, 3, "Hectares", ("hectare", "hectar")),
         Unit("rai", "Rai (Thailand)", "rai", "rai", "area_rai", 1_600, 3, "Rai", ("rais",)),
         Unit("m2", "Square metres", "square metres", "m2", "area_m2", 1, 1, "Square metres",
              ("sqm", "square meter", "square meters", "square metre", "meters", "metres", "meter", "metre")),
         Unit("km2", "Square kilometres", "square kilometres", "km2", "area_km2", 1_000_000, 6, "Sq km",
              ("sqkm", "square kilometer", "square kilometers", "square kilometre")))
UNIT_BY_KEY = {u.key: u for u in UNITS}
ACRES = UNIT_BY_KEY["acres"]
UNIT_HINT = (f"Type a number from 1 to {len(UNITS)} or a unit name, e.g. "
             + ", ".join(u.text for u in UNITS[:3]) + ".")


def _unit_norm(text):
    """Lower case, no punctuation or spaces; a superscript two counts as 2."""
    t = str(text).strip().lower().replace("\u00b2", "2")
    return re.sub(r"[\s.\-_()]+", "", t)


def _unit_sound(t):
    """A rough sound-alike form for spelling mistakes: k/q -> c, y -> i, no doubled letters."""
    t = t.replace("ck", "c").replace("k", "c").replace("q", "c").replace("y", "i").replace("ph", "f")
    return re.sub(r"(.)\1+", r"\1", t)


def _unit_forms():
    forms = {}
    for i, u in enumerate(UNITS, 1):
        for f in (str(i), u.key, u.name, u.text, u.short, u.header, u.name.split(" (")[0]) + u.forms:
            forms.setdefault(_unit_norm(f), u)
    return forms


def parse_unit(text):
    """Read a unit answer: (unit, None, None) for a list number or a known spelling (any case, spaces
    and dots ignored); (None, unit, None) when the text only looks like a unit name (a spelling
    mistake: ask before using it); (None, None, hint) when nothing is close."""
    if isinstance(text, Unit):
        return text, None, None
    forms = _unit_forms()
    t = _unit_norm(text or "")
    if t in forms:
        return forms[t], None, None
    if not t or t.isdigit() or not re.search(r"[a-z]", t):
        return None, None, UNIT_HINT
    import difflib
    best, score = None, 0.0
    for f, u in forms.items():
        if f.isdigit():
            continue
        s = max(difflib.SequenceMatcher(None, t, f).ratio(),
                difflib.SequenceMatcher(None, _unit_sound(t), _unit_sound(f)).ratio())
        if s > score:
            best, score = u, s
    if best is not None and score >= 0.6:
        return None, best, None
    return None, None, UNIT_HINT


def get_unit(u):
    """A Unit from a Unit, a key or any accepted spelling; None / '' = acres. Raises UserError otherwise."""
    if u is None or (isinstance(u, str) and not u.strip()):
        return ACRES
    unit, guess, hint = parse_unit(u)
    if unit is not None:
        return unit
    if guess is not None:
        raise UserError(f"unit '{u}' is not known. Did you mean {guess.text}? ({UNIT_HINT})")
    raise UserError(f"unit '{u}' is not known. {UNIT_HINT}")


def unit_of_record(d):
    """The unit stored in a last-run record or cache key; records written before units existed = acres."""
    try:
        return get_unit((d or {}).get("unit"))
    except UserError:
        return ACRES


def from_acres(v, unit):
    """Acres -> the unit (acres are returned unchanged, bit for bit)."""
    return float(v) if unit.key == "acres" else float(v) * ACRE_M2 / unit.m2


def to_acres(v, unit):
    """The unit -> acres (acres are returned unchanged, bit for bit)."""
    return float(v) if unit.key == "acres" else float(v) * unit.m2 / ACRE_M2


def area_text(v, unit):
    """A total in the unit with its decimals and thousands separators; never a negative zero."""
    return f"{round(float(v), unit.decimals) + 0.0:,.{unit.decimals}f}"


def size_text(v, unit):
    """A size setting in the unit, short: rounded to the unit's decimals, trailing zeros removed
    (0.2, 0.081, 809.4); a small value that would round to 0 keeps 3 significant digits."""
    v = float(v)
    r = round(v, unit.decimals)
    if r == 0 and v > 0:
        return f"{v:.3g}"
    s = f"{r:.{unit.decimals}f}".rstrip("0").rstrip(".") if unit.decimals else f"{r:.0f}"
    return s or "0"


def size_number(acres, unit):
    """A size setting held in acres as a number in the unit. Acres keep their usual text (0.2, 7.0)
    unless they have more than 3 decimals."""
    if unit.key == "acres" and round(float(acres), 3) == float(acres):
        return str(acres)
    return size_text(from_acres(acres, unit), unit)


def size_in_unit(acres, unit):
    """A size setting held in acres, shown in the unit: '0.2 acres', '0.081 hectares'."""
    return f"{size_number(acres, unit)} {unit.text}"


def size_default_text(acres, unit):
    """Default of a size question: '0.2' in acres; '0.081 = 0.2 acres' in other units."""
    if unit.key == "acres":
        return size_number(acres, unit)
    return f"{size_text(from_acres(acres, unit), unit)} = {size_number(acres, ACRES)} acres"


def pct_text(part, whole):
    """Share in % with one decimal ('100.0', '4.5'); never '-0.0'; '-' when the whole is 0."""
    if not whole or whole <= 0:
        return "-"
    return f"{max(round(100.0 * float(part) / float(whole), 1), 0.0) + 0.0:.1f}"


def unit_list_lines():
    """The numbered list of units, three per line."""
    cells = [f"{i}) {u.name}" for i, u in enumerate(UNITS, 1)]
    return ["   " + "".join(c.ljust(20) for c in cells[k:k + 3]).rstrip() for k in range(0, len(cells), 3)]


def ask_unit(label, default=None):
    """'N) Unit for areas:' with the list; any accepted spelling; a likely spelling mistake is confirmed
    ('Did you mean Hectares? [Y/n]'); anything else is asked again with a hint. Returns a Unit."""
    default = unit_of_record({"unit": default.key if isinstance(default, Unit) else default})
    print(f"{label} Unit for areas:")
    for line in unit_list_lines():
        print(line)

    def check(a):
        unit, guess, hint = parse_unit(a)
        if unit is not None:
            return unit, None
        if guess is not None:
            if ask_yes_no(f"   Did you mean {guess.name}?", True):
                return guess, None
            return None, UNIT_HINT
        return None, hint
    return ask_text("   Choose a number or type the name", str(UNITS.index(default) + 1), check)


def area_check(unit, warning):
    """A size question in the unit: (size in acres, None) or (None, hint). Above LARGE_ACRES (the same
    physical size in every unit) warning(text) is asked first; text = the typed size with the unit."""
    def check(a):
        v, hint = parse_acres(a)
        if hint is not None:
            return None, hint
        ac = to_acres(v, unit)
        if ac > LARGE_ACRES and not ask_yes_no(warning(f"{v:g} {unit.text}"), False):
            return None, "Type a smaller size."
        return ac, None
    return check


def ask_size(question, unit, default_acres, warning, tail=""):
    """Ask a size in the unit; Enter keeps default_acres exactly (the same physical size). Returns acres."""
    dtext = size_default_text(default_acres, unit)
    check = area_check(unit, warning)

    def chk(a):
        if a.strip() == dtext:
            return float(default_acres), None
        return check(a)
    return ask_text(f"{question} in {unit.text}{tail}", dtext, chk)


def plural(n, one, many=None):
    """'1 piece' / '3 pieces' (n printed with thousands separators)."""
    return f"{n:,} {one if n == 1 else (many or one + 's')}"


def crs_label(crs):
    """'WGS 84 / UTM zone 36N (EPSG:32636)' (the name alone when there is no EPSG code)."""
    try:
        c = pyproj.CRS(crs)
    except Exception:
        return str(crs)
    return c.name + (f" (EPSG:{c.to_epsg()})" if c.to_epsg() else "")


def status_text(state, progress):
    """'finished' / 'interrupted, 3 of 42 tiles done' - the status word is never repeated."""
    progress = (progress or "").strip()
    if not progress or progress == state:
        return state
    if progress.startswith(state):
        return progress
    return f"{state}, {progress}"


RESULT_WIDTH = 80


def _words(text):
    return len(text.split())


def wrap_line(line, width=RESULT_WIDTH):
    """One logical line wrapped once to `width`.

    Breaks fall at spaces or path separators ("/", "\\"); a line with " | " items (the Time line)
    breaks only after a "|". The next lines are indented to the text after 'Label : ' (or two more
    than the line's own indent; a line that is itself indented by 4 or more keeps that indent). A
    last line of one or two words takes words from the line above when that line keeps at least
    three. Short lines are returned unchanged."""
    if len(line) <= width:
        return [line]
    lead = len(line) - len(line.lstrip(" "))
    m = re.match(r"^(\s*\S[^:]{0,20}: )", line)
    ind = " " * (len(m.group(1)) if m else (lead if lead >= 4 else lead + 2))
    if " | " in line:
        tokens = re.findall(r".*?\| |.+$", line)
    else:
        tokens = re.findall(r"[^ /\\]*[ /\\]|[^ /\\]+$", line)
    lines = [[]]
    for t in tokens:
        cur = lines[-1]
        text = ("" if len(lines) == 1 else ind) + "".join(cur) + t.rstrip()
        if cur and "".join(cur).strip() and len(text) > width:
            lines.append([t.lstrip(" ")])
        else:
            cur.append(t)

    def render(k, toks):
        return (("" if k == 0 else ind) + "".join(toks)).rstrip()
    while len(lines) >= 2 and _words(render(len(lines) - 1, lines[-1])) < 3 and len(lines[-2]) > 1 \
            and lines[-2][-1].endswith(" "):          # whole words or items only, never a piece of a path
        moved = [lines[-2][-1].lstrip(" ")] + lines[-1]
        if len(render(len(lines) - 1, moved)) > width or _words(render(len(lines) - 2, lines[-2][:-1])) < 3:
            break
        lines[-2], lines[-1] = lines[-2][:-1], moved
    return [render(k, toks) for k, toks in enumerate(lines)]


def print_result_block(title, sections):
    """Print a titled block (ASCII, aligned). sections = [(heading, rows)]; a row is a tuple of strings.
    Rows with 2+ cells are aligned in columns (first cell left, the next two right-aligned, any further
    cell left as free text); a row with one cell is printed as it is. An empty heading prints no
    heading line. Shared look for the end-of-run summary of the tools in this folder."""
    wid = [0, 0, 0]
    for _, rows in sections:
        for r in rows:
            if len(r) > 1:
                for i in range(min(len(r), 3)):
                    wid[i] = max(wid[i], len(r[i]))
    lines = []
    for heading, rows in sections:
        if lines:
            lines.append("")
        if heading:
            lines.extend(wrap_line(heading, RESULT_WIDTH))
        for r in rows:
            if len(r) == 1:
                lines.extend(wrap_line(r[0], RESULT_WIDTH))
                continue
            cells = [r[0].ljust(wid[0])] + [c.rjust(wid[i]) for i, c in enumerate(r[1:3], 1)]
            line = "  ".join(cells) + "".join("  " + c for c in r[3:])
            lines.append(line.rstrip())
    width = RESULT_WIDTH
    head = f" {title} "
    print("=" * ((width - len(head)) // 2) + head + "=" * (width - len(head) - (width - len(head)) // 2))
    print("\n".join(lines))
    print("=" * width, flush=True)


def wrap_rows(text, width=None):
    """A sentence as one result-block row (two spaces indent); the block wraps it once, with the next
    lines indented by four (or to the text after 'Label: ')."""
    return [("  " + text,)]


def cache_rows(label, folder, size, sentence):
    """'  Cache  : <folder> (<size>)' and the sentence as its own paragraph below; when the size does
    not fit next to the folder it starts the sentence's paragraph instead."""
    first = f"  {label} : {folder} ({size})"
    if len(first) <= RESULT_WIDTH:
        return [(first,), ("           " + sentence,)]
    return [(f"  {label} : {folder}",), (f"           ({size}) " + sentence,)]


def human_size(n):
    """1,234 B / 12.3 KB / 72.5 MB / 1.2 GB"""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:,.0f} {unit}" if unit == "B" else f"{n:,.1f} {unit}"
        n /= 1024


# ---------------------------------------------------------------- machine
def n_cpus():
    """Usable cores (affinity where available, cgroup quota if present, else cpu_count)."""
    try:
        n = len(os.sched_getaffinity(0))
    except AttributeError:
        n = os.cpu_count() or 1
    try:
        q, p = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        if q != "max":
            n = min(n, max(1, int(int(q) / int(p))))
    except Exception:
        pass
    if os.name == "nt":
        n = min(n, 61)   # ProcessPoolExecutor limit on Windows
    return max(1, n)


def _read_int(path):
    try:
        t = Path(path).read_text().strip()
        return None if t == "max" else int(t)
    except Exception:
        return None


def _cgroup_stat(path, key):
    try:
        for line in Path(path).read_text().splitlines():
            k, v = line.split()
            if k == key:
                return int(v)
    except Exception:
        pass
    return None


def memory_status():
    """(available, total) memory in bytes.

    available = the smallest of: MemAvailable (psutil / OS call), cgroup memory limit minus the
    cgroup's non-reclaimable (anonymous) usage, and MEM_GUARANTEE (bytes, if set) minus that usage.
    """
    avail = total = None
    try:
        import psutil
        vm = psutil.virtual_memory()
        avail, total = int(vm.available), int(vm.total)
    except Exception:
        pass
    if avail is None and os.name == "nt":
        try:
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]
            ms = MS()
            ms.dwLength = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
            avail, total = int(ms.ullAvailPhys), int(ms.ullTotalPhys)
        except Exception:
            pass
    if avail is None:
        try:
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemAvailable:"):
                    avail = int(line.split()[1]) * 1024
                elif line.startswith("MemTotal:"):
                    total = int(line.split()[1]) * 1024
        except Exception:
            pass
    caps = []
    cg2 = Path("/sys/fs/cgroup")
    used = _cgroup_stat(cg2 / "memory.stat", "anon")
    for name in ("memory.max", "memory.high"):
        lim = _read_int(cg2 / name)
        if lim is not None and used is not None and lim < 1 << 50:
            caps.append(lim - used)
    lim1 = _read_int("/sys/fs/cgroup/memory/memory.limit_in_bytes")
    used1 = _cgroup_stat("/sys/fs/cgroup/memory/memory.stat", "total_rss")
    if lim1 is not None and used1 is not None and lim1 < 1 << 50:
        caps.append(lim1 - used1)
        used = used1 if used is None else used
    try:
        g = int(os.environ["MEM_GUARANTEE"])
        caps.append(g - (used if used is not None else max(0, (total or g) - (avail or 0))))
    except (KeyError, ValueError):
        pass
    cands = [c for c in ([avail] + caps) if c is not None]
    return max(0, min(cands)) if cands else 2 * 1024 ** 3, total or 0


def available_memory():
    return memory_status()[0]


def memory_buffer_bytes(total, buffer_gb=None, available=None):
    """Memory kept free for other programs: 20 % of the available memory, at least 0.5 GB and at
    most 1 GB (2.5 GB free -> 0.5, 12 GB free -> 1.0). `total` is kept for callers of the old rule."""
    if buffer_gb is not None:
        return int(buffer_gb * 1024 ** 3)
    if available is None:
        available = available_memory()
    return int(min(max(0.2 * available, 0.5 * 1024 ** 3), 1.0 * 1024 ** 3))


def memory_mode():
    """'container' when a cgroup memory limit or MEM_GUARANTEE is set (going over it gets the run
    killed: strict planning), else 'desktop' (Windows, macOS, plain Linux: a shortage means paging,
    so planning is more lenient). PREPROCESS_MEMORY_MODE=desktop|container overrides."""
    forced = os.environ.get("PREPROCESS_MEMORY_MODE", "").strip().lower()
    if forced in ("desktop", "container"):
        return forced
    if os.environ.get("MEM_GUARANTEE", "").strip():
        return "container"
    if os.name == "nt" or sys.platform == "darwin":
        return "desktop"
    for p in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory.high",
              "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        v = _read_int(p)
        if v is not None and v < 1 << 50:
            return "container"
    return "desktop"


def _pid_alive(pid):
    """True / False if known, None if it cannot be checked."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid == os.getpid():
        return True
    try:
        import psutil
        return psutil.pid_exists(pid)
    except Exception:
        pass
    if os.name == "nt":
        try:
            import ctypes
            k = ctypes.windll.kernel32
            h = k.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            code = ctypes.c_ulong()
            k.GetExitCodeProcess(h, ctypes.byref(code))
            k.CloseHandle(h)
            return code.value == 259                 # STILL_ACTIVE
        except Exception:
            return None
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return None


# ---------------------------------------------------------------- majority filter
# ring order of the 8 neighbours (row offset, col offset): N NE E SE S SW W NW
_RING = [(-1, 0), (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1)]


def _decide(val_of, ok_of, ring, k, centre_is_cane, cane, allowed=None):
    """Cane mask after one filter pass, independent of the number of classes.

    A value qualifies when k ring-consecutive neighbours are valid and equal to each other
    (run starting at ring position s; allowed(s) restricts the start positions on raster edges).
    One qualifying value replaces the centre; none or two different ones keep the centre."""
    n = len(ring)
    V = [val_of(j) for j in ring]
    OK = [ok_of(j) for j in ring]
    E = [(V[i] == V[(i + 1) % n]) & OK[i] & OK[(i + 1) % n] for i in range(n)]
    has1 = np.zeros(centre_is_cane.shape, dtype=bool)
    has2 = np.zeros(centre_is_cane.shape, dtype=bool)
    w1 = np.array(V[0], copy=True)
    for s in range(n):
        run = OK[s].copy() if k == 1 else E[s].copy()
        for i in range(1, k - 1):
            run &= E[(s + i) % n]
        if allowed is not None:
            run &= allowed(s)
        vs = V[s]
        has2 |= run & has1 & (vs != w1)
        new = run & ~has1
        w1 = np.where(new, vs, w1)
        has1 |= new
    return np.where(has1 & ~has2, w1 == cane, centre_is_cane)


def _filter_rows(P, Q, data, r0, r1, cane, nb, majority):
    cols = data.shape[1]

    def sl(j):
        dr, dc = _RING[j]
        return (slice(r0 + 1 + dr, r1 + 1 + dr), slice(1 + dc, 1 + dc + cols))

    ring = [0, 2, 4, 6] if nb == 4 else list(range(8))
    k = (nb // 2 + 1) if majority else (nb // 2)
    res = _decide(lambda j: P[sl(j)], lambda j: Q[sl(j)], ring, k, data[r0:r1] == cane, cane)
    return res & Q[r0 + 1:r1 + 1, 1:cols + 1]


def _filter_frame(P, Q, data, cane, nb, sides):
    """Cells on a true raster edge (Esri rule): FOUR needs two adjacent equal neighbours;
    EIGHT needs three contiguous equal neighbours including one along the edge.
    sides = (top, bottom, left, right): which array edges are true raster edges."""
    rows, cols = data.shape
    top, bottom, left, right = sides
    fr = np.zeros(data.shape, dtype=bool)
    if top:
        fr[0, :] = True
    if bottom:
        fr[-1, :] = True
    if left:
        fr[:, 0] = True
    if right:
        fr[:, -1] = True
    rr, cc = np.nonzero(fr)
    if len(rr) == 0:
        return rr, cc, np.zeros(0, dtype=bool)

    def ix(j):
        dr, dc = _RING[j]
        return rr + 1 + dr, cc + 1 + dc

    allowed = None
    if nb == 8:
        row_edge = ((rr == 0) & top) | ((rr == rows - 1) & bottom)
        col_edge = ((cc == 0) & left) | ((cc == cols - 1) & right)
        along = [(row_edge & (j in (2, 6))) | (col_edge & (j in (0, 4))) for j in range(8)]
        allowed = lambda s: along[s] | along[(s + 1) % 8] | along[(s + 2) % 8]  # noqa: E731
    ring = [0, 2, 4, 6] if nb == 4 else list(range(8))
    res = _decide(lambda j: P[ix(j)], lambda j: Q[ix(j)], ring, 2 if nb == 4 else 3,
                  data[rr, cc] == cane, cane, allowed)
    return rr, cc, res & Q[rr + 1, cc + 1]


def filter_array(data, nodata, cane, neighbors=4, threshold="majority",
                 sides=(True, True, True, True), workers=1, empty=None):
    """Return (filtered == cane) as a bool array. empty = the no-data cells when they are known already (else the cells
    with the no-data value, and those that are no number). sides: which array edges are true raster edges
    (the other edges carry a halo, whose own ring of cells is not reliable and must be cropped)."""
    valid = ~(_no_data(data, nodata) if empty is None else empty)
    P = np.pad(data, 1)
    Q = np.pad(valid, 1)  # padding and nodata never vote
    rows = data.shape[0]
    maj = threshold == "majority"
    if workers <= 1:
        res = _filter_rows(P, Q, data, 0, rows, cane, neighbors, maj)
    else:
        step = max(64, -(-rows // (workers * 4)))
        spans = [(r, min(r + step, rows)) for r in range(0, rows, step)]
        res = np.empty(data.shape, dtype=bool)

        def run_span(sp):
            res[sp[0]:sp[1]] = _filter_rows(P, Q, data, sp[0], sp[1], cane, neighbors, maj)

        with ThreadPoolExecutor(workers) as ex:
            list(ex.map(run_span, spans))
    rr, cc, fres = _filter_frame(P, Q, data, cane, neighbors, sides)
    res[rr, cc] = fres
    return res


def majority_cane(data, nodata, cane, workers, neighbors=4, threshold="majority"):
    """Whole-array filter (all four edges are raster edges), optionally threaded."""
    return filter_array(data, nodata, cane, neighbors, threshold, workers=workers)


# ---------------------------------------------------------------- CRS helpers
def zone_crs(zone, north):
    return pyproj.CRS.from_epsg((32600 if north else 32700) + int(zone))


def _zone_of_lon(lon):
    return int(min(60, max(1, (lon + 180) // 6 + 1)))


def data_centre(crs, bounds):
    """(lon, lat) of the raster centre and the lon/lat of 84 edge samples."""
    t = pyproj.Transformer.from_crs(crs, 4326, always_xy=True)
    xs = np.linspace(bounds[0], bounds[2], 21)
    ys = np.linspace(bounds[1], bounds[3], 21)
    px = np.concatenate([xs, xs, np.full(21, bounds[0]), np.full(21, bounds[2])])
    py = np.concatenate([np.full(21, bounds[1]), np.full(21, bounds[3]), ys, ys])
    lon, lat = t.transform(px, py)
    clon, clat = t.transform((bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2)
    return float(clon), float(clat), np.asarray(lon, float), np.asarray(lat, float)


def crosses_antimeridian(lon):
    lon = lon[np.isfinite(lon)]
    return bool(len(lon) and np.nanmax(lon) - np.nanmin(lon) > 180)


def utm_options(crs, bounds):
    """UTM zones covering the raster extent: list of (CRS, label, note); first = suggested.
    Empty list when the data cross the 180 degree meridian (an explicit EPSG is needed)."""
    clon, clat, lon, lat = data_centre(crs, bounds)
    if crosses_antimeridian(lon):
        return []
    zc = _zone_of_lon(clon)
    zones = sorted(set(_zone_of_lon(v) for v in lon[np.isfinite(lon)]) | {zc})
    zones = list(range(zones[0], zones[-1] + 1))
    zones.sort(key=lambda z: (z != zc, abs(z - zc)))
    north_c = clat >= 0
    spans_eq = bool(np.nanmin(lat) < 0 < np.nanmax(lat))
    opts = []
    for z in zones:
        for nth in ([north_c] + ([not north_c] if spans_eq else [])):
            c = zone_crs(z, nth)
            note = ("suggested: covers the centre of the data" if (z == zc and nth == north_c)
                    else "covers part of the data")
            opts.append((c, f"UTM {z}{'N' if nth else 'S'}", note))
    return opts


def utm_zone_of(crs):
    """UTM zone number of a CRS, or None when it is not a UTM projection."""
    try:
        name = crs.coordinate_operation.name if crs.coordinate_operation else ""
    except Exception:
        name = ""
    m = re.match(r"UTM zone (\d{1,2})([NS])", name or "")
    return int(m.group(1)) if m else None


def parse_crs_msg(text, default_north=True, options=None):
    """Parse '1' (list number), '42N', 'utm 47 n', '32642', 'EPSG:32642' -> (CRS or None, hint).

    A bare number is a list number when the list has that many entries; otherwise (with a list
    shown) the user must type the hemisphere, e.g. 1N. Without a list a bare 1-60 is a zone."""
    s = text.strip().lower().replace("_", " ")
    if not s:
        return None, "Type a list number, a zone like 47N, or an EPSG code like 32647."
    try:
        if re.fullmatch(r"\d+", s) and options:
            n = int(s)
            if 1 <= n <= len(options):
                return options[n - 1][0], None
            if n <= 60:
                return None, (f"{n} is not a list number. For UTM zone {n} type {n}N or {n}S, "
                              f"or type an EPSG code.")
        m = re.fullmatch(r"(?:utm)?\s*(\d{1,2})\s*([ns])?", s)
        if m and 1 <= int(m.group(1)) <= 60:
            north = default_north if m.group(2) is None else m.group(2) == "n"
            crs = zone_crs(m.group(1), north)
        else:
            m = re.fullmatch(r"(?:epsg\s*[: ]?\s*)?(\d{4,6})", s)
            if not m:
                return None, "Not understood. Type a list number, a zone like 47N, or an EPSG code like 32647."
            crs = pyproj.CRS.from_epsg(int(m.group(1)))
    except Exception:
        return None, "Unknown coordinate system. Type a zone like 47N or an EPSG code like 32647."
    if not crs.is_projected:
        return None, f"EPSG:{crs.to_epsg()} is not projected (degrees). Choose a UTM zone, e.g. 47N."
    if any(abs(ax.unit_conversion_factor - 1.0) > 1e-9 for ax in crs.axis_info):
        return None, f"EPSG:{crs.to_epsg()} is not in metres. Choose a UTM zone, e.g. 47N."
    return crs, None


def parse_crs(text, default_north=True, options=None):
    return parse_crs_msg(text, default_north, options)[0]


def area_crs_notes(crs, raster_crs, bounds):
    """(is_utm, far_note or None) for a chosen area CRS."""
    z = utm_zone_of(crs)
    if z is None:
        return False, None
    clon, clat, lon, _ = data_centre(raster_crs, bounds)
    if crosses_antimeridian(lon):
        return True, None
    zc = _zone_of_lon(clon)
    d = min(abs(z - zc), 60 - abs(z - zc))
    if d > 1:
        far = f"UTM zone {z} is {d} zones away from the data centre (zone {zc}); "
        try:
            size = float(pyproj.Proj(crs).get_factors(clon, clat).areal_scale)
        except Exception:
            size = math.nan
        if not math.isfinite(size) or size > 1000:
            return True, (f"{far}ALL AREAS ARE WRONG. Use zone {zc}; if a file says zone {z}, its zone label is wrong and must be "
                          f"corrected.")
        if size >= 1.005:
            by = f"by about a factor {size:.1f}" if size >= 1.1 else f"by about {100 * (size - 1):.1f} %"
            return True, (f"{far}ALL AREAS ARE TOO LARGE {by}. Use zone {zc}; if a file says zone {z}, its zone label is wrong and "
                          f"must be corrected.")
        return True, f"{far}areas get less accurate far from the zone centre."
    return True, None


# ---------------------------------------------------------------- path helper
def clean_path(text):
    """Normalise a pasted path: quotes, leading '&' / r-prefix, file:// URL, ~, %VAR%, $VAR, backslashes.

    Variables are expanded only when they exist and the path as typed does not exist.
    Returns a string with forward slashes (valid on Windows and Linux).
    """
    s = text.strip()
    s = re.sub(r"^&\s*", "", s)
    s = re.sub(r"^[rR](?=[\"'\u201c\u2018])", "", s)
    quotes = "\"'\u201c\u201d\u2018\u2019"
    for _ in range(3):
        s = s.strip()
        if len(s) >= 2 and s[0] in quotes and s[-1] in quotes:
            s = s[1:-1]
        else:
            break
    s = s.strip()
    if s.lower().startswith("file:"):
        u = urlparse(s)
        p = unquote(u.path)
        if u.netloc and u.netloc != "localhost":
            p = "//" + u.netloc + p
        elif re.match(r"^/[A-Za-z]:", p):
            p = p[1:]
        s = p
    raw = s.replace("\\", "/")
    try:
        raw_exists = os.path.exists(raw)
    except (OSError, ValueError):
        raw_exists = False
    if not raw_exists:
        s = re.sub(r"%([^%\\/]+)%", lambda m: os.environ.get(m.group(1), m.group(0)), s)
        s = re.sub(r"\$\{(\w+)\}|\$(\w+)",
                   lambda m: os.environ.get(m.group(1) or m.group(2), m.group(0)), s)
    s = s.replace("\\", "/")
    if s.startswith("~"):
        s = os.path.expanduser(s).replace("\\", "/")
    return s


def file_set(path, exts):
    """Explicit sidecar paths of a file (no glob patterns, safe with [ ] in names)."""
    p = Path(path)
    base = str(p.with_suffix(""))
    return {e: Path(base + e) for e in exts}


def out_exts(out):
    s = Path(out).suffix
    return SHP_SIDECARS if s.lower() == ".shp" else GPKG_SIDECARS if s.lower() == ".gpkg" else (s,)


def folder_writable(folder):
    try:
        fd, p = tempfile.mkstemp(prefix=".pc_write_test_", dir=str(folder))
        os.close(fd)
        os.remove(p)
        return True
    except OSError:
        return False


def locked_outputs(out):
    """Existing output files that cannot be opened for writing (open in ArcMap/QGIS on Windows)."""
    bad = []
    for p in file_set(out, out_exts(out)).values():
        if p.exists():
            try:
                with open(p, "r+b"):
                    pass
            except OSError:
                bad.append(p.name)
    return bad


# ---------------------------------------------------------------- vector formats and layers
VECTOR_EXTS = (".shp", ".gpkg", ".geojson", ".json")
FORMAT_HINT = "Use a Shapefile (.shp), a GeoPackage (.gpkg) or a GeoJSON file (.geojson / .json)."
GEOJSON_BYTES_RATIO = 2.5      # GeoJSON text / shapefile size (.shp+.shx+.dbf), measured on two samples: 2.40, 2.43
GEOJSON_NOTE_BYTES = 1024 ** 3  # estimated GeoJSON size above which a NOTE suggests a GeoPackage
_LAYERS = {}                    # input file (resolved path) -> chosen layer of a file with several layers


# ---------------------------------------------------------------- problems found in the inputs and fixed by the tool
_FIXED = []                     # the FIXED lines of this run (counted in the result block)
_WARNED = []                    # the WARNING lines of this run
_TALLY = {"fixed": 0, "warned": 0}      # both counted for the last line of the run
_RUN = {}
_WATCH = {}                     # input file -> its size, time and content sample when the run opened it
_CRS_FIX = {}                   # input file (resolved path) -> the coordinate system its coordinates are really in
SHP_PARTS = (".dbf", ".shx", ".prj", ".cpg", ".qmd", ".sbn", ".sbx", ".qix")


def fixed(problem, action):
    """Say once, in one line, what was wrong with an input and what the tool did about it. Only for a problem that
    is certain and a fix that is safe; anything less is a WARNING."""
    line = f"FIXED: {problem} -> {action}"
    if line not in _FIXED:
        _FIXED.append(line)
        _TALLY["fixed"] += 1
        print(line, flush=True)


def warn(text, once=False):
    """A problem the tool is not sure about: one line, and the run goes on (the last line of the run counts them).
    once = not again in this run (a check that runs at the flags and again in the run)."""
    line = f"WARNING: {text}"
    if once and line in _WARNED:
        return
    _WARNED.append(line)
    _TALLY["warned"] += 1
    print(line, flush=True)


def warn_in_block(text):
    """Rows of the result block with a WARNING: counted like every other WARNING, so that the last line of the run knows it."""
    _WARNED.append(f"WARNING: {text}")
    _TALLY["warned"] += 1
    return wrap_rows(f"WARNING: {text}")


def take_fixed():
    """Number of problems fixed in this run; starts a new list for the next run."""
    n = len(_FIXED)
    _FIXED.clear()
    _WARNED.clear()
    return n


def warned_so_far():
    """The texts of the WARNING lines of this run until now."""
    return [line[9:] for line in _WARNED]


def fixed_row(n):
    """'Settings used' row with the number of fixed problems (no row when there was none)."""
    return [(f"  Fixed       : {plural(n, 'input problem')} (the FIXED lines above)",)] if n else []


def start_run(tool=None, script_file=None, version=None):
    """First call of a tool's main(): letters the screen cannot show never stop the run, nothing is left of an earlier
    run, and the version is printed (say_version)."""
    safe_output()
    take_fixed()
    _GAPS.update(seen=False, failed=False)
    _TALLY.update(fixed=0, warned=0)
    _WATCH.clear()
    _RUN["started"] = True
    _RUN.pop("said", None)
    sys.excepthook, sys.unraisablehook = last_word, late_word
    if tool:
        say_version(tool, script_file, version)


def enter_run():
    """First call of a tool's run(): when main() started it, its lines (the flag check) belong to this run; a run
    called on its own starts with empty lists."""
    if not _RUN.pop("started", False):
        take_fixed()
        _GAPS.update(seen=False, failed=False)
        _TALLY.update(fixed=0, warned=0)
        _WATCH.clear()


def safe_output():
    """A letter that the console or the log file cannot hold (Thai in a cp1252 window) is printed as '?'; without this
    the print itself stops the run."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if (stream.encoding or "").lower().replace("-", "") != "utf8" and stream.errors != "replace":
                stream.reconfigure(errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


safe_output()                       # also for the tools that import this file


TOOL_FILES = ("preprocess_classified.py", "postprocess_remaining.py", "harvest_stats_excel.py")


def script_version(path):
    """The VERSION number written in a script; None = a script without one (an older copy), False = no such file."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    m = re.search(r"^VERSION = (\d+)", text, re.M)
    return int(m.group(1)) if m else None


def say_version(tool, script_file, version):
    """Print the version of the tool; the three scripts of a folder belong together: WARNING when their numbers differ or
    one has no number."""
    here = Path(script_file).resolve()
    print(f"{tool}, version {version}")
    others = {n: script_version(here.parent / n) for n in TOOL_FILES if n != here.name}
    other = [f"{n} is version {v}" for n, v in others.items() if v and v != version]
    if other:
        warn(f"{here.name} is version {version} but {' and '.join(other)}. Copy all three files again")
    old = [n for n, v in others.items() if v is None]
    if old:
        warn(f"{' and '.join(old)} in this folder {'has' if len(old) == 1 else 'have'} no version number: probably an "
             f"older copy. Copy all three files again")


def end_run(problems=(), code=0):
    """The last line of every run: RESULT: OK / OK WITH WARNINGS / NOT OK and why. problems = the reasons why the result
    must not be used. Inputs that changed during the run are named first. Returns the exit code given."""
    e = sys.exc_info()[1]
    if isinstance(e, Exception) and not isinstance(e, UserError) and (
            not problems or any(x is e or str(x).startswith(type(e).__name__) for x in problems)):       # a bare Python error: in plain words
        problems = [say_error(e)]
    for line in changed_inputs():
        warn(line)
    w, f = _TALLY["warned"], _TALLY["fixed"]
    problems = [str(x).strip().rstrip(".") for x in problems if x]
    if problems:
        text = "NOT OK: " + "; ".join(problems)
    elif w:
        text = f"OK WITH WARNINGS: read the {plural(w, 'WARNING line')} above"
    else:
        text = "OK"
    if f:
        text += f" ({plural(f, 'problem')} fixed)"
    if problems and w:
        text += f" ({plural(w, 'WARNING line')} above)"
    print(f"RESULT: {text}", flush=True)
    _TALLY.update(fixed=0, warned=0)
    _WATCH.clear()
    _RUN["said"] = bool(problems)
    return code


DISK_FULL = (errno.ENOSPC, errno.EFBIG, getattr(errno, "EDQUOT", errno.ENOSPC))


def cannot_read(e, what):
    """The error to raise when an input could not be read: a UserError that names it, or the error itself when the input
    is not the reason (no memory, a full disk, a fault in the program)."""
    ours = not isinstance(e, (UserError, OSError, ValueError, RuntimeError, shapely.errors.ShapelyError, pyproj.exceptions.ProjError))
    return e if ours or getattr(e, "errno", None) in DISK_FULL or isinstance(e, UnicodeError) else UserError(f"cannot read {what}: {e}")


def plain_error(e):
    """A Python error in one plain line for the user."""
    if isinstance(e, UserError):
        return str(e)
    if isinstance(e, MemoryError):
        return ("there is not enough memory for this run. Close other programs (Tools 1 and 2: or give a smaller "
                "--max-memory-gb), then run it again")
    name = f" ({Path(str(e.filename)).name[:60]})" if isinstance(e, OSError) and e.filename else ""
    code = getattr(e, "errno", None)
    text = re.sub(r"\s+", " ", str(e)).strip()
    if code in DISK_FULL or re.search(r"no space left|disk is full|file too large|IO_ENOSPC|IO_EFBIG|disk I/O error", text, re.I):
        return f"the disk is full or the file is too large for it{name}. Free some space or choose another folder, then run it again"
    if type(e).__module__.startswith("pyogrio") and re.search(r"sqlite3_|could not (add|write|create)|failed to (write|create)|error writing", text, re.I):
        return ("a layer could not be written into the work folder: the disk is probably full. Free some space or choose another "
                "folder for the output, then run it again")
    if code == errno.ENAMETOOLONG:
        return f"a file name is too long{name}. Choose a shorter output name"
    if isinstance(e, PermissionError):
        return f"a file cannot be opened or written{name}: no permission, or it is open in another program"
    if isinstance(e, OSError) and e.strerror:
        return f"a file could not be read or written{name}: {e.strerror}"
    return f"the run stopped on an unexpected error ({type(e).__name__}: {text[:200] or 'no text'})"


def say_error(e):
    """Print the ERROR line of a Python error and keep its details in a file (never on the screen). Returns the line."""
    text = plain_error(e)
    print(f"ERROR: {text}", file=sys.stderr, flush=True)
    if not isinstance(e, UserError):
        try:
            fd, p = tempfile.mkstemp(prefix="harvest_tools_error_", suffix=".txt")
            with os.fdopen(fd, "w", encoding="utf-8", errors="replace") as fh:
                fh.write("".join(traceback.format_exception(type(e), e, e.__traceback__)))
            print(f"The details for support are in {p}", file=sys.stderr, flush=True)
        except Exception:
            pass
    return text


def stop_run(e):
    """End a run with flags after an error, the same in all three tools: one ERROR line and the verdict, never a Python
    traceback. Returns the exit code."""
    if isinstance(e, KeyboardInterrupt):
        print("\nStopped.", file=sys.stderr)
        return end_run(["stopped by the user"], 130)
    return end_run([say_error(e)], 2 if isinstance(e, UserError) else 1)


def late_word(e):
    """For an error in something that Python only cleans up (a half written file after a full disk): it never stops the run
    and its cause was said, so its traceback goes to a file and not after the last line."""
    try:
        with open(Path(tempfile.gettempdir()) / f"harvest_tools_error_late_{os.getpid()}.txt", "a", encoding="utf-8", errors="replace") as fh:
            fh.write("".join(traceback.format_exception(e.exc_type, e.exc_value, e.exc_traceback)))
    except Exception:
        pass


def last_word(kind, e, trace):
    """For an error that no tool caught (sys.excepthook): plain lines and the verdict in place of a Python traceback.
    When the verdict was printed already, it stays the last line."""
    if _RUN.pop("said", False):
        return
    if isinstance(e, KeyboardInterrupt):
        end_run(["stopped by the user"])
    else:
        end_run([say_error(e)])


def one_name(out):
    """The letters a file system allows for one name, and how they are counted (Windows: letters, else bytes)."""
    if WINDOWS:
        return 255, len
    try:
        most = os.pathconf(str(Path(out).parent), "PC_NAME_MAX")
    except (OSError, ValueError, AttributeError):
        most = 255
    return most, lambda t: len(os.fsencode(t))


class Parser(argparse.ArgumentParser):
    """argparse with the verdict line after a wrong flag (exit code 2 as before)."""

    def error(self, message):
        try:
            super().error(message)
        finally:
            end_run([message])


REAL_DEFECTS = ("unreadable", "unclosed", "null", "empty", "invalid", "zero_area", "collapsed", "overlaps", "lines", "points",
                "line", "point")


def say_repairs(what, rep):
    """The line about the shapes of an input layer: FIXED when something was wrong with them, NOTE when they only
    had Z values or several parts. Returns the text or None."""
    note = input_note(what, rep)
    warn_repairs(what, rep)
    if note and any((rep or {}).get(k) for k in REAL_DEFECTS):
        fixed(f"{what}: shapes with problems", note[len(what) + 2:])
    elif note:
        print(f"NOTE: {note}")
    return note


_ORIGIN = {}                    # a copy the tool made of an input (unpacked, linked) -> the file as the user gave it
_INPUT_HOME = [None]            # (work folder of the run, its open_work) once the output is known
CHECKED = "checked layer"        # the finished layer that Tool 2 looks at with --check
NEEDS_TABLE = ("previous report", CHECKED, "report", "boundary", "field survey")      # inputs that are nothing without their .dbf


def set_input_home(work=None, make=None):
    """Where copies of inputs go from now on: <work>/inputs; None = the temporary folder (the output is not known)."""
    _INPUT_HOME[0] = (Path(work), make) if work else None


def original(path):
    """The input as the user gave it: a layer unpacked from a zip gives the zip. For default folders and records."""
    return _ORIGIN.get(_layer_key(path), Path(path))


def _input_folder(p, tag=""):
    """The folder for a copy of an input: never the folder of the input itself, that one is only read. The same input
    always gets the same folder, so a rerun finds its files there."""
    name = re.sub(r"\W+", "_", p.stem)[:40].strip("_") + "_" + _hash([str(p.resolve()), tag])[:8]
    if _INPUT_HOME[0]:
        work, make = _INPUT_HOME[0]
        make(work)
        d = work / "inputs" / name
    else:
        d = Path(tempfile.gettempdir()) / "harvest_tools_inputs" / name
    try:
        d.mkdir(parents=True, exist_ok=True)
        if folder_writable(d):
            return d
    except OSError:
        pass
    return Path(tempfile.mkdtemp(prefix="harvest_tools_"))


def clean_inputs(work):
    """Delete the copies of inputs in a work folder (with --clean)."""
    d = Path(work) / "inputs"
    if d.is_dir() and not d.is_symlink():
        for q in [q for q in _WATCH if Path(q).resolve().is_relative_to(d.resolve())]:      # looked at now: end_run cannot
            if _main_state(q) == _WATCH[q]:
                del _WATCH[q]
            else:
                _WATCH[q] = "changed"
        shutil.rmtree(d, ignore_errors=True)


def _enough_disk(need, folder, what):
    free = shutil.disk_usage(folder).free
    if need + 50 * 1024 ** 2 > free:
        raise UserError(f"not enough disk space to {what}: {human_size(need)} needed, {human_size(free)} free in {folder}")


def _bring(files, d):
    """Files of an input into a folder of the tool: a hard link when possible (no space, no time), else a copy.
    files = {new name: source}. Files of an earlier version of the input are replaced."""
    for q in d.iterdir():
        if q.is_file() and q.name not in files and q.suffix.lower() != ".shx":
            q.unlink()
    for name, src in files.items():
        q, st = d / name, src.stat()
        if q.exists():
            if os.path.samefile(q, src) or (q.stat().st_size == st.st_size and q.stat().st_mtime_ns == st.st_mtime_ns
                                            and filecmp.cmp(q, src, shallow=False)):
                continue
            q.unlink()
            if q.suffix.lower() == ".shp":               # (its .shx was made from the old one)
                q.with_suffix(".shx").unlink(missing_ok=True)
        try:
            os.link(src, q)
        except OSError:
            _enough_disk(st.st_size, d, f"copy {src.name}")
            shutil.copy2(src, q)


def side_file(p, ext):
    """The side file of a shapefile in lower or upper case letters, or None."""
    return next((q for q in (p.with_suffix(ext), p.with_suffix(ext.upper())) if q.is_file()), None)


def open_input(path, what, many=False):
    """The vector file behind a path as typed: a .zip is unpacked, a side file of a shapefile (.dbf ...) or a name
    without its ending gives the layer it belongs to, a missing .shx is rebuilt and a damaged file stops the run.
    Copies go to a folder of the tool (_input_folder); the folder of the input is never written to. many = a zip with
    several layers gives their folder. Every other path comes back as it is."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext in SHP_PARTS and p.with_suffix(".shp").is_file():
        fixed(f"the {what} {p.name} is only a side file of a shapefile", f"{p.stem}.shp is used")
        p = p.with_suffix(".shp")
    elif not p.exists() and p.name:
        near = [q for q in (Path(str(p) + e) for e in VECTOR_EXTS + (".zip",)) if q.is_file()]
        if len(near) == 1:
            fixed(f"the {what} {p.name} was given without its file ending", f"{near[0].name} is used")
            p = near[0]
    if p.suffix.lower() == ".zip" and p.is_file():
        p = _unzip(p, what, many)
    if p.is_file():
        p = _whole_file(p, what)
    return p


def _whole_file(p, what):
    """Check that a file is complete: a half copied file reads without an error and only misses polygons."""
    bad = lambda why: UserError(f"the {what} {p.name} is damaged or was not copied completely ({why}). "         # noqa: E731
                                f"Copy all its files again")
    ext, size = p.suffix.lower(), p.stat().st_size
    if ext == ".gpkg":
        with open(p, "rb") as fh:
            h = fh.read(100)
        if len(h) < 100 or not h.startswith(b"SQLite format 3"):
            raise bad("it is not a GeoPackage")
        left = _left_journal(p)
        if Path(str(p) + "-wal").is_file() or left:
            p = _own_gpkg(p, bad, what if left else None)
            size = p.stat().st_size
            with open(p, "rb") as fh:
                h = fh.read(100)
        page, pages = struct.unpack(">H", h[16:18])[0], struct.unpack(">I", h[28:32])[0]
        page = 65536 if page == 1 else page
        if page < 512:
            raise bad("it is not a GeoPackage")
        if h[24:28] == h[92:96] and size < page * pages:
            raise bad(f"{size:,} of {page * pages:,} bytes are there")
        if not _looked_at([p]) and _zero_blocks(p, page) and not _sqlite_whole(p):
            raise bad("a part of it is empty")
        _LOOKED.add(_look_key([p]))
    if ext != ".shp":
        return p
    with open(p, "rb") as fh:
        h = fh.read(100)
    if len(h) < 100 or struct.unpack(">i", h[:4])[0] != 9994:
        raise bad("the .shp is not a shapefile")
    want = struct.unpack(">I", h[24:28])[0] * 2
    if size < want:
        raise bad(f"the .shp has {size:,} of its {want:,} bytes")
    dbf, shx = side_file(p, ".dbf"), side_file(p, ".shx")
    n_dbf = None
    if dbf is None:
        if what in NEEDS_TABLE:
            raise UserError(f"the {what} {p.name} has no .dbf file, so the {'classes' if 'report' in what else 'names'} "
                            f"of its polygons are missing. Copy all the files of the shapefile (.shp, .shx, .dbf, .prj)")
        if what.startswith("FINAL"):
            warn(f"the {what} {p.name} has no .dbf file, so its classes cannot be checked: every polygon is taken as "
                 f"remaining cane", once=True)
        else:
            fixed(f"the {what} {p.name} has no .dbf file", "only its shapes are used, the table is not needed here")
    else:
        with open(dbf, "rb") as fh:
            d = fh.read(32)
        if len(d) < 32:
            raise bad("the .dbf is empty")
        n_dbf, head, row = struct.unpack("<IHH", d[4:12])
        if dbf.stat().st_size < head + n_dbf * row:
            raise bad(f"the .dbf holds {max(dbf.stat().st_size - head, 0) // max(row, 1):,} of its {n_dbf:,} rows")
    seen = [q for q in (p, dbf, shx) if q]
    known = shx is not None and _looked_at(seen)
    if dbf is not None and n_dbf and not known:
        why, sure = _dbf_rows(dbf, n_dbf, head, row)
        if sure:
            raise bad(why)
        if why:
            warn(f"the {what} {p.name}: {why}. The file may not be complete: compare it with its source", once=True)
    fault = None if shx is None or known or shx.stat().st_size < 100 else _shp_records(p, shx)
    if fault and fault[0] == "shp":
        raise bad(fault[1])
    short = False
    if shx is not None and shx.stat().st_size >= 100:            # entries are missing: against the .dbf, else its own header
        with open(shx, "rb") as fh:
            h = fh.read(28)
        short = shx.stat().st_size != struct.unpack(">I", h[24:28])[0] * 2 if n_dbf is None else \
            (shx.stat().st_size - 100) // 8 != n_dbf                                         # (or the .dbf: seen below)
    said = None
    if shx is None or shx.stat().st_size < 100 or shx.stat().st_size % 8 != 4 or fault or short:
        d = _input_folder(p)
        _bring({p.stem + q.suffix.lower(): q for q in [p] + [side_file(p, e) for e in SHP_PARTS if e != ".shx"] if q}, d)
        q = d / (p.stem + ".shp")
        _ORIGIN[_layer_key(q)] = original(p)
        new = q.with_suffix(".shx")
        if not new.is_file() or new.stat().st_mtime_ns != q.stat().st_mtime_ns:
            new.unlink(missing_ok=True)
            pyogrio.set_gdal_config_options({"SHAPE_RESTORE_SHX": "YES"})
            try:
                pyogrio.read_info(str(q))
            except Exception:
                pass
            finally:                               # left on, every shapefile opened later gets its .shx rewritten
                pyogrio.set_gdal_config_options({"SHAPE_RESTORE_SHX": None})
            if not new.is_file():
                raise bad("the .shx file is missing and cannot be made again")
            os.utime(new, ns=(q.stat().st_atime_ns, q.stat().st_mtime_ns))       # the same file in every run
        said = f"the {what} {p.name} has {'no' if shx is None else 'a damaged'} .shx file"
        p, shx = q, new
        fault = _shp_records(p, shx, want)
        if fault:
            raise bad(fault[1])
        seen = []
    n = (shx.stat().st_size - 100) // 8
    if n_dbf is not None and n != n_dbf:
        raise bad(f"the .shp has {n:,} shapes and the .dbf {n_dbf:,} rows")
    if said:
        fixed(said, "it was made again in a folder of the tool (your folder is not changed)")
    if seen:
        _LOOKED.add(_look_key(seen))
    return p


# A copy or download that was cut off can have its full size: the space was reserved first and the end is still zeros.
_LOOKED = set()                 # files that were looked at from end to end in this program (a run opens its inputs twice)
SHP_TYPES = (0, 1, 3, 5, 8, 11, 13, 15, 18, 21, 23, 25, 28, 31)


def _look_key(files):
    return tuple((str(q), q.stat().st_size, q.stat().st_mtime_ns) for q in files)


def _looked_at(files):
    return _look_key(files) in _LOOKED


def _zero_blocks(p, block):
    """Start (byte) of every block of a file that holds nothing but zeros; block = a multiple of 8."""
    out, at, step = [], 0, max(1, (1 << 24) // block) * block
    with open(p, "rb") as fh:
        while b := fh.read(step):
            a = np.frombuffer(b[:len(b) // block * block], dtype=np.uint64).reshape(-1, block // 8)
            # (the first number of a block is hardly ever 0: only the few others are read to the end)
            z = np.flatnonzero(a[:, 0] == 0) if len(a) else np.zeros(0, int)
            out.extend(at + z[~a[z].any(axis=1)] * block)
            at += len(b)
    return [int(x) for x in out]


def _dbf_rows(dbf, n, head, row):
    """(what is wrong with the rows of a .dbf or None, True when it is certain). A row starts with a blank, or with * when
    it was deleted; a zero there was never written. Zeros further on in a row: some programs fill texts or write a missing
    number with them, so they count only in columns that have none in the other rows. When they start in the middle of a
    value and go on to the end of the row with a number in between, the rest of the row was never written."""
    if head < 33 or row < 1:
        return "the .dbf has no columns", True
    t = np.memmap(dbf, dtype=np.uint8, mode="r", offset=head, shape=(n, row))
    none = np.flatnonzero(np.array(t[:, 0]) == 0)
    if len(none):
        return f"{plural(len(none), 'row')} of the .dbf {'is' if len(none) == 1 else 'are'} empty, the first is row {none[0] + 1:,}", True
    step = max(1, (1 << 24) // row)
    zero = [k + np.flatnonzero(~t[k:k + step].all(axis=1)) for k in range(0, n, step) if not t[k:k + step].all()]
    if not zero:                                                            # (nearly every file)
        return None, False
    rows = np.concatenate(zero)
    with Path(dbf).open("rb") as fh:
        h = fh.read(head)
        fh.seek(head + n * row)
        cut = fh.read(1) == b"\0"                                         # the mark at the end of the file is a zero too
    cols, at, k = [], 1, 32
    while k + 32 <= head and h[k] != 13:
        size = h[k + 16] + (256 * h[k + 17] if chr(h[k + 11]) == "C" else 0)
        if size and at + size <= row:
            cols.append((h[k:k + 11].split(b"\0")[0].decode("latin-1"), chr(h[k + 11]) in "NFDL", at, size))
        at, k = at + size, k + 32
    has = np.zeros((len(rows), len(cols)), dtype=bool)
    start = np.empty(len(rows), dtype=np.int64)                            # where the zeros at the end of the row begin
    for i in range(0, len(rows), step):
        z = np.array(t[rows[i:i + step]]) == 0
        for j, (_, _, at, size) in enumerate(cols):
            has[i:i + step, j] = z[:, at:at + size].any(axis=1)
        start[i:i + step] = row - np.where(z.all(axis=1), row, np.argmin(z[:, ::-1], axis=1))
    number, ends = np.array([c[1] for c in cols], dtype=bool), np.array([c[2] + c[3] for c in cols])
    lost = (ends[None, :] > start[:, None]) & has                         # the values the zeros at the end reach
    hit = (lost & number).any(axis=1) & (np.arange(len(rows)) < 10 ** 6)
    clean = ~has[~hit].any(axis=0) if (~hit).any() else np.ones(len(cols), dtype=bool)
    if hit.sum() > max(1, 0.2 * n):                                        # so many rows: the way a program writes
        hit &= (rows == n - 1) & cut
    said = None
    for i in np.flatnonzero(hit & ~(lost & ~clean).any(axis=1)):
        j = int(np.flatnonzero(lost[i])[0])
        inside = start[i] > cols[j][2] and (number[j] or n > 1)
        name = f"row {rows[i] + 1:,}" if rows[i] < n - 1 else "the last row"
        if inside or cut and rows[i] == n - 1:
            return f"{name} of the .dbf is not complete", True
        said = said or f"{name} of its table has no number in {', '.join([c[0] for c, q in zip(cols, lost[i] & number) if q][:3])}"
    return said, False


def _shp_records(p, shx, want=None):
    """Compare every record of a .shp with its .shx and look for parts that were never written. None = all right, else
    ('shp' or 'shx' = the file that is wrong, what is wrong). want = bytes the shapes must fill (after a new .shx)."""
    size = p.stat().st_size
    ix = np.fromfile(shx, dtype=">i4", offset=100).astype(np.int64)
    ix = ix[:len(ix) // 2 * 2].reshape(-1, 2) * 2
    at, long = ix[:, 0], ix[:, 1]
    if want is not None and want > 100 and (len(ix) == 0 or (at + 8 + long).max() < want):
        return "shp", f"only {len(ix):,} shapes can be read from the .shp"
    if len(ix) == 0:
        return None
    if ((at < 100) | (long < 4) | (at + 8 + long > size)).any():
        return "shx", "the .shx does not fit the .shp"
    shp = np.memmap(p, dtype=np.uint8, mode="r")

    def look(at, n):
        """n bytes of every record from its byte `at` on."""
        return shp[at[:, None] + np.arange(n)]
    h = look(at, 12)
    lost = np.flatnonzero(~h[:, :8].any(axis=1))
    if len(lost):
        return "shp", f"{plural(len(lost), 'shape')} of the .shp {'is' if len(lost) == 1 else 'are'} empty, the first is number {lost[0] + 1:,}"
    said, kind = h[:, 4:8].copy().view(">i4")[:, 0].astype(np.int64) * 2, h[:, 8:12].copy().view("<i4")[:, 0]
    if ((said != long) & (said + 8 != long)).any() or not np.isin(kind, SHP_TYPES).all():       # (+ 8: some programs count so)
        return "shx", "the .shx does not fit the .shp"
    poly = np.flatnonzero(np.isin(kind, (3, 5, 13, 15, 23, 25)) & (long >= 44))
    if len(poly) == 0:
        return None
    parts, points = look(at[poly] + 44, 8).copy().view("<i4").astype(np.int64).T
    first = at[poly] + 52 + 4 * parts                                  # x and y of all corners: from here to `end`
    end = first + 16 * points
    odd = np.flatnonzero((parts < 0) | (points < 0) | (end > at[poly] + 8 + long[poly]))
    if len(odd):
        return "shp", f"shape number {poly[odd[0]] + 1:,} of the .shp is not complete"
    some = np.flatnonzero((points > 1) & (parts > 0))
    for i in some[~look(end[some] - 16, 16).any(axis=1)]:              # the last corner is 0, 0: does its ring start there?
        k = int(look(first[i:i + 1] - 4, 4).copy().view("<i4")[0, 0])
        if not 0 <= k < points[i] or look(first[i:i + 1] + 16 * k, 16).any():
            return "shp", f"shape number {poly[i] + 1:,} of the .shp is not complete"
    empty = np.array(_zero_blocks(p, 512), dtype=np.int64)
    if len(empty):
        order = np.argsort(first)
        i = order[np.maximum(np.searchsorted(first[order], empty, side="right") - 1, 0)]
        hit = np.flatnonzero((empty >= first[i]) & (empty + 512 <= end[i]))
        if len(hit):
            return "shp", f"shape number {poly[i[hit[0]]] + 1:,} of the .shp is not complete"
    return None


def _sqlite_whole(p):
    """SQLite's own check of a GeoPackage (only read, nothing is made beside it)."""
    try:
        db = sqlite3.connect(p.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        try:
            return db.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok"
        finally:
            db.close()
    except sqlite3.Error:
        return False


def _left_journal(p):
    """True when a program stopped while it wrote to a GeoPackage: the -journal file still holds what the changed pages were."""
    try:
        with open(str(p) + "-journal", "rb") as fh:
            return fh.read(8) == b"\xd9\xd5\x05\xf9\x20\xa1\x63\xd7"
    except OSError:
        return False


def _own_gpkg(p, bad, left=None):
    """A GeoPackage with a -wal file (open in another program, or not closed well) is read from a copy of the tool: just
    opening it would write the -wal into the file of the user. The copy holds the saved edits of the -wal. The same for one
    with a -journal file (left = which input it is): the copy is as before the change that was never finished."""
    d = _input_folder(p)
    q, tmp = d / p.name, d / f"{os.getpid()}.tmp"
    side = {e: Path(str(p) + e) for e in ("-wal", "-journal") if Path(str(p) + e).is_file()}
    _enough_disk(sum(x.stat().st_size for x in (p, *side.values())), d, f"copy {p.name}")
    try:
        shutil.copyfile(p, tmp)
        for e, x in side.items():
            shutil.copyfile(x, str(tmp) + e)
        db = sqlite3.connect(str(tmp))
        try:
            db.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()            # (takes the unfinished change back)
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            db.execute("PRAGMA journal_mode=DELETE").fetchone()
        finally:
            db.close()
        when = max(x.stat().st_mtime_ns for x in (p, *side.values()))
        os.utime(tmp, ns=(when, when))
        for e in ("-wal", "-shm", "-journal"):
            Path(str(q) + e).unlink(missing_ok=True)
        os.replace(tmp, q)
    except sqlite3.Error as e:
        raise bad(f"its {' and '.join(side)} file cannot be read: {str(e)[:80]}")
    finally:
        for e in ("", "-wal", "-shm", "-journal"):
            Path(str(tmp) + e).unlink(missing_ok=True)
    _ORIGIN[_layer_key(q)] = original(p)
    if left:
        fixed(f"the {left} {p.name} was not closed well: a program stopped while it was saving (there is a -journal file)",
              "a copy is read, as it was before that last change. If the change is needed, open the file in QGIS and make it again")
    else:
        print(f"NOTE: {p.name} is open in another program or was not closed well (it has a -wal file): a copy is read, with all "
              f"saved edits.")
    return q


def _crc(p):
    """CRC of a whole file, as a zip keeps it for its files."""
    c = 0
    with open(p, "rb") as fh:
        while b := fh.read(1 << 22):
            c = zlib.crc32(b, c)
    return c


def _unzip(p, what, many):
    """Unpack the vector layer(s) of a zip into a folder of the tool (_input_folder). Only file names are taken from
    the zip, never its folders. A file that is there already is kept only when its content is that of the zip (size and
    CRC: some programs give every file of a zip the same date). The CRC goes into the time stamp of the unpacked file,
    so that a new content is a new file for all saved work."""
    try:
        z = zipfile.ZipFile(p)
    except Exception as e:
        raise UserError(f"the {what} {p.name} cannot be opened as a zip file ({str(e)[:120]}). Give the unpacked layer.")
    with z:
        files = [i for i in z.infolist() if not i.is_dir() and "__MACOSX" not in i.filename
                 and not Path(i.filename).name.startswith(".")]
        layers = [i for i in files if Path(i.filename).suffix.lower() in VECTOR_EXTS[:3]] \
            or [i for i in files if Path(i.filename).suffix.lower() == ".json"]
        names = [Path(i.filename).name for i in layers]
        if not layers:
            raise UserError(f"the {what} {p.name} holds no vector layer. {FORMAT_HINT}")
        if len(layers) > 1 and (not many or len({n.casefold() for n in names}) < len(names)):
            raise UserError(f"the {what} {p.name} holds {len(layers)} layers ({', '.join(names[:8])}). Unpack it and "
                            f"give the right one.")
        stems = {str(Path(i.filename).with_suffix("")) for i in layers}
        want = [i for i in files if str(Path(i.filename).with_suffix("")) in stems]
        if any(i.flag_bits & 1 for i in want):
            raise UserError(f"the {what} {p.name} is protected by a password. Unpack it and give the layer.")
        folder = _input_folder(p)
        keep = {Path(i.filename).name for i in want}
        for q in folder.iterdir():                     # left from an earlier version of the zip
            if q.is_file() and q.name not in keep:
                q.unlink()
        todo = []
        for i in want:
            q, when = folder / Path(i.filename).name, time.mktime(i.date_time + (0, 0, -1))
            if not (q.is_file() and q.stat().st_size == i.file_size and _crc(q) == i.CRC):
                todo.append((i, q))
            else:
                os.utime(q, ns=(int(when) * 10 ** 9 + i.CRC,) * 2)
        _enough_disk(sum(i.file_size for i, _ in todo), folder, f"unpack the {what} {p.name}")
        for i, q in todo:
            when = time.mktime(i.date_time + (0, 0, -1))
            tmp = folder / (q.name + ".part")
            try:
                with z.open(i) as src, open(tmp, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 22)
            except Exception as e:
                tmp.unlink(missing_ok=True)
                raise UserError(f"the {what} {p.name} is damaged ({str(e)[:120]}). Get the file again.")
            os.replace(tmp, q)
            os.utime(q, ns=(int(when) * 10 ** 9 + i.CRC,) * 2)
    for n in names:
        _ORIGIN[_layer_key(folder / n)] = original(p)
    _ORIGIN[_layer_key(folder)] = original(p)
    fixed(f"the {what} is a zip file ({p.name})", "unpacked in a folder of the tool, "
          + (f"{names[0]} is used" if len(names) == 1 else f"its {len(names)} layers are used"))
    return folder / names[0] if len(names) == 1 else folder


def own_layers(roles):
    """Two inputs that are two layers of one GeoPackage: the tools remember one layer per file, so the second input gets
    a file of its own (a link, no copy when possible). roles = [(path, what, layer name or None)] -> the paths."""
    used, out = {}, []
    for path, what, layer in roles:
        path = Path(path)
        if path.suffix.lower() == ".gpkg" and path.is_file():
            if not layer:
                polys = polygon_layers(list_layers(path))
                layer = polys[0][0] if len(polys) == 1 else None
            was = used.setdefault(_layer_key(path), (what, layer))
            if layer and was[1] and was[1] != layer:
                path = _layer_copy(path, what, layer, was[0])
        _LAYER_ROLE.pop(_layer_key(path), None)
        out.append(path)
    return out


def _layer_copy(path, what, layer, other):
    d = _input_folder(path, layer)
    _bring({path.name + e: Path(str(path) + e) for e in ("", "-wal") if Path(str(path) + e).is_file()}, d)
    _ORIGIN[_layer_key(d / path.name)] = original(path)
    fixed(f"the {other} and the {what} are two layers of one file ({path.name})", "each is read by its layer name")
    return d / path.name


# ---------------------------------------------------------------- the output: name, folder, disk
WINDOWS = os.name == "nt"
WINDOWS_PATH = 259                  # longest path most Windows programs can open
TEMP_LETTERS = 28                   # letters that temp_output adds to a name
SHP_LIMIT = 1.9 * 1024 ** 3         # a shapefile above 2 GB does not open in every program


def check_corners(what, geoms, budget, per_corner):
    """Stop before the long work when the biggest polygon alone cannot fit in the memory (budget in bytes)."""
    if len(geoms) == 0:
        return
    n = shapely.get_num_coordinates(geoms)
    i = int(np.argmax(n))
    if int(n[i]) * per_corner > budget:
        raise UserError(f"one polygon of the {what} layer has {int(n[i]):,} corners and does not fit in "
                        f"{human_size(budget)} of memory (about {human_size(int(n[i]) * per_corner)} needed). Raise "
                        f"--max-memory-gb, close other programs, or cut this polygon into parts")


def ensure_folder(out):
    """Make the output folder (every missing level) when its drive exists."""
    d = Path(out).parent
    if d.exists() or not Path(d.anchor or ".").exists():
        return
    try:
        d.mkdir(parents=True)
    except OSError:
        return
    fixed(f"the output folder {d.name} does not exist", "it was made")


def taken(out):
    """True when a file of this name, or one of its side files, is there."""
    return any(q.exists() for q in file_set(out, out_exts(out)).values())


def free_name(out):
    """`out`, or the first of <name>2, <name>3 ... that is not there yet: a name the tool makes up itself must never
    replace a file."""
    out, new, k = Path(out), Path(out), 1
    while taken(new):
        k += 1
        new = out.with_name(f"{out.stem}{'_' if out.stem[-1:].isdigit() else ''}{k}{out.suffix}")
    return new


def beside(out, stamp=False):
    """A free name next to `out`: <name>_new (_new2, _new3 ...), or <name>_new_<time>."""
    out = Path(out)
    return free_name(out.with_name(out.stem + "_new" + (time.strftime("_%Y%m%d_%H%M%S") if stamp else "") + out.suffix))


def _temp_mark():
    """This computer (4 letters) and this process: part of the names of the files the tool makes for a moment."""
    return f"{zlib.crc32(platform.node().encode()) & 0xffff:04x}_{os.getpid()}"


def temp_output(out, kind="partial"):
    """<name>__partial_<computer>_<process>: the name under which an output is written before it is put in place
    (kind "old": where the file it replaces waits). Left files of this kind from this process, or from one of this
    computer that does not run any more, are deleted. Nothing else is: a file <name>__partial or <name>__old is not ours."""
    out = Path(out)
    mine = _temp_mark()
    ends = out_exts(out)
    most, count = one_name(out)
    stem = out.stem
    if WINDOWS and len(str(out)) + TEMP_LETTERS > WINDOWS_PATH or count(stem) + TEMP_LETTERS + 4 > most:
        stem = "~" + _hash(out.name)[:8]                 # no room for the whole name
    form = re.compile(re.escape(f"{stem}__{kind}_{mine[:5]}") + r"(\d+)(\..+)$", re.S)
    for q in list(out.parent.iterdir()) if out.parent.is_dir() else []:
        m = form.match(q.name)
        if m and m.group(2) in ends and (int(m.group(1)) == os.getpid() or _pid_alive(m.group(1)) is False):
            try:
                q.unlink()
            except OSError:
                pass
    return out.with_name(f"{stem}__{kind}_{mine}{out.suffix}")


def _same_file(out, p):
    """True when writing `out` would replace the input p: the same file, a side file of it, or p typed without ending."""
    out, p = Path(out).resolve(), Path(p).resolve()
    shp = (".shp",) + SHP_PARTS
    return out == p or (not p.exists() and out.parent == p.parent and out.stem == p.name) or (
        out.suffix.lower() == ".shp" and p.suffix.lower() in shp and out.with_suffix("") == p.with_suffix(""))


def settle_output(out, inputs=(), exts=VECTOR_EXTS):
    """The output as it can be written, before any work: its ending, its folder (made when missing), a path Windows can
    open, and never the name of an input. inputs = [(path as given or None, what)]. Returns the output path."""
    out = Path(out).resolve()
    if out.suffix.lower() not in exts:
        raise UserError("the output must end with " + (" or ".join(exts) if len(exts) < 3 else
                                                       ", ".join(exts[:-1]) + " or " + exts[-1]))
    if WINDOWS and len(str(out)) + 14 > WINDOWS_PATH:                    # (_work, .lock and .shp.xml are added on the way)
        raise UserError(f"the path of the output is too long for Windows ({len(str(out))} letters, at most "
                        f"{WINDOWS_PATH - 14}). Choose a shorter folder or name")
    most, count = one_name(out)
    if count(out.name) + 8 > most:
        raise UserError(f"the name of the output is too long ({len(out.name)} letters). Choose a shorter one")
    ensure_folder(out)
    if not out.parent.is_dir():
        raise UserError(f"output folder does not exist: {out.parent}")
    if not folder_writable(out.parent):
        raise UserError(f"cannot write in the output folder {out.parent}")
    given = [(p, what) for p, what in inputs if p not in (None, "")]
    for p, what in given:
        if _same_file(out, p):
            new = beside(out)
            if any(_same_file(new, q) for q, _ in given):
                new = beside(out, stamp=True)
            fixed(f"the output {out.name} would replace the {what}", f"the result is written as {new.name}")
            return new
    return out


def free_output(out):
    """The file to write: `out`, or a new name beside it when `out` is open in another program."""
    if not locked_outputs(out):
        return out
    new = beside(out, stamp=True)
    fixed(f"the output {out.name} is open in another program", f"the result is written as {new.name}")
    return new


def work_folder(out, say=False):
    """The work folder of an output: <output name>_work next to it; in the temporary folder when the files in it would
    get a path that is too long for Windows."""
    out = Path(out)
    if WINDOWS and len(str(out)) + 60 > WINDOWS_PATH:
        if say:
            fixed("the path of the output is too long for Windows", "the work folder is made in the temporary folder")
        return Path(tempfile.gettempdir()) / "harvest_tools" / f"{out.stem[:30].strip()}_{_hash(str(out))[:8]}_work"
    return out.parent / (out.stem + "_work")


def need_disk(need, folder, what="the result"):
    """Stop before the long work when the disk cannot hold the result (need in bytes)."""
    free = shutil.disk_usage(folder).free
    if need > free:
        e = DiskSpaceError(f"not enough disk space for {what}: about {human_size(need)} needed, {human_size(free)} free in "
                           f"{folder}. Free some space or choose another folder")
        e.needed, e.free = need, free
        raise e


def too_large_for_shp(out, size):
    """The GeoPackage to write instead of a shapefile that would pass its 2 GB limit; else None."""
    out = Path(out)
    if out.suffix.lower() != ".shp" or size <= SHP_LIMIT:
        return None
    new = out.with_suffix(".gpkg")
    if taken(new):
        new = beside(new, stamp=True)
    fixed(f"the result (about {human_size(size)}) is too large for a shapefile", f"it is written as {new.name}")
    return new


EXCEL_ROWS = 1_048_576


def check_excel_rows(n, what="units", other=1, limit=None):
    """Stop when a table of n rows (and `other` rows above it) does not fit on an Excel sheet."""
    limit = limit or EXCEL_ROWS
    if n + other > limit:
        raise UserError(f"{n:,} {what} do not fit on an Excel sheet (at most {limit - other:,} rows). Use a bigger level")


def claim_output(out):
    """One run writes one file: a small lock file next to the output. When another live run is writing it, the result
    goes to a new name. Returns (output to write, lock); give the lock to release_lock at the end."""
    given = out = Path(out)
    k = 0
    while k < 1000:
        try:
            return out, acquire_lock(out.parent, f".{out.name}.lock", what=out.name, own=False)
        except UserError:
            while True:                                  # the next name that is no file yet
                k += 1
                new = given.with_name(f"{given.stem}_new{k if k > 1 else ''}{given.suffix}")
                if not taken(new):
                    break
            fixed(f"another run is writing {out.name}", f"this result is written as {new.name}")
            out = new
    raise UserError(f"could not lock the output {out.name}")


CLASS_CODES = {"81", "82", "232", "282"}
CLASS_WORDS = {"harvested": 82, "harvested cane": 82, "harvested sugarcane": 82, "harvested crop": 82,
               "remaining": 81, "remaining cane": 81, "remaining sugarcane": 81, "remaining crop": 81, "cloud": 232, "clouds": 232}
_CODE_AND_WORD = re.compile(r"^\s*(?:(?P<a>81|82|232)(?:\.0+)?[\s\-_:=.,/()]+(?P<word>[^\d()]*[a-z])[\s)]*|(?P<w2>[^\d()]*[a-z])"
                            r"[\s\-_:=.,/()]+(?P<b>81|82|232)(?:\.0+)?[\s)]*)$", re.I)       # '82 - Harvested', 'Harvested (82)'
_SWAP = set()                   # input files with latitude and longitude exchanged (vector_read puts them in order)
_STRAY = {}                     # input file -> rows of polygons far from all others (left out of the bounds)
_ENC = {}                       # input file -> the code page its names are really in


def word_code(v):
    """81 / 82 / 232 for a known class word in any case ('Harvested', 'remaining_cane'), also with its code beside it
    ('82 - Harvested', 'Cloud (232)') when the two say the same; None for anything else."""
    if not isinstance(v, str):
        return None
    both = _CODE_AND_WORD.match(v)
    code = CLASS_WORDS.get(re.sub(r"[\s_\-]+", " ", (both["word"] or both["w2"]) if both else v).strip().casefold())
    return code if not both or code == int(both["a"] or both["b"]) else None


def is_blank(v):
    return v is None or v != v or str(v).strip().casefold() in ("", "nan", "none", "null", "<na>")


# the names a class field can have beside `predicted` (any case). Numbers or words under any other name are no class.
CLASS_FIELDS = ("class", "classes", "class_id", "classid", "class_name", "classname", "pred", "predict", "prediction", "label",
                "gridcode", "dn")
HINT_WORDS = dict.fromkeys(("standing", "standing cane", "not harvested", "unharvested"), 81)       # only for class_hints, never read as classes


def class_code(v):
    """82, 81, 232 ... from a class value of any field type (82, 82.0, '82', 'Harvested', '82 - Harvested'); None when it is
    no class."""
    if word_code(v):
        return word_code(v)
    try:
        f = float(str(v).strip())
    except (TypeError, ValueError):
        return None
    return int(f) if math.isfinite(f) and f == int(f) else None


def codes_of(col):
    """Class codes of a column: (codes per row, {None when a row is empty, the codes and texts found})."""
    vals = np.asarray(col, dtype=object).tolist()
    kinds = {v: None if is_blank(v) else class_code(v) for v in set(vals)}
    codes = np.empty(len(vals), dtype=object)
    codes[:] = [kinds.get(v) for v in vals]
    return codes, {None if is_blank(v) else k if k is not None else str(v) for v, k in kinds.items()}


def worded(col):
    """True when a column holds class words ('Harvested')."""
    return any(word_code(v) for v in set(np.asarray(col, dtype=object).tolist()))


def read_columns(path, names):
    """{name: values} of some fields of a layer. (The reader gives them back in the order of the alphabet, not as asked.)"""
    if not names:
        return {}
    meta, _, _, data = vector_read(path, read_geometry=False, columns=names)
    got = dict(zip([str(n) for n in meta["fields"]], data))
    return {n: got[n] for n in names}


def class_columns(path):
    """The fields of a layer, apart from `predicted`, whose name says class (CLASS_FIELDS, the whole name) and that hold only
    class codes, class words or nothing: {name: (class codes per row, True when it holds words)}."""
    out = {}
    for name, col in read_columns(path, [str(n) for n in vector_info(path).get("fields", []) if str(n).casefold() in CLASS_FIELDS]).items():
        codes, kinds = codes_of(col)
        kinds.discard(None)
        if kinds and {str(k) for k in kinds} <= CLASS_CODES:
            out[name] = codes, worded(col)
    return out


def same_classes(columns):
    """True when all these columns (class codes per row) say the same in every row; empty = remaining cane."""
    return len({tuple(81 if c is None else c for c in col.tolist()) for col in columns}) <= 1


def class_hints(path, used=None):
    """Fields of a layer that perhaps hold its classes although class_field does not take them: {name: rows that are 82 or 232}.
    Such a field is only named in a WARNING. Nothing is asked when `predicted` has a value in any row, or when another field is used.
    Else a field whose name says class (CLASS_FIELDS) and that has 82 or 232 among few values; and, in a layer without such a field
    and without `predicted`, or with nothing in `predicted`, one with a class word or 81, 82, 232 in every filled row, 82 or 232 among them."""
    names = [str(n) for n in vector_info(path).get("fields", [])]
    own, says = own_field(names), [n for n in names if n.casefold() in CLASS_FIELDS]
    found = codes_of(read_columns(path, [own])[own])[1] - {None} if own else set()
    if used not in (None, own) or found:
        return {}
    others = [n for n in names if n.casefold() != "predicted" and n not in says] if own or not says else []
    out = {}
    for name, col in read_columns(path, says + others).items():
        vals = np.asarray(col, dtype=object).tolist()
        kinds = {v: _hint_word(v) for v in set(vals) if not is_blank(v)}
        told = {v for v, c in kinds.items() if c in (82, 232)}
        if told and (len(kinds) <= 10 if name in says else set(kinds.values()) <= {81, 82, 232}):
            out[name] = np.array([not is_blank(v) and v in told for v in vals], dtype=bool)
    return out


def _hint_word(v):
    return HINT_WORDS.get(re.sub(r"[\s_\-]+", " ", v).strip().casefold()) or class_code(v) if isinstance(v, str) else class_code(v)


def own_field(names):
    """The field `predicted` among the names of a layer, in any case, or None."""
    return "predicted" if "predicted" in names else next((n for n in names if n.casefold() == "predicted"), None)


def class_field(path, must=False, asked=None, other_codes=False, keep=False):
    """The one rule, for all tools, for the field with the classes of a layer: (its name, how).
    "own": `predicted`, in any case, always, also when it is empty (empty = remaining cane).
    "alone": without `predicted`, the field whose whole name says class (CLASS_FIELDS) and that holds nothing but classes; two of
    them that say different things stop the run.
    "stand-in": the layer must hold classes (must: a report, the layer of --check), its `predicted` has none in any row, and one such
    field has them. With two or more of them the run stops (keep = it goes on, all of it remaining cane: Tool 3, with a WARNING).
    "asked": the field `asked` that the user names, for a layer without `predicted` or without a class in it.
    (None, None): no field. other_codes = the user chose other codes as the classes: `predicted` is right without 81 / 82."""
    names = [str(n) for n in vector_info(path).get("fields", [])]
    own = own_field(names)
    asked = next((n for n in names if n != own and n.casefold() == (asked or "").casefold()), None)
    if own is not None:
        if other_codes or not (asked or must) or not (asked or any(n.casefold() in CLASS_FIELDS for n in names)):
            return own, "own"
        codes, kinds = codes_of(vector_read(path, read_geometry=False, columns=[own])[3][0])
        if len(codes) == 0 or {str(k) for k in kinds} & CLASS_CODES:
            return own, "own"
    if asked:
        return asked, "asked"
    hits = {n: codes for n, (codes, _) in class_columns(path).items()}
    if own is not None:
        if len(hits) > 1 and not keep:
            raise UserError(f"the field '{own}' of the layer {Path(path).name} holds no class, and its fields "
                            f"{' and '.join(repr(n) for n in hits)} do. Name the right one with --class-field, or copy it into '{own}'.")
        return (next(iter(hits)), "stand-in") if len(hits) == 1 else (own, "own")
    if not same_classes(hits.values()):
        raise UserError(f"the layer {Path(path).name} has no field 'predicted', and its fields {' and '.join(repr(n) for n in hits)} hold "
                        f"different classes. Name the right one with --class-field, or rename it to 'predicted'.")
    return (next(iter(hits)), "alone") if hits else (None, None)


def no_class_field(who, path):
    """The end of the run for a layer that must hold classes and has no field with them."""
    hint = list(class_hints(path))
    names = [str(n) for n in vector_info(path).get("fields", [])]
    return UserError(f"{who} has no field 'predicted' with the classes 81, 82 and 232"
                     + (f" (perhaps they are in '{hint[0]}')" if hint else "") + ". If they are in another field, name it: "
                     f"--class-field NAME (its fields: {', '.join(names) or 'none'}).")


def say_unused_classes(who, path, own, say=None):
    """A WARNING when the field `predicted` (own) of a report is empty in every row, but other fields look like the classes
    (class_hints): they are not used. say = as in say_class_field. Returns True when it was said."""
    hold = list(class_hints(path, own))
    if hold:
        many = len(hold) > 1
        (say or (lambda text, _: warn(text, once=True)))(
            f"the field '{own}' of {who} holds no class, so all of it counts as remaining cane. Its field{'s' if many else ''} "
            f"{', '.join(repr(n) for n in hold)} {'hold' if many else 'holds'} 82 or 232, but it is not certain that "
            f"{'one of them is' if many else 'it is'} the class, so {'they are' if many else 'it is'} not used. If it is, run again with "
            f"--class-field {hold[0]}", None)
    return bool(hold)


def say_class_field(who, name, how, say=None):
    """The line when the classes stand in another field than `predicted` (class_field): FIXED when it is the only one, a WARNING
    when it stands in for a `predicted` without classes. say(problem, action or None)."""
    say = say or (lambda problem, action: fixed(problem, action) if action else warn(problem, once=True))
    if how == "alone":
        say(f"{who} has no field 'predicted'", f"its field '{name}' is used: it holds only classes")
    elif how == "stand-in":
        say(f"the field 'predicted' of {who} holds no class. Its field '{name}' is used, the only other one with classes. Check "
            f"that they are the classes of the report", None)


def fixed_crs(path):
    return _CRS_FIX.get(_layer_key(path))


# ---------------------------------------------------------------- the doctor: does every input lie and read right?
NAMED_ROLES = ("boundary", "field survey")     # layers whose texts come into the result (names of units and fields)
PLACE_ORDER = ("raster", "L1", "report", CHECKED)     # whose place counts when two layers lie apart
ZONE_SHARE = 0.90                              # share of a layer that must lie on the others in the neighbouring zone
PLACE_SHARE = 0.99                             # a layer without .prj is in its place when this share lies on another layer
DATUM_GAIN = 0.02                              # so much more of the layer must lie there before an older datum is named
READ_GAIN, READ_NONE = 0.05, 0.10              # of two readings of a layer without .prj the one with so much more of it on L1 is taken; under
#                                                the second share the other one is ruled out
FAR_KM = 500                                   # latitude and longitude are only exchanged when it moves a layer further than this
INSIDE = (("FINAL", "L1"), ("previous report", "L1"), (CHECKED, "L1"), ("report", "boundary"))     # (inner, outer) layer
DATUM_M = 50                                   # older systems nearer than this are left out (WGS 72: no field layer uses it)
SHIFT_M, SHIFT_GAIN = 32, 0.01                 # shifts tried (metres; 30 is the largest one named) and the gain that is said
SHIFT_LEAST = 5                                # a shorter shift is not said (metres)
_SETTLED = {}


def settle_crs(roles, known=()):
    """The checks every input gets before it is used; what is certain is fixed for every later read of the file, the rest
    is a WARNING. Coordinate system missing or impossible, latitude and longitude exchanged, wrong UTM zone, a polygon
    far from all others, rows without a shape, unreadable names, layers shifted against each
    other. roles = [(path, what)]; known = [(what, crs, bounds)] of inputs that are no layers (the raster). A layer
    that fits nothing is left as it is (the checks after this stop or ask, as before). Returns {what: crs} of the known
    inputs whose zone cannot be true beside L1 (raster_zone): their numbers must be read in this system."""
    roles = [(Path(p), what) for p, what in roles]
    l1 = [p for p, what in roles if what == "L1"] if len(roles) == 1 else []
    moved = {w: raster_zone(c, b, l1[0]) for w, c, b in known if l1 and w == "raster"}
    moved = {w: moved[w] for w, c, _ in known if w in moved and moved[w] is not c}
    known = [(w, moved.get(w, c), b) for w, c, b in known]
    for p, _ in roles:
        watch(p)
    key = (tuple((_layer_key(p), what, _LAYERS.get(_layer_key(p)), *_stat(p)) for p, what in roles),
           tuple((w, str(c), tuple(b)) for w, c, b in known))
    stores = (_CRS_FIX, _STRAY, _ENC)
    if key not in _SETTLED:
        for p, _ in roles:
            for d in stores:
                d.pop(_layer_key(p), None)
            _SWAP.discard(_layer_key(p))
        say = []
        layers = _settle_place(roles, known, say)
        for x in layers:
            _settle_rows(x, say)
        _settle_shift(layers, say)
        _SETTLED.clear()
        _SETTLED[key] = (say, [{_layer_key(p): d.get(_layer_key(p)) for p, _ in roles} for d in stores],
                         {_layer_key(p) for p, _ in roles} & _SWAP)
    say, saved, swapped = _SETTLED[key]
    for d, old in zip(stores, saved):              # (another call with other inputs may have changed them)
        d.update({k: v for k, v in old.items() if v is not None})
    _SWAP.update(swapped)
    for fn, *args in say:
        if fn == "note":
            print(f"NOTE: {args[0]}")
        else:
            fixed(*args) if fn == "fixed" else warn(*args, once=True)
    return moved


def _stat(p):
    out = []
    for q in _sig_paths(p, "l1"):
        try:
            st = os.stat(q)
            out.append((q.name, st.st_size, st.st_mtime_ns, _content_whole(q)) if not q.name.endswith(("-wal", "-shm")) else q.name)
        except OSError:
            pass
    return tuple(out)


def _is_degrees(b):
    return b[0] >= -180 and b[2] <= 180 and b[1] >= -90 and b[3] <= 90


def _swap_box(b):
    return b[1], b[0], b[3], b[2]


def _meet(a, b):
    return bool(a and b) and a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def far_rows(b):
    """Rows of single polygons that lie more than 10 x the size of the whole area away from all others (at most one in
    a thousand). b = boxes (n, 4)."""
    ok = np.flatnonzero(np.isfinite(b).all(axis=1))
    if len(ok) < 5:
        return ok[:0]
    c = np.stack([(b[ok, 0] + b[ok, 2]) / 2, (b[ok, 1] + b[ok, 3]) / 2], 1)
    d = np.hypot(*(c - np.median(c, axis=0)).T)
    k = max(1, len(ok) // 1000)
    far = np.argsort(d)[-k:]
    core = b[np.delete(ok, far)]
    x0, y0, x1, y1 = core[:, 0].min(), core[:, 1].min(), core[:, 2].max(), core[:, 3].max()
    q = b[ok[far]]
    gap = np.hypot(np.maximum(np.maximum(x0 - q[:, 2], q[:, 0] - x1), 0), np.maximum(np.maximum(y0 - q[:, 3], q[:, 1] - y1), 0))
    return ok[far[gap > 10 * math.hypot(x1 - x0, y1 - y0)]]


_ZONES = []                     # L1 would lie on the raster in another UTM zone, and the raster cannot take the place of L1
_OPEN = []                      # layers in metres whose place is not known: what is wrong with them, in words


def _zone_label(crs):
    """'47N' of a UTM system, or None."""
    crs = pyproj.CRS(crs)
    return re.search(r"\d+[NS]", crs.coordinate_operation.name).group(0) if utm_zone_of(crs) else None


def _in_zone(crs, label):
    """The system of the zone `label` ('47N') in the datum of crs: a wrong zone says nothing against the datum."""
    crs, zone = pyproj.CRS(crs), zone_crs(int(label[:-1]), label[-1] == "N")
    if _same_datum(crs, zone):
        return zone
    name = re.sub(r"\d+[NS]$", label, (pyproj.CRS(crs.to_epsg()) if crs.to_epsg() else crs).name)
    return _named_system(name) or zone


def _same_datum(a, b):
    """True when two systems are of one datum (whatever their zones)."""
    try:
        a, b = pyproj.CRS(a).geodetic_crs, pyproj.CRS(b).geodetic_crs
        return a == b or a.datum.name.removesuffix(" ensemble") == b.datum.name.removesuffix(" ensemble")
    except Exception:
        return True


def _two_datums(a, b):
    """The sentence for two inputs that also name two datums ('' when it is one)."""
    return "" if _same_datum(a, b) else (f". They also name two datums ({pyproj.CRS(a).geodetic_crs.name} and "
                                         f"{pyproj.CRS(b).geodetic_crs.name}): each keeps its own")


def raster_zone(crs, bounds, l1_path):
    """The coordinate system in which the raster is read beside L1. A raster and an L1 that really lie in two UTM zones meet
    after the projection: nothing changes. When they lie apart, and the numbers of the raster lie on L1 in the zone of L1
    (or, for an L1 without a UTM zone, in the zone beside the one the raster says), one of the two labels is wrong. No
    third input says which one: L1 is trusted, never moved, and a WARNING asks to look at the result."""
    said = _zone_label(crs)
    if said is None:
        return crs
    try:                                       # (the label of the file itself, not one an earlier run of this program found)
        own = pyogrio.read_info(str(l1_path), **layer_kw(l1_path)).get("crs") or ("EPSG:4326" if is_geojson(l1_path) else None)
        zone = _zone_label(own) if own else said
        if zone == said:
            return crs
        b = np.asarray(vector_bounds(l1_path)[1], dtype=float).T.reshape(-1, 4)
    except Exception:
        return crs                                                # (a file that cannot be read is named by the checks after)
    b = np.delete(b, far_rows(b), axis=0)
    b = b[np.isfinite(b).all(axis=1)]
    if not len(b):
        return crs
    raw = (b[:, 0].min(), b[:, 1].min(), b[:, 2].max(), b[:, 3].max())
    if pyproj.CRS(own).is_geographic != _is_degrees(raw):
        return crs
    here, there = lonlat_box(crs, bounds), lonlat_box(own, raw)
    if here is None or there is None or here[0] > here[2] or there[0] > there[2] or _meet(here, there):
        return crs
    n = utm_zone_of(pyproj.CRS(crs))
    rb = (min(bounds[0], bounds[2]), min(bounds[1], bounds[3]), max(bounds[0], bounds[2]), max(bounds[1], bounds[3]))
    best = 0.0, None
    for c in [_in_zone(crs, zone)] if zone else [_in_zone(crs, f"{(n + k - 1) % 60 + 1}{said[-1]}") for k in (-1, 1)]:
        q = b if zone else _boxes_in({"b": b, "crs": own}, c)
        q = q[np.isfinite(q).all(axis=1)]
        if len(q):
            best = max(best, (_box_fit(q, rb), c), key=lambda t: t[0])
    fit, c = best
    if not fit:
        return crs
    name = Path(original(l1_path)).name
    both = f"the raster says {crs_label(crs)} and the L1 {name} says {crs_label(own)}"
    part = f" (only {100 * fit:.0f} % of them meet)" if fit < 0.5 else ""
    if zone:
        warn(f"{both}. They lie on each other only when one of the two zones is wrong, and nothing here says which one. L1 is "
             f"trusted: the raster is read in {crs_label(c)}{part}{_two_datums(crs, own)}. Look at the result on a map: if it lies in "
             f"the wrong place, the zone of L1 is wrong", once=True)
    else:
        warn(f"the raster says {crs_label(crs)}, but it lies on the L1 {name} only as UTM zone {_zone_label(c)}. L1 is trusted: "
             f"the raster is read in {crs_label(c)}{part}{_two_datums(crs, own)}. Look at the result on a map: if it lies in the wrong "
             f"place, the coordinate system of L1 is wrong", once=True)
    return rasterio.crs.CRS.from_user_input(c)


def _box_fit(b, rb):
    """How well boxes (n, 4) lie on one box: the larger of the share of their area in boxes whose centre is in it, and the
    share of the one box that lies in the box around all of them."""
    x, y, a = (b[:, 0] + b[:, 2]) / 2, (b[:, 1] + b[:, 3]) / 2, (b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1])
    on = (x >= rb[0]) & (x <= rb[2]) & (y >= rb[1]) & (y <= rb[3])
    w = min(rb[2], b[:, 2].max()) - max(rb[0], b[:, 0].min()), min(rb[3], b[:, 3].max()) - max(rb[1], b[:, 1].min())
    whole = (rb[2] - rb[0]) * (rb[3] - rb[1])
    return max(float(a[on].sum() / a.sum()) if a.sum() > 0 else 0.0,
               w[0] * w[1] / whole if min(w) > 0 and whole > 0 else 0.0)


def _settle_place(roles, known, say):
    """Coordinate system, order of the coordinates and UTM zone. Returns the layers as dicts (path, what, crs, fids,
    b = boxes of the rows, box in degrees)."""
    layers, good, odd = [], [], []
    _ZONES.clear()
    _OPEN.clear()
    for path, what in roles:
        crs, (fids, b) = vector_crs(path), vector_bounds(path)
        x = {"path": path, "what": what, "crs": crs, "fids": np.asarray(fids), "b": np.asarray(b, dtype=float).T.reshape(-1, 4)}
        layers.append(x)
        far = far_rows(x["b"])
        if len(far):
            _STRAY[_layer_key(path)] = far
            i = far[0]
            say.append(("warn", f"{plural(len(far), 'polygon')} of the {what} {path.name} {'lies' if len(far) == 1 else 'lie'} "
                                f"very far from all the others (the first is feature {x['fids'][i]}, near x "
                                f"{x['b'][i, 0]:,.3f}, y {x['b'][i, 1]:,.3f}). Look at it: it is not used to find the place "
                                f"of the layer"))
            x["b"] = x["b"].copy()
            x["b"][far] = np.nan
        ok = np.isfinite(x["b"]).all(axis=1)
        if not ok.any():
            x["box"] = None
            continue
        t = x["b"][ok]
        x["raw"] = raw = (float(t[:, 0].min()), float(t[:, 1].min()), float(t[:, 2].max()), float(t[:, 3].max()))
        if crs and pyproj.CRS(crs).is_geographic == _is_degrees(raw):
            x["box"] = lonlat_box(crs, raw)
            good.append(x)
        else:
            odd.append(x)
    solid = [{"path": None, "what": w, "crs": c, "raw": tuple(b), "box": lonlat_box(c, b)} for w, c, b in known]
    good = solid + good
    for x in sorted(odd, key=lambda x: not _is_degrees(x["raw"])):              # (degrees can only be WGS 84: they place the ones in metres)
        raw, crs, name = x["raw"], x["crs"], f"the {x['what']} {x['path'].name}"
        boxes = [y["box"] for y in good if y["box"] is not None]
        x["box"], r, old, line, free = None, _swap_box(raw), None, None, not crs or pyproj.CRS(crs).is_geographic
        degrees = _is_degrees(raw)
        systems = [pyproj.CRS(4326)] if degrees else _metre_systems(good)
        fits = [c for c in systems if any(_meet(lonlat_box(c, raw), q) for q in boxes)]
        swap = not fits and _is_degrees(r) and (not degrees and free or any(_meet(r, q) for q in boxes) and (
            not degrees or _far_apart(raw, r, [y["box"] for y in good if y["what"] == "L1" and y["box"]] or boxes)))
        if swap:                                       # (a latitude beyond the pole is wrong wherever the layer lies)
            fits = [pyproj.CRS(4326)]
        elif not fits and not crs:                     # beside the others as WGS 84, but on L1 in the older system of L1
            old, line = next(filter(lambda q: q[0], (_two_readings(x, c, good, True) for c in systems)), (None, None))
        if not fits and old is None and free:
            if degrees:
                fits = systems                         # degrees without a name can only be WGS 84, wherever they lie
            elif boxes:
                fits = _near_zones(x, good)
                if not fits and not crs:
                    old, line = next(filter(lambda q: q[0], (_two_readings(x, c, good, True) for c in _zones_there(good))), (None, None))
                fits = fits or old is None and (_nearest(raw, systems, good) if x["what"].startswith("cloud") else [])
        elif len(fits) > 1:                            # two projections put it on the others: the one with more of it there
            y = _reference(x, good) or next(y for y in good if y["box"] is not None)
            fits = [max(fits, key=lambda c: _on(x, c, y))]
        why = ("a wrong coordinate system (its coordinates are " + ("degrees)" if degrees else "metres)") if crs else
               "no coordinate system (.prj missing)")
        if old is None and len(fits) != 1:
            if not degrees:
                _OPEN.append(f"{name} has {why}, and its coordinates are metres (x from {raw[0]:,.0f} to {raw[2]:,.0f}, y from "
                             f"{raw[1]:,.0f} to {raw[3]:,.0f})")
            continue
        if old is None and not crs and not swap:
            old, line = _two_readings(x, fits[0], good)
        if old is not None:                            # L1 is in an older datum: WGS 84 or that one, by the share on L1
            x["crs"], x["box"] = old.to_wkt(), lonlat_box(old, raw)
            _CRS_FIX[_layer_key(x["path"])] = x["crs"]
            good.append(x)
            say.append(line if line[0] == "warn" else ("fixed", f"{name} has {why}", line[1]))
            continue
        x["crs"], x["box"] = fits[0].to_wkt(), lonlat_box(fits[0], r if swap else raw)
        if swap:
            _swap(x, say)
        new, on = not crs or pyproj.CRS(crs) != fits[0], any(_meet(x["box"], q) for q in boxes)
        share, doubt = _datum(x, fits[0], [y for y in good if y["box"] is not None]) if new else ("", None)
        y = _reference(x, good) if new and not crs and not doubt else None
        doubt = _other_datum(fits[0], x["raw"], y) if y else doubt         # (L1 is in an older datum that has no such zone)
        good.append(x)
        if new:
            _CRS_FIX[_layer_key(x["path"])] = x["crs"]
            say.append(("fixed", f"{name} has {why}", f"taken as {crs_label(fits[0])}" + (f", which puts it on the other layers{share}" if on else "")))
            if doubt:
                say.append(("warn", f"the place of {name} is not certain: {doubt}. Look at it once on a map, or save the layer "
                                    f"again with its own coordinate system (.prj)"))
    # layers that lie apart: the biggest group that lies together is right, else the one of the raster / L1 / report
    here = [x for x in good if x["box"] is not None and x["box"][0] <= x["box"][2]]
    l1 = next((y for y in here if y["what"] == "L1"), None)
    for x in here if l1 else ():                       # each layer by itself against L1, also when two have the same fault
        if x["path"] is not None and x is not l1 and pyproj.CRS(x["crs"]).is_geographic and not _meet(x["box"], l1["box"]):
            r = _swap_box(x["raw"])
            if _is_degrees(r) and _far_apart(x["raw"], r, [l1["box"]]) and _meet(lonlat_box(x["crs"], r), l1["box"]):
                x["box"] = lonlat_box(x["crs"], r)
                _swap(x, say)
    firm = [x for x in here if not x["what"].startswith("cloud")]
    groups = []
    for x in firm:
        hit = [g for g in groups if any(_meet(x["box"], y["box"]) for y in g)]
        groups = [g for g in groups if g not in hit] + [[x] + [y for g in hit for y in g]]
    if not groups:
        return layers
    rank = lambda x: PLACE_ORDER.index(x["what"]) if x["what"] in PLACE_ORDER else len(PLACE_ORDER)          # noqa: E731
    main = min(groups, key=lambda g: (-len(g), min(map(rank, g))))
    tie = sum(len(g) == len(main) for g in groups) > 1
    for x in here:
        if x["path"] is None or any(_meet(x["box"], y["box"]) for y in main):
            continue
        crs = pyproj.CRS(x["crs"])
        if crs.is_geographic:
            r = _swap_box(x["raw"])
            if _is_degrees(r) and _far_apart(x["raw"], r, [y["box"] for y in here if y is not x]) and any(_meet(lonlat_box(crs, r), y["box"]) for y in main):
                x["box"] = lonlat_box(crs, r)
                _swap(x, say)
            continue
        label, cloud = _zone_label(crs), x["what"].startswith("cloud")
        if label is None:
            continue
        z, right = int(label[:-1]), []
        theirs = [q for q in dict.fromkeys(_zone_label(y["crs"]) for y in sorted(main, key=rank)) if q and q != label]
        for labels in (theirs, [f"{(z + k - 1) % 60 + 1}{label[-1]}" for k in (-1, 1)]):
            for c in (_in_zone(crs, q) for q in labels if not right):
                box = lonlat_box(c, x["raw"])
                if any(_meet(box, y["box"]) for y in main):
                    share = max(_share(dict(x, crs=c), y) for y in main)
                    if share > 0:
                        right.append((c, box, share))
        if len(right) != 1:
            continue
        c, box, share = right[0]
        now = _zone_label(c)
        if tie and all(y["path"] is None for y in main):
            _ZONES.append(f"The {x['what']} says UTM zone {label} and would lie on the {main[0]['what']} as UTM zone {now}: one of "
                          f"the two files says a wrong zone. Correct that file (in QGIS: Layer > Set CRS of Layer, then save it)")
            continue
        x["box"], x["crs"] = box, c.to_wkt()
        _CRS_FIX[_layer_key(x["path"])] = x["crs"]
        first = min(main, key=rank)
        other = first["what"]
        say.append(("fixed", f"the {x['what']} {x['path'].name} says {crs_label(crs)} but lies on the {other} only as "
                             f"UTM zone {now}", f"{crs_label(c)} is used"))
        if tie or cloud or share < ZONE_SHARE:
            why = (f"only the {other} says which UTM zone is the right one" if tie else "it lies on the other layers only there" if cloud else
                   f"only {100 * share:.0f} % of it lies on the {other} there")
            say.append(("warn", f"the {x['what']} says UTM zone {label} and is read in {now}: {why}{_two_datums(crs, first['crs'])}. "
                                f"Look at the result once on a map: if it lies in the wrong place, "
                                + (f"the zone of the {other} is wrong" if tie else f"it is not the {x['what']} of this area")))
    return layers


def _metre_systems(layers):
    """The systems in metres that the other layers name for a layer that names none: their UTM zones, always in WGS 84, and any
    other projection as it is."""
    out = []
    for y in layers:
        c = pyproj.CRS(y["crs"])
        label = _zone_label(c)
        c = zone_crs(int(label[:-1]), label[-1] == "N") if label else c
        if not c.is_geographic and c not in out:
            out.append(c)
    return out


def _nearest(raw, systems, others):
    """[the system of `systems` that puts numbers nearest to L1 (else to the first other layer)], or []."""
    here = sorted((y for y in others if y["box"] is not None), key=lambda y: y["what"] != "L1")

    def far(c):
        a, b = lonlat_box(c, raw), here[0]["box"]
        return math.hypot(*(max(a[k] - b[k + 2], b[k] - a[k + 2], 0) for k in (0, 1))) if a else math.inf
    return [min(systems, key=far)] if systems and here else []


def _reference(x, others):
    """The layer that says where layer x (or the raster) lies: L1, for L1 itself the raster or a report, in Tool 3 the boundary or the
    report. None when there is none."""
    order = {"L1": ("raster", "FINAL", "previous report", CHECKED), "boundary": ("report",), "report": ("boundary",),
             "field survey": ("boundary", "report")}.get(x["what"], ("L1",))
    return next((y for w in order for y in others if y["what"] == w and y["box"] is not None), None)


def _on(x, c, y):
    """The share of layer x, read in the system c, that lies on its reference y; when x is the one that must hold y (L1, boundary,
    raster) the share of y that lies on x."""
    q = dict(x, crs=c.to_wkt(), box=lonlat_box(c, x["raw"]))
    if q["box"] is None:
        return 0.0
    if x["path"] is None or y["path"] is None:                                  # beside a raster: the boxes of all polygons
        layer, r = (y, q) if x["path"] is None else (q, y)
        try:
            b = _boxes_in(layer, r["crs"])
        except Exception:
            return 0.0
        b = b[np.isfinite(b).all(axis=1)]
        e = r["raw"]
        w = [np.minimum(b[:, k + 2], max(e[k], e[k + 2])) - np.maximum(b[:, k], min(e[k], e[k + 2])) for k in (0, 1)]
        whole = float(((b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1])).sum())
        return float((np.maximum(w[0], 0) * np.maximum(w[1], 0)).sum()) / whole if whole > 0 else 0.0
    return _share(y, q) if (y["what"], x["what"]) in INSIDE else _share(q, y)


def _near_zones(x, others):
    """The UTM zone (WGS 84) that puts a layer in metres without a name on the others: [system], or [] when none of the zones where
    they lie, or beside them, does it or more than one."""
    out = [c for c in _zones_there(others) if any(_meet(lonlat_box(c, x["raw"]), y["box"]) and _on(x, c, y) > 0 for y in others
                                                  if y["box"] is not None)]
    return out if len(out) == 1 else []


def _zones_there(others):
    """The UTM zones (WGS 84) where layers lie, and the ones beside them."""
    boxes = [y["box"] for y in others if y["box"] is not None and y["box"][0] <= y["box"][2]]
    zones = dict.fromkeys(((_zone_of_lon((b[0] + b[2]) / 2) + k - 1) % 60 + 1, (b[1] + b[3]) / 2 >= 0) for b in boxes for k in (0, -1, 1))
    return [zone_crs(*z) for z in zones]


def _far_apart(raw, turned, boxes):
    """True when a layer in degrees lies more than FAR_KM from every other one, and with latitude and longitude exchanged more
    than FAR_KM from where it is now. (Near a place with longitude = latitude the two readings are neighbours.)"""
    def km(a, b):
        gap = [max(a[k] - b[k + 2], b[k] - a[k + 2], 0) for k in (0, 1)]
        return 111 * math.hypot(gap[0] * math.cos(math.radians((a[1] + a[3] + b[1] + b[3]) / 4)), gap[1])
    return km(raw, turned) > FAR_KM and all(km(raw, b) > FAR_KM for b in boxes)


def _older_systems(crs, raw):
    """The other systems of the area in which the same numbers are a place more than DATUM_M away (an older datum with the
    same UTM zone or also in degrees): [(system, metres away)], one for each place."""
    crs = pyproj.CRS(crs)
    box = lonlat_box(crs, raw)
    if box is None:
        return []
    x, y, out = (raw[0] + raw[2]) / 2, (raw[1] + raw[3]) / 2, []
    zone = re.search(r"UTM zone \d+[NS]$", (zone_crs(_zone_of_lon(x), y >= 0) if crs.is_geographic else crs).name)
    if not zone:
        return []
    geod, at = pyproj.Geod(ellps="WGS84"), pyproj.Transformer.from_crs(crs, 4326, always_xy=True).transform(x, y)
    for info in pyproj.database.query_crs_info(auth_name="EPSG", pj_types=[pyproj.enums.PJType.PROJECTED_CRS],
                                                     area_of_interest=pyproj.aoi.AreaOfInterest(*box)):
        if not info.name.endswith("/ " + zone.group(0)) or info.name.startswith("WGS 72"):       # (no field layer uses it)
            continue
        try:
            c = pyproj.CRS.from_epsg(int(info.code))
            c = c.geodetic_crs if crs.is_geographic else c
            p = pyproj.Transformer.from_crs(c, 4326, always_xy=True).transform(x, y)
            m = geod.inv(*at, *p)[2]
        except Exception:
            continue
        if DATUM_M < m < 5000 and not any(geod.inv(*p, *q)[2] < DATUM_M for _, _, q in out):
            out.append((c, m, p))
    return [(c, m) for c, m, _ in out]


def _two_readings(x, crs, others, on=False):
    """For a layer (or raster) without a coordinate system beside a reference layer (L1) in an older datum: it can be in WGS 84 (`crs`) or
    in that datum. The reading with the larger share on L1 is taken when it is READ_GAIN larger, else WGS 84 (the older one also when
    nothing of the layer lies on L1 in WGS 84). Returns (the system taken, its line: ("fixed", what was done) when the other reading is
    ruled out, else ("warn", text) with both readings), or (None, None) when there is no second reading (on = True: or none that puts it
    on L1)."""
    y = _reference(x, others)
    c, m = _same_in(crs, x["raw"], y) if y else (None, 0)
    if c is None:
        return None, None
    old, new = _on(x, c, y), _on(x, crs, y)
    if on and not old + new:
        return None, None
    take_old = old >= new + READ_GAIN or old > 0 == new
    (a, most), (b, less) = sorted(((c, old), (crs, new)), key=lambda q: (q[0] is c) != take_old)
    ref, turn = y["what"] if y["what"] == "L1" else f"the {y['what']}", x["path"] is None or (y["what"], x["what"]) in INSIDE
    if less < READ_NONE and most >= less + READ_GAIN and not (take_old and x["what"].startswith("cloud")):      # (a cloud may lie beside L1)
        return a, ("fixed", f"taken in the system of {ref}: {crs_label(a)}" if take_old else f"taken as {crs_label(a)}, which puts it on the other layers")
    who = f"the raster {Path(x['name']).name}" if x["path"] is None else f"the {x['what']} {x['path'].name}"
    part = [f"{100 * v:.1f} % of {ref if turn else 'it'} {'lies' if k == 0 else 'would lie'} on {'it' if turn else ref}" for k, v in enumerate((most, less))]
    return a, ("warn", f"the place of {who} is not certain: it has no coordinate system{'' if x['path'] is None else ' (.prj missing)'}. It is read in "
                       f"{crs_label(a)}, where {part[0]}; in {crs_label(b)}, about {m:,.0f} m away, {part[1]}. Look at the result once on a map, or "
                       + ("give the raster its own coordinate system" if x["path"] is None else "save the layer again with its own coordinate system (.prj)"))


def _same_in(crs, raw, y):
    """(the system `crs`, WGS 84, in the older datum of layer y; metres between the two there), or (None, 0) when y is in the same
    datum, to a metre."""
    try:
        theirs = pyproj.CRS(y["crs"])
        if _same_datum(theirs, crs) or theirs.geodetic_crs.name.startswith("WGS 72"):
            return None, 0
        label, c = _zone_label(crs), theirs.geodetic_crs
        if label:
            c = _in_zone(theirs, label) if _zone_label(theirs) else _named_system(f"{c.name} / UTM zone {label}")
        elif not crs.is_geographic:
            return None, 0
        x, y0, was = (raw[0] + raw[2]) / 2, (raw[1] + raw[3]) / 2, c
        if c is None:                            # (no such zone in that datum: the distance is still known)
            x, y0 = pyproj.Transformer.from_crs(crs, 4326, always_xy=True).transform(x, y0)
            crs, c = pyproj.CRS(4326), theirs.geodetic_crs
        a, b = (pyproj.Transformer.from_crs(q, 4326, always_xy=True).transform(x, y0) for q in (crs, c))
        m = pyproj.Geod(ellps="WGS84").inv(*a, *b)[2]
        return (was, m) if m > 1 else (None, 0)                  # (None, m: no such zone there)
    except Exception:
        return None, 0


def _datum(x, crs, others):
    """A layer without a (possible) coordinate system was put on the others with `crs`: how much of it lies there (text), and
    why that may be another datum than its own (None = no sign of it). The layer is never moved to an older datum: the same
    numbers lie some hundred metres away there and fit nearly as well. Only a layer that must lie inside another one can
    show it (INSIDE): nearly all of it does in the older system, and clearly less in this one. Another sign is a layer of the
    run that is in another datum."""
    other = None
    for y in sorted(others, key=lambda y: y["what"] != "L1"):
        if y["path"] is None or (x["what"], y["what"]) not in INSIDE:         # (inside L1 the share says it, below)
            other = other or _other_datum(crs, x["raw"], y)
    try:
        inside = [y for y in others if y["path"] is not None and (x["what"], y["what"]) in INSIDE + tuple(q[::-1] for q in INSIDE)]
        if not inside:
            return "", other
        y = min(inside, key=lambda y: PLACE_ORDER.index(y["what"]) if y["what"] in PLACE_ORDER else len(PLACE_ORDER))
        turn = (x["what"], y["what"]) not in INSIDE                         # x is the outer layer: y must lie in it

        def share(c):
            q = dict(x, crs=c.to_wkt(), box=lonlat_box(c, x["raw"]))
            both = [_share(y, q) if turn else _share(q, y)]
            if "previous report" in (x["what"], y["what"]):                 # (it may be the larger one: cane that was cut before)
                both.append(_share(q, y) if turn else _share(y, q))
            return max(both)
        now = share(crs)
        text = f" ({100 * now:.1f} % of the smaller of the two lies on the {y['what']})"
        if now >= PLACE_SHARE:
            return text, other
        older = _older_systems(crs, x["raw"])
        there, m, c = max(((share(c), -m, c) for c, m in older), key=lambda t: t[:2], default=(0, 0, None))
        if there < PLACE_SHARE or there <= now + DATUM_GAIN:
            return text, other
        a, b = (y["what"], x["what"]) if turn else (x["what"], y["what"])
        return text, (f"in {crs_label(c)}, about {-m:,.0f} m away, {100 * there:.1f} % of the {a} would lie on the {b}, and as "
                      f"{crs_label(crs)} only {100 * now:.1f} %")
    except Exception:
        return "", other


def _other_datum(crs, raw, y):
    """Why a layer read in `crs` (WGS 84) may be in the datum of layer y (None = it is the same one, to a metre)."""
    m = _same_in(crs, raw, y)[1]
    return f"the {y['what']} is in {pyproj.CRS(y['crs']).geodetic_crs.name}; if this layer is too, it belongs about {m:,.0f} m away" if m else None


def _named_system(name):
    """The projected system of this name, or None."""
    return next((pyproj.CRS.from_epsg(int(i.code)) for i in pyproj.database.query_crs_info(
        auth_name="EPSG", pj_types=[pyproj.enums.PJType.PROJECTED_CRS]) if i.name == name), None)


def _swap(x, say):
    _SWAP.add(_layer_key(x["path"]))
    x["b"] = x["b"][:, [1, 0, 3, 2]]
    x["raw"] = _swap_box(x["raw"])
    say.append(("fixed", f"the {x['what']} {x['path'].name} has latitude and longitude exchanged", "they were put in order"))


def _local_crs(x):
    """The UTM zone at the centre of a layer (metres, for the comparisons of two layers)."""
    b = x["box"]
    return zone_crs(_zone_of_lon((b[0] + b[2]) / 2), (b[1] + b[3]) / 2 >= 0)


def _boxes_in(x, crs):
    """Boxes of the rows of a layer in another system (from their four corners), NaN where there are none."""
    b = x["b"]
    out = np.full(b.shape, np.nan)
    ok = np.isfinite(b).all(axis=1)
    if ok.any():
        tr = pyproj.Transformer.from_crs(x["crs"], crs, always_xy=True)
        xs, ys = tr.transform(b[ok][:, [0, 0, 2, 2]].ravel(), b[ok][:, [1, 3, 1, 3]].ravel())
        xs, ys = xs.reshape(-1, 4), ys.reshape(-1, 4)
        out[ok] = np.stack([xs.min(1), ys.min(1), xs.max(1), ys.max(1)], 1)
    return out


def _some(x, rows, crs):
    """Polygons of some rows of a layer in metres, repaired (missing ones as empty)."""
    _, _, wkb, _ = vector_read(x["path"], columns=[], fids=x["fids"][rows])
    g = from_wkb_safe(wkb)[0]
    g[shapely.is_missing(g)] = shapely.Polygon()
    return repair(project_geoms(shapely.force_2d(g), x["crs"], crs))


def _pick(x, y, n, crs, margin=0.0):
    """At most n polygons of layer x spread over the file, and for each the union of what layer y has there (within
    margin metres of its box): (polygons, unions)."""
    bx = _boxes_in(x, crs)
    rows = np.flatnonzero(np.isfinite(bx).all(axis=1) & (np.nan_to_num(bx[:, 2] - bx[:, 0]) > 0))
    rows = rows[np.unique(np.linspace(0, len(rows) - 1, min(n, len(rows))).astype(int))] if len(rows) else rows
    if len(rows) == 0:
        return np.zeros(0, dtype=object), np.zeros(0, dtype=object)
    g = _some(x, rows, crs)
    grow = np.array([-margin, -margin, margin, margin])
    want = shapely.box(*(bx[rows] + grow).T)
    if y["path"] is None:
        near = np.array([shapely.box(*y["raw"])], dtype=object)
        near = project_geoms(shapely.segmentize(near, (y["raw"][2] - y["raw"][0]) / 20 or 1), y["crs"], crs)
    else:
        by = _boxes_in(y, crs)
        fin = np.flatnonzero(np.isfinite(by).all(axis=1))
        near = _some(y, np.unique(fin[STRtree(shapely.box(*by[fin].T)).query(want)[1]]), crs)
    i, j = STRtree(near).query(want) if len(near) else (np.zeros(0, int), np.zeros(0, int))
    with ThreadPoolExecutor(n_cpus()) as ex:
        u = list(ex.map(lambda k: shapely.union_all(shapely.clip_by_rect(near[j[i == k]], *want[k].bounds)), range(len(want))))
    out = np.empty(len(u), dtype=object)
    out[:] = u
    return g, out


def _share(x, y, n=200):
    """The share of the area of layer x that lies on layer y (from at most n polygons)."""
    try:
        g, u = _pick(x, y, n, _local_crs(y))
        whole = shapely.area(g).sum()
        return float(shapely.area(shapely.intersection(g, u)).sum() / whole) if whole else 0.0
    except Exception:
        return 0.0


def find_shift(x, y, n=500, cells=60_000_000, points=20_000):
    """(metres east, metres north) by which layer x lies off layer y, or None. Only layers that do not lie on each other
    to 99 % are looked at. Points spread over the sample are then moved by every shift up to SHIFT_M in steps of one
    metre over a 1 m raster of the other layer: the best shift must raise the shared area by more than SHIFT_GAIN."""
    crs, m = _local_crs(y), SHIFT_M + 1
    g, u = _pick(x, y, n, crs, m)
    whole = shapely.area(g).sum()
    if not whole or shapely.area(shapely.intersection(g, u)).sum() >= (1 - SHIFT_GAIN) * whole:
        return None
    b = shapely.bounds(g)
    size = (b[:, 2] - b[:, 0] + 2 * m) * (b[:, 3] - b[:, 1] + 2 * m)
    order = np.argsort(size)
    order = order[np.cumsum(size[order]) <= cells]                    # the biggest polygons say the least: left out
    step = max(1, int(shapely.area(g[order]).sum() / points))
    d = np.arange(-SHIFT_M, SHIFT_M + 1)
    score, total = np.zeros((len(d), len(d)), dtype=np.int64), 0
    near, points_near = score.copy(), 0                               # the same for the polygons that lie mostly on the other layer

    def one(k):
        x0, y1 = math.floor(b[k, 0]) - m, math.ceil(b[k, 3]) + m
        shape = (int(y1 - math.floor(b[k, 1]) + m), int(math.ceil(b[k, 2]) + m - x0))
        tf = rasterio.Affine(1, 0, x0, 0, -1, y1)
        mine = features.rasterize([(g[k], 1)], out_shape=shape, transform=tf, dtype="uint8")
        rc = np.argwhere(mine)
        if step > 1:                       # (by chance: every step-th cell falls into the same few columns of a big field)
            rc = rc[np.random.default_rng(int(k)).integers(0, len(rc), max(1, len(rc) // step))] if len(rc) else rc
        if len(rc) == 0 or shapely.is_empty(u[k]):
            return None, len(rc)
        his = features.rasterize([(u[k], 1)], out_shape=shape, transform=tf, dtype="uint8")
        r, c = rc[:, 0][:, None] - d[None, :], rc[:, 1][:, None] + d[None, :]          # north = up = smaller row
        return np.stack([his[r[:, i][:, None], c].sum(axis=0) for i in range(len(d))]).astype(np.int64), len(rc)
    with ThreadPoolExecutor(n_cpus()) as ex:
        for s, k in ex.map(one, order):
            total += k
            if s is not None:
                score += s
                if 2 * s[SHIFT_M, SHIFT_M] > k:
                    near, points_near = near + s, points_near + k
    if total < 200:
        return None
    best = score.max()
    if best - score[SHIFT_M, SHIFT_M] <= SHIFT_GAIN * total:
        return None
    if best > score[2:-2, 2:-2].max():           # still better at the edge of the search: moved further, or other land
        return None
    i, j = np.nonzero(score >= best - 0.0005 * total)
    k = np.argmin(np.hypot(d[i], d[j]))                                # the smallest shift that is as good as the best
    if max(abs(d[i[k]]), abs(d[j[k]])) > SHIFT_M - 2:                  # better and better up to the edge: not a shift,
        return None                                                    # the layers only cover different land
    # a layer that is only wider: much of its polygons lies outside wherever they go
    if points_near - near[i[k], j[k]] > 0.3 * (points_near - near[SHIFT_M, SHIFT_M]):
        return None
    return -int(d[j[k]]), -int(d[i[k]])


SHIFT_PAIRS = (("FINAL", "L1"), ("previous report", "L1"), (CHECKED, "L1"), ("report", "boundary"))


def _gain_of_shift(x, y, e, n):
    """By how much more of its area layer x lies on layer y when it is moved back by (e, n) metres."""
    g, u = _pick(x, y, 500, _local_crs(y), SHIFT_M + 1)
    now, then = (shapely.area(shapely.intersection(q, u)).sum() for q in (g, shapely.transform(g, lambda c: c - [e, n])))
    return float(then - now) / (float(shapely.area(g).sum()) or 1.0)


def _settle_shift(layers, say):
    by = {}
    for x in layers:
        if x.get("box") is not None and x["crs"]:
            by.setdefault(x["what"], x)
    for a, b in SHIFT_PAIRS:
        if a not in by or b not in by or not _meet(by[a]["box"], by[b]["box"]):
            continue
        x, y = by[a], by[b]
        try:
            size = [np.nansum((q[:, 2] - q[:, 0]) * (q[:, 3] - q[:, 1])) for q in (_boxes_in(z, _local_crs(y)) for z in (x, y))]
            turn = -1 if size[0] > size[1] else 1             # the smaller layer lies in the larger one, never the other way
            s = find_shift(*((x, y) if turn == 1 else (y, x)))
        except Exception:
            continue                                         # (only a hint: never a reason to stop)
        if s:
            e, n = s[0] * turn, s[1] * turn
            if math.hypot(e, n) < SHIFT_LEAST or _gain_of_shift(x, y, e, n) < SHIFT_GAIN:
                continue
            way = ("north" if n > 0 else "south") if abs(n) > 2 * abs(e) else ("east" if e > 0 else "west") if abs(e) > \
                2 * abs(n) else ("north" if n > 0 else "south") + "-" + ("east" if e > 0 else "west")
            say.append(("warn", f"the {a} {x['path'].name} looks shifted by about {round(math.hypot(e, n))} m to the {way} "
                                f"against the {b}. Check it in QGIS: a layer must not be moved by hand"))


def area_unit(name):
    """The unit of an area column by its name (area_ac, area_rai ...), or None."""
    return next((u for u in UNITS if u.field == str(name).casefold()), None)


def _settle_rows(x, say):
    """What the rows of one layer say: an area without a shape, names in another code page."""
    path, what, key = x["path"], x["what"], _layer_key(x["path"])
    info = vector_info(path)
    names, b = [str(n) for n in info.get("fields", [])], x["b"]
    col = next((n for n in names if area_unit(n)), None)
    none = np.flatnonzero(~((b[:, 2] > b[:, 0]) & (b[:, 3] > b[:, 1]))) if len(b) else np.zeros(0, int)
    none = np.setdiff1d(none, _STRAY.get(key, np.zeros(0, int)))
    if col and len(none):
        v = np.asarray(vector_read(path, read_geometry=False, columns=[col], fids=x["fids"][none])[3][0], dtype=float)
        v = v[np.isfinite(v) & (v > 0)]
        if len(v):
            ac = to_acres(v.sum(), area_unit(col))
            say.append(("warn", f"{plural(len(v), 'row')} of the {what} {path.name} {'has' if len(v) == 1 else 'have'} no shape "
                                f"but an area of {acres_text(ac)} acres. This land is missing in the result. Get the layer again"))
    if what in NAMED_ROLES and path.suffix.lower() == ".shp":
        _settle_names(path, what, say)
    elif _wide_page(path):                                    # (its names are not used, but the names of its fields are)
        say.append(("warn", f"the .cpg file of the {what} {path.name} says '{_said_page(path)[0][:40]}', which can be the code page of no "
                            f"shapefile. It is not used"))


def _plain_code(v):
    t = str(v).strip()
    return t[:-2] if t.endswith(".0") else t


THAI_LETTER = re.compile("[\u0e01-\u0e5b]")


def dbf_texts(path, full=None):
    """The different texts with letters outside ASCII in a .dbf (names of fields and values), as bytes. full = a set that gets
    the values that fill their field to its last byte: the end of such a value may be cut off."""
    dbf = side_file(Path(path), ".dbf")
    raw = np.fromfile(dbf, dtype=np.uint8)
    n, head, row = struct.unpack("<IHH", raw[4:12].tobytes())
    out, at, k = set(), 1, 32
    rows = raw[head:head + n * row].reshape(-1, row) if n and len(raw) >= head + n * row else np.zeros((0, max(row, 1)), np.uint8)
    while k + 32 <= head and raw[k] != 13:
        d = raw[k:k + 32]
        name, size = d[:11].tobytes().split(b"\0")[0], int(d[16])
        if any(c > 127 for c in name):
            out.add(name.strip(b" "))
        if chr(d[11]) == "C" and size:
            cell = rows[:, at:at + size]
            hit = cell[(cell > 127).any(axis=1)]
            if len(hit):
                for c in map(bytes, np.unique(hit, axis=0)):
                    t = c.split(b"\0")[0].strip(b" ")
                    out.add(t)
                    if full is not None and c[-1] not in b" \0":
                        full.add(t)
        at, k = at + size, k + 32
    return {t for t in out if not t.isascii()}


_CONSONANT, _ON_TOP, _BEFORE = "\u0e01-\u0e2e", "\u0e31\u0e34-\u0e3a\u0e47-\u0e4e", "\u0e40-\u0e44"
# Thai as it is written: a vowel or tone sign above or below stands on a consonant, a leading vowel stands before one
THAI_SPELLING = re.compile(f"^(?:(?:\u0e40\u0e40|[{_BEFORE}])?[{_CONSONANT}][{_ON_TOP}]*(?:[\u0e30\u0e32\u0e33]|(?<=[\u0e24\u0e26])\u0e45)*"
                           f"[\u0e2f\u0e46]?)*[\u0e50-\u0e59]*$|^\u0e2f\u0e25\u0e2f$")
_SHORT_THAI = re.compile(f"(?:^|[\\s(])[{_CONSONANT}]\\.\\s*[\\d]")                    # one letter, a dot, a number: 'village 5' in short
# a Latin letter right before a Thai one, small Latin letters right after one, a Thai sign that stands on nothing, a Latin word that
# begins with one Thai letter, a quote or dash between a Thai and a Latin letter: hardly any name is written like that
_TWO_ALPHABETS = re.compile(f"[A-Za-z][\u0e01-\u0e5b]|[\u0e01-\u0e5b][\u20ac\u2026\u2018\u2019\u201c\u201d\u2022\u2013\u2014]?[a-z]{{2}}"
                            f"|(?<![\u0e01-\u0e5b])(?:[{_ON_TOP}]|[{_CONSONANT}][A-Z]{{2}})"
                            "|[\u0e01-\u0e5b][\u20ac\u2026\u2018\u2019\u201c\u201d\u2022\u2013\u2014](?=[A-Za-z]|$)")
_SIGN_WORDS = re.compile("(?:\u0e2f\u0e1e\u0e13\u0e2f|\u0e2f\u0e25\u0e2f|\u0e46|\u0e3f)\\s*\\d*")          # Thai that is written with signs only
_NAME_LETTERS = re.compile("[\u00a7\u00a9-\u00ab\u00ae\u00b0-\u00b3\u00b5\u00b7\u00b9-\u00be\u00c0-\u024f\u0370-\u052f\u0e01-\u0e5b\u1e00-\u1eff\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7a3]")
_SAME = bytes.maketrans(b"\x80\x85\x91\x92\x93\x94\x95\x96\x97\xa0", b"  ''\"\" -- ")     # the same signs in the Thai and the Western page
WIDE_PAGES = ("cp932", "gbk", "cp949", "cp950", "gb18030", "gb2312", "big5", "big5hkscs", "euc_kr", "euc_jp", "shift_jis")
UTF8_NAMES = ("UTF8", "65001", "CP65001")
# the language byte of a .dbf that names a code page (0x57, "the one of this computer", says nothing)
DBF_PAGES = {byte: page for page, group in {
    "1252": (0x03, 0x58, 0x59), "874": (0x50, 0x7c), "437": (0x01, 0x0b, 0x0d, 0x0f, 0x11, 0x15, 0x18, 0x19, 0x1b), "850": (
        0x02, 0x0a, 0x0e, 0x10, 0x12, 0x14, 0x16, 0x1a, 0x1d, 0x25, 0x37), "865": (0x08, 0x17, 0x66), "863": (0x1c,), "852": (
        0x1f, 0x22, 0x23, 0x40, 0x64, 0x87), "860": (0x24,), "866": (0x26, 0x65), "861": (0x67,), "737": (0x6a, 0x86), "857": (
        0x6b, 0x88), "932": (0x13, 0x7b), "936": (0x4d, 0x7a), "949": (0x4e, 0x79), "950": (0x4f, 0x78), "1250": (0xc8,), "1251": (
        0xc9,), "1254": (0xca,), "1253": (0xcb,), "1257": (0xcc,), "1255": (0x7d,), "1256": (0x7e,)}.items() for byte in group}


class Page(str):
    """A code page by its Python name. shown = the text of the values it cannot read to the end: {bytes: text}. For names that
    were saved wrong (thai_text): count = how many were repaired, thai = True when they are Thai."""
    shown, count, thai = {}, 0, True


def _page_named(said):
    """The code page that a .cpg text means, in any spelling ('ANSI 874', 'windows-874', 'TIS-620', 'UTF8' ...), or None."""
    s = re.sub(r"[^A-Z0-9]", "", said.upper())
    if "UTF8" in s or "65001" in s:
        return "UTF-8"
    iso = re.search(r"8859(\d+)$|2859(\d)$", s)
    if "TIS620" in s or iso and iso[1] == "11":
        return "cp874"
    if "LATIN1" == s[-6:] or iso and "1" in iso.groups():
        return "cp1252"
    number = re.search(r"\d+", s)
    for name in ([f"iso8859-{iso[1] or iso[2]}"] if iso else [f"cp{number[0]}"] if number else []) + [said.strip()]:
        try:
            page = codecs.lookup(name)
            if len(bytes(range(65, 91)).decode(page.name)) == 26 and page.name not in ("ascii", "mbcs", "oem", "utf-7"):
                return "cp874" if page.name in ("iso8859-11", "tis-620") else page.name
        except (LookupError, ValueError, TypeError):
            pass
    return None


def _said_page(path):
    """What a .dbf says about its letters: (the text of its .cpg file or the page of its language byte, the code page or None)."""
    cpg = side_file(path, ".cpg")
    said = cpg.read_text(errors="replace").replace("\0", "").replace("\ufeff", "").strip() if cpg else ""
    said = said or DBF_PAGES.get(int(np.fromfile(side_file(path, ".dbf"), dtype=np.uint8, count=30)[29]), "")
    return said, _page_named(said) if said else None


def _wide_page(path):
    """True when the .cpg file of a shapefile names a page of two or more bytes a sign (UTF-16 ...): no .dbf can be written in it."""
    cpg = side_file(Path(path), ".cpg") if Path(path).suffix.lower() == ".shp" else None
    return bool(cpg) and bool(re.search(r"UTF(7|16|32)|UCS|UNICODE$|^(CP)?1200[01]?$", re.sub(r"[^A-Z0-9]", "", _said_page(Path(path))[0].upper())))


def _page(path):
    """The code page the texts of a layer are read with when it is not the one its file names (_settle_names), or None."""
    return _ENC.get(_layer_key(path)) or (Page("cp1252") if _wide_page(path) else None)


def _utf8(t, full=False):
    """(text, True when it ends inside a letter) of bytes in UTF-8, or None when they are no UTF-8. A long
    name can be cut inside its last letter; a broken end alone proves nothing: a whole letter beyond ASCII stands before it, the
    value fills its field (full), or the end makes no Western name."""
    d = codecs.getincrementaldecoder("utf-8")()
    try:
        s = d.decode(t)
    except UnicodeDecodeError:
        return None
    tail = d.getstate()[0]
    return None if tail and (s.isascii() and not full and _western_end(t, tail) or tail[0] >= 0xf0 and not (full and len(tail) > 1)) \
        else (s, bool(tail))


def _western_end(t, tail):
    """True when the broken end of a value can be the last letter of a Western name ('Caf\u00e9', 'IRM\u00c3', 'Zone \u00c9'; not
    'Fazenda S\u00c3'). A name in UTF-8 that is cut there ends in the first byte of an accented letter (c2 to c5) or of a Thai one (e0)."""
    if tail[0] not in b"\xc2\xc3\xc4\xc5\xe0":
        return True
    end, before = tail.decode("cp1252", "replace"), t[:len(t) - len(tail)].decode("ascii", "replace")
    return len(tail) == 1 and before[-1:].isalpha() and end.isalpha() and (end.islower() or before == before.upper())


def _all_utf8(texts, full=(), told=None):
    """True when every text can be UTF-8 (_utf8) and one of them at least holds a whole letter beyond ASCII. Without one only a
    single cut value is believed, or several that are cut inside a Thai letter, in a file that says UTF-8, when they make no Western name."""
    found = [_utf8(t, t in full) for t in texts]
    return None not in found and bool(any(not s.isascii() for s, _ in found) or told == "UTF-8" and texts and all(map(_utf8, texts)) and (
        len(found) == 1 or all(b"\xe0" in t for t in texts)))


def _thai_value(t, full=False, glued=True):
    """How one value reads in the Thai page: 2 = proper Thai and no Western name, 1 = Thai letters that can as well be a few
    Western letters or a sign, 0 = no Thai. Only its part beyond ASCII counts: a Latin word may touch it (glued = False: it may not).
    full = it fills its field: a vowel at the end can have lost the letter it stands before."""
    try:
        s = t.decode("cp874")
    except UnicodeDecodeError:
        return 0
    if full:
        s = s.rstrip("\u0e40\u0e41\u0e42\u0e43\u0e44")
    if not glued and _TWO_ALPHABETS.search(s):
        return 0
    if _SIGN_WORDS.fullmatch(s):
        return 1 + (s == "\u0e2f\u0e25\u0e2f")
    sure = bool(_SHORT_THAI.search(s))
    for w, west, was, then in _thai_runs(s):
        if not THAI_SPELLING.match(w):
            return 0
        one = len(w) == 1 and (west.isalpha() or west in "\u00a7\u00a9\u00ae\u00b1\u00ab\u00bb\u00b7\u00a3\u00b0\u00bd\u00bc\u00be"
                               or west in "\u00b2\u00b3\u00b9" and was.isalnum())
        two = len(w) == 2 and all("\u0e01" <= c <= "\u0e2e" for c in w) and (west.isalpha() and west.isupper() or west[0] == "\u00c2")
        beside = west.isalpha() and len(w) < 3 and (then.isalpha() or was.isalpha()) or len(w) < 3 and then.isalpha() and then.islower() \
            or len(w) == 1 and then.isalpha() and was.isalpha()
        sure |= "\u0e50" <= w[0] <= "\u0e59" and not (was.isalpha() or then.isalpha()) or not (one or two or beside)
    return 2 if sure else 1


def _thai_runs(s):
    """The Thai parts of a text: (part, the same bytes in the Western page, the ASCII sign before it, the one after it)."""
    return [(m[0], m[0].encode("cp874", "replace").decode("cp1252", "replace"), s[m.start() - 1:m.start()], s[m.end():m.end() + 1])
            for m in re.finditer("[\u0e01-\u0e5b]+", s)]


def _in_a_word(t):
    """True when the Thai letters of a value stand as one or two accented letters inside a Latin word ('Pe\u0e51a', 'Le\u0e53n')."""
    return any(len(w) < 3 and then.isalpha() and then.islower() for w, _, _, then in _thai_runs(t.decode("cp874", "replace")))


def _signs(texts, page="cp1252"):
    """True when at least half of the values are surely Thai and hold, read in a Western page, a sign that is no letter."""
    def sign(t):
        return _thai_value(t) == 2 and any(not w.encode("cp874").decode(page, "replace").isalpha() for w, *_ in _thai_runs(t.decode("cp874")))
    return bool(texts) and 2 * sum(map(sign, texts)) >= len(texts)


def _is_thai(texts, full=(), glued=True):
    """True when every value is proper Thai in the Thai page and most of them read as no Western name (or half of them hold a sign
    that no name has, _signs)."""
    texts = _beyond_ascii(texts)
    v = [_thai_value(t, t in full, glued) for t in texts]
    v = [0 if k == 1 and _in_a_word(t) else k for t, k in zip(texts, v)]
    return 0 not in v and (v.count(2) > v.count(1) or glued and _signs(texts))


def _beyond_ascii(texts):
    """The values that say something about the code page (dashes and quotes are the same in the Thai and the Western one)."""
    return [t for t in texts if not t.translate(_SAME).isascii()]


def code_page(texts, full=()):
    """The code page of texts (bytes) that nothing says anything about, or None when it is not certain: UTF-8 when all of them are
    valid UTF-8, Thai (cp874) when all are proper Thai. full = the texts that fill their field (dbf_texts)."""
    texts = _beyond_ascii(texts)
    if not texts:
        return None
    utf8 = _all_utf8(texts, full)
    thai = _is_thai(texts, full, not utf8)                    # (Western names in UTF-8 are Thai letters beside Latin ones)
    if not utf8 or not thai:
        return "cp874" if thai else "UTF-8" if utf8 else None
    found = "".join(_NAME_LETTERS.findall("".join(_utf8(t, t in full)[0] for t in texts)))           # both fit: short words are both by chance
    return "UTF-8" if THAI_LETTER.search(found) else None if found else "cp874"


def page_open(texts):
    """True when more than half of texts (bytes that stand in a table as Western letters) are certainly letters of another
    code page: a WARNING asks to look at them."""
    texts = _beyond_ascii(texts)
    return 2 * max(sum(_thai_value(t) == 2 for t in texts), sum(_utf8_name(t) > 0 for t in texts), 0) > len(texts)


WESTERN_PAGES = ("cp1252", "cp1250", "cp1254", "cp1257", "cp437", "cp850", "cp852", "cp857", "cp860", "cp861", "cp863", "cp865",
                 "iso8859-1", "iso8859-2", "iso8859-3", "iso8859-4", "iso8859-9", "iso8859-10", "iso8859-13", "iso8859-14", "iso8859-15", "iso8859-16")
OLD_PAGES = ("cp437", "cp850", "cp852", "cp857", "cp858", "cp860", "cp861", "cp863", "cp865")          # of the time before 1252
MOST_THAI = 0.9                 # nothing declared: this share of the names must be proper Thai


def _latin(t):
    """True when a value holds an ASCII letter, as every Western name does."""
    return bool(re.search(b"[A-Za-z]", t))


def _no_western_names(texts, page):
    """True when at least half of the values are no Western names in this page: not one ASCII letter, but two letters or three
    signs beyond ASCII (one accented letter alone can be the name of a zone)."""
    def none(t):
        s = [c for c in t.decode(page, "replace") if ord(c) > 127]
        return not _latin(t) and (sum(c.isalpha() for c in s) > 1 or len(s) > 2)
    texts = _beyond_ascii(texts)
    return 2 * sum(map(none, texts)) >= len(texts)


def _is_western(texts):
    """True when every value is Western text: ASCII letters in each, and nothing that points to another page."""
    return all(_latin(t) and not re.search(b"[\x81\x8d\x8f\x90\x9d]", t) for t in texts) and not _odd_values(texts, "cp1252")


def _no_name(t):
    """True when a value cannot be a Western name: a small letter before an accented capital, or Thai that is written with signs."""
    return bool(re.search("[a-z][\u00c0-\u00de]", t.decode("cp1252", "replace")) or _SIGN_WORDS.fullmatch(t.decode("cp874", "replace")))


def _mixed(t):
    """True when a value read in the Thai page mixes the two alphabets as only a Western name does that was read wrong: one or two
    accented letters, or one sign inside a word. A Latin word beside a Thai one is no sign of it."""
    s = t.decode("cp874", "replace")
    return any((was + then).strip() and west.isalpha() and len(w) < 3 and (was.isalpha() or then.isalpha()) or len(w) == 1 and was.isalpha()
               and then.isalpha() or len(w) == 1 and re.match(f"[{_ON_TOP}]", w) for w, west, was, then in _thai_runs(s)) or bool(re.search(
                   "[\u0e01-\u0e5b][\u20ac\u2026\u2018\u2019\u201c\u201d\u2022\u2013\u2014][a-z]{2}", s))


def _utf8_name(t):
    """The number of different letters beyond ASCII when a value reads as a name in UTF-8 (two at least when one is Thai: three
    bytes that fit are no chance), else 0."""
    s = _utf8(t)
    return len(set(_NAME_LETTERS.findall(s[0]))) + bool(THAI_LETTER.search(s[0])) if s else 0


def _odd_values(texts, page):
    """The values that a code page can read, but hardly rightly (only for a WARNING)."""
    if page == "UTF-8":
        none = bool(texts) and not any(map(_latin, texts)) and _is_thai(texts, glued=False) and not any(
            THAI_LETTER.search(s[0]) for s in map(_utf8, texts) if s)                # (Thai words that are valid UTF-8 by chance)
        return texts if none or code_page(texts) == "cp874" else []
    if page == "cp874":
        thai = _is_thai(texts) and _signs(texts)
        return [t for t in texts if not thai and _mixed(t) or _utf8_name(t) > (0 if any(0x80 <= c < 0xa0 for c in t) else 1)]
    if page in WIDE_PAGES:                                                       # (two bytes a letter: one can be UTF-8 by chance)
        return texts if len(texts) > 1 and all(_utf8_name(t) and _latin(t) for t in texts) else []
    if page != "cp1252":
        if _is_thai(texts) and 2 * sum(any(len(w) > 1 and not (w.encode("cp874").decode(page, "replace") + west * (page in OLD_PAGES)).isalpha() for w, west, *_ in _thai_runs(
                t.decode("cp874"))) for t in texts) >= len(texts):              # (signs between the letters of a word)
            return texts
        two = [t for t in texts if re.search("[A-Za-z][\u0370-\u06ff]|[\u0370-\u06ff][A-Za-z]", t.decode(page, "replace"))]
        if 2 * len(two) > len(texts):                                           # (two alphabets inside a word of most names)
            return two
        old = page in OLD_PAGES                                                 # (their letters read as 1252 end in 'JosÚ', 'JosΘ')
        return [t for t in texts if _utf8_name(t) > 1 or page.startswith("iso8859") and re.search(b"[\x80-\x9f]", t) or old and _is_western([t])
                and re.search("[a-z][\u00c0-\u00de\u0370-\u03ff\u2500-\u259f]", t.decode(page, "replace"))]
    if _is_thai(texts) or texts and all(map(_thai_value, texts)) and any(map(_no_name, texts)):
        return texts
    return [t for t in texts if _utf8_name(t) or re.search("[\u00c0-\u00ff]{4}", t.decode("cp1252", "replace"))      # (four in a row: no name)
            or _thai_value(t) == 2 and re.search(b"[\xa1-\xfb]{3}", t) and re.search(b"[\xa1-\xbf]", t)
            or _thai_value(t) and re.search(b"[\xa1-\xfb]", t) and not any(c.isalnum() for c in t.decode("cp1252", "replace"))]   # (only signs)


def _shown(texts, page, mark=False, full=()):
    """(Page with the text of every value it cannot read to the end, those values, the values cut inside their last letter).
    mark = a cut letter leaves a replacement sign. Two different values never get the same text: units of the same name would
    become one."""
    out, bad, cut, seen = Page(page), [], [], {}
    for t in sorted(texts):
        u = _utf8(t, t in full) if page == "UTF-8" else None
        u = u if u and u[0].strip() else None                                   # (nothing left of the name: no empty name)
        try:
            s = t.decode(page)
        except UnicodeDecodeError:
            (cut if u else bad).append(t)
            s = (u[0] + "\ufffd" if mark else u[0].rstrip()) if u else t.decode(page, "replace")
        seen.setdefault(s, []).append(t)
    out.shown = {t: s if len(same) == 1 else f"{s} ({bytes(c for c in t if c > 127).hex().upper()[-8:]})"
                 for s, same in seen.items() for t in same if t in bad or t in cut}
    return out, bad, cut


def _page_of(texts, told, full=()):
    """(the code page to read the names with, those that it does not fit) from the page that the file names (told, None = none).
    The named page is kept unless it is impossible for these names; what is not certain is left to a WARNING (_settle_names)."""
    utf8, thai = _all_utf8(texts, full, told), _is_thai(texts, full)
    if told in WESTERN_PAGES:                   # impossible: all valid UTF-8, or Thai that gives no Western names
        return ("UTF-8" if utf8 and code_page(texts, full) == "UTF-8" else "cp874" if thai and (
            _no_western_names(texts, told) or _signs(_beyond_ascii(texts), told)) else told), []
    if told == "UTF-8":
        return (told if utf8 else "cp874" if thai else "cp1252" if _is_western(texts) else told), []
    if told:                                    # impossible: most of them cannot be read, and another page reads all
        most = 2 * len(_shown(texts, told)[1]) > len(texts)
        return ("UTF-8" if most and utf8 else "cp874" if most and thai and told != "cp874" else told), []
    page = code_page(texts, full)
    if page or utf8:
        return page, []
    v = {t: _thai_value(t, t in full) for t in _beyond_ascii(texts)}
    v = {t: 0 if k == 1 and _in_a_word(t) else k for t, k in v.items()}
    n = [list(v.values()).count(k) for k in range(3)]
    if v and n[1] + n[2] >= MOST_THAI * len(v) and n[2] > n[1] and (
            _no_western_names(texts, "cp1252") or _signs(list(v)) and not any(map(_utf8_name, v))):
        return "cp874", [t for t in v if not v[t]]
    return None, []


def _settle_names(path, what, say):
    """The letters of the names in a .dbf: one code page for the file (_page_of), used value by value. FIXED when it is another one
    than the file names, or when the file names none and it is certain; what stays open is a WARNING."""
    full = set()
    texts = dbf_texts(path, full)
    said, told = _said_page(path)
    if not texts and not _wide_page(path):
        return
    page, few = _page_of(texts, told, full)
    name, where = f"the {what} {path.name}", ".cpg file" if side_file(path, ".cpg") else ".dbf file"
    unknown = f"the {where} of {name} says '{said[:40]}', which is no code page that is known here" if said and not told else ""
    if not texts:
        say.append(("warn", f"{unknown}. It is not used"))
    if page and page != told:
        thai = THAI_LETTER.search("".join(t.decode(page, "ignore") for t in texts))
        if unknown:
            say.append(("warn", f"{unknown}. Its names were looked at instead: check them in the result"))
        say.append(("fixed", f"the names in {name} were read with the wrong code page", f"read as Thai ({page})" if thai else f"read as {page} ({plural(len(texts), 'name')})"))
    mark = page == "UTF-8" and told not in (None, page)
    _ENC[_layer_key(path)], bad, cut = _shown(texts, page or "cp1252", mark, full)
    page = _ENC[_layer_key(path)]
    if cut:
        left = "shown as \ufffd" if mark else "left out"
        say.append(("note", f"{plural(len(cut), 'name')} in {name} {'is' if len(cut) == 1 else 'are'} cut inside the last letter by the "
                            f"width of the field; that letter is {left} (for example {page.shown[cut[0]]!r})"))
    check = "Check the names in the result"
    if few:
        t = max(sorted(few), key=len)
        say.append(("warn", f"{len(few):,} of {plural(len(texts), 'name')} in {name} {'is' if len(few) == 1 else 'are'} not proper Thai: what "
                            f"cannot be read is shown as \ufffd (for example {page.shown.get(t) or t.decode(page, 'replace')!r}). {check}"))
        return
    if told and bad and page == told:
        t, more = max(bad, key=len), len([t for t in _odd_values(texts, page) if t not in bad])
        say.append(("warn", f"{len(bad):,} of {plural(len(texts), 'name')} in {name} cannot be read with the code page of its {where} "
                            f"({page}): the letters that cannot be read are shown as \ufffd (for example {page.shown[t]!r})"
                            + (f", and {more:,} more do not fit this code page: it may be the wrong one" if more else "") + f". {check}"))
        return
    odd = [] if page != told and told else _odd_values([t for t in texts if t not in cut], page) if told else [] if page != "cp1252" else \
        [] if _is_western(texts) and not unknown and not all(map(_thai_value, _beyond_ascii(texts))) else _beyond_ascii(texts)
    # (accents inside Western words need no line, unless every name is proper Thai as well)
    if odd:
        t = max(sorted(odd), key=lambda t: sum(c > 127 for c in t))
        text = unknown or f"the names in {name} may be read with the wrong letters: " + (
            f"the code page of its {where} ({page}) does not fit them well" if told else "the file does not say its code page (.cpg missing)")
        say.append(("warn", f"{text} (for example {page.shown.get(t) or t.decode(page, 'replace')!r}). {check}; if they are wrong, "
                            f"save the layer again in UTF-8"))


def _written_back(v, page):
    """The bytes of a text that was read with `page`, or None when it holds a sign that the page has not. (Bytes without a sign in
    the page stand in such texts as they were.)"""
    out = bytearray()
    for ch in v:
        try:
            out += ch.encode(page)
        except UnicodeEncodeError:
            if ord(ch) > 0xFF:
                return None
            out.append(ord(ch))
    return bytes(out)


def _saved_wrong(odd):
    """Names (texts with signs beyond ASCII) that are UTF-8 read as Windows-1252 / Latin-1 or as the Thai page before they were
    saved: ({text: text read right}, []) when that is certain for all of them, else ({}, the names that look so). Names with a sign
    that the page has not are left out only when three others or more all pass."""
    doubt = []
    for page in ("cp1252", "cp874"):
        raw = {v: _written_back(v, page) for v in odd}
        test = [v for v in odd if raw[v] is not None]
        good = {v: _utf8(raw[v]) for v in test}
        good = {v: s[0].rstrip() if s[1] else s[0] for v, s in good.items() if s}
        if page == "cp874":                       # right Thai words can be UTF-8 by chance: the text itself must be no name
            good = {v: s for v, s in good.items() if re.search("[\x80-\x9f]", v) or _TWO_ALPHABETS.search(v)
                    or all(THAI_LETTER.match(c) for c in s if ord(c) > 127)}
        sure = [v for v, s in good.items() if _NAME_LETTERS.search(s)]
        if sure and len(good) == len(test) and (len(test) == len(odd) or len(test) >= 3):
            return good, []
        doubt = doubt or sure or [v for v, s in good.items() if page == "cp1252" and sum(ord(c) > 127 for c in s) > 1]   # (other letters)
    return {}, doubt


def _odd_texts(col):
    a = np.asarray(col)
    return a, sorted({v for v in a.tolist() if isinstance(v, str) and not v.isascii()}) if a.dtype.kind in "OU" else []


def thai_text(col):
    """A text column whose letters were saved after they had been read with the wrong code page: (the column read right, its real
    code page as a Page with count and thai), or (col, None) when nothing is wrong or it is not clear. Either all names are UTF-8
    that was read as something else (_saved_wrong), or all are Thai that stands there as Western signs (code_page)."""
    a, odd = _odd_texts(col)
    new, enc = _saved_wrong(odd)[0], "UTF-8"
    raw = {v: _written_back(v, "cp1252") for v in odd}
    if not new and odd and None not in raw.values() and code_page(list(raw.values())) == "cp874":
        new, enc = {v: t.decode("cp874", "replace") for v, t in raw.items()}, "cp874"
        if not all(THAI_LETTER.match(ch) for v in new.values() for ch in v if ord(ch) > 127):
            return col, None
    if not new:
        return col, None
    for _ in range(3):                                    # names that were saved wrong twice
        more, left = _saved_wrong(sorted({v for v in new.values() if not v.isascii()}))
        if not more:
            if left:
                warn(f"{plural(len(left), 'name')} still {'looks' if len(left) == 1 else 'look'} wrong after the repair of the letters (for example "
                     f"{left[0]!r}). Check the names in the result", once=True)
            break
        new = {v: more.get(s, s) for v, s in new.items()}
    enc = Page(enc)
    enc.count, enc.thai = len(new), any(THAI_LETTER.search(v) for v in new.values())
    return np.array([new.get(v, v) if isinstance(v, str) else v for v in a.tolist()], dtype=object), enc


def unsure_letters(col):
    """The names of a text column that were perhaps saved with the wrong letters, when nothing proves it for all of them: some are
    UTF-8 read wrong, most are Thai read as Western signs (page_open), or all can be and one is no more than signs."""
    odd = _odd_texts(col)[1]
    doubt = _saved_wrong(odd)[1]
    raw = [_written_back(v, "cp1252") for v in odd]
    if doubt or not odd or None in raw:                      # (beside right Thai names: a Thai word in Western signs)
        return doubt or [v for v, t in zip(odd, raw) if t is not None and _thai_value(t) == 2 and not _latin(t)
                         and any(map(THAI_LETTER.search, odd))]
    signs = [v for v in odd if not any(c.isalnum() for c in v)]
    return odd if page_open(raw) or all(map(_thai_value, raw)) and (signs or any(map(_no_name, raw))) else []


def letters_settled(path):
    """True for a shapefile whose letters are a matter of its code page: pc settles that for every input (a right .cpg is
    final), and it is not judged a second time here. A shapefile in UTF-8 and the other formats can only hold letters
    that were wrong when they were saved."""
    if Path(path).suffix.lower() != ".shp":
        return False
    enc, cpg = _enc_kw(path).get("encoding"), side_file(Path(path), ".cpg")
    if enc is None and cpg:
        enc = cpg.read_text(errors="replace")
    return re.sub(r"[-_ \0\s]", "", enc or "").upper() not in UTF8_NAMES


def watch(path, kind="l1"):
    """Remember an input as it is now (the file the user gave and the copy that is read); end_run compares."""
    for q in {str(original(path)), str(path)}:
        if q not in _WATCH:
            _WATCH[q] = _main_state(q)


def _main_state(path):
    p = Path(path)
    files = [p] + ([side_file(p, e) for e in (".dbf", ".prj")] if p.suffix.lower() == ".shp" else [])
    out = []
    for q in files:
        try:
            if q is not None:
                st = os.stat(q)
                out.append((q.suffix.lower(), st.st_size, st.st_mtime_ns, _content_sample(q)))
        except OSError:
            out.append((q.suffix.lower(), "gone"))
    return out


def changed_inputs():
    """One line for every input that is not the file any more that was read at the start."""
    names = {Path(q).name for q, old in _WATCH.items() if _main_state(q) != old}
    return [f"the input {n} was changed while the tool was running. Run it again" for n in sorted(names)]


def is_geojson(path):
    return Path(path).suffix.lower() in (".geojson", ".json")


def driver_of(path):
    s = Path(path).suffix.lower()
    return "GPKG" if s == ".gpkg" else "GeoJSON" if s in (".geojson", ".json") else "ESRI Shapefile"


def _layer_key(path):
    try:
        return str(Path(path).resolve())
    except (OSError, ValueError):
        return str(path)


def layer_kw(path):
    """{'layer': name} when a layer was chosen for this file (a GeoPackage with several layers), else {}."""
    name = _LAYERS.get(_layer_key(path))
    return {"layer": name} if name else {}


def list_layers(path):
    """[(name, geometry type, features)] of a vector file; UserError when it cannot be read."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            ls = pyogrio.list_layers(str(path))
            return [(str(n), str(t), int(pyogrio.read_info(str(path), layer=str(n)).get("features", 0)))
                    for n, t in ls]
    except Exception as e:
        raise UserError(f"cannot read {Path(path).name} as a vector layer ({str(e).splitlines()[0][:200]}). "
                        f"{FORMAT_HINT}")


def polygon_layers(layers):
    """Layers that can hold polygons (type Polygon / MultiPolygon, or unknown / mixed types)."""
    return [x for x in layers if "polygon" in x[1].lower() or x[1].lower() in ("none", "unknown", "geometry",
                                                                               "geometrycollection")]


_LAYER_ROLE = {}         # file -> (input it was chosen for, layer): two inputs cannot be two layers of one file


def _one_role(path, what, layer):
    """Refuse a second input that is another layer of a file already in use (the chosen layer is remembered
    per file, so both inputs would be read from the same layer)."""
    key = _layer_key(path)
    was = _LAYER_ROLE.get(key)
    if was and was[0] != what and was[1] != layer:
        raise UserError(
            f"{Path(path).name} is given twice: layer '{was[1]}' as the {was[0]} and layer '{layer}' as the {what}. "
            f"This tool needs its inputs as separate files: save one of the two layers as its own file "
            f"(in QGIS: right-click the layer > Export > Save Features As) and give that file.")
    _LAYER_ROLE[key] = (what, layer)


def check_degrees(what, name, crs, bounds, declared=True):
    """Stop when a layer said (or taken) to be in degrees holds coordinates that cannot be degrees."""
    if crs is None or bounds is None or not pyproj.CRS(crs).is_geographic:
        return
    x0, y0, x1, y1 = (float(v) for v in bounds)
    if min(x0, x1) < -360 or max(x0, x1) > 360 or min(y0, y1) < -90.001 or max(y0, y1) > 90.001:
        why = "says it is in degrees" if declared else "has no coordinate system and was taken to be in degrees"
        if _is_degrees((min(y0, y1), min(x0, x1), max(y0, y1), max(x0, x1))):
            raise UserError(f"the {what} {name} has latitude and longitude exchanged (x from {x0:,.3f} to {x1:,.3f}, y from {y0:,.3f} to "
                            f"{y1:,.3f}: no latitude is beyond 90). Save the layer again with the longitude as x.")
        raise UserError(
            f"the {what} {name} {why}, but its coordinates are not degrees (x from {x0:,.0f} to {x1:,.0f}, "
            f"y from {y0:,.0f} to {y1:,.0f}): they look like metres. Its coordinate system is missing or wrong. "
            f"Save the layer again with its real coordinate system (in QGIS: Export > Save Features As, CRS = the "
            f"projected one it was made in).")


def lonlat_box(crs, bounds):
    """A bounding box as (west, south, east, north) in degrees; None when it cannot be transformed."""
    try:
        tr = pyproj.Transformer.from_crs(pyproj.CRS(crs), pyproj.CRS(4326), always_xy=True)
        box = tr.transform_bounds(*[float(v) for v in bounds], densify_pts=21)
        return box if all(math.isfinite(v) for v in box) else None
    except Exception:
        return None


def check_same_place(what_a, name_a, crs_a, bounds_a, what_b, name_b, crs_b, bounds_b):
    """Stop when two inputs do not even share their bounding boxes: nothing could come out, and the usual
    reason is another area or a wrong coordinate system."""
    a, b = lonlat_box(crs_a, bounds_a), lonlat_box(crs_b, bounds_b)
    if a is None or b is None:
        return
    if a[2] < a[0] or b[2] < b[0]:                      # a box that crosses the 180 degree meridian: not judged
        return
    if a[0] > b[2] or b[0] > a[2] or a[1] > b[3] or b[1] > a[3]:
        def where(q):
            return f"longitude {q[0]:.3f} to {q[2]:.3f}, latitude {q[1]:.3f} to {q[3]:.3f}"
        raise UserError(
            f"the {what_a} and the {what_b} do not cover the same place. {name_a}: {where(a)}. {name_b}: "
            f"{where(b)}. " + (_ZONES[0] if _ZONES else "One of them belongs to another area, or its coordinate system is "
                               "missing or wrong."))


def choose_layer(path, layer=None, what="L1", flag="--l1-layer"):
    """Pick the layer of an input file and remember it for every later read. One layer: that one.
    Several: the given name; else the only polygon layer; else UserError listing the layers."""
    layers = list_layers(path)
    key = _layer_key(path)
    names = [n for n, _, _ in layers]
    if not layers:
        raise UserError(f"the {what} file {Path(path).name} has no layers. {FORMAT_HINT}")
    if layer:
        if layer not in names:
            raise UserError(f"the {what} file {Path(path).name} has no layer '{layer}'; its layers: "
                            + ", ".join(names))
        _one_role(path, what, layer)
        if len(names) > 1:
            _LAYERS[key] = layer
        else:
            _LAYERS.pop(key, None)
        return layer
    if len(layers) == 1:
        _LAYERS.pop(key, None)
        _one_role(path, what, names[0])
        return names[0]
    polys = polygon_layers(layers)
    if len(polys) > 1:                       # layers without any feature do not count
        polys = [x for x in polys if x[2] > 0]
    if len(polys) == 1:
        _one_role(path, what, polys[0][0])
        _LAYERS[key] = polys[0][0]
        fixed(f"the {what} file {Path(path).name} has {len(layers)} layers", f"its only layer with polygons, "
              f"'{polys[0][0]}', is used")
        return polys[0][0]
    raise UserError(f"the {what} file {Path(path).name} has {len(layers)} layers: "
                    + ", ".join(f"{n} ({t}, {c:,} features)" for n, t, c in layers)
                    + f". Choose one with {flag} NAME")


def ask_own_layer(path, what):
    """ask_layer for a tool that can read two layers of one file: (path, layer name); the path is a link to the file
    when another input already uses another layer of it (own_layers)."""
    name, key = ask_layer(path, what, own=True), _layer_key(path)
    was = _LAYER_ROLE.get(key)
    if was and was[0] != what and was[1] != name:
        path = _layer_copy(Path(path), what, name, was[0])
    _LAYER_ROLE[_layer_key(path)] = (what, name)
    if name and len(list_layers(path)) > 1:
        _LAYERS[_layer_key(path)] = name
    return path, name


def ask_layer(path, what="L1", own=False):
    """Question mode: a file with several layers lists them and asks which one (default: the first
    polygon layer). Returns the layer name. own = the caller handles two layers of one file."""
    layers = list_layers(path)
    key = _layer_key(path)
    if len(layers) <= 1:
        _LAYERS.pop(key, None)
        return layers[0][0] if layers else None
    polys = polygon_layers(layers)
    if len(polys) == 1:
        print(f"   {Path(path).name} has {len(layers)} layers; its only polygon layer '{polys[0][0]}' is used.")
        _LAYERS[key] = polys[0][0]
        return polys[0][0]
    print(f"   {Path(path).name} has {len(layers)} layers:")
    for i, (n, t, c) in enumerate(layers, 1):
        print(f"   {i}) {n}  ({t}, {c:,} features)")
    first = layers.index(polys[0]) + 1 if polys else 1

    def check(a):
        a = a.strip()
        if a.isdigit() and 1 <= int(a) <= len(layers):
            return layers[int(a) - 1][0], None
        if a in [n for n, _, _ in layers]:
            return a, None
        return None, f"Type a number from 1 to {len(layers)} or a layer name."
    name = ask_text(f"   Which layer is the {what}", str(first), check)
    if not own:
        _one_role(path, what, name)
        _LAYERS[key] = name
    return name


def _enc_kw(path):
    """{'encoding': the code page the names of a layer are read with} once _settle_names looked at it, else {}."""
    return {"encoding": _ENC[_layer_key(path)]} if _layer_key(path) in _ENC else {}


def fixes_of(path):
    """What the doctor fixed in how a file is read, as text: part of the key of anything kept in memory from it."""
    key = _layer_key(path)
    return repr((_CRS_FIX.get(key), key in _SWAP, _ENC.get(key)))


def _other_layer(path, layer):
    """True when `layer` is not the layer of the file that the doctor looked at: nothing it found holds for this one."""
    if layer is None or layer_kw(path).get("layer") == layer:
        return False
    names = [n for n, _, _ in list_layers(path)]
    return len(names) > 1 and layer != (layer_kw(path).get("layer") or names[0])


def _decoded(v, page):
    """A text that was read byte by byte (ISO-8859-1), in its code page."""
    if not isinstance(v, str) or v.isascii():
        return v
    t = v.encode("latin-1")
    return page.shown[t] if t in page.shown else t.decode(page, "replace")


def _raw_read(path, which, kw):
    """pyogrio.raw.read; with a code page from _settle_names the bytes are read as they are and decoded here, so that no spelling
    of a .cpg file and no broken letter can change or stop anything."""
    page = _page(path)
    if page is None:
        try:
            return pyogrio.raw.read(str(path), **which, **kw)
        except UnicodeDecodeError:                                               # (a layer whose names are not used)
            if Path(path).suffix.lower() != ".shp":
                raise
            page = Page("UTF-8")
    if kw.get("columns"):
        raw = {_decoded(str(n), page): str(n) for n in pyogrio.read_info(str(path), **which, encoding=RAW)["fields"]}
        kw = dict(kw, columns=[raw.get(str(n), n) for n in kw["columns"]])
    meta, fids, wkb, data = pyogrio.raw.read(str(path), **which, encoding=RAW, **kw)
    out = []
    for col in data:
        if col.dtype == object:
            text = {v: _decoded(v, page) for v in set(col.tolist())}
            col = np.array([text[v] for v in col.tolist()] + [None], dtype=object)[:-1]
        out.append(col)
    return dict(meta, fields=np.array([_decoded(str(n), page) for n in meta["fields"]], dtype=object)), fids, wkb, out


RAW = "ISO-8859-1"                      # gives every byte of a .dbf as one letter


def vector_info(path, layer=None):
    """pyogrio.read_info of the chosen layer (no 'several layers' warning), with what the doctor (settle_crs) fixed.
    layer = another layer of the file by its name."""
    key = _layer_key(path)
    kw = {"layer": layer} if layer else layer_kw(path)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        if _other_layer(path, layer):
            return pyogrio.read_info(str(path), **kw)
        page = _page(path)
        info = pyogrio.read_info(str(path), **kw, **({"encoding": RAW} if page else {}))
        if page:
            info = dict(info, fields=np.array([_decoded(str(n), page) for n in info["fields"]], dtype=object))
    if key in _SWAP or key in _STRAY:
        b = np.asarray(vector_bounds(path)[1], dtype=float)
        b = b[:, np.isfinite(b).all(axis=0)]
        if b.size:
            info = dict(info, total_bounds=(b[0].min(), b[1].min(), b[2].max(), b[3].max()))
    return dict(info, crs=fixed_crs(path)) if fixed_crs(path) else info


def vector_crs(path):
    """CRS of an input layer; a GeoJSON file without a crs member is EPSG:4326 (RFC 7946)."""
    crs = vector_info(path).get("crs") if _layer_key(path) not in _CRS_FIX else fixed_crs(path)
    if not crs and is_geojson(path):
        return "EPSG:4326"
    return crs


_BOXES = {}                     # input file -> (its state, feature ids, boxes as they stand in the file)


def vector_bounds(path):
    """(feature ids, boxes as 4 rows) of a layer; NaN for a polygon that lies far from all others (far_rows)."""
    key = _layer_key(path)
    st = os.stat(path)
    now = (str(layer_kw(path)), st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino)
    if (_BOXES.get(key) or (None,))[0] != now:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            _BOXES[key] = (now, *pyogrio.read_bounds(str(path), **layer_kw(path)))
    fids, b = (np.array(x) for x in _BOXES[key][1:])                    # (copies: the caller may change them)
    if key in _SWAP:
        b = np.asarray(b)[[1, 0, 3, 2]]
    if key in _STRAY:
        b = np.array(b, dtype=float)
        b[:, _STRAY[key]] = np.nan
    return fids, b


def vector_read(path, layer=None, **kw):
    """pyogrio.raw.read of the chosen layer with everything the doctor (settle_crs) fixed: coordinate system, order of
    the coordinates, code page. layer = another layer of the file by its name."""
    key, which = _layer_key(path), {"layer": layer} if layer else layer_kw(path)
    if _other_layer(path, layer):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return pyogrio.raw.read(str(path), **which, **kw)
    if key in _SWAP and kw.get("bbox") is not None:
        kw = dict(kw, bbox=_swap_box(kw["bbox"]))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        meta, fids, wkb, data = _raw_read(path, which, kw)
    if key in _SWAP and wkb is not None and len(wkb):
        g = from_wkb_safe(wkb)[0]
        wkb = shapely.to_wkb(shapely.set_coordinates(g, shapely.get_coordinates(g)[:, ::-1]))
    return (dict(meta, crs=fixed_crs(path)) if fixed_crs(path) else meta), fids, wkb, data


# ---------------------------------------------------------------- geometry quality (inputs and outputs)
_GEOM_NAMES = {0: "points", 1: "lines", 2: "lines", 4: "points", 5: "lines"}


class Unread(int):
    """Number of rows GEOS could not read as they were; .lost = those that could not be fixed (they are missing now)."""
    lost = 0


def _close_rings(w):
    """The WKB of a geometry with every ring of its polygons closed (the first corner again at the end) and with at least
    four corners. Every shapely version gets the same shape this way. An error = the bytes cannot be read."""
    def one(at):
        end = {0: ">", 1: "<"}[w[at]]
        kind, = struct.unpack_from(end + "I", w, at + 1)
        head, at = at, at + 5 + 4 * bool(kind & 0x20000000)
        base = kind & 0x0fffffff
        size = 8 * (2 + (bool(kind & 0x80000000) + bool(kind & 0x40000000) or (0, 1, 1, 2)[base // 1000]))
        base %= 1000
        if base == 1:
            return w[head:at + size], at + size
        n, = struct.unpack_from(end + "I", w, at)
        out, at = [w[head:at + 4]], at + 4
        if base == 2:
            return w[head:at + n * size], at + n * size
        if base not in (3, 4, 5, 6, 7):
            raise ValueError(f"geometry type {base}")
        for _ in range(n):
            if base != 3:
                part, at = one(at)
                out.append(part)
                continue
            m, = struct.unpack_from(end + "I", w, at)
            at += 4
            ring = w[at:at + m * size]
            if len(ring) != m * size:
                raise ValueError("the bytes end inside a ring")
            at += m * size
            ends = [np.isfinite(np.frombuffer(ring, end + "f8", 2, k * size)).all() for k in range(m)] if m else []
            if m and True in ends and not (ends[0] and ends[-1]):        # it begins at a corner that is no number: at a good one instead
                k = ends.index(True)
                ring = ring[k * size:-size] + ring[:k * size] if ring[:size] == ring[-size:] else ring[k * size:] + ring[:k * size]
            if m and ring[:16] != ring[-size:][:16]:
                ring += ring[:size]
            while m and len(ring) < 4 * size:
                ring += ring[-size:]
            out += [struct.pack(end + "I", len(ring) // size), ring]
        return b"".join(out), at
    w = bytes(w)
    return one(0)[0]


def from_wkb_safe(wkb):
    """WKB -> geometries; in rows GEOS cannot read (unclosed rings, too few points) the rings are closed (_close_rings);
    what cannot be read even then becomes missing. Returns (geoms, number of such rows as Unread)."""
    if len(wkb) == 0:
        return np.array([], dtype=object), 0
    try:
        return shapely.from_wkb(wkb), 0
    except Exception:
        pass
    out = np.empty(len(wkb), dtype=object)
    bad = lost = 0
    for i, w in enumerate(wkb):
        try:
            out[i] = shapely.from_wkb(w) if w is not None else None
        except Exception:
            bad += 1
            try:
                out[i] = shapely.from_wkb(_close_rings(w))
                bad -= not np.isfinite(shapely.get_coordinates(out[i])).all()     # (a corner that is no number: said by _clean)
            except Exception:
                out[i], lost = None, lost + 1
    bad = Unread(bad)
    bad.lost = lost
    return out, bad


REPAIR_M2 = 1.0                 # a repaired shape whose area changed by more than this is named in a WARNING


def _mend(g):
    """One invalid shape repaired ring by ring: the shell and every hole are made valid on their own, then the holes
    are cut out of the shell, so a hole always stays a hole. (make_valid on the whole shape fills a hole whose edge
    runs along the shell and crosses it by a rounding amount.) Lines and points of a collection are kept."""
    solid, rest = [], []
    for p in shapely.get_parts(shapely.get_parts(g)):
        if shapely.get_type_id(p) != 3:
            rest.append(p)
        elif shapely.is_valid(p):
            solid.append(p)
        elif not shapely.is_empty(p):
            rings = [polys_only(np.array([shapely.make_valid(x)], dtype=object)) for x in
                     shapely.polygons(shapely.get_rings(p))]
            shell = shapely.union_all(rings[0])
            holes = [x for h in rings[1:] for x in h]
            solid.append(shapely.difference(shell, shapely.union_all(holes)) if holes else shell)
    whole = solid[0] if len(solid) == 1 else shapely.union_all(solid) if solid else shapely.Polygon()
    return shapely.geometrycollections([whole] + rest) if rest else whole


def repair(geoms, workers=1, report=None):
    """The one repair of all the tools: invalid shapes are repaired ring by ring (_mend), valid ones come back as
    the same objects. The area of every shape is measured before (as drawn: shell minus holes) and after; report
    (dict) gets the sum of the changes (`repair_m2`), the number of shapes that changed by more than REPAIR_M2
    (`repair_big`) and the worst three (`repair_worst`: change in m2, x, y). One geometry or an array."""
    one = not isinstance(geoms, np.ndarray)
    g = np.array([geoms], dtype=object) if one else geoms
    bad = np.flatnonzero(~shapely.is_missing(g) & ~shapely.is_valid(g))
    if len(bad) == 0:
        return geoms

    def mend(x):
        try:
            return _mend(x)
        except shapely.errors.GEOSException:
            return shapely.make_valid(x)             # (measured below like every other repair)
    old = g[bad]
    if workers > 1 and len(bad) > 16:
        with ThreadPoolExecutor(workers) as ex:
            new = list(ex.map(mend, old, chunksize=16))
    else:
        new = [mend(x) for x in old]
    g = g.copy()
    for i, x in zip(bad, new):
        if x is not None and x.geom_type == "GeometryCollection" and g[i].geom_type in ("Polygon", "MultiPolygon"):
            some = polys_only(np.array([x], dtype=object))             # (the repair of a polygon also leaves lines behind)
            x = some[0] if len(some) == 1 else shapely.multipolygons(some) if len(some) else x
        g[i] = x
    if report is not None:
        b = shapely.bounds(old)
        k = np.ones(len(bad))
        deg = (np.abs(b[:, [0, 2]]) <= 360).all(axis=1) & (np.abs(b[:, [1, 3]]) <= 90.001).all(axis=1)
        k[deg] = 111_320.0 ** 2 * np.cos(np.radians(np.clip(b[deg, 1], -89, 89)))          # square degrees -> m2
        d = (shapely.area(g[bad]) - shapely.area(old)) * k
        add_report(report, {"repair_m2": float(d.sum()), "repair_big": int((np.abs(d) > REPAIR_M2).sum()),
                            "repair_worst": [[float(d[i]), float(b[i, [0, 2]].mean()), float(b[i, [1, 3]].mean())]
                                             for i in np.argsort(-np.abs(d))[:3] if abs(d[i]) > REPAIR_M2]})
    return g[0] if one else g


def add_report(rep, more):
    """Add the counts of one repair report to another (the worst shapes: the three biggest of both)."""
    for k, v in more.items():
        if k == "repair_worst":
            v = sorted(rep.get(k, []) + v, key=lambda x: -abs(x[0]))[:3]
            if v:
                rep[k] = v
        elif k == "nonfinite_at":
            rep[k] = (rep.get(k, []) + v)[:5]
        elif v:
            rep[k] = rep.get(k, 0) + v


def clean_polygons(g, workers=1, report=None):
    """Polygon parts of any geometries, in row order: missing / empty rows, points and lines are left
    out, Z / M values dropped, invalid shapes repaired (repair), multi-part shapes and
    collections split into single polygons, zero-area polygons left out. Returns (polygons, row of each
    polygon). report (dict) counts what was done. Rows that are already valid 2D single polygons come
    back as the same objects (so nothing about them changes)."""
    return _clean(g, workers, report)


def _clean(g, workers=1, report=None, drawn=None):
    """clean_polygons. drawn = the same rows as they are in the file, when g was projected: a shape that is valid there and
    crosses itself only by the rounding of the projection is repaired too, but it is no fault of the file and is not
    counted."""
    rep = report if report is not None else {}
    ids, n = rep.pop("row_ids", None), len(g)             # (the rows in the file, when only some of them are given)
    if n == 0:
        return np.array([], dtype=object), np.zeros(0, dtype=np.int64)
    orig = np.asarray(g, dtype=object)
    g = orig.copy()
    miss = shapely.is_missing(g)
    lost = 0
    if isinstance(rep.get("unreadable"), Unread):        # from from_wkb_safe: closed or lost, two different things
        n_bad = rep.pop("unreadable")
        lost = min(n_bad.lost, int(miss.sum()))
        add_report(rep, {"unreadable": n_bad.lost, "unclosed": int(n_bad) - n_bad.lost})
    emp = np.zeros(n, dtype=bool)
    emp[~miss] = shapely.is_empty(g[~miss])
    ok = ~miss & ~emp
    tid = np.full(n, -1)
    tid[ok] = shapely.get_type_id(g[ok])
    counts = {"null": int(miss.sum()) - lost, "empty": int(emp.sum())}
    for t, name in _GEOM_NAMES.items():
        counts[name] = counts.get(name, 0) + int((tid == t).sum())
    ok &= np.isin(tid, (3, 6, 7))
    z = np.zeros(n, dtype=bool)
    z[ok] = shapely.has_z(g[ok])
    if z.any():
        g[z] = shapely.force_2d(g[z])
    counts["z"] = int(z.sum())
    area0 = np.zeros(n, dtype=bool)                      # zero area as drawn (a bow-tie also has 0)
    area0[ok] = shapely.area(g[ok]) <= 0
    idx = np.flatnonzero(ok)
    valid = np.zeros(n, dtype=bool)
    if len(idx):
        with ThreadPoolExecutor(max(1, workers)) as ex:
            valid[idx] = np.concatenate(list(ex.map(lambda i: shapely.is_valid(g[idx[i]]),
                                                    _chunks(len(idx), workers))))
            bad = idx[~valid[idx]]
            if len(bad):                                 # corners that are no numbers: the shape cannot be known
                odd = bad[~np.array([np.isfinite(shapely.get_coordinates(x)).all() for x in g[bad]], dtype=bool)]
                if len(odd):
                    counts["nonfinite"], ok[odd] = len(odd), False
                    add_report(rep, {"nonfinite_at": [_where_finite(k if ids is None else ids[k], (g if drawn is None else drawn)[k]) for k in odd[:5]]})
                    bad, idx = np.setdiff1d(bad, odd), np.setdiff1d(idx, odd)
                if drawn is not None and len(bad):
                    own = shapely.is_valid(drawn[bad])
                    made, one = bad[own], {}
                    g[made] = repair(g[made], workers, one)
                    one.pop("repair_m2", None)           # (an area that really changed is still named)
                    add_report(rep, one)
                    counts["projection"], bad = len(made), bad[~own]
                g[bad] = repair(g[bad], workers, rep)
        made = counts.pop("projection", 0)
        counts["invalid"] = int(len(idx) - valid[idx].sum()) - made
    simple = ok & valid & (tid == 3) & ~z
    if simple[ok].all():
        parts, prow = orig[ok], idx
    else:
        rows = np.flatnonzero(ok)
        p1, i1 = shapely.get_parts(g[rows], return_index=True)
        p2, i2 = shapely.get_parts(p1, return_index=True)
        t2 = shapely.get_type_id(p2)
        sel = (t2 == 3) & ~shapely.is_empty(p2)
        sel[sel] = shapely.area(p2[sel]) > 0
        in_coll = (tid == 7)[rows[i1[i2]]]               # points and lines inside a collection as drawn
        for t, name in _GEOM_NAMES.items():
            counts[name] += int((in_coll & (t2 == t)).sum())
        parts, prow = p2[sel], rows[i1[i2][sel]]
        keep = simple[prow]
        parts[keep] = orig[prow[keep]]                   # untouched rows: the very same objects
        cnt = np.bincount(prow, minlength=n)
        counts["split"] = int((ok & np.isin(tid, (6, 7)) & (cnt >= 1)).sum())
        counts["zero_area"] = int((ok & (cnt == 0) & area0).sum())
        counts["collapsed"] = int((ok & (cnt == 0) & ~area0).sum())
        if counts["zero_area"]:                          # a zero-area shape is not counted as repaired
            counts["invalid"] = max(0, counts.get("invalid", 0) - int((ok & (cnt == 0) & area0 & ~valid).sum()))
    for k, v in counts.items():
        if v:
            rep[k] = rep.get(k, 0) + v
    return parts, prow


def _where_finite(row, geom):
    """[row (from 1), x, y] of a shape with corners that are not numbers: the middle of its other corners (0, 0 = none)."""
    xy = shapely.get_coordinates(geom)
    xy = xy[np.isfinite(xy).all(axis=1)]
    return [int(row) + 1, *(((xy.min(axis=0) + xy.max(axis=0)) / 2).tolist() if len(xy) else (0.0, 0.0))]


def project_clean(g, src_crs, dst_crs, workers=1, report=None):
    """The polygons of a layer as read (from_wkb_safe) in another coordinate system, clean: clean_polygons after the
    projection, and only what is wrong in the file itself is counted. src_crs None = the one of dst_crs."""
    keep = ~shapely.is_missing(g)
    keep[keep] = ~shapely.is_empty(g[keep])
    if not src_crs or not keep.any() or pyproj.CRS(src_crs) == pyproj.CRS(dst_crs):
        return clean_polygons(g, workers, report)
    p = g.copy()
    p[keep] = project_geoms(g[keep], src_crs, dst_crs, workers)
    return _clean(p, workers, report, drawn=g)


_REPORT_TEXT = (("null", "null geometry", "null geometries", "ignored"),
                ("empty", "empty geometry", "empty geometries", "ignored"),
                ("unreadable", "shape that cannot be read", "shapes that cannot be read", "left out"),
                ("unclosed", "open polygon outline", "open polygon outlines", "closed"),
                ("points", "point", "points", "ignored"), ("lines", "line", "lines", "ignored"),
                ("zero_area", "zero-area polygon", "zero-area polygons", "ignored"),
                ("z", "geometry with Z/M values", "geometries with Z/M values", "made 2D"),
                ("invalid", "invalid polygon", "invalid polygons", "repaired"),
                ("rebuilt", "polygon that touched itself in degrees", "polygons that touched themselves in degrees",
                 "split into valid parts on the same ground"),
                ("rebuilt_noise", "part below 0.01 m2 of that split", "parts below 0.01 m2 of that split", "ignored"),
                ("split", "multi-part feature", "multi-part features", "split into single polygons"),
                ("collapsed", "polygon without area after repair", "polygons without area after repair", "ignored"),
                ("repeated", "polygon with repeated vertices", "polygons with repeated vertices", "cleaned"),
                ("overlaps", "overlap between polygons", "overlaps between polygons", "resolved"))


_REPORT_UNIT = [None]                                # the unit of the run, for the area changes in the lines


def set_report_unit(unit):
    _REPORT_UNIT[0] = get_unit(unit)


def warn_repairs(what, rep):
    """A WARNING for the shapes whose area changed in the repair, with the place of the worst three."""
    n = int((rep or {}).get("unreadable", 0))
    if n:
        warn(f"{what}: {plural(n, 'shape')} cannot be read and {'is' if n == 1 else 'are'} left out. {'Its' if n == 1 else 'Their'} "
             f"land is missing in the result. Save the layer again from its source")
    n, at = int((rep or {}).get("nonfinite", 0)), (rep or {}).get("nonfinite_at", [])
    if n:
        lost = ("not counted as remaining cane" if what == "FINAL" else "not kept as harvested" if what.startswith("previous report")
                else "not made cloud (232)" if what in ("cloud", "the rows of class 232 in FINAL") else "not in the result")
        place = "; ".join(f"row {k}, near x {x:.6f}, y {y:.6f}" if abs(x) <= 360 else f"row {k}, near x {x:.0f}, y {y:.0f}" for k, x, y in at)
        warn(f"{what}: {plural(n, 'polygon')} {'has' if n == 1 else 'have'} a corner that is not a number and {'is' if n == 1 else 'are'} left "
             f"out: {'its' if n == 1 else 'their'} land is {lost} ({place}{' ...' if n > len(at) else ''}). Draw it again in the "
             f"layer or get the layer again from its source")
    n, u = int((rep or {}).get("repair_big", 0)), _REPORT_UNIT[0] or get_unit(None)
    if n:
        f = lambda m2: f"{from_acres(m2 / ACRE_M2, u):+,.{u.decimals}f} {u.text}"          # noqa: E731
        worst = "; ".join(f"{f(d)} at x {x:.6f}, y {y:.6f}" if abs(x) <= 360 else f"{f(d)} at x {x:.0f}, y {y:.0f}"
                          for d, x, y in rep.get("repair_worst", []))
        warn(f"{what}: the repair changed the area of {plural(n, 'shape')} by more than {REPAIR_M2:g} m2 "
             f"(their outlines cross or their holes overlap). Look at: {worst}.")


def report_text(rep):
    """'3 null geometries ignored, 12 invalid polygons repaired' ('' when nothing was done)."""
    out = []
    for k, one, many, what in _REPORT_TEXT:
        v = int((rep or {}).get(k, 0))
        if v:
            out.append(f"{v:,} {one if v == 1 else many} {what}")
            if k == "overlaps" and rep.get("overlap_rounds", 0) > 1:
                out[-1] += f" (in {rep['overlap_rounds']} rounds)"
            if k == "invalid" and "repair_m2" in rep:
                u = _REPORT_UNIT[0] or get_unit(None)
                d = round(from_acres(rep.get("repair_m2", 0.0) / ACRE_M2, u), u.decimals)
                out[-1] += f" (area {'unchanged' if d == 0 else f'change {d:+,.{u.decimals}f} {u.text}'})"
    return ", ".join(out)


def input_note(what, rep):
    """'L1: 3 null geometries ignored, ...' or None when the layer was clean."""
    t = report_text(rep)
    return f"{what}: {t}." if t else None


def _real_overlaps(g, min_area, chunk=200_000, progress=None, workers=None, only=None):
    """Pairs (i < j) of polygons whose interiors share more than min_area (units of g): bounding-box
    pairs from an STRtree, then the DE-9IM relation (interior/interior of dimension 2) and the area of
    the shared part, in parallel threads (relate_pattern works on the whole array without the Python lock;
    relate, which returns text, held it: one core). Big and small pairs are spread over the threads.
    only = rows whose pairs are wanted (with every other polygon); None = all."""
    n = len(g)
    if n < 2 or (only is not None and len(only) == 0):
        return np.zeros((0, 2), dtype=np.int64)
    tree = STRtree(g)
    workers = workers or n_cpus()
    nv = shapely.get_num_coordinates(g)
    res = []
    with ThreadPoolExecutor(max(1, workers)) as ex:
        for k in range(0, n if only is None else 1, chunk):
            if only is None:
                a, b = tree.query(g[k:k + chunk])
                a = a + k
                m = a < b
                a, b = a[m], b[m]
            else:
                a, b = tree.query(g[only])
                a = only[a]
                a, b = np.unique(np.stack([np.minimum(a, b), np.maximum(a, b)])[:, a != b], axis=1)
            if len(a):
                hit = np.zeros(len(a), dtype=bool)
                order = np.argsort(-(nv[a] + nv[b]), kind="stable")
                ways = max(1, workers * 16)

                def rel(w):
                    i = order[w::ways]
                    hit[i] = relate(g[a[i]], g[b[i]], "2********")
                list(ex.map(rel, range(ways)))
                a, b = a[hit], b[hit]
                if len(a):
                    inter = np.concatenate(list(ex.map(lambda i: shapely.area(shapely.intersection(g[a[i]], g[b[i]])),
                                                       _chunks(len(a), workers))))
                    keep = inter > min_area
                    res.append(np.stack([a[keep], b[keep]], 1))
            if progress and n > chunk:
                progress(min(k + chunk, n), n)
    return np.concatenate(res) if res else np.zeros((0, 2), dtype=np.int64)


def min_area_deg(g):
    """0.01 m2 (the noise size) in square degrees at the latitude of the data (EPSG:4326 geometries)."""
    if len(g) == 0:
        return 0.0
    b = shapely.total_bounds(g)
    lat = math.radians(max(min((b[1] + b[3]) / 2, 89.0), -89.0))
    return NOISE_M2 / (111_320.0 ** 2 * max(math.cos(lat), 0.01))


def gate(g, cls=None, rep=None):
    """Quality gate on the features about to be written (EPSG:4326, in the form they are written).

    Guarantees: single 2D polygons, valid by the GEOS rules (self-intersections, ring self-touches,
    spikes, holes outside the shell, rings of fewer than 4 points are repaired ring by ring), no null,
    empty or zero-area shapes, no repeated consecutive vertices, and no two polygons that share area
    (more than 0.01 m2): the same class is dissolved into the first polygon, between classes the lower
    code wins (81 over 82). Returns (geoms, row of each geometry in the input, changed flags); rows that
    need nothing come back as the same objects, so their written bytes do not change."""
    rep = rep if rep is not None else {}
    n = len(g)
    if n == 0:
        return g, np.zeros(0, dtype=np.int64), np.zeros(0, dtype=bool)
    parts, rows = clean_polygons(g, n_cpus(), rep)
    g = np.asarray(g, dtype=object)
    same = np.fromiter((parts[i] is g[rows[i]] for i in range(len(parts))), dtype=bool, count=len(parts))
    changed = ~(same & (np.bincount(rows, minlength=n)[rows] == 1))
    nc = shapely.get_num_coordinates(parts)
    rr = shapely.remove_repeated_points(parts, 0.0)
    rep_v = shapely.get_num_coordinates(rr) < nc
    if rep_v.any():
        parts = parts.copy()
        parts[rep_v] = rr[rep_v]
        changed |= rep_v
        rep["repeated"] = rep.get("repeated", 0) + int(rep_v.sum())
    lim, look = min_area_deg(parts), None
    for turn in range(1, OVERLAP_ROUNDS + 1):           # until nothing overlaps: a cut can leave several parts, and
        pairs = _real_overlaps(parts, lim, only=look)   # each of them may lie on yet another polygon
        if len(pairs) == 0:
            break
        rep["overlap_rounds"] = max(rep.get("overlap_rounds", 0), turn)
        rep["overlaps"] = rep.get("overlaps", 0) + len(pairs)
        parts = parts.copy()
        c = np.zeros(len(parts), dtype=np.int64) if cls is None else np.asarray(cls)[rows]
        drop, touched = np.zeros(len(parts), dtype=bool), np.zeros(len(parts), dtype=bool)
        extra, extra_of = [], []

        def keep_all(pp, row):                          # the largest part stays in its row, the others get their own
            big = int(np.argmax(shapely.area(pp)))
            extra.extend(np.delete(pp, big))
            extra_of.extend([row] * (len(pp) - 1))
            return pp[big]
        for i, j in pairs:
            if drop[i] or drop[j]:
                continue
            if c[i] == c[j]:                            # same class: dissolve into the first one
                pp = polys_only(np.array([repair(shapely.union(parts[i], parts[j]))], dtype=object))
                if len(pp):
                    parts[i] = keep_all(pp, i)
                drop[j] = True
                touched[i] = True
            else:                                       # the lower class code wins (81 over 82)
                w, lo = (i, j) if c[i] < c[j] else (j, i)
                pp = polys_only(np.array([repair(shapely.difference(parts[lo], parts[w]))], dtype=object))
                if len(pp):
                    parts[lo] = keep_all(pp, lo)
                else:
                    drop[lo] = True
                touched[lo] = True
        more = np.empty(len(extra), dtype=object)
        more[:] = extra
        parts, rows = np.concatenate([parts, more]), np.concatenate([rows, rows[np.array(extra_of, dtype=np.int64)]])
        drop, new = np.concatenate([drop, np.zeros(len(more), dtype=bool)]), np.ones(len(more), dtype=bool)
        changed, touched = np.concatenate([changed | touched, new]), np.concatenate([touched, new])
        parts, rows, changed, look = parts[~drop], rows[~drop], changed[~drop], np.flatnonzero(touched[~drop])
    return parts, rows, changed


OVERLAP_ROUNDS = 10


def finish_checked(tmp, driver, layer, utm_crs, unit, repairs, workers=None):
    """geometry_check of the written file before it is put in place. The gate sees one group of polygons at a time;
    two polygons of different groups can still overlap by a hair more than the noise size. Such pairs are cut here
    like in the gate, the file is written again and checked again, until none is left. Returns (check, changes):
    changes = {class: [polygons, acres of the rounded column, sum of the area column, exact acres]} to add."""
    changes, found, turn = {}, 0, 0
    while True:
        pairs = []
        res = geometry_check(tmp, pairs=pairs, area_crs=utm_crs)
        if not pairs or turn >= OVERLAP_ROUNDS:
            break
        turn, found = turn + 1, found + len(pairs)
        meta, _, wkb, data = pyogrio.raw.read(str(tmp))
        names = [str(x) for x in meta["fields"]]
        cls, col = np.asarray(data[names.index("predicted")]).astype(np.int32), np.asarray(data[names.index(unit.field)])
        g = shapely.from_wkb(wkb)
        ix = np.unique(np.array(pairs, dtype=np.int64))
        ix = np.unique(np.concatenate([ix, STRtree(g).query(g[ix])[1]]))              # with everything around them
        new, rows, changed = gate(g[ix], cls[ix], repairs)
        gone = np.setdiff1d(np.arange(len(ix)), rows[~changed])                       # rows that do not stay as they are
        ncls, m2 = cls[ix][rows[changed]], area_m2(new[changed], "EPSG:4326", utm_crs)
        ok = m2 >= NOISE_M2
        ngeo, ncls, m2 = new[changed][ok], ncls[ok], m2[ok]

        def columns(m2):
            ac = np.round(m2 / ACRE_M2, 3)
            return ac, ac if unit.key == "acres" else np.round(m2 / unit.m2, unit.decimals)
        for sign, c, m in ((-1, cls[ix[gone]], area_m2(g[ix[gone]], "EPSG:4326", utm_crs)), (1, ncls, m2)):
            ac, a = columns(m)
            for k in np.unique(c):
                t = changes.setdefault(int(k), [0, 0.0, 0.0, 0.0])
                for n, v in enumerate((int((c == k).sum()), ac[c == k].sum(), a[c == k].sum(), m[c == k].sum() / ACRE_M2)):
                    t[n] += sign * (int(v) if n == 0 else float(v))
        stay = np.ones(len(g), dtype=bool)
        stay[ix[gone]] = False
        wkb = np.concatenate([wkb[stay], to_wkb(ngeo)])
        fields = [np.concatenate([cls[stay], ncls]), np.concatenate([col[stay], columns(m2)[1]])]
        for x in file_set(tmp, out_exts(tmp)).values():
            if x.exists():
                x.unlink()
        write_vector(tmp, wkb, fields, ["predicted", unit.field], driver, layer, False)
        finish_vector(tmp, driver)
    if found:
        d = from_acres(sum(v[3] for v in changes.values()), unit)
        fixed(f"{plural(found, 'pair')} of polygons in the written file overlapped",
              f"cut ({plural(turn, 'round')}, area change {d:+,.{unit.decimals + 1}f} {unit.text}), the file was written "
              f"and checked again")
    return res, changes


def geometry_check(path, progress=True, pairs=None, area_crs=None):
    """Read a written file back and check what is on disk: declared layer type, geometry types, null /
    empty, GEOS validity (with reasons), repeated consecutive vertices, Z / M values, zero area and
    overlapping polygons (more than 0.01 m2 shared). Returns a dict of counts; pairs (a list) receives the
    rows of the overlapping polygons; with area_crs also `acres`, the area of all polygons as they are in the file, and `ellipsoid_m2`, the same on the ellipsoid."""
    t = time.time()
    g = _read_own_geojson(path) if is_geojson(path) else None
    if g is not None:                    # GeoJSON has no declared layer type: Polygon when every feature is one
        unreadable = 0
        types = set(shapely.get_type_id(g[~shapely.is_missing(g)]).tolist())
        layer_type = "Polygon" if types <= {3} else "Unknown"
    else:
        info = vector_info(path)
        _, _, wkb, _ = pyogrio.raw.read(str(path), columns=[])
        g, unreadable = from_wkb_safe(wkb)
        layer_type = str(info.get("geometry_type"))
    res = {"features": len(g), "layer_type": layer_type, "unreadable": unreadable}
    miss = shapely.is_missing(g)
    emp = np.zeros(len(g), dtype=bool)
    emp[~miss] = shapely.is_empty(g[~miss])
    res["null_empty"] = int(miss.sum() + emp.sum())
    ok = ~miss & ~emp
    tid = np.full(len(g), -1)
    tid[ok] = shapely.get_type_id(g[ok])
    res["polygons"] = int((tid == 3).sum())
    res["other_types"] = int((ok & (tid != 3)).sum())
    poly = g[tid == 3]
    cores = n_cpus()
    with ThreadPoolExecutor(cores) as ex:
        valid = np.concatenate(list(ex.map(lambda i: shapely.is_valid(poly[i]), _chunks(len(poly), cores)))) \
            if len(poly) else np.zeros(0, dtype=bool)
        res["repeated"] = sum(ex.map(lambda i: int((shapely.get_num_coordinates(shapely.remove_repeated_points(poly[i], 0.0))
                                                    < shapely.get_num_coordinates(poly[i])).sum()), _chunks(len(poly), cores))) \
            if len(poly) else 0
    res["invalid"] = int((~valid).sum())
    res["invalid_reasons"] = sorted({r.split("[")[0] for r in shapely.is_valid_reason(poly[~valid][:50])})
    res["zero_area"] = int((shapely.area(poly) <= 0).sum())
    res["z"] = int(shapely.has_z(g[ok]).sum())
    show = (lambda k, n: print(f"  geometry check: overlaps tested for {k:,} of {n:,} polygons", flush=True)) \
        if progress and len(poly) > 1_000_000 else None
    hit = _real_overlaps(poly[valid], min_area_deg(poly), progress=show)
    res["overlaps"] = int(len(hit))
    if pairs is not None:
        pairs.extend(np.flatnonzero(tid == 3)[valid][hit].tolist())
    if area_crs is not None:
        m2, on_ellipsoid = flat_and_ellipsoid(poly, 4326, area_crs, cores)
        res["acres"] = m2 / ACRE_M2
        res["ellipsoid_m2"] = on_ellipsoid
    res["seconds"] = time.time() - t
    return res


def geometry_ok(c):
    return (c["features"] == c["polygons"] and not c["null_empty"] and not c["invalid"] and not c["repeated"]
            and not c["overlaps"] and not c["z"] and not c["zero_area"] and c["layer_type"] == "Polygon")


def geometry_rows(c, rep):
    """Result-block rows of the geometry check (aligned with the tables above it)."""
    def ok(bad):
        return "CHECK" if bad else "OK"
    lt = c["layer_type"]
    rows = [("  Single polygons", f"{c['polygons']:,}", ok(c["polygons"] != c["features"])),
            ("  Other geometry types", f"{c['other_types']:,}", ok(c["other_types"])),
            ("  Null or empty", f"{c['null_empty']:,}", ok(c["null_empty"])),
            ("  Invalid (GEOS rules)", f"{c['invalid'] + c['zero_area']:,}", ok(c["invalid"] or c["zero_area"])),
            ("  Repeated vertices", f"{c['repeated']:,}", ok(c["repeated"])),
            ("  Overlapping pairs", f"{c['overlaps']:,}", ok(c["overlaps"])),
            ("  Layer type", lt + (" Z" if c["z"] else ""), ok(lt != "Polygon" or c["z"])),
            ("  Repaired before saving", f"{sum(int((rep or {}).get(k, 0)) for k, *_ in _REPORT_TEXT):,}")]
    done = report_text(rep)
    if done:
        rows += wrap_rows(f"Before saving: {done}.")
    if not geometry_ok(c):
        what = []
        if c["invalid"]:
            what.append(f"{c['invalid']:,} invalid ({', '.join(c['invalid_reasons'])})")
        for k, label in (("other_types", "not single polygons"), ("null_empty", "null or empty"),
                         ("repeated", "with repeated vertices"), ("overlaps", "overlapping pairs"),
                         ("z", "with Z/M values"), ("zero_area", "without area")):
            if c[k]:
                what.append(f"{c[k]:,} {label}")
        if lt != "Polygon":
            what.append(f"layer type {lt}")
        rows += warn_in_block("the saved file has geometry problems the tool could not repair: "
                              + "; ".join(what) + ". Check it in QGIS before you use it.")
    return rows


def orient_ccw(g):
    """Exterior rings counter-clockwise, holes clockwise (shapely >= 2.1 vectorised, else per polygon)."""
    if hasattr(shapely, "orient_polygons"):
        return shapely.orient_polygons(g)
    from shapely.geometry.polygon import orient
    return np.array([orient(x, 1.0) for x in g], dtype=object)


GEOJSON_HEAD = '{"type":"FeatureCollection","name":%s,"features":[\n'


def _json_number(v):
    """A JSON number: integers as integers, floats in the shortest form that reads back exactly."""
    if isinstance(v, (int, np.integer)):
        return str(int(v))
    return repr(float(v))


def _json_value(v):
    if v is None or isinstance(v, (float, np.floating)) and v != v or isinstance(v, np.datetime64) and np.isnat(v):
        return "null"
    if isinstance(v, (bool, np.bool_)):
        return "true" if v else "false"
    return _json_number(v) if isinstance(v, (int, float, np.number)) else json.dumps(str(v))


def write_vector(path, wkb, field_data, fields, driver, layer, append, masks=None):
    """Write polygons (EPSG:4326, layer type Polygon). GeoJSON is written by this tool, one feature per
    line (RFC 7946: no crs member = EPSG:4326, exterior rings counter-clockwise, holes clockwise),
    with every coordinate in the shortest form that reads back to the same number (GEOS writer, in
    parallel threads) - GDAL's GeoJSON writer was 20 times slower and its RFC7946=YES option rounds
    coordinates to 7 decimals, which made polygons invalid in a test. finish_vector closes the file.
    masks = for each field the rows without a value (or None)."""
    if driver != "GeoJSON":
        pyogrio.raw.write(str(path), geometry=wkb, field_data=field_data, fields=fields, geometry_type="Polygon",
                          crs="EPSG:4326", driver=driver, append=append, layer=layer,
                          **({"field_mask": masks} if masks else {}))
        return
    big = len(wkb) and sum(map(len, wkb)) > PARALLEL_TEXT_BYTES // 3
    geo = np.concatenate(_in_processes(_to_geojson_wkb, _split_list(wkb, n_cpus() * 2) if big else [wkb])) \
        if len(wkb) else np.array([], dtype=object)
    cols = [[_json_number(v) for v in np.asarray(col).tolist()] for col in field_data] if masks is None else [
        ["null" if no else _json_value(v) for v, no in zip(col, m if m is not None else np.zeros(len(col), bool))]
        for col, m in zip(field_data, masks)]
    names = [json.dumps(f) for f in fields]
    with open(path, "a" if append else "w", encoding="ascii", newline="\n") as fh:
        if not append:
            fh.write(GEOJSON_HEAD % json.dumps(layer or Path(path).stem))
        lines = []
        for i, gj in enumerate(geo):
            props = ",".join(f"{n}:{c[i]}" for n, c in zip(names, cols))
            lead = "," if (append or i) else ""
            lines.append(f'{lead}{{"type":"Feature","properties":{{{props}}},"geometry":{gj}}}\n')
        fh.write("".join(lines))


def finish_vector(path, driver):
    """Close a GeoJSON file written by write_vector (nothing to do for the other formats)."""
    if driver == "GeoJSON":
        with open(path, "a", encoding="ascii", newline="\n") as fh:
            fh.write("]}\n")


_POLY_HEAD, _POLY_TAIL = '{"type":"Polygon","coordinates":[[[', ']]]}'


def _parse_own_lines(feats):
    """Feature lines of write_vector -> WKB of their polygons (runs in worker processes): the numbers
    are read with numpy (correctly rounded: the same numbers that were written), rings and polygons
    are built with GEOS. None when a line does not have the expected layout."""
    key = ',"geometry":'
    rings, ring_poly = [], []
    for k, x in enumerate(feats):
        i = x.rfind(key)
        if not x.startswith('{"type":"Feature"') or i < 0 or not x.endswith("}"):
            return None
        gj = x[i + len(key):-1]
        if not (gj.startswith(_POLY_HEAD) and gj.endswith(_POLY_TAIL)):
            return None
        for r in gj[len(_POLY_HEAD):-len(_POLY_TAIL)].split("]],[["):
            rings.append(r)
            ring_poly.append(k)
    if not feats:
        return np.array([], dtype=object)
    try:
        npts = np.array([r.count("],[") + 1 for r in rings])
        nums = np.fromstring(",".join(r.replace("],[", ",") for r in rings), sep=",")
        if len(nums) != 2 * npts.sum():
            return None
        lr = shapely.linearrings(nums.reshape(-1, 2), indices=np.repeat(np.arange(len(rings)), npts))
        return to_wkb(shapely.polygons(lr, indices=np.array(ring_poly)))
    except Exception:
        return None


def _to_geojson_wkb(wkb):
    """WKB -> GeoJSON geometry texts, exterior rings counter-clockwise (runs in worker processes)."""
    return shapely.to_geojson(orient_ccw(shapely.from_wkb(wkb)))


PARALLEL_TEXT_BYTES = 20 * 1024 ** 2    # GeoJSON text above this is written / read in worker processes


def _in_processes(fn, parts, workers=None):
    """[fn(p) for p in parts] in spawned worker processes (the text work of GeoJSON holds the GIL);
    serial when there is only one part or the processes cannot start."""
    workers = min(workers or n_cpus(), len(parts))
    if workers < 2:
        return [fn(p) for p in parts]
    try:
        with ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("spawn")) as ex:
            return list(ex.map(fn, parts))
    except (OSError, RuntimeError, ImportError, AttributeError, pickle.PicklingError):
        return [fn(p) for p in parts]


def _split_list(items, n):
    k = max(1, math.ceil(len(items) / max(1, n)))
    return [items[i:i + k] for i in range(0, len(items), k)]


def _parse_own_range(task):
    """Worker: parse the feature lines between two byte offsets of a GeoJSON file of this tool."""
    path, start, end = task
    with open(path, "rb") as fh:
        fh.seek(start)
        text = fh.read(end - start).decode("ascii")
    feats = [x[1:] if x.startswith(",") else x for x in text.split("\n") if x]
    return _parse_own_lines(feats)


def _read_own_geojson(path):
    """Geometries of a GeoJSON file written by write_vector, parsed from the bytes on disk; big files
    in worker processes that each read their own byte range. None when the file has another layout."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            head = fh.readline()
            body0 = fh.tell()
            fh.seek(max(size - 4, 0))
            tail = fh.read()
    except OSError:
        return None
    if not head.startswith(b'{"type":"FeatureCollection"') or not tail.endswith(b"]}\n"):
        return None
    body1 = size - 3
    n = n_cpus() * 2 if body1 - body0 > PARALLEL_TEXT_BYTES else 1
    cuts = [body0]
    with open(path, "rb") as fh:
        for k in range(1, n):
            fh.seek(max(body0 + (body1 - body0) * k // n, cuts[-1]))
            fh.readline()                                   # to the start of the next line
            cuts.append(min(fh.tell(), body1))
    cuts.append(body1)
    tasks = [(str(path), a_, b_) for a_, b_ in zip(cuts[:-1], cuts[1:]) if b_ > a_]
    if not tasks:
        return np.array([], dtype=object)
    res = _in_processes(_parse_own_range, tasks)
    if any(r is None for r in res):
        return None
    return shapely.from_wkb(np.concatenate(res)) if res else np.array([], dtype=object)


def feature_count(path):
    """Number of features in a written file (for the GeoJSON files of this tool: their lines)."""
    if is_geojson(path):
        try:
            with open(path, "rb") as fh:
                data = fh.read()
            if data.startswith(b'{"type":"FeatureCollection"') and data.endswith(b"\n]}\n"):
                return data.count(b"\n") - 2
        except OSError:
            pass
    return pyogrio.read_info(str(path))["features"]


# ---------------------------------------------------------------- geometry helpers
def polys_only(geoms):
    """Flatten geometries to non-empty polygons."""
    parts = shapely.get_parts(shapely.get_parts(geoms))
    return parts[(shapely.get_type_id(parts) == 3) & ~shapely.is_empty(parts)]


def _chunks(n, workers, per=4):
    return np.array_split(np.arange(n), max(1, min(n, workers * per)))


def project_geoms(geoms, src_crs, dst_crs, workers=1):
    """Transform geometries (chunked, vectorised over all coordinates of a chunk)."""
    if len(geoms) == 0:
        return geoms
    workers = min(workers, max(1, len(geoms) // 5000))   # thread start-up is not free

    def run_chunk(ix):
        tr = pyproj.Transformer.from_crs(src_crs, dst_crs, always_xy=True)
        g = geoms[ix]
        xy = shapely.get_coordinates(g)
        x, y = tr.transform(xy[:, 0], xy[:, 1])
        return shapely.set_coordinates(g.copy(), np.column_stack((x, y)))

    if workers <= 1:
        return run_chunk(np.arange(len(geoms)))
    with ThreadPoolExecutor(workers) as ex:
        return np.concatenate(list(ex.map(run_chunk, _chunks(len(geoms), workers))))


def area_m2(geoms, crs, utm_crs, workers=1):
    proj = geoms if pyproj.CRS(crs) == utm_crs else project_geoms(geoms, crs, utm_crs, workers)
    return shapely.area(proj)


def acres_of(geoms, crs, utm_crs, workers=1):
    return area_m2(geoms, crs, utm_crs, workers) / ACRE_M2


def area_column(m2, unit):
    """The values of the area field: rounded to the decimals of the unit."""
    m2 = np.asarray(m2, dtype=float)
    return np.round(m2 / ACRE_M2, 3) if unit.key == "acres" else np.round(m2 / unit.m2, unit.decimals)


# ---------------------------------------------------------------- area notes: why two area numbers can differ a little
NOTES_TITLE = "Area notes (why two area numbers can differ a little; none of this is an error)"
NOTES_TITLE_BAD = "Area notes (what rounding and the way of measuring can and cannot explain)"      # (a check of the run failed)
WITHIN_LIMIT = "Rounding explains none of this difference (both areas have all decimals); it is inside the allowed limit."
NOT_ROUNDING = "Rounding explains none of the differences reported above: those areas have all decimals."
_GAPS = {"seen": False, "failed": False}         # this run: a difference between two areas was reported; an area check failed


def area_gap(text="", failed=False):
    """Remember for the area notes that a line of this run reports a difference between two areas; returns the text of that line."""
    _GAPS["seen"] = True
    _GAPS["failed"] = _GAPS["failed"] or failed
    return text
EXCEL_DECIMALS = 2                    # decimals of an area in the Excel workbooks (km2 keeps its own)


def excel_round(v, decimals):
    """A number as a cell with that many decimals shows it: 15 digits are kept, a half is rounded away from zero."""
    d = Decimal(f"{float(v):.15g}")
    return float(d.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)) + 0.0


def excel_decimals(unit):
    return unit.decimals if unit.key == "km2" else EXCEL_DECIMALS


def ellipsoid_m2(proj, m2, crs):
    """m2 of polygons on the ellipsoid, from their area m2 on the flat map crs: divided by the area scale of the map at
    the centre of each. None when the map has no scale there (far outside its zone)."""
    if len(proj) == 0:
        return 0.0
    p, xy = pyproj.Proj(crs), shapely.get_coordinates(shapely.centroid(proj))
    if len(xy) != len(proj):                                   # (an empty shape has no centre)
        some = ~shapely.is_empty(proj)
        m2 = np.asarray(m2)[some]
    if len(xy) == 0:
        return 0.0
    lon, lat = p(xy[:, 0], xy[:, 1], inverse=True)
    scale = np.asarray(p.get_factors(lon, lat).areal_scale, dtype=float)
    total = float(np.sum(m2 / scale)) if np.isfinite(scale).all() and (scale > 0).all() else math.nan
    return total if math.isfinite(total) else None


def flat_and_ellipsoid(geoms, crs, area_crs, workers=1):
    """(m2 of all polygons on the flat map area_crs, m2 on the ellipsoid or None), projected only once."""
    if len(geoms) == 0:
        return 0.0, 0.0
    proj = geoms if pyproj.CRS(crs) == area_crs else project_geoms(geoms, crs, area_crs, workers)
    m2 = shapely.area(proj)
    with ThreadPoolExecutor(max(1, workers)) as ex:
        parts = list(ex.map(lambda i: ellipsoid_m2(proj[i], m2[i], area_crs), _chunks(len(proj), max(1, min(workers, len(proj) // 5000)))))
    return float(m2.sum()), None if None in parts else sum(parts)


def _geojson_area(path, rows):
    """The area field of a GeoJSON file: (name, its values, None = null), read from the text without parsing the shapes. None: no
    such field, or not certain (texts in it, a name that is also used elsewhere in the file)."""
    if os.path.getsize(path) == 0:
        return None
    with open(path, "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as text:
        names = "|".join(u.field for u in UNITS).encode()
        first = re.search(rb'"(%s)"\s*:' % names, text[:2 ** 22], re.IGNORECASE)            # (the first polygon names the fields)
        if first is None:
            return None
        v = re.findall(rb'"%s"\s*:\s*([^\s,}]+)' % first[1], text)
        n = len(re.findall(rb'"type"\s*:\s*"Feature"', text))
    if len(v) > n or isinstance(rows, np.ndarray) and len(v) != n:
        return None
    return first[1].decode(), np.array([None if x == b"null" else float(x) for x in v], dtype=float)


def own_area(path, rows=None):
    """The area field these tools write (area_ac, area_ha, ...) in an input layer: {field, unit, sum, rows}, or None. Only the
    attributes are read. rows = the rows that are used (None = all)."""
    try:
        if is_geojson(path):
            name, v = _geojson_area(path, rows) or (None, None)
        else:
            name = next((str(n) for n in vector_info(path).get("fields", []) if area_unit(n)), None)
            v = None if name is None else np.asarray(vector_read(path, read_geometry=False, columns=[name])[3][0])
        if name is None or v.dtype.kind not in "iuf":          # (texts: not a field of these tools)
            return None
        v = v.astype(float) if rows is None else v[rows].astype(float)
    except Exception:                                          # (a note only: it never stops a run)
        return None
    v = v[np.isfinite(v)]
    return {"field": name, "unit": area_unit(name).key, "sum": float(v.sum()), "rows": len(v)} if len(v) else None


def own_area_note(who, own, m2, unit):
    """The line about the area field of an input against the area of its shapes measured now (m2); '' when there is no
    such field or the two are equal at the decimals shown."""
    if not own or m2 is None:
        return ""
    u = get_unit(own["unit"])
    had, has, most = own["sum"] * u.m2 / unit.m2, m2 / unit.m2, own["rows"] * 10 ** -u.decimals / 2 * u.m2 / unit.m2
    d = had - has
    if round(d, unit.decimals) == 0:
        return ""
    t = lambda v: area_text(v, unit)          # noqa: E731
    if t(had) == t(has):
        return f"Field {own['field']} of the {who} adds up to {t(had)}, its shapes measure the same at {plural(unit.decimals, 'decimal')}."
    text = f"Field {own['field']} of the {who} adds up to {t(had)}, its shapes measure {t(has)} now ({'+' if d > 0 else ''}{t(d)}; rounding can make "
    if abs(d) <= most * (1 + 1e-9):
        return text + f"up to {most_text(most, unit)})."
    return text + (f"only {most_text(most, unit)}). The field may have been measured in another way (UTM zone, software), or shapes "
                   f"were edited or repaired since.")


def most_text(v, unit):
    """The most that rounding can change, as text: rounded up, so that it never reads less than a change it allows."""
    q = 10 ** -unit.decimals
    return area_text(max(1, math.ceil(v / q - 1e-6)) * q, unit)


def map_name(crs):
    """'UTM zone 47N', or the name of a projection that is no UTM zone."""
    crs = pyproj.CRS(crs)
    return crs.coordinate_operation.name if utm_zone_of(crs) else crs.name


def area_notes(unit, total, crs=None, column=None, ellipsoid=None, flat=None, more=(), what="Total", excel=True):
    """The section 'Area notes' of a result block. total = the area in the unit, not rounded. column = (field, sum as
    written, polygons). ellipsoid, flat = the same polygons in m2 on the ellipsoid and on the flat map. more = other lines
    ('' = left out). Every number is one the tool has measured."""
    t = lambda v: area_text(v, unit)          # noqa: E731
    sign = lambda v: ("+" if round(v, unit.decimals) > 0 else "") + t(v)          # noqa: E731
    lines = [f"{what} with all decimals: {round(total, max(6, unit.decimals + 3)) + 0.0:,.{max(6, unit.decimals + 3)}f} {unit.text}."]
    if column:
        field, col, n = column
        lines.append(f"The field {field} adds up to {t(col)}: rounding {'the only polygon' if n == 1 else f'each of the {n:,} polygons'} to "
                     f"{plural(unit.decimals, 'decimal')} changes the total by {sign(col - total)} (never more than "
                     f"{most_text(n * 10 ** -unit.decimals / 2, unit)}).")
    if excel:
        d = excel_decimals(unit)
        lines.append(f"In an Excel with {d} decimals the same total reads {excel_round(total, d):,.{d}f}.")
    if crs is not None:
        line = f"Measured on the flat map of {map_name(crs)}."
        if ellipsoid and flat:
            e, d = ellipsoid / unit.m2, (ellipsoid - flat) / unit.m2
            line += (f" On the ellipsoid (for example QGIS $area) the same polygons give about {t(e)} ({sign(d)}, "
                     f"{100 * (ellipsoid / flat - 1) + 0.0:+.2f} %).")
        lines.append(line)
    seen, failed = _GAPS["seen"], _GAPS["failed"]
    _GAPS.update(seen=False, failed=False)
    return NOTES_TITLE_BAD if failed else NOTES_TITLE, [
        r for x in lines + [m for m in more if m] + [NOT_ROUNDING] * seen for r in wrap_rows(x)]


def dropped_note(acres, unit):
    """The line about pieces below NOISE_M2 that were dropped ('' when their area does not show)."""
    v = from_acres(acres or 0.0, unit)
    return f"Pieces under {NOISE_M2:g} m2 were dropped: {area_text(v, unit)} {unit.text} in all." if round(v, unit.decimals) else ""


def to_wkb(geoms):
    return shapely.to_wkb(geoms) if len(geoms) else np.array([], dtype=object)


# ---------------------------------------------------------------- projection to degrees without losing ground
SEGMENT_M = 25.0                      # longest edge (metres) before the projection to EPSG:4326, see densify
FINE_SEGMENT_M = 5.0                  # ... for a polygon that is invalid after the projection, see fix_projected
DEEP_DEG = 1e-8                       # a face point closer than this (degrees, about 1 mm) to the outline is moved
REBUILD_GRIDS = (None, 1e-12, 1e-10)  # noding grids (degrees; None = full precision) tried in turn, see fix_projected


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
    # ring by ring: for a polygon GEOS also "repairs" the result, and a valid polygon that nearly touches itself
    # (a gap of 1e-12 m, common along a straight cloud edge) then came back empty or without most of its area
    step = (metres or SEGMENT_M) / (f or 1.0)
    rings, owner = shapely.get_rings(geoms, return_index=True)
    if len(np.unique(owner)) < len(geoms) or (shapely.get_type_id(geoms) != 3).any():
        return shapely.segmentize(geoms, step)
    return shapely.polygons(shapely.segmentize(rings, step), indices=owner)


def drawn_edges(geoms, crs, metres):
    """Polygons whose edges longer than `metres` get extra corners in the coordinate system they were drawn in. A straight line of
    one system is a curve in another one: with its two ends projected only, an edge of 50 km runs up to 14 m beside the drawn line;
    it grows with the square of the length. The corners are counted from the smaller end of the edge, so the same edge gets the same
    corners in two neighbours, whatever the direction of each. Polygons without such an edge come back untouched."""
    crs = pyproj.CRS(crs)
    step = metres / 111_320.0 if crs.is_geographic else metres / ((crs.axis_info[0].unit_conversion_factor if crs.axis_info else 1.0) or 1.0)
    xy, at = shapely.get_coordinates(geoms, return_index=True)
    if len(xy) < 2:
        return geoms
    size = np.hypot(*np.diff(xy, axis=0).T)
    long = np.unique(at[1:][(at[1:] == at[:-1]) & np.isfinite(size) & (size > step)])
    if len(long):
        geoms = geoms.copy()
        for i in long:
            geoms[i] = _with_corners(geoms[i], step)
    return geoms


def _with_corners(x, step):
    """One polygon (or several parts) with extra corners on its long edges. Ring by ring: on a whole polygon GEOS also
    "repairs" the shape, and a crossing outline would lose land before the repair of the tool sees it."""
    t = shapely.get_type_id(x)
    if t == 3 and not shapely.is_empty(x):
        rings = [shapely.linearrings(_ring_corners(shapely.get_coordinates(r), step)) for r in shapely.get_rings(x)]
        return shapely.polygons(rings[0], holes=rings[1:] or None)
    if t in (6, 7) and shapely.get_num_geometries(x):
        return (shapely.multipolygons if t == 6 else shapely.geometrycollections)([_with_corners(p, step) for p in shapely.get_parts(x)])
    return x


def _ring_corners(xy, step):
    a, b = xy[:-1], xy[1:]
    length = np.hypot(*(b - a).T)
    n = np.where(np.isfinite(length) & (length > step), np.ceil(length / step), 1).astype(np.int64)
    e = np.repeat(np.arange(len(n)), n)
    k = np.arange(len(e)) - np.repeat(np.cumsum(n) - n, n)                             # corner k of n of edge e, from its start
    turn = ((a[:, 0] > b[:, 0]) | (a[:, 0] == b[:, 0]) & (a[:, 1] > b[:, 1]))[e]
    lo, hi = np.where(turn[:, None], b[e], a[e]), np.where(turn[:, None], a[e], b[e])
    out = lo + (hi - lo) * (np.where(turn, n[e] - k, k) / n[e])[:, None]
    out[k == 0] = a
    return np.concatenate([out, xy[-1:]])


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


def relate(a, b, pattern):
    """shapely.relate_pattern(a, b, pattern). A pair that GEOS cannot compare (a topology error on hairline shapes, seen
    with shapely 2.0) is compared again on a grid, from 1/1000 mm to 1 mm; the other pairs keep their exact answer."""
    try:
        return shapely.relate_pattern(a, b, pattern)
    except shapely.errors.GEOSException:
        a, b = np.broadcast_arrays(np.asarray(a, dtype=object), np.asarray(b, dtype=object))
    out = np.zeros(a.shape, dtype=bool)
    for i in np.ndindex(a.shape):
        first = 1e-11 if np.abs(shapely.bounds(a[i])).max() <= 360 else 1e-6
        for grid in (0, first, 10 * first, 100 * first, 1000 * first):
            try:
                x, y = (shapely.set_precision(g, grid) if grid else g for g in (a[i], b[i]))
                out[i] = shapely.relate_pattern(x, y, pattern)
                break
            except shapely.errors.GEOSException:
                pass
        else:
            out[i] = shapely.intersects(a[i], b[i])                       # taken as touching: looked at, never skipped
    return out if out.ndim else bool(out)


def old_library(missing, instead):
    """One NOTE per run when the installed shapely has no function the tool would use, and what is done in its place."""
    line = f"NOTE: shapely {shapely.__version__} has no {missing} (2.1 or newer has it): {instead}"
    if line not in _NOTED:
        _NOTED.add(line)
        print(line, flush=True)


def _inner_points(faces, pts):
    """The point of each face that lies farthest from its outline, among pts and the centres of the triangles between
    its corners (a triangle can lie partly outside the face, so every centre is tested)."""
    tri, ti = shapely.get_parts(shapely.delaunay_triangles(faces), return_index=True)
    cen = shapely.centroid(tri)
    m = shapely.contains_properly(faces[ti], cen)
    cand, ci = np.concatenate([pts, cen[m]]), np.concatenate([np.arange(len(faces)), ti[m]])
    order = np.lexsort((-shapely.distance(cand, shapely.boundary(faces[ci])), ci))
    return cand[order[np.r_[True, np.diff(ci[order]) != 0]]]


def _deep_points(faces):
    """A point inside each face, away from its outline: the point GEOS picks inside a polygon can lie
    a hair from the outline (a face with a long thin spike); then the centre of the largest triangle
    of the face is taken (shapely 2.1 or newer; else see _inner_points)."""
    pts = shapely.point_on_surface(faces)
    near = shapely.distance(pts, shapely.boundary(faces)) < DEEP_DEG
    if near.any() and not hasattr(shapely, "constrained_delaunay_triangles"):          # shapely 2.0
        old_library("constrained_delaunay_triangles", "another way with the same result is used")
        pts = pts.copy()
        pts[near] = _inner_points(faces[near], pts[near])
    elif near.any():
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
        valid = np.concatenate(list(ex.map(lambda ix: shapely.is_valid(g4[ix]), _chunks(n, workers))))
        todo = np.flatnonzero(~valid)
        if len(todo) == 0:
            return g4, cls, m2
        if orig is not None and not pyproj.CRS(src_crs).is_geographic:
            g4, src = g4.copy(), src.copy()
            s2 = densify(orig[todo], src_crs, FINE_SEGMENT_M)
            p2 = project_geoms(s2, src_crs, 4326, workers)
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
            allp = np.concatenate(res) if cnt.sum() else np.array([], dtype=object)
            pa = np.bincount(np.repeat(np.arange(len(res)), cnt), shapely.area(project_geoms(allp, 4326, crs)),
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
    a[new] = area_m2(g[new], 4326, area_crs)
    keep = ~new | (a >= NOISE_M2)
    rep["rebuilt"] = rep.get("rebuilt", 0) + len(bad)
    if (~keep).any():
        rep["rebuilt_noise"] = rep.get("rebuilt_noise", 0) + int((~keep).sum())
    return g[keep], cls[rows][keep], a[keep]


def l1_info(path):
    """(crs or None, fids, bounds[n,4]) of the L1 layer without reading geometries (a GeoJSON file
    without a crs member is EPSG:4326)."""
    fids, b = vector_bounds(path)
    return vector_crs(path), fids, np.asarray(b).T


def _read_geoms(path, bbox=None):
    """(geometries, layer crs, report) of an input layer; unreadable rows are counted in the report."""
    kw = {"bbox": tuple(float(v) for v in bbox)} if bbox is not None else {}
    try:
        meta, _, wkb, _ = vector_read(path, read_geometry=True, columns=[], **kw)
    except UserError:
        raise
    except Exception as e:
        raise UserError(f"cannot read {Path(path).name} ({str(e).splitlines()[0][:200]}). {FORMAT_HINT}")
    g, bad = from_wkb_safe(wkb)
    crs = meta.get("crs") or ("EPSG:4326" if is_geojson(path) else None)
    return g, crs, ({"unreadable": bad} if bad else {}), wkb


def load_l1(path, crs, bbox=None, workers=1, trusted=False, report=None):
    """Read an input polygon layer (optionally only a bbox in its CRS), reproject to `crs` (a layer
    without CRS is taken as being in `crs`) and keep the polygon parts only: null / empty rows, points
    and lines are ignored, Z values dropped, invalid shapes repaired, multi-parts split (clean_polygons).
    report (dict) receives the counts. trusted = a layer this tool prepared itself (no checks)."""
    g, lcrs, rep, _ = _read_geoms(path, bbox)
    if report is not None:
        report.update(rep)
    if trusted:
        g = g[~shapely.is_missing(g)]
        return polys_only(g) if len(g) else g
    return project_clean(g, lcrs, crs, workers, report)[0]


def _valid_l1_wkb(l1_path, crs, workers=1, report=None):
    """WKB of load_l1(l1_path, crs) - the same polygons in the same order. Rows that are already valid
    2D single polygons keep their source WKB when no reprojection is needed."""
    g, lcrs, rep, wkb = _read_geoms(l1_path)
    if report is not None:
        report.update(rep)
    if len(g) == 0:
        return np.array([], dtype=object)
    if lcrs and pyproj.CRS(lcrs) != pyproj.CRS(crs):
        return to_wkb(load_l1(l1_path, crs, workers=workers, report=report))
    parts, rows = clean_polygons(g, workers, report)
    same = np.fromiter((parts[i] is g[rows[i]] for i in range(len(parts))), dtype=bool, count=len(parts))
    out = np.empty(len(parts), dtype=object)
    out[same] = wkb[rows[same]]
    if (~same).any():
        out[~same] = to_wkb(parts[~same])
    return out


L1_CACHE_DIR = Path.home() / ".preprocess_classified" / "l1_prepared"
L1_CACHE_MARKER = "preprocess_classified.l1cache"
L1_CACHE_INDEX = "index.json"
L1_CACHE_RE = re.compile(r"^l1v_[0-9a-f]{16}(\.\d+\.tmp)?\.gpkg(-wal|-shm|-journal)?$")


def l1_cache_cap_bytes():
    try:
        return int(float(os.environ.get("PREPROCESS_L1_CACHE_GB", "2")) * 1024 ** 3)
    except ValueError:
        return 2 * 1024 ** 3


def l1_cache_key(l1_path, raster_crs):
    return _hash({"v": CACHE_VERSION, "kind": "l1_prepared", "l1": _file_sig(l1_path, "l1"),
                  "crs": pyproj.CRS(raster_crs).to_wkt(), "code": CODE_PRINT})


def _l1_cache_dir():
    """The cache folder (created with a marker); None when it cannot be used."""
    d = L1_CACHE_DIR
    try:
        d.mkdir(parents=True, exist_ok=True)
        m = d / L1_CACHE_MARKER
        if not m.exists():
            if any(True for _ in d.iterdir()):
                return None   # a folder of that name that this tool did not make: leave it alone
            m.write_text("prepared L1 layers of preprocess_classified.py; safe to delete when no run is active\n")
        return d if folder_writable(d) else None
    except OSError:
        return None


def _l1_cache_index(d):
    try:
        return json.loads((d / L1_CACHE_INDEX).read_text()).get("files", {})
    except Exception:
        return {}


def _l1_cache_evict(d, index, keep_name):
    """Delete least recently used prepared layers above the size cap; only files this tool
    created (listed in its index, matching its own name pattern) are ever deleted."""
    cap = l1_cache_cap_bytes()
    names = [n for n in index if L1_CACHE_RE.match(n) and (d / n).exists()]
    total = sum((d / n).stat().st_size for n in names)
    for n in sorted(names, key=lambda n: index[n].get("used", 0)):
        if total <= cap:
            break
        if n == keep_name or time.time() - index[n].get("used", 0) < 3600:
            continue   # in use now, or used within the last hour (perhaps by another run)
        try:
            size = (d / n).stat().st_size
            (d / n).unlink()
            total -= size
            index.pop(n, None)
        except OSError:
            pass       # open in another run (Windows): try again next time
    for n in list(index):
        if not (d / n).exists():
            index.pop(n, None)


def cached_l1_report(l1_path, raster_crs):
    """What was repaired or ignored when this L1 was prepared (from the cache index; {} when unknown)."""
    try:
        d = _l1_cache_dir()
        if d is None:
            return {}
        return _l1_cache_index(d).get(f"l1v_{l1_cache_key(l1_path, raster_crs)}.gpkg", {}).get("report") or {}
    except Exception:
        return {}


def prepare_l1(l1_path, raster_crs, work, workers, cache=True, report=None):
    """Read L1 once, reproject to the raster CRS, make it valid (parallel) and save it spatially
    indexed so that tiles read only their own part. The prepared layer is cached between runs in
    L1_CACHE_DIR (key: L1 file signature + raster CRS), so later report dates with the same L1
    skip this step; without a usable cache folder it goes to <work>/l1_valid.gpkg as before. report
    (dict) receives what was repaired or ignored in L1 (kept in the cache index for later runs)."""
    report = report if report is not None else {}
    dst = Path(work) / "l1_valid.gpkg"
    if dst.exists():
        return dst
    d = _l1_cache_dir() if cache else None
    name = f"l1v_{l1_cache_key(l1_path, raster_crs)}.gpkg" if d else None
    index = _l1_cache_index(d) if d is not None else {}
    if d is not None and (d / name).exists() and isinstance(index.get(name, {}).get("report"), dict):    # (a layer whose
        try:                                       # repairs are not known is prepared again: they must be said)
            index[name]["used"] = time.time()
            report.update(index[name]["report"])
            _write_json(d / L1_CACHE_INDEX, {"files": index})
        except OSError:
            pass
        return d / name
    w = _valid_l1_wkb(l1_path, raster_crs, workers, report)
    if len(w) == 0:
        raise UserError(f"the L1 layer {Path(l1_path).name} has no usable polygons"
                        + (f" ({report_text(report)})" if report_text(report) else ""))
    if d is not None:
        tmp = d / f"{name[:-5]}.{os.getpid()}.tmp.gpkg"
        try:
            if tmp.exists():
                tmp.unlink()
            pyogrio.raw.write(str(tmp), geometry=w, field_data=[], fields=[], geometry_type="Polygon",
                              crs=pyproj.CRS(raster_crs).to_wkt(), driver="GPKG", layer="l1")
            os.replace(tmp, d / name)
            index = _l1_cache_index(d)
            index[name] = {"size": (d / name).stat().st_size, "used": time.time(), "l1": str(Path(l1_path).resolve()),
                           "report": report}
            _l1_cache_evict(d, index, name)
            _write_json(d / L1_CACHE_INDEX, {"files": index})
            return d / name
        except OSError:
            for q in (tmp, Path(str(tmp) + "-wal"), Path(str(tmp) + "-shm")):
                try:
                    if q.exists():
                        q.unlink()
                except OSError:
                    pass
    tmp = Path(work) / "l1_valid.tmp.gpkg"
    if tmp.exists():
        tmp.unlink()
    pyogrio.raw.write(str(tmp), geometry=w, field_data=[], fields=[], geometry_type="Polygon",
                      crs=pyproj.CRS(raster_crs).to_wkt(), driver="GPKG", layer="l1")
    os.replace(tmp, dst)
    return dst


def clip_pieces(comps, l1, tree):
    """explode(comp intersected with the union of its L1 candidates) for each component.
    l1 must be prepared; tree = STRtree(l1)."""
    if len(comps) == 0 or len(l1) == 0:
        return np.array([], dtype=object)
    ci, li = tree.query(comps, predicate="intersects")
    if len(ci) == 0:
        return np.array([], dtype=object)
    inside = shapely.contains(l1[li], comps[ci])
    done = np.zeros(len(comps), dtype=bool)
    done[ci[inside]] = True
    out = [comps[done]]
    order = np.argsort(ci, kind="stable")
    ci, li = ci[order], li[order]
    cuts, starts = np.unique(ci, return_index=True)
    ends = np.append(starts[1:], len(ci))
    keep = ~done[cuts]
    cuts, starts, ends = cuts[keep], starts[keep], ends[keep]
    if len(cuts):
        out.append(polys_only(_clip_batch(comps, l1, li, cuts, starts, ends)))
    return np.concatenate(out)


def _clip_batch(comps, l1, li, cuts, starts, ends):
    """intersection(comp, union of its L1 candidates) for many components in two array calls
    (fewer interpreter round trips: threads scale better). Same GEOS operations, same results."""
    n = ends - starts
    U = np.empty(len(cuts), dtype=object)
    one = n == 1
    U[one] = l1[li[starts[one]]]
    multi = np.flatnonzero(~one)
    try:
        if len(multi):
            m = int(n[multi].max())
            A = np.full((len(multi), m), None, dtype=object)
            for k, j in enumerate(multi):
                A[k, :n[j]] = l1[li[starts[j]:ends[j]]]
            U[multi] = shapely.union_all(A, axis=1)
        return shapely.intersection(comps[cuts], U)
    except shapely.errors.GEOSException:
        pass
    res = np.empty(len(cuts), dtype=object)
    for k, (c, s, e) in enumerate(zip(cuts, starts, ends)):   # one by one, repairing what GEOS rejects
        cand = l1[li[s:e]]
        try:
            u = cand[0] if len(cand) == 1 else shapely.union_all(cand)
            res[k] = shapely.intersection(comps[c], u)
        except shapely.errors.GEOSException:
            u = shapely.union_all(repair(cand))
            res[k] = shapely.intersection(repair(comps[c]), u)
    return res


# ---------------------------------------------------------------- seam merging
def _on_grid(v, step, origin):
    k = np.rint((v - origin) / step)
    return k * step + origin == v


def grid_protected(l1, tf):
    """L1 vertices with a coordinate on a cell-edge line (never removed as seam vertices)."""
    if len(l1) == 0:
        return np.zeros((0, 2))
    xy = shapely.get_coordinates(l1)
    gx, gy = _on_grid(xy[:, 0], tf.a, tf.c), _on_grid(xy[:, 1], tf.e, tf.f)
    return np.unique(xy[gx | gy], axis=0)


def node_cells(src, p, rows, cols):
    """Filtered cane value of the 4 cells around each grid node (row, col): arrays NW, NE, SW, SE.
    Cells outside the raster are not cane. Each node is read as a tiny window, filtered exactly as
    its tile (one-cell halo), so the answer does not depend on tiles or blocks."""
    n = len(rows)
    out = np.zeros((4, n), dtype=bool)
    H, W, z = src.height, src.width, int(bool(p.get("filled")))          # (filled cells: also one cell beyond the raster)
    for k, (r, c) in enumerate(zip(np.asarray(rows).tolist(), np.asarray(cols).tolist())):
        r0, c0, r1, c1 = max(r - 1, -z), max(c - 1, -z), min(r + 1, H + z), min(c + 1, W + z)
        if r0 >= r1 or c0 >= c1:
            continue
        m = tile_cane(src, (r0, c0, r1, c1), p)
        box = np.zeros((2, 2), dtype=bool)
        box[r0 - (r - 1):r1 - (r - 1), c0 - (c - 1):c1 - (c - 1)] = m
        out[:, k] = box[0, 0], box[0, 1], box[1, 0], box[1, 1]
    return out


def make_cane_at(raster, p):
    """node_cells for one raster, opened once per call (thread-safe: nothing is shared)."""
    def cane_at(rows, cols):
        with rasterio.open(str(raster)) as src:
            return node_cells(src, p, rows, cols)
    return cane_at


def _clean_crossings(polys, tf, protected, cane_at=None):
    """Remove vertices that only exist because pieces of two blocks/tiles were unioned.

    1. Where an L1 edge crosses a seam: such a vertex lies on a cell-edge line in one coordinate
       only and the boundary crosses that line there (neither neighbour lies on it). Genuine
       vertices on a cell-edge line (where the boundary turns onto a cane edge) have a neighbour on
       the line.
    2. (with cane_at) A vertex on a grid node in the middle of a straight horizontal or vertical
       edge (both neighbours on the same line): the union of the pieces on both sides of a seam
       leaves it there. It is removed unless the cane cells around the node turn there (then a run
       without seams keeps it too). Such vertices change no shape, but they change the area after
       projection (a straight lon/lat edge is not straight in UTM), so the result would depend on
       the tile size.
    L1 vertices are always kept. Vectorised over all rings; only polygons that lose a vertex are
    rebuilt."""
    polys = np.asarray(polys, dtype=object)
    if len(polys) == 0:
        return polys
    rings, pidx = shapely.get_rings(polys, return_index=True)
    xy, ridx = shapely.get_coordinates(rings, return_index=True)
    closing = np.r_[ridx[1:] != ridx[:-1], True]          # last (repeated) point of each ring
    xy, ridx = xy[~closing], ridx[~closing]
    n = len(xy)
    if n == 0:
        return polys
    start = np.r_[True, ridx[1:] != ridx[:-1]]
    end = np.r_[ridx[1:] != ridx[:-1], True]
    first = np.maximum.accumulate(np.where(start, np.arange(n), 0))
    last = np.minimum.accumulate(np.where(end, np.arange(n), n)[::-1])[::-1]
    prev = np.where(start, last, np.arange(n) - 1)
    nxt = np.where(end, first, np.arange(n) + 1)
    x, y = xy[:, 0], xy[:, 1]
    gx, gy = _on_grid(x, tf.a, tf.c), _on_grid(y, tf.e, tf.f)
    rm = (gx & ~gy & (x[prev] != x) & (x[nxt] != x)) | (gy & ~gx & (y[prev] != y) & (y[nxt] != y))
    if cane_at is not None:
        vert = gx & gy & (x[prev] == x) & (x[nxt] == x)
        horz = gx & gy & (y[prev] == y) & (y[nxt] == y)
        cand = np.flatnonzero(vert | horz)
        if protected and len(cand):
            cand = cand[np.array([(a, b) not in protected for a, b in xy[cand]], dtype=bool)]
        if len(cand):
            cc = np.rint((x[cand] - tf.c) / tf.a).astype(np.int64)
            rr = np.rint((y[cand] - tf.f) / tf.e).astype(np.int64)
            nw, ne, sw, se = cane_at(rr, cc)
            straight = np.where(vert[cand], (nw == sw) & (ne == se), (nw == ne) & (sw == se))
            rm[cand[straight]] = True
    if rm.any() and protected:
        k = np.flatnonzero(rm)
        rm[k] = np.array([(a, b) not in protected for a, b in xy[k]], dtype=bool)
    if not rm.any():
        return polys
    # rebuild all affected polygons in one vectorised call (a ring keeps all its vertices when
    # fewer than 3 would remain); linear in the number of vertices, also for polygons with many holes
    nring = len(rings)
    ring_ok = np.bincount(ridx[~rm], minlength=nring) >= 3
    aff = np.unique(pidx[ridx[rm]])
    ring_aff = np.zeros(nring, dtype=bool)
    ring_aff[np.isin(pidx, aff)] = True
    sel = ring_aff[ridx] & (~rm | ~ring_ok[ridx])
    rid = ridx[sel]
    uring, rnew = np.unique(rid, return_inverse=True)
    lr = shapely.linearrings(xy[sel], indices=rnew)
    _, pnew = np.unique(pidx[uring], return_inverse=True)
    out = polys.copy()
    out[aff] = shapely.polygons(lr, indices=pnew)
    return out


def _spatial_order(geoms):
    b = shapely.bounds(geoms)
    cx, cy = (b[:, 0] + b[:, 2]) / 2, (b[:, 1] + b[:, 3]) / 2
    n = max(1, int(math.sqrt(len(geoms))))
    span = (np.nanmax(cy) - np.nanmin(cy)) or 1.0
    band = np.floor((cy - np.nanmin(cy)) / span * n)
    return np.lexsort((cx, band))


def merge_pieces(geoms, tf, protected=None, workers=1, budget=None, progress=False, cane_at=None):
    """Union pieces that share a boundary segment of positive length (a shared corner does not
    join them), clean seam-crossing vertices, explode. Returns (pieces, number of merged groups)."""
    n = len(geoms)
    if n < 2:
        return geoms, 0
    protected = set(map(tuple, protected)) if protected is not None and len(protected) else set()
    tree = STRtree(geoms)
    a, b = tree.query(geoms, predicate="intersects")
    m = a < b
    a, b = a[m], b[m]
    if len(a):
        if workers > 1 and len(a) > 20000:
            parts = np.array_split(np.arange(len(a)), workers * 4)
            with ThreadPoolExecutor(workers) as ex:
                share = np.concatenate(list(ex.map(
                    lambda ix: relate(geoms[a[ix]], geoms[b[ix]], "****1****"), parts)))
        else:
            share = relate(geoms[a], geoms[b], "****1****")
        a, b = a[share], b[share]
    parent = list(range(n))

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
    order = np.argsort(roots, kind="stable")
    groups = np.split(order, np.flatnonzero(np.diff(roots[order])) + 1)
    single = [g[0] for g in groups if len(g) == 1]
    multi = sorted((g for g in groups if len(g) > 1), key=len, reverse=True)
    out = [geoms[np.array(single, dtype=np.int64)]]
    if not multi:
        return np.concatenate(out), 0
    total, done, last = len(multi), [0], [time.time()]

    def report():
        if progress and time.time() - last[0] > 10:
            print(f"  merge: {done[0]:,} of {total:,} groups unioned", flush=True)
            last[0] = time.time()

    def union_small(gs):
        res = []
        for g in gs:
            res.append(shapely.union_all(geoms[g]))
            done[0] += 1
        return res

    big = [g for g in multi if len(g) > 256]
    small = [g for g in multi if len(g) <= 256]
    res = []
    for g in big:   # one very large output polygon: parallel tree reduction
        nv = int(shapely.get_num_coordinates(geoms[g]).sum())
        if budget and nv * 16 * 8 > budget:
            raise UserError(f"one output polygon is too large for the memory budget ({nv:,} vertices, "
                            f"about {nv * 128 / 1024 ** 3:.1f} GB needed); raise --max-memory-gb")
        cur = geoms[g][_spatial_order(geoms[g])]
        with ThreadPoolExecutor(max(1, workers)) as ex:
            while len(cur) > 1:
                cur = np.array(list(ex.map(shapely.union_all, [cur[i:i + 16] for i in range(0, len(cur), 16)])),
                               dtype=object)
                report()
        res.append(cur[0])
        done[0] += 1
    if small:
        k = max(1, workers * 8)
        if workers > 1 and len(small) > k:
            with ThreadPoolExecutor(workers) as ex:
                futs = [ex.submit(union_small, small[i::k]) for i in range(k)]
                while True:
                    dn, nd = wait(futs, timeout=2)
                    report()
                    if not nd:
                        break
                for f in futs:
                    res.extend(f.result())
        else:
            res.extend(union_small(small))
    merged = polys_only(np.array(res, dtype=object))
    out.append(_clean_crossings(merged, tf, protected, cane_at))
    return np.concatenate(out), total


# ---------------------------------------------------------------- tile work (runs in workers)
def split4(win):
    r0, c0, r1, c1 = win
    rm, cm = (r0 + r1) // 2, (c0 + c1) // 2
    parts = [(r0, c0, rm, cm), (r0, cm, rm, c1), (rm, c0, r1, cm), (rm, cm, r1, c1)]
    return [w for w in parts if w[0] < w[2] and w[1] < w[3]]      # one row or column of cells: 2 parts, one cell: itself


def win_name(win):
    return "{}_{}_{}_{}".format(*win)


def _save(obj, path):
    tmp = str(path) + ".tmp"
    with open(tmp, "wb") as f:
        pickle.dump(obj, f, protocol=4)
    os.replace(tmp, path)


def _load(path):
    with open(path, "rb") as f:
        return pickle.load(f)


def pix_to_world(geoms, tf):
    """Apply the (north-up) raster transform to geometries given in global pixel coordinates."""
    if len(geoms) == 0:
        return geoms
    a, c, e, f = tf.a, tf.c, tf.e, tf.f
    return shapely.transform(geoms, lambda xy: np.column_stack((xy[:, 0] * a + c, xy[:, 1] * e + f)))


def read_cells(src, win, p):
    """(cells with a one-cell halo, slices of the window in them, which sides are raster edges, True for the empty cells)
    of one window, from the band in use (p['band'], default 1). Empty = the no-data value, no number, or left out by the
    mask of the raster (p['mask'], see _seen), or the value the user named (p['nodata']). p['read_nodata'] = the no-data value is the
    cane value and is read as cane. p['filled'] = the file of the border cells that got a class (find_edge_cells): see
    read_filled."""
    if p.get("filled"):
        return read_filled(src, win, p)
    r0, c0, r1, c1 = win
    rows, cols = src.height, src.width
    hr0, hr1, hc0, hc1 = max(r0 - 1, 0), min(r1 + 1, rows), max(c0 - 1, 0), min(c1 + 1, cols)
    band = p.get("band", 1)
    at = Window(hc0, hr0, hc1 - hc0, hr1 - hr0)
    data = src.read(band, window=at)
    empty = _no_data(data, None if p.get("read_nodata") else src.nodatavals[band - 1])
    if p.get("nodata") is not None:
        empty |= data == p["nodata"]
    if p.get("mask"):
        empty |= ~_seen(src, band, at, p["mask"])
    inner = (slice(r0 - hr0, r1 - hr0), slice(c0 - hc0, c1 - hc0))
    return data, inner, (r0 == 0, r1 == rows, c0 == 0, c1 == cols), empty


def read_around(src, win, p):
    """read_cells for a window that may reach one cell beyond the raster: the array goes on to that line (empty cells) on
    every side where the window or its halo reaches it; the sides tell where it does."""
    r0, c0, r1, c1 = win
    rows, cols = src.height, src.width
    h = (max(r0 - 1, -1), max(c0 - 1, -1), min(r1 + 1, rows + 1), min(c1 + 1, cols + 1))
    at = (max(h[0], 0), max(h[1], 0), min(h[2], rows), min(h[3], cols))
    data, _, _, empty = read_cells(src, at, {k: v for k, v in p.items() if k != "filled"})
    a, b = max(at[0] - 1, 0), max(at[1] - 1, 0)                          # (read_cells adds its own halo: it is cut off)
    own = (slice(at[0] - a, at[2] - a), slice(at[1] - b, at[3] - b))
    pad = ((at[0] - h[0], h[2] - at[2]), (at[1] - h[1], h[3] - at[3]))
    return (np.pad(data[own], pad), (slice(r0 - h[0], r1 - h[0]), slice(c0 - h[1], c1 - h[1])),
            (h[0] < 0, h[2] > rows, h[1] < 0, h[3] > cols), np.pad(empty[own], pad, constant_values=True))


@functools.lru_cache(maxsize=2)
def _filled_file(path):
    return np.load(path, mmap_mode="r")


def read_filled(src, win, p):
    """read_around with the classes of the filled border cells in it."""
    data, inner, sides, empty = read_around(src, win, p)
    top, left, wide = win[0] - inner[0].start, win[1] - inner[1].start, src.width + 2
    cells = _filled_file(p["filled"])
    at = cells["at"]
    i, j = (bisect_left(at, (r + 1) * wide) for r in (top, top + data.shape[0]))
    r, c = np.divmod(np.asarray(at[i:j]), wide)
    r, c = r - 1 - top, c - 1 - left
    k = (c >= 0) & (c < data.shape[1])
    data[r[k], c[k]] = cells["class"][i:j][k]
    empty[r[k], c[k]] = False
    return data, inner, sides, empty


def filtered_cane(data, inner, sides, empty, p):
    """The cane cells of a window after the majority filter, from what read_cells gave."""
    def run(a, none, edges):
        return filter_array(a, None, p["cane_value"], p["neighbors"], p["threshold"], edges, empty=none)
    if not p.get("filled"):
        return run(data, empty, sides)[inner]
    # the array holds the line beyond the raster too. A cell at the edge of the raster keeps the edge rule of the filter
    # unless a filled cell lies beside it out there; every other cell, also a filled one, has the ordinary rule
    (h, w), (t, b, le, r) = data.shape, (int(x) for x in sides)
    part = (slice(t, h - b), slice(le, w - r))
    own = run(data[part], empty[part], sides)
    out = np.ones(data.shape, dtype=bool)
    out[part] = False
    beyond = np.pad(out & ~empty, 1)
    if not beyond.any():
        res = np.zeros(data.shape, dtype=bool)
        res[part] = own
        return res[inner]
    res = run(data, empty, (False,) * 4)
    beside = np.zeros(own.shape, dtype=bool)
    for dr, dc in _RING[::2] if p["neighbors"] == 4 else _RING:
        beside |= beyond[1 + dr:1 + dr + h, 1 + dc:1 + dc + w][part]
    edge = np.zeros(own.shape, dtype=bool)
    for side, line in zip((t, b, le, r), (np.s_[0], np.s_[-1], np.s_[:, 0], np.s_[:, -1])):
        if side:
            edge[line] = True
    edge &= ~beside
    res[part][edge] = own[edge]
    return res[inner]


def tile_cane(src, win, p):
    """Filtered cane mask (bool) of one tile window; the filter reads a one-cell halo."""
    data, inner, sides, empty = read_cells(src, win, p)
    if p["do_filter"]:
        cane = filtered_cane(data, inner, sides, empty, p)
    else:
        cane = (data[inner] == p["cane_value"]) & ~empty[inner]
    return np.ascontiguousarray(cane)


def polygonise(mask, r0, c0):
    """4-connected polygons of a bool block, in GLOBAL pixel coordinates (x = column, y = row).
    The GeoJSON rings from rasterio are turned into polygons in one vectorised call."""
    if not mask.any():
        return np.array([], dtype=object)
    shift = rasterio.Affine.translation(c0, r0)
    rings, ring_poly = [], []
    for k, (g, _) in enumerate(features.shapes(mask.view(np.uint8), mask=mask, transform=shift, connectivity=4)):
        for r in g["coordinates"]:
            rings.append(r)
            ring_poly.append(k)
    lens = np.fromiter((len(r) for r in rings), dtype=np.int64, count=len(rings))
    xy = np.array([c for r in rings for c in r], dtype=float)
    lr = shapely.linearrings(xy, indices=np.repeat(np.arange(len(rings)), lens))
    return np.asarray(shapely.polygons(lr, indices=np.asarray(ring_poly)), dtype=object)


def around(win, rows, cols):
    """A window, one cell larger on every side where it ends at the edge of the raster."""
    r0, c0, r1, c1 = win
    return r0 - (r0 == 0), c0 - (c0 == 0), r1 + (r1 == rows), c1 + (c1 == cols)


def _block_lines(a, b):
    return [a] + [k for k in range((a // BLOCK + 1) * BLOCK, b, BLOCK)] + [b]


def _touches_sides(geoms, tf, win, rows, cols):
    """Pieces whose bounds reach an inner side (not a raster edge) of the window."""
    r0, c0, r1, c1 = win
    b = shapely.bounds(geoms)
    hit = np.zeros(len(geoms), dtype=bool)
    for col, inner in ((c0, c0 > 0), (c1, c1 < cols)):
        if inner:
            x = col * tf.a + tf.c
            hit |= (b[:, 0] <= x) & (x <= b[:, 2])
    for row, inner in ((r0, r0 > 0), (r1, r1 < rows)):
        if inner:
            y = row * tf.e + tf.f
            hit |= (b[:, 1] <= y) & (y <= b[:, 3])
    return hit


def tile_pieces(src, win, p, l1):
    """(pieces, edge flags, protected vertices) of one tile: filter, block polygonising,
    clipping and in-tile merging across block seams."""
    r0, c0, r1, c1 = win
    rows, cols, tf = src.height, src.width, src.transform
    rl, cl = _block_lines(r0, r1), _block_lines(c0, c1)
    if p.get("filled"):                          # a tile at the edge of the raster has the filled cells beyond it
        r0, c0, r1, c1 = win = around(win, rows, cols)
        rl[0], rl[-1], cl[0], cl[-1] = r0, r1, c0, c1
    cane = tile_cane(src, win, p)
    if not cane.any() or len(l1) == 0:
        return np.array([], dtype=object), np.zeros(0, bool), np.zeros((0, 2))
    shapely.prepare(l1)
    tree = STRtree(l1)
    fin, seam = [], []
    for i in range(len(rl) - 1):
        for j in range(len(cl) - 1):
            if _STOP.is_set():
                raise TileStopped()
            bw = (rl[i], cl[j], rl[i + 1], cl[j + 1])
            sub = cane[bw[0] - r0:bw[2] - r0, bw[1] - c0:bw[3] - c0]
            if not sub.any():
                continue
            pcs = clip_pieces(pix_to_world(polygonise(np.ascontiguousarray(sub), bw[0], bw[1]), tf), l1, tree)
            if len(pcs) == 0:
                continue
            t = _touches_sides(pcs, tf, bw, rows, cols)
            fin.append(pcs[~t])
            seam.append(pcs[t])
    prot = grid_protected(l1, tf)
    seam = np.concatenate(seam) if seam else np.array([], dtype=object)
    if len(seam):
        seam, _ = merge_pieces(seam, tf, prot, 1, cane_at=lambda rr, cc: node_cells(src, p, rr, cc))
    allp = np.concatenate(fin + [seam]) if (fin or len(seam)) else np.array([], dtype=object)
    if len(allp) == 0:
        return allp, np.zeros(0, bool), prot
    return allp, _touches_sides(allp, tf, win, rows, cols), prot


def _empty_result(tiles_dir, win):
    _save({"wkb": np.array([], dtype=object), "protected": np.zeros((0, 2))},
          Path(tiles_dir) / (win_name(win) + ".edge"))
    _save(np.array([], dtype=object), Path(tiles_dir) / (win_name(win) + ".fin"))


def _worker_init():
    """A worker stops when its parent process is gone (no orphans after the parent is killed):
    Linux asks the kernel for a death signal; every system also gets a 2-second watchdog thread."""
    import threading
    parent = os.getppid()
    if sys.platform.startswith("linux"):
        try:
            import ctypes
            import signal
            ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGKILL)   # PR_SET_PDEATHSIG
        except Exception:
            pass

    def watch():
        while True:
            time.sleep(2)
            if (os.name != "nt" and os.getppid() != parent) or _pid_alive(parent) is False:
                os._exit(1)

    threading.Thread(target=watch, daemon=True).start()


def process_tile(task):
    """Worker entry. Returns ('ok', win) or ('memory', win)."""
    try:
        return _process_tile(task)
    except MemoryError:
        return ("memory", tuple(task["win"]))


def _process_tile(task):
    win = tuple(task["win"])
    p = task["params"]
    fails = os.environ.get("PREPROCESS_TEST_MEMFAIL", "").split(",")
    if win_name(win) in fails:
        raise MemoryError("injected test failure")
    if "kill:" + win_name(win) in fails and multiprocessing.parent_process() is not None:
        os._exit(9)   # test hook: simulate a worker process killed by the system
    tiles_dir = task["tiles_dir"]
    if not task["has_l1"]:
        _empty_result(tiles_dir, win)
        return ("ok", win)
    with rasterio.open(task["raster"]) as src:
        l1 = load_l1(task["l1"], None, bbox=task["l1_bbox"], trusted=True)
        pcs, edge, prot = tile_pieces(src, win, p, l1)
    _save({"wkb": to_wkb(pcs[edge]) if len(pcs) else np.array([], dtype=object), "protected": prot},
          Path(tiles_dir) / (win_name(win) + ".edge"))
    _save(to_wkb(pcs[~edge]) if len(pcs) else np.array([], dtype=object),
          Path(tiles_dir) / (win_name(win) + ".fin"))
    return ("ok", win)


# ---------------------------------------------------------------- planning
def probe(raster, params, at):
    """(peak bytes per cell of the numpy/python part, WKB bytes per cane cell) on the densest block."""
    import tracemalloc
    with rasterio.open(str(raster)) as src:
        r0, c0 = at
        h, w = min(BLOCK * 2, src.height - r0), min(BLOCK * 2, src.width - c0)
        if h < 16 or w < 16:
            r0, c0 = max(0, src.height - BLOCK * 2), max(0, src.width - BLOCK * 2)
            h, w = src.height - r0, src.width - c0
        tracemalloc.start()
        try:
            cane = tile_cane(src, (r0, c0, r0 + h, c0 + w), params)
            comps = polygonise(cane[:BLOCK, :BLOCK].copy(), r0, c0)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        ncane = int(cane[:BLOCK, :BLOCK].sum())
        wkb = sum(len(x) for x in to_wkb(comps)) if len(comps) else 0
    return peak / (h * w), (wkb / ncane if ncane else 60.0)


def task_bytes(t, bpc):
    return WORKER_BASE_BYTES + t * t * bpc


def plan_workers(t, bpc, budget, cores, workers=None):
    """Number of workers whose tile tasks (tile edge t) fit the budget; 0 if even one does not."""
    want = workers or cores
    fit = int(budget // task_bytes(t, bpc))
    return min(want, fit)


def make_plan(rows, cols, budget, cores, bpc, workers=None, tile=None):
    """Workers and tile size so that workers x (base + tile cells x bytes per cell) fits the budget."""
    bpc = max(2.0 * bpc, 24.0)   # margin for vector work (GEOS memory is not traced)
    w = workers or cores
    while w > 1 and w * task_bytes(512, bpc) > budget:
        w -= 1
    if tile is None:
        t = int(math.sqrt(max(budget / w - WORKER_BASE_BYTES, 0) / bpc))
        t = min(max(t, 256), 4096)
        t = min(t, max(128, int(math.sqrt(rows * cols / (3 * w)))))   # a few tiles per worker
    else:
        t = int(tile)
    t = max(2, min(t, max(rows, cols)))
    return w, t, bpc


def plan_bpc(bpc, mode="container"):
    """Bytes per tile cell used for planning: container = 2 x the probe (worst case, a kill costs
    the run); desktop = 1.5 x the probe (a shortage only means paging)."""
    return max(2.0 * bpc, 24.0) if mode == "container" else max(1.5 * bpc, 20.0)


def thread_task_bytes(t, bpc_plan):
    """Memory of one tile task (no process base): L1 part, trees, buffers + tile cells."""
    return TASK_BASE_BYTES + t * t * bpc_plan


def choose_layout(total, fit_procs, cores):
    """(processes, threads) for `total` parallel tasks when at most fit_procs processes fit.
    Processes scale best, so as many as fit; the rest of the tasks run as threads. 1 process
    means: threads inside this program (nothing is spawned)."""
    total = max(1, total)
    best = (1, total)
    hi = max(1, min(total, fit_procs, 30 if os.name == "nt" else total))   # Windows: 2 wait handles each, 64 max
    lo = max(1, hi // 2)
    best_used = -1
    for p in range(hi, lo - 1, -1):
        t = max(1, total // p)
        used = p * t
        if used > best_used:
            best, best_used = (p, t), used
    return (1, total) if best[0] == 1 else best


def main_overhead(explicit_budget, rss_at_budget):
    """Memory of this (main) program that the worker layout must leave room for: with --max-memory-gb
    (a budget for the whole run) all of it; with the automatic budget (free memory, which already
    excludes what this program held then) only what it grew since."""
    now = process_rss() or 0
    return now if explicit_budget else max(0, now - (rss_at_budget or now))


def plan_layout(rows, cols, budget, cores, bpc_plan, workers=None, tile=None, processes=None, threads=None,
                base=None):
    """Tile size and layout. Returns (processes, threads, tile edge, total parallel tasks).

    total tasks = --workers (or processes x threads, or all cores); the tile is as large as allows a
    few tiles per task, shrunk until all tasks fit the budget as threads of ONE process; then as
    many worker processes as the rest of the budget holds (base bytes each, default the measured
    WORKER_BASE_BYTES): P x base + P x T x task <= budget, fewer processes and more threads when
    the budget is small."""
    base = base or WORKER_BASE_BYTES
    if processes and threads:
        total = processes * threads
    elif workers:
        total = workers
    elif processes:
        total = processes * max(1, cores // processes)
    elif threads:
        total = threads * max(1, cores // threads)
    else:
        total = cores
    total = max(1, total)
    if tile is None:
        t = min(4096, max(128, int(math.sqrt(rows * cols / (3 * total)))))   # a few tiles per task
        t = max(t, min(256, max(rows, cols)))
        while t > 256 and total * thread_task_bytes(t, bpc_plan) > budget:
            t = max(256, int(t * 0.9))
        if not (workers or processes or threads):
            while total > 1 and total * thread_task_bytes(t, bpc_plan) > budget:
                total -= 1
    else:
        t = int(tile)
    t = max(2, min(t, max(rows, cols)))
    fit = int(max(0, budget - total * thread_task_bytes(t, bpc_plan)) // base)
    if processes and threads:
        p, th = processes, threads
    elif processes:
        p, th = processes, max(1, -(-total // processes))
    elif threads:
        p, th = max(1, -(-total // threads)), threads
    else:
        p, th = choose_layout(total, fit if fit >= 2 else 1, max(cores, total))
        total = min(total, p * th)
    return p, th, t, total


def tile_windows(rows, cols, t):
    nr, nc = max(1, math.ceil(rows / t)), max(1, math.ceil(cols / t))
    rb = np.linspace(0, rows, nr + 1).astype(int)
    cb = np.linspace(0, cols, nc + 1).astype(int)
    return [(int(rb[i]), int(cb[j]), int(rb[i + 1]), int(cb[j + 1])) for i in range(nr) for j in range(nc)]


def tile_l1_flags(wins, tf, l1_valid):
    """Per tile: (has any L1 polygon, bbox padded by one cell) using bounds only (no geometry read)."""
    _, _, lb = l1_info(l1_valid)
    lb = lb[np.isfinite(lb).all(axis=1)]
    boxes, flags = [], []
    tree = STRtree(shapely.box(lb[:, 0], lb[:, 1], lb[:, 2], lb[:, 3])) if len(lb) else None
    for r0, c0, r1, c1 in wins:
        xa, xb = tf.c + (c0 - 1) * tf.a, tf.c + (c1 + 1) * tf.a
        ya, yb = tf.f + (r0 - 1) * tf.e, tf.f + (r1 + 1) * tf.e
        bx = (min(xa, xb), min(ya, yb), max(xa, xb), max(ya, yb))
        boxes.append(bx)
        flags.append(bool(tree is not None and len(tree.query(shapely.box(*bx)))))
    return flags, boxes


# ---------------------------------------------------------------- work folder
def _is_ours(name):
    return name in ("manifest.json", "manifest.json.tmp", "merged.bin", "merged.bin.tmp", "l1_valid.gpkg",
                    "l1_valid.gpkg-wal", "l1_valid.gpkg-shm", "l1_valid.tmp.gpkg", "l1_valid.tmp.gpkg-wal",
                    "l1_valid.tmp.gpkg-shm", EDGE_FILE, EDGE_FILE + ".tmp")


def open_work(work):
    """Create the work folder with its marker; refuse a folder of that name that is not ours."""
    work = Path(work)
    if work.exists():
        if not (work / MARKER).exists():
            raise UserError(f"the folder {work} already exists and was not made by this script. "
                            f"Rename or move it, or choose another output name.")
        return
    work.mkdir(parents=True)
    (work / MARKER).write_text("work folder of preprocess_classified.py; safe to delete when no run is active\n")


def clean_work(work, keep_lock=True, remove_folder=False):
    """Delete only this script's own files inside a marked work folder."""
    work = Path(work)
    if not (work / MARKER).exists():
        return
    td = work / "tiles"
    if td.is_dir():
        for f in list(td.iterdir()):
            if f.is_file() and _TILE_RE.match(f.name):
                f.unlink()
        try:
            td.rmdir()
        except OSError:
            pass
    for f in list(work.iterdir()):
        if f.is_file() and _is_ours(f.name):
            f.unlink()
    if remove_folder:
        if not keep_lock and (work / LOCK).exists():
            (work / LOCK).unlink()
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


def _started_later(old):
    """True when the process with the number in a lock file started after the lock was written: the number was given
    to another program (after a restart of the computer), and the run that made the lock is gone."""
    try:
        wrote = time.mktime(time.strptime(old["started"], "%Y-%m-%d %H:%M:%S"))
        try:
            import psutil
            began = psutil.Process(int(old["pid"])).create_time()
        except ImportError:
            ticks = int(Path(f"/proc/{int(old['pid'])}/stat").read_text().rsplit(")", 1)[1].split()[19])
            boot = next(int(x.split()[1]) for x in Path("/proc/stat").read_text().splitlines() if x.startswith("btime"))
            began = boot + ticks / os.sysconf("SC_CLK_TCK")
        return began > wrote + 2
    except Exception:
        return False


LOCK_WAIT = 3                   # seconds an empty lock file counts as one that is just being made


@contextlib.contextmanager
def _one_at_a_time():
    """Only one run of this computer at a time looks at a lock and takes over a dead one (else two runs find the same dead
    lock, and the second deletes the new lock of the first). The system frees this by itself when a run ends."""
    fh = None
    try:
        fh = open(Path(tempfile.gettempdir()) / "harvest_tools.guard", "a+b")
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(fh, fcntl.LOCK_EX)
    except Exception:
        pass                                             # (the lock itself is still made in one step)
    try:
        yield
    finally:
        if fh:
            fh.close()


def _new_lock(p, info):
    """Make the lock file with its text in one step: no other run ever sees it empty. False = there is one already."""
    tmp = p.with_name(f".{_hash(p.name)[:8]}_{_temp_mark()}_{threading.get_ident()}.tmp")
    try:
        tmp.write_text(json.dumps(info))
        os.link(tmp, p)
        return True
    except FileExistsError:
        return False
    except OSError:                                      # a disk without hard links
        try:
            with open(p, "x") as f:
                json.dump(info, f)
            return True
        except FileExistsError:
            return False
    finally:
        tmp.unlink(missing_ok=True)


def acquire_lock(work, name=None, what=None, own=True):
    """Lock a work folder (or, with name, one output file) for this run. The lock of a run that ended early is removed;
    a live run, or a run on another computer (it cannot be asked whether it still lives), stops this one. own = a lock
    of this same process may be taken over (a rerun after an error)."""
    p, host = Path(work) / (name or LOCK), platform.node()
    info = {"pid": os.getpid(), "started": time.strftime("%Y-%m-%d %H:%M:%S"), "host": host}
    begin = time.time()
    while time.time() < begin + 2 * LOCK_WAIT:
        with _one_at_a_time():
            if _new_lock(p, info):
                return p
            try:
                old = json.loads(p.read_text())
                old = old if isinstance(old, dict) and old.get("pid") else None
            except FileNotFoundError:                    # released a moment ago
                continue
            except Exception:
                old = None
            if old is not None or time.time() > begin + LOCK_WAIT:
                old = old or {}
                if old.get("host") and old["host"] != host:
                    raise UserError(f"{what or work} is in use by a run on another computer ({old['host']}, started "
                                    f"{old.get('started', '?')}). Wait for it to finish or choose another output name. If "
                                    f"that run is not alive any more, delete the file {p}")
                mine = old.get("pid") == os.getpid()
                if (mine and not own) or (not mine and _pid_alive(old.get("pid")) is not False and not _started_later(old)):
                    raise UserError(f"another run (process {old.get('pid')}, started {old.get('started', '?')}) "
                                    f"is using {what or work}. Wait for it to finish or choose another output name.")
                try:
                    p.unlink()   # stale lock of a dead run: take it over
                except OSError:
                    pass
                else:
                    if not mine:
                        fixed(f"{'the output' if name else 'the work folder'} {what or Path(work).name} was still locked by "
                              f"a run that ended early", "the lock was removed")
                    if _new_lock(p, info):
                        return p
        time.sleep(0.05)               # an empty lock is just being made by another run, or a dead one cannot be deleted yet
    raise UserError(f"could not lock {what or f'the work folder {work}'}")


def release_lock(lock):
    try:
        if lock and Path(lock).exists() and json.loads(Path(lock).read_text()).get("pid") == os.getpid():
            Path(lock).unlink()
    except Exception:
        pass


_FOREIGN_LOCKS = []   # locks this run holds on work folders of earlier runs whose saved work it reads


def release_foreign_locks():
    while _FOREIGN_LOCKS:
        release_lock(_FOREIGN_LOCKS.pop())


def find_reusable_work(work, key, grid, candidates, key_name="tiles_key", needed=("merged.bin",), marker=None,
                       check=None):
    """A work folder of an earlier run whose saved stage results can be read in place.

    candidates: work folders to look at (the previous run's, or the one this folder reused before).
    A folder counts when it carries the marker, its manifest has the same stage key (same inputs and
    stage settings) and the same grid, and all `needed` files exist; `check(folder, manifest)` may add
    a test. Its lock is taken (released at the end of this run) so that no other run changes it while
    it is read; a folder locked by a live run is skipped. Nothing in that folder is ever changed or
    deleted. Returns the folder or None (then the run works normally)."""
    marker = marker or MARKER
    seen = {Path(work).resolve()}
    todo = [c for c in candidates if c]
    hops = 0
    while todo and hops < 20:
        c = todo.pop(0)
        hops += 1
        try:
            c = Path(c).resolve()
            if c in seen or not (c / marker).exists():
                continue
            seen.add(c)
            man = json.loads((c / "manifest.json").read_text())
            if man.get(key_name) != key or (grid is not None and man.get("grid") != grid):
                continue
            if not all((c / f).exists() for f in needed) or (check and not check(c, man)):
                # a folder that itself read its results from another one: follow that link
                todo[:0] = [man[k] for k in ("reused_from", "overlay_from") if man.get(k)]
                continue
            lock = acquire_lock(c)
        except (OSError, ValueError, UserError):
            continue
        _FOREIGN_LOCKS.append(lock)
        return c
    return None


def _write_json(path, obj):
    """Save a small file in one step. Two runs may save the same record at the same moment, so the name it has for a moment
    is that of this thread; a manifest lies in a locked work folder and keeps the plain name the clean-up knows."""
    own = "" if Path(path).name == "manifest.json" else f".{os.getpid()}_{threading.get_ident()}"
    tmp = Path(f"{path}{own}.tmp")
    try:
        tmp.write_text(json.dumps(obj, indent=1))
        os.replace(tmp, path)
    except BaseException:
        if own:
            tmp.unlink(missing_ok=True)
        raise


# ---------------------------------------------------------------- stages
def _tile_state(tiles_dir, w):
    """'done', 'split' (some sub-tiles saved) or 'todo'."""
    if (tiles_dir / (win_name(w) + ".fin")).exists():
        return "done"
    subs = [(tiles_dir / (win_name(s) + ".fin")).exists() for s in split4(w)]
    if all(subs):
        return "done"
    return "split" if any(subs) else "todo"


def tiles_progress(work):
    """(done, total) tiles of a work folder, read from its manifest."""
    try:
        man = json.loads((Path(work) / "manifest.json").read_text())
        wins = tile_windows(man["grid"][0], man["grid"][1], man["tile"])
        if (Path(work) / "merged.bin").exists():
            return len(wins), len(wins)
        td = Path(work) / "tiles"
        return sum(1 for w in wins if _tile_state(td, w) == "done"), len(wins)
    except Exception:
        return 0, 0


def _make_pool(n):
    return ProcessPoolExecutor(max_workers=n, mp_context=multiprocessing.get_context("spawn"),
                               initializer=_worker_init)


def _kill_pool(ex):
    """Stop a pool now: cancel queued tasks and terminate its worker processes."""
    if ex is None:
        return
    procs = list(getattr(ex, "_processes", {}).values())
    try:
        ex.shutdown(wait=False, cancel_futures=True)
    except Exception:
        pass
    for pr in procs:
        try:
            if pr.is_alive():
                pr.terminate()
        except Exception:
            pass
    for pr in procs:
        try:
            pr.join(5)
        except Exception:
            pass


def _run_task_safe(task):
    """process_tile (or the task's own "fn", a module-level function that other tools of this folder pass)
    for a pool thread: ('done', result), ('stopped', None) or ('error', text)."""
    try:
        fn = task.get("fn") if isinstance(task, dict) else None
        return ("done", (fn or process_tile)(task))
    except TileStopped:
        return ("stopped", None)
    except BaseException as e:   # noqa: B902 - reported to the main program, which stops the run
        return ("error", f"{type(e).__name__}: {e}\n{traceback.format_exc()}")


def _pool_worker(conn, threads):
    """Worker process: `threads` threads take tile tasks from this process's own pipe and send
    results back on it. Each thread opens its own raster and L1 part (nothing is shared)."""
    import queue
    _worker_init()
    tasks, lock = queue.Queue(), threading.Lock()

    def run():
        while True:
            item = tasks.get()
            if item is None:
                return
            tid, task = item
            kind, val = _run_task_safe(task)
            with lock:
                conn.send((kind, tid, val))

    ths = [threading.Thread(target=run, daemon=True) for _ in range(threads)]
    for t in ths:
        t.start()
    try:
        while True:
            try:
                item = conn.recv()
            except (EOFError, OSError):
                os._exit(0)
            if item is None:
                break
            tasks.put(item)
    except KeyboardInterrupt:
        os._exit(1)
    for _ in ths:
        tasks.put(None)
    for t in ths:
        t.join()


class TilePool:
    """Runs tile tasks on `procs` spawned worker processes x `threads` threads each.

    procs <= 1: the threads run inside this program (nothing spawned, no pool to rebuild; a tile
    that fails with MemoryError is split as usual and finished tiles are already on disk).
    procs > 1: every process has its own pipe, so the tasks lost with a dead process are known
    exactly and only that process is restarted."""

    def __init__(self, procs, threads, inproc=None):
        import queue
        self.inproc = procs <= 1 if inproc is None else bool(inproc)
        self.threads = max(1, int(threads))
        self.nproc = 1 if self.inproc else int(procs)
        self.capacity = self.nproc * self.threads
        self._tid = 0
        if self.inproc:
            _STOP.clear()
            self._q, self._res = queue.Queue(), queue.Queue()
            self._ths = [threading.Thread(target=self._thread_main, daemon=True) for _ in range(self.threads)]
            for t in self._ths:
                t.start()
        else:
            self._ctx = multiprocessing.get_context("spawn")
            self._slots = [self._start() for _ in range(self.nproc)]

    # ---- in-process threads
    def _thread_main(self):
        while True:
            item = self._q.get()
            if item is None:
                return
            tid, task = item
            kind, val = _run_task_safe(task)
            self._res.put((kind, tid, val))

    # ---- worker processes
    def _start(self):
        a, b = self._ctx.Pipe(duplex=True)
        pr = self._ctx.Process(target=_pool_worker, args=(b, self.threads), daemon=True)
        pr.start()
        b.close()
        return {"proc": pr, "conn": a, "live": set()}

    def submit(self, task):
        """Queue one task; returns its id (a dead process is reported by wait())."""
        self._tid += 1
        tid = self._tid
        if self.inproc:
            self._q.put((tid, task))
            return tid
        slot = min(self._slots, key=lambda s: len(s["live"]))
        slot["live"].add(tid)
        try:
            slot["conn"].send((tid, task))
        except (OSError, EOFError):
            pass   # the process is dead; wait() reports the task as lost
        return tid

    def wait(self, timeout=2.0):
        """Events since the last call: ('done', tid, status), ('error', tid, text) and
        ('lost', [tids], None) for the tasks of a worker process that died."""
        import queue
        from multiprocessing.connection import wait as mp_wait
        ev = []
        if self.inproc:
            try:
                ev.append(self._res.get(timeout=timeout))
                while True:
                    ev.append(self._res.get_nowait())
            except queue.Empty:
                pass
            return ev
        objs = [s["conn"] for s in self._slots] + [s["proc"].sentinel for s in self._slots]
        ready = mp_wait(objs, timeout)
        for k, s in enumerate(self._slots):
            if s["conn"] in ready or s["proc"].sentinel in ready:
                try:
                    while s["conn"].poll():
                        kind, tid, val = s["conn"].recv()
                        s["live"].discard(tid)
                        ev.append((kind, tid, val))
                except (EOFError, OSError):
                    pass
            if not s["proc"].is_alive():
                lost = sorted(s["live"])
                self._close_slot(s)
                self._slots[k] = self._start()
                if lost:
                    ev.append(("lost", lost, None))
        return ev

    def _close_slot(self, s):
        try:
            s["conn"].close()
        except Exception:
            pass
        pr = s["proc"]
        try:
            if pr.is_alive():
                pr.terminate()
            pr.join(5)
        except Exception:
            pass

    def close(self):
        """Stop everything now (also used on Ctrl+C and errors)."""
        if self.inproc:
            _STOP.set()
            for _ in self._ths:
                self._q.put(None)
            end = time.time() + 5
            for t in self._ths:
                t.join(max(0.0, end - time.time()))
            _STOP.clear()
            return
        for s in self._slots:
            try:
                s["conn"].send(None)
            except Exception:
                pass
        for s in self._slots:
            self._close_slot(s)
        self._slots = []


def _hold_new_task(mode, buffer, held_since):
    """True while a new task should wait for free memory. container: below the buffer (strict);
    desktop: below DESKTOP_HOLD_BYTES and never longer than DESKTOP_HOLD_MAX_S."""
    avail = available_memory()
    if mode == "desktop":
        return avail < DESKTOP_HOLD_BYTES and (held_since is None or time.time() - held_since < DESKTOP_HOLD_MAX_S)
    return avail < buffer


def run_tiles(raster, l1_path, work, params, wins, flags, boxes, workers, buffer, presplit=False,
              on_progress=None, procs=None, threads=None, mode="container"):
    """Process all tiles (resumable). workers = parallel tasks; procs x threads = the layout
    (default: `workers` processes x 1 thread, the old behaviour)."""
    tiles_dir = Path(work) / "tiles"
    tiles_dir.mkdir(parents=True, exist_ok=True)
    if procs is None:
        procs, threads = workers, 1
    threads = threads or 1
    fin = lambda w: (tiles_dir / (win_name(w) + ".fin")).exists()  # noqa: E731
    state = [_tile_state(tiles_dir, w) for w in wins]
    todo = [i for i, s in enumerate(state) if s == "todo"]
    split = [i for i, s in enumerate(state) if s == "split"]
    ndone = state.count("done")
    if ndone:
        print(f"resuming: {ndone} of {len(wins)} tiles already done", flush=True)
    if split:
        print(f"resuming: {len(split)} tile(s) were being processed as sub-tiles; their missing sub-tiles follow")
    if on_progress:
        on_progress(f"{ndone} of {len(wins)} tiles done")
    mk = lambda i, w=None: {"raster": str(raster), "l1": str(l1_path), "win": w or wins[i],  # noqa: E731
                            "params": params, "tiles_dir": str(tiles_dir),
                            "has_l1": flags[i], "l1_bbox": boxes[i]}
    if presplit and todo:
        print("a saved tile does not fit today's memory budget: remaining tiles are processed as 4 sub-tiles")
        split += todo
        todo = []
    queue_, fails = deque(todo), {}
    total, finished, last = len(todo), 0, time.time()
    workers = max(1, min(workers, procs * threads))
    pool = None
    try:
        if queue_:
            pool = TilePool(procs, threads)
        live, held, held_since = {}, 0.0, None
        while queue_ or live:
            while queue_ and len(live) < workers:
                if live and _hold_new_task(mode, buffer, held_since):   # others need the RAM: wait
                    held_since = held_since or time.time()
                    if time.time() - held > 30:
                        print("  waiting: free memory is low", flush=True)
                        held = time.time()
                    break
                held_since = None
                i = queue_.popleft()
                live[pool.submit(mk(i))] = i
            for kind, tid, val in pool.wait(2.0):
                if kind == "lost":
                    lost_i = [live.pop(t) for t in tid if t in live]
                    lost = [i for i in lost_i if not fin(wins[i])]
                    finished += len(lost_i) - len(lost)
                    for i in lost:
                        fails[i] = fails.get(i, 0) + 1
                    again = [i for i in lost if fails[i] < 2]
                    split += [i for i in lost if fails[i] >= 2]
                    queue_ = deque(again + list(queue_))
                    print(f"a worker process died (probably out of memory): it is restarted; "
                          f"{len(again)} tile(s) are retried", flush=True)
                    continue
                if tid not in live:
                    continue
                i = live.pop(tid)
                if kind == "error":
                    raise RuntimeError(f"tile {win_name(wins[i])} failed: {val}")
                if kind == "stopped":
                    raise KeyboardInterrupt
                if val[0] == "memory":
                    split.append(i)
                finished += 1
            if time.time() - last > 10:
                print(f"  tiles {finished}/{total}", flush=True)
                if on_progress:
                    on_progress(f"{ndone + finished} of {len(wins)} tiles done")
                last = time.time()
    finally:
        if pool is not None:
            pool.close()
    subs = [(i, s) for i in dict.fromkeys(split) for s in split4(wins[i]) if not fin(s)]
    if subs:
        print(f"{len(subs)} sub-tile(s) of {len(set(split))} tile(s) are processed one at a time")
        pool = None
        try:
            for i, s in subs:
                st = "memory"
                for _attempt in (1, 2):
                    if pool is None:   # one worker process, or this program when no processes are used
                        pool = TilePool(1, 1, inproc=procs <= 1)
                    pool.submit(mk(i, s))
                    res = []
                    while not res:
                        res = pool.wait(2.0)
                    kind, _, val = res[0]
                    if kind == "done":
                        st = val[0]
                        break
                    if kind == "error":
                        raise RuntimeError(f"tile {win_name(s)} failed: {val}")
                    if kind == "stopped":
                        raise KeyboardInterrupt
                    pool.close()   # lost: the process died; one more try in a fresh process
                    pool = None
                if st != "ok":
                    raise UserError(f"tile {win_name(s)} does not fit in memory even when split; free memory, "
                                    "raise --max-memory-gb, or close other programs")
        finally:
            if pool is not None:
                pool.close()
    return tiles_dir


def tidy_tiles(tiles_dir, wins, rows, cols):
    """Drop stale files (sub-tiles of a finished parent, .edge without .fin) and check coverage."""
    tiles_dir = Path(tiles_dir)
    for w in wins:
        if (tiles_dir / (win_name(w) + ".fin")).exists():
            for s in split4(w):
                if s == tuple(w):                          # a tile of one cell is its own part
                    continue
                for ext in (".fin", ".edge"):
                    q = tiles_dir / (win_name(s) + ext)
                    if q.exists():
                        q.unlink()
    for f in list(tiles_dir.iterdir()):
        if f.name.endswith(".edge") and not (tiles_dir / (f.name[:-5] + ".fin")).exists():
            f.unlink()
    cover = 0
    for f in tiles_dir.iterdir():
        if f.name.endswith(".fin"):
            r0, c0, r1, c1 = (int(x) for x in f.name[:-4].split("_"))
            cover += (r1 - r0) * (c1 - c0)
    if cover != rows * cols:
        raise RuntimeError("tile files do not cover the raster exactly; delete the work folder and rerun")


def merge_stage(work, tiles_dir, tf, workers, budget, raster=None, params=None):
    """Union the seam pieces of neighbouring tiles (shared edges only) and save everything
    (tile pieces + merged seam pieces, raster CRS) in ONE file merged.bin (a stream of chunks)."""
    work, tiles_dir = Path(work), Path(tiles_dir)
    names = sorted(f.name[:-4] for f in tiles_dir.iterdir() if f.name.endswith(".fin"))
    nbytes = sum((tiles_dir / (n + ".edge")).stat().st_size for n in names if (tiles_dir / (n + ".edge")).exists())
    if budget and nbytes * 6 > budget:
        raise UserError(f"the pieces on tile seams need about {nbytes * 6 / 1024 ** 3:.1f} GB to merge, more than "
                        f"the memory budget; raise --max-memory-gb or use larger tiles (--tile-size)")
    parts, prot = [], []
    for n in names:
        q = tiles_dir / (n + ".edge")
        if q.exists():
            d = _load(q)
            if len(d["wkb"]):
                parts.append(shapely.from_wkb(d["wkb"]))
            if len(d["protected"]):
                prot.append(d["protected"])
    G = np.concatenate(parts) if parts else np.array([], dtype=object)
    P = np.unique(np.concatenate(prot), axis=0) if prot else np.zeros((0, 2))
    stats = {"n_raw": int(len(G)), "n_groups": 0}
    seam = np.array([], dtype=object)
    if len(G):
        cane_at = make_cane_at(raster, params) if raster is not None else None
        seam, stats["n_groups"] = merge_pieces(G, tf, P, workers, budget, progress=True, cane_at=cane_at)
    del G, parts
    tmp = work / "merged.bin.tmp"
    n = 0
    with open(tmp, "wb") as fh:
        for nm in names:
            w = _load(tiles_dir / (nm + ".fin"))
            if len(w):
                pickle.dump(w, fh, protocol=4)
                n += len(w)
        if len(seam):
            pickle.dump(to_wkb(seam), fh, protocol=4)
            n += len(seam)
    os.replace(tmp, work / "merged.bin")
    stats["n_pieces"] = n
    return stats


def _iter_chunks(path):
    with open(path, "rb") as fh:
        while True:
            try:
                yield pickle.load(fh)
            except EOFError:
                return


def install_output(tmp, out):
    """Swap the finished temporary output set in place of `out` (all old sidecars are removed).
    Returns (path written, note). If the swap fails, the old output is restored and the new
    result is kept under another name."""
    out, exts = Path(out), out_exts(out)
    new = {e: q for e, q in file_set(tmp, exts).items() if q.exists()}
    old = {e: q for e, q in file_set(out, exts).items() if q.exists()}
    dst = file_set(out, exts)
    aside = file_set(temp_output(out, "old"), exts)

    def keep_alt(err):
        alt = beside(out, stamp=True)
        altp = file_set(alt, exts)
        for e, q in new.items():
            os.replace(q, altp[e])
        return alt, (f"could not replace {out.name} ({err}); is it open in ArcMap/QGIS? "
                     f"The old file is unchanged and the new result is saved as {alt}")

    moved = []
    try:
        for e, q in old.items():
            os.replace(q, aside[e])
            moved.append(e)
    except OSError as err:
        for e in moved:
            os.replace(aside[e], old[e])
        return keep_alt(err)
    placed = []
    try:
        for e, q in new.items():
            os.replace(q, dst[e])
            placed.append(e)
    except OSError as err:
        for e in placed:
            os.replace(dst[e], new[e])
        for e in moved:
            os.replace(aside[e], old[e])
        return keep_alt(err)
    note = None
    for e in moved:
        try:
            aside[e].unlink()
        except OSError:
            note = f"old copy {aside[e].name} could not be deleted (in use?); delete it later"
    return out, note


class TooLarge(Exception):
    """The result does not fit in a shapefile (raised with its size so far); nothing was put in place."""


def project_safe(g, m2, src_crs, area_crs, workers, rep):
    """Polygons in EPSG:4326 on the same ground. The projection moves corners by rounding amounts; a polygon that
    touches itself can then cross itself, and the plain repair of the crossing can lose ground. Where the area after
    that repair differs from the area before (m2), the polygon is made again (densify + fix_projected, as in Tool 2);
    all others are written as they are. Returns (polygons, m2 of each)."""
    g4 = project_geoms(g, src_crs, 4326, workers)
    bad = np.flatnonzero(~shapely.is_valid(g4))
    if len(bad) == 0:
        return g4, m2
    now = area_m2(repair(g4[bad], workers), 4326, area_crs, workers)
    lost = bad[np.abs(now - m2[bad]) > NOISE_M2 + 1e-6 * m2[bad]]
    if len(lost) == 0:
        return g4, m2
    src, one = densify(g[lost], src_crs), {}
    new, row, nm2 = fix_projected(project_geoms(src, src_crs, 4326, workers), src, np.arange(len(lost)), m2[lost], src_crs,
                                  area_crs, workers, one, orig=g[lost])
    add_report(rep, one)
    rep["reprojected"] = rep.get("reprojected", 0) + len(lost)
    keep = np.setdiff1d(np.arange(len(g)), lost)
    order = np.argsort(np.concatenate([keep, lost[row]]), kind="stable")
    return np.concatenate([g4[keep], new])[order], np.concatenate([m2[keep], nm2])[order]


def final_stage(merged, out, raster_crs, utm_crs, min_acres, keep_slivers, workers, batch=200_000, unit=None):
    """Areas, noise and sliver removal, projection to EPSG:4326 and writing (temporary name, then swap).
    Slivers are compared in acres (min_acres is the physical size); the area field is written in the unit."""
    out = Path(out)
    unit = get_unit(unit)
    tmp = temp_output(out)
    driver = driver_of(out)
    layer = None if driver == "ESRI Shapefile" else out.stem
    buf_w, buf_a, n_buf = [], [], 0
    st = {"count": 0, "acres": 0.0, "acres_exact": 0.0, "acres_all": 0.0, "sn": 0, "sa": 0.0, "noise": 0, "na": 0.0,
          "first": True, "unit": unit.key, "col_sum": 0.0, "repairs": {}, "acres_kept": 0.0}
    size = 0                                               # bytes written so far (a shapefile ends at 2 GB)

    def flush():
        nonlocal buf_w, buf_a, n_buf, size
        if not n_buf:
            return
        w, a = np.concatenate(buf_w), np.concatenate(buf_a)
        size += sum(map(len, w))
        if driver == "ESRI Shapefile" and size > SHP_LIMIT:
            raise TooLarge(size)
        write_vector(tmp, w, [np.full(len(w), PREDICTED, dtype="int32"), a], ["predicted", unit.field],
                     driver, layer, not st["first"])
        st["first"] = False
        buf_w, buf_a, n_buf = [], [], 0

    def process(wkbs):
        nonlocal buf_w, buf_a, n_buf
        g = shapely.from_wkb(np.concatenate(wkbs))
        m2 = area_m2(g, raster_crs, utm_crs, workers)
        st["acres_all"] += float(m2.sum()) / ACRE_M2       # every piece, before any removal (exact)
        ok = m2 >= NOISE_M2
        st["noise"] += int((~ok).sum())
        st["na"] += float(m2[~ok].sum()) / ACRE_M2
        g, area, m2 = g[ok], m2[ok] / ACRE_M2, m2[ok]
        if not keep_slivers:
            keep = area >= min_acres
            st["sn"] += int((~keep).sum())
            st["sa"] += float(area[~keep].sum())
            g, area, m2 = g[keep], area[keep], m2[keep]
        if len(g) == 0:
            return
        st["acres_kept"] += float(area.sum())
        if pyproj.CRS(raster_crs) != pyproj.CRS(4326):
            g, m2 = project_safe(g, m2, raster_crs, utm_crs, workers, st["repairs"])
            area = m2 / ACRE_M2
        g2, rows, changed = gate(g, None, st["repairs"])    # the features exactly as they are written
        if changed.any() or len(g2) != len(g):
            area, m2 = area[rows], m2[rows]
            if changed.any():
                m2[changed] = area_m2(g2[changed], "EPSG:4326", utm_crs, workers)
                area[changed] = m2[changed] / ACRE_M2
            ok = m2 >= NOISE_M2
            if not ok.all():
                st["repairs"]["collapsed"] = st["repairs"].get("collapsed", 0) + int((~ok).sum())
            g, area, m2 = g2[ok], area[ok], m2[ok]
            if len(g) == 0:
                return
        a_ac = np.round(area, 3)
        a = a_ac if unit.key == "acres" else np.round(m2 / unit.m2, unit.decimals)
        buf_w.append(to_wkb(g))
        buf_a.append(a)
        n_buf += len(a)
        st["count"] += len(a)
        st["acres"] += float(a_ac.sum())                    # = sum of an area_ac column (acres, 3 decimals)
        st["col_sum"] += float(a.sum())                     # = sum of the written area column
        st["acres_exact"] += float(area.sum())
        if n_buf >= batch:
            flush()

    group, n_group, b_group = [], 0, 0
    for wkb in _iter_chunks(merged):   # groups of at most 100,000 pieces or about 32 MB of WKB (memory)
        for k in range(0, len(wkb), 20_000):
            part = wkb[k:k + 20_000]
            group.append(part)
            n_group += len(part)
            b_group += sum(map(len, part))
            if n_group >= 100_000 or b_group >= FINAL_GROUP_BYTES:
                process(group)
                group, n_group, b_group = [], 0, 0
    if group:
        process(group)
    flush()
    if st["first"]:   # nothing to write: create an empty layer
        write_vector(tmp, np.array([], dtype=object), [np.zeros(0, dtype="int32"), np.zeros(0)],
                     ["predicted", unit.field], driver, layer, False)
    finish_vector(tmp, driver)
    n_read = feature_count(tmp)
    if n_read != st["count"]:
        raise RuntimeError(f"output check failed: wrote {st['count']} polygons but the file has {n_read}")
    st["geom"], more = finish_checked(tmp, driver, layer, utm_crs, unit, st["repairs"])      # the saved file, read back
    for n, ac, col, exact in more.values():
        st["count"] += n
        st["acres"] += ac
        st["col_sum"] += col
        st["acres_exact"] += exact
    st["acres_saved"] = st["geom"].get("acres")             # measured in the file that was read back
    if st["repairs"].get("reprojected"):
        d = from_acres(st["acres_saved"] - st["acres_kept"], unit)
        k = st["repairs"]["reprojected"]
        fixed(f"{plural(k, 'shape')} crossed {'itself' if k == 1 else 'themselves'} after the projection to degrees",
              f"made again on the same ground, difference {area_text(d, unit)} {unit.text}")
    written, note = install_output(tmp, out)
    return st, written, note


# ---------------------------------------------------------------- last run / cache keys
STATE_ENV = "HARVEST_TOOLS_STATE_DIR"
_NOTED = set()


def _record_places(script_file, kind, home_dir):
    """(record next to the script, home-folder fallback record, script folder)."""
    script_dir = Path(script_file).resolve().parent
    env = os.environ.get(STATE_ENV)
    base = Path(env) if env else script_dir / ".harvest_tools"
    return base / f"last_run_{kind}.json", Path.home() / home_dir / "last_run.json", script_dir


def last_run_home(script_file):
    """The folder this script's last-run memory belongs to (shown on the previous-run screen)."""
    env = os.environ.get(STATE_ENV)
    return Path(env) if env else Path(script_file).resolve().parent


def _hide_folder(d):
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.kernel32.SetFileAttributesW(str(d), 2)     # 2 = hidden
        except Exception:
            pass


def save_record(script_file, kind, home_dir, info):
    """Save a last-run record next to the script, found out by really writing it (a network drive may say
    "writable" and still refuse). On an OSError the old home-folder record is used instead, with one note
    per run. The record holds the script folder, so a fallback record is only ever read back by a script of
    the same folder. Never fails the run."""
    primary, home, script_dir = _record_places(script_file, kind, home_dir)
    info = dict(info, script_dir=str(script_dir))
    try:
        new = not primary.parent.exists()
        primary.parent.mkdir(parents=True, exist_ok=True)
        if new:
            _hide_folder(primary.parent)
        _write_json(primary, info)
        return
    except OSError:
        pass
    except Exception:
        return
    if kind not in _NOTED:
        _NOTED.add(kind)
        print(f"NOTE: cannot save the last-run record next to the script ({primary.parent.parent}); "
              f"using {home} instead.")
    try:
        home.parent.mkdir(parents=True, exist_ok=True)
        _write_json(home, info)
    except Exception:
        pass


def load_record(script_file, kind, home_dir):
    """The record next to the script; else the home fallback record when this same script folder wrote it
    (old records without a script folder never match); else None."""
    primary, home, script_dir = _record_places(script_file, kind, home_dir)
    try:
        return json.loads(primary.read_text())
    except Exception:
        pass
    try:
        d = json.loads(home.read_text())
        return d if d.get("script_dir") == str(script_dir) else None
    except Exception:
        return None


def last_run_file():
    """The record next to the script (where it is saved when that works)."""
    return _record_places(__file__, "preprocess", ".preprocess_classified")[0]


def save_last_run(info):
    save_record(__file__, "preprocess", ".preprocess_classified", info)


def load_last_run():
    d = load_record(__file__, "preprocess", ".preprocess_classified")
    return d if d and d.get("raster") and d.get("l1") and d.get("out") else None


def _hash(obj):
    """Short hash of a cache key. A unit of acres is left out, so keys written before units existed
    (always acres) still match."""
    if isinstance(obj, dict) and obj.get("unit") == ACRES.key:
        obj = {k: v for k, v in obj.items() if k != "unit"}
    return hashlib.sha1(json.dumps(obj, sort_keys=True).encode()).hexdigest()[:16]


def _sig_paths(path, kind):
    p = Path(path)
    if kind == "l1":
        return list(file_set(p, L1_SIG.get(p.suffix.lower(), (p.suffix,))).values())
    extra = [Path(str(p) + s) for s in (".aux.xml", ".ovr", ".msk")]
    extra += list(file_set(p, (".tfw", ".tifw", ".wld", ".prj")).values())
    return [p] + extra


def _content_whole(path):
    """Hash of a whole layer file: some programs give every file the same date, and a few changed classes in a table keep
    its size and lie between the pieces of _content_sample. Kept for the file as it is (about 1 s per GB)."""
    try:
        st = os.stat(path)
        key = (str(path), st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino)
        if key not in _WHOLE:
            h = hashlib.sha1()
            with open(path, "rb") as f:
                while b := f.read(1 << 22):
                    h.update(b)
            _WHOLE[key] = h.hexdigest()[:16]
        return _WHOLE[key]
    except OSError:
        return ""


_WHOLE = {}


def _content_sample(path, n=16, size=4096):
    """Hash of 16 small pieces spread over the file (the whole file when it is small): a file that
    was replaced by other content with the same size and modification time is still noticed.
    Costs 16 short reads, also for very large rasters."""
    h = hashlib.sha1()
    try:
        total = os.path.getsize(path)
        with open(path, "rb") as f:
            if total <= n * size:
                h.update(f.read())
            else:
                for k in range(n):
                    f.seek((total - size) * k // (n - 1))
                    h.update(f.read(size))
    except OSError:
        return ""
    return h.hexdigest()[:16]


def _file_sig(path, kind="raster"):
    """Signature of an input file and its sidecars: [name, size, modification time, content sample]."""
    files = []
    for q in _sig_paths(path, kind):
        if q.exists():
            st = os.stat(q)
            files.append([q.name, st.st_size, st.st_mtime_ns, _content_sample(q) if kind == "raster" else _content_whole(q)])
    sig = {"path": str(Path(original(path)).resolve()), "files": files}
    if layer_kw(path):
        sig["layer"] = layer_kw(path)["layer"]
    key = _layer_key(path)                      # the same file read in another way is another input
    if key in _CRS_FIX or key in _SWAP:
        sig["read_as"] = [pyproj.CRS(_CRS_FIX[key]).to_string()[:60] if key in _CRS_FIX else None, key in _SWAP]
    return sig


def stage_keys(raster, l1_path, out, utm_crs, a, cells=None):
    """Cache keys. tiles+merge depend on inputs, cane value and majority setting only; final on
    projection, sliver setting and output. cells = the checksum of all cells of the raster (check_raster): a few changed
    rows can lie between the pieces of _content_sample."""
    t = {"version": CACHE_VERSION, "code": CODE_PRINT, "raster": _file_sig(raster, "raster"), "l1": _file_sig(l1_path, "l1"),
         "cane_value": a["cane_value"], "majority": bool(a["do_filter"]), "block": BLOCK,
         "edge_cells": not a.get("keep_edge_gaps")}
    if cells:
        t["raster"]["files"][0][3] = cells
    if a["do_filter"]:
        t.update(neighbors=a["neighbors"], threshold=a["threshold"])
    t.update({k: a[k] for k in ("band", "read_nodata", "mask") if a.get(k)})       # only for a raster that needed a fix
    if a.get("nodata") is not None:
        t["nodata"] = a["nodata"]
    f = {"version": CACHE_VERSION, "code": CODE_PRINT, "epsg": utm_crs.to_epsg() or utm_crs.to_wkt(),
         "slivers": not a["keep_slivers"], "min_acres": None if a["keep_slivers"] else a["min_acres"],
         "out": str(Path(out).resolve()), "unit": get_unit(a.get("unit")).key}
    return t, f


FINAL_KEY_NAMES = {"epsg": "projection", "slivers": "sliver removal", "min_acres": "sliver size", "out": "output file",
                   "unit": "unit"}
KEY_DEFAULTS = {"unit": ACRES.key}      # settings missing in keys of older runs
SIZE_KEYS = ("min_acres", "sliver_acres")   # sizes held in acres, shown in the run's unit
TILE_KEY_NAMES = {"raster": "raster file", "l1": "L1 file", "cane_value": "cane value", "majority": "majority filter",
                  "neighbors": "number of neighbours", "threshold": "majority threshold", "block": "block size",
                  "band": "raster band", "read_nodata": "no-data value read as cane", "mask": "mask of the raster",
                  "nodata": "value read as no image", "edge_cells": "border cells without a class filled"}


def _is_file_sig(v):
    return (isinstance(v, dict) and isinstance(v.get("path"), str) and isinstance(v.get("files"), list)
            and all(isinstance(f, list) and len(f) == 4 for f in v["files"]))


def _file_state(f, precise=False):
    """'12.3 MB, saved 2026-11-20 10:00:01' from a signature entry [name, size, mtime_ns]
    (precise: with milliseconds, for two states that differ by less than a second)."""
    when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(f[2] // 10 ** 9))
    if precise:
        when += f".{f[2] // 10 ** 6 % 1000:03d}"
    return f"{human_size(f[1])}, saved {when}"


def _setting_text(v):
    if isinstance(v, bool):
        return "yes" if v else "no"
    return "not set" if v is None else str(v)


def explain_changes(old, new, names=None):
    """Why saved work does not match: (made_by_older_version, [plain sentences]).

    Older version: the cache version or the program text differs, or a file signature has an old format. A changed input
    file is named with its old and new size and time; a changed setting as 'name (old -> new)'. A
    setting missing in an older key takes its default (unit: acres); sizes are shown in the new unit."""
    names = names or TILE_KEY_NAMES
    if not isinstance(old, dict) or any(old.get(k) != new.get(k) for k in ("version", "code")):
        return True, []
    file_keys = [k for k in new if _is_file_sig(new[k])]
    if any(k in old and not _is_file_sig(old[k]) for k in file_keys):
        return True, []
    out, settings = [], []
    for k in file_keys:
        o, n = old.get(k), new[k]
        if o == n or o is None:
            continue
        label = names.get(k, k)
        if o["path"] != n["path"]:
            out.append(f"A different {label} is used (before: {o['path']}; now: {n['path']}).")
            continue
        if o.get("layer") != n.get("layer"):
            out.append(f"A different layer of the {label} is used (before: {o.get('layer') or 'the first'}; "
                       f"now: {n.get('layer') or 'the first'}).")
            continue
        of, nf = {f[0]: f for f in o["files"]}, {f[0]: f for f in n["files"]}
        main = Path(n["path"]).name
        added = [m for m in sorted(nf) if m not in of]
        removed = [m for m in sorted(of) if m not in nf]
        changed = [m for m in sorted(set(of) & set(nf)) if of[m] != nf[m]]
        if len(added) + len(removed) + len(changed) == 0:
            continue
        if len(added) + len(removed) + len(changed) > 1:      # a shapefile: one line for the layer
            parts = [f"{what} {' '.join(Path(m).suffix or m for m in names_)}" for what, names_ in
                     (("changed", changed), ("added", added), ("removed", removed)) if names_]
            line = f"The {label} {main} was modified since the last run ({'; '.join(parts)}"
            if main in changed and of[main][:3] != nf[main][:3]:
                line += f"; {main} before: {_file_state(of[main])}, now: {_file_state(nf[main])}"
            out.append(line + ").")
            continue
        for name in added:
            out.append(f"The file {name} ({label}) was added since the last run.")
        for name in removed:
            out.append(f"The file {name} ({label}) was removed since the last run.")
        for name in changed:
            if of[name][:3] == nf[name][:3]:
                out.append(f"The file {name} ({label}) has other content than at the last run (same size and "
                           f"time: {_file_state(nf[name])}).")
            else:
                exact = _file_state(of[name]) == _file_state(nf[name])
                out.append(f"The file {name} ({label}) was modified since the last run "
                           f"(before: {_file_state(of[name], exact)}; now: {_file_state(nf[name], exact)}).")
    unit = unit_of_record(new)
    for k in sorted(set(old) | set(new)):
        o, v = old.get(k, KEY_DEFAULTS.get(k)), new.get(k, KEY_DEFAULTS.get(k))
        if k in file_keys or k == "version" or o == v:
            continue
        if k in SIZE_KEYS and unit.key != ACRES.key:
            o, v = (size_in_unit(x, unit) if isinstance(x, (int, float)) and not isinstance(x, bool) else x
                    for x in (o, v))
        settings.append(f"{names.get(k, k)} ({_setting_text(o)} -> {_setting_text(v)})")
    if settings:
        out.append("Setting changed: " + ", ".join(settings) + ".")
    return False, out


def describe_changes(old, new, names=None):
    """explain_changes as one line of text."""
    older, why = explain_changes(old, new, names)
    return "This work folder was made by an older version of the tool." if older else " ".join(why)


SAVE_WITH_CRS = ("Save that layer again with its real coordinate system (in QGIS: Layer > Set CRS of Layer, then Export > "
                 "Save Features As)")


def resolve_area_crs(utm, raster_crs, bounds, allow_non_utm=False, say=True):
    """Area CRS from a CRS / text / None (auto). Raises UserError for unusable choices. say = print the WARNING about a
    zone far from the data."""
    if raster_crs is not None and pyproj.CRS(raster_crs).is_geographic and not (-90.001 <= bounds[1] and bounds[3] <= 90.001):
        raise UserError((_OPEN[0] if _OPEN else "the coordinates of the data are metres, but their coordinate system says degrees") +
                        f". {SAVE_WITH_CRS}")
    if utm is None or (isinstance(utm, str) and not utm.strip()):
        opts = utm_options(raster_crs, bounds)
        if not opts:
            raise UserError("the data cross the 180 degree meridian, so no UTM zone can be suggested; "
                            "give the projection explicitly (--utm EPSG:xxxxx)")
        return opts[0][0]
    if isinstance(utm, str):
        clat = data_centre(raster_crs, bounds)[1]
        crs, hint = parse_crs_msg(utm, clat >= 0, None)
        if crs is None:
            raise UserError(f"projection '{utm}': {hint}")
    else:
        crs = pyproj.CRS(utm)
        if not crs.is_projected or any(abs(ax.unit_conversion_factor - 1.0) > 1e-9 for ax in crs.axis_info):
            raise UserError(f"projection {crs.name} is not a projected CRS in metres; choose a UTM zone")
    is_utm, far = area_crs_notes(crs, raster_crs, bounds)
    if not is_utm and not allow_non_utm:
        raise UserError(f"{crs.name} (EPSG:{crs.to_epsg()}) is not a UTM zone. {NON_UTM_NOTE} "
                        f"Add --allow-non-utm to use it anyway.")
    if far and say:
        warn(far, once=True)
    return crs


def estimate_disk(cane_cells, wkb_per_cane, l1_path):
    l1b = sum(q.stat().st_size for q in _sig_paths(l1_path, "l1") if q.exists())
    return int(cane_cells * wkb_per_cane * 3.5 + 2 * l1b + 50 * 1024 ** 2)


# ---------------------------------------------------------------- Tool 1: checks of the raster
MAX_CLASSES = 30               # more different values than this: an image, not a class map
MAX_VALUES = 1000              # counting stops here
LAND_WARN = 0.001              # share of L1 without image from which there is a WARNING (below it a NOTE)
EDGE_EPS = 1e-6                # of a cell: a border of L1 nearer than this is on the line (rounding of coordinates)
LAND_NOTE_ACRES = 0.2          # less land than this is not worth a line
CANE_LOSS_WARN = 0.10          # share of the cane removed by filter and minimum size from which there is a WARNING
CHECK_THREADS = 6              # threads of the raster checks: more were not faster and need more memory


def raster_warning(text):
    warn(text)


def _opens_as_raster(path):
    try:
        with rasterio.open(str(path)) as src:
            return src.count > 0
    except Exception:
        return False


def _opens_as_layer(path):
    try:
        return len(pyogrio.list_layers(str(path))) > 0
    except Exception:
        return False


def right_way_round(raster, l1_path):
    """(raster, L1), exchanged when the L1 path is a raster and the raster path is a vector file."""
    r, v = Path(raster), Path(l1_path)
    if v.suffix.lower() in VECTOR_EXTS or r.suffix.lower() not in VECTOR_EXTS + (".zip",):
        return raster, l1_path
    if _opens_as_raster(v) and not _opens_as_raster(r) and _opens_as_layer(r):
        fixed("the raster and the L1 layer were exchanged", f"{v.name} is used as the raster and {r.name} as L1")
        return l1_path, raster
    return raster, l1_path


def _false_label(crs, bounds):
    """Why the coordinate system of the raster cannot be true for its coordinates ('' = it can)."""
    c = pyproj.CRS(crs)
    if not c.is_geographic and not c.is_projected:
        return "has a coordinate system without a place on the earth"
    if c.is_geographic and (min(bounds[0], bounds[2]) < -360 or max(bounds[0], bounds[2]) > 360
                            or min(bounds[1], bounds[3]) < -90.001 or max(bounds[1], bounds[3]) > 90.001):
        return "says it is in degrees, but its coordinates are not degrees"
    if c.is_projected and _is_degrees((min(bounds[0], bounds[2]), min(bounds[1], bounds[3]),
                                       max(bounds[0], bounds[2]), max(bounds[1], bounds[3]))):
        return f"says it is in {c.name}, but its coordinates are degrees"
    return ""


def raster_crs(raster, l1_path, crs, bounds):
    """The coordinate system of the raster. When it has none, or one that cannot be true for its coordinates: the reading that puts it on
    L1, WGS 84 (degrees, the UTM zone of L1 or the one zone that fits an L1 in degrees), the projection of L1, or the older datum of L1
    (_two_readings: FIXED, or a WARNING that names both). UserError when it lies on L1 in no reading.
    When it says another UTM zone than L1 and only one of the two can be true: the zone of L1 (raster_zone)."""
    why = _false_label(crs, bounds) if crs is not None else "has no coordinate system"
    if not why:
        return raster_zone(crs, bounds, l1_path)
    name, how = Path(raster).name, "Give the raster its coordinate system (in QGIS: Raster > Projections > Assign Projection)."
    rb = (min(bounds[0], bounds[2]), min(bounds[1], bounds[3]), max(bounds[0], bounds[2]), max(bounds[1], bounds[3]))
    fids, b = vector_bounds(l1_path)
    b = np.asarray(b, dtype=float).T.reshape(-1, 4)
    ok = np.isfinite(b).all(axis=1)
    lb = (float(b[ok, 0].min()), float(b[ok, 1].min()), float(b[ok, 2].max()), float(b[ok, 3].max())) if ok.any() else None
    lcrs = vector_crs(l1_path)
    if lb and not _is_degrees(lb) and _is_degrees(_swap_box(lb)) and (not lcrs or pyproj.CRS(lcrs).is_geographic):
        b, lb = b[:, [1, 0, 3, 2]], _swap_box(lb)                                # (settle_crs says for L1 what is done here)
    if not lcrs and lb and _is_degrees(lb):
        lcrs = pyproj.CRS(4326).to_wkt()
    elif not lcrs and lb and _is_degrees(rb):
        zone = _near_zones({"path": Path(l1_path), "what": "L1", "b": b, "raw": lb},
                           [{"path": None, "what": "raster", "crs": pyproj.CRS(4326).to_wkt(), "raw": rb, "box": rb}])
        lcrs = zone[0].to_wkt() if zone else None
    if not lcrs:
        raise UserError(f"the raster {name} {why}, and L1 has none either. {how}" if crs is None else
                        f"the raster {name} {why}, and L1 has no coordinate system that could be used. {how}")
    l1 = {"path": Path(l1_path), "what": "L1", "crs": lcrs, "fids": np.asarray(fids), "b": b, "raw": lb, "box": lonlat_box(lcrs, lb) if lb else None}
    r = {"path": None, "what": "raster", "name": name, "raw": rb}
    if l1["box"] is not None:
        if _is_degrees(rb):
            fits = [pyproj.CRS(4326)]
        else:
            fits = _metre_systems([l1]) or _near_zones(r, [l1]) or _zones_there([l1])
        for c in fits:
            taken, line = _two_readings(r, c, [l1])
            if taken is None and _on(r, c, l1) > 0:
                taken, line = c, ("fixed", f"{crs_label(c)} {'of L1 ' if c == pyproj.CRS(lcrs) else ''}is used, it puts the raster on L1")
            if taken is not None and _on(r, taken, l1) > 0:
                if line[0] == "warn":
                    warn(line[1] if crs is None else line[1].replace("it has no coordinate system", f"it {why}"), once=True)
                else:
                    fixed(f"the raster {name} {why}", line[1])
                    other = _other_datum(taken, rb, l1) if taken is c and _same_in(c, rb, l1)[0] is None else None
                    if other:
                        warn(f"the place of the raster {name} is not certain: {other.replace('this layer', 'this raster')}. Look at the result "
                             f"once on a map, or give the raster its own coordinate system", once=True)
                return rasterio.crs.CRS.from_user_input(taken)
    where = f" (x from {rb[0]:,.0f} to {rb[2]:,.0f}, y from {rb[1]:,.0f} to {rb[3]:,.0f})" if crs is not None else ""
    raise UserError(f"the raster {name} {why}{where}, and with the coordinate system of L1 ({crs_label(lcrs)}) it does not lie on L1. {how}")


def _count_values(v, found):
    """Add the number of cells per value of a 1-D array to the dict; False when it holds decimals."""
    if v.dtype.kind == "f":
        if not np.isfinite(v).all() or (v != np.rint(v)).any():
            return False
    if len(v) == 0 or len(found) > MAX_VALUES:
        return True
    lo, hi = int(v.min()), int(v.max())
    if hi - lo < 1 << 20:
        n = np.bincount((v if lo == 0 and v.dtype == np.uint8 else v.astype(np.int64) - lo))
        vals = np.flatnonzero(n)
        n, vals = n[vals], vals + lo
    else:
        vals, n = np.unique(v, return_counts=True)
    for x, k in zip(vals.tolist(), n.tolist()):
        found[int(x)] = found.get(int(x), 0) + int(k)
    return True


def read_classes(raster, cane_value, workers, mask=None):
    """One pass over the raster in threads. Per band: the values with their number of cells ('values', without empty
    cells), 'all' (the same with the no-data value), 'nan' (cells that are no number), 'decimals' (range as text, or None),
    'empty' (no-data cells), 'masked' (those the mask of the raster leaves out; mask = see _seen; default: when the file has one
    that is no transparency band), 'cane' (cells with the cane value, also when
    that is the no-data value), 'nodata', 'whole' (the type holds whole numbers only), 'last' (rows up to the last one with a
    cell that is not 0), 'sum' (checksum of the cells and the mask) and 'densest' = the BLOCK x BLOCK window with the most cane (for the probe)."""
    with rasterio.open(str(raster)) as src:
        rows, cols, nb, nod = src.height, src.width, src.count, src.nodatavals
        cell_bytes, kinds = sum(np.dtype(t).itemsize for t in src.dtypes), [np.dtype(t).kind for t in src.dtypes]
        if mask is None:
            mask = MaskFlags.per_dataset in src.mask_flag_enums[0] and MaskFlags.alpha not in src.mask_flag_enums[0]
    h = max(BLOCK, min(4096, (4 * 1024 ** 2) // max(cols * nb, 1) // BLOCK * BLOCK))
    threads = max(1, min(workers, CHECK_THREADS, 256 * 1024 ** 2 // (h * cols * cell_bytes)))

    def part(r):
        n, res = min(h, rows - r), []
        with rasterio.open(str(raster)) as src:
            seen = _seen(src, 1, Window(0, r, cols, n), mask) if mask else None
            also = zlib.crc32(np.packbits(seen)) if mask else 0
            for b in range(nb):
                a = src.read(b + 1, window=Window(0, r, cols, n))
                m, best, total = a == cane_value, (-1, 0, 0), 0
                if mask:
                    m &= seen
                for k in range(0, n, BLOCK):
                    s = np.add.reduceat(m[k:k + BLOCK].sum(axis=0), np.arange(0, cols, BLOCK))
                    total += int(s.sum())
                    j = int(s.argmax())
                    if s[j] > best[0]:
                        best = (int(s[j]), r + k, j * BLOCK)
                found, decimals, v = {}, None, a[seen] if mask else a.ravel()
                masked = empty = a.size - v.size
                for k in range(0, len(v), 1 << 20):
                    w = v[k:k + (1 << 20)]
                    if w.dtype.kind == "f":
                        nan = np.isnan(w)
                        if nan.any():
                            empty += int(nan.sum())
                            w = w[~nan]
                    if not _count_values(w, found) and decimals is None:
                        decimals = (float(w.min()), float(w.max()))
                k = n
                while k and not a[k - 1].any():
                    k -= 1
                res.append((found, decimals, empty, total, best, masked, zlib.crc32(a, also), r + k if k else 0))
        return res

    with ThreadPoolExecutor(threads) as ex:
        parts = list(ex.map(part, range(0, rows, h)))
    out = []
    for b in range(nb):
        q = [p[b] for p in parts]
        values = {}
        for found, *_ in q:
            for x, k in found.items():
                values[x] = values.get(x, 0) + k
        dec = [d for _, d, *_ in q if d]
        empty, every = sum(p[2] for p in q), dict(values)
        nan = empty - sum(p[5] for p in q)
        if nod[b] is not None and nod[b] == nod[b] and nod[b] != cane_value:
            empty += values.pop(nod[b], 0)
        best = max((p[4] for p in q), key=lambda x: (x[0], -x[1], -x[2]))
        out.append({"cells": rows * cols, "values": values, "all": every, "nan": nan, "empty": empty, "cane": sum(p[3] for p in q), "nodata": nod[b],
                    "masked": sum(p[5] for p in q), "decimals": (min(d[0] for d in dec), max(d[1] for d in dec)) if dec else None,
                    "densest": (best[1], best[2]), "sum": _hash([p[6] for p in q]),
                    "whole": kinds[b] in "iu", "last": max(p[7] for p in q)})
    return out


def _seen(src, band, window, mask):
    """True for the cells that the mask of the raster (mask = True) or its transparency band (mask = its number) shows; a negative
    number: that both of them show."""
    if mask is True:
        return src.read_masks(band, window=window) != 0
    seen = src.read(abs(mask), window=window) > 0
    return seen & (src.read_masks(band, window=window) != 0) if mask < 0 else seen


def _is_class_map(band):
    return band["decimals"] is None and len(band["values"]) <= MAX_CLASSES


def _transparency(raster, bands):
    """(index of the transparency band or None, index of a band that is only marked as one or None). Value 0 (or less) of such a
    band = no image, every other one = image, also a partly transparent one. The fourth of four byte bands is marked by the file
    format itself: it counts only when it is a true mask, 0 and 255. A first band that is marked counts when another band has cane."""
    with rasterio.open(str(raster)) as src:
        kinds, types = src.colorinterp, src.dtypes
    for i, k in enumerate(kinds):
        if k != rasterio.enums.ColorInterp.alpha or not i and not any(_is_class_map(y) and y["cane"] for y in bands[1:]):
            continue
        if set(types) == {"uint8"} and len(types) == 4 and not {255} <= set(bands[i]["all"]) <= {0, 255}:
            return None, i
        return i, None
    return None, None


def _own_mask(raster):
    """True when a raster has a mask of its own (a mask file or a mask inside it) that is not its transparency band."""
    with rasterio.open(str(raster)) as src:
        return MaskFlags.per_dataset in src.mask_flag_enums[0] and MaskFlags.alpha not in src.mask_flag_enums[0]


def _cut_cell(raster, bands, b):
    """The first empty row (from 1) when one single cell of a band is no whole number and the raster is empty from there to its
    end: a copy that was cut inside that cell. Else None."""
    end, bad = _empty_end(raster, bands, b), 0
    if end is None:
        return None
    with rasterio.open(str(raster)) as src:
        for r in range(0, end, BLOCK):
            a = src.read(b + 1, window=Window(0, r, src.width, min(BLOCK, end - r)))
            bad += int(np.count_nonzero(a != np.rint(a)) - np.count_nonzero(np.isnan(a)))
            if bad > 1:
                return None
    return end + 1 if bad == 1 else None


def _empty_end(raster, bands, b):
    """The first row (from 0) of the block of whole rows of zeros at the end of an uncompressed raster, or None: the part a
    broken copy never wrote looks like that."""
    with rasterio.open(str(raster)) as src:
        if src.driver not in ("GTiff", "ENVI", "EHdr") or src.compression is not None:
            return None
        one_by_one, rows = src.count > 1 and src.interleaving == Interleaving.band, src.height
    if one_by_one:                                             # the bands after this one stand behind it in the file
        last = 0 if any(x["last"] for x in bands[b + 1:]) else bands[b]["last"]
    else:
        last = max(x["last"] for x in bands)
    return last if 0 < last < rows else None


def choose_band(name, bands, cane_value, usable):
    """The index of the band to read: the first one (usable = the bands without the transparency), whatever else the raster holds,
    unless it has no cell with the cane value (or is an image). Then the only other class map that has it; when there is none or
    more than one, or when it can be a map of valid data (_is_mask), the run stops."""
    f = usable[0]
    first, n = bands[f], f + 1
    good = [i for i in usable[1:] if _is_class_map(bands[i]) and bands[i]["cane"]]
    if _is_class_map(first) and first["cane"]:
        good = [i for i in good if not _is_mask(bands[i])]
        if f:
            fixed(f"band 1 of the raster {name} is its transparency", f"band {n} is used as the class map")
        if good:
            raster_warning(f"the raster has {len(bands)} bands; band {n} is used (bands {', '.join(str(i + 1) for i in [f] + good)} "
                           f"are class maps with the value {cane_value}). If it is the wrong one, save the right band as its own file.")
        elif set(first["values"]) <= {0, 1}:
            other = next((i for i in usable[1:] if bands[i]["whole"] and not _is_mask(bands[i]) and len(bands[i]["values"]) <= 20), None)
            if other is not None:
                raster_warning(f"the raster has {len(bands)} bands; band {n} is used. It has no other values than 0 and 1, and band "
                               f"{other + 1} looks like a class map (values {_some_values(bands[other])}). If band {other + 1} is "
                               f"the class map, save it as its own file and give its cane value with --cane-value.")
        return f
    if len(good) > 1:
        raise UserError(f"the raster {name} has {len(bands)} bands. Band {n} is not a class map with the value "
                        f"{cane_value}, but bands {', '.join(str(i + 1) for i in good)} are. Save the right band as "
                        f"its own file and give that one.")
    if not good or len(bands[good[0]]["values"]) < 2:
        return f                                                # (the run stops and says what the band holds)
    b, holds = good[0], f"the values {_some_values(first)}" if _is_class_map(first) else "an image"
    if _is_mask(bands[b]):
        raise UserError(f"the raster {name} has {len(bands)} bands. Band {n} holds {holds} and no class {cane_value}; band {b + 1} holds only "
                        f"{_some_values(bands[b])}: that can be the cane or only a map of valid data. Save the class band as its own "
                        f"file and give that one, with its cane value (--cane-value).")
    fixed(f"the raster has {len(bands)} bands", f"band {b + 1} is used, the only one that is a class map with the value {cane_value} "
          + (f"(band {n} has no such cell)" if _is_class_map(first) else f"(band {n} is an image)"))
    return b


def _is_mask(band):
    """True when a band has no other values than 0 and 1, or 0 and 255, or one single value: it can be a map of valid data."""
    v = set(band["values"])
    return v <= {0, 1} or v <= {0, 255} or len(v) < 2


def _some_values(band, which="values"):
    v = sorted(band[which])
    return ", ".join(map(str, v[:8])) + (" ..." if len(v) > 8 else "")


def raster_facts(raster):
    """What the header of a raster says about its cells: with other facts the same cells are another input."""
    with rasterio.open(str(raster)) as src:
        return [src.width, src.height, src.count, list(src.dtypes), [repr(v) for v in src.nodatavals], list(src.transform)[:6],
                src.crs.to_wkt() if src.crs else None, [c.name for c in src.colorinterp],
                [sorted(f.name for f in flags) for flags in src.mask_flag_enums]]


def check_raster(raster, cane_value, workers, nodata=None):
    """Is this a class map with cane in it? Chooses the band and decides about a no-data value that is the cane value and
    about the mask of the raster. nodata = a value the user calls "no image". Returns {'fix': settings for the readers ({}
    for a normal raster), 'cells', 'densest', 'empty', 'content': checksum of all cells and of what the
    header says about them, 'end': first row of an end of the raster that holds nothing but 0 (see _empty_end), 'zero': True when the value 0 may mean no image and nothing in the
    file says so}; UserError when no correct result is possible."""
    name = Path(raster).name
    if nodata is not None and nodata == cane_value:
        raise UserError(f"--nodata {nodata} is the cane value: cane and empty cells cannot be the same number")
    try:
        bands = read_classes(raster, cane_value, workers)
        clear, marked = _transparency(raster, bands)
        y = bands[clear] if clear is not None else None
        own = y and _own_mask(raster)                                   # (a mask of the file beside the transparency band)
        if y and (own or y["decimals"] or y["nan"] or min(y["all"]) <= 0):                     # it leaves cells out
            bands = read_classes(raster, cane_value, workers, mask=-(clear + 1) if own else clear + 1)
    except rasterio.errors.RasterioError as e:
        raise UserError(f"the raster {name} cannot be read to the end; the file is damaged or not complete. Copy or make "
                        f"it again ({str(e).splitlines()[0][:150]})")
    fix, b = {}, 0
    if nodata is not None:
        fix["nodata"] = nodata
        if not any(x["values"].get(nodata) or x["nodata"] == nodata for x in bands):
            print(f"NOTE: no cell of the raster has the value {nodata} given with --nodata.")
        for x in bands:
            x["empty"] += x["values"].pop(nodata, 0)
    if len(bands) > 1:
        b = choose_band(name, bands, cane_value, [i for i in range(len(bands)) if i != clear])
    x = bands[b]
    if marked is not None and marked != b:
        raster_warning(f"band {marked + 1} of the raster is marked as transparency but does not look like one (values "
                       f"{_some_values(bands[marked], 'all')}). It is not used: the cells are judged by band {b + 1} alone. If its 0 means no "
                       f"image, save band {b + 1} as its own file with a no-data value there.")
    which = f"the raster {name}" + (f" (band {b + 1} of {len(bands)})" if len(bands) > 1 else "")
    if x["decimals"]:
        cut = _cut_cell(raster, bands, b)
        if cut:
            raise UserError(f"{which} is not complete: it is empty from row {cut:,} on, and the last cell before that is broken. "
                            f"The copy was cut: copy the raster again.")
        raise UserError(f"{which} holds decimal numbers (from {x['decimals'][0]:g} to {x['decimals'][1]:g}). It looks like "
                        f"a probability or an image, not a class map. Give the classified raster.")
    if len(x["values"]) > MAX_CLASSES:
        n = len(x["values"])
        raise UserError(f"{which} holds {'more than ' if n > MAX_VALUES else ''}{min(n, MAX_VALUES):,} different values. It "
                        f"looks like an image, not a class map. Give the classified raster.")
    others = {k: v for k, v in x["values"].items() if k != cane_value}
    hid = f" The cells where band {clear + 1}, the transparency, is 0{' or the mask of the raster hides them' if own else ''} are left out." if clear is not None and x["masked"] else ""
    if not x["cane"]:
        total = sum(others.values())
        if not total:
            raise UserError(f"{which} has only empty (no data) cells.{hid}")
        top = sorted(others.items(), key=lambda q: -q[1])
        also = [i + 1 for i, y in enumerate(bands) if y["cane"] and i != clear and _is_class_map(y)]
        raise UserError(f"{which} has no cell with the value {cane_value}. Values found: "
                        + ", ".join(f"{k} ({pct_text(v, total)} %)" for k, v in top)
                        + f". Say which one is cane with --cane-value.{hid}"
                        + (f" Band {also[0]} has the value {cane_value}: the cane, or only a map of valid data. If it is the "
                           f"class map, save it as its own file." if also else ""))
    if x["nodata"] is not None and x["nodata"] == cane_value:
        if not others:
            raise UserError(f"{which} has only the value {cane_value}, and the raster marks that value as \"no data\". "
                            f"Cane and empty cells cannot be told apart. Save the raster again with another no-data value.")
        fix["read_nodata"] = True
    if b:
        fix["band"] = b + 1
    if x["masked"]:
        fix["mask"] = True if clear is None else -(clear + 1) if own else clear + 1
        if clear == 3 and len(bands) == 4 and raster_facts(raster)[3] == ["uint8"] * 4:           # (marked by the file format, not by the user)
            print(f"NOTE: band 4 of the raster is its transparency: where it is 0 ({pct_text(x['masked'], x['cells'])} % of the cells) there is "
                  f"no image. If band 4 is something else, save band {b + 1} as its own file.")
    with rasterio.open(str(raster)) as src:                             # (a mask that leaves nothing out also says it)
        told = nodata is not None or x["nodata"] is not None or clear is not None or MaskFlags.per_dataset in src.mask_flag_enums[b]
    return {"fix": fix, "cells": x["cane"], "densest": x["densest"], "empty": x["empty"],
            "content": _hash([[y["sum"] for y in bands], raster_facts(raster)]),
            "end": None if 0 in (nodata, x["nodata"]) else _empty_end(raster, bands, b), "zero": not told and cane_value != 0 and bool(x["values"].get(0))}


def l1_edges(l1, tf):
    """The outlines of L1 as edges in cell coordinates (cell centres = whole numbers), sorted by their first row:
    (x0, y0, x1, y1, weight, first row, tallest edge). Shells and holes get opposite weights whatever their direction."""
    rings, of = shapely.get_rings(l1, return_index=True)
    shell = np.r_[True, of[1:] != of[:-1]] if len(of) else np.zeros(0, dtype=bool)
    turn = np.where(shapely.is_ccw(rings) == shell, 1, -1)
    xy, ri = shapely.get_coordinates(rings, return_index=True)
    x, y = (xy[:, 0] - tf.c) / tf.a - 0.5, (xy[:, 1] - tf.f) / tf.e - 0.5
    k = np.flatnonzero((ri[1:] == ri[:-1]) & (np.ceil(y[1:]) != np.ceil(y[:-1])))     # edges that cross a row centre
    lo = np.minimum(y[k], y[k + 1])
    k = k[np.argsort(lo, kind="stable")]
    lo = np.sort(lo)
    w = turn[ri[k]] * np.where(y[k + 1] > y[k], 1, -1)
    return x[k], y[k], x[k + 1], y[k + 1], w, lo, float(np.abs(y[k + 1] - y[k]).max()) if len(k) else 0.0


def cells_in_l1(edges, win):
    """True for the cells of a window whose centre lies in L1 (winding rule: overlapping L1 polygons are one area)."""
    r0, c0, r1, c1 = win
    h, w = r1 - r0, c1 - c0
    i, j = np.searchsorted(edges[5], (r0 - edges[6] - 1, r1))
    x0, y0, x1, y1, s = (v[i:j] for v in edges[:5])
    a = np.clip(np.ceil(np.minimum(y0, y1)), r0, r1).astype(np.int64)
    n = np.clip(np.ceil(np.maximum(y0, y1)), r0, r1).astype(np.int64) - a
    k = n > 0
    x0, y0, x1, y1, s, a, n = (v[k] for v in (x0, y0, x1, y1, s, a, n))
    e = np.repeat(np.arange(len(n)), n)
    row = a[e] + np.arange(len(e)) - np.repeat(np.cumsum(n) - n, n)
    x = x0[e] + (row - y0[e]) * (x1[e] - x0[e]) / (y1[e] - y0[e])
    col = np.clip(np.ceil(x), c0, c1).astype(np.int64) - c0
    at = (row - r0) * (w + 1) + col                          # (the weights of a row add up to 0: the outlines are closed)
    order = np.argsort(at, kind="stable")
    at, turns = at[order], np.cumsum(s[e][order])
    return np.repeat(np.r_[False, turns != 0], np.diff(np.r_[0, at, h * (w + 1)])).reshape(h, w + 1)[:, :w]


def biggest_places(geoms, acres, tf, rows, cols, crs, utm_crs, n=3):
    """The n places with the most acres: [acres, km east, km south] from the top-left corner of the raster. Shapes
    in the same square (about a tenth of the raster wide) are one place."""
    corner = shapely.points([tf.c, tf.c + cols * tf.a], [tf.f, tf.f + rows * tf.e])
    p = np.concatenate([corner, shapely.centroid(geoms)])
    if pyproj.CRS(crs) != utm_crs:
        p = project_geoms(p, crs, utm_crs)
    xy = shapely.get_coordinates(p) / 1000.0
    east, south = xy[2:, 0] - xy[0, 0], xy[0, 1] - xy[2:, 1]
    step = max(np.abs(xy[1] - xy[0]).max() / 10, 0.05)
    _, sq = np.unique(np.column_stack([np.floor(east / step), np.floor(south / step)]), axis=0, return_inverse=True)
    sq = np.ravel(sq)
    a = np.bincount(sq, weights=acres)
    e, s = np.bincount(sq, weights=acres * east) / a, np.bincount(sq, weights=acres * south) / a
    return [[float(a[k]), float(e[k]), float(s[k])] for k in np.argsort(-a, kind="stable")[:n]]


def places_text(places, unit):
    """'Biggest places: 12.3 acres at 1.00 km east, 2.10 km south; ... (from the top-left corner of the raster)'."""
    def way(v, plus, minus):
        return f"{abs(v):.2f} km {plus if v >= 0 else minus}"
    return ("Biggest places: " if len(places) > 1 else "Place: ") + "; ".join(
        f"{area_text(from_acres(a, unit), unit)} {unit.text} at {way(e, 'east', 'west')}, "
        f"{way(s, 'south', 'north')}" for a, e, s in places) + " (from the top-left corner of the raster)"


def _empty_pieces(raster, p, l1, wins, tf, workers):
    """The no-data cells inside L1 as polygons (raster coordinates)."""
    tree, wkb = STRtree(l1), shapely.to_wkb(l1)

    def part(win):
        with rasterio.open(str(raster)) as src:
            _, inner, _, empty = read_cells(src, win, p)
        holes = pix_to_world(polygonise(np.ascontiguousarray(empty[inner]), win[0], win[1]), tf)
        if len(holes) == 0:
            return holes
        # every thread makes its own copy of the L1 shapes of its window: a prepared shape that two threads use at the
        # same time ends the program without a message
        own = np.asarray(shapely.from_wkb(wkb[np.sort(tree.query(shapely.box(*shapely.total_bounds(holes))))]), dtype=object)
        shapely.prepare(own)
        return clip_pieces(holes, own, STRtree(own))
    with ThreadPoolExecutor(workers) as ex:
        parts = [q for q in ex.map(part, wins) if len(q)]
    if not parts:
        return np.array([], dtype=object)
    return merge_pieces(np.concatenate(parts), tf, grid_protected(l1, tf), workers)[0]


def _no_data(a, nodata):
    m = np.isnan(a) if a.dtype.kind == "f" else np.zeros(a.shape, dtype=bool)
    return m | (a == nodata) if nodata is not None else m


def saved_note(old, src_work, name):
    """What the run that made the saved tiles wrote down ('land' it measured, 'l1_repairs'), from its manifest, or None."""
    if src_work is None:
        return (old or {}).get(name)
    try:
        return json.loads((Path(src_work) / "manifest.json").read_text()).get(name)
    except (OSError, ValueError):
        return None


def l1_lines(l1, tf):
    """The outlines of L1 in cell coordinates (cell borders = whole numbers), sorted by their first row: (x0, y0, x1, y1,
    weight as in l1_edges, polygon, first row, tallest line)."""
    rings, of = shapely.get_rings(l1, return_index=True)
    shell = np.r_[True, of[1:] != of[:-1]] if len(of) else np.zeros(0, dtype=bool)
    turn = np.where(shapely.is_ccw(rings) == shell, 1, -1)
    xy, ri = shapely.get_coordinates(rings, return_index=True)
    x, y = (xy[:, 0] - tf.c) / tf.a, (xy[:, 1] - tf.f) / tf.e
    k = np.flatnonzero(ri[1:] == ri[:-1])
    lo = np.minimum(y[k], y[k + 1])
    order = np.argsort(lo, kind="stable")
    k = k[order]
    return x[k], y[k], x[k + 1], y[k + 1], turn[ri[k]], of[ri[k]], lo[order], float(np.abs(y[k + 1] - y[k]).max()) if len(k) else 0.0


def land_in_cells(lines, win, r, c):
    """The share of the cells (r, c) of a window that lies in L1 (0 to 1; polygons that overlap are added up), and True for a cell
    with the outlines of several polygons in it. Exact: the lines are cut at the cell borders; a piece adds the land to its
    right, in its own cell and in all cells after it in the row."""
    def cut(lo, hi, first, last):
        """Which lines (repeated) and which rows / columns between first and last their span lo to hi touches."""
        a = np.clip(np.floor(lo), first, last).astype(np.int64)
        n = np.maximum(np.clip(np.ceil(hi), first, last).astype(np.int64) - a, (a < last) & (hi >= first))
        e = np.repeat(np.arange(len(n)), n)
        return e, a[e] + np.arange(len(e)) - np.repeat(np.cumsum(n) - n, n)
    r0, c0, r1, c1 = win
    w = c1 - c0
    i, j = np.searchsorted(lines[6], (r0 - lines[7] - 1, r1))
    x0, y0, x1, y1, s, of = (v[i:j] for v in lines[:6])
    k = (np.maximum(y0, y1) >= r0) & (np.minimum(x0, x1) < c1)
    x0, y0, x1, y1, s, of = (v[k] for v in (x0, y0, x1, y1, s, of))
    e, row = cut(np.minimum(y0, y1), np.maximum(y0, y1), r0, r1)
    x0, y0, x1, y1, s, of = (v[e] for v in (x0, y0, x1, y1, s, of))
    ya, yb = np.clip(y0, row, row + 1), np.clip(y1, row, row + 1)
    slope = np.divide(x1 - x0, y1 - y0, out=np.zeros(len(e)), where=y1 != y0)
    flat = y1 == y0
    xa = np.where(ya == y0, x0, x0 + (ya - y0) * slope)
    xb = np.where(flat | (yb == y1), x1, x0 + (yb - y0) * slope)
    e, col = cut(np.minimum(xa, xb), np.maximum(np.maximum(xa, xb), c0 - 1), c0 - 1, c1)     # (column c0 - 1: all left of the window)
    xa, xb, row, dy, of = xa[e], xb[e], row[e], (yb - ya)[e] * s[e], of[e]
    left = np.where(col < c0, -np.inf, col)
    ua, ub = np.clip(xa, left, col + 1), np.clip(xb, left, col + 1)
    dy = dy * np.divide(ub - ua, xb - xa, out=np.ones(len(e)), where=xb != xa)
    at = (row - r0) * (w + 1) + col - c0 + 1
    order = np.argsort(at, kind="stable")
    at, dy, of = at[order], dy[order], of[order]
    own = np.where(col < c0, 0.0, col + 1 - (ua + ub) / 2)[order] * dy
    several = at[1:][(at[1:] == at[:-1]) & (of[1:] != of[:-1])]
    after, own = np.r_[0.0, np.cumsum(dy)], np.r_[0.0, np.cumsum(own)]
    cell = r * (w + 1) + c + 1
    a, b = np.searchsorted(at, cell), np.searchsorted(at, cell, "right")
    return np.abs(after[a] - after[np.searchsorted(at, r * (w + 1))] + own[b] - own[a]), np.isin(cell, several)


def find_edge_cells(raster, l1_valid, crs, utm_crs, tf, rows, cols, params, workers, path, gaps=True):
    """The cells at the border of L1 that lost their class because the raster was clipped along L1: empty (or one cell beyond
    the raster), a part of the cell inside L1, the centre not. Each takes the class of the cells beside it that have one in the
    raster and their centre in L1: cane when more of the (up to four) cells at its sides are cane than not, else the most
    frequent other class (the smallest number when equal); the cells at its corners decide when no side has one, and without
    those it stays empty. Writes the cells to `path`, sorted ('at' = (row + 1) * (columns + 2) + column + 1, 'class'), and
    returns {'cells', 'cane', 'acres': the land of L1 in those that are cane, 'epsg'}. gaps = the raster has empty cells."""
    l1 = load_l1(l1_valid, crs, trusted=True)
    tree, edges, lines, step, cv = STRtree(l1), l1_edges(l1, tf), l1_lines(l1, tf), 2 * BLOCK, params["cane_value"]

    def shape(r0, c0, r1, c1):                                            # cell lines -> rectangles in raster coordinates
        x, y = (tf.c + c0 * tf.a, tf.c + c1 * tf.a), (tf.f + r0 * tf.e, tf.f + r1 * tf.e)
        return shapely.box(np.minimum(*x), np.minimum(*y), np.maximum(*x), np.maximum(*y))
    if gaps:
        wins = [around((r, c, min(r + step, rows), min(c + step, cols)), rows, cols)
                for r in range(0, rows, step) for c in range(0, cols, step)]
    else:                                                                 # only the line beyond the raster is empty
        wins = [(r, c, r + 1, min(c + step, cols + 1)) for r in (-1, rows) for c in range(-1, cols + 1, step)]
        wins += [(r, c, min(r + step, rows), c + 1) for r in range(0, rows, step) for c in (-1, cols)]
    if wins:
        wins = [wins[k] for k in np.unique(tree.query(shape(*np.array(wins, dtype=float).T))[0])]

    def part(win):
        with rasterio.open(str(raster)) as src:
            data, inner, _, empty = read_around(src, win, params)
        if not empty[inner].any():
            return np.zeros(0, int), np.zeros(0, int), np.zeros(0, data.dtype)
        top, left = win[0] - inner[0].start, win[1] - inner[1].start
        in_l1 = cells_in_l1(edges, (top, left, top + data.shape[0], left + data.shape[1]))
        ok = np.pad(in_l1 & ~empty, 1)
        h, w = data.shape
        near = np.zeros(data.shape, dtype=bool)
        for dr, dc in _RING:
            near |= ok[1 + dr:1 + dr + h, 1 + dc:1 + dc + w]
        r, c = np.nonzero((near & empty)[inner])
        r, c = r + inner[0].start, c + inner[1].start
        # a centre exactly on the border of L1 is not inside: one of four points right beside it is outside
        k = np.flatnonzero(in_l1[r, c])
        if len(k):
            x, y, inside = c[k] + left + 0.5, r[k] + top + 0.5, np.ones(len(k), dtype=bool)
            for dx, dy in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
                p = shapely.points(tf.c + (x + dx * EDGE_EPS) * tf.a, tf.f + (y + dy * EDGE_EPS) * tf.e)
                inside &= np.isin(np.arange(len(k)), tree.query(p, predicate="intersects")[0])
            keep = np.ones(len(r), dtype=bool)
            keep[k[inside]] = False
            r, c = r[keep], c[keep]
        vals, cls, done = np.pad(data, 1), np.zeros(len(r), dtype=data.dtype), np.zeros(len(r), dtype=bool)
        for ring in (_RING[::2], _RING[1::2]):                            # the sides, then the corners
            v = [vals[r + 1 + dr, c + 1 + dc] for dr, dc in ring]
            has = [ok[r + 1 + dr, c + 1 + dc] for dr, dc in ring]
            cane = sum((q & (x == cv)).astype(int) for x, q in zip(v, has))
            best, most, total = np.zeros(len(r), dtype=data.dtype), np.zeros(len(r), dtype=int), sum(q.astype(int) for q in has)
            for x, q in zip(v, has):
                n = np.where(q & (x != cv), sum((q2 & (x2 == x)).astype(int) for x2, q2 in zip(v, has)), 0)
                best = np.where((n > most) | (n == most) & (n > 0) & (x < best), x, best)
                most = np.maximum(n, most)
            cls = np.where(done | (total == 0), cls, np.where(2 * cane > total, np.asarray(cv).astype(data.dtype), best))
            done |= total > 0
        return r + top, c + left, cls

    def share(rows_from):
        """What the cells of one row of windows have of L1 (all windows at once: a line counts for all cells to its right)."""
        q = np.flatnonzero(band == rows_from)
        inside, many = land_in_cells(lines, (rows_from, -1, int(r[q].max()) + 1, cols + 1), r[q] - rows_from, c[q] + 1)
        many = np.flatnonzero(many)
        if len(many):                                                     # L1 polygons may overlap: their land once
            y, x = r[q[many]], c[q[many]]
            cell = shape(y, x, y + 1, x + 1)
            i, j = tree.query(cell, predicate="intersects")
            i, bits = np.r_[i, -1], shapely.intersection(cell[i], l1[j])
            for a, b in zip(*(np.flatnonzero(m) for m in (i[:-1] != np.r_[-1, i[:-2]], i[:-1] != i[1:]))):
                inside[many[i[a]]] = shapely.area(shapely.union_all(bits[a:b + 1])) / abs(tf.a * tf.e)
        return q, inside

    note = {"epsg": utm_crs.to_epsg() or utm_crs.to_wkt(), "cells": 0, "cane": 0, "acres": 0.0}
    with ThreadPoolExecutor(workers) as ex:
        found = list(ex.map(part, wins))
        r, c, cls = (np.concatenate([q[k] for q in found]) if found else np.zeros(0, int) for k in range(3))
        of = np.repeat(np.arange(len(found)), [len(q[0]) for q in found])
        band, inside = np.array([w[0] for w in wins], dtype=int)[of], np.zeros(len(r))
        for q, v in ex.map(share, np.unique(band).tolist()):
            inside[q] = v
    k = inside > EDGE_EPS                                                 # (less is rounding: the border only touches the cell)
    if not k.any():
        return note
    r, c, cls, of, inside = r[k], c[k], cls[k], of[k], inside[k]
    w = np.array(wins, dtype=float)
    boxes = shapely.segmentize(shape(*w.T), max(abs(tf.a), abs(tf.e)) * 32)
    acre = area_m2(boxes, crs, utm_crs, workers) / ACRE_M2 / ((w[:, 2] - w[:, 0]) * (w[:, 3] - w[:, 1]))        # of one cell
    k = cls == cv
    note.update(cells=len(r), cane=int(k.sum()), acres=float((acre[of] * inside)[k].sum()))
    at = (r + 1) * (cols + 2) + c + 1
    cells = np.empty(len(at), dtype=[("at", np.int64), ("class", cls.dtype)])
    order = np.argsort(at)
    cells["at"], cells["class"] = at[order], cls[order]
    _filled_file.cache_clear()
    with open(f"{path}.tmp", "wb") as f:
        np.save(f, cells)
    os.replace(f"{path}.tmp", path)
    return note


def filled_beyond(path, tf, rows, cols):
    """The filled cells that lie beyond the raster, as rectangles in raster coordinates."""
    r, c = np.divmod(np.asarray(_filled_file(path)["at"]), cols + 2)
    r, c = r - 1, c - 1
    k = (r < 0) | (r >= rows) | (c < 0) | (c >= cols)
    x, y = tf.c + c[k] * tf.a, tf.f + r[k] * tf.e
    return shapely.box(np.minimum(x, x + tf.a), np.minimum(y, y + tf.e), np.maximum(x, x + tf.a), np.maximum(y, y + tf.e))


def edge_cells(raster, l1_path, l1_valid, crs, utm_crs, tf, rows, cols, params, unit, workers, budget, work, saved,
               tiles, gaps):
    """find_edge_cells, or what an earlier run with the same tiles wrote down about it, and the FIXED line. Puts the file of the
    cells into params for the readers. tiles = the tiles are still to be made."""
    path = Path(work) / EDGE_FILE
    if not (saved and saved.get("epsg") == (utm_crs.to_epsg() or utm_crs.to_wkt())
            and (path.exists() or not (tiles and saved["cells"]))):
        l1_valid = l1_valid or prepare_l1(l1_path, crs, work, workers)
        with rasterio.open(str(raster)) as src:
            size = np.dtype(src.dtypes[params.get("band", 1) - 1]).itemsize
        threads = max(1, min(workers, CHECK_THREADS, int(budget // (4 * BLOCK * BLOCK * (40 + 12 * size)))))
        saved = find_edge_cells(raster, l1_valid, crs, utm_crs, tf, rows, cols, params, threads, path, gaps)
    if saved["cells"]:
        if path.exists():
            params["filled"] = str(path)
        fixed(f"{plural(saved['cells'], 'cell')} at the border of L1 had no class because the raster was clipped along L1 (their centre "
              f"lies outside L1)", f"each took the class of the cell beside it: {area_text(from_acres(saved['acres'], unit), unit)} "
              f"{unit.text} more remaining cane")
    return saved


def drop_edge_file(work):
    """The tiles are made: the file of the filled cells is not needed any more."""
    _filled_file.cache_clear()
    (Path(work) / EDGE_FILE).unlink(missing_ok=True)


def measure_land(raster, l1_valid, crs, utm_crs, tf, rows, cols, params, workers, gaps=True, zero=False, end=None):
    """What the raster holds inside L1, in acres: 'l1' (L1 itself), 'cane' (cells of the cane value before the
    filter), 'removed' / 'added' (by the filter), 'nodata' (empty cells) and 'outside' (L1 beyond the raster). Cells
    count when their centre lies in L1; empty land is measured from the shapes when that matters. gaps = the raster has
    empty cells. zero = measure the cells of the value 0 too ('zero'); end = first row of an
    empty end of the raster: its land in L1 ('end', 'end_row')."""
    l1 = load_l1(l1_valid, crs, trusted=True)
    step = 2 * BLOCK
    wins = [(r, c, min(r + step, rows), min(c + step, cols)) for r in range(0, rows, step) for c in range(0, cols, step)]
    w = np.array(wins, dtype=float)
    x0, x1, y0, y1 = tf.c + w[:, 1] * tf.a, tf.c + w[:, 3] * tf.a, tf.f + w[:, 0] * tf.e, tf.f + w[:, 2] * tf.e
    boxes = shapely.box(np.minimum(x0, x1), np.minimum(y0, y1), np.maximum(x0, x1), np.maximum(y0, y1))
    touched = np.unique(STRtree(l1).query(boxes)[0])
    wins, boxes, w = [wins[k] for k in touched], boxes[touched], w[touched]
    side = max(abs(tf.a), abs(tf.e)) * 32
    cell = area_m2(shapely.segmentize(boxes, side), crs, utm_crs, workers) / ACRE_M2 / ((w[:, 2] - w[:, 0]) * (w[:, 3] - w[:, 1])) \
        if len(wins) else np.zeros(0)                                                       # acres of one cell, per window
    edges = l1_edges(l1, tf)

    def part(win):
        m = cells_in_l1(edges, win)
        if not m.any():
            return 0, 0, 0, 0, 0, 0, 0
        with rasterio.open(str(raster)) as src:
            data, inner, sides, none = read_cells(src, win, params)
        empty = none[inner]
        cane = (data[inner] == params["cane_value"]) & ~empty & m
        after = filtered_cane(data, inner, sides, none, params) & m if params["do_filter"] else cane
        return tuple(int(np.count_nonzero(q)) for q in (m, cane, cane & ~after, after & ~cane, empty & m,
                                                          (data[inner] == 0) & ~empty & m if zero else np.zeros(0),
                                                          (m & ~empty)[max(end - win[0], 0):] if end is not None else np.zeros(0)))

    with ThreadPoolExecutor(workers) as ex:
        n = np.array(list(ex.map(part, wins)), dtype=float).reshape(-1, 7)
    in_l1, cane, removed, added, empty, zeros, tail = (float((n[:, k] * cell).sum()) for k in range(7))
    land = {"epsg": utm_crs.to_epsg() or utm_crs.to_wkt(), "l1": in_l1, "cane": cane, "removed": removed, "added": added,
            "nodata": empty, "outside": 0.0, **({"zero": zeros} if zero else {}),
            **({"end": tail, "end_row": end + 1} if end is not None else {})}
    xs, ys = sorted((tf.c, tf.c + cols * tf.a)), sorted((tf.f, tf.f + rows * tf.e))
    b = shapely.bounds(l1)
    over = (b[:, 0] < xs[0]) | (b[:, 2] > xs[1]) | (b[:, 1] < ys[0]) | (b[:, 3] > ys[1])
    if over.any():
        away = polys_only(shapely.difference(l1[over], shapely.box(xs[0], ys[0], xs[1], ys[1])))
        if params.get("filled") and len(away):                                       # (the filled cells out there are not empty)
            away = polys_only(shapely.difference(away, shapely.union_all(filled_beyond(params["filled"], tf, rows, cols))))
        if len(away) and float(area_m2(away, crs, utm_crs, workers).sum()) / ACRE_M2 >= LAND_NOTE_ACRES:
            away = polys_only(np.array([shapely.union_all(away)], dtype=object))        # overlapping L1 polygons once
            ac = area_m2(away, crs, utm_crs, workers) / ACRE_M2
            land.update(outside=float(ac.sum()), outside_at=biggest_places(away, ac, tf, rows, cols, crs, utm_crs))
    land["l1"] += land["outside"]
    land["l1_sum_m2"] = float(area_m2(l1, crs, utm_crs, workers).sum())          # (polygon by polygon, overlaps counted twice)
    thin = False
    if gaps and land["l1"] < 0.98 * land["l1_sum_m2"] / ACRE_M2:
        whole = polys_only(np.array([shapely.union_all(l1)], dtype=object))             # (L1 polygons may overlap)
        whole = float(area_m2(whole, crs, utm_crs, workers).sum()) / ACRE_M2
        thin = land["l1"] < 0.98 * whole                       # fields so narrow that they lie between the cell centres
        land["l1"] = whole if thin else land["l1"]
    if thin or empty >= LAND_NOTE_ACRES and empty > LAND_WARN * land["l1"]:
        g = _empty_pieces(raster, params, l1, [x for x, k in zip(wins, n[:, 4]) if k or thin], tf, workers)
        ac = area_m2(g, crs, utm_crs, workers) / ACRE_M2
        land.update(nodata=float(ac.sum()), nodata_at=biggest_places(g, ac, tf, rows, cols, crs, utm_crs) if len(g) else [])
    return land


def check_land(raster, l1_path, l1_valid, crs, utm_crs, tf, rows, cols, params, unit, workers, budget, work,
               saved, gaps=True, zero=False, end=None):
    """measure_land, or its result saved by an earlier run with the same tiles, and the lines about it."""
    if not (saved and saved.get("epsg") == (utm_crs.to_epsg() or utm_crs.to_wkt())):
        own = l1_valid is None
        if own:
            l1_valid = prepare_l1(l1_path, crs, work, workers)
        with rasterio.open(str(raster)) as src:
            size = np.dtype(src.dtypes[params.get("band", 1) - 1]).itemsize
        threads = max(1, min(workers, CHECK_THREADS, int(budget // (4 * BLOCK * BLOCK * (40 + 12 * size)))))
        saved = measure_land(raster, l1_valid, crs, utm_crs, tf, rows, cols, params, threads, gaps, zero, end)
        if own and Path(l1_valid).parent == Path(work):                 # only needed here: the tiles are done
            Path(l1_valid).unlink(missing_ok=True)
    say_land(saved, params, unit)
    return saved


def say_land(land, params, unit):
    def ac(v):
        return f"{area_text(from_acres(v, unit), unit)} {unit.text}"
    if params.get("read_nodata"):
        fixed(f"the raster marks its cane value {params['cane_value']} as \"no data\"",
              f"{params['cane_value']} is read as cane ({ac(land['cane'])} inside L1)")
    share = pct_text(land["outside"], land["l1"])
    if land["outside"] > LAND_WARN * land["l1"]:
        raster_warning(f"{ac(land['outside'])} of L1 ({share} %) lie outside the raster. Tool 2 will count them as "
                       f"harvested. {places_text(land['outside_at'], unit)}.")
    elif land["outside"] >= LAND_NOTE_ACRES:
        print(f"NOTE: {ac(land['outside'])} of L1 ({share} %) lie outside the raster; Tool 2 counts them as harvested.")
    share = pct_text(land["nodata"], land["l1"])
    if land["nodata"] >= LAND_NOTE_ACRES and land["nodata"] > LAND_WARN * land["l1"]:
        raster_warning(f"{ac(land['nodata'])} of L1 ({share} %) have no image data. This land is not cane, so Tool 2 will count "
                       f"it as harvested unless its cloud file covers it. {places_text(land['nodata_at'], unit)}.")
    elif land["nodata"] >= LAND_NOTE_ACRES:
        print(f"NOTE: {ac(land['nodata'])} of L1 ({share} %) have no image data; Tool 2 counts them as harvested.")
    if land.get("end", 0.0) >= LAND_NOTE_ACRES:
        raster_warning(f"the end of the raster is empty from row {land['end_row']:,} on (nothing but the value 0), and {ac(land['end'])} of L1 "
                       f"lie there: they {'count as cane (0 is the cane value)' if params['cane_value'] == 0 else 'are not cane'}. If the copy of the raster was cut, copy it again.")
    if land.get("zero", 0.0) >= LAND_NOTE_ACRES:
        print(f"NOTE: {ac(land['zero'])} of L1 ({pct_text(land['zero'], land['l1'])} %) have the value 0 in the raster, and the "
              f"raster does not say which value means \"no image\". They are read as a class that is not cane. 0 may mean no "
              f"image: if so, say --nodata 0.")


def say_no_cane(s):
    """WARNING when no cane lies in L1, from the shapes themselves (not from the cell centres: thin fields may lie
    between them)."""
    if s.get("land") and not s["land"]["cane"] and not s["count"] + s["sn"] + s["noise"]:
        raster_warning("the raster has cane, but none of it lies inside L1: the result is empty. Check that the raster and "
                       "L1 belong to the same area.")


def cane_section(s, ans, unit):
    """Result-block section: the cane inside L1 in the raster, after the filter and in the file (each step's loss is the
    difference). The filter's change is counted in whole cells."""
    land = s.get("land")
    if not land:
        return []
    before, after, written = cane_steps(s)

    def row(label, v):
        return f"  {label}", area_text(from_acres(v, unit), unit), pct_text(v, before)
    more = s.get("edge") or {}
    rows = [("Cane (class 81) from the raster to the file", unit.header, "% of cane"), row("In the raster, inside L1", before),
            *([row(f"  of it in {plural(more['cane'], 'border cell')} filled from the cell beside", more["acres"])] if more.get("cells") else []),
            row("After the majority filter" if ans["do_filter"] else "After the majority filter (not used)", after),
            row("Written, after the minimum size" if not ans["keep_slivers"] else "Written (no minimum size)", written)]
    return [("", rows)]


def cane_steps(s):
    """(cane in the raster, after the filter, written) inside L1, in acres."""
    after = s.get("acres_all", s["acres"])
    return after + s["land"]["removed"] - s["land"]["added"], after, s.get("acres_exact", s["acres"])


def say_cane_loss(s, ans, unit):
    """WARNING when the filter and the minimum size together removed much cane."""
    if not s.get("land"):
        return
    before, after, written = cane_steps(s)
    if before <= 0 or before - written <= CANE_LOSS_WARN * before:
        return

    def ac(v):
        return area_text(from_acres(v, unit), unit)
    if after > before:                       # the filter closed more gaps than it took away: only the minimum size removed
        raster_warning(f"the minimum size removed {ac(s['sa'])} of {ac(after)} {unit.text} of cane ({pct_text(s['sa'], after)} "
                       f"%) in {plural(s['sn'], 'small piece')}; the filter had added {ac(after - before)} {unit.text}. "
                       f"Use --keep-slivers to keep them.")
        return
    keep = [f for f, on in (("--no-filter", ans["do_filter"]), ("--keep-slivers", not ans["keep_slivers"])) if on]
    raster_warning(f"filter and minimum size removed {ac(before - written)} of {ac(before)} {unit.text} of cane "
                   f"({pct_text(before - written, before)} %): {ac(before - after)} by the filter, {ac(s['sa'])} in "
                   f"{plural(s['sn'], 'small piece')}." + (f" Use {' / '.join(keep)} to keep them." if keep else ""))


def raster_content(raster, cells=None):
    """[size, checksum of the cells (or a content sample)] of the raster: the same for a copy under another name."""
    return [os.path.getsize(raster), cells or _content_sample(raster)]


def say_same_raster(raster, content, out, last, now):
    """WARNING when the last finished run used the same raster for another output; only a NOTE when the raster is the same
    file and a setting or L1 changed since then (now = the record of this run): then the second run has a reason."""
    if not last or last.get("status") != "finished" or last.get("raster_content") != content:
        return
    old = Path(last["raster"])
    same_file = False
    try:
        if Path(last["out"]).resolve() == Path(out).resolve():
            return
        same_file = old.resolve() == Path(raster).resolve()
        if not same_file and old.is_file() and not filecmp.cmp(old, raster, shallow=False):
            return
    except OSError:
        pass
    day = "-".join(reversed(str(last.get("started", ""))[:10].split("-")))
    said = f"this is the same raster as in the run of {day} ({Path(last['out']).name})"
    if same_file and any(last.get(k) != now.get(k) for k in ("answers", "utm", "l1", "l1_layer", "l1_state")):
        print(f"NOTE: {said}. That is right when only a setting changed; for a new report give the new raster.")
    else:
        what = "only the output name is new" if same_file else f"{Path(raster).name} is a copy of {old.name}"
        warn(f"{said}; {what}. For a new report give the new raster.")


# ---------------------------------------------------------------- run
def run(raster, l1_path, out, min_acres=0.2, utm=None, cane_value=1, workers=None,
        keep_slivers=False, do_filter=True, neighbors=4, threshold="majority",
        max_memory_gb=None, memory_buffer_gb=None, tile_size=None, clean=False, confirm_clean=None,
        allow_non_utm=False, assume_l1_crs=False, processes=None, threads=None, memory_mode=None,
        confirm_format=None, summary_line=False, unit=None, l1_layer=None, raster_nodata=None, keep_edge_gaps=False):
    """min_acres is the sliver size in acres (the physical size); unit = unit of the area field and of
    everything shown (default acres). raster_nodata = a value of the raster that means "no image" (--nodata).
    keep_edge_gaps = the cells that a clip along L1 dropped stay empty (--keep-edge-gaps)."""
    unit = get_unit(unit)
    set_report_unit(unit)
    enter_run()
    raster, l1_path = right_way_round(raster, l1_path)
    raster, out = Path(raster).resolve(), settle_output(out, [(l1_path, "L1 layer"), (raster, "raster")])
    set_input_home(work_folder(out), open_work)
    try:
        l1_path = open_input(l1_path, "L1 layer").resolve()
    finally:
        set_input_home()
    if l1_path.suffix.lower() not in VECTOR_EXTS:
        raise UserError(f"the L1 layer must be a vector file. {FORMAT_HINT}")
    l1_layer = choose_layer(l1_path, l1_layer, "L1", "--l1-layer")
    start_clock()
    watch(raster)
    try:
        with rasterio.open(str(raster)) as src:
            rows, cols, crs, bounds, tf = src.height, src.width, src.crs, src.bounds, src.transform
            nodata = src.nodata
    except rasterio.errors.RasterioIOError as e:
        raise UserError(f"cannot read the raster {raster}: {e}")
    if tf.b != 0 or tf.d != 0:
        raise UserError("rotated rasters are not supported. Save it north-up (in QGIS: Raster > Projections > Warp)")
    crs = raster_crs(raster, l1_path, crs, bounds)
    try:
        crs = settle_crs([(l1_path, "L1")], [("raster", crs, bounds)]).get("raster", crs)
        l1crs = l1_info(l1_path)[0]
    except Exception as e:
        raise cannot_read(e, f"the L1 layer {l1_path}")
    if not l1crs and not assume_l1_crs:
        b = l1_info(l1_path)[2]
        b = b[np.isfinite(b).all(axis=1)] if len(b) else b
        fits = len(b) == 0 or _is_degrees((b[:, 0].min(), b[:, 1].min(), b[:, 2].max(), b[:, 3].max())) == pyproj.CRS(crs).is_geographic                  # (else the option only leads to the next stop)
        raise UserError("the L1 layer has no coordinate system (.prj missing)" + (". Add one, or add --assume-l1-crs to treat it as being in "
                        "the raster's coordinate system" if fits else f", and in no UTM zone does it lie on the raster. {SAVE_WITH_CRS}"))
    try:
        lb = np.asarray(vector_bounds(l1_path)[1]).T
        lb = lb[np.isfinite(lb).all(axis=1)] if len(lb) else lb
    except Exception as e:
        raise cannot_read(e, f"the L1 layer {l1_path}")
    if len(lb) == 0:
        raise UserError("the L1 layer has no polygons")
    if len(lb):
        l1_box = (lb[:, 0].min(), lb[:, 1].min(), lb[:, 2].max(), lb[:, 3].max())
        check_degrees("L1 layer", Path(l1_path).name, l1crs or crs, l1_box, declared=bool(l1crs))
        check_same_place("raster", Path(raster).name, crs, bounds, "L1 layer", Path(l1_path).name, l1crs or crs,
                         l1_box)
    utm_crs = resolve_area_crs(utm, crs, bounds, allow_non_utm)
    seen = check_raster(raster, cane_value, n_cpus(), raster_nodata)
    ans = {"cane_value": cane_value, "do_filter": bool(do_filter), "neighbors": neighbors,
           "threshold": threshold, "keep_slivers": bool(keep_slivers), "min_acres": min_acres, "unit": unit.key,
           **seen["fix"], **({"keep_edge_gaps": True} if keep_edge_gaps else {})}
    params = {k: v for k, v in ans.items() if k != "unit"}
    work = work_folder(out, say=True)
    prev_last = load_last_run()     # read before it is replaced: its work folder may be reusable
    last = {"raster": str(raster), "l1": str(original(l1_path)), "out": str(out),
            "utm": f"EPSG:{utm_crs.to_epsg()}" if utm_crs.to_epsg() else utm_crs.to_wkt(),
            "work": str(work), "data_work": str(work), "answers": ans, "started": time.strftime("%Y-%m-%d %H:%M:%S"),
            "status": "running", "progress": "starting", "pid": os.getpid(),
            "allow_non_utm": bool(allow_non_utm), "assume_l1_crs": bool(assume_l1_crs), "l1_layer": l1_layer,
            "raster_content": raster_content(raster, seen["content"]), "l1_state": _hash(_file_sig(l1_path, "l1"))}
    say_same_raster(raster, last["raster_content"], out, prev_last, last)
    save_last_run(last)

    def progress(msg, status="running"):
        last.update(progress=msg, status=status, updated=time.strftime("%Y-%m-%d %H:%M:%S"))
        save_last_run(last)

    def set_out(new):
        last["out"] = str(new)
        save_last_run(last)

    def set_data_work(folder):      # the folder that really holds the saved stage results
        last["data_work"] = str(folder)
        save_last_run(last)

    open_work(work)
    lock = acquire_lock(work)
    try:
        result = _run_locked(raster, l1_path, out, work, rows, cols, crs, tf, nodata, utm_crs, ans, params,
                             workers, max_memory_gb, memory_buffer_gb, tile_size, clean, confirm_clean,
                             progress, processes, threads, memory_mode, confirm_format,
                             set_out, summary_line, prev_last, set_data_work, seen)
    except KeyboardInterrupt:
        release_lock(lock)
        release_foreign_locks()
        progress("stopped by the user", "interrupted")
        raise
    except BaseException as e:
        release_lock(lock)
        release_foreign_locks()
        progress(f"{type(e).__name__}: {e}"[:300], "failed")
        raise
    release_lock(lock)
    release_foreign_locks()
    if clean and (result is None or result.get("written") == result.get("out", str(out))):
        clean_inputs(work)
        clean_work(work, keep_lock=False, remove_folder=True)
    if last.get("status") == "running":
        progress("finished", "finished")
    return result


def _run_locked(raster, l1_path, out, work, rows, cols, crs, tf, nodata, utm_crs, ans, params, workers,
                max_memory_gb, memory_buffer_gb, tile_size, clean, confirm_clean, progress,
                processes=None, threads=None, memory_mode_arg=None, confirm_format=None, set_out=None,
                summary_line=False, prev_last=None, set_data_work=None, seen=None):
    tkey_items, fkey_items = stage_keys(raster, l1_path, out, utm_crs, ans, seen["content"])
    tkey, fkey = _hash(tkey_items), _hash(fkey_items)
    man_path, merged = work / "manifest.json", work / "merged.bin"
    old = None
    if man_path.exists() or any(_is_ours(f.name) or f.name == "tiles" for f in work.iterdir()):
        try:
            old = json.loads(man_path.read_text())
        except Exception:
            old = None
        if old is None or old.get("tiles_key") != tkey or old.get("grid") != [rows, cols, list(tf)[:6]]:
            if old is None:
                print("The saved work in this folder cannot be read; its tiles cannot be reused.")
            else:
                older, why = explain_changes(old.get("tiles_items"), tkey_items)
                if older:
                    print("This work folder was made by an older version of the tool; its saved tiles cannot be reused.")
                elif why:
                    print(" ".join(why) + " Tiles must be recomputed.")
                else:
                    print("The raster size or position differs from the saved tiles. Tiles must be recomputed.")
            if confirm_clean and not asked(confirm_clean, work):
                raise SystemExit("Stopped: the old work folder was kept.")
            clean_work(work)
            old = None
    grid = [rows, cols, list(tf)[:6]]
    src_work = None
    if not merged.exists() and not (work / "tiles").is_dir():
        src_work = find_reusable_work(work, tkey, grid, [old.get("reused_from") if old else None,
                                                         (prev_last or {}).get("data_work"),
                                                         (prev_last or {}).get("work")])
        if src_work is not None:
            if set_data_work:
                set_data_work(src_work)
            merged = src_work / "merged.bin"
            print(f"Reusing saved work from {src_work}")
    if tile_size is not None and old and old["tile"] != int(tile_size) and src_work is None:
        print(f"note: the saved tile plan ({old['tile']} cells) is kept for this resume; --tile-size {tile_size} "
              f"is ignored (remove the work folder to change it)")

    cores, (avail, total) = n_cpus(), memory_status()
    mode = memory_mode_arg if memory_mode_arg in ("desktop", "container") else memory_mode()
    buf = memory_buffer_bytes(total, memory_buffer_gb, avail)
    budget = int(max_memory_gb * 1024 ** 3) if max_memory_gb else max(avail - buf, 256 * 1024 ** 2)
    rss_at_budget = process_rss()
    cane_cells, densest = seen["cells"], seen["densest"]
    bpc, wkb_per_cane = probe(raster, params, densest)
    need = 0 if merged.exists() else estimate_disk(cane_cells, wkb_per_cane, l1_path)
    need += int(cane_cells * wkb_per_cane * (1.2 * GEOJSON_BYTES_RATIO if is_geojson(out) else 1.2))
    free = shutil.disk_usage(out.parent).free
    if need > free:
        e = DiskSpaceError(f"not enough disk space next to the output: about {need / 1024 ** 3:.2f} GB needed, "
                           f"{free / 1024 ** 3:.2f} GB free in {out.parent}")
        e.needed, e.free = need, free
        raise e
    bpc_plan = plan_bpc(bpc, mode)
    presplit = False
    t = old["tile"] if old else tile_size   # a resume keeps the saved tile plan; the layout is re-planned
    l1_valid, dt_l1 = None, 0.0
    if not merged.exists():   # prepared first: what this program holds afterwards is counted in the plan
        t_l1 = time.time()
        l1_rep = {}
        l1_valid = prepare_l1(l1_path, crs, work, cores, report=l1_rep)
        l1_rep = l1_rep or saved_note(old, None, "l1_repairs") or {}       # (prepared in this work folder by a stopped run)
        say_repairs("L1", l1_rep)
        dt_l1 = time.time() - t_l1
        _T0[0] += dt_l1       # shown in the "L1 prepared" line, not in the plan line
    else:                                                    # saved work: the line of the prepared L1
        l1_rep = saved_note(old, src_work, "l1_repairs") or cached_l1_report(l1_path, crs)
        say_repairs("L1", l1_rep)
    unit = get_unit(ans["unit"])

    def up_to_date():                    # the file is still the one written then
        return bool(old and old.get("final_key") == fkey and out.exists() and merged.exists() and old.get("final_stats")
                    and old.get("final_out_sig") == _file_sig(out, "l1"))
    # the name that is really written, before check_land: the no-data layer takes its name from it. A run that has
    # nothing to write says nothing about a file that is open
    target = out if up_to_date() else free_output(out)
    edge = None if ans.get("keep_edge_gaps") else edge_cells(
        raster, l1_path, l1_valid, crs, utm_crs, tf, rows, cols, params, unit, cores, budget, work,
        saved_note(old, src_work, "edge"), not merged.exists(), bool(seen["empty"]))
    land = check_land(raster, l1_path, l1_valid, crs, utm_crs, tf, rows, cols, params, unit, cores,
                      budget, work, saved_note(old, src_work, "land"), bool(seen["empty"]), seen["zero"],
                      seen["end"])
    if merged.exists():                                      # (the tiles are saved: no one reads these again)
        drop_edge_file(work)
        (work / "l1_valid.gpkg").unlink(missing_ok=True)
    room = max(budget - main_overhead(bool(max_memory_gb), rss_at_budget), 128 * 1024 ** 2)
    nproc, nthr, t, w = plan_layout(rows, cols, room, cores, bpc_plan, workers, t, processes, threads)
    if old and thread_task_bytes(t, bpc_plan) > budget:
        nproc, nthr, w, presplit = 1, 1, 1, True
    wins = tile_windows(rows, cols, t)
    lay = f"{nproc} processes x {nthr} thread{'s' if nthr > 1 else ''}" if nproc > 1 else \
        f"1 process x {nthr} thread{'s' if nthr > 1 else ''}"
    print(f"Machine: {cores} cores, {avail / 1024 ** 3:.1f} GB memory free -> using up to {budget / 1024 ** 3:.1f} GB "
          f"(memory mode: {mode}, {buf / 1024 ** 3:.1f} GB kept free)")
    print(f"Plan: {lay} = {plural(w, 'tile')} at a time, {plural(len(wins), 'tile')} of {t} x {t} cells "
          f"(planned {bpc_plan:.0f} bytes per cell){' [saved tile plan]' if old else ''}")
    notes = []
    if nproc < min(w, cores) and not (processes or threads):
        notes.append(memory_note(bool(max_memory_gb), nproc))
    est = int(cane_cells * wkb_per_cane)
    if out.suffix.lower() == ".shp" and est > SHP_WARN_BYTES:
        notes.append(f"The result may be about {est / 1024 ** 3:.1f} GB; a shapefile cannot be larger than 2 GB. "
                     f"Use a GeoPackage (.gpkg) output for very large areas.")
        if confirm_format and asked(confirm_format, est):
            out = out.with_suffix(".gpkg")
            notes[-1] = f"The result may be about {est / 1024 ** 3:.1f} GB: saving as GeoPackage {out.name} instead."
            fkey_items["out"] = str(out)
            fkey, target = _hash(fkey_items), free_output(out)
            if set_out:
                set_out(out)
    if is_geojson(out) and est * GEOJSON_BYTES_RATIO > GEOJSON_NOTE_BYTES:
        notes.append(f"The GeoJSON result may be about {est * GEOJSON_BYTES_RATIO / 1024 ** 3:.1f} GB of text; a "
                     f"GeoPackage (.gpkg) is about {GEOJSON_BYTES_RATIO:.0f} times smaller and opens faster.")
    for n in notes:
        print(f"NOTE: {n}")
    shown = len(notes)   # notes printed here are not repeated above the result block
    manifest = {"tiles_key": tkey, "tiles_items": tkey_items, "final_key": old.get("final_key") if old else None,
                "final_items": fkey_items, "grid": grid, "tile": t, "nodata": nodata}
    if old and old.get("final_stats"):
        manifest["final_stats"] = old["final_stats"]
    manifest["land"], manifest["l1_repairs"], manifest["edge"] = land, l1_rep, edge
    if src_work is not None:
        manifest["reused_from"] = str(src_work)
    if not old or manifest.get("reused_from") != old.get("reused_from"):
        _write_json(man_path, manifest)

    times = {"plan": tick(f"plan ({rows}x{cols} cells, {cane_cells:,} cane cells)")}
    if up_to_date():
        progress("finished (up to date)", "finished")
        s = dict(old["final_stats"], land=land, edge=edge)
        say_no_cane(s)
        say_cane_loss(s, ans, unit)
        res = _result(s, out)
        print_run_result(s, ans, utm_crs, out, work, clean, merged, notes[shown:],
                         f"The output {out.name} was already up to date for these settings; nothing was written again.",
                         times, run_seconds(), summary_line, src_work, own_area(l1_path))
        return res
    if not merged.exists():
        _T0[0] -= dt_l1
        flags, boxes = tile_l1_flags(wins, tf, l1_valid)
        times["prepare L1"] = tick(f"L1 prepared (reprojected, made valid): {sum(flags)} of {len(wins)} tiles touch L1")
        tiles_dir = run_tiles(raster, l1_valid, work, params, wins, flags, boxes, max(1, min(w, len(wins))),
                              buf, presplit, progress, nproc, nthr, mode)
        times["tiles"] = tick("tiles (filter, polygonise, clip)")
        tidy_tiles(tiles_dir, wins, rows, cols)
        progress("merging seams")
        st = merge_stage(work, tiles_dir, tf, w, budget, raster, params)
        times["merge"] = tick(f"merge seams: {st['n_raw']:,} seam pieces, {st['n_groups']:,} merged groups, "
                              f"{st['n_pieces']:,} pieces saved")
        clean_work_tiles(tiles_dir)
        drop_edge_file(work)
        for nm in ("l1_valid.gpkg", "l1_valid.gpkg-wal", "l1_valid.gpkg-shm"):
            if (work / nm).exists():
                (work / nm).unlink()
    elif src_work is None:
        why = []
        if old and old.get("final_items") and old.get("final_key") != fkey:
            why = explain_changes(old["final_items"], fkey_items, FINAL_KEY_NAMES)[1]
        if why:
            print(" ".join(why) + " Only the last step runs again.")
        else:
            print("reusing the saved tile and merge results (only the final stage runs)")
    progress("writing output")
    try:
        s, written, note = final_stage(merged, target, crs, utm_crs, ans["min_acres"], ans["keep_slivers"], w,
                                       unit=ans.get("unit"))
    except TooLarge as e:
        temp_output(target)                                  # (deletes what was written)
        s, written, note = final_stage(merged, too_large_for_shp(target, max(e.args[0], merged.stat().st_size)), crs,
                                       utm_crs, ans["min_acres"], ans["keep_slivers"], w, unit=ans.get("unit"))
    times["write"] = tick(f"final stage: areas, slivers, write {written}")
    s = dict({k: v for k, v in s.items() if k != "first"}, land=land, edge=edge)
    if note:
        notes.append(note)
    if written == out:
        manifest["final_key"] = fkey
        manifest["final_stats"] = s
        manifest["final_out_sig"] = _file_sig(out, "l1")
        _write_json(man_path, manifest)
    say_no_cane(s)
    say_cane_loss(s, ans, unit)
    print_run_result(s, ans, utm_crs, written, work, clean, merged, notes[shown:], None, times, run_seconds(),
                     summary_line, src_work, own_area(l1_path))
    return _result(s, written, out)


def _result(s, written, out=None):
    unit = unit_of_record(s)
    return {"polygons": s["count"], "acres": s["acres"], "acres_exact": s.get("acres_exact", s["acres"]),
            "geometry_ok": geometry_ok(s["geom"]) if s.get("geom") else True, "geometry": s.get("geom"),
            "repairs": s.get("repairs", {}), "area_equal": saved_equal(s)["equal"],
            "slivers": s["sn"], "sliver_acres": s["sa"], "land": s.get("land"),
            "noise": s["noise"], "written": str(written), "out": str(out or written), "unit": unit.key,
            "area": from_acres(s.get("acres_exact", s["acres"]), unit), "area_column_sum": s.get("col_sum", s["acres"])}


def saved_equal(s):
    """The area of the saved file (read back) against the area of the same polygons before they were projected to
    degrees and written: {saved, kept, diff, equal} in acres. Results of an older version have no such numbers."""
    if s.get("acres_saved") is None or s.get("acres_kept") is None:
        return {"equal": True, "saved": None}
    unit, diff = unit_of_record(s), s["acres_saved"] - s["acres_kept"]
    rep = s.get("repairs") or {}
    allow = (to_acres(10 ** -unit.decimals / 2, unit) + 1e-6 * s["acres_kept"]
             + (rep.get("rebuilt_noise", 0) + rep.get("collapsed", 0)) * NOISE_M2 / ACRE_M2)
    return {"equal": abs(diff) <= allow, "saved": s["acres_saved"], "kept": s["acres_kept"], "diff": diff}


def exact_rows(diff, equal, unit):
    """Row below a difference between two areas that are both measured with all decimals (none when it reads 0). diff in the
    unit. A difference over the limit has its own lines: the area notes are only told of it."""
    if not equal:
        area_gap(failed=True)
        return []
    return wrap_rows(WITHIN_LIMIT) if round(diff, unit.decimals) else []


def result_problems(res):
    """Why the result of Tool 1 must not be used ([] = nothing found), for the last line and the exit code."""
    out = []
    if res and not res.get("geometry_ok", True):
        out.append("the saved file has geometry problems (see the geometry check)")
    if res and not res.get("area_equal", True):
        out.append("the area of the saved file differs from the computed area")
    return out


def majority_text(ans):
    """'no' / 'yes, 4 neighbours' / 'yes, 8 neighbours, half rule'."""
    if not ans.get("do_filter"):
        return "no"
    return f"yes, {ans.get('neighbors')} neighbours" + (", half rule" if ans.get("threshold") == "half" else "")


def time_line(times, total_s, names):
    """'Time     : 7.3 s  (plan 0.5 | ...)'. The stages are consecutive, so they add up to the total
    (each part is rounded on its own)."""
    parts = " | ".join(f"{lab} {times[k]:.1f}" for k, lab in names if times and k in times)
    return f"Time     : {total_s:.1f} s" + (f"  ({parts})" if parts else "")


def print_run_result(s, ans, utm_crs, out, work, clean, merged, notes=(), headline=None, times=None, total_s=None,
                     summary_line=False, reused_from=None, own=None):
    """End-of-run summary: NOTE lines (only those not printed yet), one plain headline (if any), the
    RESULT block and, with --summary-line, the old machine-readable SUMMARY line.

    All acres rows are exact sums, each rounded once for display; the area_ac column of the file holds
    values rounded per polygon, and its sum is given in the area notes. own = the area field of L1 (own_area)."""
    for n in notes or ():
        print(f"NOTE: {n}")
    if headline:
        print(headline)
    n = lambda v: f"{v:,}"          # noqa: E731
    unit = unit_of_record(s if "unit" in s else ans)
    ac = lambda v: area_text(from_acres(v, unit), unit)          # noqa: E731  (acres in, the unit out)
    count, acres, sn, sa, noise, na = s["count"], s["acres"], s["sn"], s["sa"], s["noise"], s.get("na", 0.0)
    exact = s.get("acres_exact", acres)                       # older saved stats: sum of the rounded values
    col_sum = s.get("col_sum", acres)                         # older saved stats: acres
    total_in = s.get("acres_all", exact + sa + na)
    head = [("Remaining cane polygons written :", n(count)),
            ("Total area                      :", ac(exact) + " " + unit.text)]
    w = max(len(v) for _, v in head) - len(" " + unit.text)
    head = [(f"{k} {v.rjust(w) if k.startswith('Remaining') else v.rjust(w + len(unit.text) + 1)}",) for k, v in head]
    pct = lambda v: pct_text(v, total_in).rjust(9)           # noqa: E731
    table = [("How the result was reached", "Polygons", unit.header, "% of area"),
             ("  Cane pieces inside L1", n(count + sn + noise), ac(total_in), pct(total_in))]
    if not ans["keep_slivers"]:
        table.append((f"  Removed: slivers below {size_number(ans['min_acres'], unit)} {unit.word}", n(sn), ac(sa),
                      pct(sa)))
    table.append(("  Removed: numerical noise", n(noise), ac(na), pct(na)))
    table.append(("  Written to the output", n(count), ac(exact), pct(exact)))
    sl = "kept (not removed)" if ans["keep_slivers"] else f"removed below {size_in_unit(ans['min_acres'], unit)}"
    settings = [(f"  Majority filter : {majority_text(ans)}",), (f"  Projection      : {crs_label(utm_crs)}",),
                (f"  Slivers         : {sl}",), (f"  Unit            : {unit.text} (field {unit.field})",)]
    files = [(f"  Output : {out}",)]
    size = Path(merged).stat().st_size if Path(merged).exists() else 0
    if reused_from is not None:
        files.append((f"  Cache  : read from {reused_from} ({human_size(size)}); that folder was not changed.",))
        if clean:
            files.append((f"           --clean removed only {work}",))
    elif clean:
        files.append(("  Cache  : removed after the run (--clean)",))
    else:
        files.extend(cache_rows("Cache ", work, human_size(size), "A rerun that only changes the sliver size, the "
                                "projection, the unit or the output name reuses it and takes seconds. Safe to delete."))
    sections = [("", head), ("", table)] + cane_section(s, ans, unit)
    if s.get("geom"):
        sections.append((f"Geometry check (the saved file was read back, {s['geom'].get('seconds', 0):.1f} s)",
                         geometry_rows(s["geom"], s.get("repairs"))))
    eq = saved_equal(s)
    if eq["saved"] is not None:
        sections.append(("Area check (the saved file against the polygons before writing)",
                         [("  Before writing", "", ac(eq["kept"])), ("  In the saved file", "", ac(eq["saved"])),
                          ("  Difference", "", ac(eq["diff"]), "EQUAL" if eq["equal"] else "NOT EQUAL")]
                         + exact_rows(from_acres(eq["diff"], unit), eq["equal"], unit)))
    geom = s.get("geom") or {}
    sections.append(area_notes(
        unit, from_acres(exact, unit), utm_crs, (unit.field, col_sum, count), geom.get("ellipsoid_m2"), geom.get("acres", 0.0) * ACRE_M2,
        [own_area_note("L1 file", own, (s.get("land") or {}).get("l1_sum_m2"), unit), dropped_note(na, unit)]))
    sections += [("Settings used", settings + fixed_row(take_fixed())), ("Files", files)]
    if total_s is not None:
        names = (("plan", "plan"), ("prepare L1", "prepare L1"), ("tiles", "tiles"), ("merge", "merge"),
                 ("write", "write"))
        sections.append(("", [(time_line(times, total_s, names),)]))
    print_result_block("RESULT", sections)
    if summary_line:
        if unit.key == ACRES.key:
            print(f"SUMMARY polygons={count:,} total_acres={acres:,.3f} "
                  f"slivers_removed={sn:,} slivers_acres={sa:,.3f} noise_pieces_removed={noise:,} "
                  f"before_removal: polygons={count + sn:,} acres={acres + sa:,.3f}", flush=True)
        else:
            k, f, d = unit.word.replace(" ", "_"), (lambda v: from_acres(v, unit)), unit.decimals
            print(f"SUMMARY polygons={count:,} total_{k}={col_sum:,.{d}f} "
                  f"slivers_removed={sn:,} slivers_{k}={f(sa):,.{d}f} noise_pieces_removed={noise:,} "
                  f"before_removal: polygons={count + sn:,} {k}={col_sum + f(sa):,.{d}f}", flush=True)


def clean_work_tiles(tiles_dir):
    tiles_dir = Path(tiles_dir)
    if not tiles_dir.is_dir():
        return
    for f in list(tiles_dir.iterdir()):
        if f.is_file() and _TILE_RE.match(f.name):
            f.unlink()
    try:
        tiles_dir.rmdir()
    except OSError:
        pass


# ---------------------------------------------------------------- interactive mode
def _input(prompt):
    try:
        return input(prompt)
    except EOFError:
        raise SystemExit("\nERROR: input ended before all questions were answered.")


def ask_text(question, default=None, check=None):
    """Ask until check(answer) returns (value, None); check returns (None, hint) to re-ask."""
    while True:
        tail = f" [{default}]" if default not in (None, "") else ""
        ans = _input(f"{question}{tail}: ").strip()
        if ans == "":
            if default in (None, ""):
                print("   Please type an answer.")
                continue
            ans = str(default)
        if check is None:
            return ans
        val, hint = check(ans)
        if hint is None:
            return val
        print(f"   {hint}")


def ask_yes_no(question, default=True):
    while True:
        ans = _input(f"{question} [{'Y/n' if default else 'y/N'}]: ").strip().lower()
        if ans == "":
            return default
        if ans in ("y", "yes"):
            return True
        if ans in ("n", "no"):
            return False
        print("   Please answer y or n.")


class EditAnswers(Exception):
    """Raised at 'Start?' when the user wants to change an answer; carries the answers as new defaults."""

    def __init__(self, answers):
        super().__init__("edit")
        self.answers = answers


START_QUESTION = "Start? [Y = start, e = edit the answers, c = cancel]: "
EDIT_NOTE = "\nEdit: every question shows your last answer in [ ]; press Enter to keep it, or type a new one.\n"


def ask_start():
    """The last question: 'start', 'edit' (go through the questions again, the answers as defaults) or
    'cancel'. 'n' means edit: a user who says no wants to correct something."""
    while True:
        ans = _input(START_QUESTION).strip().lower()
        if ans in ("", "y", "yes", "s", "start"):
            return "start"
        if ans in ("e", "edit", "n", "no"):
            return "edit"
        if ans in ("c", "cancel", "q", "quit", "exit"):
            return "cancel"
        print("   Type y to start, e to edit the answers or c to cancel.")


def ask_all(questions, defaults):
    """Run a question function until the user starts or cancels; 'edit' repeats it with the answers given."""
    while True:
        try:
            return questions(defaults)
        except EditAnswers as e:
            defaults = dict(defaults, **e.answers)
            print(EDIT_NOTE)


def _file_check(exts, what):
    def check(ans):
        p = Path(clean_path(ans))
        if tuple(exts) == VECTOR_EXTS:
            try:
                p = open_input(p, what)
            except UserError as e:
                return None, str(e)[0].upper() + str(e)[1:]
        if not p.is_file():
            return None, f"File not found: {p}. Paste the full path of the {what}."
        if p.suffix.lower() not in exts:
            if tuple(exts) == VECTOR_EXTS:
                return None, f"The {what} must be a vector file. {FORMAT_HINT}"
            return None, f"The {what} must be one of: {', '.join(exts)}."
        if tuple(exts) == VECTOR_EXTS:
            try:
                list_layers(p)
            except UserError as e:
                return None, str(e)[0].upper() + str(e)[1:]
        return p, None
    return check


def parse_acres(a):
    try:
        v = float(a.strip().replace(",", "."))
    except ValueError:
        return None, "Type a number, e.g. 0.2."
    if not math.isfinite(v) or v < 0:
        return None, "Type a number of 0 or more, e.g. 0.2."
    return v, None


WIN_BAD_CHARS = set('<>:"/\\|?*')
WIN_RESERVED = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}
OUT_FORMATS = {"1": ".shp", "shp": ".shp", ".shp": ".shp", "2": ".gpkg", "gpkg": ".gpkg", ".gpkg": ".gpkg",
               "3": ".geojson", "geojson": ".geojson", ".geojson": ".geojson", "json": ".geojson", ".json": ".geojson"}
FORMAT_NUMBER = {".shp": "1", ".gpkg": "2", ".geojson": "3", ".json": "3"}


def output_name_check(a):
    """Output name without extension; refuses what Windows does not allow (re-asked with a hint)."""
    a = a.strip()
    if Path(a).suffix.lower() in VECTOR_EXTS:
        a = a[:-len(Path(a).suffix)].rstrip()
    if not a:
        return None, "Type a name."
    bad = sorted({c for c in a if c in WIN_BAD_CHARS or ord(c) < 32})
    if bad:
        return None, f"A file name cannot contain {' '.join(bad)} (Windows rule). Spaces, - _ ( ) [ ] are fine."
    if a[-1] in ". ":
        return None, "A file name cannot end with a dot or a space (Windows rule)."
    if a.split(".")[0].strip().lower() in WIN_RESERVED:
        return None, f"{a} is a reserved name on Windows (CON, NUL, COM1, ...). Choose another name."
    return a, None


def _format_check(a):
    v = OUT_FORMATS.get(a.strip().lower())
    return (v, None) if v else (None, "Type 1 (shapefile), 2 (GeoPackage) or 3 (GeoJSON).")


def _folder_check(raw):
    """(folder, stem or None, ext or None) or (None, hint). A full .shp/.gpkg path is split."""
    p = Path(clean_path(raw))
    stem = ext = None
    if p.suffix.lower() in VECTOR_EXTS:
        stem, ext, p = p.stem, OUT_FORMATS[p.suffix.lower()], p.parent
    if p.exists() and not p.is_dir():
        return None, f"{p} is a file, not a folder."
    if not p.exists():
        if not ask_yes_no(f"   The folder {p} does not exist. Create it?", True):
            return None, "Type another folder."
        try:
            p.mkdir(parents=True)
        except OSError as e:
            return None, f"Cannot create it: {e}"
    if not folder_writable(p):
        return None, f"Cannot write in {p}. Choose another folder."
    free = shutil.disk_usage(p).free
    if free < 200 * 1024 ** 2:
        return None, f"Only {free / 1024 ** 2:.0f} MB free in {p}. Choose a folder on a disk with more space."
    return (p, stem, ext), None


def ask_output(default_dir, default_stem, defaults, made_by=None, label="3) Output folder"):
    """Ask the output as three questions - folder, name (no extension), format - then confirm an
    existing file. Returns the output Path.

    default_dir / default_stem: defaults when there is no previous answer. defaults (dict, may be
    empty): "out" = a previous output path whose folder, name and format become the defaults;
    "folder" / "fmt" (".shp" / ".gpkg") override single defaults. A full .shp / .gpkg path pasted
    as the folder is accepted: its folder is used and its name and format become the next defaults.
    On "no" to replacing an existing file the name question is asked again. made_by(path): True when an
    existing file comes from an earlier run of the calling tool (default: this tool)."""
    defaults = defaults or {}
    made_by = made_by or made_by_this_tool
    prev = Path(defaults["out"]) if defaults.get("out") else None
    folder_def = str(defaults.get("folder") or (prev.parent if prev else default_dir))
    stem_def = prev.stem if prev else default_stem
    fmt = defaults.get("fmt") or (OUT_FORMATS[prev.suffix.lower()] if prev and prev.suffix.lower() in VECTOR_EXTS
                                  else ".shp")
    folder, stem, ext = ask_text(label, folder_def, _folder_check)
    stem_def, fmt = stem or stem_def, ext or fmt
    while True:
        stem = ask_text("   Output name", stem_def, output_name_check)
        print("   A shapefile cannot be larger than 2 GB; choose 2 for very large areas.")
        fmt = ask_text("   Save as:  1) Shapefile (.shp)   2) GeoPackage (.gpkg)   3) GeoJSON (.geojson) ",
                       FORMAT_NUMBER.get(fmt, "1"), _format_check)
        out = folder / (stem + fmt)
        stem_def = stem
        if out.exists():
            if made_by(out):
                if not ask_yes_no(f"   {out.name} was made by an earlier run of this tool. Replace it?", True):
                    continue
            elif not ask_yes_no(f"   {out.name} already exists. Overwrite?", False):
                continue
        return out


def output_defaults(prev_out, prev_input, new_input):
    """Defaults for the output questions: the previous folder, name and format when the input file
    (raster / FINAL) is the same as in the previous run; with another input only the previous format
    (folder and name then come from the new input)."""
    if not prev_out:
        return {}
    try:
        same = bool(prev_input) and Path(clean_path(str(prev_input))).resolve() == Path(new_input).resolve()
    except (OSError, ValueError):
        same = False
    return {"out": prev_out} if same else {"fmt": Path(prev_out).suffix.lower()}


def ask_format_switch(est_bytes):
    """Question-mode answer to 'the shapefile may get too large': True = save as GeoPackage."""
    return ask_yes_no(f"   The result may be about {est_bytes / 1024 ** 3:.1f} GB, close to the 2 GB shapefile limit. "
                      f"Save as GeoPackage (.gpkg) instead?", True)


def out_check(ans):
    p = Path(clean_path(ans))
    if p.suffix.lower() not in VECTOR_EXTS:
        return None, "The output must end with .shp, .gpkg, .geojson or .json."
    if not p.parent.is_dir():
        return None, f"Folder does not exist: {p.parent}"
    if not folder_writable(p.parent):
        return None, f"Cannot write in {p.parent}. Choose another folder."
    if p.exists():
        if made_by_this_tool(p):
            if not ask_yes_no(f"  {p.name} was made by an earlier run of this tool. Replace it?", True):
                return None, "Choose another output path."
        elif not ask_yes_no(f"  {p.name} already exists. Overwrite?", False):
            return None, "Choose another output path."
    return p, None


def made_by_this_tool(p):
    """True when an existing output comes from an earlier run of this tool (its marked work folder
    is next to it, or it is the last run's output)."""
    p = Path(p)
    if (work_folder(p) / MARKER).exists():
        return True
    last = load_last_run()
    try:
        return bool(last) and Path(last["out"]).resolve() == p.resolve()
    except Exception:
        return False


def say_earlier_choice(dflt):
    """When the default is the previous answer (not list number 1), say so on its own line, so that
    the default and the 'suggested' mark of the list do not look contradictory."""
    if dflt and dflt != "1":
        crs = parse_crs_msg(dflt, True, None)[0]
        if crs is not None:
            print(f"   Enter keeps your earlier choice: {crs_label(crs).split(' / ', 1)[-1].replace('UTM zone ', 'UTM ')}")


LARGE_ACRES = 5.0


def acres_check(warning):
    """parse_acres plus a confirmation above LARGE_ACRES; warning(v) is the question text."""
    def check(a):
        v, hint = parse_acres(a)
        if hint is None and v > LARGE_ACRES and not ask_yes_no(warning(v), False):
            return None, "Type a smaller size."
        return v, hint
    return check


def default_area_crs(text, raster_crs, bounds, opts):
    """Previous answer as default only if it fits this raster (a detected zone or within one zone
    of the data centre); otherwise the detected suggestion [1]."""
    fallback = "1" if opts else None
    if not text:
        return fallback
    crs, _ = parse_crs_msg(text, True, None)
    if crs is None:
        return fallback
    if any(c == crs for c, _, _ in opts):
        return text
    is_utm, far = area_crs_notes(crs, raster_crs, bounds)
    return text if (is_utm and far is None) else fallback


def interactive(defaults):
    print("Remaining cane from a classified raster - answer the questions, Enter keeps the [default].\n")
    raster = ask_text("1) Classified raster (.tif)", defaults.get("raster"), _file_check((".tif", ".tiff"), "raster"))
    l1 = ask_text("2) L1 layer (.shp / .gpkg / .geojson)", defaults.get("l1"), _file_check(VECTOR_EXTS, "L1 layer"))
    l1_layer = ask_layer(l1, "L1")
    assume = False
    try:
        with rasterio.open(str(raster)) as src:
            if src.crs:
                rcrs = raster_crs(raster, l1, src.crs, src.bounds)
                settle_crs([(l1, "L1")], [("raster", rcrs, src.bounds)])
        l1crs = l1_info(l1)[0]
    except UserError:
        raise
    except Exception as e:
        raise cannot_read(e, "the L1 layer")
    if not l1crs:
        print("   The L1 layer has no coordinate system (.prj missing).")
        if not ask_yes_no("   Assume it uses the same coordinate system as the raster?", False):
            raise SystemExit("Stopped: give the L1 layer a coordinate system and run again.")
        assume = True
    od = output_defaults(defaults.get("out"), defaults.get("raster"), raster)
    out = ask_output(Path(raster).parent, Path(raster).stem + "_remaining_cane", od)

    do_filter = ask_yes_no("4) Apply the majority filter?", defaults.get("do_filter", True))
    neighbors = defaults.get("neighbors", 4)
    if do_filter:
        neighbors = ask_text("   Number of neighbours (4 or 8)", neighbors,
                             lambda a: (int(a), None) if a in ("4", "8") else (None, "Type 4 or 8."))

    with rasterio.open(str(raster)) as src:
        crs, bounds = src.crs, src.bounds
    crs = raster_crs(raster, l1, crs, bounds)
    opts = utm_options(crs, bounds)
    north = data_centre(crs, bounds)[1] >= 0
    if opts:
        print("5) Projection used to calculate areas (detected from the data extent):")
        for i, (c, label, note) in enumerate(opts, 1):
            print(f"   {i}) {label}  EPSG:{c.to_epsg()}  ({note})")
    else:
        print("5) The data cross the 180 degree meridian: no UTM zone can be suggested.")
    allow = False
    dflt = default_area_crs(defaults.get("utm"), crs, bounds, opts)
    say_earlier_choice(dflt)
    while True:
        utm = ask_text("   Choose number, zone (e.g. 47N) or EPSG code" if opts else "   Type a zone (e.g. 1S) or EPSG code",
                       dflt,
                       lambda a: parse_crs_msg(a, north, opts))
        is_utm, far = area_crs_notes(utm, crs, bounds)
        if not is_utm:
            print(f"   {NON_UTM_NOTE}")
            if not ask_yes_no(f"   Use {utm.name} anyway?", False):
                continue
            allow = True
        if far:
            print(f"   {far}")
            if not ask_yes_no("   Use it anyway?", False):
                continue
        break

    unit = ask_unit("6)", defaults.get("unit"))
    slivers = ask_yes_no("7) Remove slivers?", defaults.get("slivers", True))
    min_acres = defaults.get("min_acres", 0.2)
    if slivers:
        min_acres = ask_size("   Minimum area", unit, min_acres,
                             lambda t: f"   That is large: pieces smaller than {t} will be removed. Use it?")

    print("\nYour answers:")
    ll = f" (layer {l1_layer})" if layer_kw(l1) else ""
    print(f"  raster      : {raster}\n  L1 layer    : {l1}{ll}\n  output      : {out}")
    print(f"  majority    : {'yes, ' + str(neighbors) + ' neighbours' if do_filter else 'no'}")
    print(f"  projection  : {utm.name} (EPSG:{utm.to_epsg()})")
    print(f"  unit        : {unit.text} (field {unit.field})")
    print(f"  slivers     : {'remove below ' + size_in_unit(min_acres, unit) if slivers else 'keep all'}")
    choice = ask_start()
    if choice == "cancel":
        print("Cancelled.")
        return None
    if choice == "edit":
        epsg = utm.to_epsg()
        raise EditAnswers(dict(raster=str(raster), l1=str(original(l1)), out=str(out), do_filter=do_filter,
                               neighbors=neighbors, utm=f"EPSG:{epsg}" if epsg else None, slivers=slivers,
                               min_acres=min_acres, unit=unit.key))
    return dict(raster=raster, l1_path=l1, out=out, min_acres=min_acres, utm=utm, keep_slivers=not slivers,
                do_filter=do_filter, neighbors=neighbors, allow_non_utm=allow, assume_l1_crs=assume, unit=unit,
                l1_layer=l1_layer)


def _ask_clean(work):
    return ask_yes_no(f"Old tiles in {work} cannot be reused. Discard them and recompute?", True)


def describe_last(last):
    ans = last.get("answers", {})
    d, n = tiles_progress(last.get("work", ""))
    state = last.get("status", "?")
    if state == "running" and _pid_alive(last.get("pid")) is False:
        state = "interrupted"
    print("A previous run was found:")
    print(f"  (remembered for this folder: {last_run_home(__file__)})")
    ll = f" (layer {last['l1_layer']})" if last.get("l1_layer") else ""
    print(f"  raster      : {last['raster']}\n  L1 layer    : {last['l1']}{ll}\n  output      : {last['out']}")
    print(f"  majority    : {majority_text(ans)}")
    unit = unit_of_record(ans)
    print(f"  projection  : {crs_label(last.get('utm'))}")
    print(f"  unit        : {unit.text}")
    sl = "keep all" if ans.get("keep_slivers") else "remove below " + size_in_unit(ans.get("min_acres", 0.2), unit)
    print(f"  slivers     : {sl}")
    if ans.get("nodata") is not None:
        print(f"  no image    : the value {ans['nodata']} of the raster")
    extra = f" ({d} of {n} tiles saved)" if n and state != "finished" else ""
    print(f"  status      : {status_text(state, last.get('progress', ''))}{extra}, started {last.get('started', '?')}")


def _existing(path):
    """The path when that file exists, else None (no default that cannot be used)."""
    try:
        return path if path and Path(path).is_file() else None
    except (OSError, TypeError):
        return None


def last_inputs_exist(last, keys=("raster", "l1")):
    """True when the input files of the previous run still exist (else its screen is skipped)."""
    try:
        return all(Path(last[k]).is_file() for k in keys)
    except (KeyError, TypeError, OSError):
        return False


def _validate_cli(a, ap):
    """Check every CLI value; errors exit with code 2 and a plain message (no traceback)."""
    raster, l1 = (Path(p) for p in right_way_round(clean_path(a.raster), clean_path(a.l1)))
    a.raster = str(raster)
    if not raster.is_file():
        ap.error(f"--raster: file not found: {raster}")
    try:
        out = settle_output(clean_path(a.out), [(l1, "L1 layer"), (raster, "raster")])
    except UserError as e:
        ap.error(re.sub("^the output", "--out", str(e)) if str(e).startswith("the output") else f"--out: {e}")
    set_input_home(work_folder(out), open_work)
    try:
        l1 = open_input(l1, "L1 layer")
        if not l1.is_file():
            ap.error(f"--l1: file not found: {l1}")
        if l1.suffix.lower() not in VECTOR_EXTS:
            ap.error(f"--l1: {l1.name} is not a vector file. {FORMAT_HINT}")
        choose_layer(l1, a.l1_layer, "L1", "--l1-layer")
    except UserError as e:
        ap.error(f"--l1: {e}")
    finally:
        set_input_home()
    a.l1, a.out = str(l1), str(out)
    for name in ("workers", "processes", "threads"):
        v = getattr(a, name)
        if v is not None and v < 1:
            ap.error(f"--{name} must be 1 or more")
    if a.tile_size is not None and a.tile_size < 2:
        ap.error("--tile-size must be 2 or more")
    if a.max_memory_gb is not None and a.max_memory_gb <= 0:
        ap.error("--max-memory-gb must be more than 0")
    if a.memory_buffer_gb is not None and a.memory_buffer_gb < 0:
        ap.error("--memory-buffer-gb must be 0 or more")
    try:
        with rasterio.open(clean_path(a.raster)) as src:
            crs, bounds = src.crs, src.bounds
    except Exception as e:
        ap.error(f"--raster: cannot read it ({e})")
    try:
        crs = raster_crs(clean_path(a.raster), l1, crs, bounds)
    except UserError as e:
        ap.error(f"--raster: {e}")
    try:
        return resolve_area_crs(a.utm, crs, bounds, a.allow_non_utm, say=False)
    except UserError as e:
        ap.error(f"--utm: {e}")


def cli_unit(text, ap):
    """--unit value -> Unit; an unknown or misspelled value is an error (exit 2) naming the closest unit."""
    unit, guess, hint = parse_unit(text)
    if unit is None:
        ap.error(f"--unit '{text}' is not known." + (f" Did you mean {guess.text}?" if guess else "")
                 + f" Use acres, hectares, rai, m2 or km2 (or a list number 1-{len(UNITS)}).")
    return unit


def cli_size(unit_text, acres, area, acres_flag, area_flag, ap, default=0.2):
    """(unit, size in acres, the flag as typed) from --unit and the two size flags: the acres flag is
    always in acres (old scripts), the area flag in the unit; both together are an error (exit 2)."""
    unit = cli_unit(unit_text, ap)
    if acres is not None and area is not None:
        ap.error(f"give either {acres_flag} (acres) or {area_flag} (in the --unit), not both")
    for flag, v in ((acres_flag, acres), (area_flag, area)):
        if v is not None and (v < 0 or not math.isfinite(v)):
            ap.error(f"{flag} must be 0 or more")
    if area is not None:
        return unit, to_acres(area, unit), f"{area_flag} {area:g}"
    v = default if acres is None else acres
    return unit, float(v) if acres is not None else v, f"{acres_flag} {v:g}"


def say_stop(e):
    """Question mode: the plain line for a run that ended early -> (reasons, exit code)."""
    if isinstance(e, KeyboardInterrupt):
        print("\nStopped.")
        return ["stopped by the user"], 130
    if isinstance(e, SystemExit):
        text = str(e.code).strip() if e.code not in (None, 0) else ""
        print(f"\n{text}" if text else "\nStopped.")
        return [re.sub(r"^(ERROR|Stopped): ", "", text) or "stopped"], 2
    if not isinstance(e, UserError):
        print()
        return [say_error(e)], 1
    print(f"\nERROR: {e}")
    return [str(e)], 2


def close_window(res, problems, code):
    """End of question mode: the verdict as the last line, the window stays open, and the exit code is the one the same
    run has with flags. Cancelled at 'Start?' = no run: no verdict."""
    if res or problems:
        end_run(problems)
    try:
        input("\nPress Enter to close")
    except EOFError:
        pass
    if code:
        sys.exit(code)


def main(argv=None):
    ap = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raster")
    ap.add_argument("--l1", help="L1 layer (.shp, .gpkg, .geojson or .json)")
    ap.add_argument("--l1-layer", default=None, help="layer of the L1 file when it has several (a GeoPackage)")
    ap.add_argument("--out")
    ap.add_argument("--min-acres", type=float, default=None,
                    help="sliver size in acres, whatever --unit is (default 0.2 acres)")
    ap.add_argument("--min-area", type=float, default=None,
                    help="sliver size in the unit of --unit (default: the same size as 0.2 acres)")
    ap.add_argument("--unit", default="acres",
                    help="unit of the area field and of the result: acres (area_ac, default), hectares (area_ha), "
                         "rai (area_rai), m2 (area_m2) or km2 (area_km2); a list number 1-5 or a name also work")
    ap.add_argument("--utm", default=None, help="projected CRS for areas: 47N, 32647 or EPSG:32647 (default: auto)")
    ap.add_argument("--allow-non-utm", action="store_true", help="accept a projected CRS that is not a UTM zone")
    ap.add_argument("--assume-l1-crs", action="store_true",
                    help="L1 without coordinate system: assume the raster's coordinate system")
    ap.add_argument("--cane-value", type=int, default=1)
    ap.add_argument("--nodata", type=int, default=None, metavar="VALUE",
                    help="value of the raster that means \"no image\", when the raster file does not say it (often 0)")
    ap.add_argument("--workers", type=int, default=None,
                    help="number of tiles processed in parallel (default: all cores)")
    ap.add_argument("--processes", type=int, default=None,
                    help="worker processes (default: planned from the memory budget; 1 = threads inside this program)")
    ap.add_argument("--threads", type=int, default=None,
                    help="threads per process (default: planned; processes x threads = parallel tiles)")
    ap.add_argument("--memory-mode", choices=("auto", "desktop", "container"), default="auto",
                    help="auto: container when a cgroup memory limit or MEM_GUARANTEE is set, else desktop")
    ap.add_argument("--keep-slivers", action="store_true")
    ap.add_argument("--keep-edge-gaps", action="store_true",
                    help="leave the cells empty that a clip of the raster along L1 dropped at its border (default: they take "
                         "the class of the cell beside them)")
    ap.add_argument("--no-filter", action="store_true", help="skip the majority filter")
    ap.add_argument("--neighbors", type=int, choices=(4, 8), default=4)
    ap.add_argument("--majority-threshold", choices=("majority", "half"), default="majority")
    ap.add_argument("--max-memory-gb", type=float, default=None,
                    help="memory budget (default: available memory minus the buffer)")
    ap.add_argument("--memory-buffer-gb", type=float, default=None,
                    help="memory kept free (default: 20%% of the available memory, between 0.5 and 1 GB)")
    ap.add_argument("--tile-size", type=int, default=None, help="tile edge in cells (default: planned)")
    ap.add_argument("--clean", action="store_true", help="remove the work folder (and the merge cache) after success")
    ap.add_argument("--summary-line", action="store_true",
                    help="also print the old one-line 'SUMMARY key=value' result for scripts")
    ap.add_argument("--ask", action="store_true", help="question-and-answer mode")
    safe_output()
    a = ap.parse_args(argv)
    start_run("Tool 1 (raster to remaining cane)", __file__, VERSION)

    ask = a.ask or len(sys.argv if argv is None else argv) <= (1 if argv is None else 0)
    common = dict(cane_value=a.cane_value, workers=a.workers, threshold=a.majority_threshold,
                  max_memory_gb=a.max_memory_gb, memory_buffer_gb=a.memory_buffer_gb,
                  tile_size=a.tile_size, clean=a.clean, processes=a.processes, threads=a.threads,
                  memory_mode=None if a.memory_mode == "auto" else a.memory_mode, summary_line=a.summary_line,
                  raster_nodata=a.nodata, keep_edge_gaps=a.keep_edge_gaps)
    if ask:
        res, problems, code = None, [], 0
        try:
            last = load_last_run()
            ans = None
            defaults = dict(raster=a.raster, l1=a.l1, out=a.out)
            if last and not last_inputs_exist(last):
                la = last.get("answers", {})
                defaults = dict(raster=a.raster or _existing(last.get("raster")), l1=a.l1 or _existing(last.get("l1")),
                                out=last["out"], do_filter=la.get("do_filter", True), neighbors=la.get("neighbors", 4),
                                utm=last.get("utm"), slivers=not la.get("keep_slivers", False),
                                min_acres=la.get("min_acres", 0.2), unit=unit_of_record(la).key)
                last = None    # its input files are gone: straight to the questions
            if last:
                describe_last(last)
                la = last.get("answers", {})
                if ask_yes_no("Continue the last run with these settings?", True):
                    ans = dict(raster=Path(last["raster"]), l1_path=Path(last["l1"]), out=Path(last["out"]),
                               min_acres=la.get("min_acres", 0.2), utm=pyproj.CRS(last["utm"]),
                               keep_slivers=la.get("keep_slivers", False), do_filter=la.get("do_filter", True),
                               neighbors=la.get("neighbors", 4), allow_non_utm=last.get("allow_non_utm", False),
                               assume_l1_crs=last.get("assume_l1_crs", False), unit=unit_of_record(la),
                               l1_layer=last.get("l1_layer"))
                    common.update(cane_value=la.get("cane_value", 1), threshold=la.get("threshold", "majority"),
                                  raster_nodata=la.get("nodata") if a.nodata is None else a.nodata,
                                  keep_edge_gaps=a.keep_edge_gaps or la.get("keep_edge_gaps", False))
                else:
                    epsg = pyproj.CRS(last["utm"]).to_epsg()
                    defaults = dict(raster=last["raster"], l1=last["l1"], out=last["out"],
                                    do_filter=la.get("do_filter", True), neighbors=la.get("neighbors", 4),
                                    utm=f"EPSG:{epsg}" if epsg else None, slivers=not la.get("keep_slivers", False),
                                    min_acres=la.get("min_acres", 0.2), unit=unit_of_record(la).key)
                    print()
            if ans is None:
                ans = ask_all(interactive, defaults)
            while ans:
                try:
                    res = run(**ans, **common, confirm_clean=_ask_clean, confirm_format=ask_format_switch)
                    break
                except DiskSpaceError as e:
                    print(f"\n{e}")
                    if not ask_yes_no("Choose another output path?", True):
                        problems, code = [e], 2
                        break
                    ans["out"] = ask_output(Path(ans["out"]).parent, Path(ans["out"]).stem, {})
        except (KeyboardInterrupt, SystemExit, UserError, Exception) as e:       # no traceback for the analyst
            problems, code = say_stop(e)
        if res:
            problems = result_problems(res)
            code = 3 if problems else 0
        close_window(res, problems, code)
        return
    if not (a.raster and a.l1 and a.out):
        ap.error("--raster, --l1 and --out are required (or run without arguments for questions)")
    try:
        utm = _validate_cli(a, ap)
    except (KeyboardInterrupt, Exception) as e:
        sys.exit(stop_run(e))
    unit, min_acres, given = cli_size(a.unit, a.min_acres, a.min_area, "--min-acres", "--min-area", ap)
    if min_acres > LARGE_ACRES and not a.keep_slivers:
        print(f"NOTE: {given} is large: pieces smaller than {size_in_unit(min_acres, unit)} are removed.")
    try:
        res = run(Path(clean_path(a.raster)), Path(clean_path(a.l1)), Path(clean_path(a.out)), min_acres,
                  utm, keep_slivers=a.keep_slivers, do_filter=not a.no_filter, neighbors=a.neighbors,
                  allow_non_utm=a.allow_non_utm, assume_l1_crs=a.assume_l1_crs, unit=unit, l1_layer=a.l1_layer,
                  **common)
    except (KeyboardInterrupt, Exception) as e:
        sys.exit(stop_run(e))
    problems = result_problems(res)
    end_run(problems)
    if problems:
        sys.exit(3)                         # the file is written, but a check of the saved file found a problem


if __name__ == "__main__":
    main()
