"""The letters of names in a .dbf: every kind of name x the code page it is written in x what the file says about itself. What
the file says is believed as long as it can be read that way (synthetic names only).
Run: python -m pytest -q tests/test_fix3_names.py"""
import re
import sys
from pathlib import Path

import numpy as np
import openpyxl
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import harvest_stats_excel as hs  # noqa: E402
import preprocess_classified as pc  # noqa: E402
from test_cloud_and_checks import warnings_of  # noqa: E402
from test_fix_shared_names import THAI, WEST  # noqa: E402
from test_fix_shared_names import names as read  # noqa: E402
from test_fixed_inputs import fixes, save  # noqa: E402
from test_postprocess_remaining import B  # noqa: E402
from test_units_geometry_formats import exits  # noqa: E402

ZONE, DISTRICT, VILLAGE = "\u0e42\u0e0b\u0e19", "\u0e40\u0e02\u0e15", "\u0e2b\u0e21\u0e39\u0e48"
SHORT_VILLAGE, K, KH, KHO = "\u0e21.", "\u0e01", "\u0e02", "\u0e04"
TH = {"zone": [ZONE + " 1", ZONE + " 2"], "zone A": [ZONE + "A", "B2"], "district": [DISTRICT + " 1", DISTRICT + " 2"],
      "district A": [DISTRICT + " A", "North"], "village": [VILLAGE + " 5"], "village short": [SHORT_VILLAGE + "1", SHORT_VILLAGE + "2/1"],
      "letters": [K, KH, KHO], "letter and number": [K + "1", KH + "2"], "mixed": ["Zone " + K, "Zone " + KH], "one": [ZONE],
      "many": THAI + [DISTRICT + " 1", K]}
CYR = ["\u041f\u043e\u043b\u0435", "\u0424\u0435\u0440\u043c\u0430 1"]


def check(tmp_path, texts, enc, cpg, fix="", warn=0, got=None):
    out, txt = read(tmp_path, texts, enc, cpg)
    assert out == (texts if got is None else got), (enc, cpg, txt)
    f = fixes(txt)
    assert len(f) == bool(fix) and (not fix or f"read as {fix}" in f[0]) and len(warnings_of(txt)) == warn, (enc, cpg, txt)
    return txt


@pytest.mark.parametrize("cpg", ["874", "CP874", "TIS-620", "cp874"])
@pytest.mark.parametrize("kind", TH)
def test_thai_with_the_right_page_is_final(tmp_path, kind, cpg):
    check(tmp_path, TH[kind], "cp874", cpg)


@pytest.mark.parametrize("cpg", [None, "1252", "ISO-8859-1", "UTF-8"])
@pytest.mark.parametrize("kind", TH)
def test_thai_with_no_or_a_wrong_page_is_repaired(tmp_path, kind, cpg):
    texts = TH[kind]
    if cpg in ("1252", "ISO-8859-1") and kind not in ("zone", "zone A", "district", "district A", "village", "one", "many", "letters", "letter and number", "mixed"):
        page = "cp1252"                                      # ASCII letters or one accented letter: a Western name is possible, kept, with a WARNING
        check(tmp_path, texts, "cp874", cpg, warn=1, got=[t.encode("cp874").decode(page) for t in texts])
    elif cpg == "UTF-8" and kind in ("zone", "zone A", "district", "district A", "one"):
        check(tmp_path, texts, "cp874", cpg, warn=1, got=[t.encode("cp874").decode("UTF-8") for t in texts])          # valid UTF-8 by chance
    else:
        check(tmp_path, TH[kind], "cp874", cpg, fix="Thai (cp874)")


@pytest.mark.parametrize("kind", TH)
def test_thai_in_utf8(tmp_path, kind):
    for k, cpg in enumerate(("UTF-8", "65001", None, "1252", "874")):
        (tmp_path / str(k)).mkdir()
        page = {"874": "cp874"}.get(cpg)                                         # kept with a WARNING unless it cannot read most of them
        sure = not page or cpg == "874" and kind != "village short"
        got = None if sure else [t.encode("utf-8").decode(page, "replace") for t in TH[kind]]
        check(tmp_path / str(k), TH[kind], "UTF-8", cpg, fix="Thai (UTF-8)" if k > 1 and sure else "", warn=not sure, got=got)


def test_western_names(tmp_path):
    for k, texts in enumerate([WEST] + [[t, "U1"] for t in WEST]):
        for enc, cpg, fix in (("cp1252", "1252", ""), ("cp1252", "ISO-8859-1", ""), ("UTF-8", "UTF-8", ""), ("UTF-8", None, "UTF-8")):
            d = tmp_path / f"{k}_{enc}_{cpg}"
            d.mkdir()
            check(d, texts, enc, cpg, fix=fix)
    (tmp_path / "u").mkdir()
    check(tmp_path / "u", WEST, "UTF-8", "1252", fix="UTF-8")                            # names are never valid UTF-8 by chance
    for k, cpg in enumerate(("1252", "ISO-8859-1", None)):                  # one word of accented letters only, among clear names
        (tmp_path / f"b{k}").mkdir()
        check(tmp_path / f"b{k}", ["\u00c9vora", "A\u00e7a\u00ed", "\u00c9\u00e0\u00e8 x", "\u00c9"], "cp1252", cpg, warn=cpg is None)
    (tmp_path / "all").mkdir()
    check(tmp_path / "all", WEST, "cp1252", None, warn=1)                                # one of them has no ASCII letter: kept, and said
    (tmp_path / "most").mkdir()
    check(tmp_path / "most", [t for t in WEST if re.search("[A-Za-z]", t)], "cp1252", None)     # accents inside Western words: nothing to say
    (tmp_path / "no").mkdir()
    check(tmp_path / "no", [t for t in WEST if re.search("[A-Za-z]", t)], "cp1252", "UTF-8", fix="cp1252")                        # it cannot be UTF-8, and all is Western text
    (tmp_path / "th").mkdir()
    out, txt = read(tmp_path / "th", ["Caf\u00e9", "Pe\u00f1a", "S\u00e3o Jo\u00e3o"], "cp1252", "874")       # it can be Thai letters, but no names
    assert len(warnings_of(txt)) == 1 and not fixes(txt)


def test_cyrillic_names(tmp_path):
    for k, (enc, cpg, fix) in enumerate((("cp1251", "1251", ""), ("cp1251", "windows-1251", ""), ("UTF-8", "UTF-8", ""), ("UTF-8", None, "UTF-8"))):
        (tmp_path / str(k)).mkdir()
        check(tmp_path / str(k), CYR, enc, cpg, fix=fix)
    (tmp_path / "h").mkdir()
    out, txt = read(tmp_path / "h", CYR, "UTF-8", "874")                    # half of them cannot be read: not more, so the page stays
    assert not fixes(txt) and len(warnings_of(txt)) == 1 and "1 of 2 names" in txt
    for k, cpg in enumerate((None, "1252")):                             # nothing says which alphabet: never without a word
        (tmp_path / f"w{k}").mkdir()
        out, txt = read(tmp_path / f"w{k}", CYR, "cp1251", cpg)
        assert not fixes(txt) and len(warnings_of(txt)) == 1 and "for example" in txt


def test_what_stays_open_is_said(tmp_path):
    """One accented letter alone, in a file that says nothing: a Thai letter or a Western one."""
    (tmp_path / "a").mkdir()
    txt = check(tmp_path / "a", ["\u00c9", "U1"], "cp1252", None, warn=1)
    assert "does not say its code page" in txt
    check(tmp_path, ["Zone \u00c9", "U1"], "cp1252", "1252")


def test_the_language_byte_counts_like_a_cpg(tmp_path):
    p = save(tmp_path / "b.shp", [B(0, 0, 9, 9)] * 2, fields={"name": np.array(TH["zone"], dtype=object)}, encoding="cp874")
    p.with_suffix(".cpg").unlink()
    for byte, told in ((0x50, "cp874"), (0x7c, "cp874"), (0x57, None), (0, None), (0x03, "cp1252"), (0xc9, "cp1251")):
        b = bytearray(p.with_suffix(".dbf").read_bytes())
        b[29] = byte
        p.with_suffix(".dbf").write_bytes(b)
        assert pc._said_page(p)[1] == told


@pytest.mark.parametrize("cpg, line", [("874", 0), (None, 1)])
def test_names_in_the_workbook(tmp_path, cpg, line):
    texts = [DISTRICT + " 1", DISTRICT + " 2"]
    b = save(tmp_path / "b.shp", [B(0, 0, 100, 200), B(100, 0, 200, 200)], fields={"name": np.array(texts, dtype=object)}, encoding="cp874")
    b.with_suffix(".cpg").write_text(cpg) if cpg else b.with_suffix(".cpg").unlink()
    r = save(tmp_path / "r_2026-01-10.gpkg", [B(0, 0, 200, 100), B(0, 100, 200, 200)], fields={"predicted": np.array([81, 82], np.int32)}, driver="GPKG")
    code, txt = exits(hs.main, ["--boundary", str(b), "--levels", "name", "--report", str(r), "--date", "2026-01-10", "--out",
                                str(tmp_path / "w.xlsx"), "--workers", "1"])
    seen = {c.value for row in openpyxl.load_workbook(tmp_path / "w.xlsx")["Stats"].iter_rows() for c in row}
    assert code == 0 and set(texts) <= seen and len(fixes(txt)) == line and not warnings_of(txt)


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
