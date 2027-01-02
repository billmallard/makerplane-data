# SPDX-License-Identifier: Apache-2.0
"""Pack test record: ``packtool report`` and ``packtool report --check``.

Writes the ``pack-report/1`` record (docs/pack_report.md) for one pack file:
the check catalogue for the pack's kind (testing-visibility plan section
4.3; v1 in TV2, the v2 cross-source, golden-fact, per-state and terrain
checks in TV7), what each check measured, and what each one **cannot**
catch. Then
``--check`` re-runs the open checks on a downloaded pack and diffs the
result against the published record (plan section 5.5).

The record is evidence, not a verdict on the pack. A check can pass; a pack
is never "passed".

Every number a check reports is a pure function of the pack bytes (plus,
where stated, the previous edition, the upstream inputs, or the pyEfis
checkout), so anyone with the same inputs gets the same record. Nothing
here prints local paths into a record.

QA reviews each kind's check definitions and thresholds before they first
gate a publish (plan section 4.4, AER-4102). The thresholds below are the
author's proposals until that review lands; QA decides what to accept.
"""

from __future__ import annotations

import array
import datetime as _dt
import hashlib
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import admin1, arinc424, device_probe, gnss, golden, packmeta, terrain_ref
from .manifest import NOTICE, ORIGINS
from .packmeta import KIND_RECORDS, KINDS
from .regions import load_regions, tile_sw_corner
from .signing import sha256_file

SCHEMA = "pack-report/1"
RECORDS = ("build", "retro", "rejected")
STATUSES = ("pass", "warn", "fail", "not-run")
REPO = "billmallard/makerplane-data"

# --- Thresholds --------------------------------------------------------------
# ROW_DELTA_WARN, the GEO-002 allowance and OSM_REGION_DROP_WARN are accepted
# by QA only as provisional warn levels (AER-4102 C7); the record says so.
PROVISIONAL = ("no edition-to-edition baseline yet (one published pair per kind when "
               "set); a warn level for a person to look at, to be re-set once enough "
               "records exist (AER-4102)")
#: ROW-002: a table whose row count moves more than this against the previous
#: edition is a warn that needs a build note.
ROW_DELTA_WARN = 0.10
#: GEO-002: rows outside the US coverage envelope may grow by this many rows
#: or this fraction (whichever is larger) before the check warns.
GEO_OUTSIDE_GROWTH_ROWS = 25
GEO_OUTSIDE_GROWTH_FRACTION = 0.10
#: PROC-FIX-001: legs naming a fix the build could not place. Until
#: AER-5612 this was a 0.5% regression bound, carried from 2610 (950 of
#: 201,030) and 2611 (941 of 200,853); it let 556 procedures that pyEfis
#: refuses ship. Now any such leg outside the builder's declared source gaps
#: warns. The builder refuses those legs itself, so this catches a pack built
#: some other way, or before that gate.
#: PROC-MSA-003: plausible MSA sector values. An MSA is 1,000 ft above the
#: highest obstacle in the sector, so nothing lower is possible; 2611 runs
#: 1,300 to 16,000 ft. Radii are 25 nm unless extended to take in the
#: airport; 2611 runs 25 to 37 nm (KASX, centred on IWD).
MSA_ALT_MIN_FT = 1000
MSA_ALT_MAX_FT = 20000
MSA_RADIUS_MIN_NM = 10
MSA_RADIUS_MAX_NM = 50
#: PROC-MSA-004: MSA records whose centre fix the build could not place.
#: 2611 measured 1 of 6,058 (KHRJ's HQT, an NDB the file does not define).
MSA_UNRESOLVED_MAX_FRACTION = 0.001
#: PROC-FAS-*: added by AER-5623, not yet reviewed by QA (plan section 4.4).
FAS_REVIEW = ("AER-5623: QA has not reviewed this check's definition, so it cannot "
              "stop a publish yet")
#: PROC-MORA-001: Grid MORA band floor, 50% of the 241 bands in 2611
#: (rounded down), by the SG-004 convention.
PROC_MORA_BAND_FLOOR = 120
#: PROC-MORA-003: plausible Grid MORA range in feet. Floor: the 1,000 ft
#: non-mountainous buffer over sea level. Ceiling: Denali (20,310 ft) plus
#: the 2,000 ft mountainous buffer, with room to spare. 2611 spans 1,400 to
#: 22,700.
PROC_MORA_MIN_FT = 1_000
PROC_MORA_MAX_FT = 25_000
#: OSM-001: a region's feature count dropping by more than this warns; a
#: region that had at least OSM_REGION_MIN features and now has none fails.
OSM_REGION_DROP_WARN = 0.10
OSM_REGION_MIN = 100
#: RIV-001: line floors per class, by the SG-004 convention (half an observed
#: build, rounded down to the hundred): the 2026-12-29 CONUS build held
#: 204,117 river and 112,431 canal lines.
RIV_CLASS_FLOORS = {"river": 102_000, "canal": 56_200}
#: RIV-002: places a major river runs, each of which must have a rank-1
#: river line within RIV_MAJOR_KM: (river, lat, lon), a bridge or a city
#: waterfront on the main stem.
RIV_MAJOR_POINTS = [
    ("Mississippi at St. Louis", 38.6290, -90.1790),
    ("Mississippi at Memphis", 35.1530, -90.0610),
    ("Missouri at Kansas City", 39.1200, -94.5900),
    ("Ohio at Cincinnati", 39.0920, -84.5100),
    ("Columbia at Portland", 45.6190, -122.6750),
    ("Colorado at Glenwood Springs", 39.5480, -107.3250),
    ("Rio Grande at Albuquerque", 35.0900, -106.6800),
    ("Snake at Lewiston", 46.4250, -117.0300),
    ("Tennessee at Chattanooga", 35.0600, -85.3100),
    ("Sacramento at Sacramento", 38.5800, -121.5080),
    ("Arkansas at Little Rock", 34.7500, -92.2700),
]
RIV_MAJOR_KM = 2.0
#: RIV-003: the lines each contiguous state and DC must hold, binned like
#: OSM-002: half its count in the 2026-12-29 build, rounded down (RIV-001's
#: convention). A state's floor has to scale with its own count, because
#: border and coastal cells keep lines from a neighbour or offshore: with a
#: state's own lines gone, up to 22% of its count stays binned to it (Rhode
#: Island, 65 of 293), and Florida keeps 682, more than Rhode Island holds.
#: QA review on makerplane-data#521.
RIV_STATE_FLOORS = {
    "US-AL": 914, "US-AR": 710, "US-AZ": 2_756, "US-CA": 9_198, "US-CO": 7_343,
    "US-CT": 806, "US-DC": 18, "US-DE": 301, "US-FL": 9_233, "US-GA": 1_399,
    "US-IA": 2_415, "US-ID": 4_719, "US-IL": 1_854, "US-IN": 1_311, "US-KS": 1_153,
    "US-KY": 548, "US-LA": 3_885, "US-MA": 1_359, "US-MD": 814, "US-ME": 2_453,
    "US-MI": 6_083, "US-MN": 16_460, "US-MO": 1_540, "US-MS": 672, "US-MT": 4_408,
    "US-NC": 4_776, "US-ND": 2_042, "US-NE": 2_578, "US-NH": 1_082, "US-NJ": 1_786,
    "US-NM": 1_960, "US-NV": 927, "US-NY": 2_398, "US-OH": 1_490, "US-OK": 1_335,
    "US-OR": 2_027, "US-PA": 3_185, "US-RI": 146, "US-SC": 7_262, "US-SD": 1_799,
    "US-TN": 1_399, "US-TX": 22_426, "US-UT": 2_549, "US-VA": 2_791, "US-VT": 747,
    "US-WA": 3_664, "US-WI": 4_943, "US-WV": 489, "US-WY": 1_460,
}
#: TER-004: how many native tiles to sample, and the plausible range.
TER_SAMPLE_TILES = 16
TER_ELEV_MIN_M = -500
TER_ELEV_MAX_M = 9000
TER_VOID_MAX_FRACTION = 0.5

# --- catalogue v2 (TV7) thresholds: proposals pending QA review -------------
#: The v2 checks are new and QA has not reviewed them (plan section 4.4), so
#: none of them can stop a publish yet: they carry ``review`` (below) and
#: publish_blockers passes over them. Removing ``review`` is QA's call.
#: CHT-001's limits are about 1.5 times the worst judged chart of edition
#: 2026-12-24 (docs/charts.md, "Registration").
CHT_PROVISIONAL = ("limits set from one edition (2026-12-24), about 1.5 times its worst "
                   "judged chart; QA has not reviewed them")
#: PLT-002: the plate records a plates region may gain or lose against its
#: previous edition. Measured 2613 -> 2701 on the FAA's metafile: 24,012 ->
#: 24,010 records nationally, 100 of them added, changed or withdrawn; a
#: region moving 5% is thousands of charts, not a cycle's amendments.
PLT_DELTA_MAX = 0.05
PLT_PROVISIONAL = ("set from one pair of FAA cycles (2613, 2701), not from published "
                   "packs; QA has not reviewed it")
V2_REVIEW = ("catalogue v2 (TV7): QA has not reviewed this check's definition or "
             "threshold, so it cannot stop a publish yet")
#: XS-001 / TER-005: an airport whose field elevation differs from the
#: terrain under its ARP by more than this is an outlier. Measured on
#: airports-conus 2612 against the live Copernicus packs (docs/pack_report.md):
#: median 8.8 ft, p99 196 ft, 51 of 19,293 airports beyond 500 ft.
XS_APT_OUTLIER_FT = 500
#: XS-001 / TER-005: a median difference beyond this means something
#: systematic (units, datum, swapped coordinates), not a few bad rows.
XS_APT_MEDIAN_MAX_FT = 50
#: XS-002: the same two bounds for an obstacle's base (AMSL minus AGL).
#: Measured on obstacles-conus 261001: median 3.4 ft, p99 53 ft, 95 of
#: 652,659 beyond 500 ft (mostly Mexican and Canadian DOF entries).
XS_OBS_OUTLIER_FT = 500
XS_OBS_MEDIAN_MAX_FT = 50
#: XS-001 / XS-002: most outliers listed in metrics.
XS_LIST_MAX = 200
#: TER-008: GLO-30 has no voids (ocean is 0 m), so any real share is a defect.
TER_TILE_VOID_MAX = 0.01
#: OSM-002 / OSM-006: per state or province, like OSM-001 per region.
OSM_STATE_DROP_WARN = 0.10
OSM_STATE_MIN = 100
OSM_MEASURE_MIN = {"length_km": 100.0, "area_km2": 10.0}

# Default pedigree label per kind (docs/do200b_applicability.md section 5),
# from packmeta.KIND_RECORDS. Terrain has no default here: make-terrain
# passes TERRAIN_ORIGIN ("agency").
ORIGIN_BY_KIND = {k: r.origin for k, r in KIND_RECORDS.items() if r.origin}

#: Kinds whose catalogue QA has not accepted as a gate (AER-4102), from
#: packmeta.KIND_RECORDS. A record is still written for them, but it says it
#: is ungated and a build record never clears the publish gate on its own.
#: airspace left on QA's acceptance of ASP-001..004 (AER-7394, AER-7408);
#: whether airspace-conus publishes is still sources.py implemented=False,
#: Bill's first-publish step.
UNGATED = {k: r.ungated for k, r in KIND_RECORDS.items() if r.ungated}

_FEDERAL_SQLITE = ("navdata", "navaids", "obstacles", "procedures")
_OSM = ("water", "highways", "rivers")

# Which schema_guard contract speaks for which pack kind. Obstacles (FAA
# DOF), procedures and CIFP airspace have contracts since BRF66, but they run
# at build time only: these kinds are not mapped here yet, so their reports
# carry no SG checks, and OBS-001 stays the obstacles floor.
_GUARD_BUILDER = {"navdata": "airports", "navaids": "navaids"}

#: OBS-001: row floors for kinds whose report runs no SG-004, by the
#: SG-004 convention (50% of an observed build, rounded down to the
#: hundred). obstacles: 50% of the 657,181 rows in obstacles-conus 261001
#: (260806 had 652,407).
_ROW_FLOORS = {"obstacles": {"obstacles": 328_500}}

# Coordinate columns per kind, for GEO-001/GEO-002. Missing tables or
# columns are skipped, not failed: the schema is ACC-001's and SG-004's job.
_COORDS = {
    "navdata": [("airports", "lat", "lon"), ("runway_ends", "lat", "lon")],
    "airports": [("airports", "lat", "lon"), ("runway_ends", "lat", "lon")],
    "navaids": [("navaids", "lat", "lon"), ("fixes", "lat", "lon"),
                ("awy_segments", "lat1", "lon1"), ("awy_segments", "lat2", "lon2"),
                ("holds", "lat", "lon")],
    "obstacles": [("obstacles", "lat", "lon")],
    "procedures": [("legs", "fix_lat", "fix_lon"), ("legs", "centre_lat", "centre_lon"),
                   ("airway_legs", "fix_lat", "fix_lon"), ("msa", "centre_lat", "centre_lon")],
}

# Tables whose NULL coordinates GEO-001 tolerates: a procedure or airway
# leg may name no fix, and PROC-FIX-001 counts the legs whose fix the build
# could not place; PROC-MSA-004 does the same for MSA centres. On every
# other (point) table a NULL position is bad.
_NULL_COORDS_OK = ("legs", "airway_legs", "msa")

# Where FAA data is expected: CONUS, Alaska (both sides of the antimeridian),
# Hawaii, Puerto Rico / USVI, Guam / CNMI, American Samoa, Wake, Midway.
# [lat_min, lon_min, lat_max, lon_max]. FAA files also carry real oceanic
# and foreign points, so GEO-002 tracks the count, it does not forbid it.
US_ENVELOPE = [(23, -126, 51, -65), (50, -180, 72.5, -128), (50, 170, 56, 180),
               (18, -161, 23, -154), (17, -68, 19, -64), (13, 144, 21, 146.5),
               (-15, -171, -11, -168), (19, 166, 20, 167), (28, -178, 29, -177)]

# Keys that must be unique (UNQ-001, blocking) and keys the FAA reuses
# legitimately, tracked against the previous edition (UNQ-002).
_UNIQUE = {
    "navdata": [("airports", ("site_no",)), ("airports", ("icao",)),
                ("runways", ("site_no", "rwy_id")),
                ("runway_ends", ("site_no", "rwy_id", "end_id"))],
    "airports": [("airports", ("icao",))],
    "navaids": [("fixes", ("id",)), ("holds", ("hp_name", "hp_no"))],
    "obstacles": [("obstacles", ("oas_no",))],
    "procedures": [("procedures", ("airport", "kind", "ident")),
                   ("msa", ("airport", "area", "centre_ident", "centre_icao", "centre_section",
                            "centre_subsection", "multiple_code", "sector_seq"))],
}
_REUSED = {
    "navaids": [("navaids", ("id", "type")), ("awy_segments", ("awy_id", "seq"))],
}

# ROW-001: tables a kind's builder creates empty by design, declared here so
# the record says so. water: pyEfis tools/build_water_db.py creates
# waterway_lines (and its R-tree) in every build and fills it only with
# --waterway, which the Geofabrik orchestrator never passes; river lines are
# the rivers kind (AER-4137).
_DECLARED_EMPTY = {"water": ("waterway_lines",),
                   # plates: plate_georef is filled only by a build given a
                   # procedures pack (--procedures-db); the published build
                   # (plates.yml) passes none, since no reader draws ownship
                   # on a plate yet (docs/plates.md).
                   "plates": ("plate_georef",)}

# The R-trees each kind's pyEfis builder writes, and the table each one
# indexes (pyEfis tools/build_highway_db.py, tools/build_water_db.py).
_RTREES = {
    "highways": (("highway_rtree", "highway_lines"),),
    "rivers": (("highway_rtree", "highway_lines"),),
    "water": (("water_rtree", "water_polygons"), ("waterway_rtree", "waterway_lines")),
}


class ReportError(RuntimeError):
    """The pack cannot be reported on at all (not a pack, unknown kind)."""


# --- the check model --------------------------------------------------------

@dataclass(frozen=True)
class Check:
    """One catalogue entry. ``run(ctx)`` returns ``(status, measured, note)``."""
    id: str
    title: str
    blocking: bool
    expected: str
    cannot_catch: str
    run: Callable[["Ctx"], tuple]
    since: str = ""
    #: The only reasons this check may be ``not-run`` in a build record
    #: without blocking the publish: ``(reason, why)`` pairs, declared here
    #: and never at run time (AER-4102 C1). A blocking check with any other
    #: not-run reason blocks.
    exempt: tuple = ()
    #: Set when the threshold has no measured baseline yet; carried into the
    #: record so a reader knows the number is a placeholder (AER-4102 C7).
    provisional: str = ""
    #: Set while QA has not reviewed the check (plan section 4.4). Carried
    #: into the record as ``pending_review``; such a check never stops a
    #: publish, whatever it finds (publish_blockers).
    review: str = ""

    @property
    def protects(self) -> tuple:
        """The DO-200B data quality attributes this check protects
        (:data:`PROTECTS`, docs/data_quality_requirements.md)."""
        return PROTECTS.get(self.id, ())


@dataclass
class Ctx:
    path: Path
    meta: packmeta.PackMeta
    kind: str
    is_zip: bool
    origin: str
    previous: dict | None
    inputs: Path | None
    pyefis_src: Path | None
    probe: bool
    sources: list
    first_edition: bool = False
    origin_given: bool = False
    #: --terrain sources (packs, HGT trees or URLs) for XS-001/XS-002.
    terrain: list = field(default_factory=list)
    #: --airports: an airports/navdata pack, for TER-005.
    airports: Path | None = None
    #: --golden-facts: the facts file (default packtools/data/golden_facts.yaml).
    facts_path: Path | None = None
    metrics: dict = field(default_factory=dict)
    _terrain_ref: object = None
    _osm_states: dict | None = None
    _con: sqlite3.Connection | None = None
    _tables: dict | None = None

    @property
    def con(self) -> sqlite3.Connection:
        if self._con is None:
            self._con = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
        return self._con

    @property
    def tables(self) -> dict[str, int]:
        if self._tables is None:
            self._tables = _table_counts(self.con)
        return self._tables

    def prev_metric(self, check_id: str):
        return ((self.previous or {}).get("metrics") or {}).get(check_id)

    def terrain_ref(self):
        if self._terrain_ref is None:
            self._terrain_ref = terrain_ref.TerrainRef(self.terrain)
        return self._terrain_ref

    def close(self):
        if self._con is not None:
            self._con.close()
            self._con = None


def _not_run(note: str, reason: str = "") -> tuple:
    return ("not-run", None, note, reason)


#: Declared exemption for a delta check: the caller said this is the id's
#: first edition (``--first-edition``), so there is nothing to compare.
FIRST_EDITION = ("first-edition", "first edition, no previous record")

#: Declared exemption for OSM-002/OSM-006: the previous edition's record was
#: written before the per-state metrics existed (catalogue v2), so there is
#: nothing to compare against. Without it the first gated build after v2
#: would be refused, and so would every one after it, since the refused
#: record never becomes anyone's previous edition. This record carries the
#: metrics, so the edition after it is judged. Taken only when the previous
#: record has no entry for the check at all (it truly predates v2); a v2
#: record whose check ran but left no metric (it raised) is not exempt
#: (QA AER-4597). Accepted residual: each OSM pack id's first gated edition
#: is judged by OSM-001 only (Elon, AER-4597).
NO_PREVIOUS_METRIC = ("no-previous-metric", "the previous edition's record predates the "
                      "per-state metrics (catalogue v2)")


def _no_previous(ctx, extra: str = "") -> tuple:
    """not-run for a delta check with no previous record. Only a first
    edition the caller declared is exemptable; a missing ``--previous`` is not."""
    if ctx.first_edition:
        return _not_run("First edition (--first-edition): there is no previous record to "
                        "compare against." + extra, FIRST_EDITION[0])
    return _not_run("No previous edition was supplied to compare against (--previous), and "
                    "--first-edition was not declared." + extra, "no-previous")


# --- sqlite helpers ---------------------------------------------------------

def _table_counts(con: sqlite3.Connection) -> dict[str, int]:
    """Row count per data table. Leaves out pack_meta, sqlite internals and
    virtual tables with their shadow tables (an rtree mirrors its table)."""
    rows = con.execute("SELECT name, sql FROM sqlite_master WHERE type='table'").fetchall()
    virtual = {n for n, sql in rows if (sql or "").upper().startswith("CREATE VIRTUAL TABLE")}
    shadow = {f"{v}_{s}" for v in virtual for s in ("node", "rowid", "parent")}
    out = {}
    for name, _sql in sorted(rows):
        if name.startswith("sqlite_") or name == "pack_meta" or name in virtual or name in shadow:
            continue
        out[name] = con.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
    return out


def _columns(con, table: str) -> set[str]:
    return {r[1] for r in con.execute(f'PRAGMA table_info("{table}")')}


def _pct(new: int, old: int) -> str:
    return f"{(new - old) / old * 100:+.1f}%" if old else "new"


# --- checks: every kind -----------------------------------------------------

def _c_meta(ctx):
    m = ctx.meta
    return ("pass", f"id={m.id} kind={m.kind} cycle={m.cycle} schema_version={m.schema_version}", "")


def _c_meta_fields(ctx):
    missing = [f for f in ("attribution", "license") if not getattr(ctx.meta, f)]
    if missing:
        return ("fail", "missing: " + ", ".join(missing), "")
    return ("pass", "attribution and license present", "")


#: PACK-003's measured text when the label was passed rather than defaulted.
ORIGIN_PASSED = "passed with --origin"


def _c_origin(ctx):
    if ctx.origin_given:
        how = ORIGIN_PASSED
    elif ctx.kind in ORIGIN_BY_KIND:
        how = f"defaulted by kind {ctx.kind}, not read from the pack"
    else:
        how = f"kind {ctx.kind} has no default; pass --origin"
    measured = f"{ctx.origin or '(unset)'} ({how})"
    return ("pass" if ctx.origin in ORIGINS else "fail", measured, "")


_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _c_sources(ctx):
    if not ctx.sources:
        return _not_run("No upstream sources were supplied to the report (--sources).")
    bad = []
    for src in ctx.sources:
        gaps = [g for g, ok in (("no edition", (src.get("edition") or "").strip()),
                                ("no 64-hex sha256", _HEX64.match(src.get("sha256") or "")))
                if not ok]
        if gaps:
            bad.append(f"{src.get('name') or '(unnamed)'} ({', '.join(gaps)})")
    n = len(ctx.sources)
    if bad:
        return ("fail", f"{n} source(s); incomplete: " + "; ".join(bad), "")
    return ("pass", f"{n} source(s), each with edition and sha256", "")


def _c_device(ctx):
    if not ctx.probe:
        return _not_run("Device acceptance was switched off for this run (--no-device).")
    if ctx.kind not in _PROBE_KINDS:
        return _not_run(f"No pyEfis reader probe is defined for kind {ctx.kind!r} in catalogue v1.")
    repo = reader_repo(ctx.kind)
    if ctx.pyefis_src is None:
        if repo == "fix-gateway":
            return _not_run("No fix-gateway checkout was available (set FIXGW_SRC_DIR).")
        return _not_run("No pyEfis checkout was available (set PYEFIS_SRC_DIR or pass --pyefis-src).")
    res = run_device_probe(ctx.kind, ctx.path, ctx.pyefis_src)
    if res.get("unavailable"):
        return _not_run(f"The {repo} reader could not be loaded here: {res.get('error')}")
    if not res.get("opened"):
        return ("fail", f"reader did not open the pack: {res.get('error')}", "")
    qs = res.get("queries") or []
    ctx.metrics["ACC-001"] = qs
    ok = sum(1 for q in qs if q["ok"])
    if qs and ok == len(qs):
        return ("pass", f"opened; {ok}/{len(qs)} queries returned data", "")
    empty = ", ".join(q["query"] for q in qs if not q["ok"]) or "no queries ran"
    return ("fail", f"opened; {ok}/{len(qs)} queries returned data; empty: {empty}", "")


_PROBE_KINDS = ("navdata", "airports", "navaids", "obstacles", "procedures",
                "highways", "rivers", "water", "terrain", "airspace", "charts", "plates",
                "gnss")

#: Kinds the device reads through fix-gateway, not pyEfis: gnss, which
#: RAIM3's ``fixgw/raim/pack.py`` reads from ``gnss/current/gnss.json``.
#: Their probe runs beside a fix-gateway checkout (:func:`resolve_fixgw_src`).
FIXGW_READER_KINDS = ("gnss",)


def reader_repo(kind: str) -> str:
    """The repo whose reader ACC-001 opens this kind's pack with."""
    return "fix-gateway" if kind in FIXGW_READER_KINDS else "pyEfis"


# --- checks: sqlite ---------------------------------------------------------

def _c_quick_check(ctx):
    res = [r[0] for r in ctx.con.execute("PRAGMA quick_check")]
    if res == ["ok"]:
        return ("pass", "ok", "")
    return ("fail", "; ".join(res[:5]), "")


def _c_empty(ctx):
    if not ctx.tables:
        return ("fail", "no data tables", "")
    declared = _DECLARED_EMPTY.get(ctx.kind, ())
    empty = sorted(t for t, n in ctx.tables.items() if n == 0)
    undeclared = [t for t in empty if t not in declared]
    if undeclared:
        return ("fail", "empty: " + ", ".join(undeclared), "")
    if empty:
        return ("pass", "0 empty tables; empty by declaration: " + ", ".join(empty), "")
    return ("pass", 0, "")


def _c_row_delta(ctx):
    prev = (ctx.previous or {}).get("tables")
    if not prev:
        return _no_previous(ctx)
    worst = None
    for t in sorted(set(prev) | set(ctx.tables)):
        old = (prev.get(t) or {}).get("rows")
        new = ctx.tables.get(t, 0)
        if not old:
            continue
        frac = (new - old) / old
        if worst is None or abs(frac) > abs(worst[0]):
            worst = (frac, t, old, new)
    if worst is None:
        return _not_run("The previous edition shares no non-empty table with this one.")
    frac, t, old, new = worst
    measured = f"largest change: {t} {_pct(new, old)} ({old:,} -> {new:,})"
    return ("warn" if abs(frac) > ROW_DELTA_WARN else "pass", measured, "")


def _c_rtree(ctx):
    names = {r[0] for r in ctx.con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND upper(sql) LIKE 'CREATE VIRTUAL TABLE%USING RTREE%'")}
    declared = _RTREES.get(ctx.kind, ())
    parts, bad = [], False
    for rt, base in declared:
        if rt not in names:
            parts.append(f"{rt} missing")
            bad = True
            continue
        n_rt = ctx.con.execute(f'SELECT COUNT(*) FROM "{rt}"').fetchone()[0]
        n_base = ctx.tables.get(base)
        if n_base is None:
            parts.append(f"{rt} {n_rt:,}, base table {base} missing")
            bad = True
            continue
        chk = ctx.con.execute("SELECT rtreecheck(?)", (rt,)).fetchone()[0]
        ok = n_rt == n_base and chk == "ok"
        bad = bad or not ok
        rel = "=" if n_rt == n_base else "!="
        part = f"{rt} {n_rt:,} {rel} {base} {n_base:,}, rtreecheck "
        part += "ok" if chk == "ok" else chk.replace("\n", "; ")[:200]
        parts.append(part)
    for rt in sorted(names - {r for r, _ in declared}):
        parts.append(f"{rt} is not declared for kind {ctx.kind}")
        bad = True
    return ("fail" if bad else "pass", "; ".join(parts), "")


def _c_tables_kept(ctx):
    if ctx.previous is None:
        return _no_previous(ctx)
    prev = ctx.previous.get("tables") or {}
    gone = sorted(t for t in prev if t not in ctx.tables)
    if not gone:
        return ("pass", f"{len(gone)} of {len(prev)} tables gone", "")
    old = str((ctx.previous.get("pack") or {}).get("schema_version", ""))
    new = str(ctx.meta.schema_version)
    if old != new:
        return ("pass", f"gone: {', '.join(gone)}; schema_version {old} -> {new}", "")
    return ("fail", f"gone: {', '.join(gone)} (schema_version unchanged at {new})", "")


# --- checks: federal --------------------------------------------------------

def _guard_source(ctx):
    class _S:
        builder = _GUARD_BUILDER.get(ctx.kind, "")
    return _S()


def _guard_layer(layer: int):
    def run(ctx):
        from .schema_guard import DEFAULT
        src = _guard_source(ctx)
        if DEFAULT._contract(src) is None:
            return _not_run(f"No schema_guard contract exists for the {ctx.kind} source yet "
                            "(testing-visibility plan section 2).")
        if layer == 4:
            res = DEFAULT.evaluate_output(src, ctx.path)
            floors = DEFAULT.contracts[src.builder].floors
            measured = "; ".join(f"{t} {ctx.tables.get(t, 0):,} (floor {f:,})"
                                 for t, f in sorted(floors.items()))
            return ("pass" if res.ok else "fail", measured, "")
        if ctx.inputs is None:
            return _not_run("Needs the upstream CSVs (--inputs). The guard runs on the live "
                            "download at build time.")
        res = DEFAULT.evaluate_inputs(src, ctx.inputs)[layer - 1]
        if res.ok:
            return ("pass", "held", "")
        return ("fail", res.message.replace(str(ctx.inputs), "<inputs>"), "")
    return run


def _c_row_floor(ctx):
    floors = _ROW_FLOORS.get(ctx.kind, {})
    low = [t for t, f in floors.items() if ctx.tables.get(t, 0) < f]
    measured = "; ".join(f"{t} {ctx.tables.get(t, 0):,} (floor {f:,})"
                         for t, f in sorted(floors.items()))
    return ("fail" if low else "pass", measured, "")


def _coord_columns(ctx):
    out = []
    for t, la, lo in _COORDS.get(ctx.kind, []):
        if t in ctx.tables and {la, lo} <= _columns(ctx.con, t):
            out.append((t, la, lo))
    return out


def _c_coords_valid(ctx):
    cols = _coord_columns(ctx)
    if not cols:
        return _not_run("This pack has none of the coordinate columns the check knows.")
    bad = 0
    for t, la, lo in cols:
        scope = f"{la} IS NOT NULL AND " if t in _NULL_COORDS_OK else ""
        bad += ctx.con.execute(
            f'SELECT COUNT(*) FROM "{t}" WHERE {scope}('
            f'{la} IS NULL OR {lo} IS NULL OR {la} < -90 OR {la} > 90 OR {lo} < -180 '
            f'OR {lo} > 180 OR ({la} = 0 AND {lo} = 0))').fetchone()[0]
    return ("fail" if bad else "pass", bad, "")


def _envelope_sql(la: str, lo: str) -> str:
    return " OR ".join(f"({la} BETWEEN {a} AND {c} AND {lo} BETWEEN {b} AND {d})"
                       for a, b, c, d in US_ENVELOPE)


def _c_envelope(ctx):
    cols = _coord_columns(ctx)
    if not cols:
        return _not_run("This pack has none of the coordinate columns the check knows.")
    counts = {}
    for t, la, lo in cols:
        counts[f"{t}.{la}"] = ctx.con.execute(
            f'SELECT COUNT(*) FROM "{t}" WHERE {la} IS NOT NULL AND {lo} IS NOT NULL '
            f'AND NOT ({_envelope_sql(la, lo)})').fetchone()[0]
    ctx.metrics["GEO-002"] = counts
    total = sum(counts.values())
    prev = ctx.prev_metric("GEO-002")
    if prev is None:
        return _no_previous(ctx, f" This edition has {total:,} such points; "
                            "the next edition compares against that.")
    old = sum(prev.values())
    allowed = old + max(GEO_OUTSIDE_GROWTH_ROWS, int(old * GEO_OUTSIDE_GROWTH_FRACTION))
    return ("warn" if total > allowed else "pass", f"{total:,} (previous {old:,})", "")


def _dup_count(con, table: str, cols: tuple) -> int:
    c = ", ".join(cols)
    return con.execute(f'SELECT COUNT(*) FROM (SELECT 1 FROM "{table}" GROUP BY {c} '
                       f'HAVING COUNT(*) > 1)').fetchone()[0]


def _present_keys(ctx, keys):
    return [(t, cols) for t, cols in keys
            if t in ctx.tables and set(cols) <= _columns(ctx.con, t)]


def _c_unique(ctx):
    keys = _present_keys(ctx, _UNIQUE.get(ctx.kind, []))
    if not keys:
        return _not_run("This pack has none of the keys the check knows.")
    parts = [(f"{t}({', '.join(c)})", _dup_count(ctx.con, t, c)) for t, c in keys]
    dups = sum(n for _, n in parts)
    measured = "; ".join(f"{k} {n}" for k, n in parts)
    return ("fail" if dups else "pass", measured, "")


def _c_reused(ctx):
    keys = _present_keys(ctx, _REUSED.get(ctx.kind, []))
    if not keys:
        return _not_run("This pack has none of the keys the check knows.")
    counts = {f"{t}({', '.join(c)})": _dup_count(ctx.con, t, c) for t, c in keys}
    ctx.metrics["UNQ-002"] = counts
    prev = ctx.prev_metric("UNQ-002")
    measured = "; ".join(f"{k} {n}" for k, n in counts.items())
    if prev is None:
        return _no_previous(ctx, f" This edition: {measured}.")
    grew = [k for k, n in counts.items() if n > prev.get(k, 0)]
    prev_s = "; ".join(f"{k} {prev.get(k, 0)}" for k in counts)
    return ("warn" if grew else "pass", f"{measured} (previous {prev_s})", "")


# --- checks: procedures -----------------------------------------------------

def _proc_tables() -> list[str]:
    """Every table the procedures builder creates, read from its schema so
    the list cannot drift from what the builder writes."""
    from .build.procedures import _SCHEMA
    return sorted(re.findall(r"^CREATE TABLE (\w+)", _SCHEMA, re.MULTILINE))


def _c_proc_tables(ctx):
    want = _proc_tables()
    missing = [t for t in want if t not in ctx.tables]
    if missing:
        return ("fail", "missing: " + ", ".join(missing), "")
    return ("pass", f"{len(want)} of {len(want)} present: " + ", ".join(want), "")


def _c_unresolved(ctx):
    if "legs" not in ctx.tables:
        return ("fail", "no legs table", "")
    total = ctx.tables["legs"]
    rows = ctx.con.execute(
        "SELECT fix_id, COALESCE(fix_type, ''), COUNT(*) FROM legs WHERE fix_id IS NOT NULL "
        "AND TRIM(fix_id) <> '' AND (fix_lat IS NULL OR fix_lon IS NULL) "
        "GROUP BY 1, 2 ORDER BY 1, 2").fetchall()
    by_type: dict[str, int] = {}
    for _, t, c in rows:
        by_type[t or "(none)"] = by_type.get(t or "(none)", 0) + c
    n = sum(c for _, _, c in rows)
    gaps = _declared_gaps()
    undeclared = [(f, t, c) for f, t, c in rows if (f, t) not in gaps]
    n_bad = sum(c for _, _, c in undeclared)
    ctx.metrics["PROC-FIX-001"] = {"unresolved": n, "undeclared": n_bad, "legs": total,
                                   "by_fix_type": by_type}
    frac = n / total if total else 0.0
    measured = (f"{n:,} of {total:,} legs ({frac * 100:.2f}%); "
                f"{n_bad:,} outside the declared source gaps")
    if undeclared:
        shown = sorted(undeclared, key=lambda r: (-r[2], r[0]))[:10]
        measured += " (" + ", ".join(f"{f}/{t or '?'} x{c}" for f, t, c in shown) + ")"
    return ("warn" if n_bad else "pass", measured, "")


def _declared_gaps() -> set[tuple[str, str]]:
    """``(fix_id, fix_type)`` of the builder's KNOWN_SOURCE_GAPS. The pack
    keeps no ICAO region or section, so this is as close as a reader of the
    pack alone can match them."""
    from .build.procedures import KNOWN_SOURCE_GAPS
    return {(ident, arinc424._fix_type(sec[:1], sec[1:]) or "")
            for ident, _, sec in KNOWN_SOURCE_GAPS}


def _c_awy_unique(ctx):
    if "airways" not in ctx.tables:
        return ("fail", "no airways table", "")
    dups = _dup_count(ctx.con, "airways", ("ident",))
    idx = ctx.con.execute("SELECT sql FROM sqlite_master WHERE type='index' "
                          "AND name='idx_awy_ident'").fetchone()
    unique = bool(idx and "UNIQUE" in (idx[0] or "").upper())
    measured = f"{dups} duplicate idents; unique index {'present' if unique else 'absent'}"
    return ("fail" if dups else "pass", measured, "")


def _c_awy_collision(ctx):
    if "airway_legs" not in ctx.tables:
        return ("fail", "no airway_legs table", "")
    n = ctx.con.execute(
        "SELECT COUNT(DISTINCT airway_id) FROM (SELECT airway_id FROM airway_legs "
        "GROUP BY airway_id, seq HAVING COUNT(*) > 1)").fetchone()[0]
    return ("fail" if n else "pass", n, "")


# --- checks: airspace -------------------------------------------------------

def _segments_cross(a, b, c, d) -> bool:
    """Whether segment ab and segment cd share a point (collinear overlap
    included)."""
    def orient(p, q, r):
        v = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return (v > 0) - (v < 0)

    def on(p, q, r):
        return (min(p[0], r[0]) <= q[0] <= max(p[0], r[0])
                and min(p[1], r[1]) <= q[1] <= max(p[1], r[1]))
    o1, o2, o3, o4 = orient(a, b, c), orient(a, b, d), orient(c, d, a), orient(c, d, b)
    if o1 != o2 and o3 != o4:
        return True
    return ((o1 == 0 and on(a, c, b)) or (o2 == 0 and on(a, d, b))
            or (o3 == 0 and on(c, a, d)) or (o4 == 0 and on(c, b, d)))


def _ring_problem(ring) -> str | None:
    """Why a GeoJSON linear ring is not closed and simple, or None."""
    if not isinstance(ring, list) or len(ring) < 4:
        return "fewer than 4 positions"
    pts = []
    for p in ring:
        if (not isinstance(p, list) or len(p) < 2
                or not all(isinstance(v, (int, float)) for v in p[:2])):
            return "a position is not [lon, lat]"
        if not (-180 <= p[0] <= 180 and -90 <= p[1] <= 90):
            return "a position is out of range"
        pts.append((float(p[0]), float(p[1])))
    if pts[0] != pts[-1]:
        return "not closed"
    # Drop repeated consecutive positions: legal, but they are zero-length
    # edges the crossing test would report against their neighbours.
    pts = [p for i, p in enumerate(pts) if i == 0 or p != pts[i - 1]]
    if len(pts) < 4:
        return "fewer than 3 distinct vertices"
    segs = list(zip(pts, pts[1:]))
    n = len(segs)
    order = sorted(range(n), key=lambda i: min(segs[i][0][0], segs[i][1][0]))
    active: list[int] = []
    for i in order:
        (a, b) = segs[i]
        lo_x = min(a[0], b[0])
        active = [j for j in active if max(segs[j][0][0], segs[j][1][0]) >= lo_x]
        for j in active:
            if abs(i - j) in (1, n - 1):    # neighbours share a vertex by design
                continue
            c, d = segs[j]
            if (max(a[1], b[1]) < min(c[1], d[1]) or max(c[1], d[1]) < min(a[1], b[1])):
                continue
            if _segments_cross(a, b, c, d):
                return "self-intersects"
        active.append(i)
    return None


def _c_asp_polygons(ctx):
    if "airspaces" not in ctx.tables:
        return ("fail", "no airspaces table", "")
    bad: dict[str, list[str]] = {}
    total = 0
    for rid, geom in ctx.con.execute("SELECT id, geometry FROM airspaces ORDER BY id"):
        total += 1
        try:
            g = json.loads(geom)
        except (TypeError, ValueError):
            bad.setdefault("not JSON", []).append(rid)
            continue
        if not isinstance(g, dict) or g.get("type") != "Polygon" or not g.get("coordinates"):
            bad.setdefault("not a Polygon", []).append(rid)
            continue
        for ring in g["coordinates"]:
            why = _ring_problem(ring)
            if why:
                bad.setdefault(why, []).append(rid)
                break
    n = sum(len(v) for v in bad.values())
    if not n:
        return ("pass", f"0 of {total:,} polygons", "")
    detail = "; ".join(f"{why}: {len(ids)} ({', '.join(ids[:3])}{', ...' if len(ids) > 3 else ''})"
                       for why, ids in sorted(bad.items()))
    return ("fail", f"{n:,} of {total:,} polygons: {detail}", "")


def _asp_feet(value, unit, ref):
    """A limit as (feet, comparable class), or None if it cannot be placed.
    Classes: "gnd" (the surface), "unl" (unlimited), "agl", "alt" (MSL feet
    or a flight level, compared as feet)."""
    if value == "UNLTD":
        return (math.inf, "unl")
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    unit, ref = str(unit), str(ref)
    if unit == "6":
        return (v * 100, "alt")
    if unit != "1":
        return None
    if ref == "0":
        return (v, "gnd" if v == 0 else "agl")
    if ref in ("1", "2"):
        return (v, "alt")
    return None


def _c_asp_limits(ctx):
    if "airspaces" not in ctx.tables:
        return ("fail", "no airspaces table", "")
    inverted, equal, unplaced, apart, compared = [], 0, 0, 0, 0
    for row in ctx.con.execute(
            "SELECT id, lower_limit, lower_limit_unit, lower_limit_reference, upper_limit, "
            "upper_limit_unit, upper_limit_reference FROM airspaces ORDER BY id"):
        lo, hi = _asp_feet(*row[1:4]), _asp_feet(*row[4:7])
        if lo is None or hi is None:
            unplaced += 1
            continue
        same = lo[1] == hi[1] or "gnd" in (lo[1], hi[1]) or "unl" in (lo[1], hi[1])
        if not same:         # AGL against MSL: depends on the terrain beneath
            apart += 1
            continue
        compared += 1
        if lo[0] > hi[0]:
            inverted.append(row[0])
        elif lo[0] == hi[0]:
            equal += 1
    measured = (f"{len(inverted)} floor above ceiling of {compared:,} compared; {equal} floor "
                f"equal to ceiling; {apart:,} not comparable (AGL against MSL); {unplaced} "
                "with a limit the check cannot read")
    if inverted:
        measured += " -- " + ", ".join(inverted[:5])
    return ("fail" if inverted or unplaced else "pass", measured, "")


#: ASP-003's declared exemption: an openAIP pack has no CIFP rows to reconcile.
ASP_NOT_CIFP = ("not-cifp", "the pack holds no CIFP-built rows (an openAIP pack)")

#: ASP-004: how far a stored ring may pass from a vertex the source file
#: publishes, or a circle's points from the published radius: the builder's
#: arc densify tolerance (airspace_cifp.ARC_TOLERANCE_NM). The builder puts
#: every published vertex on the ring, so on 2612 the worst is 0.0022 NM
#: (an out-and-back spike it removes, KOKC). A 6 NM shift is 600 times this.
ASP_VERTEX_TOL_NM = 0.01
#: ASP-004: at least this share of the CONUS (K1-K7) Class B/C/D airspaces
#: must find their airport in the --airports pack. 2612: 662 of 662. Below
#: it the reference has stopped matching (an ident column that changed
#: form), and "inside" would be measured on too few airports to mean much.
ASP_ARP_MATCH_MIN = 0.9
#: ASP-004: NASR airports (the airports-conus pack) are keyed by FAA
#: location id, CIFP airspace by ICAO id. In K1-K7 the ICAO id is "K" plus
#: the location id; outside CONUS the first letter is dropped only when the
#: airport is in the state the ICAO region names (PABE is Bethel AK, not ABE
#: Allentown PA). Ids no rule maps (TJSJ is SJU) count as unmatched.
_ASP_REGION_STATES = {"PA": {"AK"}, "PH": {"HI"}, "TJ": {"PR"}, "TI": {"VI"},
                      "PG": {"GU", "MP"}}
_ASP_OFFSHORE_STATES = frozenset().union(*_ASP_REGION_STATES.values())
#: ASP-004's declared exceptions to "the airport is inside its own airspace",
#: by airspace identity (the row id up to the sector letter), each with why
#: it is right as published (or, for KBGR, a known source error) and when to
#: remove it. Measured on 2612 against airports-conus 2612. In the FAA's ADDS
#: data, built from NASR rather than CIFP, the airport is outside the same
#: airspace for all seven ADDS carries under that ident and class; ADDS has
#: KBGR's inside (the CIFP error) and no Class D under CYXX or CYAM
#: (scripts/asp004_adds_check.py, docs/pack_report.md). An exception whose
#: airport is found inside again, or whose airspace or airport is gone,
#: makes ASP-004 warn: it has to be taken out, not carried.
ASP_ARP_EXCEPTIONS = {
    "cifp-UC-K6-A-KBGR": (
        "Bangor Class C: CIFP codes sector A's arc L (counter-clockwise), so the surface "
        "area is a small notch and the ARP is in no sector. ADDS draws the 5 NM surface "
        "area. A source error, carried as published (docs/airspace_cifp.md)",
        "when the FAA corrects the KBGR sector A record"),
    "cifp-UC-K1-A-CYVR": (
        "Vancouver (Canada) Class C: the record is only the part inside the US, south of "
        "49 N; the airport is in Canada",
        "if the FAA stops filing the US part under CYVR"),
    "cifp-UC-K1-Z-CYXX": (
        "Abbotsford (Canada) Class D (Lynden - Abbotsford): the record is only the part "
        "inside the US, south of 49 N; the airport is in Canada",
        "if the FAA stops filing the US part under CYXX"),
    "cifp-UC-K5-Z-CYAM": (
        "Sault Ste Marie (Canada) Class D: the record is only the part of its 5 NM circle "
        "south of the St Marys River, the border; the airport is on the Canadian side",
        "if the FAA stops filing the US part under CYAM"),
    "cifp-UC-K2-Z-KINS": (
        "Creech AFB Class D: the airport lies inside R-4806W (surface to unlimited), and "
        "the Class D is only the part of its 5 NM circle south of 36 35 N",
        "when the FAA redraws the Creech Class D around the airport"),
    "cifp-UC-K4-Z-KBIF": (
        "Biggs AAF Class D: the airport lies inside the El Paso Class C surface area "
        "(KELP A), and the Class D is only the part beyond El Paso's 5 NM circle",
        "when the FAA redraws the Biggs Class D around the airport"),
    "cifp-UC-K4-Z-KNWL": (
        "Waldron NOLF Class D: the airport lies inside the Corpus Christi NAS Class D "
        "(KNGP A), and the Class D is only the part beyond KNGP's 4.3 NM circle",
        "when the FAA redraws the Waldron Class D around the airport"),
    "cifp-UC-K1-Z-KSEA": (
        "two Class D areas filed under Sea-Tac beside the Seattle Class B surface area, "
        "which holds the airport (KSEA Class B A)",
        "if the FAA files these areas under another airport or folds them into the Class B"),
    "cifp-UC-K2-Z-KLAX": (
        "two Class D areas filed under LAX north and south of the Los Angeles Class B "
        "surface area, which holds the airport (KLAX Class B A)",
        "if the FAA files these areas under another airport or folds them into the Class B"),
}


def _asp_source(ctx) -> Path | None:
    """The FAACIFP18 under --inputs, or None."""
    if ctx.inputs is None:
        return None
    src = ctx.inputs / "FAACIFP18"
    if not src.is_file():
        src = next(iter(sorted(ctx.inputs.rglob("FAACIFP18"))), None)
    return src


def _asp_vertex_offset(recs, ring) -> float:
    """How far a sector's published boundary lies from its stored ring, in
    NM: for a circle, a ring point's distance from the published radius
    about the published origin; otherwise a published vertex's distance to
    the nearest ring position. The worst one, unless one is beyond
    ASP_VERTEX_TOL_NM: then the first such (the sector is off either way,
    and a shifted pack would otherwise cost every vertex a whole-ring scan)."""
    from .geo import great_circle_nm
    pts = [(p[1], p[0]) for p in ring]
    r0 = recs[0]
    worst = 0.0
    if r0.boundary_via[:1] == "C":
        o = (r0.arc_origin_lat, r0.arc_origin_lon)
        for p in pts:
            worst = max(worst, abs(great_circle_nm(o, p) - r0.arc_distance_nm))
            if worst > ASP_VERTEX_TOL_NM:
                break
        return worst
    exact = {(round(lat, 7), round(lon, 7)) for lat, lon in pts}
    for r in recs:
        v = (r.lat, r.lon)
        if (round(v[0], 7), round(v[1], 7)) in exact:
            continue
        worst = max(worst, min(great_circle_nm(v, p) for p in pts))
        if worst > ASP_VERTEX_TOL_NM:
            break
    return worst


def _point_in_ring(lat: float, lon: float, ring) -> bool:
    """Even-odd test on a [lon, lat] ring, as straight lines in lon/lat (the
    way ASP-001 judges the ring)."""
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        if (y1 > lat) != (y2 > lat) and lon < x1 + (lat - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _asp_airport(designation: str, region: str, airports: dict):
    """The NASR (lat, lon) of the airport a Class B/C/D airspace is named
    for, or None (see _ASP_REGION_STATES)."""
    if region.startswith("K"):
        key = designation[1:] if len(designation) == 4 and designation[0] == "K" else designation
        hit = airports.get(key)
        return hit[:2] if hit and hit[2] not in _ASP_OFFSHORE_STATES else None
    hit = airports.get(designation[1:])
    return hit[:2] if hit and hit[2] in _ASP_REGION_STATES.get(region, ()) else None


def _c_asp_position(ctx):
    if "airspaces" not in ctx.tables:
        return ("fail", "no airspaces table", "")
    rows = {rid: (json.loads(g), json.loads(p)) for rid, g, p in ctx.con.execute(
        "SELECT id, geometry, properties_json FROM airspaces WHERE id LIKE 'cifp-U%' "
        "ORDER BY id")}
    if not rows:
        return _not_run("No CIFP-built rows in this pack.", ASP_NOT_CIFP[0])
    src = _asp_source(ctx)
    if src is None:
        return _not_run("Needs the extracted CIFP (--inputs) to place each sector against "
                        "the vertices the source file publishes.", "no-inputs")
    if ctx.airports is None:
        return _not_run("Needs a NASR airports pack (--airports; the run_cyclical gate "
                        "passes airports-conus of the same cycle) to place Class B/C/D "
                        "airspace against its airport.", "no-airports")
    from .build.airspace_cifp import iter_sectors

    # 1. Every published vertex is on the stored ring (mirror, shift, sign).
    # Every row has to be matched to a source sector, and every sector to a
    # row: a row whose id drifts from the builder's format would otherwise
    # never be looked at, and ASP-003 compares counts only (QA, AER-7408).
    off: list[tuple[float, str]] = []
    worst = 0.0
    checked: set[str] = set()
    unbuilt: list[str] = []
    for recs in iter_sectors(src):
        rid = "cifp-{}-{}-{}-{}-{}".format(*recs[0].sector_key)
        row = rows.get(rid)
        if row is None:
            unbuilt.append(rid)
            continue
        checked.add(rid)
        d = _asp_vertex_offset(recs, row[0]["coordinates"][0])
        if d > ASP_VERTEX_TOL_NM:
            off.append((d, rid))
        else:
            worst = max(worst, d)
    off.sort(reverse=True)
    unchecked = sorted(set(rows) - checked)

    # 2. Class B/C/D vertices inside the US envelope (a decoder sign error
    # moves the source and the ring together, so 1 cannot see it). UR is
    # counted only: real warning areas lie offshore, beyond the envelope.
    def outside(ring):
        return any(not any(a <= lat <= c and b <= lon <= d for a, b, c, d in US_ENVELOPE)
                   for lon, lat in ring)
    env_uc = sorted(rid for rid, (g, _p) in rows.items()
                    if rid.startswith("cifp-UC-") and outside(g["coordinates"][0]))
    env_ur = sum(1 for rid, (g, _p) in rows.items()
                 if rid.startswith("cifp-UR-") and outside(g["coordinates"][0]))

    # 3. Each Class B/C/D airspace holds its airport, from NASR, not CIFP.
    con = sqlite3.connect(f"file:{ctx.airports}?mode=ro", uri=True)
    try:
        apts = packmeta.read(ctx.airports)
        cols = {r[1] for r in con.execute("PRAGMA table_info(airports)")}
        state = "state" if "state" in cols else "''"
        airports = {r[0]: (r[1], r[2], r[3] or "") for r in con.execute(
            f"SELECT icao, lat, lon, {state} FROM airports WHERE lat IS NOT NULL")}
    finally:
        con.close()
    spaces: dict[str, list] = {}
    for rid, (g, p) in rows.items():
        if rid.startswith("cifp-UC-") and not p.get("zero_height"):
            spaces.setdefault(rid.rsplit("-", 1)[0], []).append(g["coordinates"][0])
    matched = inside = conus = conus_matched = 0
    unmatched, outside_arp, excused, stale = [], [], [], []
    for ident, rings in sorted(spaces.items()):
        _c, _s, region, _t, desig = ident.split("-", 4)
        pos = _asp_airport(desig, region, airports)
        conus += region.startswith("K")
        if pos is None:
            unmatched.append(ident)
            if ident in ASP_ARP_EXCEPTIONS:
                stale.append(f"{ident} (no airport in {apts.id})")
            continue
        matched += 1
        conus_matched += region.startswith("K")
        held = any(_point_in_ring(pos[0], pos[1], r) for r in rings)
        inside += held
        if ident in ASP_ARP_EXCEPTIONS:
            (stale.append(f"{ident} (airport now inside)") if held else excused.append(ident))
        elif not held:
            outside_arp.append(ident)
    stale += [f"{i} (no such airspace)" for i in sorted(set(ASP_ARP_EXCEPTIONS) - set(spaces))]
    share = conus_matched / conus if conus else 0.0

    ctx.metrics["ASP-004"] = {
        "airports": f"{apts.id} {apts.cycle}",
        "vertex_tolerance_nm": ASP_VERTEX_TOL_NM, "worst_within_tolerance_nm": round(worst, 4),
        "off_source": [[rid, round(d, 3)] for d, rid in off[:XS_LIST_MAX]],
        "off_source_count": len(off),
        "checked_rows": len(checked), "unchecked_rows": unchecked[:XS_LIST_MAX],
        "unchecked_count": len(unchecked), "unbuilt_sectors": unbuilt[:XS_LIST_MAX],
        "unbuilt_count": len(unbuilt),
        "uc_outside_envelope": env_uc[:XS_LIST_MAX], "ur_outside_envelope": env_ur,
        "class_bcd_airspaces": len(spaces), "airport_matched": matched,
        "airport_inside": inside, "airport_outside": outside_arp,
        "unmatched": unmatched,
        "declared_exceptions": {i: {"reason": r, "remove": w}
                                for i, (r, w) in sorted(ASP_ARP_EXCEPTIONS.items())},
        "excused": excused, "stale_exceptions": stale,
    }
    measured = (f"checked {len(checked):,} of {len(rows):,} rows against their source sector "
                f"({len(unchecked)} rows match no source sector, {len(unbuilt)} source sectors "
                f"have no row); {len(off)} off their source vertices by more than "
                f"{ASP_VERTEX_TOL_NM} NM (worst of the rest {worst:.4f} NM); {len(env_uc)} Class B/C/D "
                f"sectors outside the US envelope; airport inside its airspace for {inside} "
                f"of {matched} matched ({conus_matched} of {conus} CONUS airspaces matched), "
                f"{len(outside_arp)} "
                f"outside, {len(excused)} declared exceptions "
                f"({', '.join(i.rsplit('-', 1)[1] for i in excused) or 'none'}); "
                f"airports from {apts.id} {apts.cycle}")
    bad = []
    if unchecked:
        bad.append("rows matching no source sector (not checked): " + ", ".join(
            repr(r) for r in unchecked[:5]))
    if unbuilt:
        bad.append("source sectors with no row: " + ", ".join(unbuilt[:5]))
    if off:
        bad.append("off source (at least): " + ", ".join(f"{rid} {d:.2f} NM"
                                                         for d, rid in off[:5]))
    if env_uc:
        bad.append("outside the envelope: " + ", ".join(env_uc[:5]))
    if outside_arp:
        bad.append("airport outside: " + ", ".join(outside_arp[:5]))
    if share < ASP_ARP_MATCH_MIN:
        bad.append(f"only {share:.0%} of CONUS Class B/C/D airspaces matched an airport "
                   f"(at least {ASP_ARP_MATCH_MIN:.0%})")
    if bad:
        return ("fail", measured + " -- " + "; ".join(bad), "")
    if stale:
        # No note of its own: a warn is cleared only by a person's build note.
        return ("warn", measured + " -- stale exceptions, remove them from "
                "report.ASP_ARP_EXCEPTIONS: " + ", ".join(stale), "")
    return ("pass", measured, "")


def _c_asp_reconcile(ctx):
    if "airspaces" not in ctx.tables:
        return ("fail", "no airspaces table", "")
    built = dict(ctx.con.execute(
        "SELECT substr(id, 7, 1), COUNT(*) FROM airspaces WHERE id LIKE 'cifp-U%' "
        "GROUP BY 1").fetchall())
    if not built:
        return _not_run("No CIFP-built rows in this pack.", ASP_NOT_CIFP[0])
    src = _asp_source(ctx)
    if src is None:
        return _not_run("Needs the extracted CIFP (--inputs) to count the source file's "
                        "sectors.", "no-inputs")
    from .build.airspace_cifp import iter_sectors
    counts: dict[str, int] = {}
    records: dict[str, int] = {}
    by_type: dict[str, int] = {}
    for recs in iter_sectors(src):
        r = recs[0]
        counts[r.section[1]] = counts.get(r.section[1], 0) + 1
        records[r.section] = records.get(r.section, 0) + len(recs)
        k = f"{r.section}-{r.airspace_type}"
        by_type[k] = by_type.get(k, 0) + 1
    ctx.metrics["ASP-003"] = {"source_sectors": counts, "source_primary_records": records,
                              "rows": built, "by_type": by_type}
    parts = [f"U{s} {built.get(s, 0):,} rows / {counts.get(s, 0):,} source sectors"
             for s in ("C", "R")]
    ok = all(built.get(s, 0) == counts.get(s, 0) for s in set(built) | set(counts))
    return ("pass" if ok else "fail", "; ".join(parts), "")


def _msa_records(ctx):
    """The pack's MSA records, one per source PS record: ``record`` is the
    verbatim JSON every sector row of one record shares."""
    out = {}
    for rec, seq, start, end, alt, radius in ctx.con.execute(
            "SELECT record, sector_seq, bearing_start, bearing_end, altitude_ft, radius_nm "
            "FROM msa ORDER BY rowid"):
        out.setdefault(rec, []).append((seq, start, end, alt, radius))
    return out


def _msa_label(record: str) -> str:
    f = json.loads(record)["fields"]
    code = f["multiple_code"].strip()
    return f"{f['airport'].strip()} {f['centre_ident'].strip()}{'/' + code if code else ''}"


def _c_msa_census(ctx):
    if "msa" not in ctx.tables:
        return ("fail", "no msa table", "")
    if ctx.inputs is None:
        return _not_run("Needs the source FAACIFP18 (--inputs) to count its PS records. The "
                        "nightly gate passes the extracted CIFP.")
    from . import arinc424
    from .build.procedures import ProceduresBuildError, _find_cifp_file
    try:
        cifp = _find_cifp_file(Path(ctx.inputs))
    except ProceduresBuildError as e:
        return ("fail", str(e).replace(str(ctx.inputs), "<inputs>"), "")
    primaries = continuations = 0
    for line in arinc424.read_records(cifp):
        if line[4:5] == "P" and line[12:13] == "S":
            if line[38:39] in ("0", "1"):
                primaries += 1
            else:
                continuations += 1
    records = _msa_records(ctx)
    stored_cont = sum(len(json.loads(r)["continuations"]) for r in records)
    ctx.metrics["PROC-MSA-001"] = {"source_primaries": primaries,
                                   "source_continuations": continuations,
                                   "records": len(records), "continuations": stored_cont}
    measured = (f"{len(records):,} of {primaries:,} PS records; {stored_cont:,} of "
                f"{continuations:,} continuations")
    ok = len(records) == primaries and stored_cont == continuations
    return ("pass" if ok else "fail", measured, "")


def _msa_coverage_fault(sectors) -> str | None:
    seqs = [s[0] for s in sectors]
    if seqs != list(range(1, len(sectors) + 1)):
        return f"sector numbers {seqs}"
    bounds = [(s[1], s[2]) for s in sectors]
    if any(b is None or not 0 <= b <= 360 for pair in bounds for b in pair):
        return f"bearing missing or outside 0-360 {bounds}"
    if len(bounds) == 1:
        return None if bounds[0][0] % 360 == bounds[0][1] % 360 else f"one sector {bounds[0]}"
    if any(start % 360 == end % 360 for start, end in bounds):
        return f"zero-width sector {bounds}"
    for i, (_, end) in enumerate(bounds):
        if end % 360 != bounds[(i + 1) % len(bounds)][0] % 360:
            return f"gap or overlap {bounds}"
    span = sum((end - start) % 360 for start, end in bounds)
    return None if span == 360 else f"sectors span {span} degrees {bounds}"


def _c_msa_coverage(ctx):
    if "msa" not in ctx.tables:
        return ("fail", "no msa table", "")
    bad = []
    for record, sectors in _msa_records(ctx).items():
        fault = _msa_coverage_fault(sectors)
        if fault:
            bad.append(f"{_msa_label(record)}: {fault}")
    measured = f"{len(bad)} records" + (f" ({'; '.join(bad[:5])})" if bad else "")
    return ("fail" if bad else "pass", measured, "")


def _c_msa_values(ctx):
    if "msa" not in ctx.tables:
        return ("fail", "no msa table", "")

    def count(where):
        return ctx.con.execute(f"SELECT COUNT(*) FROM msa WHERE {where}").fetchone()[0]

    alt_bad = count(f"altitude_ft IS NULL OR altitude_ft NOT BETWEEN {MSA_ALT_MIN_FT} "
                    f"AND {MSA_ALT_MAX_FT}")
    rad_bad = count(f"radius_nm IS NULL OR radius_nm NOT BETWEEN {MSA_RADIUS_MIN_NM} "
                    f"AND {MSA_RADIUS_MAX_NM}")
    ref_bad = count("mag_true IS NULL OR mag_true NOT IN ('M', 'T')")
    lo, hi, rlo, rhi = ctx.con.execute(
        "SELECT MIN(altitude_ft), MAX(altitude_ft), MIN(radius_nm), MAX(radius_nm) "
        "FROM msa").fetchone()
    measured = (f"{alt_bad} altitudes, {rad_bad} radii, {ref_bad} bearing references out of "
                f"bounds (altitudes {lo}-{hi} ft, radii {rlo}-{rhi} nm)")
    return ("fail" if alt_bad or rad_bad or ref_bad else "pass", measured, "")


def _c_fas_census(ctx):
    if "fas_blocks" not in ctx.tables:
        return ("fail", "no fas_blocks table", "")
    if ctx.inputs is None:
        return _not_run("Needs the source FAACIFP18 (--inputs) to count its PP records and "
                        "re-derive the CRC drops. The nightly gate passes the extracted CIFP.")
    from . import arinc424
    from .build.procedures import ProceduresBuildError, _find_cifp_file
    try:
        cifp = _find_cifp_file(Path(ctx.inputs))
    except ProceduresBuildError as e:
        return ("fail", str(e).replace(str(ctx.inputs), "<inputs>"), "")
    source = list(arinc424.iter_path_points(cifp))
    dropped = sorted(b.label for b in source if not b.crc_ok)
    want = sorted(b.label for b in source if b.crc_ok)
    have = sorted(f"{a} {i} {r}" for a, i, r in ctx.con.execute(
        "SELECT airport, approach_ident, runway FROM fas_blocks"))
    ctx.metrics["PROC-FAS-001"] = {"source_primaries": len(source), "stored": len(have),
                                   "crc_dropped": dropped}
    measured = (f"{len(have):,} of {len(source):,} PP records stored; {len(dropped)} dropped "
                "for a CRC that does not re-compute"
                + (f" ({', '.join(dropped[:20])})" if dropped else ""))
    if have != want:
        missing = sorted(set(want) - set(have))
        extra = sorted(set(have) - set(want))
        return ("fail", measured + f"; missing {missing[:10]}, unexpected {extra[:10]}", "")
    return ("warn" if dropped else "pass", measured, "")


def _c_fas_crc(ctx):
    if "fas_blocks" not in ctx.tables:
        return ("fail", "no fas_blocks table", "")
    from . import arinc424
    bad = []
    n = 0
    for airport, ident, runway, crc, record in ctx.con.execute(
            "SELECT airport, approach_ident, runway, crc, record FROM fas_blocks"):
        n += 1
        fields = json.loads(record)["fields"]
        if arinc424.fas_crc(fields) != crc or fields.get("crc", "").strip().upper() != crc:
            bad.append(f"{airport} {ident} {runway}")
    measured = f"{len(bad)} of {n:,} blocks" + (f" ({', '.join(bad[:10])})" if bad else "")
    return ("fail" if bad else "pass", measured, "")


def _c_fas_unattached(ctx):
    if "fas_blocks" not in ctx.tables:
        return ("fail", "no fas_blocks table", "")
    rows = [f"{a} {i}" for a, i in ctx.con.execute(
        "SELECT airport, approach_ident FROM fas_blocks WHERE proc_id IS NULL ORDER BY 1, 2")]
    total = ctx.tables["fas_blocks"]
    ctx.metrics["PROC-FAS-003"] = {"unattached": len(rows), "blocks": total}
    measured = f"{len(rows)} of {total:,} blocks" + (f" ({', '.join(rows[:10])})" if rows else "")
    return ("warn" if rows else "pass", measured, "")


def _c_msa_unresolved(ctx):
    if "msa" not in ctx.tables:
        return ("fail", "no msa table", "")
    records = _msa_records(ctx)
    unresolved = sorted({_msa_label(r) for r, in ctx.con.execute(
        "SELECT DISTINCT record FROM msa WHERE centre_lat IS NULL OR centre_lon IS NULL")})
    ctx.metrics["PROC-MSA-004"] = {"unresolved": len(unresolved), "records": len(records)}
    frac = len(unresolved) / len(records) if records else 0.0
    measured = (f"{len(unresolved):,} of {len(records):,} records"
                + (f" ({', '.join(unresolved[:10])})" if unresolved else ""))
    return ("warn" if frac > MSA_UNRESOLVED_MAX_FRACTION else "pass", measured, "")


def _c_mora_count(ctx):
    if "grid_mora" not in ctx.tables or "grid_mora_bands" not in ctx.tables:
        return ("fail", "no grid_mora / grid_mora_bands table", "")
    bands, cells = ctx.tables["grid_mora_bands"], ctx.tables["grid_mora"]
    expect = bands * arinc424.MORA_CELLS_PER_BAND
    bad = cells != expect or bands < PROC_MORA_BAND_FLOOR
    measured = (f"{cells:,} cells for {bands} bands (expected {expect:,}); "
                f"band floor {PROC_MORA_BAND_FLOOR}")
    return ("fail" if bad else "pass", measured, "")


def _c_mora_unique(ctx):
    if "grid_mora" not in ctx.tables:
        return ("fail", "no grid_mora table", "")
    n = _dup_count(ctx.con, "grid_mora", ("lat_sw", "lon_sw"))
    return ("fail" if n else "pass", f"{n} duplicate cells", "")


def _c_mora_bounds(ctx):
    if "grid_mora" not in ctx.tables:
        return ("fail", "no grid_mora table", "")
    lo, hi, n_out, n_garbled = ctx.con.execute(
        "SELECT MIN(mora_ft), MAX(mora_ft), "
        "SUM(mora_ft IS NOT NULL AND (mora_ft < ? OR mora_ft > ?)), "
        "SUM(mora_ft IS NULL AND raw <> ?) FROM grid_mora",
        (PROC_MORA_MIN_FT, PROC_MORA_MAX_FT, arinc424.MORA_UNKNOWN)).fetchone()
    n_out, n_garbled = n_out or 0, n_garbled or 0
    measured = (f"{n_out} cells outside {PROC_MORA_MIN_FT:,}-{PROC_MORA_MAX_FT:,} ft "
                f"(range {lo}-{hi}); {n_garbled} fields neither digits nor UNK")
    return ("fail" if n_out or n_garbled else "pass", measured, "")


def _c_mora_unknown(ctx):
    if "grid_mora" not in ctx.tables:
        return ("fail", "no grid_mora table", "")
    total = ctx.tables["grid_mora"]
    unk = ctx.con.execute("SELECT COUNT(*) FROM grid_mora WHERE mora_ft IS NULL").fetchone()[0]
    ctx.metrics["PROC-MORA-004"] = {"unknown": unk, "cells": total}
    measured = f"{unk:,} of {total:,} cells UNK (stored NULL, not filled)"
    prev = ctx.prev_metric("PROC-MORA-004")
    if prev is None:
        return ("pass", measured, "")
    grew = unk > prev.get("unknown", 0)
    return ("warn" if grew else "pass", f"{measured} (previous {prev.get('unknown', 0):,})", "")


# --- checks: terrain --------------------------------------------------------

_TILE = r"[NS]\d{2}[EW]\d{3}"
_TER_MEMBER = re.compile(
    rf"^(?:[NS]\d{{2}}/{_TILE}\.(?:hgt|wmask)"
    rf"|\.mip/\d+/[NS]\d{{2}}/{_TILE}\.(?:hgt|wmask)"
    rf"|\.mip/mosaic/L\d+\.(?:hgt|json|wmask)"
    rf"|pack_meta\.json)$")


def _square_side(size: int) -> int | None:
    n = int(round((size / 2) ** 0.5))
    return n if n * n * 2 == size else None


def _terrain_members(ctx):
    with zipfile.ZipFile(ctx.path) as z:
        return {i.filename: i.file_size for i in z.infolist() if not i.is_dir()}


def _mosaic_shape(z: zipfile.ZipFile, hgt: str):
    try:
        meta = json.loads(z.read(hgt[:-4] + ".json"))
        return int(meta["rows"]), int(meta["cols"])
    except Exception:
        return None


def _c_ter_layout(ctx):
    bad = []
    with zipfile.ZipFile(ctx.path) as z:
        members = {i.filename: i.file_size for i in z.infolist() if not i.is_dir()}
        for name, size in sorted(members.items()):
            if not _TER_MEMBER.match(name):
                bad.append(f"{name} (unexpected name)")
                continue
            if name.startswith(".mip/mosaic/"):
                if name.endswith(".hgt"):
                    shape = _mosaic_shape(z, name)
                    if shape is None or shape[0] * shape[1] * 2 != size:
                        bad.append(f"{name} (size does not match its .json)")
                elif name.endswith(".wmask"):
                    shape = _mosaic_shape(z, name[:-6] + ".hgt")
                    if shape is None or -(-shape[1] // 8) * shape[0] != size:
                        bad.append(f"{name} (size does not match its .hgt)")
                continue
            if name.endswith(".hgt") and _square_side(size) is None:
                bad.append(f"{name} (not a square int16 grid)")
            elif name.endswith(".wmask"):
                side = _square_side(members.get(name[:-6] + ".hgt", 0))
                if side is None or -(-side // 8) * side != size:
                    bad.append(f"{name} (size does not match its .hgt)")
    if bad:
        return ("fail", f"{len(bad)} of {len(members)} members malformed, e.g. "
                + "; ".join(bad[:3]), "")
    return ("pass", f"{len(members):,} members, 0 malformed", "")


def _native_tiles(members) -> list[str]:
    return sorted(n for n in members if n.endswith(".hgt") and not n.startswith(".mip/"))


def _c_ter_bbox(ctx):
    members = _terrain_members(ctx)
    native = _native_tiles(members)
    mip = sum(1 for n in members if n.startswith(".mip/") and n.endswith(".hgt")
              and not n.startswith(".mip/mosaic/"))
    ctx.metrics["TER-002"] = {"native_tiles": len(native), "mip_tiles": mip}
    if not native:
        # The exemption follows the pack's identity, never its contents: a
        # regional pack that lost every tile must not pass as a mosaic (R2).
        from .make_terrain import MOSAIC_PACK_ID
        if ctx.meta.id == MOSAIC_PACK_ID:
            return _not_run("This is the mosaic pack; it carries no native tiles.",
                            "mosaic-pack")
        return ("fail", f"0 native tiles in {ctx.meta.id}, which is not the mosaic pack", "")
    region = load_regions().get(ctx.meta.id.removeprefix("terrain-"))
    if region is None:
        return _not_run(f"Pack id {ctx.meta.id!r} names no region in regions.yaml.")
    outside = [n for n in native if not region.contains(*tile_sw_corner(Path(n).stem))]
    prev = ctx.prev_metric("TER-002")
    vs = f" (previous {prev['native_tiles']:,})" if prev else ""
    measured = f"{len(native):,} native tiles{vs}, {len(outside)} outside {region.key}"
    return ("fail" if outside else "pass", measured, "")


def _c_ter_tileset(ctx):
    tiles = sorted(Path(n).stem for n in _native_tiles(_terrain_members(ctx)))
    ctx.metrics["TER-006"] = tiles
    if ctx.previous is None:
        return _no_previous(ctx, f" This edition has {len(tiles):,} native tiles; the next "
                            "edition compares against them.")
    prev = ctx.prev_metric("TER-006")
    if prev is None:
        return _not_run("The previous record lists no native tile set (metrics TER-006); "
                        "pass the previous pack instead of its report.", "no-previous-tiles")
    lost = sorted(set(prev) - set(tiles))
    gained = len(set(tiles) - set(prev))
    cycle = ((ctx.previous.get("pack") or {}).get("cycle")) or "?"
    measured = (f"{len(tiles):,} native tiles (previous edition {cycle}: {len(prev):,}); "
                f"lost {len(lost)}{': ' + ', '.join(lost[:10]) if lost else ''}"
                f"{' ...' if len(lost) > 10 else ''}; gained {gained}")
    return ("fail" if lost else "pass", measured, "")


def _c_ter_wmask(ctx):
    from .make_terrain import missing_wmask_members
    missing = missing_wmask_members(ctx.path)
    return ("fail" if missing else "pass", len(missing), "")


# No-data markers in a terrain .hgt: the SRTM/GLO-30 void, and the water
# sentinel pyEfis's mosaic builder writes where it has no tile.
_HGT_VOID = (-32768, -9999)


def _hgt_stats(raw: bytes):
    """(min, max, void samples, samples) of a big-endian int16 grid, with
    the no-data markers left out of min and max."""
    a = array.array("h")
    a.frombytes(raw)
    if sys.byteorder == "little":
        a.byteswap()
    void = sum(a.count(v) for v in _HGT_VOID)
    vals = sorted(set(a).difference(_HGT_VOID))
    if not vals:
        return 0, 0, void, len(a)
    return vals[0], vals[-1], void, len(a)


def _c_ter_elev(ctx):
    with zipfile.ZipFile(ctx.path) as z:
        names = z.namelist()
        native = _native_tiles(names)
        if native:
            step = max(1, len(native) // TER_SAMPLE_TILES)
            sample = native[::step][:TER_SAMPLE_TILES]
            label = f"{len(sample)} of {len(native):,} native tiles"
        else:
            mosaic = sorted((n for n in names if n.startswith(".mip/mosaic/L") and n.endswith(".hgt")),
                            key=lambda n: int(Path(n).stem[1:]))
            if not mosaic:
                return _not_run("No .hgt member to sample.")
            sample = mosaic[-1:]
            label = f"mosaic level {Path(sample[0]).stem}"
        lo, hi, void, total = None, None, 0, 0
        for name in sample:
            mn, mx, v, n = _hgt_stats(z.read(name))
            lo = mn if lo is None else min(lo, mn)
            hi = mx if hi is None else max(hi, mx)
            void += v
            total += n
    frac = void / total if total else 0.0
    measured = f"{label}: min {lo:,} m, max {hi:,} m, void {frac * 100:.1f}%"
    # A mosaic spans sea as well as land, so its no-data share says nothing;
    # only native tiles are held to the void limit.
    ok = (TER_ELEV_MIN_M <= lo and hi <= TER_ELEV_MAX_M
          and (not native or frac <= TER_VOID_MAX_FRACTION))
    return ("pass" if ok else "warn", measured, "")


# --- checks: OSM ------------------------------------------------------------

_BBOX = ("min_lat", "max_lat", "min_lon", "max_lon")


def _bbox_tables(ctx):
    return [t for t in ctx.tables if set(_BBOX) <= _columns(ctx.con, t)]


def _c_osm_regions(ctx):
    tables = _bbox_tables(ctx)
    if not tables:
        return _not_run("No table with a bounding box to bin by region.")
    regions = load_regions()
    counts = {}
    for t in tables:
        sums = ", ".join(
            f"SUM(CASE WHEN (min_lat + max_lat) / 2 >= {r.bbox[0]} AND (min_lat + max_lat) / 2 < {r.bbox[2]} "
            f"AND (min_lon + max_lon) / 2 >= {r.bbox[1]} AND (min_lon + max_lon) / 2 < {r.bbox[3]} "
            f"THEN 1 ELSE 0 END)" for r in regions.values())
        row = ctx.con.execute(f'SELECT {sums} FROM "{t}"').fetchone()
        counts[t] = {k: int(v or 0) for k, v in zip(regions, row)}
    ctx.metrics["OSM-001"] = counts
    prev = ctx.prev_metric("OSM-001")
    if prev is None:
        return _no_previous(ctx, " This edition's per-region counts are recorded "
                            "for the next one.")
    worst, emptied = None, False
    for t, by_region in counts.items():
        for k, new in by_region.items():
            old = (prev.get(t) or {}).get(k, 0)
            if old < OSM_REGION_MIN:
                continue
            frac = (new - old) / old
            emptied = emptied or new == 0
            if worst is None or frac < worst[0]:
                worst = (frac, t, k, old, new)
    if worst is None:
        return _not_run(f"No region had {OSM_REGION_MIN} or more features in the previous edition.")
    frac, t, k, old, new = worst
    lead = "largest drop" if frac < 0 else "no region dropped; smallest growth"
    measured = f"{lead}: {t} {k} {_pct(new, old)} ({old:,} -> {new:,})"
    if emptied:
        return ("fail", measured, "")
    return ("warn" if -frac > OSM_REGION_DROP_WARN else "pass", measured, "")


def _c_hwy_schema(ctx):
    try:
        detected = packmeta.detect_content_schema_version(ctx.kind, ctx.path)
    except ValueError as e:
        return ("fail", str(e).replace(str(ctx.path), "<pack>"), "")
    declared = ctx.meta.schema_version
    measured = f"declared {declared}, columns say {detected}"
    return ("pass" if detected == declared else "fail", measured, "")


def _c_osm_bbox(ctx):
    tables = _bbox_tables(ctx)
    if not tables:
        return _not_run("No table with a bounding box.")
    bad = 0
    for t in tables:
        bad += ctx.con.execute(
            f'SELECT COUNT(*) FROM "{t}" WHERE min_lat IS NULL OR max_lat IS NULL '
            f"OR min_lon IS NULL OR max_lon IS NULL OR min_lat > max_lat OR min_lon > max_lon "
            f"OR min_lat < -90 OR max_lat > 90 OR min_lon < -180 OR max_lon > 180").fetchone()[0]
    return ("fail" if bad else "pass", bad, "")


# --- checks: catalogue v2, cross-source (TV7) --------------------------------

NO_TERRAIN = ("no-terrain", "no Copernicus terrain source was given (--terrain)")


def _xs_compare(pairs, outlier_ft):
    """``pairs`` is ``[(key, pack_ft, terrain_ft)]``. Returns (median abs
    difference, p95, outliers as ``{key: rounded difference}``)."""
    diffs = sorted(abs(a - b) for _k, a, b in pairs)
    if not diffs:
        return None, None, {}
    out = {k: round(a - b) for k, a, b in pairs if abs(a - b) > outlier_ft}
    return (diffs[len(diffs) // 2], diffs[int(0.95 * (len(diffs) - 1))], out)


def _xs_judge(ctx, check_id, what, pairs, total, outlier_ft, median_max):
    """Shared verdict for XS-001, XS-002 and TER-005: warn on a median
    beyond ``median_max`` (something systematic) or on an outlier that the
    previous edition did not have; the outliers it did have are carried,
    listed, never accepted as right."""
    med, p95, out = _xs_compare(pairs, outlier_ft)
    labels = ctx.terrain_ref().labels if ctx.terrain else []
    worst = sorted(out.items(), key=lambda kv: -abs(kv[1]))
    ctx.metrics[check_id] = {"compared": len(pairs), "of": total,
                             "median_abs_ft": None if med is None else round(med, 1),
                             "p95_abs_ft": None if p95 is None else round(p95, 1),
                             "outliers": dict(worst[:XS_LIST_MAX]),
                             "outlier_count": len(out), "terrain": labels}
    if not pairs:
        return _not_run(f"No {what} fell on a terrain tile the sources hold "
                        f"({', '.join(labels) or 'none'}).", "no-overlap")
    prev = ctx.prev_metric(check_id)
    new = sorted(k for k in out if prev is not None and k not in (prev.get("outliers") or {}))
    eg = "; ".join(f"{k} {v:+,} ft" for k, v in worst[:5])
    measured = (f"{len(pairs):,} of {total:,} {what} compared; median |difference| "
                f"{med:,.1f} ft, p95 {p95:,.1f} ft; {len(out):,} beyond {outlier_ft:,} ft"
                + (f" (e.g. {eg})" if eg else ""))
    if prev is not None:
        measured += (f"; {len(new)} not beyond it in the previous edition"
                     + (f" ({', '.join(new[:5])}{' ...' if len(new) > 5 else ''})" if new else ""))
    return ("warn" if med > median_max or new else "pass", measured, "")


def _xs_points(con, table, key, elev_expr):
    return {r[0]: r[1:] for r in con.execute(
        f'SELECT {key}, lat, lon, {elev_expr} FROM "{table}" '
        f"WHERE lat IS NOT NULL AND lon IS NOT NULL AND {elev_expr} IS NOT NULL")}


def _xs_sample(ctx, pts):
    m_per_ft = terrain_ref.M_PER_FT
    got = ctx.terrain_ref().sample_many((k, v[0], v[1]) for k, v in pts.items())
    return [(k, pts[k][2], m / m_per_ft) for k, m in got if m is not None]


def _c_xs_airports(ctx):
    if not ctx.terrain:
        return _not_run("No Copernicus terrain source was given (--terrain), so field "
                        "elevations were not compared.", NO_TERRAIN[0])
    if "airports" not in ctx.tables:
        return _not_run("The pack has no airports table.")
    pts = _xs_points(ctx.con, "airports", "icao", "elev_ft")
    return _xs_judge(ctx, "XS-001", "airports", _xs_sample(ctx, pts), len(pts),
                     XS_APT_OUTLIER_FT, XS_APT_MEDIAN_MAX_FT)


def _c_xs_obstacles(ctx):
    if not ctx.terrain:
        return _not_run("No Copernicus terrain source was given (--terrain), so obstacle "
                        "bases were not compared.", NO_TERRAIN[0])
    if "obstacles" not in ctx.tables:
        return _not_run("The pack has no obstacles table.")
    pts = _xs_points(ctx.con, "obstacles", "oas_no", "amsl_ft - agl_ft")
    return _xs_judge(ctx, "XS-002", "obstacles", _xs_sample(ctx, pts), len(pts),
                     XS_OBS_OUTLIER_FT, XS_OBS_MEDIAN_MAX_FT)


def _c_ter_spot(ctx):
    if ctx.airports is None:
        return _not_run("No airports pack was given (--airports) to take field elevations "
                        "from.", "no-airports")
    con = sqlite3.connect(f"file:{ctx.airports}?mode=ro", uri=True)
    try:
        apts = packmeta.read(ctx.airports)
        pts = _xs_points(con, "airports", "icao", "elev_ft")
    finally:
        con.close()
    src = terrain_ref.open_source(ctx.path)
    held = {k: v for k, v in pts.items() if terrain_ref.tile_name(v[0], v[1]) in src.tiles}
    if not held:
        return _not_run(f"No airport in {apts.id} {apts.cycle} falls on a native tile of "
                        "this pack.", "no-overlap")
    ref = terrain_ref.TerrainRef([src])
    pairs = [(k, held[k][2], m / terrain_ref.M_PER_FT)
             for k, m in ref.sample_many((k, v[0], v[1]) for k, v in held.items())
             if m is not None]
    ctx.terrain, ctx._terrain_ref = [str(ctx.path)], ref
    status, measured, note = _xs_judge(ctx, "TER-005", "airports", pairs, len(held),
                                       XS_APT_OUTLIER_FT, XS_APT_MEDIAN_MAX_FT)
    ctx.metrics["TER-005"]["airports"] = f"{apts.id} {apts.cycle}"
    return (status, f"{measured} (field elevations from {apts.id} {apts.cycle})", note)


# --- checks: catalogue v2, golden facts (TV7) ---------------------------------

def _c_golden(ctx):
    facts = golden.for_kind(ctx.kind, golden.load(ctx.facts_path))
    if not facts:
        return _not_run(f"The golden facts file has no {ctx.kind} fact yet.", "no-facts")
    rows = golden.check(ctx.con, facts)
    ctx.metrics["GLD-001"] = rows
    bad = [r for r in rows if r["outcome"] != "match"]
    n = {o: sum(1 for r in rows if r["outcome"] == o)
         for o in ("match", "differs", "not found", "ambiguous")}
    measured = (f"{len(rows)} facts: {n['match']} match, {n['differs']} differ, "
                f"{n['not found']} not found, {n['ambiguous']} ambiguous")
    if bad:
        measured += " (" + "; ".join(
            f"{r['id']}: published {r['expected']:g}, pack "
            f"{'-' if r['found'] is None else r['found'] if isinstance(r['found'], list) else format(r['found'], 'g')}"
            for r in bad[:5]) + ")"
    return ("warn" if bad else "pass", measured, "")


# --- checks: catalogue v2, terrain (TV7) ----------------------------------------

def expected_tiles(region_key: str) -> list[str]:
    """Copernicus GLO-30 tiles that exist inside a region (TER-007), from
    packtools/data/glo30_tiles.txt."""
    region = load_regions()[region_key]
    path = Path(__file__).resolve().parent / "data" / "glo30_tiles.txt"
    tiles = [ln.strip() for ln in path.read_text(encoding="ascii").splitlines()
             if ln.strip() and not ln.startswith("#")]
    return [t for t in tiles if region.contains(*tile_sw_corner(t))]


def _c_ter_expected(ctx):
    native = {Path(n).stem for n in _native_tiles(_terrain_members(ctx))}
    if not native:
        return _not_run("The pack carries no native tiles (TER-002 judges that).", "no-tiles")
    key = ctx.meta.id.removeprefix("terrain-")
    if key not in load_regions():
        return _not_run(f"Pack id {ctx.meta.id!r} names no region in regions.yaml.")
    want = set(expected_tiles(key))
    missing = sorted(want - native)
    ctx.metrics["TER-007"] = {"expected": len(want), "present": len(want & native),
                              "missing": missing}
    measured = (f"{len(want & native):,} of the {len(want):,} Copernicus tiles inside {key} "
                f"present; {len(missing)} missing"
                + (f": {', '.join(missing[:10])}{' ...' if len(missing) > 10 else ''}"
                   if missing else ""))
    return ("warn" if missing else "pass", measured, "")


def _c_ter_tile_void(ctx):
    over, n, worst = [], 0, (0.0, "")
    with zipfile.ZipFile(ctx.path) as z:
        native = _native_tiles(z.namelist())
        if not native:
            return _not_run("The pack carries no native tiles.", "no-tiles")
        for name in native:
            a = array.array("h")
            a.frombytes(z.read(name))
            if sys.byteorder == "little":
                a.byteswap()
            void = sum(a.count(v) for v in _HGT_VOID) / len(a)
            n += 1
            worst = max(worst, (void, Path(name).stem))
            if void > TER_TILE_VOID_MAX:
                over.append(f"{Path(name).stem} {void:.1%}")
    ctx.metrics["TER-008"] = {"tiles": n, "over": over[:XS_LIST_MAX]}
    measured = (f"{n:,} native tiles read; {len(over)} with more than "
                f"{TER_TILE_VOID_MAX:.0%} void; worst {worst[1]} {worst[0]:.2%}"
                + (f" ({', '.join(over[:5])}{' ...' if len(over) > 5 else ''})" if over else ""))
    return ("warn" if over else "pass", measured, "")


# --- checks: catalogue v2, OSM per state or province (TV7) ----------------------

def _predates(ctx, check_id: str) -> bool:
    """The previous record has no entry for ``check_id``: it was written
    before the check existed."""
    return not any(c.get("id") == check_id for c in (ctx.previous or {}).get("checks") or [])


def _osm_no_metric(ctx, check_id: str, what: str) -> tuple:
    """not-run for a previous record without ``check_id``'s metric: exempt
    only when that record predates the check."""
    if _predates(ctx, check_id):
        return _not_run(f"The previous edition's record has no {what} (it predates catalogue "
                        "v2); this record carries them for the next edition.",
                        NO_PREVIOUS_METRIC[0])
    return _not_run(f"The previous edition's record lists {check_id} but holds no {what} "
                    "(the check did not complete there), so there is nothing to compare "
                    "against.", "previous-metric-missing")


def _osm_state_metrics(ctx):
    """Per-state counts and measures for every bbox table, computed once
    for OSM-002 and OSM-006."""
    if ctx._osm_states is None:
        ctx._osm_states = {t: admin1.per_state(ctx.con, t) for t in _bbox_tables(ctx)}
    return ctx._osm_states


def _state_drops(cur: dict, prev: dict, floor: float) -> list[tuple]:
    """``cur`` and ``prev`` are ``{table: {state: number}}``. Returns
    ``(fraction, table, state, old, new)`` for every state that held at
    least ``floor`` in the previous edition, worst first. Features binned
    OUTSIDE every state are not judged."""
    rows = []
    for t, by_state in cur.items():
        for st, old in ((prev or {}).get(t) or {}).items():
            if st == admin1.OUTSIDE or not isinstance(old, (int, float)) or old < floor:
                continue
            new = by_state.get(st, 0)
            rows.append(((new - old) / old, t, st, old, new))
    return sorted(rows)


def _c_osm_states(ctx):
    tables = _bbox_tables(ctx)
    if not tables:
        return _not_run("No table with a bounding box to bin by state.")
    per = _osm_state_metrics(ctx)
    counts = {t: {st: v["features"] for st, v in by.items()} for t, by in per.items()}
    ctx.metrics["OSM-002"] = counts
    prev = ctx.prev_metric("OSM-002")
    if prev is None:
        if ctx.previous is not None:
            return _osm_no_metric(ctx, "OSM-002", "per-state counts")
        return _no_previous(ctx, " This edition's per-state counts are recorded for the "
                            "next one.")
    drops = _state_drops(counts, prev, OSM_STATE_MIN)
    if not drops:
        return _not_run(f"No state had {OSM_STATE_MIN} or more features in the previous edition.")
    frac, t, st, old, new = drops[0]
    emptied = [d for d in drops if d[4] == 0]
    over = [d for d in drops if -d[0] > OSM_STATE_DROP_WARN]
    lead = "largest drop" if frac < 0 else "no state dropped; smallest growth"
    measured = (f"{lead}: {t} {st} {_pct(new, old)} ({old:,} -> {new:,}); "
                f"{len(over)} states down more than {OSM_STATE_DROP_WARN:.0%}, "
                f"{len(emptied)} at zero")
    if emptied:
        return ("fail", measured, "")
    return ("warn" if over else "pass", measured, "")


def _c_osm_measure(ctx):
    tables = [t for t in _bbox_tables(ctx) if t in admin1.MEASURES]
    if not tables:
        return _not_run("No line or polygon table with vertices to measure.")
    per = _osm_state_metrics(ctx)
    cur = {t: {st: v.get(admin1.MEASURES[t][0], 0.0) for st, v in per[t].items()}
           for t in tables}
    ctx.metrics["OSM-006"] = cur
    prev = ctx.prev_metric("OSM-006")
    if prev is None:
        if ctx.previous is not None:
            return _osm_no_metric(ctx, "OSM-006", "per-state lengths or areas")
        return _no_previous(ctx, " This edition's per-state lengths and areas are recorded "
                            "for the next one.")
    drops = []
    for t in tables:
        drops += _state_drops({t: cur[t]}, {t: prev.get(t) or {}},
                              OSM_MEASURE_MIN[admin1.MEASURES[t][0]])
    if not drops:
        return _not_run("No state had enough length or area in the previous edition to judge.")
    drops.sort()
    frac, t, st, old, new = drops[0]
    unit = "km" if admin1.MEASURES[t][0] == "length_km" else "km2 summed polygon area"
    over = [d for d in drops if -d[0] > OSM_STATE_DROP_WARN]
    lead = "largest drop" if frac < 0 else "no state dropped; smallest growth"
    measured = (f"{lead}: {t} {st} {_pct(new, old)} ({old:,.0f} -> {new:,.0f} {unit}); "
                f"{len(over)} state-table pairs down more than {OSM_STATE_DROP_WARN:.0%}")
    if any(d[4] == 0 for d in drops):
        return ("fail", measured, "")
    return ("warn" if over else "pass", measured, "")


# --- the catalogue ----------------------------------------------------------

def _fixed_not_run(note: str):
    return lambda ctx: _not_run(note)


def _names(points) -> str:
    names = [p[0] for p in points]
    return ", ".join(names[:-1]) + " and " + names[-1]


def _probe_coverage() -> str:
    d = device_probe
    return (f"US kinds, {len(d._US_POINTS)} CONUS metros ({_names(d._US_POINTS)}; "
            "for airspace, Class B sectors there); "
            f"airports (Canada), {_names(d._CA_POINTS)}; water, {_names(d._WATER_POINTS)}; "
            f"rivers, {_names(d._RIVER_POINTS)}; "
            f"navaids, idents {', '.join(d._NAVAID_IDENTS)}; procedures, airways "
            f"{', '.join(d._AIRWAY_IDENTS)}; terrain, one native tile or the coarsest "
            "mosaic level; charts, the first tile of each level and a window over it; "
            "plates, per region two approaches looked up by CIFP ident as the CHARTS key "
            "does, page 1 drawn, and each airport's diagram; "
            "gnss, fix-gateway's RAIM reader keeps every satellite and outage and reads "
            "the almanac week the builder resolved")


_COMMON = [
    Check("PACK-001", "pack_meta is readable and names a known kind", True,
          "pack_meta present; kind is one the device knows",
          "A pack_meta that is well formed but names the wrong id or cycle for the "
          "bytes inside.", _c_meta),
    Check("PACK-002", "Attribution and license are recorded in pack_meta", True,
          "both non-empty",
          "A license tag or attribution that is present but wrong for the data.",
          _c_meta_fields),
    Check("PACK-003", "Origin label is federal, agency, community or user-supplied", True,
          "one of federal / agency / community / user-supplied",
          "Whether the label matches where the data really came from. For a kind with "
          "a default label (ORIGIN_BY_KIND in packtools/report.py) the label comes from "
          "that table, not from the builder or the pack, so the check is tautological "
          "and always passes; measured says which. With --origin it shows only that the "
          "label given is one of the four.", _c_origin, "AER-699"),
    Check("PACK-004", "Upstream sources are recorded", False,
          "at least one source, each with a non-empty edition and a 64-hex sha256",
          "A recorded source that is not the one the build actually used, and an "
          "edition or sha256 that is well formed but wrong.",
          _c_sources),
    Check("ACC-001", "Device acceptance: the device's own reader (pyEfis's; "
          "fix-gateway's for gnss) opens the pack and answers a fixed query set", True,
          "the reader opens the pack and every query returns data",
          "Wrong values the reader accepts. It shows the device can open and query "
          "these bytes, not that what it returns is right. The queries cover fixed "
          "points only: " + _probe_coverage() + ". So it cannot catch a missing Alaska, "
          "Hawaii or Puerto Rico, or any state or province that holds none of those "
          "points.", _c_device),
]

_SQLITE = [
    Check("SQL-001", "SQLite structure is sound (PRAGMA quick_check)", True, "ok",
          "Wrong data in a structurally sound file, and an index whose contents do not "
          "match its table: quick_check does not verify index contents, which is "
          "SQLite's documented difference from integrity_check. IDX-001 covers the "
          "R-trees.", _c_quick_check),
    Check("ROW-001", "No data table is empty", True,
          "0 empty tables, apart from those declared empty by design for the kind "
          "(water: waterway_lines)",
          "A table that has rows but is missing most of them.", _c_empty),
    Check("ROW-002", "Row counts against the previous edition", False,
          f"Provisional threshold: no table moves more than {ROW_DELTA_WARN:.0%}; a larger "
          "move needs a build note",
          "A change that keeps counts steady (rows replaced by wrong rows), any defect "
          "already present in the previous edition, and a loss under the threshold (for "
          "obstacles at 10%, about 65,000 rows).", _c_row_delta,
          provisional=PROVISIONAL),
    Check("ROW-003", "No table of the previous edition has disappeared", True,
          "every table in the previous edition is still present, unless schema_version "
          "changed",
          "A table dropped together with a schema_version bump that should not have "
          "been; the bump is taken as the declaration that the drop is intended.",
          _c_tables_kept, "AER-4102", exempt=(FIRST_EDITION,)),
]

_FEDERAL = [
    Check("SG-001", "schema_guard layer 1: input CSV structure matches the committed snapshot",
          True, "no added, removed, retyped or widened column",
          "A change in the values inside an unchanged column layout.",
          _guard_layer(1), "NASR 26-01"),
    Check("SG-002", "schema_guard layer 2: every column the builder reads is present",
          True, "all required headers present",
          "A column that is present but filled with wrong or blank values.",
          _guard_layer(2), "NASR 26-01"),
    Check("SG-003", "schema_guard layer 3: policed columns hold only known values",
          True, "no unknown value in a policed column",
          "A known value used with a new meaning, and every column the contract "
          "does not police.", _guard_layer(3), "NASR 26-01"),
    Check("SG-004", "schema_guard layer 4: output tables clear their row floors",
          True, "every floored table at or above its floor (half an observed build)",
          "A loss smaller than half an observed build, and a table with enough rows "
          "that are wrong.", _guard_layer(4), "NASR 26-01"),
]

_COORD_CHECKS = [
    Check("GEO-001", "Coordinates are present, valid and not at 0,0", True,
          "0 bad coordinates. On point tables a NULL latitude or longitude is bad; on "
          "procedure and airway legs a leg with no fix position is left to PROC-FIX-001",
          "A plausible coordinate in the wrong place, such as a transposed digit that "
          "still lands on land. On airway_legs, a leg with a NULL fix position (no "
          "check counts those).", _c_coords_valid),
    Check("UNQ-001", "Identifiers that must be unique are unique", True, "0 duplicates",
          "Two different things given the same correct-looking identifier in "
          "different tables, and a wrong identifier that happens to be unique.",
          _c_unique),
]

_FEDERAL_GEO = [
    Check("GEO-002", "Points outside the US coverage envelope, against the previous edition",
          False,
          f"Provisional threshold: no growth beyond {GEO_OUTSIDE_GROWTH_ROWS} points or "
          f"{GEO_OUTSIDE_GROWTH_FRACTION:.0%}, whichever is larger. FAA files carry real "
          "oceanic and foreign points, so the count is tracked, not forbidden",
          "A point moved to the wrong place inside the envelope; the envelope is a "
          "handful of boxes, not a coastline.", _c_envelope, provisional=PROVISIONAL),
]

# --- checks: charts (SECT5, SECT6) --------------------------------------------

def _c_cht_index(ctx):
    """The pack holds exactly the tiles its ``charts_index.json`` counts, per
    tier and level, and at least one native Sectional tile."""
    with zipfile.ZipFile(ctx.path) as z:
        try:
            index = json.loads(z.read("charts_index.json"))
        except (KeyError, ValueError) as e:
            return ("fail", f"charts_index.json unreadable: {e}", "")
        held: dict[str, int] = {}
        for n in z.namelist():
            parts = n.split("/")
            if len(parts) == 4 and parts[3].endswith(".png"):
                held[f"{parts[0]}/{parts[1]}"] = held.get(f"{parts[0]}/{parts[1]}", 0) + 1
    want = {k: int(v) for k, v in (index.get("tiles") or {}).items()}
    native = f"sec/k{(index.get('tiers') or {}).get('sec', {}).get('native', 2)}"
    if held != want:
        diff = sorted(f"{k}: {held.get(k, 0)} held, {want.get(k, 0)} indexed"
                      for k in set(held) | set(want) if held.get(k, 0) != want.get(k, 0))
        return ("fail", "; ".join(diff), "")
    if not held.get(native):
        return ("fail", f"no {native} tile", "")
    return ("pass", ", ".join(f"{k} {v}" for k, v in sorted(held.items()))
            + f"; {len(index.get('charts') or [])} chart(s)", "")


def _c_cht_registration(ctx):
    """SECT5's measurement on the built pack: per chart its index names,
    NASR's airports against where the native tiles draw them
    (packtools/chart_registration.py, docs/charts.md "Registration")."""
    from . import chart_registration as reg
    from . import vfr_crops
    if ctx.airports is None:
        return _not_run("Needs a NASR airports pack (--airports; charts.yml fetches "
                        "airports-conus through the signed manifest) to place each "
                        "chart's airports.", "no-airports")
    with zipfile.ZipFile(ctx.path) as z:
        charts = json.loads(z.read("charts_index.json"))["charts"]
    results = reg.measure(reg.zip_reader(ctx.path), vfr_crops.load(), ctx.airports, charts)
    block = reg.report(results)
    try:
        apts = packmeta.read(ctx.airports)
        label = f"{apts.id} {apts.cycle}"
    except (sqlite3.Error, KeyError, ValueError, OSError):
        label = Path(ctx.airports).name          # a bare NASR sqlite, no pack_meta
    ctx.metrics["CHT-001"] = dict(block, airports=label)
    judged = [r for r in results.values() if reg.judged(r)]
    bad = reg.problems(results)
    worst = max((r.summary()["median_m"] for r in judged if r.found), default=None)
    head = (f"{len(judged)} of {len(results)} chart(s) judged against {label}"
            + (f"; worst judged median {worst:.0f} m" if worst is not None else ""))
    if bad:
        return ("fail", head + "; " + "; ".join(bad), "")
    if not judged:
        return ("fail", head + ": no chart has enough measurable airports to judge", "")
    return ("pass", head, "")


# --- checks: plates (PLATEPUB1) -----------------------------------------------

def _c_plt_files(ctx):
    """Every chart record's PDF is in ``plate_files``, every stored PDF is
    named by a record, and each one's bytes are a PDF of the length and
    sha256 its row records."""
    con = ctx.con
    # NOT EXISTS, not NOT IN: pdf_name may be NULL (a TEXT PRIMARY KEY in
    # SQLite allows it), and NOT IN against a subquery holding a NULL is
    # never true, which passed a record whose PDF was missing (QA, AER-9433).
    missing = [r[0] for r in con.execute(
        "SELECT DISTINCT p.pdf_name FROM plates p WHERE NOT EXISTS "
        "(SELECT 1 FROM plate_files f WHERE f.pdf_name = p.pdf_name) ORDER BY p.pdf_name")]
    orphan = [r[0] for r in con.execute(
        "SELECT f.pdf_name FROM plate_files f WHERE COALESCE(f.pdf_name, '') != '' "
        "AND NOT EXISTS (SELECT 1 FROM plates p WHERE p.pdf_name = f.pdf_name) "
        "ORDER BY f.pdf_name")]
    unnamed = con.execute("SELECT COUNT(*) FROM plate_files WHERE pdf_name IS NULL "
                          "OR pdf_name = ''").fetchone()[0]
    bad, n, total = [], 0, 0
    for name, sha, size, data in con.execute(
            "SELECT pdf_name, sha256, bytes, data FROM plate_files ORDER BY pdf_name"):
        n += 1
        data = bytes(data or b"")
        total += len(data)
        if len(data) != size:
            bad.append(f"{name}: {len(data):,} B stored, row says {size:,}")
        elif hashlib.sha256(data).hexdigest() != sha:
            bad.append(f"{name}: sha256 differs from its row")
        elif not data.startswith(b"%PDF-"):
            bad.append(f"{name}: not a PDF")
    records = con.execute("SELECT COUNT(*) FROM plates").fetchone()[0]
    head = f"{records:,} chart record(s), {n:,} PDF(s), {total:,} B"
    parts = ([f"{len(missing)} record PDF(s) not stored: {', '.join(missing[:5])}"] if missing
             else []) + ([f"{len(orphan)} stored PDF(s) no record names: "
                          f"{', '.join(orphan[:5])}"] if orphan else []) + bad[:5] \
        + ([f"and {len(bad) - 5} more"] if len(bad) > 5 else [])
    if unnamed:
        parts.append(f"{unnamed} stored PDF(s) with no name")
    if not records:
        parts.append("no chart records")
    return ("fail" if parts else "pass", head + ("; " + "; ".join(parts) if parts else ""), "")


def _c_plt_delta(ctx):
    """The region's chart records against its previous edition's."""
    if ctx.previous is None:
        return _no_previous(ctx)
    old = ((ctx.previous.get("tables") or {}).get("plates") or {}).get("rows")
    if not old:
        return _not_run("The previous edition's record has no plates table count.",
                        "no-previous-metric")
    new = ctx.tables.get("plates", 0)
    measured = f"plates {old:,} -> {new:,} ({_pct(new, old)})"
    return ("fail" if abs(new - old) / old > PLT_DELTA_MAX else "pass", measured, "")


# --- checks: gnss (RAIM1b) ----------------------------------------------------

def _gnss_doc(ctx) -> dict:
    return json.loads(ctx.path.read_text(encoding="utf-8"))


def _gnss_time(text, where: str) -> _dt.datetime:
    if not (isinstance(text, str) and _UTC.fullmatch(text)):
        raise ValueError(f"{where} is not an ISO UTC time: {text!r}")
    return _dt.datetime.fromisoformat(text.replace("Z", "+00:00"))


def _gnss_sources(section: dict, where: str) -> list[str]:
    srcs = section.get("sources")
    if not (isinstance(srcs, list) and srcs):
        return [f"{where}: no sources"]
    return [f"{where}: source {s.get('url')!r} is not a NAVCEN URL with a 64-hex sha256"
            for s in srcs if not (isinstance(s, dict)
                                  and str(s.get("url", "")).startswith(gnss.NAVCEN + "/")
                                  and _HEX64.match(str(s.get("sha256", ""))))]


#: mp-gnss/1 satellite key -> (type, physical range), from the builder's
#: YUMA table: the bytes being signed must still satisfy what was parsed.
_GNSS_SAT = {key: (typ, rng) for key, typ, rng in gnss._YUMA_FIELDS.values() if key != "week"}


def _gnss_problems(doc: dict, meta) -> tuple[list[str], dict]:
    """Everything wrong with an mp-gnss/1 document as published, and what was
    measured. Read from the pack's own bytes, not from the builder's parse."""
    bad, seen, generated = [], {}, None
    if doc.get("schema") != gnss.SCHEMA:
        return [f"schema is {doc.get('schema')!r}, not {gnss.SCHEMA}"], seen
    alm, nanu = doc.get("almanac"), doc.get("nanu")
    if not isinstance(alm, dict) or not isinstance(nanu, dict):
        return ["almanac or nanu section missing"], seen
    sats = alm.get("satellites")
    sats = sats if isinstance(sats, list) else []
    prns = []
    for i, sat in enumerate(sats):
        if not isinstance(sat, dict):
            bad.append(f"satellite {i}: not an object")
            continue
        for key, (typ, rng) in _GNSS_SAT.items():
            v = sat.get(key)
            if isinstance(v, bool) or not isinstance(v, (int, float)) \
                    or (typ is int and not isinstance(v, int)) or not math.isfinite(v):
                bad.append(f"satellite {i}: {key} is {v!r}")
            elif not rng[0] <= v <= rng[1]:
                bad.append(f"satellite {i} (PRN {sat.get('prn')}): {key} = {v} outside {rng}")
        if sat.get("toa_s") != alm.get("toa_s"):
            bad.append(f"satellite {i}: toa_s differs from the almanac's")
        prns.append(sat.get("prn"))
    if len(set(map(str, prns))) != len(prns):
        bad.append("a PRN appears twice")
    if len(sats) < gnss.MIN_SATELLITES:
        bad.append(f"{len(sats)} satellites, below the floor of {gnss.MIN_SATELLITES}")
    seen["satellites"] = len(sats)
    try:
        week, toa_s = int(alm["week"]), float(alm["toa_s"])
        toa = _gnss_time(alm.get("toa_gps"), "almanac.toa_gps")
        if alm.get("week_mod1024") != week % 1024:
            bad.append(f"week_mod1024 {alm.get('week_mod1024')} is not week {week} mod 1024")
        if toa != gnss.GPS_EPOCH + _dt.timedelta(weeks=week, seconds=toa_s):
            bad.append(f"toa_gps {alm['toa_gps']} is not week {week} + {toa_s:.0f} s")
        generated = _gnss_time(doc.get("generated"), "generated")
        age = (generated - toa).total_seconds() / 86400
        seen.update(toa_gps=alm["toa_gps"], age_days=round(age, 2))
        if not -7 <= age <= gnss.MAX_ALMANAC_AGE_DAYS:
            bad.append(f"almanac TOA is {age:.1f} days before generation "
                       f"(allowed -7..{gnss.MAX_ALMANAC_AGE_DAYS})")
    except (KeyError, TypeError, ValueError) as e:
        bad.append(f"almanac time: {e}")
    considered = nanu.get("considered")
    considered = considered if isinstance(considered, list) else []
    latest = nanu.get("latest")
    if not considered or latest != max(considered, default=None):
        bad.append(f"nanu.latest {latest!r} is not the highest NANU considered")
    seen["nanu_latest"] = latest
    try:
        _gnss_time(nanu.get("latest_dtg"), "nanu.latest_dtg")
    except ValueError as e:
        bad.append(str(e))
    windows = nanu.get("outages")
    windows = windows if isinstance(windows, list) else None
    if windows is None:
        bad.append("nanu.outages is not a list")
    for i, w in enumerate(windows or []):
        where = f"outage {i}"
        try:
            if not (isinstance(w.get("prn"), int) and 1 <= w["prn"] <= 32):
                raise ValueError(f"{where}: prn {w.get('prn')!r}")
            if gnss.NANU_TYPES.get(w.get("type")) not in ("window", "replace"):
                raise ValueError(f"{where}: type {w.get('type')!r} sets no window")
            if w.get("nanu") not in considered:
                raise ValueError(f"{where}: NANU {w.get('nanu')!r} was not considered")
            start = _gnss_time(w.get("start"), f"{where} start")
            if w.get("stop") is not None and _gnss_time(w["stop"], f"{where} stop") < start:
                raise ValueError(f"{where}: stop is before start")
        except (AttributeError, ValueError) as e:
            bad.append(str(e) if isinstance(e, ValueError) else f"{where}: not an object")
    seen["outages"] = len(windows or [])
    bad += _gnss_sources(alm, "almanac") + _gnss_sources(nanu, "nanu")
    # Currency: the daily cadence (cycles.daily_cycle), as build-pack and
    # run_cyclical stamp it.
    try:
        eff = _dt.date.fromisoformat(meta.effective or "")
        if meta.cycle != eff.strftime("%y%m%d"):
            bad.append(f"cycle {meta.cycle} is not the effective date {eff} as YYMMDD")
        if meta.expires != (eff + _dt.timedelta(days=gnss.VALID_DAYS)).isoformat():
            bad.append(f"expires {meta.expires} is not {gnss.VALID_DAYS} days after {eff}")
        if generated is not None and generated.date() != eff:
            bad.append(f"generated {doc['generated']} is not on the effective date {eff}")
    except ValueError as e:
        bad.append(f"pack_meta currency: {e}")
    return bad, seen


def _c_gnss_content(ctx):
    try:
        doc = _gnss_doc(ctx)
    except (OSError, ValueError) as e:
        return ("fail", f"not a JSON document: {e}", "")
    bad, seen = _gnss_problems(doc, ctx.meta)
    ctx.metrics["GNSS-002"] = {k: seen.get(k) for k in ("toa_gps", "nanu_latest", "satellites")}
    if bad:
        more = f" (+{len(bad) - 5} more)" if len(bad) > 5 else ""
        return ("fail", "; ".join(bad[:5]) + more, "")
    return ("pass", f"{seen['satellites']} satellites, almanac TOA {seen['toa_gps']} "
                    f"({seen['age_days']:+.1f} days at generation), {seen['outages']} outage "
                    f"window(s), newest NANU {seen['nanu_latest']}", "")


def _c_gnss_newer(ctx):
    if ctx.previous is None:
        return _no_previous(ctx)
    prev = ctx.prev_metric("GNSS-002")
    cur = ctx.metrics.get("GNSS-002") or {}
    if not prev or None in (prev.get("toa_gps"), prev.get("nanu_latest")):
        return _not_run("The previous edition's record carries no GNSS-002 metric to compare "
                        "against.", "no-previous-metric")
    if None in (cur.get("toa_gps"), cur.get("nanu_latest")):
        return ("fail", "this pack's almanac TOA or newest NANU could not be read (GNSS-001)", "")
    older = []
    if cur["toa_gps"] < prev["toa_gps"]:
        older.append(f"almanac TOA {cur['toa_gps']} is before the previous {prev['toa_gps']}")
    if cur["nanu_latest"] < prev["nanu_latest"]:
        older.append(f"newest NANU {cur['nanu_latest']} is below the previous "
                     f"{prev['nanu_latest']}")
    if older:
        return ("fail", "; ".join(older), "")
    return ("pass", f"almanac TOA {prev['toa_gps']} -> {cur['toa_gps']}, newest NANU "
                    f"{prev['nanu_latest']} -> {cur['nanu_latest']}", "")


_GNSS_CHECKS = [
    Check("GNSS-001", "The mp-gnss/1 document is whole, in range and current", True,
          f"schema mp-gnss/1; at least {gnss.MIN_SATELLITES} satellites, unique PRNs, every "
          "almanac field present and inside the builder's GPS-orbit range; toa_gps equal to "
          f"the full week plus toa_s and -7..{gnss.MAX_ALMANAC_AGE_DAYS} days before "
          "generation; every outage on PRN 1-32 from a window-setting NANU the build "
          "considered, stop not before start; NAVCEN sources with sha256 for both sections; "
          f"cycle the effective date as YYMMDD and expiry {gnss.VALID_DAYS} days after it",
          "An almanac or a NANU outage that is well formed and in range but wrong: the "
          "values are NAVCEN's, checked against the physical range of a GPS orbit, not "
          "against the broadcast almanac. A constellation the almanac reports unhealthy: "
          f"the {gnss.MIN_SATELLITES}-satellite floor counts almanac entries, not healthy "
          "satellites, so an almanac with every satellite unhealthy passes. A NANU the "
          "build never read (the walk stops 45 days back; older states come only from the "
          "constellation page's links). And the corrections in GENERAL NANUs, which are carried as text and never applied.",
          _c_gnss_content, "RAIM1b"),
    Check("GNSS-002", "Not older than the previous edition", True,
          "the almanac TOA and the newest NANU number are each at or after the previous "
          "edition's",
          "A newer pack that is wrong, a satellite dropped while the TOA moves forward, and "
          "a rebuild from the same NAVCEN files (equal TOA and NANU pass).",
          _c_gnss_newer, "RAIM1b", exempt=(FIRST_EDITION,)),
]


# --- checks: rivers (makerplane-data#16) -------------------------------------

def _c_riv_classes(ctx):
    if "highway_lines" not in ctx.tables:
        return ("fail", "no highway_lines table", "")
    counts = dict(ctx.con.execute("SELECT fclass, COUNT(*) FROM highway_lines GROUP BY fclass"))
    ctx.metrics["RIV-001"] = counts
    extra = sorted(set(counts) - set(RIV_CLASS_FLOORS))
    short = [f"{k} {counts.get(k, 0):,} < {floor:,}" for k, floor in RIV_CLASS_FLOORS.items()
             if counts.get(k, 0) < floor]
    measured = ", ".join(f"{k} {counts.get(k, 0):,}" for k in RIV_CLASS_FLOORS)
    if extra:
        measured += "; classes not in the pack's set: " + ", ".join(
            f"{k} {counts[k]:,}" for k in extra)
    if short:
        measured += "; under the floor: " + "; ".join(short)
    return ("fail" if extra or short else "pass", measured, "")


def _seg_km(verts: bytes, lat: float, lon: float) -> float:
    """Shortest distance in km from (lat, lon) to a float32 (lat, lon)
    polyline blob, on a flat-earth approximation around the point."""
    v = array.array("f")
    v.frombytes(verts[: len(verts) // 8 * 8])
    if sys.byteorder != "little":
        v.byteswap()
    kx = math.cos(math.radians(lat)) * admin1.KM_PER_DEG
    xy = [((v[i + 1] - lon) * kx, (v[i] - lat) * admin1.KM_PER_DEG)
          for i in range(0, len(v), 2)]
    best = min((math.hypot(x, y) for x, y in xy), default=math.inf)
    for (ax, ay), (bx, by) in zip(xy, xy[1:]):
        dx, dy = bx - ax, by - ay
        ll = dx * dx + dy * dy
        if ll > 0:
            t = min(1.0, max(0.0, -(ax * dx + ay * dy) / ll))
            best = min(best, math.hypot(ax + t * dx, ay + t * dy))
    return best


def _c_riv_rank(ctx):
    if "highway_lines" not in ctx.tables:
        return ("fail", "no highway_lines table", "")
    if "rank" not in _columns(ctx.con, "highway_lines"):
        return ("fail", "highway_lines has no rank column", "")
    by_rank = dict(ctx.con.execute(
        "SELECT rank, COUNT(*) FROM highway_lines GROUP BY rank"))
    ctx.metrics["RIV-002"] = {"ranks": {str(k): v for k, v in by_rank.items()}}
    bad = {k: v for k, v in by_rank.items() if k not in (1, 2, 3)}
    not_river = ctx.con.execute(
        "SELECT COUNT(*) FROM highway_lines WHERE rank = 1 AND fclass != 'river'").fetchone()[0]
    missed = []
    pad = RIV_MAJOR_KM / admin1.KM_PER_DEG
    for name, lat, lon in RIV_MAJOR_POINTS:
        dlon = pad / max(0.05, math.cos(math.radians(lat)))
        rows = ctx.con.execute(
            "SELECT l.verts FROM highway_rtree r JOIN highway_lines l ON l.id = r.id "
            "WHERE r.max_lat >= ? AND r.min_lat <= ? AND r.max_lon >= ? AND r.min_lon <= ? "
            "AND l.rank = 1", (lat - pad, lat + pad, lon - dlon, lon + dlon)).fetchall()
        if not any(_seg_km(v, lat, lon) <= RIV_MAJOR_KM for (v,) in rows):
            missed.append(name)
    found = len(RIV_MAJOR_POINTS) - len(missed)
    measured = (", ".join(f"rank {k} {v:,}" for k, v in sorted(by_rank.items(), key=str))
                + f"; {found}/{len(RIV_MAJOR_POINTS)} major-river places on a rank-1 line")
    if missed:
        measured += "; missing: " + ", ".join(missed)
    if not_river:
        measured += f"; {not_river:,} rank-1 lines that are not rivers"
    if bad:
        measured += "; ranks outside 1-3: " + ", ".join(f"{k} {v:,}" for k, v in bad.items())
    return ("fail" if missed or not_river or bad else "pass", measured, "")


#: The 48 contiguous states and DC, as admin1 names them.
CONUS_ADMIN1 = tuple(f"US-{s}" for s in (
    "AL AZ AR CA CO CT DE DC FL GA ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ "
    "NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY").split())


def _c_riv_states(ctx):
    if "highway_lines" not in ctx.tables:
        return ("fail", "no highway_lines table", "")
    per = _osm_state_metrics(ctx).get("highway_lines", {})
    counts = {st: per.get(st, {}).get("features", 0) for st in CONUS_ADMIN1}
    ctx.metrics["RIV-003"] = counts
    short = sorted(st for st, n in counts.items() if n < RIV_STATE_FLOORS[st])
    least = min(counts, key=lambda st: counts[st] / RIV_STATE_FLOORS[st])
    measured = (f"{len(CONUS_ADMIN1) - len(short)}/{len(CONUS_ADMIN1)} states at or above "
                f"their floor; nearest {least} {counts[least]:,} against "
                f"{RIV_STATE_FLOORS[least]:,}")
    if short:
        measured += "; short: " + ", ".join(
            f"{st} {counts[st]:,} < {RIV_STATE_FLOORS[st]:,}" for st in short)
    return ("fail" if short else "pass", measured, "")


_RIVERS_CHECKS = [
    Check("RIV-001", "River and canal line counts clear their floors, and no other class "
          "is in the pack", True,
          "river and canal each at or above the floor (half an observed build: "
          + ", ".join(f"{k} {v:,}" for k, v in RIV_CLASS_FLOORS.items())
          + "); no stream, drain or other class",
          "A loss smaller than half an observed build (ROW-002 and OSM-002 track that "
          "against the previous edition), lines that are present but wrong, and lines "
          "present twice (the builder's per-OSM-id dedupe prevents those; nothing checks it).",
          _c_riv_classes, "makerplane-data#16"),
    Check("RIV-002", "Every line has a rank, and known major rivers hold rank 1", True,
          "every rank 1, 2 or 3; rank 1 only on rivers; a rank-1 river line within "
          f"{RIV_MAJOR_KM:g} km of each of {len(RIV_MAJOR_POINTS)} places on major rivers "
          "(" + ", ".join(p[0] for p in RIV_MAJOR_POINTS) + ")",
          "A rank that is wrong for a river not on the list, a major river broken into "
          "pieces between the places checked, and a minor river wrongly ranked 1. Nor the "
          "share of lines at each rank: a pack with every river ranked 1, or none ranked 2, "
          "passes. And a line moved by less than the distance limit.",
          _c_riv_rank, "makerplane-data#16"),
    Check("RIV-003", "Every contiguous state and DC holds its share of river lines", True,
          "each of the 48 states and DC at or above its floor (half its count in an observed "
          "build, report.RIV_STATE_FLOORS), binned by the centre of each line's bounding box "
          "like OSM-002",
          "A state that lost less than half its lines (OSM-002 judges that against the "
          "previous edition), and a loss inside a state that a neighbour's lines in shared "
          "border cells make up for.",
          _c_riv_states, "makerplane-data#16"),
]


_KIND_CHECKS: dict[str, list[Check]] = {
    "gnss": _GNSS_CHECKS,
    "rivers": _RIVERS_CHECKS,
    "obstacles": [
        Check("OBS-001", "The obstacles table clears its row floor", True,
              "at or above the floor: half an observed build (half of the 657,181 "
              "obstacles in 261001)",
              "A loss smaller than half an observed build (ROW-002 tracks that against "
              "the previous edition, as a warn), and rows that are present but wrong.",
              _c_row_floor, "AER-4102"),
    ],
    "navaids": [
        Check("UNQ-002", "Identifiers the FAA reuses, against the previous edition", False,
              "no more reused navaid idents or airway sequence numbers than the previous "
              "edition", "Whether any one reuse is legitimate; the check only counts them.",
              _c_reused),
    ],
    "procedures": [
        Check("PROC-TBL-001", "Every table the procedures builder creates is present", True,
              "0 missing tables, against the CREATE TABLE statements in the builder's "
              "schema (packtools/build/procedures.py)",
              "A table that is present but empty (ROW-001) or short of rows, and an "
              "extra table the builder does not create.", _c_proc_tables, "AER-4598"),
        Check("PROC-FIX-001", "Procedure legs that name a fix the build could not place",
              False,
              "none outside the source gaps the builder declares (KNOWN_SOURCE_GAPS, "
              "each a fix the source names but never defines). pyEfis refuses a "
              "procedure with any such leg (AER-5612)",
              "A fix placed at the wrong coordinates. Legs with no fix by design (for "
              "example heading legs) are not counted.", _c_unresolved),
        Check("PROC-AWY-001", "Airway idents are unique", True, "0 duplicate idents",
              "Two areas' airways merged under one ident row; PROC-AWY-002 looks for "
              "that.", _c_awy_unique, "AER-1979"),
        Check("PROC-AWY-002", "No airway mixes legs from two areas (repeated sequence "
              "numbers)", True, "0 airways",
              "Two areas' legs merged with sequence numbers that do not collide, and an "
              "airway whose legs are all present but in the wrong order.",
              _c_awy_collision, "AER-1979"),
        Check("PROC-MSA-001", "Every PS record in the source file is in the msa table", True,
              "as many MSA records (and continuation records) in the pack as PS records in "
              "the source FAACIFP18",
              "A record that is present but decoded wrong; PROC-MSA-002 and -003 look for "
              "that.", _c_msa_census, "AER-4446"),
        Check("PROC-MSA-002", "Each MSA's sectors cover 360 degrees with no gap or overlap",
              True, "0 records: every sector ends where the next begins, the last closes "
              "on the first, and together they span 360 degrees (one sector: start equals "
              "end)",
              "A consistent set of sectors with the wrong altitude in one of them, and a "
              "column shift that keeps the bearings contiguous.", _c_msa_coverage, "AER-4446"),
        Check("PROC-MSA-003", "MSA altitudes, radii and bearing references are plausible",
              True, f"altitudes {MSA_ALT_MIN_FT:,}-{MSA_ALT_MAX_FT:,} ft, radii "
              f"{MSA_RADIUS_MIN_NM}-{MSA_RADIUS_MAX_NM} nm, bearings referenced M or T",
              "A wrong value inside the bounds, such as 5200 coded where the plate says "
              "5900.", _c_msa_values, "AER-4446"),
        Check("PROC-MSA-004", "MSA centre fixes the build could not place", False,
              f"at most {MSA_UNRESOLVED_MAX_FRACTION:.1%} of MSA records, every one listed: "
              "a regression bound that carries forward the 1 of 6,058 observed in 2611 "
              "(KHRJ HQT, an NDB the file does not define). It does not accept those "
              "records as correct; they are stored with no position, never a guessed one",
              "A centre placed at the wrong coordinates.", _c_msa_unresolved, "AER-4446"),
        Check("PROC-FAS-001", "Every PP record in the source is in fas_blocks, or named "
              "as a CRC drop", True,
              "the pack holds exactly the source FAACIFP18's PP records whose FAS block CRC "
              "re-computes; any that do not are listed and warn (2611 and 2612: 4,917 of "
              "4,917 re-compute)",
              "A block decoded wrong in a field outside the CRC wrap (orthometric heights, "
              "approach type, channel); a source block that is wrong but internally "
              "consistent.", _c_fas_census, "AER-5623", review=FAS_REVIEW),
        Check("PROC-FAS-002", "Every stored FAS block's CRC re-computes from its record", True,
              "0 blocks: each row's record fields encode to the CRC the row carries",
              "A decoded column (ltp_lat, hal_m, ...) that disagrees with the record it was "
              "decoded from; the check reads the record, not the columns.",
              _c_fas_crc, "AER-5623", review=FAS_REVIEW),
        Check("PROC-FAS-003", "FAS blocks with no approach in the pack", False,
              "0 blocks: every block's (airport, ident) names an approach in procedures",
              "A block attached to the right ident but the wrong runway.",
              _c_fas_unattached, "AER-5623", review=FAS_REVIEW),
        Check("PROC-MORA-001", "Grid MORA has 30 cells per band", True,
              f"cells = 30 x bands, and at least {PROC_MORA_BAND_FLOOR} bands (half the "
              "241 in 2611)",
              "A band dropped whole because its corner did not decode, if fewer than "
              "half go; a band placed at the wrong corner.", _c_mora_count, "AER-4447"),
        Check("PROC-MORA-002", "No Grid MORA cell appears twice", True, "0 duplicate cells",
              "A band placed at a wrong but unclaimed corner.", _c_mora_unique, "AER-4447"),
        Check("PROC-MORA-003", "Grid MORA values are plausible", True,
              f"every published value within {PROC_MORA_MIN_FT:,}-{PROC_MORA_MAX_FT:,} ft, "
              "and every field either three digits or UNK",
              "A plausible but wrong value, and a right value in the wrong cell.",
              _c_mora_bounds, "AER-4447"),
        Check("PROC-MORA-004", "Grid MORA cells the FAA marks UNK", False,
              "reported; warns if more cells are UNK than in the previous edition",
              "Whether any one UNK is expected. UNK cells are stored as NULL and never "
              "filled.", _c_mora_unknown, "AER-4447"),
        Check("PROC-GLD-001", "FAACIFP18 golden fixture", False,
              "the fixture's procedures decode to their published legs",
              "Everything outside the fixture's handful of procedures.",
              _fixed_not_run("The golden fixture runs in the unit tests against the "
                             "parser (tests/test_build_procedures.py), not against a "
                             "built pack. Catalogue v2 (TV7) moves it here.")),
        Check("PROC-DIFF-001", "Independent differential against a commercial database",
              False, "no unexplained differences",
              "Errors that both databases share.",
              _fixed_not_run("Not yet run (AER-1702). Until it is, nothing independent "
                             "of the FAA source has been compared against this pack's "
                             "procedures.")),
    ],
    "airspace": [
        Check("ASP-001", "Every airspace geometry is a closed, simple polygon", True,
              "0 bad polygons: GeoJSON Polygon, every ring at least 4 positions, first equal "
              "to last, positions in range, no edge crossing another",
              "A valid polygon in the wrong place or of the wrong shape (an arc drawn the "
              "wrong way round still closes). Edges are tested as straight lines in "
              "longitude/latitude, the way the ring is stored.", _c_asp_polygons, "AER-4445"),
        Check("ASP-002", "No sector's floor is above its ceiling", True,
              "0 inverted sectors, and every limit readable. Feet MSL and flight levels are "
              "compared as feet; a surface floor or an unlimited ceiling compares with "
              "anything",
              "A floor below its ceiling that is still wrong, and any sector with an AGL "
              "limit against an MSL one (counted, not compared: which is higher depends on "
              "the terrain beneath).", _c_asp_limits, "AER-4445"),
        Check("ASP-003", "CIFP sectors reconcile with the source file", True,
              "one row per UC and per UR sector in the FAACIFP18 the pack was built from",
              "A sector that is present but wrong, and a record the parser never "
              "recognised as section U at all (the count and the rows come from the same "
              "reader).", _c_asp_reconcile, "AER-4445", exempt=(ASP_NOT_CIFP,)),
        Check("ASP-004", "Sectors sit where the source and NASR put them", True,
              "every CIFP row matches a FAACIFP18 sector by id and every sector has a row; "
              f"every vertex FAACIFP18 publishes lies within {ASP_VERTEX_TOL_NM} NM of its "
              "stored ring (a circle: every ring point within that of the published radius); "
              "every Class B/C/D vertex inside the US envelope; every Class B/C/D airspace "
              "holds its airport's reference point from the NASR airports pack (--airports), "
              "except the airspaces report.ASP_ARP_EXCEPTIONS declares by identity, and at "
              f"least {ASP_ARP_MATCH_MIN:.0%} of the CONUS ones find their airport. A declared "
              "exception that no longer applies warns",
              "A boundary drawn wrong between correct vertices: an arc swept the wrong way "
              "round (KBGR, a source error) passes the vertex test, and is caught only when "
              "it leaves a Class B/C/D airport outside. An error the CIFP itself carries, "
              "since it is the reference for the vertex test. A decoder error shared by the "
              "source and the ring that stays inside the envelope, on special-use (UR) "
              "sectors, which have no airport to check against; and on Class B/C/D airspace "
              "whose airport the NASR pack does not match (27 of 702 on 2612: Alaska, Hawaii, "
              "Puerto Rico, USVI and Guam ids no rule maps). The airport test for the declared "
              "exceptions (their vertices are still tested). A shift under the tolerance. "
              "An openAIP pack (declared not-run).",
              _c_asp_position, "AER-7408", exempt=(ASP_NOT_CIFP,)),
    ],
    "terrain": [
        Check("TER-001", "Every member is a known terrain file of a valid size", True,
              "0 malformed members",
              "A tile of the right size holding wrong elevations.", _c_ter_layout),
        Check("TER-002", "Native tiles fall inside the pack's region", True,
              "0 tiles outside the region bbox; a regional pack with no native tiles fails "
              "(only the terrain-mosaic pack, by id, carries none)",
              "A tile missing from inside the region (ocean tiles are absent by design, "
              "so the check cannot tell a gap from sea).", _c_ter_bbox,
          exempt=(("mosaic-pack", "the terrain-mosaic pack (by pack_meta.id) carries no "
                                  "native tiles to place"),)),
        Check("TER-006", "No native tile of the previous edition is missing", True,
              "every native tile in the previous edition is still present. Applies across "
              "Copernicus editions too: a new edition that drops a tile fails",
              "A tile that is present but holds wrong or older elevations, and a tile that "
              "was already missing from the previous edition.",
              _c_ter_tileset, "AER-4102", exempt=(FIRST_EDITION,)),
        Check("TER-003", "Every masked .hgt carries its .wmask water mask", True,
              "0 missing masks",
              "A mask that is present but wrong.", _c_ter_wmask, "AER-2287"),
        Check("TER-004", "Elevation range and void fraction on a sample of tiles", False,
              f"{TER_ELEV_MIN_M} m to {TER_ELEV_MAX_M:,} m, void at most "
              f"{TER_VOID_MAX_FRACTION:.0%}",
              "Anything in a tile that was not sampled, and wrong elevations that stay "
              "inside the plausible range.", _c_ter_elev),
        Check("TER-005", "Spot heights against published airport field elevations", False,
              f"Provisional threshold: median |difference| at most {XS_APT_MEDIAN_MAX_FT} ft, "
              f"and no airport beyond {XS_APT_OUTLIER_FT} ft that was not beyond it in the "
              "previous edition. Needs an airports pack (--airports)",
              "Errors away from airports, and errors smaller than the outlier bound. Copernicus "
              "is a surface model (trees, buildings, rooftop helipads), and a bad FAA "
              "elevation looks the same as a bad tile: the check says where they disagree, "
              "not which one is wrong. Against a previous record without TER-005 metrics "
              f"it judges the median only; only the worst {XS_LIST_MAX} outliers are carried.",
              _c_ter_spot, "TV7",
              provisional=PROVISIONAL, review=V2_REVIEW),
        Check("TER-007", "Every Copernicus tile inside the region is present", False,
              "every GLO-30 tile that exists inside the region (packtools/data/glo30_tiles.txt, "
              "from the Copernicus tile list) is a native tile of the pack",
              "A tile that is present but holds wrong or older elevations, and a tile "
              "Copernicus itself does not publish.", _c_ter_expected, "TV7"),
        Check("TER-008", "Void share of every native tile", False,
              f"no native tile more than {TER_TILE_VOID_MAX:.0%} void (GLO-30 has no voids; "
              "ocean is 0 m)",
              f"Voids at or under {TER_TILE_VOID_MAX:.0%} of a tile (up to about 130,000 "
              "posts of a 3601 x 3601 tile), wrong elevations that are not void markers, and "
              "voids in the mip levels and mosaic (only native tiles are read).",
              _c_ter_tile_void, "TV7"),
    ],
    "plates": [
        Check("PLT-001", "Every chart's PDF is stored whole, and every stored PDF is a chart's",
              True, "every plates row's pdf_name is in plate_files; every plate_files row is "
              "named by a plates row, starts with %PDF- and has the byte length and sha256 "
              "its row records; at least one chart record",
              "A PDF that is whole but the wrong chart, or an old amendment: the bytes are "
              "checked against the build's own record of them, not against the FAA's file. "
              "ACC-001 opens and draws a few known approaches; this check does not render "
              "any page.", _c_plt_files, "PLATEPUB1"),
        Check("PLT-002", "Chart records against the previous edition", True,
              f"Provisional threshold: the plates row count moves at most "
              f"{PLT_DELTA_MAX:.0%} either way",
              "A cycle that replaces charts with wrong ones one for one, and a loss under "
              f"{PLT_DELTA_MAX:.0%} (about 650 charts in us-east). The FAA amends about 100 "
              "charts a cycle nationally, so the count alone cannot see which ones.",
              _c_plt_delta, "PLATEPUB1", exempt=(FIRST_EDITION,),
              provisional=PLT_PROVISIONAL),
    ],
    "charts": [
        Check("CHT-002", "Every tile the chart index counts is in the pack", True,
              "per tier and level, the PNG members equal charts_index.json's tile counts, "
              "and there is at least one native Sectional tile",
              "A tile that is present but wrong, and a tile the build never made: the "
              "index is written from the same tile list as the members, so this catches "
              "a truncated or altered pack, not a gap in coverage (the build's tile-count "
              "floor does that, docs/charts.md).", _c_cht_index, "SECT6"),
        Check("CHT-001", "Registration: each chart's airports where NASR puts them", True,
              "per judged chart (at least 8 measurable airports): median residual at most "
              "400 m on a Sectional and 250 m on a TAC, median offset at most 300 m and "
              "200 m, at least 25% of candidates found; and at least one chart judged. "
              "Needs an airports pack (--airports)",
              "A whole-chart shift smaller than the offset limit less the chart's own FAA "
              "offset (about 300 m on a Sectional, 200 m on a TAC), so a datum slip or a "
              "half-pixel error; any chart with fewer than 8 measurable airports in this "
              "pack, which is measured and reported but not judged; and anything away "
              "from airport symbols, such as a mis-coloured tile or a wrong label.",
              _c_cht_registration, "SECT5", provisional=CHT_PROVISIONAL),
    ],
}

_OSM_CHECKS = [
    Check("OSM-001", "Feature counts per region against the previous edition", True,
          f"Provisional threshold: no region with {OSM_REGION_MIN}+ features goes to zero "
          f"(fail); no region drops more than {OSM_REGION_DROP_WARN:.0%} (warn)",
          "A loss smaller than a region (one state inside a multi-state region), and "
          "features that are present but wrong.", _c_osm_regions, "makerplane-data#17",
          exempt=(FIRST_EDITION,), provisional=PROVISIONAL),
    Check("OSM-002", "Feature counts per state or province against the previous edition",
          True, f"Provisional threshold: no state or province with {OSM_STATE_MIN}+ features "
          f"goes to zero (fail); none drops more than {OSM_STATE_DROP_WARN:.0%} (warn)",
          "Losses inside a state, a feature that moved across a border (binned by the centre "
          "of its bounding box against simplified Natural Earth boundaries), and features "
          "that are present but wrong.", _c_osm_states, "TV7",
          exempt=(FIRST_EDITION, NO_PREVIOUS_METRIC), provisional=PROVISIONAL),
    Check("OSM-006", "Line length, or summed stored polygon area, per state or province "
          "against the previous edition", True,
          f"Provisional threshold: no state or province with at least "
          f"{OSM_MEASURE_MIN['length_km']:,.0f} km of line or "
          f"{OSM_MEASURE_MIN['area_km2']:,.0f} km2 of summed polygon area goes to zero (fail); "
          f"none drops more than {OSM_STATE_DROP_WARN:.0%} (warn)",
          "Geometry that moved without changing length or area, simplification changes that "
          "keep the totals, and losses inside a state. For polygons the figure is the sum of "
          "the stored polygon areas, not the area of water: water packs store overlapping "
          "polygons, which are counted each time, so a lost polygon that another one overlaps "
          "shows as a smaller drop or none.", _c_osm_measure, "TV7",
          exempt=(FIRST_EDITION, NO_PREVIOUS_METRIC), provisional=PROVISIONAL),
    Check("OSM-004", "Every feature's bounding box is well formed", True, "0 bad boxes",
          "A well-formed box around wrong geometry.", _c_osm_bbox),
    Check("OSM-005", "Coverage map image", False, "an image a person can look at",
          "Anything; it is for a person to read, not a test.",
          _fixed_not_run("Rendered by the report site (TV5).")),
]

_XS_AIRPORTS = Check(
    "XS-001", "Airport field elevation against Copernicus terrain at the ARP", False,
    f"Provisional threshold: median |difference| at most {XS_APT_MEDIAN_MAX_FT} ft, and no "
    f"airport beyond {XS_APT_OUTLIER_FT} ft that was not beyond it in the previous edition. "
    "Needs Copernicus terrain (--terrain)",
    "Errors smaller than the outlier bound, and which side is wrong: Copernicus is a surface "
    "model (trees, buildings, rooftop helipads) on 30 m posts, so a disagreement is a place "
    "for a person to look, not a verdict on the FAA value. The first edition judged "
    "against a previous record without XS-001 metrics judges the median only; and only "
    f"the worst {XS_LIST_MAX} outliers are carried, so past that an old outlier can come "
    "back as new.", _c_xs_airports, "TV7",
    exempt=(NO_TERRAIN,), provisional=PROVISIONAL, review=V2_REVIEW)

_XS_OBSTACLES = Check(
    "XS-002", "Obstacle base (AMSL minus AGL) against Copernicus terrain", False,
    f"Provisional threshold: median |difference| at most {XS_OBS_MEDIAN_MAX_FT} ft, and no "
    f"obstacle beyond {XS_OBS_OUTLIER_FT} ft that was not beyond it in the previous edition. "
    "Needs Copernicus terrain (--terrain)",
    "Errors smaller than the outlier bound, an AMSL and AGL that are wrong by the same "
    "amount, and which side is wrong (a surface model can include the structure itself). "
    "The first edition judged against a previous record without XS-002 metrics judges the "
    f"median only; and only the worst {XS_LIST_MAX} outliers are carried, so past that an "
    "old outlier can come back as new.",
    _c_xs_obstacles, "TV7", exempt=(NO_TERRAIN,), provisional=PROVISIONAL, review=V2_REVIEW)

_GOLDEN = Check(
    "GLD-001", "Golden facts: published values from packtools/data/golden_facts.yaml", False,
    "every fact for this kind found once and within its tolerance",
    "Anything no fact covers (the file is a sample, open to pull requests), and an error "
    "the published source shares: the facts come from FAA publications, as the packs do.",
    _c_golden, "TV7")

#: Catalogue v2 cross-source and golden-fact checks by kind (TV7).
_V2_BY_KIND = {
    "navdata": [_XS_AIRPORTS, _GOLDEN],
    "airports": [_XS_AIRPORTS],
    "navaids": [_GOLDEN],
    "obstacles": [_XS_OBSTACLES, _GOLDEN],
}

_RTREE_CHECK = Check(
    "IDX-001", "Every spatial index (R-tree) indexes every row of its table", True,
    "each declared R-tree present, its row count equal to its base table's, and "
    "rtreecheck() ok; no undeclared R-tree",
    "An index that holds the right number of rows with wrong boxes or ids. rtreecheck "
    "tests the tree's internal consistency, not that each box encloses its feature.",
    _c_rtree, "AER-4102")

_HWY_SCHEMA = Check(
    "OSM-003", "highway_lines columns agree with the declared schema_version", True,
    "declared schema_version equals the one the column set implies",
    "A column whose meaning changed without its name changing.", _c_hwy_schema, "AER-1715")


# --- DO-200B data quality attributes (CERT10b) ------------------------------
# The seven DO-200B data quality requirement attributes
# (docs/do200b_applicability.md section 1) and, for every check, the ones it
# protects. A pointer, not a claim of compliance: it says which attribute a
# check's failure would be evidence against, so docs/data_quality_requirements.md
# can show, per kind, which attributes no check covers. Not written into the
# record, so pack-report/1 is unchanged.

DQ_ATTRIBUTES = ("accuracy", "resolution", "assurance", "traceability", "timeliness",
                 "completeness", "format")

PROTECTS = {
    "PACK-001": ("format",),
    "PACK-002": ("traceability",),
    "PACK-003": ("traceability",),
    "PACK-004": ("traceability",),
    "ACC-001": ("format",),
    "SQL-001": ("assurance", "format"),
    "ROW-001": ("completeness",),
    "ROW-002": ("completeness",),
    "ROW-003": ("completeness", "format"),
    "SG-001": ("format",),
    "SG-002": ("format", "completeness"),
    "SG-003": ("format",),
    "SG-004": ("completeness",),
    "GEO-001": ("accuracy",),
    "UNQ-001": ("assurance",),
    "GEO-002": ("accuracy",),
    "OBS-001": ("completeness",),
    "UNQ-002": ("assurance",),
    "PROC-TBL-001": ("completeness", "format"),
    "PROC-FIX-001": ("completeness",),
    "PROC-AWY-001": ("assurance",),
    "PROC-AWY-002": ("assurance",),
    "PROC-MSA-001": ("completeness",),
    "PROC-MSA-002": ("accuracy",),
    "PROC-MSA-003": ("accuracy",),
    "PROC-MSA-004": ("completeness",),
    "PROC-FAS-001": ("completeness",),
    "PROC-FAS-002": ("assurance",),
    "PROC-FAS-003": ("completeness",),
    "PROC-MORA-001": ("completeness",),
    "PROC-MORA-002": ("assurance",),
    "PROC-MORA-003": ("accuracy",),
    "PROC-MORA-004": ("completeness",),
    "PROC-GLD-001": ("accuracy",),
    "PROC-DIFF-001": ("accuracy",),
    "ASP-001": ("format",),
    "ASP-002": ("accuracy",),
    "ASP-003": ("completeness",),
    "ASP-004": ("accuracy",),
    "TER-001": ("format",),
    "TER-002": ("accuracy",),
    "TER-006": ("completeness",),
    "TER-003": ("completeness",),
    "TER-004": ("accuracy",),
    "TER-005": ("accuracy",),
    "TER-007": ("completeness",),
    "TER-008": ("completeness",),
    "GNSS-001": ("format", "completeness", "timeliness"),
    "GNSS-002": ("timeliness",),
    "CHT-001": ("accuracy",),
    "PLT-001": ("completeness", "assurance", "format"),
    "PLT-002": ("completeness",),
    "CHT-002": ("completeness", "format"),
    "OSM-001": ("completeness",),
    "OSM-002": ("completeness",),
    "OSM-006": ("completeness",),
    "OSM-004": ("format",),
    "OSM-005": ("completeness",),
    "OSM-003": ("format",),
    "RIV-001": ("completeness",),
    "RIV-002": ("format", "completeness"),
    "RIV-003": ("completeness",),
    "XS-001": ("accuracy",),
    "XS-002": ("accuracy",),
    "GLD-001": ("accuracy",),
    "IDX-001": ("assurance",),
}


def dq_matrix() -> dict[str, dict[str, list[str]]]:
    """Per kind, per attribute, the ids of the checks that protect it, in
    report order. An empty list is an attribute no check in that kind's
    catalogue covers."""
    return {kind: {a: [c.id for c in checks if a in c.protects] for a in DQ_ATTRIBUTES}
            for kind, checks in all_checks().items()}


def catalogue(kind: str) -> list[Check]:
    """The checks for one pack kind, in report order. Its container comes
    from the kind's record, never from a caller's guess (KIND1: plates was
    once listed as a zip here, and lost its blocking SQLite checks)."""
    sqlite = packmeta.kind_record(kind).container == "sqlite"
    checks = list(_COMMON)
    if sqlite:
        checks += _SQLITE
    if kind in _GUARD_BUILDER:
        checks += _FEDERAL
    if kind in _COORDS:
        checks += _COORD_CHECKS
    if kind in _FEDERAL_SQLITE:
        checks += _FEDERAL_GEO
    checks += _KIND_CHECKS.get(kind, [])
    checks += _V2_BY_KIND.get(kind, [])
    if kind in _RTREES and sqlite:
        checks.append(_RTREE_CHECK)
    if kind in _OSM:
        checks += _OSM_CHECKS
        if kind in ("highways", "rivers"):
            checks.append(_HWY_SCHEMA)
    return checks


def all_checks() -> dict[str, list[Check]]:
    """Every kind's catalogue, for ``--list-checks``, QA review and the gate."""
    return {k: catalogue(k) for k in KINDS}


# --- device acceptance probe ------------------------------------------------

def resolve_pyefis_src(explicit: str | Path | None = None) -> Path | None:
    """The pyEfis ``src`` dir to probe with: ``explicit``, else
    ``PYEFIS_SRC_DIR``, else ``PYEFIS_TOOLS_DIR``'s sibling ``src``."""
    cands = [explicit, os.environ.get("PYEFIS_SRC_DIR")]
    tools = os.environ.get("PYEFIS_TOOLS_DIR")
    if tools:
        cands.append(Path(tools).parent / "src")
    for c in cands:
        if c and (Path(c) / "pyefis").is_dir():
            return Path(c)
    return None


def resolve_fixgw_src(explicit: str | Path | None = None) -> Path | None:
    """The fix-gateway ``src`` dir to probe a :data:`FIXGW_READER_KINDS` pack
    with: ``explicit``, else ``FIXGW_SRC_DIR``. It must hold the RAIM pack
    reader, so an older fix-gateway reads as no checkout at all."""
    for c in (explicit, os.environ.get("FIXGW_SRC_DIR")):
        if c and (Path(c) / "fixgw" / "raim" / "pack.py").is_file():
            return Path(c)
    return None


def resolve_reader_src(kind: str, pyefis_src: str | Path | None = None) -> Path | None:
    """The checkout ACC-001 needs for ``kind``: fix-gateway's for
    :data:`FIXGW_READER_KINDS`, else pyEfis's (``pyefis_src`` or the env)."""
    if kind in FIXGW_READER_KINDS:
        return resolve_fixgw_src()
    return resolve_pyefis_src(pyefis_src)


#: Secrets the publishing job holds that a device probe never sees.
PROBE_WITHHELD_ENV = frozenset({"MINISIGN_SECRET_KEY", "R2_ACCESS_KEY_ID",
                                "R2_SECRET_ACCESS_KEY", "R2_ENDPOINT", "GH_TOKEN",
                                "GITHUB_TOKEN", "CLOUDFLARE_API_TOKEN"})


def run_device_probe(kind: str, path: Path, pyefis_src: Path, *, timeout: int = 900) -> dict:
    """Run ``packtools.device_probe`` in its own process with the reader's
    checkout (pyEfis, or fix-gateway for gnss) on ``PYTHONPATH``. Neither is
    ever imported into this process."""
    here = Path(__file__).resolve().parent.parent
    # The reader is another repo's code (a dev branch, in the cyclical job):
    # it gets no signing key and no store credentials.
    env = {k: v for k, v in os.environ.items() if k not in PROBE_WITHHELD_ENV}
    env["PYTHONPATH"] = os.pathsep.join(
        p for p in (str(pyefis_src), str(here), env.get("PYTHONPATH", "")) if p)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        proc = subprocess.run([sys.executable, "-m", "packtools.device_probe", kind, str(path)],
                              capture_output=True, text=True, env=env, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"opened": False, "error": f"probe timed out after {timeout} s"}
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    try:
        return json.loads(lines[-1])
    except (IndexError, ValueError):
        err = (proc.stderr.strip().splitlines() or ["no output"])[-1]
        return {"opened": False, "unavailable": True,
                "error": f"probe exited {proc.returncode}: {err}"}


def _git_head(path: Path) -> str | None:
    try:
        out = subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"],
                             capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    sha = out.stdout.strip()
    return sha if out.returncode == 0 and len(sha) == 40 else None


# --- building a record ------------------------------------------------------

RUNNERS = ("github-hosted", "self-hosted", "local")


def _built_block(*, commit: str | None, builder_refs: dict, at: str | None,
                 runner: str | None = None) -> dict:
    gh = os.environ.get("GITHUB_ACTIONS") == "true"
    run_url = None
    if gh and os.environ.get("GITHUB_RUN_ID"):
        run_url = (f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/"
                   f"{os.environ.get('GITHUB_REPOSITORY', REPO)}/actions/runs/"
                   f"{os.environ['GITHUB_RUN_ID']}")
    # A staged publish (AER-4676) gates and signs in CI bytes built elsewhere:
    # the caller names where they were built, and run_url stays the CI run.
    if runner is None:
        runner = "local"
        if gh:
            runner = ("self-hosted" if os.environ.get("RUNNER_ENVIRONMENT") == "self-hosted"
                      else "github-hosted")
    elif runner not in RUNNERS:
        raise ReportError(f"runner must be one of {RUNNERS}, not {runner!r}")
    return {
        "at": at or _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "repo": REPO,
        "commit": commit or _git_head(Path(__file__).resolve().parent.parent),
        "builder_refs": builder_refs,
        "run_url": run_url,
        "runner": runner,
    }


def build_report(pack_path: str | Path, *, record: str = "build", origin: str | None = None,
                 previous: dict | None = None, inputs: str | Path | None = None,
                 pyefis_src: str | Path | None = None, probe: bool = True,
                 sources: list | None = None, notes: dict | None = None,
                 commit: str | None = None, builder_refs: dict | None = None,
                 built_at: str | None = None, runner: str | None = None,
                 first_edition: bool = False,
                 terrain: list | None = None, airports: str | Path | None = None,
                 golden_facts: str | Path | None = None) -> dict:
    """Run the kind's catalogue on one pack and return the record.

    ``previous`` is the previous edition's record (see :func:`previous_from`);
    ``notes`` maps a check id to its build note (a ``warn`` without one
    blocks the publish, :func:`publish_blockers`). ``first_edition`` is the
    caller's declaration that the id has no earlier edition; it is the only
    thing that lets a blocking delta check be ``not-run`` in a build record.

    ``terrain`` lists Copernicus terrain sources for XS-001/XS-002
    (:func:`terrain_ref.open_source`); ``airports`` is an airports pack for
    TER-005; ``golden_facts`` overrides the facts file for GLD-001."""
    if record not in RECORDS:
        raise ReportError(f"record must be one of {RECORDS}")
    if first_edition and previous is not None:
        raise ReportError("first_edition and previous are contradictory")
    path = Path(pack_path)
    try:
        meta = packmeta.read(path)
    except Exception as e:
        raise ReportError(f"cannot read pack_meta from {path.name}: {e}") from e
    box = packmeta.kind_record(meta.kind).container
    if packmeta.container(path) != box:
        raise ReportError(f"{path.name} is a {packmeta.container(path)} file, but a "
                          f"{meta.kind} pack is a {box} pack")
    src = resolve_reader_src(meta.kind, pyefis_src) if probe else None
    reader = reader_repo(meta.kind)
    refs = dict(builder_refs or {})
    # The pyEfis commit the pack itself says built it (CERT5a) outranks the
    # probe checkout's HEAD, which is only the reader the checks ran.
    if meta.pyefis_commit:
        if refs.get("pyEfis", meta.pyefis_commit) != meta.pyefis_commit:
            raise ReportError(f"builder_refs pyEfis {refs['pyEfis']} contradicts the pack's "
                              f"pack_meta pyefis_commit {meta.pyefis_commit}")
        refs["pyEfis"] = meta.pyefis_commit
    if src is not None and reader not in refs:
        sha = _git_head(src)
        if sha:
            refs[reader] = sha
    ctx = Ctx(path=path, meta=meta, kind=meta.kind, is_zip=box == "zip",
              origin=origin if origin is not None else ORIGIN_BY_KIND.get(meta.kind, ""),
              previous=previous, inputs=Path(inputs) if inputs else None,
              pyefis_src=src, probe=probe, sources=list(sources or []),
              first_edition=first_edition, origin_given=origin is not None,
              terrain=[str(t) for t in (terrain or [])],
              airports=Path(airports) if airports else None,
              facts_path=Path(golden_facts) if golden_facts else None)
    notes = notes or {}
    checks = []
    try:
        for c in catalogue(meta.kind):
            raised, reason = False, ""
            try:
                status, measured, note, *rest = c.run(ctx)
                reason = rest[0] if rest else ""
            except Exception as e:     # a check that crashes is a failed check, never a silent one
                status, measured, note = "fail", f"check raised {type(e).__name__}: {e}", ""
                raised = True
            entry = {"id": c.id, "title": c.title, "status": status, "blocking": c.blocking,
                     "measured": measured, "expected": c.expected,
                     "cannot_catch": c.cannot_catch}
            if raised:
                entry["raised"] = True
            if status == "not-run" and reason:
                entry["not_run_reason"] = reason
                if reason in dict(c.exempt):
                    entry["exempt"] = dict(c.exempt)[reason]
            if c.since:
                entry["since"] = c.since
            if c.provisional:
                entry["provisional"] = c.provisional
            if c.review:
                entry["pending_review"] = c.review
            note = notes.get(c.id) or note
            if note:
                entry["note"] = note
            checks.append(entry)
        tables = ctx.tables if box == "sqlite" else {}
    finally:
        ctx.close()
    prev_tables = (previous or {}).get("tables") or {}
    summary = {"pass": 0, "warn": 0, "fail": 0, "not_run": 0}
    for c in checks:
        summary[c["status"].replace("-", "_")] += 1
    return {
        "schema": SCHEMA,
        "record": record,
        "pack": {"id": meta.id, "kind": meta.kind, "cycle": meta.cycle,
                 "sha256": sha256_file(path), "bytes": path.stat().st_size,
                 "schema_version": str(meta.schema_version)},
        "origin": ctx.origin,
        "built": _built_block(commit=commit, builder_refs=refs, at=built_at, runner=runner),
        "sources": ctx.sources,
        "previous": ({"cycle": previous["pack"]["cycle"], "sha256": previous["pack"]["sha256"]}
                     if previous else None),
        "checks": checks,
        "tables": {t: {"rows": n, "prev": (prev_tables.get(t) or {}).get("rows")}
                   for t, n in tables.items()},
        "metrics": ctx.metrics,
        "summary": summary,
        "gated": meta.kind not in UNGATED,
        **({"ungated": UNGATED[meta.kind]} if meta.kind in UNGATED else {}),
        "notice": NOTICE,
    }


def previous_from(path: str | Path, **kw) -> dict:
    """The previous edition's record: a ``report.json`` is read as is; a pack
    file is reported on now (without the device probe, which deltas do not
    need). A json pack (gnss) is JSON too: it is told from a record by its
    ``pack_meta`` key."""
    path = Path(path)
    if packmeta.container(path) == "json":
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not (isinstance(doc, dict) and "pack_meta" in doc):
            return doc
    return build_report(path, probe=False, **kw)


def to_bytes(report: dict) -> bytes:
    """Canonical bytes, as the manifest serializes (docs/pack_report.md).
    Hash these bytes; upload these bytes."""
    return (json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


# --- validating a record ----------------------------------------------------

# --- the auspex section (docs/pack_report.md; approved 2026-11-01, AER-4581) ---

AUSPEX_ENGINE = "Auspex -- proprietary AI test engine; method not published"
AUSPEX_WHAT_A_PASS_MEANS = ("The pack does not contradict itself. It never means the "
                            "pack is right about the world.")
AUSPEX_WHEN = ("pre-publish", "after-publish")
AUSPEX_VERDICTS = ("pass", "fail", "inconclusive")
_AUSPEX_FIELDS = ("engine", "engine_build", "check", "run_at", "when", "verdict",
                  "coverage", "findings", "what_a_pass_means")
_AUSPEX_COVERAGE = ("checked", "covered", "skipped", "unreadable")
_AUSPEX_FINDING = ("locator", "statement", "expected", "actual")
_AUSPEX_FINDING_OPT = ("issue",)
_AUSPEX_LOCATOR = ("table", "row_id")
_AUSPEX_LOCATOR_OPT = ("hole", "lat", "lon")
_ENGINE_BUILD = re.compile(r"[A-Za-z0-9._-]{1,64}")
_UTC = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z")


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _closed(obj, where: str, required: tuple, optional: tuple = ()) -> list[str]:
    """The wall: an object with exactly these keys, no others."""
    if not isinstance(obj, dict):
        return [f"{where} is not an object"]
    errs = [f"{where}.{k} is not a field the schema defines" for k in sorted(obj)
            if k not in required and k not in optional]
    errs += [f"{where}.{k} is missing" for k in required if k not in obj]
    return errs


def validate_auspex(a, *, in_record: bool = True) -> list[str]:
    """Problems with an ``auspex`` section, empty if none.

    The schema is closed at every level: a field it does not define is
    malformed and must not be published. ``in_record`` is the section as it
    sits in a signed record, where ``when`` can only be ``pre-publish``; an
    ``after-publish`` run is a dated addendum, never an edit to the record."""
    errs = _closed(a, "auspex", _AUSPEX_FIELDS)
    if not isinstance(a, dict):
        return errs
    if "engine" in a and a["engine"] != AUSPEX_ENGINE:
        errs.append("auspex.engine is not the published engine line")
    if "engine_build" in a and not (isinstance(a["engine_build"], str)
                                    and _ENGINE_BUILD.fullmatch(a["engine_build"])):
        errs.append("auspex.engine_build is not [A-Za-z0-9._-]{1,64}")
    if "check" in a and not (isinstance(a["check"], str) and a["check"].strip()):
        errs.append("auspex.check is not a non-empty string")
    if "run_at" in a:
        ok = isinstance(a["run_at"], str) and bool(_UTC.fullmatch(a["run_at"]))
        if ok:
            try:
                _dt.datetime.fromisoformat(a["run_at"].replace("Z", "+00:00"))
            except ValueError:
                ok = False
        if not ok:
            errs.append("auspex.run_at is not an ISO-8601 UTC time (...Z)")
    if "when" in a:
        if a["when"] not in AUSPEX_WHEN:
            errs.append("auspex.when is not pre-publish / after-publish")
        elif in_record and a["when"] != "pre-publish":
            errs.append("auspex.when is after-publish: that run is a dated addendum, "
                        "never part of the signed record")
    if "verdict" in a and a["verdict"] not in AUSPEX_VERDICTS:
        errs.append("auspex.verdict is not pass / fail / inconclusive")
    if "what_a_pass_means" in a and a["what_a_pass_means"] != AUSPEX_WHAT_A_PASS_MEANS:
        errs.append("auspex.what_a_pass_means is not the capability statement")
    if "coverage" in a:
        cov = a["coverage"]
        errs += _closed(cov, "auspex.coverage", _AUSPEX_COVERAGE)
        if isinstance(cov, dict):
            errs += [f"auspex.coverage.{k} is not a non-negative integer"
                     for k in _AUSPEX_COVERAGE
                     if k in cov and not (_is_int(cov[k]) and cov[k] >= 0)]
    findings = a.get("findings")
    if "findings" in a and not isinstance(findings, list):
        errs.append("auspex.findings is not an array")
        findings = None
    for i, f in enumerate(findings or []):
        w = f"auspex.findings[{i}]"
        errs += _closed(f, w, _AUSPEX_FINDING, _AUSPEX_FINDING_OPT)
        if not isinstance(f, dict):
            continue
        errs += [f"{w}.{k} is not a string" for k in _AUSPEX_FINDING[1:] + _AUSPEX_FINDING_OPT
                 if k in f and not isinstance(f[k], str)]
        if "locator" not in f:
            continue
        loc, lw = f["locator"], f"{w}.locator"
        errs += _closed(loc, lw, _AUSPEX_LOCATOR, _AUSPEX_LOCATOR_OPT)
        if not isinstance(loc, dict):
            continue
        if "table" in loc and not (isinstance(loc["table"], str) and loc["table"]):
            errs.append(f"{lw}.table is not a non-empty string")
        errs += [f"{lw}.{k} is not an integer" for k in ("row_id", "hole")
                 if k in loc and not _is_int(loc[k])]
        if ("lat" in loc) != ("lon" in loc):
            errs.append(f"{lw} has only one of lat / lon; they come as a pair")
        if "lat" in loc and not (_is_num(loc["lat"]) and -90 <= loc["lat"] <= 90):
            errs.append(f"{lw}.lat is not a latitude")
        if "lon" in loc and not (_is_num(loc["lon"]) and -180 <= loc["lon"] <= 180):
            errs.append(f"{lw}.lon is not a longitude")
    if isinstance(findings, list):
        if a.get("verdict") == "pass" and findings:
            errs.append("auspex.verdict is pass but findings is not empty")
        if a.get("verdict") == "fail" and not findings:
            errs.append("auspex.verdict is fail with no findings")
    return errs


def validate_report(obj: dict) -> list[str]:
    """Structural problems with a ``pack-report/1`` record, empty if none."""
    errs = []
    if "auspex" in obj:
        errs += validate_auspex(obj["auspex"])
    if obj.get("schema") != SCHEMA:
        errs.append(f"schema is not {SCHEMA}")
    if obj.get("record") not in RECORDS:
        errs.append("record is not build / retro / rejected")
    if obj.get("origin") not in ORIGINS:
        errs.append("origin is not federal / agency / community / user-supplied")
    if obj.get("notice") != NOTICE:
        errs.append("notice is not the standing text")
    checks = obj.get("checks")
    if not isinstance(checks, list) or not checks:
        errs.append("checks is empty")
        checks = []
    tally = {"pass": 0, "warn": 0, "fail": 0, "not_run": 0}
    seen = set()
    for c in checks:
        cid = c.get("id", "?")
        if cid in seen:
            errs.append(f"{cid}: listed twice")
        seen.add(cid)
        st = c.get("status")
        if st not in STATUSES:
            errs.append(f"{cid}: status {st!r}")
            continue
        tally[st.replace("-", "_")] += 1
        if not (isinstance(c.get("cannot_catch"), str) and c["cannot_catch"].strip()):
            errs.append(f"{cid}: no cannot_catch")
        if (c.get("measured") is None) != (st == "not-run"):
            errs.append(f"{cid}: measured must be null exactly when not-run")
        if st == "not-run" and not c.get("note"):
            errs.append(f"{cid}: not-run without a note saying why")
    if obj.get("summary") != tally:
        errs.append("summary does not equal the tally of checks")
    return errs


def publish_blockers(report: dict) -> list[str]:
    """Why this record would stop a publish. Empty if none.

    The rules (AER-4102 C1, C2 and R1): only a ``build`` record can clear the
    gate; a check that raised blocks whatever its flag; a blocking check that
    failed, or did not run for a reason its catalogue entry does not declare,
    blocks; a warn with no build note blocks (plan section 4.3); an ungated
    kind blocks.

    Which checks exist, and which of them block, come from this code's
    catalogue for the pack's kind, never from the record being judged: a
    record cannot clear itself by flipping ``blocking``, dropping a check or
    changing its ``record`` type (R1). A catalogue check missing from the
    record blocks."""
    out = []
    rtype = report.get("record")
    if rtype != "build":
        out.append(f"record is {rtype}, not build: only a build record can clear the gate")
    kind = (report.get("pack") or {}).get("kind")
    cat = all_checks().get(kind)
    if cat is None:
        return out + [f"kind {kind!r} is not a known pack kind"]
    if kind in UNGATED:
        out.append(f"ungated: kind {kind} has no accepted check catalogue ({UNGATED[kind]})")
    by_id = {c.get("id"): c for c in report.get("checks") or []}
    for spec in cat:
        c = by_id.get(spec.id)
        if spec.review:
            # Not yet reviewed by QA (plan section 4.4): shown on the record,
            # never a reason to refuse a publish, even when absent or raised.
            continue
        if c is None:
            out.append(f"{spec.id} is in the {kind} catalogue but missing from the record")
        elif c.get("raised"):
            out.append(f"{c['id']} raised, so it measured nothing: {c['measured']}")
        elif c["status"] == "not-run" and spec.blocking:
            if c.get("not_run_reason") not in dict(spec.exempt):
                out.append(f"{c['id']} is blocking and did not run: {c.get('note', '')}")
        elif c["status"] == "fail" and spec.blocking:
            out.append(f"{c['id']} failed: {c['measured']}")
        elif c["status"] == "warn" and not c.get("note"):
            out.append(f"{c['id']} warns with no build note: {c['measured']}")
    return out


# --- --check: reproduce a published record ----------------------------------

@dataclass
class Comparison:
    id: str
    outcome: str      # reproduced | MISMATCH | not reproducible here | not run in record
    published: str
    here: str


def _fmt(c: dict | None) -> str:
    if c is None:
        return "(absent)"
    return f"{c['status']}: {c['measured']}" if c["status"] != "not-run" else "not-run"


def compare(published: dict, here: dict) -> tuple[list[Comparison], list[str]]:
    """Diff a re-run against a published record. Returns per-check rows and
    record-level mismatches (pack identity, table counts)."""
    problems = []
    for k in ("sha256", "bytes", "id", "cycle"):
        if published["pack"].get(k) != here["pack"].get(k):
            problems.append(f"pack.{k}: published {published['pack'].get(k)!r}, "
                            f"here {here['pack'].get(k)!r}")
    for t, v in (published.get("tables") or {}).items():
        got = (here.get("tables") or {}).get(t, {}).get("rows")
        if got != v.get("rows"):
            problems.append(f"tables.{t}: published {v.get('rows')}, here {got}")
    mine = {c["id"]: c for c in here["checks"]}
    rows = []
    for c in published["checks"]:
        h = mine.get(c["id"])
        if c["status"] == "not-run":
            outcome = "not run in record"
        elif h is None:
            outcome = "MISMATCH"
        elif h["status"] == "not-run":
            outcome = "not reproducible here"
        elif (h["status"], h["measured"]) == (c["status"], c["measured"]):
            outcome = "reproduced"
        else:
            outcome = "MISMATCH"
        here_s = _fmt(h)
        if outcome == "not reproducible here":
            here_s = f"not-run: {h.get('note', '')}"
        rows.append(Comparison(c["id"], outcome, _fmt(c), here_s))
    return rows, problems


def recheck(pack_path: str | Path, published: dict,
            **kw) -> tuple[list[Comparison], list[str]]:
    """Re-run the catalogue on ``pack_path`` and :func:`compare` it with the
    ``published`` record. ``kw`` goes to :func:`build_report` (previous,
    inputs, pyefis_src, probe, ...)."""
    # Re-run with --origin only if the record says it was passed, so
    # PACK-003's "how the label was set" reproduces either way.
    given = any(c["id"] == "PACK-003" and ORIGIN_PASSED in str(c.get("measured"))
                for c in published.get("checks") or [])
    here = build_report(pack_path, origin=published.get("origin") if given else None, **kw)
    return compare(published, here)


def auspex_lines(published: dict) -> list[str]:
    """The black-box section, printed for the reader, never re-run."""
    a = published.get("auspex")
    if not a:
        return []
    out = [f"Auspex {a.get('check', '')} ({a.get('when', '')}): verdict "
           f"{a.get('verdict', '')} -- not reproducible here (Auspex)"]
    for f in a.get("findings") or []:
        loc = ", ".join(f"{k}={v}" for k, v in (f.get("locator") or {}).items())
        out.append(f"  finding at {loc}: {f.get('statement', '')}")
    return out
