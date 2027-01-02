// SPDX-License-Identifier: AGPL-3.0-or-later
//
// FUELT1 (makerplane-data #408): the configurator wrote each tank's limits
// (FUELQn) but nothing for the total gauge, FUELQT, so fix-gateway kept its
// stock default.ini total (Max 42, lowWarn 5, lowAlarm 3, a 2 x 21 gal
// aircraft) and a total gauge on a 2 x 42 gal aircraft pegged past full.
// aircraft.ini now carries FUELQT.Min 0 and Max the sum of the tank
// capacities (contents, not usable), and the Fuel card a Total row whose
// blank lowWarn/lowAlarm are the sums of the tanks' values.
//
// Runs the REAL aircraft_ini.js compiler, the REAL Worker paths (the PUT
// check and GET /device/config), and the REAL render()/validate()/buildIni()
// out of aircraft.html against the minimal DOM stub of
// aircraft_cylinders.test.mjs.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import yaml from "js-yaml";
import { aircraftIniLines, buildAircraftIni, withFuelTotal, withHottest } from "../public/aircraft_ini.js";
import { extractConst, extractFunction } from "./support/extract.mjs";
import { aircraftProfileErrors } from "./support/profile_schema.mjs";
import { serveDeviceConfig } from "../src/device_prefs.ts";
import { labelFitError } from "../public/fuel_label.js";
import * as IC from "../public/intercom.js";
import * as XP from "../public/transponder.js";
import * as TN from "../public/internet_traffic.js";
import * as TT from "../public/takeoff_trim.js";

const HERE = dirname(fileURLToPath(import.meta.url));
const SRC = readFileSync(resolve(HERE, "..", "public", "aircraft.html"), "utf8");
const SCHEMA = JSON.parse(readFileSync(resolve(HERE, "fixtures", "aircraft_params_schema_warmup.json"), "utf8"));

// ---- minimal DOM ------------------------------------------------------------
class El {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this.dataset = {};
    this.style = {}; this.className = ""; this._text = ""; this._html = "";
    this.listeners = {}; this.id = ""; this.value = "";
    const cls = new Set();
    this.classList = { add: (c) => cls.add(c), remove: (c) => cls.delete(c), contains: (c) => cls.has(c),
                       toggle: (c, on) => (on ? cls.add(c) : cls.delete(c)) };
  }
  set textContent(v) { this._text = String(v); this.children = []; }
  // The Fuel card appends bare strings (text nodes) as well as elements.
  get textContent() { return this._text + this.children.map((c) => (c instanceof El ? c.textContent : String(c))).join(" "); }
  set innerHTML(v) { this._html = v; this.children = []; }
  get innerHTML() { return this._html; }
  append(...cs) { this.children.push(...cs); }
  appendChild(c) { this.children.push(c); return c; }
  prepend(c) { this.children.unshift(c); }
  addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn); }
  fire(ev) { (this.listeners[ev] || []).forEach((fn) => fn()); }
  getContext() { return new Proxy({}, { get: () => () => {}, set: () => true }); }
  *walk() { yield this; for (const c of this.children) if (c instanceof El) yield* c.walk(); }
}
function makeDom() {
  const root = new El("body"), byId = {};
  for (const id of ["engines", "cylinders", "tanks", "speedunit", "barounit", "category", "twinspeeds",
                    "groups", "save", "msg", "proj-label", "registration", "icaoaddr",
                    "ownship-out", "icstations", "icmixer", "icauxduck", "intercom-out", "xpdrvfr", "xpdr-out", "tfcon", "tfcprov", "tfcradius", "tfckey", "tfc-out", "perf-vg-unit",
                    "perf-best_glide_kt", "perf-glide_ratio", "perf-glide_arrival_height_ft", "perf-glide_turn_bank_deg", "perf-reserve_day_vfr_min", "perf-reserve_night_vfr_min",
                    "perf-reserve_ifr_min", "perf-cruise_ff_gph", "perf-cruise_tas_kt", "perf-alternate_allowance_gal",
                    "perf-tas-unit", "perf-migrated",
                    // dev's page fills PERF1's one reserve field: kept, so FUELRING3's
                    // migration test fails there on what the page does.
                    "perf-reserve_min",
                    "perf-min_runway_ft", "perf-descent_fpm",
                    "perf-ap_max_descent_fpm", "perf-ap_max_climb_fpm"]) {
    const e = new El({ groups: "div", registration: "input", icaoaddr: "input", xpdrvfr: "input", "xpdr-out": "p", tfcradius: "input", tfckey: "input", "tfc-out": "p",
                       "ownship-out": "p", "intercom-out": "p", "perf-vg-unit": "span" }[id]
                       || (id.startsWith("perf-") ? "input" : "select")); e.id = id; byId[id] = e; root.append(e);
  }
  const all = () => [...root.walk()];
  return {
    root,
    createElement: (t) => new El(t),
    getElementById: (id) => byId[id] || all().find((e) => e.id === id) || null,
    querySelectorAll: (sel) => (sel === "input.err"
      ? all().filter((e) => e.tagName === "INPUT" && e.classList.contains("err"))
      : sel === "input[data-follows]"
        ? all().filter((e) => e.tagName === "INPUT" && e.dataset.follows)
        : sel === "input[data-total]"
          ? all().filter((e) => e.tagName === "INPUT" && e.dataset.total) : []),
    querySelector: (sel) => {
      const m = /^input\[data-fk="([^"]+)"\]$/.exec(sel);
      return m ? all().find((e) => e.tagName === "INPUT" && e.dataset.fk === m[1]) || null : null;
    },
  };
}

const CONSTS = ["SPEED_ORDER", "TWIN_ONLY", "DEEMPH", "KT", "SPEED_UNIT_LABEL", "BARO_UNITS", "AIRCRAFT_CATEGORIES",
  "N_LETTERS", "FUEL_ROLES", "TANK_CEILING", "TANK_LABEL_MAX",
  "AIRSPEED_CHAIN", "VFE_CHAIN", "BAND_CHAIN", "PERF_FIELDS", "LEGACY_PERF_FIELDS", "RESERVES", "PERF_SPEEDS",
  "AP_VS_LIMITS", "AP_PISTON_CLIMB_FPM"];
const FUNCS = ["normalizeProfile", "normalizeRegistration", "nNumberAddress", "parseIcaoAddress",
  "ownshipStatus", "instances", "isSpeed", "toNative", "toDisplay", "fmt",
  "unitLabel", "auxSettings", "setEntry", "groupKeys", "cylinderHead", "followHints", "settingField", "fillCounts", "chainErrors", "render",
  "validate",
  "drawArc", "buildIni", "importIni", "newTankId", "migrateFuel", "migratePerformance",
  "adoptTankValues", "tankRedDepth", "syncTankValues", "syncTankBand", "syncTotalValues", "addTank", "removeTank", "setTankSlot", "fuelCheck",
  "fuelEditor", "fuelTotalRow", "fillIntercom", "intercomStatus", "fillTransponder", "transponderStatus", "fillInternetTraffic", "internetTrafficStatus", "internetTraffic", "performanceErrors", "performanceWarnings", "perfToDisplay",
  "fillPerformance", "fillTakeoffTrim"];
// Helpers FUELT1 introduced are skipped when absent, so the same test run
// against the pre-change page fails on behaviour, not on extraction.
// FUELRING3's likewise, so its migration test fails on dev on what the page does.
const NEW = new Set(["fillTakeoffTrim", "syncTotalValues", "fuelTotalRow", "migratePerformance",
  "LEGACY_PERF_FIELDS", "RESERVES", "PERF_SPEEDS"]);
const pick = (names, get) => names.map((n) => {
  try { return get(SRC, n); } catch (e) { if (NEW.has(n)) return ""; throw e; }
}).join("\n\n");
const BODY = pick(CONSTS, extractConst) + "\n" + pick(FUNCS, extractFunction);

function page(meta = {}, values = {}, schema = SCHEMA) {
  const document = makeDom();
  const $ = (id) => document.getElementById(id);
  const api = new Function("document", "$", "schema", "PROJECT", "labelFitError", "buildAircraftIni", "IC", "XP", "TN", "TT", "withHottest", "withFuelTotal",
    `let profile = { schema_version: 1, meta: { engines:1, cylinders:4, tanks:2, speed_unit:"kt",
       baro_unit:"inHg", twin_speeds:false }, values: {} };
     let savedVersion = null, migratedReserve = null;
     ${BODY}
     return { render, validate, buildIni, importIni, normalizeProfile,
              get profile() { return profile; }, set profile(p) { profile = p; } };`,
  )(document, $, schema, "1", labelFitError, buildAircraftIni, IC, XP, TN, TT, withHottest, withFuelTotal);
  Object.assign(api.profile.meta, meta);
  Object.assign(api.profile.values, values);
  // The real schema carries the Fuel card, which needs the normalized meta.fuel.
  api.profile = api.normalizeProfile(api.profile);
  api.render();
  const input = (fk) => document.querySelector(`input[data-fk="${fk}"]`);
  const type = (fk, v) => { const i = input(fk); i.value = String(v); i.fire("input"); };
  return { api, document, input, type, $ };
}

const nodes = (document) => [...document.root.walk()];
const fuelCard = (document) => nodes(document).find((e) => e.className === "card"
  && e.innerHTML.startsWith("<h2>Fuel tanks</h2>"));
const capacityInputs = (document) => nodes(document)
  .filter((e) => e.tagName === "INPUT" && e.dataset.tankField === "capacity");
const fuelt = (lines) => lines.filter((l) => l.startsWith("FUELQT."));

// The bench aircraft of 2026-12-15: two 42 gal tanks, 1 gal unusable each.
const tank = (id, slot, capacity, unusable = 1) => ({ id, label: "Tank " + slot, role: "main", slot,
  feeds: [{ to: "engine", n: 1 }], capacity, unusable });
const TWO = (cap = 42) => ({ engines: 1, fuel: { schema: 2, tanks: [tank("a", 1, cap), tank("b", 2, cap)] } });
const BANDS = { "FUELQ1.Min": 0, "FUELQ1.Max": 41, "FUELQ1.lowWarn": 5, "FUELQ1.lowAlarm": 3,
                "FUELQ2.Min": 0, "FUELQ2.Max": 41, "FUELQ2.lowWarn": 5, "FUELQ2.lowAlarm": 3 };

// ---- the compiler --------------------------------------------------------------

test("a two-tank profile writes FUELQT's four values: 0, the capacity sum, the band sums", () => {
  const lines = aircraftIniLines({ meta: TWO(), values: BANDS });
  assert.deepEqual(fuelt(lines),
    ["FUELQT.Max = 84", "FUELQT.Min = 0", "FUELQT.lowAlarm = 6", "FUELQT.lowWarn = 10"]);
  // Max is capacity, not usable fuel: the tanks' Max values sum to 82.
  assert.ok(lines.includes("FUELQ1.Max = 41"));
});

test("entered Total bands are written as given; a blank one is still the sum", () => {
  const lines = aircraftIniLines({ meta: TWO(), values: { ...BANDS, "FUELQT.lowWarn": 12 } });
  assert.deepEqual(fuelt(lines),
    ["FUELQT.Max = 84", "FUELQT.Min = 0", "FUELQT.lowAlarm = 6", "FUELQT.lowWarn = 12"]);
});

test("a band some tank lacks has no sum; the range is still written", () => {
  const { "FUELQ2.lowAlarm": _, ...values } = BANDS;
  assert.deepEqual(fuelt(aircraftIniLines({ meta: TWO(), values })),
    ["FUELQT.Max = 84", "FUELQT.Min = 0", "FUELQT.lowWarn = 10"]);
});

test("no tank capacities: no FUELQT lines, as before FUELT1", () => {
  const meta = TWO(null);
  meta.fuel.tanks.forEach((t) => { t.unusable = 0; });
  const values = { "FUELQ1.lowWarn": 5, "FUELQ1.lowAlarm": 3, "FUELQ2.lowWarn": 5, "FUELQ2.lowAlarm": 3 };
  assert.deepEqual(fuelt(aircraftIniLines({ meta, values })), []);
  assert.deepEqual(withFuelTotal(values, meta), values);
  // One tank without a capacity is no total either: the sum would read short.
  const half = TWO();
  half.fuel.tanks[1].capacity = null; half.fuel.tanks[1].unusable = 0;
  assert.deepEqual(fuelt(aircraftIniLines({ meta: half, values: BANDS })), []);
  // No tanks, or no schema-2 fuel at all.
  assert.deepEqual(fuelt(aircraftIniLines({ meta: { fuel: { schema: 2, tanks: [] } }, values: {} })), []);
  assert.deepEqual(fuelt(aircraftIniLines({ meta: {}, values: BANDS })), []);
});

test("config-pull serves the same FUELQT lines the Download writes", async () => {
  const profile = { schema_version: 1, meta: TWO(), values: BANDS };
  const r = await serveDeviceConfig("main: {}\n", 3, JSON.stringify(profile));
  const ini = yaml.load(r.body).fixgw.aircraft_ini;
  assert.deepEqual(fuelt(ini.split("\n")),
    ["FUELQT.Max = 84", "FUELQT.Min = 0", "FUELQT.lowAlarm = 6", "FUELQT.lowWarn = 10"]);
  assert.equal(ini, buildAircraftIni(profile, ini.split("\n").filter((l) => l.startsWith("#"))
    .map((l) => l.slice(2))));
});

// ---- the server check ----------------------------------------------------------

test("the PUT refuses a FUELQT.Max that is not the capacity sum, and takes the sum or none", () => {
  const errs = (v) => aircraftProfileErrors({ meta: TWO(), values: { ...BANDS, ...v } });
  assert.ok(errs({ "FUELQT.Max": 42 })
    .includes("total: FUELQT.Max must be the sum of the tank capacities (84)"));
  // Usable (82) is not the total's Max either.
  assert.ok(errs({ "FUELQT.Max": 82 }).some((e) => /^total: FUELQT\.Max/.test(e)));
  assert.deepEqual(errs({ "FUELQT.Min": 0, "FUELQT.Max": 84 }), []);
  assert.deepEqual(errs({}), [], "unset is fine: aircraft.ini writes the sum");
});

test("the PUT orders the Total bands as aircraft.ini writes them", () => {
  const errs = (v) => aircraftProfileErrors({ meta: TWO(), values: { ...BANDS, ...v } });
  // lowAlarm 12 against the derived lowWarn 10.
  assert.ok(errs({ "FUELQT.lowAlarm": 12 }).some((e) => /^FUELQT: lowAlarm \(12\) must be <= lowWarn \(10\)/.test(e)),
    JSON.stringify(errs({ "FUELQT.lowAlarm": 12 })));
  assert.ok(errs({ "FUELQT.lowWarn": 90 }).some((e) => /^FUELQT: lowWarn \(90\) must be <= Max \(84\)/.test(e)));
  assert.deepEqual(errs({ "FUELQT.lowWarn": 12, "FUELQT.lowAlarm": 8 }), []);
});

// ---- the page --------------------------------------------------------------------

test("the Fuel card has a Total row: lowWarn and lowAlarm, blanks showing the tanks' sums", () => {
  const { document, input } = page({}, { "FUELQ1.Max": 42, "FUELQ2.Max": 42, "FUELQ1.lowWarn": 5,
    "FUELQ2.lowWarn": 5, "FUELQ1.lowAlarm": 3, "FUELQ2.lowAlarm": 3 });
  const card = fuelCard(document);
  const i = card.children.findIndex((e) => e.className === "subhead" && e.textContent.startsWith("FUELQT"));
  assert.ok(i >= 0, "a Total subhead");
  assert.equal(card.children[i].textContent, "FUELQT — Total (gal)");
  assert.equal(card.children[i + 1].textContent,
    "The total gauge reads 0 to 84, the sum of the tank capacities. A blank field is the sum of the tanks' values.");
  assert.equal(input("FUELQT.lowWarn").placeholder, "10 (sum)");
  assert.equal(input("FUELQT.lowAlarm").placeholder, "6 (sum)");
  assert.equal(input("FUELQT.Max"), null, "Max is the tanks', not a field");
  assert.equal(input("FUELQT.Min"), null);
});

test("entering capacities writes FUELQT.Min/Max; a tank edit keeps it in step", () => {
  const { api, document, type } = page();
  assert.equal(api.profile.meta.fuel.tanks.length, 2);
  const caps = () => capacityInputs(document);
  caps()[0].value = "42"; caps()[0].fire("input");
  assert.equal(api.profile.values["FUELQT.Max"], undefined, "no total while tank 2 has no capacity");
  caps()[1].value = "42"; caps()[1].fire("input");
  assert.deepEqual([api.profile.values["FUELQT.Min"], api.profile.values["FUELQT.Max"]], [0, 84]);
  assert.match(fuelCard(document).children.find((e) => e.id === "fuel-total-help").textContent, /0 to 84,/);
  // The entered bands, in the download.
  type("FUELQ1.lowWarn", 5); type("FUELQ2.lowWarn", 5);
  type("FUELQT.lowAlarm", 4);
  assert.equal(api.validate().hard.length, 0, JSON.stringify(api.validate().hard));
  const ini = api.buildIni();
  for (const l of ["FUELQT.Max = 84", "FUELQT.Min = 0", "FUELQT.lowWarn = 10", "FUELQT.lowAlarm = 4"])
    assert.match(ini, new RegExp("^" + l.replace(".", "\\.") + "$", "m"));
  // A third tank has no capacity yet: no total until it does.
  const add = nodes(document).find((e) => e.tagName === "BUTTON" && e.textContent === "Add tank");
  add.fire("click");
  assert.equal(api.profile.values["FUELQT.Max"], undefined);
  assert.doesNotMatch(api.buildIni(), /^FUELQT\.M/m);
});

test("a Total band out of order blocks Save, as the server would refuse it", () => {
  const { api, type, input } = page({}, { "FUELQ1.Max": 42, "FUELQ2.Max": 42,
    "FUELQ1.lowWarn": 5, "FUELQ2.lowWarn": 5 });
  type("FUELQT.lowAlarm", 12);
  const { hard } = api.validate();
  assert.ok(hard.some((e) => /^FUELQT: lowAlarm \(12\) must be <= lowWarn \(10\)/.test(e)), JSON.stringify(hard));
  assert.ok(input("FUELQT.lowAlarm").classList.contains("err"));
  assert.ok(aircraftProfileErrors(api.profile).some((e) => /^FUELQT: lowAlarm/.test(e)));
});

test("an imported stock default.ini total is replaced by the tanks' sum", () => {
  const { api } = page();
  api.importIni("FUELQ1.Max = 42\nFUELQ2.Max = 42\nFUELQT.Max = 42\nFUELQT.lowWarn = 5\n");
  assert.equal(api.profile.values["FUELQT.Max"], 84);
  assert.equal(api.profile.values["FUELQT.lowWarn"], 5, "an imported band is the builder's to keep");
  assert.deepEqual(aircraftProfileErrors(api.profile), []);
});

test("loading never writes FUELQT: a saved profile compiles to the sum without a resave", () => {
  const saved = { schema_version: 1, meta: TWO(), values: { ...BANDS } };
  const { api } = page();
  const loaded = api.normalizeProfile(structuredClone(saved));
  assert.deepEqual(loaded.values, saved.values);
  assert.deepEqual(fuelt(aircraftIniLines(loaded)),
    ["FUELQT.Max = 84", "FUELQT.Min = 0", "FUELQT.lowAlarm = 6", "FUELQT.lowWarn = 10"]);
});

// ---- FUELRING3 (makerplane-data#454): the single reserve becomes three ------------
// A profile saved before FUELRING3 holds PERF1's reserve_min. The page copies it
// into the day VFR, night VFR and IFR reserves when it loads the profile, drops
// it, shows each in its field and says so on the card; the next save carries
// the three and the PUT accepts it.
test("a pre-FUELRING3 reserve is copied into all three on load, and the page says so", () => {
  const { api, $ } = page({ performance: { reserve_min: 40, glide_ratio: 9 } });
  assert.deepEqual(api.profile.meta.performance,
    { glide_ratio: 9, reserve_day_vfr_min: 40, reserve_night_vfr_min: 40, reserve_ifr_min: 40 });
  for (const k of ["reserve_day_vfr_min", "reserve_night_vfr_min", "reserve_ifr_min"])
    assert.equal($("perf-" + k).value, "40", k);
  assert.equal($("perf-migrated").hidden, false);
  assert.match($("perf-migrated").textContent, /had one reserve, 40 min/);
  assert.match($("perf-migrated").textContent, /copied into the day VFR, night VFR and IFR reserves/);
  assert.deepEqual(api.validate().hard, []);
  assert.deepEqual(aircraftProfileErrors(api.profile), []);
});

test("a reserve already set keeps its own number; no reserve_min, no note", () => {
  const { api } = page({ performance: { reserve_min: 30, reserve_night_vfr_min: 60 } });
  assert.deepEqual(api.profile.meta.performance,
    { reserve_day_vfr_min: 30, reserve_night_vfr_min: 60, reserve_ifr_min: 30 });
  const plain = page({ performance: { reserve_ifr_min: 45 } });
  assert.deepEqual(plain.api.profile.meta.performance, { reserve_ifr_min: 45 });
  assert.equal(plain.$("perf-migrated").hidden, true);
  // A new profile has no performance section at all: no field has a default.
  const fresh = page();
  assert.equal("performance" in fresh.api.profile.meta, false);
  for (const k of ["reserve_day_vfr_min", "reserve_night_vfr_min", "reserve_ifr_min",
                   "cruise_ff_gph", "cruise_tas_kt", "alternate_allowance_gal"])
    assert.equal(fresh.$("perf-" + k).value, "", k);
});
