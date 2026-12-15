# SPDX-License-Identifier: Apache-2.0
"""VFR chart crop table: where each FAA Sectional and TAC raster is cut (SECT3).

Each FAA VFR GeoTIFF is the whole printed sheet: the map, its collar, the
legend and the margin notes. Its FGDC bounding box covers all of that, so
it cannot be the crop. ``packtools/data/vfr_crops.yaml`` says where each
sheet's map is:

- **Sectional**: four lat/lon corners. They start from the corner
  coordinates the FAA chart specification publishes for every Sectional
  (IAC 2, Table 1.3) and are moved inward where the printed neatline sits
  inside them (docs/vfr_crops.md). The edges are straight lines in the
  chart's own Lambert projection, which is how the neatline is printed,
  so they are straight lines in pixel space too.
- **TAC**: a pixel quad, measured on the raster. TAC neatlines are not on
  round graticule lines and the specification publishes no corners.

A sheet may also carry **masks** (SECT3b): pixel rectangles over an inset,
a legend panel or an elevation-tint box printed inside the neatline. A crop
cannot remove them, and tiled as they stand they would show a patch at the
wrong scale in the wrong place. SECT4 (``make_charts``) leaves every masked
pixel transparent, so a masked TAC shows the Sectional beneath it.

Both kinds carry the raster they were reviewed on: its size, its affine
transform and its Lambert parameters. :func:`check_edition` runs on every
edition and fails a sheet when

- its crop no longer lies inside its raster;
- a mask falls outside its crop or its raster, or its crop line cuts across
  the mask's side and so leaves a sliver of the inset (:func:`mask_problems`);
- its raster's size or georeferencing differs from the one the crop was
  reviewed against (the FAA re-cut the sheet, so the review is stale and
  a pixel quad may now point at the wrong pixels);
- it is missing from the edition, or the edition carries a sheet the table
  neither crops nor excludes.

Everything here is pure: :class:`RasterInfo` is plain numbers, and the
Lambert projection is computed here rather than by GDAL, so the tests need
no network and no rasterio. :func:`raster_info` is the one adapter that
reads a real GeoTIFF, and it imports rasterio only when called.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Mapping

import yaml

DATA = Path(__file__).resolve().parent / "data" / "vfr_crops.yaml"

#: corner order around a crop, clockwise on the page (image rows grow down).
CORNERS = ("nw", "ne", "se", "sw")

#: GRS80, the ellipsoid of NAD83, which every FAA VFR raster uses.
_GRS80_A = 6378137.0
_GRS80_F = 1 / 298.257222101

#: relative tolerance when comparing a raster's transform with the reviewed one.
_TRANSFORM_RTOL = 1e-9


@dataclass(frozen=True)
class Lcc:
    """Lambert Conformal Conic (2SP) parameters, degrees and metres."""
    lat_0: float
    lon_0: float
    lat_1: float
    lat_2: float
    x_0: float = 0.0
    y_0: float = 0.0

    def constants(self) -> tuple[float, float, float, float]:
        """``(e, n, a*F, rho0)``: the eccentricity and the cone constants
        that :meth:`forward` and :meth:`inverse` share (Snyder eqs. 15-1
        to 15-3, 14-15). ``make_charts`` uses them for its array warp."""
        a, f = _GRS80_A, _GRS80_F
        e = math.sqrt(f * (2 - f))

        def m(phi):
            return math.cos(phi) / math.sqrt(1 - (e * math.sin(phi)) ** 2)

        p0, p1, p2 = (math.radians(v) for v in (self.lat_0, self.lat_1, self.lat_2))
        if abs(p1 - p2) < 1e-12:
            n = math.sin(p1)
        else:
            n = ((math.log(m(p1)) - math.log(m(p2)))
                 / (math.log(_t(p1, e)) - math.log(_t(p2, e))))
        af = a * m(p1) / (n * _t(p1, e) ** n)
        return e, n, af, af * _t(p0, e) ** n

    def forward(self, lat: float, lon: float) -> tuple[float, float]:
        """Project geodetic ``(lat, lon)`` on GRS80 to ``(x, y)`` metres.

        Snyder, *Map Projections: A Working Manual* (USGS PP 1395), eqs.
        15-1 to 15-10 and 14-15, the ellipsoidal form PROJ also uses.
        """
        e, n, af, rho0 = self.constants()
        rho = af * _t(math.radians(lat), e) ** n
        dlon = (lon - self.lon_0 + 180.0) % 360.0 - 180.0
        theta = n * math.radians(dlon)
        return (self.x_0 + rho * math.sin(theta),
                self.y_0 + rho0 - rho * math.cos(theta))

    def inverse(self, x: float, y: float) -> tuple[float, float]:
        """Projected ``(x, y)`` metres back to geodetic ``(lat, lon)``.

        Snyder eqs. 14-15/16 and 15-9 to 15-11; latitude by the usual
        fixed-point iteration on 7-9, to well under a millimetre."""
        e, n, af, rho0 = self.constants()
        dx, dy = x - self.x_0, rho0 - (y - self.y_0)
        rho = math.copysign(math.hypot(dx, dy), n)
        theta = math.atan2(dx, dy) if n > 0 else math.atan2(-dx, -dy)
        tt = (rho / af) ** (1 / n)
        phi = math.pi / 2 - 2 * math.atan(tt)
        for _ in range(20):
            s = e * math.sin(phi)
            nxt = math.pi / 2 - 2 * math.atan(tt * ((1 - s) / (1 + s)) ** (e / 2))
            done = abs(nxt - phi) < 1e-14
            phi = nxt
            if done:
                break
        return math.degrees(phi), math.degrees(theta / n) + self.lon_0


def _t(phi: float, e: float) -> float:
    s = e * math.sin(phi)
    return math.tan(math.pi / 4 - phi / 2) / ((1 - s) / (1 + s)) ** (e / 2)


@dataclass(frozen=True)
class RasterInfo:
    """What the check needs to know about one GeoTIFF: no pixels."""
    width: int
    height: int
    #: GDAL order: x = t0 + col*t1 + row*t2 ; y = t3 + col*t4 + row*t5
    transform: tuple[float, float, float, float, float, float]
    lcc: Lcc

    def to_pixel(self, x: float, y: float) -> tuple[float, float]:
        """Projected metres to ``(col, row)`` in pixel-edge coordinates."""
        t0, t1, t2, t3, t4, t5 = self.transform
        det = t1 * t5 - t2 * t4
        dx, dy = x - t0, y - t3
        return ((t5 * dx - t2 * dy) / det, (-t4 * dx + t1 * dy) / det)

    def latlon_to_pixel(self, lat: float, lon: float) -> tuple[float, float]:
        return self.to_pixel(*self.lcc.forward(lat, lon))

    def pixel_to_latlon(self, col: float, row: float) -> tuple[float, float]:
        t0, t1, t2, t3, t4, t5 = self.transform
        return self.lcc.inverse(t0 + col * t1 + row * t2, t3 + col * t4 + row * t5)

    def same_as(self, other: "RasterInfo") -> bool:
        """Same size, same georeferencing (within float noise)."""
        if (self.width, self.height) != (other.width, other.height):
            return False
        if self.lcc != other.lcc:
            return False
        return all(math.isclose(p, q, rel_tol=_TRANSFORM_RTOL, abs_tol=1e-9)
                   for p, q in zip(self.transform, other.transform))


@dataclass(frozen=True)
class Mask:
    """A pixel rectangle on the reviewed raster that SECT4 leaves transparent.
    Pixel-edge coordinates: it covers columns ``col0 <= c < col1`` and rows
    ``row0 <= r < row1``."""
    name: str
    col0: int
    row0: int
    col1: int
    row1: int

    def corners(self) -> list[tuple[int, int]]:
        """In :data:`CORNERS` order."""
        return [(self.col0, self.row0), (self.col1, self.row0),
                (self.col1, self.row1), (self.col0, self.row1)]


@dataclass(frozen=True)
class Crop:
    """One sheet's crop. ``corners`` are ``(lat, lon)`` for a Sectional and
    ``(col, row)`` pixels for a TAC, keyed by :data:`CORNERS`."""
    name: str
    product: str          # "sectional" | "tac"
    file: str             # the GeoTIFF's name inside the zip
    zip: str              # the FAA zip stem, e.g. "Denver_TAC"
    corners: dict
    raster: RasterInfo    # the raster the crop was reviewed against
    note: str = ""
    masks: tuple[Mask, ...] = ()

    def pixel_quad(self, raster: RasterInfo) -> list[tuple[float, float]]:
        """The crop's corners in ``raster``'s pixels, in :data:`CORNERS` order."""
        if self.product == "sectional":
            return [raster.latlon_to_pixel(*self.corners[c]) for c in CORNERS]
        return [tuple(self.corners[c]) for c in CORNERS]


@dataclass(frozen=True)
class Exclusion:
    file: str
    zip: str
    reason: str


@dataclass
class CropTable:
    reviewed_editions: list[str]
    crops: dict[str, Crop] = field(default_factory=dict)       # keyed by file
    excluded: dict[str, Exclusion] = field(default_factory=dict)

    def of(self, product: str) -> list[Crop]:
        return [c for c in self.crops.values() if c.product == product]


# --------------------------------------------------------------------------
# loading


def _raster(d: Mapping, where: str) -> RasterInfo:
    try:
        t = tuple(float(v) for v in d["transform"])
        lcc = Lcc(**{k: float(v) for k, v in d["lcc"].items()})
        r = RasterInfo(int(d["width"]), int(d["height"]), t, lcc)
    except (KeyError, TypeError, ValueError) as e:
        raise ValueError(f"{where}: bad raster block ({e})") from None
    if len(t) != 6:
        raise ValueError(f"{where}: transform needs 6 numbers")
    return r


def _corners(d: Mapping, keys: tuple[str, str], where: str) -> dict:
    if not isinstance(d, Mapping) or set(d) != set(CORNERS):
        raise ValueError(f"{where}: corners must be exactly {', '.join(CORNERS)}")
    out = {}
    for c in CORNERS:
        v = d[c]
        if not isinstance(v, Mapping) or set(v) != set(keys):
            raise ValueError(f"{where}.{c}: needs {keys[0]} and {keys[1]}")
        out[c] = (float(v[keys[0]]), float(v[keys[1]]))
    return out


def _masks(items, where: str) -> tuple[Mask, ...]:
    if items is None:
        return ()
    if not isinstance(items, list):
        raise ValueError(f"{where}.masks: must be a list")
    out, names = [], set()
    for i, d in enumerate(items):
        w = f"{where}.masks[{i}]"
        try:
            m = Mask(name=str(d["name"]).strip(),
                     **{k: d[k] for k in ("col0", "row0", "col1", "row1")})
        except (KeyError, TypeError):
            raise ValueError(f"{w}: needs name, col0, row0, col1 and row1") from None
        if not all(type(v) is int for v in (m.col0, m.row0, m.col1, m.row1)):
            raise ValueError(f"{w}: col0, row0, col1 and row1 must be whole pixels")
        if not m.name:
            raise ValueError(f"{w}: the name is empty")
        if m.name in names:
            raise ValueError(f"{w}: {m.name!r} listed twice")
        if not (m.col0 < m.col1 and m.row0 < m.row1):
            raise ValueError(f"{w} ({m.name}): needs col0 < col1 and row0 < row1")
        names.add(m.name)
        out.append(m)
    return tuple(out)


def load(path: str | os.PathLike = DATA) -> CropTable:
    """Read and validate the crop table. Raises ``ValueError`` on any defect."""
    with open(path, encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    if not isinstance(doc, Mapping) or doc.get("version") != 1:
        raise ValueError(f"{path}: expected version: 1")
    table = CropTable(reviewed_editions=[str(e) for e in doc.get("reviewed_editions", [])])
    for product, keys in (("sectional", ("lat", "lon")), ("tac", ("col", "row"))):
        for name, d in (doc.get(product) or {}).items():
            where = f"{product}.{name}"
            try:
                crop = Crop(name=name, product=product, file=d["file"], zip=d["zip"],
                            corners=_corners(d["corners"], keys, where),
                            raster=_raster(d["raster"], where), note=d.get("note", ""),
                            masks=_masks(d.get("masks"), where))
            except KeyError as e:
                raise ValueError(f"{where}: missing {e}") from None
            if crop.file in table.crops:
                raise ValueError(f"{where}: {crop.file} listed twice")
            table.crops[crop.file] = crop
    for d in doc.get("excluded") or []:
        try:
            ex = Exclusion(file=d["file"], zip=d["zip"], reason=d["reason"].strip())
        except (KeyError, AttributeError, TypeError):
            raise ValueError(f"excluded entry {d!r}: needs file, zip and reason") from None
        if not ex.reason:
            raise ValueError(f"excluded {ex.file}: the reason is empty")
        if ex.file in table.crops or ex.file in table.excluded:
            raise ValueError(f"excluded {ex.file}: listed twice")
        table.excluded[ex.file] = ex
    for crop in table.crops.values():
        problems = (_shape_problems(crop.pixel_quad(crop.raster))
                    or mask_problems(crop, crop.raster))
        if problems:
            raise ValueError(f"{crop.product}.{crop.name}: {problems[0]}")
    return table


# --------------------------------------------------------------------------
# checking


def _shape_problems(quad: list[tuple[float, float]]) -> list[str]:
    """A crop must be a convex quad, clockwise on the page, with real area."""
    n = len(quad)
    turns = []
    for i in range(n):
        (x0, y0), (x1, y1), (x2, y2) = quad[i], quad[(i + 1) % n], quad[(i + 2) % n]
        turns.append((x1 - x0) * (y2 - y1) - (y1 - y0) * (x2 - x1))
    if not all(t > 0 for t in turns):
        return ["corners are not a convex quad in nw, ne, se, sw order"]
    area = 0.5 * sum(quad[i][0] * quad[(i + 1) % n][1] - quad[(i + 1) % n][0] * quad[i][1]
                     for i in range(n))
    if area < 1000 * 1000:
        return [f"crop is only {area:.0f} px^2"]
    return []


def _side_distance(a, b, p) -> float:
    """Signed distance from ``p`` to the line ``a -> b``, positive on the
    inside of a crop whose corners run clockwise on the page."""
    (ax, ay), (bx, by) = a, b
    return ((bx - ax) * (p[1] - ay) - (by - ay) * (p[0] - ax)) / math.hypot(bx - ax, by - ay)


def mask_problems(crop: Crop, raster: RasterInfo) -> list[str]:
    """Problems with ``crop``'s masks on ``raster``; ``[]`` is a pass.

    A mask must lie inside the raster, and its centre inside the crop: a
    mask that falls outside its crop points at the wrong pixels. Each crop
    side is then compared with the mask side that faces it (north with
    ``row0``, east with ``col1``, south with ``row1``, west with ``col0``).
    Both ends of that mask side must lie inside the crop side, or both
    beyond it. An inset that reaches the neatline has its mask run past the
    crop line; where the line crosses the mask's side instead, the strip
    between them shows the inset (crop sides slant, mask sides do not).
    """
    problems = []
    quad = crop.pixel_quad(raster)
    for m in crop.masks:
        tag = f"{crop.file}: mask {m.name!r} [{m.col0}, {m.row0}, {m.col1}, {m.row1}]"
        if not (0 <= m.col0 and m.col1 <= raster.width and 0 <= m.row0 and m.row1 <= raster.height):
            problems.append(f"{tag} is outside the {raster.width}x{raster.height} raster")
            continue
        centre = ((m.col0 + m.col1) / 2, (m.row0 + m.row1) / 2)
        if any(_side_distance(quad[i], quad[(i + 1) % 4], centre) < 0 for i in range(4)):
            problems.append(f"{tag} falls outside its crop")
            continue
        corners = m.corners()
        for i, side in enumerate(("north", "east", "south", "west")):
            ends = (corners[i], corners[(i + 1) % 4])     # the mask side facing this crop side
            inside = [_side_distance(quad[i], quad[(i + 1) % 4], p) >= 0 for p in ends]
            if inside[0] != inside[1]:
                problems.append(f"{tag}: the crop's {side} side crosses the mask's {side} side, "
                                f"leaving a sliver of the inset; run the mask past the crop "
                                f"line or pull it inside")
    return problems


def check_sheet(crop: Crop, raster: RasterInfo) -> list[str]:
    """Problems with ``crop`` against this edition's ``raster``; ``[]`` is a pass.

    The crop's edges are straight in pixel space and the raster is a
    rectangle, so the crop lies inside it exactly when its four corners do.
    """
    problems = []
    if not raster.same_as(crop.raster):
        problems.append(
            f"{crop.file}: raster is {raster.width}x{raster.height} with transform "
            f"{list(raster.transform)}, not the {crop.raster.width}x{crop.raster.height} "
            f"raster this crop was reviewed on; re-review the crop (docs/vfr_crops.md)")
    quad = crop.pixel_quad(raster)
    problems += [f"{crop.file}: {p}" for p in _shape_problems(quad)]
    for c, (col, row) in zip(CORNERS, quad):
        if not (0 <= col <= raster.width and 0 <= row <= raster.height):
            problems.append(
                f"{crop.file}: {c} corner at pixel ({col:.1f}, {row:.1f}) is outside the "
                f"{raster.width}x{raster.height} raster")
    problems += mask_problems(crop, raster)
    return problems


def check_edition(table: CropTable, rasters: Mapping[str, RasterInfo | None]) -> list[str]:
    """Check one edition. ``rasters`` maps every GeoTIFF file name in the
    edition to its :class:`RasterInfo`, or ``None`` for a file with no
    georeferencing. Returns every problem; ``[]`` means the edition may be cut."""
    problems = []
    for file, crop in sorted(table.crops.items()):
        if file not in rasters:
            problems.append(f"{file}: in the crop table but not in this edition")
        elif rasters[file] is None:
            problems.append(f"{file}: has no georeferencing in this edition")
        else:
            problems += check_sheet(crop, rasters[file])
    for file in sorted(set(rasters) - set(table.crops) - set(table.excluded)):
        problems.append(f"{file}: new in this edition; crop it or exclude it with a reason")
    return problems


# --------------------------------------------------------------------------
# reading real rasters (build host only)


def raster_info(path: str | os.PathLike) -> RasterInfo | None:
    """Read a GeoTIFF's size and georeferencing. ``None`` when it has none.

    Needs rasterio, which is a build-host dependency only."""
    try:
        import rasterio
    except ImportError as e:  # pragma: no cover - depends on the host
        raise SystemExit("reading GeoTIFFs needs rasterio (pip install rasterio)") from e
    with rasterio.open(path) as ds:
        if ds.crs is None:
            return None
        p = ds.crs.to_dict()
        if p.get("proj") != "lcc":
            raise ValueError(f"{path}: expected a Lambert Conformal Conic raster, got {p}")
        lcc = Lcc(lat_0=float(p["lat_0"]), lon_0=float(p["lon_0"]),
                  lat_1=float(p["lat_1"]), lat_2=float(p.get("lat_2", p["lat_1"])),
                  x_0=float(p.get("x_0", 0)), y_0=float(p.get("y_0", 0)))
        t = ds.transform
        return RasterInfo(ds.width, ds.height, (t.c, t.a, t.b, t.f, t.d, t.e), lcc)


def scan_edition(root: str | os.PathLike) -> dict[str, RasterInfo | None]:
    """Every ``*.tif`` under ``root`` (an unpacked edition), by file name."""
    out: dict[str, RasterInfo | None] = {}
    for tif in sorted(Path(root).rglob("*.tif")):
        if tif.name in out:
            raise ValueError(f"{tif.name} appears twice under {root}")
        out[tif.name] = raster_info(tif)
    return out


def render(problems: Iterable[str], table: CropTable, n_rasters: int) -> str:
    problems = list(problems)
    masks = sum(len(c.masks) for c in table.crops.values())
    head = (f"vfr crops: {len(table.of('sectional'))} sectional, {len(table.of('tac'))} TAC, "
            f"{len(table.excluded)} excluded, {masks} masks; {n_rasters} GeoTIFFs in the edition")
    if not problems:
        return head + "\nOK: every crop lies inside its reviewed raster, every mask inside its crop"
    return "\n".join([head, f"FAIL: {len(problems)} problem(s)"] + [f"  {p}" for p in problems])
