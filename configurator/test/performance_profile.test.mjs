// SPDX-License-Identifier: AGPL-3.0-or-later
//
// PERF1 / AER-7736 (docs/canfix_configurator.md section 5a): the Performance
// section, meta.performance. Runs the REAL performanceErrors() and entry
// helpers out of aircraft.html (brace-matched, not reimplemented) against the
// REAL src/aircraft_profile.ts the PUT calls, over one table, the way
// fuel_profile.test.mjs holds the fuel check.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { extractConst, extractFunction } from "./support/extract.mjs";
import { performanceErrors as serverPerformanceErrors, PERF_FIELDS, LEGACY_PERF_FIELDS, AP_VS_LIMITS }
  from "../src/aircraft_profile.ts";
import { checkAircraftProfilePut, profileSchemaErrors } from "./support/profile_schema.mjs";
import { devicePreferences, deviceFixgw, serveDeviceConfig } from "../src/device_prefs.ts";
import { buildAircraftIni } from "../public/aircraft_ini.js";

const SRC = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)),
  "..", "public", "aircraft.html"), "utf8");
const CONSTS = ["KT", "PERF_FIELDS", "LEGACY_PERF_FIELDS", "RESERVES", "PERF_SPEEDS",
                "AP_VS_LIMITS", "AP_PISTON_CLIMB_FPM"];
const FNS = ["performanceErrors", "performanceWarnings", "perfToDisplay", "perfToNative", "setPerformance", "migratePerformance"];
// perfToDisplay/perfToNative read the page's global profile; the test sets it.
const page = new Function(
  CONSTS.map(n => extractConst(SRC, n)).join("\n") + "\n"
  + FNS.map(n => extractFunction(SRC, n)).join("\n") + "\n"
  + "let profile;\n"
  + "return { " + FNS.join(", ") + ", " + CONSTS.join(", ")
  + ", use(p) { profile = p; } };")();

const clone = o => JSON.parse(JSON.stringify(o));

test("the page's field list is the server's", () => {
  assert.deepEqual(page.PERF_FIELDS, PERF_FIELDS);
  assert.deepEqual(page.LEGACY_PERF_FIELDS, LEGACY_PERF_FIELDS);
  // FUELRING3's names are the contract with fix-gateway's fuel plugin.
  assert.deepEqual(PERF_FIELDS.map(f => f[0]),
    ["best_glide_kt", "glide_ratio", "glide_arrival_height_ft", "glide_turn_bank_deg",
     "reserve_day_vfr_min", "reserve_night_vfr_min", "reserve_ifr_min",
     "cruise_ff_gph", "cruise_tas_kt", "alternate_allowance_gal",
     "min_runway_ft", "descent_fpm", "ap_max_descent_fpm", "ap_max_climb_fpm"]);
  assert.deepEqual(LEGACY_PERF_FIELDS.map(f => f[0]), ["reserve_min"]);
  // VSLIM2: the ranges, which tests/test_config_pull_vs_limits.py pins too.
  assert.deepEqual(page.AP_VS_LIMITS, AP_VS_LIMITS);
  assert.deepEqual(AP_VS_LIMITS, { ap_max_descent_fpm: [2000, 2500], ap_max_climb_fpm: [500, 4000] });
});

// ---- validation: one table, both copies ----------------------------------------
const SPEEDS = { "IAS.Vs0": 45, "IAS.Vs": 50, "IAS.Vno": 122, "IAS.Vne": 139 };
const FUEL = { reserve_day_vfr_min: 30, reserve_night_vfr_min: 45, reserve_ifr_min: 45,
  cruise_ff_gph: 9.5, cruise_tas_kt: 142, alternate_allowance_gal: 2.5 };
const ALL = { best_glide_kt: 70, glide_ratio: 9, glide_arrival_height_ft: 1000,
  glide_turn_bank_deg: 30, ...FUEL, min_runway_ft: 2000, descent_fpm: 500 };

const CASES = [
  // [name, meta, values, error regex or null, fields the page marks]
  ["no performance section", {}, SPEEDS, null, []],
  ["all twelve set", { performance: ALL }, SPEEDS, null, []],
  ["one field set", { performance: { reserve_ifr_min: 45 } }, {}, null, []],
  ["a pre-FUELRING3 reserve still saves", { performance: { reserve_min: 30 } }, {}, null, []],
  ["the old reserve beside the new", { performance: { reserve_min: 30, reserve_day_vfr_min: 30 } }, {}, null, []],
  ["fractional fuel numbers", { performance: { cruise_ff_gph: 8.7, alternate_allowance_gal: 1.5 } }, {}, null, []],
  ["an empty section", { performance: {} }, {}, null, []],
  ["fractional values", { performance: { glide_ratio: 8.5, best_glide_kt: 68.7 } }, SPEEDS, null, []],
  ["not an object", { performance: [] }, {}, /^meta\.performance must be an object$/, []],
  ["null section", { performance: null }, {}, /^meta\.performance must be an object$/, []],
  ["an unknown field", { performance: { cruise_tas: 140 } }, {},
    /^meta\.performance: unknown field cruise_tas$/, []],
  ["zero", { performance: { glide_ratio: 0 } }, {}, /^Glide ratio: must be a number above 0$/, ["glide_ratio"]],
  ["negative", { performance: { descent_fpm: -500 } }, {}, /^Descent rate: must be a number above 0$/, ["descent_fpm"]],
  ["a string", { performance: { reserve_min: "45" } }, {}, /^Reserve: must be a number above 0$/, ["reserve_min"]],
  ["day VFR reserve zero", { performance: { reserve_day_vfr_min: 0 } }, {},
    /^Reserve, day VFR: must be a number above 0$/, ["reserve_day_vfr_min"]],
  ["night VFR reserve a string", { performance: { reserve_night_vfr_min: "45" } }, {},
    /^Reserve, night VFR: must be a number above 0$/, ["reserve_night_vfr_min"]],
  ["IFR reserve negative", { performance: { reserve_ifr_min: -45 } }, {},
    /^Reserve, IFR: must be a number above 0$/, ["reserve_ifr_min"]],
  ["cruise flow zero", { performance: { cruise_ff_gph: 0 } }, {},
    /^Cruise fuel flow: must be a number above 0$/, ["cruise_ff_gph"]],
  ["cruise TAS null", { performance: { cruise_tas_kt: null } }, {},
    /^Cruise true airspeed: must be a number above 0$/, ["cruise_tas_kt"]],
  ["alternate allowance zero", { performance: { alternate_allowance_gal: 0 } }, {},
    /^Alternate allowance: must be a number above 0$/, ["alternate_allowance_gal"]],
  ["null field", { performance: { min_runway_ft: null } }, {},
    /^Minimum runway length: must be a number above 0$/, ["min_runway_ft"]],
  ["arrival height zero", { performance: { glide_arrival_height_ft: 0 } }, {},
    /^Glide arrival height: must be a number above 0$/, ["glide_arrival_height_ft"]],
  ["turn bank negative", { performance: { glide_turn_bank_deg: -30 } }, {},
    /^Glide turn bank: must be a number above 0$/, ["glide_turn_bank_deg"]],
  ["turn bank 90", { performance: { glide_turn_bank_deg: 90 } }, {},
    /^Glide turn bank \(90 deg\) must be below 90 deg$/, ["glide_turn_bank_deg"]],
  ["turn bank just below 90", { performance: { glide_turn_bank_deg: 89.5 } }, {}, null, []],
  ["fractional glide numbers", { performance: { glide_arrival_height_ft: 750.5, glide_turn_bank_deg: 22.5 } },
    {}, null, []],
  ["best glide below Vs", { performance: { best_glide_kt: 49 } }, SPEEDS,
    /^Best-glide speed \(49 kt\) must be at least Vs \(50 kt\)$/, ["best_glide_kt"]],
  ["best glide above Vno", { performance: { best_glide_kt: 123 } }, SPEEDS,
    /^Best-glide speed \(123 kt\) must be at most Vno \(122 kt\)$/, ["best_glide_kt"]],
  ["best glide at Vs", { performance: { best_glide_kt: 50 } }, SPEEDS, null, []],
  ["best glide at Vno", { performance: { best_glide_kt: 122 } }, SPEEDS, null, []],
  ["best glide with no Vs or Vno", { performance: { best_glide_kt: 300 } }, { "IAS.Vne": 139 }, null, []],
  ["only Vs set", { performance: { best_glide_kt: 40 } }, { "IAS.Vs": 50 },
    /must be at least Vs \(50 kt\)$/, ["best_glide_kt"]],
  ["only Vno set", { performance: { best_glide_kt: 130 } }, { "IAS.Vno": 122 },
    /must be at most Vno \(122 kt\)$/, ["best_glide_kt"]],
  // VSLIM2: the autopilot's vertical-speed limits.
  ["both autopilot limits", { performance: { ap_max_descent_fpm: 2200, ap_max_climb_fpm: 1200 } },
    {}, null, []],
  ["autopilot limits at their ceilings", { performance: { ap_max_descent_fpm: 2500, ap_max_climb_fpm: 4000 } },
    {}, null, []],
  ["autopilot limits at their floors", { performance: { ap_max_descent_fpm: 2000, ap_max_climb_fpm: 500 } },
    {}, null, []],
  ["a 6,000 fpm descent limit", { performance: { ap_max_descent_fpm: 6000 } }, {},
    /^Autopilot maximum descent rate \(6000 fpm\) must be 2000 to 2500 fpm$/, ["ap_max_descent_fpm"]],
  ["a descent limit just past its ceiling", { performance: { ap_max_descent_fpm: 2500.5 } }, {},
    /^Autopilot maximum descent rate \(2500\.5 fpm\) must be 2000 to 2500 fpm$/, ["ap_max_descent_fpm"]],
  // AER-9308: below 2,000 fpm the limit would cap FGCSPD's protection descent.
  ["a descent limit below 2,000 fpm", { performance: { ap_max_descent_fpm: 1999 } }, {},
    /^Autopilot maximum descent rate \(1999 fpm\) must be 2000 to 2500 fpm$/, ["ap_max_descent_fpm"]],
  ["a 500 fpm descent limit", { performance: { ap_max_descent_fpm: 500 } }, {},
    /^Autopilot maximum descent rate \(500 fpm\) must be 2000 to 2500 fpm$/, ["ap_max_descent_fpm"]],
  ["a climb limit past its ceiling", { performance: { ap_max_climb_fpm: 4001 } }, {},
    /^Autopilot maximum climb rate \(4001 fpm\) must be 500 to 4000 fpm$/, ["ap_max_climb_fpm"]],
  ["a climb limit below its floor", { performance: { ap_max_climb_fpm: 100 } }, {},
    /^Autopilot maximum climb rate \(100 fpm\) must be 500 to 4000 fpm$/, ["ap_max_climb_fpm"]],
  ["a negative descent limit", { performance: { ap_max_descent_fpm: -2000 } }, {},
    /^Autopilot maximum descent rate: must be a number above 0$/, ["ap_max_descent_fpm"]],
];

for (const [name, meta, values, errRe, marked] of CASES) {
  test(`performance check: ${name}`, () => {
    const pageMarks = [], serverMarks = [];
    const server = serverPerformanceErrors(clone(meta), clone(values), k => serverMarks.push(k));
    assert.deepEqual(page.performanceErrors(clone(meta), clone(values), k => pageMarks.push(k)), server,
                     "the page's copy says exactly what the server says");
    assert.deepEqual(pageMarks, serverMarks);
    assert.deepEqual([...new Set(serverMarks)], marked);
    if (errRe) assert.ok(server.some(e => errRe.test(e)), JSON.stringify(server));
    else assert.deepEqual(server, []);
    // The PUT refuses exactly these.
    const r = checkAircraftProfilePut({ profile: { meta: clone(meta), values: clone(values) } });
    assert.equal(r.ok, !errRe, JSON.stringify(r.errors));
    if (errRe) { assert.equal(r.status, 422); assert.ok(r.errors.some(e => errRe.test(e))); }
  });
}

// ---- entry -----------------------------------------------------------------------
test("best glide is entered in the speed unit and stored in knots", () => {
  const meta = { speed_unit: "mph" };
  page.use({ meta });
  page.setPerformance(meta, "best_glide_kt", "80.55");
  assert.ok(Math.abs(meta.performance.best_glide_kt - 80.55 / 1.15078) < 1e-9);
  assert.equal(Math.round(page.perfToDisplay("best_glide_kt", meta.performance.best_glide_kt) * 100) / 100, 80.55);
  meta.speed_unit = "kph";
  page.setPerformance(meta, "best_glide_kt", "130");
  assert.ok(Math.abs(meta.performance.best_glide_kt - 130 / 1.852) < 1e-9);
});

test("cruise TAS is entered in the speed unit and stored in knots", () => {
  const meta = { speed_unit: "mph" };
  page.use({ meta });
  page.setPerformance(meta, "cruise_tas_kt", "163.4");
  assert.ok(Math.abs(meta.performance.cruise_tas_kt - 163.4 / 1.15078) < 1e-9);
  assert.equal(Math.round(page.perfToDisplay("cruise_tas_kt", meta.performance.cruise_tas_kt) * 10) / 10, 163.4);
  meta.speed_unit = "kt";
  page.setPerformance(meta, "cruise_tas_kt", "142");
  assert.equal(meta.performance.cruise_tas_kt, 142);
});

test("the other fields are stored as typed, in any speed unit", () => {
  const meta = { speed_unit: "kph" };
  page.use({ meta });
  page.setPerformance(meta, "glide_ratio", "9.2");
  page.setPerformance(meta, "reserve_night_vfr_min", " 45 ");
  page.setPerformance(meta, "cruise_ff_gph", "9.5");
  page.setPerformance(meta, "alternate_allowance_gal", "2");
  page.setPerformance(meta, "min_runway_ft", "2400");
  page.setPerformance(meta, "descent_fpm", "500");
  assert.deepEqual(meta.performance,
    { glide_ratio: 9.2, reserve_night_vfr_min: 45, cruise_ff_gph: 9.5, alternate_allowance_gal: 2,
      min_runway_ft: 2400, descent_fpm: 500 });
});

test("blank unsets a field, and an empty section is removed", () => {
  const meta = { speed_unit: "kt" };
  page.use({ meta });
  page.setPerformance(meta, "reserve_ifr_min", "30");
  page.setPerformance(meta, "glide_ratio", "8");
  page.setPerformance(meta, "reserve_ifr_min", "");
  assert.deepEqual(meta.performance, { glide_ratio: 8 });
  page.setPerformance(meta, "glide_ratio", "  ");
  assert.equal("performance" in meta, false);
});

test("no field has a default: a new profile carries no performance section", () => {
  const init = /let profile = \{[^;]+;/.exec(SRC)[0];
  assert.doesNotMatch(init, /performance/);
  const card = SRC.slice(SRC.indexOf('<div class="card" id="performance">'), SRC.indexOf('<div id="groups">'));
  assert.ok(card.length > 0);
  assert.doesNotMatch(card, /placeholder|value=/, "no input is pre-filled or hinted with a number");
  assert.match(card, /91\.151\(a\)\(1\) is the source of\s+30 minutes/);
  assert.match(card, /91\.151\(a\)\(2\)\s+is the source of 45 minutes/);
  assert.match(card, /91\.167\(a\)\(3\) is the source of 45\s+minutes/);
  assert.equal(card.match(/does not\s+check the rule/g).length, 3, "each reserve says the display does not check it");
  assert.doesNotMatch(card, /certif|approved|compliant|legal|required minimum/i);
});

// ---- migration (FUELRING3) ------------------------------------------------------
// PERF1's reserve_min is copied into each of the three reserves that is unset,
// then dropped. A profile without it is left exactly as it was.
test("migration: reserve_min is copied into all three and dropped", () => {
  const meta = { performance: { reserve_min: 45, glide_ratio: 9 } };
  assert.equal(page.migratePerformance(meta), 45);
  assert.deepEqual(meta.performance,
    { glide_ratio: 9, reserve_day_vfr_min: 45, reserve_night_vfr_min: 45, reserve_ifr_min: 45 });
  // Run twice, nothing more happens.
  assert.equal(page.migratePerformance(meta), null);
  assert.deepEqual(meta.performance,
    { glide_ratio: 9, reserve_day_vfr_min: 45, reserve_night_vfr_min: 45, reserve_ifr_min: 45 });
});

test("migration: a reserve already set keeps its own number", () => {
  const meta = { performance: { reserve_min: 30, reserve_night_vfr_min: 60 } };
  assert.equal(page.migratePerformance(meta), 30);
  assert.deepEqual(meta.performance,
    { reserve_day_vfr_min: 30, reserve_night_vfr_min: 60, reserve_ifr_min: 30 });
});

test("migration: nothing to copy leaves the profile alone", () => {
  for (const meta of [{}, { performance: { glide_ratio: 9 } }, { performance: [] }, { performance: null }]) {
    const before = clone(meta);
    assert.equal(page.migratePerformance(meta), null);
    assert.deepEqual(meta, before);
  }
  // A reserve the save would refuse is dropped, not copied.
  const bad = { performance: { reserve_min: "45", glide_ratio: 9 } };
  assert.equal(page.migratePerformance(bad), null);
  assert.deepEqual(bad.performance, { glide_ratio: 9 });
});

test("migration: the migrated profile passes the PUT and carries no reserve_min", () => {
  const meta = { performance: { reserve_min: 45 } };
  page.migratePerformance(meta);
  const r = checkAircraftProfilePut({ profile: { meta, values: {} } });
  assert.equal(r.ok, true, JSON.stringify(r.errors));
  assert.equal("reserve_min" in meta.performance, false);
});

// ---- delivery (NRSTRWY1, GLIDE4) ---------------------------------------------------
// min_runway_ft reaches the served preferences; the glide numbers reach
// fix-gateway: best glide as IAS.Vg in aircraft.ini, the other three in the
// fixgw block; the reserves, cruise numbers, alternate allowance and descent
// rate reach nothing yet (FUELRING3: fix-gateway's fuel plugin reads none of
// them on its dev branch, and a field whose plugin side has not merged is
// stored and not delivered).
const BASE = { schema_version: 1, meta: { speed_unit: "kt", baro_unit: "inHg" }, values: SPEEDS };
const withPerf = (perf) => { const p = clone(BASE); p.meta.performance = perf; return p; };

test("min_runway_ft reaches the served config as preferences.nearest, and only it", () => {
  assert.deepEqual(devicePreferences(withPerf(ALL)),
    { ...devicePreferences(BASE), nearest: { min_runway_ft: ALL.min_runway_ft } });
  const noRwy = clone(ALL); delete noRwy.min_runway_ft;
  assert.deepEqual(devicePreferences(withPerf(noRwy)), devicePreferences(BASE));
});

test("best glide compiles to IAS.Vg in aircraft.ini; unset, no line", () => {
  const set = buildAircraftIni(withPerf({ best_glide_kt: 68.5 }), ["h"]);
  assert.match(set, /^IAS\.Vg = 68\.5$/m);
  assert.equal(set.replace("IAS.Vg = 68.5\n", ""), buildAircraftIni(BASE, ["h"]),
    "the one line is the only difference");
  for (const perf of [{}, { glide_ratio: 9 }, { best_glide_kt: 0 }]) {
    const ini = buildAircraftIni(withPerf(perf), ["h"]);
    assert.doesNotMatch(ini, /Vg/);
    assert.equal(ini, buildAircraftIni(BASE, ["h"]));
  }
  // Stored in knots, so an mph profile still writes knots.
  const mph = withPerf({ best_glide_kt: 70 }); mph.meta.speed_unit = "mph";
  assert.match(buildAircraftIni(mph, []), /^IAS\.Vg = 70$/m);
  // The section's number, over an IAS.Vg in the values.
  const both = withPerf({ best_glide_kt: 72 }); both.values["IAS.Vg"] = 65;
  assert.match(buildAircraftIni(both, []), /^IAS\.Vg = 72$/m);
  // A profile with no values but a best-glide speed still sends a file.
  assert.equal(deviceFixgw({ meta: { performance: { best_glide_kt: 70 } } }).aircraft_ini
    .split("\n").filter(l => l && !l.startsWith("#")).join("\n"), "IAS.Vg = 70");
});

test("the other three glide numbers ride the fixgw block under the plugin's names", () => {
  const fg = deviceFixgw(withPerf(ALL));
  assert.equal(fg.glide_ratio, 9);
  assert.equal(fg.glide_arrival_height_ft, 1000);
  assert.equal(fg.glide_turn_bank_deg, 30);
  for (const k of ["reserve_min", ...Object.keys(FUEL), "descent_fpm", "min_runway_ft", "best_glide_kt"])
    assert.equal(k in fg, false, k);
  // Each independent, and absent when unset: no default for any.
  const one = deviceFixgw(withPerf({ glide_turn_bank_deg: 25 }));
  assert.equal(one.glide_turn_bank_deg, 25);
  assert.equal("glide_ratio" in one, false);
  assert.equal("glide_arrival_height_ft" in one, false);
  const { fuel, ...none } = deviceFixgw(withPerf({ reserve_min: 45, ...FUEL, descent_fpm: 500, min_runway_ft: 2000 }));
  assert.deepEqual(none, deviceFixgw(BASE));
  for (const k of ["glide_ratio", "glide_arrival_height_ft", "glide_turn_bank_deg"])
    assert.equal(k in deviceFixgw(BASE), false);
});

test("a glide number the save refuses, or YAML would misread, is not served", () => {
  for (const perf of [{ glide_ratio: 0 }, { glide_ratio: -9 }, { glide_ratio: "9" },
                      { glide_turn_bank_deg: 90 }, { glide_arrival_height_ft: 1e-7 },
                      { glide_ratio: Infinity }])
    assert.deepEqual(deviceFixgw(withPerf(perf)), deviceFixgw(BASE), JSON.stringify(perf));
});

test("the served config carries the glide lines, each only when set", async () => {
  const p = withPerf({ glide_ratio: 8.5, glide_arrival_height_ft: 1000, glide_turn_bank_deg: 30 });
  const { body } = await serveDeviceConfig("screens:\n  PFD: {}\n", 3, p);
  assert.match(body, /^fixgw:\n(  .*\n)*  glide_ratio: 8\.5\n  glide_arrival_height_ft: 1000\n  glide_turn_bank_deg: 30\n/m);
  const unset = await serveDeviceConfig("screens:\n  PFD: {}\n", 3, BASE);
  assert.doesNotMatch(unset.body, /glide/);
});

test("the cruise flow and TAS ride the fixgw block as fuel:, only when both are set", () => {
  const fg = deviceFixgw(withPerf(ALL));
  assert.deepEqual(fg.fuel, { cruise_ff_gph: 9.5, cruise_tas_kt: 142 });
  // The fuel plugin takes one without the other as no planned basis.
  assert.equal("fuel" in deviceFixgw(withPerf({ cruise_ff_gph: 9.5 })), false);
  assert.equal("fuel" in deviceFixgw(withPerf({ cruise_tas_kt: 142 })), false);
  assert.equal("fuel" in deviceFixgw(BASE), false);
  // A number the save refuses, or YAML would misread, serves neither.
  for (const bad of [0, -1, "9.5", Infinity, 1e-7])
    assert.equal("fuel" in deviceFixgw(withPerf({ cruise_ff_gph: bad, cruise_tas_kt: 142 })), false,
                 String(bad));
});

test("the served config carries the cruise numbers; the reserves and allowance are stored, not served", async () => {
  const panel = "screens:\n  PFD: {}\n";
  const serve = (perf) => serveDeviceConfig(panel, 3, withPerf(perf), undefined, undefined, {}, {}, 2);
  const head = (b) => b.slice(0, b.indexOf("\nprofile:"));
  const both = await serve({ glide_ratio: 9, ...FUEL });
  assert.match(head(both.body),
    /^fixgw:\n(  .*\n)*  fuel:\n    cruise_ff_gph: 9\.5\n    cruise_tas_kt: 142\n/m);
  for (const k of ["reserve_day_vfr_min", "reserve_night_vfr_min", "reserve_ifr_min",
                   "alternate_allowance_gal"])
    assert.doesNotMatch(head(both.body), new RegExp(k), k);
  assert.match(both.body, /"reserve_ifr_min": 45/, "the stored document carries them");
  // Without the pair, the fixgw block is the same as with no fuel field at all.
  const { cruise_ff_gph, cruise_tas_kt, ...rest } = FUEL;
  const without = await serve({ glide_ratio: 9 });
  assert.equal(head((await serve({ glide_ratio: 9, ...rest, cruise_ff_gph })).body), head(without.body));
  assert.doesNotMatch(head(without.body), /fuel:/);
  // The pair alone is enough to serve a fixgw block.
  assert.match((await serve({ cruise_ff_gph: 9.5, cruise_tas_kt: 142 })).body, /^fixgw:\n  fuel:\n/m);
});

// ---- the autopilot's vertical-speed limits (VSLIM2) ---------------------------
test("the schema refuses an autopilot limit out of its range, and takes one in it", () => {
  const doc = perf => ({ schema_version: 1, meta: { performance: perf }, values: {} });
  for (const perf of [{ ap_max_descent_fpm: 6000 }, { ap_max_descent_fpm: 1999 },
                      { ap_max_climb_fpm: 4001 }, { ap_max_climb_fpm: 100 }])
    assert.ok(profileSchemaErrors(doc(perf)).length > 0, JSON.stringify(perf));
  assert.deepEqual(profileSchemaErrors(doc({ ap_max_descent_fpm: 2500, ap_max_climb_fpm: 4000 })), []);
});

test("the limits are served in the fixgw block only when set", () => {
  const limits = { ap_max_descent_fpm: 2200, ap_max_climb_fpm: 1200 };
  const fx = deviceFixgw({ meta: { performance: { ...limits, descent_fpm: 500 } }, values: {} });
  assert.equal(fx.ap_max_descent_fpm, 2200);
  assert.equal(fx.ap_max_climb_fpm, 1200);
  // Unset: nothing is served, and fix-gateway keeps its own limits (VSLIM1).
  const none = deviceFixgw({ meta: { performance: { descent_fpm: 500 } }, values: {} });
  assert.ok(!("ap_max_descent_fpm" in none) && !("ap_max_climb_fpm" in none));
  // One the save would refuse is not served either.
  const bad = deviceFixgw({ meta: { performance: { ap_max_descent_fpm: 6000, ap_max_climb_fpm: 4000 } } });
  assert.ok(!("ap_max_descent_fpm" in bad));
  assert.equal(bad.ap_max_climb_fpm, 4000);
});

// The served body, not just deviceFixgw: the bench pull of AER-9302 found the
// limits computed but never written into the fixgw block.
test("the served config carries the autopilot limits, and they alone serve a fixgw block", async () => {
  const panel = "screens:\n  PFD: {}\n";
  const serve = (perf) => serveDeviceConfig(panel, 3, withPerf(perf), undefined, undefined, {}, {}, 2);
  const head = (b) => b.slice(0, b.indexOf("\nprofile:"));
  const both = await serve({ glide_ratio: 9, ap_max_descent_fpm: 2200, ap_max_climb_fpm: 1200 });
  assert.match(head(both.body),
    /^fixgw:\n(  .*\n)*  ap_max_descent_fpm: 2200\n  ap_max_climb_fpm: 1200\n/m);
  assert.match((await serve({ ap_max_climb_fpm: 1200 })).body, /^fixgw:\n  ap_max_climb_fpm: 1200\n/m);
  assert.doesNotMatch(head((await serve({ glide_ratio: 9 })).body), /ap_max/);
  assert.doesNotMatch(head((await serve({ ap_max_descent_fpm: 1500 })).body), /ap_max/);
});

test("a piston profile with a jet's climb limit is warned, and still saves", () => {
  const meta = c => ({ engine_type: "piston", performance: { ap_max_climb_fpm: c } });
  assert.deepEqual(page.performanceWarnings(meta(1200)), []);
  assert.deepEqual(page.performanceWarnings(meta(2000)), []);
  const w = page.performanceWarnings(meta(4000));
  assert.equal(w.length, 1);
  assert.match(w[0], /^Autopilot maximum climb rate \(4000 fpm\) is above 2000 fpm, a turbine figure/);
  // No engine type stored reads as piston, the page's default.
  assert.equal(page.performanceWarnings({ performance: { ap_max_climb_fpm: 3000 } }).length, 1);
  assert.deepEqual(page.performanceWarnings({ engine_type: "turbine", performance: { ap_max_climb_fpm: 4000 } }), []);
  assert.equal(checkAircraftProfilePut({ profile: { meta: meta(4000), values: {} } }).ok, true);
});
