"""Saved work of postprocess_remaining.py: never used by other code, and every run says what was repaired
(synthetic coordinates only). Run: python -m pytest -q tests/test_fix_tool2_saved.py"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402
from test_cloud_and_checks import case, classed, run  # noqa: E402
from test_fixed_inputs import fixes, result  # noqa: E402
from test_postprocess_remaining import ACRE, B, write  # noqa: E402
from test_roles_inputs import field, warns  # noqa: E402


@pytest.fixture
def d(tmp_path):
    return tmp_path


def bow(x0, y0, x1, y1):
    """A polygon whose outline crosses itself: two triangles, half the box."""
    b = B(x0, y0, x1, y1).bounds
    return shapely.Polygon([(b[0], b[1]), (b[2], b[3]), (b[2], b[1]), (b[0], b[3])])


# ---------------------------------------------------------------- other code
@pytest.mark.parametrize("out", ["a.gpkg", "b.gpkg"])
def test_work_of_other_code_is_never_used(d, monkeypatch, out):
    """A version that fills the hole of L1 in its repair saves its work; the tool of today must not take it over, for the
    same output name and for another one."""
    p = shapely.Polygon(B(0, 0, 200, 200).exterior, [B(50, 0, 100, 60).exterior])     # the hole lies along the shell: invalid
    l1, f = write(d / "l1.gpkg", [p]), write(d / "f.gpkg", [B(0, 100, 200, 200)])
    with monkeypatch.context() as m:
        m.setattr(ppr, "CODE_ID", "another version")
        m.setattr(ppr.pc, "repair", lambda g, *a, **k: np.array([shapely.Polygon(x.exterior) for x in np.atleast_1d(g)]))
        old = run(f, l1, d / "a.gpkg")[0]
    assert abs(old["l1_union_acres"] - 40000 / ACRE) < 1e-6
    res, txt = run(f, l1, d / out)
    assert abs(res["l1_union_acres"] - (40000 - 3000) / ACRE) < 1e-6 and abs(res["acres82"] - 17000 / ACRE) < 1e-4
    assert "eusing" not in txt and "up to date" not in txt and ("made by another version of the tool" in txt) == (out == "a.gpkg")


def test_any_change_of_the_source_text_makes_old_work_useless(d):
    """The three scripts as programs: one more comment in the tool, then in the shared file."""
    root = Path(__file__).resolve().parents[1]
    (d / "tool").mkdir()
    for n in ("postprocess_remaining.py", "preprocess_classified.py"):
        shutil.copy(root / n, d / "tool" / n)
    l1, f = write(d / "l1.gpkg", [B(0, 0, 200, 200)]), write(d / "f.gpkg", [B(0, 0, 200, 100)])
    env = dict(os.environ, HARVEST_TOOLS_STATE_DIR=str(d / "state"), HOME=str(d))

    def go(out):
        p = subprocess.run([sys.executable, str(d / "tool" / "postprocess_remaining.py"), "--final", str(f), "--l1", str(l1), "--out",
                            str(d / out), "--workers", "2", "--max-memory-gb", "2", "--utm", "31N"], capture_output=True, text=True, env=env)
        assert p.returncode == 0, p.stdout + p.stderr
        return p.stdout
    assert "Reusing saved work" not in go("a.gpkg")
    assert "Reusing saved work" in go("b.gpkg") and "already up to date" in go("a.gpkg")       # the same code: reused
    for name in ("postprocess_remaining.py", "preprocess_classified.py"):
        with open(d / "tool" / name, "a", encoding="utf-8") as h:
            h.write("# one more line\n")
        txt = go("a.gpkg")
        assert "made by another version of the tool" in txt and "already up to date" not in txt and "stage 1 overlay" in txt
        assert "Reusing saved work" not in go(f"c_{name[:4]}.gpkg") or "stage 1 overlay" in txt


# ---------------------------------------------------------------- what was repaired is said every time
def test_repairs_are_said_in_every_run(d):
    """Bow-ties in FINAL, L1, the previous reports and the cloud: the same FIXED and WARNING lines in the first run, with
    another output name (saved work), with the identical command, and when only the writing runs again."""
    l1 = write(d / "l1.gpkg", [B(0, 0, 200, 200), bow(300, 0, 400, 100)])
    f = write(d / "f.gpkg", [B(0, 0, 200, 50), bow(0, 50, 100, 100), B(300, 0, 400, 100)])
    old = classed(d / "p_2026-01-01.gpkg", [bow(100, 150, 200, 200), B(0, 0, 200, 150), B(0, 150, 100, 200), B(300, 0, 400, 100)],
                  [82, 81, 81, 81])
    prev = field(d / "p_2026-01-05.gpkg", [bow(0, 150, 100, 200), B(0, 0, 200, 150), B(100, 150, 200, 200), B(300, 0, 400, 100)],
                 "Class", ["Harvested", "Remaining", "Remaining", "Remaining"], dtype=object)
    cloud = write(d / "c.gpkg", [bow(0, 0, 40, 40)])
    kw = dict(prev=[old, prev], cloud=cloud)
    lines = lambda txt: sorted(x for x in txt.splitlines() if x.startswith(("FIXED:", "WARNING:")))          # noqa: E731
    res, txt = run(f, l1, d / "a.gpkg", **kw)
    first = lines(txt)
    for what in ("L1", "FINAL", "previous report", f"previous report {old.name}", "cloud"):
        assert len([x for x in first if x.startswith(f"WARNING: {what}: the repair changed the area of 1 shape")]) == 1, (what, txt)
        assert len([x for x in first if x.startswith(f"FIXED: {what}: shapes with problems -> 1 invalid polygon")]) == 1, what
    assert len([x for x in first if "stores its classes as words" in x or "its field 'Class' is used" in x]) >= 1
    for out, more, word in (("b.gpkg", {}, "Reusing saved work"), ("a.gpkg", {}, "already up to date"),
                            ("a.gpkg", dict(unit="hectares"), "reusing the saved cloud step")):
        res2, txt = run(f, l1, d / out, **kw, **more)
        assert word in txt and [x.split(" (area")[0].split(" Look at")[0] for x in lines(txt) if ": the repair" in x or ": shapes with" in x] \
            == [x.split(" (area")[0].split(" Look at")[0] for x in first if ": the repair" in x or ": shapes with" in x], (out, txt)
        if not more:
            assert lines(txt) == first and result(res2["written"]) == result(res["written"])


def test_repairs_are_said_when_the_overlay_goes_on_after_a_stop(d, monkeypatch):
    l1, _, r1 = case(d)
    f = write(d / "f.gpkg", [B(0, 0, 200, 50), bow(0, 50, 100, 100)])
    want = run(f, l1, d / "want.gpkg", prev=r1)[0]
    shutil.rmtree(d / "want_work")
    with monkeypatch.context() as m:
        m.setattr(ppr, "run_pool", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
        with pytest.raises(KeyboardInterrupt):
            run(f, l1, d / "o.gpkg", prev=r1)
    res, txt = run(f, l1, d / "o.gpkg", prev=r1)
    assert "inputs read" not in txt and len(warns(txt, "FINAL: the repair changed")) == 1 and "FINAL: shapes" in " ".join(fixes(txt))
    assert res["final_acres"] == pytest.approx(want["final_acres"]) and result(res["written"]) == result(want["written"])


def test_good_inputs_stay_silent_when_saved_work_is_used(d):
    l1, f2, r1 = case(d)
    for out in ("a.gpkg", "b.gpkg", "a.gpkg"):
        txt = run(f2, l1, d / out, prev=r1, cloud=write(d / "c.gpkg", [B(0, 0, 50, 150)]))[1]
        assert "FIXED" not in txt and not warns(txt, "repair")


# ---------------------------------------------------------------- files of the user beside the output
def test_files_with_names_like_the_unfinished_result_stay(d):
    l1, f2, r1 = case(d)
    mine = classed(d / "o__partial.gpkg", [B(0, 0, 10, 10)], [7])
    before = mine.read_bytes()
    left = d / f"o__partial_{ppr.pc._temp_mark()[:5]}99999999.gpkg"                # of a killed run: no such program
    left.write_bytes(b"x")
    run(f2, l1, d / "o.gpkg", prev=r1)
    assert mine.read_bytes() == before and not left.exists() and not list(d.glob("*__partial_*"))


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
