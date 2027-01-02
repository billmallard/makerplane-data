<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# AGCFG1d (AER-8962): drafts, the diff and Activate

Captured from the real `configurator/public/editor.html` and `aircraft.html`
in headless Chromium. The real Worker (`src/index.ts`, bundled by
`test/support/worker.mjs`, D1 on node:sqlite, R2 a map) answers `/api/*` for
one signed-in owner, so every version number on the page is the Worker's;
`/assets/editor/*` is proxied to the dev site, and its `schema.json` is what
the Worker checks the seeded saves against. Every step after the seed is a
click on the page.

- `editor_draft_open.png`: the editor opened on a device with v1 and v2 saved
  and activated and v3 saved as a draft. The note reads `draft v3, device runs v2`.
- `editor_versions_diff.png`: **Versions**, then **Diff** on v3: the HSI moved
  and widened, an altimeter tape added.
- `editor_versions_activated.png`: the same dialog after **Activate** on v3. The
  Worker then serves v3 to the device (the script prints the device's active
  version).
- `aircraft_draft_header.png`: the aircraft page after the Cessna 170B template
  was saved and a Vne change (139 to 142 kt) saved as a draft.
- `aircraft_versions_diff.png`: **Versions**, then **Diff** on that draft.

Regenerate (from `configurator/`; the library and font paths are this
container's, see the script header):

```bash
LD_LIBRARY_PATH=/paperclip/.cache/chromelibs/root/usr/lib/x86_64-linux-gnu \
FONTCONFIG_FILE=/path/to/fonts.conf \
PW=/app/node_modules/.pnpm/playwright-core@1.62.1/node_modules/playwright-core \
CHROME=/paperclip/.cache/ms-playwright/chromium_headless_shell-1234/chrome-headless-shell-linux64/chrome-headless-shell \
node tools/config_versions_capture.mjs ../docs/images/aer-8962
```
