<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# GLIDE4 evidence: the Performance card's glide fields (AER-8850)

Headless Chromium renders of the aircraft page's Performance card, the page
served from this branch's `configurator/public/` in demo mode
(`aircraft.html?demo=1`, no API), editor assets proxied from the dev
configurator.

- `performance_empty.png` -- a new profile: every field blank, none
  pre-filled.
- `performance_set.png` -- best glide 68 kt, glide ratio 8.5, arrival height
  1000 ft, turn bank 30 deg: no error.
- `performance_bank_err.png` -- the turn bank set to 90: the field is marked
  and Save is blocked ("Glide turn bank (90 deg) must be below 90 deg").

Regenerate (Playwright 1.62.1; see the container notes for the Chromium
libraries and a fontconfig file, without which a `<select>` crashes it):

```bash
LD_LIBRARY_PATH=<chromium libs> FONTCONFIG_FILE=<fonts.conf> \
  node docs/evidence/glide4/capture.mjs "$PWD/configurator/public" docs/evidence/glide4/performance
```
