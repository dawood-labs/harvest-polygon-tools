"""The workbook shows a class other than 81 / 82 (cloud, no data ...) only for its latest report.

Land under the cloud of an earlier report was not harvested, so it is part of what remained; the hidden sheet keeps every
class of every report. Synthetic data only. `every_date` puts back the table that showed such a class for every report, so
the workbooks of before and of now can be compared cell by cell.
"""
import openpyxl
import pytest
from openpyxl.utils import get_column_letter

import harvest_stats_excel as hs
from formula_eval import cached_values, evaluate_workbook, same
from test_both_languages import hidden_rows
from test_field_sheet import field_layer
from test_harvest_stats_excel import boundary, close, crop_squares, harvest_classes, hidden, report, run

DATES = ["2026-01-05", "2026-01-15", "2026-01-25", "2026-02-04"]
LIMITS = [400, 800, 1200, 1500]
LV = ["region", "block"]
HARVESTED = {"en": "Crop Harvested on", "th": "พื้นที่เก็บเกี่ยวเมื่อ"}


@pytest.fixture
def every_date(monkeypatch):
    """Switch on / off the table of before: a column per class and report date."""
    now = hs.Table3

    class Before(now):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.other = {r["date"]: [c for c in r["codes"] if c not in (hs.REMAIN, hs.HARVEST)] for r in self.reports}
    return lambda on: monkeypatch.setattr(hs, "Table3", Before if on else now)


def layers(d, clouds):
    """One report per entry of clouds (the classes other than 81 / 82 it holds): harvest goes on from the west."""
    crops, out = crop_squares(), []
    for k, codes in enumerate(clouds):
        def rule(x, y, limit=LIMITS[k], codes=codes):
            if 232 in codes and 1500 < y < 1800 and x > 700:
                return 232
            if 282 in codes and 200 < y < 600 and x > 300:
                return 282
            return 82 if x < limit else 81
        out.append(report(d / f"r_{DATES[k]}.gpkg", crops, harvest_classes(crops, rule)))
    return out


def season(d, name, bp, rps, previous=None, first=0, names=None, **kw):
    """The workbooks of the reports from number `first` on; names = {report number: class names}."""
    outs = []
    for k in range(first, len(rps)):
        _, txt, previous = run(d, bp, LV, rps[k], DATES[k], f"{name}{k}.xlsx", previous, class_names=(names or {}).get(k), **kw)
        outs.append(previous)
    return outs


def class_columns(path):
    """{sheet: titles of the columns of classes other than 81 / 82} of the visible tables."""
    wb, out = openpyxl.load_workbook(path), {}
    for ws in wb.worksheets:
        if ws.sheet_state != "visible":
            continue
        for row in ws.iter_rows(max_row=12):
            texts = [c.value for c in row if isinstance(c.value, str)]
            if any(h in t for t in texts for h in HARVESTED.values()) and len(texts) > 3:
                out[ws.title] = [t for t in texts if (" on " in t or " เมื่อ " in t)
                                 and not any(h in t for h in HARVESTED.values())]
    return out


def formulas_right(path):
    """Every formula gives the number that the tool saved with it."""
    cached, n = cached_values(path), 0
    for sheet, cells in evaluate_workbook(path).items():
        for k, v in cells.items():
            n += 1
            assert same(v, cached[sheet][k]), (sheet, k, v, cached[sheet][k])
    assert n > 30


def tables(path):
    """{sheet: [{column title: saved value} of every row]} of the sheets with a table, in order."""
    out = []
    for cells in openpyxl.load_workbook(path, data_only=True).worksheets:
        rows = list(cells.iter_rows(values_only=True))
        hr = next((i for i, r in enumerate(rows[:12]) if sum(any(h in str(t) for h in HARVESTED.values()) for t in r)
                   and len([t for t in r if t]) > 3), None)
        if hr is not None and cells.sheet_state == "visible":
            out.append([dict(zip(rows[hr], r)) for r in rows[hr + 1:]])
    return out


@pytest.mark.parametrize("language, title", [("en", "Cloud on"), ("th", "เมฆ เมื่อ")])
@pytest.mark.parametrize("n", [2, 3, 4])
def test_only_the_latest_report_shows_its_cloud(tmp_path, n, language, title):
    bp, fp = boundary(tmp_path / "b.gpkg"), field_layer(tmp_path / "f.gpkg")
    out = season(tmp_path, "s", bp, layers(tmp_path, [[232]] * n), fields=fp, language=language)[-1]
    want = f"{title} {hs.dmy(DATES[n - 1])}"
    got = class_columns(out)
    assert len(got) == 3                                                       # Stats, Field data, Pivot
    for sheet, cols in got.items():
        assert len(cols) == 1 and want in cols[0], (sheet, cols)
    formulas_right(out)
    meta, values = hidden(out)
    total = tables(out)[0][-1]
    cloud = sum(v[DATES[n - 1]].get("232", 0.0) for v in values.values())
    assert cloud > 0 and close(total[want], cloud)
    assert [c["date"] for c in meta["code_columns"]["columns"]] == [DATES[n - 1]]


def test_no_such_column_when_the_latest_report_has_no_cloud(tmp_path):
    bp, fp = boundary(tmp_path / "b.gpkg"), field_layer(tmp_path / "f.gpkg")
    outs = season(tmp_path, "s", bp, layers(tmp_path, [[232], [232, 282], []]), fields=fp)
    assert class_columns(outs[1])["Stats"] == ["Cloud on 15-01-2026", "282 on 15-01-2026"]
    assert class_columns(outs[2]) == {"Stats": [], "Field data": [], "Pivot": []}
    formulas_right(outs[2])
    total = tables(outs[2])[0][-1]
    crop, harvested, remaining = (total[k] for k in ("Total Crop Area", "Total Harvested Crop (25-01-2026)",
                                                     "Total Remaining Crop (25-01-2026)"))
    assert close(remaining, crop - harvested)
    assert not [t for ws in openpyxl.load_workbook(outs[2]).worksheets if ws.title != hs.DATA_SHEET
                for r in ws.iter_rows(values_only=True) for t in r if isinstance(t, str) and "Cloud" in t]


def test_two_named_classes_and_a_name_that_comes_back(tmp_path):
    bp = boundary(tmp_path / "b.gpkg")
    outs = season(tmp_path, "s", bp, layers(tmp_path, [[232, 282], [], [232, 282]]), names={0: {"282": "Smoke", "232": "Haze"}})
    assert class_columns(outs[1])["Stats"] == []
    assert class_columns(outs[2])["Stats"] == ["Haze on 25-01-2026", "Smoke on 25-01-2026"]    # the names of the first report
    formulas_right(outs[2])


@pytest.mark.parametrize("clouds", [[[232], [232], [232]], [[232, 282], [282], []], [[], [232], [282]]])
def test_only_the_columns_went(tmp_path, every_date, clouds):
    """Before and now: every other column of every table, the charts' numbers and the hidden sheet are equal."""
    bp, fp, rps = boundary(tmp_path / "b.gpkg"), field_layer(tmp_path / "f.gpkg"), layers(tmp_path, clouds)
    (tmp_path / "a").mkdir(), (tmp_path / "b").mkdir()
    every_date(True)
    old = season(tmp_path / "a", "s", bp, rps, fields=fp)[-1]
    every_date(False)
    new = season(tmp_path / "b", "s", bp, rps, fields=fp)[-1]
    n_early = sum(len(c) for c in clouds[:-1])
    assert n_early and len(tables(old)) == len(tables(new)) == 3
    for a, b in zip(tables(old), tables(new)):
        gone = set(a[0]) - set(b[0])
        assert len(gone) == n_early and all("25-01-2026" not in t for t in gone)
        assert [t for t in a[0] if t not in gone] == list(b[0])
        assert [{k: v for k, v in r.items() if k not in gone} for r in a] == b
    ca, cb = cached_values(old), cached_values(new)
    for sheet in ("Dashboard", "Chart data"):
        assert ca[sheet] == cb[sheet]
    (ma, ra), (mb, rb) = hidden_rows(old), hidden_rows(new)
    assert ra == rb and {k for k in {*ma, *mb} if ma.get(k) != mb.get(k)} <= {"code_columns", "written"}


def test_same_workbook_without_cloud_in_an_earlier_report(tmp_path, every_date):
    bp, fp, rps = boundary(tmp_path / "b.gpkg"), field_layer(tmp_path / "f.gpkg"), layers(tmp_path, [[], [], [232, 282]])
    (tmp_path / "a").mkdir(), (tmp_path / "b").mkdir()
    every_date(True)
    old = season(tmp_path / "a", "s", bp, rps, fields=fp)[-1]
    every_date(False)
    new = season(tmp_path / "b", "s", bp, rps, fields=fp)[-1]
    wa, wb = openpyxl.load_workbook(old), openpyxl.load_workbook(new)
    for a, b in zip(wa.worksheets, wb.worksheets):
        rows = [[r for r in ws.iter_rows(values_only=True) if r[:2] != ("meta", "written")] for ws in (a, b)]
        assert a.title == b.title and rows[0] == rows[1]


def test_season_goes_on_the_same_from_an_old_and_a_new_workbook(tmp_path, every_date):
    bp, fp, rps = boundary(tmp_path / "b.gpkg"), field_layer(tmp_path / "f.gpkg"), layers(tmp_path, [[232], [232, 282], [232]])
    for name in "abcd":
        (tmp_path / name).mkdir()
    every_date(True)
    old = season(tmp_path / "a", "s", bp, rps[:2], fields=fp)[-1]              # shows the cloud of both reports
    every_date(False)
    new = season(tmp_path / "b", "s", bp, rps[:2], fields=fp)[-1]
    assert len(class_columns(old)["Stats"]) == 3 and len(class_columns(new)["Stats"]) == 2
    x = season(tmp_path / "c", "s", bp, rps, previous=old, first=2, fields=fp)[-1]
    y = season(tmp_path / "d", "s", bp, rps, previous=new, first=2, fields=fp)[-1]
    assert class_columns(x)["Stats"] == ["Cloud on 25-01-2026"] and tables(x) == tables(y)
    assert hidden_rows(x)[1] == hidden_rows(y)[1] and hs.read_previous_all(x)[3] == hs.read_previous_all(y)[3]
    _, values = hidden(y)                                                      # every class of every report is still kept
    assert all(sum(v[d].get("232", 0.0) for v in values.values()) > 0 for d in DATES[:3])


def test_pivot_and_formulas_follow_the_moved_columns(tmp_path):
    bp = boundary(tmp_path / "b.gpkg")
    out = season(tmp_path, "s", bp, layers(tmp_path, [[232], [232], [232]]))[-1]
    wb = openpyxl.load_workbook(out)
    st, pivot = wb["Stats"], wb["Pivot"]._pivots[0]
    head = [c.value for c in st[2]]
    at = {h: get_column_letter(i) for i, h in enumerate(head, 1)}
    periods = [at[f"Crop Harvested on {hs.dmy(d)}"] for d in DATES[:3]]
    assert st[at["Total Harvested Crop (25-01-2026)"] + "3"].value == "=SUM(" + ",".join(f"{c}3" for c in periods) + ")"
    names = [f.name for f in pivot.cache.cacheFields]
    assert names == head[:-2]
    assert [f.name for f in pivot.dataFields] == [f"Sum of {names[f.fld]}" for f in pivot.dataFields]
    assert len(pivot.dataFields) == len(names) - len(LV)
