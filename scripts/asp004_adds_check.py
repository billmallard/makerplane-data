# SPDX-License-Identifier: Apache-2.0
"""Check ASP-004's declared exceptions against the FAA's ADDS airspace
(AER-7408): for each airspace in report.ASP_ARP_EXCEPTIONS, does ADDS, which
is built from NASR rather than CIFP, also leave the airport outside?

    python scripts/asp004_adds_check.py AIRPORTS_PACK

The airport position comes from the NASR airports pack, as in ASP-004.
Needs network access to services6.arcgis.com (the ADDS feature service
scripts/airspace_adds_diff.py uses)."""

import json
import sqlite3
import sys
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from packtools import report  # noqa: E402

_URL = ("https://services6.arcgis.com/ssFJjBXIUyZDrSYZ/arcgis/rest/services/"
        "Class_Airspace/FeatureServer/0/query")
_CLASS = {"T": "B", "A": "C", "Z": "D"}


def _inside(lat, lon, polygon) -> bool:
    """Inside the outer ring and outside every hole."""
    rings = [r for r in polygon]
    return (report._point_in_ring(lat, lon, rings[0])
            and not any(report._point_in_ring(lat, lon, h) for h in rings[1:]))


def main(argv=None) -> int:
    apts_path = (argv or sys.argv[1:])[0]
    con = sqlite3.connect(f"file:{apts_path}?mode=ro", uri=True)
    airports = {r[0]: (r[1], r[2], r[3] or "") for r in con.execute(
        "SELECT icao, lat, lon, state FROM airports")}
    con.close()
    print("| Airspace | ADDS features (same class) | airport inside any of them |")
    print("|---|---:|---|")
    for ident in sorted(report.ASP_ARP_EXCEPTIONS):
        _c, _s, region, typ, desig = ident.split("-", 4)
        pos = report._asp_airport(desig, region, airports)
        ids = {desig, desig[1:]}
        where = " OR ".join(f"IDENT='{i}'" for i in sorted(ids))
        q = urllib.parse.urlencode({"where": f"({where}) AND CLASS='{_CLASS[typ]}'",
                                    "outFields": "IDENT,NAME,CLASS,LOWER_VAL,UPPER_VAL",
                                    "f": "geojson", "outSR": "4326"})
        with urllib.request.urlopen(f"{_URL}?{q}", timeout=60) as r:
            feats = json.load(r)["features"]
        held = False
        for f in feats:
            g = f["geometry"]
            polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
            held = held or any(_inside(pos[0], pos[1], p) for p in polys)
        print(f"| {ident} | {len(feats)} | {'yes' if held else 'no'} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
