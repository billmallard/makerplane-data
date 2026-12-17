# SECT4 evidence: one full region build

<!-- SPDX-License-Identifier: CC-BY-4.0 -->

`charts-us-central-261224.pack`: the `us-central` region, FAA VFR edition
2026-12-24, built 2026-12-12 on an 8-core build container. The pack
(843,907,759 B, sha256 `95f28292...`) is not committed. Packs never are.
`docs/charts.md` has the numbers.

| File | What |
|---|---|
| `build_report_us-central_261224.json` | `--report` output: per chart tiles, floor, seconds; seam and RGBA counts; the pack's sha256 |
| `build_log_us-central_261224.txt` | the run's stdout. It ends `exit 1` because the R2 upload was refused: this container's R2 credentials have no access to the bucket. Everything before the upload passed |
| `charts-test-catalog.json`, `.minisig`, `minisign.pub` | the signed test catalog, with the throwaway public key that verifies it |
| `overview_k0.jpg` | every `sec/k0` tile, 96 px/deg, magenta where the pack has no pixel |
| `tiles.jpg` | three native tiles at 1:1 |
| `seam_zoom.png` | the RGBA tile's south-west 200 px, 3x nearest-neighbour, on magenta. No magenta shows, so no pixel is missing at the seam |
| `pack_stats.json` | members per level, PNG-8 against RGBA |
| `render_evidence.py` | makes the pictures and `pack_stats.json` from the pack |

```bash
pip install -e .[charts]
packtool make-charts --edition next --date 2026-12-12 --region us-central -j 8 \
    --work work/charts --out work --report build_report_us-central_261224.json --sign-test
python docs/evidence/sect4/render_evidence.py work/packs/charts-us-central-261224.pack \
    --out docs/evidence/sect4
python -c "from packtools import signing; d=open('charts-test-catalog.json','rb').read(); \
  signing.verify(d, open('charts-test-catalog.json.minisig').read(), open('minisign.pub').read())"
```

`--upload-test` was also passed on the recorded run; see the log line above.
