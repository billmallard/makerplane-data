# AER-7862: the nav_radio twin

The editor's `nav_radio` twin (`crGeom` with `NR_KIND`, `crSvg` in
`public/editor.html`) beside the real pyEfis widget
(`instruments/radio.NavRadio`, pyEfis #771, at dev 64576a00), both in the
schema's preview state (114.90 RZS, a VOR; standby 110.30).

- `compare_x2.png`: three cases stacked: 400 x 200 at defaults, 300 x 160 as
  radio 2 with touch to tune off (no edit icon), and 240 x 120 in DejaVu Sans.
  Each case shows the device render, then the twin, then an overlay (red is
  device only, cyan is twin only). The image is 2x nearest neighbour.
- `pyefis_*.png` / `twin_*.png`: the 1:1 halves, both over black.
- `editor_two_radios.png`, `canvas_two_radios.png`: the real editor with two
  NAV radios dragged from the palette beside an attitude indicator. The second
  is set to radio 2 with touch to tune off and is selected, so the inspector
  shows its options. `saved.yaml` is what Save writes for that panel.

Measured with `ImageChops.difference` on luminance, the share of pixels that
differ by more than 48 of 255 is 0.5% (defaults), 2.0% (300 x 160) and 1.9%
(240 x 120). All of those pixels are on glyph edges: Qt places hinted,
whole-pixel glyph advances and the browser does not. Geometry, colours and
font sizes are pinned exactly by `test/nav_radio_twin.test.mjs`.

## Regenerate

From `configurator/`, with PyQt6, a pyEfis `dev` checkout, a headless Chromium
and the DejaVu 2.37 TTFs:

```bash
export PYEFIS=/path/to/pyEfis QT_QPA_PLATFORM=offscreen PYTHONPATH=$PYEFIS/src:$PYEFIS
export PW=/path/to/node_modules/playwright-core CHROME=/path/to/chrome-headless-shell FONT_DIR=/path/to/dejavu/ttf
O=tools/renders/AER-7862
cap() { OPTIONS="$3" python3 tools/nav_radio_oracle.py --render $O/pyefis_$4.png $1 $2
        RADIO=nav OPTIONS="$3" node tools/com_radio_capture.mjs $O/twin_$4.png $1 $2; }
cap 400 200 '{}' 400x200
cap 300 160 '{"radio_id":2,"touch_edit":false}' 300x160_nav2
cap 240 120 '{"font_family":"DejaVu Sans"}' 240x120_sans
python3 tools/autopilot_panel_compare.py $O/compare_x2.png 2 \
  "400 x 200, defaults" $O/pyefis_400x200.png $O/twin_400x200.png \
  "300 x 160, radio 2, touch to tune off" $O/pyefis_300x160_nav2.png $O/twin_300x160_nav2.png \
  "240 x 120, DejaVu Sans" $O/pyefis_240x120_sans.png $O/twin_240x120_sans.png
RADIO=nav node tools/com_radio_editor_capture.mjs $O > $O/saved.yaml
```
