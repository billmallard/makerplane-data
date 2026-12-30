# FAA d-TPP approach plates (PA11)

<!-- SPDX-License-Identifier: CC-BY-4.0 -->

How the FAA's d-TPP approach-plate PDFs get from the AeroNav server into
per-region signed packs, via the same pipeline as every other pack kind.
Answers `billmallard/makerplane-data#87` (PA11 of the procedures & airways
epic, `makerplane/briefs/procedures_and_airways_plan.md` §5) -- built on
PA10's decision brief (`docs/dtpp_plates_spike.md`), which Bill ruled on
2026-09-20. Read that document first; this one covers what PA10 explicitly
left to PA11 (§6): the build, the georeferencing derivation proven
end-to-end (not just designed), and what is genuinely not there yet.

**Status: built, gated, and wired to publish every cycle (PLATEPUB1,
`billmallard/makerplane-data#510`); not yet published.** `plates` is in
`packtools/packmeta.py`'s `KIND_RECORDS` with a publish gate of its own
(below), the device updater installs it (see "On the device"), and
`.github/workflows/plates.yml` builds and publishes each AIRAC cycle on a
schedule. The schedule only runs from `main`, and it only carries on a region
a person has published once, so nothing reaches the live manifest until the
kind and its gate are promoted to `main` and the first publish of each region
is dispatched by hand (CLAUDE.md "Deploy / publish notes").

## Pack format

One sqlite pack per `regions.yaml` region (`plates-us-west`,
`plates-us-east`, ...), like navdata/water/obstacles -- not the zip
container terrain/highways use. Three tables:

- **`plate_files`** -- every distinct PDF this region references, exactly
  once (`pdf_name` primary key, sha256, size, raw bytes as a BLOB). A
  shared regional booklet (see below) lands here once no matter how many
  airports reference it.
- **`plates`** -- one row per d-TPP catalog record (airport, chart type,
  chart name, amendment number/date, `pdf_name`); several rows can point at
  the same `plate_files` entry.
- **`plate_georef`** -- one row per PDF this build *attempted* to
  georeference (IAP charts only this pass -- see below), whether or not the
  attempt succeeded. `status` is one of `ok` / `insufficient_control_points`
  / `degenerate`; `ok` carries a measured `residual_nm` and the fitted
  transform. A PDF with **no** row here was never attempted (a different
  chart type this pass doesn't try, or georeferencing was skipped entirely
  for the whole build) -- that is a distinct, visible state from "attempted
  and failed."

Distinct-file storage (each PDF once, referenced by many `plates` rows) is
what actually delivers PA10's ~4.7 GB/cycle national measurement (§1.1,
§1.2's "distinct-file basis"): d-TPP is not one-PDF-per-airport. `MIN`
(takeoff/alternate minimums) in particular ships as ~74 shared regional
booklets covering up to ~200 airports each; a naive per-airport bundle
would duplicate those into every airport's package and inflate total bytes
toward PA10's "duplicated-basis upper bound" instead. `tests/test_dtpp.py`
and `tests/test_build_plates.py` pin this with two real examples pulled
live from cycle 2609: `AKTO.PDF` (shared by ADK/EIL) and `AKRAD.PDF`
(shared by EDF/FBK).

## Georeferencing -- proven end to end, with an honest result

PA10 designed the method (`docs/dtpp_plates_spike.md` §2) but explicitly
did not prove it end-to-end (§6: "No end-to-end georeferencing transform
was computed or validated against ground truth"). This pass does: fit a 2D
similarity transform (uniform scale + rotation + translation) from a
procedure's CIFP-parsed fix coordinates (PA1's already-built `procedures`
pack) to the same fix idents' text-layer positions on the plate's own PDF
page, hold at least one match back as an independent check, and measure the
reprojection error in nautical miles (`packtools/build/georef.py`).

**The real, measured result, not a synthetic one:** run against the live
ADK/PADK "ILS Y OR LOC Y RWY 23" plate (`01244IYLY23.PDF`, cycle 2609) and
its own real CIFP fix coordinates, only 2 of the 7 plan-view-relevant fixes
(`SALSE`, `LONOK`) print exactly once on the page -- `GIDKE` prints 3
times, `TICCU` 4, `GUISE` and `COMAT` twice each (plan view + profile +
missed-approach text block, confirmed by direct inspection, matching PA10's
"Label ambiguity" finding). This derivation deliberately uses **only**
unambiguous (single-occurrence) fixes, for both the fit and the held-out
check -- disambiguating a repeat by which occurrence best agrees with the
very transform being validated is circular, not independent verification.
2 unambiguous points is enough to fit a transform but not to also hold one
back, so **this real plate ships with no geo tag** under this pass's
method. `tests/test_georef.py` and `tests/test_build_plates.py` pin this
exact outcome as a regression, not a TODO.

This is the common case today, not a rare edge case -- most IAP plates
likely have too few unambiguous fixes to clear the bar (2 to fit + >=1
independent check = 3 minimum). **What is not attempted this pass:**
page-region clustering (using the plan-view's spatial boundaries, or the
plate's own vector graphics/symbols, to pick the plan-view occurrence of a
repeated fix ident) -- PA10 flagged this as needed and it is real future
work, not started here. Doing meaningfully better than "ships with no geo
tag most of the time" needs that clustering; this pass proves the pipe
works and ships the honest, conservative result rather than a method that
would look better on paper by disambiguating against itself.

Guardrail 5 ("no ownship on a plate that has not been georeferenced to a
measured error budget") is satisfied by construction: a plate either has a
`plate_georef` row with `status='ok'` and a real `residual_nm`, or it has
no usable geo tag at all. There is no third state where a transform exists
without a measured residual to gate on.

Georeferencing is attempted for `chart_code == "IAP"` records only --
those are what ownship gates on, they are one-PDF-per-procedure (unlike the
shared MIN/STR/HOT/LAH booklets, which are also multi-page-per-airport in
ways this pass has no page-to-airport mapping for), and the control-fix
pool is the *whole airport's* CIFP-known fix vocabulary (every fix any
procedure at that airport references, not just the one procedure the plate
depicts) -- deliberately, since matching a d-TPP `chart_name` string
("ILS Y OR LOC Y RWY 23") against a CIFP procedure ident ("I23-Y") is its
own unsolved matching problem this pass sidesteps entirely by not needing
the answer.

## A real regions.yaml gap, found along the way

Region assignment reuses OurAirports (already a source in this repo,
`packtools/ourairports.py`) joined against `regions.yaml` bboxes -- the
same method PA10 measured region sizes with (§1.3). Doing that join for
real surfaced a genuine gap: **Adak Island (PADK)**, a real FAA airport
with real d-TPP plates (the same one this document's georeferencing
example uses), sits at `-176.676°` longitude -- west of the `alaska`
region's `lon_min` of `-170`. It matches **no** plate region today,
alongside the 268 Canada/Mexico/Caribbean airports PA10 already flagged as
out of scope (§6) -- except Adak is a US airport, not a foreign-coverage
question. `tests/test_make_plates.py`'s
`test_airport_region_map_real_adak_falls_outside_the_alaska_region` pinned
this with Adak's real coordinates (this pass deliberately left the gap
unpatched; AER-1990 later widened `alaska` and replaced that pin with
`test_airport_region_map_real_adak_now_maps_to_alaska`).

Not fixed here: `regions.yaml` is shared by terrain and water, so widening
the `alaska` bbox is a bigger cross-cutting call than this pass should make
unilaterally -- flagging it as a finding for the board, not a silent patch.
See `docs/aer-1990-alaska-region-gap.md` for the measurement and fix.

## Publishing every cycle (PLATEPUB1)

`.github/workflows/plates.yml` runs twice a week (Monday and Thursday, 10:40
UTC) from `main`, in the `signing` Environment:

1. **Plan.** Work out the next AIRAC cycle and ask the FAA for its d-TPP
   metafile. The FAA posts a cycle about three weeks before it takes effect
   (2701, effective 2027-01-21, was up on 2026-12-29), so the first run after
   it posts is two weeks or more early, and a failed run has more tries
   before the date. Not posted yet: the run does nothing.
2. **Build, gate, publish**, one job per region. `packtool make-plates
   --edition next --region R --upload --only-listed` skips a region the live
   manifest already lists at that cycle, so every run after the cycle is out
   does nothing. `--only-listed` skips a region the manifest has never listed:
   **the first publish of a region is a dispatch** (`publish: true`, from
   `main`), which is the approval step the other bulk packs take. After that
   the schedule carries it on.
3. **Prune** (`packtool plates-prune`, below), then the GitHub Release (TV8)
   and the build provenance (TV10), as `charts.yml` does.

A dispatch with `publish` off is a **test build**: never in the `signing`
Environment, signed with a key made for that job, uploaded under
`test-fixtures/plates/<cycle>/<region>/` beside `plates-test-catalog.json` and
the `minisign.pub` that verifies it. It never touches `manifest.json`.

To undo one region: `manifest-admin.yml` `retract`, id `plates-<region>`,
cycle the AIRAC cycle (`2701`).

### The publish gate

Every region pack gets its `pack-report/1` record before it is signed
(`packtools/gate.py`). Beside the common and SQLite checks, the plates
catalogue is:

| Check | Blocking | What it refuses |
|---|---|---|
| `PLT-001` | yes | a chart record whose PDF is not stored; a stored PDF no record names; a stored PDF whose bytes are not a PDF, or are not the length and sha256 its row records; a pack with no records |
| `PLT-002` | yes | a region whose chart records move more than 5% either way against its previous edition (first edition exempt). Provisional: set from the FAA's own 2613 -> 2701 change (24,012 -> 24,010 records nationally, 100 added, changed or withdrawn), not yet from published packs |
| `ACC-001` | yes | the device cannot use the pack. The probe installs it as the device does (`plates/<pack id>/current/plates.sqlite`), opens the directory with pyEfis's `flightplan.plates.PlateIndex`, and for two approaches per region looks the plate up by its CIFP ident with `plate_for_approach`, the CHARTS key's own call, then draws page 1 with the viewer's `PlateRenderer` (Qt PDF) and counts the ink, and finds the airport diagram. us-east's approaches are KTRI RNAV (GPS) RWY 09 (`R09`) and KATL ILS OR LOC RWY 08L (`device_probe.PLATE_APPROACHES`) |

"The pack opens and registers" in the item is read as: pyEfis's own plate
reader opens it and answers for the region's airports. Georeferencing (does a
plate register to the ground) is out of scope, and the published build does
not run it: `plate_georef` ships empty, declared so for `ROW-001`.

`ROW-002` (any table moving more than 10%) is a warn. The scheduled run has
no build notes, so a warn refuses its publish; a person who has looked at it
dispatches with `notes`.

### Regions, size and download time

The plates regions are the five US `regions.yaml` regions the terrain, water
and chart packs use, so a pilot picks the same region for all of them.
Measured on cycle 2701 (2026-12-29): the chart records per region from the
metafile, joined to OurAirports, and each distinct PDF's size from the FAA's
own `Content-Length`. The sweep was stopped by the FAA's CDN at 11,260 of
16,382 PDFs (69%), so each size is the region's measured mean PDF size times
its PDF count:

| Region | Chart records | Distinct PDFs | Pack, estimated | PDFs measured |
|---|---:|---:|---:|---:|
| us-west | 5,114 | 3,684 | 0.95 GB | 72% |
| us-central | 7,254 | 4,892 | 1.09 GB | 59% |
| us-east | 10,706 | 7,139 | 1.65 GB | 74% |
| us-south | 9,072 | 6,069 | 1.35 GB | 64% |
| alaska | 863 | 594 | 0.15 GB | 52% |

The national d-TPP is about 3.9 GB of distinct PDFs (mean 235 KB). The
regions overlap by design, so they sum to more (4.6 GB). PA10's 2.33 GB for
us-east was an upper bound that counted a shared booklet once per airport.

On a device, the largest region is about 1.7 GB, and for a few days each
cycle the next cycle is staged beside the current one, so plan on 3.3 GB for
us-east. A download of 1.7 GB takes about 23 minutes at 10 Mbit/s and 5
minutes at 50 Mbit/s, every 28 days.

**Smaller regions are not worth it.** Splitting us-east in two would halve
that, at the cost of a plates-only region set that no longer matches the
terrain and chart regions a pilot already picked. The real waste is
elsewhere: about 100 of 24,000 charts change a cycle, so a device downloads
1.7 GB for under 25 MB of changed charts (100 at the 235 KB mean,
nationally). A per-cycle delta (fetch only the PDFs whose sha256 changed) is
the lever, and it is a format change, so it is drafted as its own item
(`PLATEDELTA1` in the workspace backlog).

The table above also measured a gap: 3,390 of 2701's records (14%) matched no
region, because OurAirports files thousands of small US fields under another
ident than the metafile does (Albany TX is `KT23` there, `T23` here).
`airport_region_map` now also matches a US airport's FAA local code and GPS
code, which places 3,006 of them. The 384 left are Hawaii (191), Guam and the
Pacific territories (118), Puerto Rico (51), the US Virgin Islands (15), and
9 others, which no region covers (`docs/regions_alaska_hawaii_gap.md`).

### Storage

`packtool plates-prune`, the last step of every publish run, removes each
plates entry that has expired from the live manifest and re-signs it, then
deletes that pack from the bucket. Each region's two newest cycles are never
removed, and nothing in effect or not yet in effect is ever removed, expired
or not. The pack object goes only after the manifest naming it has been
replaced, so no signed manifest lists a pack the bucket no longer serves. The
test records under `reports/` stay. The bucket holds at most two cycles of
plates, about 9 GB, instead of growing by about 4.6 GB every 28 days.

## Build by hand

```bash
pip install -e .[plates,build]

# A test build of one region: nothing is published; --sign-test signs a
# catalog with a throwaway key, --upload-test puts it under test-fixtures/.
packtool make-plates --edition next --region us-east --sign-test \
    --report work/plates-report.json

# The publish path plates.yml runs (the production key, R2_* env, and a
# pyEfis checkout for ACC-001 with PyQt6):
PYEFIS_SRC_DIR=~/pyEfis/src QT_QPA_PLATFORM=offscreen \
    packtool make-plates --edition next --region us-east --upload

# The georeferencing attempt (PA11) needs a procedures pack; it is never
# part of a publish (--upload refuses --procedures-db).
packtool make-plates --cycle 2609 --effective 2026-09-03 --expires 2026-10-01 \
    --procedures-db work/packs/procedures-conus-2609.pack --work work/plates --out work
```

`--edition` picks the cycle in effect today (`current`, the default) or the
next one; `--cycle` with `--effective` and `--expires` names one. `-j` sets how
many PDFs are fetched at once (4). Keep it low: the FAA's CDN refused every
request from one address (a 403, metafile included) after about 11,000
requests at 16 at once. A PDF that fails is tried three times in all, 10 and 20
seconds apart, and then the build fails. Every fetch step (the metafile, each
PDF) is skip-if-present, so a resumed run never fetches again what is on disk.

## On the device

`pyefis_data` installs a plates pack like every other signed sqlite pack:
the manifest signature is verified, then the pack's sha256 against it, and
only then is the file moved into place and the `current` symlink flipped.
Plates are a bulk kind, so nothing installs until the pilot opts into a
region (`regions:` in `data.yaml`, or the on-device picker). A region pack
is up to about 1.7 GB ("Regions, size and download time" above). Several
regions can be installed at once, so each pack gets its own directory, the
way `airports` providers do:

```
<data root>/plates/plates-us-west/current/plates.sqlite
<data root>/plates/plates-us-east/current/plates.sqlite
```

`current` is a symlink to the installed cycle's directory. The pre-published
next cycle is staged beside it before it takes effect:

```
<data root>/plates/plates-us-west/2606/plates.sqlite    <- current points here
<data root>/plates/plates-us-west/2607/plates.sqlite    <- staged, not yet effective
```

Each region shows on the Data Status screen and in `status.json` as an
"Approach Plates" row with its cycle and effective window, like the other
cyclical kinds.

### Turning plates on (for a builder)

1. **Pick a region.** On the Data Status screen's pack picker, or in
   `data.yaml`, add the region (`regions: [us-east]`), or the pack id
   (`plates-us-east`) under `packs:`. Plates are a bulk kind, so nothing
   downloads until you do. The next pull installs the region, and every
   cycle after it.
2. **Point the Flight Plan instrument at the plates.** In the panel editor,
   set the Flight Plan instrument's `plates_path` to
   `/data/makerplane-data/plates` (the standard image's data root). That
   loads every region you install. Left blank, it hides the CHARTS key.
3. **Load an approach and press CHARTS** on the Flight Plan page. It opens
   that approach's plate; for an approach it cannot match to one chart it
   lists the airport's charts.

The editor does not offer that folder as the default yet: the default comes
from pyEfis's widget schema, so it is drafted for pyEfis (`PLATEPATH1` in
the workspace backlog).

For pyEfis's Charts page, set `plates_path` to the `plates/` directory
(`/data/makerplane-data/plates` on the standard image) to load every
installed region, or to a single `.../current/plates.sqlite` for one.
Whoever reads the directory must open only `*/current/plates.sqlite`. A
recursive search for any `.sqlite` also finds the cycle directory that
`current` points at, which opens the same pack twice. It also finds the
staged next cycle, whose plates are not yet effective.

## What is explicitly still open (not this pass)

- **Page-region clustering** for the ambiguous-fix case above -- the single
  biggest lever on how often a plate actually gets a geo tag.
- **Delta updates** (`PLATEDELTA1`): a device downloads the whole region
  every cycle for the few dozen charts that changed.
- **Canada/Mexico/Caribbean coverage** -- out of scope per PA10 §6, and
  Adak Island (above) -- a real US gap in `regions.yaml`, not a foreign-
  coverage question.
- **PA12 (the plate viewer)** -- single-page vector-PDF rendering plus an
  ownship overlay gated per-plate on `plate_georef.status == 'ok'` and
  `residual_nm` clearing whatever budget PA12 sets; this pass supplies the
  measured number, not the budget or the renderer.
