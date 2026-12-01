<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# AER-7024: the HSI twin's ADF bearing pointer

Evidence for the configurator twin of pyEfis#629: pyEfis PR #675 (merged as
`9361436d`) plus its label follow-up, pyEfis PR #689 (Bill, 2026-12-01: OFF
reads `n ADF OFF` in cyan, ident at alpha 205), rendered from #689's head
`0137f92b`, after pyEfis HSIO1 (#696) made the HSI heading-up only.

- `sheet_1x.png`: rows are the four states the editor's "Preview bearing
  pointers as" control offers (ADF receiving, no station, ANT, OFF). Columns
  are device, then twin. Every cell is
  `top_panel`, pointer 1 on VOR1, pointer 2 on the ADF (`bearing2_source:
  adf1`), `navaid_db_path` set, both pointers stepped on (BOTH).
- `labels_zoom4x.png`: the pointer-2 label in each state, device above twin,
  nearest-neighbour 4x.

The device half is the real widget, driven by taps on the BRG tab. Its NDB
lookup is a stub that knows only HGT on 209 kHz. The twin half is the real
`buildHSI()` out of `configurator/public/editor.html` in headless Chromium.
Both are 425 px square.

```
# Device grabs (PyQt6 offscreen, DejaVu fonts on FONTCONFIG_FILE)
QT_QPA_PLATFORM=offscreen PYEFIS=/path/to/pyEfis \
  python3 configurator/tools/hsi_adf_oracle.py --grab /tmp/aer7024-device

# Sheet and zoom (playwright-core, chrome-headless-shell)
PW=/path/to/playwright-core CHROME=/path/to/chrome-headless-shell \
  node configurator/tools/hsi_adf_evidence.mjs /tmp/aer7024-device docs/images/aer-7024
```
