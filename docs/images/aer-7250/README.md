<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# AER-7250 (HSIO1b): the HSI preview is heading-up only

`arc_save_before_after.png`: an HSI saved with `orientation: arc`, at 425 px.
Rows: `top_panel`, `corners`. Columns, left to right:

1. **device**: the real pyEfis HSI on `dev` (4e77ebc6, after HSIO1, #696),
   at the editor preview's sample pose (heading 087, bug 050, course 110, a
   standard-rate right turn). pyEfis no longer has an arc view, so it draws
   the rose whatever the save says.
2. **editor before**: `buildHSI` from `dev`'s `editor.html`, which still
   drew the arc view for that save.
3. **editor after**: `buildHSI` from this branch: the heading-up rose.

The rose itself is not changed by this branch. For every input without
`arc`, the branch's `buildHSI` markup is byte-identical to `dev`'s (480
renders). So the rose's existing differences from the device are not new:
its heavier strokes, and the `corners` GPS label drawn over the HDG box.

## Regenerate

The device column comes from the turn-rate oracle, and the twin columns
come from headless Chromium:

```bash
cd configurator
QT_QPA_PLATFORM=offscreen PYEFIS=/path/to/pyEfis FONT_DIR=/path/to/dejavu \
  python3 tools/hsi_turn_trend_oracle.py /tmp/tt 425
git show be60e6d:configurator/public/editor.html > /tmp/editor.before.html   # dev before HSIO1b
PW=/path/to/playwright-core CHROME=/path/to/chrome-headless-shell \
  node tools/hsi_heading_up_evidence.mjs /tmp/tt /tmp/editor.before.html public/editor.html \
  ../docs/images/aer-7250/arc_save_before_after.png
```

`FONT_DIR` must hold DejaVu Sans Condensed, which is the HSI's font.
