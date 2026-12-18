"""--language both: one run writes <name>_en.xlsx and <name>_th.xlsx from the same numbers; either file works as
the previous workbook, and the season goes on in both."""
import os
import re
from pathlib import Path

import openpyxl
import pytest

import harvest_stats_excel as hs
from formula_eval import cached_values, evaluate_workbook, same
from test_boundary_levels import crop_report, level_files
from test_field_sheet import DATES, field_layer, reports
from test_harvest_stats_excel import boundary, cli, hidden, run, typed

LANG_KEYS = {"language", "code_columns"}       # the only hidden-sheet entries that may differ between en and th


def hidden_rows(path):
    """(meta, data rows) of the hidden data sheet as written."""
    wb = openpyxl.load_workbook(path, read_only=True)
    meta, rows = {}, []
    for r in wb[hs.DATA_SHEET].iter_rows(values_only=True):
        if r[0] == "meta":
            meta[r[1]] = r[2]
        else:
            rows.append(tuple(r))
    wb.close()
    return meta, rows


def assert_same_numbers(en, th):
    """Every numeric cell and every formula's saved result of the English and the Thai workbook are equal (sheets
    by position: their names differ), the formulas are the same once the sheet names are swapped, the formulas
    compute what is saved, and the hidden data sheets are equal except the language entries."""
    ce, ct = cached_values(en), cached_values(th)
    assert len(ce) == len(ct)
    names = dict(zip(ce, ct))
    n_num = 0
    for se, st in names.items():
        a, b = ce[se], ct[st]
        assert set(k for k, v in a.items() if v is not None) == set(k for k, v in b.items() if v is not None), se
        for k, v in a.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                n_num += 1
                assert b[k] == v, (se, k, v, b[k])
            elif isinstance(b.get(k), (int, float)) and not isinstance(b.get(k), bool):
                raise AssertionError((se, k, v, b[k]))
    assert n_num > 100
    fe, ft = openpyxl.load_workbook(en), openpyxl.load_workbook(th)
    n_fx = 0
    for we, wt in zip(fe.worksheets, ft.worksheets):
        for row in we.iter_rows():
            for c in row:
                if isinstance(c.value, str) and c.value.startswith("="):
                    n_fx += 1
                    want = c.value
                    for e, t in names.items():
                        want = want.replace(f"'{e}'!", f"'{t}'!").replace(f"{e}!", f"{t}!")
                    assert wt[c.coordinate].value in (want, c.value), (we.title, c.coordinate)
    assert n_fx > 10
    for path, cached in ((en, ce), (th, ct)):                  # the saved results are what the formulas give
        for sheet, cells in evaluate_workbook(path).items():
            for k, v in cells.items():
                assert same(v, cached[sheet][k]), (path.name, sheet, k, v, cached[sheet][k])
    me, re_ = hidden_rows(en)
    mt, rt = hidden_rows(th)
    assert re_ == rt
    assert {k for k in set(me) | set(mt) if me.get(k) != mt.get(k)} <= LANG_KEYS
    assert hidden(en)[1] == hidden(th)[1]
    assert hs.read_previous_all(en)[3] == hs.read_previous_all(th)[3]


def visible_cells(path):
    wb = openpyxl.load_workbook(path)
    return [{c.coordinate: c.value for row in ws.iter_rows() for c in row if c.value is not None}
            for ws in wb.worksheets if ws.title != hs.DATA_SHEET]


# ---------------------------------------------------------------- names and answers
def test_file_names_and_language_words():
    for given, base, en, th in (("r.xlsx", "r", "r_en", "r_th"), ("r_en.xlsx", "r", "r_en", "r_th"),
                                ("r_TH.xlsx", "r", "r_en", "r_th"), ("stats-th.xlsx", "stats", "stats_en", "stats_th"),
                                ("my_report_stats.xlsx", "my_report_stats", "my_report_stats_en", "my_report_stats_th"),
                                ("_en.xlsx", "_en", "_en_en", "_en_th"), ("ten.xlsx", "ten", "ten_en", "ten_th")):
        b, outs = hs.language_paths(Path("/x") / given)
        assert (b.name, outs["en"].name, outs["th"].name) == (base + ".xlsx", en + ".xlsx", th + ".xlsx"), given
    assert [hs.language_choice(x) for x in ("1", "2", "3", "Both", "en+th", "thai", "fr")] == \
           ["en", "th", "both", "both", "both", "th", None]
    assert hs.language_code("both") is None                    # a workbook itself is always en or th
    assert hs.default_choice("both", {"language": "th"}) == "both"
    assert hs.default_choice(None, {"language": "th", "languages": ["en", "th"]}) == "both"
    assert hs.default_choice("en", {"language": "th"}) == "th"
    assert hs.default_choice("th", None) == "th" and hs.default_choice(None, None) == "en"


def test_language_question_has_three_answers(monkeypatch, capsys):
    for answer, want in (("3", "both"), ("both", "both"), ("1", "en"), ("", "both")):
        typed(monkeypatch, [answer])
        assert hs.ask_language("8)", "both") == want
    assert "3) Both (two workbooks, English and Thai)" in capsys.readouterr().out


# ---------------------------------------------------------------- one run, two workbooks
@pytest.mark.parametrize("parallel", [True, False])
def test_both_gives_the_two_single_language_workbooks(tmp_path, monkeypatch, parallel):
    monkeypatch.setattr(hs, "PARALLEL_PAIR", parallel)
    bp = boundary(tmp_path / "b.gpkg")
    fp = field_layer(tmp_path / "fields.gpkg")
    rp = reports(tmp_path)[0]
    res, txt, out = run(tmp_path, bp, ["region", "block"], rp, DATES[0], "season.xlsx", fields=fp, language="both")
    en, th = tmp_path / "season_en.xlsx", tmp_path / "season_th.xlsx"
    assert not out.exists() and en.is_file() and th.is_file()
    assert res["files"] == {"en": str(en), "th": str(th)} and res["written"] == str(en)
    assert_same_numbers(en, th)
    assert openpyxl.load_workbook(th).sheetnames[0] == hs.TEXTS["sheet_dashboard"][1]
    # the same as a run in one language: every visible cell, and the hidden sheet but for 'languages' / 'written'
    for lang, path in (("en", en), ("th", th)):
        _, _, single = run(tmp_path, bp, ["region", "block"], rp, DATES[0], f"one_{lang}x.xlsx", fields=fp,
                           language=lang)
        assert visible_cells(single) == visible_cells(path)
        ms, rs = hidden_rows(single)
        mb, rb = hidden_rows(path)
        assert rs == rb and {k for k in set(ms) | set(mb) if ms.get(k) != mb.get(k)} <= {"languages", "written"}
        assert hidden(path)[0]["languages"] == ["en", "th"] and "languages" not in hidden(single)[0]
    # the RESULT block lists both files, once; the run's warnings are printed once
    files = " ".join(txt.split("Files")[-1].split())
    assert f"{en.name} (English)" in files and f"{th.name} (Thai)" in files
    assert txt.count("WARNING:") == len(res["warnings"])
    assert "writing the two workbooks (English and Thai)" in txt
    assert not list(tmp_path.glob(".*.tmp*"))                  # no temporary file left


def test_next_report_from_either_file_goes_on_in_both(tmp_path):
    bp = boundary(tmp_path / "b.gpkg")
    fp = field_layer(tmp_path / "fields.gpkg")
    rps = reports(tmp_path)
    _, _, _ = run(tmp_path, bp, ["region", "block"], rps[0], DATES[0], "s1.xlsx", fields=fp, language="both")
    # the Thai file as the previous workbook, no language given: both again (the pair is kept in the hidden sheet)
    res, txt, _ = run(tmp_path, bp, ["region", "block"], rps[1], DATES[1], "s2_th.xlsx", tmp_path / "s1_th.xlsx")
    a2, b2 = tmp_path / "s2_en.xlsx", tmp_path / "s2_th.xlsx"
    assert a2.is_file() and b2.is_file() and "this workbook is written" not in txt
    assert_same_numbers(a2, b2)
    # the English file as the previous workbook gives the same numbers
    run(tmp_path, bp, ["region", "block"], rps[1], DATES[1], "t2.xlsx", tmp_path / "s1_en.xlsx", language="both")
    assert hidden(tmp_path / "t2_th.xlsx")[1] == hidden(b2)[1]
    # a one-language season gives the same numbers as the pair, report after report
    run(tmp_path, bp, ["region", "block"], rps[0], DATES[0], "e1.xlsx", fields=fp, language="en")
    run(tmp_path, bp, ["region", "block"], rps[1], DATES[1], "e2.xlsx", tmp_path / "e1.xlsx")
    assert hidden(tmp_path / "e2.xlsx")[1] == hidden(b2)[1]
    assert hs.read_previous_all(tmp_path / "e2.xlsx")[3] == hs.read_previous_all(b2)[3]
    # one language chosen for a later report: one file, and the season stays in that language
    _, _, o3 = run(tmp_path, bp, ["region", "block"], rps[2], DATES[2], "s3.xlsx", b2, language="th")
    assert o3.is_file() and not (tmp_path / "s3_en.xlsx").exists()
    assert hidden(o3)[0]["language"] == "th" and "languages" not in hidden(o3)[0]
    # the new pair may replace the previous pair (previous = one of its own files)
    res, txt, _ = run(tmp_path, bp, ["region", "block"], rps[2], DATES[2], "s2.xlsx", b2, language="both")
    assert "replaces the previous one (s2_th.xlsx)" in " ".join(txt.split())
    assert [r["date"] for r in hidden(a2)[0]["reports"]] == DATES


def test_several_boundary_files_write_one_joined_layer(tmp_path):
    rp = crop_report(tmp_path)
    files = level_files(tmp_path / "levels")
    res, txt, _ = run(tmp_path, list(files), [], rp, "2026-01-10", "lv_th.xlsx", language="both")
    joined = tmp_path / "lv_boundary_levels.gpkg"
    assert res["joined"] == str(joined) and joined.is_file()
    assert sorted(p.name for p in tmp_path.glob("*.gpkg") if "boundary_levels" in p.name) == [joined.name]
    for p in (tmp_path / "lv_en.xlsx", tmp_path / "lv_th.xlsx"):
        assert hidden(p)[0]["boundary"]["name"] == joined.name
    assert_same_numbers(tmp_path / "lv_en.xlsx", tmp_path / "lv_th.xlsx")
    # next report, no language given: both (from the previous pair), so the names are of the pair from the start
    rp2 = crop_report(tmp_path, "r_2026-01-20.gpkg", limit=1200)
    res, _, _ = run(tmp_path, list(files), [], rp2, "2026-01-20", "lv2_th.xlsx", tmp_path / "lv_th.xlsx")
    assert res["joined"] == str(tmp_path / "lv2_boundary_levels.gpkg")
    assert not (tmp_path / "lv2_th_boundary_levels.gpkg").exists()
    assert_same_numbers(tmp_path / "lv2_en.xlsx", tmp_path / "lv2_th.xlsx")


def test_flag_and_question_mode(tmp_path, monkeypatch, capsys):
    bp = boundary(tmp_path / "b.gpkg")
    rps = reports(tmp_path)
    code, txt = cli(["--boundary", str(bp), "--levels", "region,block", "--report", str(rps[0]), "--utm",
                     "EPSG:32631", "--out", str(tmp_path / "q.xlsx"), "--language", "both"])
    assert code == 0, txt
    assert (tmp_path / "q_en.xlsx").is_file() and (tmp_path / "q_th.xlsx").is_file()
    last = hs.load_last_run()
    assert last["language"] == "both" and last["out"] == str(tmp_path / "q_en.xlsx")
    assert last["outs"]["th"] == str(tmp_path / "q_th.xlsx")
    # next report in question mode: the language question offers 'both' (3) and Enter keeps it
    capsys.readouterr()
    left = typed(monkeypatch, ["", str(rps[1]), "", str(tmp_path), "q2", "", "", "", ""])  # language, Start, kind, close
    hs.main(["--ask"])
    text = capsys.readouterr().out
    assert list(left) == [], text
    assert "language    : English and Thai (two workbooks)" in text
    assert re.search(r"Language of the workbook: .*3\) Both.*\n.*\[3\]", text)
    assert (tmp_path / "q2_en.xlsx").is_file() and (tmp_path / "q2_th.xlsx").is_file()
    assert_same_numbers(tmp_path / "q2_en.xlsx", tmp_path / "q2_th.xlsx")


# ---------------------------------------------------------------- failures leave the old pair as it was
def _fail_in(lang, exc):
    real = hs.build_workbook

    def fake(tab, levels, unit, area_crs, meta, *a, **k):
        if meta.get("language") == lang:
            raise exc
        return real(tab, levels, unit, area_crs, meta, *a, **k)
    return fake


def _pair(tmp_path):
    bp = boundary(tmp_path / "b.gpkg")
    rps = reports(tmp_path)
    run(tmp_path, bp, ["region", "block"], rps[0], DATES[0], "p.xlsx", language="both")
    old = {p.name: p.read_bytes() for p in (tmp_path / "p_en.xlsx", tmp_path / "p_th.xlsx")}
    return bp, rps, old


def _no_temp(d):
    return [p.name for p in Path(d).iterdir() if ".tmp" in p.name]


@pytest.mark.parametrize("parallel", [True, False])
@pytest.mark.parametrize("bad", ["en", "th"])
def test_a_failed_write_leaves_the_old_pair(tmp_path, monkeypatch, parallel, bad):
    monkeypatch.setattr(hs, "PARALLEL_PAIR", parallel)
    bp, rps, old = _pair(tmp_path)
    monkeypatch.setattr(hs, "build_workbook", _fail_in(bad, hs.UserError("cannot build")))
    with pytest.raises(hs.UserError, match="cannot build"):
        run(tmp_path, bp, ["region", "block"], rps[0], DATES[0], "p.xlsx", language="both")
    assert {n: (tmp_path / n).read_bytes() for n in old} == old and not _no_temp(tmp_path)


def test_an_error_inside_a_process_is_raised_once_without_a_second_try(tmp_path, monkeypatch):
    bp, rps, old = _pair(tmp_path)
    in_parent = []
    real = hs._temp_one

    def counted(job, lang, tmp):
        in_parent.append(lang)                  # a forked process appends to its own copy only
        return real(job, lang, tmp)
    monkeypatch.setattr(hs, "_temp_one", counted)
    monkeypatch.setattr(hs, "build_workbook", _fail_in("th", PermissionError(13, "no permission")))
    with pytest.raises(PermissionError):
        run(tmp_path, bp, ["region", "block"], rps[0], DATES[0], "p.xlsx", language="both")
    assert in_parent == []                      # not written again one after the other
    assert {n: (tmp_path / n).read_bytes() for n in old} == old and not _no_temp(tmp_path)


def test_a_killed_process_falls_back_and_leaves_no_temporary_file(tmp_path, monkeypatch):
    bp, rps, _ = _pair(tmp_path)
    parent = os.getpid()
    real = hs.save_temp
    seen = []

    def dying(wb, tmp):
        if os.getpid() != parent and "_th" in Path(tmp).name:
            Path(tmp).write_bytes(b"half a file")
            os._exit(9)                         # killed half way (out of memory ...)
        if os.getpid() == parent:               # the fallback: the half file of the killed process is gone
            seen.append([p.name for p in tmp_path.iterdir() if ".tmp" in p.name])
        return real(wb, tmp)
    monkeypatch.setattr(hs, "save_temp", dying)
    res, _, _ = run(tmp_path, bp, ["region", "block"], rps[1], DATES[1], "k.xlsx", tmp_path / "p_en.xlsx",
                    language="both")
    assert seen and seen[0] == []
    assert res["files"] == {"en": str(tmp_path / "k_en.xlsx"), "th": str(tmp_path / "k_th.xlsx")}
    assert_same_numbers(tmp_path / "k_en.xlsx", tmp_path / "k_th.xlsx")
    assert not _no_temp(tmp_path)


def test_question_mode_asks_once_per_file_of_the_previous_pair(tmp_path, monkeypatch, capsys):
    bp = boundary(tmp_path / "b.gpkg")
    rps = reports(tmp_path)
    code, txt = cli(["--boundary", str(bp), "--levels", "region,block", "--report", str(rps[0]), "--utm",
                     "EPSG:32631", "--out", str(tmp_path / "q.xlsx"), "--language", "both"])
    assert code == 0, txt
    capsys.readouterr()
    # the new name is q_th: the other file of the previous report (q_en); then 'both' asks about q_en only
    left = typed(monkeypatch, ["", str(rps[1]), "", str(tmp_path), "q_th", "y", "", "y", "", "", ""])
    hs.main(["--ask"])
    text = capsys.readouterr().out
    assert list(left) == [], text
    assert text.count("q_th.xlsx is the other file of the previous report (q_en.xlsx)") == 1
    assert text.count("q_en.xlsx is the workbook of the previous report") == 1
    assert "made by an earlier run" not in text
    assert [r["date"] for r in hidden(tmp_path / "q_th.xlsx")[0]["reports"]] == DATES[:2]
    assert_same_numbers(tmp_path / "q_en.xlsx", tmp_path / "q_th.xlsx")
