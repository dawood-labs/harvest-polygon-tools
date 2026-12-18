"""The statistics workbook in English or Thai, its live formulas, 2 decimals for areas, the total harvested /
remaining columns of the sheet 'Field data' and the % columns shown as percentages."""
import re
import string

import openpyxl
import pytest

import harvest_stats_excel as hs
from formula_eval import cached_values, evaluate_workbook, same
from test_field_sheet import DATES, FIELDS, field_layer, reports
from test_harvest_stats_excel import boundary, close, hidden, run, stats_table

# Latin text allowed in a Thai workbook: names from the data (level titles and values, survey columns and values),
# file names, the coordinate system, 'Pivot' (an Excel word) and 'P' (the harvest % in the status note)
DATA_WORDS = sorted({"region", "block", "North", "South", "Block 1", "Block 2", "field_id", "zone", "variety",
                     "WGS 84 / UTM zone 31N (EPSG:32631)", "Pivot"}
                    | {r[0] for r in FIELDS} | {r[2] for r in FIELDS} | {r[3] for r in FIELDS}, key=len, reverse=True)
ALLOWED = re.compile(r"[\w.-]+\.(?:gpkg|xlsx|shp)|\d\d-\d\d-\d{4}|\bP\b|"
                     + "|".join(re.escape(w) for w in DATA_WORDS))


def english_left(texts):
    """The visible texts that still hold Latin letters once the allowed words are taken out."""
    return [t for t in texts if re.search(r"[A-Za-z]", ALLOWED.sub("", str(t)))]


def visible_texts(path):
    """Every text cell of the visible sheets (and the sheet names)."""
    wb = openpyxl.load_workbook(path)
    out = [ws.title for ws in wb.worksheets if ws.sheet_state == "visible"]
    for ws in wb.worksheets:
        if ws.sheet_state != "visible":
            continue
        out += [c.value for row in ws.iter_rows() for c in row if isinstance(c.value, str)
                and not c.value.startswith("=")]
    return out


def season(tmp_path, name, langs, fields=True):
    """Three reports of the crop squares with the field survey; langs = the --language of each run (None = not
    given). Returns the three outputs and the messages of each run."""
    bp = boundary(tmp_path / "b.gpkg")
    fp = field_layer(tmp_path / "fields.gpkg") if fields else None
    rps = reports(tmp_path)
    prev, outs, txts = None, [], []
    for k, (rp, lang) in enumerate(zip(rps, langs)):
        _, txt, out = run(tmp_path, bp, ["region", "block"], rp, DATES[k], f"{name}{k}.xlsx", prev, fields=fp,
                          language=lang)
        prev = out
        outs.append(out)
        txts.append(txt)
    return outs, txts


# ---------------------------------------------------------------- 1. language
def test_text_table_is_complete():
    fmt = string.Formatter()
    for key, pair in hs.TEXTS.items():
        assert isinstance(pair, tuple) and len(pair) == 2 and pair[0] and (pair[1] or key == "k_end"), key
        en = {f for _, f, _, _ in fmt.parse(pair[0]) if f}
        th = {f for _, f, _, _ in fmt.parse(pair[1]) if f}
        assert th <= en | {"k", "u"}, key                # every Thai field is passed by the code
    for key in ("sheet_dashboard", "sheet_stats", "sheet_fields", "sheet_pivot", "sheet_chart"):
        for name in hs.TEXTS[key]:
            assert len(name) <= 31 and not any(ch in name for ch in "[]:*?/\\") and name != hs.DATA_SHEET
    assert len({hs.TEXTS[k][1] for k in hs.TEXTS if k.startswith("sheet_")}) == 5
    assert [hs.language_code(x) for x in ("en", "English", "TH", "thai", "2", "xx")] == ["en", "en", "th", "th", "th",
                                                                                          None]


def test_thai_workbook_is_thai_and_works_as_the_previous_workbook(tmp_path):
    th, th_txt = season(tmp_path, "th", ["th", None, "en"])        # Thai, kept Thai, then switched to English
    en, _ = season(tmp_path, "en", [None, None, None])
    for t, e in zip(th, en):                                         # the same numbers in both languages
        assert hidden(t)[1] == hidden(e)[1]
        assert hs.read_previous_all(t)[3] == hs.read_previous_all(e)[3]
    m0, m1, m2 = (hidden(o)[0] for o in th)
    assert (m0["language"], m1["language"], m2["language"]) == ("th", "th", "en")
    assert "this workbook is written in English" in th_txt[2] and "this workbook is written" not in th_txt[1]
    wb = openpyxl.load_workbook(th[1], data_only=True)
    assert wb.sheetnames == [hs.TEXTS[k][1] for k in ("sheet_dashboard", "sheet_stats", "sheet_fields",
                                                      "sheet_pivot", "sheet_chart")] + [hs.DATA_SHEET]
    texts = visible_texts(th[1])
    assert not english_left(texts), english_left(texts)[:5]
    assert english_left(visible_texts(th[2]))                        # (the scan does see English)
    st = wb.worksheets[1]
    assert st["A1"].value == "พื้นที่ทั้งหมดมีหน่วยเป็นเอเคอร์ วันที่รายงาน 15-01-2026"
    head = [c.value for c in st[2]]
    assert head[:3] == ["region", "block", "พื้นที่เพาะปลูกทั้งหมด"]      # level titles come from the data
    assert "พื้นที่เก็บเกี่ยวแล้วทั้งหมด (15-01-2026)" in head and "พื้นที่คงเหลือทั้งหมด (15-01-2026)" in head
    assert st.cell(row=st.max_row, column=1).value == "รวม"
    fd = wb.worksheets[2]
    status = {c.value for c in fd[get_col(fd, "สถานะการเก็บเกี่ยว")] if c.row > 6 and c.value}
    assert status and status <= {hs.TEXTS[k][1] for k in ("st_none", "st_not", "st_being", "st_done", "st_gone")}
    for c in st[3] + fd[6]:                                           # Thai letters need a font that has them
        assert c.font.name == "Tahoma"
    # the English workbook of the third run is a normal English workbook again
    assert openpyxl.load_workbook(th[2]).sheetnames[:3] == ["Dashboard", "Stats", "Field data"]
    # an English previous workbook gives a Thai one, and the rebuild from the hidden data keeps the language
    _, txt, out = run(tmp_path, boundary(tmp_path / "b.gpkg"), ["region", "block"], reports(tmp_path)[2], DATES[2],
                      "mix.xlsx", en[1], fields=tmp_path / "fields.gpkg", language="th")
    assert "this workbook is written in Thai" in txt and hidden(out)[1] == hidden(en[2])[1]
    wb2, _ = hs.workbook_from_saved(out)
    assert wb2.sheetnames[1] == "สถิติ"


def test_renamed_code_column_and_class_names_in_both_languages():
    assert hs.label_name("Cloud on 05-01-2026", "2026-01-05") == "Cloud"
    assert hs.label_name("เมฆ เมื่อ 05-01-2026", "2026-01-05") == "เมฆ"
    assert hs.label_name("Cloud cover", "2026-01-05") is None
    labels = {("282", "2026-01-05"): "Cloud on 05-01-2026"}
    assert hs.code_label("282", labels) == "Cloud"
    with hs.workbook_view("th"):
        assert hs.tr("on_date", name="Cloud", d="15-01-2026") == "Cloud เมื่อ 15-01-2026"
        assert hs.tr("totals") == "รวม" and hs.unit_text(hs.pc.UNIT_BY_KEY["rai"]) == "ไร่"
    assert hs.tr("totals") == "Totals"                               # the view is restored


def test_language_flag(tmp_path, capsys):
    with pytest.raises(SystemExit):
        hs.main(["--boundary", "x.shp", "--report", "y.shp", "--language", "fr"])
    assert "--language" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        hs.main(["--boundary", "x.shp", "--report", "y.shp", "--decimals", "9"])
    with pytest.raises(hs.UserError, match="language"):
        hs.run(tmp_path / "b.gpkg", [], tmp_path / "r.gpkg", "2026-01-05", tmp_path / "o.xlsx", language="fr")


def get_col(ws, header):
    for row in ws.iter_rows(max_row=12):
        for c in row:
            if c.value == header:
                return c.column_letter
    raise AssertionError(header)


# ---------------------------------------------------------------- 2. live formulas
def test_formulas_give_the_numbers_of_the_tool(tmp_path):
    outs, _ = season(tmp_path, "f", [None, None, None])
    for lang in ("en", "th"):
        out = outs[2] if lang == "en" else season(tmp_path, "g", ["th", None, None])[0][2]
        ev, cached = evaluate_workbook(out), cached_values(out)
        assert {"Stats", "Field data", "Dashboard", "Chart data"} <= set(ev) or lang == "th"
        for sheet, cells in ev.items():                  # every formula = the value the tool computed and saved
            for cell, v in cells.items():
                assert same(v, cached[sheet][cell]), (sheet, cell, v, cached[sheet][cell])
    # the formulas agree with the per-row numbers of the history
    meta, values, labels = hs.read_previous(outs[2])
    unit = hs.pc.get_unit(meta["unit"])
    tab = hs.Table3(values, meta["reports"], meta["levels"], {}, unit)
    ev = evaluate_workbook(outs[2])["Stats"]
    header, rows, _ = stats_table(outs[2])
    H, R = header.index("Total Harvested Crop (25-01-2026)"), header.index("Total Remaining Crop (25-01-2026)")
    keys = [k for k in tab.keys]
    for i, k in enumerate(keys):
        n = tab.numbers(k)
        r = 3 + i
        L = openpyxl.utils.get_column_letter
        assert close(ev[f"{L(H + 1)}{r}"], n["harvested"], 1e-9) and close(ev[f"{L(R + 1)}{r}"], n["remaining"], 1e-9)
        hp = ev[f"{L(H + 3)}{r}"]
        assert (hp == "" and n["total"] <= 0) or close(hp, n["harvested"] / n["total"], 1e-12)
    tot = tab.totals()
    assert close(rows[-1][H], tot["harvested"], 1e-9) and close(rows[-1][R], tot["remaining"], 1e-9)


def test_row_formulas_only_read_their_own_row(tmp_path):
    outs, _ = season(tmp_path, "s", [None, None])
    wb = openpyxl.load_workbook(outs[1])
    for name in ("Stats", "Field data"):
        ws = wb[name]
        body = [c for row in ws.iter_rows() for c in row if isinstance(c.value, str) and c.value.startswith("=")
                and "SUBTOTAL" not in c.value and c.row < ws.max_row]
        assert body
        for c in body:
            rows_used = {int(x) for x in re.findall(r"[A-Z]+(\d+)", c.value)}
            assert rows_used == {c.row}, (name, c.coordinate, c.value)     # sorting / filtering cannot break them
        last = [c.value for c in ws[ws.max_row] if isinstance(c.value, str) and c.value.startswith("=")]
        assert any(v.startswith("=SUBTOTAL(9,") for v in last)            # the Totals row follows a filter
    dash = wb["Dashboard"]
    assert dash["B7"].value.startswith("=SUM('Stats'!$C$") and dash["D7"].value.startswith("=SUM('Stats'!")


def test_no_formula_error_without_crop(tmp_path):
    outs, _ = season(tmp_path, "z", [None])
    ev = evaluate_workbook(outs[0])                   # raises on a division by zero
    ws = openpyxl.load_workbook(outs[0], data_only=True)["Field data"]
    rows = list(ws.iter_rows(values_only=True))
    hr = next(i for i, r in enumerate(rows) if r[0] == "field_id")
    head = list(rows[hr])
    crop, pct = head.index("Crop Area in Field"), head.index("Total Harvested Crop % (05-01-2026)")
    empty = [r for r in rows[hr + 1:-1] if r[0] == "FD"]          # the field without crop
    assert empty and all(not r[crop] and r[pct] in ("", None) for r in empty)
    assert ev["Field data"]


# ---------------------------------------------------------------- 3. two decimals
@pytest.mark.parametrize("unit", ["acres", "hectares", "km2"])
def test_areas_shown_with_two_decimals_stored_exact(tmp_path, unit):
    outs, _ = season(tmp_path, "d", [None], fields=True) if unit == "acres" else (None, None)
    if outs is None:
        bp = boundary(tmp_path / "b.gpkg")
        _, _, out = run(tmp_path, bp, ["region", "block"], reports(tmp_path)[0], DATES[0], "d.xlsx", unit=unit)
        outs = [out]
    wb = openpyxl.load_workbook(outs[0], data_only=True)
    nd = 6 if unit == "km2" else 2                       # km2 keeps its own 6 decimals (2 would show 0.00)
    two = "#,##0.{0};-#,##0.{0};#,##0.{0}".format("0" * nd)
    st = wb["Stats"]
    assert st["C3"].number_format == two and st.cell(row=st.max_row, column=3).number_format == two
    exact = [c.value for c in st["C"][2:] if isinstance(c.value, float)]
    if unit == "acres":
        assert any(round(v, 2) != v for v in exact)      # full precision in the cell, only the display rounds
    assert wb["Dashboard"]["B7"].number_format == two
    if "Field data" in wb.sheetnames:
        fd = wb["Field data"]
        assert {c.number_format for c in fd[8] if isinstance(c.value, float)} <= {two, "0.0%"}
    assert hidden(outs[0])[0]["decimals"] == nd
    if unit == "km2":                                    # --decimals still sets any unit
        _, _, o = run(tmp_path, boundary(tmp_path / "b.gpkg"), ["region", "block"], reports(tmp_path)[0], DATES[0],
                      "d2.xlsx", unit=unit, decimals=2)
        assert openpyxl.load_workbook(o)["Stats"]["C3"].number_format.startswith("#,##0.00;")


def test_decimals_setting_is_kept_for_the_season(tmp_path):
    bp = boundary(tmp_path / "b.gpkg")
    rps = reports(tmp_path)
    _, _, o1 = run(tmp_path, bp, ["region", "block"], rps[0], DATES[0], "a.xlsx", decimals=3)
    _, _, o2 = run(tmp_path, bp, ["region", "block"], rps[1], DATES[1], "b.xlsx", o1)
    for o in (o1, o2):
        assert openpyxl.load_workbook(o)["Stats"]["C3"].number_format.startswith("#,##0.000;")
        assert hidden(o)[0]["decimals"] == 3
    with pytest.raises(hs.UserError, match="decimals"):
        run(tmp_path, bp, ["region", "block"], rps[1], DATES[1], "c.xlsx", o1, decimals=7)


# ---------------------------------------------------------------- 4. harvested / remaining in 'Field data'
def test_field_sheet_has_total_harvested_and_remaining_like_stats(tmp_path):
    outs, _ = season(tmp_path, "h", [None, None, None])
    wb = openpyxl.load_workbook(outs[2], data_only=True)
    fd, st = wb["Field data"], wb["Stats"]
    hr = next(r for r in range(1, 12) if fd.cell(r, 1).value == "field_id")
    head = [c.value for c in fd[hr]]
    stats_head = [c.value for c in st[2]]
    tail = ["Total Harvested Crop (25-01-2026)", "Total Remaining Crop (25-01-2026)",
            "Total Harvested Crop % (25-01-2026)", "Total Remaining Crop % (25-01-2026)"]
    assert head[-7:-3] == tail and stats_head[-4:] == tail
    crop = head.index("Crop Area in Field")
    H, R = head.index(tail[0]), head.index(tail[1])
    raw = openpyxl.load_workbook(outs[2])["Field data"]
    for r in range(hr + 1, fd.max_row):
        t, h, rem = (fd.cell(r, c + 1).value or 0.0 for c in (crop, H, R))
        assert close(t, h + rem, 1e-9)
        assert raw.cell(r, H + 1).value.startswith("=SUM(") and raw.cell(r, R + 1).value.startswith("=")
    # the pivot shows them too; the % columns are no pivot fields (a sum of % is no %)
    pv = wb["Pivot"]
    caps = [c.value for c in pv[hs.PIVOT_TOP]]
    assert "Sum of " + tail[0] in caps and "Sum of " + tail[1] in caps
    assert not any("%" in str(c) for c in caps)


# ---------------------------------------------------------------- % columns shown as %
def test_every_share_is_shown_as_a_percentage(tmp_path):
    outs, _ = season(tmp_path, "p", [None, None])
    wb = openpyxl.load_workbook(outs[1], data_only=True)
    for name, hrow in (("Stats", 2), ("Field data", None), ("Chart data", None)):
        ws = wb[name]
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str) and re.search(r"%( \(|$)", c.value):  # a % header: its column
                    cells = []
                    for x in ws[c.column_letter][c.row:]:                    # the block under the header
                        if x.value is None and ws.cell(x.row, 1).value is None:
                            break
                        if isinstance(x.value, (int, float)):
                            cells.append(x)
                    assert cells, (name, c.value)
                    assert all("%" in x.number_format for x in cells), (name, c.value)
                    assert all(-1e-9 <= x.value <= 1 + 1e-9 for x in cells)    # fractions: 0.25 shows 25.0%
    dash = wb["Dashboard"]
    assert "%" in dash["D8"].number_format and "%" in dash["F8"].number_format
    assert all("%" in c.number_format for c in dash["H"] if isinstance(c.value, (int, float)) and c.row > 20)
