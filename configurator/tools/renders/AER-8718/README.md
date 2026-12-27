# AER-8718: HSI `readout_layout: inside`, widget and twin

`side_by_side.png`, one row per config (`inside`, `inside_brg12_boot`,
`inside_colours`). Left to right: the real pyEfis HSI offscreen
(`device_<config>.png`), the editor twin (`twin_<config>.png`), and an
overlay with the widget in the red channel and the twin in green and blue,
so a match reads grey or white and a miss shows red or cyan fringes.

The widget is pyEfis branch `aer-8618/rnd1a-round-gauges` at `beb10962`
(the `inside` layout is its commit `d4970557`), at 425 x 425 px. The twin is
the editor's crop of the same options, resized to 425 px for the overlay.
The rose's stroke weights and the centre symbol differ as they do in every
other layout's preview; this change touches only the readouts.

## Regenerate

```sh
# 1. The widget renders and the fixture (needs PyQt6 and DejaVu fonts).
QT_QPA_PLATFORM=offscreen PYEFIS=/path/to/pyEfis \
  python3 tools/hsi_inside_oracle.py OUT
# test/fixtures/hsi_inside_pyefis.json is OUT/hsi_inside_oracle.json.

# 2. The twin, through the real editor in headless Chromium.
PW=/path/to/node_modules/playwright-core CHROME=/path/to/chrome-headless-shell \
  node tools/hsi_bearing_capture.mjs OUT/hsi_inside_oracle.json OUT/twin twin

# 3. The sheet.
cd OUT && python3 - <<'EOF'
from PIL import Image
rows = []
for n in ["inside", "inside_brg12_boot", "inside_colours"]:
    a = Image.open(f"{n}.png").convert("RGB")
    b = Image.open(f"twin/twin_{n}.png").convert("RGB").resize(a.size, Image.LANCZOS)
    ov = Image.merge("RGB", (a.convert("L"), b.convert("L"), b.convert("L")))
    row = Image.new("RGB", (a.width * 3 + 20, a.height), "#333")
    for i, im in enumerate((a, b, ov)):
        row.paste(im, (i * (a.width + 10), 0))
    rows.append(row)
sheet = Image.new("RGB", (rows[0].width, sum(r.height for r in rows) + 20), "#333")
for i, r in enumerate(rows):
    sheet.paste(r, (0, i * (r.height + 10)))
sheet.save("sheet.png")
EOF
```
