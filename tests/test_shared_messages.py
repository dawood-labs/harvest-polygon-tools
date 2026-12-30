"""Messages and verdict of the tools: letters the screen cannot show, one version, the last line and the same exit code
in both modes (synthetic data only). Run: python -m pytest -q tests/test_shared_messages.py"""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402
import preprocess_classified as pc  # noqa: E402
from test_cloud_and_checks import base_args, case, cli  # noqa: E402
from test_fixed_inputs import save  # noqa: E402
from test_postprocess_remaining import B  # noqa: E402
from test_units_geometry_formats import exits, piped, small_raster  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
LAST = lambda txt: [x for x in txt.splitlines() if x.strip()][-1]          # noqa: E731


def tool(script, args, **env):
    return subprocess.run([sys.executable, str(script)] + [str(a) for a in args], capture_output=True, stdin=subprocess.DEVNULL,
                          env=dict(os.environ, **env), timeout=300)


def test_letters_the_log_cannot_show(tmp_path):
    """A log in cp1252 and a folder with Thai letters: the run ends well, the letters come out as '?'."""
    d = tmp_path / "\u0e44\u0e23\u0e48\u0e2d\u0e49\u0e2d\u0e22"
    d.mkdir()
    r, l1 = small_raster(d)
    p = tool(ROOT / "preprocess_classified.py", ["--raster", r, "--l1", l1, "--out", d / "o.gpkg", "--workers", 2,
                                                 "--max-memory-gb", 1], PYTHONIOENCODING="cp1252")
    assert p.returncode == 0, p.stderr[-800:]
    out = p.stdout.decode("cp1252")
    assert (d / "o.gpkg").is_file() and "???" in out and LAST(out).startswith("RESULT: OK")
    q = tool(ROOT / "postprocess_remaining.py", ["--final", d / "o.gpkg", "--l1", l1, "--out", d / "p.gpkg", "--workers", 2,
                                                 "--max-memory-gb", 1], PYTHONIOENCODING="cp1252")
    assert q.returncode == 0 and "???" in q.stdout.decode("cp1252")


def test_versions_are_printed_and_compared(tmp_path):
    for t in pc.TOOL_FILES:
        if (ROOT / t).is_file():
            shutil.copy(ROOT / t, tmp_path / t)
    bad = ["--final", "x", "--l1", "y", "--out", tmp_path / "o.gpkg"]
    p = tool(tmp_path / "postprocess_remaining.py", bad).stdout.decode()
    assert f"version {ppr.VERSION}" in p and "WARNING" not in p and ppr.VERSION == pc.VERSION
    f = tmp_path / "postprocess_remaining.py"
    f.write_text(f.read_text().replace(f"\nVERSION = {ppr.VERSION} ", "\nVERSION = 99 "))
    p = tool(f, bad).stdout.decode()
    w = [x for x in p.splitlines() if x.startswith("WARNING:")]
    assert len(w) == 1 and "99" in w[0] and str(pc.VERSION) in w[0] and "all three" in w[0]
    f.write_text(re.sub(r"\nVERSION = \d+ .*", "", f.read_text()))                     # an old copy: no number at all
    p = tool(tmp_path / "preprocess_classified.py", ["--raster", "x", "--l1", "y", "--out", tmp_path / "o.gpkg"]).stdout.decode()
    w = [x for x in p.splitlines() if x.startswith("WARNING:")]
    assert len(w) == 1 and "postprocess_remaining.py in this folder has no version number" in w[0], p


def test_last_line_and_exit_code_in_both_modes(tmp_path, monkeypatch):
    l1, f2, r1 = case(tmp_path)
    f2 = save(tmp_path / "most.gpkg", [B(0, 0, 200, 140)], driver="GPKG")        # little new harvest
    small = save(tmp_path / "small.gpkg", [B(0, 0, 200, 10)], driver="GPKG")
    args = base_args(f2, l1, r1)
    code, txt = cli(args + ["--cloud", small, "--out", tmp_path / "ok.gpkg"])
    assert code == 0 and LAST(txt) == "RESULT: OK"
    code, txt = cli(base_args(save(tmp_path / "np.shp", [B(0, 0, 200, 140)], crs=None), l1, r1) + ["--cloud", small, "--out", tmp_path / "f.gpkg"])
    assert code == 0 and LAST(txt) == "RESULT: OK (1 problem fixed)"
    big = save(tmp_path / "c.gpkg", [B(0, 0, 200, 190)], driver="GPKG")
    code, txt = cli(args + ["--cloud", big, "--out", tmp_path / "w.gpkg"])
    assert code == 0 and LAST(txt).startswith("RESULT: OK WITH WARNINGS: read the 2 WARNING lines above")
    code, txt = exits(ppr.main, ["--final", "nothing.shp", "--l1", str(l1), "--out", str(tmp_path / "x.gpkg")])
    assert code == 2 and "RESULT: NOT OK: --final: file not found" in txt

    real = ppr.write_output

    def one_acre_lost(*a, **k):
        res, written, note = real(*a, **k)
        res["saved82"] -= 1.0
        return res, written, note
    monkeypatch.setattr(ppr, "write_output", one_acre_lost)
    code, txt = cli(args + ["--out", tmp_path / "bad.gpkg"])
    assert code == ppr.EXIT_NOT_EQUAL and LAST(txt).startswith("RESULT: NOT OK: ")
    # question mode, the same run again ("" = continue with these settings): the same line and the same code
    (code, txt), _ = piped(exits, [""] * 3, ppr.main, ["--ask"])
    assert code == ppr.EXIT_NOT_EQUAL and "RESULT: NOT OK: " in txt, txt[-600:]
    assert "Press Enter to close" in txt.split("RESULT: NOT OK: ")[1]


def test_tool1(tmp_path, monkeypatch):
    r, l1 = small_raster(tmp_path)
    args = ["--raster", str(r), "--l1", str(l1), "--out", str(tmp_path / "o.gpkg"), "--workers", "2", "--max-memory-gb", "1"]
    real = pc.geometry_check
    monkeypatch.setattr(pc, "geometry_check", lambda p, **kw: dict(real(p, **kw), invalid=1, invalid_reasons=["x"]))
    code, txt = exits(pc.main, args)
    assert code == 3 and "RESULT: NOT OK: the saved file has geometry problems" in txt
    monkeypatch.setattr(pc, "geometry_check", real)
    code, txt = exits(pc.main, args + ["--out", str(tmp_path / "o2.gpkg"), "--clean"])
    assert code == 0 and "RESULT: OK" in txt


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
