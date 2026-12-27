# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Bill Mallard
#
# AER-9162 (TRIMIND1): the side-by-side for the PR. Stacks the real widgets'
# render (tools/trim_bar_oracle.py --render) over the twin's
# (tools/trim_bar_capture.mjs), captions each state, and adds a difference
# panel (white where the two differ by more than TOL in any channel), with the
# count of differing pixels printed.
#
#   python3 tools/trim_bar_compare.py device.png twin.png states.json OUT.png
import json
import sys

from PIL import Image, ImageChops, ImageDraw, ImageFont

TOL = 48


def main():
    dev_p, twin_p, states_p, out_p = sys.argv[1:5]
    dev, twin = Image.open(dev_p).convert("RGB"), Image.open(twin_p).convert("RGB")
    states = json.load(open(states_p))
    diff = ImageChops.difference(dev, twin)
    mask = diff.point(lambda v: 255 if v > TOL else 0).convert("L")
    differing = mask.histogram()[255]
    total = dev.width * dev.height
    W, H = dev.width, dev.height
    head, cap = 22, 34
    out = Image.new("RGB", (W, 3 * (H + head) + cap), (0, 0, 0))
    d = ImageDraw.Draw(out)
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", 13)
    except OSError:
        font = ImageFont.load_default()
    y = 0
    for label, img in (("pyEfis (real VerticalBar / HorizontalBar, bar_style: trim)", dev),
                       ("configurator twin (trimBarSVG in headless Chromium)", twin),
                       (f"difference > {TOL}/255 in any channel: {differing} of {total} px", mask.convert("RGB"))):
        d.text((8, y + 4), label, fill=(200, 200, 200), font=font)
        out.paste(img, (0, y + head))
        y += H + head
    verts = [s for s in states if s["type"] == "vertical_bar_gauge"]
    horiz = [s for s in states if s["type"] == "horizontal_bar_gauge"]
    d.text((8, y + 2), "columns: " + " | ".join(s["caption"] for s in verts), fill=(200, 200, 200), font=font)
    d.text((8, y + 18), "bottom row: " + " | ".join(s["caption"] for s in horiz), fill=(200, 200, 200), font=font)
    out.save(out_p)
    print(f"{differing} of {total} px differ by more than {TOL}")


if __name__ == "__main__":
    main()
