# xpdr: device and twin, side by side (AER-8562)

- `device_400x240.png`: the REAL pyEfis `xpdr` (instruments/radio/xpdr.Transponder, pyEfis
  #919/#935, `9903da5c5c6e2f64f4f974639d931508c34b6983`, pyEfis dev on 2026-12-20) at 400x240
  in the schema's preview state (1200, ALT, REPLY and ADS-B lit, PA 4500, N827MP), offscreen Qt.
- `twin_400x240.png`: the editor's twin (`xpGeom` / `xpSvg` from `public/editor.html`) at the
  same size, headless Chrome.
- `side_by_side.png`: device left, twin right. 959 of 96000 pixels (1.00%) differ by more
  than 64 of 255 in any channel, all on glyph and corner antialiasing.
- `device_flags_400x240.png`, `twin_flags_400x240.png`, `side_by_side_flags.png`: the same,
  with PREVIEW `{"code":"7700","special":"3","flags":{"reply":"old","mode":"bad","altitude":"bad"}}`:
  the red code and EMERG from XPDRSPECIAL 3, the dashed REPLY lamp, the amber mode and altitude,
  and the mode keys dashed with none lit. 1002 of 96000 pixels (1.04%) differ by more than 64.
  The editor never shows this look (the schema preview has no flags); it is here to check the
  dashed pens and colours the fixture pins.
- `editor_placed.png`: the REAL editor with a Transponder dragged from the palette beside an
  attitude indicator and selected (the inspector shows its options and theme tokens).
  schema.json is the one built from the pyEfis commit above.

Commands (from `configurator/`):

```bash
# device: pyEfis checkout at the commit above, DejaVu reachable through fontconfig
QT_QPA_PLATFORM=offscreen PYTHONPATH=$PYEFIS/src:$PYEFIS FONTCONFIG_FILE=fonts.conf \
  python3 tools/xpdr_oracle.py --render device_400x240.png 400 240
# twin: FONTCONFIG_FILE too, where the sandbox has no system fonts at all
PW=/path/to/playwright-core CHROME=/path/to/chrome-headless-shell FONT_DIR=/path/to/dejavu/ttf \
  node tools/xpdr_capture.mjs twin_400x240.png 400 240
# the flags pair: the same two commands with
#   PREVIEW='{"code":"7700","special":"3","flags":{"reply":"old","mode":"bad","altitude":"bad"}}'
# the editor: schema.json from the same pyEfis commit
(cd $PYEFIS && PYTHONPATH=src python3 -m pyefis.editor.schema > /tmp/schema.json)
PW=/path/to/playwright-core CHROME=/path/to/chrome-headless-shell SCHEMA=/tmp/schema.json \
  node tools/xpdr_editor_capture.mjs editor_placed.png
```

`fonts.conf` is a fontconfig file whose `<dir>` holds the DejaVu 2.37 TTFs. The side-by-side
images are the two halves pasted 12 px apart (PIL); the pixel counts compare the halves
directly.
