# SPDX-License-Identifier: Apache-2.0
"""SECT1 throwaway measurement: one FAA VFR GeoTIFF -> geographic tiles.

Not a builder and not imported by packtools. It answers one question for
docs/vfr_sectional_spike.md: how many bytes does one Sectional or TAC take
once its collar is cropped and it is resampled onto a lat/lon tile grid
aligned with the terrain pack's 1-degree cells?

Tile grid: a tile is TILE x TILE pixels spanning 2**-k degrees in both lat
and lon, south-west corner on a multiple of 2**-k, so every tile nests inside
exactly one terrain 1-degree cell. With TILE=640, k=2 is 2560 px/deg
(43.5 m/px in latitude, the Sectional's 42.3 m) and k=3 is 5120 px/deg
(21.7 m/px, the TAC's 21.2 m). Native level = nearest resample of the
palette index (lossless, keeps the FAA palette); each coarser level is a
2x2 box average of the level above, in RGB.

The collar crop is a lat/lon box (--box S W N E, the Sectional's printed
neatline) or a source-pixel rectangle (--pixbox C0 R0 C1 R1, the TAC's
neatline, which is not on round graticule lines).

    python measure_vfr_tiles.py "Denver SEC.tif" --native 2 --levels 2 1 0 \
        --box 35.75 -111 40 -104 --out sec.json
    python measure_vfr_tiles.py "Denver TAC.tif" --native 3 --levels 3 2 \
        --pixbox 1548 312 8940 7200 --out tac.json

Needs rasterio (bundles GDAL), numpy, Pillow with WebP. Build time only.
"""

import argparse
import io
import json
import math
import time
from multiprocessing import Pool

import numpy as np
import rasterio
from PIL import Image
from rasterio.warp import transform as warp_transform

TILE = 640
_SRC = {}


def _init(path, box, pixbox):
    d = rasterio.open(path)
    _SRC.update(d=d, a=d.read(1), inv=~d.transform, box=box, pixbox=pixbox)


def _native_tile(args):
    """Palette-index tile (uint8) plus a coverage mask, or None if empty."""
    k, lat0, lon0 = args
    d, a, inv = _SRC["d"], _SRC["a"], _SRC["inv"]
    span = 2.0 ** -k
    step = span / TILE
    lons = lon0 + (np.arange(TILE) + 0.5) * step
    lats = lat0 + span - (np.arange(TILE) + 0.5) * step      # row 0 = north
    glon, glat = np.meshgrid(lons, lats)
    xs, ys = warp_transform("EPSG:4269", d.crs, glon.ravel(), glat.ravel())
    cols, rows = inv * (np.asarray(xs), np.asarray(ys))
    c = np.floor(cols).astype(np.int64)
    r = np.floor(rows).astype(np.int64)
    ok = (c >= 0) & (c < d.width) & (r >= 0) & (r < d.height)
    if _SRC["box"]:
        s, w, n, e = _SRC["box"]
        gl, gn = glat.ravel(), glon.ravel()
        ok &= (gl >= s) & (gl < n) & (gn >= w) & (gn < e)
    if _SRC["pixbox"]:
        c0, r0, c1, r1 = _SRC["pixbox"]
        ok &= (c >= c0) & (c < c1) & (r >= r0) & (r < r1)
    if not ok.any():
        return None
    idx = np.zeros(c.shape, np.uint8)
    idx[ok] = a[r[ok], c[ok]]
    return args, idx.reshape(TILE, TILE), ok.reshape(TILE, TILE)


def _png8(idx, mask, palette, clear):
    im = Image.fromarray(np.where(mask, idx, clear).astype(np.uint8), "P")
    im.putpalette(palette)
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True, transparency=clear)
    return buf.getvalue()


def _webp(rgba, q):
    buf = io.BytesIO()
    Image.fromarray(rgba, "RGBA").save(buf, "WEBP", quality=q, method=4)
    return buf.getvalue()


def _png_rgba(rgba):
    im = Image.fromarray(rgba, "RGBA").quantize(256, method=Image.Quantize.FASTOCTREE)
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tif")
    ap.add_argument("--native", type=int, required=True)
    ap.add_argument("--levels", type=int, nargs="+", required=True)
    ap.add_argument("--box", type=float, nargs=4)
    ap.add_argument("--pixbox", type=int, nargs=4)
    ap.add_argument("--webp-q", type=int, default=80)
    ap.add_argument("--sample-dir")
    ap.add_argument("--dump-dir", help="write native tiles inside --dump-box")
    ap.add_argument("--dump-box", type=float, nargs=4, help="S W N E")
    ap.add_argument("--out", required=True)
    o = ap.parse_args()

    with rasterio.open(o.tif) as d:
        cm = d.colormap(1)
        used = set(np.unique(d.read(1)).tolist())
        b = d.bounds
        corners = warp_transform(d.crs, "EPSG:4269",
                                 [b.left, b.right, b.left, b.right],
                                 [b.bottom, b.bottom, b.top, b.top])
    lut = np.array([cm.get(i, (0, 0, 0, 255))[:3] for i in range(256)], np.uint8)
    palette = lut.ravel().tolist()
    clear = next(i for i in range(255, -1, -1) if i not in used)
    if o.box:
        s, w, n, e = o.box
    else:
        s, n = min(corners[1]), max(corners[1])
        w, e = min(corners[0]), max(corners[0])

    k = o.native
    span = 2.0 ** -k
    jobs = [(k, la, lo)
            for la in np.arange(math.floor(s / span) * span, n, span)
            for lo in np.arange(math.floor(w / span) * span, e, span)]
    t0 = time.time()
    with Pool(initializer=_init, initargs=(o.tif, o.box, o.pixbox)) as pool:
        tiles = [t for t in pool.map(_native_tile, jobs, chunksize=4) if t]
    t_warp = time.time() - t0

    res = {"tif": o.tif, "tile_px": TILE, "native_k": k, "box": o.box,
           "pixbox": o.pixbox, "levels": {}}
    # native level: palette PNG (lossless) and WebP
    rgba = {}
    n_png = n_webp = n_full = 0
    for (kk, la, lo), idx, mask in tiles:
        n_png += len(_png8(idx, mask, palette, clear))
        img = np.dstack([lut[idx], np.where(mask, 255, 0).astype(np.uint8)])
        n_webp += len(_webp(img, o.webp_q))
        n_full += bool(mask.all())
        rgba[(round(la / span), round(lo / span))] = img
        if o.dump_dir and o.dump_box:
            ds, dw, dn, de = o.dump_box
            if ds <= la < dn and dw <= lo < de:
                stem = f"{o.dump_dir}/k{k}_{la:+08.3f}_{lo:+09.3f}"
                with open(stem + ".png", "wb") as f:
                    f.write(_png8(idx, mask, palette, clear))
                with open(stem + ".webp", "wb") as f:
                    f.write(_webp(img, o.webp_q))
        if o.sample_dir and n_full == 1 and mask.all():
            Image.fromarray(img).save(f"{o.sample_dir}/k{k}_native.png")
    res["levels"][k] = {"tiles": len(tiles), "full_tiles": n_full,
                        "png8_bytes": n_png, "webp_bytes": n_webp,
                        "covered_px": int(sum(m.sum() for _, _, m in tiles))}
    # coarser levels: 2x2 box average of the level above
    cur = rgba
    for lv in sorted([x for x in o.levels if x < k], reverse=True):
        nxt = {}
        for (r, c) in {(r // 2, c // 2) for (r, c) in cur}:
            big = np.zeros((2 * TILE, 2 * TILE, 4), np.uint8)
            for dr in (0, 1):
                for dc in (0, 1):
                    ch = cur.get((2 * r + dr, 2 * c + dc))
                    if ch is not None:   # row 0 = north: dr=1 is the top half
                        big[(1 - dr) * TILE:(2 - dr) * TILE,
                            dc * TILE:(dc + 1) * TILE] = ch
            nxt[(r, c)] = np.asarray(Image.fromarray(big, "RGBA").reduce(2))
        res["levels"][lv] = {
            "tiles": len(nxt),
            "png8_bytes": sum(len(_png_rgba(t)) for t in nxt.values()),
            "webp_bytes": sum(len(_webp(t, o.webp_q)) for t in nxt.values()),
        }
        cur = nxt
    res["warp_seconds"] = round(t_warp, 1)
    with open(o.out, "w") as f:
        json.dump(res, f, indent=1)
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
