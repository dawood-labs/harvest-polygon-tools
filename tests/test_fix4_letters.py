"""The letters of names in a .dbf: every kind of name x the code page it is written in x what the file says about itself. The page
that the file names is used value by value; another one only when it cannot be read, a doubt is a WARNING (synthetic names only).
Run: python -m pytest -q tests/test_fix4_letters.py"""
import sys
from pathlib import Path

import numpy as np
import pyogrio
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import preprocess_classified as pc  # noqa: E402
from test_cloud_and_checks import warnings_of  # noqa: E402
from test_fixed_inputs import fixes, save  # noqa: E402
from test_postprocess_remaining import B, quiet  # noqa: E402

THAI_PAGE = ["874", "CP874", "cp874", "ANSI 874", "ANSI874", "WINDOWS-874", "windows-874", "WINDOWS874", "x-windows-874", "OEM 874", "TIS-620",
             "TIS620", "tis620", "MS874", "IBM874", "ibm874", "CP-874", "874 ", "874\r\n", "ISO-8859-11", "Thai"]
WEST_PAGE = ["1252", "CP1252", "ANSI 1252", "ANSI1252", "windows-1252", "WINDOWS1252", "LATIN1", "latin-1", "ISO-8859-1", "ISO8859-1", "88591",
             "ISO 8859-1", "ANSI 1252\n"]
UTF_PAGE = ["UTF-8", "utf-8", "UTF8", "utf8", "UTF 8", "65001", "CP65001", "UTF-8 BOM", "utf-8 "]
UNKNOWN = ["OEM", "ANSI", "SYSTEM", "???", "1"]
NOTHING = [None, ""]
PAGE = {**{c: "cp874" for c in THAI_PAGE}, **{c: "cp1252" for c in WEST_PAGE}, **{c: "UTF-8" for c in UTF_PAGE}, **{c: None for c in UNKNOWN + NOTHING}}
THAI = {"zone": ["โซน 1", "โซน 2"], "zone letter": ["โซนA", "โซนB"], "district": ["เขต 1", "เขต 2"], "district letter": ["เขต A", "North"],
        "village": ["หมู่ 5", "หมู่ 6"], "short": ["ม.1", "ม.2/1", "ต.3"], "short r": ["ร.1", "ส.1"], "digits": ["๑", "๒", "๓"],
        "word digits": ["เขต ๑", "โซน ๒"], "letters": ["ก", "ข", "ค", "ง"], "letter number": ["ก1", "ข2"], "colour": ["สี 1", "สี 2"],
        "block": ["Block สี", "Block สา"], "zone word": ["Zone ก", "Zone ข"], "short words": ["กทม.", "อบต.", "ฯลฯ"],
        "words": ["อ้อย", "นาข้าว 12", "บ้าน A", "ไร่", "แปลง ก", "เหนือ", "ฤทธิ์", "น้ำ"], "one": ["หนองน้ำ", "North"]}
WEST = {"names": ["São João", "Peña", "Café", "Müller Süd", "Évora"], "capitals": ["REGIÃO", "ÉTÉ", "CÔTÉ"], "signs": ["Nº 5", "5 m²", "Área 1ª"],
        "start": ["Öst", "Älv", "Água"], "quotes": ["L’Été", "“Süd”", "Côté – Nord"], "two capitals": ["Bloc ÉÈ", "Lote ÀÉ"], "one letter": ["Zone É", "North"]}


def read(d, texts, enc, cpg, byte=0, role="boundary", raw=None):
    """(names as the tools read them, the output). raw = {row: bytes written over the value}."""
    d.mkdir(parents=True, exist_ok=True)
    p = save(d / "b.shp", [B(20 * i, 0, 20 * i + 10, 10) for i in range(len(texts))], fields={"name": np.array(texts, dtype=object)}, encoding=enc)
    c, q = p.with_suffix(".cpg"), p.with_suffix(".dbf")
    c.unlink(missing_ok=True)
    if cpg is not None:
        c.write_text(cpg)
    b = bytearray(q.read_bytes())
    b[29] = byte
    head, row = int.from_bytes(b[8:10], "little"), int.from_bytes(b[10:12], "little")
    for i, t in (raw or {}).items():
        b[head + i * row + 1:head + (i + 1) * row] = t.ljust(row - 1)[:row - 1]
    q.write_bytes(b)
    pc.take_fixed()
    pc._SETTLED.clear()
    _, txt = quiet(pc.settle_crs, [(p, role)])
    return pc.vector_read(p)[3][0].tolist(), txt


def expected(texts, enc, page, kind):
    """(names, FIXED lines, WARNING lines) of one cell, from the rule: the declared page counts value by value unless it is impossible:
    Western = all valid UTF-8, or Thai that gives no Western names (or half of them hold a sign that no name has); UTF-8 = cannot be read and all Thai or all Western; Thai = most
    of them cannot be read. Nothing declared = proof, or Western names (each with an ASCII letter, and not all of them proper Thai as well), or a WARNING."""
    raw = {t.encode(enc) for t in texts if not t.isascii()}
    latin = [any(65 <= c <= 90 or 97 <= c <= 122 for c in t) for t in raw]
    if page == enc:
        return texts, 0, 0
    if page is None:
        return (texts, 0, int(not all(latin) or all(map(pc._thai_value, raw)))) if enc == "cp1252" else (texts, 1, 0)

    def fails(t):
        try:
            return not t.decode(page)
        except UnicodeDecodeError:
            return True
    beyond = [[c for c in t.decode("cp1252", "replace") if ord(c) > 127] for t in raw]
    foreign = [not a and (len(s) > 2 or sum(c.isalpha() for c in s) > 1) for a, s in zip(latin, beyond)]
    sure = {("cp1252", "UTF-8"): True, ("cp1252", "cp874"): 2 * sum(foreign) >= len(raw) or 2 * sum(any(c in "¡¢¤¥¦¨¬´¶·¸¹¼½¾×" for c in s) for s in beyond) >= len(raw), ("UTF-8", "cp874"): any(map(fails, raw)),
            ("UTF-8", "cp1252"): all(latin), ("cp874", "UTF-8"): 2 * sum(map(fails, raw)) > len(raw), ("cp874", "cp1252"): False}[page, enc]
    return (texts, 1, 0) if sure else ([t.encode(enc).decode(page, "replace") for t in texts], 0, 1)


def cell(tmp_path, k, kind, texts, enc, cpg, byte=0):
    got, txt = read(tmp_path / str(k), texts, enc, cpg, byte)
    page = PAGE[cpg] if PAGE[cpg] or not byte else {0x50: "cp874", 0x03: "cp1252"}.get(byte)
    names, fix, warn = expected(texts, enc, page, kind)
    if cpg in UNKNOWN:
        warn = 1                                                     # the line that names the .cpg text
    at = (kind, enc, cpg, byte, got, txt)
    assert got == names, at
    assert len(fixes(txt)) == fix and (not fix or "read as " + ("Thai " if kind in THAI else enc) in fixes(txt)[0]), at
    assert len(warnings_of(txt)) == warn and (warn or fix or not txt.strip()), at
    if cpg in UNKNOWN:
        assert f"says '{cpg}'" in txt, at


@pytest.mark.parametrize("kind", THAI)
def test_thai_names(tmp_path, kind):
    k = 0
    for enc in ("cp874", "UTF-8"):
        for cpg in THAI_PAGE + WEST_PAGE[:3] + ["ISO-8859-1"] + UTF_PAGE + UNKNOWN + NOTHING:
            k += 1
            cell(tmp_path, k, kind, THAI[kind], enc, cpg)


@pytest.mark.parametrize("kind", WEST)
def test_western_names(tmp_path, kind):
    k = 0
    for enc, pages in (("cp1252", WEST_PAGE + UTF_PAGE + UNKNOWN + NOTHING), ("UTF-8", UTF_PAGE + WEST_PAGE[:3] + UNKNOWN + NOTHING)):
        for cpg in pages:
            k += 1
            cell(tmp_path, k, kind, WEST[kind], enc, cpg)


@pytest.mark.parametrize("kind", ["names", "capitals", "signs", "start"])
@pytest.mark.parametrize("enc", ["cp1252", "UTF-8"])
def test_western_names_that_the_file_calls_thai(tmp_path, kind, enc):
    """Both alphabets in one word: said, never changed (UTF-8 is taken only when the Thai page cannot read most of them)."""
    got, txt = read(tmp_path, WEST[kind], enc, "874")
    names, fix, warn = expected(WEST[kind], enc, "cp874", kind)
    assert got == names and len(warnings_of(txt)) == warn and len(fixes(txt)) == fix and (fix or "874" in txt), (got, txt)


@pytest.mark.parametrize("byte, page", [(0x50, "cp874"), (0x7c, "cp874"), (0x03, "cp1252"), (0x57, None), (0, None)])
def test_the_language_byte(tmp_path, byte, page):
    for k, (enc, texts) in enumerate((("cp874", THAI["words"]), ("cp1252", WEST["names"]))):
        got, txt = read(tmp_path / str(k), texts, enc, None, byte)
        west = enc == "cp1252"                                     # Western names in a file that says Thai: kept, and said
        assert (got == texts) == (not west or page != "cp874") and len(fixes(txt)) == (not west and page != "cp874"), txt
        assert len(warnings_of(txt)) == (west and page == "cp874"), txt
        got, txt = read(tmp_path / f"c{k}", texts, enc, enc, byte)                    # the .cpg file goes first
        assert got == texts and not txt.strip()


@pytest.mark.parametrize("enc, cpg, value, shown", [
    ("cp874", "874", b"note \xfc\xfd", "note \ufffd\ufffd"), ("cp874", "ANSI 874", "ทดสอบ".encode("utf-8"), None), ("UTF-8", "UTF-8", b"ab\xe0\xb8 cd", "ab\ufffd cd"),
    ("UTF-8", "UTF-8", "ทดสอบ".encode("cp874"), None), ("cp1252", "1252", b"ab\x81", "ab\ufffd")])
def test_one_damaged_value_among_good_ones(tmp_path, enc, cpg, value, shown):
    texts = (WEST["names"] if enc == "cp1252" else THAI["words"]) + ["xxxxxxxxxxxxxxxxxxxx"]
    got, txt = read(tmp_path, texts, enc, cpg, raw={len(texts) - 1: value})
    assert got[:-1] == texts[:-1] and "\ufffd" in got[-1] and (shown is None or got[-1] == shown), got
    w = warnings_of(txt)
    n = sum(not t.isascii() for t in texts[:-1]) + 1
    assert not fixes(txt) and len(w) == 1 and f"1 of {n} names" in w[0] and repr(got[-1]) in w[0] and ".cpg file" in w[0], txt


@pytest.mark.parametrize("good, thai", [(20, True), (9, True), (8, False), (3, False)])
def test_damaged_values_without_a_code_page(tmp_path, good, thai):
    """Nine of ten names are proper Thai: read as Thai, and the others are said. Fewer: nothing is certain, one WARNING."""
    texts = [f"{'กขคงจ'[i % 5]}า{'นมลรส'[i // 5]} {i}" for i in range(good)]
    got, txt = read(tmp_path, texts + ["xxxxxxxxxx"], "cp874", None, raw={good: b"note \xfc"})
    w = warnings_of(txt)
    assert (got[:-1] == texts) == thai == bool(fixes(txt)) and len(w) == 1, txt
    assert (f"1 of {good + 1} names" in w[0] and "'note \ufffd'" in w[0]) if thai else "does not say its code page" in w[0], txt


def test_western_and_utf_8_pages_that_are_impossible(tmp_path):
    """A cut end of a UTF-8 name under a Western page keeps a sign; one broken name in a UTF-8 file changes nothing else."""
    long, n = "ทดสอบ" * 3, len(THAI["words"])
    got, txt = read(tmp_path / "a", THAI["words"] + ["x" * 29], "UTF-8", "1252", raw={n: long.encode()[:29]})
    assert got == THAI["words"] + [long[:9] + "\ufffd"] and len(fixes(txt)) == 1 and txt.count("NOTE:") == 1 and not warnings_of(txt), txt
    got, txt = read(tmp_path / "b", WEST["names"] + ["Xxxxxxx"], "UTF-8", "UTF-8", raw={len(WEST["names"]): b"Caf\xe9 1"})
    assert got == WEST["names"] + ["Caf\ufffd 1"] and not fixes(txt) and len(warnings_of(txt)) == 1, txt
    for k, (enc, texts, n) in enumerate((("cp1252", ["É", "È"], 0), ("cp874", ["Zone ม"], 0),
                                         ("cp874", ["ป.", "ม.", "ต."], 1), ("cp1252", ["À.", "É.", "Ü."], 0),
                                         ("cp1252", ["Côté Est – Nord", "“A”", "…"], 0))):
        got, txt = read(tmp_path / f"c{k}", texts, enc, "1252")                      # nothing impossible in them: never changed
        assert n is None or len(warnings_of(txt)) == n, (texts, txt)                 # (a name that is only a sign, "».", is said)
        assert got == [t.encode(enc).decode("cp1252") for t in texts] and not fixes(txt), txt


def test_two_damaged_values_never_become_one_name(tmp_path):
    got, txt = read(tmp_path, ["R1xx", "R2xx", "R3xx"] + THAI["words"], "UTF-8", "UTF-8", raw={0: b"R\xe9", 1: b"R\xe8", 2: b"S\xe8"})
    assert len(set(got[:3])) == 3 and all("\ufffd" in x for x in got[:3]) and got[2] == "S\ufffd" and len(warnings_of(txt)) == 1


@pytest.mark.parametrize("cpg", ["UTF-8", None])
@pytest.mark.parametrize("width", [29, 30])
def test_a_name_cut_inside_its_last_letter(tmp_path, cpg, width):
    long = "ทดสอบ" * 3
    texts = THAI["words"] + ["x" * width]
    got, txt = read(tmp_path, texts, "UTF-8", cpg, raw={len(texts) - 1: long.encode()[:29]})
    assert got[:-1] == texts[:-1] and got[-1] == long[:9] and not warnings_of(txt) and len(fixes(txt)) == (cpg is None)
    assert txt.count("NOTE:") == 1 and "cut inside the last letter" in txt
    got, txt = read(tmp_path / "l1", texts, "UTF-8", cpg, role="previous report", raw={len(texts) - 1: long.encode()[:29]})
    assert "code page" not in txt and (cpg is None or got[:-1] == texts[:-1])                            # its names are not used: no stop


def test_a_name_that_is_only_a_cut_letter_is_never_empty(tmp_path):
    got, txt = read(tmp_path, ["\u00c4", "\u00d6", "\u00dc"], "cp1252", "UTF-8")             # one byte each, the first one fills its field
    assert all("\ufffd" in x for x in got) and len(set(got)) == 3 and len(warnings_of(txt)) == 1, (got, txt)


def test_other_code_pages(tmp_path):
    cyr, east = ["Поле", "Ферма 1"], ["Łódź", "Żyto"]
    for k, (texts, enc, cpg) in enumerate([(cyr, "cp1251", c) for c in ("1251", "ANSI 1251", "windows-1251")] + [
            (east, "cp1250", c) for c in ("1250", "ANSI 1250", "CP1250", "windows-1250")] + [(east, "iso8859-2", "ISO-8859-2")]
            + [(["Çığ"], "cp1254", "1254"), (["田 1"], "gbk", "GBK"), (["田 1"], "gbk", "936"), (["田 1"], "cp950", "Big5")]):
        assert read(tmp_path / str(k), texts, enc, cpg) == (texts, ""), (texts, cpg)
    for k, cpg in enumerate((None, "1251")):
        got, txt = read(tmp_path / f"u{k}", cyr, "UTF-8", cpg)
        assert (got == cyr and len(fixes(txt)) == 1) if cpg is None else (not fixes(txt) and len(warnings_of(txt)) == 1), txt
    got, txt = read(tmp_path / "n", cyr, "cp1251", None)
    assert not fixes(txt) and len(warnings_of(txt)) == 1


def test_field_names_in_every_spelling(tmp_path):
    p = save(tmp_path / "f.shp", [B(0, 0, 10, 10)], fields={"ชื่อ": np.array(["เขต"], dtype=object), "no": np.array([5])}, encoding="cp874")
    for cpg in ("874", "ANSI 874", None):
        p.with_suffix(".cpg").unlink(missing_ok=True)
        p.with_suffix(".cpg").write_text(cpg) if cpg else None
        pc._SETTLED.clear()
        quiet(pc.settle_crs, [(p, "boundary")])
        assert list(pc.vector_info(p)["fields"]) == ["ชื่อ", "no"]
        assert pc.vector_read(p, columns=["ชื่อ"])[3][0].tolist() == ["เขต"] and pc.vector_read(p, columns=["no"])[3][0].tolist() == [5]


def test_letters_that_were_saved_wrong():
    """Texts of a GeoPackage: only when one page repairs all of them; right names of any language are left alone."""
    for kind, texts in THAI.items():
        for enc in ("cp874", "UTF-8"):
            assert pc.code_page([t.encode(enc) for t in texts]) == enc, (kind, enc)
    for kind, texts in WEST.items():
        assert pc.code_page([t.encode("cp1252") for t in texts]) is None and not pc.page_open([t.encode("cp1252") for t in texts]), kind
    half = [t.encode("cp874") for t in THAI["words"]] + ["Peña".encode("cp1252")]
    assert pc.code_page(half) is None and pc.page_open(half)                      # most are wrong, no page repairs all: a WARNING
    few = [t.encode("cp1252") for t in WEST["names"]] + ["บ้าน".encode("cp874")]
    assert pc.code_page(few) is None and not pc.page_open(few)
    assert pc.code_page([]) is None and not pc.page_open([])


def test_a_plain_file_is_never_looked_at_twice(tmp_path):
    for k, cpg in enumerate(THAI_PAGE + WEST_PAGE + UTF_PAGE + UNKNOWN + NOTHING):
        assert read(tmp_path / str(k), ["North", "South 2"], "UTF-8", cpg) == (["North", "South 2"], "")
    p = tmp_path / "0" / "b.shp"
    assert not pc._enc_kw(p) and pyogrio.read_info(str(p))["features"] == 2


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
