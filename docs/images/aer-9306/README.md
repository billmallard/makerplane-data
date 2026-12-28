<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# EDT1 (AER-9306): every editor control has a tooltip and an accessible name

Captured from the real `configurator/public/editor.html` in headless Chromium
by `configurator/tools/control_help_capture.mjs`. `/api/*` is answered by the
script with a two-screen design, and `/assets/editor/*` is proxied to the dev
site.

- `toolbar_before.png`, `toolbar_after.png`: the toolbar from `origin/dev` and
  from this branch, with the pointer away. The two files are pixel-identical
  (PIL `ImageChops.difference(...).getbbox()` is `None`): EDT1 changes no look.
- `toolbar_aria_before.txt`, `toolbar_aria_after.txt`: the toolbar's
  accessibility tree (Playwright `ariaSnapshot`), the name a screen reader
  reads for each control.
- `tip_snap.png`, `tip_delete.png`: the pointer on Snap and on Delete in the
  toolbar.
- `tip_set_default.png`: the pointer on Set default in the screens bar.
- `tip_push.png`: the pointer on the knob's Push picker. Its keys read "not in
  the FIX catalogue" because the dev site's catalogue has no ENC3 or BTN3;
  that is the existing note, unchanged by EDT1.

Headless Chromium does not paint the browser's native tooltip. A tip capture
hovers the control, reads the `title` the page set on it (or on the label
around it) and draws that text in a box under the control. The words are the
page's own; the box is the capture's.

## Reproduce

```bash
cd configurator
export PW=/path/to/playwright-core CHROME=/path/to/chrome-headless-shell
# before: origin/dev's public/, toolbar only
mkdir -p /tmp/before && git -C .. archive origin/dev configurator/public | tar -x -C /tmp/before
PUBLIC_DIR=/tmp/before/configurator/public TIPS=0 node tools/control_help_capture.mjs /tmp/cap_before
# after: this checkout, toolbar and the four tips
node tools/control_help_capture.mjs /tmp/cap_after
python3 -c "from PIL import Image, ImageChops as C; \
  a, b = (Image.open(f'/tmp/cap_{s}/toolbar.png').convert('RGB') for s in ('before', 'after')); \
  print(C.difference(a, b).getbbox())"   # None: identical
```
