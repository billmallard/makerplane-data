# VFR chart packs: the builder (SECT4)

<!-- SPDX-License-Identifier: CC-BY-4.0 -->

`packtools/make_charts.py` (`packtool make-charts`) turns one FAA VFR raster
edition, the Sectionals and TACs, into one chart pack per `regions.yaml`
region. `.github/workflows/charts.yml` runs it, one job per region. The
scheme is the one the SECT1 brief settled (`vfr_sectional_spike.md` §2,
§3.3). This page records what the builder does, what it checks and what it
measured.

**Nothing here publishes.** The `charts` kind is not in
`packmeta.KIND_RECORDS`. Recording it, the device install route and the
first publish are SECT6, Bill's decision. A build is signed with a throwaway
key and, if asked, uploaded under `test-fixtures/charts/` in R2. The
production key and `manifest.json` are never touched.

## Running it

```bash
pip install -e .[charts]          # rasterio, numpy, Pillow; build host only
packtool make-charts --region us-central                    # next edition, every chart it touches
packtool make-charts --edition current --region us-west -j 8 --report report.json
packtool make-charts --region us-central --charts Denver "Denver TAC.tif"   # smoke: -partial tag
packtool make-charts --region us-central --sign-test --upload-test          # test location, R2_* env
```

`--edition next` (the default) is the edition the FAA posts about 20 days
before it takes effect (`cycles.current_and_next("vfr")`). Only the charts
whose footprint touches a requested region are fetched, one zip each
(`sources.vfr_chart_zip_url`). Without `--region`, a build covers the
source's five US regions. `conus` duplicates them, and the Canada and Mexico
regions would hold only the margins of US charts.

## What a pack holds

One zip per region, members stored (a PNG is compressed already), with
fixed timestamps so the same tiles give the same bytes:

```
pack_meta.json         the usual header; kind "charts", cycle = edition YYMMDD
charts_index.json      layout, tile size, levels, the charts that drew it, tile counts
sec/k2/N39W105/1_3.png Sectional, native
sec/k1/...  sec/k0/... Sectional, box-averaged
tac/k3/...             TAC, native only
```

A tile is 640 x 640 px spanning 2^-k degrees in latitude and in longitude.
Its south-west corner is on a multiple of 2^-k, so it nests inside one
terrain 1-degree cell, which names its directory. `i_j` counts tile rows
north from the cell's south edge and columns east from its west edge. Cells
are assigned to regions by their SW corner (`regions.regions_for_tile`), as
terrain tiles are. A cell in two overlapping regions is in both packs.

Native tiles take the source palette index nearest each pixel centre, inside
the crop quad only and outside the sheet's masks. A mask covers an inset, a
legend panel or an elevation-tint box printed inside the neatline
(docs/vfr_crops.md, SECT3b). Masked pixels are transparent, so where a TAC is
masked the display shows the Sectional tile beneath it. Each is lossless. Most are PNG-8 carrying exactly the
colours they use. Two kinds of tile cannot be PNG-8, and are written as
lossless RGBA PNG instead:

- **Seam tiles.** Each FAA chart has its own 256-colour palette, and
  neighbouring charts share few entries. Denver and Cheyenne share 71 of
  256, and their union is 441 colours. A tile drawn by both can need more
  colours than one palette holds. Snapping one chart's colours onto the
  other's would move some by up to 31 levels on a channel, so it is not
  done.
- **Edge tiles of a chart that uses all 256 entries,** which leaves no index
  free for transparency.

The build report counts them (`truecolour_tiles`, `truecolour_bytes`).
Where two charts both reach a pixel, the first in name order wins. The crops
come from the printed neatlines, so contested pixels are rare.

Coarse Sectional levels are box averages of k=2, computed on coverage-weighted
colour. A coarse pixel is drawn when at least half its block is chart.
Otherwise it is transparent. They are quantized to 255 colours (median cut)
plus a transparent entry. They are a display product, not a copy of the
chart's pixels.

## Build checks

A chart that fails any of these fails the build. Every chart is still tried,
so the report lists every problem, and no pack is written.

| Check | What fails it |
|---|---|
| **Crop** (SECT3, `vfr_crops.check_sheet`) | the crop no longer lies inside the raster, the raster's size or georeferencing differs from the one the crop was reviewed on, or a mask falls outside its crop (SECT3b) |
| **Projection** | our Lambert (`vfr_crops.Lcc`, used by the array warp) and PROJ's (rasterio) disagree by more than 0.01 source px at a crop corner |
| **Tile-count floor** | a native tile wholly inside the crop is missing or has a transparent pixel. "Wholly inside" is geometry alone: the tile's whole border lies 2 px inside every crop edge and the raster, and its pixel extent stays 2 px clear of every mask, decided before any pixel is read. A raster that reads blank, or a warp that lands in the wrong place, fails it |
| **Palette** | a native tile, decoded from the bytes that ship, has a colour outside the palettes of the charts that drew it. Each edition re-colours entries (brief §1.4), so the allowed set is read from each chart's own GeoTIFF, never a fixed list |

The registration check, NASR airports against the chart's own, is SECT5,
and is not here.

## Measured

One full region, `us-central`, edition **2026-12-24** (`261224`), built on
2026-12-12 on this agent's 8-core build container (`-j 8`). It used every
chart the region touches: 18 Sectionals and 9 TACs, fetched one zip at a
time from AeroNav. Report, log and pictures: `docs/evidence/sect4/`.

| | |
|---|---:|
| Wall time, fetch to signed catalog | 943 s |
| of which warp + encode, all 27 charts | 356 s |
| of which seams + palette check | 148 s |
| of which coarse levels | 335 s |
| Native tiles (Sectional k=2 + TAC k=3) | 6,114 (573 MB) |
| on a seam, composited | 713 |
| RGBA, because one palette could not hold them | 249 (68 MB) |
| Coarse tiles (k=1, k=0) | 1,565 |
| **Pack `charts-us-central-261224.pack`** | **843,907,759 B** |

The brief projected 0.8 to 0.9 GB for `us-central` (§1.3), and the measured
pack is 0.84 GB. Every check passed on every chart. The floor, summed over
the 27 charts, required 5,558 interior tiles; all were produced and opaque.
The RGBA tiles are 4% of native tiles and 12% of native bytes. That is the
measured cost of keeping seams lossless.

A hosted runner has 4 cores, not 8. Scaling this run by core count gives
about 30 minutes per region, and about 40 for `us-east`, the largest at 34
charts. **That is an estimate.** No `charts.yml` run has happened yet,
because a dispatched workflow must exist on `main` first.

![k=0 overview of the us-central pack](evidence/sect4/overview_k0.jpg)

*Every `sec/k0` tile in `charts-us-central-261224.pack`, at 96 px per
degree, on the 1-degree cell grid. Magenta is where the pack has no pixel:
the Gulf, Mexico, and the north-east corner by Lake Superior.*

![three native tiles](evidence/sect4/tiles.jpg)

*Left to right, 1:1: a Sectional k=2 tile, a TAC k=3 tile, and the RGBA tile
with the most chart in it. The RGBA tile sits where three Sectionals meet,
at 28 N 97 W.*

## The test location

`--sign-test` writes `charts-test-catalog.json` beside the packs: each
pack's file, bytes, sha256 and tile counts. It is signed with a key
generated for that one build, written beside it as `minisign.pub`, then
discarded. It is not a manifest: it has a different name and shape, and it
is signed by a key no device trusts. A test build must not be signed with
the production key. A catalog that key signed could be replayed to devices
as a newer manifest, which is the CERT3 rollback the updater refuses only
by date.

`--upload-test` puts the packs and the signed catalog at
`test-fixtures/charts/<cycle>/<region>/`. `charts.yml` runs outside the
`signing` Environment. It needs only the R2 repository secrets.

**Not yet exercised against R2.** The upload path is tested against
`LocalStore` only. The first real upload is the first `charts.yml` run. The
recorded build above was signed but not uploaded, because the build
container's R2 credentials have no access to the bucket.

```bash
# verify a test build
curl -sO https://navdata.aerocommons.org/test-fixtures/charts/261224/us-central/charts-test-catalog.json
curl -sO https://navdata.aerocommons.org/test-fixtures/charts/261224/us-central/charts-test-catalog.json.minisig
curl -sO https://navdata.aerocommons.org/test-fixtures/charts/261224/us-central/minisign.pub
minisign -Vm charts-test-catalog.json -p minisign.pub
```

## Not done here

- **The kind, the device install and the publish:** SECT6.
- **Registration against NASR airports:** SECT5.
- **The pyEfis layer that reads the tiles:** SECT7. A reader decodes any
  PNG with Pillow. A tile can be PNG-8 or RGBA (above), so a cache of
  palette indices (brief §4) has to handle both.
- **Western Aleutians:** excluded by the crop table, because they cross the
  antimeridian (`vfr_crops.md`).
