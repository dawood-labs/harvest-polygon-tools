"""What the three tools share: class texts with code and word together, every WARNING of the result block counted, and
clean layers in degrees that only our own projection breaks. Synthetic data only."""
import re
import subprocess
import sys

import pyogrio.raw
import pytest
import shapely

import harvest_stats_excel as hs
import preprocess_classified as pc
from test_cloud_and_checks import cli as cli2
from test_fix2_clean_layer import box, notched, save
from test_fix_tool3_inputs import flags, good  # noqa: F401
from test_fixed_inputs import fixes
from test_harvest_stats_excel import cli as cli3
from test_harvest_stats_excel import CRS, B, crop_squares, harvest_classes, step_rule, write
from test_stats_report_date import D1, lines, same_table

WORDS = {82: "82 - Harvested", 81: "Remaining cane (81)", 232: "232_Cloud"}


@pytest.mark.parametrize("text, code", [
    ("82 - Harvested", 82), ("Harvested (82)", 82), ("81: remaining_cane", 81), ("232 Cloud", 232), ("Harvested sugarcane", 82),
    ("81 - Harvested", None), ("82", None), ("8200 Harvested", None), ("Harvest report 82", None), ("82 fields", None), (82, None)])
def test_code_and_word_count_when_they_agree(text, code):
    assert pc.word_code(text) == code


@pytest.mark.parametrize("field", ["predicted", "Class"])
def test_stats_read_code_and_word_together(good, field):  # noqa: F811
    d, b, _, want = good
    crops = crop_squares()
    r = write(d / f"w_{D1}.gpkg", crops, {field: [WORDS[c] for c in harvest_classes(crops, step_rule(700))]})
    code, txt = cli3(flags(b, r, d / "x.xlsx"))
    said = " ".join(lines(txt, "FIXED"))
    assert code == 0 and "82 - Harvested = 82" in said and "Remaining cane (81) = 81" in said and not lines(txt, "WARNING"), txt
    assert (f"its field '{field}' is used" in said) == (field != "predicted")
    same_table(d / "x.xlsx", want)


def test_stats_cloud_as_words_in_another_field(good):  # noqa: F811
    d, b, _, _ = good
    crops = crop_squares()
    cls = harvest_classes(crops, step_rule(700, lambda x, y: 232 if x > 1500 else None))
    a = write(d / f"a_{D1}.gpkg", crops, {"predicted": cls})
    r = write(d / f"w_{D1}.gpkg", crops, {"Class": [WORDS[c] for c in cls]})
    assert cli3(flags(b, a, d / "a.xlsx"))[0] == 0
    code, txt = cli3(flags(b, r, d / "x.xlsx"))
    assert code == 0 and "232_Cloud = 232" in txt, txt
    same_table(d / "x.xlsx", d / "a.xlsx")


def counted(txt):
    """(number of WARNINGs printed, number in the last line)"""
    m = re.search(r"(\d+) WARNING line", txt.splitlines()[-1])
    return len(re.findall(r"^\s*WARNING:", txt, re.M)), int(m.group(1)) if m else 0


def test_geometry_warning_in_the_block_is_counted(capsys):
    c = {"features": 1, "polygons": 1, "other_types": 0, "null_empty": 0, "invalid": 1, "invalid_reasons": ["Self-intersection"],
         "zero_area": 0, "repeated": 0, "z": 0, "overlaps": 0, "layer_type": "Polygon", "unreadable": 0, "seconds": 0.1}
    pc.start_run()
    pc.geometry_rows(c, {})
    pc.end_run()
    assert "OK WITH WARNINGS: read the 1 WARNING line above" in capsys.readouterr().out


def test_failed_area_check_of_the_workbook_is_counted(good, monkeypatch):  # noqa: F811
    d, b, r, _ = good
    real = hs.compute_report

    def losing(*a, **kw):                                   # the table lacks an acre of the report
        rep = real(*a, **kw)
        rep["totals"][hs.HARVEST] += 1.0
        return rep
    monkeypatch.setattr(hs, "compute_report", losing)
    code, txt = cli3(flags(b, r, d / "x.xlsx"))
    n, said = counted(txt)
    assert code == 3 and "the table total differs from the report total" in txt and n == said > 0, txt


def test_clean_previous_and_cloud_in_degrees_give_no_fixed_line(tmp_path):
    """A shape that is right as saved and crosses itself only after our projection is no fault of the previous report or of
    the cloud; the same shape broken in the file is still said."""
    l1 = save(tmp_path / "l1.gpkg", [box(0, 0, 2000, 1000)], {"id": [1]}, "EPSG:32631")
    f = save(tmp_path / "f.gpkg", [box(0, 500, 2000, 1000)], {"id": [1]}, "EPSG:32631")
    for role, g in (("--previous", notched()), ("--cloud", notched(y0=205, y1=295))):
        for broken in (False, True):
            if broken:                                      # the end of the cut clearly below the lower edge
                g = notched_through(g)
            p = save(tmp_path / f"p{role}{broken}.gpkg", [g], {"predicted": [82 if role == "--previous" else 232]})
            code, txt = cli2(["--final", f, "--l1", l1, role, p, "--out", tmp_path / f"o{role}{broken}.gpkg", "--utm", "31N",
                              "--workers", "1"])
            assert code == 0 and ("1 invalid polygon repaired" in " ".join(fixes(txt))) == broken, txt


def notched_through(g):
    c = shapely.get_coordinates(g)
    c[4, 1] = c[0, 1] - 1e-5
    g = shapely.Polygon(c)
    assert not shapely.is_valid(g)
    return g


def test_stats_name_classes_that_stand_elsewhere(good):  # noqa: F811
    """Cloud and remaining cane in a field that is not `predicted`, without any 82: a plain stop that names the option.
    An empty `predicted` beside the real field: a WARNING, never a silent count."""
    d, b, _, _ = good
    crops = crop_squares()
    r = write(d / f"c_{D1}.gpkg", crops, {"status": [232 if i % 2 else 81 for i in range(len(crops))]})
    code, txt = cli3(flags(b, r, d / "x.xlsx"))
    assert code == 2 and "--class-field" in txt and "status" in txt and not (d / "x.xlsx").exists(), txt
    assert cli3(flags(b, r, d / "x.xlsx", "--class-field", "status"))[0] == 0
    r = write(d / f"e_{D1}.gpkg", crops, {"predicted": [""] * len(crops), "Class": harvest_classes(crops, step_rule(700))})
    code, txt = cli3(flags(b, r, d / "y.xlsx"))
    assert code == 0 and "no class" in " ".join(lines(txt, "WARNING")) and "OK WITH WARNINGS" in txt.splitlines()[-1], txt


def test_a_file_with_several_layers_beside_the_inputs_says_nothing(tmp_path):
    """No line of Python itself on the screen: the last line stays the RESULT line."""
    l1 = write(tmp_path / "l1.shp", [B(0, 0, 200, 200)], {"id": [1]})
    f = write(tmp_path / "f.shp", [B(0, 0, 200, 100)], {"id": [1]})
    for name in ("one", "two"):
        pyogrio.raw.write(str(tmp_path / "many.gpkg"), geometry=shapely.to_wkb([B(0, 0, 200, 200)]), field_data=[], fields=[],
                          geometry_type="Polygon", crs=CRS, layer=name, append=name == "two")
    r = subprocess.run([sys.executable, pc.__file__.replace("preprocess_classified", "postprocess_remaining"), "--final", str(f), "--l1",
                        str(l1), "--out", str(tmp_path / "o.shp"), "--workers", "1"], capture_output=True, text=True)
    assert r.returncode == 0 and "Warning" not in r.stderr and r.stdout.splitlines()[-1].startswith("RESULT: OK"), r.stdout + r.stderr
