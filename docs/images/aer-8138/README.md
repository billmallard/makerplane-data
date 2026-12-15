# AER-8138 (CYLPROF1, makerplane-data #393): the Cylinders card

Captured 2026-12-15 with `shot.mjs` in this folder: headless Chromium
(Playwright 1.62.1, chrome-headless-shell), viewport 1000x900 at device scale
2. The page is the real `configurator/public/aircraft.html` of the checkout
named, with the API answered locally (one example project, profile v4) and
the aircraft parameter schema taken from
`configurator/test/fixtures/aircraft_params_schema_warmup.json` (fix-gateway's
real export: the Cylinders group lists CHTec, EGTec and CHTMAXe, as the live
schema does). Profile: 1 engine, 4 cylinders, CHT1 0/300/232/260 and EGT1
0/900/760/815 (Min/Max/highWarn/highAlarm), nothing set on CHTMAX1 or EGTMAX1.

| File | Checkout | What it shows |
|---|---|---|
| `1-before.png` | `dev` 7250a03 | "CHT1 -- ... Cylinder 1", "EGT1 -- ... Cylinder 1", an empty CHTMAX1 section, no EGTMAX1 |
| `2-after.png` | this branch | "every cylinder" sections, each followed by its hottest-cylinder section showing the followed values as "(same)" |
| `3-after-override.png` | this branch | as 2, with CHTMAX1.highAlarm set to 255 |

Each run also prints the CHT/EGT/CHTMAX/EGTMAX lines `buildIni()` (the
Download button, the same compiler GET /device/config runs) writes. Before,
there are no CHTMAX1 or EGTMAX1 lines; after, CHTMAX1 and EGTMAX1 carry the
cylinders' four values, with 255 for CHTMAX1.highAlarm in the override run.

```bash
export LD_LIBRARY_PATH=/paperclip/.cache/chromelibs/root/usr/lib/x86_64-linux-gnu
export FONTCONFIG_FILE=<fonts.conf naming a font dir>
export CHROME=<chrome-headless-shell> PLAYWRIGHT_CORE=<playwright package dir>
node shot.mjs <dev checkout>/configurator . 1-before
node shot.mjs <this checkout>/configurator . 2-after
node shot.mjs <this checkout>/configurator . 3-after-override 1
```
