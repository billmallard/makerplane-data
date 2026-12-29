# SPDX-License-Identifier: Apache-2.0
"""Per-region d-TPP plate pack orchestrator (AER-1610/PA11).

``packtools/run_cyclical.py``'s ``CyclicalRunner`` builds one pack per
``Source``; plates need several packs (one per ``regions.yaml`` region,
``docs/dtpp_plates_spike.md`` §3) from one shared upstream fetch (the
metafile plus a large, mostly-shared-across-regions PDF set), which does
not fit that one-``Source``-one-pack shape. So, like terrain and water,
plates gets its own manually-dispatched orchestrator here rather than a
``packtools.sources.Source`` entry -- see ``packtools/packmeta.py``'s
``KINDS`` comment for why "plates" is not yet in
``packtools.sources.SOURCES`` either.

Region assignment reuses the same OurAirports-vs-``regions.yaml`` join
``docs/dtpp_plates_spike.md`` §1.3 measured: an airport falls in a region
if its (lat, lon) is inside that region's bbox, and an airport in more than
one overlapping region (``us-west``/``us-central``/``us-south`` do, by
``regions.yaml``'s own design) is packaged into all of them.
"""

from __future__ import annotations

import datetime as _dt
import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from . import packmeta, signing
from .build.plates import build_plates
from .cycles import Cycle
from .dtpp import PlateRecord, distinct_pdf_names, metafile_url, parse_metafile, plate_pdf_url
from .manifest import Manifest, PackEntry
from .packmeta import PackMeta
from .regions import Region, load_regions

DEFAULT_ATTRIBUTION = "FAA Digital Terminal Procedures Publication (d-TPP), AeroNav Products"
DEFAULT_LICENSE = "LicenseRef-us-public-domain"
DEFAULT_LICENSE_URL = "https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/dtpp/"

# d-TPP is FAA/US-only (docs/dtpp_plates_spike.md §6) -- "conus" (the
# navdata-wide box) and the non-US regions.yaml regions (canada-*,
# mexico-central-america) are never plate-pack candidates.
_PLATE_REGIONS = ("us-west", "us-central", "us-east", "us-south", "alaska")

#: What ``plates.yml`` builds when no region is named (PLATEPUB1).
DEFAULT_REGIONS = _PLATE_REGIONS

#: The only place a test build is uploaded (R2 key prefix); production ids
#: and the live manifest are the publish path's (PLATEPUB1).
TEST_PREFIX = "test-fixtures/plates/"

#: Cycles of each plates region the manifest and the bucket keep: the one in
#: effect and the next, pre-published before it takes effect. Anything older
#: has expired; :func:`prune_expired` drops it (PLATEPUB1).
KEEP_CYCLES = 2

#: PDFs fetched at once, and tries per PDF. A region is thousands of small
#: files from one FAA host behind Akamai, which refused every request from
#: one host (403, metafile included) after about 11,000 HEADs at 16 at once
#: on 2026-12-29. Keep it low.
FETCH_JOBS = 4
FETCH_TRIES = 3


def airport_region_map(airports: list[dict], regions: dict[str, Region], *,
                       only_regions: list[str] | None = None) -> dict[str, list[str]]:
    """ICAO ident -> region key(s) it falls in.

    ``airports`` is the OurAirports ``airports.csv`` row shape
    (``packtools.ourairports.fetch_csvs()[0]``: ``ident``/``latitude_deg``/
    ``longitude_deg``) -- the same worldwide, public-domain source
    ``packtools/ourairports.py`` already uses, and the one
    ``docs/dtpp_plates_spike.md`` §1.3 joined against for its region-size
    measurements."""
    candidates = {k: r for k, r in regions.items()
                 if k in _PLATE_REGIONS and (not only_regions or k in only_regions)}
    out: dict[str, list[str]] = {}
    aliases: dict[str, list[str]] = {}
    for a in airports:
        ident = a.get("ident")
        if not ident:
            continue
        try:
            lat, lon = float(a["latitude_deg"]), float(a["longitude_deg"])
        except (TypeError, ValueError, KeyError):
            continue
        hits = [key for key, r in candidates.items() if r.contains(lat, lon)]
        if hits:
            out[ident] = hits
            # PLATEPUB1: for thousands of small US fields OurAirports' ident
            # is not what the metafile files the airport under. Albany TX is
            # "KT23" there and "T23", with no ICAO ident, in the metafile. So
            # a US row's FAA local code and GPS code match too, never over an
            # ident. Measured on 2701: 3,006 of 3,390 unmatched records.
            if a.get("iso_country") == "US":
                for code in (a.get("local_code"), a.get("gps_code")):
                    if code:
                        aliases.setdefault(code, hits)
    for code, hits in aliases.items():
        out.setdefault(code, hits)
    return out


def load_fix_index(procedures_db: str | Path) -> dict[str, dict[str, tuple[float, float]]]:
    """ICAO ident -> {fix_id: (lat, lon)} for every fix any procedure at
    that airport references, read from an already-built ``procedures``
    pack (``packtools/build/procedures.py``, PA1). Deliberately airport-wide
    rather than restricted to one matched procedure -- see
    ``packtools/build/plates.py``'s module docstring for why."""
    con = sqlite3.connect(str(procedures_db))
    try:
        rows = con.execute(
            "SELECT DISTINCT p.airport, l.fix_id, l.fix_lat, l.fix_lon "
            "FROM legs l JOIN transitions t ON l.transition_id = t.id "
            "JOIN procedures p ON t.proc_id = p.id "
            "WHERE l.fix_id IS NOT NULL AND l.fix_lat IS NOT NULL").fetchall()
    finally:
        con.close()
    out: dict[str, dict[str, tuple[float, float]]] = {}
    for airport, fix_id, lat, lon in rows:
        out.setdefault(airport, {})[fix_id] = (lat, lon)
    return out


@dataclass
class PlatePack:
    region: str
    path: Path
    entry: PackEntry
    record_count: int


def make_plate_packs(*, records: list[PlateRecord], region_map: dict[str, list[str]],
                     pdf_dir: str | Path, out_dir: str | Path, cycle: Cycle,
                     url_base: str, fix_index: dict[str, dict[str, tuple[float, float]]] | None = None,
                     attribution: str = DEFAULT_ATTRIBUTION, license: str = DEFAULT_LICENSE,
                     license_url: str = DEFAULT_LICENSE_URL, log=print) -> list[PlatePack]:
    """Split ``records`` by region and build one pack per region that ends
    up with at least one record."""
    by_region: dict[str, list[PlateRecord]] = {}
    unmapped = 0
    for r in records:
        keys = region_map.get(r.icao_ident) or region_map.get(r.apt_ident)
        if not keys:
            unmapped += 1
            continue
        for k in keys:
            by_region.setdefault(k, []).append(r)
    if unmapped:
        # Not necessarily "foreign" -- docs/dtpp_plates_spike.md §6 scopes
        # out Canada/Mexico/Caribbean (no CONUS region box at all), but a US
        # airport can also fall outside every existing regions.yaml box
        # (e.g. Adak Island, PADK, sits west of the "alaska" region's
        # lon_min -- a real, measured gap in regions.yaml itself, not a
        # foreign-coverage question; see docs/plates.md).
        log(f"{unmapped} record(s) at an airport matching no plate region "
            f"(non-US per docs/dtpp_plates_spike.md §6, or a real gap in "
            f"regions.yaml -- see docs/plates.md)")

    out_dir = Path(out_dir)
    packs: list[PlatePack] = []
    for region, region_records in sorted(by_region.items()):
        pack_id = f"plates-{region}"
        pack_path = out_dir / "packs" / f"{pack_id}-{cycle.cycle}.pack"
        build_plates(region_records, pdf_dir, pack_path, cycle=cycle.cycle,
                    fix_index=fix_index, log=log)
        meta = PackMeta(id=pack_id, kind="plates", cycle=cycle.cycle,
                        effective=cycle.effective.isoformat(),
                        expires=cycle.expires.isoformat(),
                        attribution=attribution, license=license, license_url=license_url)
        packmeta.embed_sqlite(pack_path, meta)
        url = f"{url_base.rstrip('/')}/{pack_path.name}"
        entry = PackEntry.from_pack(pack_path, meta, url=url, regions=[region])
        packs.append(PlatePack(region, pack_path, entry, len(region_records)))
        log(f"  {region}: {len(region_records)} record(s) -> {pack_path.name} "
            f"({entry.bytes:,} B, sha {entry.sha256[:12]}...)")
    return packs


def fetch_plate_pdfs(pdf_names: list[str], dest_dir: str | Path, *, cycle: Cycle,
                     downloader=None, jobs: int = 1, tries: int = FETCH_TRIES,
                     sleep=time.sleep, log=print) -> Path:
    """Download every named PDF into ``dest_dir`` (skip-if-present, like
    every other fetch step in this pipeline), ``jobs`` at a time. A PDF that
    fails is tried again, ``tries`` times in all, before the build fails:
    one dropped connection in thousands of requests must not cost a cycle."""
    from . import fetch as _fetch
    downloader = downloader or _fetch.download
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    todo = [n for n in pdf_names if not (dest_dir / n).exists()]
    if len(todo) < len(pdf_names):
        log(f"  {len(pdf_names) - len(todo)} of {len(pdf_names)} PDF(s) already fetched")

    def one(name):
        url = plate_pdf_url(cycle, name)
        for attempt in range(1, tries + 1):
            try:
                downloader(url, dest_dir / name)
                return
            except Exception as e:
                if attempt == tries:
                    raise RuntimeError(f"fetch {url}: {e} ({tries} tries)") from e
                log(f"  fetch {url}: {e}; trying again")
                sleep(10 * 2 ** (attempt - 1))

    if jobs <= 1:
        for name in todo:
            log(f"  fetch {plate_pdf_url(cycle, name)}")
            one(name)
        return dest_dir
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        for i, _ in enumerate(pool.map(one, todo), 1):
            if i % 500 == 0 or i == len(todo):
                log(f"  fetched {i} of {len(todo)} PDF(s)")
    return dest_dir


def metafile_path(work_dir: str | Path, cycle: Cycle) -> Path:
    return Path(work_dir) / f"d-tpp_Metafile_{cycle.cycle}.xml"


def sources(work_dir: str | Path, cycle: Cycle) -> list[dict]:
    """The test record's ``sources[]`` (PACK-004): the metafile this build
    read. Each PDF's own sha256 is in the pack's ``plate_files``."""
    path = metafile_path(work_dir, cycle)
    return [{"name": f"FAA d-TPP metafile {cycle.cycle}", "edition": cycle.cycle,
             "url": metafile_url(cycle), "sha256": signing.sha256_file(path)}]


def run(*, out_dir: str | Path, cycle: Cycle, url_base: str, work_dir: str | Path,
       only_regions: list[str] | None = None, procedures_db: str | Path | None = None,
       ourairports_rows: list[dict] | None = None, ourairports_cache_dir: str | Path | None = None,
       downloader=None, jobs: int = 1, log=print) -> list[PlatePack]:
    """The real, network-touching entry point ``packtool make-plates`` drives.

    Skip-if-present at every fetch step (metafile, each PDF), like the rest
    of this pipeline -- a pre-populated ``work_dir`` (tests; a resumed
    partial run) never re-fetches what is already there.
    """
    from . import fetch as _fetch

    work_dir = Path(work_dir)
    meta_path = metafile_path(work_dir, cycle)
    if not meta_path.exists():
        log(f"fetch {metafile_url(cycle)}")
        (downloader or _fetch.download)(metafile_url(cycle), meta_path)
    records = parse_metafile(meta_path)
    log(f"parsed {len(records)} plate record(s), "
        f"{len(distinct_pdf_names(records))} distinct PDF(s)")

    if ourairports_rows is None:
        from . import ourairports
        ourairports_rows, _runways = ourairports.fetch_csvs(cache_dir=ourairports_cache_dir)
    region_map = airport_region_map(ourairports_rows, load_regions(), only_regions=only_regions)

    wanted = [r for r in records
             if region_map.get(r.icao_ident) or region_map.get(r.apt_ident)]
    pdf_dir = work_dir / "pdfs"
    fetch_plate_pdfs(distinct_pdf_names(wanted), pdf_dir, cycle=cycle,
                     downloader=downloader, jobs=jobs, log=log)

    fix_index = load_fix_index(procedures_db) if procedures_db else None

    return make_plate_packs(records=wanted, region_map=region_map, pdf_dir=pdf_dir,
                            out_dir=out_dir, cycle=cycle, url_base=url_base,
                            fix_index=fix_index, log=log)


def update_manifest(store, secret, packs: list[PlatePack], *, generated: str, sign, log=print,
                    gate=None) -> Manifest:
    """Gate, upsert plate entries into the manifest in ``store`` and re-sign.
    The gate runs the plates catalogue (PLT-001, PLT-002, ACC-001 through
    pyEfis's plate reader; PLATEPUB1) on each pack first."""
    from .publish import publish
    return publish(store, secret, [(p.entry, p.path) for p in packs],
                   generated=generated, sign=sign, comment=f"plates {generated}", log=log,
                   gate=gate)


def prune_expired(store, secret, *, today: _dt.date, generated: str, sign,
                  keep: int = KEEP_CYCLES, log=print) -> list[tuple[str, str]]:
    """Drop every plates entry that has expired and is not one of its id's
    ``keep`` newest cycles from the live manifest, re-sign it, then delete
    those packs from the bucket. Returns the ``(id, cycle)`` pairs removed.

    A region pack is gigabytes and a new one lands every 28 days, so without
    this the bucket grows by a whole national set a cycle. An entry still in
    effect, or not yet in effect, is never touched: a device pulls only the
    entry ``Manifest.select`` picks for today, or the staged next one. The
    pack objects are deleted only after the manifest naming them is gone,
    so no signed manifest ever lists a pack the bucket no longer serves.
    The test records under ``reports/`` stay."""
    from .publish import commit
    removed: list[tuple[str, str, str]] = []

    def edit(live, previous):
        removed.clear()
        if live is None:
            return None
        by_id: dict[str, list[PackEntry]] = {}
        for p in live.packs:
            if p.kind == "plates":
                by_id.setdefault(p.id, []).append(p)
        for entries in by_id.values():
            entries.sort(key=_rank)
            for p in entries[:-keep] if keep else entries:
                if p.expires and _dt.date.fromisoformat(p.expires) <= today:
                    removed.append((p.id, p.cycle, p.url))
        if not removed:
            return None
        for pack_id, cycle, _url in removed:
            live.remove(pack_id, cycle)
        live.generated = generated
        return live

    commit(store, secret, edit, sign=sign, log=log,
           comment=f"plates: pruned {len(removed)} expired pack(s) {generated}")
    for pack_id, cycle, url in removed:
        key = f"packs/{url.rsplit('/', 1)[1]}"
        store.delete(key)
        log(f"  pruned {pack_id} {cycle}: manifest entry and {key}")
    if not removed:
        log("plates: no expired pack to prune")
    return [(i, c) for i, c, _u in removed]


def _rank(p: PackEntry):
    from .manifest import _rank_key
    return _rank_key(p)


def sign_test_catalog(packs: list[PlatePack], cycle: Cycle, out_dir: str | Path,
                      *, generated: str | None = None) -> list[Path]:
    """Write ``plates-test-catalog.json``, its ``.minisig`` and the
    ``minisign.pub`` that verifies it, signed with a key made for this one
    build and then discarded. Not a manifest: a different name, a different
    shape and a key no device trusts (as ``make_charts.sign_test_catalog``)."""
    secret, pub = signing.generate_keypair("plates test build, throwaway key")
    generated = generated or _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    catalog = {"what": "plates test build (PLATEPUB1); not a manifest, never published",
               "generated": generated, "cycle": cycle.cycle,
               "effective": cycle.effective.isoformat(), "expires": cycle.expires.isoformat(),
               "packs": [{"id": p.entry.id, "region": p.region, "file": p.path.name,
                          "bytes": p.entry.bytes, "sha256": p.entry.sha256,
                          "records": p.record_count} for p in packs]}
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    cat = out / "plates-test-catalog.json"
    data = (json.dumps(catalog, indent=1, sort_keys=True) + "\n").encode()
    cat.write_bytes(data)
    sig = cat.with_name(cat.name + ".minisig")
    sig.write_text(signing.sign(data, secret), encoding="ascii")
    pubf = out / "minisign.pub"
    pubf.write_text(pub, encoding="ascii")
    signing.verify(data, sig.read_text(encoding="ascii"), pub)
    return [cat, sig, pubf]


def plates_test_key(cycle_tag: str, label: str, name: str) -> str:
    """The R2 key for one test-build file, always under :data:`TEST_PREFIX`."""
    for part in (cycle_tag, label, name):
        if not part or "/" in part or part.startswith("."):
            raise ValueError(f"bad test-build key part {part!r}")
    return f"{TEST_PREFIX}{cycle_tag}/{label}/{name}"


def upload_test(store, packs: list[PlatePack], catalog: list[Path], cycle_tag: str,
                label: str, *, log=print) -> list[str]:
    """Upload a test build under :data:`TEST_PREFIX` only."""
    keys = []
    for path in [p.path for p in packs] + list(catalog):
        key = plates_test_key(cycle_tag, label, path.name)
        store.put_file(key, path)
        keys.append(key)
        log(f"  uploaded {key}")
    return keys
