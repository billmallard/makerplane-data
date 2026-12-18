<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# INS16 evidence: the configurator twin paints instrument art

`art_face_chromium.png`: pyEfis's art corpus face
(`conformance/instrument_description/valid/art_face.yaml`, written for that corpus,
on pyEfis branch `aer-8408/ins13-art-format`), evaluated by
`configurator/public/instrument_draw.js` and painted by its `paintSvg` in headless
Chromium. Left to right: live at a 300x300 span, failed at 300x300, live at a 400x200
span, failed at 400x200. Value 62, limits 10/25/80/90.

What it shows: the radial bezel gradient (with a `matrix`), the linear glass sheen,
stroked and filled curves (one even-odd), bold art text beside normal art text, and on
fail the art unchanged while the pointer goes and `XXX` and `OFF` show.

Regenerate (Playwright's Chromium; this container also needs its shared libraries and
a fontconfig file that registers DejaVu, or the text does not draw):

```bash
cd configurator
PLAYWRIGHT=<playwright package>/index.mjs \
  node tools/ins16_render.mjs <pyEfis checkout> ../docs/images/ins16/art_face_chromium.png
```
