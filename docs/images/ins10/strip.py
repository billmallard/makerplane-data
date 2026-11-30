# SPDX-License-Identifier: Apache-2.0
# The four preview states side by side, 2x nearest-neighbour (README.md).
import sys
from PIL import Image

d = sys.argv[1]
ims = [Image.open(f"{d}/oil_{k}.png").convert("RGB") for k in ("live", "bad", "old", "failed")]
strip = Image.new("RGB", (sum(i.width for i in ims) + 10 * (len(ims) - 1), max(i.height for i in ims)), (13, 17, 23))
x = 0
for i in ims:
    strip.paste(i, (x, 0))
    x += i.width + 10
strip.resize((strip.width * 2, strip.height * 2), Image.NEAREST).save(f"{d}/oil_states_2x.png")
