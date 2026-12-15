# AER-8191 (SVSNIGHT1): the SVS preview in the night scene palette and at a panel dimmer level

The editor's `renderSVS()` twin now ports pyEfis SVSNIGHT1 (pyEfis #870,
branch `aer-8175/svsnight1`, `src/pyefis/instruments/ai/terrain_shading.py`
`scene_light()` and the `svs_gl.py` shaders): `svs_scene_palette`
(`day` | `night`) and the panel dimmer. The dimmer is a preview control in the
inspector ("Preview at panel dimmer"), never saved.

## What is here

| File | What it shows |
|---|---|
| `compare_<scene>.png` | Left: the Pi 5 device frame (`svs_capture --terrain-only`, pyEfis `5e371a3d`). Right: the editor twin. Rows: day at DIM 100, night at DIM 100, night at DIM 50. The four preview poses (pyEfis `tools/export_svs_preview_patch.py` SCENES), 800x480, the twin at `pitchDegreesShown: 50` (the device default). |
| `ratios.txt` | Night / day mean colour, per channel, in a sky box (rows 0-80) and a land box (rows 360-480), device and twin, from the same 24 frames. |
| `editor_scenes.png` | The real editor page (headless Chromium, `editor_capture.mjs`) at the approach pose: saved `day`, saved `night`, and `night` previewed at DIM 50 by choosing 50% in the inspector control. Scaled to 50%. |
| `editor_inspector.png` | The "Preview at panel dimmer" control after that choice. |

The device frames carry what the twin does not draw (airport flags,
polygon water from the water DB, obstacles); those are the preview's known
gaps (configurator/CLAUDE.md), unchanged by this work.

## Commands

Device frames (Pi 5, eglfs, beside the live pyEfis, no restart; the scratch
clone is removed afterwards):

    scp pi8191.sh wpballard@10.110.10.199:/tmp/
    ssh wpballard@10.110.10.199 'flock -o -w 900 /tmp/pyefis-bench.lock \
      sh /tmp/pi8191.sh /home/wpballard/pyEfis/.venv/bin/python /data/makerplane-data \
      5e371a3d4f3d45fed8a4783213acf188a8baa6bb'

Twin renders (node-canvas, the real SVS block out of editor.html) and the sheets:

    node tools/renders/AER-8191/render_svs_night.mjs public/editor.html PATCHES TWIN 800 480 50
    python3 tools/renders/AER-8191/compose.py DEVICE TWIN tools/renders/AER-8191 DejaVuSans.ttf

`PATCHES` holds `coastal.json` ... `final.json` from
`https://pyefis-dev.aerocommons.org/assets/editor/svs/`.

Real editor. The dimmer control shows only where the served schema has
`svs_follow_dimmer`, which the dev site's does not until pyEfis SVSNIGHT1 is
served, so the captures here used the branch's own schema
(`PYTHONPATH=src python -m pyefis.editor.schema` at pyEfis `5e371a3d`).
Against the served dev schema the same script reports
`dimmer control present: 0`.

    PW=.../playwright-core CHROME=.../chrome-headless-shell SCHEMA=schema.json \
      node tools/renders/AER-8191/editor_capture.mjs OUT

Day unchanged: the base editor (`git show origin/dev:configurator/public/editor.html`)
and this one render identical pixels for 264 cases: four scenes x eleven
option sets (both shadings, safe gradient off, three palettes, haze off,
grid/texture off, horizon/range, `svs_scene_palette` day and an unknown value,
`svs_follow_dimmer: false`) x DIM absent/none/100 x two canvas sizes.
