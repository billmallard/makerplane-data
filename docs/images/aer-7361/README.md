<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# AER-7361 (AUD3): the aircraft page's Intercom card

Headless Chromium captures of the new card in `configurator/public/aircraft.html`
(demo mode, this branch's `public/`, the schema from the dev configurator), at 1:1.

- `intercom_4_stations.png`: 4 stations picked; the mixer defaults to "None yet".
- `intercom_1_station.png`: 1 station, mixer ICOM1: a pilot and no copilot.
- `intercom_none.png`: "No intercom section"; the mixer is disabled and the
  profile carries no `meta.intercom`.

## Regenerate

Playwright 1.62.1 and its headless shell, with the container's Chromium libraries
and a fontconfig that registers a font (without one, a page with a `<select>`
crashes the browser):

```bash
cat > fonts.conf <<'X'
<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "fonts.dtd"><fontconfig><dir>/paperclip/.cache/chromelibs/root/usr/share/fonts</dir><cachedir>/tmp/fccache</cachedir></fontconfig>
X
LD_LIBRARY_PATH=/paperclip/.cache/chromelibs/root/usr/lib/x86_64-linux-gnu \
FONTCONFIG_FILE=$PWD/fonts.conf \
  node docs/images/aer-7361/capture.mjs "$PWD/configurator/public" /tmp/ic
# writes /tmp/ic_4.png, /tmp/ic_1.png, /tmp/ic_none.png
```
