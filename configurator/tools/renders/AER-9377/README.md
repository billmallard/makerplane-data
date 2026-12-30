# AER-9377: Pitch, Roll and Yaw Trim in the palette (TRIMPAL1)

pyEfis#1089 (TRIMPAL1) adds three one-instrument entries to the palette
catalog, `groups.json` (pyEfis `src/pyefis/editor/groups.py`). The editor
drops a one-instrument entry as an ordinary instrument, and draws a trim-style
bar's palette picture with the trim twin. These are the real editor
(`public/editor.html` on this branch) served with that catalog; no Worker
runs, and `/api/*` is answered by the capture script.

- `palette.png`: the palette's catalog section. The five CHT/EGT groups are
  unchanged; Pitch, Roll and Yaw Trim follow, each pictured as its trim twin
  at its default size on a 1280 x 800 panel. `palette_x3.png` is the same,
  3x, nearest neighbour.
- `placed.png`: an empty panel after a real HTML5 drag of each entry onto the
  canvas, with the pitch gauge selected. The inspector shows a Vertical Bar
  Gauge with the entry's options (FIX key TRIMP, Style trim), editable with
  no ungroup, and the knob ring lists all three in the stock order.
- `saved.yaml`: the pyEfis config the editor saves for that panel: three bar
  gauges, no group.

## Regenerate

```sh
# groups.json from the pyEfis catalog change
cd pyEfis && PYTHONPATH=src python3 tools/build_editor_assets.py --out /tmp/assets

# from configurator/
PW=/path/to/playwright-core CHROME=/path/to/chrome-headless-shell \
GROUPS_JSON=/tmp/assets/groups.json \
  node tools/trim_palette_capture.mjs tools/renders/AER-9377/palette.png \
    tools/renders/AER-9377/placed.png tools/renders/AER-9377/saved.yaml
python3 -c "from PIL import Image; im = Image.open('tools/renders/AER-9377/palette.png'); \
  im.resize((im.width * 3, im.height * 3), Image.NEAREST).save('tools/renders/AER-9377/palette_x3.png')"
```

The rest of `/assets/editor/*` (schema, thumbnails) is proxied to the dev
site. The script fails unless the three entries exist, show the trim twin,
drop as three non-group instruments and draw three trim twins on the canvas.
