# AER-7862: the pulled panel on the Pi 5

Bill's pyefis-dev save for the Pi 5 (panel config v42: two `nav_radio`, radio 1
and radio 2, on the Nav Radios tab of `MAP_CTL_TEST`), pulled to the Pi by
`pyefis-data config-pull` under the bench lock on 2026-12-12 (installed v42,
pyEfis restarted and stayed up). The Pi ran pyEfis dev 8b33b295.

These are NOT photos of the glass. The Pi runs eglfs and has no screenshot of
the live display. `cap_nav.py` builds the same active config
(`~/makerplane/pyefis/config`) with the Pi's own pyEfis, offscreen, with a mock
FIX database, and grabs it: what the device's code draws for this panel, not
what the HDMI panel showed.

- `map_ctl_test_nav_tab.png`: the whole screen at 1920 x 1080, the Nav Radios
  tab selected. The attitude indicator is blank because offscreen Qt has no
  GL. The INVALID INSTRUMENT box is the panel's `user.oil_press_dial`, whose
  description file this harness does not load (the live pyEfis does).
- `nav_radio_1.png`, `nav_radio_2.png`: each radio at its device size,
  314 x 307 px.

The values are seeded demo values, not the radio's: NAV1 114.90 RZS (a VOR),
standby 110.30; NAV2 109.30 IAUS (a localizer), standby 113.00.

## Regenerate

On the Pi (it imports Bill's `~/capture_gl_screens.py`):

```bash
mkdir -p ~/bench-scratch/aer7862 && cp cap_nav.py ~/bench-scratch/aer7862/
cd ~/bench-scratch/aer7862 && QT_QPA_PLATFORM=offscreen \
  PYTHONPATH=$HOME/pyEfis:$HOME/pyEfis/src ~/pyEfis/.venv/bin/python -u cap_nav.py
```

The harness shows the window and also calls `initScreen`, so it builds each
widget twice and reports four NavRadios. That doubling is the harness, not the
device.
