# SPDX-License-Identifier: Apache-2.0
"""The magnetic variation the procedures pack's courses were charted in
(CRSVAR1, docs/course_variation.md).

Every record below is copied verbatim from FAA CIFP cycle 2613
(``CIFP_261224.zip``). No FAA cycle in hand (2605, 2611, 2612, 2613, 2701)
codes a blank or true-referenced variation on a ``PA``, ``PI`` or ``D``
record, so the blank and ``T`` cases are those real records with the one
field blanked or recoded, and are named as such.

KHKY is the flight that found it: its ILS RWY 24 final, TAWBA to RW24,
codes 241.0 magnetic along a line whose true course is 235.3, so it was
charted at 5.7 W. The airport record and the localizer both read W0060;
the 2027.0 model reads 7.8 W. KTLH's VOR RWY 18 is the VOR case: the
course follows SEMINOLE's station declination (E0020), not the airport's
W0050.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from packtools import arinc424 as a
from packtools import packmeta
from packtools.build.procedures import ProceduresBuildError, build_procedures

FIXTURE = Path(__file__).parent / "fixtures" / "cifp" / "FAACIFP18"

# --- real records, CIFP 2613 ---------------------------------------------------
KHKY_PA = ("SUSAP KHKYK7AHKY     0     064YHN35442812W081232238W006001190         "
           "1800018000C    MNAR    HICKORY RGNL                  119052010")
KAST_PA = ("SUSAP KASTK1AAST     0     057YHN46092872W123524305E015000015         "
           "1800018000C    MNAR    ASTORIA RGNL                  245512401")
KFNT_PA = ("SUSAP KFNTK5AFNT     0     078YHN42575567W083444106W006000782         "
           "1800018000C    MNAR    BISHOP INTL                   936252307")
KHKY_PI = ("SUSAP KHKYK7IIHKY1   010870RW24 N35440028W0812400402414N35443196W0812255621013 "
           "11980540300W00605301173                     119722110")
PABE_PI = ("SCANP PABEPAIIBET1   011150RW19RN60460657W1615047081925N60470649W1614945101306 "
           "08980510300E01105200106                     059311707")
GSO_D = ("SUSAD        GSO   K7011620VTHW N36024450W079583494    N36024450W079583494"
         "W0030009082     NARGREENSBORO                    253572609")
ADK_D = ("SCAND        ADK   PA011400 DUW                    ADK N51521587W176402739"
         "E0070003291     NARMOUNT MOFFETT                 002422105")

#: KHKY ILS RWY 24's final route and KTLH VOR RWY 18's, with every record
#: they name, to add to the shared fixture for a build.
EXTRA = """\
SUSAD        BZM   K7011375VDLW N35520787W081142590    N35520787W081142590W0060018801     NARBARRETTS MOUNTAIN             250762609
SUSAD        SZW   K7011750VTHW N30332242W084222619    N30332242W084222619E0020001782     NARSEMINOLE                      258922609
SUSAP KHKYK7AHKY     0     064YHN35442812W081232238W006001190         1800018000C    MNAR    HICKORY RGNL                  119052010
SUSAP KHKYK7CMIRTY K70    R     N35492817W081141707                       W0078     NAR           MIRTY                    119092401
SUSAP KHKYK7CTAWBA K70    W     N35471167W081182025                       W0078     NAR           TAWBA                    119122403
SUSAP KHKYK7FI24   I      010MIRTYK7PC0E  I    IF IHKYK7      06140096        PI  J 034000270018000                 0 NS   119221406
SUSAP KHKYK7FI24   I      020TAWBAK7PC0E  F    CF IHKYK7      0614005624100040PI  H 0270002640        -300HK    K7PN0 NS   119232401
SUSAP KHKYK7FI24   I      030RW24 K7PG0GY M    CF IHKYK7      0614001224100044PI    01243             -300          0 NS   119241406
SUSAP KHKYK7FI24   I      040         0  M     CA                     2414        + 01700                           0 NS   119251406
SUSAP KHKYK7FI24   I      050         0    R   VIY                    3400                                          0 NS   119261406
SUSAP KHKYK7FI24   I      060BZM  K7D 0VY  R   CFYBZM K7      0000000009400160D   + 04000                           0 NS   119271406
SUSAP KHKYK7FI24   I      070BZM  K7D 0VE  L   HM                     1830T010    + 04000                           0 NS   119281406
SUSAP KHKYK7GRW24    0064012410 N35444194W081224642         +0330301190000053150IIHKY1                                     119712110
SUSAP KHKYK7IIHKY1   010870RW24 N35440028W0812400402414N35443196W0812255621013 11980540300W00605301173                     119722110
SUSAP KTLHK7ATLH     0     080YHN30234832W084210313W005000083         1800018000C    MNAR    TALLAHASSEE INTL              316611813
SUSAP KTLHK7CWAPIM K70    R     N30264710W084214508                       W0053     NAR           WAPIM                    316832605
SUSAP KTLHK7FS18   S      020SZW  K7D 0V  F    IF SZW K7      00000000        D   + 03000     18000       SZW   K7D 0 NS   317821612
SUSAP KTLHK7FS18   S      021WAPIMK7PC0E S     CF SZW K7      1729006617290066D   + 00780             -313          0 NS   317831612
SUSAP KTLHK7FS18   S      030RW18 K7PG0GY M    CF SZW K7      1728008617290020D     00128             -313          0 NS   317841612
SUSAP KTLHK7FS18   S      040         0  M     CA                     1729        + 01500                           0 NS   317851612
SUSAP KTLHK7FS18   S      050SZW  K7D 0VY  R   DF                                 + 03000                           0 NS   317861612
SUSAP KTLHK7FS18   S      060SZW  K7D 0VE  R   HM                     1729T010    + 03000                           0 NS   317871612
SUSAP KTLHK7GRW18    0070001840 N30244494W084213234         -0002400083000055150R                                          317991909
""".splitlines()


def _set(line: str, at: slice, raw: str) -> str:
    assert len(raw) == at.stop - at.start
    return line[:at.start] + raw + line[at.stop:]


def _file(tmp_path: Path, lines: list[str]) -> Path:
    p = tmp_path / "FAACIFP18"
    p.write_text("\n".join(lines) + "\n", encoding="latin-1")
    return p


def test_the_records_are_full_length():
    for ln in [KHKY_PA, KAST_PA, KFNT_PA, KHKY_PI, PABE_PI, GSO_D, ADK_D, *EXTRA]:
        assert len(ln) == a.RECORD_LENGTH, ln


# --- decode (5.39 / 5.66) ------------------------------------------------------

@pytest.mark.parametrize("raw, deg", [
    ("W0060", 6.0), ("E0150", -15.0), ("W0057", 5.7), ("E0000", 0.0), ("W0000", 0.0),
    ("     ", None), ("T0000", None), ("G0000", None)])
def test_decode_variation_is_positive_west(raw, deg):
    got = a._decode_variation(raw)
    assert got == deg
    if deg == 0.0:
        assert str(got) == "0.0"   # never -0.0


@pytest.mark.parametrize("raw", ["W006 ", "06.0W", "X0060", "w0060", "W 060", "-0060"])
def test_decode_variation_refuses_what_it_cannot_read(raw):
    with pytest.raises(ValueError, match="magnetic variation"):
        a._decode_variation(raw)


# --- the airport record (PA cols 52-56) ----------------------------------------

def test_airport_variation_west_east_and_blank(tmp_path):
    blank = _set(KFNT_PA, a._PA_VARIATION, "     ")     # KFNT with the field blanked
    true_ref = _set(KAST_PA.replace("KAST", "KXXX", 1), a._PA_VARIATION, "T0000")
    got = a.build_airport_variation_index(_file(tmp_path, [KHKY_PA, KAST_PA, blank, true_ref]))
    assert got == {"KHKY": 6.0, "KAST": -15.0, "KFNT": None, "KXXX": None}


def test_the_shared_fixture_reads_east():
    assert a.build_airport_variation_index(FIXTURE) == {"KSBA": -14.0, "KBUR": -12.0}


def test_an_unreadable_airport_variation_names_the_airport(tmp_path):
    bad = _set(KHKY_PA, a._PA_VARIATION, "W006 ")
    with pytest.raises(ValueError, match="KHKY: unreadable magnetic variation"):
        a.build_airport_variation_index(_file(tmp_path, [bad]))


# --- the localizer (PI cols 91-95) and VHF navaid (D cols 75-79) ---------------

def test_navaid_declinations_west_east_and_blank(tmp_path):
    blank_pi = _set(KHKY_PI, a._PI_DECLINATION, "     ")
    blank_d = _set(GSO_D.replace(" GSO ", " GSX ", 1), a._D_DECLINATION, "     ")
    got = a.build_navaid_declination_index(
        _file(tmp_path, [KHKY_PI, PABE_PI, GSO_D, ADK_D, blank_d]))
    assert got == {("IHKY", "KHKY", "PI"): 6.0, ("IBET", "PABE", "PI"): -11.0,
                   ("GSO", "K7", "D"): 3.0, ("ADK", "PA", "D"): -7.0,
                   ("GSX", "K7", "D"): None}
    assert a.build_navaid_declination_index(_file(tmp_path, [blank_pi])) == {
        ("IHKY", "KHKY", "PI"): None}


def test_a_leg_names_its_recommended_navaid(tmp_path):
    p = _file(tmp_path, EXTRA)
    legs = {(leg.airport, leg.seq): leg for leg in a.iter_procedure_legs(p, a.build_fix_index(p))}
    assert [(legs[("KHKY", s)].recd_navaid, legs[("KHKY", s)].recd_navaid_icao,
             legs[("KHKY", s)].recd_navaid_section) for s in (30, 40, 60)] == [
        ("IHKY", "K7", "PI"), (None, None, None), ("BZM", "K7", "D")]
    assert a.recd_navaid_key(legs[("KHKY", 30)]) == ("IHKY", "KHKY", "PI")
    assert a.recd_navaid_key(legs[("KTLH", 30)]) == ("SZW", "K7", "D")
    assert a.recd_navaid_key(legs[("KHKY", 40)]) is None


# --- the pack ------------------------------------------------------------------

def _build(tmp_path: Path, extra: list[str]) -> Path:
    d = tmp_path / "in"
    d.mkdir()
    lines = FIXTURE.read_text(encoding="latin-1").splitlines() + extra
    (d / "FAACIFP18").write_text("\n".join(lines) + "\n", encoding="latin-1")
    return build_procedures(d, tmp_path / "p.pack")


@pytest.fixture(scope="module")
def pack(tmp_path_factory) -> Path:
    return _build(tmp_path_factory.mktemp("crsvar"), EXTRA)


def _q(pack: Path, sql: str, *args):
    con = sqlite3.connect(str(pack))
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def test_every_procedure_airport_has_a_row(pack):
    rows = _q(pack, "SELECT airport, variation, cycle FROM airport_variation ORDER BY airport")
    airports = [r for (r,) in _q(pack, "SELECT DISTINCT airport FROM procedures ORDER BY airport")]
    assert [r[0] for r in rows] == airports
    got = {r[0]: r[1] for r in rows}
    # KHKY and KTLH from 2613; KSBA and KBUR are the fixture's PA records;
    # the fixture carries no PA record for the others, so they stay NULL.
    assert (got["KHKY"], got["KTLH"], got["KSBA"], got["KBUR"]) == (6.0, 5.0, -14.0, -12.0)
    assert {a_ for a_, v in got.items() if v is None} == set(airports) - {
        "KHKY", "KTLH", "KSBA", "KBUR"}
    assert {r[2] for r in rows} == {a.file_cycle(FIXTURE)}


def _final(pack: Path, airport: str, ident: str):
    return _q(pack, "SELECT l.seq, l.fix_id, l.course, l.recd_navaid, l.recd_navaid_variation "
                    "FROM legs l JOIN transitions t ON t.id = l.transition_id "
                    "JOIN procedures p ON p.id = t.proc_id "
                    "WHERE p.airport = ? AND p.ident = ? ORDER BY l.seq", airport, ident)


def test_khky_ils_24_carries_the_localizer_declination(pack):
    assert _final(pack, "KHKY", "I24") == [
        (10, "MIRTY", None, "IHKY", 6.0), (20, "TAWBA", 241.0, "IHKY", 6.0),
        (30, "RW24", 241.0, "IHKY", 6.0), (40, None, 241.4, None, None),
        (50, None, 340.0, None, None), (60, "BZM", 94.0, "BZM", 6.0),
        (70, "BZM", 183.0, None, None)]


def test_ktlh_vor_18_carries_the_vor_declination_not_the_airports(pack):
    rows = _final(pack, "KTLH", "S18")
    assert [(r[1], r[4]) for r in rows if r[1] in ("WAPIM", "RW18")] == [
        ("WAPIM", -2.0), ("RW18", -2.0)]
    assert _q(pack, "SELECT variation FROM airport_variation WHERE airport = 'KTLH'") == [(5.0,)]


def test_a_blank_airport_variation_is_stored_null_not_zero(tmp_path):
    extra = [_set(ln, a._PA_VARIATION, "     ") if ln[4:13] == "P KHKYK7A" else ln
             for ln in EXTRA]
    assert extra != EXTRA
    pack = _build(tmp_path, extra)
    assert _q(pack, "SELECT variation FROM airport_variation WHERE airport = 'KHKY'") == [(None,)]


def test_an_unreadable_declination_stops_the_build(tmp_path):
    extra = [_set(ln, a._PI_DECLINATION, "W06 0") if ln[4:13] == "P KHKYK7I" else ln
             for ln in EXTRA]
    with pytest.raises(ProceduresBuildError, match="PI IHKY .KHKY.: unreadable magnetic"):
        _build(tmp_path, extra)


def test_a_file_with_no_airport_variation_is_refused(tmp_path):
    d = tmp_path / "in"
    d.mkdir()
    lines = [ln for ln in FIXTURE.read_text(encoding="latin-1").splitlines()
             if not (len(ln) == 132 and ln[4] == "P" and ln[12] == "A")]
    (d / "FAACIFP18").write_text("\n".join(lines) + "\n", encoding="latin-1")
    with pytest.raises(ProceduresBuildError, match="empty airport_variation table"):
        build_procedures(d, tmp_path / "p.pack")


def test_the_table_moves_schema_version_to_6(pack):
    assert packmeta.detect_procedures_schema_version(pack) == 6
