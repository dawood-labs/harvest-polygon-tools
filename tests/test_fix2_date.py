"""Tool 3: the date of the report. Taken from the name when it is written there (and said), asked for in plain words when it
is not. Synthetic data only."""
import pytest

from test_fix_tool3_history import add_layer
from test_harvest_stats_excel import boundary, cli, crop_squares, harvest_classes, hidden, report, step_rule
from test_stats_report_date import lines


@pytest.fixture
def land(tmp_path):
    crops = crop_squares()
    return boundary(tmp_path / "b.gpkg"), crops, harvest_classes(crops, step_rule(700))


def go(bp, r, *more):
    return cli(["--boundary", str(bp), "--levels", "region,block", "--report", str(r), "--utm", "31N", *map(str, more)])


@pytest.mark.parametrize("name", ["report_2026-01-15", "report_15-01-2026", "report20260115", "report_15.01.2026"])
def test_a_date_in_the_file_name_is_taken_and_said(tmp_path, land, name):
    bp, crops, cls = land
    code, txt = go(bp, report(tmp_path / f"{name}.gpkg", crops, cls))
    assert code == 0 and "NOTE: the report date 15 January 2026 is taken from the file name." in txt, txt
    assert txt.splitlines()[-1] == "RESULT: OK" and hidden(tmp_path / f"{name}_stats.xlsx")[0]["reports"][0]["date"] == "2026-01-15"


def test_without_a_date_the_message_names_the_option(tmp_path, land):
    bp, crops, cls = land
    r = report(tmp_path / "report1.gpkg", crops, cls)
    code, txt = go(bp, r)
    assert code == 2 and "--date is needed: the report file name holds no date (report1.gpkg;" in txt, txt
    assert "Add the date of the report, e.g. --date 2026-01-15" in txt and "RESULT: NOT OK" in txt and "Traceback" not in txt
    assert not (tmp_path / "report1_stats.xlsx").exists()
    code, txt = go(bp, r, "--date", "2026-01-15")                              # as in the message: it runs, and nothing is said
    assert code == 0 and "is taken from the" not in txt and txt.splitlines()[-1] == "RESULT: OK"


def test_the_date_is_not_guessed_from_the_previous_workbook(tmp_path, land):
    bp, crops, cls = land
    assert go(bp, report(tmp_path / "r_2026-01-05.gpkg", crops, cls))[0] == 0
    r = report(tmp_path / "report2.gpkg", crops, harvest_classes(crops, step_rule(900)))
    code, txt = go(bp, r, "--previous", tmp_path / "r_2026-01-05_stats.xlsx")
    assert code == 2 and "--date is needed" in txt


def test_two_dates_in_the_name(tmp_path, land):
    bp, crops, cls = land
    code, txt = go(bp, report(tmp_path / "from_2026-01-05_to_2026-01-15.gpkg", crops, cls))
    assert code == 2 and "the report file name holds 2 dates (2026-01-05, 2026-01-15). Add the right one, e.g. --date 2026-01-15" in txt


def test_the_name_of_the_chosen_layer(tmp_path, land):
    bp, crops, cls = land
    for g, code_, said in ((tmp_path / "season.gpkg", 0, "15 January 2026 is taken from the layer name"),
                           (tmp_path / "season_2026-01-15.gpkg", 0, "15 January 2026 is taken from the file name"),
                           (tmp_path / "season_2026-01-05.gpkg", 2, "file name and layer name holds 2 dates")):
        for n in ("rep_2026-01-05", "rep_2026-01-15"):
            add_layer(g, n, step_rule(700))
        code, txt = go(bp, g, "--report-layer", "rep_2026-01-15", "--out", tmp_path / "o.xlsx")
        assert code == code_ and said in txt, txt
    # one layer: its name stays when the file is copied and renamed, so only the file name counts
    one = tmp_path / "one.gpkg"
    add_layer(one, "rep_2026-01-05", step_rule(700))
    code, txt = go(bp, one, "--out", tmp_path / "o.xlsx")
    assert code == 2 and "holds no date" in txt
    code, txt = go(bp, one.rename(tmp_path / "rep_2026-01-15.gpkg"), "--out", tmp_path / "o.xlsx")
    assert code == 0 and "15 January 2026 is taken from the file name" in txt and not lines(txt, "WARNING")
