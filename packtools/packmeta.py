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
  * **json packs** (gnss): a top-level ``pack_meta`` key in the document.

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

# Recognised pack kinds. "kind" drives which build tool produced the pack and
# how the Pi installs it; it is open for extension (charts, etc.).
#
# "plates" (AER-1610/PA11): FAA d-TPP approach-plate PDFs, one pack per
# packtools/regions.yaml region (docs/dtpp_plates_spike.md §3) -- NOT yet
# merged to main and NOT wired into packtools.sources.SOURCES, so it cannot
# reach the nightly cyclical cron yet. Per the repo rule (CLAUDE.md "Deploy /
# publish notes"), a new kind must merge to `dev` -- the branch devices
# actually track -- before its first R2 publish; promoting this kind to
# `main` and enabling publish is a separate, later step.
#
# "gnss" (RAIM1, AER-6755): the GPS almanac and active NANUs from USCG NAVCEN,
# one small JSON document (packtools/gnss.py, docs/gnss.md). Same rule: it
# merges to `dev` before its first publish, and the publish gate has no gnss
# checks yet, so `build-pack --upload` refuses it.
KINDS = ("navdata", "obstacles", "cifp", "water", "terrain", "highways",
         "rivers", "airports", "navaids", "airspace", "procedures", "plates",
         "gnss")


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
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self):
        if self.kind not in KINDS:
            raise ValueError(f"unknown pack kind {self.kind!r}; expected one of {KINDS}")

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

def read(path: str | Path) -> PackMeta:
    """Read pack_meta from any container type, detected by content."""
    path = Path(path)
    if zipfile.is_zipfile(path):
        return read_zip(path)
    if is_json_pack(path):
        return read_json(path)
    return read_sqlite(path)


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


#: procedures: the same idea keyed on the pack's *table set*. Every
#: published procedures pack before AER-4446 carried these five tables under
#: the package-wide schema_version 1. AER-4446 added ``msa`` (Airport MSA,
#: CIFP PS records), AER-4447 ``grid_mora_bands`` + ``grid_mora`` (Grid
#: MORA, CIFP AS records) and AER-5623 ``fas_blocks`` (Final Approach Segment
#: data blocks, CIFP PP records). All are additive, so a reader that only knows the
#: first five is unaffected, but the version moves so one that wants the new
#: tables can tell from pack_meta alone. Each set a build can produce gets its
#: own entry: five + msa alone is what dev built between the two landing.
PROCEDURES_TABLE_SCHEMAS: dict[frozenset[str], int] = {
    frozenset({"airways", "airway_legs", "procedures", "transitions", "legs"}): 1,
    frozenset({"airways", "airway_legs", "procedures", "transitions", "legs", "msa"}): 2,
    frozenset({"airways", "airway_legs", "procedures", "transitions", "legs", "msa",
               "grid_mora_bands", "grid_mora"}): 3,   # AER-4447
    frozenset({"airways", "airway_legs", "procedures", "transitions", "legs", "msa",
               "grid_mora_bands", "grid_mora", "fas_blocks"}): 4,   # AER-5623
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
    "procedures": detect_procedures_schema_version,
}


def detect_content_schema_version(kind: str, path: str | Path) -> int | None:
    """schema_version for a built sqlite pack of ``kind``, or ``None`` for a
    kind whose content schema is not tracked (it keeps the default)."""
    detect = _CONTENT_SCHEMA_DETECTORS.get(kind)
    return detect(path) if detect else None
