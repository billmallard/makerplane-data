# SPDX-License-Identifier: Apache-2.0
"""Device acceptance probe: open a pack with the device's own reader.

Run as a separate process, never imported by packtools itself::

    PYTHONPATH=<pyEfis checkout>/src python -m packtools.device_probe KIND PACK

pyEfis is GPL; this repo's tools are Apache-2.0 and do not vendor it (see
``packtools/build/__init__.py``). The probe reaches the reader the device
runs through a separate pyEfis checkout on ``PYTHONPATH``, in its own
process, the same way the builders run ``pyEfis/tools`` by path. The gnss
pack's reader is fix-gateway's (``fixgw/raim/pack.py``, RAIM3; GPL too),
reached the same way through a fix-gateway checkout. It prints
one JSON object on stdout::

    {"opened": true, "queries": [{"query": "...", "count": 10, "min": 1, "ok": true}]}

or ``{"opened": false, "error": "..."}``. ``packtools.report`` runs it and
turns the result into the ACC-001 check.

The query set is fixed per kind, so the result is comparable across
editions. Each query is a place a full-coverage pack must have data; a
states-limited build published as full coverage (makerplane-data#60) or a
pack missing a whole state (#17) returns nothing there.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import sys
import tempfile
import types
import zipfile
from pathlib import Path

# (label, lat, lon, range_nm). Major airports and cities spread across the
# coverage area; the 10-20 nm radius keeps each query local.
_US_POINTS = [("Denver", 39.86, -104.67), ("Seattle", 47.45, -122.31),
              ("Atlanta", 33.64, -84.43), ("Los Angeles", 34.05, -118.25),
              ("Chicago", 41.88, -87.63)]
_CA_POINTS = [("Toronto", 43.68, -79.63), ("Vancouver", 49.19, -123.18)]
_WATER_POINTS = [("Puget Sound", 47.6, -122.4), ("Lake Michigan", 41.88, -87.5),
                 ("Lake Ontario", 43.6, -79.3)]
# Rivers: places on rivers away from the metros above, read the way the
# moving map's 60 NM band reads them (rivers only).
_RIVER_POINTS = [("St. Louis", 38.63, -90.18), ("Portland", 45.62, -122.68),
                 ("Sacramento", 38.58, -121.51), ("Chattanooga", 35.06, -85.31)]
_NAVAID_IDENTS = ("DEN", "SEA", "LAX")
_AIRWAY_IDENTS = ("V23", "J80", "V1")


def _q(label: str, count: int, minimum: int = 1, *, exact: bool = False) -> dict:
    ok = count == minimum if exact else count >= minimum
    return {"query": label, "count": count, "min": minimum, "ok": ok}


def _probe_airports(path, points):
    from pyefis.instruments.ai.airport_db import NASRAirportDB
    db = NASRAirportDB(path, paved_only=False)
    if not db.ready:
        return False, []
    return True, [_q(f"airports within 20 nm of {name}",
                     len(list(db.airports_in_range(lat, lon, 20))))
                  for name, lat, lon in points]


def _waypoint_index(**kw):
    from pyefis.flightplan.waypoints import WaypointIndex
    tmp = Path(tempfile.mkdtemp(prefix="probe-"))
    idx = WaypointIndex(user_file=tmp / "user.json", recent_file=tmp / "recent.json", **kw)
    return idx, idx.wait_ready(120)


def probe_navdata(path):
    opened, qs = _probe_airports(path, _US_POINTS)
    if opened:
        idx, ready = _waypoint_index(airports_db_path=path)
        qs.append(_q("ident lookup DEN (Denver Intl)", len(idx.lookup("DEN")) if ready else 0))
    return opened, qs


def probe_airports(path):
    return _probe_airports(path, _CA_POINTS)


def probe_navaids(path):
    idx, ready = _waypoint_index(navaids_db_path=path)
    if not ready:
        return False, []
    return True, [_q(f"ident lookup {i}", len(idx.lookup(i))) for i in _NAVAID_IDENTS]


def probe_obstacles(path):
    from pyefis.instruments.ai.obstacle_db import ObstacleDB
    db = ObstacleDB(path)
    if not db.ready:
        return False, []
    return True, [_q(f"obstacles within 10 nm of {name}",
                     len(list(db.obstacles_in_range(lat, lon, 10))))
                  for name, lat, lon in _US_POINTS]


def probe_procedures(path):
    from pyefis.flightplan.airways import AirwayGraph
    g = AirwayGraph(path)
    if not g.ready:
        return False, []
    try:
        return True, [_q(f"airway legs {i}", len(g.legs(i))) for i in _AIRWAY_IDENTS]
    finally:
        g.close()


def probe_highways(path):
    from pyefis.instruments.ai.highway_db import HighwayDB
    db = HighwayDB(path)
    if not db.ready:
        return False, []
    return True, [_q(f"road lines within 10 nm of {name}",
                     len(list(db.polylines_in_range(lat, lon, 10))))
                  for name, lat, lon in _US_POINTS]


def probe_rivers(path):
    from pyefis.instruments.ai.highway_db import HighwayDB
    db = HighwayDB(path)
    if not db.ready:
        return False, []
    return True, [_q(f"river lines within 10 nm of {name}",
                     len(list(db.polylines_in_range(lat, lon, 10, classes=("river",)))))
                  for name, lat, lon in _RIVER_POINTS]


def probe_water(path):
    from pyefis.instruments.ai.water_db import WaterDB
    db = WaterDB(path)
    if not db.ready:
        return False, []
    return True, [_q(f"water polygons within 10 nm of {name}",
                     len(list(db.polygons_in_range(lat, lon, 10))))
                  for name, lat, lon in _WATER_POINTS]


def _import_reader(module: str):
    """Import a pyEfis reader module without running its package's
    ``__init__``. ``pyefis.instruments.map`` is the map widget and imports
    PyQt6 at the top; the airspace reader inside it does not, and the build
    host has no Qt. The module imported is the one the device runs, byte for
    byte; only the widget beside it is skipped."""
    pkg = module.rpartition(".")[0]
    if pkg not in sys.modules:
        spec = importlib.util.find_spec(pkg)
        if spec is None or spec.submodule_search_locations is None:
            raise ImportError(f"no package {pkg}")
        stub = types.ModuleType(pkg)
        stub.__path__ = list(spec.submodule_search_locations)
        sys.modules[pkg] = stub
    return importlib.import_module(module)


def probe_airspace(path):
    m = _import_reader("pyefis.instruments.map.airspace_db")
    db = m.AirspaceDB(path)
    if not db.ready:
        return False, []
    return True, [_q(f"Class B sectors within 20 nm of {name} (box test)",
                     len(db.in_range(lat, lon, 20, categories=(m.CLASS_B,))))
                  for name, lat, lon in _US_POINTS]


def probe_terrain(path):
    """Extract the smallest piece the SVS reads (one native tile, or the
    coarsest mosaic level) and load it through ``svs.TileCache``."""
    from pyefis.instruments.ai.svs import TileCache
    from packtools.regions import tile_sw_corner
    root = Path(tempfile.mkdtemp(prefix="probe-terrain-"))
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        native = sorted(n for n in names if n.endswith(".hgt") and not n.startswith(".mip/"))
        mosaic = sorted((n for n in names if n.startswith(".mip/mosaic/L") and n.endswith(".hgt")),
                        key=lambda n: int(Path(n).stem[1:]))
        if native:
            member = native[0]
            # The grid side the member's size implies, the side TER-001 checks.
            side = int(round((z.getinfo(member).file_size / 2) ** 0.5))
            for n in (member, member[:-4] + ".wmask"):
                if n in names:
                    z.extract(n, root)
            lat, lon = tile_sw_corner(Path(member).stem)
            tile = TileCache(root).get(lat, lon)
            n = 0 if tile is None else int(tile.shape[0])
            return True, [_q(f"native tile {Path(member).stem} loads with grid side {side}",
                             n, side, exact=True)]
        if mosaic:
            member = mosaic[-1]
            level = int(Path(member).stem[1:])
            stem = member[:-4]
            for ext in (".hgt", ".json", ".wmask"):
                if stem + ext in names:
                    z.extract(stem + ext, root)
            tc = TileCache(root)
            m = tc.get_mosaic(level)
            mask = tc.get_mosaic_mask(level)
            return True, [_q(f"mosaic level {level} loads", 0 if m is None else 1),
                          _q(f"mosaic level {level} water mask loads", 0 if mask is None else 1)]
    return True, [_q("terrain tiles present", 0)]


def _chart_tile_key(member: str):
    """``(tier, k, ty, tx)`` of a chart pack member ``sec/k2/N39W105/1_3.png``,
    the inverse of pyEfis's ``chart_tiles.member_name``; None for any other
    member."""
    parts = member.split("/")
    if len(parts) != 4 or not parts[1].startswith("k") or not parts[3].endswith(".png"):
        return None
    from packtools.regions import tile_sw_corner
    k = int(parts[1][1:])
    lat, lon = tile_sw_corner(parts[2])
    i, j = (int(x) for x in parts[3][:-4].split("_"))
    n = 1 << k
    return parts[0], k, lat * n + i, lon * n + j


def probe_charts(path):
    """Open the pack with ``map.chart_tiles.ChartTiles``, laid out as the
    device installs it (``<pack id>/current/charts.pack``). For every level
    the pack carries, decode its largest tile (the one with the most chart
    in it; the first in name order is an edge tile, mostly transparent),
    then compose a window over that whole tile at its own pitch, as the
    chart layer does, and count the pixels it draws. The reader decodes with
    Qt, so the probe needs PyQt6."""
    import numpy as np
    m = _import_reader("pyefis.instruments.map.chart_tiles")
    root = Path(tempfile.mkdtemp(prefix="probe-charts-"))
    cur = root / "charts" / "probe" / "current"
    cur.mkdir(parents=True)
    (cur / "charts.pack").symlink_to(Path(path).resolve())
    ct = m.ChartTiles(root / "charts")
    if not ct.ready:
        return False, []
    with zipfile.ZipFile(path) as z:
        best = {}
        for info in z.infolist():
            key = _chart_tile_key(info.filename)
            if key is not None and info.file_size > best.get(key[:2], (-1, None))[0]:
                best[key[:2]] = (info.file_size, key)
    queries = []
    for (tier, k), (_size, key) in sorted(best.items()):
        tile = ct.tile(*key)
        queries.append(_q(f"{tier} k={k} tile {m.member_name(*key)} decodes",
                          0 if tile is None else 1))
        n = 1 << k
        step = 1.0 / (n * m.TILE)               # degrees per tile pixel
        lats = (key[2] + 1) / n - (np.arange(m.TILE) + 0.5) * step
        lons = key[3] / n + (np.arange(m.TILE) + 0.5) * step
        drawn = int(np.count_nonzero(ct.compose(lats, lons, k)))
        queries.append(_q(f"{tier} k={k} window over it draws pixels", drawn))
    if not queries:
        queries.append(_q("chart tiles present", 0))
    return True, queries


#: PLATEPUB1: per plates region, approaches the pilot loads and the CIFP
#: ident the Flight Plan page's CHARTS key looks the plate up by, as
#: (airport, CIFP approach ident, the chart it must find). Each airport lies
#: in that region's regions.yaml box; us-east carries the bench's KTRI
#: RNAV (GPS) RWY 09.
PLATE_APPROACHES = {
    "us-east": [("KTRI", "R09", "RNAV (GPS) RWY 09"), ("KATL", "I08L", "ILS OR LOC RWY 08L")],
    "us-south": [("KDFW", "R17C", "RNAV (GPS) RWY 17C"), ("KTRI", "R09", "RNAV (GPS) RWY 09")],
    "us-central": [("KMSP", "I30L", "ILS OR LOC RWY 30L"), ("KMCI", "I09", "ILS OR LOC RWY 09")],
    "us-west": [("KSEA", "R16L-Y", "RNAV (GPS) Y RWY 16L"), ("KDEN", "R16L-Y", "RNAV (GPS) Y RWY 16L")],
    "alaska": [("PANC", "R15", "RNAV (GPS) RWY 15"), ("PAFA", "I02L", "ILS OR LOC RWY 02L")],
}
#: Pixels darker than mid-grey a rendered plate must show, at the probe's
#: 600 x 900: a d-TPP page is mostly white, but its ink runs to tens of
#: thousands of pixels; a blank or unreadable page gives none.
PLATE_INK_MIN = 2000


def probe_plates(path):
    """Install the pack as the device does (``plates/<pack id>/current/
    plates.sqlite``) and open the directory with pyEfis's
    ``flightplan.plates.PlateIndex``, the reader the CHARTS key uses. For
    each of the region's :data:`PLATE_APPROACHES`, look the plate up by its
    CIFP ident (``plate_for_approach``, the CHARTS key's own call), read its
    PDF, and draw page 1 with the viewer's ``PlateRenderer`` (Qt PDF); and
    find the airport diagram. The renderer needs PyQt6 with QtPdf."""
    from packtools import packmeta
    plates = _import_reader("pyefis.flightplan.plates")
    render = _import_reader("pyefis.instruments.flight_plan.plate_render")
    meta = packmeta.read(path)
    region = meta.id.removeprefix("plates-")
    root = Path(tempfile.mkdtemp(prefix="probe-plates-"))
    cur = root / "plates" / meta.id / "current"
    cur.mkdir(parents=True)
    (cur / "plates.sqlite").symlink_to(Path(path).resolve())
    index = plates.PlateIndex(root / "plates")
    if not index.ready:
        return False, []
    approaches = PLATE_APPROACHES.get(region)
    if not approaches:
        return True, [_q(f"approaches known for region {region!r}", 0)]
    from PyQt6.QtGui import QGuiApplication
    app = QGuiApplication.instance() or QGuiApplication(["probe"])  # noqa: F841
    renderer = render.PlateRenderer()
    queries = []
    for airport, ident, chart in approaches:
        plate = index.plate_for_approach(airport, ident)
        found = plate is not None and plate.chart_name == chart
        queries.append(_q(f"{airport} {ident}: CHARTS finds {chart}", int(found)))
        ink = 0
        if found:
            image = renderer.render(plate.pdf_name, lambda n=plate.pdf_name: index.pdf_bytes(n),
                                    600, 900)
            if image is not None:
                ink = _dark_pixels(image)
        queries.append(_q(f"{airport} {chart}: page 1 draws ink", ink, PLATE_INK_MIN))
        queries.append(_q(f"{airport} airport diagram", int(index.airport_diagram(airport) is not None)))
    return True, queries


def _dark_pixels(image) -> int:
    """Pixels of a ``QImage`` darker than mid-grey."""
    import numpy as np
    from PyQt6.QtGui import QImage
    img = image.convertToFormat(QImage.Format.Format_Grayscale8)
    w, h, stride = img.width(), img.height(), img.bytesPerLine()
    buf = np.frombuffer(img.constBits().asstring(stride * h), dtype=np.uint8)
    return int(np.count_nonzero(buf.reshape(h, stride)[:, :w] < 128))


def probe_gnss(path):
    """fix-gateway's RAIM reader over the pack (``fixgw.raim.pack.load``, the
    module RAIM3 reads ``gnss/current/gnss.json`` with). It refuses a pack it
    cannot use whole, so opening is most of the test; the queries check that
    it kept every satellite and outage, and read the almanac's week as the
    builder resolved it (the YUMA week is mod 1024)."""
    import datetime as dt
    from packtools import gnss
    reader = importlib.import_module("fixgw.raim.pack")
    pack = reader.load(path)
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    toa = dt.datetime.fromisoformat(doc["almanac"]["toa_gps"].replace("Z", "+00:00"))
    toa_s = (toa - gnss.GPS_EPOCH).total_seconds()
    satellites = len(doc["almanac"]["satellites"])
    outages = len(doc["nanu"]["outages"])
    return True, [
        _q(f"almanac satellites read (the pack holds {satellites})", len(pack.entries),
           satellites, exact=True),
        _q(f"NANU outage windows read (the pack holds {outages})", len(pack.exclusions),
           outages, exact=True),
        _q("almanac time of applicability equals the pack's toa_gps",
           int(pack.toa_gps_seconds == toa_s), 1, exact=True),
    ]


PROBES = {
    "navdata": probe_navdata, "airports": probe_airports, "navaids": probe_navaids,
    "obstacles": probe_obstacles, "procedures": probe_procedures,
    "highways": probe_highways, "rivers": probe_rivers, "water": probe_water,
    "terrain": probe_terrain, "airspace": probe_airspace, "charts": probe_charts,
    "plates": probe_plates, "gnss": probe_gnss,
}


def run(kind: str, path: str) -> dict:
    probe = PROBES.get(kind)
    if probe is None:
        return {"opened": False, "error": f"no device probe for kind {kind!r}"}
    try:
        opened, queries = probe(path)
    except ImportError as e:
        # The reader could not be loaded at all: an environment problem
        # (no pyEfis or fix-gateway on PYTHONPATH, a missing dependency), not
        # a pack defect.
        return {"opened": False, "unavailable": True, "error": f"{type(e).__name__}: {e}"}
    except Exception as e:                       # the reader choked on the pack
        return {"opened": False, "error": f"{type(e).__name__}: {e}"}
    if not opened:
        return {"opened": False, "error": "the device reader reported not ready"}
    return {"opened": True, "queries": queries}


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        print("usage: python -m packtools.device_probe KIND PACK", file=sys.stderr)
        return 2
    print(json.dumps(run(argv[0], argv[1])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
