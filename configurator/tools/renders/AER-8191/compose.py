# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Bill Mallard
#
# AER-8191: compose compare_<scene>.png -- the Pi 5 device frames (pi8191.sh)
# beside the editor twin's renders (render_svs_night.mjs), one row per
# palette/dimmer level: day DIM 100, night DIM 100, night DIM 50.
#   python3 compose.py <device dir> <twin dir> <out dir> <DejaVuSans.ttf>
import sys
from PIL import Image, ImageDraw, ImageFont
DEV, TWIN, OUT = sys.argv[1:4]
font = ImageFont.truetype(sys.argv[4], 18)
ROWS = [("day", 100), ("night", 100), ("night", 50)]
for s in ["coastal", "mountains", "approach", "final"]:
    L = 28
    sheet = Image.new("RGB", (1600, len(ROWS) * (480 + L)), (30, 30, 30))
    d = ImageDraw.Draw(sheet)
    for r, (pal, dim) in enumerate(ROWS):
        name = f"{s}_{pal}_dim{dim}.png"
        for c, (src, lab) in enumerate(((DEV, "Device (Pi 5)"), (TWIN, "Editor twin"))):
            x, y = c * 800, r * (480 + L)
            sheet.paste(Image.open(f"{src}/{name}").convert("RGB").resize((800, 480)), (x, y + L))
            d.text((x + 6, y + 4), f"{s}: {lab}, {pal}, DIM {dim}", fill=(255, 255, 255), font=font)
    sheet.save(f"{OUT}/compare_{s}.png", optimize=True)
