"""What the three tools share: the same words for the same trouble, one record writer for runs at the same moment, names of
nearly full length, and outlines that --check cannot read. Synthetic data only."""
import errno
import json
import os
import struct
import threading

import numpy as np
import pyogrio.raw
import pytest
import shapely

import harvest_stats_excel as hs
import postprocess_remaining as ppr
import preprocess_classified as pc
from test_cloud_and_checks import cli as cli2
from test_fix_shared_files import open_ring
from test_fix_tool3_inputs import flags, good  # noqa: F401
from test_fixed_inputs import fixes
from test_harvest_stats_excel import cli as cli3
from test_postprocess_remaining import ACRE, B, write
from test_roles_inputs import warns
from test_units_geometry_formats import exits

CRS = "EPSG:32631"


@pytest.mark.parametrize("error,text", [
    (MemoryError(), "there is not enough memory for this run"), (OSError(errno.ENOSPC, "x", "/a/b.gpkg"), "the disk is full"),
    (OSError(errno.EIO, "Input/output error", "/a/b.gpkg"), "a file could not be read or written (b.gpkg): Input/output error"),
    (KeyError("k"), "the run stopped on an unexpected error (KeyError: 'k')"), (pc.UserError("as it is"), "as it is"),
    (KeyboardInterrupt(), None)])
def test_all_tools_say_the_same(tmp_path, monkeypatch, capsys, error, text):
    """Before the run and in it, and in the check of a finished layer: one ERROR line, one verdict, one exit code."""
    monkeypatch.setattr(pc.tempfile, "tempdir", str(tmp_path))

    def fail(*a, **k):
        raise error
    said = set()
    for m, names, args in ((pc, ("_validate_cli", "run"), ["--raster", "a.tif", "--l1", "b.shp", "--out", "c.shp"]),
                           (ppr, ("_validate_cli", "run"), ["--final", "a.shp", "--l1", "b.shp", "--out", "c.shp"]),
                           (ppr, ("check_layer",), ["--check", "a.shp", "--l1", "b.shp"]),
                           (hs, ("as_paths",), ["--boundary", "a.shp", "--report", "b.shp"])):
        for name in names:
            with monkeypatch.context() as mp:
                if name == "run":
                    mp.setattr(m, "_validate_cli", lambda *a: None)
                mp.setattr(m, name, fail)
                code, _ = exits(m.main, args)
            got = capsys.readouterr()
            txt = got.out + got.err + _
            assert "Traceback" not in txt and txt.count("RESULT: ") == 1, (name, txt)
            if m is not hs or not isinstance(error, pc.UserError):             # (there a wrong flag, in the words of argparse)
                assert txt.count("ERROR: ") == (text is not None) and code == (130 if text is None else 2 if text == "as it is" else 1)
                said.add([x for x in txt.splitlines() if x.startswith("RESULT: ")][0])
            assert (text or "stopped by the user") in txt
    assert len(said) == 1, said


def test_records_saved_at_the_same_moment(tmp_path):
    """Several runs write one record: every write works, the file is always whole and nothing is left beside it."""
    p, bad = tmp_path / "last_run.json", []

    def write_many(k):
        try:
            for i in range(200):
                pc._write_json(p, {"run": k, "text": "x" * 2000})
                json.loads(p.read_text())
        except Exception as e:
            bad.append(e)
    ts = [threading.Thread(target=write_many, args=(k,)) for k in range(6)]
    [t.start() for t in ts], [t.join() for t in ts]
    assert not bad and [q.name for q in tmp_path.iterdir()] == ["last_run.json"]


def checked(path, wkb, cls):
    pyogrio.raw.write(str(path), geometry=np.array(wkb, dtype=object), field_data=[np.array(cls)], fields=["predicted"],
                      geometry_type="Unknown", crs=CRS, driver="GPKG")
    return path


def test_check_says_outlines_that_cannot_be_read(tmp_path, monkeypatch):
    a, b = B(0, 0, 200, 100), B(0, 100, 200, 200)
    l1 = write(tmp_path / "l1.gpkg", [B(0, 0, 200, 200)])
    two = struct.pack("<BIIIdddd", 1, 3, 1, 2, *b.exterior.coords[0], *b.exterior.coords[1])           # an outline of two points
    f = checked(tmp_path / "f.gpkg", [shapely.to_wkb(a), shapely.to_wkb(b), two], [81, 82, 82])
    with monkeypatch.context() as m:
        m.setattr(pc, "_close_rings", lambda w: b"")                          # (bytes that no closing can save)
        code, txt = cli2(["--check", f, "--l1", l1, "--utm", "31N", "--out", tmp_path / "c1.gpkg"])
    assert len(warns(txt, "1 shape cannot be read and is left out")) == 1 and "no shape" not in txt, txt
    assert code == 0 and txt.strip().splitlines()[-1].startswith("RESULT: OK WITH WARNINGS"), txt
    f = checked(tmp_path / "g.gpkg", [shapely.to_wkb(a), open_ring(b)], [81, 82])
    code, txt = cli2(["--check", f, "--l1", l1, "--utm", "31N", "--out", tmp_path / "c2.gpkg"])
    assert code == 0 and [x for x in fixes(txt) if "1 open polygon outline closed" in x] and not warns(txt, "cannot be read"), txt
    _, _, wkb, cls = pyogrio.raw.read(str(tmp_path / "c2.gpkg"), columns=["predicted"])
    g = pc.project_geoms(shapely.from_wkb(wkb), 4326, CRS)                    # the copy can be read by every program
    assert sorted(cls[0]) == [81, 82] and shapely.is_valid(g).all() and abs(shapely.area(g).sum() - 40000) < 0.01 * ACRE


def test_long_name_of_a_workbook(good):  # noqa: F811
    d, b, r, _ = good
    out = d / ("n" * 240 + ".xlsx")
    code, txt = cli3(flags(b, r, out))
    assert code == 0 and out.is_file() and not list(d.glob("~*")), txt


def test_a_field_survey_replaced_within_a_second_is_read_again(tmp_path):
    """The same name, size and second, other ids: what was read before is not used."""
    p = tmp_path / "survey.geojson"
    text = json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"field_id": f"F{i}"}, "geometry": shapely.geometry.mapping(shapely.box(i, 0, i + 1, 1))}
        for i in range(5)]})
    for want in ("F0", "NN"):
        p.write_text(text.replace("F0", want))
        os.utime(p, ns=(10 ** 18, 10 ** 18 + (want == "NN")))                       # one nanosecond later
        src = hs.read_field_layer(p)
        assert want in [str(v) for v in src["cols"]["field_id"]]
