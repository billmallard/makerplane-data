# Building and Publishing Packs

This page is for contributors and anyone who wants to know how a pack gets from
its upstream source to the catalog. Every path into the catalog runs the same
checks and signs with the same key, whether it starts on a schedule, by hand in
GitHub Actions, or on a workstation.

```
  upstream data          FAA NASR, CIFP, DOF; USGS 3DEP; Copernicus; OpenStreetMap; OurAirports
       |  fetch
       v
  schema guard           the FAA download still has the format the builder expects
       |  build (pyEfis's build tools, or this repo's)
       v
  pack_meta              the pack's own header is written into it
       |
       v
  publish gate           the pack's test record is built and judged
       |  accepted                               refused
       v                                         v
  upload record + pack                    record kept under reports/rejected/,
  add entries, sign manifest               nothing published
```

## Where builds run

| Workflow | When | Builds |
|---|---|---|
| [`cyclical.yml`](https://github.com/billmallard/makerplane-data/blob/dev/.github/workflows/cyclical.yml) | Daily at 09:20 UTC, or by hand | `airports-conus`, `navaids-conus`, `obstacles-conus`, `procedures-conus`, `airspace-conus` |
| [`roads.yml`](https://github.com/billmallard/makerplane-data/blob/dev/.github/workflows/roads.yml) | By hand | `highways-conus`, from Geofabrik state extracts. `publish: false` builds and reports without publishing |
| [`water.yml`](https://github.com/billmallard/makerplane-data/blob/dev/.github/workflows/water.yml) | By hand | Water packs. Small scopes build on the runner; the full `water-na` is a staged publish (below) |
| On a workstation | By hand | Terrain, with `packtool make-terrain`, which is too large for a hosted runner |
| [`plates.yml`](https://github.com/billmallard/makerplane-data/blob/dev/.github/workflows/plates.yml) | Mondays and Thursdays at 10:40 UTC from `main`, or by hand | The approach plate packs, one job per region: each AIRAC cycle as soon as the FAA posts it, then the expired cycles pruned. The schedule carries on only a region published once by hand (below) |
| [`charts.yml`](https://github.com/billmallard/makerplane-data/blob/dev/.github/workflows/charts.yml) | By hand | The VFR chart packs, one job per region: test builds by default, published only with `publish` and only from `main` (below) |
| [`site.yml`](https://github.com/billmallard/makerplane-data/blob/dev/.github/workflows/site.yml) | Nightly at 11:20 UTC, and on a push to `main` | The website: static pages, report pages, format pages, and the nightly status overlay |
| [`impact.yml`](https://github.com/billmallard/makerplane-data/blob/dev/.github/workflows/impact.yml) | On a pull request that touches a builder | Nothing published; posts a data-impact comment (below) |
| [`report-audit.yml`](https://github.com/billmallard/makerplane-data/blob/dev/.github/workflows/report-audit.yml) | Mondays at 10:41 UTC, or by hand | Nothing published; re-checks every live pack against its test record ([[Pack Reports and Testing]]) |
| [`manifest-admin.yml`](https://github.com/billmallard/makerplane-data/blob/dev/.github/workflows/manifest-admin.yml) | By hand | Retracting an edition, or filling licence fields on old entries |
| [`advisories.yml`](https://github.com/billmallard/makerplane-data/blob/dev/.github/workflows/advisories.yml) | By hand, from `main` only | Signs and publishes the safety advisory feed |

The workflows run on GitHub-hosted runners. The FAA build tools
(`build_airport_db.py`, `build_navaid_db.py`, `build_obstacle_db.py`, and the
roads and water fetchers) live in pyEfis's `tools/` folder. The workflows check
out pyEfis and call them by path; they are not copied into this repository
([`packtools/build/`](https://github.com/billmallard/makerplane-data/tree/dev/packtools/build)).
A pack built by them records the pyEfis commit in `pack_meta.pyefis_commit`.

The airports build adds one step of its own after pyEfis's
`build_airport_db.py`: a `runway_profiles` table, the surface height along
each runway with two surveyed ends, sampled from USGS 3DEP elevation and
anchored to the two NASR end elevations. A runway 3DEP cannot be trusted for
gets no row, and pyEfis draws it as the straight line between its ends. The
schema guard's floor on that table (3,100 rows, about half of what a normal
cycle gets) refuses a build where the profiles are missing, so a 3DEP outage
cannot ship a pack of straight lines
([`packtools/runway_profile.py`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/runway_profile.py),
[`docs/runway_profiles.md`](https://github.com/billmallard/makerplane-data/blob/dev/docs/runway_profiles.md)).
The step needs the `[profiles]` extra (rasterio). `packtool runway-profiles
DB` runs it on a built `airports.sqlite` and prints how the profiles compare
with NASR's touchdown zone elevations; `--check-only` writes nothing and
compares the table already there, and `--tdz-csv FILE` writes the comparison
per runway end.

## The daily build

`python -m packtools.run_cyclical`
([`packtools/run_cyclical.py`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/run_cyclical.py))
works out the current cycle for each FAA source, and the next one for AIRAC
sources. It builds only editions that are not already in the store and the
catalog, so a normal day does nothing. When the FAA posts the next cycle, the
same run picks it up.

For each edition it fetches, runs the schema guard, builds, embeds `pack_meta`,
and runs the publish gate. Then it prunes the catalog to the two newest editions
of each pack, signs it, and writes it back.

- A source that fails a check ships nothing. Its last published editions keep
  serving, the other sources still publish, and the run ends red.
- A next cycle the FAA has not posted yet is a warning, not a failure.
- The catalog write is compare-and-set: if another publish changed the same
  entries in the meantime, nothing is written and the run says to re-run it.

To see what a day's run would build, with no network, no store and no key:

```bash
python -m packtools.run_cyclical --dry-run
```

When a run publishes something, the workflow also creates a GitHub release
holding each published edition's test record, and a Sigstore build-provenance
attestation for the packs it built
([`docs/provenance.md`](https://github.com/billmallard/makerplane-data/blob/dev/docs/provenance.md)).

## The schema guard

FAA files change format from time to time. Because the builders read columns by
name, a renamed or dropped column would not crash a build; it would produce a
wrong or near-empty pack on a green run. The schema guard
([`packtools/schema_guard.py`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/schema_guard.py))
checks each FAA download before anything is built from it:

1. **Structure.** The download's own structure file matches the committed
   snapshot in
   [`packtools/schemas/`](https://github.com/billmallard/makerplane-data/tree/dev/packtools/schemas).
   Any added, removed, renamed, retyped or widened column fails. The DOF and
   CIFP files ship no structure file, so for them the data itself is read
   against a committed layout (`DOF_structure.csv`, `CIFP_structure.csv`): a
   moved, widened or wrongly formatted field fails.
2. **Required headers.** Every column the builder reads is present.
3. **Vocabulary.** Policed columns hold only known values. For example, an
   airway designation must be one of `AT`, `BF`, `G`, `J`, `PA`, `PR`, `R`,
   `RN`, `V`, `SP`.
4. **Output floors.** The built pack has no empty table, and each table has at
   least its minimum row count.

The guard covers every source the daily build builds: airports, navaids,
obstacles, procedures and airspace. When it fires, that source
publishes nothing until a person reviews the change (usually against the FAA's
notice), refreshes the snapshot, and fixes the builder if needed. The refresh is
the acknowledgement: a format change becomes a reviewed event, not a silent
one. The same four layers appear in every airports and navaids test record as
checks `SG-001` to `SG-004`. For obstacles, procedures and airspace the guard
runs at build time only, and their test records carry no `SG` checks.

## The publish gate

Every path that adds a pack to the catalog passes through the gate
([`packtools/gate.py`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/gate.py)):
the daily build, and `publish()` in
[`packtools/publish.py`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/publish.py),
which `build-pack --upload`, `make-terrain`, `make-plates` and `make-charts --upload` all use.

The gate runs on the exact file about to be uploaded. It finds the previous
edition in the signed catalog, builds the pack's `pack-report/1` test record,
and refuses the pack when:

- a blocking check failed, or did not run for a reason it does not allow;
- a check warned and nobody gave a build note for it;
- a check in the kind's list is missing from the record, or raised an error;
- the record does not describe the bytes being signed;
- the `(id, cycle)` is already published. Published editions never change; a
  rebuild needs a new cycle tag;
- the kind is not yet allowed to publish (`rivers`, `cifp` and `magmodel`).

Before the gate runs, `publish()` reads `packtools/packmeta.py` on `main` and
refuses, with nothing signed, a new pack whose kind `main` does not record
(`pack kind <kind> is not in packmeta.KINDS on main ...`). Devices run the
updater from `main`, so a kind it does not know must reach `main` first.

A refused pack's record is kept under `reports/rejected/`, and the pack is not
published. `make-terrain --upload`, `make-charts --upload` and
`make-plates --upload` gate and publish each region pack on its own (below),
so a refused region does not hold back the rest.
An accepted pack's record goes to `reports/<id>/<cycle>/report.json`, and the
catalog entry is bound to it with `report_url` and `report_sha256`.

A **build note** is how a person accepts a warning: a line keyed
`<pack id>@<cycle>:<CHECK>` with the reason. Notes come only from whoever
starts the build (the `notes` input on the workflows), for that edition. The
scheduled run passes none, so a warning on a scheduled build holds that source
until someone looks.

The checks themselves are on [[Pack Reports and Testing]].

## Golden facts

[`packtools/data/golden_facts.yaml`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/data/golden_facts.yaml)
holds values published elsewhere that a pack must agree with: an airport's
elevation, a runway's length, a navaid's frequency. Each fact cites its source
and a tolerance. Check `GLD-001` looks each one up in the pack. Anyone can add a
fact by pull request; CI checks that the file loads and that every fact cites
an `https` source
([`packtools/golden.py`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/golden.py),
[`docs/golden_facts.md`](https://github.com/billmallard/makerplane-data/blob/dev/docs/golden_facts.md)).

## The device acceptance probe

Check `ACC-001` opens the pack with the device's own reader, in a separate
process with a pyEfis checkout on its path (for `gnss`, a fix-gateway
checkout: fix-gateway's RAIM reader is what reads that pack), and runs a fixed
set of lookups for the kind: five US metro areas (for airspace, the Class B sectors there), a few
navaids and airways, known water bodies, a terrain tile, or for VFR charts
the largest tile of each level and a window drawn over it, or for `gnss` every
almanac satellite and NANU outage. The probe's process gets no signing key or
storage credentials. A pack that the device's reader cannot open fails here, before it
is published
([`packtools/device_probe.py`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/device_probe.py)).

## Data impact on pull requests

A pull request that changes a builder gets a comment showing what the change
does to the data
([`packtools/impact.py`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/impact.py),
[`docs/pr_impact.md`](https://github.com/billmallard/makerplane-data/blob/dev/docs/pr_impact.md)).
It builds a small fixture region twice, with the base branch's builder and the
pull request's, and compares row counts per table and per group (state, airport,
airspace type), and any check whose status moved. A build failure, a table or
group that drops to zero, or a newly failing check is a regression, and the job
fails. It covers `highways`, `procedures` and `airspace` today.

## Building one pack by hand

`packtool build-pack` turns a built SQLite file or zip into a pack: it embeds
`pack_meta`, and with `--upload` it publishes through the gate. It refuses a
file whose container (SQLite, zip or JSON) is not the one the kind uses.

```bash
packtool build-pack water.sqlite --id water-conus --kind water --cycle 2026q4r1 \
  --regions conus --attribution "OpenStreetMap contributors (ODbL); Natural Earth" \
  --license ODbL-1.0 --upload
```

Terrain is built from a tree of HGT tiles, one pack per region. The coarse
mosaic is packaged in a separate run with `--mosaic`. The water masks inside
terrain come from the published water pack, which the build downloads and
checks against the signed catalog first:

```bash
packtool make-terrain HGT_TREE --edition 2024edr4 --upload
packtool make-terrain HGT_TREE --edition 2024edr4 --mosaic --upload
```

The region packs build in parallel. `-j N` (`--jobs`) sets how many build at
once. The default, `0`, means one per core, at most one per region, and no
more than the free space under `--out` holds, counting each build as the size
of the largest region. The largest region builds first. Pack contents do not
depend on `-j`.

With `--upload`, each region pack is gated, uploaded and added to the catalog
on its own as it finishes, one catalog write per pack. A region that fails to
build, or that the gate refuses, does not stop the others; the run names the
failed packs at the end and exits 1. A region already published at that
edition is skipped, so a re-run picks up only what is missing.
`--rm-uploaded` deletes each pack from `--out` once it is published.
`--require-wmask` refuses to upload a pack unless every reduced-level tile in
it has its water mask
([`packtools/cli.py`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/cli.py),
[`packtools/make_terrain.py`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/make_terrain.py)).

The GPS almanac and NANU pack is built in two steps. `packtool make-gnss`
fetches the almanac and NANUs from NAVCEN and writes the JSON document
(default `work/gnss/gnss.json`; `--fixture DIR` replays a recorded copy,
`--record DIR` saves one, `--now` sets the build time). It refuses to write
anything when the almanac or the NANUs fail its checks, and exits 2.
`build-pack --kind gnss` then sets the cycle to the build date and the expiry
14 days later (unless `--cycle` is given), and the attribution and licence.
The daily `cyclical.yml` run does both steps itself and publishes the pack
through the gate (`gnss-global`, one new pack a day); by hand:

```bash
packtool make-gnss --out work/gnss/gnss.json
packtool build-pack work/gnss/gnss.json --id gnss-global --kind gnss --sec keys/minisign.sec
```

The magnetic model pack is built the same way. `packtool make-magmodel` reads
NCEI's World Magnetic Model coefficient zip (fetched from `--url`, by default
WMM2025's, or a local copy with `--zip` and `--retrieved`) and writes the JSON
document (default `work/magmodel/magmodel.json`). It refuses, and exits 2, when
the `.COF` header, the file names and the epoch disagree, or the model misses
any of NCEI's test values. `build-pack --kind magmodel` takes the cycle (the
model's name, such as `WMM2025`) and the currency window (the model's epoch to
its `valid_until`) from the document. It refuses `--upload` for this kind too:

```bash
packtool make-magmodel --out work/magmodel/magmodel.json
packtool build-pack work/magmodel/magmodel.json --id magmodel-wmm --kind magmodel --sec keys/minisign.sec
```

### VFR chart packs

`packtool make-charts` turns one FAA VFR raster edition, the Sectionals and
TACs, into one zip pack per region, `charts-<region>`, of 640 x 640 PNG tiles
([`packtools/make_charts.py`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/make_charts.py),
[`docs/charts.md`](https://github.com/billmallard/makerplane-data/blob/dev/docs/charts.md)).
It needs the `[charts]` extra. Without `--upload` it publishes nothing.

```bash
pip install -e .[charts]
packtool fetch-pack airports-conus --dest work/airports
packtool make-charts --region us-central --airports <the airports pack it printed>
```

| Option | Default | Effect |
|---|---|---|
| `--edition current\|next` | `next` | Which 56-day VFR edition. The FAA posts the next one about 20 days ahead. The cycle is its effective date as `YYMMDD` |
| `--region R` | the five US regions | Repeatable |
| `--charts NAME ...` | every chart the region touches | A smoke build of a few sheets, tagged `<cycle>-partial` |
| `--work DIR`, `--out DIR` | `work/charts`, `work` | Scratch, and where packs go (`OUT/packs`) |
| `-j N` | `0`, one per core | Worker processes |
| `--keep-downloads` | off | Keep each chart's zip and GeoTIFF |
| `--report FILE` | none | Write the build report |
| `--airports PACK` | none | The NASR airports pack for the registration check. Required unless `--skip-registration` |
| `--skip-registration` | off | Build without the registration check; the report says it did not run |
| `--sign-test`, `--upload-test` | off | Sign a test catalog with a throwaway key; upload it with the packs to a test location in the store, never the catalog |
| `--upload` | off | Gate each region pack, upload it and sign it into the live catalog with the production key. Refused with `--sign-test`, `--upload-test`, `--charts` or `--skip-registration`, and without a pyEfis checkout for `ACC-001` (`--pyefis-src`, or `PYEFIS_SRC_DIR`) |
| `--note`, `--notes-file` | none | Build notes for checks that warn (with `--upload`) |
| `--pins FILE` | none | A JSON map of chart zip URL to SHA-256, as `packtool chart-pins` writes it. A zip that downloads as other bytes is fetched again, 3 fetches in all, and then the build fails |

A chart that fails a build check (its crop, its projection, the tile count,
its palette, or its registration) fails the build, and no pack is written. The
registration check finds NASR's airports on the built tiles and compares where
they are drawn with where NASR puts them. `packtool chart-registration PACK
--airports PACK` runs the same measurement on a built pack and exits 1 if a
chart fails it. `packtool vfr-crops DIR` checks an unpacked edition's GeoTIFFs
against the crop table (`packtools/data/vfr_crops.yaml`; it needs rasterio).

With `--upload`, each region pack goes through the publish gate on its own
(checks `CHT-001` and `CHT-002`, [[Pack Reports and Testing]]), as terrain
does. A region already published at that edition is skipped, so a re-run
picks up only what is missing. The run names the packs it did not publish and
exits 1.

[`charts.yml`](https://github.com/billmallard/makerplane-data/blob/dev/.github/workflows/charts.yml)
runs `make-charts` by hand, one job per region. By default it is a test build
with test-only signing. With `publish` on, it runs in the `signing`
Environment, so it must be started from `main`, and calls
`make-charts --upload`. A smoke build (the `charts` input) is never published.

Every region job of one run builds from the same copy of each chart zip.
The workflow's plan job runs `packtool chart-pins`, which downloads each zip
the chosen regions read once and writes its SHA-256, and every region job
passes those pins to `make-charts --pins`. The `pins` input (JSON, zip URL to
SHA-256) holds a zip to a copy named there instead, for rebuilding one region
to match one already published; a pin that is not a source of the build, or
not a SHA-256, is refused. By hand: `packtool chart-pins --region R --out
pins.json`, with `--pin URL=SHA256` or `--given FILE` for the held copies.

### Approach plate packs

`packtool make-plates` turns one AIRAC cycle of the FAA's d-TPP into one
SQLite pack per region, `plates-<region>`, holding every chart's PDF once
([`packtools/make_plates.py`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/make_plates.py),
[`docs/plates.md`](https://github.com/billmallard/makerplane-data/blob/dev/docs/plates.md)).
The largest region, us-east, is about 1.7 GB. Without `--upload` it publishes
nothing.

```bash
pip install -e .[plates,build]
packtool make-plates --edition next --region us-east --sign-test
```

| Option | Default | Effect |
|---|---|---|
| `--edition current\|next` | `current` | Which AIRAC cycle. The FAA posts the next one about three weeks ahead |
| `--region R` | the five US regions | Repeatable |
| `-j N` | `4` | PDFs fetched at once. The FAA's CDN blocks an address that asks much faster |
| `--report FILE` | none | Write the build report: packs, sizes, records, sources |
| `--sign-test`, `--upload-test` | off | Sign a test catalog with a throwaway key; upload it with the packs under `test-fixtures/plates/`, never the catalog |
| `--upload` | off | Gate each region, upload it and sign it into the live catalog. Skips a region already listed at that cycle. Needs a pyEfis checkout with PyQt6 for `ACC-001` |
| `--only-listed` | off | With `--upload`: skip a region never published (the scheduled run) |
| `--note`, `--notes-file` | none | Build notes for checks that warn |

The gate runs `PLT-001` (every chart's PDF stored whole), `PLT-002` (chart
count within 5% of the previous edition) and `ACC-001`, which opens the pack
with pyEfis's plate reader, finds two approaches per region by their CIFP
ident as the CHARTS key does (KTRI RNAV (GPS) RWY 09 in us-east), and draws
them ([[Pack Reports and Testing]]).

[`plates.yml`](https://github.com/billmallard/makerplane-data/blob/dev/.github/workflows/plates.yml)
runs it twice a week from `main`: it builds the next cycle once the FAA posts
it, publishes each region not yet listed at that cycle, then runs `packtool
plates-prune`, which drops expired cycles from the catalog and then from the
bucket, keeping each region's two newest. The schedule only carries on a
region already published: the first publish of a region is a dispatch with
`publish` on, from `main`. A dispatch without it is a test build with
test-only signing.

### Staged publish for very large builds

The full North America water pack is a large download and a many-hour build,
too much for a hosted runner. It is built on a workstation, and the unsigned
SQLite file is uploaded to a `staging/` area that the catalog never lists.
`water.yml` is then started with `staged_key` and `staged_sha256`. The runner
skips the fetch and build, refuses the file if its SHA-256 differs, and runs the
same gate, signing and upload as any other build. The test record names the
workstation build as `runner: local`.

## Signing

The catalog is signed with an ed25519 key in minisign format
([`packtools/signing.py`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/signing.py)).
The build reads the secret key from the `MINISIGN_SECRET_KEY` environment
variable, which in GitHub Actions is a secret of the `signing` Environment
(only `main` may deploy to it), or from a file given with `--sec`. The secret
is never in the repository. Only
[`keys/minisign.pub`](https://github.com/billmallard/makerplane-data/blob/dev/keys/minisign.pub)
is published. Who holds the key, and how it is rotated or revoked:
[`docs/signing_key.md`](https://github.com/billmallard/makerplane-data/blob/dev/docs/signing_key.md).

A throwaway keypair for local testing:

```bash
packtool genkey --out keys        # commit the .pub only, never the secret
```

A throwaway key can sign a pack locally, but it cannot write the catalog or
the advisory feed. Every writer first checks that its signing key is in the
device's trusted set, `PUBLIC_KEYS` in `packtools/signing.py`, and refuses to
start when it is not (`signing key <id> is not in the device's trusted set`),
because every device would refuse what it signs.

Every write of the catalog re-signs it and stores `manifest.json` only if it
has not changed since it was read, then writes the signature. Its `generated`
stamp is always later than the catalog it replaces, one second past it when
the writer's own stamp is not, because a device refuses a catalog older than
the one it holds.

## Taking a pack down

`packtool remove-pack --id <id> --cycle <cycle>`, or `manifest-admin.yml` with
`action: retract`, removes one edition from the catalog and re-signs it
([`packtools/publish.py`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/publish.py)).
The pack file itself stays in the store. Devices stop seeing the edition on
their next update. The edition's status file on the website then reads
`retracted`, or `superseded` if a newer edition exists.
`manifest-admin.yml` refuses a run started by a bot account (an actor ending
in `[bot]`), before its signing job starts, so a person starts every
retraction.

## Further reading

- [`docs/ci_build_pipeline.md`](https://github.com/billmallard/makerplane-data/blob/dev/docs/ci_build_pipeline.md):
  the pipeline design.
- [`docs/terrain.md`](https://github.com/billmallard/makerplane-data/blob/dev/docs/terrain.md),
  [`docs/water.md`](https://github.com/billmallard/makerplane-data/blob/dev/docs/water.md),
  [`docs/roads.md`](https://github.com/billmallard/makerplane-data/blob/dev/docs/roads.md):
  per-kind build notes.
- [`docs/release_process.md`](https://github.com/billmallard/makerplane-data/blob/dev/docs/release_process.md):
  the release steps.
