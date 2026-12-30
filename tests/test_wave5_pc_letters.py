"""Letters of names: a Latin word glued to a Thai one, files that say nothing or a rare code page, names saved wrongly twice
(synthetic names only). Run: python -m pytest -q tests/test_wave5_pc_letters.py"""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import preprocess_classified as pc  # noqa: E402
from test_cloud_and_checks import warnings_of  # noqa: E402
from test_fix4_letters import read  # noqa: E402
from test_fixed_inputs import fixes  # noqa: E402
from test_postprocess_remaining import quiet  # noqa: E402

GLUED = {"zone": ["Zoneเหนือ", "Zoneใต้", "Zoneกลาง", "Zoneตะวันออก"], "plot": ["Plotที่1", "Plotที่2"], "after": ["เขตnorth", "สวนsouth"],
         "one of many": [f"Block ก{i}" for i in range(11)] + ["Blockค3"], "half": ["Zoneใต้", "Zoneเหนือ"]}


def lines(txt):
    return len(fixes(txt)), len(warnings_of(txt))


def wrong(texts, enc, page):
    """Texts whose bytes were read with another page before they were saved."""
    def one(b):
        try:
            return b.decode(page)
        except UnicodeDecodeError:
            return chr(b[0])
    return ["".join(one(bytes([b])) for b in t.encode(enc)) for t in texts]


@pytest.mark.parametrize("kind", GLUED)
@pytest.mark.parametrize("cpg", [None, "1252", "ISO-8859-1", "UTF-8"])
def test_a_latin_word_glued_to_a_thai_one(tmp_path, kind, cpg):
    got, txt = read(tmp_path / "a", GLUED[kind], "cp874", cpg)
    assert got == GLUED[kind] and lines(txt) == (1, 0) and "read as Thai (cp874)" in fixes(txt)[0], (got, txt)
    for k, (enc, right) in enumerate((("cp874", "874"), ("UTF-8", "UTF-8"))):                 # the right page: not a line
        assert read(tmp_path / f"r{k}", GLUED[kind], enc, right) == (GLUED[kind], ""), kind


@pytest.mark.parametrize("kind", GLUED)
def test_the_same_in_a_geopackage(kind):
    bad = np.array(wrong(GLUED[kind], "cp874", "cp1252"), dtype=object)
    new, page = pc.thai_text(bad)
    assert new.tolist() == GLUED[kind] and page == "cp874" and page.thai and page.count == len(GLUED[kind])
    good = np.array(GLUED[kind], dtype=object)
    assert pc.thai_text(good)[1] is None and pc.unsure_letters(good) == []


def test_only_letters_in_the_western_reading(tmp_path):
    """Every name is proper Thai too, and no sign says which one is right: kept, and said once when the file names no page."""
    for k, texts in enumerate((["Zone É", "North"], ["Água 1", "Évora"], ["León 1"], ["REGIÃO", "IRMÃ"])):
        got, txt = read(tmp_path / f"n{k}", texts, "cp1252", None)
        assert got == texts and lines(txt) == (0, 1), (got, txt)
        for cpg in ("1252", "ISO-8859-1"):
            assert read(tmp_path / f"d{k}{cpg}", texts, "cp1252", cpg) == (texts, "")
        assert read(tmp_path / f"u{k}", texts, "UTF-8", "UTF-8") == (texts, "")
        assert pc.thai_text(np.array(texts, dtype=object))[1] is None and pc.unsure_letters(np.array(texts, dtype=object)) == []
    for k, texts in enumerate((["São João", "Água"], ["Müller Süd", "Évora"], ["Región", "Peña", "Café"])):       # surely Western
        assert read(tmp_path / f"w{k}", texts, "cp1252", None) == (texts, "")
    got, txt = read(tmp_path / "t", ["Zoneสระ", "Zoneเรา"], "cp874", "1252")                  # a small letter before a capital one
    assert got == wrong(["Zoneสระ", "Zoneเรา"], "cp874", "cp1252") and lines(txt) == (0, 1), txt


@pytest.mark.parametrize("texts", [["ÇÃO", "North"], ["ÇÃES"], ["ÓÃO"], ["REGIÃO"], ["São João"], ["León"]])
def test_western_names_in_a_file_that_says_thai(tmp_path, texts):
    got, txt = read(tmp_path, texts, "cp1252", "874")
    assert got != texts and lines(txt) == (0, 1), (got, txt)


def test_one_western_name_among_thai_ones(tmp_path):
    """Most names are Thai in a file that names no page: read as Thai, and the one that is a Western word is said."""
    texts = [f"เขต {i}" for i in range(12)]
    got, txt = read(tmp_path, texts + ["xxxx"], "cp874", None, raw={12: "Peña".encode("cp1252")})
    assert got[:12] == texts and lines(txt) == (1, 1) and "1 of 13 names" in warnings_of(txt)[0], (got, txt)
    mixed = np.array(wrong(texts[:4], "cp874", "cp1252") + ["Peña"], dtype=object)
    assert pc.thai_text(mixed)[1] is None and pc.unsure_letters(mixed)


def test_a_typing_slip_in_a_right_thai_file(tmp_path):
    texts = ["ีเขต 1", "เขต 2", "เขต 3"]
    assert read(tmp_path, texts, "cp874", "874") == (texts, "")


THAI = ["เขตเหนือ", "หมู่ 3", "โซนกลาง"]


@pytest.mark.parametrize("cpg, enc, texts, right", [
    ("850", "cp874", ["Plotที่1", "Plotที่2"], (["García", "Bahí", "Côté"], "cp850")), ("1251", "cp874", THAI, (["Поле", "ЗОНА №1", "СЕВЕР"], "cp1251")), ("1258", "cp874", THAI, (["Huế", "Áo 1"], None)),
    ("936", "UTF-8", ["Região Norte", "Zone Été"], (["北区", "南区 A"], "gbk")), ("932", "UTF-8", ["Região Norte", "Zone Été"], (["北区", "南区 A"], "cp932")),
    ("ISO 8859-15", "cp1252", ["L’Été", "Côté"], (["L'Été", "Côté"], "iso8859-15"))])
def test_rare_code_pages_are_said(tmp_path, cpg, enc, texts, right):
    _, txt = read(tmp_path / "a", texts, enc, cpg)
    assert lines(txt) == (0, 1) and "Check the names" in txt, txt
    if right[1]:
        assert read(tmp_path / "b", right[0], right[1], cpg) == (right[0], "")


def test_western_names_in_a_file_that_says_cyrillic(tmp_path):
    got, txt = read(tmp_path / "a", ["São Jorge", "Café", "Münster"], "cp1252", "1251")
    assert lines(txt) == (0, 1) and "does not fit them well" in txt, (got, txt)
    slip = ["Cевер", "Поле 1", "Юг A", "ЗОНА B2"]                                   # (one Latin C typed in a Cyrillic word)
    assert read(tmp_path / "b", slip, "cp1251", "1251") == (slip, "")


@pytest.mark.parametrize("texts", [["ฯพณฯ", "ฯลฯ"], ["ๆ"], ["฿5", "฿6"]])
def test_thai_written_with_signs_only(tmp_path, texts):
    for k, cpg in enumerate((None, "1252")):
        got, txt = read(tmp_path / str(k), texts, "cp874", cpg)
        assert lines(txt) == (0, 1) or got == texts and lines(txt) == (1, 0), (got, txt)
    assert read(tmp_path / "r", texts, "cp874", "874") == (texts, "")
    bad = np.array(wrong(texts, "cp874", "cp1252"), dtype=object)
    assert pc.thai_text(bad)[1] is not None or pc.unsure_letters(bad)
    assert pc.unsure_letters(np.array(texts, dtype=object)) == []


def test_short_thai_words_that_are_valid_utf_8(tmp_path):
    texts = ["หนอง", "สบ", "อก", "ลพ"]
    got, txt = read(tmp_path / "a", texts, "cp874", "UTF-8")
    assert lines(txt) == (0, 1), (got, txt)
    for k, good in enumerate((texts, ["ñ 1", "São"], ["Поле", "Łódź"], ["北区"])):
        assert read(tmp_path / f"g{k}", good, "UTF-8", "UTF-8") == (good, "")


def test_names_cut_inside_their_first_thai_letter(tmp_path):
    """The file says UTF-8 and nothing else speaks: the page stays, the cut letters go. Western capitals at the end are no cut."""
    got, txt = read(tmp_path / "a", ["Zone xxx", "Block xx", "North"], "UTF-8", "UTF-8", raw={0: b"Zone \xe0\xb9", 1: b"Block \xe0"})
    assert got == ["Zone", "Block", "North"] and lines(txt) == (0, 0) and txt.count("NOTE:") == 1, txt
    got, txt = read(tmp_path / "b", ["IRMÃ", "LAJÃ"], "cp1252", "UTF-8")
    assert got == ["IRMÃ", "LAJÃ"] and lines(txt) == (1, 0), txt


def test_the_line_names_utf_8_and_the_count(tmp_path):
    texts = ["Região", "Coração", "North"]
    got, txt = read(tmp_path, texts, "UTF-8", "1252")
    assert got == texts and "read as UTF-8 (2 names)" in fixes(txt)[0] and "Thai" not in txt
    _, page = pc.thai_text(np.array(wrong(texts, "UTF-8", "cp1252"), dtype=object))
    assert page == "UTF-8" and page.count == 2 and not page.thai


@pytest.mark.parametrize("texts", [["São", "Água"], ["บ้านดอน", "หนองน้ำ"]])
def test_names_saved_wrongly_twice(texts):
    once = wrong(texts, "UTF-8", "cp1252")
    (new, page), txt = quiet(pc.thai_text, np.array(wrong(once, "UTF-8", "cp1252"), dtype=object))
    assert new.tolist() == texts and page.count == 2 and not txt
    (new, page), txt = quiet(pc.thai_text, np.array(once, dtype=object))
    assert new.tolist() == texts and not txt


def test_names_still_wrong_after_one_repair_are_said():
    twice = wrong(wrong(["São"], "UTF-8", "cp1252"), "UTF-8", "cp1252") + wrong(["Évora"], "UTF-8", "cp1252")
    (new, page), txt = quiet(pc.thai_text, np.array(twice, dtype=object))
    assert page is not None and new.tolist()[1] == "Évora" and len(warnings_of(txt)) == 1 and "still looks wrong" in txt, (new, txt)


def test_capitals_in_utf_8_that_was_read_as_thai():
    texts = ["ÓB", "SÔ", "HÖHE", "São"]
    new, page = pc.thai_text(np.array(wrong(texts, "UTF-8", "cp874"), dtype=object))
    assert new.tolist() == texts and page == "UTF-8" and not page.thai


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
