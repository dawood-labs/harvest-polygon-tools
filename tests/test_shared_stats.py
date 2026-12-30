"""The shared parts at work in Tool 3: inputs, output, verdict and exit codes (synthetic data only).
Run: python -m pytest -q tests/test_shared_stats.py"""
import json
import multiprocessing as mp
import os
import shutil
import re
import sys
import time
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import harvest_stats_excel as hs  # noqa: E402
import preprocess_classified as pc  # noqa: E402
from test_fixed_inputs import fixes, save, zipped  # noqa: E402
from test_harvest_stats_excel import (CRS, LEVEL1, LEVEL2, UNIT_BOXES, ask, cli, crop_squares, harvest_classes, hidden,  # noqa: E402
                                      run, stats_table, step_rule)
from test_shared_inputs import DEG, THAI, degrees, swapped  # noqa: E402

D1, D2 = "2026-01-10", "2026-01-20"
LV = ["region", "block"]
LAST = lambda txt: [x for x in txt.splitlines() if x.strip()][-1]          # noqa: E731
WARN = lambda txt: [x for x in txt.splitlines() if x.startswith("WARNING:")]          # noqa: E731


@pytest.fixture
def good(tmp_path):
    """Boundary, report and the workbook of a run without any problem."""
    crops = crop_squares()
    bp = save(tmp_path / "b.shp", UNIT_BOXES, fields={"region": np.array(LEVEL1, object), "block": np.array(LEVEL2, object)})
    r = save(tmp_path / f"rep_{D1}.shp", crops, fields={"predicted": np.array(harvest_classes(crops, step_rule(700)), np.int32)})
    res, txt, want = run(tmp_path, bp, LV, r, D1, "want.xlsx")
    assert LAST(txt) == "RESULT: OK" and not fixes(txt) and not WARN(txt)
    return tmp_path, bp, r, want, crops


def args(bp, r, *more):
    return ["--boundary", str(bp), "--levels", "region,block", "--report", str(r), "--utm", "31N", *map(str, more)]


def same(a, b):
    return stats_table(a)[:2] == stats_table(b)[:2]


def test_zipped_report_writes_beside_the_zip(good):
    d, bp, r, want, crops = good
    (d / "in").mkdir()
    z = zipped(d / "in", f"rep_{D1}.zip", sorted(d.glob(f"rep_{D1}.*")))
    zb = zipped(d / "in", "b.zip", sorted(d.glob("b.*")))
    code, txt = cli(args(zb, z))
    out = d / "in" / f"rep_{D1}_stats.xlsx"
    assert code == 0 and out.is_file() and same(out, want) and "RESULT: OK (2 problems fixed)" == LAST(txt), txt
    assert hidden(out)[0]["reports"][0]["file"]["path"] == str(z.resolve())           # the next report finds the zip
    rec = hs.load_last_run()
    assert rec["report"] == str(z.resolve()) and rec["boundary"] == str(zb.resolve())
    assert sorted(p.name for p in (d / "in").iterdir()) == ["b.zip", f"rep_{D1}.zip", f"rep_{D1}_stats.xlsx"]
    # the next report: the zip of the first one is found and read again
    r2 = save(d / "r2.shp", crops, fields={"predicted": np.array(harvest_classes(crops, step_rule(900)), np.int32)})
    shutil.rmtree(Path(pc.tempfile.gettempdir()) / "harvest_tools_inputs", ignore_errors=True)
    code, txt = cli(args(bp, r2, "--date", D2, "--previous", out))
    assert code == 0 and "earlier report" in txt and "NOT OK" not in txt, txt


def test_zipped_field_survey_goes_on_in_the_next_report(good):
    d, bp, r, _, crops = good
    f = save(d / "f.shp", UNIT_BOXES, fields={"field_id": np.arange(1, len(UNIT_BOXES) + 1), "name": np.array(LEVEL2, object)})
    z = zipped(d, "f.zip", sorted(d.glob("f.*")))
    code, txt = cli(args(bp, r, "--fields", z, "--field-id", "field_id", "--out", d / "s1.xlsx"))
    assert code == 0 and hidden(d / "s1.xlsx")[0]["fields"]["path"] == str(z.resolve()), txt
    f.unlink()
    r2 = save(d / "r2.shp", crops, fields={"predicted": np.array(harvest_classes(crops, step_rule(900)), np.int32)})
    code, txt = cli(args(bp, r2, "--date", D2, "--previous", d / "s1.xlsx", "--out", d / "s2.xlsx"))
    assert code == 0 and hs.FIELD_SHEET in txt and LAST(txt).startswith("RESULT: OK"), txt


def test_question_mode_with_a_zip(good, monkeypatch):
    d, bp, r, want, _ = good
    z = zipped(d, f"z_{D1}.zip", sorted(d.glob(f"rep_{D1}.*")))
    code, txt = cli(args(bp, z, "--out", d / "a.xlsx"))
    assert code == 0
    monkeypatch.setattr("builtins.input", lambda *a: (_ for _ in ()).throw(EOFError()))
    code, txt = cli(["--ask"])                                            # the window is closed at the first question
    assert code in (2, 130) and "RESULT: NOT OK" in txt and str(z.resolve()) not in txt.split("RESULT")[1]


@pytest.mark.parametrize("enc", ["UTF-8", "cp874"])
@pytest.mark.parametrize("folder", [False, True])
def test_thai_names_of_the_boundary(good, enc, folder):
    d, _, r, want, _ = good
    (d / "x").mkdir()
    names = np.array([THAI[0] if x == LEVEL1[0] else THAI[1] for x in LEVEL1], dtype=object)
    b = save(d / "x" / "b.shp", UNIT_BOXES, fields={"region": names, "block": np.array(LEVEL2, object)}, encoding=enc)
    b.with_suffix(".cpg").unlink(missing_ok=True)
    raw = bytearray(b.with_suffix(".dbf").read_bytes())
    raw[29] = 0
    b.with_suffix(".dbf").write_bytes(raw)
    _, txt, o = run(d, d / "x" if folder else b, LV, r, D1, "t.xlsx")
    assert len(fixes(txt)) == 1 and "wrong code page" in fixes(txt)[0] and not WARN(txt), txt
    assert {k[0] for k in hidden(o)[1]} == set(names)


@pytest.mark.parametrize("what", ["boundary", "report", "field survey"])
def test_latitude_and_longitude_exchanged(good, what, monkeypatch):
    monkeypatch.setattr(pc, "FAR_KM", 100)              # (these fields lie near longitude = latitude: 330 km from their mirror image)
    d, bp, r, want, crops = good
    f = save(d / "f.gpkg", UNIT_BOXES, fields={"field_id": np.arange(1, len(UNIT_BOXES) + 1)}, driver="GPKG")
    _, _, want = run(d, bp, LV, r, D1, "want2.xlsx", fields=f, field_id="field_id")
    cls = np.array(harvest_classes(crops, step_rule(700)), np.int32)
    bad = {"boundary": (UNIT_BOXES, {"region": np.array(LEVEL1, object), "block": np.array(LEVEL2, object)}),
           "report": (crops, {"predicted": cls}), "field survey": (UNIT_BOXES, {"field_id": np.arange(1, len(UNIT_BOXES) + 1)})}
    g, col = bad[what]
    x = save(d / "swapped.gpkg", swapped(degrees(g, CRS)), crs=DEG, fields=col, driver="GPKG")
    use = {"boundary": bp, "report": r, "field survey": f, what: x}
    _, txt, got = run(d, use["boundary"], LV, use["report"], D1, "s.xlsx", fields=use["field survey"], field_id="field_id")
    assert len(fixes(txt)) == 1 and "latitude and longitude" in fixes(txt)[0], txt
    a, b = hidden(got)[1], hidden(want)[1]
    assert a.keys() == b.keys() and all(abs(a[k][D1][c] - b[k][D1][c]) < 0.01 for k in b for c in b[k][D1])


# the same code and the same last line in both modes
def test_last_line_and_exit_code(good, monkeypatch):
    d, bp, r, want, crops = good
    code, txt = cli(args(bp, r, "--out", d / "ok.xlsx"))
    assert code == 0 and LAST(txt) == "RESULT: OK" and "Tool 3 (report to workbook), version" in txt.splitlines()[0]
    code, txt = cli(args(bp, d / "nothing.shp"))
    assert code == 2 and "RESULT: NOT OK: --report: file not found" in txt
    code, txt = cli(args(bp, r, "--out", d / "a.csv"))
    assert code == 2 and "--out must end with .xlsx" in txt
    real, less = hs._run, crops[:-20]
    r2 = save(d / "r2.shp", less, fields={"predicted": np.array(harvest_classes(less, step_rule(900)), np.int32)})
    more = ["--date", D2, "--previous", want, "--report-kind", "cumulative", "--out", d / "less.xlsx"]
    code, txt = cli(args(bp, r2, *more))
    assert code == 0 and "RESULT: OK WITH WARNINGS" in txt and re.search(r"whole crop area changed \(gap [\d.,]+ acres, [\d.]+ %\)", txt)
    given = dict(boundary=bp, levels=[{"field": f, "title": f} for f in LV], report=r2, date=D2, out=d / "less2.xlsx",
                 previous=want, utm="EPSG:32631")
    monkeypatch.setattr(hs.pc, "ask_all", lambda *a: given)
    monkeypatch.setattr(hs, "next_report", lambda last: None)
    code, txt = ask(["", ""], ["--ask", "--report-kind", "cumulative"])
    assert code == 0 and "RESULT: OK WITH WARNINGS" in txt and "the whole crop area changed (gap" in txt, txt

    def broken(*a, **kw):
        return dict(real(*a, **kw), check_ok=False)
    monkeypatch.setattr(hs, "_run", broken)
    given.update(report=r, date=D1, previous=None)
    assert cli(args(bp, r, "--out", d / "c.xlsx"))[0] == 3
    code, txt = ask(["", ""], ["--ask"])
    assert code == 3 and "RESULT: NOT OK: the table total differs from the report total" in txt
    assert "Press Enter to close" in txt.split("RESULT: NOT OK: ")[1]


def test_report_changed_during_the_run(good, monkeypatch):
    d, bp, r, _, _ = good
    real = hs.compute_report

    def touched(*a, **kw):
        res = real(*a, **kw)
        with open(r.with_suffix(".dbf"), "r+b") as fh:
            fh.seek(-3, 2)
            fh.write(b"9")
        t = time.time() + 30
        os.utime(r.with_suffix(".dbf"), (t, t))
        return res
    monkeypatch.setattr(hs, "compute_report", touched)
    code, txt = cli(args(bp, r, "--out", d / "o.xlsx"))
    assert any("was changed while the tool was running" in x for x in WARN(txt)) and "RESULT: OK WITH WARNINGS" in txt, txt


def test_output_folder_path_and_disk(good, monkeypatch):
    d, bp, r, want, _ = good
    code, txt = cli(args(bp, r, "--out", d / "new" / "deep" / "o.xlsx"))
    assert code == 0 and "does not exist -> it was made" in fixes(txt)[0] and same(d / "new" / "deep" / "o.xlsx", want)
    real = shutil.disk_usage
    monkeypatch.setattr(pc.shutil, "disk_usage", lambda p: real(p)._replace(free=1024 ** 2))
    code, txt = cli(args(bp, r, "--out", d / "full.xlsx"))
    assert code == 2 and "not enough disk space for the workbook" in txt and not (d / "full.xlsx").exists()
    monkeypatch.setattr(pc.shutil, "disk_usage", real)
    out = d / "o.xlsx"
    monkeypatch.setattr(pc, "WINDOWS", True)
    monkeypatch.setattr(pc, "WINDOWS_PATH", len(str(out.resolve())) + 15)
    assert len(str(hs.temp_path(out))) <= pc.WINDOWS_PATH and str(hs.joined_path(out)).startswith(pc.tempfile.gettempdir())
    code, txt = cli(args(bp, r, "--out", out))
    assert code == 0 and same(out, want), txt
    monkeypatch.setattr(pc, "WINDOWS_PATH", 20)
    code, txt = cli(args(bp, r, "--out", out))
    assert code == 2 and "too long for Windows" in txt


def _one(args_, q):
    q.put(cli(args_))


def test_two_runs_write_one_workbook(good):
    d, bp, r, want, _ = good
    out = d / "o.xlsx"
    q = mp.get_context("fork").Queue()
    ps = [mp.get_context("fork").Process(target=_one, args=(args(bp, r, "--out", out), q)) for _ in range(2)]
    lock = pc.acquire_lock(out.parent, f".{out.name}.lock", what=out.name, own=False)      # a live run holds the name
    for p in ps:
        p.start()
    got = [q.get(timeout=120) for _ in ps]
    for p in ps:
        p.join()
    pc.release_lock(lock)
    assert all(c == 0 and "another run is writing o.xlsx" in t for c, t in got), got
    assert not out.exists() and all(same(p, want) for p in d.glob("o_new*.xlsx")) and list(d.glob("o_new*.xlsx"))
    assert not list(d.glob(".o*"))                                                         # no lock, no temporary file
    code, txt = cli(args(bp, r, "--out", out))
    assert code == 0 and out.exists() and not fixes(txt)


def test_an_old_copy_beside_tool3(good, monkeypatch):
    d, bp, r, _, _ = good
    monkeypatch.setattr(hs, "VERSION", 99)
    code, txt = cli(args(bp, r, "--out", d / "o.xlsx"))
    assert code == 0 and "harvest_stats_excel.py is version 99 but" in WARN(txt)[0] and "RESULT: OK WITH WARNINGS: read the 1" in txt
    assert json.dumps(hidden(d / "o.xlsx")[0]).count("version 99") == 0


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
