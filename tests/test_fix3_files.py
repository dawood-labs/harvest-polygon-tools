"""Files that a broken copy or a stopped program left behind, each beside the good files that look like it (synthetic data only).
Run: python -m pytest -q tests/test_fix3_files.py"""
import errno
import sqlite3
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import preprocess_classified as pc  # noqa: E402
from test_cloud_and_checks import cli, warnings_of  # noqa: E402
from test_fix_shared_files import CELLS, zero  # noqa: E402
from test_fixed_inputs import fixes, save  # noqa: E402
from test_postprocess_remaining import B, quiet  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- rows of a .dbf
def table(p, n=12, text="some text"):
    """A layer with the columns note (80), predicted, block, word (80); (path, start of the rows, length, places of the columns)."""
    f = {"note": np.array([text] * n, dtype=object), "predicted": np.array(([81, 82] * n)[:n], np.int32),
         "block": np.arange(1, n + 1, dtype=np.int32), "word": np.array(["x"] * n, dtype=object)}
    save(p, [B(20 * i, 0, 20 * i + 20, 200) for i in range(n)], fields=f)
    b = p.with_suffix(".dbf").read_bytes()
    head, row = struct.unpack("<HH", b[8:12])
    size = [b[k + 16] for k in range(32, head - 1, 32)]
    return p, head, row, [1 + sum(size[:i]) for i in range(5)]


def opened(p):
    return quiet(pc.open_input, p, "FINAL layer")


def test_rows_that_end_in_zeros_stop(tmp_path):
    p, head, row, at = table(tmp_path / "f.shp")
    dbf, good = p.with_suffix(".dbf"), p.with_suffix(".dbf").read_bytes()
    for k, start, end, say in ((11, at[1] + 5, None, "the last row"), (11, at[0] + 4, None, "the last row"), (11, at[1], None, "the last row"),
                               (11, 1, None, "the last row"), (4, at[0] + 4, row, "row 5"), (4, at[2] - 1, row, "row 5"), (0, at[0] + 2, row, "row 1")):
        dbf.write_bytes(good)
        zero(dbf, head + k * row + start, None if end is None else head + k * row + end)
        with pytest.raises(pc.UserError, match=f"{say} of the .dbf is not complete"):
            opened(p)
    one, head, row, at = table(tmp_path / "one.shp", n=1)
    zero(one.with_suffix(".dbf"), head + at[1] + 5)
    with pytest.raises(pc.UserError, match="the last row of the .dbf is not complete"):
        opened(one)


def test_one_row_without_numbers_is_said(tmp_path):
    """Zeros from the start of a column on, the end of the file is there: a program may write a missing number like that."""
    p, head, row, at = table(tmp_path / "f.shp")
    zero(p.with_suffix(".dbf"), head + 4 * row + at[1], head + 5 * row)
    q, txt = opened(p)
    assert q == p and len(warnings_of(txt)) == 1 and "row 5 of its table has no number in predicted, block" in txt


def test_tables_of_programs_that_write_zeros_are_good(tmp_path):
    p, head, row, at = table(tmp_path / "f.shp")
    dbf, good = p.with_suffix(".dbf"), p.with_suffix(".dbf").read_bytes()

    def rows(fn, which=range(12)):
        b = bytearray(good)
        for k in which:
            r = b[head + k * row:head + (k + 1) * row]
            fn(r)
            b[head + k * row:head + (k + 1) * row] = r
        dbf.write_bytes(b)
        assert opened(p) == (p, "")

    def pad(r):                                                               # texts filled up with zeros
        r[at[0] + 9:at[1]], r[at[3] + 1:at[4]] = bytes(at[1] - at[0] - 9), bytes(at[4] - at[3] - 1)

    def empty(r):                                                              # and empty numbers written as zeros
        pad(r)
        r[at[2]:at[3]] = bytes(at[3] - at[2])

    def first(r):                                                             # numbers that end with a zero, as in C
        r[at[1]:at[2]] = b"81".ljust(at[2] - at[1], b"\0")
    rows(pad)
    rows(pad, [11])                                                           # one row changed by another program
    rows(pad, [3])
    rows(empty)
    rows(empty, range(0, 12, 2))
    rows(first)
    dbf.write_bytes(good[:-1])                                                # no mark at the end of the file
    assert opened(p) == (p, "")


def test_large_table_is_quick(tmp_path):
    p, head, row, at = table(tmp_path / "f.shp", n=4000)
    dbf = p.with_suffix(".dbf")
    b = dbf.read_bytes()
    n = 400_000
    big = tmp_path / "big.dbf"
    big.write_bytes(b[:4] + struct.pack("<I", n) + b[8:head] + b[head:head + 4000 * row] * (n // 4000) + b"\x1a")
    assert pc._dbf_rows(big, n, head, row) == (None, False)
    zero(big, head + 300_000 * row + at[0] + 3, head + 300_001 * row)
    assert pc._dbf_rows(big, n, head, row) == ("row 300,001 of the .dbf is not complete", True)


# ---------------------------------------------------------------- a GeoPackage with a -journal file
STOPPED = """import sqlite3, sys, os
db = sqlite3.connect(sys.argv[1], isolation_level=None)
db.execute("pragma cache_size=2")
for (t,) in db.execute("select name from sqlite_master where type='trigger'").fetchall():
    db.execute(f'drop trigger "{t}"')
db.execute("begin")
db.execute("update f set predicted = 82")
os._exit(0)
"""


def test_geopackage_with_an_unfinished_change(tmp_path):
    n = 720
    (tmp_path / "in").mkdir()
    g = [B(i % 40 * 5, i // 40 * 5, i % 40 * 5 + 5, i // 40 * 5 + 5) for i in range(n)]
    f = save(tmp_path / "in" / "f.gpkg", g, fields={"predicted": np.full(n, 81, np.int32)}, driver="GPKG", layer="f")
    l1 = save(tmp_path / "l1.gpkg", [B(0, 0, 200, 200)], driver="GPKG")
    subprocess.run([sys.executable, "-c", STOPPED, str(f)], check=True)
    before = {q.name: q.read_bytes() for q in (tmp_path / "in").iterdir()}
    assert "f.gpkg-journal" in before
    code, txt = cli(["--final", f, "--l1", l1, "--out", tmp_path / "o.gpkg", "--workers", "2", "--utm", "31N"])
    line = [x for x in fixes(txt) if "-journal" in x]
    assert code == 0 and len(line) == 1 and "the FINAL layer f.gpkg was not closed well" in line[0], txt
    assert "class 82 in FINAL" not in txt                                                # as before the change
    assert {q.name: q.read_bytes() for q in (tmp_path / "in").iterdir()} == before


@pytest.mark.parametrize("left", [b"", bytes(512)])
def test_finished_journal_needs_no_line(tmp_path, left):
    """Some programs empty the -journal file instead of deleting it: nothing is open."""
    f = save(tmp_path / "f.gpkg", CELLS, fields={"predicted": np.full(10, 81, np.int32)}, driver="GPKG")
    Path(str(f) + "-journal").write_bytes(left)
    assert opened(f) == (f, "") and len(pc.vector_read(f)[2]) == 10


# ---------------------------------------------------------------- a full disk while a result is written
def test_no_traceback_after_the_last_line():
    """An error in a half written file that Python cleans up at the end: not on the screen."""
    code = """import sys
sys.path.insert(0, sys.argv[1])
import preprocess_classified as pc
pc.start_run()
def g():
    try:
        yield 1
    finally:
        raise OSError(28, "No space left on device")
x = g()
next(x)
print("ERROR line")
pc.end_run(["the disk is full"], 1)
del x
"""
    r = subprocess.run([sys.executable, "-c", code, str(REPO)], capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip().endswith("RESULT: NOT OK: the disk is full") and r.stderr == ""


def test_full_disk_in_plain_words():
    for e in (OSError(errno.ENOSPC, "No space left on device"), RuntimeError("IO_ENOSPC"), sqlite3.OperationalError("database or disk is full")):
        assert "the disk is full" in pc.plain_error(e)
    import pyogrio.errors
    e = pyogrio.errors.FeatureError("Could not add feature to layer at index 0: sqlite3_exec(INSERT INTO gpkg_contents ...) failed")
    assert "could not be written into the work folder: the disk is probably full" in pc.plain_error(e) and "sqlite3" not in pc.plain_error(e)
    assert "unexpected error (RuntimeError: other)" in pc.plain_error(RuntimeError("other"))


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
