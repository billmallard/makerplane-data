<!-- SPDX-License-Identifier: CC-BY-4.0 -->

# AER-7158: the moving map's per-layer range options (DCLTR6, pyEfis#697)

`before_after.png`: the moving map's properties panel, from the roads switch
down to the traffic switch, at 1:1. Left: the editor on makerplane-data `dev`
(`b7e4fbc`). Right: the editor with this change. Both load the same saved
design, a full-screen moving map with `airports_max_nm: 173` and
`roads_max_nm: 120` set. Every other range option is unset, so its field shows
the schema default as a greyed placeholder.

## Sources

- Editor schema from `https://pyefis-dev.aerocommons.org/assets/editor/schema.json`,
  built from pyEfis `3625d7d` (the pyEfis#697 merge), served on 2026-12-02.
- makerplane-data `dev` at `b7e4fbc` for the left column.

## Regenerate

From `configurator/`, with a headless Chromium:

```bash
export PW=/path/to/playwright-core CHROME=/path/to/chrome-headless-shell
node tools/map_range_options_capture.mjs OUT/after.png
git archive b7e4fbc configurator/public | tar -x -C OUT/base
PUBLIC=OUT/base/configurator/public node tools/map_range_options_capture.mjs OUT/before.png
python3 -c "
from PIL import Image
a, b = Image.open('OUT/before.png'), Image.open('OUT/after.png')
s = Image.new('RGB', (a.width + b.width + 24, max(a.height, b.height)), (13, 17, 23))
s.paste(a, (0, 0)); s.paste(b, (a.width + 24, 0)); s.save('before_after.png')"
```
