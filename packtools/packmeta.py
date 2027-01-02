# SPDX-License-Identifier: Apache-2.0
"""pack_meta — the self-describing header carried *inside* every pack.

A pack must identify itself even when it is separated from the manifest
(e.g. a lone file copied onto a USB stick). Two physical pack containers,
one logical metadata schema:

  * **sqlite packs** (navdata, water): a ``pack_meta(key, value)`` table.
    pyEfis's DB loaders already tolerate-and-ignore unknown tables, so this
    is invisible to the renderer.
  * **zip packs** (terrain tiles, later charts, CIFP file-sets): a
    ``pack_meta.json`` member alongside the payload.
  * **json packs** (gnss, magmodel): a top-level ``pack_meta`` key in the document.

The manifest entry for a pack is a superset of pack_meta (it adds url,
bytes, sha256, regions). pack_meta is the subset that is intrinsic to the
file itself.
"""

from __future__ import annotations

import json
import sqlite3
import zipfile
from dataclasses import dataclass, asdict, field
from pathlib import Path

#: Bump when the *meaning* of pack_meta fields changes in a breaking way.
SCHEMA_VERSION = 1

#: Pack containers (see the module docstring).
CONTAINERS = ("sqlite", "zip", "json")


@dataclass(frozen=True)
class Kind:
    """Everything the build side and the device know about one pack kind
    (KIND1). Before this record the same facts sat in about 24 kind-keyed
    tables across 11 files, and they disagreed: plates was listed as a zip
    in two of them though it is SQLite, so its SQLite checks never ran.
    ``tests/test_kinds.py`` fails if a kind-keyed table names a kind this
    record does not."""
    name: str
    #: The pack file's container. Every reader decides by this, and
    #: :func:`container` sniffs a file only to check a pack against it.
    container: str
    #: Default pedigree label for its test record (PACK-003,
    #: docs/do200b_applicability.md section 5). "" means no default: the
    #: builder passes one (terrain passes "agency").
    origin: str
    #: (repo, path) of the tool that builds it, for the schema site; None
    #: for a kind nothing here builds yet.
    builder: tuple[str, str] | None
    #: Why the publish gate has no accepted check catalogue for it
    #: (AER-4102). A record is still written, but it never clears the gate.
    #: "" means gated.
    ungated: str = ""
    #: The currency cadence ``build-pack`` derives a cycle from when none is
    #: passed ("airac", "dof", "daily"); None means pass --cycle.
    cadence: str | None = None
    #: Label on the device's Data Status screen; None shows the pack id
    #: (airports: several providers share the kind).
    label: str | None = None
    #: Label on the published report and schema sites.
    report_label: str | None = None
    #: Where the device installs it: (subdirectory under the data root,
    #: the filename pyEfis opens), swapped in by the ``current`` symlink.
    #: None for a kind installed another way (``tiles``) or not at all.
    install: tuple[str, str] | None = None
    #: Unzipped and merged into a shared tile tree instead (terrain).
    tiles: bool = False
    #: Several packs of the kind coexist, so the install path nests the
    #: pack id: <subdir>/<pack id>/current/<filename>.
    per_provider: bool = False
    #: Opt-in by region on the device (large, region-grouped), rather than
    #: tracked by kind.
    bulk: bool = False

    @property
    def installable(self) -> bool:
        """Whether the device updater can install a pack of this kind."""
        return self.install is not None or self.tiles


# "plates" (AER-1610/PA11): FAA d-TPP approach plates, one SQLite pack per
# packtools/regions.yaml region (docs/plates.md). "gnss" (RAIM1, AER-6755):
# the GPS almanac and active NANUs from USCG NAVCEN, one small JSON document
# (packtools/gnss.py, docs/gnss.md). Per the repo rule (CLAUDE.md "Deploy /
# publish notes"), a new kind merges to `dev` -- the branch devices actually
# track -- before its first R2 publish. The publish gate also refuses a kind
# whose ``install`` the device lacks (packtools.gate).
KIND_RECORDS: dict[str, Kind] = {k.name: k for k in (
    Kind("navdata", "sqlite", "federal", ("pyEfis", "tools/build_airport_db.py"),
         cadence="airac", label="Airports & Runways", report_label="Airports & runways",
         install=("navdata", "airports.sqlite")),
    Kind("obstacles", "sqlite", "federal", ("pyEfis", "tools/build_obstacle_db.py"),
         cadence="dof", label="Obstacles", report_label="Obstacles",
         install=("obstacles", "obstacles.sqlite")),
    # Registered but not built: its indexer is GPL (CLAUDE.md). The catalogue
    # treats it as SQLite; nothing installs it, so the gate refuses it.
    Kind("cifp", "sqlite", "federal", None,
         ungated="no content check beyond the common and SQLite ones, and no device probe "
                 "(the CIFP build itself is deferred)",
         cadence="airac", label="Procedures & Waypoints",
         report_label="Procedures & waypoints"),
    Kind("water", "sqlite", "community", ("pyEfis", "tools/fetch_geofabrik_water.py"),
         label="Water", report_label="Water", install=("water", "water.sqlite"), bulk=True),
    Kind("terrain", "zip", "", ("makerplane-data", "packtools/make_terrain.py"),
         label="Terrain", report_label="Terrain", tiles=True, bulk=True),
    Kind("highways", "sqlite", "community", ("pyEfis", "tools/build_highway_db.py"),
         label="Roads & Highways", report_label="Roads & highways",
         install=("highways", "highways.sqlite"), bulk=True),
    # The highways schema plus rank and width_m (makerplane-data#16), read
    # by the same pyEfis HighwayDB; make_rivers fetches, builds and ranks.
    Kind("rivers", "sqlite", "community", ("makerplane-data", "packtools/make_rivers.py"),
         label="Rivers & Waterways", report_label="Rivers",
         install=("rivers", "rivers.sqlite"), bulk=True),
    # Supplemental airport providers (Canada/OurAirports, future sources):
    # airports/<pack id>/current/airports.sqlite, merged by the SVS.
    Kind("airports", "sqlite", "community", ("makerplane-data", "packtools/ourairports.py"),
         report_label="Airports (regional)", install=("airports", "airports.sqlite"),
         per_provider=True),
    Kind("navaids", "sqlite", "federal", ("pyEfis", "tools/build_navaid_db.py"),
         label="Navaids & Airways", report_label="Navaids & airways",
         install=("navaids", "navaids.sqlite")),
    # Class B/C/D and special-use airspace; pyEfis's moving-map layer reads
    # airspace/current/airspace.sqlite (AIRSP4).
    Kind("airspace", "sqlite", "community", ("makerplane-data", "packtools/build/airspace.py"),
         label="Airspace", report_label="Airspace", install=("airspace", "airspace.sqlite")),
    Kind("procedures", "sqlite", "federal",
         ("makerplane-data", "packtools/build/procedures.py"),
         label="SIDs, STARs & Approaches", report_label="Procedures & airways",
         install=("procedures", "procedures.sqlite")),
    # A pilot may opt into several regions, so per-provider too; pyEfis's
    # plates_path points at the plates/ directory (docs/plates.md).
    # Gated since PLATEPUB1 (AER-9383): PLT-001/002 and an ACC-001 probe
    # through pyEfis's PlateIndex and plate renderer (packtools/report.py).
    Kind("plates", "sqlite", "federal", ("makerplane-data", "packtools/make_plates.py"),
         label="Approach Plates", report_label="Approach plates",
         install=("plates", "plates.sqlite"), per_provider=True, bulk=True),
    # Not sqlite, but installed the same way (one verified file, then the
    # current symlink flips); fix-gateway reads <root>/gnss/current/gnss.json.
    # Gated since RAIM1b (AER-8765): GNSS-001/002 and an ACC-001 probe through
    # fix-gateway's own reader (packtools/report.py).
    Kind("gnss", "json", "federal", ("makerplane-data", "packtools/gnss.py"),
         cadence="daily", label="GPS Almanac & NANUs", report_label="GPS almanac & NANUs",
         install=("gnss", "gnss.json")),
    # MAGVAR2a (AER-7892): the World Magnetic Model's coefficients, one JSON
    # document (packtools/magmodel.py, docs/magmodel.md). fix-gateway reads
    # <root>/magmodel/current/magmodel.json and uses it over its built-in WMM
    # only when it is newer. Current for the model's five-year life, so the
    # cycle is the model's name (build-pack derives it), not a cadence.
    Kind("magmodel", "json", "federal", ("makerplane-data", "packtools/magmodel.py"),
         ungated="a json pack (MAGVAR2a): only the common checks; no content check and no "
                 "device probe yet, and build-pack --upload refuses the kind (docs/magmodel.md)",
         label="Magnetic Model", report_label="Magnetic model",
         install=("magmodel", "magmodel.json")),
    # SECT6 (AER-8563): FAA VFR Sectional and TAC tiles, one zip per
    # regions.yaml region (packtools/make_charts.py, docs/charts.md). Region
    # packs overlap, so each installs under its own id, as plates do, and
    # stays a zip: pyEfis's chart layer reads <root>/charts/<pack id>/current/
    # charts.pack in place (map/chart_tiles.py, SECT7).
    Kind("charts", "zip", "federal", ("makerplane-data", "packtools/make_charts.py"),
         label="VFR Charts", report_label="VFR charts",
         install=("charts", "charts.pack"), per_provider=True, bulk=True),
)}

#: Recognised pack kinds, in record order.
KINDS = tuple(KIND_RECORDS)


def kind_record(name: str) -> Kind:
    """The record for ``name``; ValueError for a kind this build does not know."""
    try:
        return KIND_RECORDS[name]
    except KeyError:
        raise ValueError(f"unknown pack kind {name!r}; expected one of {KINDS}") from None


@dataclass
class PackMeta:
    id: str                       # stable pack id, e.g. "obstacles-conus"
    kind: str                     # one of KINDS
    cycle: str                    # AIRAC id ("2606") or YYMMDD or edition tag
    effective: str | None = None  # ISO date; None => non-cyclical (terrain)
    expires: str | None = None    # ISO date (exclusive); None => never expires
    attribution: str = ""
    # license/license_url are additive and independent of attribution:
    # attribution is presentation text (what to show a pilot); license is a
    # short machine-checkable tag (SPDX id, "LicenseRef-*", or e.g. "ODbL-1.0")
    # and license_url the canonical link to its full text. "" means
    # unspecified -- today's implicit default for every existing source.
    license: str = ""
    license_url: str = ""
    # pyefis_commit (CERT5a, AER-5181): the full pyEfis commit sha whose
    # tools/ built this pack, for kinds built by a pyEfis script (airports,
    # obstacles, navaids, highways, water). Additive like license; None (left
    # out of the header) for a pack built by no pyEfis code, or one published
    # before the field existed. A reader that does not know it ignores it.
    pyefis_commit: str | None = None
    # ocean_tiles (GLIDE-OCEAN, AER-8183): terrain only. The tile names inside
    # the pack's region that Copernicus publishes no GLO-30 tile for, so a
    # device can tell "ocean, 0 m" from "no data" (docs/terrain.md). Additive
    # like pyefis_commit; None for other kinds and for editions built before it.
    ocean_tiles: list[str] | None = None
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self):
        kind_record(self.kind)

    def as_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v is not None}

    @classmethod
    def from_dict(cls, d: dict) -> "PackMeta":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})


# --- sqlite packs ---------------------------------------------------------

def embed_sqlite(path: str | Path, meta: PackMeta) -> None:
    """(Re)write the pack_meta table inside an sqlite pack in place."""
    con = sqlite3.connect(str(path))
    try:
        con.execute("CREATE TABLE IF NOT EXISTS pack_meta (key TEXT PRIMARY KEY, value TEXT)")
        con.execute("DELETE FROM pack_meta")
        con.executemany(
            "INSERT INTO pack_meta (key, value) VALUES (?, ?)",
            [(k, str(v)) for k, v in meta.as_dict().items()],
        )
        con.commit()
    finally:
        con.close()


def read_sqlite(path: str | Path) -> PackMeta:
    con = sqlite3.connect(str(path))
    try:
        rows = con.execute("SELECT key, value FROM pack_meta").fetchall()
    finally:
        con.close()
    d: dict = {k: v for k, v in rows}
    if "schema_version" in d:
        d["schema_version"] = int(d["schema_version"])
    return PackMeta.from_dict(d)


# --- zip packs ------------------------------------------------------------

_ZIP_META_NAME = "pack_meta.json"


def embed_zip(path: str | Path, meta: PackMeta) -> None:
    """Add/replace pack_meta.json inside an existing zip pack.

    A zip without one (every fresh build) gets the member appended in place:
    the other members' compressed bytes are not touched, only the central
    directory is rewritten after the new member. Copying through
    ``zin.read()`` + ``zout.writestr()`` instead inflates and re-DEFLATEs
    every member, which was ~37% of a terrain region pack's build
    (TERRPAR2). The caller owns atomicity: ``make_terrain`` embeds into a
    ``.part`` file, ``build-pack`` into its own copy of the source."""
    path = Path(path)
    data = json.dumps(meta.as_dict(), indent=2)
    with zipfile.ZipFile(path, "r") as z:
        has_meta = _ZIP_META_NAME in z.namelist()
    if not has_meta:
        with zipfile.ZipFile(path, "a", zipfile.ZIP_DEFLATED) as z:
            z.writestr(_ZIP_META_NAME, data)
        return
    # Replacing one: zipfile cannot drop a member, so copy through a temp
    # file. Only a re-embed takes this path.
    tmp = path.with_suffix(path.suffix + ".tmp")
    with zipfile.ZipFile(path, "r") as zin, \
         zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            if item.filename == _ZIP_META_NAME:
                continue
            zout.writestr(item, zin.read(item.filename))
        zout.writestr(_ZIP_META_NAME, data)
    tmp.replace(path)


def read_zip(path: str | Path) -> PackMeta:
    with zipfile.ZipFile(path, "r") as z:
        return PackMeta.from_dict(json.loads(z.read(_ZIP_META_NAME)))


# --- json packs -----------------------------------------------------------

_JSON_META_KEY = "pack_meta"


def is_json_pack(path: str | Path) -> bool:
    """A json pack is a UTF-8 JSON object; sqlite and zip files never start
    with ``{``."""
    with open(path, "rb") as f:
        return f.read(64).lstrip().startswith(b"{")


def embed_json(path: str | Path, meta: PackMeta) -> None:
    """Add/replace the top-level ``pack_meta`` key of a json pack, rewriting it
    in canonical form (sorted keys, fixed separators) so the same document and
    meta always give the same bytes."""
    path = Path(path)
    doc = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise ValueError(f"{path}: a json pack must be a JSON object")
    doc[_JSON_META_KEY] = meta.as_dict()
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(doc, sort_keys=True, indent=1, separators=(",", ": ")) + "\n",
                   encoding="utf-8")
    tmp.replace(path)


def read_json(path: str | Path) -> PackMeta:
    return PackMeta.from_dict(
        json.loads(Path(path).read_text(encoding="utf-8"))[_JSON_META_KEY])


# --- dispatch -------------------------------------------------------------

def container(path: str | Path) -> str:
    """The container a pack file actually is, by content: one of
    :data:`CONTAINERS`. The one sniff; a reader that knows the kind goes by
    ``kind_record(kind).container`` and uses this to check the file."""
    if zipfile.is_zipfile(path):
        return "zip"
    if is_json_pack(path):
        return "json"
    return "sqlite"


_READERS = {"sqlite": read_sqlite, "zip": read_zip, "json": read_json}


def read(path: str | Path) -> PackMeta:
    """Read pack_meta from any container type, detected by content."""
    return _READERS[container(path)](Path(path))


# --- per-kind on-disk schema detection -------------------------------------
#
# ``PackMeta.schema_version`` above tracks the *meta header's* own fields.
# For the "highways" kind that field also has to speak for the on-disk
# highway_lines table -- the pack's actual payload schema -- because
# pyEfis's HighwayDB reads that table directly. That table's columns changed
# once already (AER-623/RD3a added flags+ref) without the embedded
# schema_version ever moving, since build-pack always defaulted to the
# package-wide SCHEMA_VERSION constant regardless of kind (AER-1715): two
# published highways packs with different highway_lines columns both
# declared schema_version 1. HighwayDB copes today by probing
# PRAGMA table_info at open time rather than trusting the field, so nothing
# is broken by the drift, but the field can't be gated on until it actually
# moves with the schema. HIGHWAYS_TABLE_SCHEMAS maps the highway_lines
# *column set* that tools/build_highway_db.py (pyEfis) is known to have
# produced to the schema_version that shape should carry.
#
# Deliberately column-based, not row-content-based: which fclass values a
# given build happens to contain (e.g. a state-limited build with no
# primary/secondary roads in it) is a data-completeness question, not a
# schema one, and gating on it would make an ordinary partial build fail to
# pack. Column presence is also exactly what HighwayDB._has_flags_ref
# already probes, so this mirrors the one signal a reader can actually gate
# on today. Keyed on the full column set (not just flags/ref) so a future
# column addition this map doesn't yet know about fails loud instead of
# silently reusing the wrong version.
HIGHWAYS_TABLE_SCHEMAS: dict[frozenset[str], int] = {
    frozenset({"id", "fclass", "min_lat", "max_lat", "min_lon", "max_lon",
               "verts"}): 1,   # AER-623-era shape: no flags/ref columns
    frozenset({"id", "fclass", "min_lat", "max_lat", "min_lon", "max_lon",
               "verts", "flags", "ref"}): 2,  # RD3a, pyEfis PR #165
}


def detect_highways_schema_version(path: str | Path) -> int:
    """Introspect a built highways sqlite's ``highway_lines`` columns and
    return the schema_version that shape corresponds to (AER-1715).

    Raises on a column set we don't recognise -- silently labeling an
    unknown shape would just move the drift this exists to close, rather
    than close it; add the new shape to HIGHWAYS_TABLE_SCHEMAS (with the
    next version number) before packing."""
    con = sqlite3.connect(str(path))
    try:
        cols = frozenset(row[1] for row in con.execute("PRAGMA table_info(highway_lines)"))
    finally:
        con.close()
    try:
        return HIGHWAYS_TABLE_SCHEMAS[cols]
    except KeyError:
        raise ValueError(
            f"unrecognised highway_lines schema in {path} (columns: "
            f"{sorted(cols)}) -- add this shape to HIGHWAYS_TABLE_SCHEMAS "
            "(packtools/packmeta.py) with the next schema_version before "
            "packing (AER-1715)")


#: rivers (makerplane-data#16): the same table, with its own versions. 1 is
#: the highways v2 columns plus a build-time ``rank`` and a nullable
#: ``width_m``; a reader that selects only the highways columns reads it.
RIVERS_TABLE_SCHEMAS: dict[frozenset[str], int] = {
    frozenset({"id", "fclass", "min_lat", "max_lat", "min_lon", "max_lon",
               "verts", "flags", "ref", "rank", "width_m"}): 1,
}


def detect_rivers_schema_version(path: str | Path) -> int:
    """The schema_version a built rivers sqlite's ``highway_lines`` columns
    imply. Raises on a column set this map does not know, for the same
    reason :func:`detect_highways_schema_version` does."""
    con = sqlite3.connect(str(path))
    try:
        cols = frozenset(row[1] for row in con.execute("PRAGMA table_info(highway_lines)"))
    finally:
        con.close()
    try:
        return RIVERS_TABLE_SCHEMAS[cols]
    except KeyError:
        raise ValueError(
            f"unrecognised rivers highway_lines schema in {path} (columns: "
            f"{sorted(cols)}) -- add this shape to RIVERS_TABLE_SCHEMAS "
            "(packtools/packmeta.py) with the next schema_version before packing")


#: procedures: the same idea keyed on the pack's *table set*. Every
#: published procedures pack before AER-4446 carried these five tables under
#: the package-wide schema_version 1. AER-4446 added ``msa`` (Airport MSA,
#: CIFP PS records), AER-4447 ``grid_mora_bands`` + ``grid_mora`` (Grid
#: MORA, CIFP AS records), AER-5623 ``fas_blocks`` (Final Approach Segment
#: data blocks, CIFP PP records), AER-9154 ``service_levels`` (approach
#: levels of service, CIFP PF W continuations) and CRSVAR1 ``airport_variation``
#: (each procedure airport's magnetic variation, CIFP PA records). All are additive, so a reader
#: that only knows the first five is unaffected, but the version moves so one that wants the new
#: tables can tell from pack_meta alone. Each set a build can produce gets its
#: own entry: five + msa alone is what dev built between the two landing.
PROCEDURES_TABLE_SCHEMAS: dict[frozenset[str], int] = {
    frozenset({"airways", "airway_legs", "procedures", "transitions", "legs"}): 1,
    frozenset({"airways", "airway_legs", "procedures", "transitions", "legs", "msa"}): 2,
    frozenset({"airways", "airway_legs", "procedures", "transitions", "legs", "msa",
               "grid_mora_bands", "grid_mora"}): 3,   # AER-4447
    frozenset({"airways", "airway_legs", "procedures", "transitions", "legs", "msa",
               "grid_mora_bands", "grid_mora", "fas_blocks"}): 4,   # AER-5623
    frozenset({"airways", "airway_legs", "procedures", "transitions", "legs", "msa",
               "grid_mora_bands", "grid_mora", "fas_blocks", "service_levels"}): 5,   # AER-9154
    frozenset({"airways", "airway_legs", "procedures", "transitions", "legs", "msa",
               "grid_mora_bands", "grid_mora", "fas_blocks", "service_levels",
               "airport_variation"}): 6,   # CRSVAR1
}


def detect_procedures_schema_version(path: str | Path) -> int:
    """The schema_version a built procedures sqlite's table set implies.
    Raises on a table set this map does not know, for the same reason
    :func:`detect_highways_schema_version` does."""
    con = sqlite3.connect(str(path))
    try:
        tables = frozenset(
            row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
            if not row[0].startswith("sqlite_") and row[0] != "pack_meta")
    finally:
        con.close()
    try:
        return PROCEDURES_TABLE_SCHEMAS[tables]
    except KeyError:
        raise ValueError(
            f"unrecognised procedures table set in {path} ({sorted(tables)}) -- add it to "
            "PROCEDURES_TABLE_SCHEMAS (packtools/packmeta.py) with the next schema_version "
            "before packing (AER-4446)")


#: Kinds whose schema_version is read from the built pack, not defaulted.
_CONTENT_SCHEMA_DETECTORS = {
    "highways": detect_highways_schema_version,
    "rivers": detect_rivers_schema_version,
    "procedures": detect_procedures_schema_version,
}


def detect_content_schema_version(kind: str, path: str | Path) -> int | None:
    """schema_version for a built sqlite pack of ``kind``, or ``None`` for a
    kind whose content schema is not tracked (it keeps the default)."""
    detect = _CONTENT_SCHEMA_DETECTORS.get(kind)
    return detect(path) if detect else None
