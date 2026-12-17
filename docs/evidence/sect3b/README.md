# SECT3b evidence: masks over insets inside the neatline

<!-- SPDX-License-Identifier: CC-BY-4.0 -->

The inputs, tooling and outputs behind the `masks` lists in
`packtools/data/vfr_crops.yaml`. `docs/vfr_crops.md` ("Masks") explains
them. Everything was produced on 2026-12-15 against the 2026-12-24 edition,
whose rasters are identical to 2026-10-29's.

| File | What |
|---|---|
| `mask_tool.py` | `detect` (frames and white panels near a rough box), `finish` (measured edges to mask rectangles), `review` (the review sheets). Build host only: rasterio, numpy, scipy, matplotlib, Pillow. |
| `masks_raw.json` | Per sheet, each inset's measured outer edge (pixel-edge `x0, y0, x1, y1` on the reviewed raster) and how it was found: the frame detector, the panel detector, or by eye on a zoomed render. |
| `masks_2026-12-24.json` | `finish` output: each mask's rectangle, its measured edge, and which sides were run past the crop line. `crop_tool.py yaml --masks` copies the rectangles into the table. |
| `review/` | One review sheet per masked sheet: 12 `sec_*.jpg` and 23 `tac_*.jpg`. |

## Commands

```bash
# an unzipped edition, laid out as in docs/evidence/sect3/README.md
M=docs/evidence/sect3b/mask_tool.py
python $M detect ed1224 "tac:Denver" 1496 2684 1781 3515     # a rough box, source px
python $M finish docs/evidence/sect3b/masks_raw.json --out docs/evidence/sect3b/masks_2026-12-24.json
python $M review ed1224 docs/evidence/sect3b/masks_2026-12-24.json --out docs/evidence/sect3b/review

python docs/evidence/sect3/crop_tool.py yaml ed1224 docs/evidence/sect3/crops_2026-12-24.json \
    --masks docs/evidence/sect3b/masks_2026-12-24.json --out packtools/data/vfr_crops.yaml
packtool vfr-crops ed1224                                     # the per-edition check
```

Regenerating the table this way reproduces the SECT3 table byte for byte,
plus the masks and their header comment.

## How to review a sheet

The left image is the whole sheet with the crop in red and each mask shaded
magenta and numbered. On the right, each mask has two rows of panels: its
four corners and four side midpoints, 70 source pixels square at 3x
nearest-neighbour. Magenta outside the image marks pixels off its edge. A
good mask holds the whole printed frame, and any white margin around it,
inside its magenta line. Outside the line there is only chart. Where a
mask reaches the crop, its side lies past the red line, never short of it.

## How the sheets were surveyed

Every cropped sheet was rendered whole at about 1900 px with a 1000 px grid
and read by eye. Each inset gave a rough box that went to `detect`. Where
the detector's best match fitted the inset, its rectangle is the measured
edge. Otherwise the edge was read by eye on a zoomed render with a 50 or
100 px grid, or from a pixel row printout across the frame.

As a cross-check, every white panel of at least 120 px a side inside a crop
that no mask covers was listed. So was every tall narrow panel the shape of
a tint box. Those left were read by eye: dry lakes, glaciers, airspace
outlines and white map areas. None is an inset.
