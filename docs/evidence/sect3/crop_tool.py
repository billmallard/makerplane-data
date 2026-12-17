# SPDX-License-Identifier: Apache-2.0
"""Build the VFR crop table and its review sheets from one FAA edition (SECT3).

A build-host tool, not part of ``packtools``: it needs rasterio, numpy,
scipy, matplotlib and Pillow, and it reads ~4 GB of unzipped GeoTIFFs. It
writes ``packtools/data/vfr_crops.yaml`` and the review sheets in
``docs/evidence/sect3/review/``. How the crops are placed, and why, is in
``docs/vfr_crops.md``; the commands are in this directory's README.

  crop_tool.py build  EDITION_DIR --out crops.json [-j N]
  crop_tool.py yaml   EDITION_DIR crops.json --out packtools/data/vfr_crops.yaml
  crop_tool.py review EDITION_DIR crops.json --out docs/evidence/sect3/review
  crop_tool.py audit  EDITION_DIR crops.json      # per-edge neatline residuals

EDITION_DIR holds one directory per FAA zip, named by the zip's stem, each
holding that zip's files (``Denver/Denver SEC.tif``).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import rasterio
from matplotlib.path import Path as MPath
from PIL import Image, ImageDraw
from rasterio.warp import transform as warp_transform
from scipy import ndimage as ndi
from scipy.ndimage import map_coordinates

HERE = Path(__file__).resolve().parent
IAC2 = HERE / "iac2_table_1_3.json"
EXCLUSIONS = HERE / "exclusions.json"

SIDES = dict(N=(0, 1), E=(1, 2), S=(2, 3), W=(3, 0))   # quad order NW, NE, SE, SW
DEFAULT_INSET = 3.0   # px inside the base line where no printed neatline is fitted
MARGIN = 2.0          # px kept inside a fitted neatline, or inside collar white
MAX_INWARD = 40.0     # a fit asking to move further in than this is not applied

#: IAC 2 Table 1.3 names that differ from the GeoTIFF's
IAC2_NAME = {"Dallas-Ft Worth": "Dallas - Ft. Worth", "St Louis": "St. Louis"}

#: Edges placed by eye, where the printed neatline is not the map's edge.
#: Each line is two (col, row) points on the 2026-12-24 raster, which has
#: the same size and transform as 2026-10-29 (README).
OVERRIDES = {
    ("sec:Seward", "S"): dict(
        line=[[1577.0, 6100.0], [17809.2, 6083.5]],
        why="above the mileage scale printed over the Gulf of Alaska inside the "
            "neatline (ocean ends at row 6099 at col 6000 and 6087 at col 17700), 3 px clear"),
    ("sec:Phoenix", "N"): dict(
        line=[[2404.0, 664.0], [17874.0, 664.0]],
        why="below the mileage scale printed inside the neatline along the top; "
            "the map starts by row 661 across the sheet"),
    ("sec:Las Vegas", "S"): dict(
        line=[[2701.0, 11754.0], [17846.0, 11754.0]],
        why="on the printed neatline, level at row 11757 across the sheet; IAC 2 gives "
            "the SE corner as 35 25'N against 35 35'N at SW, which the raster shows is a typo"),
    ("sec:Kodiak", "N"): dict(
        line=[[1818.2, 45.82], [16537.3, 6.01]],
        why="the FAA cut the image short of the NE corner, and its top 4 rows are blank "
            "paper; 2 px below them at NE, parallel to the IAC 2 line"),
    ("tac:Seattle", "S"): dict(
        line=[[1676.0, 7470.0], [7588.0, 7461.5]],
        why="chord under a curved bottom neatline (inner edge 7473 at col 1700, 7482 "
            "mid-sheet, 7466 at col 7300), 2 px clear at both ends"),
}


# --------------------------------------------------------------------------
# rasters


def tif_path(edition: Path, key: str) -> Path:
    kind, name = key.split(":", 1)
    hits = sorted(edition.glob(f"*/{name} {'SEC' if kind == 'sec' else 'TAC'}.tif"))
    if len(hits) != 1:
        raise SystemExit(f"{key}: expected one GeoTIFF under {edition}, found {hits}")
    return hits[0]


def palette(ds) -> np.ndarray:
    cm = ds.colormap(1)
    return np.array([cm.get(i, (0, 0, 0, 0))[:3] for i in range(256)], np.uint8)


def classes(ds):
    """Per-pixel masks: dark ink, near-white paper, and exact (255,255,255)."""
    a = ds.read(1)
    lut = palette(ds).astype(int)
    dark = lut.max(1) <= 110
    white = (lut.min(1) >= 225) & ((lut.max(1) - lut.min(1)) < 20)
    strict = (lut == 255).all(1)
    return dark[a].astype(np.uint8), white[a].astype(np.uint8), strict[a].astype(np.uint8)


def sheets(edition: Path, exclusions: set[str]) -> list[str]:
    keys = []
    for tif in sorted(edition.glob("*/*.tif")):
        if tif.name in exclusions:
            continue
        if tif.name.endswith(" SEC.tif"):
            keys.append("sec:" + tif.name[:-8])
        elif tif.name.endswith(" TAC.tif"):
            keys.append("tac:" + tif.name[:-8])
        else:
            raise SystemExit(f"{tif}: neither cropped nor excluded")
    return keys


# --------------------------------------------------------------------------
# geometry


def ransac(P, tol=1.5, iters=400, seed=0):
    """Robust line pos = a + b*t through (t, pos) samples; deterministic."""
    P = np.array(P, float)
    if len(P) < 4:
        return None
    rng = np.random.default_rng(seed)
    best = None
    for _ in range(iters):
        i, j = rng.choice(len(P), 2, replace=False)
        if P[i, 0] == P[j, 0]:
            continue
        b = (P[j, 1] - P[i, 1]) / (P[j, 0] - P[i, 0])
        a = P[i, 1] - b * P[i, 0]
        inl = np.abs(P[:, 1] - (a + b * P[:, 0])) <= tol
        if best is None or inl.sum() > best.sum():
            best = inl
    b, a = np.polyfit(P[best, 0], P[best, 1], 1)
    r = P[best, 1] - (a + b * P[best, 0])
    return dict(a=float(a), b=float(b), n=int(best.sum()), N=len(P), maxres=float(np.abs(r).max()))


def line_intersect(p, d, q, e):
    s, _ = np.linalg.solve(np.array([d, -e]).T, q - p)
    return p + s * d


def quad_from_lines(L):
    return [tuple(map(float, line_intersect(*L[a], *L[b])))
            for a, b in (("N", "W"), ("N", "E"), ("S", "E"), ("S", "W"))]


# --------------------------------------------------------------------------
# base quads: IAC 2 corners for a Sectional, the map's own edge for a TAC


def iac2_quad(ds, name):
    table = json.loads(IAC2.read_text())["charts"]
    c = table[IAC2_NAME.get(name, name)]
    lons = [c[k]["lon"] for k in ("nw", "ne", "se", "sw")]
    lats = [c[k]["lat"] for k in ("nw", "ne", "se", "sw")]
    xs, ys = warp_transform("EPSG:4269", ds.crs, lons, lats)
    inv = ~ds.transform
    return [tuple(map(float, inv * (x, y))) for x, y in zip(xs, ys)]


def _first_sustained(frac, thr=0.5, win=16, need=15):
    ok = (frac > thr).astype(int)
    idx = np.flatnonzero(np.convolve(ok, np.ones(win, int), "valid") >= need)
    if not len(idx):
        return None
    i = idx[0]
    while not ok[i]:
        i += 1
    return i


def tac_quad(white, nseg=32, span=0.86, band=64, B=16):
    """The TAC map's outer edge: the largest non-white blob, refined per segment."""
    nw = ~white.astype(bool)
    H, W = nw.shape
    f = nw[:H // B * B, :W // B * B].reshape(H // B, B, W // B, B).mean((1, 3)) > 0.5
    f = ndi.binary_closing(ndi.binary_opening(f, iterations=2), iterations=3)
    lab, n = ndi.label(f)
    sizes = ndi.sum(f, lab, range(1, n + 1))
    big = ndi.binary_fill_holes(lab == 1 + int(np.argmax(sizes)))
    rows, cols = np.flatnonzero(big.any(1)), np.flatnonzero(big.any(0))
    lines = {}
    for side in ("N", "S", "W", "E"):
        horiz = side in ("N", "S")
        lo, hi = (cols[0] * B, (cols[-1] + 1) * B) if horiz else (rows[0] * B, (rows[-1] + 1) * B)
        e = np.linspace(lo + (hi - lo) * (1 - span) / 2, lo + (hi - lo) * (1 + span) / 2,
                        nseg + 1).astype(int)
        P = []
        for s0, s1 in zip(e[:-1], e[1:]):
            sl = big[:, s0 // B:max(s0 // B + 1, s1 // B)] if horiz else big[s0 // B:max(s0 // B + 1, s1 // B), :]
            idx = np.flatnonzero((sl.mean(1) if horiz else sl.mean(0)) > 0.5)
            if not len(idx):
                continue
            c = idx[0] * B if side in ("N", "W") else (idx[-1] + 1) * B
            g0, g1 = max(0, c - band), min(H if horiz else W, c + band)
            prof = nw[g0:g1, s0:s1].mean(1) if horiz else nw[s0:s1, g0:g1].mean(0)
            if side in ("N", "W"):
                k = _first_sustained(prof)
                pos = None if k is None else g0 + k
            else:
                k = _first_sustained(prof[::-1])
                pos = None if k is None else g1 - k
            if pos is not None:
                P.append((float((s0 + s1) / 2), float(pos)))
        fit = ransac(P)
        a, b = fit["a"], fit["b"]
        # horizontal side: row = a + b*col ; vertical side: col = a + b*row
        p0 = np.array([0.0, a]) if horiz else np.array([a, 0.0])
        d = np.array([1.0, b]) if horiz else np.array([b, 1.0])
        lines[side] = (p0, d)
    return quad_from_lines(lines)


# --------------------------------------------------------------------------
# moving each side onto the printed neatline


def neatline_samples(dk, wh, p0, p1, npts=41, half=10, reach=40):
    """Along a side, the signed offset (px, + outward) of the neatline's inner
    edge, wherever collar paper lies just outside the line."""
    p0, p1 = np.array(p0, float), np.array(p1, float)
    t_hat = (p1 - p0) / np.linalg.norm(p1 - p0)
    n_hat = np.array([t_hat[1], -t_hat[0]])          # outward for a clockwise quad
    S, U = np.arange(-reach, reach + 1), np.arange(-half, half + 1)
    out = []
    for t in np.linspace(0.05, 0.95, npts):
        c = p0 + (p1 - p0) * t
        pts = c[None, None, :] + S[:, None, None] * n_hat + U[None, :, None] * t_hat
        rc = [pts[..., 1] - 0.5, pts[..., 0] - 0.5]
        d = map_coordinates(dk, rc, order=0, mode="constant", cval=0).mean(1)
        w = map_coordinates(wh, rc, order=0, mode="constant", cval=1).mean(1)
        rec = dict(t=float(t), collar=bool(w[S >= 12].mean() > 0.75))
        if rec["collar"]:
            idx = [i for i, s in enumerate(S) if -25 <= s <= 12 and d[i] > 0.6]
            if idx:
                lo = min(idx, key=lambda i: abs(S[i]))
                while lo - 1 >= 0 and d[lo - 1] > 0.6:
                    lo -= 1
                rec["s_in"] = float(S[lo]) - 0.5
        out.append(rec)
    return out


def place(key, base, dk, wh, sw):
    """Move each side of the base quad inward onto the map; never outward."""
    Q = [np.array(p, float) for p in base]
    lines, info = {}, {}
    for s, (i, j) in SIDES.items():
        p0, p1 = Q[i], Q[j]
        t_hat = (p1 - p0) / np.linalg.norm(p1 - p0)
        n_hat = np.array([t_hat[1], -t_hat[0]])
        if (key, s) in OVERRIDES:
            a, b = (np.array(v, float) for v in OVERRIDES[(key, s)]["line"])
            lines[s] = (a, b - a)
            info[s] = dict(mode="override", why=OVERRIDES[(key, s)]["why"])
            continue
        P = [(r["t"], r["s_in"]) for r in neatline_samples(dk, wh, p0, p1) if "s_in" in r]
        fit = ransac(P) if len(P) >= 8 else None
        sh, mode = [-DEFAULT_INSET, -DEFAULT_INSET], "inset"
        if fit and fit["n"] >= 8:
            want = [fit["a"] - MARGIN, fit["a"] + fit["b"] - MARGIN]
            if min(want) >= -MAX_INWARD:
                sh, mode = [min(0.0, w) for w in want], "neatline"
        a, b = p0 + sh[0] * n_hat, p1 + sh[1] * n_hat
        # collar paper (exact white) reaching inside the line: step past it
        def row_mean(mask, c, dd, cval):
            pts = c[None, :] + (-dd - 0.5) * n_hat + np.arange(-6, 7)[:, None] * t_hat
            return map_coordinates(mask, [pts[:, 1] - 0.5, pts[:, 0] - 0.5], order=0,
                                   mode="constant", cval=cval).mean()
        W = []
        for t in np.linspace(0.02, 0.98, 49):
            c, dd = a + (b - a) * t, 0
            while dd < MAX_INWARD and row_mean(sw, c, dd, 1) >= 0.8:
                dd += 1
            if dd:   # the paper usually ends in a ruled line (a box, a scale bar): pass it too
                j = 0          # allow one anti-aliased row between paper and rule
                while j < 2 and row_mean(dk, c, dd + j, 0) < 0.5:
                    j += 1
                if j < 2:
                    while j < 6 and row_mean(dk, c, dd + j, 0) >= 0.5:
                        j += 1
                    dd += j
            W.append((float(t), float(dd)))
        hit = [p for p in W if p[1] >= 1]
        if len(hit) >= 0.3 * len(W):
            wf = ransac(hit, tol=2.0)
            if wf and wf["n"] >= 8:
                need = [-wf["a"] - MARGIN, -(wf["a"] + wf["b"]) - MARGIN]
                if min(need) >= -MAX_INWARD:
                    sh2 = [min(0.0, x) for x in need]
                    a, b = a + sh2[0] * n_hat, b + sh2[1] * n_hat
                    sh = [sh[0] + sh2[0], sh[1] + sh2[1]]
                    mode += "+white"
        # the FAA cut a few sheets' images short of the published corner
        # (Kodiak NE): keep the side MARGIN px inside the image
        H, Wd = sw.shape
        # only against the image edge this side faces (its normal's main axis);
        # moving inward by d moves that coordinate by d*|n|
        axis = int(abs(n_hat[1]) > abs(n_hat[0]))
        lo, hi = MARGIN, (Wd if axis == 0 else H) - MARGIN
        over = 0.0
        for p in (a, b):
            past = lo - p[axis] if n_hat[axis] < 0 else p[axis] - hi
            if past > 0:
                over = max(over, past / abs(n_hat[axis]))
        if over > 0:
            a, b = a - over * n_hat, b - over * n_hat
            sh = [sh[0] - over, sh[1] - over]
            mode += "+raster"
        lines[s] = (a, b - a)
        info[s] = dict(mode=mode, shift=[round(x, 2) for x in sh])
    return quad_from_lines(lines), info


def build_one(args):
    edition, key = args
    tif = tif_path(edition, key)
    with rasterio.open(tif) as ds:
        dk, wh, sw = classes(ds)
        base = iac2_quad(ds, key.split(":", 1)[1]) if key.startswith("sec:") else tac_quad(wh)
    quad, info = place(key, base, dk, wh, sw)
    return key, dict(file=tif.name, zip=tif.parent.name, base=base, quad=quad, edges=info)


# --------------------------------------------------------------------------
# review sheets


def _dim_outside(rgb, quad, xs, ys):
    inside = MPath(np.array(quad + [quad[0]])).contains_points(
        np.c_[xs.ravel(), ys.ravel()]).reshape(xs.shape)
    rgb = rgb.astype(float)
    rgb[~inside] = rgb[~inside] * 0.35 + np.array([0, 0, 90]) * 0.26
    return rgb.astype(np.uint8)


def _panel(ds, lut, quad, center, W, Z, label):
    from rasterio.windows import Window
    ci, ri = int(round(center[0])), int(round(center[1]))
    a = ds.read(1, window=Window(ci - W, ri - W, 2 * W, 2 * W), boundless=True, fill_value=0)
    ys, xs = np.mgrid[ri - W:ri + W, ci - W:ci + W] + 0.5
    rgb = lut[a]
    # off the image: magenta, never a palette colour that could pass for map
    off = (xs < 0) | (ys < 0) | (xs > ds.width) | (ys > ds.height)
    rgb[off] = (255, 0, 255)
    im = Image.fromarray(_dim_outside(rgb, quad, xs, ys)).resize((2 * W * Z, 2 * W * Z), Image.NEAREST)
    d = ImageDraw.Draw(im)
    q = [((x - (ci - W)) * Z, (y - (ri - W)) * Z) for x, y in quad]
    d.line(q + [q[0]], fill=(255, 0, 0), width=1)
    d.rectangle([0, 0, len(label) * 7 + 6, 14], fill=(0, 0, 0))
    d.text((3, 1), label, fill=(255, 255, 0))
    return im


def review_one(args):
    edition, key, crop, out, edition_label = args
    W, Z, OVW, g = 40, 3, 400, 6
    with rasterio.open(tif_path(edition, key)) as ds:
        lut = palette(ds)
        quad = [tuple(p) for p in crop["quad"]]
        f = ds.width / OVW
        h = int(ds.height / f)
        a = ds.read(1, out_shape=(h, OVW), resampling=rasterio.enums.Resampling.nearest)
        ys, xs = (np.mgrid[0:h, 0:OVW] + 0.5) * f
        ov = Image.fromarray(_dim_outside(lut[a], quad, xs, ys))
        ImageDraw.Draw(ov).line([(x / f, y / f) for x, y in quad + [quad[0]]], fill=(255, 0, 0), width=2)
        NW, NE, SE, SW = quad
        mid = lambda p, q: ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
        pts = [("NW", NW), ("N mid", mid(NW, NE)), ("NE", NE), ("W mid", mid(NW, SW)),
               ("E mid", mid(NE, SE)), ("SW", SW), ("S mid", mid(SW, SE)), ("SE", SE)]
        grid = [(0, 0), (1, 0), (2, 0), (0, 1), (2, 1), (0, 2), (1, 2), (2, 2)]
        panels = [_panel(ds, lut, quad, p, W, Z, k) for k, p in pts]
    s = 2 * W * Z
    sheet = Image.new("RGB", (OVW + g + 3 * s + 2 * g, max(ov.height, 3 * s + 2 * g) + 22), (30, 30, 30))
    kind, name = key.split(":", 1)
    ImageDraw.Draw(sheet).text(
        (4, 5), f"{name} {'SEC' if kind == 'sec' else 'TAC'}  {edition_label}  "
                f"(red line = crop; dimmed = dropped; panels 3x nearest)", fill=(255, 255, 255))
    sheet.paste(ov, (0, 22))
    for (gx, gy), p in zip(grid, panels):
        sheet.paste(p, (OVW + g + gx * (s + g), 22 + gy * (s + g)))
    sheet.save(out / f"{kind}_{name.replace(' ', '_')}.jpg", quality=72, optimize=True)
    return key


# --------------------------------------------------------------------------
# audit: where each side sits relative to the printed neatline


def edge_leaks(dk, sw, p0, p1, npts=81, half=6):
    """Two counts along one side, both 0 on a good crop:

    - ``on_rule``: the crop's outermost pixel is dark ink with collar paper
      within 4 px outside it, so the crop includes the printed neatline;
    - ``paper_in``: the crop's outer 3 px are collar paper (exact white)
      continuing outside, so the crop includes collar.

    A sample is the mean over ``2*half+1`` pixels along the side."""
    p0, p1 = np.array(p0, float), np.array(p1, float)
    t_hat = (p1 - p0) / np.linalg.norm(p1 - p0)
    n_hat = np.array([t_hat[1], -t_hat[0]])
    U = np.arange(-half, half + 1)

    def row(mask, c, u, cval):            # u < 0 inside the crop, u >= 0 outside
        pts = c[None, :] + (u + 0.5) * n_hat + U[:, None] * t_hat
        return map_coordinates(mask, [pts[:, 1] - 0.5, pts[:, 0] - 0.5], order=0,
                               mode="constant", cval=cval).mean()
    on_rule = paper_in = 0
    for t in np.linspace(0.02, 0.98, npts):
        c = p0 + (p1 - p0) * t
        if row(dk, c, -1, 0) >= 0.5 and max(row(sw, c, u, 1) for u in range(0, 4)) >= 0.8:
            on_rule += 1
        if all(row(sw, c, u, 1) >= 0.8 for u in range(-3, 4)):
            paper_in += 1
    return dict(n=npts, on_rule=on_rule, paper_in=paper_in)


def audit_one(args):
    edition, key, crop = args
    with rasterio.open(tif_path(edition, key)) as ds:
        dk, _, sw = classes(ds)
    q = crop["quad"]
    return key, {s: edge_leaks(dk, sw, q[i], q[j]) for s, (i, j) in SIDES.items()}


# --------------------------------------------------------------------------
# yaml


def to_yaml(edition: Path, crops: dict, masks: dict | None = None) -> str:
    from packtools.vfr_crops import raster_info   # the same reader the check uses
    iac2 = json.loads(IAC2.read_text())["charts"]
    excl = json.loads(EXCLUSIONS.read_text())
    L = ["# SPDX-License-Identifier: CC-BY-4.0",
         "# VFR chart crop table (SECT3): where each FAA Sectional and TAC GeoTIFF is cut.",
         "#",
         "# Generated by docs/evidence/sect3/crop_tool.py from the 2026-12-24 edition and",
         "# checked by eye on the review sheets in docs/evidence/sect3/review/. Both",
         "# reviewed editions have identical rasters (size and georeferencing) for every",
         "# sheet. How it was built and how to re-review it: docs/vfr_crops.md.",
         "# packtools/vfr_crops.py loads it and checks each new edition against it.",
         "#",
         "# sectional.corners: lat/lon, NAD83, decimal degrees. The crop is the quad whose",
         "#   sides are straight lines between them in the chart's own Lambert",
         "#   projection, which is how the neatline is printed.",
         "# sectional.iac2: the FAA's published corners (IAC 2, 21 Oct 2026, Table 1.3),",
         "#   the start point; a crop only ever moves inward from them.",
         "# tac.corners: pixel-edge coordinates (col, row) on the raster below.",
         "# raster: the GeoTIFF the crop was reviewed on. A different size or",
         "#   georeferencing fails the per-edition check until someone re-reviews.",
         "# edges: how each side was placed, for the reviewer.",
         "# masks: pixel rectangles (pixel-edge col0, row0, col1, row1 on the raster",
         "#   below) over an inset, legend panel or tint box printed inside the",
         "#   neatline; SECT4 leaves them transparent. Placed and reviewed in",
         "#   docs/evidence/sect3b/ (SECT3b).",
         "",
         "version: 1",
         "reviewed_editions: [2026-10-29, 2026-12-24]"]
    for product, prefix in (("sectional", "sec:"), ("tac", "tac:")):
        L += ["", f"{product}:"]
        for key in sorted(k for k in crops if k.startswith(prefix)):
            c, name = crops[key], key.split(":", 1)[1]
            tif = tif_path(edition, key)
            r = raster_info(tif)
            L += [f"  {name}:", f"    file: {c['file']}", f"    zip: {c['zip']}", "    corners:"]
            if product == "sectional":
                with rasterio.open(tif) as ds:
                    xy = [ds.transform * (col, row) for col, row in c["quad"]]
                    lons, lats = warp_transform(ds.crs, "EPSG:4269", [p[0] for p in xy], [p[1] for p in xy])
                for k, la, lo in zip(("nw", "ne", "se", "sw"), lats, lons):
                    L.append(f"      {k}: {{lat: {la:.7f}, lon: {lo:.7f}}}")
                ic = iac2[IAC2_NAME.get(name, name)]
                L.append("    iac2:")
                for k in ("nw", "ne", "se", "sw"):
                    L.append(f"      {k}: {{lat: {ic[k]['lat']:.6f}, lon: {ic[k]['lon']:.6f}}}")
            else:
                for k, (col, row) in zip(("nw", "ne", "se", "sw"), c["quad"]):
                    L.append(f"      {k}: {{col: {col:.2f}, row: {row:.2f}}}")
            L.append("    edges:")
            for s in "NESW":
                d = c["edges"][s]
                if d["mode"] == "override":
                    txt = "set by eye: " + d["why"]
                else:
                    base = ("printed neatline, 2 px inside" if d["mode"].startswith("neatline")
                            else f"{DEFAULT_INSET:.0f} px inside the "
                                 + ("IAC 2 line" if product == "sectional" else "map edge"))
                    if "+white" in d["mode"]:
                        base += "; then 2 px inside collar paper reaching past it"
                    if "+raster" in d["mode"]:
                        base += "; then 2 px inside the image, which the FAA cut short"
                    txt = base
                L.append(f"      {s.lower()}: {json.dumps(txt)}")
            if masks and masks.get(key):
                L.append("    masks:")
                for m in masks[key]:
                    c0, r0, c1, r1 = m["rect"]
                    L.append(f"      - {{name: {json.dumps(m['name'])}, col0: {c0}, row0: {r0}, "
                             f"col1: {c1}, row1: {r1}}}")
            t, p = r.transform, r.lcc
            L += ["    raster:", f"      width: {r.width}", f"      height: {r.height}",
                  f"      transform: [{', '.join(repr(float(v)) for v in t)}]",
                  f"      lcc: {{lat_0: {p.lat_0!r}, lon_0: {p.lon_0!r}, lat_1: {p.lat_1!r}, "
                  f"lat_2: {p.lat_2!r}, x_0: {p.x_0!r}, y_0: {p.y_0!r}}}"]
    L += ["", "excluded:"]
    for e in excl:
        L += [f"  - file: {e['file']}", f"    zip: {e['zip']}", f"    reason: {json.dumps(e['reason'])}"]
    return "\n".join(L) + "\n"


# --------------------------------------------------------------------------


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("build", "yaml", "review", "audit"):
        p = sub.add_parser(name)
        p.add_argument("edition", type=Path)
        if name != "build":
            p.add_argument("crops", type=Path)
        p.add_argument("--out", type=Path)
        p.add_argument("-j", "--jobs", type=int, default=3)
        p.add_argument("--only", nargs="*", help="sheet keys, e.g. sec:Denver tac:Denver")
        p.add_argument("--edition-label", default="2026-12-24")
        if name == "yaml":
            p.add_argument("--masks", type=Path,
                           help="docs/evidence/sect3b/masks_<edition>.json (SECT3b)")
    a = ap.parse_args(argv)
    excl = {e["file"] for e in json.loads(EXCLUSIONS.read_text())}
    keys = a.only or sheets(a.edition, excl)
    if a.cmd == "build":
        with Pool(a.jobs) as pool:
            res = dict(pool.map(build_one, [(a.edition, k) for k in keys]))
        a.out.write_text(json.dumps(res, indent=1, sort_keys=True))
        for k, v in sorted(res.items()):
            print(f"{k:28s}", " ".join(f"{s}:{d['mode']}" for s, d in v["edges"].items()))
        return 0
    crops = json.loads(a.crops.read_text())
    if a.cmd == "yaml":
        sys.path.insert(0, str(HERE.parents[2]))
        masks = json.loads(a.masks.read_text())["masks"] if a.masks else None
        a.out.write_text(to_yaml(a.edition, crops, masks))
        return 0
    if a.cmd == "review":
        a.out.mkdir(parents=True, exist_ok=True)
        with Pool(a.jobs) as pool:
            pool.map(review_one, [(a.edition, k, crops[k], a.out, a.edition_label) for k in keys])
        return 0
    if a.cmd == "audit":
        with Pool(a.jobs) as pool:
            res = dict(pool.map(audit_one, [(a.edition, k, crops[k]) for k in keys]))
        if a.out:
            a.out.write_text(json.dumps(res, indent=1, sort_keys=True))
        for k, v in sorted(res.items()):
            bad = {s: d for s, d in v.items() if d["on_rule"] or d["paper_in"]}
            print(f"{k:28s}", "ok" if not bad else " ".join(
                f"{s}: on_rule {d['on_rule']}/{d['n']} paper_in {d['paper_in']}/{d['n']}"
                for s, d in bad.items()))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
