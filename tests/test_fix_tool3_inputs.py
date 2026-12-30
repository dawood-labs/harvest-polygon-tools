"""Tool 3: a boundary folder gets the checks of a single file, names with accents stay, every failure is one plain line.
Synthetic data only."""
import errno
import shutil

import numpy as np
import pyogrio
import pytest
import shapely

import harvest_stats_excel as hs
from test_harvest_stats_excel import ACRE, CRS, UNIT_BOXES, B, boundary, cli, crop_squares, harvest_classes, report, run, stats_table
from test_harvest_stats_excel import step_rule, write
from test_stats_report_date import D1, D2, LV, lines, same_table

THAI = ["หนองบัว", "ภูเขียว", "ท่าตูม", "โคกสูง"]


@pytest.fixture
def good(tmp_path):
    crops = crop_squares()
    r = report(tmp_path / f"r_{D1}.gpkg", crops, harvest_classes(crops, step_rule(700)))
    (tmp_path / "f").mkdir()
    b = boundary(tmp_path / "f" / "b.shp")
    _, txt, want = run(tmp_path, tmp_path / "f", LV, r, D1, "want.xlsx")
    assert not lines(txt, "FIXED") and not lines(txt, "WARNING") and txt.splitlines()[-1] == "RESULT: OK"
    return tmp_path, b, r, want


def flags(b, r, out, *more):
    return [str(x) for x in ("--boundary", b, "--levels", ",".join(LV), "--report", r, "--date", D1, "--utm", "31N", "--out",
                             out, *more)]


def test_a_boundary_folder_is_checked_like_a_file(good):
    d, b, r, want = good
    keep = {e: b.with_suffix(e).read_bytes() for e in (".shp", ".shx", ".dbf", ".prj")}
    # a missing or cut .shx is made again, the folder is not touched
    for shx in (None, keep[".shx"][:-6]):
        b.with_suffix(".shx").unlink()
        if shx:
            b.with_suffix(".shx").write_bytes(shx)
        _, txt, o = run(d, b.parent, LV, r, D1, "x.xlsx")
        assert len(lines(txt, "FIXED")) == 1 and ".shx file" in lines(txt, "FIXED")[0] and not lines(txt, "WARNING"), txt
        same_table(o, want)
        assert b.with_suffix(".shx").exists() == bool(shx)
        b.with_suffix(".shx").write_bytes(keep[".shx"])
    # half copied or without its table: one plain line, no workbook, as for the file itself
    for ext, data, why in ((".shp", keep[".shp"][:-150], "damaged or was not copied completely"),
                           (".dbf", keep[".dbf"][:-90], "damaged or was not copied completely"), (".dbf", None, "has no .dbf file")):
        b.with_suffix(ext).unlink()
        if data:
            b.with_suffix(ext).write_bytes(data)
        for given in (b.parent, b):
            code, txt = cli(flags(given, r, d / "y.xlsx"))
            assert code == 2 and why in txt and "b.shp" in txt and "RESULT: NOT OK" in txt and "Traceback" not in txt, txt
            assert not (d / "y.xlsx").exists() and ("take it out of the folder f" in txt) == (given == b.parent)
        b.with_suffix(ext).write_bytes(keep[ext])


def test_one_damaged_level_of_several_in_a_folder(tmp_path):
    crops = crop_squares()
    r = report(tmp_path / "r.gpkg", crops, harvest_classes(crops, step_rule(700)))
    f = tmp_path / "levels"
    f.mkdir()
    write(f / "region.shp", [B(0, 1000, 2000, 2000), B(0, 0, 2000, 1000)], {"region": ["North", "South"]})
    units = write(f / "block.shp", UNIT_BOXES, {"block": ["a", "b", "c", "d"]})
    pyogrio.raw.write(str(f / "wells.shp"), geometry=shapely.to_wkb(shapely.points([[5.1e5, 1e5]])), field_data=[np.array(["w"], object)],
                      fields=["name"], geometry_type="Point", crs=CRS)
    (f / "wells.dbf").unlink()                                               # not a boundary: it does not matter
    _, txt, want = run(tmp_path, f, [], r, D1, "want.xlsx")
    assert not lines(txt, "FIXED") and "region" in txt and "block" in txt
    units.with_suffix(".shx").unlink()
    _, txt, o = run(tmp_path, f, [], r, D1, "o.xlsx")
    assert len(lines(txt, "FIXED")) == 1
    assert stats_table(o)[1] == stats_table(want)[1]
    units.with_suffix(".dbf").write_bytes(units.with_suffix(".dbf").read_bytes()[:-9])
    with pytest.raises(hs.UserError, match="block.shp is damaged"):                 # never a workbook that lacks a level
        run(tmp_path, f, [], r, D1, "p.xlsx")


def test_only_real_thai_words_are_read_again():
    wrong = lambda t, enc: t.encode(enc).decode("latin-1")              # noqa: E731
    for col in (["Fazenda São João", "Café"], ["Ferme à Paul", "U1"], ["Zone É"], ["Zona Peña"], ["Line 15°"], ["Créée", "Þórður"],
                ["É"], ["Müller Süd", "Größe"], THAI):
        a = np.array(col, dtype=object)
        assert hs.thai_text(a)[1] is None and list(hs.thai_text(a)[0]) == col
    for enc, name in (("utf-8", "UTF-8"), ("cp874", "cp874")):
        want = THAI + ["ต.หนองบัว 2", "อ.", "North", None]
        got, said = hs.thai_text(np.array([t if t is None else wrong(t, enc) for t in want], dtype=object))
        assert said == name and list(got) == want
    got, said = hs.thai_text(np.array([wrong(THAI[0], "cp874"), "Café"], dtype=object))      # one page does not repair all
    assert said is None and list(got) == [wrong(THAI[0], "cp874"), "Café"]


@pytest.mark.parametrize("ext", ["gpkg", "geojson"])
def test_accents_reach_the_workbook(tmp_path, ext):
    names = ["Fazenda São", "Café", "Zone É", "Ferme à Paul"]
    crops = crop_squares()
    r = report(tmp_path / "r.gpkg", crops, harvest_classes(crops, step_rule(700)))
    boxes = UNIT_BOXES if ext == "gpkg" else list(hs.pc.project_geoms(np.array(UNIT_BOXES, dtype=object), CRS, "EPSG:4326", 1))
    b = write(tmp_path / f"b.{ext}", boxes, {"unit": names}, CRS if ext == "gpkg" else "EPSG:4326")
    _, txt, o = run(tmp_path, b, ["unit"], r, D1, "o.xlsx")
    assert not lines(txt, "FIXED") and {x[0] for x in stats_table(o)[1]} == set(names) | {"Totals"}


@pytest.mark.parametrize("error, text, code", [
    (MemoryError(), "there is not enough memory for this run", 1), (OSError(errno.ENOSPC, "No space left on device", "/a/b.xlsx"),
                                                            "the disk is full or the file is too large for it (b.xlsx)", 1),
    (ValueError("odd\nvalue"), "the run stopped on an unexpected error (ValueError: odd value)", 1)])
def test_every_failure_is_one_plain_line(good, monkeypatch, error, text, code):
    d, b, r, _ = good

    def fail(*a, **k):
        raise error
    monkeypatch.setattr(hs, "build_workbook", fail)
    got, txt = cli(flags(b, r, d / "z.xlsx"))
    assert got == code and txt.count("ERROR: ") == 1 and f"ERROR: {text}" in txt, txt
    assert "Traceback" not in txt and txt.count("RESULT: NOT OK") == 1 and not (d / "z.xlsx").exists()
    assert not list(d.glob("*.tmp*")) and not list(d.glob(".*z*xlsx*"))


def test_a_name_that_is_too_long(good):
    d, b, r, _ = good
    for args in (flags(b, r, d / ("n" * 245 + ".xlsx")), flags(b, d / ("n" * 300 + ".gpkg"), d / "o.xlsx"),
                 flags(d / ("n" * 300), r, d / "o.xlsx")):
        code, txt = cli(args)
        assert code in (1, 2) and txt.count("RESULT: NOT OK") == 1 and "Traceback" not in txt and "Errno" not in txt, txt


@pytest.mark.parametrize("previous", [False, True])
def test_a_zone_far_from_the_data(good, previous):
    d, b, r, want = good
    if previous:
        r2 = shutil.copy(r, d / f"r_{D2}.gpkg")
        args = ["--previous", want]
    code, txt = cli([x if x != "31N" else "35N" for x in flags(b, r2 if previous else r, d / "u.xlsx", *(args if previous else []))]
                    + (["--date", D2] if previous else []))
    assert code == 0 and "Traceback" not in txt, txt
    if previous:
        assert any("the season uses" in x for x in lines(txt, "FIXED"))
    else:
        assert any("zones away" in x for x in lines(txt, "WARNING"))
    total = stats_table(d / "u.xlsx")[1][-1][2]
    right = 400 * 8100 / ACRE                                  # so far away the zone itself shows about a fifth more land
    assert abs(total - right) < 1e-3 if previous else right < total < 1.25 * right
