"""The letters of names in shapefiles: Western names stay, Thai names without their code page are read right (synthetic
names only). Run: python -m pytest -q tests/test_fix_shared_names.py"""
import re
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import preprocess_classified as pc  # noqa: E402
from test_cloud_and_checks import warnings_of  # noqa: E402
from test_fixed_inputs import fixes, save  # noqa: E402
from test_postprocess_remaining import B, quiet  # noqa: E402

WEST = ["Ferme \u00e0 Paul", "Zone \u00c9", "Fazenda S\u00e3o Jo\u00e3o", "Coop\u00e9rative \u00e0 Paul", "Zona 5 \u00b7 Norte", "Line 15\u00b0", "Pe\u00f1a", "Caf\u00e9",
        "PRODU\u00c7\u00c3O", "\u00c9T\u00c9", "N\u00ba 5", "\u00c0 \u00c9", "M\u00fcller S\u00fcd"]
THAI = ["\u0e2d\u0e49\u0e2d\u0e22", "\u0e19\u0e32\u0e02\u0e49\u0e32\u0e27 12", "\u0e1a\u0e49\u0e32\u0e19 A", "\u0e44\u0e23\u0e48", "\u0e41\u0e1b\u0e25\u0e07 \u0e01", "\u0e40\u0e40\u0e1b\u0e25\u0e07A1", "\u0e40\u0e2b\u0e19\u0e37\u0e2d", "\u0e24\u0e17\u0e18\u0e34\u0e4c"]


def names(d, texts, enc, cpg):
    p = save(d / "b.shp", [B(20 * i, 0, 20 * i + 10, 10) for i in range(len(texts))], fields={"name": np.array(texts, dtype=object)}, encoding=enc)
    c = p.with_suffix(".cpg")
    c.unlink(missing_ok=True)
    if cpg:
        c.write_text(cpg)
    else:
        b = bytearray(p.with_suffix(".dbf").read_bytes())
        b[29] = 0
        p.with_suffix(".dbf").write_bytes(b)
    pc.take_fixed()                                                 # (a line is said once in a run)
    _, txt = quiet(pc.settle_crs, [(p, "boundary")])
    return pc.vector_read(p)[3][0].tolist(), txt


@pytest.mark.parametrize("enc, cpg", [("cp1252", "1252"), ("cp1252", "ISO-8859-1"), ("cp1252", "ANSI 1252"), ("cp1252", None), ("UTF-8", "UTF-8")])
def test_western_names_stay(tmp_path, enc, cpg):
    for k, texts in enumerate([WEST] + [[t, "U1", "U2"] for t in WEST]):
        d = tmp_path / str(k)
        d.mkdir()
        got, txt = names(d, texts, enc, cpg)
        other = [t.encode(enc) for t in texts if not t.isascii()]                    # (nor is one whose accents are all proper Thai as well)
        plain = cpg or all(re.search("[A-Za-z]", t) for t in texts) and not all(map(pc._thai_value, other))      # (a name without one ASCII letter)
        assert got == texts and not fixes(txt) and (not txt.strip() if plain else len(warnings_of(txt)) == 1), (texts, txt)


@pytest.mark.parametrize("enc, cpg", [("cp874", None), ("cp874", "UTF-8"), ("UTF-8", None)])
def test_thai_names_with_a_missing_or_wrong_code_page(tmp_path, enc, cpg):
    for k, texts in enumerate([THAI] + [[t, "U1"] for t in THAI]):
        d = tmp_path / str(k)
        d.mkdir()
        got, txt = names(d, texts, enc, cpg)
        assert got == texts and len(fixes(txt)) == 1 and f"read as Thai ({enc})" in txt, (texts, got, txt)


@pytest.mark.parametrize("enc, cpg", [("cp874", "874"), ("cp874", "TIS-620"), ("UTF-8", "UTF-8")])
def test_thai_names_with_their_code_page(tmp_path, enc, cpg):
    got, txt = names(tmp_path, THAI, enc, cpg)
    assert "FIXED" not in txt and "WARNING" not in txt and (got == THAI or cpg == "TIS-620")


def test_western_names_in_utf8_without_cpg_and_other_alphabets(tmp_path):
    (tmp_path / "a").mkdir()
    got, txt = names(tmp_path / "a", WEST, "UTF-8", None)
    assert got == WEST and "read as UTF-8" in txt and "Thai" not in txt
    cyr = ["\u041f\u043e\u043b\u0435", "\u0424\u0435\u0440\u043c\u0430", "\u041b\u0443\u0433", "\u0414\u043e\u043d", "\u041c\u0438\u0440"]
    assert pc.code_page({x.encode("cp1251") for x in cyr}) is None
    got, txt = names(tmp_path, ["\u0414\u043e\u043d", "\u041c\u0438\u0440"], "cp1251", "1251")              # short words that could be Thai: the .cpg counts
    assert got == ["\u0414\u043e\u043d", "\u041c\u0438\u0440"] and not txt.strip()


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
