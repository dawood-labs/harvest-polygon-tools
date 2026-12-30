"""postprocess_remaining.py: all earlier reports of one long season can be given, and a date that can be read in two ways never
stops a run by itself (synthetic data only).
Run: python -m pytest -q tests/test_wave5_pp_season.py"""
import datetime
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import postprocess_remaining as ppr  # noqa: E402
from test_cloud_and_checks import case, cli, run  # noqa: E402
from test_fixed_inputs import result  # noqa: E402
from test_roles_inputs import stops, warns  # noqa: E402


@pytest.fixture
def d(tmp_path):
    return tmp_path


def reports(r1, *names):
    return [shutil.copy(r1, r1.parent / n) for n in names]


def test_a_chain_of_reports_is_one_season(d):
    l1, f2, r1 = case(d)
    last = datetime.date(2026, 1, 9)
    chain = reports(r1, *(f"r_{last - datetime.timedelta(30 * k)}.gpkg" for k in range(1, 11)))
    f = shutil.copy(f2, d / f"f_{last}.gpkg")
    want, txt0 = run(f, l1, d / "want.gpkg", prev=chain[0])
    res, txt = run(f, l1, d / "o.gpkg", prev=chain)
    assert "season" not in txt and result(res["written"]) == result(want["written"])
    lay = shutil.copy(res["written"], d / f"lay_{last}.gpkg")
    args = ["--check", lay, "--l1", l1, "--utm", "31N", "--workers", "2", "--previous"]
    assert cli([*args, *chain])[0] == 0
    stops("is 300 days older than this one", f, l1, d / "x.gpkg", prev=chain[-1])                       # alone it proves another season
    assert cli([*args, chain[-1]])[0] == 2


def test_a_long_step_inside_the_chain_stops(d):
    l1, f2, r1 = case(d)
    f = shutil.copy(f2, d / "f_2026-01-15.gpkg")
    a, b, c = reports(r1, "r_2025-05-09.gpkg", "r_2025-05-10.gpkg", "r_2026-01-05.gpkg")                # 241 and 240 days before the last one
    stops("r_2025-05-09.gpkg .* is 241 days older than the report after it .*another season", f, l1, d / "x.gpkg", prev=[a, c])
    assert "season" not in run(f, l1, d / "o.gpkg", prev=[b, c])[1]
    assert "season" not in run(f, l1, d / "p.gpkg", prev=[a, b, c])[1]


@pytest.mark.parametrize("this, before", [("01-10-2026", "12-12-2025"), ("01-10-2026", "12-20-2025"), ("01102026", "2025-12-20"),
                                          ("2026-01-10", "12-02-2025")])
def test_a_date_with_two_readings_is_a_warning(d, this, before):
    l1, f2, r1 = case(d)
    f, p = shutil.copy(f2, d / f"f_{this}.gpkg"), reports(r1, f"r_{before}.gpkg")[0]
    want = run(f2, l1, d / "want.gpkg", prev=r1)[0]
    res, txt = run(f, l1, d / "o.gpkg", prev=p)
    w = warns(txt, "another season")
    both = "of 12 Feb 2025 or of 02 Dec 2025" if this == "2026-01-10" else "this report can be of 01 Oct 2026 or of 10 Jan 2026"
    assert len(w) == 1 and both in w[0] and result(res["written"]) == result(want["written"]), txt
    lay = shutil.copy(res["written"], d / f"lay_{this}.gpkg")
    code, txt = cli(["--check", lay, "--l1", l1, "--utm", "31N", "--workers", "2", "--previous", p])
    assert code == 0 and len(warns(txt, both)) == 1, txt


@pytest.mark.parametrize("this, before, days", [("20-01-2026", "20-01-2025", 365), ("01-10-2026", "05-03-2025", 575), ("2026-01-15", "01-15-2025", 365)])
def test_another_season_in_every_reading_stops(d, this, before, days):
    l1, f2, r1 = case(d)
    stops(f"is {days} days older than this one .*another season", shutil.copy(f2, d / f"f_{this}.gpkg"), l1, d / "x.gpkg",
          prev=reports(r1, f"r_{before}.gpkg"))


@pytest.mark.parametrize("this, before", [("10-01-2026", "05-01-2026"), ("10-01-2026", "12-12-2025"), ("05-02-2026", "20-01-2026"),
                                          ("2026-01-10", "2025-12-12"), ("10-jan-2026", "12-dec-2025")])
def test_good_dates_give_no_line(d, this, before):
    l1, f2, r1 = case(d)
    txt = run(shutil.copy(f2, d / f"f_{this}.gpkg"), l1, d / "o.gpkg", prev=reports(r1, f"r_{before}.gpkg"))[1]
    assert "season" not in txt and "can be of" not in txt, txt


def test_a_report_without_a_date_can_stand_between(d):
    l1, f2, r1 = case(d)
    f, (old, older, none) = shutil.copy(f2, d / "f_2026-01-15.gpkg"), reports(r1, "r_2025-03-15.gpkg", "r_2024-03-15.gpkg", "last.gpkg")
    w = warns(run(f, l1, d / "o.gpkg", prev=[old, none])[1], "another season")
    assert len(w) == 1 and "1 report without a date in the name" in w[0]
    stops("another season", f, l1, d / "x.gpkg", prev=[older, none])                                    # (one report is not enough for two years)


def test_the_readings_of_a_date():
    day = datetime.date
    for name, want in (("r_01-10-2026.shp", [day(2026, 10, 1), day(2026, 1, 10)]), ("r_12-20-2025.shp", [day(2025, 12, 20)]),
                       ("r_20-12-2025.shp", [day(2025, 12, 20)]), ("r_05-05-2025.shp", [day(2025, 5, 5)]), ("r_2025-05-06.shp", [day(2025, 5, 6)]),
                       ("r_01102569.shp", [day(2026, 10, 1), day(2026, 1, 10)]), ("report.shp", []), ("r_31-31-2025.shp", [])):
        assert ppr.name_days(name) == want, name
    assert ppr.name_date("r_12-20-2025.shp") is None and ppr.name_date("r_01-10-2026.shp") == day(2026, 10, 1)       # everywhere else as before


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
