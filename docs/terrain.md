# Terrain data (Phase D)

How GLO-30 terrain gets from a tile tree into a pyEfis SVS, via the same
signed-pack pipeline as navdata. Terrain is the **bulk/static** data shape:
huge, edition-tagged, never "expires" — built once per edition on a
**workstation** (never on the avionics device) and served from R2.

Proven end-to-end on real hardware (2026-06): a Pi pulled the us-west pack
(~10 GB) from `navdata.aerocommons.org` in ~5 min, verified it against the
production-signed manifest, unzipped it into the tile tree, and the SVS's
own `TileCache` read it back — KSBA = 14 ft (real ~13), valid 3601² grids.

## Mip pyramid — fast wide-range zoom (primer)

The moving map / SVS renders terrain by sampling HGT tiles. Up close that is a
handful of tiles; zoomed out to regional/national range it is *hundreds* — and
the naive renderer loaded and unpacked each full 26 MB tile just to pull a
sparse sample from it, throwing ~97 % of the work away. Measured on a Pi 5:
**300 NM ≈ 38 s to draw one frame** — unusable for a national view.

A **mip pyramid** fixes this. For every native tile we pre-compute a ladder of
progressively shrunk copies — half-size, quarter-size, … down to a ~57² thumbnail
(~6 KB) — stored beside the native tile under `.mip/<L>/`. A wide view reads the
tiny coarse tiles instead of the giant native ones, so a national window drops
from ~100 GB of tile reads to a few MB. Proven on the Pi: **300 NM 38 s → 0.38 s
(~99×)**. The coarse tiles are ordinary big-endian `>i2` HGT squares (the loader
infers the side from file size), so there is **no new tile format** and no
manifest change — they simply ride along in each region pack (§ Pack format) and
the renderer's `get_mip()` discovers them, falling back to the native tile if a
pack has none (old packs keep working, just slow at range).

Three-step build (details in § Build + upload; renderer/design spec in pyEfis
`docs/terrain_mip_pyramid.md`):

1. `pyEfis/tools/build_terrain_mips.py <tiletree>` — walk the HGT tree and write
   the shrunk copies into the parallel `.mip/` tree. Local, idempotent, leaves
   the originals untouched. Dense ladder = levels 1–6 (decimation 2ᵏ), ≈+8.6 MB
   per native tile (**~+33 %**, NA ≈ +31 GB). **Run this first** so the `.mip/`
   tree exists to be zipped in.
2. `pyEfis/tools/build_terrain_mosaic.py <tiletree> --levels 4 5 6` — stitch the
   coarse `.mip` levels into one whole-extent **mosaic** per level under
   `.mip/mosaic/` (fast — seconds). The renderer memory-maps it for
   *constant-time* wide-range zoom (see § Mosaic). Idempotent; persists beside
   the pyramid.
3. `packtool make-terrain … --upload` — zip each region (native **plus** the
   `.mip/` tiles) and, once, `make-terrain --mosaic` to publish the national
   mosaic pack. Every user's device then pulls both through the normal
   `pyefis-data update` — no per-device build.

## Mosaic — instant national zoom (primer)

The pyramid made wide-range terrain *render-bound* rather than *tile-bound*, but
a national view still opened hundreds-to-thousands of tiny `.mip` files (cold
I/O). The **mosaic** removes even that: one memory-mappable big-endian `>i2`
file per coarse level (`.mip/mosaic/L{4,5,6}.hgt` + a `.json` sidecar with the
extent/pitch), sampled in a single vectorized bilinear. Render then goes flat
**~0.19 s at any range** — constant-time nationwide zoom.

A mosaic is a **single whole-extent stitch**, so — unlike the per-tile pyramid —
it can't ride inside the per-region packs (a device unions arbitrary regions;
per-region mosaic pieces don't stitch back into one file on-device). It ships
instead as **one national `terrain-mosaic` pack**, tagged with the synthetic
region `mosaic`. The updater **auto-tracks it whenever any terrain region is
tracked**, and it unzips straight into `terrain/tiles/.mip/mosaic/`, which the
renderer's `TileCache.get_mosaic()` reads with no code change (absent ⇒ the
per-tile path still works, just slower at range).

## Pack format

One zip pack per region, containing the HGT tree exactly as the SVS reads it
(`<NSdir>/<name>.hgt`, e.g. `N34/N34W119.hgt`) plus `pack_meta.json`. GLO-30
tiles are 3601×3601 int16 (≈26 MB each). A tile is assigned to a region by
its SW corner (`regions.yaml` bboxes); a tile in two regions is written into
both packs (identical content — the Pi unions them into one tile tree).

Each pack also carries that tile's **mip pyramid** when one has been built:
coarse `.mip/<L>/<NSdir>/<name>.hgt` levels (pyEfis `docs/terrain_mip_pyramid.md`)
that the moving-map/SVS renderer's `get_mip()` reads for fast wide-range zoom.
It's a pure path convention — no manifest/pack_meta change; a tree without a
pyramid simply produces native-only packs.

Manifest entry: `kind: terrain`, `regions: [<region>]`, `tiles_bbox`,
`effective/expires: null` (non-cyclical), plus the usual sha256/bytes/url.

`pack_meta.json` carries `ocean_tiles` (GLIDE-OCEAN, AER-8183): the names of
the 1-degree cells inside the region's bbox that Copernicus publishes no GLO-30
tile for, less any tile the pack carries. GLO-30 leaves open ocean out rather
than ship it as 0 m tiles. The list comes from the committed Copernicus tile
list (`packtools/data/glo30_tiles.txt`), never from the HGT tree, so a tile the
tree is missing (a source gap, which TER-007 warns about) is not called ocean.
The builder leaves the field out when that list's `# regions:` header does not
cover the region's bbox, and editions built before the field have none.

## Water mask — baked-in water, no runtime rasterization (MP10b)

The moving-map/SVS water overlay used to rasterize `water.sqlite` polygons at
render time — expensive at range (`map_gesture_perf_plan.md` Track 2: at
160 NM, building one `QPointF` per vertex and one `QPolygonF` per ring cost
4.9 s of a 5.7 s render, GIL-held). MP10 bakes water into the terrain pyramid
as a second co-registered raster channel, so the runtime does one numpy gather
instead of a rasterization.

**MP10a** (pyEfis `tools/build_water_masks.py`, mirrors
`build_terrain_mips.py`; not part of this repo) writes, for every
`.mip/<L>/<NSdir>/<name>.hgt` at L = 1–6 and for each `.mip/mosaic/L{4,5,6}.hgt`,
a sibling bitmask file:

- **Path:** `<name>.wmask`, same directory, same basename as its `.hgt`.
- **Packing:** row-packed 1-bit-per-pixel via `np.packbits`, no header.
- **Side:** implied by the level — `3600/2^L + 1` for a native tile's mip
  level; a mosaic level's side comes from its own `.json` sidecar
  (`rows`/`cols`), same as the mosaic `.hgt` it sits beside.
- **Registration:** pixel-is-point, identical to the elevation grid — the
  reader (MP10c) indexes both with the same row/col. **MP10c doesn't exist
  yet** (as of 2026-09-09, no file/branch/issue by that name in `pyEfis`,
  `pyavtools`, or here) — same unbuilt state as MP10a below. Until one of
  them lands, a `.wmask` sibling is inert cargo: nothing reads it.

**Ride-along, not a manifest field.** Like the mip pyramid, a `.wmask` rides
into a region pack or the mosaic pack purely by path convention
(`make_terrain.py`'s region/mosaic pack builders zip it in next to its `.hgt`
whenever the file exists — see `find_tiles`/`build_region_pack`/
`build_mosaic_pack`). `manifest.json` is the signed contract and is not
renegotiated for a ride-along channel: there is no per-pack mask flag, and
none is planned.

**Absent masks stay readable**: a pack built before MP10a existed, or a level
the builder skipped, simply has no `.wmask` file, and the reader falls back to
the polygon path exactly as before. `make-terrain` packages a maskless tree the
same as it always did. What changed (AER-2287) is the *publish* side: an
edition meant to carry masks is built with `make-terrain --require-wmask`,
which refuses to upload a pack in which any mip (`.mip/<L>/`, L >= 1) or
mosaic `.hgt` lacks its `.wmask` sibling. Native L0 tiles are not masked, so
they are not checked.

**Size:** ≈ 135 KB per native tile across levels 1–6 (**≈ +0.5 %** of pack
size) — masks are mostly zeros and DEFLATE well. Mosaic masks: ≈ 22 MB (L4),
5.5 MB (L5), 1.4 MB (L6).

**Build order:** the cloud pipeline's `entrypoint.sh` runs the mask build as
step 2b, after the mip pyramid (step 1) and the mosaic stitch (step 2) — the
mask builder needs both grids already on disk. Its `water.sqlite` comes from
the published `water-na` pack (the pack file *is* the sqlite), fetched in step
0 by `packtool fetch-pack water-na --dest <cache>`, which verifies the
manifest signature, selects the current edition, and checks the sha256 (a
matching cached copy is reused). The step is **required**: a missing tool or
a failed build fails the run, and both pack steps pass `--require-wmask`.
It used to be best-effort, and that let a run with no `water_db` argument
publish a full, signed, maskless edition (AER-2287).

The mask build always covers the whole tile tree, even when `REGIONS` limits
which packs are built: `build_water_masks.py`'s closing `pack_check` scans
every tile and ignores `--only`. Existing masks are skipped, so only the first
run pays for the full continent.

**Notify QA before the first `.wmask`-carrying publish, dev origin first, and
tell Elon too at the production hop.** The mask is a new,
independently-rasterized coastline representation, not a copy of
`water.sqlite` — see [water.md](water.md#before-you-publish--notify-qa-aer-854)
for the trigger this fires, the dev-origin-first promotion, and what to tell
QA and Elon.

## Build + upload (workstation)

Requirements on the build host: the HGT tile tree, this package
(`pip install`), `boto3`, the R2 credentials (env), and the signing secret.

```bash
# 1. Build the mip pyramid INTO the HGT tree (once per edition). Parallel by
#    default (--jobs = all CPU cores); idempotent (skips built tiles). All-NA
#    is ~5 h single-core but ~tens of minutes on a many-core box, so this is
#    the step to run on a fat cloud instance. The coarse .mip/<L>/ tiles then
#    ride along in each region pack automatically.
python /path/to/pyEfis/tools/build_terrain_mips.py /path/to/glo30hgt   # -j N to cap workers

# 2. Stitch the coarse mosaic from the mip tree (fast; once per edition).
python /path/to/pyEfis/tools/build_terrain_mosaic.py /path/to/glo30hgt --levels 4 5 6

# 3. Build + upload region packs (native + pyramid), then the national mosaic
#    pack. The regions build -j at a time (default: one per core, bounded by
#    scratch space); each pack is gated and uploaded on its own, one manifest
#    write per pack, as it finishes:
R2_ENDPOINT=https://<acct>.r2.cloudflarestorage.com \
R2_ACCESS_KEY_ID=... R2_SECRET_ACCESS_KEY=... \
packtool make-terrain /path/to/glo30hgt \
    --edition 2024ed --only us-west us-central us-east \
    --url-base https://navdata.aerocommons.org/packs \
    --upload --bucket makerplane-data --sec keys/minisign.sec
# ... then once, the whole-extent mosaic pack (all regions share it):
packtool make-terrain /path/to/glo30hgt --edition 2024ed --mosaic \
    --url-base https://navdata.aerocommons.org/packs \
    --upload --bucket makerplane-data --sec keys/minisign.sec
```

In practice all of the above runs unattended in the **cloud container**
(`packtools/cloud/`, `entrypoint.sh` — water.sqlite fetch → mips → mosaic → water masks
(required, § Water mask) → region packs → mosaic pack → verify); the manual commands are
the same steps for a workstation.

**Which host.** Stage runs and publishes run on **build01** (Proxmox VM 103,
`10.110.10.40`), which NFS-mounts the NAS tile tree at the QNAP's own path and
runs the same compose file from `/opt/terrain/cloud`. It builds a pack about
2.2x faster than the QNAP, and a full publish took 4 h 32 min there with serial
packs. With parallel region packs (TERRPAR1) a full stage run took 189.5 min
against about 297 min serial (`packtools/cloud/README.md`, § Parallel region
packs on build01). The QNAP's
Container Station is the fallback. The two hosts must run the same image, each
keeps its own `.env`, and only one terrain or retro job may run across **both**
hosts at a time, because the cloud lock does not cross hosts. The mount, the
image sync, `.env` and the cross-host check are in `packtools/cloud/README.md`,
§ Build hosts.

Each region pack is built, then gated, uploaded to R2 and **upserted**
into the existing manifest (preserving navdata), re-signing: one manifest
write per pack, so each region commits independently. The builds run in
parallel (`-j`, TERRPAR1); the gate and the writes take one pack at a time,
because each manifest write is a read-modify-write (MANIFEST1). A region that
fails to build or is refused does not stop the others, and a re-run skips the
regions already published at that edition.

Notes:
- Packs now ship **DEFLATE-compressed** by default (~50 % smaller on R2 and the
  wire, at the cost of build CPU + a one-time Pi decompress on pull). Pass
  `--no-compress` to store uncompressed (faster build, larger files) if a
  specific run wants it. See § Compression & data footprint for the numbers.
- Run on a workstation that holds the GLO-30 tree — **not** the EFIS device.
- Don't run the daily navdata pipeline and a terrain upload at the same
  time; both rewrite the manifest. Start a publish after that day's
  scheduled `cyclical.yml` run has finished; it fires hours after its cron.
- Don't run two terrain or retro jobs at once on build01 and the QNAP. Each
  host's `flock` excludes only its own jobs (`packtools/cloud/README.md`,
  § One job at a time, across both hosts).

### Adding tiles to the tree (a region grew, AER-4706)

A wider bbox in `regions.yaml` does not reach the packs until the GLO-30
tree has the new tiles. The tree is a one-time fetch; nothing refetches it.
After a region change, rerun `scripts/make_glo30_tiles.py` (the expected
list), then fetch and convert exactly what the tree lacks. The list's
`# regions:` header records the bboxes it was built from: until it is rerun,
`tests/test_glo30_tiles.py` fails in CI and `--check-tree` exits 2 (AER-5175).

```bash
python scripts/make_glo30_tiles.py --check-tree /path/to/glo30hgt > missing.txt   # exit 1 = gaps
# fetch exactly those tiles (AER-4710 used fetch_glo30.fetch_one on the list), then:
python /path/to/pyEfis/tools/convert_glo30.py --src /path/to/glo30 --dest /path/to/glo30hgt \
    --tiles $(cut -d' ' -f1 missing.txt)
python scripts/make_glo30_tiles.py --check-tree /path/to/glo30hgt                 # expect exit 0
```

- **Don't fetch by bounding box.** `--fetch-window` is one box around every
  region and covers land outside all of them. On 2026-11-03 it counted 185
  tiles when the tree lacked 89. 93 of the extras were N07-N13 east of W077
  (Colombia, Venezuela, the Guianas). A `convert_glo30.py` run without
  `--tiles` converts everything in the raw directory, and the whole-extent
  mosaic then grows to cover those extra tiles.
- **Seam at the old edge.** A tile converted while its south or east
  neighbour was missing takes its edge row from the fallback, not from the
  neighbour. After N07-N13 were added, the existing N14 tiles above them
  keep a one-sample (about 30 m) seam until they are reconverted. That
  seam is cosmetic; reconverting fixes it but changes those tiles too.
- **Move the mosaic masks aside before the next build.** The mosaic is
  restitched on every run, and its extent comes from the tiles present, so
  new edge tiles change its `rows`/`cols`/`lat_n`/`lon_w`. The mask build
  skips a `.mip/mosaic/L<n>.wmask` that already exists, so the old masks
  would be kept. The size check in `build_water_masks.py` then fails the run,
  or, if the size happens to match, the mask sits offset from the terrain.
  Moving the three `L4`-`L6` masks out of the tree rebuilds just those masks,
  so `FORCE_WMASK=1` is not needed. Per-tile mips and masks for the new tiles
  are built because they are missing.
- **The next edition is not mask-only.** New tiles add members to the region
  packs and widen the mosaic, so wmask-diff's member-set check fails on
  those packs for that known reason. In the stage summary, check that the
  added members are exactly the new tiles and that nothing else changed.

### Mask-only re-edition: stage, verify, then publish (AER-4595)

When only the water masks change (a mask-builder fix such as AER-4594's
union-of-polygons), elevation stays the same and every `.wmask` is rebuilt.
A published `(id, cycle)` is immutable, and a same-cycle re-issue never
reaches devices (AER-3325), so this always takes a **new edition id**
(`2024edr1` -> `2024edr2`). It is two container runs on the same tree:

```bash
# 1. Stage: rebuild every mask, build every pack, upload and sign nothing.
#    No R2 or signing secret is read (they are unset even if .env has them).
STAGE_ONLY=1 FORCE_WMASK=1 EDITION=2024edr2 PREV_EDITION=2024edr1 docker compose up
#    -> $PACK_OUT/packs/terrain-*-2024edr2.pack (kept), and per pack
#       $PACK_OUT/stage-2024edr2-<id>.txt: sha256, the wmask-diff against the
#       published 2024edr1 pack, and the publish-gate preview (packtool report).
#    $PACK_OUT/stage-2024edr2-summary.txt has one PASS/FAIL line per pack.

# 2. Publish (only after approval): same EDITION, no FORCE_WMASK. The masks
#    are already rebuilt, so the run skips them and packs what was verified.
EDITION=2024edr2 docker compose up
```

`packtool wmask-diff STAGED --against PUBLISHED` (file or URL; a URL is read
by HTTP Range, a region takes about 25 s) fails if any member other than a
`.wmask` changed (CRC-32 and size from the two central directories), if the
member sets differ, or if a mask has the wrong byte length. It reports posts
gained and lost per level. The union fix alone can only gain water, so lost
posts mean the water source moved since the old edition (the mask rasterizes
whichever `water-na` is current); `--max-lost` makes that a gate.
`--border TILE:LEVEL:EDGES` asserts posts on named edges are all water;
stage mode runs `WMASK_BORDERS` (default `us-central=N27W097:5:SE`, the tile
of QA's AER-4594 repro). Against the published `2024edr1` that check fails
with S 0/113 and E 0/113, which is the defect this re-edition fixes.

FORCE_WMASK is refused without STAGE_ONLY, so rebuilt masks are always seen
before they ship. A forced run that is interrupted leaves old and new masks
mixed: re-run it forced. Pack zips stamp `pack_meta.json` with the build
time, so the publish run's sha256 differs from the staged one; after the
publish, `packtool wmask-diff <published URL> --against <staged pack>`
should show 0 masks changed and identical members.

The stage preview reads the same `build-notes-$EDITION.txt` as the publish
run. QA's notification (above, § Water mask) is due before step 2.

North-America regions (see `packtools/regions.yaml`): `us-west`,
`us-central`, `us-east`, `us-south`, `alaska`, `canada-west`, `canada-east`,
`mexico-central-america`. (`conus` is the navdata grouping; skip it for
terrain — the `us-*` regions cover it.)

## Consume on a prototype / Pi

1. **Opt into the region(s)** in `~/.makerplane/pyefis/data.yaml`:
   ```yaml
   base_url: https://navdata.aerocommons.org
   root: /data/makerplane-data      # on the M.2, not the SD card
   regions: [us-west]               # bulk packs are opt-in by region
   ```
   (Core navdata — airports/obstacles — is tracked automatically; terrain is
   opt-in by region because it's large.)

2. **Pull it:** `pyefis-data update` downloads the region pack(s) from R2,
   verifies sha256 against the signed manifest, and unzips into
   `<root>/terrain/tiles/` (regions union into one tree;
   `terrain/tiles/.regions.json` records what's installed). USB import works
   the same way (`pyefis-data import <dir>`).

   Beside the tiles, three records are installed. Each is rewritten atomically
   with the tree it describes:
   - `.regions.json`: region -> edition. This is the plain contract other
     code reads.
   - `.region_tiles.json`: region -> the tile files that region contributed.
     The updater uses it to remove a deselected region's tiles.
   - `.region_ocean.json`: region -> the native tile paths (`N35/N35W125.hgt`,
     the same form as `.region_tiles.json`) that the region's build found to
     be open ocean. Installing a region writes its entry from the pack's
     `ocean_tiles`, and a new edition replaces it. An edition without the
     field drops the entry, so a stale list never outlives its edition.
     Removing the region removes the entry.

   **Reading it (GLIDE3's sampler is the first reader).** For a native tile
   path:
   1. If the file exists, use it.
   2. Otherwise, if the path is in any region's `.region_ocean.json` list, it
      is ocean: height 0 m.
   3. Otherwise it is **unknown**, never 0 m. This covers a tile outside every
      installed region, a region whose pack carried no list, and a tile
      Copernicus publishes that the pack lacks.

   The list covers native (L0) tiles only; the `.mip/` levels are not listed.
   A missing or unreadable `.region_ocean.json` means "no ocean claim", so
   every absent tile is unknown.

3. **Point the SVS at it** — in the `virtual_vfr`/SVS instrument options:
   ```yaml
   tile_path: /data/makerplane-data/terrain/tiles
   ```
   The SVS reads HGT tiles from this directory (1201 SRTM3 or 3601 GLO-30,
   resolution inferred from file size). Once the regions you fly are pulled,
   this has the same coverage as a hand-managed HGT tree — now kept current
   by the data manager.

## Storage

GLO-30 NA ≈ 91 GB (uncompressed) per edition in R2 (≈ $1.4/mo storage, $0
egress). On a Pi, terrain belongs on the M.2 (`/data`), not the SD card.
SD-card / small deployments pull only their flying-area regions.

## Compression & data footprint (design note)

Terrain packs now ship **DEFLATE-compressed** (`ZIP_DEFLATED`, the `make-terrain`
default; the cloud pipeline dropped its old `--no-compress`). Footprint matters
for consumers on slow or metered links, and for parity with commercial systems:
Garmin's terrain database is far smaller than ours — coarser tiles plus
compression, a deliberate trade of detail for size that still yields acceptable
results. Halving the download (~120 GB → ~60 GB all-NA) is worth the build CPU +
one-time Pi decompress; R2 storage stays cheap either way (~$1.40/mo, zero
egress). Pass `--no-compress` for a one-off uncompressed build if ever needed.

Measured DEFLATE-6 on real GLO-30 tiles from this tree:

| terrain | native | compressed | saved |
|---|---:|---:|---:|
| coastal / mixed (N34W080) | 25.9 MB | 7.4 MB | 71 % |
| Appalachian (N34W083) | 25.9 MB | 9.2 MB | 65 % |
| Rockies, rugged (N39W106) | 25.9 MB | 14.3 MB | 45 % |
| mip pyramid (per tile) | 8.65 MB | 2.78 MB | 68 % |

Blended NA ≈ **~50 % smaller** (~120 GB → ~60 GB per edition; ruggedness drives
the spread — flat coast squashes hard, mountains resist). **Decision (2026-07):
option (a) shipped** — packs are compressed by default. Two further footprint
levers remain open if a public release wants them: (b) compress only
large/rugged regions; (c) a coarser native base — decimate GLO-30 to a smaller
level-0 (closer to Garmin's approach: smaller *and* faster to render, at a
bounded detail cost) while keeping the pyramid on top.
