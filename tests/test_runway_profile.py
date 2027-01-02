# SPDX-License-Identifier: Apache-2.0
"""SVSRWY2: runway profiles from 3DEP, anchored to NASR (packtools.runway_profile)."""

from __future__ import annotations

import json
import math
import sqlite3

import pytest

from packtools import golden
from packtools import runway_profile as rp

FT = rp.FT_PER_M


def _db(path, ends, airports=(("S1", "AAA"),)):
    """An airports.sqlite with the columns the step and the TDZ check read."""
    con = sqlite3.connect(str(path))
    con.executescript("""
        CREATE TABLE airports (site_no TEXT PRIMARY KEY, icao TEXT);
        CREATE TABLE runways (site_no TEXT, rwy_id TEXT, PRIMARY KEY (site_no, rwy_id));
        CREATE TABLE runway_ends (site_no TEXT, rwy_id TEXT, end_id TEXT, lat REAL,
            lon REAL, elev_ft REAL, displaced_thr_len_ft REAL, tdz_elev_ft REAL,
            PRIMARY KEY (site_no, rwy_id, end_id));
    """)
    con.executemany("INSERT INTO airports VALUES (?, ?)", airports)
    for e in ends:
        e = {"disp": None, "tdze": None, **e}
        con.execute("INSERT OR IGNORE INTO runways VALUES (?, ?)", (e["site"], e["rwy"]))
        con.execute("INSERT INTO runway_ends VALUES (?,?,?,?,?,?,?,?)",
                    (e["site"], e["rwy"], e["end"], e["lat"], e["lon"], e["elev"],
                     e["disp"], e["tdze"]))
    con.commit()
    con.close()
    return path


# A runway about 2 km long running roughly north-south, as Aspen 15/33 does.
LAT0, LON0 = 39.2320, -106.8730       # end "15"
LAT1, LON1 = 39.2140, -106.8640       # end "33"


def dem_m(lat, lon):
    """A surface that slopes up from 15 to 33 with a sag in the first third,
    and varies across the runway too, so a swapped axis or a reversed
    profile reads wrong."""
    t = (LAT0 - lat) / (LAT0 - LAT1)          # 0 at 15, 1 at 33 (along track)
    sag = -1.5 * math.sin(math.pi * min(max(t, 0.0), 1.0) * 3) if t < 1 / 3 else 0.0
    return 2340.0 + 48.0 * t + sag + 30.0 * (lon - LON0)


def sampler(points):
    return [dem_m(la, lo) for la, lo in points]


def _ends(e15=None, e33=None, site="S1", rwy="15/33", **kw):
    e15 = dem_m(LAT0, LON0) * FT if e15 is None else e15
    e33 = dem_m(LAT1, LON1) * FT if e33 is None else e33
    return [{"site": site, "rwy": rwy, "end": "33", "lat": LAT1, "lon": LON1, "elev": e33,
             **kw.get("k33", {})},
            {"site": site, "rwy": rwy, "end": "15", "lat": LAT0, "lon": LON0, "elev": e15,
             **kw.get("k15", {})}]


def _profile(con, site="S1"):
    row = con.execute("SELECT from_end_id, to_end_id, points, heights_ft, source, "
                      "end_residual_ft FROM runway_profiles WHERE site_no = ?",
                      (site,)).fetchone()
    return row and (row[0], row[1], row[2], json.loads(row[3]), row[4], row[5])


def test_profile_follows_the_dem_and_runs_from_the_first_named_end(tmp_path):
    db = _db(tmp_path / "a.sqlite", _ends())
    res = rp.add_profiles(db, sampler, log=lambda s: None)
    assert (res.candidates, res.stored) == (1, 1)
    frm, to, n, h, src, resid = _profile(sqlite3.connect(db))
    assert (frm, to, src) == ("15", "33", rp.SOURCE)
    length = rp.distance_m(LAT0, LON0, LAT1, LON1)
    assert n == len(h) == rp.points_for(length, rp.STORE_SPACING_M)
    assert length / (n - 1) <= rp.STORE_SPACING_M
    # Ends exactly NASR; between, the surface itself (anchoring adds nothing
    # when NASR and the DEM agree at the ends).
    for i, (la, lo) in enumerate(rp.along(rp.surveyed_runways(sqlite3.connect(db))[0], n)):
        assert h[i] == pytest.approx(dem_m(la, lo) * FT, abs=0.06)
    assert h[0] == round(dem_m(LAT0, LON0) * FT, 1) and resid == pytest.approx(0, abs=0.01)
    # The sag is in the first third, from 15: a reversed profile puts it at 33.
    lowest = min(range(n), key=lambda i: h[i] - (h[0] + (h[-1] - h[0]) * i / (n - 1)))
    assert lowest < n / 3


def test_profile_is_anchored_to_both_nasr_ends(tmp_path):
    # NASR 2 ft above the DEM at 15 and 3 ft below it at 33: the profile
    # takes the DEM's shape and the survey's ends.
    e15, e33 = dem_m(LAT0, LON0) * FT + 2.0, dem_m(LAT1, LON1) * FT - 3.0
    db = _db(tmp_path / "a.sqlite", _ends(e15, e33))
    rp.add_profiles(db, sampler, log=lambda s: None)
    con = sqlite3.connect(db)
    _f, _t, n, h, _s, resid = _profile(con)
    assert (h[0], h[-1]) == (round(e15, 1), round(e33, 1))
    assert resid == pytest.approx(3.0, abs=0.01)
    pts = rp.along(rp.surveyed_runways(con)[0], n)
    for i, (la, lo) in enumerate(pts):
        f = i / (n - 1)
        assert h[i] == pytest.approx(dem_m(la, lo) * FT + 2.0 - 5.0 * f, abs=0.06)


def test_a_profile_that_misses_a_nasr_end_is_not_stored(tmp_path):
    over = rp.MAX_END_RESIDUAL_FT + 0.5
    db = _db(tmp_path / "a.sqlite",
             _ends(e33=dem_m(LAT1, LON1) * FT + over)
             + _ends(site="S2", e15=dem_m(LAT0, LON0) * FT - rp.MAX_END_RESIDUAL_FT + 0.5),
             airports=(("S1", "AAA"), ("S2", "BBB")))
    res = rp.add_profiles(db, sampler, log=lambda s: None)
    con = sqlite3.connect(db)
    assert _profile(con, "S1") is None and _profile(con, "S2") is not None
    assert res.skipped["end_residual"] == 1 and res.stored == 1
    assert sorted(round(r, 1) for r in res.residuals_ft) == [
        round(rp.MAX_END_RESIDUAL_FT - 0.5, 1), round(over, 1)]
    assert "1 of 2 surveyed runways" in res.line() and "end_residual 1" in res.line()


def test_a_runway_on_a_bridge_is_not_stored(tmp_path):
    # A bare-earth DEM shows the ground under a deck (ATL 10/28 over I-285):
    # a 20 m pit 150 m wide mid-runway, with both ends still matching NASR.
    def pit(points):
        out = []
        for la, lo in points:
            t = (LAT0 - la) / (LAT0 - LAT1)
            out.append(dem_m(la, lo) - (20.0 if 0.45 < t < 0.52 else 0.0))
        return out
    db = _db(tmp_path / "a.sqlite", _ends())
    res = rp.add_profiles(db, pit, log=lambda s: None)
    assert res.skipped == {"grade_change": 1} and res.stored == 0
    # The same runway without the pit reads well under the limit.
    p = rp.make_profile(rp.surveyed_runways(sqlite3.connect(db))[0], sampler)
    assert p.grade_change_pct() < rp.MAX_GRADE_CHANGE_PCT / 2
    assert rp.make_profile(rp.surveyed_runways(sqlite3.connect(db))[0],
                           pit).grade_change_pct() > 10


def test_grade_change_is_the_change_between_consecutive_segments():
    # Level for about 500 m, then a steady 1.5% climb from a sample: one
    # grade change of 1.5%.
    rwy = rp.Runway("S", "01/19", "01", "19", 0.0, 0.0, 0.0, 0.009, 0.0, 0.0)
    n = rp.points_for(rwy.length_m, rp.SAMPLE_SPACING_M)
    step = rwy.length_m / (n - 1)
    h = [max(0, i - 50) * step * 0.015 * FT for i in range(n)]
    p = rp.Profile(rwy, h, 0.0, 0.0)
    assert p.grade_change_pct() == pytest.approx(1.5, abs=0.05)
    assert rp.Profile(rwy, [i * step * 0.03 * FT for i in range(n)], 0, 0).grade_change_pct() \
        == pytest.approx(0.0, abs=1e-9)


@pytest.mark.parametrize("fail, reason", [
    (lambda pts: (_ for _ in ()).throw(rp.NoCoverage("n40w107")), "no_coverage"),
    (lambda pts: (_ for _ in ()).throw(rp.FetchError("HTTP 503")), "fetch_error"),
    (lambda pts: [None] + sampler(pts[1:]), "nodata"),
    (lambda pts: sampler(pts[:-1]), "nodata"),
    (lambda pts: [float("nan")] + sampler(pts[1:]), "nodata"),
])
def test_no_trusted_data_means_no_row(tmp_path, fail, reason):
    db = _db(tmp_path / "a.sqlite", _ends())
    res = rp.add_profiles(db, fail, log=lambda s: None)
    con = sqlite3.connect(db)
    assert con.execute("SELECT COUNT(*) FROM runway_profiles").fetchone()[0] == 0
    assert res.skipped == {reason: 1} and res.stored == 0


def test_only_runways_with_two_surveyed_ends_are_candidates(tmp_path):
    ends = (_ends()
            + [e | {"elev": None} if e["end"] == "33" else e for e in _ends(site="S2")]
            + [e | {"lat": None} if e["end"] == "15" else e for e in _ends(site="S3")]
            + [e for e in _ends(site="S4") if e["end"] == "15"])
    db = _db(tmp_path / "a.sqlite", ends,
             airports=[(s, s) for s in ("S1", "S2", "S3", "S4")])
    res = rp.add_profiles(db, sampler, log=lambda s: None)
    assert (res.candidates, res.stored) == (1, 1)


def test_rerun_replaces_the_table_and_parallel_groups_agree(tmp_path):
    db = _db(tmp_path / "a.sqlite", _ends() + _ends(site="S2"),
             airports=(("S1", "AAA"), ("S2", "BBB")))
    rp.add_profiles(db, sampler, log=lambda s: None)
    first = sqlite3.connect(db).execute("SELECT * FROM runway_profiles ORDER BY 1").fetchall()
    rp.add_profiles(db, sampler, workers=4, group=lambda r: r.site_no, log=lambda s: None)
    again = sqlite3.connect(db).execute("SELECT * FROM runway_profiles ORDER BY 1").fetchall()
    assert first == again and len(again) == 2


def test_the_three_nasr_tables_are_untouched(tmp_path):
    db = _db(tmp_path / "a.sqlite", _ends())
    q = ("SELECT name, sql FROM sqlite_master WHERE tbl_name != 'runway_profiles' ORDER BY name",
         "SELECT * FROM runway_ends ORDER BY end_id")
    before = [sqlite3.connect(db).execute(s).fetchall() for s in q]
    rp.add_profiles(db, sampler, log=lambda s: None)
    assert [sqlite3.connect(db).execute(s).fetchall() for s in q] == before


def test_tile_names():
    assert rp.tile_name(39.23, -106.87) == "n40w107"
    assert rp.tile_name(21.3, -157.9) == "n22w158"
    assert rp.tile_name(52.8, 173.2) == "n53e173"


def test_tdz_check_measures_from_the_landing_threshold(tmp_path):
    # TDZE 15 is the profile's top in its first 3,000 ft; 33's threshold is
    # displaced 1,000 ft, so its zone is 1,000-4,000 ft from the 33 end.
    ends = _ends(k15={"tdze": 0.0}, k33={"tdze": 0.0, "disp": 1000.0})
    db = _db(tmp_path / "a.sqlite", ends)
    rp.add_profiles(db, sampler, log=lambda s: None)
    con = sqlite3.connect(db)
    _f, _t, n, h, _s, _r = _profile(con)
    length = rp.distance_m(LAT0, LON0, LAT1, LON1)
    step = length / (n - 1)

    def brute_max(prof, a, b):
        """Max of the piecewise-linear profile over [a, b], by 0.05 m steps."""
        best = -1e9
        for k in range(int((b - a) / 0.05) + 1):
            x = min((a + k * 0.05) / step, n - 1.0)
            i = min(int(x), n - 2)
            best = max(best, prof[i] + (prof[i + 1] - prof[i]) * (x - i))
        return best

    rev = h[::-1]
    want15 = brute_max(h, 0.0, 914.4)
    want33 = brute_max(rev, 304.8, 304.8 + 914.4)
    con.execute("UPDATE runway_ends SET tdz_elev_ft = ? WHERE end_id = '15'", (want15 - 0.4,))
    con.execute("UPDATE runway_ends SET tdz_elev_ft = ? WHERE end_id = '33'", (want33 + 0.2,))
    rows = {r.end_id: r for r in rp.tdz_check(con)}
    assert rows["15"].diff_ft == pytest.approx(0.4, abs=0.01)
    assert rows["33"].diff_ft == pytest.approx(-0.2, abs=0.01)
    # Measured from the wrong end, 33's zone would top out at the high end.
    assert rows["33"].profile_max_ft != pytest.approx(brute_max(rev, 0.0, 914.4), abs=0.01)
    assert "2 ends" in rp.tdz_summary(list(rows.values()))


def test_golden_runway_profile_fact(tmp_path):
    db = _db(tmp_path / "a.sqlite", _ends(), airports=(("S1", "AAA"),))
    rp.add_profiles(db, sampler, log=lambda s: None)
    con = sqlite3.connect(db)
    mid = dem_m((LAT0 + LAT1) / 2, (LON0 + LON1) / 2) * FT
    facts = tmp_path / "f.yaml"
    facts.write_text(f"""facts:
- id: p-mid
  kind: navdata
  fact: runway_profile_ft
  key: {{airport: "AAA", runway: "15/33", along: 0.5}}
  value: {mid:.2f}
  tolerance: 0.1
  source: "synthetic"
  source_url: https://example.org/q
  added: 2026-12-27
- id: p-end
  kind: navdata
  fact: runway_profile_ft
  key: {{airport: "AAA", runway: "15/33", along: 1}}
  value: {dem_m(LAT1, LON1) * FT + 5:.2f}
  tolerance: 0.1
  source: "synthetic"
  source_url: https://example.org/q
  added: 2026-12-27
""")
    out = {r["id"]: r["outcome"] for r in golden.check(con, golden.load(facts))}
    assert out == {"p-mid": "match", "p-end": "differs"}
    # A pack built before SVSRWY2 has no table: not found, not a crash.
    old = sqlite3.connect(_db(tmp_path / "old.sqlite", _ends()))
    assert {r["outcome"] for r in golden.check(old, golden.load(facts))} == {"not found"}


def test_golden_along_must_be_a_fraction(tmp_path):
    f = tmp_path / "f.yaml"
    f.write_text("""facts:
- id: p
  kind: navdata
  fact: runway_profile_ft
  key: {airport: "AAA", runway: "15/33", along: 1.5}
  value: 1
  tolerance: 1
  source: "s"
  source_url: https://example.org/q
  added: 2026-12-27
""")
    with pytest.raises(golden.FactsError, match="along"):
        golden.load(f)


def test_committed_aspen_facts_load():
    ase = [f for f in golden.load() if f.fact == "runway_profile_ft"]
    assert len(ase) == 9 and {f.key[:2] for f in ase} == {("ASE", "15/33")}


def test_threedep_reads_a_geotiff_tile_bilinear(tmp_path):
    rasterio = pytest.importorskip("rasterio")
    from rasterio.transform import from_origin
    import numpy as np
    # A 1-degree tile at 0.005 deg, named and laid out as 3DEP does, whose
    # heights are a plane in lat and lon (bilinear reproduces a plane), with
    # one nodata post.
    res_deg, n = 0.005, 200
    tr = from_origin(-107.0, 40.0, res_deg, res_deg)
    cols, rows = np.meshgrid(np.arange(n), np.arange(n))
    lon = -107.0 + (cols + 0.5) * res_deg
    lat = 40.0 - (rows + 0.5) * res_deg
    z = (2000.0 + 100.0 * (lat - 39.0) + 40.0 * (lon + 107.0)).astype("float32")
    z[150, 150] = -999999.0
    d = tmp_path / "n40w107"
    d.mkdir()
    with rasterio.open(d / "USGS_13_n40w107.tif", "w", driver="GTiff", width=n, height=n,
                       count=1, dtype="float32", crs="EPSG:4269", transform=tr,
                       nodata=-999999.0) as ds:
        ds.write(z, 1)
    dem = rp.ThreeDep(url=str(tmp_path / "{tile}" / "USGS_13_{tile}.tif"))
    pts = [(39.2320, -106.8730), (39.5, -106.5), (39.1111, -106.2222)]
    got = dem(pts)
    for (la, lo), g in zip(pts, got):
        assert g == pytest.approx(2000.0 + 100.0 * (la - 39.0) + 40.0 * (lo + 107.0), abs=1e-3)
    # The nodata post spoils the points beside it, and only those.
    near = (40.0 - 150.5 * res_deg, -107.0 + 150.5 * res_deg)
    assert dem([near, pts[0]])[0] is None
    with pytest.raises(rp.NoCoverage):
        dem([(38.5, -106.5)])                   # n39w107: no such tile
    # And end to end over the tile tree.
    db = _db(tmp_path / "a.sqlite", _ends(e15=dem([(LAT0, LON0)])[0] * FT,
                                          e33=dem([(LAT1, LON1)])[0] * FT))
    res = rp.add_3dep_profiles(db, url=dem.url, workers=2, log=lambda s: None)
    assert res.stored == 1
