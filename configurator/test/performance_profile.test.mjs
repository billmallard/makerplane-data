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
import { performanceErrors as serverPerformanceErrors, PERF_FIELDS }
  from "../src/aircraft_profile.ts";
import { checkAircraftProfilePut } from "./support/profile_schema.mjs";
import { devicePreferences, deviceFixgw, serveDeviceConfig } from "../src/device_prefs.ts";
import { buildAircraftIni } from "../public/aircraft_ini.js";

const SRC = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)),
  "..", "public", "aircraft.html"), "utf8");
const CONSTS = ["KT", "PERF_FIELDS"];
const FNS = ["performanceErrors", "perfToDisplay", "perfToNative", "setPerformance"];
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
  assert.deepEqual(PERF_FIELDS.map(f => f[0]),
    ["best_glide_kt", "glide_ratio", "glide_arrival_height_ft", "glide_turn_bank_deg",
     "reserve_min", "min_runway_ft", "descent_fpm"]);
});

// ---- validation: one table, both copies ----------------------------------------
const SPEEDS = { "IAS.Vs0": 45, "IAS.Vs": 50, "IAS.Vno": 122, "IAS.Vne": 139 };
const ALL = { best_glide_kt: 70, glide_ratio: 9, glide_arrival_height_ft: 1000,
  glide_turn_bank_deg: 30, reserve_min: 45, min_runway_ft: 2000, descent_fpm: 500 };

const CASES = [
  // [name, meta, values, error regex or null, fields the page marks]
  ["no performance section", {}, SPEEDS, null, []],
  ["all seven set", { performance: ALL }, SPEEDS, null, []],
  ["one field set", { performance: { reserve_min: 30 } }, {}, null, []],
  ["an empty section", { performance: {} }, {}, null, []],
  ["fractional values", { performance: { glide_ratio: 8.5, best_glide_kt: 68.7 } }, SPEEDS, null, []],
  ["not an object", { performance: [] }, {}, /^meta\.performance must be an object$/, []],
  ["null section", { performance: null }, {}, /^meta\.performance must be an object$/, []],
  ["an unknown field", { performance: { cruise_tas: 140 } }, {},
    /^meta\.performance: unknown field cruise_tas$/, []],
  ["zero", { performance: { glide_ratio: 0 } }, {}, /^Glide ratio: must be a number above 0$/, ["glide_ratio"]],
  ["negative", { performance: { descent_fpm: -500 } }, {}, /^Descent rate: must be a number above 0$/, ["descent_fpm"]],
  ["a string", { performance: { reserve_min: "45" } }, {}, /^Reserve: must be a number above 0$/, ["reserve_min"]],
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

test("the other fields are stored as typed, in any speed unit", () => {
  const meta = { speed_unit: "kph" };
  page.use({ meta });
  page.setPerformance(meta, "glide_ratio", "9.2");
  page.setPerformance(meta, "reserve_min", " 45 ");
  page.setPerformance(meta, "min_runway_ft", "2400");
  page.setPerformance(meta, "descent_fpm", "500");
  assert.deepEqual(meta.performance,
    { glide_ratio: 9.2, reserve_min: 45, min_runway_ft: 2400, descent_fpm: 500 });
});

test("blank unsets a field, and an empty section is removed", () => {
  const meta = { speed_unit: "kt" };
  page.use({ meta });
  page.setPerformance(meta, "reserve_min", "30");
  page.setPerformance(meta, "glide_ratio", "8");
  page.setPerformance(meta, "reserve_min", "");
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
  assert.match(card, /91\.151\(a\)/);
  assert.match(card, /91\.167/);
  assert.doesNotMatch(card, /certif|approved|compliant/i);
});

// ---- delivery (NRSTRWY1, GLIDE4) ---------------------------------------------------
// min_runway_ft reaches the served preferences; the glide numbers reach
// fix-gateway: best glide as IAS.Vg in aircraft.ini, the other three in the
// fixgw block; reserve and descent rate reach nothing.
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
  for (const k of ["reserve_min", "descent_fpm", "min_runway_ft", "best_glide_kt"])
    assert.equal(k in fg, false, k);
  // Each independent, and absent when unset: no default for any.
  const one = deviceFixgw(withPerf({ glide_turn_bank_deg: 25 }));
  assert.equal(one.glide_turn_bank_deg, 25);
  assert.equal("glide_ratio" in one, false);
  assert.equal("glide_arrival_height_ft" in one, false);
  const none = deviceFixgw(withPerf({ reserve_min: 45, descent_fpm: 500, min_runway_ft: 2000 }));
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
