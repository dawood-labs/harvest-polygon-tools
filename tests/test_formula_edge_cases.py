"""Edge cases of the live formulas of the statistics workbook: unit names that EXACT cannot tell apart (long
numbers, names shown alike), the 'Others (n)' row, crossing levels, Thai unit names, values that round to zero
('-0.00' never shows), Thai class names, the pivot captions and the column widths of Thai text.
Synthetic data only (made-up names)."""
import re
import zipfile

import openpyxl
import pytest

import harvest_stats_excel as hs
from formula_eval import cached_values, evaluate_workbook, same, text
from test_crossing_levels import LV, grid, squares
from test_harvest_stats_excel import B, harvest_classes, report, run, step_rule, write


def units_case(d, names1, names2=None, shrink=0.0, extra_x=None):
    """One 150 x 150 m unit per name in a row (level 1 = names1, level 2 = names2 or 'b<i>'), one 100 x 100 m
    crop square in each. Report 1: the squares of the even units harvested; report 2: also every third unit.
    shrink = metres taken off the harvested square of unit 0 in report 2 (its harvest goes down a tiny bit)."""
    n = len(names1)
    names2 = names2 or [f"b{i}" for i in range(n)]
    bp = write(d / "b.gpkg", [B(200 * i, 0, 200 * i + 150, 150) for i in range(n)],
               {"region": list(names1), "block": list(names2)})
    sq = [B(200 * i + 20, 20, 200 * i + 120, 120) for i in range(n)]
    r1 = report(d / "r1.gpkg", sq, [82 if i % 2 == 0 else 81 for i in range(n)])
    sq2 = list(sq)
    if shrink:
        sq2[0] = B(20, 20, 120 - shrink, 120)
    r2 = report(d / "r2.gpkg", sq2, [82 if i % 2 == 0 or i % 3 == 0 else 81 for i in range(n)])
    return bp, r1, r2


def two_reports(tmp_path, names1, names2=None, lang=None, shrink=0.0, **kw):
    bp, r1, r2 = units_case(tmp_path, names1, names2, shrink)
    _, _, o1 = run(tmp_path, bp, ["region", "block"], r1, "2026-01-05", "a.xlsx", language=lang, **kw)
    res, txt, o2 = run(tmp_path, bp, ["region", "block"], r2, "2026-01-15", "b.xlsx", o1, **kw)
    return res, txt, o2


def formulas_match_cached(out):
    """Every formula, worked out as Excel does, equals the value saved with it. Returns the formula texts."""
    ev, cached = evaluate_workbook(out), cached_values(out)
    for sheet, cells in ev.items():
        for cell, v in cells.items():
            assert same(v, cached[sheet][cell]), (sheet, cell, v, cached[sheet][cell])
    wb = openpyxl.load_workbook(out)
    return [c.value for ws in wb.worksheets for row in ws.iter_rows() for c in row
            if isinstance(c.value, str) and c.value.startswith("=")]


def uses_exact(out):
    return any("EXACT(" in f for f in formulas_match_cached(out))


# ---------------------------------------------------------------- names EXACT cannot tell apart
def test_excel_number_to_text_rule_of_the_test_evaluator():
    assert text(1234567890123456) == "1.23456789012346E+15" and text(123456789012345) == "123456789012345"
    assert text(100.0) == "100" and text(0.1 + 0.2) == "0.3" and text(None) == "" and text("Zone A ") == "Zone A "


@pytest.mark.parametrize("names, exact", [
    (["Zone A", "Zone B", "Zone A", "Zone C"], True),                     # plain names: EXACT is used
    ([100, 101, 100, 102], True),                                           # small whole numbers: also
    ([1234567890123456, 1234567890123457, 1234567890123456, 5], False),     # 16 digits: Excel shows 1.23E+15
    (["Zone A", "Zone A ", "Zone  B", "Zone B"], True),                     # cleaned on reading: one unit each
    ([None, "(no value)", "Zone A", None], False),                          # a missing value and its label
    (["(outside the boundary)", "Zone A", "Zone B", "Zone C"], False),      # named like the outside row
    (["(ไม่มีค่า)", "Zone A", "Zone B", "Zone C"], False),                  # the Thai label, in English too
])
def test_exact_only_when_every_name_is_shown_once(tmp_path, names, exact):
    res, _, out = two_reports(tmp_path, names)
    assert uses_exact(out) == exact                      # (and every formula equals its saved value)
    tab_link = hs.read_previous(out)                     # the workbook still reads as the previous one
    assert tab_link[0]["levels"][0]["field"] == "region"


class FakeTable:
    """The part of Table3 that exact_safe reads."""
    def __init__(self, keys, nl=2):
        self.keys, self.nl = keys, nl

    def grouped(self, n):
        return [(g, None) for g in dict.fromkeys(k if k == hs.OUTSIDE_KEY else k[:n] for k in self.keys)]

    def level_cells(self, key, n):
        return hs.Table3.level_cells(self, key, n)


def test_exact_safe_needs_one_text_per_unit():
    assert hs.excel_text(123456789012345) == "123456789012345" and hs.excel_text(1e15) is None
    assert hs.excel_text(2.5) is None and hs.excel_text("x") == "x" and hs.excel_text(7.0) == "7"
    ok = [("A", "b1"), ("A", "b2"), ("B", "b1"), hs.OUTSIDE_KEY]
    assert hs.exact_safe(FakeTable(ok)) and not hs.exact_safe(FakeTable([]))
    assert not hs.exact_safe(FakeTable([(1, "b1"), ("1", "b1")]))            # two units both shown as 1
    assert not hs.exact_safe(FakeTable([("A", 2), ("A", "2")]))              # the same on level 2
    assert not hs.exact_safe(FakeTable([("A", 2.5)]))                        # a fraction: Excel's own text
    assert not hs.exact_safe(FakeTable([(None, "b"), ("(no value)", "c")]))  # a missing value and its label
    assert hs.exact_safe(FakeTable([("A", "x"), ("B", "x")]))                # same level-2 name, other unit


# ---------------------------------------------------------------- 'Others (n)', crossing levels, Thai names
def test_others_row_with_more_than_twenty_units(tmp_path):
    names = [f"Unit {i:02d}" for i in range(23)]
    for lang, word in ((None, "Others (3)"), ("th", "อื่น ๆ (3)")):
        d = tmp_path / (lang or "en")
        d.mkdir()
        _, _, out = two_reports(d, names, lang=lang)
        assert uses_exact(out)
        wb = openpyxl.load_workbook(out)
        cd = wb.worksheets[-2]                           # 'Chart data' (hidden, before the data sheet)
        rows = [r for r in cd.iter_rows() if r[0].value == word]
        assert len(rows) == 1
        f = rows[0][1].value
        assert f.startswith("=SUM(") and "-SUM(" in f    # all units minus the rows shown


def test_crossing_levels_formulas(tmp_path):
    top, villages, strips = grid(tmp_path / "g")
    crops = squares(0, 0, 2000, 2000)
    r1 = report(tmp_path / "r1.gpkg", crops, harvest_classes(crops, step_rule(500)))
    r2 = report(tmp_path / "r2.gpkg", crops, harvest_classes(crops, step_rule(1300)))
    _, _, o1 = run(tmp_path, [strips, top, villages], LV, r1, "2026-01-10", "s1.xlsx")
    _, _, o2 = run(tmp_path, [strips, top, villages], LV, r2, "2026-01-20", "s2.xlsx", o1)
    assert uses_exact(o2)


def test_thai_unit_names_with_formulas(tmp_path):
    names = ["ภาคเหนือ", "ภาคใต้", "ภาคเหนือ", "ภาคกลาง"]
    _, _, out = two_reports(tmp_path, names, ["แปลง ๑", "แปลง ๒", "แปลง ๓", "แปลง ๑"], lang="th")
    assert uses_exact(out)
    wb = openpyxl.load_workbook(out, data_only=True)
    assert {"ภาคเหนือ", "ภาคใต้", "ภาคกลาง"} <= {c.value for c in wb["สถิติ"]["A"]}


# ---------------------------------------------------------------- nothing shows as -0.00
def shows_minus_zero(v, fmt):
    m = re.match(r"#,##0\.?(0*);", fmt or "")
    return isinstance(v, float) and m is not None and v < 0 and round(v, len(m.group(1))) == 0


def test_a_tiny_drop_shows_as_zero_and_is_not_flagged(tmp_path):
    fields = write(tmp_path / "f.gpkg", [B(200 * i, 0, 200 * i + 150, 150) for i in range(4)],
                   {"field_id": [f"F{i}" for i in range(4)]})
    res, txt, out = two_reports(tmp_path, ["Zone A", "Zone B", "Zone A", "Zone C"], shrink=0.01, fields=fields)
    assert "less harvest than before" not in txt                        # -0.0002 ac: zero at 2 decimals, no warning
    formulas_match_cached(out)
    wb = openpyxl.load_workbook(out, data_only=True)
    for ws in wb.worksheets[:-1]:
        for row in ws.iter_rows():
            for c in row:
                assert not shows_minus_zero(c.value, c.number_format), (ws.title, c.coordinate, c.value)
                assert c.fill.fgColor.rgb != "00" + hs.C_NEG_FILL and c.fill.fgColor.rgb != hs.C_NEG_FILL, \
                    (ws.title, c.coordinate)
    st = wb["Stats"]
    header = [c.value for c in st[2]]
    col = header.index("Crop Harvested on 15-01-2026") + 1
    row = next(r for r in st.iter_rows(min_row=3) if r[0].value == "Zone A" and r[1].value == "b0")
    assert row[col - 1].value == 0.0                     # unit 0: the tiny drop is written as 0
    # a real drop (0.5 ac) is in the warning list (and the period shows 0)
    (tmp_path / "x").mkdir()
    _, txt2, out2 = two_reports(tmp_path / "x", ["Zone A", "Zone B", "Zone A", "Zone C"], shrink=20.0)
    assert "less harvest than before" in txt2


def test_complete_tile_uses_the_shown_rounding():
    res = {"pace": [None, 1.0], "remaining": 0.004, "dates": ["05-01-2026", "15-01-2026"],
           "unit": {"decimals": 2}}
    assert hs.forecast(res) is None                      # 0.004 shows as 0.00: nothing left
    res["remaining"] = 0.006
    assert hs.forecast(res) is not None


def test_km2_keeps_its_own_decimals():
    assert hs.default_decimals("km2") == 6
    assert {hs.default_decimals(u) for u in ("acres", "hectares", "rai", "m2")} == {hs.AREA_DECIMALS}


# ---------------------------------------------------------------- Thai class names, captions, widths
def test_known_class_names_in_thai_unknown_codes_kept():
    with hs.workbook_view("th"):
        assert hs.class_name("Cloud") == "เมฆ" and hs.class_name("no data") == "ไม่มีข้อมูล"
        assert hs.class_name("331") == "331" and hs.class_name("Smoke plume") == "Smoke plume"
    assert hs.class_name("Cloud") == "Cloud"


def test_thai_class_label_in_headers_and_pivot_caption(tmp_path):
    bp, r1, r2 = units_case(tmp_path, ["Zone A", "Zone B", "Zone A", "Zone C"])
    crops = [B(200 * i + 20, 20, 200 * i + 120, 120) for i in range(4)]
    r3 = report(tmp_path / "r3.gpkg", crops, [82, 282, 82, 331])
    _, _, o1 = run(tmp_path, bp, ["region", "block"], r1, "2026-01-05", "a.xlsx", language="th")
    _, _, o2 = run(tmp_path, bp, ["region", "block"], r3, "2026-01-15", "b.xlsx", o1, class_names={"282": "Cloud"})
    wb = openpyxl.load_workbook(o2)
    head = [c.value for c in wb["สถิติ"][2]]
    assert "เมฆ เมื่อ 15-01-2026" in head and "331 เมื่อ 15-01-2026" in head
    with zipfile.ZipFile(o2) as z:
        xml = "".join(z.read(n).decode("utf-8") for n in z.namelist() if "pivotTable" in n and n.endswith(".xml"))
    assert 'grandTotalCaption="ผลรวมทั้งหมด"' in xml and 'dataCaption="ค่า"' in xml


def test_thai_marks_take_no_width():
    assert hs.text_width("ที่") == 1 and hs.text_width("abc") == 3 and hs.text_width("พื้นที่") == 3
