# INS10 evidence: a described instrument in the configurator

Captured from this branch's `configurator/public/` in headless Chromium, with
the worked example of pyEfis's corpus
(`conformance/instrument_description/valid/oil_pressure_dial.yaml`, pyEfis#667
head `b4a4639a`, the INS9 branch that carries the evaluation cases). `/assets` came from the dev configurator; `/api` was mocked
as a signed-in user with no saved design.

| File | What it shows |
|---|---|
| `oil_states_2x.png` | The twin in each preview state, left to right live, bad, old, failed; 2x nearest-neighbour |
| `oil_<state>.png` | The same, one per state, 1:1 |
| `palette_entry.png` | The uploaded file's palette entry, drawn by the same evaluator |
| `props.png`, `props_preview.png` | The properties panel built from the file's `options`, and the "Preview as" selector |
| `refused.png` | `invalid/b6_literal_red_text.yaml` uploaded: refused under B6 with the path |
| `capture_output.json` | The page errors (none), the Save refusal, the B6 text and the painted node list |

The preview uses a sample key (62 on 0 to 100, limits 10, 25, 80, 95). It shows
that the configurator's evaluator applies the family's quality table. The
picture alone does not show that the device draws the same thing; that is
`tools/instrument_conformance.mjs`, which holds the same evaluator to INS9's 25
recorded display lists (all pass at `b4a4639a`).

Regenerate:

```bash
# Chromium needs shared libs and fonts in a bare container (see the setup notes
# for headless Chromium); PLAYWRIGHT points at a Playwright install.
PLAYWRIGHT=/path/to/playwright/index.mjs \
  node docs/images/ins10/capture.mjs configurator/public \
    <pyEfis>/conformance/instrument_description docs/images/ins10 \
    > docs/images/ins10/capture_output.json
python3 docs/images/ins10/strip.py docs/images/ins10
```
