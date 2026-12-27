# VFR chart packs: the builder (SECT4)

<!-- SPDX-License-Identifier: CC-BY-4.0 -->

`packtools/make_charts.py` (`packtool make-charts`) turns one FAA VFR raster
edition, the Sectionals and TACs, into one chart pack per `regions.yaml`
region. `.github/workflows/charts.yml` runs it, one job per region. The
scheme is the one the SECT1 brief settled (`vfr_sectional_spike.md` §2,
§3.3). This page records what the builder does, what it checks and what it
measured.

**Two modes.** By default a build is a test build: signed with a throwaway
key and, if asked, uploaded under `test-fixtures/charts/` in R2; the
production key and `manifest.json` are never touched. `--upload` (and
`charts.yml` with `publish: true`) is the production publish: the `charts`
kind is in `packmeta.KIND_RECORDS` (SECT6), and each region pack goes
through the publish gate before it is signed into the manifest. See
[Publishing](#publishing) and [On the device](#on-the-device).

## Running it

```bash
pip install -e .[charts]          # rasterio, numpy, Pillow; build host only
packtool make-charts --region us-central                    # next edition, every chart it touches
packtool make-charts --edition current --region us-west -j 8 --report report.json
packtool make-charts --region us-central --charts Denver "Denver TAC.tif"   # smoke: -partial tag
packtool make-charts --region us-central --sign-test --upload-test          # test location, R2_* env
packtool make-charts --region us-central --airports work/airports/airports-conus-2613.pack \
    --pyefis-src ../pyEfis/src --upload                                    # PUBLISH: R2_* env + production key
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

| **Registration** (SECT5) | a chart's airports, as the built tiles draw them, sit too far from where NASR puts them. See [Registration](#registration) |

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

## Registration

`packtools/chart_registration.py` (SECT5). The FAA georeferences its rasters,
so what is left to go wrong is our own crop, warp and tile code: a wrong
transform, a swapped axis, a tile-grid offset, a mistyped projection
constant. The floor and palette checks cannot see a chart drawn in the wrong
place, since every tile is still full and every colour still the chart's.
This check measures position from outside the pipeline. It finds where the
**built native tiles** draw a set of airports and compares that with NASR. It
runs in every build, after the seams are composited and before any pack is
written. A failure writes no pack.

### What it measures

The airports come from an airports pack (`airports-conus`, built from NASR
by pyEfis). `charts.yml` fetches the published one through the signed
manifest, as any build that consumes a pack does.

| Chart | Airport drawn as | Compared with | Candidates |
|---|---|---|---|
| Sectional | a filled disc, magenta or blue, white runways inside | the NASR ARP | longest hard runway at least 2,000 ft, longest runway at most 7,500 ft (inside the 1,500 to 8,069 ft disc class) |
| Sectional | an open ring | the NASR ARP | no hard runway, a land runway of at least 2,000 ft |
| TAC | its runway layout, an outline around each runway | NASR's runway end positions | a hard runway of at least 2,000 ft with both ends placed |

Around each airport, a pixel is ink when it has the airport magenta's or
blue's hue. Each chart has its own palette, and no colour distance separates
that magenta from contour brown, so the test is by hue. A matched filter
scores every offset within 40 source px (1.7 km on a Sectional): ink inside
the symbol minus ink in a ring of paper around it. The best offset that
scores high enough is where the tiles draw the airport, to a fraction of a
pixel. The filter is built in metres, so on the equal-angle tiles a disc is
an ellipse, wider east-west.

An airport is measured on one chart only: the first chart, in the order the
builder composites, whose crop holds the airport's whole window clear of
its masks. A window that would mix two charts' pixels is skipped, and so is
an airport with another airport within 100 source px. In a region build, an
airport whose window falls on a tile the build did not make is not counted.

### The gate

A residual is the FAA cartographer's placement plus our pipeline's error,
and the first is not small: a disc can sit 1 km from its ARP, moved clear
of a label. So no single airport is judged. Per chart:

| | Sectional | TAC | What fails it |
|---|---:|---:|---|
| Median residual | 400 m | 250 m | the chart's median distance, NASR to drawn |
| Median offset | 300 m | 200 m | the median east and median north residual, as one vector. A pipeline shift moves every airport the same way, so it shows here first |
| Found | 25% | 25% | the share of candidates found at all. A chart drawn far from NASR finds next to none |

A chart is judged only when a build can measure at least 8 of its airports.
A region build tiles only the part of a chart inside the region. A chart
that just clips a region has few airports there, and a median of 2 is
noise: San Antonio SEC in `us-west` gave 336 m from 2 airports, and 64 m
from 277 in `us-central`. The report and the `charts.yml` job summary list every
chart with `judged` true or false, so a chart not judged is visible, never
silent.

### Measured: edition 2026-12-24

Every chart of the five US region builds, measured on 2026-12-18 against
`airports-conus-2613`: 84 charts, 78 of them judged in at least one region
build, 7,162 of 8,443 candidate airports found. Data and scripts are in
`docs/evidence/sect5/`.

| | Judged charts | Worst median residual | Worst median offset | Lowest share found |
|---|---:|---|---|---:|
| Sectional | 47 | 271 m (Halifax) | 212 m (Cincinnati, `us-south`) | 60% (Juneau) |
| TAC | 31 | 163 m (Salt Lake City) | 122 m (Colorado Springs) | 81% (Chicago) |

Each limit is about 1.5 times the worst judged chart. That leaves room for
the FAA's own placement to move between editions. The limits are proposals
until QA reviews them.

![every judged chart against its limit](evidence/sect5/limits.png)

*One dot per chart, its judged region build with the most measurable
airports, sorted. Top row: median residual. Bottom row: median offset.
Dashed line: the limit.*

![four airports in the built tiles](evidence/sect5/airports.png)

*Native tiles, 2x nearest-neighbour. Green: NASR (ARP cross; on the TAC also
the runway centreline). Cyan: what the filter found. Left to right: a
Sectional disc (Erie, Denver SEC), a Sectional ring (Akiak, Bethel SEC), a
TAC runway (0F2, Dallas-Ft Worth TAC), and Erie again in a build whose warp
was moved 12 source px north (below).*

**The residual is the FAA's drawing, not our pipeline.** The same disc
filter was run on each FAA GeoTIFF itself: 4,680 disc airports over 65
Sectional region builds (`srcdiff.py`). Against the GeoTIFF, our tiles move
a disc by a median of 14.8 m at most per chart (8.8 m typical), and the
median offset our pipeline adds is at most 7.2 m. The offsets the gate sees
are already in the GeoTIFF: Halifax's discs sit a median 238 m north of
NASR there. A small southward lean of about 2 m shows on most sheets, under
a twentieth of a tile pixel. It is not explained here, and it is far below
anything the gate can see.

**The gate fails a real regression.** Denver SEC and Denver TAC were rebuilt
with the warp moved north by N source px, a fault the floor and palette
checks pass (`mutbuild.py`):

| Warp moved | Denver SEC median offset | Denver TAC median offset | Build |
|---|---|---|---|
| none | 21 m | 26 m | passes |
| 8 px (SEC 338 m, TAC 169 m) | 337 m north: fails | 200 m north: passes, just under 200 m | fails |
| 12 px (SEC 508 m, TAC 254 m) | 505 m north: fails | 286 m north: fails | fails |

The gate recovers an injected shift to within 3 m. **What it cannot catch:**
a whole-chart error smaller than about the offset limit less the chart's own
FAA offset, about 300 m on a Sectional and 200 m on a TAC. That includes a
datum slip (NAD27 against NAD83 is tens of metres in CONUS) and a half-pixel
convention error. A Sectional pixel is 42 m.

### Charts no build judges

Six charts have fewer than 8 measurable airports in every region build, so
no build judges them. They are still measured and reported:

| Chart | Most measurable | Why |
|---|---:|---|
| Seward SEC | 2 | most of its crop is drawn by Anchorage SEC, first in name order |
| Anchorage TAC | 6 | few airports on the sheet |
| Cold Bay SEC | 6 | few airports |
| Dutch Harbor SEC | 5 | few airports |
| Fairbanks TAC | 4 | few airports |
| Ketchikan SEC | 4 | few airports |

Their pixels are warped by the same code as the 78 judged charts.

### Re-running it on a pack

```bash
packtool fetch-pack airports-conus --dest work/airports
packtool chart-registration charts-us-west-261224.pack --airports work/airports/airports-conus-2613.pack
```

`make-charts` requires `--airports`, or `--skip-registration` to build
without it. The build report then says the check did not run.

**In the pack report as `CHT-001`** (SECT6). `packtool report --airports`
re-runs the same measurement on the pack, and the publish gate runs it on
every region before it is signed. It is blocking: a judged chart over its
limit fails it, and so does a pack in which no chart has enough measurable
airports to judge, since that pack carries no registration evidence. It
does not run without an airports pack, and a blocking check that does not
run refuses the publish. Its limits carry `provisional` in the record until
QA reviews them.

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

## Publishing

SECT6. `packtool make-charts --upload` builds the regions, then for each
region pack, one at a time: the publish gate writes its test record, the
pack is uploaded and the manifest is re-signed with it. A refused region
does not hold back the rest. `publish` first refuses the lot if
`packmeta.KINDS` on `main` lacks `charts` (CLAUDE.md, AER-1935). A region
already listed at the edition is skipped, so a part-failed run can be run
again. A smoke build (`--charts`) is never published, and `--upload`
cannot be combined with the test-location flags.

The gate's checks for `charts`, beyond the common ones:

| Check | What it does |
|---|---|
| `CHT-001` | the registration measurement above, on the built pack |
| `CHT-002` | the PNG members per tier and level equal `charts_index.json`'s counts, and there is a native Sectional tile |
| `ACC-001` | pyEfis's own chart reader (`map/chart_tiles.py`) opens the pack laid out as the device installs it, decodes the largest tile of each level, and composes a window over it. It decodes with Qt, so the publish job installs PyQt6 |

The record's `sources` are the chart zips the build read, each with the
edition and its sha256 (`PACK-004`).

In CI: dispatch `charts.yml` **from main** with `publish: true`. The publish
job runs in the `signing` Environment, one job per region, then one GitHub
Release for the run and one build-provenance attestation. To undo a region,
dispatch `manifest-admin.yml` `retract` with `id` `charts-<region>` and
`cycle` the edition's `YYMMDD`. The retraction is stamped later than the
manifest it replaces, even on the day of the publish, so a device that
already fetched the publish takes it rather than refusing it as a rollback
(STAMP1, `packtools.publish.later_stamp`).

### One copy of each chart per run (CHTPIN1)

Regions share charts: Jacksonville sits in both us-east and us-south. On
the first publish (edition 2026-12-24) the FAA served two different files
at the one `Jacksonville.zip` URL, sha256 `9b8f2afd...` to the us-east job
and `2ecbc08e...` to the us-south job, so two live packs disagreed on one
chart. The fix pins each zip to one set of bytes:

- The `plan` job runs `packtool chart-pins`. It fetches every zip the run's
  regions read once, hashes it, and passes URL -> sha256 to every region
  job. The pins are in the plan job's summary.
- Each region job runs `make-charts --pins`. A zip that comes back as other
  bytes is fetched again, up to three times (`PIN_ATTEMPTS`), and then the
  build is refused. It never builds from an unpinned copy.
- The `pins` input (JSON of zip URL -> sha256) holds a zip to a copy named
  there instead of the plan's own fetch. Use it to rebuild one region to
  match one already published, and take the sha256 from that region's
  publish record `sources`. A pin that is not a source of the run's
  edition and regions, or not a full sha256, is refused.

```bash
packtool chart-pins --edition current --region us-south --out pins.json \
    --pin https://aeronav.faa.gov/visual/12-24-2026/sectional-files/Jacksonville.zip=9b8f2afd...
packtool make-charts --edition current --region us-south --pins pins.json ...
```

## On the device

`charts` is a zip, per provider and opt-in by region
(`packmeta.KIND_RECORDS`). `pyefis-data update` installs a region pack as
`<root>/charts/<pack id>/current/charts.pack`, byte for byte the signed pack,
with the same verify-then-swap as every other kind. pyEfis's chart layer
(SECT7, `map/chart_tiles.py`) reads every `*/current/*.pack` under its
`charts_path`, so point that at `<root>/charts` and turn on `layer_charts`.
Overlapping region packs hold the same tile for a shared cell; the first
pack in path order wins.

## Not done here

- **Western Aleutians:** excluded by the crop table, because they cross the
  antimeridian (`vfr_crops.md`).
