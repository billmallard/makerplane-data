# AER-7871 -- tab_section Phase C: nested layers panel, drag into / out of a tab

Editor twin renders from the REAL editor (`public/editor.html`) driven with
real mouse drags and clicks by `tools/tab_phase_c_capture.mjs`: a 1024x600
panel holding a `tab_section` (tabs ENGINE and FUEL) and a top-level RPM arc
gauge. `/api/*` is answered locally, `/assets/editor/*` (schema.json) is
proxied from pyefis-dev, headless Chromium. Every image is 1:1.

| File | Editor | What it shows |
|---|---|---|
| `before_1_layers.png` | `dev` at `497a6e4` | Layers panel: the tab_section is one row; its children are not listed |
| `before_3_after_drag.png` | `dev` at `497a6e4` | The gauge dragged onto the ENGINE tab stays a top-level instrument (`before_3.yaml`) |
| `after_1_layers.png` | this branch | Layers panel lists each tab and its children, top = front |
| `after_2_drag_into_tab.png` | this branch | Mid-drag: the tab it will land in is outlined green |
| `after_3_in_tab.png` | this branch | Released: the gauge is a child of ENGINE, same place on the glass, re-based to the tab grid (40x55 screen cells -> 46x100 tab cells) |
| `after_4_reordered.png` | this branch | "Send to back" with the child selected moves it to the back of its tab (first in the tab's list) |
| `after_5_drag_out.png` | this branch | Mid-drag past the tab's edge: dashed orange outline, the screen outlined green |
| `after_6_out_of_tab.png` | this branch | Released: top-level again, back to 40x55 screen cells |

`after_N.yaml` is the saved YAML (the Code pane) at each step.

Reproduce (paths as on the agent container; see the capture script's header):

```bash
cd configurator
LD_LIBRARY_PATH=<chromium libs> FONTCONFIG_FILE=<fonts.conf> \
PW=<node_modules>/playwright CHROME=<chrome-headless-shell> \
  node tools/tab_phase_c_capture.mjs OUTDIR
# before: the same script with public/ taken from dev
#   git archive origin/dev configurator/public | tar -x -C BASE --strip-components=1
#   (it stops at step 3, since dev has no nested layer rows to click)
```
