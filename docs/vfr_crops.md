# VFR chart crop table (SECT3)

<!-- SPDX-License-Identifier: CC-BY-4.0 -->

`packtools/data/vfr_crops.yaml` says where each FAA Sectional and TAC
GeoTIFF is cut, so that the chart tiles built from it (SECT4) carry the map
and nothing else. `packtools/vfr_crops.py` loads it and checks every new
edition against it. This page says how the table was built, what the check
catches, how the insets inside the neatline are masked (SECT3b), and what
the table does not yet handle.

Everything here was measured on 2026-12-12 against both editions on the
FAA server, **2026-10-29** and **2026-12-24**. The tooling and its outputs
are in `docs/evidence/sect3/`.

## What is in the table

| | Count | Crop |
|---|---:|---|
| Sectional sheets | 52 | four lat/lon corners |
| TAC sheets | 34 | four pixel corners |
| Excluded GeoTIFFs | 28 | none, each with its reason |

That accounts for all 114 GeoTIFFs in each edition. The exclusions are the
21 flyway (`FLY`) sheets, the Honolulu, Mariana and Samoa insets, the two
Western Aleutian sheets, and two graphics with no georeferencing at all
(`Anchorage Graphic.tif`, `New York TAC VFR Planning Charts.tif`).

Every sheet also records the raster it was reviewed on: size, geotransform
and Lambert parameters. **All 112 georeferenced sheets have the same size and
geotransform in both editions,** so one review covers both.

## Correction to the SECT1 brief: a Sectional crop is not a lat/lon box

The brief (§2.3) planned a lat/lon box per Sectional, for example Denver as
35.75 to 40 N and 104 to 111 W. That box is a graticule cross inside the
sheet, not the neatline. The FAA chart specification publishes the real
limits: **IAC 2, 21 October 2026, Table 1.3, "Corner Coordinates - Sectional
Charts"** (`docs/evidence/sect3/iac2_table_1_3.json`, parsed from the PDF).
Denver runs from 35 35'N to 40 03'N, and its east side slants from
103 57'W at the bottom to 103 44'W at the top. The limits are not a box:
the four corners differ, and the sides are straight lines in the chart's own
Lambert projection. On the printed sheet that is how the neatline is drawn.
The table therefore stores four corners per Sectional and joins them with
straight lines in pixel space.

The brief's size measurements (§1.2) used the smaller graticule box. They
undercount the Denver Sectional's area by about 7% and are otherwise
unaffected.

## How each crop was placed

`docs/evidence/sect3/crop_tool.py build` does this for every sheet:

1. **Start line.** A Sectional starts from its IAC 2 corners, projected into
   the raster. A TAC starts from the outer edge of the map's colour, found
   on the raster. TAC limits are not published.
2. **Snap to the printed neatline, inward only.** Along each side, wherever
   collar paper lies just outside, the tool finds the inner edge of the
   black neatline. It fits a line through those samples and moves the side
   to 2 px inside it. A side is never moved outward. Where the side has no
   collar outside it, it is set 3 px inside the start line. Those are the
   sides where the sheet's map content runs on past the neatline into the
   next chart's coverage.
3. **Step past collar paper.** Sometimes plain collar white still reaches
   inside the side, as it does where a scale bar or a title block sits
   against the neatline. The side then moves in past the white and past the
   ruled line that usually closes it off, and ends 2 px beyond that.
4. **By eye, five sides.** Five sides are set by hand. The reason for each
   is recorded in the table's `edges` field and in `OVERRIDES` in the tool:
   - **Seward south side:** a mileage scale is printed over the Gulf of
     Alaska, inside the neatline.
   - **Phoenix north side:** a mileage scale is printed inside the top
     neatline.
   - **Las Vegas south side:** IAC 2 gives the SE corner as 35 25'N against
     35 35'N at SW. The raster shows the neatline level at 35 35'N, so the
     table's figure is a typo.
   - **Seattle TAC south side:** the bottom neatline is slightly curved, so
     a straight chord is set 2 px inside it at both ends.
   - **Kodiak north side:** the FAA cut the image short of the published NE
     corner, and the image's top 4 rows there are blank paper. The side is
     set 2 px below them.
5. **Inside the image.** As a guard, no side may sit closer than 2 px to
   the image edge. Once Kodiak's north side is set by eye, no side in this
   edition needs the guard.

How far the published corners sit from the printed neatline varies by sheet.
On the 60 Sectional sides with collar outside them, the neatline's inner edge
is at most 2 px (85 m) inside the IAC 2 line at 83% of side ends (median
1.1 px). The outliers are Hawaiian Islands south (26 px at one end), Bethel
south (14 px), Cold Bay south (10 px), and San Francisco, Los Angeles and
Atlanta north (5 to 6 px). Chicago and Phoenix north also have a scale bar
against the neatline (steps 3 and 4). This is why step 2 exists: the
published corners alone are not good enough.

## The review sheets

`docs/evidence/sect3/review/` holds one sheet per crop: 52 `sec_*.jpg` and
34 `tac_*.jpg`. Each sheet shows the whole raster with the dropped part
dimmed and the crop in red. Beside it are the four corners and four side
midpoints, at 3x nearest-neighbour, each 80 source pixels square.

All 86 crops were read by eye on 2026-12-12. Eighty-four were read on
working renders of crops that the committed ones match to within 0.06 px.
Kodiak and Chicago changed after that, and their committed sheets were read
again. In each sheet the crop sits on or just inside the neatline, with no
collar, scale bar or legend inside it. The insets are the exception: they
are printed inside the neatline, and are masked (below).

**The eye missed two defects, and tooling caught both.** On Kodiak the crop
ran 4.6 px past the top of the image, and the review sheet's out-of-image
fill read as white map. The per-edition check failed it the first time it
ran on the real table. On Chicago the north side included 1 to 2 px of a
scale bar's ruled box. `crop_tool.py audit` flagged it at 76 of 81 samples.
Both fixes are in steps 3 and 4 above.

The audit counts, per side, the samples where the crop's outermost pixel is
neatline ink with collar outside it, or where collar paper reaches inside the
crop. A good crop scores 0 on both. The results are in
`docs/evidence/sect3/audit_2026-12-24.json`, and that directory's README
explains each nonzero count.

## The per-edition check

`check_edition(table, rasters)` is pure. It takes each GeoTIFF's size,
geotransform and Lambert parameters, never its pixels. It projects with its
own Lambert Conformal Conic code (Snyder's ellipsoidal formulas on GRS80),
so the tests need neither GDAL nor the network. That code agrees with GDAL
to 4e-10 px on 300 random points across six sheets, and the tests pin it to
GDAL values. The check fails an edition when:

- a crop's corner lies outside its raster (the crop's sides are straight in
  pixel space, so the corners are enough);
- a sheet's size or georeferencing differs from the raster it was reviewed
  on. A re-cut sheet means the review is stale, and a TAC's pixel corners
  may point at the wrong pixels, even when they still fall inside the
  raster;
- a sheet in the table is missing from the edition, or has lost its
  georeferencing;
- the edition carries a GeoTIFF the table neither crops nor excludes;
- a mask falls outside its crop or its raster, or its crop line crosses one
  of its sides (see the masks section).

From a build host with the edition unzipped:

```bash
packtool vfr-crops <edition-dir>     # needs rasterio; exit 1 on any problem
```

SECT4's builder calls `check_edition` before it cuts any tile.

**To re-review after a failure:** re-run `crop_tool.py build`, `review` and
`audit` on the new edition (commands in `docs/evidence/sect3/README.md`).
Then read every changed sheet's review image, regenerate the YAML, and open
a PR with both. Masks are pixels on the reviewed raster, so a re-cut sheet's
masks need re-measuring too (`docs/evidence/sect3b/README.md`).

## Masks: insets printed inside the neatline (SECT3b)

Some sheets carry a larger-scale inset, a legend panel or an elevation-tint
box inside the neatline. A crop cannot remove them. Tiled as they stand,
each would show a patch at the wrong scale and in the wrong place under
ownship. Each sheet's `masks` list in the table names a pixel rectangle over
each one.

**SECT4 treats masked pixels as transparent.** `make_charts` leaves them out
of every tile, as it does the pixels outside the crop. A masked TAC pixel
therefore falls through to the Sectional beneath it, which shows the same
ground at its own scale. A masked Sectional pixel has no chart beneath it in
the pack. Masks were measured on 2026-12-15 against the 2026-12-24 edition.
The rasters are unchanged in 2026-10-29, so the masks hold for both.

| | Sheets | Masks |
|---|---:|---:|
| Sectional | 12 | 19 |
| TAC | 23 | 30 |

- **Sectional insets:** Dutch Harbor (Pribilof Islands, Dutch Harbor),
  Jacksonville (the north-east inset, Tampa), Juneau (Seward Glacier,
  Juneau, Juneau HDTA), Ketchikan, Kodiak, Los Angeles (the city inset and
  the legend column), New Orleans, Nome (Provideniya), Washington (Norfolk).
- **Sectional elevation-tint boxes:** Bethel, Ketchikan, Los Angeles, San
  Francisco, Seward.
- **TAC elevation-tint boxes:** Atlanta, Baltimore-Washington, Boston,
  Charlotte, Cincinnati, Cleveland, Colorado Springs, Dallas-Ft Worth,
  Denver, Kansas City, Las Vegas, Los Angeles, Memphis, Miami, New Orleans,
  Orlando, Philadelphia, Phoenix, Pittsburgh, Portland, Puerto Rico-VI, St
  Louis, Tampa. It is the same box on every one: a small framed tint scale
  against the west side, or the east side on New Orleans and Orlando.
- **TAC insets:** Miami (Florida Keys, an L-shape, so two rectangles) and
  Puerto Rico-VI (Isla Mona, and the three route insets along the north
  side, one of them L-shaped).

**How they were found.** Every cropped sheet (52 Sectionals, 34 TACs) was
read by eye on a whole-sheet overview. Each candidate then went to a
detector, `docs/evidence/sect3b/mask_tool.py detect`. It finds a printed
frame (four long straight dark runs meeting at corners) or the white panel
an inset sits on, near the rough box. Where neither fitted, the edge was
measured by eye on a zoomed render. `masks_raw.json` records each inset's
measured outer edge and how it was found. `mask_tool.py finish` turns the
edges into the rectangles: 4 px outward on every side. A side within 40 px
of the crop line is run out to 2 px past it, so no strip of the inset is
left between them.

The tint boxes on 12 of these TACs had been flagged by a white-frame
detector in SECT3 and were not checked then. All 12 are tint boxes. Seven
more TACs and five Sectionals carry the same box, and SECT3 had not listed
them. Three earlier candidates are not insets: the Chicago Sectional's
Milwaukee inset and the Green Bay box lie outside their crops, and the
Chicago TAC's box is a map label. Caution notes, route notes and other
printed text inside the neatline are not masked. They are part of the chart,
and they carry no ground at a wrong scale.

A mask is a rectangle. Where an inset's outline is not one, as on the New
Orleans Sectional, the mask covers a little chart beside it. It never leaves
part of an inset showing.

**The review sheets** are in `docs/evidence/sect3b/review/`, one per masked
sheet. They follow the same layout as SECT3's: the whole sheet with the
crop in red and the masks shaded magenta, then each mask's four corners and
four side midpoints at 3x. All 49 masks were read by eye on them on
2026-12-15. A good mask holds the whole frame inside its magenta line, and
only chart outside it.

**The check.** `check_sheet`, so `check_edition` and `packtool vfr-crops`,
and `load` itself, fail a mask that:

- lies partly outside the raster;
- falls outside its crop: its centre is not inside the crop quad;
- has a side that its crop line crosses. Each crop side is compared with the
  mask side facing it. Both ends of that mask side must lie inside the crop
  side, or both beyond it. Crop sides slant and mask sides do not, so a
  mask that stops short of a slanted crop line leaves a sliver of the inset
  in view.

The last rule is shown to fail in `tests/test_vfr_crops.py`, on the Los
Angeles legend mask pulled in to the crop line. On the real table it would
flag only 1 of the 28 masks that reach the crop line, had they been padded
without being run past it. Most of those frames already sit on or outside
the crop line.

## What the table does not handle yet

These were found during the review. They are outside this table's job of
saying where each sheet's map ends.

1. **A stitching gap in the Denver Sectional.** The FAA joined the sheet's
   two printed halves with a white band about 36 px tall along about
   37.8 N, east of about 105.5 W. It is inside the neatline and present
   in both editions. Only a fill can hide it, so it belongs to SECT4 if
   anywhere.
2. **The Hawaiian Islands sheet is rotated** about 34 degrees on the raster.
   Its crop is correct, but it lies in no `regions.yaml` region
   (`docs/regions_alaska_hawaii_gap.md`), so no pack can carry it until that
   gap closes.
