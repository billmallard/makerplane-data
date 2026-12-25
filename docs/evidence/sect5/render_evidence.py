# SPDX-License-Identifier: Apache-2.0
"""Render the SECT5 evidence pictures (docs/evidence/sect5/README.md).

    python render_evidence.py limits
        -> limits.png from registration_261224.json
    python render_evidence.py airports AIRPORTS_PACK OUT.png TREE:CHART:IDENT [...]
        -> one panel per airport, cut from a build tree's native tiles

In an airport panel the green cross is NASR's position (the ARP; for a TAC,
also the NASR runway centrelines, thin green). The cyan mark is where the
filter found the airport in the tiles (the disc or ring outline, or the
runway centrelines moved by the measured offset). Upscaled 2x, nearest
neighbour.
"""

import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent

# chart chrome (dataviz reference palette, light surface)
SURFACE, INK, INK2, MUTED, GRID, SERIES = "#fcfcfb", "#0b0b0b", "#52514e", "#898781", "#e1e0d9", "#2a78d6"


def limits():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from packtools import chart_registration as reg

    data = json.loads((HERE / "registration_261224.json").read_text())
    best = {}           # chart -> its judged region build with the most candidates
    for region, block in data["regions"].items():
        for f, c in block["charts"].items():
            if c["judged"] and (f not in best or c["candidates"] > best[f][1]["candidates"]):
                best[f] = (region, c)
    plt.rcParams.update({"font.size": 9, "axes.edgecolor": MUTED, "axes.labelcolor": INK2,
                         "xtick.color": MUTED, "ytick.color": MUTED, "text.color": INK})
    fig, axes = plt.subplots(2, 2, figsize=(10, 6.4), facecolor=SURFACE)
    rows = (("median_m", reg.MEDIAN_LIMIT_M, "Median residual, NASR to drawn (m)"),
            ("offset", reg.OFFSET_LIMIT_M, "Median offset, as one vector (m)"))
    for i, (key, lim, label) in enumerate(rows):
        for j, (product, title) in enumerate((("sectional", "Sectionals"), ("tac", "TACs"))):
            ax = axes[i][j]
            ax.set_facecolor(SURFACE)
            pts = []
            for f, (region, c) in best.items():
                if c["product"] != product:
                    continue
                v = c["median_m"] if key == "median_m" else math.hypot(c["median_east_m"],
                                                                      c["median_north_m"])
                pts.append((v, f.removesuffix(".tif")))
            pts.sort()
            vals = [p[0] for p in pts]
            ax.scatter(vals, range(len(vals)), s=22, color=SERIES, edgecolor=SURFACE,
                       linewidth=1, zorder=3)
            ax.axvline(lim[product], color=INK2, linestyle=(0, (4, 3)), linewidth=1.2)
            ax.text(lim[product], len(vals) - 0.5, f" limit {lim[product]:.0f} m", color=INK2,
                    va="top", fontsize=8)
            ax.annotate(pts[-1][1], (vals[-1], len(vals) - 1), xytext=(-6, 0),
                        textcoords="offset points", ha="right", va="center", fontsize=8,
                        color=INK2)
            ax.set_xlim(0, max(r[1]["sectional"] for r in rows) * 1.12)
            ax.set_yticks([])
            ax.grid(axis="x", color=GRID, linewidth=0.6)
            ax.set_axisbelow(True)
            for side in ("top", "right", "left"):
                ax.spines[side].set_visible(False)
            ax.set_title(f"{title}: {len(vals)} judged charts", fontsize=9, color=INK, loc="left")
            ax.set_xlabel(label)
    fig.suptitle("Registration, 2026-12-24 edition: every judged chart against its limit "
                 "(one dot per chart, sorted)", fontsize=10, color=INK, x=0.01, ha="left")
    fig.tight_layout()
    fig.savefig(HERE / "limits.png", dpi=110, facecolor=SURFACE)


def airports(pack, out, specs):
    from packtools import chart_registration as reg
    from packtools import vfr_crops
    from packtools.make_charts import NATIVE_K, TIER, TILE

    table = vfr_crops.load()
    every = {a.ident: a for a in reg.load_airports(pack)}
    panels = []
    for spec in specs:
        tree, chart, ident = spec.split(":")
        crop, a = table.crops[chart], every[ident]
        read = reg.tree_reader(tree)
        got = reg.measure_airport(read, crop, a)
        k = NATIVE_K[crop.product]
        per = TILE * (1 << k)
        res = abs(crop.raster.transform[1])
        my = 111195.0 / per
        mx = my * math.cos(math.radians(a.lat))
        half = int(70 * res / my)
        gx, gy = a.lon * per - 0.5, -a.lat * per - 0.5
        x0, y0 = math.floor(gx) - half, math.floor(gy) - half
        rgb, _, _ = reg.read_window(read, TIER[crop.product], k, x0, y0, 2 * half, 2 * half)
        img = np.stack([rgb >> 16, (rgb >> 8) & 255, rgb & 255], -1).astype(np.uint8)
        s = 2
        im = Image.fromarray(img).resize((2 * half * s, 2 * half * s), Image.NEAREST)
        d = ImageDraw.Draw(im)

        def px(lat, lon, e=0.0, n=0.0):
            return (((lon * per - 0.5 - x0) + e / mx + 0.5) * s,
                    ((-lat * per - 0.5 - y0) - n / my + 0.5) * s)
        X, Y = px(a.lat, a.lon)
        d.line([X - 14, Y, X + 14, Y], fill=(0, 160, 0), width=3)
        d.line([X, Y - 14, X, Y + 14], fill=(0, 160, 0), width=3)
        label = f"{chart.removesuffix('.tif')}  {ident}"
        if got in (None, reg.NOT_BUILT):
            label += f"  {got or 'not found'}"
        else:
            e, n, sc = got
            if crop.product == "tac":
                for (la1, lo1), (la2, lo2) in a.runways:
                    d.line([px(la1, lo1), px(la2, lo2)], fill=(0, 160, 0), width=1)
                    d.line([px(la1, lo1, e, n), px(la2, lo2, e, n)], fill=(0, 200, 255), width=2)
            else:
                rr = (reg.SYMBOL_RADIUS_SRC_PX if a.symbol == "disc" else reg.RING_OUTER_SRC_PX) * res
                cx, cy = px(a.lat, a.lon, e, n)
                d.ellipse([cx - rr / mx * s, cy - rr / my * s, cx + rr / mx * s, cy + rr / my * s],
                          outline=(0, 200, 255), width=2)
            label += f"  {e:+.0f} m E {n:+.0f} m N"
        d.rectangle([0, 0, im.width, 16], fill=(255, 255, 255))
        d.text((4, 3), label, fill=(0, 0, 0))
        panels.append(np.asarray(im))
    h = max(p.shape[0] for p in panels)
    panels = [np.pad(p, ((0, h - p.shape[0]), (0, 4), (0, 0)), constant_values=255) for p in panels]
    Image.fromarray(np.concatenate(panels, 1)).save(out)


if __name__ == "__main__":
    if sys.argv[1] == "limits":
        limits()
    else:
        airports(sys.argv[2], sys.argv[3], sys.argv[4:])
