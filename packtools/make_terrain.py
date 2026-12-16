# SPDX-License-Identifier: Apache-2.0
"""Build terrain packs from an HGT tile tree, grouped by region.

Terrain is the bulk/static data shape: huge, ~never changes, edition-tagged
(never "expires"). Unlike the cyclical navdata pipeline this is run manually
on a workstation (or the Pi) that already holds the HGT tiles — see
docs/data_manager_implementation.md (terrain.yml is dispatch-only).

Each region becomes one zip pack of HGT files laid out as ``<NSdir>/<name>.hgt``
(e.g. ``N32/N32W097.hgt``) plus a ``pack_meta.json`` — the exact tree the
pyEfis SVS reads. Tiles are assigned to regions by their SW corner. A tile
that falls in two regions is written into both packs (identical content;
the Pi unions them into one tile tree).
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import shutil
import zipfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from . import packmeta
from .manifest import Manifest, PackEntry
from .packmeta import PackMeta
from .regions import Region, load_regions, ocean_tiles, regions_for_tile, tile_sw_corner
from .sources import COPERNICUS_DEM_LICENSE, COPERNICUS_DEM_LICENSE_URL

DEFAULT_ATTRIBUTION = "Copernicus GLO-30 (redistribution permitted)"

# Origin label for terrain test records (PACK-003). report.ORIGIN_BY_KIND has
# no terrain default, so make-terrain supplies this one. Copernicus GLO-30 is
# EU government-programme data with a documented production process and a
# stated accuracy, but it is not FAA-originated, so it is not "federal"
# (do200b_applicability.md section 5). Bill's ruling on AER-5978 (2026-11-18)
# added "agency" for it, superseding "federal" from AER-4101.
TERRAIN_ORIGIN = "agency"

# Deepest mip-pyramid level a pack may carry. Coarse tiles ride in
# .mip/<L>/<NSdir>/<name>.hgt (terrain_mip_pyramid.md); the renderer's get_mip()
# reads them. Keep in sync with pyEfis tools/build_terrain_mips.py MAX_LEVEL and
# the terrain.py mip clamp.
MIP_LEVELS = 6


def find_tiles(src_root: str | Path) -> dict[str, Path]:
    """Map TILE_NAME (e.g. ``N32W097``) -> path for every native .hgt under src.

    The coarse ``.mip/`` pyramid tree is skipped -- those tiles ride along in
    each region pack (see ``build_region_pack``) but are not native tiles."""
    src = Path(src_root)
    out: dict[str, Path] = {}
    for p in src.rglob("*.hgt"):
        if ".mip" in p.parts:
            continue
        out[p.stem.upper()] = p
    return out


def _ns_dir(name: str) -> str:
    lat, _lon = tile_sw_corner(name)
    return f"{'N' if lat >= 0 else 'S'}{abs(lat):02d}"


def _write_wmask_sibling(z: zipfile.ZipFile, hgt_path: Path, hgt_arcname: str) -> None:
    """Ride a ``.wmask`` water-mask bitmask into the pack next to its ``.hgt``
    sibling, if pyEfis' ``build_water_masks.py`` (MP10a) has produced one --
    same directory, same basename, pure path convention like the mip pyramid.
    Absent is a permanently supported state: an edition built before the mask
    channel existed, or a level the builder didn't cover, just has no file and
    the reader falls back to the polygon path (docs/terrain.md § Water mask)."""
    sib = _wmask_sibling(hgt_path, hgt_arcname)
    if sib:
        z.write(*sib)


def _wmask_sibling(hgt_path: Path, hgt_arcname: str) -> tuple[Path, str] | None:
    """``(path, arcname)`` of the ``.wmask`` beside ``hgt_path``, if one exists."""
    wmask = hgt_path.with_suffix(".wmask")
    if wmask.is_file():
        return wmask, hgt_arcname[: -len(".hgt")] + ".wmask"
    return None


def missing_wmask_members(pack_path: str | Path) -> list[str]:
    """The ``.hgt`` members of a built pack that pyEfis ``build_water_masks.py``
    covers -- mip levels ``.mip/<L>/...`` (L >= 1) and ``.mip/mosaic/L*`` --
    but that carry no ``.wmask`` sibling. Native (L0) tiles are not masked by
    that tool, so they are never reported.

    Packaging itself treats an absent mask as supported (see
    ``_write_wmask_sibling``); this is the opt-in publish gate for an edition
    that is *meant* to carry masks (``make-terrain --require-wmask``), so a
    mask build that silently produced nothing cannot ship as a maskless
    signed edition (AER-2287)."""
    with zipfile.ZipFile(pack_path) as z:
        names = set(z.namelist())
    return sorted(n for n in names
                  if n.startswith(".mip/") and n.endswith(".hgt")
                  and not n.startswith(".mip/0/")
                  and n[: -len(".hgt")] + ".wmask" not in names)


def _bbox(names: list[str]) -> list[int]:
    corners = [tile_sw_corner(n) for n in names]
    lats = [c[0] for c in corners]
    lons = [c[1] for c in corners]
    # each tile spans 1 degree from its SW corner
    return [min(lats), min(lons), max(lats) + 1, max(lons) + 1]


@dataclass
class TerrainPack:
    region: str
    path: Path
    entry: PackEntry
    tile_count: int


def _region_members(tiles: list[tuple[str, Path]]):
    """Yield ``(source path, arcname)`` for every file a region pack carries,
    in the order the pack writes them: each native tile, its ``.wmask``, then
    its mip pyramid tiles and their masks.

    Ride the pre-built mip pyramid if present (pure path convention -- no
    manifest/pack_meta change): coarse .mip/<L>/<NSdir>/<name>.hgt tiles unzip
    into the tile tree and the renderer's get_mip() reads them. Absent (no
    pyramid built) -> a native-only pack, unchanged. Build the pyramid first
    with pyEfis tools/build_terrain_mips.py."""
    def with_mask(src: Path, arcname: str):
        yield src, arcname
        sib = _wmask_sibling(src, arcname)     # see _write_wmask_sibling
        if sib:
            yield sib

    for name, src in sorted(tiles):
        ns = _ns_dir(name)
        yield from with_mask(src, f"{ns}/{name}.hgt")
        mip_root = src.parent.parent / ".mip"
        for level in range(1, MIP_LEVELS + 1):
            mp = mip_root / str(level) / ns / f"{name}.hgt"
            if mp.is_file():
                yield from with_mask(mp, f".mip/{level}/{ns}/{name}.hgt")


def region_source_bytes(tiles: list[tuple[str, Path]]) -> int:
    """Bytes of every file a region pack carries: the stored (uncompressed)
    size of the pack, so an upper bound on the DEFLATE pack it builds. Only
    an estimate: a file it cannot stat counts 0 and fails that region's
    build, where it is reported, instead of the whole run here."""
    total = 0
    for src, _ in _region_members(tiles):
        try:
            total += src.stat().st_size
        except OSError:
            pass
    return total


def build_region_pack(region: str, tiles: list[tuple[str, Path]], *,
                      out_dir: Path, edition: str, url_base: str,
                      attribution: str = DEFAULT_ATTRIBUTION,
                      compress: bool = True,
                      ocean: list[str] | None = None) -> TerrainPack:
    """Zip one region's HGT tiles into a signed-able pack with pack_meta.

    ``ocean`` is the region's Copernicus ocean cells (:func:`ocean_tiles`),
    carried in pack_meta so the device can record them; a tile the pack
    carries is never listed, whatever the list says.

    The pack is written under a ``.part`` name and renamed into place only
    once it is complete, so a ``.pack`` file in ``out_dir/packs`` is always a
    finished build: a failed or killed build leaves no pack to upload."""
    out_dir = Path(out_dir)
    (out_dir / "packs").mkdir(parents=True, exist_ok=True)
    pack_id = f"terrain-{region}"
    pack_path = out_dir / "packs" / f"{pack_id}-{edition}.pack"
    part = pack_path.with_name(pack_path.name + ".part")
    mode = zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED

    try:
        with zipfile.ZipFile(part, "w", mode) as z:
            for src, arcname in _region_members(tiles):
                z.write(src, arcname)

        if ocean is not None:
            carried = {n for n, _ in tiles}
            ocean = sorted(set(ocean) - carried)
        meta = PackMeta(id=pack_id, kind="terrain", cycle=edition, attribution=attribution,
                        license=COPERNICUS_DEM_LICENSE, license_url=COPERNICUS_DEM_LICENSE_URL,
                        ocean_tiles=ocean)
        packmeta.embed_zip(part, meta)   # adds pack_meta.json into the zip
        part.replace(pack_path)
    finally:
        part.unlink(missing_ok=True)

    entry = PackEntry.from_pack(
        pack_path, meta, url=f"{url_base.rstrip('/')}/{pack_path.name}",
        regions=[region], tiles_bbox=_bbox([n for n, _ in tiles]))
    return TerrainPack(region, pack_path, entry, len(tiles))


# The coarse MOSAIC is a single whole-extent stitch (one file per mip level,
# from pyEfis tools/build_terrain_mosaic.py). It is packaged apart from the
# region packs because it cannot ride inside them: the mosaic is one array over
# the whole extent, but devices union *arbitrary* region subsets, and per-region
# mosaic pieces don't stitch back into one file on-device. So the national
# mosaic is its own pack, tagged with the synthetic region ``mosaic`` -- a device
# opts in with ``packs: [terrain-mosaic]`` (an explicit id is always tracked).
MOSAIC_PACK_ID = "terrain-mosaic"
MOSAIC_REGION = "mosaic"


def _mosaic_bbox(hgt_files: list[Path]) -> list[int]:
    """[min_lat, min_lon, max_lat, max_lon] from a mosaic level's JSON sidecar
    (``lat_n``/``lon_w`` north-west origin + ``rows``/``cols``/``spd``). Every
    level shares the extent, so the first readable sidecar suffices."""
    for hgt in hgt_files:
        mj = hgt.with_suffix(".json")
        if not mj.is_file():
            continue
        d = json.loads(mj.read_text())
        spd = d["spd"]
        lat_n, lon_w = d["lat_n"], d["lon_w"]
        lat_s = lat_n - (d["rows"] - 1) / spd
        lon_e = lon_w + (d["cols"] - 1) / spd
        return [int(round(lat_s)), int(lon_w), int(lat_n), int(round(lon_e))]
    return []


def build_mosaic_pack(src_root: str | Path, *, out_dir: str | Path,
                      edition: str, url_base: str,
                      attribution: str = DEFAULT_ATTRIBUTION,
                      compress: bool = True) -> TerrainPack | None:
    """Package the pre-built coarse terrain mosaic into one signed-able pack.

    Ships only ``<src_root>/.mip/mosaic/L*.{hgt,json}`` (built by pyEfis
    ``tools/build_terrain_mosaic.py``), which the renderer's
    ``TileCache.get_mosaic()`` reads for constant-time wide-range zoom. Unpacks
    on-device straight into ``terrain/tiles/.mip/mosaic/`` -- no renderer change.

    Returns ``None`` if no mosaic has been built yet (the stitch step was not
    run), so a caller can skip it cleanly."""
    src = Path(src_root)
    mos_dir = src / ".mip" / "mosaic"
    hgts = sorted(mos_dir.glob("L*.hgt")) if mos_dir.is_dir() else []
    if not hgts:
        return None
    out_dir = Path(out_dir)
    (out_dir / "packs").mkdir(parents=True, exist_ok=True)
    pack_path = out_dir / "packs" / f"{MOSAIC_PACK_ID}-{edition}.pack"
    mode = zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED

    with zipfile.ZipFile(pack_path, "w", mode) as z:
        for hgt in hgts:
            arcname = f".mip/mosaic/{hgt.name}"
            z.write(hgt, arcname)
            meta_json = hgt.with_suffix(".json")   # get_mosaic needs the sidecar
            if meta_json.is_file():
                z.write(meta_json, f".mip/mosaic/{meta_json.name}")
            _write_wmask_sibling(z, hgt, arcname)

    meta = PackMeta(id=MOSAIC_PACK_ID, kind="terrain", cycle=edition,
                    attribution=attribution,
                    license=COPERNICUS_DEM_LICENSE, license_url=COPERNICUS_DEM_LICENSE_URL)
    packmeta.embed_zip(pack_path, meta)

    entry = PackEntry.from_pack(
        pack_path, meta, url=f"{url_base.rstrip('/')}/{pack_path.name}",
        regions=[MOSAIC_REGION], tiles_bbox=_mosaic_bbox(hgts))
    return TerrainPack(MOSAIC_REGION, pack_path, entry, len(hgts))


class TerrainBuildError(RuntimeError):
    """One or more region packs failed to build. The others were built (and
    handed to ``on_pack``); ``failed`` maps region key -> the exception."""

    def __init__(self, failed: dict[str, BaseException]):
        self.failed = failed
        super().__init__("region pack build failed: " + ", ".join(
            f"{r} ({type(e).__name__}: {e})" for r, e in sorted(failed.items())))


def default_jobs(region_bytes: dict[str, int], out_dir: str | Path,
                 cpus: int | None = None) -> int:
    """``-j 0``: one build per core, at most one per region, and no more than
    the scratch space under ``out_dir`` holds at once, counting each build as
    the stored size of the largest region (an upper bound on its pack). Never
    below 1: a full disk fails the build as it always did."""
    if cpus is None:
        cpus = (len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity")
                else os.cpu_count() or 1)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(out).free
    largest = max(region_bytes.values(), default=0)
    fit = free // largest if largest else cpus
    return max(1, min(cpus, len(region_bytes), fit))


def make_terrain_packs(*, src_root: str | Path, out_dir: str | Path,
                       edition: str, url_base: str,
                       regions_path: str | Path | None = None,
                       only_regions: list[str] | None = None,
                       attribution: str = DEFAULT_ATTRIBUTION,
                       compress: bool = True, jobs: int = 1,
                       on_pack=None, log=print) -> list[TerrainPack]:
    """Build a terrain pack per region from the HGT tree under ``src_root``.

    Regions are independent, so with ``jobs`` > 1 they build in that many
    worker processes at once, largest region first (each pack is one
    single-core DEFLATE loop; TERRPAR1). ``jobs`` 0 picks
    :func:`default_jobs`. A pack's content does not depend on ``jobs``.

    ``on_pack(tp)`` runs in this process as each pack finishes, one call at a
    time, while the other builds carry on: the hook for a serial gate and
    upload. A region that fails to build does not stop the others; once all
    have run, :class:`TerrainBuildError` names the failures. Returns the
    packs in region order."""
    regions = load_regions(regions_path)
    tiles = find_tiles(src_root)
    log(f"found {len(tiles)} HGT tiles under {src_root}")

    by_region: dict[str, list[tuple[str, Path]]] = {}
    for name, path in tiles.items():
        for rkey in regions_for_tile(name, regions):
            if only_regions and rkey not in only_regions:
                continue
            by_region.setdefault(rkey, []).append((name, path))
    if not by_region:
        log("no tiles matched any region (check regions.yaml / --only)")
        return []

    kwargs = dict(out_dir=out_dir, edition=edition, url_base=url_base,
                  attribution=attribution, compress=compress)
    ocean: dict[str, list[str] | None] = {}
    for rkey in by_region:
        ocean[rkey] = ocean_tiles(regions[rkey])
        if ocean[rkey] is None:
            log(f"  {rkey}: the GLO-30 tile list does not cover this bbox; "
                "the pack carries no ocean tile list")
    packs: dict[str, TerrainPack] = {}
    failed: dict[str, BaseException] = {}

    def done(region: str, tp: TerrainPack) -> None:
        log(f"  {region}: {tp.tile_count} tiles -> {tp.path.name} "
            f"({tp.entry.bytes:,} B, sha {tp.entry.sha256[:12]}…)")
        packs[region] = tp
        if on_pack is not None:
            on_pack(tp)

    if jobs != 1 and len(by_region) > 1:
        sizes = {r: region_source_bytes(t) for r, t in by_region.items()}
        if jobs <= 0:
            jobs = default_jobs(sizes, out_dir)
    if jobs == 1 or len(by_region) == 1:
        for region, tile_list in sorted(by_region.items()):
            try:
                tp = build_region_pack(region, tile_list, ocean=ocean[region], **kwargs)
            except Exception as e:  # noqa: BLE001 -- reported below, others go on
                log(f"!! {region}: build failed: {type(e).__name__}: {e}")
                failed[region] = e
                continue
            done(region, tp)
    else:
        jobs = min(jobs, len(by_region))
        order = sorted(by_region, key=lambda r: (-sizes[r], r))
        log(f"building {len(order)} region packs, {jobs} at a time: "
            + ", ".join(f"{r} ({sizes[r] / 1e9:.2f} GB stored)" for r in order))
        with ProcessPoolExecutor(max_workers=jobs) as pool:
            futures = {pool.submit(build_region_pack, r, by_region[r], ocean=ocean[r], **kwargs): r
                       for r in order}
            for fut in as_completed(futures):
                region = futures[fut]
                try:
                    tp = fut.result()
                except Exception as e:  # noqa: BLE001 -- reported below, others go on
                    log(f"!! {region}: build failed: {type(e).__name__}: {e}")
                    failed[region] = e
                    continue
                done(region, tp)
    if failed:
        raise TerrainBuildError(failed)
    return [packs[r] for r in sorted(packs)]


def update_manifest(store, secret, packs: list[TerrainPack], *,
                    generated: str, sign, log=print, gate=None) -> Manifest:
    """Gate, upsert terrain entries into the manifest in ``store`` and
    re-sign. Adds terrain alongside whatever is already published (navdata,
    water). ``gate`` is a ``packtools.gate.Options`` (origin, build notes)."""
    from .publish import publish
    return publish(store, secret, [(tp.entry, tp.path) for tp in packs],
                   generated=generated, sign=sign,
                   comment=f"terrain {generated}", log=log, gate=gate)


def _now_stamp(today: _dt.date | None = None) -> str:
    d = today or _dt.date.today()
    return f"{d.isoformat()}T00:00:00Z"
