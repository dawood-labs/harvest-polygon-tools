"""The three tools together: letters are judged in one place, whatever format the names come in. Synthetic data only."""
import numpy as np
import pytest
import shapely

import harvest_stats_excel as hs
from test_harvest_stats_excel import CRS, UNIT_BOXES, crop_squares, harvest_classes, report, run, stats_table, step_rule, write
from test_stats_report_date import D1, lines

SURE = {"words": ["โซน 1", "โซน 2", "หนองบัว", "Zone A"], "letters": ["ก", "ข", "ค", "ง"], "village numbers": ["ม.1", "ม.2", "ม.3", "ม.4"]}
OPEN = ["ÀÉÎ", "ÅÄÖ", "ÉÀÈ", "ÖÄÅ"]                 # words of accented letters only: possible in both alphabets
WESTERN = {"words": ["Évora", "São João", "Müller", "Café"], "one letter": ["Zone É", "Zone À", "Zone Ç", "Zone Ü"],
           "capitals": ["ÉTÉ", "ÎLE", "CAMPIÑA", "AÇAÍ"], "signs": ["N° 1", "N° 2", "5º", "1½"]}


def wrong(t):
    return t.encode("cp874").decode("latin-1")


@pytest.fixture
def crops(tmp_path):
    crops = crop_squares()
    return report(tmp_path / "r.gpkg", crops, harvest_classes(crops, step_rule(700)))


def units(o):
    return {x[0] for x in stats_table(o)[1]} - {"Totals"}


@pytest.mark.parametrize("ext", [".gpkg", ".geojson"])
@pytest.mark.parametrize("kind", SURE)
def test_thai_names_saved_wrong_are_repaired(tmp_path, crops, ext, kind):
    b = write(tmp_path / f"b{ext}", UNIT_BOXES, {"unit": [wrong(t) for t in SURE[kind]]})
    _, txt, o = run(tmp_path, b, ["unit"], crops, D1, "o.xlsx")
    assert units(o) == set(SURE[kind]) and len(lines(txt, "FIXED")) == 1 and not lines(txt, "WARNING"), txt


def test_names_of_two_possible_readings_are_kept_and_said_once(tmp_path, crops):
    b = write(tmp_path / "b.gpkg", UNIT_BOXES, {"unit": OPEN})
    _, txt, o = run(tmp_path, b, ["unit"], crops, D1, "o.xlsx")
    said = lines(txt, "WARNING")
    assert units(o) == set(OPEN) and not lines(txt, "FIXED") and len(said) == 1 and "'unit'" in said[0], txt
    assert txt.splitlines()[-1].startswith("RESULT: OK WITH WARNINGS")


@pytest.mark.parametrize("kind", [*WESTERN, "Thai"])
def test_right_names_get_no_line(tmp_path, crops, kind):
    names = WESTERN.get(kind, SURE["words"])
    b = write(tmp_path / "b.gpkg", UNIT_BOXES, {"unit": names})
    _, txt, o = run(tmp_path, b, ["unit"], crops, D1, "o.xlsx")
    assert units(o) == set(names) and txt.splitlines()[-1] == "RESULT: OK", txt


@pytest.mark.parametrize("cpg", ["874", None])
def test_a_shapefile_of_mixed_thai_names_reaches_the_workbook(tmp_path, crops, cpg):
    """Thai words beside English ones and very short names, with the right code page or with none."""
    for k, names in enumerate((["zone กลาง", "zone เหนือ", "zone 3", "ม.1"], SURE["letters"], SURE["village numbers"])):
        b = tmp_path / f"b{k}.shp"
        hs.pyogrio.raw.write(str(b), geometry=shapely.to_wkb(np.array(UNIT_BOXES, dtype=object)), field_data=[np.array(names, dtype=object)],
                             fields=["unit"], geometry_type="Polygon", crs=CRS, encoding="cp874")
        b.with_suffix(".cpg").unlink(missing_ok=True)
        if cpg:
            b.with_suffix(".cpg").write_text(cpg)
        _, txt, o = run(tmp_path, b, ["unit"], crops, D1, f"o{k}.xlsx")
        assert units(o) == set(names) and len(lines(txt, "FIXED")) == (cpg is None) and not lines(txt, "WARNING"), txt


def test_the_boxes_of_a_layer_are_read_once_and_follow_the_file(tmp_path, monkeypatch):
    pc, seen = hs.pc, []
    p = write(tmp_path / "a.gpkg", UNIT_BOXES, {"unit": list("abcd")})
    real = pc.pyogrio.read_bounds
    monkeypatch.setattr(pc.pyogrio, "read_bounds", lambda *a, **k: seen.append(a) or real(*a, **k))
    first = pc.vector_bounds(p)[1]
    want = first.copy()
    first[:] = 0                                              # a caller that changes its boxes changes nobody else's
    assert np.array_equal(pc.vector_bounds(p)[1], want) and len(seen) == 1
    p.unlink()
    p = write(tmp_path / "a.gpkg", UNIT_BOXES[:2], {"unit": list("ab")})
    assert np.array_equal(pc.vector_bounds(p)[1], want[:, :2]) and len(seen) == 2
