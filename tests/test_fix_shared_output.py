"""Names the tool makes up, its files of a moment, --clean, errors in plain words, and the lock (synthetic data only).
Run: python -m pytest -q tests/test_fix_shared_output.py"""
import errno
import json
import multiprocessing
import os
import re
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import harvest_stats_excel as hs  # noqa: E402
import postprocess_remaining as ppr  # noqa: E402
import preprocess_classified as pc  # noqa: E402
from test_cloud_and_checks import cli  # noqa: E402
from test_fixed_inputs import fixes, save  # noqa: E402
from test_postprocess_remaining import B, quiet, read_out  # noqa: E402
from test_units_geometry_formats import exits, small_raster  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DEG = "EPSG:4326"
LAST = lambda txt: [x for x in txt.splitlines() if x.strip()][-1]          # noqa: E731


@pytest.fixture
def t1(tmp_path):
    r, l1 = small_raster(tmp_path, "l1.shp", driver="ESRI Shapefile")

    def go(out, *more, l1=l1):
        return exits(pc.main, ["--raster", str(r), "--l1", str(l1), "--out", str(out), "--workers", "2", "--max-memory-gb", "1", *more])
    return tmp_path, l1, go


def files(d, form):
    return {p.name: p.read_bytes() for p in d.glob(form) if p.is_file()}


# ----------------------------------------------------------------
def test_a_made_up_name_never_replaces_a_file(t1):
    d, l1, go = t1
    assert go(d / "good.shp")[0] == 0
    want = read_out(d / "good.shp", DEG)
    save(d / "l1_new.shp", [B(0, 0, 9, 9)], fields={"who": np.array([7])})
    (d / "l1_new2.dbf").write_bytes(b"mine")                               # a table alone also has its name
    mine, inp = files(d, "l1_new*"), files(d, "l1.*")
    code, txt = go(l1)
    assert code == 0 and "would replace the L1 layer -> the result is written as l1_new3.shp" in fixes(txt)[0]
    assert files(d, "l1.*") == inp and {n: b for n, b in files(d, "l1_new*").items() if not n.startswith("l1_new3")} == mine
    got = read_out(d / "l1_new3.shp", DEG)
    assert len(got[0]) == len(want[0]) and (got[2] == want[2]).all()


def test_second_run_leaves_the_workbook_of_the_user(tmp_path):
    out = tmp_path / "a.xlsx"
    (tmp_path / "a_new.xlsx").write_text("mine")
    (a, la), _ = quiet(pc.claim_output, out)
    (b, lb), txt = quiet(pc.claim_output, out)
    (c, lc), _ = quiet(pc.claim_output, out)
    assert (a.name, b.name, c.name) == ("a.xlsx", "a_new2.xlsx", "a_new3.xlsx")
    assert "another run is writing a.xlsx -> this result is written as a_new2.xlsx" in txt
    for x in (la, lb, lc):
        pc.release_lock(x)
    assert [p.name for p in tmp_path.iterdir()] == ["a_new.xlsx"]


def test_other_made_up_names(tmp_path, monkeypatch):
    monkeypatch.setattr(pc.time, "strftime", lambda *a: "_T")
    (tmp_path / "a_new_T.shp").write_text("x")
    assert pc.beside(tmp_path / "a.shp", stamp=True).name == "a_new_T2.shp"
    assert pc.free_name(tmp_path / "b_2026.shp") == tmp_path / "b_2026.shp"
    (tmp_path / "b_2026.shp").write_text("x")
    assert pc.free_name(tmp_path / "b_2026.shp").name == "b_2026_2.shp"
    (tmp_path / "big.gpkg").write_text("x")
    monkeypatch.setattr(pc, "SHP_LIMIT", 10)
    assert quiet(pc.too_large_for_shp, tmp_path / "big.shp", 11)[0].name == "big_new_T.gpkg"


# ----------------------------------------------------------------
def test_files_named_old_and_partial_stay(t1):
    d, _, go = t1
    dead = subprocess.Popen([sys.executable, "-c", ""])
    dead.wait()
    mark = pc._temp_mark().split("_")[0]
    for n in ("o__old", "o__partial", "o__partial_0000_1"):
        save(d / f"{n}.shp", [B(0, 0, 9, 9)])
    save(d / f"o__partial_{mark}_{os.getppid()}.shp", [B(0, 0, 9, 9)])               # a run that is alive
    mine = files(d, "o__*")
    save(d / f"o__partial_{mark}_{dead.pid}.shp", [B(0, 0, 9, 9)])                   # left by a run that was stopped
    for more in ((), ("--min-acres", "0.5")):                                         # written, then replaced
        assert go(d / "o.shp", *more)[0] == 0
        assert files(d, "o__*") == mine
    assert len(read_out(d / "o.shp", DEG)[0])


def test_short_name_for_a_moment(tmp_path):
    long = tmp_path / ("n" * 240 + ".shp")
    t = pc.temp_output(long)
    assert len(t.name) < 60 and "__partial" in t.name and t.suffix == ".shp"
    t.write_text("x")
    assert pc.temp_output(long) == t and not t.exists()


# ----------------------------------------------------------------
@pytest.mark.parametrize("how", ["zip", "no shx"])
def test_clean_does_not_blame_the_input(t1, how):
    d, l1, go = t1
    if how == "zip":
        with zipfile.ZipFile(d / "z.zip", "w") as z:
            for p in d.glob("l1.*"):
                z.write(p, p.name)
        l1 = d / "z.zip"
    else:
        l1.with_suffix(".shx").unlink()
    code, txt = go(d / "a.gpkg", "--clean", l1=l1)
    assert code == 0 and "was changed while" not in txt and LAST(txt).endswith("read the 1 WARNING line above (1 problem fixed)") and "outside the raster" in txt and not (d / "a_work").exists()
    f = save(d / "f.gpkg", [B(0, 0, 9, 9)], driver="GPKG")
    l2 = save(d / "l2.shp", [B(0, 0, 9, 9), B(9, 0, 18, 9)])
    l2.with_suffix(".shx").unlink()
    code, txt = cli(["--final", f, "--l1", l2, "--out", d / "b.gpkg", "--clean", "--workers", "2"])
    assert code == 0 and "was changed while" not in txt


def test_a_real_change_is_still_said_with_clean(t1, monkeypatch):
    d, l1, go = t1
    l1.with_suffix(".shx").unlink()
    real = pc.clean_inputs

    def meanwhile(work):
        os.utime(l1, ns=(1, 1))
        for p in (Path(work) / "inputs").rglob("*.dbf"):
            p.write_bytes(p.read_bytes() + b" ")
        return real(work)
    monkeypatch.setattr(pc, "clean_inputs", meanwhile)
    code, txt = go(d / "a.gpkg", "--clean")
    assert code == 0 and txt.count("WARNING: the input l1.shp was changed while the tool was running. Run it again") == 1


# ----------------------------------------------------------------
def start(code, *args):
    p = subprocess.run([sys.executable, "-c", f"import sys\nsys.path.insert(0, {str(ROOT)!r})\nimport preprocess_classified as pc, "
                        f"postprocess_remaining as ppr, harvest_stats_excel as hs\n{code}"] + [str(a) for a in args],
                       capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300)
    return p.returncode, p.stdout, p.stderr


BOOM = {"memory": ("MemoryError()", "there is not enough memory for this run"),
        "disk": ("OSError(28, 'No space left on device')", "the disk is full"),
        "other": ("KeyError('x')", "the run stopped on an unexpected error (KeyError: 'x')")}


@pytest.mark.parametrize("kind", list(BOOM))
def test_an_error_is_one_plain_line_and_the_verdict_is_last(t1, kind):
    d, l1, _ = t1
    error, say = BOOM[kind]
    boom = f"def boom(*a, **k): raise {error}\npc.write_vector = boom\n"
    cases = [(boom + "pc.main()", ["--raster", d / "r.tif", "--l1", l1, "--out", d / "a.gpkg"])]
    f = save(d / "f.gpkg", [B(0, 0, 200, 100)], driver="GPKG")
    l2 = save(d / "l2.gpkg", [B(0, 0, 200, 200)], driver="GPKG")
    cases += [(boom + "ppr.main()", ["--final", f, "--l1", l2, "--out", d / "b.gpkg", "--workers", 2]),
              (boom.replace("pc.write_vector", "pc.gate") + "ppr.main()", ["--check", f, "--l1", l2]),
              (boom.replace("pc.write_vector", "pc.settle_crs") + "pc.main()", ["--raster", d / "r.tif", "--l1", l1, "--out", d / "c.gpkg"])]
    save(d / "f.gpkg", [B(0, 0, 200, 100)], fields={"predicted": np.array([81])}, driver="GPKG")
    for code, args in cases:
        rc, out, err = start(code, *args)
        assert rc == 1 and LAST(out).startswith(f"RESULT: NOT OK: {say}"), (out[-500:], err)
        assert "Traceback" not in out + err and "ERROR: " + say in err and out.count("RESULT:") == 1
        details = Path(re.search(r"The details for support are in (.+)", err).group(1))
        assert "Traceback" in details.read_text() and "boom" in details.read_text()
        details.unlink()


def test_plain_words():
    assert "Choose a shorter output name" in pc.plain_error(OSError(errno.ENAMETOOLONG, "x", "/a/b.shp"))
    assert "(b.shp)" in pc.plain_error(PermissionError(13, "x", "/a/b.shp")) and "open in another program" in pc.plain_error(PermissionError(13, "x"))
    assert "disk is full" in pc.plain_error(RuntimeError("sqlite: database or disk is full"))
    assert pc.plain_error(pc.UserError("as it is")) == "as it is"


def test_a_name_that_is_too_long_stops_before_the_work(t1):
    d, l1, go = t1
    f = save(d / "f.gpkg", [B(0, 0, 9, 9)], driver="GPKG")
    for name in ("n" * 248, "\u0e01" * 84):                                 # (a Thai letter counts three bytes on some systems)
        for code, txt in (go(d / f"{name}.shp"), exits(ppr.main, ["--final", str(f), "--l1", str(f), "--out", str(d / f"{name}.shp")])):
            assert code == 2 and "the name of the output is too long" in txt and "Traceback" not in txt
    code, txt = go(d / ("n" * 230 + ".shp"))
    assert code == 0 and (d / ("n" * 230 + ".shp")).is_file()


# ----------------------------------------------------------------
def _hold(work, gate, seen, n):
    import contextlib
    import io
    got = 0
    for k in range(n):
        gate.wait()
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                lock = pc.acquire_lock(work, f"{k}.lock", what="x")
            got = 1
        except pc.UserError:
            got = 0
        with seen.get_lock():
            seen[k] += got
        gate.wait()                                  # everybody has tried: only now it is given back
        if got:
            pc.release_lock(lock)


@pytest.mark.parametrize("dead", [False, True])
def test_two_runs_at_the_same_moment_never_both_hold_the_lock(tmp_path, dead):
    n = 60
    if dead:                                         # the lock of a run that ended is there: only one may take it over
        gone = subprocess.Popen([sys.executable, "-c", ""])
        gone.wait()
        for k in range(n):
            (tmp_path / f"{k}.lock").write_text(json.dumps({"pid": gone.pid, "started": "2026-01-01 00:00:00", "host": pc.platform.node()}))
    ctx = multiprocessing.get_context("fork" if os.name != "nt" else "spawn")
    gate, seen = ctx.Barrier(3), ctx.Array("i", n)
    ps = [ctx.Process(target=_hold, args=(tmp_path, gate, seen, n)) for _ in range(3)]
    [p.start() for p in ps]
    [p.join() for p in ps]
    assert list(seen) == [1] * n and not list(tmp_path.iterdir())


def test_an_empty_lock_is_waited_for(tmp_path, monkeypatch):
    lock = tmp_path / "o.lock"
    lock.write_text("")
    other = ("import json, sys, time; from pathlib import Path; time.sleep(0.6); "
             "Path(sys.argv[1]).write_text(json.dumps({'pid': __import__('os').getpid(), 'started': time.strftime('%Y-%m-%d %H:%M:%S'), "
             "'host': __import__('platform').node()})); time.sleep(20)")
    p = subprocess.Popen([sys.executable, "-c", other, str(lock)])
    try:
        with pytest.raises(pc.UserError, match=f"another run .process {p.pid}"):
            quiet(pc.acquire_lock, tmp_path, "o.lock", "o.shp")
    finally:
        p.kill()
        p.wait()
    lock.write_text("")                              # nobody writes it: a run that ended in that moment
    monkeypatch.setattr(pc, "LOCK_WAIT", 0.3)
    t = time.time()
    got, txt = quiet(pc.acquire_lock, tmp_path, "o.lock", "o.shp")
    assert time.time() - t >= 0.3 and "was still locked by a run that ended early" in txt and json.loads(got.read_text())["pid"] == os.getpid()


def test_lock_on_a_disk_without_links(tmp_path, monkeypatch):
    def no(*a, **k):
        raise OSError(errno.EPERM, "no links here")
    monkeypatch.setattr(pc.os, "link", no)
    lock = pc.acquire_lock(tmp_path, "a.lock", "a", own=False)
    with pytest.raises(pc.UserError):
        pc.acquire_lock(tmp_path, "a.lock", "a", own=False)
    pc.release_lock(lock)
    assert not list(tmp_path.iterdir()) and hs.pc is pc


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
