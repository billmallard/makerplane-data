# SECT1 evidence: VFR Sectional and TAC measurements

<!-- SPDX-License-Identifier: CC-BY-4.0 -->

These are the inputs and outputs behind `docs/vfr_sectional_spike.md`. The
scripts are throwaway measurement tools. They are not part of `packtools`,
and nothing imports them.

| File | What |
|---|---|
| `measure_vfr_tiles.py` | One FAA GeoTIFF: crop it, warp it onto the 640 px 2^-k degree tile grid, encode it as PNG-8 and WebP, and sum the bytes per level. `--dump-dir` writes the tiles. |
| `denver_sec_measure.json`, `denver_tac_measure.json` | Its output for the Denver Sectional and the Denver TAC, edition 2026-10-29 (brief §1.2). |
| `charts_1029.json` | Each chart zip's size, with each sheet's FGDC footprint and GeoTIFF size, read with HTTP Range from the 2026-10-29 edition (§1.1, §1.3). St Louis's `.htm` has no bounding-coordinate block, so its footprint was taken from the raster itself. |
| `project_regions.py` | Turns the three files above into the per-region table (§1.3). Run it from the repo root. |
| `edition_diff.py`, `edition_diff.json` | Tile-by-tile comparison of Denver 2026-10-29 against 2026-12-24 (§1.4). |
| `pi_draw_probe.py`, `pi5_draw_probe.json` | Draw-cost probe and its Pi 5 output (§4). |

Commands, run 2026-12-09:

```bash
B=https://aeronav.faa.gov/visual
curl -sO $B/10-29-2026/sectional-files/Denver.zip     # 80,596,404 bytes
curl -sO $B/10-29-2026/tac-files/Denver_TAC.zip       # 51,816,614 bytes
python measure_vfr_tiles.py "Denver SEC.tif" --native 2 --levels 2 1 0 \
    --box 35.75 -111 40 -104 --out denver_sec_measure.json
python measure_vfr_tiles.py "Denver TAC.tif" --native 3 --levels 3 2 \
    --pixbox 1541 315 8956 7200 --out denver_tac_measure.json
python docs/evidence/sect1/project_regions.py          # from the repo root

# edition delta: dump both editions' native tiles, then compare them
curl -so ed1224/Denver.zip $B/12-24-2026/sectional-files/Denver.zip
for ed in 1029 1224; do
  python measure_vfr_tiles.py "<edition dir>/Denver SEC.tif" --native 2 --levels 2 \
      --box 35.75 -111 40 -104 --dump-dir d$ed --dump-box 35.75 -111 40 -104 \
      --out d$ed.json
done
python edition_diff.py d1029 d1224 > edition_diff.json
# the palette / content split in brief §1.4 compares the two GeoTIFFs
# directly: rasterio colormap(1) of each, the .tfw files, then
# max |RGB_a - RGB_b| per pixel, thresholded at 0, 8 and 32, per 640 px block

# Pi 5 probe: 64 tiles over 37..39 N, 106..108 W, offscreen, under the bench lock
python measure_vfr_tiles.py "Denver SEC.tif" --native 2 --levels 2 \
    --box 37 -108 39 -106 --dump-dir dump --dump-box 37 -108 39 -106 --out dump.json
scp -r dump pi_draw_probe.py wpballard@10.110.10.199:/tmp/sect1/
ssh wpballard@10.110.10.199 'cd /tmp/sect1 && flock -o -w 900 /tmp/pyefis-bench.lock \
    nice -n 10 ~/pyEfis/.venv/bin/python pi_draw_probe.py dump --ranges 5 10 20; \
    rm -rf /tmp/sect1'
```

Tools: rasterio 1.5.1 (GDAL 3.12.4), numpy 2.5.2 and Pillow 12.3.0 on the
build container. numpy 2.2.4, Pillow 11.1.0 and PyQt6 on the Pi.
