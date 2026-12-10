# SPDX-License-Identifier: Apache-2.0
"""SECT1 throwaway bench probe: what a chart-raster map layer would cost.

Not pyEfis code. It imitates the shape of pyEfis's terrain layer
(src/pyefis/instruments/map/layers/terrain.py, read on dev 2026-12-09):
a worker thread builds one square n x n "window image" in lat/lon about
ownship, and the GUI thread blits it, rotated for track-up. For a chart
that worker job is: find the tiles under the window, decode the ones not
cached, gather nearest-neighbour into the window. This times each piece
on whatever box runs it, against tiles written by measure_vfr_tiles.py
--dump-dir (2560 px/deg Sectional tiles, 640 px, PNG-8 and WebP).

    python pi_draw_probe.py <tile_dir> --center 38.0 -107.0

Prints one JSON object. Needs numpy, Pillow; the blit row needs PyQt6
(QT_QPA_PLATFORM=offscreen: an offscreen QImage, never the live screen).
"""

import argparse
import glob
import json
import math
import os
import resource
import time

import numpy as np
from PIL import Image

M_PER_DEG_LAT = 111320.0
NM_M = 1852.0
TILE = 640


def rss_mb():
    with open("/proc/self/status") as f:
        for line in f:
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024.0
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


class Tiles:
    def __init__(self, d, ext, k=2):
        self.span = 2.0 ** -k
        self.files = {}
        for p in glob.glob(os.path.join(d, f"k{k}_*.{ext}")):
            _, la, lo = os.path.basename(p)[:-len(ext) - 1].split("_")
            self.files[(round(float(la) / self.span),
                        round(float(lo) / self.span))] = p
        self.cache = {}
        self.decode_s = 0.0
        self.decoded = 0

    def get(self, key):
        t = self.cache.get(key)
        if t is None and key in self.files:
            t0 = time.perf_counter()
            t = np.asarray(Image.open(self.files[key]).convert("RGBA"))
            self.decode_s += time.perf_counter() - t0
            self.decoded += 1
            self.cache[key] = t
        return t


def window(tiles, lat0, lon0, range_nm, n, w=1280, h=800):
    """terrain.py _window geometry, then a per-tile nearest gather."""
    px_per_m = (h / 2.0) / (range_nm * NM_M)
    half_diag_m = 0.5 * math.hypot(w, h) / px_per_m * 1.25
    mpp = 2 * half_diag_m / n
    lat_cos = math.cos(math.radians(lat0))
    idx = np.arange(n, dtype=np.float64) - (n - 1) / 2.0
    lats = lat0 + (-idx * mpp) / M_PER_DEG_LAT
    lons = lon0 + (idx * mpp) / (M_PER_DEG_LAT * lat_cos)
    span = tiles.span
    # tile-space coordinates (fractional tile index) per row / column
    ty = lats / span
    tx = lons / span
    out = np.zeros((n, n, 4), np.uint8)
    rows_t = np.floor(ty).astype(np.int64)
    cols_t = np.floor(tx).astype(np.int64)
    for rt in np.unique(rows_t):
        rsel = np.nonzero(rows_t == rt)[0]
        py = np.clip(((rt + 1 - ty[rsel]) * TILE).astype(np.int64), 0, TILE - 1)
        for ct in np.unique(cols_t):
            t = tiles.get((int(rt), int(ct)))
            if t is None:
                continue
            csel = np.nonzero(cols_t == ct)[0]
            px = np.clip(((tx[csel] - ct) * TILE).astype(np.int64), 0, TILE - 1)
            out[rsel[0]:rsel[-1] + 1, csel[0]:csel[-1] + 1] = t[np.ix_(py, px)]
    return out


def blit_ms(img, rot_deg, smooth, reps=20):
    from PyQt6.QtCore import QPointF
    from PyQt6.QtGui import QImage, QPainter
    n = img.shape[0]
    q = QImage(img.data, n, n, 4 * n, QImage.Format.Format_RGBA8888).copy()
    dst = QImage(1280, 800, QImage.Format.Format_ARGB32_Premultiplied)
    times = []
    for _ in range(reps):
        p = QPainter(dst)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, smooth)
        t0 = time.perf_counter()
        p.translate(640, 400)
        p.rotate(rot_deg)
        p.scale(1.0, 1.0)
        p.drawImage(QPointF(-n / 2, -n / 2), q)
        p.end()
        times.append((time.perf_counter() - t0) * 1000)
    times.sort()
    return round(times[len(times) // 2], 2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tile_dir")
    ap.add_argument("--center", type=float, nargs=2, default=(38.0, -107.0))
    ap.add_argument("--ranges", type=float, nargs="+", default=(5, 10, 20, 30))
    ap.add_argument("--sizes", type=int, nargs="+", default=(1024, 2048))
    ap.add_argument("--no-qt", action="store_true")
    o = ap.parse_args()
    lat0, lon0 = o.center
    res = {"host": os.uname().nodename, "machine": os.uname().machine,
           "rss_start_mb": round(rss_mb(), 1), "runs": []}
    for ext in ("png", "webp"):
        one = Tiles(o.tile_dir, ext)
        sizes = [os.path.getsize(p) for p in one.files.values()]
        t0 = time.perf_counter()
        for key in list(one.files)[:16]:
            one.get(key)
        res[f"{ext}_decode_ms_per_tile"] = round(
            (time.perf_counter() - t0) * 1000 / 16, 1)
        res[f"{ext}_mean_tile_kb"] = round(sum(sizes) / len(sizes) / 1024, 1)
        for n in o.sizes:
            for rng in o.ranges:
                tiles = Tiles(o.tile_dir, ext)
                r0 = rss_mb()
                t0 = time.perf_counter()
                img = window(tiles, lat0, lon0, rng, n)
                cold = (time.perf_counter() - t0) * 1000
                t0 = time.perf_counter()
                window(tiles, lat0 + 0.002, lon0 + 0.002, rng, n)
                warm = (time.perf_counter() - t0) * 1000
                res["runs"].append({
                    "fmt": ext, "n": n, "range_nm": rng,
                    "tiles": tiles.decoded,
                    "cold_ms": round(cold, 1), "decode_ms": round(tiles.decode_s * 1000, 1),
                    "warm_ms": round(warm, 1),
                    "cache_mb": round(tiles.decoded * TILE * TILE * 4 / 2**20, 1),
                    "rss_delta_mb": round(rss_mb() - r0, 1)})
                del tiles
    if not o.no_qt:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtGui import QGuiApplication
        app = QGuiApplication([])  # noqa: F841
        res["blit_ms"] = {}
        for n in o.sizes:
            img = np.random.randint(0, 255, (n, n, 4), np.uint8)
            img[..., 3] = 255
            for rot in (0, 37):
                for smooth in (False, True):
                    res["blit_ms"][f"n{n}_rot{rot}_{'smooth' if smooth else 'nearest'}"] = \
                        blit_ms(img, rot, smooth)
    res["rss_end_mb"] = round(rss_mb(), 1)
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
