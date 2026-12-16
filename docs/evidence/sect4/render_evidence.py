# SPDX-License-Identifier: Apache-2.0
"""SECT4 evidence: pictures of one built chart pack, read back from the zip.

    python docs/evidence/sect4/render_evidence.py charts-us-central-261224.pack \
        --out docs/evidence/sect4

Writes
  overview_k0.jpg   every sec/k0 tile in the pack, one per terrain cell, at
                    96 px per degree, on magenta where the pack has no pixel
  tiles.jpg         1:1 tiles: a native Sectional tile, a TAC tile (each the
                    middle fully opaque PNG-8 tile of its level), and the RGBA
                    Sectional tile with the most opaque pixels
  seam_zoom.png     the RGBA tile's south-west 200 px, 3x nearest-neighbour
  pack_stats.json   member counts, how many tiles are PNG-8 and how many RGBA
"""

import argparse
import io
import json
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

MAGENTA = (255, 0, 255)


def rgba(z, name):
    return Image.open(io.BytesIO(z.read(name))).convert("RGBA")


def cell_sw(cell):
    lat = int(cell[1:3]) * (1 if cell[0] == "N" else -1)
    lon = int(cell[4:7]) * (1 if cell[3] == "E" else -1)
    return lat, lon


def overview(z, names, px=96):
    k0 = [n for n in names if n.startswith("sec/k0/")]
    cells = [cell_sw(n.split("/")[2]) for n in k0]
    la0, la1 = min(c[0] for c in cells), max(c[0] for c in cells)
    lo0, lo1 = min(c[1] for c in cells), max(c[1] for c in cells)
    W, H = (lo1 - lo0 + 1) * px, (la1 - la0 + 1) * px
    canvas = Image.new("RGB", (W, H), MAGENTA)
    for n, (la, lo) in zip(k0, cells):
        t = rgba(z, n).resize((px, px), Image.Resampling.BOX)
        canvas.paste(t, ((lo - lo0) * px, (la1 - la) * px), t)
    d = ImageDraw.Draw(canvas)
    for lo in range(lo0, lo1 + 2):
        d.line([((lo - lo0) * px, 0), ((lo - lo0) * px, H)], fill=(80, 80, 80))
    for la in range(la0, la1 + 2):
        d.line([(0, (la1 + 1 - la) * px), (W, (la1 + 1 - la) * px)], fill=(80, 80, 80))
    return canvas, (la0, lo0, la1 + 1, lo1 + 1)


def pick_seam(z, names):
    """The RGBA Sectional k2 tile (truecolour: more colours than one palette)
    with the most opaque pixels."""
    best, score = None, -1
    for n in names:
        if not n.startswith("sec/k2/"):
            continue
        data = z.read(n)
        if data[25] != 6:            # colour type 6: RGBA
            continue
        a = np.asarray(Image.open(io.BytesIO(data)))
        s = int((a[..., 3] > 0).sum())
        if s > score:
            best, score = n, s
    return best


def pick_full(z, names, prefix):
    """The middle fully opaque PNG-8 tile under ``prefix``."""
    full = []
    for n in names:
        if n.startswith(prefix):
            data = z.read(n)
            if data[25] == 3 and (np.asarray(Image.open(io.BytesIO(data)).convert("RGBA"))[..., 3]
                                  == 255).all():
                full.append(n)
    return full[len(full) // 2] if full else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pack")
    ap.add_argument("--out", required=True)
    ap.add_argument("--native", help="Sectional tile to show (default: picked)")
    ap.add_argument("--tac", help="TAC tile to show (default: picked)")
    o = ap.parse_args()
    out = Path(o.out)
    out.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(o.pack) as z:
        names = z.namelist()
        ov, bbox = overview(z, names)
        ov.save(out / "overview_k0.jpg", quality=88)
        seam = pick_seam(z, names)
        native = o.native or pick_full(z, names, "sec/k2/")
        tac = o.tac or pick_full(z, names, "tac/k3/")
        picks = [(native, "Sectional k=2"), (tac, "TAC k=3"), (seam, "RGBA seam tile")]
        sheet = Image.new("RGB", (3 * 640 + 40, 640 + 40), (40, 40, 40))
        d = ImageDraw.Draw(sheet)
        for i, (n, label) in enumerate(picks):
            if n and n in names:
                t = rgba(z, n)
                bg = Image.new("RGB", t.size, MAGENTA)
                bg.paste(t, (0, 0), t)
                sheet.paste(bg, (10 + i * 650, 30))
            d.text((10 + i * 650, 8), f"{label}: {n}", fill=(255, 255, 255))
        sheet.save(out / "tiles.jpg", quality=90)
        if seam:
            t = rgba(z, seam)
            bg = Image.new("RGB", t.size, MAGENTA)
            bg.paste(t, (0, 0), t)
            h = bg.height
            bg.crop((0, h - 200, 200, h)).resize((600, 600), Image.Resampling.NEAREST).save(
                out / "seam_zoom.png")
        stats = {"pack": Path(o.pack).name, "overview_bbox_s_w_n_e": bbox,
                 "native_tile": native, "tac_tile": tac, "seam_tile": seam,
                 "members": len(names)}
        for n in names:
            if n.endswith(".png"):
                key = "/".join(n.split("/")[:2])
                kind = "rgba" if z.read(n)[25] == 6 else "png8"
                stats.setdefault(key, {"png8": 0, "rgba": 0})[kind] += 1
        (out / "pack_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
        print(json.dumps(stats, indent=1))


if __name__ == "__main__":
    main()
