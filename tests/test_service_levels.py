# SPDX-License-Identifier: Apache-2.0
"""The approach's coded vertical angle and its levels of service in the
procedures pack (AER-9154, VNAV2b).

The golden records are real CIFP records in the shared fixture
(tests/fixtures/cifp/FAACIFP18). Their ``W`` continuations: KSSF R28
authorizes LPV, LNAV/VNAV and LNAV; PAMR R08-Y LPV and LNAV, with LNAV/VNAV
coded ``N``; PAMR R08-Z LP and LNAV, LNAV/VNAV ``N``; KABQ H21-Y (an
RNAV (RNP) approach) leaves every slot blank. Their final legs code -3.00 and
-3.75 degree angles, and 09J VOR-A's missed approach point codes `` 000``.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from packtools import arinc424 as a
from packtools.build.procedures import ProceduresBuildError, build_procedures

FIXTURE = Path(__file__).parent / "fixtures" / "cifp" / "FAACIFP18"


def _fixture_lines() -> list[str]:
    return FIXTURE.read_text(encoding="latin-1").splitlines()


def _w_record(airport: str, ident: str) -> str:
    return next(ln for ln in _fixture_lines()
                if len(ln) == 132 and ln[4] == "P" and ln[12] == "F" and ln[39] == "W"
                and ln[6:10].strip() == airport and ln[13:19].strip() == ident)


def _with_slot(line: str, slot: int, text: str) -> str:
    at = 40 + 11 * slot
    return line[:at] + text.ljust(11) + line[at + 11:]


def _build(tmp_path: Path, lines: list[str]) -> Path:
    d = tmp_path / "in"
    d.mkdir()
    (d / "FAACIFP18").write_text("\n".join(lines) + "\n", encoding="latin-1")
    return build_procedures(d, tmp_path / "p.pack")


# --- vertical angle (5.70) ----------------------------------------------------

@pytest.mark.parametrize("raw, deg", [
    ("-300", -3.00), ("-375", -3.75), ("-891", -8.91), (" 000", 0.0), ("    ", None)])
def test_decode_vertical_angle(raw, deg):
    assert a._decode_vertical_angle(raw) == deg


@pytest.mark.parametrize("raw", ["300 ", "-3.0", "UNKN", "+300"])
def test_decode_vertical_angle_refuses_what_it_cannot_read(raw):
    with pytest.raises(ValueError, match="vertical angle"):
        a._decode_vertical_angle(raw)


def test_iter_procedure_legs_carries_the_vertical_angle():
    legs = {(lg.airport, lg.proc_ident, lg.transition, lg.seq): lg.vertical_angle_deg
            for lg in a.iter_procedure_legs(FIXTURE, a.build_fix_index(FIXTURE))}
    assert legs[("KSSF", "R28", None, 21)] == -3.00
    assert legs[("KSSF", "R28", None, 30)] == -3.00
    assert legs[("PAMR", "R08-Y", None, 30)] == -3.75
    assert legs[("09J", "VOR-A", None, 30)] == 0.0
    assert legs[("KSSF", "R28", None, 20)] is None


# --- levels of service (5.275 / 5.276) ----------------------------------------

def test_iter_service_levels_golden_approaches():
    got = {(r.airport, r.proc_ident): r.levels for r in a.iter_service_levels(FIXTURE)}
    assert got == {
        ("KSSF", "R28"): [("LPV", True), ("LNAV/VNAV", True), ("LNAV", True)],
        ("PAMR", "R08-Y"): [("LPV", True), ("LNAV/VNAV", False), ("LNAV", True)],
        ("PAMR", "R08-Z"): [("LP", True), ("LNAV/VNAV", False), ("LNAV", True)],
        ("KABQ", "H21-Y"): [],
    }


def test_a_nameless_n_in_the_first_slot_is_not_recorded():
    # Slot 1 is LPV or LP, so "N" with no name there cannot be placed.
    line = _with_slot(_w_record("KSSF", "R28"), 0, "N")
    assert a._decode_service_levels(line) == [("LNAV/VNAV", True), ("LNAV", True)]


def test_a_nameless_n_in_the_lnav_slot_is_lnav_not_authorized():
    line = _with_slot(_w_record("KSSF", "R28"), 2, "N")
    assert a._decode_service_levels(line)[-1] == ("LNAV", False)


@pytest.mark.parametrize("slot, text, why", [
    (0, "ALNAV", "unexpected level 'LNAV'"),
    (1, "AGLS", "unexpected level 'GLS'"),
    (3, "ALNAV", "unexpected level 'LNAV'"),
    (2, "A", "authorized with no level named"),
    (2, " LNAV", "authorized ' '"),
    (1, "XLNAV/VNAV", "authorized 'X'"),
])
def test_a_slot_outside_the_layout_raises(slot, text, why):
    line = _with_slot(_w_record("KSSF", "R28"), slot, text)
    with pytest.raises(ValueError, match=why):
        a._decode_service_levels(line)


# --- the pack -----------------------------------------------------------------

def test_pack_stores_the_levels_of_service(tmp_path):
    out = _build(tmp_path, _fixture_lines())
    con = sqlite3.connect(out)
    try:
        rows = con.execute(
            "SELECT p.airport, p.ident, s.level, s.authorized FROM service_levels s "
            "JOIN procedures p ON p.id = s.proc_id ORDER BY p.airport, p.ident, s.rowid"
        ).fetchall()
    finally:
        con.close()
    assert rows == [
        ("KSSF", "R28", "LPV", 1), ("KSSF", "R28", "LNAV/VNAV", 1), ("KSSF", "R28", "LNAV", 1),
        ("PAMR", "R08-Y", "LPV", 1), ("PAMR", "R08-Y", "LNAV/VNAV", 0),
        ("PAMR", "R08-Y", "LNAV", 1),
        ("PAMR", "R08-Z", "LP", 1), ("PAMR", "R08-Z", "LNAV/VNAV", 0),
        ("PAMR", "R08-Z", "LNAV", 1),
    ]


def test_pack_stores_the_vertical_angle(tmp_path):
    out = _build(tmp_path, _fixture_lines())
    con = sqlite3.connect(out)
    try:
        got = dict(con.execute(
            "SELECT l.fix_id, l.vertical_angle_deg FROM legs l "
            "JOIN transitions t ON t.id = l.transition_id "
            "JOIN procedures p ON p.id = t.proc_id "
            "WHERE p.airport = 'PAMR' AND p.ident = 'R08-Y' AND t.role = 'common'"))
        coded = con.execute(
            "SELECT COUNT(*) FROM legs WHERE vertical_angle_deg IS NOT NULL").fetchone()[0]
    finally:
        con.close()
    assert got["RW08"] == -3.75
    assert got["WOLGI"] is None
    assert coded == 9   # every coded angle in the fixture, and nothing invented


def test_build_refuses_an_unreadable_vertical_angle(tmp_path):
    lines = _fixture_lines()
    i = next(i for i, ln in enumerate(lines)
             if len(ln) == 132 and ln[6:10] == "KSSF" and ln[13:19].strip() == "R28"
             and ln[26:29] == "030" and ln[38] in "01")
    lines[i] = lines[i][:102] + "-3.0" + lines[i][106:]
    with pytest.raises(ProceduresBuildError, match=r"KSSF R28 seq 030: unreadable vertical angle"):
        _build(tmp_path, lines)


def test_build_refuses_a_level_it_does_not_know(tmp_path):
    w = _w_record("KSSF", "R28")
    lines = [_with_slot(w, 1, "AGLS") if ln == w else ln for ln in _fixture_lines()]
    with pytest.raises(ProceduresBuildError, match="KSSF R28: level-of-service slot 2"):
        _build(tmp_path, lines)


def test_build_refuses_levels_for_an_approach_with_no_legs(tmp_path):
    w = _w_record("KSSF", "R28")
    stray = w[:13] + "R10   " + w[19:]
    with pytest.raises(ProceduresBuildError, match="KSSF R10, which has no approach legs"):
        _build(tmp_path, _fixture_lines() + [stray])


def test_build_refuses_an_empty_service_levels_table(tmp_path):
    lines = [ln for ln in _fixture_lines()
             if not (len(ln) == 132 and ln[4] == "P" and ln[12] == "F" and ln[39] == "W"
                     and ln[38] not in "01")]
    with pytest.raises(ProceduresBuildError, match="empty service_levels table"):
        _build(tmp_path, lines)
