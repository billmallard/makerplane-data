# INS15 evidence: the SVG face upload

Captured from this checkout's `configurator/public` in headless Chromium,
served as the dev configurator (`pyefis-dev.aerocommons.org`, where the upload
is offered), with `/api` answered locally and the editor assets passed through
to the dev configurator.

| Image | What it shows |
|---|---|
| `upload_refused.png` | The unmodified Badseed altimeter refused: rule B6, each element by id, its colour |
| `upload_accepted.png` | The three-pointer altimeter accepted: the art under the live parts, live and failed side by side, the conversion report, the reminder and the release message |
| `editor_failed.png` | After **Use this art**: the gauge on the canvas previewed as failed. The face's own painted needles stay; the live pointer is gone and `XXX` shows |
| `props_face_art.png` | The properties panel's Face art section, with the release message |
| `fidelity.png` | Each public-domain face, 300 px on grey (#707070): left the source as Chromium draws it, right the converted art as the configurator's painter draws it. Top the Badseed altimeter (B6 elements removed), bottom the three-pointer altimeter |

The capture printed, source against converted (pyEfis
`docs/instrument_art_spec.md` section 11 measures the same way):

```
badseed_altimeter_b6_removed: mean level difference 1.70, 1.71 % of pixels off by more than 32
bsayusd_three_pointer_altimeter: mean level difference 1.44, 1.04 % of pixels off by more than 32
```

`altimeter_face.yaml` is the description the art is uploaded into (our own
work). The faces are the public-domain files in
`configurator/test/svg_art/faces/`, whose README names their sources.

## Regenerate

From the repository root, with `npm ci` done in `configurator/`, a
playwright-core and a chrome-headless-shell:

```bash
PLAYWRIGHT_CORE=/path/to/playwright-core/index.mjs \
CHROME=/path/to/chrome-headless-shell \
node docs/images/aer-8506/capture.mjs
```
