// SPDX-License-Identifier: AGPL-3.0-or-later
//
// NRSTHELI1 (billmallard/pyEfis#849): the aircraft category is a profile
// setting, `meta.category` (fixed_wing | rotorcraft, the page defaults it to
// fixed_wing), refused on save when it is anything else, and served to the
// device as preferences.aircraft.category -- fixed_wing for every profile that
// stores none (Bill, AER-7901), so only a project with no profile serves no
// category. Its own key, never inside
// `nearest`, which config-pull drops whole when it holds anything but
// min_runway_ft. Runs the REAL normalizeProfile() out of aircraft.html and the
// REAL src/device_prefs.ts and src/aircraft_profile.ts.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import yaml from "js-yaml";
import { extractConst, extractFunction } from "./support/extract.mjs";
import { devicePreferences, serveDeviceConfig } from "../src/device_prefs.ts";
import { AIRCRAFT_CATEGORIES } from "../src/aircraft_profile.ts";
import { checkAircraftProfilePut } from "./support/profile_schema.mjs";

const SRC = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)),
  "..", "public", "aircraft.html"), "utf8");
const { normalizeProfile, PAGE_CATEGORIES } = new Function(
  ["BARO_UNITS", "AIRCRAFT_CATEGORIES", "FUEL_ROLES", "TANK_CEILING", "RESERVES"]
    .map(n => extractConst(SRC, n)).join("\n") + "\n"
  + ["normalizeProfile", "newTankId", "migrateFuel", "migratePerformance", "adoptTankValues", "tankRedDepth",
     "syncTankBand"]
      .map(n => extractFunction(SRC, n)).join("\n")
  + "\nlet migratedReserve = null;"
  + "\nreturn { normalizeProfile, PAGE_CATEGORIES: AIRCRAFT_CATEGORIES };")();

const roundTrip = (profile) =>
  normalizeProfile(JSON.parse(JSON.stringify(JSON.parse(JSON.stringify({ profile })).profile)));
const profile = (meta) => JSON.stringify({ schema_version: 1, meta, values: {} });

const PANEL = "main:\n  defaultScreen: PFD\nscreens:\n  PFD:\n    instruments: []\n";

test("the page and the Worker hold the same categories", () => {
  assert.deepEqual(PAGE_CATEGORIES, [...AIRCRAFT_CATEGORIES]);
  assert.deepEqual([...AIRCRAFT_CATEGORIES], ["fixed_wing", "rotorcraft"]);
});

test("the select offers fixed-wing (default) and rotorcraft", () => {
  const sel = SRC.match(/<select id="category"[^>]*>([\s\S]*?)<\/select>/);
  assert.ok(sel, "category select present in the Configuration card");
  const opts = [...sel[1].matchAll(/<option value="([^"]+)">([^<]+)</g)].map((m) => [m[1], m[2]]);
  assert.deepEqual(opts, [["fixed_wing", "Fixed-wing (default)"], ["rotorcraft", "Rotorcraft"]]);
});

test("a profile saved before the field serves fixed_wing now, and loads and saves as it", () => {
  const old = { schema_version: 1, meta: { engines: 1, baro_unit: "hPa" }, values: {} };
  assert.deepEqual(devicePreferences(JSON.stringify(old)),
                   { units: { Pressure: "hPa" }, aircraft: { category: "fixed_wing" } },
                   "served before anyone saves it again (AER-7901)");
  const back = roundTrip(old);
  assert.equal(back.meta.category, "fixed_wing");
  assert.equal(back.meta.baro_unit, "hPa", "other meta keys untouched");
  assert.equal(checkAircraftProfilePut({ profile: back }).ok, true);
  assert.deepEqual(devicePreferences(JSON.stringify(back)),
                   { units: { Pressure: "hPa" }, aircraft: { category: "fixed_wing" } });
});

test("rotorcraft survives save -> load; a junk value loads as fixed_wing", () => {
  assert.equal(roundTrip({ meta: { category: "rotorcraft" } }).meta.category, "rotorcraft");
  for (const junk of ["glider", "FIXED_WING", 1, null])
    assert.equal(normalizeProfile({ meta: { category: junk } }).meta.category, "fixed_wing");
  assert.equal(normalizeProfile(null).meta.category, "fixed_wing");
});

test("the save refuses any other category", () => {
  for (const c of AIRCRAFT_CATEGORIES)
    assert.equal(checkAircraftProfilePut({ profile: JSON.parse(profile({ category: c })) }).ok, true, c);
  for (const bad of ["glider", "Fixed_wing", "", 1, true, null, ["fixed_wing"]]) {
    const r = checkAircraftProfilePut({ profile: { schema_version: 1, meta: { category: bad } } });
    assert.equal(r.ok, false, JSON.stringify(bad));
    assert.ok(r.errors.some((e) => /meta\.category/.test(e)), JSON.stringify(r.errors));
  }
});

test("devicePreferences: category -> aircraft.category; none or bad -> fixed_wing; no profile -> none", () => {
  assert.deepEqual(devicePreferences(profile({ category: "fixed_wing" })),
                   { aircraft: { category: "fixed_wing" } });
  assert.deepEqual(devicePreferences(profile({ category: "rotorcraft", baro_unit: "inHg",
                                               performance: { min_runway_ft: 2500 } })),
                   { units: { Pressure: "inHg" }, nearest: { min_runway_ft: 2500 },
                     aircraft: { category: "rotorcraft" } });
  assert.deepEqual(devicePreferences(profile({ category: "rotorcraft" })),
                   { aircraft: { category: "rotorcraft" } }, "a stored rotorcraft is never overridden");
  for (const bad of [undefined, "glider", "FIXED_WING", "", 1, null, ["fixed_wing"]])
    assert.deepEqual(devicePreferences(profile({ category: bad })),
                     { aircraft: { category: "fixed_wing" } }, JSON.stringify(bad));
  for (const p of [JSON.stringify({ schema_version: 1 }), { meta: null }, { meta: "x" }])
    assert.deepEqual(devicePreferences(p), { aircraft: { category: "fixed_wing" } },
                     `a profile without a meta object: ${JSON.stringify(p)}`);
  for (const p of [null, undefined, "", "{not json", "[]", 42])
    assert.deepEqual(devicePreferences(p), {}, `no profile: ${String(p)}`);
});

test("served: a profile with no saved category serves fixed_wing; no profile serves the panel bare", async () => {
  const s = await serveDeviceConfig(PANEL, 7, profile({ baro_unit: "inHg" }));
  assert.deepEqual(yaml.load(s.body).preferences,
                   { units: { Pressure: "inHg" }, aircraft: { category: "fixed_wing" } });
  const none = await serveDeviceConfig(PANEL, 7, null);
  assert.equal(none.body, PANEL);
  assert.equal(none.etag, '"v7"');
});

test("served: aircraft is its own key beside nearest, never inside it", async () => {
  const s = await serveDeviceConfig(PANEL, 7, profile({ category: "fixed_wing",
    performance: { min_runway_ft: 2500 } }));
  assert.match(s.body, /^preferences:\n  nearest:\n    min_runway_ft: 2500\n  aircraft:\n    category: fixed_wing\n/m);
  const prefs = yaml.load(s.body).preferences;
  assert.deepEqual(prefs, { nearest: { min_runway_ft: 2500 }, aircraft: { category: "fixed_wing" } });
  assert.deepEqual(Object.keys(prefs.nearest), ["min_runway_ft"]);
  assert.match(s.etag, /^"v7-p[0-9a-f]{12}"$/);
});

test("ETag: no saved category is the fixed_wing config; a change to rotorcraft moves it", async () => {
  const etag = async (meta) => (await serveDeviceConfig(PANEL, 7, profile(meta))).etag;
  const unset = await etag({ baro_unit: "hPa" });
  const bad = await etag({ baro_unit: "hPa", category: "glider" });
  const fw = await etag({ baro_unit: "hPa", category: "fixed_wing" });
  const rc = await etag({ baro_unit: "hPa", category: "rotorcraft" });
  assert.equal(unset, fw, "saving the page's default must not make a device re-pull");
  assert.equal(bad, fw);
  assert.notEqual(fw, rc, "a category change must not 304");
});

test("the Performance help says the minimum runway reaches the display", () => {
  const card = SRC.match(/<div class="card" id="performance">([\s\S]*?)<div id="groups">/)[1]
    .replace(/\s+/g, " ");
  assert.doesNotMatch(card, /nothing here is sent to the display/);
  const help = card.match(/data-perf="min_runway_ft">\s*<p class="help">([\s\S]*?)<\/p>/)[1];
  assert.match(help, /emergency/);
  assert.match(help, /dimmed on its nearest-airport list/);
});
