# audio_panel: device and twin, side by side (AER-8480)

- `device_600x360.png`: the REAL pyEfis `audio_panel` (instruments/audio, pyEfis #931,
  `ec514dec`) at 600x360 in the schema's preview state, offscreen Qt.
- `twin_600x360.png`: the editor's twin (`auGeom` / `auSvg` from `public/editor.html`) at
  the same size, headless Chrome.
- `side_by_side.png`: device left, twin right.

Commands (from `configurator/`):

```bash
# device: pyEfis checkout at the commit above, DejaVu reachable through fontconfig
QT_QPA_PLATFORM=offscreen PYTHONPATH=$PYEFIS/src:$PYEFIS FONTCONFIG_FILE=fonts.conf \
  python3 tools/audio_panel_oracle.py --render device_600x360.png 600 360
# twin: FONTCONFIG_FILE too, where the sandbox has no system fonts at all
PW=/path/to/playwright-core CHROME=/path/to/chrome-headless-shell FONT_DIR=/path/to/dejavu/ttf \
  node tools/audio_panel_capture.mjs twin_600x360.png 600 360
```

`fonts.conf` is a fontconfig file whose `<dir>` holds the DejaVu 2.37 TTFs.
