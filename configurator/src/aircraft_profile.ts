// SPDX-License-Identifier: AGPL-3.0-or-later
// Server-side checks on an aircraft profile before it is saved
// (docs/canfix_configurator.md section 5).
//
// Pure functions; the imports are pure too, so node:test can load this file
// directly.

import { ownshipErrors } from "./ownship.ts";
import { fuelCheck } from "./fuel_profile.ts";
import { intercomErrors } from "../public/intercom.js";
import { transponderErrors } from "../public/transponder.js";
import { internetTrafficErrors } from "../public/internet_traffic.js";
import { takeoffTrimErrors } from "../public/takeoff_trim.js";
import { withFuelTotal, withHottest } from "../public/aircraft_ini.js";

export const MAX_PROFILE_BYTES = 256 * 1024;

export type ProfileCheck =
  | { ok: true; text: string }
  | { ok: false; status: 400 | 413 | 422; error: string; errors?: string[] };

export const SPEED_UNITS = ["kt", "mph", "kph"] as const;
export const BARO_UNITS = ["inHg", "hPa"] as const;
// The aircraft category (NRSTHELI1): delivered as preferences.aircraft.category
// (device_prefs.ts); pyEfis leaves heliports off a fixed-wing aircraft's
// nearest-airport list. public/aircraft.html writes fixed_wing by default.
export const AIRCRAFT_CATEGORIES = ["fixed_wing", "rotorcraft"] as const;

// Section 6 ordering. Each chain is checked over every pair of values present,
// not only neighbours, so a blank in the middle (blank = "leave unset", which
// is allowed) cannot hide an inversion. A pair is strict if any link between
// them is "<". public/aircraft.html carries a copy of these chains and of
// chainErrors() so the form refuses exactly what the save does
// (test/aircraft_speed_order.test.mjs).
type Link = "<=" | "<";
const AIRSPEED_CHAIN: [string, Link][] = [
  ["Vs0", "<="], ["Vs", "<"], ["Vno", "<"], ["Vne", "<="], ["Max", "<="],
];
const VFE_CHAIN: [string, Link][] = [["Vs0", "<="], ["Vfe", "<="], ["Vno", "<="]];
// Warns inside alarms inside Min/Max, for every banded key instance.
const BAND_CHAIN: [string, Link][] = [
  ["Min", "<="], ["lowAlarm", "<="], ["lowWarn", "<="],
  ["highWarn", "<="], ["highAlarm", "<="], ["Max", "<="],
];

// `mark`, when given, is called with both keys of every pair that fails.
function chainErrors(values: Record<string, unknown>, inst: string,
                     chain: [string, Link][], mark?: (key: string) => void): string[] {
  const errs: string[] = [];
  for (let i = 0; i < chain.length; i++) {
    const a = values[`${inst}.${chain[i][0]}`];
    if (typeof a !== "number") continue;
    let strict = false;
    for (let j = i + 1; j < chain.length; j++) {
      strict = strict || chain[j - 1][1] === "<";
      const b = values[`${inst}.${chain[j][0]}`];
      if (typeof b !== "number") continue;
      if (strict ? !(a < b) : !(a <= b)) {
        errs.push(`${inst}: ${chain[i][0]} (${a}) must be ${strict ? "<" : "<="} `
                  + `${chain[j][0]} (${b})`);
        mark?.(`${inst}.${chain[i][0]}`); mark?.(`${inst}.${chain[j][0]}`);
      }
    }
  }
  return errs;
}

// The Performance section, `meta.performance` (PERF1, docs/canfix_configurator.md
// section 5a): twelve optional numbers, each absent when unset. No defaults, no
// tables. min_runway_ft reaches the device as the served preferences'
// nearest.min_runway_ft (NRSTRWY1, device_prefs.ts); the four glide numbers
// reach fix-gateway's glide plugin (GLIDE4): best_glide_kt as IAS.Vg in
// aircraft.ini (public/aircraft_ini.js), the other three in the served fixgw
// block under the plugin's preference names. best_glide_kt and cruise_tas_kt
// are stored in knots, the FIX native unit of IAS, so best glide compares
// straight against IAS.Vs and IAS.Vno. The three reserves, the cruise flow and
// TAS and the alternate allowance (FUELRING3, pyEfis docs/fuel_range_rings.md
// section 3.1) are the fuel plugin's: the cruise flow and TAS reach it in the
// served fixgw block when both are set (FUELRING2, device_prefs.ts); the rest
// are stored and not delivered until its side reads them. The autopilot's two
// vertical-speed limits (VSLIM2) reach fix-gateway in the served fixgw block
// under their own names when set (device_prefs.ts); unset, the gateway keeps
// its own defaults, VSLIM1's 2,500 fpm down and 4,000 fpm up, which are also
// the highest each may be (AP_VS_LIMITS). public/aircraft.html carries a copy
// of PERF_FIELDS, LEGACY_PERF_FIELDS, AP_VS_LIMITS and performanceErrors()
// (test/performance_profile.test.mjs holds them equal).
export const PERF_FIELDS: [string, string][] = [
  ["best_glide_kt", "Best-glide speed"],
  ["glide_ratio", "Glide ratio"],
  ["glide_arrival_height_ft", "Glide arrival height"],
  ["glide_turn_bank_deg", "Glide turn bank"],
  ["reserve_day_vfr_min", "Reserve, day VFR"],
  ["reserve_night_vfr_min", "Reserve, night VFR"],
  ["reserve_ifr_min", "Reserve, IFR"],
  ["cruise_ff_gph", "Cruise fuel flow"],
  ["cruise_tas_kt", "Cruise true airspeed"],
  ["alternate_allowance_gal", "Alternate allowance"],
  ["min_runway_ft", "Minimum runway length"],
  ["descent_fpm", "Descent rate"],
  ["ap_max_descent_fpm", "Autopilot maximum descent rate"],
  ["ap_max_climb_fpm", "Autopilot maximum climb rate"],
];

// The range each autopilot vertical-speed limit may take, in fpm (VSLIM2): the
// ceiling is VSLIM1's default, so a profile can tighten the limit and never
// widen it. The descent floor is 2,000 fpm, FGCSPD's idle underspeed-protection
// descent: fix-gateway holds every vertical target inside the limit, and a
// lower one would cap that descent and could stall the airplane while coupled
// after an engine failure (Safety and Compliance, AER-9308). A lower floor needs
// a fix-gateway exemption first. The climb floor keeps a climb the autopilot can
// still fly.
export const AP_VS_LIMITS: Record<string, [number, number]> = {
  ap_max_descent_fpm: [2000, 2500],
  ap_max_climb_fpm: [500, 4000],
};

// PERF1's single reserve, which the three reserves replace (FUELRING3). It
// reached no device, and the page copies it into all three when it loads a
// profile that has it; the PUT still takes it, so a profile saved before
// FUELRING3 saves again unedited, under the same check as any other field.
export const LEGACY_PERF_FIELDS: [string, string][] = [
  ["reserve_min", "Reserve"],
];

// `mark`, when given, is called with the field name of every error.
export function performanceErrors(meta: any, values: any,
                                  mark?: (field: string) => void): string[] {
  const errs: string[] = [];
  const perf = meta && meta.performance;
  if (perf === undefined) return errs;
  if (!perf || typeof perf !== "object" || Array.isArray(perf))
    return ["meta.performance must be an object"];
  const fields = [...PERF_FIELDS, ...LEGACY_PERF_FIELDS];
  const known = new Map(fields);
  for (const k of Object.keys(perf))
    if (!known.has(k)) errs.push(`meta.performance: unknown field ${k}`);
  for (const [k, label] of fields) {
    const v = perf[k];
    if (v === undefined) continue;
    if (typeof v !== "number" || !Number.isFinite(v) || v <= 0) {
      errs.push(`${label}: must be a number above 0`); mark?.(k);
    }
  }
  // The glide plugin reads a bank of 90 deg or more as unset.
  const bank = perf.glide_turn_bank_deg;
  if (typeof bank === "number" && Number.isFinite(bank) && bank >= 90) {
    errs.push(`Glide turn bank (${bank} deg) must be below 90 deg`); mark?.("glide_turn_bank_deg");
  }
  // The autopilot's vertical-speed limits inside their ranges.
  for (const [k, [lo, hi]] of Object.entries(AP_VS_LIMITS)) {
    const v = perf[k];
    if (typeof v === "number" && Number.isFinite(v) && v > 0 && (v < lo || v > hi)) {
      errs.push(`${known.get(k)} (${v} fpm) must be ${lo} to ${hi} fpm`); mark?.(k);
    }
  }
  // Best glide inside [Vs, Vno], against whichever of the two is set.
  const vg = perf.best_glide_kt, V = values && typeof values === "object" ? values : {};
  if (typeof vg === "number" && Number.isFinite(vg) && vg > 0) {
    const vs = V["IAS.Vs"], vno = V["IAS.Vno"];
    if (typeof vs === "number" && vg < vs) {
      errs.push(`Best-glide speed (${vg} kt) must be at least Vs (${vs} kt)`); mark?.("best_glide_kt");
    }
    if (typeof vno === "number" && vg > vno) {
      errs.push(`Best-glide speed (${vg} kt) must be at most Vno (${vno} kt)`); mark?.("best_glide_kt");
    }
  }
  return errs;
}

// Every rule the profile breaks, as a user-facing line; [] when it is valid.
export function aircraftProfileErrors(profile: object): string[] {
  const errs: string[] = [];
  const p = profile as { meta?: unknown; values?: unknown };

  const meta = (p.meta ?? {}) as Record<string, unknown>;
  if (typeof meta !== "object" || Array.isArray(meta)) errs.push("meta must be an object");
  else {
    if (meta.speed_unit !== undefined
        && !(SPEED_UNITS as readonly unknown[]).includes(meta.speed_unit))
      errs.push(`meta.speed_unit must be one of ${SPEED_UNITS.join(", ")}`);
    if (meta.baro_unit !== undefined
        && !(BARO_UNITS as readonly unknown[]).includes(meta.baro_unit))
      errs.push(`meta.baro_unit must be one of ${BARO_UNITS.join(", ")}`);
    if (meta.category !== undefined
        && !(AIRCRAFT_CATEGORIES as readonly unknown[]).includes(meta.category))
      errs.push(`meta.category must be one of ${AIRCRAFT_CATEGORIES.join(", ")}`);
    errs.push(...ownshipErrors(meta));
    // Fuel warnings (an unfed engine, a transfer cycle) are the page's to
    // show; only the errors refuse the save.
    errs.push(...fuelCheck(meta, p.values).errors);
    errs.push(...intercomErrors(meta));
    errs.push(...transponderErrors(meta));
    errs.push(...internetTrafficErrors(meta));
    errs.push(...performanceErrors(meta, p.values));
  }

  const values = (p.values ?? {}) as Record<string, unknown>;
  if (typeof values !== "object" || Array.isArray(values)) {
    errs.push("values must be an object");
    return errs;
  }
  // Stored in the FIX database's native units; blank is an absent key.
  for (const [k, v] of Object.entries(values))
    if (typeof v !== "number" || !Number.isFinite(v))
      errs.push(`${k} must be a number`);

  errs.push(...chainErrors(values, "IAS", AIRSPEED_CHAIN));
  errs.push(...chainErrors(values, "IAS", VFE_CHAIN));
  // The takeoff trim ranges (TRIMIND1): within the trim scale, low below high.
  errs.push(...takeoffTrimErrors(values));
  // Bands as aircraft.ini carries them: a hottest-cylinder aux left blank
  // follows the every-cylinder value, so an override is ordered against it;
  // a blank total fuel aux follows the tanks (FUELT1).
  const bands = withFuelTotal(withHottest(values), meta);
  const insts = new Set(Object.keys(bands).map(k => k.split(".")[0]));
  for (const inst of insts)
    if (inst !== "IAS") errs.push(...chainErrors(bands, inst, BAND_CHAIN));
  return errs;
}

// The PUT /api/projects/:id/aircraft body -> the JSON text to store, or the
// HTTP status and message to refuse it with.
export function checkAircraftProfilePut(body: unknown): ProfileCheck {
  const profile = (body as { profile?: unknown } | null)?.profile;
  if (!profile || typeof profile !== "object")
    return { ok: false, status: 400, error: "profile object required" };
  const text = JSON.stringify(profile);
  if (text.length > MAX_PROFILE_BYTES)
    return { ok: false, status: 413, error: "profile too large" };
  const errors = aircraftProfileErrors(profile);
  if (errors.length)
    return { ok: false, status: 422, error: "profile fails validation", errors };
  return { ok: true, text };
}
