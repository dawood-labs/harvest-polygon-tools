"""Saved work of Tool 1 (tiles, merge, prepared L1) belongs to the program that made it: another program text never uses
it, and the lines about repaired L1 shapes are said again when it is used (synthetic coordinates only).
Run: python -m pytest -q tests/test_fix_tool1_saved_work.py"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_raster_checks import N, box, classes, cli, layer, lines, pc, raster, shapes_of  # noqa: E402

ROOT = Path(pc.__file__).resolve().parent


def holed():
    """A field whose hole lies along its outline (not valid): (the shape, its real area in acres)."""
    out, hole = box(20, 20, 120, 120), box(40, 20, 80, 70)
    return shapely.Polygon(out.exterior.coords, [hole.exterior.coords]), (out.area - hole.area) / pc.ACRE_M2


def program(folder, change=""):
    """A copy of the tool in its own folder, with another program text when wanted."""
    folder.mkdir()
    s = (ROOT / "preprocess_classified.py").read_text(encoding="utf-8")
    if change:
        assert "\ndef main(argv=None):" in s and "def clean_polygons(g, workers=1, report=None):" in s
        s = s.replace("\ndef main(argv=None):", "\n" + change + "\n\ndef main(argv=None):", 1)
    (folder / "preprocess_classified.py").write_text(s, encoding="utf-8")
    return folder / "preprocess_classified.py"


def start(tool, home, state, *args):
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), HARVEST_TOOLS_STATE_DIR=str(state))
    p = subprocess.run([sys.executable, *(["-I"] if sys.flags.isolated else []), str(tool), *map(str, args), "--utm", "31N",
                        "--workers", "2", "--max-memory-gb", "1", "--no-filter"], env=env, capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


# an earlier program with an error in the repair of L1: holes along the outline are filled
FAULT = """
_right = clean_polygons
def clean_polygons(g, workers=1, report=None):
    return _right(np.array([shapely.Polygon(x.exterior) if x is not None and x.geom_type == "Polygon" else x for x in g],
                           dtype=object), workers, report)
"""


def test_work_saved_by_another_program_is_not_used(tmp_path):
    f, want = holed()
    l1 = layer(tmp_path / "l1.gpkg", [f])
    r1 = raster(tmp_path / "r1.tif", np.ones((N, N), np.uint8))
    b = np.ones((N, N), np.uint8)
    b[150:] = 3
    r2 = raster(tmp_path / "r2.tif", b)
    old, new = program(tmp_path / "old", FAULT), program(tmp_path / "new")
    home, state = tmp_path / "home", tmp_path / "st"

    def acres(p):
        return sum(a for _, a in shapes_of(p))
    code, txt = start(old, home, state, "--raster", r1, "--l1", l1, "--out", tmp_path / "a.gpkg")
    assert code == 0 and acres(tmp_path / "a.gpkg") > want + 1, txt                       # the error of the old program
    for r, out in ((r1, "b.gpkg"), (r2, "c.gpkg"), (r1, "a.gpkg")):       # new name, next report, the same output
        code, txt = start(new, home, state, "--raster", r, "--l1", l1, "--out", tmp_path / out)
        assert code == 0 and abs(acres(tmp_path / out) - want) < 0.002, txt
        assert "Reusing saved work" not in txt and "already up to date" not in txt
    assert "made by an older version" in txt                                              # (the same output)
    code, txt = start(new, home, state, "--raster", r1, "--l1", l1, "--out", tmp_path / "d.gpkg")
    assert "Reusing saved work" in txt and abs(acres(tmp_path / "d.gpkg") - want) < 0.002       # its own work is used


def test_fingerprint_is_in_every_key(tmp_path, monkeypatch):
    l1, r = layer(tmp_path / "l.gpkg", [box(5, 5, 50, 50)]), raster(tmp_path / "r.tif", classes())
    a = dict(cane_value=1, do_filter=True, neighbors=4, threshold="majority", keep_slivers=False, min_acres=0.2)

    def keys():
        return [pc._hash(k) for k in pc.stage_keys(r, l1, tmp_path / "o.shp", pc.zone_crs(31, True), a)] + \
            [pc.l1_cache_key(l1, "EPSG:32631")]
    k = keys()
    assert keys() == k and pc.CODE_PRINT == pc.code_print()
    monkeypatch.setattr(pc, "CODE_PRINT", "other")
    assert not set(k) & set(keys())
    text = Path(pc.__file__).read_bytes().replace(b"\r\n", b"\n")
    (tmp_path / "dos.py").write_bytes(text.replace(b"\n", b"\r\n"))
    (tmp_path / "more.py").write_bytes(text + b"# a comment\n")
    (tmp_path / "unix.py").write_bytes(text)
    prints = []
    for name in ("unix", "dos", "more"):
        monkeypatch.setattr(pc, "__file__", str(tmp_path / f"{name}.py"))
        prints.append(pc.code_print())
    assert prints[0] == prints[1] != prints[2]


@pytest.mark.parametrize("lost", ["index", "folder"])
def test_repairs_of_l1_are_said_again_with_saved_work(tmp_path, monkeypatch, lost):
    home = tmp_path / "home" / "l1_prepared"
    monkeypatch.setattr(pc, "L1_CACHE_DIR", home)
    f, want = holed()
    l1 = layer(tmp_path / "l1.gpkg", [f])
    r = raster(tmp_path / "r.tif", np.ones((N, N), np.uint8))
    _, txt = cli(r, l1, tmp_path / "a.gpkg")
    said = lines(txt, "FIXED") + lines(txt, "WARNING")
    assert said and "L1" in said[0]
    if lost == "folder":
        shutil.rmtree(home)
    else:
        (home / pc.L1_CACHE_INDEX).write_text(json.dumps({"files": {}}))
    _, txt = cli(r, l1, tmp_path / "a.gpkg")                                               # up to date
    assert "already up to date" in txt and lines(txt, "FIXED") + lines(txt, "WARNING") == said
    b = np.ones((N, N), np.uint8)
    b[190:] = 3
    code, txt = cli(raster(tmp_path / "r2.tif", b), l1, tmp_path / "b.gpkg")               # the next report, the same L1
    assert code == 0 and lines(txt, "FIXED") + lines(txt, "WARNING") == said
    assert abs(sum(a for _, a in shapes_of(tmp_path / "b.gpkg")) - want) < 0.05

