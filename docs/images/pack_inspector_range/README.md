<!-- SPDX-License-Identifier: CC-BY-4.0 -->

# Pack inspector range mode: captures (AER-7873)

`water-na.png` and `highways-conus.png` are full-page captures of
`inspect.html` opening the live `water-na 2026q4r2` (2.9 GB) and
`highways-conus 2026q3r1` (384 MB) packs over HTTP Range, taken 2026-12-11.
The manifest, the packs and the engine came from the live services; only
`inspect.html` and `site/assets/inspect-*.js` were served from the branch.

Headless Chromium (Playwright 1.62.1). From the repo root:

```
export SITE=$PWD/site
node docs/images/pack_inspector_range/capture.cjs water-na docs/images/pack_inspector_range/water-na.png
node docs/images/pack_inspector_range/capture.cjs highways-conus docs/images/pack_inspector_range/highways-conus.png
node docs/images/pack_inspector_range/tamper.cjs size
node docs/images/pack_inspector_range/tamper.cjs etag
```

`capture.cjs` prints one line per canned query (rows, time, bytes fetched).
`tamper.cjs` changes the server's answers in flight and prints the refusal.
The scripts `require` Playwright from an absolute path in the agent
container; point it at your own install.
