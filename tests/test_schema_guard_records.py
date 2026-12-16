# SPDX-License-Identifier: Apache-2.0
"""Schema guard contracts for the sources that ship no FAA structure
descriptor: FAA DOF (obstacles) and CIFP (procedures, airspace-cifp), BRF66.

Every test drives the REAL contracts and the REAL committed snapshots
(``schema_guard.DEFAULT``). The inputs are synthetic and generated from those
snapshots, so a test file is valid by construction and each mutation breaks
exactly one thing. No network, no FAA data.
"""

import csv
import datetime as dt
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from packtools import arinc424, signing
from packtools.run_cyclical import CyclicalRunner, PipelineFailure
from packtools.schema_guard import (CONTRACTS, DEFAULT, SCHEMAS_DIR, RecordContract,
                                     SchemaGuardError, _layout_columns, _layout_fields,
                                     _record_class)
from packtools.sources import SOURCES
from packtools.upload import LocalStore
from tests.gatefake import standin_reporter

OBSTACLES = SimpleNamespace(builder="obstacles", pack_id="obstacles-conus")
PROCEDURES = SimpleNamespace(builder="procedures", pack_id="procedures-conus")
AIRSPACE = SimpleNamespace(builder="airspace-cifp", pack_id="airspace-conus")


def _layers(source, idir):
    return [(r.layer, r.ok) for r in DEFAULT.evaluate_inputs(source, idir)]


def _message(source, idir, layer):
    return DEFAULT.evaluate_inputs(source, idir)[layer - 1].message


# --- DOF ---------------------------------------------------------------------

_DOF_COLUMNS = _layout_columns(SCHEMAS_DIR / "DOF_structure.csv")
#: One real 2026-12-11 DOF row, as the FAA pads it.
_DOF_ROW = {
    "OAS": "01-001307", "VERIFIED STATUS": "O", "COUNTRY": "US", "STATE": "AL",
    "CITY": "DAUPHIN ISLAND  ", "LATDEC": "30.179167", "LONDEC": "-88.077500",
    "DMSLAT": "30 10 45.00N", "DMSLON": "088 04 39.00W",
    "TYPE": "RIG               ", "QUANTITY": "1", "AGL": "00236", "AMSL": "00236",
    "LIGHTING": "R", "ACCURACY": " 5D", "MARKING": "M",
    "FAA STUDY": "1990ASO01578OE", "ACTION": "C", "JDATE": "2014138 ",
}


def _dof(tmp_path, *, header=None, rows=None, **changes):
    """A DOF.CSV directory: the real header and two copies of one real row,
    with ``changes`` applied to the second (column name -> raw value)."""
    header = header or [c.name for c in _DOF_COLUMNS]
    second = dict(_DOF_ROW, **{k.replace("_", " "): v for k, v in changes.items()})
    rows = rows or [[_DOF_ROW.get(h, "") for h in header],
                    [second.get(h, "") for h in header]]
    idir = tmp_path / "dof"
    idir.mkdir()
    with open(idir / "DOF.CSV", "w", encoding="latin-1", newline="") as fh:
        w = csv.writer(fh, lineterminator="\r\n")
        w.writerow(header)
        w.writerows(rows)
    return idir


def test_dof_fixture_row_matches_the_committed_layout():
    assert list(_DOF_ROW) == [c.name for c in _DOF_COLUMNS]
    for c in _DOF_COLUMNS:
        assert c.width is None or len(_DOF_ROW[c.name]) == c.width, c.name


def test_dof_real_row_passes_every_layer(tmp_path):
    assert _layers(OBSTACLES, _dof(tmp_path)) == [(1, True), (2, True), (3, True)]


def test_dof_latin1_city_passes(tmp_path):
    # The FAA's DOF.CSV is Latin-1; a UTF-8 read would crash, not guard.
    assert _layers(OBSTACLES, _dof(tmp_path, CITY="MAYAGÜEZ        ")) == [
        (1, True), (2, True), (3, True)]


def test_dof_widened_column_fails_layer_1(tmp_path):
    idir = _dof(tmp_path, TYPE="RIG                 ")          # 18 -> 20
    assert _layers(OBSTACLES, idir)[0] == (1, False)
    assert "TYPE width 20, not 18" in _message(OBSTACLES, idir, 1)
    with pytest.raises(SchemaGuardError):
        DEFAULT.check_inputs(OBSTACLES, idir)


def test_dof_text_in_a_number_column_fails_layer_1(tmp_path):
    idir = _dof(tmp_path, AGL="0023A")
    assert "AGL not a number" in _message(OBSTACLES, idir, 1)


def test_dof_added_column_fails_layer_1(tmp_path):
    header = [c.name for c in _DOF_COLUMNS] + ["NEW COLUMN"]
    idir = _dof(tmp_path, header=header)
    assert _layers(OBSTACLES, idir) == [(1, False), (2, True), (3, True)]
    assert "NEW COLUMN" in _message(OBSTACLES, idir, 1)


def test_dof_renamed_column_fails_layers_1_and_2(tmp_path):
    header = [("LAT_DEC" if c.name == "LATDEC" else c.name) for c in _DOF_COLUMNS]
    rows = [[_DOF_ROW[c.name] for c in _DOF_COLUMNS]]
    idir = _dof(tmp_path, header=header, rows=rows)
    assert _layers(OBSTACLES, idir) == [(1, False), (2, False), (3, True)]
    assert "missing column(s) the builder reads: LATDEC" in _message(OBSTACLES, idir, 2)


def test_dof_short_row_fails_layer_1(tmp_path):
    rows = [[_DOF_ROW[c.name] for c in _DOF_COLUMNS][:-1]]
    assert "18 fields, not 19" in _message(OBSTACLES, _dof(tmp_path, rows=rows), 1)


def test_dof_unknown_lighting_code_fails_layer_3(tmp_path):
    idir = _dof(tmp_path, LIGHTING="X")
    assert _layers(OBSTACLES, idir) == [(1, True), (2, True), (3, False)]
    assert "LIGHTING has unknown value(s) ['X']" in _message(OBSTACLES, idir, 3)


def test_dof_lighting_codes_cover_what_the_svs_draws():
    # pyEfis obstacle_db.lighting_category reads R, M, W, H and D; each must be
    # a known value, or a real red/white/dual obstacle would stop the publish.
    allowed = CONTRACTS["obstacles"].enum_columns["DOF.CSV"]["LIGHTING"]
    assert {"R", "M", "W", "H", "D"} <= allowed


# --- CIFP --------------------------------------------------------------------

_LAYOUT = _layout_fields(SCHEMAS_DIR / "CIFP_structure.csv")
_CIFP = {b: c for b, c in CONTRACTS.items() if isinstance(c, RecordContract)}
_FILL = {"NUM": "0", "HEX": "0", "IDENT": "A", "PROC": "A", "CODE": "A", "TEXT": "A"}
_FIXED = {"LAT": "N34253429", "LON": "W119502937", "BAND LAT": "N34",
          "BAND LON": "W120"}


def _put(line: str, start: int, end: int, value: str) -> str:
    value = value.ljust(end - start + 1)
    return line[:start - 1] + value + line[end:]


def _record(cls: str, **values) -> str:
    """One valid 132-character primary record of ``cls``: section and
    subsection set where ARINC puts them, every snapshot field filled with a
    value of its format (an enum field with a known value), then ``values``
    (field name -> raw value) applied."""
    line = "SUSA" + " " * 128
    if cls.startswith("P") and cls != "PN":
        line = _put(line, 5, 5, "P")
        line = _put(line, 13, 13, cls[1])
    else:
        line = _put(line, 5, 6, cls)
    enums = {}
    for contract in _CIFP.values():
        enums.update(contract.enum_fields.get(cls, {}))
    for name, f in _LAYOUT[cls].items():
        width = f.end - f.start + 1
        if name in enums:
            value = sorted(enums[name])[0]
        elif f.fmt in _FIXED:
            value = _FIXED[f.fmt]
        else:
            value = _FILL[f.fmt] * width
        line = _put(line, f.start, f.end, values.pop(name, value))
    assert not values, f"no such field: {values}"
    assert len(line) == 132 and _record_class(line) == cls
    return line


def _cifp(tmp_path, records=None, *, drop=(), extra=()):
    """A FAACIFP18 directory: the HDR lines, then one record of every class
    the CIFP contracts read, less ``drop``, plus ``extra`` lines."""
    classes = sorted(set().union(*(c.record_classes for c in _CIFP.values())))
    lines = ["HDR01FAACIFP18      001P013203974092612  05-NOV-202612:30:21  "
             "U.S.A. DOT FAA".ljust(132)]
    lines += records if records is not None else [_record(c) for c in classes if c not in drop]
    lines += list(extra)
    idir = tmp_path / "cifp"
    idir.mkdir(parents=True)
    (idir / "FAACIFP18").write_bytes(("\r\n".join(lines) + "\r\n").encode("latin-1"))
    return idir


@pytest.mark.parametrize("source", [PROCEDURES, AIRSPACE])
def test_cifp_valid_file_passes_every_layer(tmp_path, source):
    assert _layers(source, _cifp(tmp_path)) == [(1, True), (2, True), (3, True)]


def test_cifp_shifted_field_fails_layer_1(tmp_path):
    # Every field of an approach record moved one column right, as an
    # inserted column would: the record stays 132 characters long.
    pf = _record("PF")
    shifted = pf[:29] + " " + pf[29:131]
    idir = _cifp(tmp_path, extra=[shifted])
    assert _layers(PROCEDURES, idir)[0] == (1, False)
    assert "PF " in _message(PROCEDURES, idir, 1)
    with pytest.raises(SchemaGuardError):
        DEFAULT.check_inputs(PROCEDURES, idir)


def test_cifp_bad_latitude_fails_layer_1(tmp_path):
    idir = _cifp(tmp_path, extra=[_record("PG", LAT="34253429N")])
    assert "PG LAT (cols 33-41) is not LAT" in _message(PROCEDURES, idir, 1)


def test_cifp_wrong_record_length_fails_layer_1(tmp_path):
    idir = _cifp(tmp_path, extra=[_record("EA") + " "])
    assert _layers(PROCEDURES, idir)[0] == (1, False)
    assert "133 characters, not the 132" in _message(PROCEDURES, idir, 1)


def test_cifp_missing_record_class_fails_layer_2(tmp_path):
    idir = _cifp(tmp_path, drop=("PG",))
    assert _layers(PROCEDURES, idir) == [(1, True), (2, False), (3, True)]
    assert "no PG record(s)" in _message(PROCEDURES, idir, 2)
    # airspace-cifp does not read PG, so it is not stopped by it.
    assert _layers(AIRSPACE, idir) == [(1, True), (2, True), (3, True)]


def test_cifp_blank_required_field_fails_layer_2(tmp_path):
    idir = _cifp(tmp_path, extra=[_record("PF", **{"PATH TERM": "  "})])
    assert "PF PATH TERM (cols 48-49) is blank" in _message(PROCEDURES, idir, 2)


def test_cifp_unknown_path_terminator_fails_layer_3(tmp_path):
    idir = _cifp(tmp_path, extra=[_record("PF", **{"PATH TERM": "ZZ"})])
    assert _layers(PROCEDURES, idir) == [(1, True), (2, True), (3, False)]
    assert "PF PATH TERM has unknown value(s) ['ZZ']" in _message(PROCEDURES, idir, 3)


def test_cifp_unknown_approach_route_type_fails_layer_3(tmp_path):
    # The builder reads any approach route type but A as the final approach,
    # so a new one would be filed silently; the guard stops it.
    idir = _cifp(tmp_path, extra=[_record("PF", **{"ROUTE TYPE": "Z"})])
    assert "PF ROUTE TYPE has unknown value(s) ['Z']" in _message(PROCEDURES, idir, 3)


def test_cifp_unknown_airspace_class_fails_layer_3(tmp_path):
    idir = _cifp(tmp_path, extra=[_record("UC", CLASSIFICATION="E")])
    assert _layers(AIRSPACE, idir) == [(1, True), (2, True), (3, False)]
    assert _layers(PROCEDURES, idir) == [(1, True), (2, True), (3, True)]


@pytest.mark.parametrize("via", ["HE", "H", "CE", "GE", "LE", "RE"])
def test_cifp_boundary_via_ends_the_builder_draws_pass(tmp_path, via):
    # Cycle 2613's R-5302B closes its ring on a rhumb line ("HE"), a value
    # cycle 2612 did not carry; the builder draws any of its vias with or
    # without the end flag, so the guard accepts every such pair (AER-8245).
    idir = _cifp(tmp_path, extra=[_record("UR", **{"BOUNDARY VIA": via})])
    assert _layers(AIRSPACE, idir) == [(1, True), (2, True), (3, True)]


def test_cifp_boundary_via_the_builder_cannot_draw_fails_layer_3(tmp_path):
    # "A" (arc by edge) is ARINC's, but _ring has no branch for it.
    idir = _cifp(tmp_path, extra=[_record("UR", **{"BOUNDARY VIA": "AE"})])
    assert _layers(AIRSPACE, idir) == [(1, True), (2, True), (3, False)]
    assert "UR BOUNDARY VIA has unknown value(s) ['AE']" in _message(AIRSPACE, idir, 3)


def test_cifp_continuation_records_are_not_read_as_primaries(tmp_path):
    # A UR "C" continuation carries the controlling agency where the primary
    # has its limits and name; the guard must not police it as a primary.
    cont = _record("UR", CONTINUATION="2", LEVEL="C", **{"BOUNDARY VIA": "  "})
    assert _layers(AIRSPACE, _cifp(tmp_path, extra=[cont])) == [
        (1, True), (2, True), (3, True)]


def test_cifp_sid_star_route_types_are_the_builders_table():
    proc = CONTRACTS["procedures"].enum_fields
    assert proc["PD"]["ROUTE TYPE"] == set(arinc424._ROUTE_TYPE_ROLE["sid"])
    assert proc["PE"]["ROUTE TYPE"] == set(arinc424._ROUTE_TYPE_ROLE["star"])


def _cols(s: slice) -> tuple[int, int]:
    return (s.start + 1, s.stop)


@pytest.mark.parametrize("cls,name,offset", [
    *[(c, "IDENT", arinc424._FIX_IDENT) for c in ("D", "DB", "EA", "PC", "PG", "PN")],
    *[(c, "LAT", arinc424._FIX_LAT) for c in ("DB", "EA", "PA", "PC", "PG", "PN")],
    *[(c, "LON", arinc424._FIX_LON) for c in ("DB", "EA", "PA", "PC", "PG", "PN")],
    ("D", "VOR LAT", arinc424._FIX_LAT), ("D", "VOR LON", arinc424._FIX_LON),
    ("D", "DME LAT", arinc424._DME_LAT), ("D", "DME LON", arinc424._DME_LON),
    ("D", "ICAO", arinc424._FIX_ICAO_AREA_SCOPED),
    ("PA", "AIRPORT", arinc424._FIX_OWNING_AIRPORT),
    ("ER", "ROUTE IDENT", arinc424._ER["route_ident"]),
    ("ER", "SEQ", arinc424._ER["seq"]), ("ER", "FIX IDENT", arinc424._ER["fix_id"]),
    ("ER", "CONTINUATION", arinc424._ER["continuation"]),
    ("ER", "COURSE", arinc424._ER["course"]), ("ER", "DISTANCE", arinc424._ER["dist"]),
    *[(c, n, arinc424._PROC[k]) for c in ("PD", "PE", "PF") for n, k in (
        ("AIRPORT", "airport"), ("IDENT", "ident"), ("ROUTE TYPE", "route_type"),
        ("SEQ", "seq"), ("CONTINUATION", "continuation"), ("TURN DIR", "turn_dir"),
        ("PATH TERM", "path_term"), ("ALT DESC", "alt_desc"))],
    ("PS", "AIRPORT", arinc424._MSA["airport"]),
    ("PS", "CENTRE IDENT", arinc424._MSA["centre_ident"]),
    ("PS", "CONTINUATION", arinc424._MSA["continuation"]),
    ("PS", "MAG TRUE", arinc424._MSA["mag_true"]),
    ("AS", "START LAT", arinc424._AS["start_lat"]),
    ("AS", "START LON", arinc424._AS["start_lon"]),
    ("PP", "AIRPORT", arinc424._PP["airport"]),
    ("PP", "APPROACH IDENT", arinc424._PP["approach_ident"]),
    ("PP", "CONTINUATION", arinc424._PP["continuation"]),
    ("PP", "CRC", arinc424._PP["crc"]),
    *[(c, n, arinc424._ASP[k]) for c in ("UC", "UR") for n, k in (
        ("AIRSPACE TYPE", "airspace_type"), ("SEQ", "seq"),
        ("CONTINUATION", "continuation"), ("BOUNDARY VIA", "boundary_via"),
        ("LAT", "lat"), ("LON", "lon"), ("LOWER UNIT", "lower_unit"),
        ("UPPER UNIT", "upper_unit"))],
    ("UC", "CENTRE", arinc424._UC_CENTRE), ("UC", "CLASSIFICATION", arinc424._UC_CLASS),
    ("UR", "DESIGNATION", arinc424._UR_DESIGNATION), ("UR", "LEVEL", arinc424._ASP["level"]),
])
def test_cifp_layout_matches_the_parser_offsets(cls, name, offset):
    """The committed layout and arinc424.py must name the same columns, or the
    guard would police fields the builder does not read."""
    f = _LAYOUT[cls][name]
    assert (f.start, f.end) == _cols(offset)


def test_cifp_fix_section_spans_section_and_subsection():
    for cls, fields in (("ER", arinc424._ER), ("PF", arinc424._PROC)):
        f = _LAYOUT[cls]["FIX SECTION"]
        assert (f.start, f.end) == (fields["fix_section"].start + 1,
                                    fields["fix_subsection"].stop)


def test_real_record_contracts_self_consistent():
    for contract in _CIFP.values():
        assert contract.record_classes <= set(_LAYOUT), contract.builder
        for cls, names in contract.enum_fields.items():
            assert cls in contract.record_classes, (contract.builder, cls)
            for name in names:
                assert _LAYOUT[cls][name].fmt == "CODE", (cls, name)


# --- a red guard stops that night's publish of the kind ----------------------

def test_a_cifp_contract_break_stops_only_that_kind(tmp_path):
    """The real DEFAULT guard, run by the orchestrator: an unknown path
    terminator stops procedures-conus before its build, while airspace-conus,
    built from the same file, still publishes."""
    good = _cifp(tmp_path / "src")
    bad_line = _record("PF", **{"PATH TERM": "ZZ"})
    built = []

    def fetch(url, work_dir, member=None):
        d = Path(work_dir) / "extracted"
        if not d.exists():
            d.mkdir(parents=True)
            text = (good / "FAACIFP18").read_bytes()
            if "procedures" in str(work_dir):
                text += (bad_line + "\r\n").encode("latin-1")
            (d / "FAACIFP18").write_bytes(text)
        return d

    def build(input_dir, out_path):
        built.append(Path(out_path).name)
        con = sqlite3.connect(str(out_path))
        con.execute("CREATE TABLE t (x INTEGER)")
        con.execute("INSERT INTO t VALUES (1)")
        con.commit()
        con.close()
        return Path(out_path)

    sk, _pub = signing.generate_keypair()
    store = LocalStore(tmp_path / "r2")
    runner = CyclicalRunner(reporter=standin_reporter, store=store, secret=sk,
                            work_dir=tmp_path / "work", fetcher=fetch,
                            builders={"procedures": build, "airspace-cifp": build},
                            today=dt.date(2026, 6, 14))
    with pytest.raises(PipelineFailure):
        runner.run([SOURCES["procedures-conus"], SOURCES["airspace-conus"]])
    assert not any(n.startswith("procedures") for n in built)
    assert any(n.startswith("airspace") for n in built)
    assert not [k for k in store.list_keys("packs/") if "procedures" in k]
