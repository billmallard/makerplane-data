# SPDX-License-Identifier: Apache-2.0
"""Pipeline data-contract guard (see docs/nasr_2601_dpn_prep.md, section 8).

The daily orchestrator ingests FAA CSVs by *column name* with ``.get()``
defaults, so an upstream format change never crashes the build -- it silently
ships wrong or near-empty data (a green run that lands bad data on aircraft).
Unit tests can't catch that: the FAA doesn't run our CI, so no frozen fixture
sees their next drop. This guard runs inside the nightly pipeline against the
LIVE download, before anything is signed or uploaded, and fails the run loudly
when a contract breaks -- announced (like NASR 26-01) or not.

Four checks, in run order:

  1. Structure snapshot diff  (input, pre-build)  -- an added / removed /
     retyped / widened column vs the committed snapshot. Catches the
     NASR 26-01 PAVEMENT CLASSIFICATION column and the PCN 3->4 widening
     with no human reading the DPN.
  2. Required headers          (input, pre-build)  -- every column a builder
     actually reads is present. The direct guard against the silent
     empty-pack failure, independent of the FAA's descriptor being correct.
  3. Enum vocabulary           (input, pre-build)  -- an unseen value in a
     policed column. The only check that catches NASR 26-01's real payload:
     ``SP`` arrives as a new *value* in AWY_DESIGNATION, not a new column.
  4. Output floors             (post-build)        -- an empty table always
     fails; each table must clear a floor (50% of an observed build).

Contracts are keyed by ``Source.builder``: "airports" and "navaids" (NASR
CSV), "obstacles" (FAA DOF), and "procedures" and "airspace-cifp" (CIFP), so
every source the nightly run builds is guarded before its build (BRF66). Only
the deferred "cifp" builder has no contract, and it passes through untouched.
Snapshots live in ``packtools/schemas/`` and are refreshed by a human when a
run goes red -- that refresh is the acknowledgement gate
(docs/nasr_2601_dpn_prep.md 8.4).

Two of those sources ship no FAA structure descriptor, so layer 1 reads the
data itself against a committed layout instead of diffing a descriptor:

- DOF (``DOF.CSV``) is comma-separated, but every value is space-padded to a
  fixed width. ``DOF_structure.csv`` pins the column order, each fixed width,
  and which columns must parse as numbers (:attr:`Contract.layouts`).
- CIFP (``FAACIFP18``) is ARINC 424: 132-character records whose fields are
  defined by position. ``CIFP_structure.csv`` pins, per record class, the
  position, format and nullability of every field the builders read, so a
  shifted or widened field shows up as values that no longer fit their
  format (:class:`RecordContract`). Layer 2 is then the record classes the
  builder needs plus the non-nullable fields; layer 3 polices coded fields
  such as the path terminator.

Apache-side, zero pyEfis coupling: the contracts describe the builders'
*inputs* and sqlite *outputs*, not any pyEfis internals.
"""

from __future__ import annotations

import csv
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .arinc424 import _ROUTE_TYPE_ROLE

SCHEMAS_DIR = Path(__file__).resolve().parent / "schemas"

# The FAA ships one of these in every CSV subscriber zip (columns:
# CSV File, Column Name, Max Length, Data Type, Nullable).
_STRUCTURE_GLOB = "*_CSV_DATA_STRUCTURE.csv"


class SchemaGuardError(RuntimeError):
    """A deterministic upstream-contract break that needs a human -- never
    transient. Retrying will not fix it; a human reads the diff (and usually
    the DPN that announced it), refreshes the snapshot, and decides whether
    builder code must change too (docs/nasr_2601_dpn_prep.md 8.4)."""


def _norm(s: str | None) -> str:
    return (s or "").strip()


def _prefix(csv_name: str) -> str:
    """'APT_RWY.csv' -> 'APT_RWY' (the structure file's 'CSV File' value)."""
    return csv_name[:-4] if csv_name.lower().endswith(".csv") else csv_name


def _structure_rows(path: Path) -> set[tuple[str, str, str, str, str]]:
    """Parse a FAA *_CSV_DATA_STRUCTURE.csv into a set of normalized 5-tuples
    (csv_file, column, max_length, data_type, nullable). Fields are stripped so
    an incidental whitespace quirk (FIX_BASE ships 'COUNTRY_CODE  ') never reads
    as a schema change, while a real rename / retype / rewidth still does."""
    rows: set[tuple[str, str, str, str, str]] = set()
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            rows.add((_norm(r.get("CSV File")), _norm(r.get("Column Name")),
                      _norm(r.get("Max Length")), _norm(r.get("Data Type")),
                      _norm(r.get("Nullable"))))
    return rows


def _find_csv(root: Path, name: str) -> Path | None:
    hits = sorted(Path(root).rglob(name))
    return hits[0] if hits else None


def _header(path: Path, encoding: str = "utf-8-sig") -> list[str]:
    with open(path, encoding=encoding, newline="") as fh:
        for row in csv.reader(fh):
            return [_norm(c) for c in row]
    return []


def _diff_message(builder: str, added, removed) -> str:
    lines = [f"{builder}: input CSV structure has drifted from the committed "
             f"snapshot (packtools/schemas/). A human must review this and "
             f"refresh the snapshot (docs/nasr_2601_dpn_prep.md 8.4):"]
    for f, c, ml, dt, nu in removed:
        lines.append(f"  - REMOVED/changed  {f}.{c}  ({ml} {dt} {nu})")
    for f, c, ml, dt, nu in added:
        lines.append(f"  + ADDED/changed    {f}.{c}  ({ml} {dt} {nu})")
    return "\n".join(lines)


@dataclass(frozen=True)
class Contract:
    """The input/output contract for one builder. ``required_columns`` keys are
    the consumed CSV filenames (with '.csv'); everything else is keyed off them.
    """
    builder: str
    required_columns: dict[str, frozenset[str]]
    structure_snapshots: tuple[str, ...]
    enum_columns: dict[str, dict[str, frozenset[str]]] = field(default_factory=dict)
    floors: dict[str, int] = field(default_factory=dict)
    #: consumed file -> committed layout snapshot, for a source that ships no
    #: FAA descriptor (DOF). When set, layer 1 checks the data against these
    #: instead of diffing ``structure_snapshots``.
    layouts: dict[str, str] = field(default_factory=dict)
    encoding: str = "utf-8-sig"

    @property
    def consumed_files(self) -> set[str]:
        return set(self.required_columns)

    @property
    def consumed_prefixes(self) -> set[str]:
        return {_prefix(f) for f in self.required_columns}


@dataclass(frozen=True)
class RecordContract:
    """The input/output contract for a builder that reads one fixed-width
    record file (CIFP). Field positions live in ``layout_snapshot``, never
    here; ``enum_fields`` names fields of that snapshot by record class."""
    builder: str
    input_file: str
    layout_snapshot: str
    #: the record classes the builder reads; layers 1-3 look at no other
    record_classes: frozenset[str]
    enum_fields: dict[str, dict[str, frozenset[str]]] = field(default_factory=dict)
    floors: dict[str, int] = field(default_factory=dict)
    record_length: int = 132
    encoding: str = "latin-1"


# --- fixed-width records (CIFP) -------------------------------------------
#: The formats a layout snapshot may name. Applied with ``fullmatch`` to the
#: field's raw characters, and only when the field is not blank.
_FORMATS = {
    "NUM": r"\d+",
    "HEX": r"[0-9A-F]+",
    "LAT": r"[NS]\d{8}",                   # N/Sddmmsscc
    "LON": r"[EW]\d{9}",                   # E/Wdddmmsscc
    "BAND LAT": r"[NS]\d{2}",              # Grid MORA band corner
    "BAND LON": r"[EW]\d{3}",
    "IDENT": r"[A-Z0-9]+ *",               # left-justified, blank-filled
    "PROC": r"[A-Z0-9-]+ *",               # procedure idents carry '-' (RNV-A)
    "CODE": r"[A-Z0-9+-]+ *",
    "TEXT": r".*",
}
_CONTINUATION = "CONTINUATION"
_PRIMARY = ("0", "1")       # continuation number of a primary record (ARINC 5.16)


@dataclass(frozen=True)
class _Field:
    record_class: str
    name: str
    start: int              # 1-indexed, inclusive, as the spec numbers columns
    end: int
    fmt: str
    nullable: bool

    def read(self, line: str) -> str:
        return line[self.start - 1:self.end]


def _layout_fields(path: Path) -> dict[str, dict[str, _Field]]:
    """A fixed-width layout snapshot as {record class: {field: _Field}}."""
    out: dict[str, dict[str, _Field]] = {}
    with open(path, encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            f = _Field(_norm(r["Record Class"]), _norm(r["Field"]), int(r["Start"]),
                       int(r["End"]), _norm(r["Format"]), _norm(r["Nullable"]) == "Yes")
            if f.fmt not in _FORMATS:
                raise SchemaGuardError(f"{path.name}: unknown format {f.fmt!r} for "
                                       f"{f.record_class}.{f.name}")
            out.setdefault(f.record_class, {})[f.name] = f
    return out


def _record_class(line: str) -> str:
    """'PF' for an approach record, 'D' for a VOR, 'PN' for a terminal NDB.
    The P and H sections carry their subsection at col 13; every other
    section, and the terminal NDB (PN), at col 6."""
    section, sub = line[4:5], line[5:6]
    if section in ("P", "H") and sub == " ":
        sub = line[12:13]
    return (section + sub).strip()


def _first_bad(counts: Counter, examples: dict, limit: int = 8) -> list[str]:
    lines = []
    for key, n in counts.most_common(limit):
        lines.append(f"  - {key}: {n} record(s), first: {examples[key]!r}")
    if len(counts) > limit:
        lines.append(f"  ... and {len(counts) - limit} more")
    return lines


# --- descriptor-less CSV (DOF) ---------------------------------------------
@dataclass(frozen=True)
class _Column:
    name: str
    width: int | None       # None: the column's width varies (LATDEC)
    numeric: bool


def _layout_columns(path: Path) -> list[_Column]:
    with open(path, encoding="utf-8", newline="") as fh:
        return [_Column(_norm(r["Column Name"]),
                        int(r["Width"]) if _norm(r["Width"]) else None,
                        _norm(r["Data Type"]) == "NUMBER")
                for r in csv.DictReader(fh)]


def _is_number(v: str) -> bool:
    try:
        float(v)
    except ValueError:
        return False
    return True


# --- The contracts -------------------------------------------------------
# required_columns: every column the pyEfis builder actually reads (verified
#   against tools/build_airport_db.py / build_navaid_db.py, 2026-07-05; VGSI_CODE
#   + VISUAL_GLIDE_PATH_ANGLE added 2026-08-01 when build_airport_db began
#   ingesting them, VG1/CAP-123; APT_BASE ICAO_ID added 2026-11-25 when it began
#   feeding airports.icao_id, the name the readers show -- PANC, not KANC --
#   FPA4/AER-6548, pyEfis#583; APT_BASE SITE_TYPE_CODE added 2026-12-12 when it
#   began feeding airports.site_type, which leaves heliports off a fixed-wing
#   aircraft's nearest list -- NRSTHELI1/AER-7890, pyEfis#849; NAV_BASE
#   MAG_VARN / MAG_VARN_HEMIS / MAG_VARN_YEAR added 2026-12-12 when
#   build_navaid_db began feeding navaids.declination -- BRF21/AER-7942,
#   pyEfis#851).
# floors: 50% of the 2607 build, derived 2026-07-05 from the inputs under
#   work/localwork/. Airports: 19436 / 23208 / 23731. Navaids: 1629 / 70031 /
#   17307. Navaids holds / hold_limits: 50% of the 2613 build on pyEfis dev
#   fc9e16d (15301 / 17597; 2611 gave 15329 / 17626), HOLDFIX3/AER-6323.
#   Do NOT invent or tighten these without re-deriving from a real build.

# runway_profiles (SVSRWY2, packtools/runway_profile.py): 50% of the 6,201
#   profiles the 2613 airports pack gets from 3DEP (8,656 surveyed runways),
#   measured 2026-12-27 (docs/runway_profiles.md). The step itself never
#   fails on a read error, it writes no row, so this floor is what turns a
#   3DEP outage into a refused build instead of a pack of straight lines.
RUNWAY_PROFILES_FLOOR = 3100

CONTRACTS: dict[str, Contract | RecordContract] = {
    "airports": Contract(
        builder="airports",
        required_columns={
            "APT_BASE.csv": frozenset({
                "SITE_NO", "ARPT_ID", "ARPT_NAME", "LAT_DECIMAL", "LONG_DECIMAL",
                "ELEV", "MAG_VARN", "MAG_HEMIS", "STATE_CODE", "CITY", "ICAO_ID",
                "SITE_TYPE_CODE"}),
            "APT_RWY.csv": frozenset({
                "SITE_NO", "RWY_ID", "RWY_LEN", "RWY_WIDTH",
                "SURFACE_TYPE_CODE", "RWY_LGT_CODE"}),
            "APT_RWY_END.csv": frozenset({
                "SITE_NO", "RWY_ID", "RWY_END_ID", "TRUE_ALIGNMENT",
                "LAT_DECIMAL", "LONG_DECIMAL", "RWY_END_ELEV",
                "LAT_DISPLACED_THR_DECIMAL", "LONG_DISPLACED_THR_DECIMAL",
                "DISPLACED_THR_LEN", "TDZ_ELEV", "RWY_MARKING_TYPE_CODE",
                "APCH_LGT_SYSTEM_CODE", "RWY_END_LGTS_FLAG",
                "CNTRLN_LGTS_AVBL_FLAG", "TDZ_LGT_AVBL_FLAG",
                "VGSI_CODE", "VISUAL_GLIDE_PATH_ANGLE"}),
        },
        structure_snapshots=("APT_structure.csv",),
        # runway_profiles: SVSRWY2's 3DEP step, not the NASR CSVs; the floor
        # catches a 3DEP outage that would otherwise ship a near-empty table.
        floors={"airports": 9700, "runways": 11600, "runway_ends": 11800,
                "runway_profiles": RUNWAY_PROFILES_FLOOR},
    ),
    "navaids": Contract(
        builder="navaids",
        required_columns={
            # STATE_CODE / COUNTRY_CODE (NAV) and ICAO_REGION_CODE (FIX) are
            # the holds join keys: (NAV_ID, NAV_TYPE) alone repeats across
            # states for 33 NDBs in 2611 (docs/hpf_holds.md, Joins). FIX_BASE's
            # STATE_CODE / COUNTRY_CODE become fixes.state / country (AER-6550).
            # MAG_VARN / MAG_VARN_HEMIS / MAG_VARN_YEAR become navaids.declination
            # / declination_year, the station declination pyEfis turns a VOR
            # radial into a true bearing with (BRF21, AER-7926, pyEfis#851). The
            # builder reads them with .get(), so without this a renamed column
            # would ship every VOR with no declination and no alarm (AER-7942).
            "NAV_BASE.csv": frozenset({
                "NAV_ID", "NAV_TYPE", "NAME", "FREQ", "ELEV",
                "LAT_DECIMAL", "LONG_DECIMAL", "STATE_CODE", "COUNTRY_CODE",
                "MAG_VARN", "MAG_VARN_HEMIS", "MAG_VARN_YEAR"}),
            "FIX_BASE.csv": frozenset({
                "FIX_ID", "FIX_USE_CODE", "LAT_DECIMAL", "LONG_DECIMAL",
                "ICAO_REGION_CODE", "STATE_CODE", "COUNTRY_CODE"}),
            # AWY_DESIGNATION is read by the SP filter (docs section 4); it is
            # present today and policed by the enum check below.
            "AWY_BASE.csv": frozenset({
                "AWY_ID", "AIRWAY_STRING", "AWY_DESIGNATION"}),
            # Published holds (HOLDFIX3, docs/hpf_holds.md). Declared ahead of
            # the builder reading them, so the fetch and the guard are on
            # main before build_navaid_db.py starts to require them.
            "HPF_BASE.csv": frozenset({
                "HP_NAME", "HP_NO", "STATE_CODE", "COUNTRY_CODE", "FIX_ID",
                "ICAO_REGION_CODE", "NAV_ID", "NAV_TYPE", "HOLD_DIRECTION", "HOLD_DEG_OR_CRS", "AZIMUTH",
                "COURSE_INBOUND_DEG", "TURN_DIRECTION", "LEG_LENGTH_DIST"}),
            "HPF_SPD_ALT.csv": frozenset({
                "HP_NAME", "HP_NO", "SPEED_RANGE", "ALTITUDE"}),
            "HPF_CHRT.csv": frozenset({
                "HP_NAME", "HP_NO", "CHARTING_TYPE_DESC"}),
        },
        structure_snapshots=("NAV_structure.csv", "FIX_structure.csv",
                             "AWY_structure.csv", "HPF_structure.csv"),
        enum_columns={
            # The nine designations observed in 2606 and 2607 plus SP, which is
            # pre-added ON PURPOSE: it is known and handled by the pyEfis SP
            # filter. The guard polices the UNKNOWN, not the known-and-handled.
            # No Y/N here -- those are REGULATORY values, not designations.
            "AWY_BASE.csv": {"AWY_DESIGNATION": frozenset({
                "AT", "BF", "G", "J", "PA", "PR", "R", "RN", "V", "SP"})},
            # The values seen in 2611 and 2612. A new value changes what the
            # inbound course or the turn means, so it stops the build.
            "HPF_BASE.csv": {
                "TURN_DIRECTION": frozenset({"L", "R"}),
                "AZIMUTH": frozenset({"RAD", "CRS", "BRG", "RNAV"}),
                "HOLD_DIRECTION": frozenset({
                    "N", "NE", "E", "SE", "S", "SW", "W", "NW"}),
            },
        },
        floors={"navaids": 800, "fixes": 35000, "awy_segments": 8600,
                "holds": 7600, "hold_limits": 8700},
    ),
    # FAA DOF (BRF66). required_columns: every column pyEfis
    # tools/build_obstacle_db.py reads (pyEfis dev, 2026-12-11). LIGHTING is
    # the one policed column because the SVS draws by it (obstacle_db.py's
    # lighting_category); the values are those in the 2026-12-11 daily file.
    # TYPE (51 values, shown as text) and MARKING (stored, not drawn) are not
    # policed: a new value there changes no rendering. No floors here: the
    # report's OBS-001 already floors the table, and layer 4 still refuses an
    # empty one.
    "obstacles": Contract(
        builder="obstacles",
        required_columns={"DOF.CSV": frozenset({
            "OAS", "LATDEC", "LONDEC", "AMSL", "AGL", "TYPE", "QUANTITY",
            "LIGHTING", "MARKING", "STATE", "CITY"})},
        structure_snapshots=(),
        layouts={"DOF.CSV": "DOF_structure.csv"},
        enum_columns={"DOF.CSV": {"LIGHTING": frozenset({
            "N", "U", "W", "D", "R", "M", "L", "S", "H", "C", "F"})}},
        encoding="latin-1",
    ),
    # CIFP (BRF66). record_classes: every class packtools/build/procedures.py
    # reads, the fix-index families included (a lost PC or PG class leaves
    # every leg naming one unresolved). Policed values are those in cycle 2612,
    # except the SID/STAR route types, which are the builder's own table, so
    # the guard and transition_role cannot disagree. An approach route type is
    # policed because the builder reads any code but A as the final approach;
    # a fix section because the resolver knows only these.
    "procedures": RecordContract(
        builder="procedures",
        input_file="FAACIFP18",
        layout_snapshot="CIFP_structure.csv",
        record_classes=frozenset({"D", "DB", "EA", "PA", "PC", "PG", "PN",
                                  "ER", "PD", "PE", "PF", "PS", "AS", "PP"}),
        enum_fields={
            "ER": {"FIX SECTION": frozenset({"D", "DB", "EA"})},
            **{cls: {
                "ROUTE TYPE": route_types,
                "PATH TERM": frozenset({
                    "AF", "CA", "CD", "CF", "CI", "DF", "FA", "FC", "FM", "HA",
                    "HF", "HM", "IF", "PI", "RF", "TF", "VA", "VD", "VI", "VM",
                    "VR"}),
                "FIX SECTION": frozenset({"D", "DB", "EA", "PA", "PC", "PG", "PN"}),
                "TURN DIR": frozenset({"L", "R", "E"}),
                "ALT DESC": frozenset({"+", "-", "B", "G", "H", "I", "J", "V", "X"}),
            } for cls, route_types in (
                ("PD", frozenset(_ROUTE_TYPE_ROLE["sid"])),
                ("PE", frozenset(_ROUTE_TYPE_ROLE["star"])),
                ("PF", frozenset({"A", "B", "D", "H", "I", "L", "N", "P", "Q",
                                  "R", "S", "V", "X"})))},
            "PS": {"MAG TRUE": frozenset({"M"})},
        },
    ),
    # The UC/UR classes packtools/build/airspace_cifp.py reads. Types,
    # classifications and levels are those in cycle 2612. Boundary vias are
    # the ones _ring draws (circle, great circle, rhumb line, left and right
    # arc), each with or without ARINC's "E" end-of-ring flag: cycle 2613
    # brought "HE", which 2612 did not carry (AER-8245). The units are
    # ARINC's two (AGL, MSL) for both limits.
    "airspace-cifp": RecordContract(
        builder="airspace-cifp",
        input_file="FAACIFP18",
        layout_snapshot="CIFP_structure.csv",
        record_classes=frozenset({"UC", "UR"}),
        enum_fields={
            cls: {
                "BOUNDARY VIA": frozenset(via + end for via in "CGHLR"
                                          for end in ("", "E")),
                "LOWER UNIT": frozenset({"A", "M"}),
                "UPPER UNIT": frozenset({"A", "M"}),
                **extra,
            } for cls, extra in (
                ("UC", {"AIRSPACE TYPE": frozenset({"A", "T", "Z"}),
                        "CLASSIFICATION": frozenset({"B", "C", "D"})}),
                ("UR", {"AIRSPACE TYPE": frozenset({"A", "M", "P", "R", "U", "W"}),
                        "LEVEL": frozenset({"B", "H", "L"})}))
        },
    ),
}


class SchemaGuard:
    """The default guard, driven by :data:`CONTRACTS`. Constructed with a custom
    ``contracts`` map + ``schemas_dir`` in tests. ``check_inputs`` runs the three
    pre-build checks; ``check_output`` runs the post-build floor check. Both are
    no-ops for a builder with no contract."""

    def __init__(self, contracts: dict[str, Contract | RecordContract] | None = None,
                 schemas_dir: Path | str = SCHEMAS_DIR):
        self.contracts = CONTRACTS if contracts is None else contracts
        self.schemas_dir = Path(schemas_dir)

    def _contract(self, source) -> Contract | RecordContract | None:
        return self.contracts.get(source.builder)

    def _snapshot(self, contract, name: str) -> Path:
        p = self.schemas_dir / name
        if not p.exists():
            raise SchemaGuardError(
                f"{contract.builder}: committed schema snapshot missing: {p}")
        return p

    # -- check 1 -----------------------------------------------------------
    def _check_structure(self, contract, input_dir: Path) -> None:
        if isinstance(contract, RecordContract):
            return self._check_record_structure(contract, input_dir)
        if contract.layouts:
            return self._check_layouts(contract, input_dir)
        keep = contract.consumed_prefixes
        expected: set[tuple[str, str, str, str, str]] = set()
        for snap in contract.structure_snapshots:
            p = self._snapshot(contract, snap)
            expected |= {row for row in _structure_rows(p) if row[0] in keep}

        struct_files = sorted(input_dir.rglob(_STRUCTURE_GLOB))
        if not struct_files:
            raise SchemaGuardError(
                f"{contract.builder}: no {_STRUCTURE_GLOB} found under {input_dir} "
                f"-- the FAA ships one in every CSV zip; its absence is itself a "
                f"contract break (or a broken download).")
        downloaded: set[tuple[str, str, str, str, str]] = set()
        for sf in struct_files:
            downloaded |= {row for row in _structure_rows(sf) if row[0] in keep}

        if downloaded != expected:
            raise SchemaGuardError(_diff_message(
                contract.builder,
                added=sorted(downloaded - expected),
                removed=sorted(expected - downloaded)))

    def _check_layouts(self, contract: Contract, input_dir: Path) -> None:
        """Layer 1 for a CSV with no FAA descriptor (DOF): the header is the
        committed column list, in order; every row has that many fields; a
        fixed-width column keeps its width on every row; a NUMBER column
        parses as one wherever it is not blank."""
        for fname, snap in contract.layouts.items():
            columns = _layout_columns(self._snapshot(contract, snap))
            path = _find_csv(input_dir, fname)
            if path is None:
                raise SchemaGuardError(
                    f"{contract.builder}: required input {fname} not found under "
                    f"{input_dir}")
            bad: Counter = Counter()
            examples: dict[str, str] = {}

            def flag(key: str, lineno: int, value) -> None:
                bad[key] += 1
                examples.setdefault(key, f"line {lineno}: {value}")

            with open(path, encoding=contract.encoding, newline="") as fh:
                reader = csv.reader(fh)
                header = [_norm(c) for c in next(reader, [])]
                want = [c.name for c in columns]
                if header != want:
                    raise SchemaGuardError(
                        f"{contract.builder}: {fname} header has drifted from the "
                        f"committed layout (packtools/schemas/{snap}). A human must "
                        f"review this and refresh the snapshot:\n"
                        f"  - expected  {want}\n  + found     {header}")
                for lineno, row in enumerate(reader, start=2):
                    if len(row) != len(columns):
                        flag(f"{len(row)} fields, not {len(columns)}", lineno, row)
                        continue
                    for col, v in zip(columns, row):
                        if col.width is not None and len(v) != col.width:
                            flag(f"{col.name} width {len(v)}, not {col.width}", lineno, v)
                        if col.numeric and v.strip() and not _is_number(v.strip()):
                            flag(f"{col.name} not a number", lineno, v)
            if bad:
                raise SchemaGuardError("\n".join(
                    [f"{contract.builder}: {fname} no longer matches the committed "
                     f"layout (packtools/schemas/{snap}): a widened or retyped "
                     f"column. A human must review this and refresh the snapshot:"]
                    + _first_bad(bad, examples)))

    # -- check 2 -----------------------------------------------------------
    def _check_headers(self, contract, input_dir: Path) -> None:
        if isinstance(contract, RecordContract):
            return self._check_record_required(contract, input_dir)
        for fname, required in contract.required_columns.items():
            path = _find_csv(input_dir, fname)
            if path is None:
                raise SchemaGuardError(
                    f"{contract.builder}: required input {fname} not found under "
                    f"{input_dir}")
            present = set(_header(path, contract.encoding))
            missing = set(required) - present
            if missing:
                raise SchemaGuardError(
                    f"{contract.builder}: {fname} is missing column(s) the builder "
                    f"reads: {', '.join(sorted(missing))} "
                    f"(a rename here silently empties the pack).")

    # -- check 3 -----------------------------------------------------------
    def _check_enums(self, contract, input_dir: Path) -> None:
        if isinstance(contract, RecordContract):
            return self._check_record_enums(contract, input_dir)
        for fname, cols in contract.enum_columns.items():
            path = _find_csv(input_dir, fname)
            if path is None:
                raise SchemaGuardError(
                    f"{contract.builder}: {fname} not found for the enum check "
                    f"under {input_dir}")
            seen: dict[str, set[str]] = {col: set() for col in cols}
            with open(path, encoding=contract.encoding, newline="") as fh:
                for r in csv.DictReader(fh):
                    for col in cols:
                        v = _norm(r.get(col))
                        if v:
                            seen[col].add(v)
            for col, allowed in cols.items():
                unknown = seen[col] - set(allowed)
                if unknown:
                    raise SchemaGuardError(
                        f"{contract.builder}: {fname}.{col} has unknown value(s) "
                        f"{sorted(unknown)}, not in the known set {sorted(allowed)}. "
                        f"If this is a real new category, handle it (as the SP "
                        f"filter handles SP) then add it here.")

    # -- fixed-width records (CIFP), checks 1-3 ------------------------------
    def _record_layout(self, contract: RecordContract) -> dict[str, dict[str, _Field]]:
        layout = _layout_fields(self._snapshot(contract, contract.layout_snapshot))
        missing = sorted(contract.record_classes - set(layout))
        if missing:
            raise SchemaGuardError(
                f"{contract.builder}: {contract.layout_snapshot} has no fields for "
                f"record class(es) {', '.join(missing)}")
        return {c: layout[c] for c in contract.record_classes}

    def _records(self, contract: RecordContract, input_dir: Path,
                 layout: dict[str, dict[str, _Field]]):
        """Yield (line, record class, is primary) for every record of a
        consumed class, after checking every data line's length. Header
        lines (HDR) are skipped; a line of the wrong length is a structure
        break, and the reader the builder uses would drop it silently."""
        path = _find_csv(input_dir, contract.input_file)
        if path is None:
            raise SchemaGuardError(
                f"{contract.builder}: required input {contract.input_file} not "
                f"found under {input_dir}")
        with open(path, encoding=contract.encoding, errors="replace", newline="") as fh:
            for lineno, line in enumerate(fh, start=1):
                line = line.rstrip("\r\n")
                if not line or line.startswith("HDR"):
                    continue
                if len(line) != contract.record_length:
                    raise SchemaGuardError(
                        f"{contract.builder}: {contract.input_file} line {lineno} is "
                        f"{len(line)} characters, not the {contract.record_length} "
                        f"of an ARINC 424 record: the file layout has changed or "
                        f"the download is damaged. First: {line[:60]!r}")
                cls = _record_class(line)
                fields = layout.get(cls)
                if fields is None:
                    continue
                cont = fields.get(_CONTINUATION)
                yield line, cls, cont is None or cont.read(line) in _PRIMARY

    def _check_record_structure(self, contract: RecordContract, input_dir: Path) -> None:
        layout = self._record_layout(contract)
        patterns = {f: re.compile(_FORMATS[f]) for f in _FORMATS}
        bad: Counter = Counter()
        examples: dict[str, str] = {}
        for line, cls, primary in self._records(contract, input_dir, layout):
            # The continuation number decides which records the other layers
            # read, so it must be well formed on every record: a shift that
            # blanks it would otherwise hide the record as a "continuation".
            cont = layout[cls].get(_CONTINUATION)
            if cont is not None and not cont.read(line).strip():
                key = f"{cls} {_CONTINUATION} (cols {cont.start}-{cont.end}) is blank"
                bad[key] += 1
                examples.setdefault(key, line)
            fields = layout[cls].values() if primary else [cont]
            for f in fields:
                v = f.read(line)
                if v.strip() and not patterns[f.fmt].fullmatch(v):
                    key = f"{cls} {f.name} (cols {f.start}-{f.end}) is not {f.fmt}"
                    bad[key] += 1
                    examples.setdefault(key, line)
        if bad:
            raise SchemaGuardError("\n".join(
                [f"{contract.builder}: {contract.input_file} fields no longer fit "
                 f"the committed layout (packtools/schemas/{contract.layout_snapshot}): "
                 f"a shifted, widened or retyped field. A human must review this "
                 f"and refresh the snapshot:"] + _first_bad(bad, examples)))

    def _check_record_required(self, contract: RecordContract, input_dir: Path) -> None:
        layout = self._record_layout(contract)
        found: Counter = Counter()
        blank: Counter = Counter()
        examples: dict[str, str] = {}
        for line, cls, primary in self._records(contract, input_dir, layout):
            if not primary:
                continue
            found[cls] += 1
            for f in layout[cls].values():
                if not f.nullable and not f.read(line).strip():
                    key = f"{cls} {f.name} (cols {f.start}-{f.end}) is blank"
                    blank[key] += 1
                    examples.setdefault(key, line)
        absent = sorted(contract.record_classes - set(found))
        if absent:
            raise SchemaGuardError(
                f"{contract.builder}: {contract.input_file} has no {', '.join(absent)} "
                f"record(s), which the builder reads (a class gone or recoded "
                f"silently empties its tables).")
        if blank:
            raise SchemaGuardError("\n".join(
                [f"{contract.builder}: {contract.input_file} leaves fields the "
                 f"builder needs blank:"] + _first_bad(blank, examples)))

    def _check_record_enums(self, contract: RecordContract, input_dir: Path) -> None:
        layout = self._record_layout(contract)
        seen: dict[tuple[str, str], set[str]] = {
            (cls, name): set() for cls, names in contract.enum_fields.items()
            for name in names}
        for line, cls, primary in self._records(contract, input_dir, layout):
            if not primary:
                continue
            for name in contract.enum_fields.get(cls, ()):
                v = layout[cls][name].read(line).strip()
                if v:
                    seen[(cls, name)].add(v)
        for (cls, name), values in sorted(seen.items()):
            allowed = contract.enum_fields[cls][name]
            unknown = values - set(allowed)
            if unknown:
                raise SchemaGuardError(
                    f"{contract.builder}: {cls} {name} has unknown value(s) "
                    f"{sorted(unknown)}, not in the known set {sorted(allowed)}. "
                    f"If this is a real new code, make the builder and its readers "
                    f"handle it, then add it here.")

    def check_inputs(self, source, input_dir) -> list[str]:
        """Run checks 1-3. Returns the layers that ran and passed (for the job
        summary); ``[]`` means this builder has no contract."""
        contract = self._contract(source)
        if contract is None:
            return []
        input_dir = Path(input_dir)
        self._check_structure(contract, input_dir)
        self._check_headers(contract, input_dir)
        passed = ["structure", "headers"]
        if getattr(contract, "enum_columns", None) or getattr(contract, "enum_fields", None):
            self._check_enums(contract, input_dir)
            passed.append("enums")
        return passed

    # -- persisted results (pack reports, AER-4100) -------------------------
    def evaluate_inputs(self, source, input_dir) -> list["LayerResult"]:
        """Run layers 1-3 like :meth:`check_inputs`, but run every layer and
        return one :class:`LayerResult` each instead of raising on the first
        break, so a pack report can record all three. Empty for a builder
        with no contract."""
        contract = self._contract(source)
        if contract is None:
            return []
        input_dir = Path(input_dir)
        return [_run_layer(1, "structure", self._check_structure, contract, input_dir),
                _run_layer(2, "headers", self._check_headers, contract, input_dir),
                _run_layer(3, "enums", self._check_enums, contract, input_dir)]

    def evaluate_output(self, source, pack_path) -> "LayerResult | None":
        """Layer 4 as a result, not a raise. None for a builder with no
        contract."""
        if self._contract(source) is None:
            return None
        return _run_layer(4, "floors", lambda: self.check_output(source, pack_path))

    # -- check 4 -----------------------------------------------------------
    def check_output(self, source, pack_path) -> list[tuple[str, int, int]]:
        """Run check 4. Returns (table, rows, floor) for each floored table
        (for the job summary); ``[]`` means this builder has no contract."""
        contract = self._contract(source)
        if contract is None:
            return []
        name = Path(pack_path).name
        con = sqlite3.connect(str(pack_path))
        try:
            tables = [row[0] for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%'")]
            counts = {t: con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                      for t in tables}
            # (a) ANY empty table is a red flag -- a silent parse failure ships
            #     near-empty data. Fails even for a table with no declared floor.
            for t in tables:
                if counts[t] == 0:
                    raise SchemaGuardError(
                        f"{contract.builder}: table '{t}' is EMPTY in {name} -- a "
                        f"silent parse failure ships near-empty data; refusing.")
            # (b) each floored table must exist and clear its floor.
            for table, floor in contract.floors.items():
                if table not in counts:
                    raise SchemaGuardError(
                        f"{contract.builder}: built pack {name} has no '{table}' "
                        f"table (output schema changed or the build failed).")
                if counts[table] < floor:
                    raise SchemaGuardError(
                        f"{contract.builder}: table '{table}' has {counts[table]} "
                        f"rows in {name}, below the floor of {floor} -- suspect a "
                        f"truncated upstream file or a parse break.")
        finally:
            con.close()
        return [(t, counts[t], f) for t, f in contract.floors.items()]


@dataclass(frozen=True)
class LayerResult:
    """One guard layer's outcome. ``message`` is the SchemaGuardError text
    on a break, "" when the layer held."""
    layer: int
    name: str
    ok: bool
    message: str = ""


def _run_layer(layer: int, name: str, fn, *args) -> LayerResult:
    try:
        fn(*args)
    except SchemaGuardError as e:
        return LayerResult(layer, name, False, str(e))
    return LayerResult(layer, name, True)


class _NullGuard:
    """A do-nothing guard for callers/tests that don't exercise real FAA data
    (e.g. the orchestrator tests, which inject fake builders + fake inputs)."""

    def check_inputs(self, source, input_dir) -> None:
        return None              # None, not []: "not run", not "no contract"

    def check_output(self, source, pack_path) -> None:
        return None


#: the guard the pipeline uses by default (real contracts + committed snapshots)
DEFAULT = SchemaGuard()
#: inject this where there is no real FAA data to check
NULL_GUARD = _NullGuard()
