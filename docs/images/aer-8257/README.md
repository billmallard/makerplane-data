# AER-8257 (FUELT1) the Fuel card's Total row

<!-- SPDX-License-Identifier: CC-BY-4.0 -->

Taken 2026-12-16 in headless Chromium (Playwright 1.62.1,
`chrome-headless-shell` build 1234), from `configurator/public/aircraft.html`
in demo mode, with the parameter schema fetched from the dev configurator.
The script loads the Cessna 170B template (two tanks), types a capacity of
42 gal and 1 gal unusable into each tank, and 8 into the Total lowAlarm.

- `fuel_total_row.png` (the Fuel card at 2x): the Total row, FUELQT, under
  the tanks. Its help line gives the range written to aircraft.ini, 0 to 84,
  the sum of the capacities (not of the usable fuel, 82). The blank lowWarn
  shows the sum of the tanks' lowWarn, 10; the lowAlarm holds the entered 8.

Regenerate from the repo root:

```bash
cat > /tmp/fonts.conf <<'X'
<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "fonts.dtd"><fontconfig><dir>/paperclip/.cache/chromelibs/root/usr/share/fonts</dir></fontconfig>
X
LD_LIBRARY_PATH=/paperclip/.cache/chromelibs/root/usr/lib/x86_64-linux-gnu \
FONTCONFIG_FILE=/tmp/fonts.conf \
node docs/images/aer-8257/shot.mjs "$PWD/configurator/public" docs/images/aer-8257/fuel_total_row.png
```

The library path and fonts file are this container's; elsewhere a stock
Playwright Chromium needs neither. The import path in `shot.mjs` names the
container's Playwright; point it at yours.
