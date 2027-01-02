// SPDX-License-Identifier: AGPL-3.0-or-later
//
// CYLPROF1 (makerplane-data #393): the aircraft page's Cylinders card said
// "CHT1 -- Cylinder Head Temp Engine 1, Cylinder 1" for the limits shared by
// every cylinder, and "CHTMAX1 -- Maximum Cylinder Head Temp Engine 1" for
// the hottest cylinder, and a pilot read them as duplicates. The shared set is
// now "CHT, every cylinder (engine 1)" with the cylinders it covers, and the
// hottest key "Hottest cylinder (CHTMAX1)", whose blank fields show the
// every-cylinder value they are written from (aircraft_ini.js withHottest).
// EGTMAX1 gets the same section although fix-gateway's schema export does
// not list EGTMAXe yet (its database has the key).
//
// The schema is fix-gateway's real export (see aircraft_warmup.test.mjs for
// how it was made). Runs the REAL render()/validate()/buildIni() out of
// aircraft.html against the same minimal DOM stub as aircraft_warmup.test.mjs.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { buildAircraftIni, withFuelTotal, withHottest } from "../public/aircraft_ini.js";
import { extractConst, extractFunction } from "./support/extract.mjs";
import { aircraftProfileErrors } from "./support/profile_schema.mjs";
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
        ? all().filter((e) => e.tagName === "INPUT" && e.dataset.follows) : []),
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
const NEW = new Set(["fillTakeoffTrim"]);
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
const cylCard = (document) => nodes(document).find((e) => e.className === "card"
  && e.innerHTML.startsWith("<h2>Cylinders</h2>"));
const heads = (document) => cylCard(document).children
  .filter((e) => e.className === "subhead" || e.className === "sub").map((e) => e.textContent);
const AUX = ["Min", "Max", "lowWarn", "highWarn", "lowAlarm", "highAlarm"];
const LYC = { "CHT1.Min": 0, "CHT1.Max": 300, "CHT1.highWarn": 232, "CHT1.highAlarm": 260,
              "EGT1.Min": 0, "EGT1.Max": 900, "EGT1.highWarn": 760, "EGT1.highAlarm": 815 };

test("the fixture is the live shape: CHTMAXe listed, EGTMAXe not", () => {
  const keys = SCHEMA.groups.find((g) => g.id === "cylinders").keys.map((k) => k.key);
  assert.deepEqual(keys, ["CHTec", "EGTec", "CHTMAXe"]);
});

test("labels: every-cylinder sections say what they cover; hottest sections name their key", () => {
  const { document } = page({ cylinders: 4 });
  const h = heads(document);
  assert.deepEqual(h.filter((_, i) => i % 2 === 0), [
    "CHT, every cylinder (engine 1) \u2014 degC", "Hottest cylinder (CHTMAX1) \u2014 degC",
    "EGT, every cylinder (engine 1) \u2014 degC", "Hottest cylinder (EGTMAX1) \u2014 degC",
  ]);
  assert.equal(h[1], "These values apply to each of cylinders 1 to 4 (CHT11 to CHT14).");
  assert.equal(h[5], "These values apply to each of cylinders 1 to 4 (EGT11 to EGT14).");
  assert.match(h[3], /hottest of engine 1's cylinders.*A blank field is the same as every cylinder; enter a value to override it\./);
  assert.ok(!h.some((t) => /Cylinder 1\b/.test(t)), "no 'Cylinder 1' label left");
  assert.equal(heads(page({ cylinders: 1 }).document)[1], "These values apply to cylinder 1 (CHT11).");
});

test("a twin gets both sections per engine, each numbered", () => {
  const { document, input } = page({ engines: 2, cylinders: 6 });
  const h = heads(document).filter((t) => !t.startsWith("These") && !t.startsWith("fix-gateway"));
  assert.deepEqual(h, ["CHT, every cylinder (engine 1) \u2014 degC", "CHT, every cylinder (engine 2) \u2014 degC",
    "Hottest cylinder (CHTMAX1) \u2014 degC", "Hottest cylinder (CHTMAX2) \u2014 degC",
    "EGT, every cylinder (engine 1) \u2014 degC", "EGT, every cylinder (engine 2) \u2014 degC",
    "Hottest cylinder (EGTMAX1) \u2014 degC", "Hottest cylinder (EGTMAX2) \u2014 degC"]);
  for (const t of ["CHTMAX", "EGTMAX"]) for (const e of [1, 2]) for (const a of AUX)
    assert.ok(input(`${t}${e}.${a}`), `${t}${e}.${a} has a field`);
});

test("a schema that lists EGTMAXe gets one EGTMAX section, the schema's", () => {
  const s = structuredClone(SCHEMA), g = s.groups.find((x) => x.id === "cylinders");
  g.keys.push({ ...g.keys[2], key: "EGTMAXe", label: "Maximum Exhaust Gas Temp Engine %e" });
  const { document } = page({ cylinders: 4 }, {}, s);
  assert.equal(heads(document).filter((t) => t.startsWith("Hottest cylinder (EGTMAX1)")).length, 1);
  assert.equal(nodes(document).filter((e) => e.tagName === "INPUT" && e.dataset.fk === "EGTMAX1.Max").length, 1);
});

test("blank hottest fields show the every-cylinder value, and track edits", () => {
  const { input, type } = page({ cylinders: 4 }, LYC);
  assert.equal(input("CHTMAX1.highAlarm").value, "");
  assert.equal(input("CHTMAX1.highAlarm").placeholder, "260 (same)");
  assert.equal(input("EGTMAX1.Max").placeholder, "900 (same)");
  assert.equal(input("CHTMAX1.lowWarn").placeholder, "", "nothing to follow");
  assert.match(input("CHTMAX1.highAlarm").title, /same as every cylinder/);
  type("CHT1.highAlarm", 250);
  assert.equal(input("CHTMAX1.highAlarm").placeholder, "250 (same)");
  assert.equal(input("CHT1.highAlarm").placeholder ?? "", "", "the shared fields follow nothing");
});

test("download: only CHT1.*/EGT1.* set -> CHTMAX1/EGTMAX1 lines equal the cylinders'", () => {
  const { api } = page({ cylinders: 4 }, LYC);
  const ini = api.buildIni().split("\n");
  const aux = (inst) => ini.filter((l) => l.startsWith(inst + ".")).map((l) => l.slice(inst.length));
  assert.equal(aux("CHT11").length, 4);
  assert.deepEqual(aux("CHTMAX1"), aux("CHT11"));
  assert.deepEqual(aux("EGTMAX1"), aux("EGT11"));
});

test("an override is kept and written as given; the rest follow", () => {
  const { api, type, input } = page({ cylinders: 4 }, LYC);
  type("CHTMAX1.highAlarm", 255);
  assert.equal(api.profile.values["CHTMAX1.highAlarm"], 255);
  assert.match(api.buildIni(), /^CHTMAX1\.highAlarm = 255$/m);
  assert.match(api.buildIni(), /^CHTMAX1\.highWarn = 232$/m);
  type("CHT1.highAlarm", 258);
  assert.equal(api.profile.values["CHTMAX1.highAlarm"], 255, "a shared edit does not touch the override");
  assert.equal(input("CHTMAX1.highAlarm").value, "255");
  type("CHTMAX1.highAlarm", "");
  assert.equal("CHTMAX1.highAlarm" in api.profile.values, false, "cleared, it follows again");
  assert.match(api.buildIni(), /^CHTMAX1\.highAlarm = 258$/m);
});

test("an override out of order with the values it is written beside blocks Save, page and server", () => {
  const values = { ...LYC, "CHTMAX1.highWarn": 270 };
  const msg = "CHTMAX1: highWarn (270) must be <= highAlarm (260)";
  const { api, input, $ } = page({ cylinders: 4 }, values);
  assert.deepEqual(api.validate().hard, [msg]);
  assert.equal($("save").disabled, true);
  assert.ok(input("CHTMAX1.highWarn").classList.contains("err"));
  const errs = aircraftProfileErrors({ meta: { cylinders: 4 }, values });
  assert.ok(errs.includes(msg), JSON.stringify(errs));
  assert.deepEqual(aircraftProfileErrors({ meta: { cylinders: 4 }, values: LYC })
    .filter((e) => /MAX1/.test(e)), [], "following values are never out of order");
});

test("templates no longer pin CHTMAX1, so it follows a later CHT edit", () => {
  assert.doesNotMatch(SRC.slice(SRC.indexOf("const TEMPLATES"), SRC.indexOf("// ---- key instantiation")),
    /"CHTMAX1\./);
});
