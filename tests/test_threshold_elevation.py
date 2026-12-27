# SPDX-License-Identifier: Apache-2.0
"""The runway's Landing Threshold Elevation on the procedures pack's runway
legs (AER-9164, VNAV2b).

The golden records are real CIFP records in the shared fixture
(tests/fixtures/cifp/FAACIFP18). KSSF's ``PG`` RW28 record codes the
threshold at 565 ft and a 40 ft TCH; R28's missed approach point leg to RW28
codes 605 ft and -3.00 degrees, and its FAS block a 40 ft TCH. So the
altitude less the elevation is the approach's TCH, which places the GPIP.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from packtools import arinc424 as a
from packtools import packmeta
from packtools.build.procedures import ProceduresBuildError, build_procedures

FIXTURE = Path(__file__).parent / "fixtures" / "cifp" / "FAACIFP18"

#: Landing Threshold Elevation, cols 67-71 of a ``PG`` record.
_ELEV = slice(66, 71)


def _fixture_lines() -> list[str]:
    return FIXTURE.read_text(encoding="latin-1").splitlines()


def _with_elevation(lines: list[str], airport: str, runway: str, raw: str) -> list[str]:
    out, hit = [], 0
    for ln in lines:
        if (len(ln) == 132 and ln[4] == "P" and ln[12] == "G"
                and ln[6:10].strip() == airport and ln[13:18].strip() == runway):
            ln = ln[:_ELEV.start] + raw + ln[_ELEV.stop:]
            hit += 1
        out.append(ln)
    assert hit == 1
    return out


def _build(tmp_path: Path, lines: list[str]) -> Path:
    d = tmp_path / "in"
    d.mkdir()
    (d / "FAACIFP18").write_text("\n".join(lines) + "\n", encoding="latin-1")
    return build_procedures(d, tmp_path / "p.pack")


def _runway_leg(pack: Path, airport: str, ident: str, fix: str):
    con = sqlite3.connect(str(pack))
    try:
        return con.execute(
            "SELECT l.alt1_ft, l.vertical_angle_deg, l.threshold_elev_ft FROM legs l "
            "JOIN transitions t ON t.id = l.transition_id "
            "JOIN procedures p ON p.id = t.proc_id "
            "WHERE p.airport = ? AND p.ident = ? AND l.fix_id = ? AND t.ident IS NULL",
            (airport, ident, fix)).fetchone()
    finally:
        con.close()


# --- decode (5.68) -------------------------------------------------------------

@pytest.mark.parametrize("raw, ft", [
    ("00565", 565), ("05316", 5316), ("00000", 0), ("-0001", -1), ("-0185", -185),
    ("     ", None)])
def test_decode_threshold_elevation(raw, ft):
    assert a._decode_threshold_elevation(raw) == ft


@pytest.mark.parametrize("raw", ["565  ", "+0565", "UNKNN", "0056 ", "--001", " 0565"])
def test_decode_threshold_elevation_refuses_what_it_cannot_read(raw):
    with pytest.raises(ValueError, match="landing threshold elevation"):
        a._decode_threshold_elevation(raw)


def test_threshold_index_reads_every_runway_in_the_fixture():
    assert a.build_threshold_index(FIXTURE) == {
        ("KABQ", "RW21"): 5316, ("KSBA", "RW07"): 11, ("KANB", "RW05"): 595,
        ("KSSF", "RW28"): 565, ("PAMR", "RW08"): 131}


# --- the pack ------------------------------------------------------------------

@pytest.fixture(scope="module")
def pack(tmp_path_factory) -> Path:
    tmp = tmp_path_factory.mktemp("thr")
    return _build(tmp, _fixture_lines())


def test_kssf_r28_runway_leg_carries_the_threshold_elevation(pack):
    alt, angle, elev = _runway_leg(pack, "KSSF", "R28", "RW28")
    assert (alt, angle, elev) == (605, -3.00, 565)
    con = sqlite3.connect(str(pack))
    try:
        fas = con.execute(
            "SELECT tch, tch_units FROM fas_blocks WHERE airport = 'KSSF' "
            "AND approach_ident = 'R28'").fetchone()
    finally:
        con.close()
    # The approach's own TCH, which the PG record's TCH field need not be.
    assert fas == (40.0, "F")
    assert alt - elev == fas[0]


def test_pamr_r08y_runway_leg_carries_its_elevation(pack):
    assert _runway_leg(pack, "PAMR", "R08-Y", "RW08") == (174, -3.75, 131)


def test_a_missed_approach_point_short_of_the_runway_carries_none(pack):
    """PAMR R08-Z (LP) ends at the waypoint JIGBO, not RW08: there is no
    runway leg, so the GPIP is not placed and the engine falls back."""
    assert _runway_leg(pack, "PAMR", "R08-Z", "RW08") is None
    alt, angle, elev = _runway_leg(pack, "PAMR", "R08-Z", "JIGBO")
    assert (alt, angle, elev) == (469, -3.75, None)


def test_only_runway_legs_carry_it(pack):
    con = sqlite3.connect(str(pack))
    try:
        rows = con.execute(
            "SELECT fix_type, COUNT(*), COUNT(threshold_elev_ft) FROM legs "
            "GROUP BY fix_type").fetchall()
    finally:
        con.close()
    by_type = {t: (n, set_) for t, n, set_ in rows}
    n_rwy, set_rwy = by_type.pop("runway")
    assert n_rwy > 0 and set_rwy == n_rwy
    assert all(set_ == 0 for _, set_ in by_type.values()), by_type


def test_a_blank_elevation_is_stored_as_null(tmp_path):
    lines = _with_elevation(_fixture_lines(), "KSSF", "RW28", "     ")
    pack = _build(tmp_path, lines)
    alt, angle, elev = _runway_leg(pack, "KSSF", "R28", "RW28")
    assert (alt, angle, elev) == (605, -3.00, None)
    # The other runways are untouched.
    assert _runway_leg(pack, "PAMR", "R08-Y", "RW08")[2] == 131


def test_a_negative_elevation_is_stored_signed(tmp_path):
    pack = _build(tmp_path, _with_elevation(_fixture_lines(), "KSSF", "RW28", "-0145"))
    assert _runway_leg(pack, "KSSF", "R28", "RW28")[2] == -145


def test_an_unreadable_elevation_stops_the_build(tmp_path):
    lines = _with_elevation(_fixture_lines(), "KSSF", "RW28", "UNKNN")
    with pytest.raises(ProceduresBuildError, match="KSSF RW28.*landing threshold elevation"):
        _build(tmp_path, lines)


def test_the_column_does_not_move_schema_version(pack, tmp_path):
    """Readers select by name; a pack built before the column has the same
    table set and schema_version, and is still recognised."""
    assert packmeta.detect_procedures_schema_version(pack) == 5
    old = tmp_path / "old.pack"
    old.write_bytes(pack.read_bytes())
    con = sqlite3.connect(str(old))
    try:
        cols = [r[1] for r in con.execute("PRAGMA table_info(legs)")
                if r[1] != "threshold_elev_ft"]
        con.executescript(
            f"CREATE TABLE legs_old AS SELECT {', '.join(cols)} FROM legs; "
            "DROP TABLE legs; ALTER TABLE legs_old RENAME TO legs;")
        assert "threshold_elev_ft" not in {
            r[1] for r in con.execute("PRAGMA table_info(legs)")}
    finally:
        con.close()
    assert packmeta.detect_procedures_schema_version(old) == 5
