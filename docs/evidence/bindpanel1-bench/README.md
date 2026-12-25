<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# BINDPANEL1 bench evidence: the panel's MAP page bindings, pulled onto the Pi 5 (AER-8922)

The definition of done of makerplane-data#331, run on the Pi 5 bench
(`10.110.10.199`, device `dev-pfd` in the pyefis-dev Bench project) on
2026-12-25. Software on the bench: pyEfis `dev@efd3cbd` (the
`DATABINDING_MANAGED` slot, pyEfis#1013), makerplane-data `dev@d143b4d` (#473),
fix-gateway `dev@ec4acff`, deployed with `bench-deploy.sh --bench pi5`.

## What was done

1. **Save a panel with the map.** The device's active panel, v46 (one screen
   with a moving map following the `MAP*` keys), was opened and saved through
   the real editor functions (`resave.mjs`, below) with the live dev
   `schema.json`. The save differs from v46 only by the new `databindings:`
   block, 14 records (TSBTN{id}53..63, 66..68); no line of v46 changed. Saved as
   v47 with `configurator/tools/bench_save.mjs`, with the panel's
   `user.oil_press_dial` description as stored with v46.
2. **Pull it** (`pull_press.sh`, under the bench lock). config-pull printed
   `panel bindings: 14`, wrote `databindings/managed.yaml` (`layer: panel`) and
   set `DATABINDING_MANAGED: databindings/managed.yaml`. The Pi's top-level
   `default.yaml` predates the slot (no `- include: DATABINDING_MANAGED`), so
   this also ran pyEfis's `add_panel_bindings_layer` fallback.
3. **The panel layer is the one acting.** Before the pull pyEfis logged no
   `Stock data binding ... overridden` line. After it, one per slot: TSBTN153
   to TSBTN163 plus 4 suppressed repeats (163, 166, 167, 168). The builder's own
   `databindings/default.yaml` on the Pi is empty (`items:`), so the only later
   layer on those keys is the panel's.
4. **An APT press toggles the airports layer.** The Tessera map page's APT key
   pulses `TSBTN153` (fix-gateway `tessera/map.yaml`:
   `{id: 7, text: APT, press: {pulse: TSBTN153, from: MAPAIRPORTS}}`). The
   pulse was written over the FIX bus (netfix, True then False), as the
   Tessera plugin writes it; the physical key was not pressed. `MAPAIRPORTS`
   read `True` before, `False` after the first pulse, `True` after a second.
5. **A panel without the map clears it** (`pull_nomap.sh`). The same panel
   with the moving map removed, saved through the editor (`DROP_TYPE=moving_map`),
   has no `databindings:` block; saved as v48 and pulled. config-pull printed
   `panel bindings: removed (the panel implies none)`; `managed.yaml` was gone,
   `preferences.yaml.custom` had no `DATABINDING_MANAGED`, pyEfis logged no
   override line, and the pre-install snapshot held v47's `managed.yaml` for a
   rollback.
6. **Bench left as found, plus its bindings:** v47 re-activated and pulled, so
   `dev-pfd` runs the v46 panel with its 14 panel bindings.

## Images

`grim -o HDMI-A-2` as `wpballard` under labwc (bench_deploy.md, "The Pi's
display stack"): the panel's own output, 1920x1200.

- `apt-before.png`, `apt-after.png`, `apt-restored.png` -- the full frame
  before the APT pulse, after it, and after the second pulse.
- `apt-map-crops.png` -- the map pane (x 1240..1920, y 0..550) of the same
  three frames, left to right, 1:1.
- `apt-zoom.png` -- the region that changed (x 1340..1620, y 190..550), before,
  after, and the changed pixels (difference > 24 in grey), upscaled 2x
  nearest-neighbour. The KSBA airport symbol and its label are gone after the
  press. The other changed pixels are the map's perf-overlay counters.

The data on the map is the installed packs; nothing here verifies it.

## Regenerate

```bash
# 1. the device's stored panel and its description (bench login, dev only)
#    GET /api/devices/1/config?version=46, GET /api/devices/1/instruments?version=46
curl -s -o schema.json https://pyefis-dev.aerocommons.org/assets/editor/schema.json
node docs/evidence/bindpanel1-bench/resave.mjs v46.yaml schema.json map-panel.yaml
DROP_TYPE=moving_map node docs/evidence/bindpanel1-bench/resave.mjs v46.yaml schema.json nomap-panel.yaml

# 2. save and pull (PYEFIS_DEV_AUTH from the vault)
cd configurator && node tools/bench_save.mjs save dev-pfd ../map-panel.yaml --instrument ../user.oil_press_dial.yaml
ssh -i "$TMPDIR/pi5_key" wpballard@10.110.10.199 'flock -o -w 900 /tmp/pyefis-bench.lock sh -s' \
  < docs/evidence/bindpanel1-bench/pull_press.sh
node tools/bench_save.mjs save dev-pfd ../nomap-panel.yaml --instrument ../user.oil_press_dial.yaml
ssh -i "$TMPDIR/pi5_key" wpballard@10.110.10.199 'flock -o -w 900 /tmp/pyefis-bench.lock sh -s' \
  < docs/evidence/bindpanel1-bench/pull_nomap.sh
```

The crops and the zoom were cut from the three frames with Pillow at the
boxes named above.
