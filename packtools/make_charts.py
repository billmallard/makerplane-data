# SPDX-License-Identifier: Apache-2.0
"""FAA VFR raster charts (Sectional, TAC) -> per-region chart packs (SECT4).

The build the SECT1 brief settled (docs/vfr_sectional_spike.md §2, §3.3),
in four steps per edition:

1. **Fetch** each chart's own zip from AeroNav (``sources.vfr_chart_zip_url``),
   only the charts whose footprint touches a region being built.
2. **Crop and warp.** Each GeoTIFF is checked against the SECT3 crop table
   (``vfr_crops.check_sheet``: the crop lies inside the raster, and the raster
   is the one the crop was reviewed on). Then every tile of the chart's native
   level is filled by nearest sampling of the palette index, keeping only
   pixels inside the crop quad and outside the sheet's masks (SECT3b: an
   inset, legend panel or tint box printed inside the neatline). A masked
   pixel is transparent, so a masked TAC shows the Sectional beneath it. A tile is 640 x 640 px spanning 2^-k degrees,
   south-west corner on a multiple of 2^-k, so every tile nests in one terrain
   1-degree cell. Sectionals are native at k=2, TACs at k=3.
3. **Assemble.** Tiles from two charts that meet at a seam are composited
   (first chart in name order wins a contested pixel). Then the Sectional's
   coarse levels k=1 and k=0 are box-averaged from k=2. They are a display
   product: no coarse pixel is a hazard value (memory note, raster pyramids).
4. **Pack** one zip per ``regions.yaml`` region, cells assigned by their SW
   corner (``regions.regions_for_tile``), with ``pack_meta.json`` and a
   ``charts_index.json`` that describes the layout.

Every native tile is lossless: PNG-8 holding exactly its colours, or an RGBA
PNG where one palette cannot hold them (:func:`encode_lossless`). Layout,
measurements and the test location: docs/charts.md.

The warp is plain numpy on the SECT3 Lambert code (``vfr_crops.Lcc``), so
everything but reading a GeoTIFF runs without rasterio, and the tests need
neither it nor the network. Before a chart is tiled, its projection is
checked against PROJ's (through rasterio) at its four crop corners.

**Build checks.** A chart that fails any of these fails the build, and no pack
is written:

- the SECT3 crop check (above);
- our projection agrees with PROJ's to :data:`PROJ_TOL_PX`;
- **tile-count floor**: every native tile that lies wholly inside the crop
  and clear of its masks (by geometry alone, before any pixel is read) is
  produced and is fully opaque. A raster that reads blank, or a warp that lands in the wrong place,
  leaves interior tiles missing or holed;
- **palette**: every native tile, decoded from the bytes that ship, uses only
  colours from the palettes of the charts that drew it. Each chart and each
  edition has its own palette (the FAA re-colours entries between editions,
  brief §1.4), so this is checked per tile, not against a fixed list;
- **registration** (SECT5, :mod:`chart_registration`): per chart, where the
  native tiles draw NASR's airports against where NASR puts them. It runs
  on the composited tiles, before the coarse levels and any pack.

**Two modes.** A test build is signed with a throwaway key into
:data:`TEST_PREFIX` only (:func:`sign_test_catalog`). The production key
never signs a test build: a catalog it signed could be replayed to devices
as a newer manifest. :func:`publish_packs` is the production publish
(SECT6, ``charts`` is in ``packmeta.KIND_RECORDS``): each region pack goes
through the publish gate and is signed into the live manifest.
"""

from __future__ import annotations

import datetime as _dt
import io
import json
import math
import multiprocessing as mp
import os
import shutil
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import packmeta, signing
from .cycles import Cycle
from .manifest import PackEntry
from .regions import Region, load_regions, regions_for_tile, tile_sw_corner
from .sources import SOURCES, vfr_chart_zip_url
from .vfr_crops import Crop, CropTable, RasterInfo, check_sheet

#: Tile edge, pixels. 640 puts the Sectional (42.3 m) at k=2 and the TAC
#: (21.2 m) at k=3 (brief §2.2).
TILE = 640

#: The pack kind the builder labels its packs with (``packmeta.KIND_RECORDS``).
KIND = "charts"

_SOURCE = SOURCES["charts-vfr"]
ATTRIBUTION = _SOURCE.attribution
LICENSE = _SOURCE.license
LICENSE_URL = "https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/vfr/"

#: Directory each product's tiles live under in a pack, and its native level.
TIER = {"sectional": "sec", "tac": "tac"}
NATIVE_K = {"sectional": 2, "tac": 3}
#: Coarse levels box-averaged from the Sectional's native level. The TAC
#: ships at k=3 only: the Sectional covers k=2 and below (brief §2.2).
SEC_COARSE = (1, 0)

#: The only place a test build is uploaded (``R2`` key prefix). Production
#: ids and the live manifest are SECT6's.
TEST_PREFIX = "test-fixtures/charts/"

#: Largest disagreement, in source pixels, allowed between our Lambert and
#: PROJ's at a chart's crop corners.
PROJ_TOL_PX = 0.01

#: An interior tile must sit at least this many source pixels inside every
#: crop edge (and the raster), so a tile on the edge is never counted.
INTERIOR_MARGIN_PX = 2.0


#: Fetches of a pinned zip before a build refuses it (CHTPIN1). The FAA's
#: CDN has served two different files at one URL within minutes.
PIN_ATTEMPTS = 3


class ChartsBuildError(RuntimeError):
    """One or more build checks failed. ``problems`` lists every one."""

    def __init__(self, problems: list[str], report: dict | None = None):
        self.problems = problems
        #: The build report as far as it got, when a check after the first
        #: step fails (the registration measurements, SECT5).
        self.report = report
        super().__init__(f"{len(problems)} chart build problem(s):\n  " + "\n  ".join(problems))


# --------------------------------------------------------------------------
# the tile grid


def cell_name(lat: int, lon: int) -> str:
    """Terrain cell name for a SW corner: ``(39, -105)`` -> ``N39W105``."""
    return f"{'N' if lat >= 0 else 'S'}{abs(lat):02d}{'E' if lon >= 0 else 'W'}{abs(lon):03d}"


@dataclass(frozen=True, order=True)
class TileKey:
    """One tile: ``tier`` ("sec"/"tac"), level ``k``, and its global row and
    column ``ty``/``tx``, so it spans ``[ty, ty+1) * 2^-k`` degrees of
    latitude and ``[tx, tx+1) * 2^-k`` of longitude."""
    tier: str
    k: int
    ty: int
    tx: int

    @property
    def span(self) -> float:
        return 2.0 ** -self.k

    @property
    def sw(self) -> tuple[float, float]:
        return self.ty * self.span, self.tx * self.span

    @property
    def cell(self) -> str:
        n = 1 << self.k
        return cell_name(self.ty // n, self.tx // n)

    @property
    def member(self) -> str:
        """Path inside a pack: ``<tier>/k<k>/<cell>/<i>_<j>.png``, where ``i``
        counts tile rows north from the cell's south edge and ``j`` columns
        east from its west edge."""
        n = 1 << self.k
        return f"{self.tier}/k{self.k}/{self.cell}/{self.ty % n}_{self.tx % n}.png"

    @classmethod
    def from_member(cls, member: str) -> "TileKey":
        tier, k, cell, ij = member.removesuffix(".png").split("/")
        k = int(k[1:])
        lat = int(cell[1:3]) * (1 if cell[0] == "N" else -1)
        lon = int(cell[4:7]) * (1 if cell[3] == "E" else -1)
        i, j = (int(v) for v in ij.split("_"))
        n = 1 << k
        return cls(tier, k, lat * n + i, lon * n + j)


# --------------------------------------------------------------------------
# geometry: where one chart's tiles are, and which of its pixels each takes


def lcc_forward_grid(raster: RasterInfo, lats: np.ndarray, lons: np.ndarray):
    """Project a lat/lon grid (``lats`` per row, ``lons`` per column) to
    ``raster``'s pixel-edge ``(col, row)``, two ``len(lats) x len(lons)``
    arrays. The array form of ``RasterInfo.latlon_to_pixel``."""
    lcc = raster.lcc
    e, n, af, rho0 = lcc.constants()
    phi = np.radians(lats)
    s = e * np.sin(phi)
    t = np.tan(np.pi / 4 - phi / 2) / ((1 - s) / (1 + s)) ** (e / 2)
    rho = (af * t ** n)[:, None]
    theta = (n * np.radians((lons - lcc.lon_0 + 180.0) % 360.0 - 180.0))[None, :]
    x = lcc.x_0 + rho * np.sin(theta)
    y = lcc.y_0 + rho0 - rho * np.cos(theta)
    t0, t1, t2, t3, t4, t5 = raster.transform
    det = t1 * t5 - t2 * t4
    dx, dy = x - t0, y - t3
    return (t5 * dx - t2 * dy) / det, (-t4 * dx + t1 * dy) / det


def tile_pixels(raster: RasterInfo, key: TileKey):
    """Source ``(col, row)`` of each of ``key``'s pixel centres (row 0 north)."""
    lat0, lon0 = key.sw
    step = key.span / TILE
    centres = (np.arange(TILE) + 0.5) * step
    return lcc_forward_grid(raster, lat0 + key.span - centres, lon0 + centres)


def edge_distance(quad, cols, rows):
    """Signed distance, in pixels, from each point to the nearest edge of the
    convex ``quad`` (``CORNERS`` order, clockwise on the page): positive inside."""
    out = None
    for i in range(4):
        (ax, ay), (bx, by) = quad[i], quad[(i + 1) % 4]
        d = ((bx - ax) * (rows - ay) - (by - ay) * (cols - ax)) / math.hypot(bx - ax, by - ay)
        out = d if out is None else np.minimum(out, d)
    return out


def warp_tile(index: np.ndarray, raster: RasterInfo, quad, key: TileKey, masks=()):
    """``(idx, mask)`` for one tile: the source palette index nearest each
    pixel centre, and which pixels lie inside the crop and outside every one
    of ``masks`` (``vfr_crops.Mask``). ``None`` if none do."""
    cols, rows = tile_pixels(raster, key)
    c = np.floor(cols).astype(np.int64)
    r = np.floor(rows).astype(np.int64)
    mask = ((c >= 0) & (c < raster.width) & (r >= 0) & (r < raster.height)
            & (edge_distance(quad, cols, rows) >= 0))
    for m in masks:
        mask &= ~((c >= m.col0) & (c < m.col1) & (r >= m.row0) & (r < m.row1))
    if not mask.any():
        return None
    idx = np.zeros((TILE, TILE), np.uint8)
    idx[mask] = index[r[mask], c[mask]]
    return idx, mask


def footprint(crop: Crop) -> tuple[float, float, float, float]:
    """``(south, west, north, east)`` degrees enclosing ``crop``. Its edges are
    straight in the chart's projection, so curved in lat/lon: each is sampled."""
    quad = crop.pixel_quad(crop.raster)
    lats, lons = [], []
    for i in range(4):
        (ax, ay), (bx, by) = quad[i], quad[(i + 1) % 4]
        for f in np.linspace(0.0, 1.0, 65):
            lat, lon = crop.raster.pixel_to_latlon(ax + f * (bx - ax), ay + f * (by - ay))
            lats.append(lat)
            lons.append(lon)
    return min(lats), min(lons), max(lats), max(lons)


def candidate_tiles(crop: Crop) -> list[TileKey]:
    """Every native tile the crop's footprint touches (some may be empty)."""
    k = NATIVE_K[crop.product]
    n = 1 << k
    s, w, nn, e = footprint(crop)
    return [TileKey(TIER[crop.product], k, ty, tx)
            for ty in range(math.floor(s * n), math.ceil(nn * n))
            for tx in range(math.floor(w * n), math.ceil(e * n))]


def interior_tiles(crop: Crop, keys: list[TileKey]) -> set[TileKey]:
    """The tile-count floor: tiles whose whole border lies at least
    :data:`INTERIOR_MARGIN_PX` inside the crop and the raster, and whose
    pixel extent stays that far clear of every mask. Geometry only."""
    raster = crop.raster
    quad = crop.pixel_quad(raster)
    m = INTERIOR_MARGIN_PX
    f = np.linspace(0.0, 1.0, 17)
    out = set()
    for key in keys:
        (lat0, lon0), sp = key.sw, key.span
        we = lcc_forward_grid(raster, lat0 + f * sp, np.array([lon0, lon0 + sp]))
        sn = lcc_forward_grid(raster, np.array([lat0, lat0 + sp]), lon0 + f * sp)
        cols = np.concatenate([we[0].ravel(), sn[0].ravel()])
        rows = np.concatenate([we[1].ravel(), sn[1].ravel()])
        if (edge_distance(quad, cols, rows).min() >= m and cols.min() >= m and rows.min() >= m
                and cols.max() <= raster.width - m and rows.max() <= raster.height - m
                and not any(cols.max() > k.col0 - m and cols.min() < k.col1 + m
                            and rows.max() > k.row0 - m and rows.min() < k.row1 + m
                            for k in crop.masks)):
            out.add(key)
    return out


# --------------------------------------------------------------------------
# PNG-8, lossless


def lut24(colormap: dict) -> np.ndarray:
    """A rasterio colormap (``{index: (r, g, b, a)}``) as 256 packed 0xRRGGBB."""
    out = np.zeros(256, np.uint32)
    for i, rgba in colormap.items():
        r, g, b = rgba[:3]
        out[int(i)] = (int(r) << 16) | (int(g) << 8) | int(b)
    return out


def encode_png8(rgb24: np.ndarray, mask: np.ndarray) -> bytes:
    """A palette PNG holding exactly the colours of ``rgb24`` (packed
    0xRRGGBB) where ``mask``, transparent elsewhere. Lossless: raises if the
    tile needs more than 256 entries."""
    from PIL import Image

    colors = np.unique(rgb24[mask])
    opaque = bool(mask.all())
    if len(colors) > (256 if opaque else 255):
        raise ValueError(f"tile needs {len(colors)} colours, more than a PNG-8 palette holds")
    idx = np.searchsorted(colors, rgb24).astype(np.uint8)
    clear = len(colors)
    if not opaque:
        idx[~mask] = clear
    im = Image.fromarray(idx, "P")
    pal = np.zeros((256, 3), np.uint8)
    pal[:len(colors), 0] = colors >> 16
    pal[:len(colors), 1] = (colors >> 8) & 0xFF
    pal[:len(colors), 2] = colors & 0xFF
    im.putpalette(pal.ravel().tolist())
    buf = io.BytesIO()
    if opaque:
        im.save(buf, "PNG", optimize=True)
    else:
        im.save(buf, "PNG", optimize=True, transparency=clear)
    return buf.getvalue()


def encode_lossless(rgb24: np.ndarray, mask: np.ndarray) -> tuple[bytes, bool]:
    """``(png, truecolour)``: PNG-8 when the tile fits a palette, else an
    RGBA PNG, still lossless. Two kinds of tile can need the second:

    - a seam tile. Each FAA chart has its own 256-colour palette, and two
      charts share few entries (Denver and Cheyenne, edition 2026-10-29: 71
      of 256), so a tile drawn by both can hold more colours than one
      palette. Snapping one chart's colours to the other's would move some
      by up to 31 levels;
    - an edge tile of a chart that uses all 256 entries, which leaves no
      index free for transparency."""
    from PIL import Image

    try:
        return encode_png8(rgb24, mask), False
    except ValueError:
        pass
    a = np.zeros((*rgb24.shape, 4), np.uint8)
    a[..., 0], a[..., 1], a[..., 2] = rgb24 >> 16, (rgb24 >> 8) & 0xFF, rgb24 & 0xFF
    a[..., 3] = np.where(mask, 255, 0)
    buf = io.BytesIO()
    Image.fromarray(a, "RGBA").save(buf, "PNG", optimize=True)
    return buf.getvalue(), True


def encode_quantized(rgb: np.ndarray, mask: np.ndarray) -> bytes:
    """A coarse-level tile (``rgb`` H x W x 3, uint8) as PNG-8. Exact when it
    has few enough colours, else median-cut to 255 plus a transparent entry."""
    from PIL import Image

    rgb24 = ((rgb[..., 0].astype(np.uint32) << 16) | (rgb[..., 1].astype(np.uint32) << 8)
             | rgb[..., 2].astype(np.uint32))
    if len(np.unique(rgb24[mask])) <= 255:
        return encode_png8(rgb24, mask)
    fill = rgb.copy()
    fill[~mask] = rgb[mask][0]          # transparent pixels add no colour
    q = Image.fromarray(fill, "RGB").quantize(colors=255, method=Image.Quantize.MEDIANCUT,
                                              dither=Image.Dither.NONE)
    idx = np.asarray(q).copy()
    idx[~mask] = 255
    pal = (q.getpalette() or [])[:255 * 3]
    pal += [0] * (256 * 3 - len(pal))
    im = Image.fromarray(idx, "P")
    im.putpalette(pal)
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True, transparency=255)
    return buf.getvalue()


def decode_png(data: bytes) -> tuple[np.ndarray, np.ndarray]:
    """``(rgb24, mask)`` of a tile: packed 0xRRGGBB and which pixels are opaque."""
    from PIL import Image

    a = np.asarray(Image.open(io.BytesIO(data)).convert("RGBA"))
    rgb24 = ((a[..., 0].astype(np.uint32) << 16) | (a[..., 1].astype(np.uint32) << 8)
             | a[..., 2].astype(np.uint32))
    return rgb24, a[..., 3] > 0


def palette_problems(rgb24: np.ndarray, mask: np.ndarray, allowed: np.ndarray) -> int:
    """How many distinct colours in the tile are not in ``allowed``."""
    return int(np.count_nonzero(~np.isin(np.unique(rgb24[mask]), allowed)))


# --------------------------------------------------------------------------
# step 2: one chart -> its native tiles

# Worker state, set in the parent before the pool forks, so each worker
# shares the chart's index raster (one 220 MB array) copy-on-write.
_W: dict = {}


def _tile_job(key: TileKey):
    got = warp_tile(_W["index"], _W["raster"], _W["quad"], key, _W["masks"])
    if got is None:
        return key, None, 0, False
    idx, mask = got
    path = Path(_W["out"]) / key.member
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encode_lossless(_W["lut"][idx], mask)[0])
    return key, str(path), int(mask.sum()), bool(mask.all())


def _pool(jobs: int):
    return mp.get_context("fork").Pool(jobs)


def default_jobs() -> int:
    return len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1


@dataclass
class ChartTiles:
    """One chart's native tiles, written under ``out``."""
    crop: Crop
    palette: np.ndarray                     # packed 0xRRGGBB, the chart's 256 entries
    tiles: dict[TileKey, Path] = field(default_factory=dict)
    floor: int = 0
    covered_px: int = 0
    seconds: float = 0.0
    problems: list[str] = field(default_factory=list)


def tile_chart(crop: Crop, index: np.ndarray, raster: RasterInfo, palette: np.ndarray,
               out: str | Path, *, jobs: int = 1, keep_cell=None) -> ChartTiles:
    """Warp and encode every native tile of one chart, then check its floor.
    ``index`` is the raster's palette-index band, ``palette`` its 256 colours.
    ``keep_cell(name)``, if given, limits the work (and the floor) to the
    terrain cells it accepts: a chart that only clips a region is not tiled
    whole."""
    t0 = time.monotonic()
    ct = ChartTiles(crop, palette)
    keys = [k for k in candidate_tiles(crop) if keep_cell is None or keep_cell(k.cell)]
    floor = interior_tiles(crop, keys)
    ct.floor = len(floor)
    _W.update(index=index, raster=raster, quad=crop.pixel_quad(raster), masks=crop.masks,
              lut=palette, out=str(out))
    try:
        if jobs > 1:
            with _pool(jobs) as pool:
                results = pool.map(_tile_job, keys, chunksize=2)
        else:
            results = [_tile_job(k) for k in keys]
    finally:
        _W.clear()
    full = set()
    for key, path, covered, is_full in results:
        if path is None:
            continue
        ct.tiles[key] = Path(path)
        ct.covered_px += covered
        if is_full:
            full.add(key)
    missing = sorted(floor - set(ct.tiles))
    holed = sorted((floor & set(ct.tiles)) - full)
    if missing or holed:
        ct.problems.append(
            f"{crop.file}: tile-count floor: {len(floor)} interior tiles expected, "
            f"{len(missing)} missing and {len(holed)} not fully covered "
            f"(first: {(missing or holed)[0].member})")
    ct.seconds = time.monotonic() - t0
    return ct


def read_chart(tif: str | Path):
    """``(index, palette, raster, crs)`` of one FAA GeoTIFF. Needs rasterio."""
    try:
        import rasterio
        from rasterio.enums import ColorInterp
    except ImportError as e:  # pragma: no cover - depends on the host
        raise SystemExit("make-charts needs rasterio: pip install -e .[charts]") from e
    from .vfr_crops import raster_info
    info = raster_info(tif)
    with rasterio.open(tif) as ds:
        if ds.count != 1 or ds.colorinterp[0] != ColorInterp.palette:
            raise ValueError(f"{tif}: expected one palette band, got {ds.count} band(s) "
                             f"{ds.colorinterp}")
        return ds.read(1), lut24(ds.colormap(1)), info, ds.crs


def projection_problems(crop: Crop, raster: RasterInfo, crs) -> list[str]:
    """Our Lambert against PROJ's (rasterio) at the crop's four corners."""
    from rasterio.warp import transform as warp_transform
    quad = crop.pixel_quad(raster)
    latlon = [raster.pixel_to_latlon(c, r) for c, r in quad]
    xs, ys = warp_transform("EPSG:4269", crs, [lo for _, lo in latlon], [la for la, _ in latlon])
    worst = 0.0
    for (c, r), x, y in zip(quad, xs, ys):
        pc, pr = raster.to_pixel(x, y)
        worst = max(worst, abs(pc - c), abs(pr - r))
    if worst > PROJ_TOL_PX:
        return [f"{crop.file}: our projection differs from PROJ's by {worst:.4f} px at a "
                f"crop corner (limit {PROJ_TOL_PX})"]
    return []


# --------------------------------------------------------------------------
# step 3: composite seams, check palettes, build the coarse levels


def _finish_job(args):
    """Write one final native tile into the tree and check its palette."""
    key, paths, charts, tree = args
    dest = Path(tree) / key.member
    dest.parent.mkdir(parents=True, exist_ok=True)
    if len(paths) == 1:
        data = Path(paths[0]).read_bytes()
    else:
        rgb24 = np.zeros((TILE, TILE), np.uint32)
        mask = np.zeros((TILE, TILE), bool)
        for p in paths:                     # first chart wins a contested pixel
            c, m = decode_png(Path(p).read_bytes())
            take = m & ~mask
            rgb24[take] = c[take]
            mask |= m
        data, _ = encode_lossless(rgb24, mask)
    dest.write_bytes(data)
    truecolour = data[25] != 3            # IHDR colour type: 3 is a palette
    rgb24, mask = decode_png(data)
    allowed = np.unique(np.concatenate([_W["palettes"][c] for c in charts]))
    bad = palette_problems(rgb24, mask, allowed)
    if bad:
        return key, f"{key.member}: {bad} colour(s) outside the palettes of {', '.join(charts)}", \
            truecolour, len(data)
    return key, None, truecolour, len(data)


def finish_native(charts: list[ChartTiles], tree: str | Path, *, jobs: int = 1) -> tuple[
        dict[TileKey, list[str]], list[str], dict]:
    """Write every native tile into ``tree``, compositing where charts meet,
    and run the palette check on the result. Returns ``(contributors,
    problems, stats)``; ``stats`` counts the tiles that went truecolour."""
    by_key: dict[TileKey, list[ChartTiles]] = {}
    for ct in sorted(charts, key=lambda c: (c.crop.product, c.crop.name)):
        for key in ct.tiles:
            by_key.setdefault(key, []).append(ct)
    work = [(key, [str(ct.tiles[key]) for ct in cts], [ct.crop.file for ct in cts], str(tree))
            for key, cts in sorted(by_key.items())]
    _W["palettes"] = {ct.crop.file: ct.palette for ct in charts}
    try:
        if jobs > 1:
            with _pool(jobs) as pool:
                results = pool.map(_finish_job, work, chunksize=8)
        else:
            results = [_finish_job(w) for w in work]
    finally:
        _W.clear()
    problems = [p for _, p, _, _ in results if p]
    stats = {"truecolour_tiles": sum(1 for r in results if r[2]),
             "truecolour_bytes": sum(r[3] for r in results if r[2]),
             "native_bytes": sum(r[3] for r in results)}
    return {k: [ct.crop.file for ct in cts] for k, cts in by_key.items()}, problems, stats


def _coarse_job(args):
    """Box-average one cell's Sectional k=2 tiles into its k=1 and k=0 tiles."""
    cell_lat, cell_lon, tree = args
    nat = NATIVE_K["sectional"]
    n = 1 << nat
    side = n * TILE
    rgb = np.zeros((side, side, 3), np.uint8)
    alpha = np.zeros((side, side), bool)
    for i in range(n):
        for j in range(n):
            key = TileKey("sec", nat, cell_lat * n + i, cell_lon * n + j)
            p = Path(tree) / key.member
            if not p.exists():
                continue
            c, m = decode_png(p.read_bytes())
            r0, c0 = (n - 1 - i) * TILE, j * TILE       # row 0 is north
            rgb[r0:r0 + TILE, c0:c0 + TILE] = np.stack([c >> 16, (c >> 8) & 0xFF, c & 0xFF],
                                                       -1).astype(np.uint8)
            alpha[r0:r0 + TILE, c0:c0 + TILE] = m
    written = []
    # Box sums of coverage and colour, halved one level at a time: a level's
    # sums are exactly the 2x2 sums of the level above's.
    cnt = alpha.astype(np.uint32)
    acc = rgb.astype(np.uint32) * cnt[..., None]
    level = nat
    for k in SEC_COARSE:
        while level > k:
            m = cnt.shape[0] // 2
            cnt = cnt.reshape(m, 2, m, 2).sum((1, 3))
            acc = acc.reshape(m, 2, m, 2, 3).sum((1, 3))
            level -= 1
        f = 1 << (nat - k)                    # source pixels per coarse pixel, each axis
        m = side // f
        opaque = cnt * 2 >= f * f             # at least half the block is chart
        out = np.zeros((m, m, 3), np.uint8)
        out[opaque] = np.rint(acc[opaque] / cnt[opaque][:, None]).astype(np.uint8)
        nk = 1 << k
        for i in range(nk):
            for j in range(nk):
                r0, c0 = (nk - 1 - i) * TILE, j * TILE
                tm = opaque[r0:r0 + TILE, c0:c0 + TILE]
                if not tm.any():
                    continue
                key = TileKey("sec", k, cell_lat * nk + i, cell_lon * nk + j)
                dest = Path(tree) / key.member
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(encode_quantized(out[r0:r0 + TILE, c0:c0 + TILE], tm))
                written.append(key)
    return written


def build_coarse(native: list[TileKey], tree: str | Path, *, jobs: int = 1) -> list[TileKey]:
    """The Sectional's coarse levels for every cell holding a k=2 tile."""
    n = 1 << NATIVE_K["sectional"]
    cells = sorted({(k.ty // n, k.tx // n) for k in native if k.tier == "sec"})
    work = [(la, lo, str(tree)) for la, lo in cells]
    if jobs > 1:
        with _pool(jobs) as pool:
            results = pool.map(_coarse_job, work)
    else:
        results = [_coarse_job(w) for w in work]
    return [k for r in results for k in r]


def check_registration(charts: list[ChartTiles], table: CropTable, tree: str | Path,
                       airports: str | Path | None, *, log=print) -> dict:
    """SECT5: NASR airports against the native tiles in ``tree``, per chart
    (:mod:`chart_registration`). Returns the report block; raises
    :class:`ChartsBuildError` carrying it when a chart fails the gate."""
    from . import chart_registration as reg
    if airports is None:
        log("registration: NOT RUN (no airports pack)")
        return {"not_run": "no airports pack was given"}
    t0 = time.monotonic()
    results = reg.measure(reg.tree_reader(tree), table, airports, [ct.crop.file for ct in charts])
    block = reg.report(results)
    block["airports"] = Path(airports).name
    for f, r in sorted(block["charts"].items()):
        log(f"  registration {f}: {r['found']} of {r['candidates']} found"
            + (f", median {r['median_m']} m, p90 {r['p90_m']} m" if r["found"] else ""))
    problems = reg.problems(results)
    log(f"registration: {len(results)} chart(s), {len(problems)} problem(s) "
        f"({time.monotonic() - t0:.0f} s)")
    if problems:
        raise ChartsBuildError(problems, {"registration": block})
    return block


# --------------------------------------------------------------------------
# step 4: one zip per region

_ZIP_DATE = (1980, 1, 1, 0, 0, 0)     # fixed member times: same tiles, same bytes


def pack_meta(pack_id: str, cycle: Cycle) -> dict:
    """``pack_meta.json``, from :class:`packmeta.PackMeta`, so the kind is
    checked against its record (SECT6). The pack writes it as a stored member
    with the fixed time, not through ``packmeta.embed_zip``, which deflates
    and stamps the clock: the same tiles must still give the same bytes."""
    return packmeta.PackMeta(
        id=pack_id, kind=KIND, cycle=cycle.cycle, effective=cycle.effective.isoformat(),
        expires=cycle.expires.isoformat(), attribution=ATTRIBUTION, license=LICENSE,
        license_url=LICENSE_URL).as_dict()


@dataclass
class ChartsPack:
    region: str
    pack_id: str
    path: Path
    sha256: str
    bytes: int
    counts: dict[str, int]
    charts: list[str]


def _writestr(z: zipfile.ZipFile, name: str, data: bytes) -> None:
    z.writestr(zipfile.ZipInfo(name, _ZIP_DATE), data, zipfile.ZIP_STORED)


def pack_region(region: str, keys: list[TileKey], tree: str | Path, contributors: dict,
                *, cycle: Cycle, out_dir: str | Path, cycle_tag: str | None = None) -> ChartsPack:
    """Zip ``keys`` (already in ``tree``) into ``charts-<region>``. Members are
    stored, not deflated: a PNG is compressed already. Written to ``.part``
    and renamed, so a ``.pack`` is always complete."""
    pack_id = f"charts-{region}"
    tag = cycle_tag or cycle.cycle
    out = Path(out_dir) / "packs"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{pack_id}-{tag}.pack"
    part = path.with_name(path.name + ".part")
    counts: dict[str, int] = {}
    for key in keys:
        counts[f"{key.tier}/k{key.k}"] = counts.get(f"{key.tier}/k{key.k}", 0) + 1
    charts = sorted({c for key in keys if key in contributors for c in contributors[key]})
    meta = pack_meta(pack_id, cycle)
    meta["cycle"] = tag
    index = {
        "format": "charts/1",
        "tile_px": TILE,
        "layout": "<tier>/k<k>/<cell>/<i>_<j>.png; a tile spans 2^-k degrees, i counts "
                  "rows north from the cell's south edge, j columns east from its west edge",
        "tiers": {"sec": {"native": NATIVE_K["sectional"],
                          "levels": sorted({NATIVE_K["sectional"], *SEC_COARSE})},
                  "tac": {"native": NATIVE_K["tac"], "levels": [NATIVE_K["tac"]]}},
        "edition": cycle.effective.isoformat(),
        "charts": charts,
        "tiles": dict(sorted(counts.items())),
    }
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_STORED) as z:
            for key in sorted(keys, key=lambda k: k.member):
                _writestr(z, key.member, (Path(tree) / key.member).read_bytes())
            _writestr(z, "charts_index.json", json.dumps(index, indent=1).encode())
            _writestr(z, "pack_meta.json", json.dumps(meta, indent=2).encode())
        part.replace(path)
    finally:
        part.unlink(missing_ok=True)
    return ChartsPack(region, pack_id, path, signing.sha256_file(path), path.stat().st_size,
                      dict(sorted(counts.items())), charts)


# --------------------------------------------------------------------------
# orchestration


#: Regions a build covers unless told otherwise: the source's own list, the
#: US regions. conus duplicates them, and the Canada and Mexico regions would
#: carry only the margins of US charts (brief §1.3).
DEFAULT_REGIONS = tuple(_SOURCE.regions)


def select_charts(table: CropTable, regions: dict[str, Region],
                  only_regions: list[str] | None = None,
                  only_charts: list[str] | None = None) -> dict[str, list[str]]:
    """Crop table file -> the regions its footprint touches, for every chart
    that touches one being built. ``only_charts`` matches a sheet's name or file."""
    keep = {k: r for k, r in regions.items() if not only_regions or k in only_regions}
    out = {}
    for crop in sorted(table.crops.values(), key=lambda c: (c.product, c.name)):
        if only_charts and crop.name not in only_charts and crop.file not in only_charts:
            continue
        cells = {k.cell for k in candidate_tiles(crop)}
        hits = sorted({r for c in cells for r in regions_for_tile(c, keep)})
        if hits:
            out[crop.file] = hits
    return out


def fetch_chart(cycle: Cycle, crop: Crop, work: Path, *, downloader=None, pins=None,
                log=print) -> Path:
    """Download ``crop``'s zip (once per zip) and extract its GeoTIFF.

    ``pins`` maps a zip's URL to the sha256 this build must read (CHTPIN1).
    A pinned zip that comes back as other bytes is fetched again, up to
    :data:`PIN_ATTEMPTS` times, and then refused: the same URL has served
    two different files to two jobs of one run."""
    tif = work / "tif" / crop.file
    if tif.exists():
        return tif
    zpath = work / "zip" / f"{crop.zip}.zip"
    if not zpath.exists():
        from . import fetch as _fetch
        url = vfr_chart_zip_url(cycle, crop.product, crop.zip)
        want = (pins or {}).get(url)
        for attempt in range(1, PIN_ATTEMPTS + 1):
            log(f"  fetch {url}")
            (downloader or _fetch.download)(url, zpath)
            if want is None:
                break
            got = signing.sha256_file(zpath)
            if got == want:
                break
            log(f"!! {crop.zip}.zip: sha256 {got[:12]}... is not the pinned {want[:12]}... "
                f"(fetch {attempt} of {PIN_ATTEMPTS})")
            zpath.unlink()
        else:
            raise ChartsBuildError([f"{crop.zip}.zip: the FAA served sha256 {got}, not the "
                                    f"pinned {want}, on {PIN_ATTEMPTS} fetches of {url}"])
    tif.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zpath) as z:
        names = [n for n in z.namelist() if Path(n).name == crop.file]
        if not names:
            raise ChartsBuildError([f"{crop.file}: not in {zpath.name}"])
        part = tif.with_name(tif.name + ".part")
        with z.open(names[0]) as src, open(part, "wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
        part.replace(tif)
    return tif


def source_urls(cycle: Cycle, table: CropTable, regions: dict[str, Region],
                only_regions: list[str] | None = None,
                only_charts: list[str] | None = None) -> list[str]:
    """Every zip URL a build of these regions reads, once each."""
    chosen = select_charts(table, regions, only_regions, only_charts)
    return sorted({vfr_chart_zip_url(cycle, table.crops[f].product, table.crops[f].zip)
                   for f in chosen})


def pin_sources(cycle: Cycle, *, work_dir: str | Path, table: CropTable | None = None,
                regions_path: str | Path | None = None,
                only_regions: list[str] | None = None, only_charts: list[str] | None = None,
                given: dict[str, str] | None = None, downloader=None,
                log=print) -> dict[str, str]:
    """URL -> sha256 for every zip a build of these regions reads (CHTPIN1).

    A run's plan calls this once and hands the result to every region job
    (``make-charts --pins``). ``given`` pins are taken as they stand and not
    fetched: a person holding a region to a copy another region was built
    from. Each other zip is fetched once, hashed and deleted. A given pin
    that is not a source of this build, or not a sha256, is refused, so a
    typo cannot leave a zip unpinned."""
    from . import fetch as _fetch
    from . import vfr_crops

    table = table or vfr_crops.load()
    regions = load_regions(regions_path)
    urls = source_urls(cycle, table, regions, list(only_regions or DEFAULT_REGIONS), only_charts)
    given = dict(given or {})
    problems = [f"pin {u}: not a source of this build (edition {cycle.effective}, "
                f"regions {', '.join(only_regions or DEFAULT_REGIONS)})"
                for u in sorted(set(given) - set(urls))]
    problems += [f"pin {u}: {s!r} is not a sha256" for u, s in sorted(given.items())
                 if len(s) != 64 or any(c not in "0123456789abcdef" for c in s)]
    if problems:
        raise ChartsBuildError(problems)
    work = Path(work_dir)
    pins = {}
    for url in urls:
        if url in given:
            pins[url] = given[url]
            log(f"  pin {url} {given[url][:12]}... (given)")
            continue
        zpath = work / "pin.zip"
        (downloader or _fetch.download)(url, zpath)
        pins[url] = signing.sha256_file(zpath)
        zpath.unlink()
        log(f"  pin {url} {pins[url][:12]}...")
    return pins


@dataclass
class BuildResult:
    packs: list[ChartsPack]
    report: dict


def run(*, cycle: Cycle, out_dir: str | Path, work_dir: str | Path,
        table: CropTable | None = None, regions_path: str | Path | None = None,
        only_regions: list[str] | None = None, only_charts: list[str] | None = None,
        jobs: int = 0, keep_downloads: bool = False, downloader=None, reader=None,
        projection_check=None, airports: str | Path | None = None,
        pins: dict[str, str] | None = None, log=print) -> BuildResult:
    """Build ``charts-<region>`` packs for one edition. Any failed build check
    raises :class:`ChartsBuildError` after every chart has been tried, and no
    pack is written. ``only_charts`` (a smoke build) tags the packs
    ``<cycle>-partial``, so a partial pack can never pass for a whole one.

    ``airports`` is an airports pack (NASR, ``airports-conus``) for the
    registration check (SECT5, :mod:`chart_registration`). Without it the
    check does not run and the report says so; ``packtool make-charts``
    requires it unless told to skip.

    ``pins`` (URL -> sha256, from :func:`pin_sources`) holds every zip to
    the bytes the run's plan fetched, so each region of one run builds a
    shared chart from the same copy (CHTPIN1).

    ``reader`` and ``projection_check`` stand in for :func:`read_chart` and
    :func:`projection_problems` in tests."""
    from . import vfr_crops

    table = table or vfr_crops.load()
    regions = load_regions(regions_path)
    only_regions = list(only_regions or DEFAULT_REGIONS)
    unknown = sorted(set(only_regions) - set(regions))
    if unknown:
        raise ChartsBuildError([f"unknown region(s) {unknown}; regions.yaml has {sorted(regions)}"])
    jobs = jobs if jobs > 0 else default_jobs()
    reader = reader or read_chart
    projection_check = projection_check or projection_problems
    work = Path(work_dir)
    tiles_dir = work / "chart-tiles"
    tree = work / "tree"
    for d in (tiles_dir, tree):
        shutil.rmtree(d, ignore_errors=True)

    chosen = select_charts(table, regions, only_regions, only_charts)
    if not chosen:
        raise ChartsBuildError(["no chart touches the regions being built (check --region)"])
    log(f"edition {cycle.effective} ({cycle.cycle}): {len(chosen)} chart(s) for "
        f"{', '.join(only_regions)}")

    keep = {k: r for k, r in regions.items() if k in only_regions}
    cell_memo: dict[str, bool] = {}

    def keep_cell(cell: str) -> bool:
        if cell not in cell_memo:
            cell_memo[cell] = bool(regions_for_tile(cell, keep))
        return cell_memo[cell]

    problems: list[str] = []
    charts: list[ChartTiles] = []
    per_chart: dict[str, dict] = {}
    sources: list[dict] = []
    by_zip: dict[str, list[str]] = {}
    for f in chosen:
        by_zip.setdefault(table.crops[f].zip, []).append(f)
    for zip_stem, files in by_zip.items():
        for f in files:
            crop = table.crops[f]
            try:
                tif = fetch_chart(cycle, crop, work, downloader=downloader, pins=pins, log=log)
                index, palette, raster, crs = reader(tif)
            except ChartsBuildError as e:
                problems += e.problems
                continue
            sheet = check_sheet(crop, raster) if raster is not None else [
                f"{f}: has no georeferencing in this edition"]
            sheet += projection_check(crop, raster, crs) if not sheet else []
            if sheet:
                problems += sheet
                log(f"!! {f}: {sheet[0]}")
                continue
            ct = tile_chart(crop, index, raster, palette, tiles_dir / crop.zip / crop.name,
                            jobs=jobs, keep_cell=keep_cell)
            del index
            problems += ct.problems
            charts.append(ct)
            per_chart[f] = {"product": crop.product, "regions": chosen[f], "tiles": len(ct.tiles),
                            "floor": ct.floor, "covered_px": ct.covered_px,
                            "seconds": round(ct.seconds, 1)}
            log(f"  {f}: {len(ct.tiles)} tiles (floor {ct.floor}), {ct.seconds:.0f} s")
            if not keep_downloads:
                (work / "tif" / f).unlink(missing_ok=True)
        zpath = work / "zip" / f"{zip_stem}.zip"
        if zpath.exists():
            # The test record's sources[] (PACK-004): what this build read.
            crop = table.crops[files[0]]
            sources.append({"name": f"FAA VFR {crop.product} {zip_stem}",
                            "edition": cycle.effective.isoformat(),
                            "url": vfr_chart_zip_url(cycle, crop.product, crop.zip),
                            "sha256": signing.sha256_file(zpath)})
        if not keep_downloads:
            zpath.unlink(missing_ok=True)

    report = {"edition": cycle.effective.isoformat(), "cycle": cycle.cycle,
              "charts": per_chart, "sources": sources, "problems": problems}
    if problems:
        raise ChartsBuildError(problems)

    t0 = time.monotonic()
    contributors, pal_problems, stats = finish_native(charts, tree, jobs=jobs)
    if pal_problems:
        raise ChartsBuildError(pal_problems)
    shared = sum(1 for v in contributors.values() if len(v) > 1)
    log(f"native: {len(contributors)} tiles, {stats['native_bytes']:,} B; {shared} on a seam, "
        f"composited; {stats['truecolour_tiles']} truecolour "
        f"({stats['truecolour_bytes']:,} B); palette check passed "
        f"({time.monotonic() - t0:.0f} s)")
    try:
        report["registration"] = check_registration(charts, table, tree, airports, log=log)
    except ChartsBuildError as e:
        e.report = {**report, **(e.report or {}), "problems": e.problems}
        raise
    t0 = time.monotonic()
    coarse = build_coarse(list(contributors), tree, jobs=jobs)
    log(f"coarse: {len(coarse)} tiles ({time.monotonic() - t0:.0f} s)")
    shutil.rmtree(tiles_dir, ignore_errors=True)

    every = list(contributors) + coarse
    tag = f"{cycle.cycle}-partial" if only_charts else None
    by_region: dict[str, list[TileKey]] = {}
    for key in every:
        for r in regions_for_tile(key.cell, keep):
            by_region.setdefault(r, []).append(key)
    packs = []
    for region in sorted(by_region):
        p = pack_region(region, by_region[region], tree, contributors, cycle=cycle,
                        out_dir=out_dir, cycle_tag=tag)
        packs.append(p)
        log(f"  {region}: {sum(p.counts.values())} tiles {p.counts} -> {p.path.name} "
            f"({p.bytes:,} B, sha {p.sha256[:12]}...)")
    report["native_tiles"] = len(contributors)
    report["seam_tiles"] = shared
    report.update(stats)
    report["coarse_tiles"] = len(coarse)
    report["packs"] = [{"id": p.pack_id, "file": p.path.name, "bytes": p.bytes,
                        "sha256": p.sha256, "tiles": p.counts, "charts": p.charts}
                       for p in packs]
    return BuildResult(packs, report)


# --------------------------------------------------------------------------
# the production publish (SECT6)


def manifest_entry(pack: ChartsPack, *, url_base: str) -> PackEntry:
    """The manifest entry for one region pack: its region, and the box of the
    1-degree cells it holds tiles in."""
    with zipfile.ZipFile(pack.path) as z:
        cells = {n.split("/")[2] for n in z.namelist() if n.count("/") == 3}
    corners = [tile_sw_corner(c) for c in cells]
    bbox = ([min(c[0] for c in corners), min(c[1] for c in corners),
             max(c[0] for c in corners) + 1, max(c[1] for c in corners) + 1]
            if corners else None)
    return PackEntry.from_pack(pack.path, packmeta.read(pack.path),
                               url=f"{url_base.rstrip('/')}/{pack.path.name}",
                               regions=[pack.region], tiles_bbox=bbox)


def publish_packs(store, secret, packs: list[ChartsPack], *, url_base: str, generated: str,
                  gate=None, log=print) -> list[str]:
    """Gate, upload and sign each pack into the live manifest, one at a time
    (one read-modify-write each, as terrain does), so a refused region does
    not hold back the rest. Returns the ids that were not published.
    ``publish`` refuses the lot first if ``main`` does not know the kind."""
    from .gate import GateError, GateRefused
    from .publish import publish
    failed = []
    for p in packs:
        if p.path.name.endswith("-partial.pack"):
            raise ValueError(f"{p.path.name}: a smoke build is never published")
        try:
            publish(store, secret, [(manifest_entry(p, url_base=url_base), p.path)],
                    generated=generated, sign=signing.sign, comment=f"charts {p.pack_id}",
                    log=log, gate=gate)
        except (GateError, GateRefused) as e:
            log(f"!! {p.pack_id}: PUBLISH REFUSED: {e}")
            for g in getattr(e, "refused", []):
                log(f"   rejected record: {g.key}")
            failed.append(p.pack_id)
    return failed


# --------------------------------------------------------------------------
# a test build, signed with a throwaway key


def sign_test_catalog(packs: list[ChartsPack], cycle: Cycle, out_dir: str | Path,
                      *, generated: str | None = None) -> list[Path]:
    """Write ``charts-test-catalog.json``, its ``.minisig`` and the
    ``minisign.pub`` that verifies it, signed with a key made for this one
    build and then discarded. Not a manifest: a different name, a different
    shape and a key no device trusts."""
    secret, pub = signing.generate_keypair("charts test build, throwaway key")
    generated = generated or _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    catalog = {"what": "charts test build (SECT4); not a manifest, never published",
               "generated": generated, "edition": cycle.effective.isoformat(),
               "packs": [{"id": p.pack_id, "region": p.region, "file": p.path.name,
                          "bytes": p.bytes, "sha256": p.sha256, "tiles": p.counts}
                         for p in packs]}
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    cat = out / "charts-test-catalog.json"
    data = (json.dumps(catalog, indent=1, sort_keys=True) + "\n").encode()
    cat.write_bytes(data)
    sig = cat.with_name(cat.name + ".minisig")
    sig.write_text(signing.sign(data, secret), encoding="ascii")
    pubf = out / "minisign.pub"
    pubf.write_text(pub, encoding="ascii")
    signing.verify(data, sig.read_text(encoding="ascii"), pub)
    return [cat, sig, pubf]


def charts_test_key(cycle_tag: str, label: str, name: str) -> str:
    """The R2 key for one test-build file, always under :data:`TEST_PREFIX`.
    ``label`` keeps one build's packs, catalog and throwaway key together
    (``charts.yml`` runs one build per region, each with its own key)."""
    for part in (cycle_tag, label, name):
        if not part or "/" in part or part.startswith("."):
            raise ValueError(f"bad test-build key part {part!r}")
    return f"{TEST_PREFIX}{cycle_tag}/{label}/{name}"


def upload_test(store, packs: list[ChartsPack], catalog: list[Path], cycle_tag: str,
                label: str, *, log=print) -> list[str]:
    """Upload a test build under :data:`TEST_PREFIX` only."""
    keys = []
    for path in [p.path for p in packs] + list(catalog):
        key = charts_test_key(cycle_tag, label, path.name)
        store.put_file(key, path)
        keys.append(key)
        log(f"  uploaded {key}")
    return keys
