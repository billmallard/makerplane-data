# SPDX-License-Identifier: Apache-2.0
"""Split a Sectional's residual into the FAA's drawing and our pipeline.

    python srcdiff.py AIRPORTS_PACK REMEASURE.json EDITION_DIR OUT.json "A SEC.tif|B SEC.tif"

For every disc airport ``remeasure.py`` found in the tiles, the same disc
filter is run on the FAA GeoTIFF itself (EDITION_DIR holds the unzipped
edition, one directory per zip). ``src_*`` is then the FAA's drawing against
NASR, and ``pipe_*`` our tiles against the GeoTIFF: what the crop, warp and
tile steps add. Discs only; ring airports are left out.
"""

import json
import math
import sys
from pathlib import Path

import numpy as np

from packtools import chart_registration as reg
from packtools import vfr_crops
from packtools.make_charts import read_chart

airports, measured, edition, out_path = sys.argv[1:5]
table = vfr_crops.load()
every = {a.ident: a for a in reg.load_airports(airports)}
tiles = json.load(open(measured))["found_all"]
out = {}
for f in sys.argv[5].split("|"):
    if not tiles.get(f) or "SEC" not in f:
        continue
    crop = table.crops[f]
    index, pal, ras, _ = read_chart(next(Path(edition).glob(f"*/{f}")))
    res = abs(ras.transform[1])
    ink_pal = reg.ink_of(pal)
    rows = []
    for ident, e_t, n_t, _ in tiles[f]:
        a = every[ident]
        if a.symbol != "disc":
            continue
        c, r = ras.latlon_to_pixel(a.lat, a.lon)
        h = int(reg.margin_px(a, crop.product, res)) + 2
        ci, ri = math.floor(c), math.floor(r)
        ink = ink_pal[index[ri - h:ri + h + 2, ci - h:ci + h + 2]]
        kern = reg.disc_kernel(ink.shape, res, res, reg.SYMBOL_RADIUS_SRC_PX * res)
        got = reg.find_best(reg.score_map(ink, kern), c - (ci - h) - 0.5, r - (ri - h) - 0.5,
                            reg.SEARCH_SRC_PX, reg.SEARCH_SRC_PX, reg.MIN_SCORE["disc"])
        if got is None:
            continue
        x, y, _ = got
        la, lo = ras.pixel_to_latlon(x + ci - h + 0.5, y + ri - h + 0.5)
        e_s = (lo - a.lon) * math.cos(math.radians(a.lat)) * 111195.0
        n_s = (la - a.lat) * 111195.0
        rows.append((e_s, n_s, e_t - e_s, n_t - n_s))
    if not rows:
        continue
    d = np.array(rows)
    pipe = np.hypot(d[:, 2], d[:, 3])
    out[f] = {"n": len(rows),
              "src_median_m": float(np.median(np.hypot(d[:, 0], d[:, 1]))),
              "src_med_e": float(np.median(d[:, 0])), "src_med_n": float(np.median(d[:, 1])),
              "pipe_median_m": float(np.median(pipe)), "pipe_p90_m": float(np.percentile(pipe, 90)),
              "pipe_max_m": float(pipe.max()),
              "pipe_med_e": float(np.median(d[:, 2])), "pipe_med_n": float(np.median(d[:, 3]))}
    print(f, {k: round(v, 1) for k, v in out[f].items()})
with open(out_path, "w") as fh:
    json.dump(out, fh, indent=1)
