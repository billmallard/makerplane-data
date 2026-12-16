# SPDX-License-Identifier: Apache-2.0
"""Region definitions and tile-to-region assignment.

Loads ``regions.yaml`` and answers two questions the pipeline asks:
  * which regions does this manifest advertise (the ``regions`` block)?
  * which region(s) does a given 1-degree terrain tile belong to?

bbox order everywhere is ``[lat_min, lon_min, lat_max, lon_max]``.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

# Ships inside the package so make-terrain works from any install (not just a
# repo checkout).
_DEFAULT_REGIONS = Path(__file__).resolve().parent / "regions.yaml"

_TILE_RE = re.compile(r"^([NS])(\d{2})([EW])(\d{3})")


@dataclass(frozen=True)
class Region:
    key: str
    name: str
    bbox: tuple[float, float, float, float]  # lat_min, lon_min, lat_max, lon_max

    def contains(self, lat: float, lon: float) -> bool:
        lat_min, lon_min, lat_max, lon_max = self.bbox
        return lat_min <= lat < lat_max and lon_min <= lon < lon_max


def load_regions(path: str | Path | None = None) -> dict[str, Region]:
    path = Path(path) if path else _DEFAULT_REGIONS
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out: dict[str, Region] = {}
    for key, val in (doc.get("regions") or {}).items():
        out[key] = Region(key=key, name=val.get("name", key), bbox=tuple(val["bbox"]))
    return out


def manifest_regions_block(regions: dict[str, Region]) -> dict[str, dict]:
    """The ``regions`` object embedded in the manifest."""
    return {r.key: {"name": r.name, "bbox": list(r.bbox)} for r in regions.values()}


def tile_sw_corner(tile_name: str) -> tuple[int, int]:
    """SW corner (lat, lon) of an SRTM/GLO-style tile name like ``N32W097``."""
    m = _TILE_RE.match(tile_name.upper())
    if not m:
        raise ValueError(f"unrecognised tile name: {tile_name!r}")
    ns, lat, ew, lon = m.groups()
    lat = int(lat) * (1 if ns == "N" else -1)
    lon = int(lon) * (1 if ew == "E" else -1)
    return lat, lon


def regions_for_tile(tile_name: str, regions: dict[str, Region]) -> list[str]:
    """Which region keys a tile belongs to (assigned by SW corner)."""
    lat, lon = tile_sw_corner(tile_name)
    return [r.key for r in regions.values() if r.contains(lat, lon)]


# Copernicus GLO-30 tiles inside the terrain regions, from the Copernicus tile
# list (scripts/make_glo30_tiles.py writes it; TER-007 reads it).
GLO30_TILES = Path(__file__).resolve().parent / "data" / "glo30_tiles.txt"


def tile_name(lat: int, lon: int) -> str:
    """The tile name whose SW corner is (lat, lon), e.g. ``N32W097``."""
    return f"{'N' if lat >= 0 else 'S'}{abs(lat):02d}{'E' if lon >= 0 else 'W'}{abs(lon):03d}"


def ocean_tiles(region: Region, path: str | Path | None = None) -> list[str] | None:
    """The 1-degree cells inside ``region`` that Copernicus publishes no GLO-30
    tile for: open ocean, which GLO-30 leaves out rather than ship as 0 m.

    Read from the committed tile list, not the HGT tree, so a tile the tree is
    missing (a source gap, TER-007's warn) is never called ocean. None when the
    list's ``# regions:`` header does not cover the region's bbox: the list was
    filtered to the bboxes it records, so past them its silence means nothing."""
    path = Path(path) if path else GLO30_TILES
    listed: set[str] = set()
    covered = None
    for ln in path.read_text(encoding="ascii").splitlines():
        if ln.startswith("# regions:"):
            for field in ln.split(":", 1)[1].split():
                key, _, box = field.partition("=")
                if key == region.key:
                    covered = tuple(float(v) for v in box.split(","))
        elif ln.strip() and not ln.startswith("#"):
            listed.add(ln.strip())
    b = region.bbox
    if covered is None or not (covered[0] <= b[0] and covered[1] <= b[1]
                               and b[2] <= covered[2] and b[3] <= covered[3]):
        return None
    cells = (tile_name(lat, lon)
             for lat in range(math.ceil(b[0]), math.ceil(b[2]))
             for lon in range(math.ceil(b[1]), math.ceil(b[3])))
    return sorted(c for c in cells if c not in listed)
