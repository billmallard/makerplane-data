<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# AER-9162 (TRIMIND1): the trim style in the configurator, evidence

## `states_side_by_side.png`: every state, pyEfis beside the twin

Top: the real pyEfis `VerticalBar` and `HorizontalBar` in `bar_style: trim`
(`device.png`), built through the screen builder's own `apply_options` at
pyEfis `aer-9146/trimind1` (e59504a, PR #1048). Middle: the configurator's
twin, `trimBarSVG` out of the real `public/editor.html`, in headless Chromium
(`twin.png`). Bottom: the pixels that differ by more than 48/255 in any
channel, 1520 of 427,680 (0.36%). They are glyph antialiasing from the two
rasterizers, a 1 px baseline on `UP`, and the pointer's antialiased edge.
The geometry itself is pinned exactly by `test/trim_bar_twin.test.mjs`
against what the real widgets paint (254 cases).

Columns, left to right: neutral, +40 nose up, -60 nose down, +20 with a
takeoff range of 10 to 35, bad (suspect), old, failed. Bottom row: roll +50,
yaw -30 with a takeoff range of -20 to 10, roll old. Pitch 96x353 px and
roll/yaw 250x98 px, the bench layout's sizes (10x36 and 26x10 cells of
1920x1080). `states.json` lists the states.

```sh
cd configurator
export PYEFIS=/path/to/pyEfis                      # at aer-9146/trimind1 (e59504a) or later
export QT_QPA_PLATFORM=offscreen PYTHONPATH=$PYEFIS/src
python3 tools/trim_bar_oracle.py --states > states.json
python3 tools/trim_bar_oracle.py --render device.png
PW=/path/to/playwright-core CHROME=/path/to/chrome-headless-shell \
  FONT_DIR=/path/to/dejavu-fonts-ttf-2.37/ttf node tools/trim_bar_capture.mjs states.json twin.png
python3 tools/trim_bar_compare.py device.png twin.png states.json states_side_by_side.png
```

## `editor.png` and `editor_zoom.png`: in the editor

The real editor with three trim gauges as pyEfis's stock trim includes set
them (value and units off), the pitch gauge selected: the inspector shows
Style `trim` and the end labels. The device's served `aircraft.ini` holds a
pitch range of 10 to 35 and a yaw range of -20 to 10, so those two gauges draw
a band and roll draws none. The editor draws its resize handle over each
horizontal gauge's `R`. `editor_zoom.png` is the gauges at 2x, nearest
neighbour.

## `aircraft_card.png`: the aircraft page

The Takeoff trim card in demo mode: pitch 10 to 35, and yaw 20 to -20,
which the page refuses with the save's own message.

```sh
cd configurator
PW=/path/to/playwright-core CHROME=/path/to/chrome-headless-shell \
  SCHEMA=/path/to/schema.json node tools/trim_editor_capture.mjs editor.png aircraft_card.png
```

`SCHEMA` is `pyefis.editor.schema.build_schema()` at pyEfis e59504a, which
declares `bar_style`; the editor's other assets come from the dev site.
`editor_zoom.png` is `editor.png` cropped to (250, 480, 500, 740) and scaled
2x nearest-neighbour.
