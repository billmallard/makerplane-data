# AER-7531: twins on a tab page, at their device size

Before this fix, the editor sized every device-px twin as its span's share of
the screen's grid, even on a tab_section page. A twin on a tab was therefore
drawn at the wrong aspect and letterboxed small in its box.

- `radio_tab_x3.png`: the Beelink bench's Radio tab (config v72, two
  `com_radio`, the second `radio_id: 2`). Left to right: the editor with
  makerplane-data#324's com_radio twin alone, the editor with #324 and this
  fix, and the Beelink glass. The glass is a SIGUSR1 grab from 2026-12-07T18:25:28Z
  (AER-7544, by AVIONICS). The editor draws the schema's preview data (live
  frequencies, lit lamps). The Beelink has no COM source, so its radios show
  the no-data look (red XXX, dashed stale lamps). Layout is what this compares.
- `autopilot_tab_before_after.png`, `map_tab_before_after.png`: the same
  panel's Autopilot and Map tabs on `dev` today and with this fix.
- `live_vs_glass_radio_tab.png`: the definition-of-done pair. Left is the
  deployed pyefis-dev editor (dev `fffe4ee`, with #324 and #325) drawing the
  v72 design's Radio tab. Right is the Beelink glass. `editor_live_radio.png`
  is the editor frame uncropped. It was taken with `EDITOR_ORIGIN` set, so the
  editor page came from the live site, not this checkout.
- `beelink_v72_radio_tab.png`: the full 1920 x 1080 glass grab.
  `beelink_v72_managed.yaml`: the screen file config-pull installed for v72,
  which is what the editor captures load.

Each editor frame is cropped to the tab_section (columns 131 to 200 of 200)
and scaled to the glass crop's size.

## Regenerate

From `configurator/`, in a checkout of the branch to show, with a headless
Chromium:

```bash
export PW=/path/to/playwright-core CHROME=/path/to/chrome-headless-shell
SCREEN=tools/renders/AER-7531-tabs/beelink_v72_managed.yaml TAB=Radio \
  node tools/tab_page_bench_capture.mjs radio.png
# from the deployed editor instead of this checkout:
EDITOR_ORIGIN=https://pyefis-dev.aerocommons.org SCREEN=... TAB=Radio node tools/tab_page_bench_capture.mjs live.png
```

The device sizes come from `tools/tab_child_px_oracle.py`; see
`test/tab_child_device_px.test.mjs`.
