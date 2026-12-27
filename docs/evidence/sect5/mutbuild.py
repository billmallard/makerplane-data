# SPDX-License-Identifier: Apache-2.0
"""A real partial build with the warp moved N source px: does the gate stop it?

    python mutbuild.py N WORK AIRPORTS_PACK

WORK/zip holds ``Denver.zip`` and ``Denver_TAC.zip`` for the 2026-12-24
edition. The warp samples every tile pixel N source rows lower, so the chart
lands N px north of where it belongs: a pipeline regression the floor and
palette checks cannot see. N=0 is the baseline.
"""

import datetime as dt
import json
import sys

from packtools import cycles
from packtools import make_charts as mc

shift, work, airports = float(sys.argv[1]), sys.argv[2], sys.argv[3]
real = mc.lcc_forward_grid
if shift:
    def moved(raster, lats, lons):
        cols, rows = real(raster, lats, lons)
        return cols, rows + shift
    mc.lcc_forward_grid = moved
try:
    res = mc.run(cycle=cycles.vfr_cycle(dt.date(2026, 12, 24)), out_dir=work + "/out", work_dir=work,
                 only_regions=["us-west"], only_charts=["Denver", "Denver TAC.tif"], jobs=8,
                 keep_downloads=True, airports=airports, log=lambda *a: None)
    print(f"shift {shift} px: PASS, packs {[p.path.name for p in res.packs]}")
    rep = res.report
except mc.ChartsBuildError as e:
    print(f"shift {shift} px: FAIL, no pack written")
    for p in e.problems:
        print("  " + p)
    rep = e.report
for f, c in rep["registration"]["charts"].items():
    print(f"  {f}: {c['found']}/{c['candidates']} median {c.get('median_m')} m, offset "
          f"{c.get('median_east_m')}E {c.get('median_north_m')}N")
with open(f"{work}/mut_{shift:g}.json", "w") as fh:
    json.dump(rep, fh, indent=1)
