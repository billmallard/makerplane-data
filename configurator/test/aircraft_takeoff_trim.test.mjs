// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-9162 (TRIMIND1, pyEfis#1019, fix-gateway#791): the aircraft profile's
// takeoff trim range. TRIMP/TRIMR/TRIMY .takeoffLow and .takeoffHigh are
// fix-gateway aux on the trim keys, percent of travel from neutral to the
// stop, -100 to 100; pyEfis's trim-style bar gauge draws a green band
// between them. The page edits them on its Takeoff trim card, refuses what
// the save refuses (public/takeoff_trim.js, one module for both), and they
// reach the device in aircraft.ini as the V-speeds do. Unset is valid.
//
// Runs the REAL render()/validate()/buildIni()/importIni() and the card's
// own wiring out of aircraft.html against a minimal DOM stub that holds the
// card's real inputs, read out of the page's markup (same harness as
// aircraft_vgnd.test.mjs), and the REAL save check and served fixgw block.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { buildAircraftIni, withFuelTotal, withHottest } from "../public/aircraft_ini.js";
import { extractConst, extractFunction } from "./support/extract.mjs";
import { labelFitError } from "../public/fuel_label.js";
import * as IC from "../public/intercom.js";
import * as XP from "../public/transponder.js";
import * as TN from "../public/internet_traffic.js";
import * as TT from "../public/takeoff_trim.js";
import { aircraftProfileErrors, checkAircraftProfilePut } from "../src/aircraft_profile.ts";
import { deviceFixgw } from "../src/device_prefs.ts";

const SRC = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)),
  "..", "public", "aircraft.html"), "utf8");
const SCHEMA = { schema_version: 1, generated: "2026-12-27", groups: [
  { id: "speeds", label: "Airspeeds", repeat: null, keys: [
    { key: "IAS", label: "Indicated Airspeed", units: "knots",
      aux: ["Min", "Max", "Vne", "Vfe", "Va", "Vno", "Vs", "Vs0", "Vx", "Vy"], band_aux: ["Min", "Max"] }] },
]};

// The Takeoff trim card's inputs, as the page's markup declares them.
const CARD = SRC.slice(SRC.indexOf('<div class="card" id="takeoff-trim">'), SRC.indexOf('<div id="groups">'));
const TRIM_INPUTS = [...CARD.matchAll(/<input id="([^"]+)"[^>]*data-fk="([^"]+)"[^>]*data-trim>/g)]
  .map((m) => ({ id: m[1], fk: m[2], tag: m[0] }));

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
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(" "); }
  set innerHTML(v) { this._html = v; this.children = []; }
  get innerHTML() { return this._html; }
  append(...cs) { this.children.push(...cs); }
  appendChild(c) { this.children.push(c); return c; }
  prepend(c) { this.children.unshift(c); }
  addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn); }
  fire(ev) { (this.listeners[ev] || []).forEach((fn) => fn()); }
  getContext() { return new Proxy({}, { get: () => () => {}, set: () => true }); }
  *walk() { yield this; for (const c of this.children) yield* c.walk(); }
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
  for (const t of TRIM_INPUTS) {
    const e = new El("input"); e.id = t.id; e.dataset.fk = t.fk; e.dataset.trim = ""; byId[t.id] = e; root.append(e);
  }
  const all = () => [...root.walk()];
  return {
    root,
    createElement: (t) => new El(t),
    getElementById: (id) => byId[id] || all().find((e) => e.id === id) || null,
    querySelectorAll: (sel) => (sel === "input.err"
      ? all().filter((e) => e.tagName === "INPUT" && e.classList.contains("err"))
      : sel === "input[data-trim]" ? all().filter((e) => e.tagName === "INPUT" && "trim" in e.dataset) : []),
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
  "validate", "drawArc", "buildIni", "importIni", "newTankId", "migrateFuel", "migratePerformance",
  "adoptTankValues", "tankRedDepth", "syncTankValues", "syncTankBand", "syncTotalValues", "addTank", "removeTank", "setTankSlot", "fuelCheck",
  "fuelEditor", "fuelTotalRow", "fillIntercom", "intercomStatus", "fillTransponder", "transponderStatus", "fillInternetTraffic", "internetTrafficStatus", "internetTraffic", "performanceErrors", "performanceWarnings", "perfToDisplay",
  "fillPerformance", "fillTakeoffTrim", "wireTakeoffTrim"];
const BODY = CONSTS.map((n) => extractConst(SRC, n)).join("\n") + "\n"
  + FUNCS.map((n) => extractFunction(SRC, n)).join("\n\n");

function page(values = {}) {
  const document = makeDom();
  const $ = (id) => document.getElementById(id);
  const api = new Function("document", "$", "schema", "PROJECT", "labelFitError", "buildAircraftIni", "IC", "XP", "TN", "TT", "withHottest", "withFuelTotal",
    `let profile = { schema_version: 1, meta: { engines:1, cylinders:4, tanks:2, speed_unit:"kt",
       baro_unit:"inHg", twin_speeds:false }, values: {} };
     let savedVersion = null, migratedReserve = null;
     ${BODY}
     wireTakeoffTrim();
     return { render, validate, buildIni, importIni,
              get profile() { return profile; }, set profile(p) { profile = p; } };`,
  )(document, $, SCHEMA, "1", labelFitError, buildAircraftIni, IC, XP, TN, TT, withHottest, withFuelTotal);
  Object.assign(api.profile.values, values);
  api.render();
  const type = (id, v) => { const i = $(id); i.value = String(v); i.fire("input"); };
  return { api, $, type };
}
const iniLines = (text) => text.split("\n").filter((l) => l.startsWith("TRIM"));

test("the card offers a low and a high end for pitch, roll and yaw, each -100 to 100", () => {
  assert.deepEqual(TRIM_INPUTS.map((t) => t.fk), TT.TRIM_AXES.flatMap(({ key }) => [`${key}.takeoffLow`, `${key}.takeoffHigh`]));
  for (const t of TRIM_INPUTS) {
    assert.match(t.tag, /type="number"/); assert.match(t.tag, /min="-100"/); assert.match(t.tag, /max="100"/);
  }
  assert.deepEqual([TT.TRIM_MIN, TT.TRIM_MAX], [-100, 100]);
});

test("typed ends are stored as percent and written to aircraft.ini like any value; blank writes nothing", () => {
  const { api, type } = page();
  assert.deepEqual(iniLines(api.buildIni()), []);
  type("trim-TRIMP-low", "10"); type("trim-TRIMP-high", "35"); type("trim-TRIMY-low", "-12.5"); type("trim-TRIMY-high", "0");
  assert.deepEqual(api.profile.values, { "TRIMP.takeoffLow": 10, "TRIMP.takeoffHigh": 35,
                                         "TRIMY.takeoffLow": -12.5, "TRIMY.takeoffHigh": 0 });
  assert.deepEqual(iniLines(api.buildIni()),
    ["TRIMP.takeoffHigh = 35", "TRIMP.takeoffLow = 10", "TRIMY.takeoffHigh = 0", "TRIMY.takeoffLow = -12.5"]);
  // What config-pull serves is the same file.
  assert.deepEqual(iniLines(deviceFixgw(JSON.parse(JSON.stringify(api.profile))).aircraft_ini), iniLines(api.buildIni()));
  type("trim-TRIMY-low", ""); type("trim-TRIMY-high", "");
  assert.deepEqual(iniLines(api.buildIni()), ["TRIMP.takeoffHigh = 35", "TRIMP.takeoffLow = 10"]);
});

test("a saved range loads into the card, and an imported aircraft.ini brings it back", () => {
  const { api, $ } = page({ "TRIMR.takeoffLow": -5, "TRIMR.takeoffHigh": 5 });
  assert.equal($("trim-TRIMR-low").value, "-5"); assert.equal($("trim-TRIMR-high").value, "5");
  assert.equal($("trim-TRIMP-low").value, "");
  const ini = api.buildIni();
  const fresh = page();
  fresh.api.importIni(ini);
  assert.equal(fresh.$("trim-TRIMR-low").value, "-5");
  assert.deepEqual(iniLines(fresh.api.buildIni()), iniLines(ini));
});

test("low at or above high, or an end past the stop, blocks Save with the server's words", () => {
  const { api, $, type } = page();
  type("trim-TRIMP-low", "35"); type("trim-TRIMP-high", "10");
  let r = api.validate();
  assert.deepEqual(r.hard, ["Pitch takeoff trim: the low end (35%) must be below the high end (10%)"]);
  assert.deepEqual(r.hard, aircraftProfileErrors(api.profile), "page and save refuse alike");
  assert.equal($("save").disabled, true);
  assert.ok($("trim-TRIMP-low").classList.contains("err") && $("trim-TRIMP-high").classList.contains("err"));
  type("trim-TRIMP-high", "35");
  assert.match(api.validate().hard[0], /low end \(35%\) must be below the high end \(35%\)/, "equal ends draw no band");
  type("trim-TRIMP-low", "10"); type("trim-TRIMP-high", "101");
  r = api.validate();
  assert.deepEqual(r.hard, ["Pitch takeoff trim high end (101%) must be -100 to 100%"]);
  assert.ok($("trim-TRIMP-high").classList.contains("err") && !$("trim-TRIMP-low").classList.contains("err"));
  type("trim-TRIMP-high", "100");
  assert.deepEqual(api.validate().hard, []);
  assert.equal($("save").disabled, false);
});

test("one end alone saves, with a warning that no band is drawn", () => {
  const { api, $, type } = page();
  type("trim-TRIMY-high", "20");
  const r = api.validate();
  assert.deepEqual(r.hard, []);
  assert.deepEqual(r.errs, ["Yaw takeoff trim has only its high end set: the display draws no band until both are"]);
  assert.equal($("save").disabled, false);
  assert.deepEqual(aircraftProfileErrors(api.profile), []);
});

test("the save check: unset, a valid range or one end passes; an inverted range or a value past the stop is a 422", () => {
  const prof = (values) => ({ schema_version: 1, meta: {}, values });
  assert.equal(checkAircraftProfilePut({ profile: prof({}) }).ok, true);
  assert.equal(checkAircraftProfilePut({ profile: prof({ "TRIMP.takeoffLow": -100, "TRIMP.takeoffHigh": 100 }) }).ok, true);
  assert.equal(checkAircraftProfilePut({ profile: prof({ "TRIMR.takeoffHigh": 3 }) }).ok, true);
  for (const [values, re] of [
    [{ "TRIMR.takeoffLow": 5, "TRIMR.takeoffHigh": -5 }, /^Roll takeoff trim: the low end \(5%\) must be below/],
    [{ "TRIMY.takeoffLow": -100.5 }, /^Yaw takeoff trim low end \(-100.5%\) must be -100 to 100%$/],
  ]) {
    const r = checkAircraftProfilePut({ profile: prof(values) });
    assert.equal(r.ok, false); assert.equal(r.status, 422);
    assert.equal(r.errors.length, 1); assert.match(r.errors[0], re);
  }
});
