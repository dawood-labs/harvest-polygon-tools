"""Tool 3: a boundary folder with a damaged file that is not needed, letters that are judged in one place, a full temporary
folder. Every fault is tested beside the good cases that look like it. Synthetic data only."""
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import shapely

import harvest_stats_excel as hs
from test_harvest_stats_excel import CRS, UNIT_BOXES, B, boundary, cli, crop_squares, harvest_classes, report, run, stats_table, step_rule
from test_harvest_stats_excel import write
from test_stats_report_date import D1, LV, lines, same_table

THAI = ["หนองบัว", "ภูเขียว", "ท่าตูม", "โคกสูง"]


@pytest.fixture
def good(tmp_path):
    crops = crop_squares()
    r = report(tmp_path / f"r_{D1}.gpkg", crops, harvest_classes(crops, step_rule(700)))
    (tmp_path / "f").mkdir()
    b = boundary(tmp_path / "f" / "areas.shp")
    _, txt, want = run(tmp_path, tmp_path / "f", LV, r, D1, "want.xlsx")
    assert txt.splitlines()[-1] == "RESULT: OK" and "left out" not in txt
    return tmp_path, b, r, want


def flags(b, r, out, levels=LV):
    return [str(x) for x in ("--boundary", b, "--report", r, "--date", D1, "--utm", "31N", "--out", out)] + (
        ["--levels", ",".join(levels)] if levels else [])


def half(p):
    raw = p.read_bytes()
    p.write_bytes(raw[:len(raw) // 2])
    return p


# ---------------------------------------------------------------- the folder
@pytest.mark.parametrize("what, line", [("report", "NOTE"), ("empty", "NOTE"), ("other", "NOTE"), ("copy", "WARNING"),
                                        ("no table", "WARNING"), ("json", "WARNING")])
def test_a_damaged_file_that_the_boundary_does_not_need(good, what, line):
    d, b, r, want = good
    q = b.parent / {"empty": "zz.gpkg", "json": "zz.geojson"}.get(what, "zz.shp")
    if what == "report":
        half(report(q, crop_squares(), harvest_classes(crop_squares(), step_rule(100))))
    elif what == "empty":
        q.write_bytes(b"")
    elif what == "json":
        q.write_text('{"type": "FeatureCollection", "features": [{"type": "Fea')
    elif what == "other":
        half(write(q, UNIT_BOXES, {"road": ["a", "b", "c", "d"]}))
    else:
        boundary(q)
        half(q) if what == "copy" else q.with_suffix(".dbf").unlink()
    before = {p.name: p.read_bytes() for p in b.parent.iterdir()}
    _, txt, o = run(d, b.parent, LV, r, D1, "o.xlsx")
    same_table(o, want)
    assert q.name in txt and not lines(txt, "FIXED") and len(lines(txt, "WARNING")) == (line == "WARNING"), txt
    if line == "NOTE":
        assert txt.splitlines()[-1] == "RESULT: OK" and f"left out {q.name}" in txt
    assert {p.name: p.read_bytes() for p in b.parent.iterdir()} == before


def test_a_damaged_level_still_stops(good):
    """The levels are not all in the whole files, or nothing says which file is one: never a workbook that lacks a level."""
    d, _, r, _ = good
    f = d / "levels"
    f.mkdir()
    write(f / "region.shp", [B(0, 1000, 2000, 2000), B(0, 0, 2000, 1000)], {"region": ["North", "South"]})
    write(f / "block.shp", UNIT_BOXES, {"block": ["a", "b", "c", "d"]})
    _, txt, want = run(d, f, [], r, D1, "w.xlsx")
    zone = write(f / "zone.shp", [B(0, 0, 2000, 2000)], {"zone": ["Z"]})
    half(zone)
    code, txt = cli(flags(f, r, d / "a.xlsx", None))
    assert code == 2 and "zone.shp is damaged" in txt and "name the level fields with --levels" in txt and "Traceback" not in txt, txt
    _, txt, o = run(d, f, ["region", "block"], r, D1, "o.xlsx")                       # now it is known that zone is not wanted
    same_table(o, want)
    assert "left out zone.shp (damaged, not needed)" in txt and not lines(txt, "WARNING"), txt
    code, txt = cli(flags(f, r, d / "c.xlsx", ["zone", "region", "block"]))
    assert code == 2 and "zone.shp is damaged" in txt and not (d / "c.xlsx").exists(), txt
    for p in f.glob("zone.*"):
        p.unlink()
    (f / "zone.gpkg").write_bytes(b"")                                       # an empty file says nothing: used without it, and said
    _, txt, o = run(d, f, [], r, D1, "e.xlsx")
    same_table(o, want)
    assert len(lines(txt, "WARNING")) == 1 and "zone.gpkg" in lines(txt, "WARNING")[0] and "copy it again" in txt, txt
    half(f / "region.shp")
    half(f / "block.shp")
    code, txt = cli(flags(f, r, d / "g.xlsx"))
    assert code == 2 and "Traceback" not in txt and "take it out of the folder levels" in txt


def test_the_levels_of_the_season_are_known_from_the_previous_workbook(good):
    d, _, r, _ = good
    f = d / "levels"
    f.mkdir()
    write(f / "region.shp", [B(0, 1000, 2000, 2000), B(0, 0, 2000, 1000)], {"region": ["North", "South"]})
    write(f / "block.shp", UNIT_BOXES, {"block": ["a", "b", "c", "d"]})
    _, _, o1 = run(d, f, [], r, D1, "o1.xlsx")
    half(write(f / "roads.shp", UNIT_BOXES, {"road": ["a", "b", "c", "d"]}))
    r2 = report(d / "r2.gpkg", crop_squares(), harvest_classes(crop_squares(), step_rule(1100)))
    _, txt, _ = run(d, f, [], r2, "2026-01-15", "o2.xlsx", o1)
    assert "left out roads.shp" in txt and not lines(txt, "WARNING"), txt


# ---------------------------------------------------------------- letters
def wrong(t, enc="cp874"):
    return t.encode(enc).decode("latin-1")


def test_the_shared_function_decides_about_letters(monkeypatch):
    col = np.array([wrong(t) for t in THAI] + ["North", None], dtype=object)
    asked = []
    monkeypatch.setattr(hs.pc, "code_page", lambda texts: asked.append(list(texts)))
    assert hs.thai_text(col)[1] is None and asked and all(isinstance(t, bytes) for a in asked for t in a)
    monkeypatch.setattr(hs.pc, "code_page", lambda texts: "cp874")
    got, enc = hs.thai_text(np.array([wrong("ก"), wrong("ม.1"), "A"], dtype=object))
    assert enc == "cp874" and list(got) == ["ก", "ม.1", "A"]
    monkeypatch.setattr(hs.pc, "code_page", lambda texts: "UTF-8")                     # no Thai comes out: never changed
    for col in (["Évora", "Café"], [wrong("โซน 1")], THAI):
        assert hs.thai_text(np.array(col, dtype=object))[1] is None


@pytest.mark.parametrize("enc, cpg", [("cp1252", "1252"), ("cp1252", "ISO-8859-1"), ("cp874", "874"), ("UTF-8", "UTF-8")])
def test_a_shapefile_is_not_judged_a_second_time(tmp_path, monkeypatch, enc, cpg):
    """What the check of the inputs settled for a shapefile is final, whatever the letters look like."""
    names = ["Évora", "Açaí", "Éàè x", "É"] if enc != "cp874" else THAI
    b = tmp_path / "b.shp"
    hs.pyogrio.raw.write(str(b), geometry=shapely.to_wkb(np.array(UNIT_BOXES, dtype=object)), field_data=[np.array(names, dtype=object)],
                         fields=["unit"], geometry_type="Polygon", crs=CRS, encoding=enc)
    b.with_suffix(".cpg").write_text(cpg)
    crops = crop_squares()
    r = report(tmp_path / "r.gpkg", crops, harvest_classes(crops, step_rule(700)))
    _, txt, o = run(tmp_path, b, ["unit"], r, D1, "o.xlsx")
    assert {x[0] for x in stats_table(o)[1]} == set(names) | {"Totals"} and txt.splitlines()[-1] == "RESULT: OK", txt
    assert hs.pc.letters_settled(b) == (enc != "UTF-8")
    monkeypatch.setattr(hs.pc, "code_page", lambda texts: "cp874")
    col = np.array(["Évora"], dtype=object)
    if enc != "UTF-8":
        assert hs.fix_thai(b, ["unit"], [col], "boundary")[0] is col


def test_letters_saved_wrong_in_a_geopackage(tmp_path):
    crops = crop_squares()
    r = report(tmp_path / "r.gpkg", crops, harvest_classes(crops, step_rule(700)))
    for k, (names, fixed) in enumerate((([wrong(t) for t in THAI], 1), ([wrong(t, "utf-8") for t in THAI], 1), (THAI, 0),
                                        (["Évora", "Açaí", "Éàè x", "Zone É"], 0))):
        b = write(tmp_path / f"b{k}.gpkg", UNIT_BOXES, {"unit": names})
        _, txt, o = run(tmp_path, b, ["unit"], r, D1, f"o{k}.xlsx")
        assert len(lines(txt, "FIXED")) == fixed and not lines(txt, "WARNING"), txt
        assert {x[0] for x in stats_table(o)[1]} == set(THAI if fixed else names) | {"Totals"}


# ---------------------------------------------------------------- the temporary folder is full
@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs a limit of the file size")
@pytest.mark.parametrize("language", ["en", "both"])
def test_no_traceback_when_the_temporary_folder_is_full(good, language):
    d, b, r, _ = good
    code = ("import resource, sys; resource.setrlimit(resource.RLIMIT_FSIZE, (int(sys.argv[1]),) * 2); import signal; "
            "signal.signal(signal.SIGXFSZ, signal.SIG_IGN); sys.path.insert(0, sys.argv[2]); import harvest_stats_excel as hs; hs.main(sys.argv[3:])")
    (d / "t").mkdir()
    env = dict(os.environ, TMPDIR=str(d / "t"), PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    old = {p.name for p in d.iterdir()}
    said = []
    for limit in (1000, 3000, 5000):
        q = subprocess.run([sys.executable, "-B", "-c", code, str(limit), str(Path(hs.__file__).parent),
                            *flags(b, r, d / "o.xlsx"), "--language", language], capture_output=True, text=True, env=env)
        txt = q.stdout + q.stderr
        assert q.returncode and "Traceback" not in txt and "Exception ignored" not in txt and "Serialisation" not in txt, txt
        assert q.stdout.splitlines()[-1].startswith("RESULT: NOT OK") and txt.count("ERROR: ") == 1
        assert {p.name for p in d.iterdir()} == old                             # nothing half written stays
        said.append("the disk of the temporary folder" in txt and "Free some space there" in txt)
    assert any(said)


def test_another_failure_while_saving_keeps_its_reason(tmp_path):
    class Book:
        def save(self, path):
            raise PermissionError(13, "Permission denied", str(path))
    hook = sys.unraisablehook
    with pytest.raises(PermissionError):
        hs.save_temp(Book(), tmp_path / "o.xlsx")
    assert sys.unraisablehook is hook
