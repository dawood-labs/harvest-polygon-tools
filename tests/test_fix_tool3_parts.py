"""Tool 3 reads a big report in parts: copies and overlaps between the parts are counted once, as when it is read at once.
Synthetic data only."""
import numpy as np
import pytest
import shapely

import harvest_stats_excel as hs
import test_field_sheet as tf
from test_harvest_stats_excel import ACRE, B, CRS, boundary, crop_squares, harvest_classes, report, run, step_rule
from test_stats_report_date import D1, D2, LV, lines, same_table

SQ = 8100 / ACRE


def both(tmp_path, monkeypatch, bp, r, parts, date, name="s.xlsx", prev=None, **kw):
    """The same run with the report read at once and in parts: (lines, workbook, result) of each."""
    out = []
    for n in ("", str(parts)):
        d = tmp_path / f"parts{n}"
        d.mkdir(exist_ok=True)
        monkeypatch.setenv(hs.PARTS_ENV, n)
        res, txt, o = run(d, bp, LV, r, date, name, prev, **kw)
        assert (f"it is read in {parts} parts (same result" in txt) == bool(n)
        out.append((sorted(lines(txt, "FIXED") + lines(txt, "WARNING")), o, res))
    monkeypatch.setenv(hs.PARTS_ENV, "")
    return out


@pytest.mark.parametrize("ext", ["gpkg", "shp", "geojson"])
def test_copies_and_overlaps_in_different_parts(tmp_path, monkeypatch, ext):
    crops, bp = crop_squares()[::2], boundary(tmp_path / "b.gpkg")
    cls = harvest_classes(crops, step_rule(700))
    crs = "EPSG:4326" if ext == "geojson" else CRS
    turn = lambda g: g if ext != "geojson" else list(hs.pc.project_geoms(np.array(g, dtype=object), CRS, "EPSG:4326", 1))    # noqa: E731
    copies = crops[:30]                                                        # 20 harvested, and again with class 81
    r = report(tmp_path / f"r.{ext}", turn(crops + copies + crops[100:110]), cls + [81] * 30 + cls[100:110], crs)
    one, cut = both(tmp_path, monkeypatch, bp, r, 4, D1)
    assert one[0] == cut[0] and any("exact copies" in x for x in cut[0]) and any("overlap each other (30 pairs" in x or
                                                                                 "overlap each other" in x for x in cut[0])
    same_table(one[1], cut[1])
    t = cut[2]["totals"]
    assert abs(t["total"] - 200 * SQ) < 1e-3 and abs(t["harvested"] - (cls.count(82) - 30) * SQ) < 1e-3
    assert not lines("\n".join(cut[0]), "WARNING")


def test_a_clean_report_in_parts_has_no_line_about_it(tmp_path, monkeypatch):
    crops, bp = crop_squares(size=100), boundary(tmp_path / "b.gpkg")            # (squares that touch each other)
    r = report(tmp_path / "r.gpkg", crops, harvest_classes(crops, step_rule(700)))
    one, cut = both(tmp_path, monkeypatch, bp, r, 7, D1)
    assert one[0] == cut[0] == []
    same_table(one[1], cut[1])
    # a hairline of shared land below the smallest area shown is left as it is, as when read at once
    thin = report(tmp_path / "t.gpkg", crops + [B(0, 0, 0.3, 30)], harvest_classes(crops, step_rule(700)) + [81])
    one, cut = both(tmp_path, monkeypatch, bp, thin, 7, D1)
    assert one[0] == cut[0] == [] and abs(one[2]["totals"]["total"] - cut[2]["totals"]["total"]) < 1e-9


def test_random_overlaps_with_the_report_before_and_fields(tmp_path, monkeypatch):
    """Chains of overlaps, three classes, land harvested before, a field survey, rows without a class, repairs."""
    rnd = np.random.default_rng(3)
    bp, fp, crops = boundary(tmp_path / "b.gpkg"), tf.field_layer(tmp_path / "f.gpkg"), crop_squares()
    for case in range(4):
        d = tmp_path / str(case)
        d.mkdir()
        r1 = report(d / "r1.gpkg", crops, harvest_classes(crops, step_rule(400)))
        _, _, prev = run(d, bp, LV, r1, D1, "p.xlsx", fields=fp)
        xy, wh = rnd.uniform(0, 1700, (60, 2)), rnd.uniform(20, 400, (60, 2))
        more = [B(x, y, x + w, y + h) for (x, y), (w, h) in zip(xy, wh)]
        x0, y0 = B(100, 100, 101, 101).bounds[:2]
        more.append(shapely.Polygon([(x0, y0), (x0 + 90, y0 + 90), (x0 + 90, y0), (x0, y0 + 90)]))        # crosses itself
        g = [(g, c) for g, c in zip(crops, harvest_classes(crops, step_rule(700)))] + [
            (g, int(rnd.choice([81, 82, 232]))) for g in more]
        g += [g[i] for i in rnd.integers(0, len(g), 20)]
        g = [g[i] for i in rnd.permutation(len(g))]
        r2 = report(d / "r2.gpkg", [x[0] for x in g], [x[1] for x in g])
        one, cut = both(d, monkeypatch, bp, r2, int(rnd.integers(2, 9)), D2, "s.xlsx", prev, report_kind="cumulative")
        assert one[0] == cut[0] and any("harvested in the report before stay 82" in x for x in cut[0])
        same_table(one[1], cut[1], 1e-6)
        a, b = tf.field_table(one[1])[2], tf.field_table(cut[1])[2]
        assert a.keys() == b.keys() and all(p == q or abs(p - q) < 1e-6 for k in a for p, q in zip(a[k], b[k]))
