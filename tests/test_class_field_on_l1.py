"""--class-field on L1 (postprocess_remaining.py): L1 is a harvest report by the named field only when that field holds nothing but
classes. A serial number that happens to be 82 is no harvest (synthetic coordinates only).
Run: python -m pytest -q tests/test_class_field_on_l1.py"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_cloud_and_checks import cli  # noqa: E402
from test_fix_tool2_roles import layer  # noqa: E402
from test_fixed_inputs import fixes, result  # noqa: E402
from test_postprocess_remaining import B  # noqa: E402
from test_roles_inputs import warns  # noqa: E402

STRIPS = [B(0, 40 * i, 200, 40 * (i + 1)) for i in range(5)]                  # L1: five fields of 8,000 m2
OTHER = "also holds other values than 81, 82 and 232"


@pytest.fixture
def go(tmp_path):
    """go(values of the field 'code' on L1 or None, **more fields): (exit code, text, the saved polygons). FINAL has its classes in
    'code' too, the previous report has the last field harvested."""
    final = layer(tmp_path / "f.gpkg", STRIPS, code=[81, 81, 81, 82, 82])
    prev = layer(tmp_path / "p.gpkg", STRIPS, predicted=[81, 81, 81, 81, 82])
    runs = []

    def one(code, previous=True, check=False, **more):
        k = len(runs)
        runs.append(k)
        l1 = layer(tmp_path / f"l{k}.gpkg", STRIPS, **({} if code is None else {"code": code}), **(more or {"nr": [1, 2, 3, 4, 5]}))
        out = tmp_path / f"o{k}.gpkg"
        rc, txt = cli([*(["--check", final] if check else ["--final", final, "--out", out]), "--l1", l1, "--utm", "31N", "--workers", "2",
                       "--class-field", "code", *(["--previous", prev] if previous else [])])
        assert "Traceback" not in txt, txt
        return rc, txt, None if check else result(out)
    return one


def is_no_report(got, want, examples):
    """The result of the run without the field, no line that L1 is a report, and one WARNING more."""
    (rc, txt, res), (rc0, txt0, res0) = got, want
    assert rc == rc0 == 0 and res == res0, txt
    assert not [x for x in fixes(txt) if "is a report with" in x], txt
    w = [x for x in warns(txt, "") if "L1 layer" in x]
    assert len(w) == 1 and OTHER in w[0] and "'code' (--class-field)" in w[0] and f"({examples})" in w[0] and "--previous" in w[0], txt
    assert "not certain" not in txt and len(warns(txt, "")) == len(warns(txt0, "")) + 1
    assert txt.splitlines()[-1].startswith("RESULT: OK WITH WARNINGS")


@pytest.mark.parametrize("code, examples", [([80, 81, 82, 83, 84], "80, 83, 84"), ([79, 80, 81, 83, 84], "79, 80, 83"),
                                            ([82, 83, 84, 85, 86], "83, 84, 85"), ([81, 82, 82, 7, 7], "7"),
                                            ([82, 81, None, None, 5], "5"),
                                            (["Harvested", "loam", "Remaining", "", "clay"], "loam, clay")])
def test_a_field_with_other_values_is_no_report(go, code, examples):
    is_no_report(go(code), go(None), examples)


def test_without_a_previous_report(go):
    is_no_report(go([80, 81, 82, 83, 84], previous=False), go(None, previous=False), "80, 83, 84")


@pytest.mark.parametrize("code", [[1, 2, 3, 4, 5], [101, 102, 103, 104, 105], ["A1", "A2", "A3", "A4", "A5"]])
def test_a_field_without_any_class_gives_no_line(go, code):
    (rc, txt, res), (_, txt0, want) = go(code), go(None)
    assert rc == 0 and res == want and OTHER not in txt and not [x for x in fixes(txt) if "is a report with" in x], txt
    assert len(warns(txt, "")) == len(warns(txt0, ""))


@pytest.mark.parametrize("code", [[82, 81, 81, 81, 81], [82, None, 81, None, 81], [82, None, None, None, None],
                                  [82, 232, 81, 81, 81], ["82", "81", "81", "81", "81"],
                                  ["Harvested", "Remaining cane", "", "Remaining", "Cloud"]])
def test_a_field_with_nothing_but_classes_is_a_report(go, code):
    """As the same classes in 'predicted': the 82 stays harvested."""
    rc, txt, res = go(code)
    assert rc == 0 and len([x for x in fixes(txt) if "is a report with 1 harvested polygon (82)" in x]) == 1 and OTHER not in txt, txt
    _, txt1, want = go(None, predicted=code)
    assert res == want and res != go(None)[2] and "is a report with 1 harvested polygon (82)" in txt1, txt1


def test_predicted_of_l1_stays_the_class(go):
    rc, txt, res = go([80, 81, 82, 83, 84], predicted=[82, 81, 81, 81, 81])
    assert rc == 0 and "is a report with 1 harvested polygon (82)" in txt and OTHER not in txt and "is not used" in txt, txt
    assert res == go(None, predicted=[82, 81, 81, 81, 81])[2]


def test_the_check_reads_l1_in_the_same_way(go):
    rc, txt, _ = go([80, 81, 82, 83, 84], check=True)
    rc0, txt0, _ = go(None, check=True)
    assert rc == rc0 and len(warns(txt, OTHER)) == 1 and "is a report with" not in txt and "is a report with" not in txt0, txt
    assert "is a report with 1 harvested polygon (82)" in go([82, 81, 81, 81, 81], check=True)[1]
