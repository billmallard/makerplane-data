# SPDX-License-Identifier: Apache-2.0
"""Schema guard — the pipeline data-contract gate (docs/nasr_2601_dpn_prep.md 8).

Synthetic fixtures via tmp_path (no network, no FAA data), plus a
self-consistency check of the REAL committed contracts and an optional smoke
test against the on-disk current-cycle inputs when present (gitignored).
"""

import csv
import datetime as dt
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from packtools import signing
from packtools.manifest import Manifest
from packtools.run_cyclical import CyclicalRunner, PipelineFailure
from packtools.schema_guard import (CONTRACTS, DEFAULT, NULL_GUARD, SCHEMAS_DIR,
                                     Contract, RecordContract, SchemaGuard,
                                     SchemaGuardError, _layout_columns, _structure_rows)
from packtools.sources import SOURCES
from packtools.upload import LocalStore
from tests.gatefake import STANDIN, standin_reporter

REPO = Path(__file__).resolve().parent.parent

# --- a small synthetic contract, independent of the real FAA schemas -------
DEMO = Contract(
    builder="demo",
    required_columns={"DEMO_BASE.csv": frozenset({"ID", "LAT"})},
    structure_snapshots=("DEMO_structure.csv",),
    enum_columns={"DEMO_BASE.csv": {"CODE": frozenset({"A", "B"})}},
    floors={"widgets": 3},
)
DEMO_ROWS = [
    ("DEMO_BASE", "ID", "4", "VARCHAR", "No"),
    ("DEMO_BASE", "CODE", "2", "VARCHAR", "No"),
    ("DEMO_BASE", "LAT", "(10,8)", "NUMBER", "No"),
]
DEMO_SRC = SimpleNamespace(builder="demo", pack_id="demo-conus")


def _write_structure(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["CSV File", "Column Name", "Max Length", "Data Type", "Nullable"])
        w.writerows(rows)


def _write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def _guard(tmp_path):
    """A SchemaGuard driving the DEMO contract off a temp snapshot dir."""
    sdir = tmp_path / "schemas"
    sdir.mkdir()
    _write_structure(sdir / "DEMO_structure.csv", DEMO_ROWS)
    return SchemaGuard(contracts={"demo": DEMO}, schemas_dir=sdir)


def _input(tmp_path, *, structure_rows=DEMO_ROWS, header=("ID", "CODE", "LAT"),
           data_rows=(("1", "A", "34.0"), ("2", "B", "35.0")),
           include_structure=True):
    idir = tmp_path / "in"
    idir.mkdir()
    if include_structure:
        _write_structure(idir / "DEMO_CSV_DATA_STRUCTURE.csv", structure_rows)
    _write_csv(idir / "DEMO_BASE.csv", list(header), [list(r) for r in data_rows])
    return idir


def _sqlite(path, tables):
    con = sqlite3.connect(str(path))
    for t, n in tables.items():
        con.execute(f'CREATE TABLE "{t}" (x INTEGER)')
        con.executemany(f'INSERT INTO "{t}" VALUES (?)', [(i,) for i in range(n)])
    con.commit()
    con.close()
    return path


# --- persisted results (pack reports, AER-4100) ------------------------------

def test_evaluate_inputs_records_every_layer_without_raising(tmp_path):
    # Structure drifts AND an unknown enum value: the raising API stops at
    # layer 1; the report API records all three layers.
    idir = _input(tmp_path, structure_rows=DEMO_ROWS + [
        ("DEMO_BASE", "EXTRA", "1", "VARCHAR", "Yes")],
        data_rows=(("1", "Z", "34.0"),))
    res = _guard(tmp_path).evaluate_inputs(DEMO_SRC, idir)
    assert [(r.layer, r.name, r.ok) for r in res] == [
        (1, "structure", False), (2, "headers", True), (3, "enums", False)]
    assert "EXTRA" in res[0].message and "'Z'" in res[2].message
    assert res[1].message == ""


def test_evaluate_output_floor_result(tmp_path):
    g = _guard(tmp_path)
    assert g.evaluate_output(DEMO_SRC, _sqlite(tmp_path / "ok.sqlite", {"widgets": 3})).ok
    low = g.evaluate_output(DEMO_SRC, _sqlite(tmp_path / "low.sqlite", {"widgets": 2}))
    assert not low.ok and "below the floor" in low.message


def test_evaluate_no_contract_is_empty(tmp_path):
    g = _guard(tmp_path)
    other = SimpleNamespace(builder="obstacles")
    assert g.evaluate_inputs(other, tmp_path) == []
    assert g.evaluate_output(other, tmp_path / "x.sqlite") is None


# --- check 1: structure snapshot diff --------------------------------------

def test_structure_identical_passes(tmp_path):
    # returns the layers that ran, for the job summary (AER-4098)
    assert _guard(tmp_path).check_inputs(DEMO_SRC, _input(tmp_path)) == [
        "structure", "headers", "enums"]


def test_structure_added_column_fails(tmp_path):
    idir = _input(tmp_path, structure_rows=DEMO_ROWS + [
        ("DEMO_BASE", "PAVEMENT_CLASS", "1", "VARCHAR", "Yes")])
    with pytest.raises(SchemaGuardError) as e:
        _guard(tmp_path).check_inputs(DEMO_SRC, idir)
    assert "PAVEMENT_CLASS" in str(e.value)


def test_structure_removed_column_fails(tmp_path):
    idir = _input(tmp_path, structure_rows=[r for r in DEMO_ROWS if r[1] != "LAT"],
                  header=("ID", "CODE"), data_rows=(("1", "A"), ("2", "B")))
    with pytest.raises(SchemaGuardError) as e:
        _guard(tmp_path).check_inputs(DEMO_SRC, idir)
    assert "LAT" in str(e.value)


def test_structure_width_change_fails(tmp_path):
    # PCN 3->4 shape: same column, different Max Length.
    widened = [r if r[1] != "LAT" else ("DEMO_BASE", "LAT", "(11,8)", "NUMBER", "No")
               for r in DEMO_ROWS]
    with pytest.raises(SchemaGuardError) as e:
        _guard(tmp_path).check_inputs(DEMO_SRC, _input(tmp_path, structure_rows=widened))
    assert "LAT" in str(e.value)


def test_structure_missing_file_fails(tmp_path):
    idir = _input(tmp_path, include_structure=False)
    with pytest.raises(SchemaGuardError) as e:
        _guard(tmp_path).check_inputs(DEMO_SRC, idir)
    assert "DATA_STRUCTURE" in str(e.value)


def test_structure_ignores_unconsumed_files(tmp_path):
    # Churn in a file we don't consume must never block us.
    rows = DEMO_ROWS + [("DEMO_OTHER", "WHATEVER", "9", "VARCHAR", "Yes")]
    _guard(tmp_path).check_inputs(DEMO_SRC, _input(tmp_path, structure_rows=rows))


def test_missing_snapshot_fails(tmp_path):
    guard = SchemaGuard(contracts={"demo": DEMO}, schemas_dir=tmp_path / "empty")
    with pytest.raises(SchemaGuardError) as e:
        guard.check_inputs(DEMO_SRC, _input(tmp_path))
    assert "snapshot" in str(e.value).lower()


# --- check 2: required headers ---------------------------------------------

def test_required_header_missing_fails(tmp_path):
    # LAT is in the structure (check 1 passes) but absent from the CSV header.
    idir = _input(tmp_path, header=("ID", "CODE"),
                  data_rows=(("1", "A"), ("2", "B")))
    # keep structure and header consistent for check 1, break only the header:
    _write_structure(idir / "DEMO_CSV_DATA_STRUCTURE.csv", DEMO_ROWS)
    with pytest.raises(SchemaGuardError) as e:
        _guard(tmp_path)._check_headers(DEMO, idir)
    assert "LAT" in str(e.value)


def test_extra_header_column_passes(tmp_path):
    # A superset header is fine; additions are check 1's job, not check 2's.
    idir = _input(tmp_path, header=("ID", "CODE", "LAT", "SURPRISE"),
                  data_rows=(("1", "A", "34.0", "x"),))
    _guard(tmp_path)._check_headers(DEMO, idir)


# --- check 3: enum vocabulary ----------------------------------------------

def test_enum_known_values_pass(tmp_path):
    _guard(tmp_path)._check_enums(DEMO, _input(tmp_path))


def test_enum_unknown_value_fails(tmp_path):
    # 'ZZ' stands in for an unannounced new designation (the SP scenario).
    idir = _input(tmp_path, data_rows=(("1", "A", "34.0"), ("2", "ZZ", "35.0")))
    with pytest.raises(SchemaGuardError) as e:
        _guard(tmp_path)._check_enums(DEMO, idir)
    assert "ZZ" in str(e.value)


# --- check 4: output floors ------------------------------------------------

def test_floor_met_passes(tmp_path):
    DEMO_SRC_OK = SimpleNamespace(builder="demo")
    assert _guard(tmp_path).check_output(
        DEMO_SRC_OK, _sqlite(tmp_path / "p.sqlite", {"widgets": 5})) == [("widgets", 5, 3)]


def test_below_floor_fails(tmp_path):
    with pytest.raises(SchemaGuardError) as e:
        _guard(tmp_path).check_output(DEMO_SRC, _sqlite(tmp_path / "p.sqlite", {"widgets": 2}))
    assert "floor" in str(e.value)


def test_empty_floored_table_fails(tmp_path):
    with pytest.raises(SchemaGuardError) as e:
        _guard(tmp_path).check_output(DEMO_SRC, _sqlite(tmp_path / "p.sqlite", {"widgets": 0}))
    assert "EMPTY" in str(e.value)


def test_empty_unfloored_table_fails(tmp_path):
    # An empty table with no declared floor still fails (silent-parse guard).
    p = _sqlite(tmp_path / "p.sqlite", {"widgets": 5, "extra": 0})
    with pytest.raises(SchemaGuardError) as e:
        _guard(tmp_path).check_output(DEMO_SRC, p)
    assert "extra" in str(e.value)


def test_missing_floored_table_fails(tmp_path):
    p = _sqlite(tmp_path / "p.sqlite", {"other": 5})
    with pytest.raises(SchemaGuardError) as e:
        _guard(tmp_path).check_output(DEMO_SRC, p)
    assert "widgets" in str(e.value)


def test_no_contract_is_noop(tmp_path):
    src = SimpleNamespace(builder="obstacles")
    guard = _guard(tmp_path)
    assert guard.check_inputs(src, tmp_path) == []                 # no raise
    assert guard.check_output(src, _sqlite(tmp_path / "p.sqlite", {"t": 0})) == []


# --- orchestrator integration ----------------------------------------------

TODAY = dt.date(2026, 6, 14)


def _fake_fetch(url, work_dir, member=None):
    d = Path(work_dir) / "extracted"
    d.mkdir(parents=True, exist_ok=True)
    (d / "input.csv").write_text("dummy")
    return d


def _fake_build(input_dir, out_path):
    con = sqlite3.connect(str(out_path))
    con.execute("CREATE TABLE t (x INTEGER)")
    con.execute("INSERT INTO t VALUES (1)")
    con.commit()
    con.close()
    return Path(out_path)


class _FailOne:
    """A guard that fails exactly one builder's inputs; everything else passes."""

    def __init__(self, builder):
        self.builder = builder

    def check_inputs(self, source, input_dir):
        if source.builder == self.builder:
            raise SchemaGuardError(f"synthetic contract break for {source.builder}")

    def check_output(self, source, pack_path):
        pass


def _runner(tmp_path, guard):
    sk, _pub = signing.generate_keypair()
    store = LocalStore(tmp_path / "r2")
    runner = CyclicalRunner(reporter=standin_reporter,
        store=store, secret=sk, work_dir=tmp_path / "work",
        fetcher=_fake_fetch,
        builders={"airports": _fake_build, "obstacles": _fake_build},
        guard=guard, today=TODAY)
    return runner, store


def test_one_failed_source_still_publishes_others_and_run_fails(tmp_path):
    runner, store = _runner(tmp_path, _FailOne("airports"))
    with pytest.raises(PipelineFailure):
        runner.run([SOURCES["airports-conus"], SOURCES["obstacles-conus"]])

    # obstacles still built + uploaded; airports shipped nothing.
    assert store.exists("packs/obstacles-conus-260611.pack")
    assert not store.exists("packs/airports-conus-2606.pack")
    # the manifest for the healthy source was still signed + uploaded.
    raw = store.get_bytes("manifest.json")
    assert raw is not None
    ids = {p.id for p in Manifest.from_bytes(raw).packs}
    assert "obstacles-conus" in ids and "airports-conus" not in ids


def test_null_guard_run_is_unchanged(tmp_path):
    runner, store = _runner(tmp_path, NULL_GUARD)
    m = runner.run([SOURCES["airports-conus"], SOURCES["obstacles-conus"]])   # no raise
    ids = {p.id for p in m.packs}
    assert {"airports-conus", "obstacles-conus"} <= ids


def test_job_summary_shows_layers_floors_failures_and_skips(tmp_path, monkeypatch):
    # AER-4098: the public run page must show what was checked. airports runs
    # the DEMO contract end to end (all three input layers + a floor);
    # obstacles has no contract; the next airports cycle fails its floor.
    import dataclasses
    summary_file = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_file))
    sdir = tmp_path / "schemas"
    sdir.mkdir()
    _write_structure(sdir / "DEMO_structure.csv", DEMO_ROWS)
    guard = SchemaGuard(contracts={"airports": dataclasses.replace(DEMO, builder="airports")},
                        schemas_dir=sdir)

    def fetch(url, work_dir, member=None):
        d = Path(work_dir) / "in"
        if not d.exists():
            d.mkdir(parents=True)
            _write_structure(d / "DEMO_CSV_DATA_STRUCTURE.csv", DEMO_ROWS)
            _write_csv(d / "DEMO_BASE.csv", ["ID", "CODE", "LAT"], [["1", "A", "34.0"]])
        return d

    def build(input_dir, out_path):
        rows = 2 if "2607" in Path(out_path).name else 5        # 2607 is below the floor
        Path(out_path).unlink(missing_ok=True)
        return _sqlite(out_path, {"widgets": rows})

    runner, store = _runner(tmp_path, guard)
    runner.fetcher = fetch
    runner.builders = {"airports": build, "obstacles": _fake_build}
    with pytest.raises(PipelineFailure):
        runner.run([SOURCES["airports-conus"], SOURCES["obstacles-conus"]])

    rows = {tuple(c.strip() for c in line.strip("|").split("|")[:5])
            for line in summary_file.read_text().splitlines() if line.startswith("| a")
            or line.startswith("| o")}
    # TV3: the per-pack checks come from the test record the publish gate
    # judged; a pack that failed before the gate says it has no record.
    assert ("airports-conus", "2606", "built + uploaded", "accepted") == next(
        r[:4] for r in rows if r[:2] == ("airports-conus", "2606"))
    assert ("airports-conus", "2607", "FAIL (SchemaGuardError)",
            "none: no pack reached the gate") == next(
        r[:4] for r in rows if r[:2] == ("airports-conus", "2607"))
    assert ("obstacles-conus", "260611", "built + uploaded", "accepted") == next(
        r[:4] for r in rows if r[:2] == ("obstacles-conus", "260611"))
    text = summary_file.read_text()
    assert "### airports-conus 2606: accepted by the publish gate" in text
    assert "### airports-conus 2607" not in text
    assert "| SG-004 | pass | yes |" in text           # rendered from the record
    assert "this run is red" in summary_file.read_text()

    # A re-run records the skip-if-present decisions too.
    summary_file.unlink()
    with pytest.raises(PipelineFailure):
        runner.run([SOURCES["airports-conus"], SOURCES["obstacles-conus"]])
    text = summary_file.read_text()
    assert "| airports-conus | 2606 | skip (present) |" in text
    assert "| obstacles-conus | 260611 | skip (present) |" in text


def test_no_summary_written_off_actions(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    runner, store = _runner(tmp_path, NULL_GUARD)
    runner.run([SOURCES["obstacles-conus"]])
    assert "0 not run" in runner.summary_markdown()     # the record's tally is stated
    assert not list(tmp_path.glob("*.md"))


# --- the real committed contracts ------------------------------------------

def test_real_contracts_self_consistent():
    """Every required/enum column in the real CONTRACTS exists in the committed
    snapshot for its file -- catches a snapshot/contract typo at test time.
    The fixed-width (CIFP) contracts are checked in test_schema_guard_records."""
    for contract in CONTRACTS.values():
        if isinstance(contract, RecordContract):
            continue
        cols_by_file: dict[str, set[str]] = {}
        for snap in contract.structure_snapshots:
            for csv_file, col, *_ in _structure_rows(SCHEMAS_DIR / snap):
                cols_by_file.setdefault(csv_file, set()).add(col)
        for fname, snap in contract.layouts.items():
            cols_by_file[fname[:-4]] = {c.name for c in _layout_columns(SCHEMAS_DIR / snap)}
        for fname, required in contract.required_columns.items():
            have = cols_by_file.get(fname[:-4], set())
            assert required <= have, (
                f"{contract.builder}: {fname} required columns not in snapshot: "
                f"{sorted(set(required) - have)}")
        for fname, cols in contract.enum_columns.items():
            have = cols_by_file.get(fname[:-4], set())
            for col in cols:
                assert col in have, f"{contract.builder}: enum col {fname}.{col} not in snapshot"


def test_airports_contract_guards_vgsi_fields():
    """VG1/CAP-123: build_airport_db now reads VGSI_CODE + VISUAL_GLIDE_PATH_ANGLE
    from APT_RWY_END, so the guard must require them — a rename upstream should
    fail the run loudly, not silently drop the data (schema_guard's own invariant:
    required_columns == every column the builder reads)."""
    required = CONTRACTS["airports"].required_columns["APT_RWY_END.csv"]
    assert {"VGSI_CODE", "VISUAL_GLIDE_PATH_ANGLE"} <= set(required)


def _airports_input(tmp_path, *, drop=()):
    """Every APT CSV the real airports contract reads, header only, with the
    named columns left out of whichever file carries them."""
    idir = tmp_path / "apt"
    idir.mkdir(parents=True)
    for fname, cols in CONTRACTS["airports"].required_columns.items():
        _write_csv(idir / fname, sorted(set(cols) - set(drop)), [])
    return idir


def test_airports_contract_refuses_apt_base_without_icao_id(tmp_path):
    """FPA4: build_airport_db reads APT_BASE.ICAO_ID into airports.icao_id and
    the readers name airports by it (PANC, not KANC). If a NASR cycle dropped
    or renamed it, the column would ship empty and Alaska, Hawaii and the
    territories would fall back to the K rule with no alarm."""
    guard = SchemaGuard()
    guard._check_headers(CONTRACTS["airports"], _airports_input(tmp_path / "ok"))
    with pytest.raises(SchemaGuardError) as e:
        guard._check_headers(CONTRACTS["airports"],
                             _airports_input(tmp_path / "bad", drop={"ICAO_ID"}))
    assert "APT_BASE.csv" in str(e.value)
    assert "ICAO_ID" in str(e.value)


def test_airports_contract_refuses_apt_base_without_site_type_code(tmp_path):
    """NRSTHELI1: build_airport_db reads APT_BASE.SITE_TYPE_CODE into
    airports.site_type, and pyEfis leaves heliports off a fixed-wing
    aircraft's nearest list by it. If a NASR cycle dropped or renamed it, the
    pack would ship without the facility type and heliports would come back
    on every fixed-wing list with no alarm."""
    guard = SchemaGuard()
    guard._check_headers(CONTRACTS["airports"], _airports_input(tmp_path / "ok"))
    with pytest.raises(SchemaGuardError) as e:
        guard._check_headers(CONTRACTS["airports"],
                             _airports_input(tmp_path / "bad", drop={"SITE_TYPE_CODE"}))
    assert "APT_BASE.csv" in str(e.value)
    assert "SITE_TYPE_CODE" in str(e.value)


def test_navaids_contract_guards_hpf_holds():
    """HOLDFIX3: the navaids pack takes its published holds from the NASR HPF
    zip, so the guard must require the columns the holds tables are built from
    and police the vocabularies that change what a course or a turn means."""
    contract = CONTRACTS["navaids"]
    base = contract.required_columns["HPF_BASE.csv"]
    assert {"COURSE_INBOUND_DEG", "TURN_DIRECTION", "LEG_LENGTH_DIST",
            "FIX_ID", "ICAO_REGION_CODE", "NAV_ID", "NAV_TYPE"} <= set(base)
    assert {"SPEED_RANGE", "ALTITUDE"} <= set(contract.required_columns["HPF_SPD_ALT.csv"])
    assert "CHARTING_TYPE_DESC" in contract.required_columns["HPF_CHRT.csv"]
    assert {"STATE_CODE", "COUNTRY_CODE"} <= set(base)
    assert {"STATE_CODE", "COUNTRY_CODE"} <= set(contract.required_columns["NAV_BASE.csv"])
    assert {"ICAO_REGION_CODE", "STATE_CODE", "COUNTRY_CODE"} <= set(
        contract.required_columns["FIX_BASE.csv"])
    assert "HPF_structure.csv" in contract.structure_snapshots
    enums = contract.enum_columns["HPF_BASE.csv"]
    assert enums["TURN_DIRECTION"] == {"L", "R"}
    assert enums["AZIMUTH"] == {"RAD", "CRS", "BRG", "RNAV"}


@pytest.mark.parametrize("col", ["MAG_VARN", "MAG_VARN_HEMIS", "MAG_VARN_YEAR"])
def test_navaids_contract_refuses_nav_base_without_declination(tmp_path, col):
    """BRF21 (AER-7942): build_navaid_db reads NAV_BASE's MAG_VARN,
    MAG_VARN_HEMIS and MAG_VARN_YEAR into navaids.declination / declination_year
    with .get(). If a NASR cycle dropped or renamed one, every VOR would ship
    with no station declination and pyEfis would refuse every radial-defined
    waypoint as an old pack, with no alarm at build time."""
    def navaids_input(sub, drop=()):
        idir = tmp_path / sub
        idir.mkdir()
        for fname, cols in CONTRACTS["navaids"].required_columns.items():
            _write_csv(idir / fname, sorted(set(cols) - set(drop)), [])
        return idir

    guard = SchemaGuard()
    guard._check_headers(CONTRACTS["navaids"], navaids_input("ok"))
    with pytest.raises(SchemaGuardError) as e:
        guard._check_headers(CONTRACTS["navaids"], navaids_input("bad", {col}))
    assert "NAV_BASE.csv" in str(e.value)
    assert col in str(e.value)


def test_navaids_holds_floors_refuse_a_truncated_hpf(tmp_path):
    """HOLDFIX3: a pack whose holds came through a truncated HPF zip must not
    ship. Floors are half the 2613 build (15301 holds, 17597 limit rows)."""
    src = SimpleNamespace(builder="navaids")
    good = {"navaids": 1600, "fixes": 70170, "awy_segments": 17228,
            "holds": 15301, "hold_limits": 17597}
    assert ("holds", 15301, 7600) in DEFAULT.check_output(src, _sqlite(tmp_path / "ok.sqlite", good))
    for table in ("holds", "hold_limits"):
        with pytest.raises(SchemaGuardError) as e:
            DEFAULT.check_output(src, _sqlite(tmp_path / f"{table}.sqlite",
                                              {**good, table: 100}))
        assert table in str(e.value) and "floor" in str(e.value)


@pytest.mark.parametrize("builder,rel", [
    # navaids pins to 2612: the contract now consumes the HPF zip (HOLDFIX3,
    # docs/hpf_holds.md), which a 2607 input directory never fetched, so 2607
    # would now correctly fail on the missing HPF files.
    ("navaids", "work/localwork/navaids-conus/2612/extracted"),
    # airports pins to 2609: APT_structure.csv was refreshed for the NASR 26-01
    # DPN (PCN -> PCN_PCR_NUMBER + PAVEMENT_CLASSIFICATION), so the current-cycle
    # acceptance input is 2609. The 2607 APT inputs carry the old PCN column and
    # would now correctly fail the refreshed guard (issue #31).
    ("airports", "work/localwork/airports-conus/2609/extracted"),
])
def test_current_cycle_inputs_pass_the_guard(builder, rel):
    """The DEFAULT guard must NOT false-positive on the current real inputs
    (8.6 acceptance). Skipped where the gitignored FAA inputs aren't on disk."""
    idir = REPO / rel
    if not idir.exists():
        pytest.skip(f"local FAA inputs not present: {idir}")
    DEFAULT.check_inputs(SimpleNamespace(builder=builder, pack_id=f"{builder}-conus"), idir)
