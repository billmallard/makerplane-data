# SPDX-License-Identifier: Apache-2.0
"""CONUS rivers-pack input builder (DL0, makerplane-data#16).

Fetches each Geofabrik state's GeoPackage bundle, keeps the river and canal
lines of its ``gis_osm_waterways_free`` layer, and hands them to pyEfis's
``build_highway_db.py`` (via ``packtools.build.build_rivers``), which writes
the same ``highway_lines`` schema the roads pack uses, so pyEfis's
``HighwayDB`` reads it unchanged. Then it adds two columns of its own:

* ``rank``: 1, 2 or 3, set here at build time, so a display can keep only
  the major rivers at long range, the way the roads layer keeps only
  motorways. OSM gives every river the one class ``river``, so the class
  alone has nothing to thin by. The rule is :func:`rank_lines`.
* ``width_m``: the river's real width where it is known. Always NULL in
  this build; the column is here so a later build can fill it without
  changing the schema again (docs/rivers.md).

Packing/signing/upload is ``packtool build-pack --kind rivers`` on the result
(docs/rivers.md).

**Geofabrik stopped serving state shapefiles.** By 2026-12-29 every US state
directory served ``<state>/<state>-latest-free.gpkg.zip`` and no
``-free.shp.zip`` (the URL ``make_roads`` still uses 404s). A GeoPackage is
SQLite, so the layer is read here with the standard library and written out
as the single-part polyline shapefile the pyEfis builder takes: one builder,
not a second copy of it (CLAUDE.md "tool-sharing shim").

California still has no state bundle; its norcal and socal subregions both
serve current GeoPackages, so the 2018 shapefile pin the August 2026 build
used is not needed. A way that crosses a state line is in both states'
extracts (Geofabrik keeps complete ways), so lines are kept once per OSM id,
for the first state that reads it.
"""

from __future__ import annotations

import shutil
import sqlite3
import struct
import time
import zipfile
from pathlib import Path

import numpy as np

from . import fetch
from .build import BuildError, build_rivers
from .make_roads import CONUS_STATES, GEOFABRIK_BASE, parse_states  # noqa: F401 (re-export)

#: The OSM waterway classes the pack keeps. Streams, drains and ditches are
#: out of scope (makerplane-data#16).
RIVER_CLASSES = ("river", "canal")

#: The GeoPackage table and the shapefile name written for the builder.
GPKG_LAYER = "gis_osm_waterways_free"
SHP_LAYER = "gis_osm_waterways_free_1"

_FETCH_RETRIES = 3
_FETCH_BACKOFF = 5.0
_RETRY_PASS_PAUSE = 60.0

# --- rank ---------------------------------------------------------------------
#
# A line's rank comes from the river it belongs to, not the line itself: OSM
# splits a river into many ways (at every bridge, confluence and edit), so a
# single way's length says nothing. A "river" here is a connected chain of
# ways sharing one non-empty name and touching end to end: the same name in
# two places that never meet (there are many Salt Rivers) stays two rivers.
#
#   rank 1  a river (fclass river) whose named chain is at least RANK1_KM long
#   rank 2  a named river or canal whose chain is at least RANK2_KM long
#   rank 3  everything else: unnamed lines and short named ones
#
# Set from the 2026-12-29 CONUS build (docs/rivers.md has the counts).
RANK1_KM = 300.0
RANK2_KM = 50.0
RANKS = (1, 2, 3)

#: Endpoints closer than this (degrees, about 1 cm) are the same OSM node.
_NODE_KEY = 1e7


def state_gpkg_url(state: str) -> str:
    """Geofabrik's GeoPackage URL for a state slug (``california/norcal``
    for a subregion)."""
    leaf = state.rsplit("/", 1)[-1]
    return f"{GEOFABRIK_BASE}/{state}/{leaf}-latest-free.gpkg.zip"


def _cache_name(state: str) -> str:
    return state.replace("/", "-") + "-latest-free.gpkg.zip"


def fetch_state(state: str, cache_dir: Path, *, downloader=fetch.download,
                retries: int = _FETCH_RETRIES, backoff: float = _FETCH_BACKOFF,
                sleep=time.sleep, log=lambda *a: None) -> Path:
    """Download one state's gpkg.zip, skipping a cached non-empty file.
    Retries a network failure (``OSError``) with backoff, from the start; a
    non-zip answer
    (Geofabrik redirects an unknown slug to its homepage, makerplane-data#17)
    is a hard failure, never retried."""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    dest = cache_dir / _cache_name(state)
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    for attempt in range(1, retries + 1):
        try:
            downloader(state_gpkg_url(state), dest)
            break
        except OSError as e:
            if attempt == retries:
                raise
            log(f"  WARN: {state}: {e} -- retry {attempt}/{retries - 1}")
            # Start the retry clean. Resuming the partial file sends a Range
            # request for the dated file "latest" redirects to, which
            # Geofabrik answered with 403 for Idaho and Michigan (2026-12-29).
            dest.with_suffix(dest.suffix + ".part").unlink(missing_ok=True)
            sleep(backoff * attempt)
    with open(dest, "rb") as fh:
        magic = fh.read(4)
    if not magic.startswith(b"PK"):
        size = dest.stat().st_size
        dest.unlink()
        raise BuildError(f"{state_gpkg_url(state)} returned a non-zip ({size} bytes; "
                         f"magic {magic!r}) (makerplane-data#17)")
    return dest


# --- GeoPackage reading -------------------------------------------------------

_ENVELOPE_DOUBLES = {0: 0, 1: 4, 2: 6, 3: 6, 4: 8}


def gpkg_linestrings(blob: bytes) -> list:
    """The parts of a GeoPackage LINESTRING or MULTILINESTRING geometry as
    (N, 2) float64 arrays of (lon, lat). An empty geometry gives ``[]``.
    Raises ``ValueError`` on anything else: a layer that changes geometry
    type should stop the build, not drop lines."""
    if blob[:2] != b"GP":
        raise ValueError("not a GeoPackage geometry blob")
    flags = blob[3]
    if flags & 0x10:
        return []
    env = (flags >> 1) & 0x07
    if env not in _ENVELOPE_DOUBLES:
        raise ValueError(f"bad envelope indicator {env}")
    pos = 8 + 8 * _ENVELOPE_DOUBLES[env]

    def wkb(pos):
        bo = "<" if blob[pos] == 1 else ">"
        (gtype,) = struct.unpack_from(bo + "I", blob, pos + 1)
        pos += 5
        if gtype == 2:
            (n,) = struct.unpack_from(bo + "I", blob, pos)
            pos += 4
            pts = np.frombuffer(blob, dtype=bo + "f8", count=2 * n, offset=pos)
            return [pts.reshape(-1, 2).astype(np.float64)], pos + 16 * n
        if gtype == 5:
            (n,) = struct.unpack_from(bo + "I", blob, pos)
            pos += 4
            parts = []
            for _ in range(n):
                sub, pos = wkb(pos)
                parts += sub
            return parts, pos
        raise ValueError(f"unsupported WKB geometry type {gtype}")

    return wkb(pos)[0]


def read_waterways(gpkg: Path, classes=RIVER_CLASSES):
    """Yield ``(osm_id, fclass, name, parts)`` for every waterway line of a
    class in ``classes``, in fid order."""
    con = sqlite3.connect(f"file:{gpkg}?mode=ro", uri=True)
    try:
        cols = {r[1] for r in con.execute(f'PRAGMA table_info("{GPKG_LAYER}")')}
        missing = {"geom", "osm_id", "fclass", "name"} - cols
        if missing:
            raise BuildError(f"{gpkg.name}: {GPKG_LAYER} has no column(s) {sorted(missing)}")
        marks = ",".join("?" * len(classes))
        q = (f'SELECT osm_id, fclass, name, geom FROM "{GPKG_LAYER}" '
             f"WHERE fclass IN ({marks}) ORDER BY fid")
        for osm_id, fclass, name, geom in con.execute(q, tuple(classes)):
            if geom is None:
                continue
            yield str(osm_id), fclass, (name or "").strip(), gpkg_linestrings(geom)
    finally:
        con.close()


def extract_gpkg(zip_path: Path, dest: Path) -> Path:
    """Unzip the one ``.gpkg`` member of a Geofabrik bundle to ``dest``."""
    with zipfile.ZipFile(zip_path) as zf:
        member = next((n for n in zf.namelist() if n.endswith(".gpkg")), None)
        if member is None:
            raise BuildError(f"{zip_path.name} holds no .gpkg")
        tmp = dest.with_suffix(".part")
        with zf.open(member) as src, open(tmp, "wb") as dst:
            while True:
                chunk = src.read(1 << 24)
                if not chunk:
                    break
                dst.write(chunk)
        tmp.replace(dest)
    return dest


# --- lines and rank -----------------------------------------------------------

def _km(pts) -> float:
    """Length of an (N, 2) lon/lat polyline in km (equirectangular per
    segment)."""
    d = np.diff(pts, axis=0)
    coslat = np.cos(np.radians((pts[1:, 1] + pts[:-1, 1]) / 2))
    return float(np.hypot(d[:, 0] * coslat, d[:, 1]).sum() * 111.195)


def _node(pt) -> tuple[int, int]:
    return (round(float(pt[0]) * _NODE_KEY), round(float(pt[1]) * _NODE_KEY))


class Line:
    """What the build keeps of one line once its vertices are written to the
    state's shapefile: enough to rank it and to match it to its row."""
    __slots__ = ("state", "osm_id", "fclass", "name", "km", "start", "end", "first")

    def __init__(self, state, osm_id, fclass, name, pts):
        self.state, self.osm_id, self.fclass, self.name = state, osm_id, fclass, name
        self.km = _km(pts)
        self.start, self.end = _node(pts[0]), _node(pts[-1])
        #: The first vertex as the builder stores it: (lat, lon) float32.
        self.first = np.asarray([pts[0][1], pts[0][0]], dtype="<f4").tobytes()


def rank_lines(lines: list[Line]) -> list[int]:
    """The rank of each line, by the rule at RANK1_KM above."""
    parent = list(range(len(lines)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    by_node: dict[tuple, int] = {}
    for i, ln in enumerate(lines):
        if not ln.name:
            continue
        for node in (ln.start, ln.end):
            j = by_node.setdefault((ln.name, node), i)
            if j != i:
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[ri] = rj
    chain_km: dict[int, float] = {}
    for i, ln in enumerate(lines):
        if ln.name:
            r = find(i)
            chain_km[r] = chain_km.get(r, 0.0) + ln.km
    ranks = []
    for i, ln in enumerate(lines):
        km = chain_km.get(find(i), 0.0) if ln.name else 0.0
        if ln.fclass == "river" and km >= RANK1_KM:
            ranks.append(1)
        elif km >= RANK2_KM:
            ranks.append(2)
        else:
            ranks.append(3)
    return ranks


def _state_key(state: str) -> str:
    """The name of a state's shapefile directory; the builder reads the
    shapefiles in this order (``build_rivers`` sorts their paths)."""
    return state.replace("/", "-")


def extract_state(state: str, gpkg: Path, seen: set, shp_dir: Path,
                  log=print) -> list[Line]:
    """Write a state's river and canal lines whose OSM id is not in ``seen``
    (which it updates) to ``shp_dir/<state>/`` as a single-part polyline
    shapefile, named so ``build_rivers`` finds it, and return what is kept
    of each. A multi-part geometry becomes one line per part; a part with
    fewer than two points is dropped, as the builder drops it."""
    import shapefile  # pyshp

    d = Path(shp_dir) / _state_key(state)
    d.mkdir(parents=True, exist_ok=True)
    lines: list[Line] = []
    dup = 0
    w = shapefile.Writer(str(d / SHP_LAYER), shapeType=shapefile.POLYLINE)
    try:
        w.field("osm_id", "C", 12)
        w.field("fclass", "C", 28)
        w.field("name", "C", 100)
        for osm_id, fclass, name, parts in read_waterways(gpkg):
            if osm_id in seen:
                dup += 1
                continue
            seen.add(osm_id)
            for pts in parts:
                if len(pts) < 2:
                    continue
                w.line([pts.tolist()])
                w.record(osm_id, fclass, name[:100])
                lines.append(Line(state, osm_id, fclass, name, pts))
    finally:
        w.close()
    log(f"  {state}: {len(lines):,} lines ({dup:,} already taken from an earlier state)")
    return lines


def enrich(db_path: Path, lines: list[Line], ranks: list[int]) -> dict:
    """Add ``rank`` and ``width_m`` to the built ``highway_lines`` and set
    ``rank`` on every row. The builder numbers rows from 1 in the order it
    reads them, which is ``lines`` in sorted state order; every row's class
    and first vertex are checked against its line before anything is
    written, so a builder that reorders or drops a line stops the build
    rather than ranking the wrong river. Returns the row count per rank."""
    order = sorted(range(len(lines)), key=lambda i: _state_key(lines[i].state))
    con = sqlite3.connect(str(db_path))
    try:
        n = con.execute("SELECT COUNT(*) FROM highway_lines").fetchone()[0]
        if n != len(order):
            raise BuildError(f"the builder wrote {n:,} lines for {len(order):,} "
                             "input lines; rank cannot be matched to rows")
        updates = []
        cur = con.execute("SELECT id, fclass, substr(verts, 1, 8) FROM highway_lines ORDER BY id")
        for (rid, fclass, first), i in zip(cur, order):
            ln = lines[i]
            if fclass != ln.fclass or bytes(first) != ln.first:
                raise BuildError(f"row {rid} ({fclass}) does not match input line "
                                 f"{ln.osm_id} ({ln.fclass}); rank not written")
            updates.append((ranks[i], rid))
        con.execute("ALTER TABLE highway_lines ADD COLUMN rank INTEGER")
        con.execute("ALTER TABLE highway_lines ADD COLUMN width_m REAL")
        con.executemany("UPDATE highway_lines SET rank = ? WHERE id = ?", updates)
        con.commit()
        con.execute("VACUUM")
        counts = dict(con.execute("SELECT rank, COUNT(*) FROM highway_lines GROUP BY rank"))
    finally:
        con.close()
    return counts


# --- end to end ---------------------------------------------------------------

def build_na_rivers(states_spec: str, dest: Path, cache_dir: Path, *,
                    keep_zips: bool = False, downloader=fetch.download,
                    log=print, retry_pause: float = _RETRY_PASS_PAUSE,
                    sleep=time.sleep) -> Path:
    """Fetch, extract, build and rank ``rivers.sqlite``.

    Each state is fetched and extracted in turn, so only one bundle and one
    GeoPackage are on disk at a time (``keep_zips`` keeps the bundles for a
    rerun). A state still failing after its own retries gets one more pass
    after the rest (makerplane-data#60); any state still missing then fails
    the build, listing every gap (#17). So does a state whose GeoPackage
    holds no river or canal line: that is an empty extract, not a dry state."""
    cache_dir = Path(cache_dir)
    states = parse_states(states_spec)
    log(f"plan: {len(states)} state(s)")
    work = cache_dir / "gpkg"
    work.mkdir(parents=True, exist_ok=True)
    # A state directory left by an earlier run with another --states list
    # would be read by the builder too.
    shp_dir = cache_dir / "rivers-shp"
    shutil.rmtree(shp_dir, ignore_errors=True)
    lines: list[Line] = []
    seen: set[str] = set()

    def one(state: str) -> None:
        zp = fetch_state(state, cache_dir, downloader=downloader, log=log)
        gpkg = extract_gpkg(zp, work / (_state_key(state) + ".gpkg"))
        try:
            got = extract_state(state, gpkg, seen, shp_dir, log=log)
        finally:
            gpkg.unlink()
        if not keep_zips:
            zp.unlink()
        if not got:
            raise BuildError("no river or canal lines in its GeoPackage")
        lines.extend(got)

    failed: list[str] = []
    for i, state in enumerate(states, 1):
        log(f"[{i}/{len(states)}] {state}")
        try:
            one(state)
        except Exception as e:
            log(f"  ERROR: {state}: {e}")
            failed.append(state)
    if failed:
        log(f"{len(failed)} state(s) failed; retrying after {retry_pause:.0f}s")
        sleep(retry_pause)
        still = []
        for state in failed:
            # A bundle that downloaded but would not extract is re-fetched.
            (cache_dir / _cache_name(state)).unlink(missing_ok=True)
            try:
                one(state)
            except Exception as e:
                log(f"  ERROR: {state}: {e}")
                still.append(state)
        failed = still
    if failed:
        raise BuildError(f"{len(failed)} state(s) failed: {', '.join(failed)}")
    log(f"{len(lines):,} lines from {len(states)} state(s)")
    ranks = rank_lines(lines)
    log(f"building {dest} ...")
    build_rivers(shp_dir, Path(dest), classes=RIVER_CLASSES)
    counts = enrich(Path(dest), lines, ranks)
    log("rank counts: " + ", ".join(f"{k}={v:,}" for k, v in sorted(counts.items())))
    return Path(dest)
