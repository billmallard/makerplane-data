<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# TFCNET7 evidence: the Internet traffic card (AER-8791)

Headless Chromium renders of the aircraft page's Internet traffic card, the
page served from this branch's `configurator/public/` in demo mode
(`aircraft.html?demo=1`, no API), editor assets proxied from the dev
configurator.

- `tfcnet_off.png` -- a new profile: off, adsb.fi, 40 nm.
- `tfcnet_lol_nokey.png` -- on, adsb.lol, 60 nm, no key: the status line
  says adsb.lol without a key is too slow to show traffic.
- `tfcnet_lol_radius_err.png` -- a key entered (shown masked) and a 300 nm
  radius: the field is marked and Save is blocked ("radius_nm must be a
  whole number of nm from 1 to 250").

Regenerate (Playwright 1.62.1; see the container notes for the Chromium
libraries and a fontconfig file, without which a `<select>` crashes it):

```bash
LD_LIBRARY_PATH=<chromium libs> FONTCONFIG_FILE=<fonts.conf> \
  node docs/evidence/tfcnet7/capture.mjs "$PWD/configurator/public" docs/evidence/tfcnet7/tfcnet
```
