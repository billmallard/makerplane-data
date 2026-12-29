<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# VSLIM2 (AER-9302): the autopilot's vertical-speed limit rows

Captured from `configurator/public/aircraft.html?demo=1` (the demo profile is
piston) in headless Chromium at 2x, by `capture.mjs`, which also prints the
profile, Save's state and the message box at each step:

| File | State |
|---|---|
| `valid_rows.png` | 2,200 fpm down, 1,200 up: saved as typed, Save enabled, no message |
| `out_of_range_rows.png`, `out_of_range_box.png` | 6,000 fpm down: the field is red, Save is disabled, and the box names the range |
| `piston_warning_rows.png`, `piston_warning_box.png` | 4,000 fpm up on a piston profile: a "Check:" warning, Save still enabled |

Regenerate, from the repo root:

```bash
PLAYWRIGHT=<path to playwright>/index.js node docs/images/aer-9302/capture.mjs
```

In the agents' container that needs `LD_LIBRARY_PATH` pointed at Chromium's
shared libraries and a `FONTCONFIG_FILE` naming a fonts directory, or the
page's `<select>` crashes the browser.
