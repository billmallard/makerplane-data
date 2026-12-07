# AER-7531: the com_radio twin

The editor's `com_radio` twin (`crGeom` / `crSvg` in `public/editor.html`)
beside the real pyEfis widget (`instruments/radio.ComRadio`, pyEfis #752, at
9e545c76), both in the schema's preview state.

- `compare_x2.png`: three cases stacked: 400 x 200 at defaults, 400 x 200 with
  the volume and squelch row, and 300 x 160 as radio 2 with the volume row.
  Each case shows the device render, then the twin, then an overlay (red is
  device only, cyan is twin only). The image is 2x nearest neighbour.
- `pyefis_*.png` / `twin_*.png`: the 1:1 halves, both over black.
- `editor_two_radios.png`, `canvas_two_radios.png`: the real editor with two
  COM radios dragged from the palette beside an attitude indicator. The second
  is set to radio 2 with its volume row and is selected, so the inspector shows
  its options. `saved.yaml` is what Save writes for that panel.

Measured with `ImageChops.difference` on luminance, the share of pixels that
differ by more than 48 of 255 is 0.1% (defaults), 0.5% (levels) and 2.3%
(300 x 160). All of those pixels are on glyph edges: Qt places hinted,
whole-pixel glyph advances and the browser does not. Geometry, colours and
font sizes are pinned exactly by `test/com_radio_twin.test.mjs`.

## Regenerate

From `configurator/`, with PyQt6, a pyEfis `dev` checkout, a headless Chromium
and the DejaVu 2.37 TTFs:

```bash
export PYEFIS=/path/to/pyEfis QT_QPA_PLATFORM=offscreen PYTHONPATH=$PYEFIS/src:$PYEFIS
export PW=/path/to/node_modules/playwright-core CHROME=/path/to/chrome-headless-shell FONT_DIR=/path/to/dejavu/ttf
O=tools/renders/AER-7531
cap() { OPTIONS="$3" python3 tools/com_radio_oracle.py --render $O/pyefis_$4.png $1 $2
        OPTIONS="$3" node tools/com_radio_capture.mjs $O/twin_$4.png $1 $2; }
cap 400 200 '{}' 400x200
cap 400 200 '{"show_volume":true,"show_squelch":true}' 400x200_levels
cap 300 160 '{"radio_id":2,"show_volume":true}' 300x160_com2
python3 tools/autopilot_panel_compare.py $O/compare_x2.png 2 \
  "400 x 200, defaults" $O/pyefis_400x200.png $O/twin_400x200.png \
  "400 x 200, volume and squelch" $O/pyefis_400x200_levels.png $O/twin_400x200_levels.png \
  "300 x 160, radio 2, volume" $O/pyefis_300x160_com2.png $O/twin_300x160_com2.png
node tools/com_radio_editor_capture.mjs $O > $O/saved.yaml
```
