# SPDX-License-Identifier: Apache-2.0
"""SECT3b: place and review the VFR chart inset masks.

Build host only (rasterio, numpy, scipy, Pillow), on an unzipped edition laid
out as for docs/evidence/sect3/crop_tool.py (<edition>/<zip stem>/<file>.tif).

    detect  EDITION SHEET X0 Y0 X1 Y1   frames and white panels near a rough box
    finish  masks_raw.json --out masks_<edition>.json
    review  EDITION masks_<edition>.json --out review/

``masks_raw.json`` holds, per sheet, the measured outer edge of each inset:
its printed frame line or the white panel it sits on, in pixel-edge
coordinates on the reviewed raster, with how it was found. ``finish`` turns
those edges into the mask rectangles the crop table carries:

- every side moves OUT px outward, past the frame's anti-aliasing;
- a side within EDGE_SNAP px of the crop line (measured at the mask's own
  rows or columns, since crop sides slant) is run out to 2 px past the crop
  line, so no sliver of the inset is left between them. That is the rule
  ``vfr_crops.mask_problems`` checks.

A mask may cover a little chart beside an inset whose outline is not a
rectangle; it never leaves part of the inset uncovered.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from multiprocessing import Pool
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))

from packtools import vfr_crops  # noqa: E402

OUT = 4
EDGE_SNAP = 40
PANEL = 70        # review panel, source px square
ZOOM = 3


def crop_of(table, sheet: str):
    product, name = sheet.split(":", 1)
    product = {"sec": "sectional", "tac": "tac"}[product]
    return next(c for c in table.crops.values() if c.product == product and c.name == name)


def tif(edition: Path, crop) -> Path:
    return edition / crop.zip / crop.file


# --------------------------------------------------------------------------
# finish: measured edges -> mask rectangles


def _x_on(a, b, y):
    return a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1])


def _y_on(a, b, x):
    return a[1] + (x - a[0]) * (b[1] - a[1]) / (b[0] - a[0])


def finish_one(crop, edge):
    x0, y0, x1, y1 = edge
    r = crop.raster
    nw, ne, se, sw = crop.pixel_quad(r)
    m = [x0 - OUT, y0 - OUT, x1 + OUT, y1 + OUT]
    west = [_x_on(sw, nw, y) for y in (y0, y1)]
    east = [_x_on(ne, se, y) for y in (y0, y1)]
    north = [_y_on(nw, ne, x) for x in (x0, x1)]
    south = [_y_on(sw, se, x) for x in (x0, x1)]
    snapped = []
    if x0 - max(west) < EDGE_SNAP:
        m[0] = max(0, math.floor(min(west)) - 2)
        snapped.append("west")
    if min(east) - x1 < EDGE_SNAP:
        m[2] = min(r.width, math.ceil(max(east)) + 2)
        snapped.append("east")
    if y0 - max(north) < EDGE_SNAP:
        m[1] = max(0, math.floor(min(north)) - 2)
        snapped.append("north")
    if min(south) - y1 < EDGE_SNAP:
        m[3] = min(r.height, math.ceil(max(south)) + 2)
        snapped.append("south")
    return [int(v) for v in m], snapped


def finish(raw: dict) -> dict:
    table = vfr_crops.load()
    out = {}
    for sheet, items in sorted(raw.items()):
        crop = crop_of(table, sheet)
        out[sheet] = []
        for it in items:
            rect, snapped = finish_one(crop, it["edge"])
            out[sheet].append(dict(name=it["name"], rect=rect, edge=it["edge"],
                                   how=it["how"], run_past_crop=snapped))
    return out


# --------------------------------------------------------------------------
# detect: candidate rectangles near a rough box


def _classes(ds):
    import numpy as np
    cm = ds.colormap(1)
    lut = np.array([cm.get(i, (0, 0, 0, 0))[:3] for i in range(256)], np.int64)
    dark = (lut[:, 0] * 3 + lut[:, 1] * 6 + lut[:, 2]) / 10 < 110
    white = (lut == 255).all(1)
    return lut.astype(np.uint8), dark, white


def detect(edition: Path, sheet: str, box, pad=250):
    """Axis-aligned dark frames (four long straight runs meeting at corners)
    and white panels inside the crop, near ``box``; best match first."""
    import numpy as np
    import rasterio
    from matplotlib.path import Path as MPath
    from rasterio.windows import Window
    from scipy import ndimage as ndi
    crop = crop_of(vfr_crops.load(), sheet)
    with rasterio.open(tif(edition, crop)) as ds:
        W, H = ds.width, ds.height
        x0, y0 = max(0, box[0] - pad), max(0, box[1] - pad)
        x1, y1 = min(W, box[2] + pad), min(H, box[3] + pad)
        a = ds.read(1, window=Window(x0, y0, x1 - x0, y1 - y0))
        _, dark, white = _classes(ds)
    dk, wt = dark[a], white[a]
    minrun = max(60, int(0.4 * min(box[2] - box[0], box[3] - box[1])))

    def runs(d, horizontal):
        st = np.zeros((3, 3), bool)
        st[1, :] = horizontal
        st[:, 1] = not horizontal
        lab, _ = ndi.label(d, structure=st)
        segs = []
        for sl in ndi.find_objects(lab):
            ln = (sl[1] if horizontal else sl[0])
            if ln.stop - ln.start >= minrun:
                segs.append(((sl[0] if horizontal else sl[1]).start, ln.start, ln.stop))
        merged = []
        for p, a0, a1 in sorted(segs):     # a thick line is several adjacent runs
            for o in merged:
                if abs(o[1] - p) <= 6 and a0 < o[3] and a1 > o[2]:
                    o[1], o[2], o[3] = p, min(o[2], a0), max(o[3], a1)
                    break
            else:
                merged.append([p, p, a0, a1])
        return merged

    hs, vs, t = runs(dk, True), runs(dk, False), 6
    found = []
    for ya, yab, hx0, hx1 in hs:
        for xa, _, vy0, vy1 in vs:
            if abs(xa - hx0) > t or abs(vy0 - ya) > t:
                continue
            for xb, xbb, wy0, wy1 in vs:
                if (xb <= xa + minrun or abs(xbb + 1 - hx1) > t or abs(wy0 - ya) > t
                        or abs(vy1 - wy1) > t):
                    continue
                for yb, ybb, bx0, bx1 in hs:
                    if (yb > ya + minrun and abs(ybb + 1 - min(vy1, wy1)) <= t
                            and abs(bx0 - xa) <= t and abs(bx1 - xbb - 1) <= t):
                        found.append(("frame", [xa + x0, ya + y0, xbb + 1 + x0, ybb + 1 + y0]))
    yy, xx = np.mgrid[y0:y1, x0:x1]
    inside = MPath(np.array(crop.pixel_quad(crop.raster))).contains_points(
        np.c_[xx.ravel() + 0.5, yy.ravel() + 0.5]).reshape(xx.shape)
    lab, _ = ndi.label(wt & inside, structure=np.ones((3, 3)))
    for sl in ndi.find_objects(lab):
        if sl[0].stop - sl[0].start >= 60 and sl[1].stop - sl[1].start >= 30:
            found.append(("white", [sl[1].start + x0, sl[0].start + y0,
                                    sl[1].stop + x0, sl[0].stop + y0]))

    def iou(p, q):
        ix = max(0, min(p[2], q[2]) - max(p[0], q[0]))
        iy = max(0, min(p[3], q[3]) - max(p[1], q[1]))
        u = (p[2] - p[0]) * (p[3] - p[1]) + (q[2] - q[0]) * (q[3] - q[1]) - ix * iy
        return ix * iy / u
    return sorted(((round(iou(box, r), 2), k, r) for k, r in found), reverse=True)


# --------------------------------------------------------------------------
# review sheets


def _panel(ds, lut, cx, cy, quad, rects, label):
    import numpy as np
    from PIL import Image, ImageDraw
    from rasterio.windows import Window
    x0, y0 = int(cx) - PANEL // 2, int(cy) - PANEL // 2
    a = ds.read(1, window=Window(x0, y0, PANEL, PANEL), boundless=True, fill_value=0)
    rgb = lut[a].copy()
    yy, xx = np.mgrid[y0:y0 + PANEL, x0:x0 + PANEL]
    rgb[(xx < 0) | (yy < 0) | (xx >= ds.width) | (yy >= ds.height)] = (255, 0, 255)
    im = Image.fromarray(rgb).resize((PANEL * ZOOM, PANEL * ZOOM), Image.NEAREST)
    d = ImageDraw.Draw(im)
    d.line([((x - x0) * ZOOM, (y - y0) * ZOOM) for x, y in quad + [quad[0]]],
           fill=(255, 0, 0), width=1)
    for r in rects:
        d.rectangle([(r[0] - x0) * ZOOM, (r[1] - y0) * ZOOM, (r[2] - x0) * ZOOM,
                     (r[3] - y0) * ZOOM], outline=(255, 0, 255), width=1)
    d.rectangle([0, 0, PANEL * ZOOM - 1, PANEL * ZOOM - 1], outline=(0, 0, 0))
    d.text((3, 3), label, fill=(0, 0, 0), stroke_width=2, stroke_fill=(255, 255, 255))
    return im


def review_one(args):
    import rasterio
    from PIL import Image, ImageDraw
    from rasterio.enums import Resampling
    edition, sheet, masks, out = args
    crop = crop_of(vfr_crops.load(), sheet)
    rects = [m["rect"] for m in masks]
    with rasterio.open(tif(edition, crop)) as ds:
        lut = _classes(ds)[0]
        W, H = ds.width, ds.height
        f = max(W, H) / 900
        a = ds.read(1, out_shape=(int(H / f), int(W / f)), resampling=Resampling.nearest)
        th = Image.fromarray(lut[a])
        d = ImageDraw.Draw(th, "RGBA")
        q = crop.pixel_quad(crop.raster)
        d.line([(x / f, y / f) for x, y in q + [q[0]]], fill=(255, 0, 0), width=2)
        for i, r in enumerate(rects):
            d.rectangle([r[0] / f, r[1] / f, r[2] / f, r[3] / f], fill=(255, 0, 255, 90),
                        outline=(255, 0, 255), width=2)
            d.text((r[0] / f + 3, r[1] / f + 3), str(i + 1), fill=(0, 0, 0))
        rows = []
        for i, r in enumerate(rects):
            mx, my = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
            pts = [(r[0], r[1], "NW"), (mx, r[1], "N"), (r[2], r[1], "NE"), (r[2], my, "E"),
                   (r[2], r[3], "SE"), (mx, r[3], "S"), (r[0], r[3], "SW"), (r[0], my, "W")]
            rows.append([_panel(ds, lut, x, y, q, rects, f"{i + 1}{n}") for x, y, n in pts])
    pw = PANEL * ZOOM
    sheet_im = Image.new("RGB", (th.width + 4 * pw + 10, max(th.height, 2 * pw * len(rows)) + 20),
                         (255, 255, 255))
    sheet_im.paste(th, (0, 20))
    ImageDraw.Draw(sheet_im).text((2, 2), sheet + ": " + "; ".join(
        f"{i + 1} {m['name']} {m['rect']}" for i, m in enumerate(masks)), fill=(0, 0, 0))
    for i, row in enumerate(rows):
        for j, im in enumerate(row):
            sheet_im.paste(im, (th.width + 10 + (j % 4) * pw, 20 + (2 * i + j // 4) * pw))
    name = sheet.replace(":", "_").replace(" ", "_")
    sheet_im.save(Path(out) / f"{name}.jpg", quality=88)
    return sheet


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("detect")
    p.add_argument("edition", type=Path)
    p.add_argument("sheet")
    p.add_argument("box", type=int, nargs=4)
    p = sub.add_parser("finish")
    p.add_argument("raw", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("review")
    p.add_argument("edition", type=Path)
    p.add_argument("masks", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("-j", "--jobs", type=int, default=3)
    a = ap.parse_args(argv)
    if a.cmd == "detect":
        for hit in detect(a.edition, a.sheet, a.box)[:5]:
            print(*hit)
    elif a.cmd == "finish":
        raw = json.loads(a.raw.read_text())
        doc = {"edition": raw["edition"], "masks": finish(raw["masks"])}
        a.out.write_text(json.dumps(doc, indent=1) + "\n")
    else:
        masks = json.loads(a.masks.read_text())["masks"]
        a.out.mkdir(parents=True, exist_ok=True)
        with Pool(a.jobs) as pool:
            pool.map(review_one, [(a.edition, s, m, a.out) for s, m in sorted(masks.items())])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
