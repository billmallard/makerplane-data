<!-- SPDX-License-Identifier: CC-BY-4.0 -->

# AER-7681 (makerplane-data#19, Phase B): the knob edit options in the real editor page

Drawn by headless Chromium from this branch's `configurator/public/editor.html`,
driven with real clicks by `configurator/tools/knob_edit_capture.mjs`. The
design is one 1024x600 screen, `PANEL`, bound to ENC3 / BTN3, with an arc gauge
(RPM, ring stop 1) and an airspeed tape (ring stop 2). Schema: the dev site's
`schema.json`. FIX catalogue: the prod site's `fix_keys.json`.

- `knob_b1_arc_gauge.png`: the arc gauge's Knob section. Its catalogue entry
  declares the simple edit options, so **Knob edit** shows four fields: the key
  the knob writes, the step, write while turning, and confirm after last digit.
- `knob_b2_airspeed_tape.png`: the airspeed tape's Knob section. It is on the
  ring, but its entry declares none of the simple options (only `touch_edit`),
  so there is no Knob edit form.
- `knob_b3_arc_gauge_reloaded.png`: after ticking **Write while turning** and
  setting the step to 0.5 on the gauge, the design was saved (the PUT body was
  kept), the page reloaded from it, and the gauge selected again: both values
  came back.
- `knob_b_saved.yaml`: the YAML that save sent. The gauge's `options` carries
  `encoder_set_real_time: true` and `encoder_multiplier: 0.5`.

To regenerate:

```bash
cd configurator
PW=/path/to/node_modules/playwright-core CHROME=/path/to/chrome-headless-shell \
  node tools/knob_edit_capture.mjs ../docs/images/aer-7681
```

The script prints each step's Knob edit option names, how many times each
moved field is drawn in the panel (1 each: under Knob edit, not also under
Options), the reloaded gauge's options, and any page errors. The run for these
images printed none.
