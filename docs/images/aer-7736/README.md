<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# AER-7736 (PERF1): the Performance section on the aircraft page

Captured from `configurator/public/aircraft.html?demo=1` in headless Chromium
(Playwright 1.62.1), with the fix-gateway schema fixture
`configurator/test/fixtures/aircraft_params_schema_warmup.json` and `IAS.Vs`
50 kt, `IAS.Vno` 122 kt typed into the Airspeeds card.

- `performance_valid_kt.png`: all five fields set, entry unit kt; no error.
- `performance_errors.png`: best glide 45 kt (below Vs) and glide ratio 0,
  both marked red.
- `performance_errors_box.png`: the page's error box for that state; Save is
  disabled.

`capture.mjs` also checks two things it does not capture: switching the entry
unit to mph redisplays 70 kt as 80.55 mph with the stored value unchanged,
and blanking every field removes `meta.performance`. It prints the state
after each step.

Regenerate, from the repo root (container paths; see the script header):

```bash
LD_LIBRARY_PATH=/paperclip/.cache/chromelibs/root/usr/lib/x86_64-linux-gnu \
FONTCONFIG_FILE=<a fonts.conf listing a font dir> \
PLAYWRIGHT=/app/node_modules/.pnpm/playwright@1.62.1/node_modules/playwright/index.mjs \
node docs/images/aer-7736/capture.mjs
```
