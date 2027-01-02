# Changelog

Notable changes to the `makerplane-data` packages (`packtools`, `pyefis_data`)
and the `configurator`. Semver on the Python package; process in
[docs/release_process.md](docs/release_process.md).

## Unreleased

### Packs (packtools)
- **The procedures pack carries the variation its courses were charted in
  (CRSVAR1, AER-9632, #532).** A new `airport_variation` table holds each
  procedure airport's Magnetic Variation (ARINC 424 5.39, its `PA` record),
  and `legs.recd_navaid_variation` the Station Declination (5.66) of the
  leg's recommended localizer or VOR, both in degrees, positive west as
  `MAGVAR`, NULL where blank or true-referenced, never 0 for "not coded".
  Over the 2,272 CIFP 2613 finals that are a `CF` of more than 2 nm to the
  runway, the navaid's declination, else the airport's, explains the coded
  course to a median 0.21 degrees (3 over 1), against 1.09 (1,177 over 1) for
  the 2027.0 model today's readers apply; VOR finals follow the VOR's own
  declination, not the airport's. Additive: `schema_version` 5 -> 6. Nothing
  uses it yet (CRSVAR2, CRSVAR3). See
  [docs/course_variation.md](docs/course_variation.md).

## 0.12.1 — 2027-01-02

A patch on 0.12.0, cut from `main` rather than `dev`, to carry one fix that
the production nightly needs. Since 2026-12-31 `main`'s `cyclical.yml` has
refused `procedures-conus 2701`, and 2613 goes stale on 2027-01-21.

### Packs (packtools)
- **`WAJRE`/K4/EA is a declared CIFP source gap (AER-9522, #529).** KARA's
  S35 common route has a CF leg to `WAJRE`. CIFP 2613 coded it as a KARA
  terminal waypoint; 2701 recodes the leg to an `EA` record the file does
  not carry. It joins `KNOWN_SOURCE_GAPS`, so the unresolved-fix check lets
  it through as it does the other declared gaps, instead of stopping the
  build. If a later cycle defines it, the build stops until the entry is
  removed. Cherry-picked from `dev` (`6f30fda`, `06f2106`).

## 0.12.0 — 2026-12-28

Promotes the `dev` work since 0.11.0 (18 PRs). It exists to put the
configurator's half of the trim indicator (TRIMIND1) in production alongside
the pyEfis and fix-gateway halves in their 2027-01-01 release: the editor
previews `bar_style: trim`, and the aircraft page writes a takeoff trim range
into `aircraft.ini`. It also carries saved-config drafts with a diff and
Activate, one service layer where only a person can activate, the
autopilot's vertical-speed limits and the cruise numbers delivered by
config-pull, runway profiles in the airports pack, two new procedures-pack
columns and a table, and manifest stamps that only move forward. No pack
kind, no D1 migration, and no change to the manifest schema or the device
API. Agent sign-in (OAuth and MCP) is in the code but bound on `dev` only.

### Packs (packtools)
- **The airports pack carries runway profiles from USGS 3DEP (SVSRWY2,
  AER-9187, #497).** `airports-conus` gains a `runway_profiles` table:
  bare-earth centreline heights every 50 m, anchored to both NASR end
  elevations, for 6,201 of 8,656 surveyed runways. A runway whose ends do
  not match NASR, or whose grade changes by more than 2 %, gets none. A
  `schema_guard` floor of 3,100 rows refuses a build that a 3DEP outage
  would leave with straight lines. A new `profiles` extra (rasterio, numpy)
  is installed by `cyclical.yml`.
- **The procedures pack carries the coded vertical angle and each
  approach's levels of service (VNAV2b, AER-9154).** `legs.vertical_angle_deg`
  is the leg's Vertical Angle (ARINC 424 5.70) in degrees, negative
  descending, NULL where blank. A new `service_levels` table holds one row
  per level (LPV, LP, LNAV/VNAV, LNAV) an approach's `W` continuation names,
  with `authorized` 1 or 0 (5.275 / 5.276). A record outside the layout
  every 2613 record follows stops the build. Additive: `schema_version`
  4 -> 5, existing tables unchanged. See
  [docs/service_levels.md](docs/service_levels.md).
- **The procedures pack's runway legs carry the runway's threshold
  elevation (VNAV2b, AER-9164).** `legs.threshold_elev_ft` is the Landing
  Threshold Elevation (ARINC 424 5.68) from the runway's `PG` record, on
  every leg whose fix is a runway, NULL elsewhere and where blank. The
  runway leg's coded altitude less it is the approach's TCH, which places
  the GPIP. One new column: `schema_version` does not move. See
  [docs/threshold_elevation.md](docs/threshold_elevation.md).
- **A manifest write is never stamped at or before the live one (MANSTAMP1,
  AER-9177, #494, #496).** `publish.sign_and_put` lifts `generated` to one
  second past the live stamp when it is not later, and `remove-pack` and
  `backfill-licenses` stamp the real UTC time, so a device that cached the
  manifest takes every later edit, a retraction included.
- **One pinned copy of each chart zip per run (CHTPIN1, AER-9176, #495).**
  `charts.yml`'s plan job fetches every zip once (`packtool chart-pins`) and
  each region job holds its zips to those sha256s: fetched again on a
  mismatch, then refused. A `pins` input holds a lone region to a named copy.

### Device updater (pyefis_data)
- **The takeoff trim range reaches `aircraft.ini` (TRIMIND1, AER-9162,
  #491)** as `TRIMP`/`TRIMR`/`TRIMY` `takeoffLow`/`takeoffHigh`. A
  fix-gateway without fix-gateway#791 refuses that file, and config-pull then
  keeps the last one.
- **The autopilot's vertical-speed limits reach fix-gateway (VSLIM2,
  AER-9302, #506)** as `ap_max_descent_fpm` and `ap_max_climb_fpm`
  preference lines, written the way the glide numbers are, each inside its
  range. Unset, fix-gateway keeps its own limits; no fix-gateway reads them
  yet (AER-9307).
- **The cruise numbers reach the fuel plugin (FUELRING3, AER-8914, #485).**
  When the profile sets both `cruise_ff_gph` and `cruise_tas_kt`,
  config-pull writes them into `connections/fuel.yaml.custom`, an overlay it
  owns whole and snapshots for rollback. The reserves and the alternate
  allowance stay undelivered.

### Configurator
- **The trim style and a Takeoff trim card (TRIMIND1, AER-9162, #491).**
  The editor previews a bar gauge with `bar_style: trim` as the trim
  indicator once the served pyEfis schema offers it (pyEfis#1048), and the
  aircraft page sets the takeoff trim range per axis.
- **Drafts, a diff and Activate (AGCFG1d, AER-8962, #480).** The editor and
  the aircraft page list every saved version, diff a draft against the
  active one, open it as a preview, Save as draft and Activate. The aircraft
  page now opens the newest save, a draft if there is one.
- **One service layer for people and agents (AGCFG1e, AER-8969, #478).**
  Config and profile get, validate, save and activate move into
  `src/configs.ts` and `src/profiles.ts`, which take a `Principal`; only a
  person's session can activate.
- **Agent sign-in by OAuth and MCP, on `dev` only (AGCFG1f, AER-9062,
  #484).** A builder's own agent signs in with consent on their session and
  reads their projects, devices, panels and profile over `/mcp`. It needs the
  `OAUTH_KV` binding, which `wrangler.jsonc` gives `dev` alone: `qa` and
  production have no agent sign-in until Bill rules on it.
- **The autopilot's vertical-speed limits on the aircraft page (VSLIM2,
  AER-9302, #506):** maximum descent 2,000 to 2,500 fpm and climb 500 to
  4,000 fpm, enforced by the save, the schema and the page.
- **The nav_radio twin draws the CRS box (NAVCRS1, AER-9010, #486)**, with
  the standby box cut to 60 % of the row and the course beside it.

### Workflows
- **`cyclical.yml` installs the `profiles` extra** for the runway profiles
  (#497), and `charts.yml` gains the pin step and `pins` input (#495).
  `manifest-admin.yml` changes in a comment only (#494).

### Docs
- **Fuel imbalance rules design record (AER-8968, #479)**, accepted, no code.
- **BINDPANEL1 bench evidence (AER-8922, #474)** and the
  `svs_runway_terrain.md` status line (AER-9196, #499).
- **Weekly wiki review, 2026-12-28 (#498).**
- The `main` -> `dev` back-merge after 0.11.0 is #487.

## 0.11.0 — 2026-12-25

Promotes the `dev` work since 0.10.0 (37 PRs). It exists to put two pack
kinds on `main`: `charts` (VFR Sectional and TAC tiles), so its first
production publish can run (SECT6, AER-8563), and the gated `gnss` pack,
which the nightly then builds, gates and publishes every day (RAIM1b,
AER-8765). It also carries one D1 migration (`0004`: a device is served its
active config version, not its newest save), a server-side copy of the
editor's option check, and config-pull changes: glide numbers, the
transponder VFR code, internet traffic settings, owner-only files for the
traffic key, and the panel's MAP page bindings as a managed layer.

### Packs (packtools)
- **`charts` is a recorded pack kind with a gated production publish
  (SECT6, AER-8563, #438).** `packmeta` records `charts` (one zip per
  `regions.yaml` region, installed per id as plates are, read in place as
  `charts/<pack id>/current/charts.pack`). It has a blocking gate catalogue
  (CHT-001 and the common checks), `make-charts --upload` publishes through
  the same gate and manifest upsert as the other kinds, and `charts.yml`
  gains a publish mode in the `signing` Environment beside its test mode.
  Nothing publishes charts until a person or agent dispatches it.
- **A chart build checks where its tiles draw NASR airports (SECT5,
  AER-8405, #432).** Each chart's measured offset is compared with a limit
  (about 300 m Sectional, 200 m TAC), and a chart past it writes no pack.
- **`gnss` is gated, and the nightly publishes it daily (RAIM1b, AER-8765,
  #445).** The kind's ungated exemption is gone: GNSS-001/002 check the
  content, and ACC-001 opens each pack with fix-gateway's own reader
  (`fixgw/raim/pack.py`, checked out read-only from fix-gateway `dev`).
  Its cadence is `daily`, so `cyclical.yml` builds a new `gnss-global`
  from USCG NAVCEN every run.
- **The production publish refuses a kind that is not on `main` (AER-8411,
  #428).** Before anything is uploaded or signed, a pack whose kind is not
  in `packmeta.KINDS` on `origin/main` is refused, naming `main`'s commit.
  A host with no git checkout or no `origin` refuses every production
  publish.

### Device updater (pyefis_data)
- **The panel's MAP page bindings install as a managed layer (BINDPANEL1,
  AER-8922, #473).** A save carries the Tessera MAP page bindings its
  moving map implies, and config-pull writes them to
  `databindings/managed.yaml` behind `DATABINDING_MANAGED`. A pyEfis
  without that slot does not read the file.
- **The glide numbers reach fix-gateway (GLIDE4, AER-8850, #460).** Best
  glide is written as `IAS.Vg` in `aircraft.ini`, the other three as
  preference lines.
- **The transponder VFR code reaches fix-gateway (XPDR4, AER-8562, #437).**
  config-pull writes it into the X-Plane connection's `xpdr:` block, the
  first connection file it edits.
- **Internet traffic (TFCNET7, AER-8791, #450, #452).** config-pull turns
  fix-gateway's `tfcnet` plugin on or off from the profile, and adds or
  removes `TFCNET_CONFIG` in a `default.yaml` fix-gateway no longer updates.
- **Every file that can hold the traffic key is owner-only (TFCKEY1,
  AER-8843, #458).** Before, only the fix-gateway overlay was written 0600.
- **A served `include:` cannot name a file (SERVINC1, AER-8327, #418).**
  config-pull refuses such a panel before it changes anything; the editor
  writes only preference tokens.
- **The AUX input's duck depth (AUD3b, AER-8258, #413).** An optional
  `aux_duck_db` (10 to 15 dB) in the intercom section is written as
  `audio_aux_duck:` in fix-gateway's preferences.
- **The total fuel gauge's limits (FUELT1, AER-8257, #412).** `aircraft.ini`
  gets `FUELQT.Min` 0 and `Max` the sum of the tank capacities.
- **`FUELQn.redDepth` by the 25.1553 red band rule (FUELT2c, AER-8268,
  #414):** written when unusable fuel exceeds the greater of 1 gal or 5 % of
  capacity, and the save refuses a mismatch.

### Configurator
- **A device is served its active config version (AGCFG1c, AER-8905,
  #467).** Migration `0004_active_config_version.sql` adds
  `devices.active_config_version` and `config_activated_at`, filled from
  each device's newest save, so no device changes what it is served at
  deploy. From then on a save can be a draft the device never sees, and a
  new route activates a version. Additive only; the old Worker never reads
  the columns.
- **The server refuses what the editor refuses (AGCFG1b, AER-8869, #463).**
  `PUT /api/devices/:id/config` runs the editor's option check against its
  environment's schema and answers a bad panel with a structured 422. The
  check moved into `public/panel_rules.js`, shared by the editor and the
  Worker (AER-8849, #457).
- **A load and save keeps the keys the editor does not own (EDPSAVE1,
  AER-8842, #456):** every instrument and layout key with no UI is written
  back, not dropped.
- **Internet traffic card on the aircraft page (TFCNET7, AER-8791, #450):**
  on/off, adsb.fi or adsb.lol, radius, and an optional adsb.lol key.
- **Bench login, dev only (BENCHAUTH1, AER-8841, #459).** `pyefis-dev`
  mints a one-hour session for one "bench agent" user, behind the
  `DEV_AUTH` secret; `tools/bench_save.mjs` saves a design onto a device in
  its Bench project. It refuses (404) whenever `ENV` is not `dev`, so it is
  inert on `qa` and production.
- **A DELETE that removes nothing answers 404 (AER-8841, #462)** for
  `/api/projects/:id` and `/api/devices/:id`, instead of `{ok: true}`.
- **The FUEL QTY NO DATA cue credits a tank's own gauge (AER-8773, #444).**
- **Aircraft page: three reserves, the cruise numbers and an alternate
  allowance (FUELRING3, AER-8914,
  #468).** The Performance card's single
  Reserve becomes day VFR, night VFR and IFR reserves (`reserve_day_vfr_min`,
  `reserve_night_vfr_min`, `reserve_ifr_min`), beside the planned
  `cruise_ff_gph` and `cruise_tas_kt` and Bill's D8 `alternate_allowance_gal`:
  every one optional, none with a default, each help text naming its rule as
  the source of a number the pilot may type and saying the display does not
  check it. A profile holding `reserve_min` has it copied into each unset
  reserve when the page loads it, and the page says so; the PUT still takes
  `reserve_min`. Stored, not delivered: fix-gateway's fuel plugin reads none
  of the six on its `dev` branch yet, so the served config is unchanged.
- **Aircraft page: the low CHT/EGT alarm warm-up is retired (AER-8800, #453).**
  fix-gateway #679 no longer reads `TACHe.warmup`: each cylinder's low CHT and
  EGT alarm now waits after engine start until that cylinder is warm, or until
  IAS reaches `IAS.Vgnd`. Its schema marks the slot `"retired": true`, and the
  page skips any setting so marked, so the Engine card no longer offers the
  field. A saved or imported `TACH<e>.warmup` is dropped rather than written.
  A profile saved earlier and not saved again still carries the line in
  config-pull; fix-gateway accepts it. A schema without the flag still shows
  the field, as before.
- **Instrument art and the SVG converter (INS15, AER-8506, #436; INS16,
  AER-8423, #430).** The twin validates, evaluates and paints instrument
  `art`, and the Panel Editor converts an uploaded SVG face into an `art`
  block or refuses it naming the rule and the element. The upload stays
  hidden on production until `ART_MIN_PYEFIS` in `editor.html` names a
  released pyEfis that draws art.
- **Twins for new pyEfis instruments:** `xpdr`, with the VFR code on the
  aircraft page (XPDR4, AER-8562, #437; placeholder-only until then,
  AER-8494, #434), `audio_panel` (AUD4, AER-8495, #435), the HSI's
  `readout_layout: inside` (AER-8718, #443), and piecewise-linear
  `scale.points` (INS18, AER-8424, #431).
- **The validator enforces pyEfis's B5 drawing-cost caps (INS19, AER-8567,
  #439; INS20, AER-8704, #441):** 16 sides a frame for the value-bound run,
  144 for the cached static rest, 256 for art.
- **The dated Layout preview card is gone from the landing page (AER-8436,
  #433).**

### Workflows
- **`manifest-admin.yml` refuses a dispatch by the agents' GitHub App
  (ORG-023, #424).** A `human-dispatch` job fails for any `[bot]` actor,
  and `admin`, which holds the signing secret, needs it.
- **`cyclical.yml` checks out fix-gateway** (read only) for the `gnss` gate,
  and `charts.yml` gains its publish mode (above).

### Docs
- **CLAUDE.md and the configurator README are current (#461):** no
  hand-deploy instructions, and the pack list matches `packmeta`.
- **Weekly wiki review, 2026-12-21 (AER-8603, #440).**
- The `main` -> `dev` back-merge after 0.10.0 is #417.

## 0.10.0 — 2026-12-16

Promotes the `dev` work since 0.9.0 (52 PRs). It exists to put #330 on
`main` before cycle 2614 builds: airspace's ACC-001 exemption ends, so the
nightly opens each airspace pack with pyEfis's reader before it publishes
(AIRSP4b, AER-7612). It also carries the device's airspace and `magmodel`
install routes (`magmodel` is built, not published), the VFR chart builder
and its dispatched `charts.yml` (throwaway key, never the manifest), a
catalog writer that refuses a signing key devices do not trust (SIGKEY1),
and config-pull changes: a served config that carries code is refused
(SERVCODE1), and pyEfis restarts only once fix-gateway is up (PULLORD1).
No D1 migrations; `site/` gains the inspector's range reads.

### Packs (packtools)
- **Airspace's ACC-001 opens the pack with pyEfis's reader; its exemption is
  gone (AIRSP4b, AER-7612, #330).** pyEfis now has an airspace reader
  (`pyefis.instruments.map.airspace_db`, pyEfis#772), so the device probe
  opens each airspace pack with it and must find Class B sectors near the
  five US probe points. The no-reader exemption from 0.9.0 (AER-7394) is
  removed, not lapsed: a record written under it no longer clears the gate.
  The probe imports the reader without the map package's Qt widget, and
  `cyclical.yml` installs numpy, which the reader needs; without it the
  nightly would refuse every airspace build.
- **A `magmodel` pack kind (MAGVAR2a, AER-7892).** `packtool make-magmodel`
  turns NCEI's WMM coefficient zip into an `mp-magmodel/1` JSON document: the
  `.COF` verbatim, its sha256, the model's name, epoch and validity, and every
  NCEI test value as a check. It refuses a zip whose `.COF` header, file names
  and epoch disagree, or whose model misses any test value by more than 0.006
  deg. `build-pack --kind magmodel` takes the cycle (the model's name) and the
  currency window (epoch to `valid_until`) from the document, and refuses
  `--upload`. The device tracks the kind by default and installs it at
  `<root>/magmodel/current/magmodel.json`, where fix-gateway reads it. Built,
  not published ([docs/magmodel.md](docs/magmodel.md)).
- **One record per pack kind (KIND1, BRF62, AER-7866).** `packmeta.KIND_RECORDS`
  holds each kind's container, labels, builder, default origin, gate status,
  cadence and device install route; the report catalogue, schema site,
  report site, `build-pack` and the device updater read it instead of their
  own tables. Plates is now catalogued as the SQLite pack it is, so
  `SQL-001`, `ROW-001` and `ROW-003` (blocking) run on it; it stays ungated.
  Schema capture handles a gnss (json) pack instead of raising. The publish
  gate refuses a kind the device updater cannot install (today: `cifp`).
  The report and schema sites gain labels for airspace, plates and gnss
  (they showed the bare kind). The device drops a `charts` label and bulk entry no `KINDS` ever had. No
  pack format or catalog change.
- **Terrain region packs build in parallel (TERRPAR1, AER-7456).**
  `make-terrain -j N` (default: one per core, bounded by scratch space) builds
  that many region packs at once, largest first. Each finished pack is gated
  and published on its own, one manifest write per pack, as the per-region
  shell loop did. So a multi-region `make-terrain --upload` is no longer all
  or nothing: a region that fails or is refused does not stop the rest.
  Pack contents do not depend on `-j`. `entrypoint.sh` runs all regions in
  one call (`PACK_JOBS`), in publish and stage mode.
- **Zip packs are compressed once, not twice (TERRPAR2, AER-7678).**
  `embed_zip` now appends `pack_meta.json` to the built zip instead of
  copying every member through a re-DEFLATE. A us-central terrain pack
  built in 1,196 s instead of 2,308 s; its members are unchanged (names,
  order, CRC, sizes), and the pack drops a stale 12-byte zip64 extra field
  the copy put in each local header past 2 GiB. No pack format change.
- **`signing.verify` requires all four `.minisig` lines (BRF77, AER-7761).**
  A signature file without the trusted comment or its global signature is
  now refused, as stock `minisign` refuses it. Before this the trusted
  comment of such a file was returned without being checked. Every file
  `packtools` has signed carries all four lines, so nothing published is
  affected.
- **A catalog writer refuses a signing secret no device trusts (SIGKEY1,
  AER-8018, #388).** PACKSIG1 let the writers read the live catalog under
  `PUBLIC_KEYS` plus the secret's own key, so a misconfigured
  `MINISIGN_SECRET_KEY` passed the gate and would publish a catalog every
  device refuses. `build_trusted_keys` now refuses a secret whose key is not
  in `PUBLIC_KEYS`; the publish gate and the advisories writer call it before
  reading the store, so an empty bucket is refused too.
- **Input contracts for FAA DOF and CIFP (BRF66, AER-7869, #375).** Obstacles,
  procedures and CIFP airspace were checked only after build; `schema_guard`
  now runs layers 1-3 on them before build, as for airports and navaids.
  Neither source ships a structure descriptor, so layer 1 reads the data
  against committed layouts: `schemas/DOF_structure.csv` (column order,
  widths, numeric columns, `LIGHTING` included) and
  `schemas/CIFP_structure.csv` (each field the builders read, per ARINC 424
  record class). Both pass against the live 2026-12-11 DOF and CIFP 2612. The
  publish report still runs no SG checks for these kinds.
- **The CIFP airspace guard accepts every boundary via the builder draws
  (AER-8245, #409).** BRF66's set was cycle 2612's values, so CIFP 2613's one
  `HE` record (R-5302B, a ring closed on a rhumb line) refused the whole
  `airspace-conus` build. The set is now each via `_ring` draws (`C`, `G`,
  `H`, `L`, `R`), with or without the `E` end flag. `AE` still refuses. The
  2612 and 2613 packs rebuild byte-identical to the live ones.
- **The navaids schema guard requires the station declination columns
  (AER-7942, #383).** `NAV_BASE`'s `MAG_VARN`, `MAG_VARN_HEMIS` and
  `MAG_VARN_YEAR` are now required. pyEfis (#851, BRF21) reads them with
  `.get()`, so a NASR cycle that dropped one would ship every VOR without a
  declination and pyEfis would refuse every radial-defined waypoint, with
  nothing failing at build time.
- **Terrain packs list their ocean cells (AER-8183, #405).** `pack_meta`
  gains `ocean_tiles`: the 1-degree cells in the region's bbox that the
  committed GLO-30 tile list does not publish. It is read from the tile
  list, not the HGT tree, so a source gap is never called ocean, and is left
  out when the list's header does not cover the bbox. Additive; readers that
  do not know it ignore it. The device updater records each region's list in
  `.region_ocean.json`, written in the staged tree beside `.regions.json` and
  swapped with the tiles; a failed install leaves it unchanged and
  `.regions.json` keeps its shape.
- **A weekly re-check of every live pack (BRF74, AER-7872, #372).**
  `packtool report-audit` verifies the signed manifest, then per pack fetches
  `report.json` and the pack against their sha256s, re-runs the checks and
  deletes the download; a mismatch names the pack, the check and both values.
  Each record is re-run with the checks of the commit that wrote it (Bill's
  ruling, AER-7879), so the job goes red only on new drift; `--current-checks`
  uses today's. Packs over 1 GB and entries with no record are listed as
  skipped, as are zip and JSON kinds. `report-audit.yml` runs it Mondays and
  on dispatch, read-only ([docs/pack_report.md](docs/pack_report.md)).
- **The deferred `cifp-conus` source and its stub builder are retired (BRF64,
  AER-8028, #389).** The builder only raised and the source was never built;
  CIFP reaches devices through the procedures and airspace packs built by
  `packtools/arinc424.py`. The `cifp` kind stays registered: devices still
  track it by default and the publish gate refuses it.
- **FAA VFR chart editions, crop table and inset masks (SECT2, SECT3,
  SECT3b, AER-7928, AER-7929, AER-8185, #382, #384, #404).** `vfr_cycle()`
  dates the Sectional/TAC editions (56 days apart like DOF, on the opposite
  phase; id YYMMDD). The `charts-vfr` source is registered but held outside
  `SOURCES` until the `charts` kind is recorded (SECT6). `vfr_crops.yaml`
  crops 52 Sectionals and 34 TACs, excludes the other 28 GeoTIFFs with
  reasons, and masks 49 insets, legend panels and tint boxes printed inside
  the neatline on 12 Sectionals and 23 TACs. `packtool vfr-crops` fails a crop
  or mask outside its raster, a sheet whose size or georeferencing moved
  since review, a missing sheet and an unknown new one. Both live editions
  pass ([docs/vfr_crops.md](docs/vfr_crops.md)).
- **`packtool make-charts` builds VFR chart packs per region; nothing is
  published (SECT1, SECT4, AER-7676, AER-7955, #337, #354, #386, #404).** It
  fetches each chart's zip, checks it against the crop table, warps it onto
  the terrain 1-degree cell grid as lossless tiles (Sectional k=2 with k=1
  and k=0 averaged from it, TAC k=3), and zips one pack per region with
  `pack_meta.json` and `charts_index.json`. Build checks: the crop check, a
  tile-count floor and a palette check; masked pixels are transparent and
  outside the floor. The `charts` kind is not recorded, so the dispatched
  `charts.yml` signs with a throwaway key and uploads only under R2
  `test-fixtures/charts/`, never the manifest. Adds the `[charts]` extra
  (rasterio, numpy, Pillow). A us-central build of 2026-12-24: 843.9 MB, 943 s
  on 8 cores ([docs/charts.md](docs/charts.md)). The SECT1 brief, and Bill's
  2026-12-10 ruling that ownship may be drawn on FAA VFR rasters, are in
  [docs/vfr_sectional_spike.md](docs/vfr_sectional_spike.md).
- **The pack inspector reads water and highways packs by range (BRF75,
  AER-7873, #374).** `site/inspect.html` opens them with SQLite's WebAssembly
  build (sqlite-wasm 3.55.0-build1, pinned by SRI) in a worker, over 64 KB
  HTTP Range pieces, instead of fetching the whole file. In place of the
  whole-file sha256, each read must be a 206 for exactly the bytes asked,
  pinned to the first ETag, the total size must be the signed size, and the
  SQLite header and `pack_meta` must agree with the signed entry; the page
  says what is not checked ([docs/pack_inspector.md](docs/pack_inspector.md)).

### Device updater (pyefis_data)
- **The device installs the airspace pack (AIRSP4, AER-7599, #329).**
  `airspace` had no install route, so the updater listed `airspace-conus` and
  never installed it. It now installs at
  `<root>/airspace/current/airspace.sqlite`, labelled Airspace, and is in
  `DEFAULT_TRACK_KINDS`, so a device on the default selection downloads it on
  its next `update`. `config-pull` sets `airspace_db_path` on every
  moving_map that names none, top level or on a tab page; pyEfis's airspace
  layer draws nothing without it.
- **`status.json` names the updater's build (BRF15, AER-7891).** A new
  `updater` block, `{"version": "0.9.0", "build": "commit 769d36522ab5"}`,
  is written wherever `status.json` is: `status --out`, `update`, and the
  panel-change refresh. pyEfis shows it on its About screen as
  `pyefis-data 0.9.0, <build>`. `build` is the `baseline-YYYY-MM-DD` tag at
  the running commit, else `commit <12 hex>`, plus ` (modified)` when a
  tracked file differs; it is read from the git checkout first, then from
  pip's PEP 610 record, and is `null` when neither applies.
- **One failed download no longer stops `update` (BRF61, AER-7865).** A
  dropped link while pre-staging the next cycle escaped `update()`, so
  `installed.json` was never written (a pack just flipped current went
  unrecorded) and the remaining packs were never tried. Transport errors are
  now handled per pack: on a current-cycle download the row stays `UPDATE
  AVAILABLE` with `download failed: ...` and `update` exits 2; on a pre-stage
  it is logged and skipped. `installed.json` is also written when a Cancel
  unwinds the run. A pack that fails its sha256 is now reported `PACK
  UNVERIFIED` (amber), not `EXPIRED`.
- **A terrain install is built beside the live tree and swapped in (BRF63,
  AER-7867, #377).** It unzipped straight into `terrain/tiles/`, so a Cancel
  or a failed extract left a mixed-edition tree with `.regions.json` still
  naming the old edition. It now extracts into a sibling `.tiles.<token>`
  tree, hard-links in every live tile the pack does not replace, writes the
  region records there, and flips `terrain/tiles` (now a relative symlink)
  with one `os.replace`. Any failure before the flip discards the staged
  tree. An existing real-directory tree is carried into the first staged
  build and moved aside, with recovery if a crash lands between the renames.
- **A non-ASCII catalog signature is unverified, not offline (SIGKEY1,
  AER-8018, #388).** The fetched `.minisig` was decoded before verification,
  so a non-ASCII byte raised into the offline fallback. It now reads CATALOG
  UNVERIFIED like any other bad signature.
- **`config-pull` builds the pack paths it injects from the data root
  (AER-8184, #399).** It wrote fixed `/data/makerplane-data/...` paths into a
  virtual_vfr's svs block and a moving_map's `airspace_db_path`, while the
  updater installs under `data.yaml` `root:` (default `~/makerplane-data`); a
  device with any other root got SVS UNAVAIL and an empty airspace layer. The
  CLI now passes the configured root. A device with
  `root: /data/makerplane-data`, as the bench Pi has, sees no change.
  Fixes #390.
- **`config-pull` refuses a served config that carries code (SERVCODE1,
  AER-8017, #387).** Before the snapshot, so nothing on the device changes, it
  refuses a screen whose module is not `pyefis.screens.screenbuilder` (pyEfis
  imports it by name) and the `evaluate` action anywhere in the config
  (pyEfis `eval()`s its argument). Actions are matched as pyEfis matches
  them, lowercased, as a mapping key or a string. A screen with no module
  imports nothing and keeps its current path.
- **In maintenance mode pyEfis restarts only after fix-gateway is up
  (PULLORD1, AER-8139, #396).** pyEfis subscribes to the gateway's keys when
  it starts, so one started against the old gateway shows every new key
  failed (on the Beelink, a 4-to-6 cylinder change left CHT15/16 and
  EGT15/16 greyed). A failed or crashed gateway restart now stops the pull
  before pyEfis, says the config is staged and what to restart in which
  order, and exits 1. The up-to-date path that installs a staged
  `aircraft.ini` or intercom change now restarts pyEfis after the gateway;
  it never did. A polkit rule, `systemd/50-makerplane-fixgw.rules`, lets the
  `makerplane-fixgw` group restart a system-unit fix-gateway.
- **`config-pull` installs the aircraft profile as `aircraft_profile.json`
  (WEB5, AER-7734, #359).** It checks the served `profile:` block (sha256, a
  JSON object, matching `schema_version`), writes it atomically beside the
  panel config (`~/makerplane/pyefis/config/aircraft_profile.json` by
  default), removes it when the served config has none, and keeps it in the
  panel snapshot so a crashed install restores or removes it. A malformed
  block changes nothing and is reported. pyEfis does not read the file yet;
  nothing fix-gateway reads changes.
- **`config-pull` sets the tank and cylinder counts as fix-gateway preference
  overrides (AER-7525, #323).** It edited fix-gateway's shipped
  `variables.yaml` for `t` and `c`, which stopped fix-gateway's updater
  refreshing that file. On a fix-gateway with the `variables:` override
  (fix-gateway#408, probed on the device) they now go in
  `preferences.yaml.custom` as marked lines, as `h` already did. A `variables.yaml` that differs from
  `.dist` only in those lines is handed back: its counts move into the
  preferences and the shipped copy is restored with fix-gateway's unedited
  mark, also on a maintenance pull that finds the panel up to date. An older
  fix-gateway keeps the edit. Rollback keeps `variables.yaml`'s mtime.

### Configurator
- **The SVS preview draws the night scene palette and the panel dimmer
  (SVSNIGHT1, AER-8191).** `renderSVS()` follows pyEfis
  `terrain_shading.scene_light()`: `svs_scene_palette: night` darkens the
  sky, the terrain base, water and runways by the device's gain, light and
  sky factors, and hazes them toward the night haze. Hazard bands keep
  their day colours in every palette and at every dimmer level. A new
  inspector control, "Preview at panel dimmer" (100/75/50/25/0 %, not
  saved), previews the dimmer while `svs_follow_dimmer` is on. Day at full
  brightness renders byte for byte as before.
- **Every saved moving map follows the map's control keys (AER-7555):**
  `layer_keys: MAP`, `map_style_key: MAPSTYLE`, `nexrad_key: MAPRADAR` and
  `flight_category_key: MAPMETAR`, beside `range_key: MAPRANGE`. Before this a
  configured map ignored the Tessera MAP page and pyEfis's MAPCTL2 buttons.
  A key the user chose is kept.
- **Every saved moving map follows the map's ORIENT and ND keys (AER-8194):**
  `orientation_key: MAPORIENT` and `nd_mode_key: MAPNDMODE`, so the Tessera MAP
  page's ORIENT and ND keys reach a configured map. pyEfis seeds a key still at
  its initial (track up, ND off) from the map's own `orientation` and
  `nd_mode`, so a map configured north up or ND arc boots as before.
- **The aircraft's minimum runway reaches the device (NRSTRWY1, AER-7839):**
  a profile that sets `performance.min_runway_ft` serves
  `preferences: {nearest: {min_runway_ft: N}}`, in whole feet rounded up, and
  `config-pull` merges it into `preferences.yaml.custom` with the bookkeeping
  it uses for `units`. pyEfis dims a nearest airport whose longest runway is
  shorter (billmallard/pyEfis#778). A profile without the field keeps its
  ETag, so no device re-pulls for this change alone.
- **Aircraft category (NRSTHELI1, AER-7890):** the aircraft page's
  Configuration card has an aircraft category, `meta.category`, `fixed_wing`
  (the default) or `rotorcraft`; the save refuses any other value and the
  profile schema lists it. Every profile serves
  `preferences: {aircraft: {category: ...}}`, `fixed_wing` when it stores
  none (Bill, AER-7901), and `config-pull` merges it into
  `preferences.yaml.custom`'s top-level `aircraft:` with the same bookkeeping.
  pyEfis leaves heliports off a fixed-wing aircraft's nearest-airport list
  (billmallard/pyEfis#849). Only a project with no profile serves no
  category. Every device whose project has a profile re-pulls once when this
  ships, and from then on lists no heliports unless the profile says
  rotorcraft. The minimum runway's help text now
  says it dims shorter fields on that list, and the airports schema guard
  requires `APT_BASE.SITE_TYPE_CODE`, which the builder now reads.
- **The active aircraft profile is served to the device whole (WEB5,
  AER-7734, #359, #365).** `GET /device/config` appends a top-level
  `profile:` block: the profile's JSON document (ASCII-escaped, so it reads
  back byte for byte), its `schema_version`, the profile version and the
  document's sha256. The ETag covers the document's hash, not the version, so
  a no-op save stays a 304. `docs/aircraft_profile.schema.json` describes the
  document in JSON Schema 2020-12, and 56 shared cases hold the save check and
  the schema to the same answers; `docs/aircraft_profile_schema.md` lists the
  cross-field rules only the configurator checks. Fixes #334.
- **A Performance section on the aircraft page (PERF1, AER-7736, #358).**
  Best-glide speed, clean glide ratio, reserve minutes, minimum runway length
  and descent rate, stored as `meta.performance`; every field optional, none
  defaulted. The save refuses a non-number, a value not above 0, an unknown
  field, or a best glide outside [Vs, Vno]. Of these, only the minimum runway
  reaches the served config (NRSTRWY1, above).
- **Hottest-cylinder limits follow the every-cylinder ones (CYLPROF1,
  AER-8138, #395).** fix-gateway's `CHTMAX1`/`EGTMAX1` fell back to the stock
  `default.ini` or had no limits when the profile left them unset. The
  generated `aircraft.ini` now writes each aux of `CHT1.x`/`EGT1.x` to
  `CHTMAXe`/`EGTMAXe` as well, unless the profile sets that aux itself, and
  the save's band-order check runs on the same values. The Cylinders card
  reads "CHT, every cylinder (engine 1)" and "Hottest cylinder (CHTMAX1)",
  whose blank fields show the value they follow. Refs #393.
- **The save refuses an option outside its schema's enum or range (BRF65,
  AER-7868, #369).** `save()` walks the document after coercion, into
  container tabs, and stops with a named refusal for each such option;
  nothing is sent. The device keeps its warn-and-apply behaviour. A numeric
  enum picked from a dropdown (moving_map `declutter`) was saved as a string
  such as `"2"`; it is now saved as the number.
- **Instruments move into and out of a tab (BRF73, AER-7871, #370).** The
  layers panel lists each tab's children under its tab_section and reorders
  them within their tab. An instrument dropped on a tab's content goes into
  that tab, and a tab child dragged past its tab's edge goes back onto the
  screen; either way it keeps its rect on the glass, re-counted in the
  target grid's cells.
- **Knob edit options per instrument type (AER-7681, #336).** Under an
  instrument's Knob section, a Knob edit form shows the simple encoder
  options its type's schema declares (`encoder_set_key`,
  `encoder_multiplier`, `encoder_set_real_time`, `encoder_revert`,
  `encoder_num_require_confirm`). They save in `inst.options` as before and
  leave the generic Options list for that type; the digit-mask family stays
  there until Phase C.
- **Live twins for `com_radio` and `nav_radio`, and tab-page instruments at
  their device size (TESS6d, NAVR3, NAVR4, AER-7531, AER-7775, AER-7862,
  #324, #325, #326, #364, #371).** The editor draws pyEfis's COM and NAV
  radios from a port of their layout and paint, checked call for call
  against oracles dumped from pyEfis; both come off `PLACEHOLDER_ONLY`, where
  #364 had parked `nav_radio`. `radio_id` saves as a number and
  `channel_spacing` as the string the device reads. A device-px twin on a tab
  page (com_radio, autopilot_panel, moving_map, ...) was sized as a share of
  the whole screen and drawn letterboxed; it is now sized against the page's
  device box, the container less Qt's tab bar.
- **`fuel_load` is placeholder-only in the twin check (FUELC4, AER-8199,
  #406):** a touch control that opens a panel, like `flight_plan`
  (pyEfis#896); the editor draws its palette thumbnail.
- **The dev schema fixture follows pyEfis#881 (UNITLBL1, AER-8144, #397):**
  the renamed unit-switch options, declutter's fifth level and the moving
  map's four new range options. Tests only; the twin check reports nothing
  against it.
- **D1 migrations run before the Worker deploy (CFGDEPLOY1, AER-7677,
  #335).** `deploy-configurator.yml` deployed and then migrated, so the 0.8.0
  prod Worker served about 2 s against the old schema. Migration is now its
  own step, and a failed one stops the deploy. Migrations are additive only;
  a contracting change ships in two releases
  ([docs/environments.md](docs/environments.md)).

### Docs
- **A hangar write path brief (WEB3, AER-7735, #357):** maintenance mode,
  write auth, offline packs and config, local profile edit and sync. No code.
- **The README opens with the manifest's experimental-use notice (BRF72,
  AER-7870, #378),** verbatim from `packtools.manifest.NOTICE`; a test fails
  if the two drift. Fixes #350.
- **The Audio module in the TESS8 catalogue, locked (AUD2, AER-7468,
  #313).** No code.

## 0.9.0 — 2026-12-06

Promotes the `dev` work since 0.8.0 (10 PRs). It exists to put the
`airspace-conus` pack on `main`, where the nightly signs and publishes:
the `airspace` kind has been registered since 0.4.0, and this release adds
the position check that let it leave `UNGATED` and the flag flip Bill
approved for its first publish (AIRSP2, AER-4495). It also carries the
configurator's Intercom section and the config-pull that applies it on
fix-gateway (AUD3), and the updater's handling of a catalog that fails its
signature (PACKSIG1). No D1 migrations; nothing under `site/` changed.

### Packs (packtools)
- **`airspace-conus` is implemented and publishes from the nightly (AIRSP2,
  AER-4495, #311).** The FAA CIFP Class B/C/D airspace pack is built after
  `airports-conus` and, gate permitting, published. There is no pyEfis reader
  yet, and the data has not been differenced against an independent source.
  See [docs/airspace_cifp.md](docs/airspace_cifp.md).
- **ASP-004, a blocking position check for airspace (AER-7408, #310).** Every
  published CIFP vertex must lie within 0.01 NM of its stored ring, every
  Class B/C/D vertex inside the US envelope, and every Class B/C/D airspace
  must hold its airport's reference point from the same cycle's
  `airports-conus` (nine declared exceptions, each with a removal condition).
  QA accepted ASP-001..004, so `airspace` leaves `UNGATED`.
  See [docs/pack_report.md](docs/pack_report.md).
- **ACC-001 is exempt for airspace until pyEfis has a reader (AER-7394,
  #309).** The exemption is declared per kind and expires when a device probe
  for the kind is registered; the report shows the check as exempt, never as
  pass.
- **Row floors for the navaids holds tables (HOLDFIX3, AER-6323, #307).** The
  navaids build refuses fewer than 7,600 `holds` or 8,700 `hold_limits` rows,
  and the report checks hold positions and keys. No published pack carries
  `holds` until `navaids-conus` 2614.
- **Catalog writers accept the trusted key set (PACKSIG1, AER-7295, #295).**
  Publish, retract, backfill, the nightly run and the advisories feed checked
  the live catalog against the signing secret's own key only, so signing
  with the next key failed and rotation step 4 could not complete. The
  trusted set moves to `packtools/signing.py`; its value is unchanged.

### Device updater (pyefis_data)
- **A catalog that fails its signature is no longer "offline" (PACKSIG1,
  AER-7295, #295).** With a verified cache, a tampered catalog or one signed
  outside the trusted set was served from the cache and logged as offline.
  Now it is never cached, `status` leads with a CATALOG UNVERIFIED row,
  `update`/`import` install nothing and exit 2, `verify` exits 2, and
  `status.json` carries `unverified`. A failed download is still offline.
- **`--json` keeps the updater's log lines off stdout (AER-7295).** The
  offline-fallback and refused-catalog lines broke the picker's parse of
  `status --json` and `catalog --json`.
- **`config-pull` applies the profile's Intercom section on fix-gateway
  (AUD3, AER-7361, #302, #312).** It writes three marked lines into
  fix-gateway's `preferences.yaml.custom`: the headset station count
  (`variables: h`), `enabled: AUDIO: true` and `audio_mixer`. They need a
  fix-gateway with the audio plugin and the preferences override, so the
  device's own fix-gateway is asked first; without them the change stays
  staged. A profile with no Intercom section removes only lines config-pull
  wrote. The shipped `variables.yaml` is no longer edited (an edit froze it
  against fix-gateway's own updates). See
  [docs/canfix_configurator.md](docs/canfix_configurator.md).

### Configurator and device config
- **An Intercom section in the aircraft profile (AUD3, AER-7361, #302).**
  Stations 1-8 and the mixer (`none`, `icom1`, `xplane`), served to the device
  as `fixgw.intercom`. A profile without one is served byte-for-byte as
  before, with the same ETag.
- **`com_radio` is placeholder-only in the twin check (AER-7381, #303),**
  until its live twin (#301) lands.

### Docs
- **A design brief for the Tessera control head in the configurator (TESS8,
  AER-7224, #284).** No code.

## 0.8.0 — 2026-12-04

Promotes the `dev` work since 0.7.0 (43 PRs). It exists to put two pack
builder changes on `main`, where the nightly runs: the NASR holding-pattern
fetch and guard (HOLDFIX3, #241), which pyEfis#548's `holds` builder needs,
and the `WEAKS/K7/EA` source gap (AER-7311, #296), without which
`procedures-conus` 2613 does not build. It also registers the `gnss` pack
kind, so a gnss pack can be published once this is on `main`; nothing
publishes one yet. The configurator changes below reach production with the
`main` push.

### Device updater (pyefis_data)
- **The device installs a `gnss` pack (RAIM1, AER-6755).** One verified JSON
  file at `<root>/gnss/current/gnss.json`, through the same verify-then-swap
  path as the sqlite kinds; fix-gateway reads it there. See
  [docs/gnss.md](docs/gnss.md).
- **`config-pull --maintenance` sets fix-gateway's cylinder count from the
  profile (CYL3, AER-7230).** It writes `variables: c` from the aircraft
  profile, lowering it only where the device's fix-gateway drops writes past
  `c`. The `aircraft.ini` dry run now expands a templated key such as `CHTec`
  the way fix-gateway's own loader does, instead of writing the raw key.
- **A described instrument reaches the device with its design (INS11,
  AER-7019).** A design that uses a `user.*` instrument saves its description
  with it, the Worker re-validates and serves it, and `config-pull` installs it
  as `instruments/managed_<type>.yaml`.
- **`config-pull` sets the display roles the configurator serves in `main:`
  (DSP1, AER-6686).** `nodeID` and `AuralEnabled` are written to
  `main/managed.yaml`, which includes the device's own main config and then
  sets just those two keys; `MAIN_CONFIG` points at it. A pull without them
  removes only an override `config-pull` wrote. Snapshotted and rolled back
  with the panel.
- **`config-pull` delivers `aircraft.ini` to fix-gateway, in maintenance mode
  only (ACINI1, AER-5993).** The served `fixgw:` block now carries the
  aircraft profile's values as `aircraft_ini` with its sha256. The boot pull
  checks and stages it. `config-pull --maintenance`, run on the ground, dry-runs
  it through fix-gateway's own loader (a key the database lacks would stop
  fix-gateway), installs it at `init_data/aircraft.ini`, lists it last in
  `default.yaml`, restarts fix-gateway and puts both files back if it does not
  stay up. Every fix-gateway restart `config-pull` makes now needs
  `--maintenance`, the ownship address's included: the boot pull writes the
  address and fix-gateway reads it when it next starts.
  See [docs/canfix_configurator.md](docs/canfix_configurator.md) section 7.
- **`config-pull --maintenance` keeps fix-gateway's tank count at or above
  the highest fuel slot `aircraft.ini` names (FUEL1h, AER-6135).** fix-gateway
  has keys only for `FUELQ1..FUELQ<t>`, so a `FUELQ5` line with the stock
  `t: 3` stopped it at startup. The install now raises `t` in
  `database/variables.yaml` before the dry run, never lowers it, and puts it
  back on rollback.

### Configurator and device config
- **The HSI is heading-up only (HSIO1b, AER-7250).** The preview drops its
  arc view (including the ATT1b turn-trend arc view below) and always draws
  the heading-up rose; saving an HSI no longer writes `orientation`.
- **The HSI twin draws an ADF bearing pointer (AER-7024)** with its label,
  ident and states, as pyEfis #675 and #689 do, and a not-saved preview
  control for it.
- **The moving map's range: `range_key: MAPRANGE` on every saved map, and the
  per-layer range options under their switches (MAPNM1b, AER-6964; DCLTR6,
  AER-7158).** Bind a control writes the schema's `bindable.step` action
  (`step value: MAPRANGE, 1`). The dev schema fixture now comes from
  pyEfis#697.
- **Instrument descriptions are validated, evaluated and previewed (INS10,
  AER-6959),** and CI holds the configurator to pyEfis's conformance corpus.
  The tank-reference table is read from `schema.json`, and
  `tools/schema_twin_check.mjs` compares the twin constants and coverage with
  any schema.json (INS4, AER-6587).
- **A per-layout crew-alert advisory (LAYADV1, AER-6539).** A rule list runs
  over each layout; the result shows in the editor and as a comment header in
  the saved YAML. A disabled CAS window or marker does not count as shown, the
  amber per-screen CAS banner shows only when CAS is in use (AER-6547,
  AER-6553), and the last line states the shipped alert tones and the
  one-aural-host rule (AER-6910). After a Code-pane apply, the status line
  names each annunciator tile the device will draw at the fallback level
  (AER-6540).
- **A knob editor (G96).** Bind the knob to a screen, choose which
  instruments it reaches and in what order, and see the order on the canvas.
- **The button allocator skips every TSBTN key pyEfis binds (AER-6676):**
  the panel-command keys, and `TSBTN{id}36`..`39` (baro focus and map range,
  pyEfis #602). A design's first button now gets `TSBTN{id}12`.
- **Editor fixes.** `change value wrap` keeps its period field through an edit
  and gains an optional Period input (AER-6708). A checkbox or select toggled
  away and back restores the option as it was, so unset stays unset (G100,
  AER-6681).
- **One aural host per aircraft (DSP1, AER-6686).** In a project with two or
  more devices, the served `main:` block carries a unique `nodeID` and
  `AuralEnabled: true` on one device only (the first created, by default), so
  two displays into one intercom no longer both play every alert tone. The
  dashboard shows each device's tone switch and node and can override them
  (`PATCH /api/devices/:id`; migration `0003_device_roles.sql`). A one-device
  project is served exactly what it was before. See
  [docs/panel_config_format.md](docs/panel_config_format.md).
- **The SVS preview follows the shared terrain shading (SVSSHADE3, AER-6498).**
  `renderSVS()` ports pyEfis SVSSHADE2 (#563): with `svs_terrain_shading:
  relief`, the new default, terrain with no hazard band takes the moving
  map's elevation colours, lit as the GL vertex shader lights it, and a hazard
  band is never lit below 0.7. `clearance` previews exactly as before. The
  band rule, gate, relief stops and floor are tested against a fixture dumped
  from `terrain_shading.py`.
- **The `annunciator` instrument: tile and binding editor, and its twin
  (ANN2 of pyEfis#551, AER-6348).** A placed block of lamps is edited tile by
  tile: a label, a FIX key from the type-ahead picker, and what lights it (the
  value, a condition in the Button's clause editor, one of the key's own
  flags, or a value-to-text map). Every field, flag, level and the level rule
  come from the schema's `annunciator` block. Red and amber are offered only
  on the key's own `annunciate` flag, never on a local condition; a tile
  asking for them otherwise is marked "drawn advisory", as the device draws
  it. The canvas twin follows the real widget (oracle-pinned over 132 cases),
  with a canvas-only preview of every tile lit, off or stale.
- **A screen with no `cas_window` or `cas_marker` gets a warning (CAS3
  amendment, AER-6348).** A mark on its tab and a note under the screens bar;
  it never blocks a save, and stays off until the schema carries the CAS types.
- **The editor previews the crew alerting window and marker, `cas_window`
  and `cas_marker` (CAS3 twins of pyEfis#552, AER-6356).** The window draws
  the schema's sample slots (`LEVEL|ACK|ID|TEXT|DETAIL`), sorted and
  left-aligned as on the device: warnings red, cautions amber, advisories
  white. The marker draws one tile naming its preview level. `lines` (with
  the `+k` overflow row), the three level colours, `background_color`,
  `background_opacity` and the Font options apply as on the device.
  `background_opacity` replaces any alpha in `background_color`, as on the
  device. The geometry, the font fit, both flash phases and the quiet window
  are pinned to the widgets' own paint by `test/cas_twin.test.mjs`. The
  palette entries come from pyEfis's schema and palette assets. Neither type
  uses a colour token; the token table pins their empty colour props.
- **The attitude previews draw the flight director (AFC5 twin of
  pyEfis#519, AER-6304).** `atitude_indicator` and `virtual_vfr` take the
  new `fd_style` option from the pyEfis schema (`single_cue`, the default,
  `cross_pointer` or `off`). The preview draws the chosen style in magenta
  for a sample command 4 deg above and 25 deg of bank left of the preview
  attitude, and nothing for `off`. It is a port of the widget's
  `_draw_flight_director`, held to the widget's own paint output by a test.
- **The editor previews the autopilot mode strip, `ap_annunciator` (AFC4
  twin of pyEfis#499, AER-6286).** The preview draws the schema's sample
  state (AP YD, HDG with GPS armed, VS +500 with ALT armed) in device
  pixels. `ap_position: center` moves AP YD between the lateral and vertical
  groups, and the colour, background and Font options apply as on the
  device. The geometry, the font fit and the boxed, flashing, disconnect and
  NO AP DATA looks are pinned to the widget's own paint by
  `test/ap_annunciator_twin.test.mjs`. The fit is exact for DejaVu Sans
  Condensed, DejaVu Sans and B612; other fonts use DejaVu Sans Condensed's
  metrics.
- **The tape previews draw the AFC4 autopilot cues (AER-6286).** The airspeed
  tape shows the IASSEL box and bug, the ALT tape the ALTSEL box in its
  capture look, and a VS tape and `vsi_pfd` the VSSEL bug. Each follows its
  option (`ias_bug`, `ias_bug_color`, `touch_edit`, `altsel_box`,
  `altsel_capture_color`, `vs_bug`, `vs_bug_color`). Their shapes are pinned
  to the widgets by `test/ap_tape_cues_twin.test.mjs`. A VS tape now
  previews a climb rate instead of an altitude.
- **The HSI preview draws the turn-rate trend (ATT1b twin of pyEfis#520,
  AER-6089).** The preview shows white half-rate and standard-rate marks beside
  the lubber, and a standard-rate right-turn arc in `turn_rate_color`. It draws
  them on the rose and in the arc view. `turn_rate_enabled: false` hides them.
  `turn_rate_color` reads the `nav.course` token, as the widget does. The
  geometry is pinned to the widget's own drawing by
  `test/hsi_turn_trend_twin.test.mjs`.
- **`GET /device/config` serves the compiled `aircraft.ini` (ACINI1,
  AER-5993).** When the profile holds a value, the `fixgw:` block carries it
  as `aircraft_ini` with `aircraft_ini_sha256`, and the ETag covers it, so a
  value change is a new config; each device whose profile holds values
  re-pulls once when this deploys. One compiler (`public/aircraft_ini.js`)
  serves the pull and the Aircraft page's Download, and its comments are now
  `#`: fix-gateway read a `;` header line holding an `=` (a project named
  `A=B`) as a key and stopped at startup. Values that are not finite numbers,
  and keys that are not plain FIX keys, are left out.
- **Aircraft page: the low CHT/EGT alarm warm-up (G92, AER-6145).** With a
  fix-gateway schema that carries `TACHe.warmup`, the Engine card shows one
  field per engine, in seconds, from 0 to 600. The placeholder reads
  `30 (default)`. A set value compiles to `TACH<e>.warmup = <n>`. A blank one
  compiles nothing, so fix-gateway's own 30 s applies. An `aux_meta` setting
  is now labelled in its own `units` when it gives them; without that the
  field read "RPM". On an int key it takes whole numbers only, because
  fix-gateway refuses `12.5` there. A device whose fix-gateway predates the
  slot refuses the whole file at the maintenance-mode dry run and keeps its
  current one.

### Packs (packtools)
- **`WEAKS/K7/EA` is a known source gap, so `procedures-conus` 2613 builds
  (AER-7311).** CIFP 2613 drops the enroute waypoint but keeps the KAVL
  I17/L17 transitions that start from it. The two legs ship with NULL
  coordinates and pyEfis refuses a procedure that has one; nothing is placed
  at the 2612 position.
- **A `gnss` pack kind (RAIM1, AER-6755).** The builder turns NAVCEN's YUMA
  almanac and active NANUs into one JSON pack carrying `pack_meta` as a
  top-level key. Registered in `packmeta.KINDS`; the publish gate has no gnss
  checks yet, so `build-pack --upload` refuses it.
- **The airports schema guard requires `APT_BASE` `ICAO_ID` (AER-6548),**
  which pyEfis#583 reads into `airports.icao_id`.
- **`LocalStore` puts are atomic and `read_live` waits out writers mid-put
  (MANIFEST1, AER-6977).** The thread race test no longer flakes.
- **Procedure and airway legs keep their fix's ICAO region (FPA5, AER-6550).**
  `airway_legs.fix_region` and `legs.fix_region` hold the leg record's fix
  ICAO code (`K`, `MY`), so same-ident fixes in different regions stay apart.
  Additive; `schema_version` does not move. The schema guard now requires
  FIX_BASE `STATE_CODE` and `COUNTRY_CODE`, which pyEfis
  `tools/build_navaid_db.py` reads into `fixes.state` and `fixes.country`.
- **The navaids pack fetches the NASR holding-pattern file, and the schema
  guard polices it (HOLDFIX3, AER-6323).** `nasr_navaid_csv_urls` adds
  `<date>_HPF_CSV.zip`. The navaids contract now requires the HPF_BASE,
  HPF_SPD_ALT and HPF_CHRT columns the holds tables will be built from, checks
  their structure against `schemas/HPF_structure.csv`, and stops on an unknown
  turn, azimuth or hold direction. The pyEfis builder does not read HPF yet,
  so packs are unchanged. HPF carries no leg time. See
  [docs/hpf_holds.md](docs/hpf_holds.md).

## 0.7.0 — 2026-11-20

Promotes the `dev` work since 0.6.0 (15 PRs). It exists to put CERT16's
signing workflows on `main`: until every signing job there names the
`signing` Environment, the nightly run on `main` reads the repository-level
signing secret and that secret cannot be deleted. It also registers the
`plates` pack kind, so a plates pack can be published once this is on `main`.
The two CERT16 Packs entries below were filed under 0.6.0 by mistake; they
were never on `main` before this release.

### Packs (packtools)
- **A fourth origin label, `agency`, and terrain uses it (CERT10c,
  AER-6078).** `manifest.ORIGINS` and `PACK-003` accept `agency`: non-FAA
  government data with a stated accuracy (do200b_applicability.md section 5).
  `make_terrain.TERRAIN_ORIGIN` and the cloud stage preview now write it in
  place of `federal`. Published terrain packs are not republished; the label
  changes with the next edition. The device does not read `origin`.
  Merged to `dev` after the 0.7.0 cut and shipped in it (#230).
- **Each catalog entry names the run and the pyEfis commit that built it
  (AER-5994, CERT16).** `build_run_url` and `pyefis_commit` join
  `build_commit`, read from the pack's test record. Additive, empty for
  editions published before them; no manifest version bump.
- **The signing key is read only from the `signing` Environment (AER-5994,
  CERT16).** Every job that signs names it, and the Environment allows `main`
  only. The Environment and its secret are set by a repository admin
  ([docs/signing_key.md](docs/signing_key.md), step 1).
- **Every catalogue check names the DO-200B data quality attribute it
  protects (CERT10b, AER-5978).** `report.PROTECTS`, printed by
  `packtool report --list-checks`; the per-kind matrix is
  [docs/data_quality_requirements.md](docs/data_quality_requirements.md), held
  to the code by a test. The record is unchanged. The matrix shows no check
  covers resolution in any kind, and the live GLO-30 terrain packs are
  labelled `origin: federal`, which the label's definition does not fit.

### Device updater (pyefis_data)
- **The updater trusts a small signing-key set, current and next (AER-5994,
  CERT16).** `PUBLIC_KEYS` in `pyefis_data/cli.py` replaces the single
  embedded key; a catalog signed by any key in it verifies, one signed by any
  other key is refused and nothing installs. It holds only the current key
  until the next one is generated. Rotation and revocation:
  [docs/signing_key.md](docs/signing_key.md).
- **`auto_update: false` now stops the daily update, and `storage_budget_gb`
  is gone (AER-5896, #196).** Both keys were parsed and did nothing. The timer's
  unit now runs `pyefis-data update --scheduled`, which installs nothing when
  `auto_update` is false; updates started by hand, by the picker or over USB
  still run. Recopy `pyefis-data.service` to a device to get this; the old unit
  keeps updating daily. The storage budget is removed rather than built: the
  picker shows pack sizes and free space, and a data.yaml that still sets the
  key loads as before.
- **`config-pull` adds `screens/virtualvfr_db.yaml` when the device's pyEfis
  still needs it (AER-5675).** 0.5.0 dropped the include for SVS-on panels and
  0.6.0 for all, each gated on a pyEfis change (#349, #457) that pyEfis
  `master` did not carry. On such a pyEfis the legacy CIFP overlay's first
  resize aborts the process, and `config-pull` rolls the new panel back.
  `config-pull` now probes the installed pyEfis through the `pyefis` unit's
  own interpreter and adds the include exactly where that pyEfis would build
  the overlay. If it can't tell, it adds the include, which every pyEfis
  accepts. The install summary reports the result as `legacy_overlay`.
  See [docs/device_deployment.md](docs/device_deployment.md).
- **The updater installs `plates` packs (AER-5795).** FAA d-TPP plate packs
  are a bulk kind, opt-in by region, and install per region under
  `plates/<pack id>/current/plates.sqlite`, so several regions coexist. They
  are verified like every other pack and report their cycle on Data Status.
  No plates pack is published yet. See [docs/plates.md](docs/plates.md).

### Configurator and device config
- **The DATA flag twin draws amber, as pyEfis does, not as a black box
  (AER-5654, #210).** Tested against what the real widget paints.
- **The HSI BRG tab is one button, sized to the source tab (AER-5848,
  #222).** Matches pyEfis's HSI bearing tab; tested against the real widget.
- **The Aircraft page footer names what `config-pull` sends (AER-5900, #218).**
  It said the ownship identity was not sent to the aircraft; it has been
  since P3f. It now lists the altimeter setting units, the ownship address
  and bound fuel tanks' labels and slots, and a test fails if that list
  drifts from what `GET /device/config` serves.
- **The editor previews the new `autopilot_panel` (AER-5812).** The twin draws
  pyEfis's AFC3 mode controller (#497) in both layouts, with the `buttons`
  list, the edit icons, Font size and all ten colours, from the schema's
  preview state. It is tested against what the real widget paints. The
  palette offers the instrument once pyEfis's schema assets are regenerated
  and uploaded after #497 merges.

### Repository
- **CODEOWNERS names Bill on every workflow, the signer, the trusted keys
  and CODEOWNERS itself (CERT16c, #229).** It takes effect when the `main` ruleset
  requires a code-owner review.

## 0.6.0 — 2026-11-14

Promotes the `dev` work since 0.5.0 (18 PRs). It exists so that one
`procedures-conus` 2612 rebuild carries three builder fixes before 2612
takes effect on 2026-11-26: fixes that do not resolve are refused (#208),
SID/STAR transitions get their role from the Route Type (#207), and the FAS
data blocks are carried (VNAV1, #209). It also carries the CERT17 panel-change
cue on the device and the fuel-tank and preview work in the configurator.

### Packs (packtools)
- **The procedures pack carries the FAS data blocks (VNAV1, AER-5623).** A new
  `fas_blocks` table holds every CIFP Path Point (`PP`) record: the LP/LPV
  Final Approach Segment block, every field, attached to its approach. The
  build re-computes each block's CRC-32Q and drops, and names, any block
  whose CRC does not match. All 4,917 in 2611 and 2612 match. Additive:
  `schema_version` 3 -> 4, existing tables unchanged.
  See [docs/fas_blocks.md](docs/fas_blocks.md).
- **A leg whose fix does not resolve fails the build (AER-5612).** The 2611
  pack shipped 556 procedures with such a leg, and pyEfis refuses those
  procedures outright. Terminal NDBs (`PN`) and airport (`PA`) fixes now
  resolve. The one fix the FAA file names but never defines is declared in
  `KNOWN_SOURCE_GAPS`, and the build refuses that entry once the file
  defines it. `PROC-FIX-001` warns on any unresolved leg outside the gaps.
- **`transitions.role` comes from the ARINC 424 Route Type (AER-5611)**, not
  the transition ident, so a common route coded `ALL` is filed as common. A
  Route Type with no decoded role fails the build.
- **The final approach course fix is no longer flagged as the FAF
  (AER-5555)**; it gets its own bit, 64.
- **Airways carry the reverse-direction MEA (AER-5460)**:
  `airway_legs.min_alt2_ft`. Additive; `schema_version` stayed 3.

### Device updater (pyefis_data)
- **A config pull that changes the panel is shown until acknowledged
  (CERT17, AER-5476).** The change is written to `status.json` as a
  `panel_change` block and stays on the Data Status screen until
  `pyefis-data panel-ack` acknowledges that exact config.
  See [docs/panel_change_cue.md](docs/panel_change_cue.md).
- **`config-pull` delivers the ownship address to fix-gateway (P3f,
  AER-5458)** as one line in fix-gateway's `preferences.yaml.custom`.
- **`config-pull` no longer adds `screens/virtualvfr_db.yaml` to any panel
  (AER-5421).** pyEfis #457 deleted the legacy CIFP Virtual VFR overlay that
  read it. Release gate: a device must run a pyEfis that carries #457 before
  it gets this `config-pull`.

### Configurator and device config
- **Fuel tanks.** The Worker resolves a gauge's `tank: <id>` against the
  active aircraft profile when it serves a config (FUEL1c, AER-5499). The
  editor gets a tank picker, an orphan mark and pre-save warning, and a
  one-click migration from stock `Tank n` bars (FUEL1f, AER-5547).
- **Screen-level keys the editor has no UI for** (`include:`, `encoder*`)
  are kept on save instead of dropped (AER-5556).
- **Preview twins:** the ND follows the G11c EXPANDED polish (AER-5396); HSI
  bearing pointers are cyan, Off at boot, with the BRG tab (AER-5553).
- #206 (a DATA flag on every panel by default) merged and was reverted by
  #211 on Bill's ruling; neither is in this release's net change.

### Docs
- The wiki's Home, Architecture, navdata service and configurator pages are
  rewritten against the code on `dev` (#195, #197, #198).
- `docs/panel_change_cue.md`: the Data Status screen is not the boot screen
  (#204).

### Operational notes for this release
- **Automatic updates pause on devices until someone accepts the notice for
  0.6.0**, as for 0.5.0: a new `pyefis-data` version needs a new accept (L2).
  Bench units with `bench_auto_accept: true` continue.
- **Procedures `schema_version` 4.** Readers checked: pyEfis
  `flightplan/procedures.py` and `airways.py` read tables and columns by
  name and never read `schema_version`. A schema-4 2612 build is loaded on a
  bench box before 2612 is retracted (AER-5648, AER-5612).
- **After the merge to `main`:** retract `procedures-conus` 2612 so the
  nightly rebuilds it from `main` (AER-5612).
- No D1 migration in this range.

## 0.5.0 — 2026-11-11

Promotes the `dev` work since 0.4.0 (52 PRs). Its core is the device-side
safety work: the install notice, refusal of a replayed older catalog, and the
opt-in safety advisory feed. It also carries the testing-visibility follow-ons
(TV4 to TV10) and new procedures and airspace content.

### Device updater (pyefis_data)
- **Software notice accepted at install and update (L2, AER-4340).**
  `update` and `import` install nothing until the notice is accepted for the
  installed `pyefis-data` version, and each accept is appended to
  `~/.local/state/makerplane/acknowledgments.jsonl`. Bench units
  (`bench_auto_accept: true`) accept automatically and say so.
  See [docs/install_acknowledgment.md](docs/install_acknowledgment.md).
- **Opt-in safety advisory feed (L5, AER-5148).** Off by default:
  `pyefis-data advisories --enable` / `--disable`. When on, `update` and
  `import` fetch the signed `advisories.json`, refuse a lower sequence, match
  it on the device and write an `advisories` block into `status.json`.
  Nothing about the device is sent, and an empty feed prints nothing.
  See [docs/advisories.md](docs/advisories.md).
- **`config-pull` drops the `virtualvfr_db.yaml` include** for SVS panels;
  legacy Virtual VFR is marked deprecated (AER-4354).
- **An older signed catalog is refused (CERT3, AER-5033).** `update`,
  `import`, `status` and `catalog` compare a verified manifest's `generated`
  with the cached one. If it is older, they refuse it, keep the cached
  manifest, and install nothing. `status` (and `status.json`) gains a
  `catalog` row, `CATALOG REFUSED`, severity white, plus a top-level
  `rollback_refused` field. `update`/`import` then exit 2 with the reason.
  `--allow-rollback` accepts the older catalog on purpose and appends a JSON
  line to `<root>/rollback.log`. It cannot be combined with `--dry-run`.
- **`notice` on every `status` row (AER-4351).** `pyefis-data status --json`
  and the `status.json` written after `update` now carry `packs[i].notice`:
  the `notice` of the manifest entry for the installed cycle. It is `""` when
  no cycle is installed or the entry predates the field. Additive; existing
  readers are unaffected. pyEfis's About screen reads it from `status.json`.

### Packs and pipeline (packtools)
- **Procedures and airspace content.** MSA from CIFP PS records (AER-4446)
  and Grid MORA from CIFP AS records (AER-4447) in `procedures-conus`; an
  airspace pack built from CIFP UC/UR records (AIRSP1, AER-4445).
  PROC-TBL-001 refuses a procedures pack missing a builder table (AER-4598).
- **Manifest writes are a compare-and-set (MANIFEST1, AER-5176):** writers
  that overlap keep both entries instead of the last one winning.
- **Provenance.** Each pack records the pyEfis commit that built it (CERT5a,
  AER-5181). Actions-built packs carry build-provenance attestations (TV10,
  AER-4346). CI verifies packtools signatures with the stock `minisign`
  binary (AER-5240).
- **Terrain and water.**
  - Stage-only terrain re-edition with a forced `.wmask` rebuild and
    `wmask-diff` (AER-4595).
  - A GLO-30 fetch window and a tree check (AER-4706). CI fails when a
    region reaches past the tile list (AER-5175).
  - `water.yml` takes a staged, workstation-built `water.sqlite` (AER-4676).
  - The roads build refuses an empty state extract directory (AER-4332).
  - The cloud image installs `libglib2.0-0t64` so ACC-001 can import pyEfis's
    SVS reader.

### Testing visibility (packtools)
- **Retro records (TV4, AER-4444)** for the live packs, bound through a narrow
  signing exception. A v1 retro previous is measured from its pack when it
  lacks per-state metrics (AER-4676).
- **Pack inspector (TV6):** an in-browser inspector that checks the signature
  and sha256 before opening a pack.
- **Catalogue v2 (TV7):** cross-source checks, golden facts, per-state diffs
  and diff maps, terrain checks.
- **Community loop (TV8, AER-4345):** issue forms, pack labels, a `status.json`
  overlay and a GitHub Release per publish.
- **PR impact report (TV9, AER-4572)** for builder changes.
- **Pack format pages (SCH1)** at `navdata.aerocommons.org/schema/`, generated
  from the packs.
- `packtool report --auspex` carries the approved Auspex section into the
  record (AER-4606). The report pages drop the standing-text heading
  (AER-4532).

### Configurator and device config
- **Aircraft profile.**
  - Validated on the server (CERT11, AER-5060). The aircraft form also
    enforces the server's strict speed order (#179).
  - Fuel profile schema 2, with stable tank ids, labels, slots and
    capacity (FUEL1a, AER-5271), migrated in the browser on load.
  - Ownship identity: registration, derived ICAO address, hex override
    (AER-5147).
  - `IAS.Vgnd`, the on-ground IAS limit for the engine alarm, is exposed
    (AER-4636).
- **Theming:** token-or-custom colour controls and a panel theme picker
  (AER-5084).
- **Preview twins:**
  - moving-map ND mode, EXPANDED MAP and CTR MAP (G11b, AER-5272);
  - the moving-map zoom rail (G23);
  - range rings (G13, AER-4461);
  - `map_style` nav_only (AER-4472);
  - `heading_display` previews white (AER-5092);
  - the SVS preview ignores the removed `svs_terrain_fill` (AER-5151);
  - tab_section font size (lockstep with pyEfis #356).
- Schema-numeric options are coerced to numbers on save.

### Docs and CI
- The GitHub wiki is generated from `docs/wiki/` on merge to `dev`.
- A weekly scheduled CI run on `dev` and `main` (AER-4353).
- New and updated docs:
  - the terrain runbook (build01 default host, QNAP fallback);
  - the fuel-provider design brief (FUEL1);
  - `water.md` on `.wmask` consumers;
  - the LICENSE-AUDIT entry for fix-gateway's dronecan dependency;
  - the cloud README QNAP key note.

### Operational notes for this release
- **Automatic updates pause on devices until someone accepts the notice for
  0.5.0.** A new `pyefis-data` version requires a new accept (L2), so a box
  that upgrades stops installing data until someone runs
  `pyefis-data accept` or accepts in the picker. Bench units with
  `bench_auto_accept: true` continue.
- **After the merge to `main`:** dispatch the `advisories` workflow (dry run,
  then for real) to publish the empty sequence-1 feed Bill approved on
  AER-5148.
- The nightly cron on `main` starts running the catalogue v2 checks, the
  manifest compare-and-set and the pyEfis commit record. Check the first
  nightly after the release.
- No D1 migrations are in this release, and `wrangler.jsonc` is unchanged.
- No new pack kinds, and `MANIFEST_VERSION` stays 1.

## 0.4.0 — 2026-10-30

Promotes the `dev` work since 0.3.0. Its core is testing visibility (TV0 to
TV5): a public, reproducible test record for every data pack.

### Testing visibility (packtools)
- **Publish gate (TV3).** Every path that adds a pack to the live manifest
  now builds the pack's `pack-report/1` record in the same job, from the
  exact bytes, and judges it **before signing**. That covers the cyclical
  nightly, `build-pack --upload` (roads, water), `make-terrain --upload` (QNAP
  entrypoint) and `make-plates --upload`.
  - A refused pack publishes only a `record: rejected` copy under
    `reports/rejected/`.
  - An accepted pack's record is at `reports/<id>/<cycle>/report.json`, and
    the signed manifest binds it with `report_url` and `report_sha256`.
  - Records are immutable: a published (id, cycle) cannot be republished,
    and signing refuses a re-pointed record.
  - The scheduled nightly supplies no build notes, so a check that warns
    refuses the pack. A person re-runs `cyclical.yml` with notes keyed to one
    edition.
  - Job summaries are rendered from the records.
  - Terrain records carry origin `federal`.
  - See [docs/pack_report.md](docs/pack_report.md).
- **`packtool report` and `report --check` (TV2).** Check catalogue v1 with
  a `cannot_catch` line on every check, and a device acceptance probe
  through pyEfis's own readers. QA reviewed the definitions (AER-4102), and
  the gate takes the check set and the blocking flags from the catalogue.
  rivers, cifp, airspace and plates are declared ungated, so the gate
  refuses them until QA accepts a catalogue for each.
- **Manifest fields (TV1).** Additive `report_url`, `report_sha256`,
  `origin`, `notice` and `build_commit`; a new entry must carry a record.
  Devices ignore the fields. The notice carries Bill's standing disclaimer.
- **Honesty fixes (TV0).**
  - Builder refusals fail the nightly instead of warning.
  - Blank licenses can be backfilled (`manifest-admin`).
  - Site source links point at the billmallard repos.
- **Report pages (TV5).** `packtool report-site` renders the public report
  pages, the per-pack history and the catalog summary line. `site.yml`
  deploys the site and renders the pages, daily and on deploy.

### Packs and pipeline
- **New pack kind `plates`** (d-TPP plates, georeferenced from CIFP).
  - Registered in `packmeta.KINDS`, so the nightly can load a manifest that
    lists it.
  - The device updater does not install plates yet, and the gate refuses
    the kind until it has an accepted catalogue.
- Airways are keyed by customer/area code, and procedures-conus is filtered
  to the USA (AER-1979).
- An unrecognized pack kind no longer sinks the whole catalog on a device
  (AER-1935).
- Alaska region `lon_min` widened to -177 (AER-1990).
- Terrain:
  - `make-terrain --require-wmask`;
  - the QNAP build fails without water masks;
  - `fetch-pack`, a signed-manifest-verified download;
  - `EDITION` is required.

### Configurator and device config
- Altimeter-setting units in aircraft settings, served with the device
  config and merged into `preferences.yaml.custom` by `config-pull`
  (AER-3917).
- tab_section tab position and tab-bar colours, SVS twin fidelity, and panel
  size accepting any panel.

### Docs
- DO-200B applicability brief, Seattle Avionics compatibility briefs, route
  sync design (mp-route/2), and a QA notice before coastline-moving
  publishes.

### Operational notes for this release
- The terrain runner (`billmallard/makerplane-builds`) needs PyQt6 and
  libGL before its next publish (makerplane-builds#1).
- No D1 migrations are in this release.

## 0.3.0 — 2026-08-01

First versioned release cut under the release process, promoting ~145 commits
that had accumulated on `dev` since 0.1.9. Grouped by area:

### Nav-data pipeline (packtools / pyefis_data)
- **New pack kinds:** `navaids` (NASR NAV/FIX/AWY) and `rivers` (OSM river +
  canal). Rivers renders on the moving map; the pack is published after this
  release lands the kind on `main`.
- Manifest `select()` picks the **newest** edition for no-date (BULK) packs —
  fixes devices ignoring a re-issued water/highways cycle.
- NASR **schema guard**: fail the build on upstream NASR schema drift.
- Terrain: national **mosaic** pack + mip pyramid in region packs; DEFLATE
  compression on by default; containerized cloud/QNAP build.
- Device updater: config-pull install + auto-rollback, multi-screen panels,
  `--wait-online` boot-race fix.

### Configurator (web panel editor)
- Full instrument **twin** catalogue + SVS/attitude preview fidelity pass
  (issue #67); data-driven SVS preview on canvas.
- Accounts/auth, projects/devices/configs CRUD, R2/D1 wiring, device pairing.
- **DEV/QA/PROD environment split**: per-env R2 prefixes + separate D1; a push
  to an env branch deploys that env ([docs/environments.md](docs/environments.md)).
- Soft controls: Button conditions/actions editor; Knob + Control-Bindings specs.
- Aircraft Parameters (CAN-FIX) page — D1 migration `0002_aircraft_profiles`.

### Project
- Licensing: per-file **SPDX** (Apache-2.0 tools / AGPL configurator), DCO
  sign-off, `LICENSE-AUDIT`, AC-DP-001 defensive-publication draft.
- CI: per-env configurator deploy; Node 22/24 bumps.
- Docs: docs index, **release process** + **dev.navdata** design note.

## 0.1.9 and earlier

See git history — this is the first CHANGELOG.
