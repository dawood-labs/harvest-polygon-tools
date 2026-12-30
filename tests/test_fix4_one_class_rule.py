"""One rule for the class field in all tools: the same layers go through the reading of a previous report (Tool 2), of a finished layer
(--check) and of a report (Tool 3). The same field, the same kind of line (synthetic data only).
Run: python -m pytest -q tests/test_fix4_one_class_rule.py"""
import io
import re
import sys
from pathlib import Path

import numpy as np
import pyproj
import pytest
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import harvest_stats_excel as hs  # noqa: E402
import postprocess_remaining as ppr  # noqa: E402
import preprocess_classified as pc  # noqa: E402
from test_cloud_and_checks import case, cli, warnings_of  # noqa: E402
from test_fix_tool2_roles import layer  # noqa: E402
from test_fixed_inputs import fixes, save  # noqa: E402
from test_postprocess_remaining import B, quiet, write  # noqa: E402

G = [B(0, 0, 200, 60), B(0, 60, 200, 100), B(0, 100, 200, 200)]
CODES, OTHER, WORDS = [81, 82, 232], [82, 81, 81], ["Remaining cane", "Harvested", "Cloud"]
NONE = [None] * 3
EMPTY = [NONE, ["", "", ""], [0, 0, 0]]
# fields -> (the field that is the class or None, the kind of line)
LAYERS = [({n: CODES}, n, "FIXED") for n in pc.CLASS_FIELDS] \
    + [({n.upper(): WORDS}, n.upper(), "FIXED") for n in pc.CLASS_FIELDS] \
    + [({n: CODES}, None, "STOP") for n in ("block", "zone", "code", "status", "category", "id", "old_class", "soil_class",
                                            "prev_predicted", "class_2024", "remarks")] \
    + [({n: WORDS}, None, "STOP") for n in ("status", "last_season")] \
    + [({n: v}, n, "") for n in ("predicted", "PREDICTED", "Predicted") for v in (CODES, WORDS, ["81", "82.0", " 232 "], [82, None, None])] \
    + [(dict(predicted=CODES, Class=OTHER), "predicted", ""), (dict(Class=OTHER, predicted=[None, 82, None]), "predicted", ""),
       (dict(predicted=NONE, Class=CODES), "Class", "WARNING"), (dict(predicted=[0, 0, 0], dn=CODES), "dn", "WARNING"),
       (dict(predicted=["", "", ""], label=WORDS), "label", "WARNING"), (dict(predicted=NONE, Class=CODES, dn=CODES), "predicted", ""),
       (dict(predicted=NONE, zone=CODES), "predicted", "WARNING"), (dict(predicted=NONE, Class=[1, 82, 81]), "predicted", "WARNING"),
       (dict(predicted=NONE, zone=[1, 82, 81]), "predicted", ""), (dict(predicted=[0, 0, 0], zone=CODES), "predicted", ""),
       (dict(predicted=NONE, state=["Standing", "Not harvested", "Harvested"]), "predicted", "WARNING"),
       (dict(predicted=CODES, zone=OTHER, state=WORDS, dn=OTHER), "predicted", ""),
       (dict(predicted=[81, 81, 81], Class=CODES), "predicted", ""), (dict(predicted=NONE, Class=CODES, dn=OTHER), "predicted", ""),
       (dict(predicted=NONE), "predicted", ""), (dict(Class=CODES, gridcode=CODES), "Class", "FIXED"),
       (dict(Class=CODES, class_name=WORDS), "Class", "FIXED"), (dict(Class=[None, 82, 232], dn=CODES), "Class", "FIXED"),
       (dict(Class=CODES, gridcode=OTHER), None, "STOP"), (dict(Class=CODES, gridcode=[1, 2, 3]), "Class", "FIXED"),
       (dict(Class=[7, 82, 81]), None, "STOP"), (dict(Class=NONE), None, "STOP"), (dict(Class=["loam", "clay", "sand"]), None, "STOP"),
       (dict(Class=["8.1e1", "82", "82."]), "Class", "FIXED")]


def told(read, path):
    """(the field, the kind of line) of one tool."""
    pc.take_fixed()
    try:
        got, txt = quiet(read, path)
    except pc.UserError as e:
        assert "--class-field" in str(e)
        return None, "STOP"
    kinds = [x.split(":")[0] for x in txt.splitlines() if x.startswith(("FIXED:", "WARNING:")) and "its classes as" not in x]     # (words, texts)
    assert len(kinds) < 2, txt
    return got, "".join(kinds)


def previous_report(path):
    ppr.read_previous(path, pyproj.CRS(32631))
    return ppr.class_column(path)[0]


def finished_layer(path):
    found = ppr.class_column(path)
    if found[0] is None:
        raise pc.no_class_field("the layer", path)
    ppr.say_class_field("the layer", found)
    if found[3] == "own":
        pc.say_unused_classes("the layer", path, found[0])
    return found[0]


def test_all_tools_take_the_same_field(tmp_path):
    assert len(LAYERS) > 40 and ppr.CLASS_FIELDS is pc.CLASS_FIELDS is hs.CLASS_FIELDS
    for k, (fields, name, kind) in enumerate(LAYERS):
        p = layer(tmp_path / f"r{k}.{'shp' if k % 2 else 'gpkg'}", G, **fields)
        name = name and name[:10] if k % 2 else name                         # (names in a shapefile)
        got = {f.__name__: told(f, p) for f in (previous_report, finished_layer, hs.resolve_class_field)}
        if len(pc.class_columns(p)) > 1 and "predicted" in fields and fields["predicted"] in EMPTY:       # nothing says which one is right:
            assert got.pop("resolve_class_field") == ("predicted", "WARNING"), got                       # Tool 3 goes on, all of it remaining cane
            name, kind = None, "STOP"
        assert set(got.values()) == {(name, kind)}, (fields, got)
        if name:                                                             # and the same class in every row
            vals = np.asarray(pc.vector_read(p, read_geometry=False, columns=[name])[3][0], dtype=object)
            two = [str(81 if c is None else c) for c in ppr.class_column(p)[1]]
            assert hs.class_codes(vals) == two, fields


def test_the_rule_stands_in_one_file():
    """Tool 2, --check and Tool 3 have no rule of their own for the class field or for letters."""
    for m in (ppr, hs):
        src = Path(m.__file__).read_text(encoding="utf-8")
        assert not re.search(r"def (class_hints|class_columns|no_class_field|own_field|code_page|dbf_texts|thai_text)\b", src)
        assert not re.search(r"gridcode\"|[\"'](cp874|cp1252|latin-?1|tis-620)[\"']\)\.?en|\.encode\([\"'](cp|latin)", src, re.I)
    assert ppr.drawn_edges is pc.drawn_edges and hs.thai_text is pc.thai_text


def test_the_order_of_the_fields_does_not_matter(tmp_path):
    """The codes of one field are never taken for those of another one, whatever the names are and in whatever order they stand."""
    for k, other in enumerate(("block", "zone", "status")):
        c = layer(tmp_path / f"c{k}.gpkg", G, predicted=[1, 1, 1], **{other: [81, 82, 81]})
        d = layer(tmp_path / f"d{k}.gpkg", G, **{other: [81, 82, 81]}, predicted=[1, 1, 1])
        for p in (c, d):                                    # a cloud file: `predicted` holds no class of a report
            assert quiet(ppr.look_at_cloud, p)[1] == ""
        for a, b in ((other, "aa"), ("aa", other), (other, "zz"), ("zz", other)):
            v = {other: ["Remaining", "Harvested", "Harvested"], "aa": ["x", "y", "z"], "zz": ["x", "y", "z"]}
            p = layer(tmp_path / f"{k}{a}{b}.gpkg", G, **{a: v[a], b: v[b]})
            assert list(pc.class_hints(p)) == [other]


def test_words_that_are_used_are_always_said(tmp_path):
    """A checked layer whose words all say remaining cane: nothing changes, but the words were read as codes."""
    l1, _, r1 = case(tmp_path)
    f = layer(tmp_path / "f.gpkg", G[:2], predicted=["Remaining", "remaining cane"])
    code, txt = cli(["--final", f, "--l1", l1, "--previous", r1, "--utm", "31N", "--workers", "2", "--out", tmp_path / "o.gpkg"])
    assert code == 0 and [x for x in fixes(txt) if "as words" in x and "Remaining = 81" in x], txt


def test_a_lost_polygon_of_a_report_is_named_by_its_row(tmp_path):
    ring = shapely.get_coordinates(G[1])
    ring[1, 1] = np.nan
    lost = shapely.Polygon(ring)
    p = save(tmp_path / "r.gpkg", [G[0], G[2], lost], fields={"predicted": np.array([81, 81, 82])}, driver="GPKG")
    for part in (None, pc.vector_bounds(p)[0][1:]):
        rep, notes = {}, []
        hs.read_polygons(p, ["predicted"], pyproj.CRS(32631), "report", part=part, counts=rep)
        w = warnings_of(quiet(hs.say_shapes, "report", rep, notes)[1])
        assert len(w) == 1 and "row 3, near" in w[0] and "its land is not in the result" in w[0]
    p = save(tmp_path / "prev.gpkg", [G[0], lost, G[2]], fields={"predicted": np.array([81, 82, 82])}, driver="GPKG")                # only its 82 is read by Tool 2
    rep = ppr.read_previous(p, pyproj.CRS(32631))[1]["repairs"]
    w = warnings_of(quiet(pc.say_repairs, "previous report", rep)[1])
    assert len(w) == 1 and "row 2, near" in w[0] and "its land is not kept as harvested" in w[0]


@pytest.mark.parametrize("answers, want", [(["", "", "y"], "last"), (["", "n"], None), (["nothing.shp", "PATH"], "other"), (["", "none"], None)])
def test_the_last_output_needs_a_typed_answer(tmp_path, monkeypatch, answers, want):
    """Question 7: nothing proves that the output of the last run is the report before: Enter alone never takes or refuses it."""
    last, other = write(tmp_path / "last.gpkg", G), write(tmp_path / "other.gpkg", G)
    monkeypatch.setattr(sys, "stdin", io.StringIO("".join(f"{other if a == 'PATH' else a}\n" for a in answers)))
    (got, _), txt = quiet(ppr.ask_previous, None, tmp_path / "o.gpkg", None, last)
    assert got == {"last": last, "other": other, None: None}[want]
    assert txt.count("Please type an answer") == answers.count("") and f"Your last run wrote {last}" in txt and re.search(r"\(y, n or a path\): ", txt)


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", __file__]))
