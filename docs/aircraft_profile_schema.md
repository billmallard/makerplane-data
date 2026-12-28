# The aircraft profile document and its JSON Schema (WEB5)

The aircraft profile is the configurator's record of one aircraft: units,
identity, fuel system, intercom, transponder, internet traffic, performance
figures and FIX parameter values. It is stored in the configurator (D1) and, since WEB5
(makerplane-data#334), delivered to each of the aircraft's devices as
`aircraft_profile.json` (where it lives and how it gets there:
`panel_config_format.md`, "The aircraft profile document").

[`aircraft_profile.schema.json`](aircraft_profile.schema.json) describes the
document, so something other than the configurator can check one: a
reader on the aircraft (WEB1b), a local server (`canfix_configurator.md`
section 8a), a builder's own script. It is JSON Schema 2020-12 and uses
only core keywords, so any validator reads it.

## Versioning

The document carries `schema_version`; the schema's `$id` is
`makerplane.aircraft_profile/<n>` and it requires `schema_version` to be
`<n>`. Version 1 is the only version so far. A change that makes an existing
profile invalid, or gives a field a new meaning, is a new version: a new
schema file, and the configurator writes the new number. Adding an optional
field the old schema already allows (an unlisted `meta` key) is not.

`meta.category` (NRSTHELI1, `fixed_wing` or `rotorcraft`) was added within
version 1. It narrows a key the schema used to leave unchecked, but no
profile could have held it: the aircraft page never wrote it before, and
the save now refuses any other value.

`meta.performance.glide_arrival_height_ft` (ft, above 0) and
`meta.performance.glide_turn_bank_deg` (deg, above 0 and below 90) were
added within version 1 (GLIDE4), beside the section's five figures
(`best_glide_kt`, `glide_ratio`, `reserve_min`, `min_runway_ft`,
`descent_fpm`). No existing profile becomes invalid. The section allows no
other key, so a reader holding an older copy of the schema refuses a
profile that sets either: take the current file.

`meta.performance.reserve_day_vfr_min`, `reserve_night_vfr_min`,
`reserve_ifr_min` (minutes), `cruise_ff_gph` (US gal/hr), `cruise_tas_kt`
(kt) and `alternate_allowance_gal` (US gal), each above 0, were added within
version 1 (FUELRING3, makerplane-data#454). They replace `reserve_min`,
which stays valid: no existing profile becomes invalid, and the aircraft
page copies a stored `reserve_min` into the three reserves when it loads the
profile. As for GLIDE4, an older copy of the schema refuses a profile that
sets any of the six.

`meta.performance.ap_max_descent_fpm` (fpm, 2,000 to 2,500) and
`ap_max_climb_fpm` (fpm, 500 to 4,000), the autopilot's vertical-speed
limits, were added within version 1 (VSLIM2, makerplane-data#500). No
existing profile becomes invalid; as for GLIDE4, an older copy of the schema
refuses a profile that sets either.

The configurator never wrote `schema_version` as required, so a profile
saved without it is served with `1` (`deviceProfile`,
`configurator/src/device_prefs.ts`).

## What the schema checks, and what only the configurator checks

The configurator's save (`configurator/src/aircraft_profile.ts`) is the
authority. The schema refuses every profile the save refuses, except the
rules below, which relate two fields or measure a label; it accepts every
profile the save accepts, except three differences.

**Beyond the schema** (the save refuses, the schema accepts):

- The airspeed and band ordering of `canfix_configurator.md` section 6
  (`Vs0 <= Vs < Vno < Vne <= Max`, `Vfe` within `[Vs0, Vno]`,
  `Min <= lowAlarm <= lowWarn <= highWarn <= highAlarm <= Max`).
- A registration starting with N must be an assignable US N-number.
- Tank ids, slots, and labels (ignoring case) are unique.
- A tank label fits every stock pyEfis tank bar (`public/fuel_label.js`).
- With a capacity, `FUELQ<slot>.Max` is `capacity - unusable`; `unusable`
  is below the capacity, and above 0 only with one.
- With a capacity, `FUELQ<slot>.redDepth` is `unusable` when that exceeds
  the greater of 1 gal or 5 % of the capacity, and absent otherwise.
- A feed names an engine within `meta.engines`, or a tank that exists and
  is not the feeding tank.
- `meta.performance.best_glide_kt` lies within `[IAS.Vs, IAS.Vno]`.
- A takeoff trim end (`TRIMP`, `TRIMR`, `TRIMY` `.takeoffLow` and
  `.takeoffHigh`) lies within -100 to 100, and the low end is below the high
  end (`public/takeoff_trim.js`, TRIMIND1).
- The 256 KB size limit.

**Differences** (the save accepts, the schema refuses):

- No `schema_version`: the save does not require it. Delivery supplies it,
  so every delivered file has one.
- A `schema_version` other than 1: the save does not check it.
- `meta: null` (and `values: null`): the save reads null as absent. The
  aircraft page never writes either.

## The shared fixture set

`tests/fixtures/aircraft_profile_cases.json` holds the cases both sides are
held to, each with a `kind`: `valid` (both accept), `refused` (both
refuse), `beyond` and `difference` (as above, each naming its rule).
`configurator/test/aircraft_profile_schema.test.mjs` runs every case
through the save check and the schema. The configurator's existing profile
validation tests also check each profile they save against the schema,
through `configurator/test/support/profile_schema.mjs`, so a schema
stricter than the save fails them.

The schema states the format of a document. Nothing in it says the
values are right for an aircraft: they come from the builder and the POH,
and the configurator page says so where they are entered.
