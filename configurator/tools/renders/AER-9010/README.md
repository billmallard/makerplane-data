# AER-9010: the nav_radio twin's CRS box (NAVCRS1)

pyEfis #1031 (NAVCRS1) cut each `nav_radio`'s standby row: the standby box
keeps 60% of it, and a CRS box (the `CRS` label in the STBY label's font, the
course in `tag_color`, the edit ring) takes the rest
(`NavRadio._crs_split` / `_paint_extra`, pyEfis `dev` 194a07c1). These are the
real widget and the editor's twin (`crGeom` with `NR_KIND`, `crSvg` in
`public/editor.html`), in the schema's preview state (114.90 RZS, a VOR;
standby 110.30; course 090).

- `before_x2.png`: pyEfis `dev` against the twin on makerplane-data `dev`
  (before this change), three cases. In each case: the device render, the twin,
  then an overlay where red is device only and cyan is twin only. The twin still
  draws the full-width standby box and no CRS box. Shown 2x, nearest neighbour.
- `after_x2.png`: the same three cases against this change, plus a fourth
  where the course has no report (`course: ""`), which both draw as `---°` in
  the label colour.
- `pyefis_*.png`, `twin_before_*.png`, `twin_after_*.png`: the 1:1 halves, all
  over black.

Measured with `ImageChops.difference` on luminance, the share of pixels that
differ by more than 48 of 255, before -> after: 1.8% -> 0.5% (400 x 200),
3.3% -> 2.2% (300 x 160, radio 2, touch to tune off), 3.5% -> 2.1% (240 x 120,
DejaVu Sans), 1.5% -> 0.5% (no course report). What is left is on glyph edges,
as on AER-7862: Qt places hinted, whole-pixel glyph advances and the browser
does not. `test/nav_radio_twin.test.mjs` pins geometry, colours and font sizes
exactly.

## Regenerate

From `configurator/`, with PyQt6, a pyEfis `dev` checkout, a headless Chromium,
the DejaVu 2.37 TTFs (a `FONTCONFIG_FILE` that names their directory), and a
worktree of makerplane-data `dev` from before this change at `$BEFORE`:

```bash
export PYEFIS=/path/to/pyEfis QT_QPA_PLATFORM=offscreen PYTHONPATH=$PYEFIS/src:$PYEFIS
export PW=/path/to/node_modules/playwright-core CHROME=/path/to/chrome-headless-shell FONT_DIR=/path/to/dejavu/ttf
O=tools/renders/AER-9010
cap() { OPTIONS="$3" PREVIEW="$5" python3 tools/nav_radio_oracle.py --render $O/pyefis_$4.png $1 $2
        RADIO=nav OPTIONS="$3" PREVIEW="$5" node tools/com_radio_capture.mjs $O/twin_after_$4.png $1 $2
        (cd $BEFORE/configurator && RADIO=nav OPTIONS="$3" node tools/com_radio_capture.mjs $OLDPWD/$O/twin_before_$4.png $1 $2); }
cap 400 200 '{}' 400x200 '{}'
cap 300 160 '{"radio_id":2,"touch_edit":false}' 300x160_nav2 '{}'
cap 240 120 '{"font_family":"DejaVu Sans"}' 240x120_sans '{}'
cap 400 200 '{}' 400x200_nocourse '{"course":""}'
python3 tools/autopilot_panel_compare.py $O/before_x2.png 2 \
  "BEFORE: 400 x 200, defaults" $O/pyefis_400x200.png $O/twin_before_400x200.png \
  "BEFORE: 300 x 160, radio 2, touch to tune off" $O/pyefis_300x160_nav2.png $O/twin_before_300x160_nav2.png \
  "BEFORE: 240 x 120, DejaVu Sans" $O/pyefis_240x120_sans.png $O/twin_before_240x120_sans.png
python3 tools/autopilot_panel_compare.py $O/after_x2.png 2 \
  "AFTER: 400 x 200, defaults" $O/pyefis_400x200.png $O/twin_after_400x200.png \
  "AFTER: 300 x 160, radio 2, touch to tune off" $O/pyefis_300x160_nav2.png $O/twin_after_300x160_nav2.png \
  "AFTER: 240 x 120, DejaVu Sans" $O/pyefis_240x120_sans.png $O/twin_after_240x120_sans.png \
  "AFTER: 400 x 200, no course report" $O/pyefis_400x200_nocourse.png $O/twin_after_400x200_nocourse.png
```

The `$BEFORE` tree's capture script serves its page without a charset. That
does not matter for the before twin, which draws no degree sign.
