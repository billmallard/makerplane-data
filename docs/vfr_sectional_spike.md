# VFR Sectional and TAC raster pack: decision brief (SECT1)

<!-- SPDX-License-Identifier: CC-BY-4.0 -->

**Status: BRIEF 2026-12-09 (SECT1, AER-7676).** This is a decision brief for
Bill. Nothing is built or published. No pack kind is added to `packmeta.KINDS`
or `packschema.py`, and the manifest is unchanged. It answers
`billmallard/makerplane-data#328`, the VFR raster half of CAP-206. The plates
half shipped through the same kind of brief, `dtpp_plates_spike.md` (PA10).

Every measurement below was taken on 2026-12-09. The sources are the live
FAA AeroNav server (editions effective **2026-10-29** and **2026-12-24**) and
the Pi 5 bench. The per-region totals in §1.3 are projections from the Denver
measurements, and §1.3 says how they were made. The scripts and raw outputs are in `docs/evidence/sect1/`;
§Reproduction lists the commands.

---

## 0. Recommendations, up front

1. **Size: about 1 GB per CONUS region per 56-day edition, lossless.**
   Measured on Denver: the cropped and tiled Sectional, with its coarse
   levels, is 80.8 MB. That is the same size as the 80.6 MB FAA download.
   Adding the TACs, a CONUS region comes to 0.8 to 1.3 GB, and the `conus` box
   to 2.9 to 3.4 GB (§1.3). That is smaller than a d-TPP plates region, and it
   recurs half as often. Two real editions show that every tile changes, so
   the full region is re-pulled each edition and a delta would not help
   (§1.4).
2. **Tile scheme: reuse the terrain pack's 1-degree cell grid, but not its
   file format.** Use 640 px image tiles spanning 2^-k degrees. The Sectional
   is native at k=2 (43.5 m/px) and the TAC at k=3 (21.7 m/px), with box-average
   coarse levels down to k=0. Crop the collar to the printed neatline from a
   committed per-chart table (§2).
3. **Build path: a new `vfr_cycle()` in `cycles.py`, not `dof_cycle()`.**
   The VFR edition dates fall on the opposite 56-day phase from the DOF grid
   in `cycles.py` (§3.2). Register a `sources.py` entry with
   `implemented=False`, and run the build as its own dispatched workflow, as
   terrain and water are. Signing, the manifest and the updater need no
   change beyond the new kind (§3).
4. **Draw cost on the Pi 5 is small.** A worker rebuild of a 1024 px window at
   5 to 10 NM takes 43 to 95 ms cold and 27 to 34 ms warm. The GUI-thread blit,
   rotated, takes 3.3 to 5.3 ms. A 16-tile decoded cache is 25 MB (§4). The
   Beelink was not probed, because this agent holds no Beelink key.
5. **Second stage, named only:** a pyEfis `charts` map layer and tile cache,
   later an SVS drape (§5). **One decision comes before it.** The moving map
   draws ownship over every layer, so a chart layer under it is ownship on a
   chart. **Bill reopened guardrail 5 for the VFR raster charts on
   2026-12-10**, so stage 2 can ship as a moving-map layer with ownship
   (§5.1).
6. **Licence: the charts are public domain.** The build-time tools are
   permissive: rasterio is BSD-3-Clause, GDAL and PROJ are MIT. None of them
   runs on the device (§6).

---

## 1. Size: measured

### 1.1 The source

The FAA publishes each chart as a zip holding a GeoTIFF, a `.tfw` world file
and an FGDC `.htm` metadata file. The URL pattern is
`aeronav.faa.gov/visual/<MM-DD-YYYY>/{sectional-files,tac-files}/<Name>.zip`.
All 83 Sectional and TAC rows on the VFR page carry the same two editions,
2026-10-29 (current) and 2026-12-24 (next), so one national edition covers
every chart. The page says the next edition is posted about 20 days before it
takes effect. The next edition's files were already dated 2026-12-03.

The rasters are one band of 8-bit palette indices, LZW-compressed, with no
overviews. They use Lambert Conformal Conic on NAD83, with each chart's own
standard parallels. Each raster holds the full sheet: the legend collar, the
margin notes, and both printed sides stitched into one image.

| Product (edition 2026-10-29) | Charts | Bytes (HEAD, exact) |
|---|---:|---:|
| `All_Files/Sectional.zip` | 53 Sectionals (CONUS, Alaska, Hawaii and its insets) | 3,290,922,371 |
| `All_Files/Terminal.zip` | 30 TAC zips: 34 TAC sheets plus 21 flyway (`FLY`) sheets | 849,527,212 |
| `All_Files/Helicopter.zip` | Helicopter route charts | 288,063,853 |

Summing the 53 per-chart Sectional zips gives 3,290,923,515 bytes, within
1.2 KB of the bundle. So per-chart downloads cost nothing extra, and a region
build fetches only its own charts.

### 1.2 One Sectional and one TAC, raw and tiled

**Denver Sectional:** 16,635 x 12,391 px at 42.33 m/px, edition 2026-10-29.
It is cropped to its printed neatline, 35.75 to 40 N and 104 to 111 W
(29.75 square degrees; see §2.3 for how that neatline was checked).

| | Tiles | PNG-8, lossless | WebP q80 |
|---|---:|---:|---:|
| Download (`Denver.zip`) | | 80,596,404 | |
| GeoTIFF inside it (LZW) | | 81,852,827 | |
| k=2, native, 2560 px/deg | 476 | 60,171,047 | 40,723,872 |
| k=1, 1280 px/deg | 126 | 15,778,099 | 13,691,190 |
| k=0, 640 px/deg | 35 | 4,847,363 | 4,313,650 |
| **Pyramid total** | 637 | **80,796,509 (1.00x the download)** | **58,728,712 (0.73x)** |

**Denver TAC sheet:** 9,027 x 8,704 px at 21.17 m/px. It is cropped to its
neatline, a pixel quad: TACs are not cut on round graticule lines (§2.3).

| | Tiles | PNG-8 | WebP q80 |
|---|---:|---:|---:|
| Download (`Denver_TAC.zip`, which also holds the Colorado Springs TAC and the Denver flyway chart) | | 51,816,614 | |
| Denver TAC GeoTIFF alone | | 22,026,218 | |
| k=3, native, 5120 px/deg (2.435 square degrees covered) | 182 (129 full) | 14,841,184 | 9,533,088 |
| k=2 (not recommended for shipping; the Sectional covers k=2 and below) | 58 | 3,809,943 | 3,325,846 |

These work out to the following densities:

| Tier | Native | Native + coarse levels |
|---|---:|---:|
| Sectional, PNG-8 | 2.02 MB/deg² | 2.72 MB/deg² (x1.34) |
| Sectional, WebP | 1.37 MB/deg² | 1.97 MB/deg² (x1.44) |
| TAC, PNG-8 | 6.09 MB/deg² | |
| TAC, WebP | 3.91 MB/deg² | |

**Why the tiles are no smaller than the download.** Cropping the collar removes
about 23% of the sheet's area. The equal-angle grid takes that back: at
Denver's 37.9 N it samples longitude at 1/cos(lat) = 1.27x the source, and
the coarse levels add another third.

**Recommendation: lossless PNG-8.** It keeps the FAA palette exactly. Every
tile is the chart's own pixels, nearest-sampled once, and the sample tiles
read cleanly (checked by eye on both tiers). WebP is 27% smaller but lossy on
chart text, and decodes 3x slower on the Pi (§4). PNG-8 also makes the
edition delta in §1.4 exact.

### 1.3 Projected total per region (`regions.yaml`)

Each column comes from a separate estimate. Neither is a measurement of
another chart.

- **A, by area.** Count the 1-degree cells whose centre lies inside any
  Sectional's raster footprint. Each chart's footprint was read from its own
  FGDC metadata, with an HTTP Range read of each zip. Assign each cell to
  regions by its SW corner, the rule `regions.py` already uses, and multiply
  by Denver's 2.72 MB/deg². The footprints include the collar, and Denver is a
  dense, shaded-relief chart. So this is an upper bound, and it overstates
  high latitudes most (Alaska samples longitude at 2x).
- **B, by download.** Sum each Sectional's real zip size, weighted by the
  fraction of its footprint inside the region, and multiply by Denver's
  measured ratio of tiled pyramid to download (1.00). This follows each
  chart's real content density, but not its latitude.
- **TAC.** Count each TAC sheet (not the flyway sheets) by its centre. Take
  its footprint area times Denver's crop ratio (0.64), times 6.09 MB/deg².

| Region | 1-deg cells | Sectional A | Sectional B | TACs | TAC bytes | **Region total, PNG-8** |
|---|---:|---:|---:|---:|---:|---:|
| conus | 1,101 | 2.99 GB | 2.49 GB | 31 | 0.44 GB | **2.9 to 3.4 GB** |
| us-west | 394 | 1.07 | 0.97 | 10 | 0.14 | **1.1 to 1.2 GB** |
| us-central | 313 | 0.85 | 0.68 | 6 | 0.08 | **0.8 to 0.9 GB** |
| us-east | 405 | 1.10 | 0.86 | 15 | 0.22 | **1.1 to 1.3 GB** |
| us-south | 340 | 0.92 | 0.76 | 9 | 0.12 | **0.9 to 1.0 GB** |
| alaska | 719 | 1.95 | 0.70 | 2 | 0.05 | **0.8 to 2.0 GB** |
| canada-west | 174 | 0.47 | 0.18 | 0 | 0 | 0.2 to 0.5 GB (US charts' overlap only) |
| canada-east | 234 | 0.64 | 0.42 | 4 | 0.06 | 0.5 to 0.7 GB (US charts' overlap only) |
| mexico-central-america | 235 | 0.64 | 0.50 | 6 | 0.08 | 0.6 to 0.7 GB (US charts' overlap only) |

The WebP column would be about 0.73x of these totals. The regions overlap by
design, so the same cell can appear in two region packs, as terrain tiles do.

**For scale:** d-TPP plates run 0.2 to 2.3 GB per region every **28** days
(PA10 §1.3). Terrain regions run 2.9 to 7.7 GB, one time. A charts region is
about 1 GB every **56** days.

The Canada and Mexico rows are only the margins of US charts. NAV CANADA's
VNCs are not free federal data, and this brief does not propose them.

### 1.4 What one edition changes

Tiling both Denver editions (2026-10-29 and 2026-12-24) with the same crop
and comparing them tile by tile:

- **Every one of the 476 tiles changed.** Not one is byte-identical or
  pixel-identical. The median tile has 11,039 changed pixels out of 409,600
  (2.7%), and the worst has 126,678 (`edition_diff.json`).
- **It is not a registration shift.** The two `.tfw` world files are
  identical, and the best integer shift between the rasters is (0, 0).
- **Two things changed.** First, the FAA re-coloured 19 of the 256 palette
  entries (by up to 182 levels on one channel). That shifts 2.9% of pixels
  slightly. Second, real content changed: 0.24% of pixels moved by more than
  32 levels. Those edits are scattered, and **91% of 640 px source blocks
  carry at least one of them** (median 8 pixels per block).
- **Conclusion: a per-tile delta does not pay for VFR charts.** A device
  re-pulls its region in full every 56 days. Do not build the delta; the
  edition cost in §1.3 is the real cost. This also means the build cannot
  assume a fixed palette across editions. Each edition's tiles carry that
  edition's own palette.

---

## 2. Tile scheme

### 2.1 Reuse the terrain cell grid, not the terrain tile

**Reuse:** the 1-degree cell, named by its SW corner (`N39W105`), and region
assignment by that SW corner (`regions.regions_for_tile`). Every chart tile
nests inside exactly one terrain cell. There are three reasons:

- **The 2D map projects linearly in lat/lon.** pyEfis's `MapTransform.to_screen`
  (`src/pyefis/instruments/map/__init__.py`, read on `dev` 2026-12-09) maps
  `(lon, lat)` with one `cos(lat0)` scale about ownship. So a lat/lon tile
  draws with the same nearest gather the terrain layer already uses for its
  window image. No reprojection happens on the device.
- **The SVS drape needs it.** `makerplane/briefs/data_layers_rendering_plan.md`
  §5 plans charts as an RGB drape co-registered with the terrain heightmap,
  per terrain tile. Tiles cut on the same cells are co-registered by
  construction.
- **Region packing is solved already.** The same SW-corner rule, the same
  overlap semantics, and no new region code.

**Do not reuse:** the HGT file format or the terrain mip ladder. Terrain
stores one 3601² `>i2` grid per cell, decimated by 2^k with max-in-cell
semantics (`docs/terrain.md`). A chart is an RGB image, and its coarse levels
are a display product. Box averaging is right here, because no coarse chart
pixel is a hazard value (memory note, raster pyramids: the decimation method
follows the use).

### 2.2 Zoom levels

A tile is **640 x 640 px spanning 2^-k degrees** in both latitude and
longitude. The 640 is chosen so the two FAA scales land on adjacent levels.

| k | Span | px/deg | m/px, latitude | m/px, longitude at 40 N | Role |
|---|---|---:|---:|---:|---|
| 3 | 1/8 deg | 5120 | 21.7 | 16.6 | **TAC native** (source 21.2 m) |
| 2 | 1/4 deg | 2560 | 43.5 | 33.3 | **Sectional native** (source 42.3 m) |
| 1 | 1/2 deg | 1280 | 87 | 67 | Sectional, box average |
| 0 | 1 deg | 640 | 174 | 133 | Sectional, box average |

The reader picks a level the way the terrain layer picks a mip: the one whose
pitch is closest to the window's metres per pixel. On the Pi's 1024 px window
(§4), that is k=2 at about 10 NM, k=1 near 20 NM and k=0 near 40 NM. A chart
read at k=0 is a picture, not something to navigate from, so the layer should
hide itself above about 40 NM range. That threshold belongs to stage 2, and
how it looks is Bill's call. The TAC ships at k=3 only. Where a TAC exists,
the reader prefers it at close range.

**The known cost:** equal-angle pixels oversample longitude by 1/cos(lat).
That is 1.27x at Denver and 2x in Alaska, which is why Alaska's estimate A is
high. A later size optimisation could make each tile's pixel width scale with
cos(lat) per 1-degree band. It is not worth the complexity before the first
pack ships.

### 2.3 Collar, legend and inset crop

The GeoTIFF is the whole printed sheet. Its FGDC bounding box
(`West_Bounding_Coordinate` and the rest) describes the full raster,
including the collar, so it cannot be the crop.

> **Correction (2026-12-12, SECT3).** A Sectional's neatline is not a lat/lon
> box. The FAA chart specification publishes four corners per Sectional (IAC 2,
> Table 1.3), and the sides are straight lines in the chart's Lambert
> projection. Denver runs from 35 35'N to 40 03'N, and its east side slants
> from 103 57'W to 103 44'W. The 35.75 to 40 N, 104 to 111 W box below is a
> graticule cross inside the sheet, about 7% smaller than the neatline. The
> table that SECT3 built (`packtools/data/vfr_crops.yaml`) stores four corners
> per Sectional. `docs/vfr_crops.md` has the method and the review.

- **Sectional: a lat/lon box per chart, the printed neatline.** Denver is
  35.75 to 40 N and 104 to 111 W. Checked by eye: at 4x zoom, the computed
  40 N / 111 W corner lands on the chart's own printed graticule cross. The
  other three corners land within about 5 source pixels (about 200 m). The
  sheet's map content runs past the neatline: east of 104 W and south of
  35.75 N it overlaps the next charts. Cropping to the neatline is what makes
  adjacent charts tile without seams.
- **TAC: a pixel quad per sheet.** TAC neatlines are not on round graticule
  lines, and are not exact rectangles in pixel space. Denver TAC's bottom
  edge drops about 17 px from left to right.
- **A committed crop table** keyed by sheet name: one box per Sectional sheet, 34 TAC
  quads, built once by eye and reviewed in a PR. Exclude the flyway (`FLY`)
  sheets, which are a different product, and the Honolulu, Mariana and Samoa
  insets. Each edition, the build fails a chart whose crop no longer sits
  inside its raster, so that an FAA re-cut cannot ship silently.
- **Open gap, the same one as `regions.yaml`:** the Western Aleutian Islands
  sheets cross the antimeridian, which a single box cannot represent. They
  are left out until the region shape can carry them.

---

## 3. Build path through the existing pipeline

### 3.1 `sources.py`

Register the source now and hold it, the way `cifp-conus` is held:

```python
"charts-vfr": Source(
    pack_id="charts-<region>", kind="charts", cadence="vfr",
    url_for=vfr_chart_urls, builder="vfr-charts",
    attribution="FAA VFR Raster Charts (Sectional, TAC), AeroNav Products",
    license=_FAA_PUBLIC_DOMAIN,
    regions=("us-west", "us-central", "us-east", "us-south", "alaska"),
    implemented=False,   # SECT1 brief only; a new kind is Bill's decision
),
```

`vfr_chart_urls(cycle)` returns the per-chart zips for one region, from the
crop table in §2.3. The kind name `charts` matches the Charts row of the
layer plan. That name is Bill's to approve, along with the kind.

### 3.2 `cycles.py`: a third cadence, not the DOF one

The VFR editions are 56 days apart. **They do not fall on `dof_cycle()`'s
grid.** Checked against the code:

```
cycles.dof_cycle(2026-10-29) -> effective 2026-10-01, expires 2026-11-26
cycles.dof_cycle(2026-12-24) -> effective 2026-11-26, expires 2027-01-21
FAA VFR editions             ->           2026-10-29,         2026-12-24
```

Both FAA edition dates are AIRAC dates (2611 and 2613), but they are the
other half of the 56-day pairing from the DOF anchor. Reusing `dof_cycle()`
would label every pack 28 days early and expire it 28 days early. Add
`vfr_cycle(day)` with its own anchor, `VFR_ANCHOR = 2026-10-29`, checked
against both live editions. It steps 56 days, and its id is the effective
date as `YYMMDD` (`261029`), the DOF convention. `current_and_next("vfr")`
then gives the staged next edition, the same pattern as the other cyclical
kinds. The pack's `effective`/`expires` come from that, so the Data Status
row and its expiry cue need no new code.

### 3.3 Build, signing, manifest

> **Built (2026-12-12, SECT4).** `packtools/make_charts.py` and `charts.yml`
> implement this section, and `docs/charts.md` records what they measured.
> One change from the plan: a tile where two charts meet cannot always be
> PNG-8. Each chart has its own palette, and neighbours share few entries.
> Such a tile is written as a lossless RGBA PNG instead, and the build
> counts them.

- **Builder:** `packtools/make_charts.py` (a `make-charts` CLI, like
  `make-plates`). For each chart: fetch the zip, crop with the table, warp
  every k=2 or k=3 tile by nearest palette index, then box-average the
  coarse levels. Then assemble per region by SW-corner cell. Measured on this
  build host: Denver took 82 s of warp on 8 cores, then about 5 minutes of
  single-threaded encoding. National is about 53 charts of that, so the
  encode must be spread across processes to fit a CI runner's 6-hour cap.
  Run it as its own dispatched workflow, `charts.yml` (like `terrain.yml`
  and `water.yml`), once per edition, starting when the next edition is
  posted about 20 days ahead. It should not run in the daily `cyclical.yml`.
- **Pack:** one zip per region holding both tiers
  (`sec/k{0,1,2}/<cell>/...png` and `tac/k3/<cell>/...png`), with `pack_meta`
  embedded as usual. The TAC tier is about 10% of a region, and a separate
  TAC pack would double the manifest rows for little gain.
- **Signing and manifest:** unchanged. The pack's sha256 goes into the signed
  manifest like every other kind, and the updater's verify-then-swap is
  untouched. **No manifest schema change.** `regions`, `cycle`, `effective`
  and `expires` already carry everything.
- **Publish gate:** the kind enters `report.py` ungated until a pyEfis reader
  exists, as airspace did. Its build checks are the crop table check above,
  a tile-count floor per chart, and a palette check that no tile carries
  colours outside the chart's own palette.
- **The merge-order rule applies.** The kind lands in `packmeta.KINDS` and
  the updater on `dev` before any publish (CLAUDE.md, AER-1935).

### 3.4 Storage and transfer

There are about 3 GB per edition across the regions, and two editions are
live (current and next): about 6 GB in R2, with zero egress. The device-side
cost is the one in §1.3: about 1 GB per region every 56 days. §1.4 shows
that an edition delta would not reduce it.

---

## 4. Draw cost: Pi 5 bench probe

**What was measured.** `docs/evidence/sect1/pi_draw_probe.py` ran on the
Pi 5 (`10.110.10.199`, aarch64, 8 GB) under the bench lock, at `nice 10`,
with the pyEfis venv's Python (numpy 2.2.4, Pillow 11.1.0, PyQt6). The
blits were offscreen: it never touched the live screen, and pyEfis stayed
`active` throughout. The input was 64 real k=2 Denver tiles (37 to 39 N,
106 to 108 W). The probe imitates the terrain layer's shape (`layers/terrain.py`):

- **Worker job:** build an n x n window image in lat/lon about ownship.
  The geometry is terrain's `_window`. Decode the tiles not yet cached, then
  nearest-gather.
- **GUI thread:** blit that window onto a 1280 x 800 image, rotated 37
  degrees as in track-up.

| Window n=1024 | Tiles | Cold rebuild | of which decode | Warm rebuild | Decoded cache |
|---|---:|---:|---:|---:|---:|
| 5 NM, PNG-8 | 6 | 43 ms | 25 ms | 34 ms | 9 MB |
| 10 NM, PNG-8 | 16 | 95 ms | 67 ms | 27 ms | 25 MB |
| 20 NM, PNG-8, native level (no pyramid) | 64 | 301 ms | 265 ms | 30 ms | 100 MB |
| 10 NM, WebP | 16 | 224 ms | 196 ms | 26 ms | 25 MB |

| Per tile | PNG-8 | WebP |
|---|---:|---:|
| Decode 640² to RGBA | 6.1 ms | 18.9 ms |
| Mean size | 134 KB | 93 KB |

| GUI-thread blit, 1280 x 800 target | Nearest | Smooth |
|---|---:|---:|
| n=1024, north-up | 1.4 ms | 1.3 ms |
| n=1024, rotated 37 deg | 3.3 ms | 5.3 ms |
| n=2048, rotated 37 deg | 3.8 ms | 7.5 ms |

How to read it:

- **Frame time.** The only per-frame cost on the GUI thread is the blit:
  **3 to 5 ms with the layer on** at n=1024. The window is rebuilt on the
  worker only when the view key changes (a pan snap, a range step, or the
  track-up rotation bucket), exactly as terrain does today.
- **Rebuilds.** With the pyramid, a window never needs more than about 16
  tiles at any range. So a cold rebuild stays near 100 ms, and a warm one
  near 30 ms. The 64-tile, 300 ms row is what happens without coarse levels.
  It is the measured argument for shipping them.
- **Memory.** A decoded RGBA tile is 1.6 MB. If the cache keeps palette
  indices instead (1 byte/px, 0.4 MB) and applies the palette in the gather,
  a 32-tile cache is about 13 MB. The Pi had 7.2 GB available.
- **Resolution.** A 1024 px window at 10 NM samples 64 m per pixel, coarser
  than the chart's 43 m, so chart text is crisp only inside about 7 NM. An
  n=2048 window holds 10 NM text but costs about 105 ms per warm rebuild.
  The window size is a stage-2 choice.
- **Not measured:**
  - **The GIL.** The numpy gather holds the GIL for its ~27 ms. Whether that
    shows up as GUI stalls is what pyEfis's `GuiProbe` (`map/perf.py`) exists
    to catch. Stage 2 must run it with the layer on, alongside the SVS.
  - **The Beelink.** This agent holds no `BEELINK_SSH_KEY`, so the Beelink was
    not probed. The same script on this agent's x86 build container was 1.2
    to 3.4x *slower* than the Pi, so "x86" alone predicts nothing. Unblock:
    anyone holding the Beelink key runs the probe command in §Reproduction.
    It is one command, offscreen, and touches nothing live.

---

## 5. Second stage: pyEfis, named only

- **The `charts` map layer**, a `JobWorkerLayer` like terrain:
  `src/pyefis/instruments/map/layers/charts.py`, with a chart tile cache
  holding palette indices under an LRU cap. It reads the installed pack from
  `charts/current/`.
- **Data Status row**: "VFR Charts", with edition and expiry. It comes from
  the existing pack metadata, with no new code.
- **Later, the SVS drape** through the generic drape API of
  `data_layers_rendering_plan.md` §5, which is why the tiles share the terrain
  cells.

### 5.1 Ownship: guardrail 5 reopened for VFR raster charts

The moving map draws ownship at the centre, over every layer. A chart raster
layer under it is, by definition, ownship on a chart. When this brief was
written, the issue's guardrail kept ownship off every chart until Bill
reopened guardrail 5.

**Ruling (Bill, 2026-12-10, on AER-7676): guardrail 5 is reopened for the
FAA VFR raster charts (Sectional and TAC). Ownship may be drawn on them.
Stage 2 can ship as a moving-map layer with ownship.** The same ruling
accepted the card on AER-7684: the `charts` kind and rasterio as a
build-only `[charts]` extra are approved. The first publish (SECT6) is
still Bill's.

- **Why.** Guardrail 5 came from the plates brief. d-TPP plates carry no
  georeferencing, so our code would have to guess where they sit. The VFR
  rasters carry the FAA's own georeferencing, the distinction PA10 §2.1
  drew. The risk that remains sits in our own crop, warp and tile pipeline
  (SECT3, SECT4). A first-round check shows the pipeline holding: the moving
  map's NASR airport symbols sit over the chart's own airports.
- **Scope.** VFR raster charts only. Guardrail 5 still applies to approach
  plates (d-TPP) and to any chart without FAA georeferencing.
- **What guards it now.** SECT5 is a build gate, not evidence for a ruling.
  It runs on every 56-day edition, so a pipeline regression cannot ship.

---

## 6. Licence

| Item | Licence | Where it runs |
|---|---|---|
| FAA Sectional and TAC GeoTIFFs | US Government work, no copyright (17 U.S.C. §105), `LicenseRef-us-public-domain`, as NASR, DOF, CIFP and d-TPP are | data |
| rasterio 1.5.1 (reproject, read) | BSD-3-Clause | **build only** |
| GDAL 3.12 and PROJ (bundled in the rasterio wheel) | MIT | **build only** |
| libtiff, libpng, libwebp (bundled) | libtiff, libpng and BSD-3-Clause licences, all permissive | **build only** |
| numpy | BSD-3-Clause | build and device (pyEfis already ships it) |
| Pillow (encode; decode on the device) | MIT-CMU | build and device (already in the Pi's pyEfis venv) |

rasterio would be a **new build-time dependency**, a `[charts]` extra like
`[plates]`. Nothing GDAL-shaped goes onto the device: the Pi reads plain PNG
tiles with Pillow. No GPL code enters `packtools`, and the throwaway scripts
here are Apache-2.0. A new dependency is Bill's to approve.

**Attribution string:** "FAA VFR Raster Charts (Sectional, TAC), AeroNav
Products". The FGDC metadata carries the FAA's own caution: the charts are
"primarily designed for VFR navigational purposes and do not purport to
indicate the presence of all..." obstructions. The Data Status row should
carry it. Nothing here states or implies certification.

---

## 7. Build rows this implies

| Row | Size | What | Architecture |
|---|---|---|---|
| SECT2 | S | `cycles.vfr_cycle()` + `current_and_next("vfr")`, anchor 2026-10-29, tests pinned to both live editions; `sources.py` `charts-vfr` entry held `implemented=False` | `Architecture: packtools/cycles.py + sources.py only; no kind, no manifest change` |
| SECT3 | M | Crop table: one neatline box per Sectional sheet + 34 TAC pixel quads, built by eye with a corner-zoom review sheet per chart, and a per-edition check that each crop lies inside its raster | `Architecture: packtools/data/vfr_crops.yaml + a pure-function checker; no network in tests` |
| SECT4 | M | `make_charts.py` builder: crop, warp to the 640 px k-grid, box-average pyramid, PNG-8 encode, per-region zip with `pack_meta`; dispatched `charts.yml` workflow; process-parallel encode | `Architecture: build-time rasterio in a [charts] extra; region assignment via regions.regions_for_tile; reuses upload/publish unchanged` |
| SECT5 | S | Registration **build gate** in the pack report: per chart, NASR airport reference points against where the chart draws them. The build fails when a chart's residual exceeds a limit. SECT5 proposes that limit from the residuals it measures and states the reason for it; the only figure so far is this brief's by-eye corner check (about 5 source px, about 200 m, §2.3). It runs on every 56-day edition, so a pipeline regression cannot ship | `Architecture: report.py check over the built tiles + navdata; no device code` |
| SECT6 | S | **Bill's decision**, not a build: new kind `charts` and first publish (merge-order rule) | `Architecture: packmeta.KINDS + updater on dev first, then publish` |
| SECT7 | M | pyEfis `charts` map layer with ownship, plus a palette-index tile cache, with a GuiProbe run beside the SVS on the Pi. Depends on SECT4 and SECT5. Bench evidence includes the map's airport symbols against the chart's own airports at several ranges, with screenshots | `Architecture: pyEfis map JobWorkerLayer, reads charts/current/, no projection code of its own` |

---

## Reproduction

```bash
# §1.1 product sizes, exact
curl -sI https://aeronav.faa.gov/visual/10-29-2026/All_Files/Sectional.zip
curl -sI https://aeronav.faa.gov/visual/10-29-2026/All_Files/Terminal.zip
# §1.2 the two measured charts
curl -sO https://aeronav.faa.gov/visual/10-29-2026/sectional-files/Denver.zip
curl -sO https://aeronav.faa.gov/visual/10-29-2026/tac-files/Denver_TAC.zip
python docs/evidence/sect1/measure_vfr_tiles.py "Denver SEC.tif" --native 2 \
    --levels 2 1 0 --box 35.75 -111 40 -104 --out sec.json
python docs/evidence/sect1/measure_vfr_tiles.py "Denver TAC.tif" --native 3 \
    --levels 3 2 --pixbox 1541 315 8956 7200 --out tac.json
# §1.3 per-chart footprints: each zip's FGDC .htm, read with HTTP Range
#   (docs/evidence/sect1/charts_1029.json)
# §1.4 edition delta
python docs/evidence/sect1/measure_vfr_tiles.py "<ed>/Denver SEC.tif" --native 2 \
    --levels 2 --box 35.75 -111 40 -104 --dump-dir d<ed> \
    --dump-box 35.75 -111 40 -104 --out d<ed>.json      # for both editions
python docs/evidence/sect1/edition_diff.py d1029 d1224
# §4 draw probe (tiles from --dump-dir over 37 -108 39 -106)
flock -o -w 900 /tmp/pyefis-bench.lock nice -n 10 \
    ~/pyEfis/.venv/bin/python pi_draw_probe.py dump --ranges 5 10 20
```

No secrets, signing key or R2 access were used. The Pi probe wrote only to
`/tmp/sect1` and removed it afterwards.
