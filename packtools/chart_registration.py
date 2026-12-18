# SPDX-License-Identifier: Apache-2.0
"""VFR chart registration gate (SECT5): NASR airports against the built tiles.

The SECT4 builder crops, warps and tiles each FAA Sectional and TAC. The FAA
georeferences its rasters, so the risk left is in our own pipeline: a wrong
transform, a swapped axis, a tile-grid offset, a mistyped projection
constant. This check measures that from outside the pipeline. For every
chart it finds where the **built native tiles** draw a set of airports, and
compares that with where NASR puts them. A chart fails the build when its
median residual exceeds :data:`MEDIAN_LIMIT_M`, when its median offset
exceeds :data:`OFFSET_LIMIT_M`, or when too few of its airports are found
at all (docs/charts.md, "Registration").

**Sectionals: the airport disc against the NASR ARP.** A Sectional draws an
airport with hard-surfaced runways of 1,500 to 8,069 ft as a filled disc,
magenta (no tower) or blue (towered), the runways white inside it. The disc
is centred on the airport. The candidates are the airports in an airports
pack (NASR, built by pyEfis) whose longest hard runway is at least
:data:`HARD_MIN_FT` and whose longest runway of any kind is at most
:data:`LONGEST_MAX_FT`: inside the disc class with a margin, so a length the
chart and NASR round differently does not change the symbol. An airport
with no hard runway is drawn as an open ring, also centred on it; one with a
land runway of at least :data:`HARD_MIN_FT` is a candidate too. Most of
Alaska is drawn that way.

**TACs: the runway pattern against NASR's runway ends.** A TAC draws every
such airport as its runway layout, an ink outline around each runway, so it
has no symbol centre. The filter is instead the airport's hard runways as
NASR places them (``runway_ends``), drawn as bands of :data:`BAND_HALF_SRC_PX`
around each centreline, and the offset at which the tiles' ink best fits
that drawing is the residual. Every hard-surfaced airport with both ends of
a runway of at least :data:`HARD_MIN_FT` is a candidate.

Private airports are drawn differently, or not at all. They are simply not
found, and the report says how many of the candidates were.

**Finding the airport.** Around the ARP a pixel is "ink" when its colour has
the airport magenta's or blue's hue (:func:`ink_of`). A matched filter scores
each offset by the ink fraction inside the symbol (the disc, the ring's
stroke, or the runway bands) minus the fraction on the paper around it. A symbol scores near 1
there; a line, a label or an airspace tint scores near 0. The best offset
within :data:`SEARCH_SRC_PX` that scores at least the product's minimum is
the airport as drawn, refined to a fraction of a pixel. The tiles are
equal-angle, so a disc is an ellipse in tile pixels, wider east-west by
1/cos(latitude). The filter is built in metres and drawn that way.

**Which chart.** Where charts of one product overlap, the builder
composites them, and the first in name order wins every pixel it has. An
airport is measured on the first chart, in that order, whose crop holds its
whole window clear of its masks, so the pixels are that chart's alone
(:func:`assign`). An airport with another airport of any kind within
:data:`NEIGHBOUR_SRC_PX` is skipped, because the other's symbol could be
found in its place.

**What a residual is.** It is the FAA cartographer's placement plus our
pipeline's error. The first is not zero: some Sectional discs sit 1 km from
their ARP, moved clear of a label or another symbol (docs/charts.md). So no
single airport is judged. The gate is on each chart's median, which a
pipeline error moves for every airport at once.

Pure numpy and Pillow. It reads tiles through a callable, so it runs on a
build tree, on a pack zip, and in tests on synthetic tiles.
"""

from __future__ import annotations

import collections
import math
import sqlite3
import zipfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Callable

import numpy as np

from .vfr_crops import Crop, CropTable

# --- the symbols and the search, in source pixels of the chart -------------
# Both products are printed with the same symbol sizes and scanned at the
# same dpi, so a symbol is the same number of source pixels on a Sectional
# (42.3 m each) and on a TAC (21.2 m).
#: Radius of the Sectional airport disc. On Denver SEC (2026-12-24) the
#: found count peaks at 29 to 31 px (64 of 79 candidates at 29).
SYMBOL_RADIUS_SRC_PX = 30.0
#: A TAC runway is drawn as an ink outline around a white core. From the
#: centreline: the core's half width, and the outline's outer edge.
BAND_CORE_SRC_PX = 4.0
BAND_HALF_SRC_PX = 11.0
#: The filter's outer ring, as multiples of the disc radius or band half
#: width. It lies outside the symbol, on the paper around it.
RING = (1.2, 1.6)
BAND_RING = (1.4, 2.4)
#: How far from NASR's position the symbol is looked for. 40 px is about
#: 1.7 km on a Sectional: wider than the FAA's own placement tail.
SEARCH_SRC_PX = 40.0
#: An airport with another airport closer than this is not measured.
NEIGHBOUR_SRC_PX = SEARCH_SRC_PX + 2 * SYMBOL_RADIUS_SRC_PX
#: Radii of the Sectional's open ring (an airport with no hard runway): the
#: stroke's inner and outer edge. Scanned on the Alaska and us-central
#: builds: 21 and 26 found 1,298 of 1,615 ring candidates, median 49 m;
#: 17 and 22 found 140.
RING_INNER_SRC_PX = 21.0
RING_OUTER_SRC_PX = 26.0
#: Least filter score that counts as found, per filter.
MIN_SCORE = {"disc": 0.5, "ring": 0.4, "runways": 0.35}

# --- which pixels are airport ink ------------------------------------------
# Each chart has its own palette, and the scans reproduce the airport
# magenta and blue a little differently on every sheet (2026-12-24: magenta
# 0x681c29 to 0x78344b, blue 0x086868 to 0x086888). A colour distance
# cannot separate that magenta from the brown of contour lines (0x684639 is
# nearer 0x783240 than 0x681c29 is), so ink is told by hue: magenta is red
# well above green with blue no lower than green; airport blue is green and
# blue both well above red. Both are dark; the pale tints are not ink.
#: Magenta: R - G at least this, B - G at least ``MAGENTA_BG``, R at most.
MAGENTA_RG = 45
MAGENTA_BG = -6
MAGENTA_R_MAX = 0xA0
#: Airport blue: G - R and B - R at least this, G at most.
BLUE_OVER_R = 60
BLUE_G_MAX = 0x90

# --- which airports ----------------------------------------------------------
HARD_SURFACES = ("ASPH", "CONC")
#: The disc class is 1,500 to 8,069 ft hard-surfaced; these sit inside it.
HARD_MIN_FT = 2000.0
LONGEST_MAX_FT = 7500.0

# --- the gate ---------------------------------------------------------------
# Set from the 2026-12-24 edition: every chart of the five US region builds,
# 84 charts, 78 of them judged in at least one (docs/charts.md,
# "Registration"). Each limit is about 1.5 times the worst judged chart.
# Proposals until QA reviews them.
#: A chart whose median residual exceeds this fails. Worst measured:
#: Sectional 271 m (Halifax), TAC 163 m (Salt Lake City).
MEDIAN_LIMIT_M = {"sectional": 400.0, "tac": 250.0}
#: A chart whose median offset (its median east and median north residual,
#: as one vector) exceeds this fails. A pipeline shift moves every airport
#: the same way, so it shows here first. Worst measured: Sectional 212 m
#: (Cincinnati), TAC 122 m (Colorado Springs).
OFFSET_LIMIT_M = {"sectional": 300.0, "tac": 200.0}
#: A chart with fewer measurable airports than this in a build is not
#: judged in it, and the report says so. A region build tiles only the part
#: of a chart inside the region, and a chart that just clips a region has
#: few airports there; a median of fewer is noise (San Antonio SEC in
#: us-west: 2 airports, median 336 m; in us-central, 277 found, 64 m).
MIN_CANDIDATES = 8
#: A judged chart on which a smaller fraction of its candidates is found
#: fails: a chart drawn far from NASR finds next to none. Lowest measured
#: 0.60 (Juneau SEC).
MIN_FOUND_FRACTION = 0.25

_EARTH_M_PER_DEG = 111_195.0      # mean-radius sphere; residuals are hundreds of metres


@dataclass(frozen=True)
class Airport:
    ident: str
    lat: float
    lon: float
    #: Hard runways with both ends placed: ``((lat, lon), (lat, lon))`` each.
    runways: tuple = ()
    #: The symbol a Sectional draws it with, if one this check reads:
    #: ``"disc"``, ``"ring"`` or ``""`` (module note).
    symbol: str = ""

    def runway_extent_m(self) -> float:
        """Farthest runway end from the ARP, in metres."""
        cos = math.cos(math.radians(self.lat))
        return max((_EARTH_M_PER_DEG * math.hypot(la - self.lat, (lo - self.lon) * cos)
                    for rw in self.runways for la, lo in rw), default=0.0)


# --------------------------------------------------------------------------
# candidates from an airports pack


def load_airports(pack: str | Path) -> list[Airport]:
    """Every airport in an airports/navdata pack with a runway that is not a
    helipad, with its hard runways and its Sectional symbol."""
    con = sqlite3.connect(f"file:{pack}?mode=ro", uri=True)
    try:
        runways = collections.defaultdict(list)
        for site, rwy, length, surface in con.execute(
                "SELECT site_no, rwy_id, length_ft, surface FROM runways"):
            if not rwy.upper().startswith("H"):
                runways[site].append((rwy, length or 0.0, (surface or "").upper()))
        ends = collections.defaultdict(list)
        for site, rwy, lat, lon in con.execute(
                "SELECT site_no, rwy_id, lat, lon FROM runway_ends "
                "WHERE lat IS NOT NULL AND lon IS NOT NULL ORDER BY site_no, rwy_id, end_id"):
            ends[(site, rwy)].append((float(lat), float(lon)))
        out = []
        for site, ident, lat, lon in con.execute(
                "SELECT site_no, icao, lat, lon FROM airports ORDER BY icao, site_no"):
            rw = runways.get(site)
            if not rw:
                continue
            hard = [(r, ln) for r, ln, sf in rw if sf.split("-")[0] in HARD_SURFACES]
            land = [ln for _, ln, sf in rw if not sf.startswith("WATER")]
            symbol = ""
            if hard and max(ln for _, ln in hard) >= HARD_MIN_FT and \
                    max(ln for _, ln, _ in rw) <= LONGEST_MAX_FT:
                symbol = "disc"
            elif not hard and land and max(land) >= HARD_MIN_FT:
                symbol = "ring"
            placed = tuple(tuple(ends[(site, r)]) for r, ln in hard
                           if ln >= HARD_MIN_FT and len(ends[(site, r)]) == 2)
            out.append(Airport(ident, float(lat), float(lon), placed, symbol))
    finally:
        con.close()
    return out


def candidate(a: Airport, product: str) -> bool:
    return bool(a.symbol) if product == "sectional" else bool(a.runways)


# --------------------------------------------------------------------------
# which chart an airport is measured on


def _inside(quad, c: float, r: float) -> float:
    """Signed distance in pixels from ``(c, r)`` to the nearest edge of the
    convex ``quad``: positive inside (the ``make_charts.edge_distance`` rule)."""
    out = math.inf
    for i in range(4):
        (ax, ay), (bx, by) = quad[i], quad[(i + 1) % 4]
        out = min(out, ((bx - ax) * (r - ay) - (by - ay) * (c - ax)) / math.hypot(bx - ax, by - ay))
    return out


def _mask_gap(crop: Crop, c: float, r: float) -> float:
    """Distance in pixels from ``(c, r)`` to the nearest of the crop's masks."""
    out = math.inf
    for m in crop.masks:
        dx = max(m.col0 - c, 0.0, c - m.col1)
        dy = max(m.row0 - r, 0.0, r - m.row1)
        out = min(out, math.hypot(dx, dy))
    return out


def margin_px(a: Airport, product: str, res_m: float) -> float:
    """Source pixels ``a`` must sit inside its chart for its whole window to
    be that chart's."""
    if product == "sectional":
        reach = RING[1] * SYMBOL_RADIUS_SRC_PX
    else:
        reach = a.runway_extent_m() / res_m + BAND_RING[1] * BAND_HALF_SRC_PX
    return SEARCH_SRC_PX + reach + 4.0


def assign(table: CropTable, airports: list[Airport], charts: list[str] | None = None
           ) -> dict[str, list[Airport]]:
    """Chart file -> the candidate airports measured on it. ``charts``
    limits it to the charts a build drew.

    Where charts of one product overlap, the build composites them and the
    first in name order wins every pixel it has (``make_charts.finish_native``).
    So an airport is measured on the first chart, in that order, whose crop
    holds its whole window clear of the chart's masks. If an earlier chart
    reaches only part of the window, or this chart's own edge or mask does,
    the window mixes two charts' pixels and the airport is not measured."""
    crops = sorted((c for c in table.crops.values() if charts is None or c.file in charts),
                   key=lambda c: (c.product, c.name))
    quads = {c.file: c.pixel_quad(c.raster) for c in crops}
    out: dict[str, list[Airport]] = {c.file: [] for c in crops}
    for product in ("sectional", "tac"):
        mine = [c for c in crops if c.product == product]
        for a in airports:
            if not candidate(a, product):
                continue
            for c in mine:
                m = margin_px(a, product, abs(c.raster.transform[1]))
                col, row = c.raster.latlon_to_pixel(a.lat, a.lon)
                d = _inside(quads[c.file], col, row)
                if d <= -m:
                    continue                    # this chart draws none of the window
                if (d >= m and _mask_gap(c, col, row) >= m
                        and m <= col <= c.raster.width - m and m <= row <= c.raster.height - m):
                    out[c.file].append(a)
                break                           # this chart wins what it reaches
    return out


def drop_crowded(cands: list[Airport], every: list[Airport], res_m: float) -> list[Airport]:
    """``cands`` without those that have another airport within
    :data:`NEIGHBOUR_SRC_PX` source pixels of ``res_m`` metres each."""
    lim = NEIGHBOUR_SRC_PX * res_m
    cell = lim / _EARTH_M_PER_DEG              # grid in degrees of latitude
    grid = collections.defaultdict(list)
    for a in every:
        grid[(math.floor(a.lat / cell), math.floor(a.lon / cell))].append(a)
    keep = []
    for a in cands:
        cos = max(math.cos(math.radians(a.lat)), 0.05)
        reach = int(math.ceil(1 / cos)) + 1
        gy, gx = math.floor(a.lat / cell), math.floor(a.lon / cell)
        crowded = any(
            b is not a and _EARTH_M_PER_DEG * math.hypot(b.lat - a.lat, (b.lon - a.lon) * cos) < lim
            for dy in (-1, 0, 1) for dx in range(-reach, reach + 1)
            for b in grid.get((gy + dy, gx + dx), ()))
        if not crowded:
            keep.append(a)
    return keep


# --------------------------------------------------------------------------
# the filter


def ink_of(rgb24: np.ndarray) -> np.ndarray:
    """Which of ``rgb24``'s pixels (packed 0xRRGGBB) are airport ink."""
    u, inv = np.unique(rgb24, return_inverse=True)
    r, g, b = (u >> 16).astype(int), ((u >> 8) & 0xFF).astype(int), (u & 0xFF).astype(int)
    magenta = (r - g >= MAGENTA_RG) & (b - g >= MAGENTA_BG) & (r <= MAGENTA_R_MAX)
    blue = (g - r >= BLUE_OVER_R) & (b - r >= BLUE_OVER_R) & (g <= BLUE_G_MAX)
    return (magenta | blue)[inv].reshape(rgb24.shape)


def offsets_m(shape: tuple[int, int], mx: float, my: float):
    """East and north offsets in metres of every FFT-ordered offset of a
    window of ``shape``, pixels ``mx`` by ``my`` metres."""
    h, w = shape
    east = np.fft.fftfreq(w, 1.0 / w)[None, :] * mx
    north = -np.fft.fftfreq(h, 1.0 / h)[:, None] * my
    return east, north


def disc_kernel(shape, mx: float, my: float, radius_m: float) -> np.ndarray:
    east, north = offsets_m(shape, mx, my)
    q = np.hypot(east, north) / radius_m
    return _normalise(q <= 1.0, (q >= RING[0]) & (q <= RING[1]))


def ring_kernel(shape, mx: float, my: float, inner_m: float, outer_m: float) -> np.ndarray:
    """The open ring: ink between the radii, paper inside it and around it."""
    east, north = offsets_m(shape, mx, my)
    q = np.hypot(east, north)
    paper = (q <= 0.6 * inner_m) | ((q >= RING[0] * outer_m) & (q <= RING[1] * outer_m))
    return _normalise((q >= inner_m) & (q <= outer_m), paper)


def runway_kernel(shape, mx: float, my: float, a: Airport, half_m: float,
                  core_m: float) -> np.ndarray:
    """Hollow bands around ``a``'s runways, placed relative to its ARP."""
    east, north = offsets_m(shape, mx, my)
    cos = math.cos(math.radians(a.lat))
    d = np.full(np.broadcast(east, north).shape, np.inf)
    for (la1, lo1), (la2, lo2) in a.runways:
        ax, ay = (lo1 - a.lon) * cos * _EARTH_M_PER_DEG, (la1 - a.lat) * _EARTH_M_PER_DEG
        bx, by = (lo2 - a.lon) * cos * _EARTH_M_PER_DEG, (la2 - a.lat) * _EARTH_M_PER_DEG
        vx, vy = bx - ax, by - ay
        t = np.clip(((east - ax) * vx + (north - ay) * vy) / max(vx * vx + vy * vy, 1e-9), 0, 1)
        d = np.minimum(d, np.hypot(east - ax - t * vx, north - ay - t * vy))
    q = d / half_m
    return _normalise((q <= 1.0) & (d >= core_m), (q >= BAND_RING[0]) & (q <= BAND_RING[1]))


def _normalise(inner: np.ndarray, ring: np.ndarray) -> np.ndarray:
    if not inner.any() or not ring.any():
        raise ValueError("filter has an empty symbol or ring")
    return inner / inner.sum() - ring / ring.sum()


def score_map(ink: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    """``score[p] = sum_q ink[p + q] * kernel[q]``, ``kernel`` FFT-ordered
    (offset 0 at index 0). Circular at the window edge, which the search
    never reaches."""
    return np.fft.irfft2(np.fft.rfft2(ink.astype(float)) * np.conj(np.fft.rfft2(kernel)),
                         s=ink.shape)


def find_best(score: np.ndarray, cx: float, cy: float, sx: float, sy: float,
              min_score: float):
    """``(x, y, score)`` of the best score within the ``sx`` by ``sy`` pixel
    ellipse around ``(cx, cy)``, refined to a fraction of a pixel, or
    ``None`` if it is below ``min_score``."""
    h, w = score.shape
    yy, xx = np.mgrid[0:h, 0:w]
    near = ((xx - cx) / sx) ** 2 + ((yy - cy) / sy) ** 2 <= 1.0
    masked = np.where(near, score, -np.inf)
    y, x = divmod(int(np.argmax(masked)), w)
    best = float(masked[y, x])
    if best < min_score:
        return None

    def vertex(m, c, p):
        den = m - 2 * c + p
        return 0.0 if den >= 0 else 0.5 * (m - p) / den

    fx = vertex(score[y, x - 1], score[y, x], score[y, x + 1]) if 0 < x < w - 1 else 0.0
    fy = vertex(score[y - 1, x], score[y, x], score[y + 1, x]) if 0 < y < h - 1 else 0.0
    return x + fx, y + fy, best


# --------------------------------------------------------------------------
# reading a window of tiles

#: ``(tier, k, ty, tx) -> (rgb24, opaque) | None``; row 0 of a tile is north.
TileReader = Callable[[str, int, int, int], "tuple[np.ndarray, np.ndarray] | None"]


def tree_reader(tree: str | Path, *, cache: int = 256) -> TileReader:
    """Tiles from a build tree (``<tree>/<tier>/k<k>/<cell>/<i>_<j>.png``)."""
    from .make_charts import TileKey, decode_png
    root = Path(tree)

    @lru_cache(maxsize=cache)
    def read(tier, k, ty, tx):
        p = root / TileKey(tier, k, ty, tx).member
        return decode_png(p.read_bytes()) if p.exists() else None
    return read


def zip_reader(pack: str | Path, *, cache: int = 256) -> TileReader:
    """Tiles from a built charts pack."""
    from .make_charts import TileKey, decode_png
    z = zipfile.ZipFile(pack)
    names = set(z.namelist())

    @lru_cache(maxsize=cache)
    def read(tier, k, ty, tx):
        m = TileKey(tier, k, ty, tx).member
        return decode_png(z.read(m)) if m in names else None
    return read


def read_window(read: TileReader, tier: str, k: int, gx0: int, gy0: int, w: int, h: int):
    """``(rgb24, opaque, whole)`` of the level-``k`` global pixel block whose
    north-west pixel is column ``gx0`` (east from 0 deg) and row ``gy0``
    (south from 0 deg; negative in the north). ``whole`` is False when a
    tile the block touches was not built (a region build tiles only the
    cells it covers)."""
    from .make_charts import TILE
    rgb = np.zeros((h, w), np.uint32)
    opq = np.zeros((h, w), bool)
    whole = True
    # tile row ty spans global rows -(ty+1)*TILE .. -ty*TILE-1, north first
    for ty in range(-((gy0 + h - 1) // TILE) - 1, -(gy0 // TILE)):
        top = -(ty + 1) * TILE
        for tx in range(gx0 // TILE, (gx0 + w - 1) // TILE + 1):
            left = tx * TILE
            got = read(tier, k, ty, tx)
            if got is None:
                whole = False
                continue
            r0, r1 = max(gy0, top), min(gy0 + h, top + TILE)
            c0, c1 = max(gx0, left), min(gx0 + w, left + TILE)
            c24, m = got
            rgb[r0 - gy0:r1 - gy0, c0 - gx0:c1 - gx0] = c24[r0 - top:r1 - top, c0 - left:c1 - left]
            opq[r0 - gy0:r1 - gy0, c0 - gx0:c1 - gx0] = m[r0 - top:r1 - top, c0 - left:c1 - left]
    return rgb, opq, whole


# --------------------------------------------------------------------------
# one airport, one chart

#: :func:`measure_airport`'s answer when the build did not tile the airport.
NOT_BUILT = "not-built"


def measure_airport(read: TileReader, crop: Crop, a: Airport):
    """``(east_m, north_m, score)`` from NASR's position of ``a`` to where
    the built tiles draw it on ``crop``'s product, ``None`` if it is not
    found, or :data:`NOT_BUILT` if a tile its window needs is not in the
    build. A whole-chart build tiles every window :func:`assign` allows; a
    missing tile there is the floor check's failure (``make_charts``)."""
    from .make_charts import NATIVE_K, TIER, TILE
    tier, k = TIER[crop.product], NATIVE_K[crop.product]
    per_deg = TILE * (1 << k)                     # tile pixels per degree, both axes
    res_m = abs(crop.raster.transform[1])         # source metres per pixel
    cos = math.cos(math.radians(a.lat))
    my = _EARTH_M_PER_DEG / per_deg               # metres per tile pixel, north
    mx = my * cos                                 # and east
    reach_m = margin_px(a, crop.product, res_m) * res_m
    gx, gy = a.lon * per_deg - 0.5, -a.lat * per_deg - 0.5   # pixel centres on integers
    hx, hy = int(math.ceil(reach_m / mx)) + 2, int(math.ceil(reach_m / my)) + 2
    gx0, gy0 = math.floor(gx) - hx, math.floor(gy) - hy
    rgb, opq, whole = read_window(read, tier, k, gx0, gy0, 2 * hx + 2, 2 * hy + 2)
    if not whole:
        return NOT_BUILT
    ink = ink_of(rgb) & opq
    if crop.product == "tac":
        kind = "runways"
        kern = runway_kernel(ink.shape, mx, my, a, BAND_HALF_SRC_PX * res_m,
                             BAND_CORE_SRC_PX * res_m)
    elif a.symbol == "disc":
        kind = "disc"
        kern = disc_kernel(ink.shape, mx, my, SYMBOL_RADIUS_SRC_PX * res_m)
    else:
        kind = "ring"
        kern = ring_kernel(ink.shape, mx, my, RING_INNER_SRC_PX * res_m, RING_OUTER_SRC_PX * res_m)
    search = SEARCH_SRC_PX * res_m
    got = find_best(score_map(ink, kern), gx - gx0, gy - gy0, search / mx, search / my,
                    MIN_SCORE[kind])
    if got is None:
        return None
    x, y, sc = got
    return (x - (gx - gx0)) * mx, -(y - (gy - gy0)) * my, sc


# --------------------------------------------------------------------------
# every chart


@dataclass
class ChartResult:
    file: str
    product: str
    res_m: float
    candidates: int
    found: list            # (ident, east_m, north_m, score)

    def summary(self) -> dict:
        out = {"product": self.product, "candidates": self.candidates, "found": len(self.found)}
        if self.found:
            e = np.array([f[1] for f in self.found])
            n = np.array([f[2] for f in self.found])
            r = np.hypot(e, n)
            med = float(np.median(r))
            out.update({
                "median_m": round(med, 1),
                "median_src_px": round(med / self.res_m, 2),
                "p90_m": round(float(np.percentile(r, 90)), 1),
                "max_m": round(float(r.max()), 1),
                "median_east_m": round(float(np.median(e)), 1),
                "median_north_m": round(float(np.median(n)), 1),
                "worst": [{"ident": i, "east_m": round(x, 1), "north_m": round(y, 1)}
                          for i, x, y, _ in sorted(self.found,
                                                   key=lambda f: -math.hypot(f[1], f[2]))[:3]],
            })
        return out


def measure(read: TileReader, table: CropTable, airports_pack: str | Path,
            charts: list[str]) -> dict[str, ChartResult]:
    """Measure every chart in ``charts`` (crop-table files) on the tiles
    ``read`` serves."""
    every = load_airports(airports_pack)
    by_chart = assign(table, every, charts)
    out = {}
    for f in sorted(charts):
        crop = table.crops[f]
        res_m = abs(crop.raster.transform[1])
        found, measured = [], 0
        # by position, so neighbouring windows share decoded tiles in the cache
        aps = sorted(drop_crowded(by_chart.get(f, []), every, res_m),
                     key=lambda a: (math.floor(a.lat * 4), a.lon, a.lat, a.ident))
        for a in aps:
            got = measure_airport(read, crop, a)
            if got == NOT_BUILT:
                continue
            measured += 1
            if got is not None:
                found.append((a.ident, *got))
        out[f] = ChartResult(f, crop.product, res_m, measured, found)
    return out


def judged(r: "ChartResult") -> bool:
    return r.candidates >= MIN_CANDIDATES


def problems(results: dict[str, ChartResult]) -> list[str]:
    """The gate: one line per judged chart that fails it."""
    out = []
    for f, r in sorted(results.items()):
        if not judged(r):
            continue
        s = r.summary()
        if len(r.found) < MIN_FOUND_FRACTION * r.candidates:
            out.append(f"{f}: registration: {len(r.found)} of {r.candidates} airports found in "
                       f"the built tiles, under {MIN_FOUND_FRACTION:.0%}; the chart is drawn "
                       f"too far from NASR to find them, or not drawn")
            continue
        med_lim, off_lim = MEDIAN_LIMIT_M[r.product], OFFSET_LIMIT_M[r.product]
        if s["median_m"] > med_lim:
            out.append(f"{f}: registration: median NASR-to-drawn residual {s['median_m']:.0f} m "
                       f"over {len(r.found)} airports (limit {med_lim:.0f} m)")
        off = math.hypot(s["median_east_m"], s["median_north_m"])
        if off > off_lim:
            out.append(f"{f}: registration: median offset {s['median_east_m']:+.0f} m east, "
                       f"{s['median_north_m']:+.0f} m north ({off:.0f} m, limit "
                       f"{off_lim:.0f} m) over {len(r.found)} airports")
    return out


def report(results: dict[str, ChartResult]) -> dict:
    """The build report's ``registration`` block."""
    return {"limit_median_m": dict(MEDIAN_LIMIT_M), "limit_offset_m": dict(OFFSET_LIMIT_M),
            "min_candidates": MIN_CANDIDATES, "min_found_fraction": MIN_FOUND_FRACTION,
            "charts": {f: {**r.summary(), "judged": judged(r)} for f, r in sorted(results.items())}}
