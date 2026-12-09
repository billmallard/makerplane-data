# SPDX-License-Identifier: Apache-2.0
"""SECT1 throwaway: project the Denver measurements onto every region.

Inputs (all in this directory): charts_1029.json (each chart zip's size and
its FGDC footprint per sheet, read by HTTP Range from the 2026-10-29
edition), denver_sec_measure.json and denver_tac_measure.json (the output
of measure_vfr_tiles.py). Run from the repo root so packtools imports.

    python docs/evidence/sect1/project_regions.py

Estimate A: 1-degree cells whose centre lies in any Sectional footprint,
assigned by SW corner (regions.py's rule), times Denver's bytes/deg^2.
Estimate B: each Sectional's zip bytes, weighted by the share of its
footprint inside the region, times Denver's tiled/download ratio.
TAC: sheets (not FLY) by centre, footprint area x Denver's crop ratio x
Denver's TAC bytes/deg^2.
"""

import json
import math
import os

from packtools.regions import load_regions

HERE = os.path.dirname(os.path.abspath(__file__))
DENVER_ZIP = 80596404
DENVER_TAC_BOX = (-105.974544, -103.704563, 40.631878, 38.958162)  # W E N S


def load(name):
    with open(os.path.join(HERE, name)) as f:
        return json.load(f)


def main():
    charts = load("charts_1029.json")
    sec, tac = load("denver_sec_measure.json"), load("denver_tac_measure.json")
    lv = sec["levels"]
    pyramid = sum(lv[k]["png8_bytes"] for k in ("2", "1", "0"))
    per_deg2 = pyramid / (4.25 * 7)                       # Denver neatline
    ratio = pyramid / DENVER_ZIP
    tac_area = tac["levels"]["3"]["covered_px"] / 5120 ** 2
    tac_per_deg2 = tac["levels"]["3"]["png8_bytes"] / tac_area
    w, e, n, s = DENVER_TAC_BOX
    crop = tac_area / ((e - w) * (n - s))

    cells = set()
    for c in charts.values():
        if c["kind"] != "sectional":
            continue
        for sh in c["sheets"]:
            w, e, n, s = sh["wens"]
            if w > 0 or e < w:      # E-hemisphere / antimeridian sheets
                continue
            for la in range(math.floor(s), math.ceil(n)):
                for lo in range(math.floor(w), math.ceil(e)):
                    if w <= lo + 0.5 <= e and s <= la + 0.5 <= n:
                        cells.add((la, lo))

    print("region cells secA_GB secB_GB tacs tac_GB")
    for key, r in load_regions().items():
        la0, lo0, la1, lo1 = r.bbox
        ncell = sum(1 for la, lo in cells if r.contains(la, lo))
        zb = 0.0
        tacs, tac_deg2 = 0, 0.0
        for c in charts.values():
            for sh in c["sheets"]:
                w, e, n, s = sh["wens"]
                if w > 0 or e < w:
                    continue
                if c["kind"] == "sectional" and sh is c["sheets"][0]:
                    ow = max(0.0, min(e, lo1) - max(w, lo0))
                    oh = max(0.0, min(n, la1) - max(s, la0))
                    zb += c["zip_bytes"] * ow * oh / ((e - w) * (n - s))
                if c["kind"] == "tac" and "FLY" not in sh["name"]:
                    cy, cx = (n + s) / 2, (w + e) / 2
                    if la0 <= cy <= la1 and lo0 <= cx <= lo1:
                        tacs += 1
                        tac_deg2 += (e - w) * (n - s) * crop
        print(f"{key} {ncell} {ncell * per_deg2 / 1e9:.2f} {zb * ratio / 1e9:.2f} "
              f"{tacs} {tac_deg2 * tac_per_deg2 / 1e9:.2f}")


if __name__ == "__main__":
    main()
