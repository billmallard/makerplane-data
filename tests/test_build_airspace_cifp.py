# SPDX-License-Identifier: Apache-2.0
"""FAA CIFP section U -> airspace pack (AER-4445 / AIRSP1).

Fixture: real 2611 records, tests/fixtures/cifp_airspace/README.md."""

import dataclasses
import datetime as dt
import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from packtools import arinc424, cycles, report, signing
from packtools.build import BUILDERS
from packtools.build.airspace_cifp import (ARC_TOLERANCE_NM, AirspaceCifpBuildError,
                                           build_airspace_cifp, iter_sectors)
from packtools.geo import great_circle_nm
from packtools.packmeta import PackMeta, embed_sqlite
from packtools.run_cyclical import CyclicalRunner, PipelineFailure
from packtools.schema_guard import NULL_GUARD
from packtools.sources import SOURCES
from packtools.upload import LocalStore
from tests.gatefake import standin_reporter

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "cifp_airspace"
FIXTURE = FIXTURE_DIR / "FAACIFP18"


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = build_airspace_cifp(FIXTURE_DIR, tmp_path_factory.mktemp("asp") / "asp.sqlite")
    con = sqlite3.connect(str(out))
    con.row_factory = sqlite3.Row
    rows = {r["id"]: r for r in con.execute("SELECT * FROM airspaces")}
    con.close()
    return out, rows


def _ring(row):
    return json.loads(row["geometry"])["coordinates"][0]


def _props(row):
    return json.loads(row["properties_json"])


# --- parser -------------------------------------------------------------------

def test_parser_reads_ksba_class_c_fields_where_the_live_file_puts_them():
    recs = [r for r in arinc424.iter_airspace_records(FIXTURE) if r.designation == "KSBA"]
    assert [(r.multiple_code, r.seq, r.boundary_via) for r in recs] == [
        ("A", 10, "CE"), ("B", 20, "R"), ("B", 30, "G"), ("B", 40, "L"), ("B", 50, "GE")]
    a, b = recs[0], recs[1]
    assert (a.section, a.area, a.icao, a.airspace_type, a.classification) == (
        "UC", "USA", "K2", "A", "C")
    assert (a.centre_section, a.centre_subsection) == ("P", "A")
    assert (a.arc_origin_lat, a.arc_origin_lon, a.arc_distance_nm) == (
        34.42619167, -119.84149167, 5.0)
    assert a.lat is None and a.lon is None                  # a circle has no vertex
    assert (a.lower_limit, a.lower_unit, a.upper_limit, a.upper_unit) == (
        "GND", "A", "04000", "M")
    assert a.name == "SANTA BARBARA MUNI" and a.cycle == "2502"
    assert (b.lat, b.lon, b.arc_distance_nm, b.arc_bearing) == (
        34.42602500, -119.64001389, 10.0, 90.0)
    assert (b.lower_limit, b.lower_unit) == ("01500", "M")
    assert recs[2].name is None and recs[2].lower_limit is None   # first record only


def test_parser_folds_the_controlling_agency_continuation_into_its_primary():
    recs = [r for r in arinc424.iter_airspace_records(FIXTURE) if r.designation == "DELTA2"]
    assert (recs[0].area, recs[0].icao, recs[0].airspace_type) == ("CAN", "PA", "M")
    assert recs[0].continuation == "1"
    assert recs[0].controlling_agency == "FAA ANCHORAGE ARTCC"
    assert [r.seq for r in recs] == [10, 20, 30, 40, 50, 60]   # continuation is not a vertex


def test_parser_refuses_an_unknown_continuation_type(tmp_path):
    lines = FIXTURE.read_text(encoding="latin-1").splitlines()
    cont = next(i for i, ln in enumerate(lines) if ln.startswith("SCANURPAMDELTA2    A00102C"))
    lines[cont] = lines[cont][:25] + "T" + lines[cont][26:]
    bad = tmp_path / "FAACIFP18"
    bad.write_text("\n".join(lines) + "\n", encoding="latin-1")
    with pytest.raises(ValueError, match="unhandled airspace continuation"):
        list(arinc424.iter_airspace_records(bad))
    with pytest.raises(AirspaceCifpBuildError, match="unhandled airspace continuation"):
        build_airspace_cifp(tmp_path, tmp_path / "out.sqlite")


# --- builder ------------------------------------------------------------------

def test_registered_in_builders():
    assert BUILDERS["airspace-cifp"] is build_airspace_cifp


def test_one_row_per_sector_keyed_by_section_region_type_designation_and_sector(built):
    _, rows = built
    assert len(rows) == sum(1 for _ in iter_sectors(FIXTURE)) == 31
    assert {i for i in rows if "KLAX" in i} == {f"cifp-UC-K2-T-KLAX-{c}" for c in "ABCDEFGHIJKLMN"}
    assert "cifp-UR-K2-R-2508-A" in rows and "cifp-UC-PA-Z-PAEI-A" in rows


def test_class_type_and_limits_use_openaip_codes(built):
    _, rows = built

    def lim(rid):
        r = rows[rid]
        return (r["lower_limit"], r["lower_limit_unit"], r["lower_limit_reference"],
                r["upper_limit"], r["upper_limit_unit"], r["upper_limit_reference"])
    ksba = rows["cifp-UC-K2-A-KSBA-A"]
    assert (ksba["type"], ksba["icao_class"], ksba["country"]) == ("0", "2", "US")
    assert lim("cifp-UC-K2-A-KSBA-A") == ("0", "1", "0", "4000", "1", "1")    # GND, MSL
    assert lim("cifp-UC-K2-A-KSBA-B") == ("1500", "1", "1", "4000", "1", "1")
    assert rows["cifp-UC-K2-T-KLAX-A"]["icao_class"] == "1"
    assert rows["cifp-UC-PA-Z-PAEI-A"]["icao_class"] == "3"
    r2508 = rows["cifp-UR-K2-R-2508-A"]
    assert (r2508["type"], r2508["icao_class"]) == ("1", "8")
    assert lim("cifp-UR-K2-R-2508-A") == ("20000", "1", "1", "UNLTD", None, None)
    assert lim("cifp-UR-PG-R-7201A-A") == ("0", "1", "0", "600", "6", "2")    # FL600
    # "up to but not including 15,000": stored as the source writes it.
    assert lim("cifp-UR-K2-M-ROBERTS-A") == ("500", "1", "0", "14999", "1", "1")
    moa = rows["cifp-UR-K2-M-ROBERTS-A"]
    assert (moa["type"], moa["icao_class"]) == ("0", "8")      # no exact openAIP code
    assert _props(moa)["airspace_type_label"] == "MOA"
    assert moa["remarks"] == "Controlling agency: FAA OAKLAND ARTCC"
    assert moa["activity"] is None


def test_circle_is_densified_on_its_radius(built):
    _, rows = built
    ring = _ring(rows["cifp-UC-K2-A-KSBA-A"])
    centre = (34.42619167, -119.84149167)
    assert ring[0] == ring[-1] and len(ring) > 40
    for lon, lat in ring:
        assert great_circle_nm(centre, (lat, lon)) == pytest.approx(5.0, abs=1e-4)


def test_arc_passes_through_the_published_vertices_within_tolerance(built):
    _, rows = built
    row = rows["cifp-UC-K2-A-KSBA-B"]
    ring = _ring(row)
    pts = {(round(lon, 6), round(lat, 6)) for lon, lat in ring}
    for v in _props(row)["boundary"]:
        assert (round(v[3], 6), round(v[2], 6)) in pts        # every vertex is on the ring
    # The clockwise 10 NM arc from bearing 090: no chord's midpoint sags more
    # than the stated tolerance inside the arc through its two ends.
    centre = (34.42619167, -119.84149167)
    on_arc = [(lat, lon) for lon, lat in ring
              if abs(great_circle_nm(centre, (lat, lon)) - 10.0) < 0.05]
    assert len(on_arc) > 20
    for p, q in zip(on_arc, on_arc[1:]):
        if great_circle_nm(p, q) > 2:     # the filter's jump between the arc's two ends
            continue
        mid = ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
        r = (great_circle_nm(centre, p) + great_circle_nm(centre, q)) / 2
        assert r - great_circle_nm(centre, mid) <= ARC_TOLERANCE_NM + 1e-4


def _inside(ring, lat, lon):
    hit = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        if (y1 > lat) != (y2 > lat) and lon < x1 + (lat - y1) * (x2 - x1) / (y2 - y1):
            hit = not hit
    return hit


def test_arc_direction_puts_the_ksba_shelf_over_the_water(built):
    # Sector B runs clockwise (R) at 10 NM from bearing 090 through south to
    # 295, and back counter-clockwise (L) at 5 NM: the shelf is the southern
    # half-ring. Drawn the wrong way round it would cover the north instead.
    from packtools.build.airspace_cifp import _destination
    _, rows = built
    ring = _ring(rows["cifp-UC-K2-A-KSBA-B"])
    centre = (34.42619167, -119.84149167)
    assert _inside(ring, *_destination(centre, 180.0, 7.5))
    assert not _inside(ring, *_destination(centre, 0.0, 7.5))
    assert not _inside(ring, *_destination(centre, 180.0, 2.5))   # the surface area


def test_rings_are_closed_counter_clockwise_and_simple(built):
    _, rows = built
    for rid, row in rows.items():
        ring = _ring(row)
        assert ring[0] == ring[-1], rid
        area2 = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:]))
        assert area2 > 0, rid
        assert report._ring_problem(ring) is None, rid


def test_source_spike_is_removed_from_the_geometry_but_kept_in_the_records(built):
    _, rows = built
    row = rows["cifp-UC-K4-A-KOKC-A"]
    props = _props(row)
    assert props["spikes_removed"] == 1
    lats = [round(v[2], 6) for v in props["boundary"]]
    assert lats.count(35.377192) == 2                # the out-and-back stays on record
    assert all(_props(r)["spikes_removed"] == 0 for i, r in rows.items() if "KSBA" in i)


def test_zero_height_sectors_are_flagged(built):
    _, rows = built
    flagged = sorted(i for i, r in rows.items() if _props(r)["zero_height"])
    assert flagged == ["cifp-UR-K2-M-ROBERTS-B", "cifp-UR-PG-R-7201A-B"]


def test_properties_keep_every_source_record_verbatim(built):
    _, rows = built
    source = [ln for ln in FIXTURE.read_text(encoding="latin-1").splitlines()
              if ln[4:5] == "U" and ln[24] in "01"]
    kept = [ln for r in rows.values() for ln in _props(r)["records"]]
    assert sorted(kept) == sorted(source)


def test_an_unmapped_icao_region_fails_the_build(tmp_path):
    lines = FIXTURE.read_text(encoding="latin-1").splitlines()
    i = next(i for i, ln in enumerate(lines) if ln.startswith("SUSAUCK2AKSBA"))
    lines[i] = lines[i][:6] + "CY" + lines[i][8:]
    (tmp_path / "FAACIFP18").write_text("\n".join(lines) + "\n", encoding="latin-1")
    with pytest.raises(AirspaceCifpBuildError, match="ICAO region 'CY'"):
        build_airspace_cifp(tmp_path, tmp_path / "out.sqlite")


def test_missing_input_fails(tmp_path):
    with pytest.raises(AirspaceCifpBuildError, match="no FAACIFP18"):
        build_airspace_cifp(tmp_path, tmp_path / "out.sqlite")


# --- the gate checks ----------------------------------------------------------

def _pack(sqlite_path, dest, pack_id="airspace-conus"):
    shutil.copy(sqlite_path, dest)
    embed_sqlite(dest, PackMeta(id=pack_id, kind="airspace", cycle="2611",
                                effective="2026-10-29", expires="2026-11-26",
                                attribution="FAA CIFP (public domain)",
                                license="LicenseRef-us-public-domain"))
    return dest


def _checks(rec):
    return {c["id"]: c for c in rec["checks"]}


def test_asp_checks_pass_on_the_real_fixture(built, tmp_path):
    pack = _pack(built[0], tmp_path / "a.pack")
    rec = report.build_report(pack, origin="federal", first_edition=True,
                              inputs=FIXTURE_DIR, probe=False, commit="0" * 40)
    c = _checks(rec)
    assert c["ASP-001"]["status"] == "pass"
    assert c["ASP-002"]["status"] == "pass"
    assert c["ASP-002"]["measured"].startswith("0 floor above ceiling")
    assert c["ASP-003"]["status"] == "pass"
    assert rec["metrics"]["ASP-003"]["source_sectors"] == {"C": 25, "R": 6}
    assert report.validate_report(rec) == []
    # Gated since QA accepted ASP-001..004 (AER-7408). What still blocks
    # here: no --airports for ASP-004, and the device probe switched off.
    assert rec["gated"] is True
    assert sorted(b.split(":")[0] for b in report.publish_blockers(rec)) == [
        "ACC-001 is blocking and did not run", "ASP-004 is blocking and did not run"]


def test_asp_003_without_inputs_blocks_and_an_openaip_pack_is_exempt(built, tmp_path):
    pack = _pack(built[0], tmp_path / "a.pack")
    rec = report.build_report(pack, origin="federal", first_edition=True, probe=False,
                              commit="0" * 40)
    assert _checks(rec)["ASP-003"]["not_run_reason"] == "no-inputs"
    assert any(b.startswith("ASP-003 is blocking") for b in report.publish_blockers(rec))

    con = sqlite3.connect(str(tmp_path / "oaip.sqlite"))
    con.execute(report_schema())
    con.execute("INSERT INTO airspaces (id, country, geometry, properties_json, lower_limit, "
                "lower_limit_unit, lower_limit_reference, upper_limit, upper_limit_unit, "
                "upper_limit_reference) VALUES ('f1', 'CA', ?, '{}', '0', '1', '0', '3500', "
                "'1', '1')", (json.dumps({"type": "Polygon", "coordinates": [
                    [[-114, 51], [-113.9, 51], [-113.9, 51.1], [-114, 51]]]}),))
    con.commit()
    con.close()
    oaip = _pack(tmp_path / "oaip.sqlite", tmp_path / "o.pack", pack_id="airspace-ca")
    rec = report.build_report(oaip, first_edition=True, probe=False, commit="0" * 40)
    c = _checks(rec)
    assert c["ASP-003"]["not_run_reason"] == "not-cifp"
    assert c["ASP-004"]["not_run_reason"] == "not-cifp"
    assert not any(b.startswith(("ASP-003", "ASP-004")) for b in report.publish_blockers(rec))
    assert c["ASP-001"]["status"] == "pass" and c["ASP-002"]["status"] == "pass"


def report_schema():
    from packtools.build.airspace import _SCHEMA
    return _SCHEMA


def test_asp_001_and_002_catch_bad_geometry_and_inverted_limits(tmp_path):
    db = tmp_path / "bad.sqlite"
    con = sqlite3.connect(str(db))
    con.execute(report_schema())
    bowtie = [[0, 0], [1, 1], [1, 0], [0, 1], [0, 0]]
    open_ring = [[0, 0], [1, 0], [1, 1], [0, 1]]
    square = [[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]
    for rid, ring, lo, hi in (("bowtie", bowtie, "0", "100"), ("open", open_ring, "0", "100"),
                              ("inverted", square, "5000", "3000"),
                              ("agl-msl", square, "500", "3000")):
        con.execute("INSERT INTO airspaces (id, country, geometry, properties_json, lower_limit, "
                    "lower_limit_unit, lower_limit_reference, upper_limit, upper_limit_unit, "
                    "upper_limit_reference) VALUES (?, 'US', ?, '{}', ?, '1', ?, ?, '1', '1')",
                    (rid, json.dumps({"type": "Polygon", "coordinates": [ring]}), lo,
                     "0" if rid == "agl-msl" else "1", hi))
    con.commit()
    con.close()
    rec = report.build_report(_pack(db, tmp_path / "b.pack"), first_edition=True,
                              probe=False, commit="0" * 40)
    c = _checks(rec)
    assert c["ASP-001"]["status"] == "fail"
    assert "self-intersects: 1 (bowtie)" in c["ASP-001"]["measured"]
    assert "not closed: 1 (open)" in c["ASP-001"]["measured"]
    assert c["ASP-002"]["status"] == "fail"
    assert c["ASP-002"]["measured"].startswith("1 floor above ceiling of 3 compared")
    assert "1 not comparable (AGL against MSL)" in c["ASP-002"]["measured"]
    assert "inverted" in c["ASP-002"]["measured"]


def test_ring_problem_unclosed_and_touching():
    assert report._ring_problem([[0, 0], [1, 0], [1, 1], [0, 1], [0, 0.5]]) == "not closed"
    # A ring that touches itself at a vertex is not simple.
    pinch = [[0, 0], [2, 0], [1, 1], [2, 2], [0, 2], [1, 1], [0, 0]]
    assert report._ring_problem(pinch) == "self-intersects"


# --- ACC-001: pyEfis's airspace reader opens the pack (AER-7612) ---------------
#
# AIRSP3 published airspace under a declared no-reader exemption (AER-7394)
# because pyEfis had no airspace reader. AIRSP4 (pyEfis#772) added one, so the
# exemption is gone and ACC-001 runs it like any other kind's probe.

def _acc_blockers(rec):
    return [b for b in report.publish_blockers(rec) if b.startswith("ACC-001")]


def _with_class_b(sqlite_path, dest, *, skip=()):
    """The fixture pack plus one Class B square at each of the probe's US
    points (the fixture's own Class B is in the Bay Area), less ``skip``."""
    from packtools import device_probe
    dest = _pack(sqlite_path, dest)
    con = sqlite3.connect(str(dest))
    for name, lat, lon in device_probe._US_POINTS:
        if name in skip:
            continue
        ring = [[lon - .1, lat - .1], [lon + .1, lat - .1], [lon + .1, lat + .1],
                [lon - .1, lat + .1], [lon - .1, lat - .1]]
        con.execute(
            "INSERT INTO airspaces (id, name, type, icao_class, country, lower_limit, "
            "lower_limit_unit, lower_limit_reference, upper_limit, upper_limit_unit, "
            "upper_limit_reference, geometry, properties_json) "
            "VALUES (?, ?, '0', '1', 'US', '0', '1', '0', '10000', '1', '1', ?, '{}')",
            (f"test-{name}", name, json.dumps({"type": "Polygon", "coordinates": [ring]})))
    con.commit()
    con.close()
    return dest


#: A stand-in for pyEfis's reader with its interface: ``ready`` only when
#: the airspaces table opens, ``in_range`` a box test by category. Its
#: package ``__init__`` raises, as the real one does on a host with no Qt:
#: the probe must reach the reader without running it.
_FAKE_AIRSPACE_DB = """
import json, sqlite3
CLASS_B = "B"
class AirspaceDB:
    def __init__(self, path):
        try:
            self._con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            self._rows = self._con.execute(
                "SELECT icao_class, geometry FROM airspaces").fetchall()
        except sqlite3.Error:
            self._con = None
    @property
    def ready(self):
        return self._con is not None
    def in_range(self, lat0, lon0, range_nm, categories=None):
        d = range_nm / 60.0
        out = []
        for cls, geom in self._rows:
            if categories is not None and {"1": "B"}.get(cls) not in categories:
                continue
            ring = json.loads(geom)["coordinates"][0]
            lons, lats = [p[0] for p in ring], [p[1] for p in ring]
            if (min(lats) <= lat0 + d and max(lats) >= lat0 - d
                    and min(lons) <= lon0 + 2 * d and max(lons) >= lon0 - 2 * d):
                out.append(geom)
        return out
"""


#: A stand-in reader that answers every query, for a test whose subject is
#: not ACC-001 (the fixture has no Class B at the probe's metros).
_FAKE_AIRSPACE_DB_ANSWERS = """
CLASS_B = "B"
class AirspaceDB:
    ready = True
    def __init__(self, path):
        pass
    def in_range(self, lat0, lon0, range_nm, categories=None):
        return [object()]
"""


def _fake_pyefis(tmp_path, reader=_FAKE_AIRSPACE_DB):
    src = tmp_path / "pyefis-src"
    m = src / "pyefis" / "instruments" / "map"
    m.mkdir(parents=True)
    (src / "pyefis" / "__init__.py").write_text("")
    (src / "pyefis" / "instruments" / "__init__.py").write_text("")
    (m / "__init__.py").write_text("raise ImportError('libGL.so.1: no Qt on this host')\n")
    (m / "airspace_db.py").write_text(reader)
    return src


def _rep(pack, **kw):
    return report.build_report(pack, origin="federal", first_edition=True,
                               inputs=FIXTURE_DIR, probe=True, commit="0" * 40, **kw)


def test_acc_001_runs_the_airspace_reader_and_passes(built, tmp_path):
    rec = _rep(_with_class_b(built[0], tmp_path / "a.pack"), pyefis_src=_fake_pyefis(tmp_path))
    c = _checks(rec)["ACC-001"]
    assert (c["status"], c["measured"]) == ("pass", "opened; 5/5 queries returned data")
    assert "not_run_reason" not in c and "exempt" not in c
    assert rec["metrics"]["ACC-001"][0]["query"] == \
        "Class B sectors within 20 nm of Denver (box test)"
    assert _acc_blockers(rec) == []
    assert report.validate_report(rec) == []


def test_acc_001_fails_a_planted_unreadable_pack(built, tmp_path):
    src = _fake_pyefis(tmp_path)
    pack = _with_class_b(built[0], tmp_path / "a.pack")
    con = sqlite3.connect(str(pack))
    con.execute("DROP TABLE airspaces")
    con.commit()
    con.close()
    rec = _rep(pack, pyefis_src=src)
    c = _checks(rec)["ACC-001"]
    assert c["status"] == "fail" and c["measured"].startswith("reader did not open the pack")
    assert _acc_blockers(rec) == [f"ACC-001 failed: {c['measured']}"]


def test_acc_001_fails_a_pack_missing_a_metro(built, tmp_path):
    rec = _rep(_with_class_b(built[0], tmp_path / "a.pack", skip=("Atlanta",)),
               pyefis_src=_fake_pyefis(tmp_path))
    c = _checks(rec)["ACC-001"]
    assert c["status"] == "fail"
    assert c["measured"].endswith("empty: Class B sectors within 20 nm of Atlanta (box test)")
    assert len(_acc_blockers(rec)) == 1


def test_acc_001_is_no_longer_exempt_for_airspace(built, tmp_path, monkeypatch):
    monkeypatch.delenv("PYEFIS_SRC_DIR", raising=False)
    monkeypatch.delenv("PYEFIS_TOOLS_DIR", raising=False)
    pack = _pack(built[0], tmp_path / "a.pack")
    # No pyEfis checkout: not-run, with no exemption, so it blocks.
    rec = _rep(pack)
    c = _checks(rec)["ACC-001"]
    assert c["status"] == "not-run" and "not_run_reason" not in c
    assert len(_acc_blockers(rec)) == 1
    # A record written under AIRSP3's exemption no longer clears the gate.
    old = report.build_report(pack, origin="federal", first_edition=True, inputs=FIXTURE_DIR,
                              probe=True, commit="0" * 40)
    acc = _checks(old)["ACC-001"]
    acc.update(not_run_reason="no-reader", exempt="pyEfis has no reader for this kind yet")
    assert len(_acc_blockers(old)) == 1
    assert not any(c.id == "ACC-001" and c.exempt for c in report.catalogue("airspace", is_zip=False))


def _real_pyefis():
    src = report.resolve_pyefis_src()
    if src is None or not (src / "pyefis" / "instruments" / "map" / "airspace_db.py").is_file():
        pytest.skip("no pyEfis checkout with the airspace reader (set PYEFIS_SRC_DIR)")
    pytest.importorskip("numpy")
    return src


def test_acc_001_with_pyefis_s_own_reader(built, tmp_path):
    # Runs only beside a real pyEfis checkout (PYEFIS_SRC_DIR); CI has none.
    src = _real_pyefis()
    good = _with_class_b(built[0], tmp_path / "good.pack")
    assert _checks(_rep(good, pyefis_src=src))["ACC-001"]["status"] == "pass"
    # Planted unreadable packs, through the whole report: no airspaces table
    # (refused at open), and every geometry garbage (opens, draws nothing).
    no_table = _with_class_b(built[0], tmp_path / "no-table.pack")
    garbage = _with_class_b(built[0], tmp_path / "garbage.pack")
    for path, sql in ((no_table, "DROP TABLE airspaces"),
                      (garbage, "UPDATE airspaces SET geometry = 'not geojson'")):
        con = sqlite3.connect(str(path))
        con.execute(sql)
        con.commit()
        con.close()
    c = _checks(_rep(no_table, pyefis_src=src))["ACC-001"]
    assert c["status"] == "fail" and c["measured"].startswith("reader did not open the pack")
    c = _checks(_rep(garbage, pyefis_src=src))["ACC-001"]
    assert c["status"] == "fail" and c["measured"].startswith("opened; 0/5 queries")
    # A truncated pack never gets that far (the report cannot read its
    # pack_meta), and a wrong kind is probed as that kind; the reader
    # refuses both on its own as well.
    truncated = tmp_path / "truncated.pack"
    truncated.write_bytes(good.read_bytes()[:-4096])
    wrong_kind = _with_class_b(built[0], tmp_path / "wrong.pack")
    con = sqlite3.connect(str(wrong_kind))
    con.execute("UPDATE pack_meta SET value = 'water' WHERE key = 'kind'")
    con.commit()
    con.close()
    for bad in (truncated, wrong_kind):
        res = report.run_device_probe("airspace", bad, src)
        assert res["opened"] is False and not res.get("unavailable"), (bad.name, res)


def test_the_gate_and_the_device_probe_register_the_same_kinds():
    # "A probe is registered" has to mean one thing, or the exemption above
    # could outlive the reader it is waiting for.
    from packtools import device_probe
    assert set(report._PROBE_KINDS) == set(device_probe.PROBES)


# --- the source and the pipeline ----------------------------------------------

def test_airspace_conus_is_registered_cyclical_and_federal():
    from packtools.sources import cyclical_sources
    src = SOURCES["airspace-conus"]
    # Implemented on the first-publish approval (AER-4495): the nightly run
    # builds it, after airports-conus, which ASP-004 uses as its reference.
    ids = [s.pack_id for s in cyclical_sources()]
    assert "airspace-conus" in ids
    assert ids.index("airports-conus") < ids.index("airspace-conus")
    assert (src.kind, src.cadence, src.builder, src.origin) == (
        "airspace", "airac", "airspace-cifp", "federal")
    assert src.builder in BUILDERS
    assert src.implemented is True
    assert src.url_for(cycles.airac_cycle(dt.date(2026, 10, 31))).endswith("CIFP_261029.zip")


def _runner(tmp_path, reporter):
    sk, _pub = signing.generate_keypair()

    def fetch(url, work_dir, member=None):
        d = Path(work_dir) / "extracted"
        d.mkdir(parents=True, exist_ok=True)
        shutil.copy(FIXTURE, d / "FAACIFP18")
        return d
    return CyclicalRunner(reporter=reporter, store=LocalStore(tmp_path / "r2"), secret=sk,
                          work_dir=tmp_path / "work", fetcher=fetch, guard=NULL_GUARD,
                          url_base="https://example.invalid/packs", today=dt.date(2026, 10, 31))


def test_the_pipeline_passes_the_source_origin_to_the_gate(tmp_path):
    seen = []

    def capture(path, **kw):
        seen.append(kw.get("origin"))
        return standin_reporter(path, **kw)
    runner = _runner(tmp_path, capture)
    runner.run([dataclasses.replace(SOURCES["airspace-conus"], implemented=True)])
    assert seen == ["federal", "federal"]       # current and next cycle


def test_the_real_gate_refuses_airspace_conus_without_its_airports_reference(tmp_path):
    runner = _runner(tmp_path, report.build_report)
    with pytest.raises(PipelineFailure, match="ASP-004 is blocking and did not run"):
        runner.run([SOURCES["airspace-conus"]])
    rec = json.loads((tmp_path / "work" / "reports" /
                      "airspace-conus-2611.rejected.json").read_text())
    assert rec["origin"] == "federal"
    assert {c["id"]: c["status"] for c in rec["checks"]
            if c["id"].startswith("ASP")} == {"ASP-001": "pass", "ASP-002": "pass",
                                              "ASP-003": "pass", "ASP-004": "not-run"}
    # No airports-conus 2611 in this store, so no NASR reference: blocking.
    asp4 = _checks(rec)["ASP-004"]
    assert asp4["not_run_reason"] == "no-airports"
    assert any(b.startswith("ASP-004 is blocking") for b in report.publish_blockers(rec))


# --- ASP-004: position against the source and NASR (AER-7408) ------------------

from packtools import packmeta  # noqa: E402
from packtools.manifest import Manifest, PackEntry  # noqa: E402
from tests import asp_mutations  # noqa: E402

#: NASR reference points (airports-conus 2612) for the fixture's Class
#: B/C/D airspaces. PAEI (Eielson) is EIL in NASR, which no id rule maps.
FIXTURE_AIRPORTS = [
    ("02235.", "SBA", 34.42619166, -119.84149277, "CA"),
    ("01818.", "LAX", 33.94249638, -118.40804861, "CA"),
    ("19136.", "OKC", 35.39307277, -97.60076555, "OK"),
    ("07825.", "BGR", 44.80744444, -68.82813888, "ME"),
    ("50217.", "EIL", 64.66563972, -147.10143027, "AK"),
    # Allentown, PA: PABI/PABE must never strip to an Allentown-like id.
    ("1", "AEI", 40.65, -75.44, "PA"),
]
KBGR = "cifp-UC-K6-A-KBGR"


def _apt_pack(path, rows=FIXTURE_AIRPORTS, cycle="2611"):
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE airports (site_no TEXT PRIMARY KEY, icao TEXT NOT NULL, "
                "name TEXT, lat REAL, lon REAL, elev_ft REAL, state TEXT)")
    con.executemany("INSERT INTO airports VALUES (?, ?, 'x', ?, ?, 0, ?)", rows)
    con.commit()
    con.close()
    embed_sqlite(path, PackMeta(id="airports-conus", kind="navdata", cycle=cycle,
                                effective="2026-10-29", expires="2026-11-26",
                                attribution="FAA NASR (public domain)",
                                license="LicenseRef-us-public-domain"))
    return Path(path)


@pytest.fixture
def only_kbgr(monkeypatch):
    """The real KBGR exception alone: the fixture holds none of the other
    declared airspaces, and an absent one warns (tested below). The full
    table passes on the 2612 build (docs/pack_report.md)."""
    monkeypatch.setattr(report, "ASP_ARP_EXCEPTIONS",
                        {KBGR: report.ASP_ARP_EXCEPTIONS[KBGR]})


def _asp4(pack, apts, **kw):
    rec = report.build_report(pack, origin="federal", first_edition=True,
                              inputs=kw.pop("inputs", FIXTURE_DIR), airports=apts,
                              probe=False, commit="0" * 40, **kw)
    return _checks(rec)["ASP-004"], rec


def test_asp_004_passes_on_the_real_fixture_with_kbgr_declared(built, tmp_path, only_kbgr):
    c, rec = _asp4(_pack(built[0], tmp_path / "a.pack"), _apt_pack(tmp_path / "apt.pack"))
    assert c["status"] == "pass", c["measured"]
    assert c["blocking"] is True
    m = rec["metrics"]["ASP-004"]
    assert m["off_source_count"] == 0 and m["worst_within_tolerance_nm"] <= ARC_TOLERANCE_NM
    assert (m["checked_rows"], m["unchecked_count"], m["unbuilt_count"]) == (len(built[1]), 0, 0)
    assert m["uc_outside_envelope"] == [] and m["airport_outside"] == []
    assert m["excused"] == [KBGR] and m["stale_exceptions"] == []
    assert m["declared_exceptions"][KBGR]["remove"]          # each says when it goes
    # PAEI is unmatched, not matched to Allentown's "AEI".
    assert m["unmatched"] == ["cifp-UC-PA-Z-PAEI"]
    assert (m["airport_matched"], m["airport_inside"]) == (4, 3)
    assert "1 declared exceptions (KBGR)" in c["measured"]


@pytest.mark.parametrize("name", list(asp_mutations.MUTATIONS))
def test_asp_004_fails_on_each_whole_pack_mutation(built, tmp_path, only_kbgr, name):
    pack = _pack(built[0], tmp_path / "a.pack")
    assert asp_mutations.MUTATIONS[name](pack) == len(built[1])
    c, rec = _asp4(pack, _apt_pack(tmp_path / "apt.pack"))
    assert c["status"] == "fail", c["measured"]
    assert any(b.startswith("ASP-004 failed") for b in report.publish_blockers(rec))
    m = rec["metrics"]["ASP-004"]
    assert m["off_source_count"] > 0
    if name.startswith("every longitude"):
        assert m["uc_outside_envelope"] and len(m["airport_outside"]) == 3


def test_asp_004_fails_when_one_airspace_moves_6_nm(built, tmp_path, only_kbgr):
    pack = _pack(built[0], tmp_path / "a.pack")
    assert asp_mutations.shift_one_airspace(pack, "cifp-UC-K2-A-KSBA") == 2
    c, rec = _asp4(pack, _apt_pack(tmp_path / "apt.pack"))
    assert c["status"] == "fail"
    off = dict(rec["metrics"]["ASP-004"]["off_source"])
    assert set(off) == {"cifp-UC-K2-A-KSBA-A", "cifp-UC-K2-A-KSBA-B"}
    assert off["cifp-UC-K2-A-KSBA-A"] == pytest.approx(6.0, abs=0.05)


def test_asp_004_catches_a_6_nm_shift_of_a_sector_with_no_airport(built, tmp_path, only_kbgr):
    """Special-use airspace has no airport to check: the source vertices
    alone have to catch it."""
    pack = _pack(built[0], tmp_path / "a.pack")
    assert asp_mutations.shift_one_airspace(pack, "cifp-UR-K2-R-2508") >= 1
    c, rec = _asp4(pack, _apt_pack(tmp_path / "apt.pack"))
    assert c["status"] == "fail"
    assert {r for r, _d in rec["metrics"]["ASP-004"]["off_source"]} == {
        r for r in built[1] if r.startswith("cifp-UR-K2-R-2508-")}


def test_asp_004_fails_a_renamed_and_moved_row_it_cannot_match(built, tmp_path, only_kbgr):
    """QA's case on #310: a row whose id matches no source sector was never
    looked at, so it could be moved anywhere and ASP-001..004 all passed."""
    pack = _pack(built[0], tmp_path / "a.pack")
    asp_mutations.shift_one_airspace(pack, "cifp-UR-K2-R-2508", degrees=0.5)
    asp_mutations.rename_row(pack, "cifp-UR-K2-R-2508-A")
    c, rec = _asp4(pack, _apt_pack(tmp_path / "apt.pack"))
    assert c["status"] == "fail"
    m = rec["metrics"]["ASP-004"]
    assert m["unchecked_rows"] == ["cifp-UR-K2-R-2508-A "]
    assert m["unbuilt_sectors"] == ["cifp-UR-K2-R-2508-A"]
    assert c["measured"].startswith(f"checked {len(built[1]) - 1} of {len(built[1])} rows")
    assert any(b.startswith("ASP-004 failed") for b in report.publish_blockers(rec))


def test_asp_004_fails_a_renamed_row_as_unchecked(built, tmp_path, only_kbgr):
    pack = _pack(built[0], tmp_path / "a.pack")
    asp_mutations.rename_row(pack, "cifp-UC-K2-T-KLAX-D", "X")
    c, rec = _asp4(pack, _apt_pack(tmp_path / "apt.pack"))
    assert c["status"] == "fail"
    assert rec["metrics"]["ASP-004"]["off_source_count"] == 0
    assert "rows matching no source sector (not checked): 'cifp-UC-K2-T-KLAX-DX'" in c["measured"]
    assert "source sectors with no row: cifp-UC-K2-T-KLAX-D" in c["measured"]


def test_asp_004_fails_a_source_sector_with_no_row(built, tmp_path, only_kbgr):
    pack = _pack(built[0], tmp_path / "a.pack")
    con = sqlite3.connect(str(pack))
    con.execute("DELETE FROM airspaces WHERE id = 'cifp-UR-PA-M-DELTA2-A'")
    con.commit()
    con.close()
    c, rec = _asp4(pack, _apt_pack(tmp_path / "apt.pack"))
    assert c["status"] == "fail"
    m = rec["metrics"]["ASP-004"]
    assert (m["unbuilt_count"], m["unchecked_count"]) == (1, 0)


def test_asp_004_catches_a_decoder_sign_error_the_source_shares(built, tmp_path, only_kbgr,
                                                                monkeypatch):
    """A coordinate decoder that flips longitude moves the source vertices
    and the ring together, so the vertex test passes; the envelope and the
    NASR airports catch it."""
    import packtools.build.airspace_cifp as asp
    real = asp.iter_sectors

    def flipped(path):
        for recs in real(path):
            yield [dataclasses.replace(
                r, lon=None if r.lon is None else -r.lon,
                arc_origin_lon=None if r.arc_origin_lon is None else -r.arc_origin_lon)
                for r in recs]
    pack = _pack(built[0], tmp_path / "a.pack")
    asp_mutations.flip_longitude_sign(pack)
    monkeypatch.setattr(asp, "iter_sectors", flipped)
    c, rec = _asp4(pack, _apt_pack(tmp_path / "apt.pack"))
    m = rec["metrics"]["ASP-004"]
    assert m["off_source_count"] == 0
    assert c["status"] == "fail" and m["uc_outside_envelope"] and m["airport_outside"]


def test_asp_004_fails_an_undeclared_airport_outside(built, tmp_path, monkeypatch):
    monkeypatch.setattr(report, "ASP_ARP_EXCEPTIONS", {})
    c, rec = _asp4(_pack(built[0], tmp_path / "a.pack"), _apt_pack(tmp_path / "apt.pack"))
    assert c["status"] == "fail"
    assert rec["metrics"]["ASP-004"]["airport_outside"] == [KBGR]
    assert "airport outside: cifp-UC-K6-A-KBGR" in c["measured"]


def test_asp_004_warns_on_a_stale_exception_until_a_person_notes_it(built, tmp_path,
                                                                    monkeypatch):
    # The real table on the fixture: every declared airspace but KBGR is absent.
    c, rec = _asp4(_pack(built[0], tmp_path / "a.pack"), _apt_pack(tmp_path / "apt.pack"))
    assert c["status"] == "warn"
    stale = rec["metrics"]["ASP-004"]["stale_exceptions"]
    assert "cifp-UC-K2-Z-KINS (no such airspace)" in stale and len(stale) == 8
    assert "note" not in c
    assert any(b.startswith("ASP-004 warns with no build note")
               for b in report.publish_blockers(rec))
    # An airport found inside its declared airspace again warns too.
    monkeypatch.setattr(report, "ASP_ARP_EXCEPTIONS", {
        KBGR: report.ASP_ARP_EXCEPTIONS[KBGR], "cifp-UC-K2-A-KSBA": ("test", "test")})
    c, rec = _asp4(_pack(built[0], tmp_path / "b.pack"), _apt_pack(tmp_path / "apt2.pack"))
    assert c["status"] == "warn"
    assert rec["metrics"]["ASP-004"]["stale_exceptions"] == [
        "cifp-UC-K2-A-KSBA (airport now inside)"]


def test_asp_004_fails_when_the_airports_pack_stops_matching(built, tmp_path, only_kbgr):
    """An airports pack keyed by ICAO id instead of location id matches
    nothing; "inside" over no airports must not pass."""
    rows = [(s, "K" + i, la, lo, st) for s, i, la, lo, st in FIXTURE_AIRPORTS]
    c, rec = _asp4(_pack(built[0], tmp_path / "a.pack"), _apt_pack(tmp_path / "apt.pack", rows))
    assert c["status"] == "fail"
    assert "0% of CONUS Class B/C/D airspaces matched" in c["measured"]


def test_asp_004_does_not_run_without_its_references_and_blocks(built, tmp_path):
    pack = _pack(built[0], tmp_path / "a.pack")
    c, rec = _asp4(pack, None)
    assert c["not_run_reason"] == "no-airports" and "exempt" not in c
    assert any(b.startswith("ASP-004 is blocking") for b in report.publish_blockers(rec))
    rec = report.build_report(pack, origin="federal", first_edition=True, probe=False,
                              airports=_apt_pack(tmp_path / "apt.pack"), commit="0" * 40)
    assert _checks(rec)["ASP-004"]["not_run_reason"] == "no-inputs"


def test_the_pipeline_gives_the_airspace_gate_the_same_cycle_airports_pack(tmp_path,
                                                                          only_kbgr):
    """airports-conus precedes airspace-conus in SOURCES; the airspace gate
    gets this run's airports-conus of the same cycle, checked against the
    manifest entry, and ASP-004 runs on it."""
    seen = []

    def build_airports(src, out):
        out.unlink(missing_ok=True)
        return _apt_pack(out)

    def reporter(path, **kw):
        if packmeta.read(path).kind == "navdata":
            return standin_reporter(path, **kw)
        seen.append(kw.get("airports"))
        return report.build_report(path, **dict(kw, pyefis_src=fake))
    fake = _fake_pyefis(tmp_path, _FAKE_AIRSPACE_DB_ANSWERS)
    runner = _runner(tmp_path, reporter)
    runner.builders = {**BUILDERS, "airports": build_airports}
    m = runner.run([dataclasses.replace(SOURCES["airports-conus"], implemented=True),
                    SOURCES["airspace-conus"]])
    assert [p.name for p in seen] == ["airports-conus-2611.reference.pack",
                                      "airports-conus-2612.reference.pack"]
    rec = json.loads((tmp_path / "work" / "reports" /
                      "airspace-conus-2611.report.json").read_text())
    c = _checks(rec)["ASP-004"]
    assert c["status"] == "pass", c["measured"]
    assert rec["metrics"]["ASP-004"]["airports"] == "airports-conus 2611"
    # The kind is gated and the fixture clears it: this is what the nightly
    # run would do once implemented flips (it is passed in by hand here).
    assert report.publish_blockers(rec) == []
    assert {(p.id, p.cycle) for p in m.packs if p.kind == "airspace"} == {
        ("airspace-conus", "2611"), ("airspace-conus", "2612")}


def test_the_pipeline_refuses_a_reference_that_does_not_match_its_manifest_entry(tmp_path):
    runner = _runner(tmp_path, report.build_report)
    apt = _apt_pack(tmp_path / "apt.pack")
    man = Manifest(generated="2026-10-31T00:00:00Z", packs=[PackEntry.from_pack(
        apt, packmeta.read(apt), url="https://example.invalid/packs/airports-conus-2611.pack")])
    work = tmp_path / "w"
    work.mkdir()
    c = cycles.airac_cycle(dt.date(2026, 10, 31))
    assert runner._reference_airports(man, c, work) is None          # not in the store
    (tmp_path / "other.pack").write_bytes(apt.read_bytes() + b"x")
    runner.store.put_file("packs/airports-conus-2611.pack", tmp_path / "other.pack")
    assert runner._reference_airports(man, c, work) is None          # wrong bytes
    runner.store.put_file("packs/airports-conus-2611.pack", apt)
    assert runner._reference_airports(man, c, work).name == "airports-conus-2611.reference.pack"
