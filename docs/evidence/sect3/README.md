# SECT3 evidence: the VFR chart crop table

<!-- SPDX-License-Identifier: CC-BY-4.0 -->

The inputs, tooling and outputs behind `packtools/data/vfr_crops.yaml`.
`docs/vfr_crops.md` explains them. Everything was produced on 2026-12-12.

| File | What |
|---|---|
| `crop_tool.py` | Builds the crops from an unzipped edition, writes the YAML, renders the review sheets and runs the audit. Build host only: rasterio, numpy, scipy, matplotlib, Pillow. |
| `iac2_table_1_3.json` | IAC 2 (21 Oct 2026) Table 1.3, the FAA's published corners for every Sectional, parsed from the PDF's text layer. Each row's text as extracted is kept beside the numbers. |
| `exclusions.json` | The 28 GeoTIFFs the table does not crop, each with its reason. The YAML copies them. |
| `crops_2026-12-24.json` | `crop_tool.py build` output: each sheet's start quad, final quad, and how each side was placed. |
| `audit_2026-12-24.json` | `crop_tool.py audit` output, per side (below). |
| `review/` | One review sheet per crop, 52 `sec_*.jpg` and 34 `tac_*.jpg`. |

Raster metadata for both editions (size, geotransform and Lambert
parameters only) is in `tests/fixtures/vfr_rasters/`. The tests run on it.

## Commands

```bash
B=https://aeronav.faa.gov/visual
# both editions, every Sectional and TAC zip (the names are in docs/evidence/sect1/charts_1029.json)
for ed in 10-29-2026 12-24-2026; do
  for z in <Sectional zip stems>; do curl -sO $B/$ed/sectional-files/$z.zip; done
  for z in <TAC zip stems>;       do curl -sO $B/$ed/tac-files/$z.zip; done
done
# unzip each into <edition>/<zip stem>/, e.g. ed1224/Denver/Denver SEC.tif

T=docs/evidence/sect3/crop_tool.py
python $T build  ed1224 --out docs/evidence/sect3/crops_2026-12-24.json
python $T yaml   ed1224 docs/evidence/sect3/crops_2026-12-24.json --out packtools/data/vfr_crops.yaml \
    --masks docs/evidence/sect3b/masks_2026-12-24.json      # SECT3b, docs/evidence/sect3b/
python $T review ed1224 docs/evidence/sect3/crops_2026-12-24.json --out docs/evidence/sect3/review
python $T audit  ed1224 docs/evidence/sect3/crops_2026-12-24.json --out docs/evidence/sect3/audit_2026-12-24.json

packtool vfr-crops ed1029        # the per-edition check, on each edition
packtool vfr-crops ed1224
```

Both editions pass `packtool vfr-crops`. The build is deterministic: the
line fits use a fixed seed.

## Reading the audit

For each side the audit takes 81 samples and counts two failures. A good
crop has 0 of each.

- **`on_rule`:** the crop's outermost pixel is dark ink with collar paper
  within 4 px outside it, so the crop includes the printed neatline.
- **`paper_in`:** the crop's outer 3 px are exact-white paper continuing
  outside, so the crop includes collar.

**The audit can fail.** On the build before the Chicago fix (a scale bar's
ruled box against the north neatline), it reported Chicago north at
`on_rule 76/81`. After the fix it reports 0.

On the final crops `on_rule` is 0 on every side except two single samples,
each 1 of 81. On Colorado Springs TAC north it is a printed coordinate
label, and on New Orleans TAC west a single line. Both are ink just inside
the crop, and the neatline is outside it. `paper_in` is nonzero in three
cases:

- **Los Angeles west, 19 of 81.** This is the white legend column printed
  inside the neatline. It is one of the insets in `docs/vfr_crops.md`.
- **Anchorage east, 12 of 81, and south, 5 of 81.** This is map, not
  collar. The St Elias icefields are white with contour lines, and they run
  across the line.
- **21 other sides, 1 to 3 of 81 each.** One white map feature at the line,
  such as a label halo, accounts for counts this small. Their review sheets
  show no collar inside the crop. They were not checked sample by sample.

## How to review a sheet

In each sheet, the left image is the whole raster with the dropped part
dimmed and the crop in red. The eight panels are the four corners and the
four side midpoints, 80 source pixels square at 3x nearest-neighbour.
Magenta marks pixels off the edge of the image. Before that was added they
rendered as white, and a crop that ran off Kodiak's image read as map. A
good crop shows map right up to the red line on its inner side. It shows no
collar paper, neatline, scale bar or legend inside the line. Map content
may continue past the line where a sheet overlaps its neighbour.
