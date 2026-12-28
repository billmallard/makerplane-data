# SPDX-License-Identifier: Apache-2.0
"""Runway profiles for the navdata pack, from USGS 3DEP (SVSRWY2).

pyEfis draws a runway as a straight line between its two NASR end
elevations, because the pack carried nothing else. Real runways are not
straight: at Aspen 15/33 the line is up to 4.9 ft above the surface in
runway 15's touchdown zone (pyEfis #1044). This step, run after pyEfis
``tools/build_airport_db.py`` has written ``airports.sqlite``, adds one
table, ``runway_profiles``: for each runway with two surveyed ends, the
surface height along its centreline.

How a profile is made:

1. Sample USGS 3DEP 1/3 arc-second (NAVD 88 metres, NAD83, so on the same
   datums as NASR) along the centreline from one end to the other, bilinear
   between posts, every :data:`SAMPLE_SPACING_M` metres.
2. Anchor it to NASR: subtract the straight line through the two end
   misses, so the profile passes through both NASR end elevations exactly.
   The survey stays the authority; 3DEP only supplies the shape between.
3. Keep it only when 3DEP can be trusted for that runway: a tile exists, no
   sample is nodata, the raw profile meets each NASR end within
   :data:`MAX_END_RESIDUAL_FT`, and its grade nowhere changes by more than
   :data:`MAX_GRADE_CHANGE_PCT` between consecutive :data:`GRADE_BASE_M`
   segments. The last rule is for runways on a bridge or a new embankment:
   3DEP is a bare-earth model, so it shows the ground under ATL 10/28's deck
   over I-285, a 70 ft pit, while both ends still match NASR. Anything that
   fails writes no row, which pyEfis reads as the straight line, as before.
4. Store every :data:`STORE_SPACING_M` metres or closer (evenly spaced, both
   ends included) as a JSON array of feet.

The table is additive: the three NASR tables do not change, so a pyEfis
that predates the reader ignores it. The 3DEP tiles are read with HTTP
range requests through rasterio (``/vsicurl/``), one window per runway, so
a build never downloads whole tiles. Tests inject a :class:`Sampler`.

The trust threshold and the spacings were set from the 2613 cycle: see
docs/runway_profiles.md for the measured distributions.
"""

from __future__ import annotations

import json
import math
import os
import sqlite3
import threading
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol, Sequence

FT_PER_M = 1 / 0.3048
EARTH_R_M = 6371008.8

#: Spacing of the 3DEP samples the residual and anchoring use (metres).
#: About one 1/3 arc-second post (10 m), so the profile sees the shape the
#: DEM has rather than a subsample of it.
SAMPLE_SPACING_M = 10.0
#: Largest spacing of the stored points (metres). Scope asks for 100 m or
#: closer; docs/runway_profiles.md has what 25, 50 and 100 m cost and lose.
STORE_SPACING_M = 50.0
#: Largest miss, in feet, between the raw 3DEP profile and either NASR end
#: elevation for a profile to be kept. Set from cycle 2613: below 3 ft,
#: 92% or more of runway ends match NASR's TDZE within 3 ft; above it the
#: match falls away (docs/runway_profiles.md).
MAX_END_RESIDUAL_FT = 3.0
#: Largest change of grade, in percent, between two consecutive
#: GRADE_BASE_M segments of the 10 m profile. 2% is the most an FAA design
#: standard allows for any single grade change on a runway (AC 150/5300-13B,
#: utility runways; 1.5% for the rest), and the standard then spreads it
#: over a vertical curve, so a real runway reads far less (Aspen 0.24%).
MAX_GRADE_CHANGE_PCT = 2.0
GRADE_BASE_M = 50.0

#: The 3DEP product this step reads, and the tile URL for a 1-degree cell
#: named by its north-west corner (``n40w107``).
SOURCE = "USGS 3DEP 1/3 arc-second"
TILE_URL = ("https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/13/TIFF/"
            "current/{tile}/USGS_13_{tile}.tif")

TABLE_SQL = """
CREATE TABLE IF NOT EXISTS runway_profiles (
    site_no          TEXT NOT NULL,
    rwy_id           TEXT NOT NULL,     -- e.g. "15/33", as in runways
    from_end_id      TEXT NOT NULL,     -- heights_ft[0] is at this end ...
    to_end_id        TEXT NOT NULL,     -- ... and heights_ft[-1] at this one
    points           INTEGER NOT NULL,  -- len(heights_ft), >= 2
    heights_ft       TEXT NOT NULL,     -- JSON array: surface elevation, ft NAVD 88,
                                        -- evenly spaced along the straight line
                                        -- between the two runway_ends positions;
                                        -- first and last equal their elev_ft
    source           TEXT NOT NULL,     -- the DEM the shape came from
    end_residual_ft  REAL NOT NULL,     -- larger raw miss at a NASR end, before anchoring
    PRIMARY KEY (site_no, rwy_id)
);
"""

#: Why a runway with two surveyed ends got no profile.
REASONS = ("no_coverage", "nodata", "end_residual", "grade_change", "fetch_error")


class Sampler(Protocol):
    """Elevations, metres, at (lat, lon) points in one call. Each result is
    a float, ``None`` (no data at that point), or raises :class:`NoCoverage`
    / :class:`FetchError` for the whole call."""

    def __call__(self, points: Sequence[tuple[float, float]]) -> list[float | None]: ...


class NoCoverage(Exception):
    """The DEM has no tile under these points."""


class FetchError(Exception):
    """The DEM could not be read (network, server, a corrupt block)."""


@dataclass
class Runway:
    site_no: str
    rwy_id: str
    from_end: str
    to_end: str
    lat0: float
    lon0: float
    elev0_ft: float
    lat1: float
    lon1: float
    elev1_ft: float

    @property
    def length_m(self) -> float:
        return distance_m(self.lat0, self.lon0, self.lat1, self.lon1)


@dataclass
class Profile:
    runway: Runway
    heights_ft: list[float]          # anchored, at SAMPLE_SPACING_M (dense)
    residual0_ft: float              # raw minus NASR at from_end
    residual1_ft: float              # raw minus NASR at to_end

    @property
    def end_residual_ft(self) -> float:
        return max(abs(self.residual0_ft), abs(self.residual1_ft))

    def grade_change_pct(self, base_m: float = GRADE_BASE_M) -> float:
        """The largest change of grade, percent, between two consecutive
        ``base_m`` segments anywhere along the dense profile. Anchoring adds
        a straight line, so this is the same before and after it."""
        h = self.heights_ft
        step = self.runway.length_m / (len(h) - 1)
        k = max(1, round(base_m / step))
        if len(h) <= 2 * k:
            return 0.0
        run_ft = k * step * FT_PER_M
        g = [(h[i + k] - h[i]) / run_ft for i in range(len(h) - k)]
        return 100.0 * max(abs(g[i + k] - g[i]) for i in range(len(g) - k))


@dataclass
class Result:
    """What the step did, for the build log and the report line."""
    candidates: int = 0
    stored: int = 0
    skipped: Counter = field(default_factory=Counter)
    residuals_ft: list[float] = field(default_factory=list)   # every sampled runway

    def line(self) -> str:
        """The build report line: kept, skipped and why, end residuals."""
        why = ", ".join(f"{r} {self.skipped[r]:,}" for r in REASONS if self.skipped[r])
        res = sorted(self.residuals_ft)
        dist = ("; end residual ft p50 %.1f p90 %.1f p99 %.1f max %.1f"
                % (_pct(res, 50), _pct(res, 90), _pct(res, 99), res[-1])) if res else ""
        return (f"runway profiles: {self.stored:,} of {self.candidates:,} surveyed runways"
                f" ({SOURCE}); without: {why or 'none'}{dist}")


def _pct(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return float("nan")
    k = (len(sorted_vals) - 1) * p / 100.0
    lo = math.floor(k)
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


def distance_m(lat0: float, lon0: float, lat1: float, lon1: float) -> float:
    p0, p1 = math.radians(lat0), math.radians(lat1)
    dp, dl = p1 - p0, math.radians(lon1 - lon0)
    a = math.sin(dp / 2) ** 2 + math.cos(p0) * math.cos(p1) * math.sin(dl / 2) ** 2
    return 2 * EARTH_R_M * math.asin(min(1.0, math.sqrt(a)))


def along(rwy: Runway, n: int) -> list[tuple[float, float]]:
    """``n`` evenly spaced points from ``from_end`` to ``to_end``, both
    included. Linear in lat/lon: at runway length the difference from the
    great circle is millimetres."""
    if n < 2:
        raise ValueError("a profile needs at least two points")
    return [(rwy.lat0 + (rwy.lat1 - rwy.lat0) * i / (n - 1),
             rwy.lon0 + (rwy.lon1 - rwy.lon0) * i / (n - 1)) for i in range(n)]


def points_for(length_m: float, spacing_m: float) -> int:
    return max(2, math.ceil(length_m / spacing_m) + 1)


def surveyed_runways(con: sqlite3.Connection) -> list[Runway]:
    """Every runway whose two ends both carry a position and an elevation.
    The profile runs from the end named first in ``rwy_id`` ("15" of
    "15/33") when it can tell, else from the lower ``end_id``."""
    rows = con.execute(
        "SELECT site_no, rwy_id, end_id, lat, lon, elev_ft FROM runway_ends "
        "WHERE lat IS NOT NULL AND lon IS NOT NULL AND elev_ft IS NOT NULL "
        "ORDER BY site_no, rwy_id, end_id").fetchall()
    by_rwy: dict[tuple[str, str], list[tuple]] = defaultdict(list)
    for r in rows:
        by_rwy[(r[0], r[1])].append(r)
    out = []
    for (site, rwy_id), ends in by_rwy.items():
        if len(ends) != 2:
            continue
        first = rwy_id.split("/")[0].strip()
        a, b = ends
        if b[2] == first and a[2] != first:
            a, b = b, a
        if (a[3], a[4]) == (b[3], b[4]):
            continue
        out.append(Runway(site, rwy_id, a[2], b[2], a[3], a[4], a[5], b[3], b[4], b[5]))
    return out


def make_profile(rwy: Runway, sampler: Sampler, *,
                 spacing_m: float = SAMPLE_SPACING_M) -> Profile | str:
    """The anchored profile for one runway, or the reason it has none
    (one of :data:`REASONS` except ``end_residual`` and ``grade_change``,
    which are the caller's thresholds)."""
    n = points_for(rwy.length_m, spacing_m)
    try:
        raw_m = sampler(along(rwy, n))
    except NoCoverage:
        return "no_coverage"
    except FetchError:
        return "fetch_error"
    if len(raw_m) != n or any(v is None or not math.isfinite(v) for v in raw_m):
        return "nodata"
    raw = [v * FT_PER_M for v in raw_m]
    e0 = raw[0] - rwy.elev0_ft
    e1 = raw[-1] - rwy.elev1_ft
    anchored = [h - (e0 + (e1 - e0) * i / (n - 1)) for i, h in enumerate(raw)]
    return Profile(rwy, anchored, e0, e1)


def resample(heights: Sequence[float], n: int) -> list[float]:
    """``heights`` (evenly spaced, ends included) linearly resampled to
    ``n`` evenly spaced points, ends included."""
    m = len(heights)
    out = []
    for i in range(n):
        x = i * (m - 1) / (n - 1)
        k = min(int(math.floor(x)), m - 2)
        f = x - k
        out.append(heights[k] * (1 - f) + heights[k + 1] * f)
    return out


def stored_heights(p: Profile, spacing_m: float = STORE_SPACING_M) -> list[float]:
    """The heights written to the pack: every ``spacing_m`` or closer, with
    the two ends exactly the NASR elevations, rounded to 0.1 ft."""
    n = points_for(p.runway.length_m, spacing_m)
    h = resample(p.heights_ft, n)
    h[0], h[-1] = p.runway.elev0_ft, p.runway.elev1_ft
    return [round(v, 1) for v in h]


def add_profiles(db_path: str | Path, sampler: Sampler, *,
                 max_residual_ft: float = MAX_END_RESIDUAL_FT,
                 max_grade_change_pct: float = MAX_GRADE_CHANGE_PCT,
                 store_spacing_m: float = STORE_SPACING_M,
                 sample_spacing_m: float = SAMPLE_SPACING_M,
                 workers: int = 1,
                 group: Callable[[Runway], object] | None = None,
                 end_group: Callable[[], None] | None = None,
                 log: Callable[[str], None] = print) -> Result:
    """Write ``runway_profiles`` into the airports sqlite at ``db_path`` and
    return what was done. Replaces any rows already there. ``group`` keys
    runways that share DEM reads (by tile, for the real sampler), and
    ``workers`` runs groups in parallel; each group's sampler calls stay on
    one thread, in order, and ``end_group`` runs on that thread after it."""
    con = sqlite3.connect(str(db_path))
    try:
        runways = surveyed_runways(con)
        res = Result(candidates=len(runways))
        groups: dict[object, list[Runway]] = defaultdict(list)
        for r in runways:
            groups[group(r) if group else None].append(r)

        def run_group(rs: list[Runway]) -> list[Profile | tuple[Runway, str]]:
            out = []
            for r in rs:
                p = make_profile(r, sampler, spacing_m=sample_spacing_m)
                out.append(p if isinstance(p, Profile) else (r, p))
            if end_group:
                end_group()
            return out

        if workers > 1:
            with ThreadPoolExecutor(max_workers=workers) as ex:
                done = list(ex.map(run_group, groups.values()))
        else:
            done = [run_group(rs) for rs in groups.values()]

        rows = []
        for outcome in (x for g in done for x in g):
            if not isinstance(outcome, Profile):
                res.skipped[outcome[1]] += 1
                continue
            res.residuals_ft.append(outcome.end_residual_ft)
            if outcome.end_residual_ft > max_residual_ft:
                res.skipped["end_residual"] += 1
                continue
            if outcome.grade_change_pct() > max_grade_change_pct:
                res.skipped["grade_change"] += 1
                continue
            r = outcome.runway
            h = stored_heights(outcome, store_spacing_m)
            rows.append((r.site_no, r.rwy_id, r.from_end, r.to_end, len(h),
                         json.dumps(h, separators=(",", ":")), SOURCE,
                         round(outcome.end_residual_ft, 2)))
        con.execute("DROP TABLE IF EXISTS runway_profiles")
        con.executescript(TABLE_SQL)
        con.executemany("INSERT INTO runway_profiles VALUES (?,?,?,?,?,?,?,?)", rows)
        con.commit()
        res.stored = len(rows)
    finally:
        con.close()
    log("  " + res.line())
    return res


# --- the real DEM -----------------------------------------------------------

def tile_name(lat: float, lon: float) -> str:
    """The 3DEP 1-degree tile holding (lat, lon), named by its north-west
    corner: (39.23, -106.87) -> ``n40w107``."""
    n = math.floor(lat) + 1
    w = math.floor(lon)
    return (("n%02d" % n) if n >= 0 else ("s%02d" % -n)) + \
           (("w%03d" % -w) if w < 0 else ("e%03d" % w))


class ThreeDep:
    """A :class:`Sampler` over the 3DEP 1/3 arc-second tiles on USGS's public
    bucket. Opens each tile once per thread (GDAL handles are not shared
    across threads) and reads only the window under each call's points; GDAL
    caches the blocks, so the runways of one airport cost one read.

    ``exists`` is checked once per tile with a HEAD request, so a missing
    tile (no coverage) is told apart from a read that failed."""

    def __init__(self, *, url: str = TILE_URL, session=None, timeout: float = 30.0):
        self.url = url
        self.timeout = timeout
        self._session = session
        self._exists: dict[str, bool] = {}
        self._lock = threading.Lock()
        self._local = threading.local()
        self.tiles_read: set[str] = set()
        _gdal_env()

    def group(self, rwy: Runway) -> str:
        return tile_name((rwy.lat0 + rwy.lat1) / 2, (rwy.lon0 + rwy.lon1) / 2)

    def _tile_exists(self, tile: str) -> bool:
        with self._lock:
            if tile in self._exists:
                return self._exists[tile]
        url = self.url.format(tile=tile)
        if not url.startswith(("http://", "https://")):     # a local tile tree
            ok = Path(url).is_file()
            with self._lock:
                self._exists[tile] = ok
            return ok
        import requests
        s = self._session or requests
        last = None
        for _ in range(3):
            try:
                r = s.head(url, timeout=self.timeout)
            except requests.RequestException as e:
                last = e
                continue
            if r.status_code == 200:
                ok = True
                break
            if r.status_code in (403, 404):
                ok = False
                break
            last = f"HTTP {r.status_code}"
        else:
            raise FetchError(f"{tile}: {last}")
        with self._lock:
            self._exists[tile] = ok
        return ok

    def _dataset(self, tile: str):
        import rasterio
        cache = self._local.__dict__.setdefault("ds", {})
        if tile not in cache:
            url = self.url.format(tile=tile)
            cache[tile] = rasterio.open(("/vsicurl/" + url) if url.startswith("http") else url)
            with self._lock:
                self.tiles_read.add(tile)
        return cache[tile]

    def close_thread(self) -> None:
        for ds in self._local.__dict__.pop("ds", {}).values():
            ds.close()

    def __call__(self, points: Sequence[tuple[float, float]]) -> list[float | None]:
        by_tile: dict[str, list[int]] = defaultdict(list)
        for i, (la, lo) in enumerate(points):
            by_tile[tile_name(la, lo)].append(i)
        out: list[float | None] = [None] * len(points)
        for tile, idx in by_tile.items():
            if not self._tile_exists(tile):
                raise NoCoverage(tile)
            try:
                vals = self._read(tile, [points[i] for i in idx])
            except NoCoverage:
                raise
            except Exception as e:     # rasterio/GDAL raise several types
                raise FetchError(f"{tile}: {e}") from e
            for i, v in zip(idx, vals):
                out[i] = v
        return out

    def _read(self, tile: str, pts: list[tuple[float, float]]) -> list[float | None]:
        from rasterio.windows import Window
        ds = self._dataset(tile)
        inv = ~ds.transform
        # Fractional pixel coordinates of each point, pixel centres at +0.5.
        cr = [inv @ (lo, la) for la, lo in pts]
        cols = [c - 0.5 for c, _ in cr]
        rows = [r - 0.5 for _, r in cr]
        c0, r0 = math.floor(min(cols)), math.floor(min(rows))
        c1, r1 = math.floor(max(cols)) + 1, math.floor(max(rows)) + 1
        if c0 < 0 or r0 < 0 or c1 >= ds.width or r1 >= ds.height:
            raise NoCoverage(f"{tile}: points outside the raster")
        a = ds.read(1, window=Window(c0, r0, c1 - c0 + 1, r1 - r0 + 1))
        nodata = ds.nodata
        out: list[float | None] = []
        for c, r in zip(cols, rows):
            cc, rr = math.floor(c), math.floor(r)
            fc, fr = c - cc, r - rr
            q = [float(a[rr - r0 + dr, cc - c0 + dc]) for dr in (0, 1) for dc in (0, 1)]
            if any((nodata is not None and v == nodata) or not math.isfinite(v) or v < -1000
                   for v in q):
                out.append(None)
                continue
            out.append((q[0] * (1 - fc) + q[1] * fc) * (1 - fr)
                       + (q[2] * (1 - fc) + q[3] * fc) * fr)
        return out


def _gdal_env() -> None:
    """GDAL settings for many small range reads of public COGs: no
    directory listing, no auth, retries, and a block cache large enough
    that the runways of a tile reuse its blocks. Set only where unset."""
    for k, v in {
        "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
        "CPL_VSIL_CURL_ALLOWED_EXTENSIONS": ".tif",
        "AWS_NO_SIGN_REQUEST": "YES",
        "GDAL_HTTP_MAX_RETRY": "5",
        "GDAL_HTTP_RETRY_DELAY": "2",
        "GDAL_HTTP_TIMEOUT": "60",
        "GDAL_CACHEMAX": "1024",
        "VSI_CACHE": "TRUE",
    }.items():
        os.environ.setdefault(k, v)


def add_3dep_profiles(db_path: str | Path, *, workers: int = 8, url: str = TILE_URL,
                      log: Callable[[str], None] = print) -> Result:
    """:func:`add_profiles` against the real 3DEP tiles (or a local tree
    laid out like them, ``url`` naming each tile's path with ``{tile}``)."""
    dem = ThreeDep(url=url)

    def sampler(points):
        return dem(points)

    res = add_profiles(db_path, sampler, workers=workers, group=dem.group,
                       end_group=dem.close_thread, log=log)
    log(f"  3DEP tiles read: {len(dem.tiles_read)}")
    return res


# --- the pack-wide check: profiles against NASR touchdown-zone elevations ----

#: The touchdown zone: the first 3,000 ft of the landing surface from the
#: landing threshold (FAA Order 8260.3, TDZE).
TDZ_LENGTH_M = 3000 * 0.3048


@dataclass
class TdzRow:
    site_no: str
    rwy_id: str
    end_id: str
    tdze_ft: float            # NASR's published touchdown-zone elevation
    profile_max_ft: float     # highest profile height in that end's touchdown zone

    @property
    def diff_ft(self) -> float:
        return self.profile_max_ft - self.tdze_ft


def _max_between(h: Sequence[float], length_m: float, a_m: float, b_m: float) -> float:
    """Highest value of the piecewise-linear profile ``h`` (evenly spaced
    over ``length_m``) between ``a_m`` and ``b_m`` from its first point: the
    stored points inside the interval and the interpolated heights at its
    two ends, which is where the maximum of a piecewise-linear function is."""
    n = len(h)
    step = length_m / (n - 1)

    def at(d: float) -> float:
        x = min(max(d / step, 0.0), n - 1.0)
        k = min(int(x), n - 2)
        return h[k] + (h[k + 1] - h[k]) * (x - k)

    vals = [at(a_m), at(b_m)]
    vals += [h[i] for i in range(n) if a_m <= i * step <= b_m]
    return max(vals)


def tdz_check(con: sqlite3.Connection) -> list[TdzRow]:
    """For every runway end that has a profile and a NASR touchdown-zone
    elevation, the highest stored profile height in the first 3,000 ft from
    that end's landing threshold (the displaced threshold where NASR has
    one). TDZE is defined as exactly that highest elevation, so a real
    profile lands close to it; a profile that does not is the tail to
    explain."""
    rows = con.execute(
        "SELECT p.site_no, p.rwy_id, p.from_end_id, p.heights_ft, "
        "       e.end_id, e.tdz_elev_ft, COALESCE(e.displaced_thr_len_ft, 0), "
        "       a.lat, a.lon, b.lat, b.lon "
        "FROM runway_profiles p "
        "JOIN runway_ends e ON e.site_no = p.site_no AND e.rwy_id = p.rwy_id "
        "JOIN runway_ends a ON a.site_no = p.site_no AND a.rwy_id = p.rwy_id "
        "                  AND a.end_id = p.from_end_id "
        "JOIN runway_ends b ON b.site_no = p.site_no AND b.rwy_id = p.rwy_id "
        "                  AND b.end_id = p.to_end_id "
        "WHERE e.tdz_elev_ft IS NOT NULL").fetchall()
    out = []
    for site, rwy, from_end, hj, end, tdze, disp_ft, la0, lo0, la1, lo1 in rows:
        h = json.loads(hj)
        length = distance_m(la0, lo0, la1, lo1)
        start = min(float(disp_ft) * 0.3048, length)
        stop = min(start + TDZ_LENGTH_M, length)
        if end != from_end:
            h = h[::-1]
        out.append(TdzRow(site, rwy, end, float(tdze), _max_between(h, length, start, stop)))
    return out


def tdz_summary(rows: Sequence[TdzRow]) -> str:
    d = sorted(r.diff_ft for r in rows)
    if not d:
        return "touchdown zones: no runway end has both a profile and a NASR TDZE"
    a = sorted(abs(x) for x in d)
    within = lambda t: sum(1 for x in a if x <= t)  # noqa: E731
    return (f"touchdown zones: {len(d):,} ends; profile max minus NASR TDZE ft "
            f"p1 {_pct(d, 1):+.1f} p50 {_pct(d, 50):+.1f} p99 {_pct(d, 99):+.1f}; "
            f"|diff| <= 1 ft {within(1.0) / len(d):.1%}, <= 3 ft {within(3.0) / len(d):.1%}, "
            f"max {a[-1]:.1f}")
