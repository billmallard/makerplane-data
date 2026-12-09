# SPDX-License-Identifier: Apache-2.0
"""SECT1 throwaway: how many tiles change between two chart editions?

Compares two --dump-dir trees written by measure_vfr_tiles.py for the same
chart and crop (PNG-8 native tiles). A tile counts as unchanged only if its
decoded pixels are identical; the PNG bytes are compared too, to show
whether a byte-level (sha256) delta would see the same thing.

    python edition_diff.py d1029 d1224
"""

import hashlib
import json
import os
import sys

import numpy as np
from PIL import Image


def main(a_dir, b_dir):
    names = sorted(n for n in os.listdir(a_dir) if n.endswith(".png"))
    same_px = same_bytes = 0
    changed_bytes = 0
    changed_px = []
    for n in names:
        pa, pb = os.path.join(a_dir, n), os.path.join(b_dir, n)
        ba, bb = open(pa, "rb").read(), open(pb, "rb").read()
        if hashlib.sha256(ba).digest() == hashlib.sha256(bb).digest():
            same_bytes += 1
        ia = np.asarray(Image.open(pa).convert("RGBA"))
        ib = np.asarray(Image.open(pb).convert("RGBA"))
        diff = int((ia != ib).any(axis=2).sum())
        if diff == 0:
            same_px += 1
        else:
            changed_px.append(diff)
            changed_bytes += len(bb)
    total_bytes = sum(os.path.getsize(os.path.join(b_dir, n)) for n in names)
    res = {
        "tiles": len(names),
        "byte_identical": same_bytes,
        "pixel_identical": same_px,
        "changed": len(changed_px),
        "changed_tile_bytes": changed_bytes,
        "all_tile_bytes": total_bytes,
        "changed_px_median": int(np.median(changed_px)) if changed_px else 0,
        "changed_px_max": max(changed_px) if changed_px else 0,
        "changed_px_total": int(sum(changed_px)),
        "px_per_tile": 640 * 640,
    }
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
