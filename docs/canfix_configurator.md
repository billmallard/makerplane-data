# Aircraft Parameters (CAN-FIX) Configurator — spec / plan

Status: APPROVED WITH DECISIONS (2026-07-04, see section 10). Companion
to `system_designer.md` (product vision) and the panel editor. Lives in
the same Worker at pyefis.aerocommons.org.

## 1. What this is

The panel editor deliberately excludes aircraft data: V-speeds and gauge
warn/alarm bands are FIX-database values, not layout options (pyEfis
issue #64). That boundary needs a home. This feature gives every
**aircraft** (the existing project / "aircraft design" entity) a managed
**Aircraft Parameter Profile**: the airframe- and engine-specific numbers
that drive instrument arcs, bands and alarms — airspeed white/green/
yellow arcs, redline, engine gauge ranges, fuel capacities, electrical
limits — edited as forms, validated, versioned, and delivered to the
aircraft through the same signed config-pack pipeline as panel layouts.

"CAN-FIX configurator" because these values belong to the CAN-FIX /
FIX-database layer of the stack (the flight-data contract), not to any
one display. Phase A/B deliver them through fix-gateway (how every
bench and X-Plane aircraft runs today); Phase D extends the same profile
to real CAN-FIX node configuration.

## 2. Ground truth today (verified in the repos)

- **fix-gateway defines the keys and their aux slots.**
  `src/fixgw/config/database/*.yaml`, e.g. IAS carries
  `aux: [Min,Max,V1,V2,Vne,Vfe,Vmc,Va,Vno,Vs,Vs0,Vx,Vy]`; quantitative
  keys carry `[Min,Max,lowWarn,highWarn,lowAlarm,highAlarm]`.
- **Aircraft-specific values live in layered INI files.**
  `default.yaml -> initialization files:` lists
  `init_data/default.ini` plus optional per-airplane
  (`init_data/airplanes/cessna/c170b.ini`) and per-engine
  (`init_data/engines/rotax/582.ini`) overlays. Syntax:
  `IAS.Vne = 160`, `OILP1.lowAlarm = 25`, plain `KEY = v` for initial
  values. Later files override earlier ones.
- **pyEfis consumes aux, never defines it.** The airspeed tape/dial read
  `Vs/Vs0/Vno/Vne/Vfe` aux for the arcs; `AbstractGauge` colors bands
  from `Min/Max/lowWarn/highWarn/lowAlarm/highAlarm`. An unset aux =
  no band (already handled).
- **The Pi's fixgw runtime config** (`~/makerplane/fixgw/config/`) is
  the only un-versioned deployed state in the stack today — exactly the
  gap this feature closes.
- **CAN-FIX** (canfix-spec) assigns parameter IDs to the same
  quantities; the .ods spec is the schema master. Real CAN nodes can
  hold configuration in EEPROM via the node-configuration protocol —
  out of scope until Phase D, but the profile schema records the
  CAN-FIX parameter ID alongside each FIX key so the same profile can
  drive node config later.

## 3. What the profile manages (value inventory)

Grouped as the UI will present them. Every entry = FIX key + aux slots,
with units and validation. Initial values (plain `KEY =`) are included
only where they are genuinely configuration (fuel quantity is NOT — it
is live data; its *capacity* is).

| Group | Keys | Aux managed | Notes |
|---|---|---|---|
| **Airspeeds** | IAS | Vs, Vs0, Vfe, Vno, Vne, Va, Vx, Vy, Vmc, V1, V2, Min, Max | Arcs derive: white = Vs0..Vfe, green = Vs..Vno, yellow = Vno..Vne, red >= Vne. Va/Vx/Vy shown as bugs where supported. Vmc/V1/V2 hidden behind a "twin/turbine" toggle. |
| **Engine (per engine)** | TACHx, MAPx, OILPx, OILTx | Min, Max, lowWarn, highWarn, lowAlarm, highAlarm | Repeated group per engine; the **engine-type provider** (section 6a) decides which parameters exist. |
| **Cylinders (per engine)** | CHTxy, EGTxy, CHTMAXx | Min, Max, highWarn, highAlarm | Cylinder count is free-form (4/6 common, 8 rare, radials odd counts up to 28); one shared band set applied to all cylinders, per-cylinder override escape hatch later. CHTMAXx/EGTMAXx (the hottest cylinder) follow the shared set aux by aux unless the profile sets one (CYLPROF1). |
| **Fuel** | FUELQx (capacity = Max, lowWarn, lowAlarm), FUELFx, FUELPx | Min, Max, warns/alarms | Tank count 1..8, one slot (`FUELQn`) per tank; capacity and unusable fuel set `FUELQn.Max = capacity - unusable` (section 6b). FUELQT derives (sum) — display only; its `Min = 0` and `Max` = the sum of the tank capacities are written, and its lowWarn/lowAlarm default to the tanks' sums (FUELT1). |
| **Electrical** | VOLT, CURRNT | Min, Max, lowWarn, highWarn, lowAlarm, highAlarm | 12 V / 24 V presets. |
| **Air / misc** | OAT, CAT, AOA | bands; AOA calibration refs (Min/Max/0g/warn/stall as defined in database.yaml) | AOA numbers come from flight-test calibration — the form stores what the OnSpeed/AOA source needs displayed. |

Explicitly OUT of scope: live flight values, panel layout (panel
editor), fix-gateway connection topology (which source plugins are
enabled — a future "connections" page, not this one), navdata currency
(makerplane-data), weight & balance (its own future feature; noted
because builders will ask).

## 4. Schema: fix-gateway is the source of truth

Mirror the instrument-schema pattern (pyEfis generates
`schema.json` -> R2 -> editor renders from it):

- New exporter in **fix-gateway** (`fixgw/tools/export_param_schema.py`
  or run from CI): reads `database/*.yaml` and emits
  `aircraft_params_schema.json` — for each managed key: description,
  units, type, min/max sanity range, aux slots, engine/cylinder/tank
  multiplicity pattern, and the CAN-FIX parameter ID where one exists.
- Uploaded to R2 `assets/editor/aircraft_params_schema.json`; the
  Worker UI renders forms from it. The form code never hardcodes keys,
  so adding a key in fix-gateway flows through by regenerating.
- The curated grouping/labels/ordering (section 3) live in a small
  curation table in the exporter, like `editor/schema.py` curates
  instrument metadata.

## 5. Data model & API (Worker)

- `aircraft_profiles` D1 table: `project_id` (FK — profile belongs to
  the AIRCRAFT, shared by all its devices), `version`, `json`,
  `created_at`, `created_by`, `active` flag. Append-only versions;
  one active per project. JSON = `{schema_version, values: {"IAS.Vne":
  160, ...}, meta: {engines: 1, cylinders: 4, tanks: 2, electrical:
  "12V"}}`. `meta.baro_unit` (`inHg` | `hPa`, #108) is the one meta key
  delivered to the device today, as `preferences.units.Pressure` on the
  served panel config (see panel_config_format.md).
- Ownship identity (P3e, AER-5147): `meta.registration` (the aircraft's
  registration, identity only, no owner data) and `meta.icao_address` (six
  hex digits, optional). The address the ADS-B traffic writer filters as
  ownship (fix-gateway `ownship_address`, pyEfis
  `docs/fix_dynamic_list_spec.md` section 4.8) is the hex entry if set, else
  the one a US N-number derives (FAA allocation order, A00001-ADF7C7), else
  none: blank filters nothing beyond the receiver's own report.
  `src/ownship.ts`. Saved and shown on the aircraft page, **not yet
  delivered to the device**: config-pull writes only pyEfis config today.
- API: `GET/PUT /api/projects/:id/aircraft` (active profile),
  `GET .../aircraft/versions`, `POST .../aircraft/activate/:v`.
  Ownership-scoped through user_id like everything else.
- The PUT refuses (422, with an `errors` list) a profile that breaks the
  section-6 ordering -- `Vs0 <= Vs < Vno < Vne <= Max`, `Vfe` within
  `[Vs0, Vno]`, `Min <= lowAlarm <= lowWarn <= highWarn <= highAlarm <= Max`
  on every banded instance, checked across blanks -- or carries a non-number
  value or an unknown `meta.speed_unit` / `meta.baro_unit`
  (`src/aircraft_profile.ts`, AER-5060), or a malformed ownship identity: a
  registration that is not up to 10 letters, digits and hyphens, one starting
  with N that is not an assignable N-number, or a hex address that is not six
  digits or is 000000 (AER-5147). Versions saved before that stay
  stored and can still be re-activated; the check runs on save only.
- Starter templates: ship a few read-only presets (the c170b numbers,
  a generic O-320 single, Rotax 912) + "import .ini" (paste an existing
  init_data file — parse the exact fixgw dialect) so nobody starts from
  a blank form.

## 5a. Performance section (PERF1, AER-7736)

Twelve numbers that in-flight features read. Brief:
`makerplane/briefs/aircraft_performance_profile.md` (maos-workspace), section
1. It is a narrow section, not a ForeFlight-style performance profile: no
cruise, climb or descent tables, because in flight the panel measures `GS`
and fuel flow instead. The planned cruise flow and TAS (FUELRING3) are two
numbers off a nav log, not a table: the fuel plugin uses them only until the
flight has settled, and for the reserve in gallons (pyEfis
`docs/fuel_range_rings.md` sections 1 and 2.1).

Stored as `meta.performance` on the profile version, holding only the
fields that are set. Every field is optional, blank means absent, and none
has a default:

| Field | Unit | What | Planned consumer |
|---|---|---|---|
| `best_glide_kt` | kt (FIX native for `IAS`), entered through the kt/mph/kph selector | Best-glide speed, clean | GLIDE1 (glide ring, speed bug); **delivered** as `IAS.Vg` in `aircraft.ini` |
| `glide_ratio` | N, for N:1 | Glide ratio, gear and flaps up | GLIDE1 (ring radius); **delivered** in the `fixgw:` block |
| `glide_arrival_height_ft` | ft | Height above the ground the glide keeps, and over the field on arrival | GLIDE1; **delivered** in the `fixgw:` block |
| `glide_turn_bank_deg` | deg, below 90 | Bank of the turn onto each radial | GLIDE1; **delivered** in the `fixgw:` block |
| `reserve_day_vfr_min` | minutes at normal cruise | Reserve for VFR by day | FUELRING6 (reserve selection, `FUELRSV`) |
| `reserve_night_vfr_min` | minutes at normal cruise | Reserve for VFR at night | FUELRING6 |
| `reserve_ifr_min` | minutes at normal cruise | Reserve for IFR, day or night | FUELRING6 |
| `cruise_ff_gph` | US gal/hr | Planned fuel flow at normal cruise | FUELRING2 (the PLANNED basis), FUELRING6 (`FUELRSVQ`) |
| `cruise_tas_kt` | kt, entered through the kt/mph/kph selector | Planned true airspeed at normal cruise | FUELRING2 (the PLANNED basis) |
| `alternate_allowance_gal` | US gal | Fuel for a missed approach at the destination and the climb out (D8) | FUELRING8 (subtracted from `FUELALTN`) |
| `min_runway_ft` | ft | Shortest runway the pilot would accept in an emergency | NRSTRWY1 (dim short runways); **delivered** as `preferences.nearest.min_runway_ft` |
| `descent_fpm` | fpm | Normal en-route descent rate | top of descent, later |
| `ap_max_descent_fpm` | fpm, 2,000 to 2,500 | The fastest descent the autopilot may select or fly | VSLIM1; **delivered** in the `fixgw:` block |
| `ap_max_climb_fpm` | fpm, 500 to 4,000 | The fastest climb the autopilot may select or fly | VSLIM1; **delivered** in the `fixgw:` block |

The two autopilot limits (VSLIM2) are the exception to "no default": unset,
fix-gateway keeps its own limits, 2,500 fpm down and 4,000 fpm up (VSLIM1,
fix-gateway `inner_loop.VS_LIMITS`), and nothing is served. Those defaults
are also each range's ceiling, so a profile can tighten the autopilot's
limit and never widen it. The save and the schema refuse a value outside
its range with a message that names the range. The descent floor is 2,000
fpm, FGCSPD's idle underspeed-protection descent: fix-gateway holds every
vertical target inside the limit, so a lower one would cap that descent and
could stall the airplane while coupled after an engine failure (Safety and
Compliance, AER-9308). Lowering it needs a fix-gateway exemption first, in
both the guidance computer's target hold and the inner loop's VS refusal. The page warns, and still
saves, a piston profile (`meta.engine_type` absent or `piston`) whose climb
limit is above 2,000 fpm: 4,000 fpm is a jet's figure.

The page's help text names the source: the POH, or flight test for an
experimental amateur-built aircraft. Each reserve's help names its rule as
the source of a number the pilot may type or exceed, and says the display
does not check it: 14 CFR 91.151(a)(1) and 30 minutes (day VFR),
91.151(a)(2) and 45 (night VFR), 91.167(a)(3) and 45 (IFR). Those are
requirements on the pilot, and the fields record the pilot's own numbers.
No text calls a number legal or required (pyEfis `docs/fuel_range_rings.md`
section 2.3); the glass never names a rule.

`reserve_min`, PERF1's single reserve, is replaced by the three (FUELRING3,
makerplane-data#454). It never reached a device (#332). When the page loads
a profile that holds it, it copies the number into each of the three that is
unset, drops it, and says so on the card; the copy is saved with the next
save, and nothing stored changes before then. The PUT still accepts
`reserve_min`, under the same check, so a profile saved before FUELRING3 can
be saved again by any client unedited.

The PUT refuses (422) a `meta.performance` that is not an object, carries a
field not in the table, holds a field that is not a number above 0, sets
`glide_turn_bank_deg` to 90 or more (the glide plugin reads that as unset), or puts
`best_glide_kt` below `IAS.Vs` or above `IAS.Vno` (inclusive; each bound is
checked when it is set). `performanceErrors()` in `src/aircraft_profile.ts`;
`public/aircraft.html` carries a copy, and
`test/performance_profile.test.mjs` holds the two equal over one table.

**Delivered: `min_runway_ft` and the four glide numbers.** NRSTRWY1 (AER-7839,
billmallard/pyEfis#778) serves it in the served config's `preferences:`
block as `nearest: {min_runway_ft: N}`, in whole feet rounded up (runway
lengths are whole feet, so this dims exactly the runways the stored value
would), and omits it when unset; `pyefis-data config-pull` merges it into
`preferences.yaml.custom` with the bookkeeping it uses for `units`
(docs/panel_config_format.md, "Aircraft preferences block"). It is a display
preference, not a FIX key.

GLIDE4 (AER-8850; pyEfis `docs/glide_guidance.md` section 10) delivers the
glide numbers to fix-gateway's glide plugin, which draws no ring until all
four are set (D3: none has a default, and none is given a margin here).
`best_glide_kt` is compiled into `aircraft.ini` as `IAS.Vg`, the best-glide
aux fix-gateway added in GLIDE2; `glide_ratio`, `glide_arrival_height_ft` and
`glide_turn_bank_deg` ride the served `fixgw:` block under the names the
plugin reads from fix-gateway's top-level preferences, and `config-pull`
writes them there (docs/panel_config_format.md, "fix-gateway block: the
glide numbers"). Each is absent when unset. No FIX key is added or changed.
The help text calls the ring an estimate and names the POH as the source of
each number.

**Delivered: the cruise numbers. Stored, not delivered: the reserves, the
alternate allowance and `descent_fpm`.** The six FUELRING3 fields are
delivered through the served `fixgw:` block into the `fuel` plugin's config,
as GLIDE4 delivers the glide numbers, once the plugin reads them: a field
whose plugin side has not merged is stored and not delivered. fix-gateway
`dev` 19e73b7d (2026-12-26, FUELRING2, fix-gateway#680) reads `cruise_ff_gph`
and `cruise_tas_kt`, both or neither, so the block carries them as
`fuel: {cruise_ff_gph, cruise_tas_kt}` when the profile sets both, and
config-pull writes them into `connections/fuel.yaml.custom`
(docs/panel_config_format.md, "fix-gateway block: the cruise numbers"). The
plugin reads none of the three reserves (FUELRING6, #682) or the alternate
allowance (FUELRING8, #684) yet; those ride only in the profile document
(WEB5) that carries the whole profile.
`test/performance_profile.test.mjs` covers each delivered field set and
unset.

## 5b. Takeoff trim (TRIMIND1, AER-9162)

The **Takeoff trim** card edits the trim range to set for takeoff, which
pyEfis's trim indicator (a bar gauge with `bar_style: trim`, pyEfis#1019 and
its `docs/trim_indicator.md`) draws as a green band. Six optional numbers in
`values`: `TRIMP.takeoffLow` / `TRIMP.takeoffHigh`, and the same on `TRIMR`
and `TRIMY`. Each is a percent of the trim's travel from neutral to the stop
on that side, -100 to 100, on the trim key's own scale: positive nose up,
right wing down and nose right (fix-gateway `doc/trim_keys.md`).

- **Aircraft data, as the V-speeds are.** fix-gateway#791 declares
  `takeoffLow` and `takeoffHigh` as aux on the three trim keys, so
  `aircraft.ini` carries them like any other value (section 7) and nothing is
  added to the panel YAML. fix-gateway's schema export has no trim group
  (its group list is curated), so the card is static on the page, not drawn
  from `aircraft_params_schema.json`.
- **Rules** (`public/takeoff_trim.js`, one module for the page and the save
  check): each end within -100 to 100, and the low end below the high end;
  the save refuses either (422). Unset is valid and means no band. One end
  set without the other saves with a warning, since the gauge draws a band
  only when both are set.
- **Version skew.** A fix-gateway without #791 has no such aux. config-pull
  dry-runs a staged `aircraft.ini` through the device's own fix-gateway, which
  refuses the file (`KeyError: Aux name takeoffHigh not found for item
  TRIMP`), so it installs nothing and keeps the last file. The card's help
  says so.
- **Preview.** The editor reads the band from the `aircraft.ini` the device
  is served (`GET /api/devices/:id/preferences`, `fixgw.aircraft_ini`), so a
  trim gauge bound to `TRIMP` shows the range the device will.

`test/aircraft_takeoff_trim.test.mjs` covers the card, the rules on both
sides, and the `aircraft.ini` lines; `test/trim_bar_twin.test.mjs` the
preview.

## 6. UI

New **"Aircraft"** tab in the project view (sibling of the device/panel
list — the user already picks aircraft -> devices; this hangs the
profile on the aircraft):

- Grouped forms per section 3, engine/cylinder/tank counts first (they
  shape the repeated groups).
- **Airspeed arc preview strip**: a live horizontal tape rendering the
  white/green/yellow/red arcs from the current field values — instant
  visual sanity (this is the twin fidelity rule applied to data).
- Validation, hard where physics demands, soft otherwise:
  - ordering: `Vs0 <= Vs < Vno < Vne <= Max`, `Vfe` within
    `[Vs0, Vno]`, warns inside alarms inside Min/Max;
  - units: values are STORED in the FIX database's native units;
    the airspeed group offers a **kt / mph / kph entry selector**
    (default kt — near-universal) so a POH in mph (C170B) or kph
    (European types) can be typed as-published and converted on entry;
    the selector is remembered per profile. Other groups display the
    schema unit label only (no conversion editing in v1);
  - blank = "leave unset" (pyEfis already renders no band for unset
    aux) — explicitly allowed.
- **Panel-preview tie-in**: the editor's airspeed tape/dial/arc-gauge
  twins currently draw sample bands. When the project has a profile,
  the twins read it so the panel preview shows the real arcs. (Small,
  high-delight, keeps both features honest.)

## 6a. Engine-type providers (decided: build generic from day one)

The engine group is a **provider model**, the pattern proven by the
airport-data providers: an engine TYPE selects a parameter template,
and the profile holds one instantiated provider per engine position.

- `piston` (v1): TACH, MAP, OILP, OILT + cylinder group (CHT/EGT,
  free-form cylinder count — radials go to 28, odd counts legal).
- `turbine` (schema reserved, UI later): ITT, N1, N2, torque, fuel
  flow — parameters exist in CAN-FIX; wiring the group is cheap once
  someone needs it.
- `electric` / `hybrid` (schema reserved): motor temp, controller
  temp, pack voltage/current/SOC — CAN-FIX parameter mapping TBD;
  the provider seam is where they will land.

The `aircraft_params_schema.json` exporter emits parameter sets PER
PROVIDER TYPE, so new engine kinds are added in fix-gateway (the
schema authority) and flow to the UI without Worker changes. Engine
count is unbounded in the model; the UI lists engines 1..n with a
type picker each.

## 6b. Fuel-system provider model (added 2026-07-04)

Fuel tank configurations are effectively unbounded (Bill's Bonanza:
4 tanks going on 5; experimentals commonly run a HEADER tank that
feeds the engine while every other tank feeds the header; his tip
tanks transfer into the mains which feed the engine). So fuel is a
provider/topology model, not just a count:

- Each tank carries a **role** (`main`, `aux`, `tip`, `header`,
  `transfer`) and a **feeds** edge: -> engine N, or -> tank N (a
  transfer), or none. That directed graph IS the fuel system.
- Quantities/bands stay per-tank FIX aux (FUELQt Max/lowWarn/
  lowAlarm) as today; the topology lives in the profile's
  `meta.fuel` (schema 2 since FUEL1a, AER-5271: a tank list with
  stable ids, labels, slots and an edge list; the page migrates a
  schema-1 positional array on load) — forward data for fuel totalizer logic, the
  in-EFIS fuel page, and the system diagram (6c). Nothing in
  fix-gateway consumes it yet; the profile is the canonical record.
- Validation: every engine should be fed by at least one tank
  (warning, not error); transfer cycles flagged.
- **Labels, stable tank ids and gauge binding** (FUEL1, proposed
  2026-11-08): see [fuel_provider_model.md](fuel_provider_model.md). It
  covers the per-tank schema, the tank-count path past four, delivery, the
  `aircraft_ref` Prop kind and the build rows. Accepted by Bill on
  2026-11-09.

## 6c. Future: aircraft system ("node") diagram

Direction (Bill, 2026-07-04): the configurator should eventually
render an IT-network-style **node diagram** of the aircraft — fuel
tanks/feed edges (6b), engines, buses/nodes on the CAN-FIX bus,
devices — generated from the profile + device data it already holds.
Pairs naturally with the aircraft-local web server vision (8a): the
same diagram is the aircraft home page's centerpiece. Not scheduled;
recorded so 6b stores topology as a proper graph from day one.

## 7. Compile & delivery (reuses the #65 pipeline)

Compile step (Worker, on publish): profile JSON ->
**`aircraft.ini`** in the exact fixgw init_data dialect, with a
generated header (aircraft name, profile version, timestamp, sha of the
profile JSON).

Delivery rides the device config-pull pipeline being built for panel
YAML (claim-code pairing -> device token -> signed pack ->
`pyefis_data/config_pull.py` fetch + atomic swap):

- The config pack gains a second member: panel screens go to
  `~/makerplane/pyefis/config/…` (existing plan), `aircraft.ini` goes
  to `~/makerplane/fixgw/config/init_data/aircraft.ini`.
- One-time enrolment edit (done by the pull tool, idempotent): append
  `"{CONFIG}/init_data/aircraft.ini"` LAST in `default.yaml ->
  initialization files` — last wins, so the managed profile overrides
  the shipped defaults without touching them.
- Apply = restart `fixgw.service` (init files are read at startup;
  fixgw restart is seconds and pyEfis reconnects tolerantly). The pull
  tool restarts fixgw only when the ini actually changed, and only
  on-ground guarded the same way panel applies will be (open question
  below).
- Trust chain identical to navdata packs: manifest-signed, sha-verified,
  staged, atomic move — a bad download never disturbs the flying
  config.

**As built (ACINI1, AER-5993, 2026-11-18).** Where it differs from the plan
above:

- The "config pack" is the served panel YAML from `GET /device/config`. The
  file rides its `fixgw:` block as `aircraft_ini` with `aircraft_ini_sha256`
  ([panel_config_format.md](panel_config_format.md)). That channel is
  token-authorised HTTPS and **not minisign-signed**: the hash catches a file
  mangled in the YAML layer or a torn write on the device, not a forged
  server. Signing the config channel is its own item.
- No timestamp or profile version in the header: either would make a save
  that changes no value a new file, so a fixgw restart.
- The on-ground guard (Bill's ruling, packet AER-5973: ground/maintenance mode
  only, as AVI-CON-4 requires of every config-write path) is **explicit**:
  `pyefis-data config-pull --maintenance`, run by a person on the ground. The
  boot pull stages the file and changes nothing fixgw reads. Every fixgw
  restart config-pull makes, the ownship one included, takes the same gate.
  An automatic ground test (airspeed or ground speed below some value, a
  weight-on-wheels key) would need a threshold that has not been chosen.
- Before install the staged file is dry-run through fixgw's own database and
  init-file loader, by fixgw's interpreter. One key its database lacks, or a
  value its type refuses, is an exception that stops fixgw at startup (and
  `Restart=always` loops it). After the restart fixgw must keep one PID and
  stay active, or the ini and `default.yaml` are put back.
- The tank count (FUEL1h, AER-6135; [fuel_provider_model.md](fuel_provider_model.md)
  row F8). fixgw has keys only for `FUELQ1..FUELQ<t>`, `t` from its
  `database/variables.yaml` (stock `t: 3`), so an ini naming `FUELQ5` is one
  of those startup-stopping keys. Before the dry run, the install raises `t`
  to the highest slot the ini names, so the dry run checks the raised count.
  `t` is never lowered, so no slot a served config used disappears. A raised
  `t` loads with the old files too (more keys, none written), so it is
  written first. It is put back if the install stops, and on rollback after
  the ini is. A `variables.yaml` the edit cannot change safely keeps the ini
  staged.
- The cylinder count (CYL3, AER-7230). The same edit for `c`: fixgw has
  `CHT1<n>`/`EGT1<n>` only for n up to `c` (stock `c: 6`), and pyEfis's stock
  EMS screens draw one bar per cylinder fixgw defines (CYL2, pyEfis #635).
  The install sets `c` to exactly the highest cylinder slot the ini names,
  raising it for a radial and lowering it for a four (Bill's ruling on
  AER-7212). Lowering is safe because fixgw drops, and logs once, a plugin
  write to a cylinder slot its database lacks (AER-7232). An ini naming no
  cylinder slot leaves `c` alone. Same order, dry run, put-back and rollback
  as `t`.
- The intercom (AUD3, makerplane-data#294). Not from the ini: the profile's
  `meta.intercom` (`stations` 1 to 8, `mixer` `none`, `icom1` or `xplane`;
  fix-gateway `doc/audio_panel_keys.md`) rides in the `fixgw:` block as
  `intercom:`. The install writes it into fixgw's `preferences.yaml.custom`,
  not into `variables.yaml`: `variables: {h: <stations>}` (fix-gateway #408
  applies it over `variables.yaml` by name), `enabled: {AUDIO: true}` and
  `audio_mixer` (fix-gateway #407), plus `audio_aux_duck` when the section
  sets the optional `aux_duck_db` (AUD3b: 10 to 15 dB, fix-gateway AUD0e's
  `AUDAUXDUCK`; absent, nothing is written and fixgw's 12 dB holds). An
  edited shipped file is never updated
  by fixgw again (`server.create_config_dir`), so the `h:` line an earlier
  config-pull (#302) added to `variables.yaml` is removed. The ini's dry run
  passes the same `variables:` to `database.init`, and the intercom is
  written first. Lowering is safe: only the `audio` plugin writes the
  per-station keys, and it drops a saved station above `h`.
- The transponder VFR code (XPDR4, makerplane-data#422). Not from the ini
  and not a FIX key (Architecture A1, AER-8341): the profile's
  `meta.transponder.vfr_code` (four digits 0-7, as a string) rides in the
  `fixgw:` block as `xpdr: {vfr_code: "dddd"}`. The install writes it as
  `vfr_code` in the `xpdr:` block of fixgw's `connections/xplane.yaml`, the
  X-Plane adapter's setting (fix-gateway `plugins/xplane/xpdr.py`, XPDR1),
  quoted and marked. It does not edit a copy fixgw still marks as shipped
  while the adapter there is off, so that file keeps its updates.
- Internet traffic (TFCNET7, makerplane-data#442). Not from the ini and not a
  FIX key: the profile's `meta.internet_traffic` (`enabled`, `provider`
  adsb.fi or adsb.lol, `radius_nm` 1-250, an optional adsb.lol `api_key`)
  rides in the `fixgw:` block as `tfcnet: {provider, radius_nm[, api_key]}`,
  and only while it is enabled. The install writes `enabled: TFCNET: true`
  (marked) in fixgw's `preferences.yaml.custom` and the settings in
  `connections/tfcnet.yaml.custom`, the overlay fixgw lays over the shipped
  connection (`cfg.load_file`), owner-only. It refuses beside a `stratux`
  plugin with `traffic: true`, fixgw's own one-source rule
  (fix-gateway `doc/plugins/tfcnet.md`).
- Where `t` and `c` go (AER-7525). On a fixgw with #408's override they go
  in the same `variables:` block of `preferences.yaml.custom`, as marked
  lines, and `variables.yaml` is not edited, so fixgw keeps updating it. A
  `variables.yaml` an earlier config-pull edited, which differs from fixgw's
  `variables.yaml.dist` only in `t`, `c` and the #302 `h:` line, is handed
  back: its counts move into the preferences, so fixgw's values do not
  change, and the shipped copy is written with fixgw's unedited mtime mark.
  Any other difference is someone's edit and stays. On an older fixgw the
  counts are edited in `variables.yaml`, as before. Rollback restores
  `variables.yaml` with its mtime.

This makes the last un-versioned deployed state (fixgw config's
aircraft numbers) versioned, signed and reproducible.

## 8. CAN-FIX proper (Phase D, exploratory)

On an aircraft with real CAN-FIX nodes (EFIS gauges, engine monitors),
some of these values live in node EEPROM. Two integration paths, in
order of likelihood:

1. **Gateway remains authority** (recommended default): fixgw holds the
   profile and publishes aux to consumers; nodes that need a limit
   (e.g. a standalone CHT alarm) are configured via
2. **Node configuration writes**: a fixgw utility (or configurator
   button when the device link exists) issues CAN-FIX
   node-configuration set/query commands per canfix-spec, sourcing the
   same profile. Needs per-node-type mapping tables — spec'd only when
   real hardware shows up.

The profile schema carrying CAN-FIX parameter IDs from day one is what
keeps this door open without rework.

## 8a. Future state: the aircraft's own interface (recorded, not v1)

Direction from Bill (2026-07-04), recorded here so the seams are cut
in the right places:

- fix-gateway is where you "talk to the aircraft" — long-term it
  should run a **local web server on the plane**: the aircraft's "home
  page", reachable from a laptop or phone on the aircraft's network,
  showing everything about the machine (live FIX values, node status,
  data currency, this parameter profile, logs).
- That implies **robust debugging and flight-data capture** in
  fix-gateway itself: structured logging / recording of bus traffic
  and FIX values, retrievable from the home page. (fixgw already runs
  headless under systemd on the Pi; a UI has never been required —
  keep it that way, the web page IS the UI.)
- There will be **overlap between the cloud configurator and the
  aircraft-local server** (both render aircraft state and this
  profile). Design for it: keep the profile JSON + params schema as
  self-contained artifacts a local server could serve/edit and later
  sync, rather than burying them in Worker-only code.

None of this is a first-pass deliverable; it shapes naming and file
formats now (self-describing `aircraft.ini` header, profile JSON as
the canonical artifact, schema from fix-gateway) so the local-server
future does not require a migration.

**Delivered (WEB5, makerplane-data#334):** the active profile now rides on
every served config as a `profile:` document with its schema version,
profile version and sha256, and config-pull installs it as
`<pyEfis config dir>/aircraft_profile.json` (default
`~/makerplane/pyefis/config/aircraft_profile.json`). That file is where an
on-aircraft reader takes the profile from; format and rules in
`panel_config_format.md`, "The aircraft profile document". Its JSON
Schema is `aircraft_profile.schema.json` (`aircraft_profile_schema.md`).
The params
schema is not delivered: fix-gateway exports it itself
(`src/fixgw/tools/export_param_schema.py`), so the device makes its own
copy.

## 9. Phases

- **Phase A — profile editing (no delivery).** Schema exporter in
  fix-gateway + R2 upload; D1 table + API; Aircraft tab UI with groups,
  validation, arc preview strip; templates + ini import. *Editable and
  saveable, downloadable as aircraft.ini for manual install (useful
  immediately on the bench).* ~2-3 sessions.
- **Phase B — panel-preview tie-in.** Airspeed/gauge twins read the
  active profile. ~half session, can ride with A.
- **Phase C — delivery.** Depends on #65 device pairing shipping for
  panels; adds the second pack member, enrolment edit, fixgw restart
  handling, on-Pi end-to-end proof. ~1-2 sessions after #65.
- **Phase D — CAN-FIX node config.** Hardware-gated exploration.

## 10. Decisions (Bill, 2026-07-04)

1. **Units**: airspeed group gets a **kt / mph / kph** entry selector
   (European builders included), **default kt** — used almost
   universally. Values stored in FIX native units; selector converts
   on entry and is remembered per profile. (Folded into section 6.)
2. **Min/Max ownership**: keep in the profile, pre-filled from
   templates, de-emphasized in the UI — as proposed.
3. **Apply semantics**: **auto-restart of fixgw on config pull is
   acceptable** (it already runs headless in the background on the
   Pi). The larger direction this surfaced — fixgw as the aircraft's
   local web server with robust debugging and flight-data capture —
   is recorded in section 8a as future state, not first pass.
4. **Multiplicity**: build **generic from the start** — multiple
   engines, free-form cylinder counts (radials: odd counts, up to
   28), and an **engine-type provider model** (piston now; turbine /
   electric / hybrid seams reserved). Section 6a.
5. **Templates**: ship **Lycoming O-320** (RV-ish) and **O-360**
   profiles first, plus a **Continental O-470**; c170b already exists
   in-tree as reference data.
6. **AOA calibration**: tentatively lives here — **placeholder group
   in v1**, values firmed up when the OnSpeed/AOA integration lands.
