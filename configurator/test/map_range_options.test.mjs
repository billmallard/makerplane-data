// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// DCLTR6 (AER-7158, makerplane-data#279): the configurator twin of DCLTR5
// (pyEfis#697), which made every moving-map range gate a per-layer option
// with today's constant as its default.
//
//   1. The dev schema fixture's moving map exposes all eleven options, each a
//      number with a label, help, minimum 0 and the old constant as default.
//   2. The properties panel puts each one under its own layer_<id> switch,
//      indented, even if a schema declares it somewhere else.
//   3. A value typed into the panel saves to the screen YAML and loads back;
//      an option left alone stays out of the saved file.
//
// Runs the REAL functions out of editor.html (test/support/extract.mjs).

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import jsyaml from "js-yaml";
import { editorSource, extractFunction, optionFieldSource } from "./support/extract.mjs";

const SCHEMA = JSON.parse(readFileSync(new URL("./fixtures/schema_pyefis_dev.json", import.meta.url), "utf8"));
const MAP = SCHEMA.instruments.moving_map.options;

// pyEfis#697: option -> [its layer switch, the constant it replaced].
const DCLTR5 = {
  airports_max_nm: ["layer_airports", 80],
  airports_ident_max_nm: ["layer_airports", 40],
  navaids_max_nm: ["layer_navaids", 160],
  navaids_freq_max_nm: ["layer_navaids", 40],
  fixes_max_nm: ["layer_fixes", 20],
  airways_max_nm: ["layer_airways", 160],
  airways_label_max_nm: ["layer_airways", 80],
  flight_plan_max_nm: ["layer_flight_plan", 160],
  flight_plan_ident_max_nm: ["layer_flight_plan", 80],
  roads_max_nm: ["layer_roads", 80],
  rivers_max_nm: ["layer_rivers", 60],
};

// Range options pyEfis added after DCLTR5, same shape: option -> [its layer
// switch, its default]. airports_far_max_nm is DCLTR7 (AER-7160); the
// airspace three are AIRSP4 (AER-7590).
const LATER = {
  airports_far_max_nm: ["layer_airports", 250],
  airspace_max_nm: ["layer_airspace", 160],
  airspace_d_max_nm: ["layer_airspace", 80],
  airspace_label_max_nm: ["layer_airspace", 40],
};
const RANGES = { ...DCLTR5, ...LATER };

const src = editorSource();
const FNS = ["layerGroupedOptions", "roundTrip", "setOpt", "refWrites",
  "round1", "expandGroups", "coerceNumericOptions", "spanOf", "toScreenInstrument", "toPyefisDoc", "fromStoredDoc"];

class El {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this.handlers = {};
    this.className = ""; this.textContent = ""; this.title = ""; this.value = ""; this.checked = false;
  }
  setAttribute() {}
  appendChild(c) { this.children.push(c); return c; }
  addEventListener(ev, fn) { this.handlers[ev] = fn; }
}
const document = { createElement: (t) => new El(t) };

function editor() {
  const state = {
    schema: SCHEMA, groupsById: {}, aircraftRefs: null,
    screen: { width: 1280, height: 800, inches: null }, defaultScreen: "PANEL",
  };
  const api = new Function("document", "state", "renderCanvas", "renderProps",
    optionFieldSource(src) + "\n" + FNS.map((n) => extractFunction(src, n)).join("\n\n")
    + `\nreturn { optionField, ${FNS.join(", ")} };`)(
    document, state, () => {}, () => {});
  return { state, api };
}

// The panel's option order and indentation, as renderProps lays it out.
const panel = (options) => editor().api.layerGroupedOptions(Object.keys(options));

test("the dev schema's moving map exposes every range option", () => {
  for (const [name, [, dflt]] of Object.entries(RANGES)) {
    const spec = MAP[name];
    assert.ok(spec, `${name} missing from the dev schema`);
    assert.equal(spec.type, "number", name);
    assert.equal(spec.default, dflt, `${name} default`);
    assert.equal(spec.min, 0, `${name} min`);
    assert.ok(spec.label && spec.help, `${name} label and help`);
  }
});

test("each range option sits under its layer switch, indented", () => {
  const order = panel(MAP);
  const names = order.map(([n]) => n);
  for (const [name, [sw]] of Object.entries(RANGES)) {
    const i = names.indexOf(name), s = names.indexOf(sw);
    assert.ok(s >= 0 && i > s, `${name} after ${sw}`);
    // Nothing but the same layer's range options between the switch and it.
    for (const [n, sub] of order.slice(s + 1, i)) assert.ok(sub && RANGES[n]?.[0] === sw, `${n} between ${sw} and ${name}`);
    assert.equal(order[i][1], true, `${name} indented`);
  }
  // The switches themselves, and everything else RANGES did not add, are not indented.
  for (const [n, sub] of order) if (sub) assert.match(n, /_max_nm$/, n);
  assert.deepEqual(names.slice().sort(), Object.keys(MAP).sort(), "every option still shown, once");
});

test("a range option the schema declares elsewhere still groups with its switch", () => {
  // The options in an order pyEfis did not use: the range options last.
  const shuffled = Object.fromEntries([
    ...Object.entries(MAP).filter(([n]) => !RANGES[n]),
    ...Object.entries(MAP).filter(([n]) => RANGES[n]).reverse(),
  ]);
  const names = panel(shuffled).map(([n]) => n);
  for (const [name, [sw]] of Object.entries(RANGES)) {
    const i = names.indexOf(name), s = names.indexOf(sw);
    assert.ok(i > s && names.slice(s + 1, i).every((n) => RANGES[n]?.[0] === sw), `${name} under ${sw}`);
  }
});

test("an instrument with no layer switches keeps the schema's order, nothing indented", () => {
  const opts = SCHEMA.instruments.horizontal_situation_indicator.options;
  assert.deepEqual(panel(opts), Object.keys(opts).map((n) => [n, false]));
});

// The panel's number field for `name`, typed into the way a keystroke does.
function type(api, inst, name, text) {
  const inp = api.optionField(inst, name, MAP[name]).children.at(-1);
  assert.equal(inp.type, "number");
  assert.equal(inp.placeholder, MAP[name].default, `${name} shows its default while unset`);
  inp.value = text;
  inp.handlers.input();
}

function saveAndLoad(state, api, inst) {
  state.screens = [{ name: "PANEL", layout: { rows: 110, columns: 200 }, instruments: [inst] }];
  const yaml = jsyaml.dump(api.toPyefisDoc());
  const saved = jsyaml.load(yaml).screens.PANEL.instruments[0].options;
  const loaded = api.fromStoredDoc(jsyaml.load(yaml)).screens[0].instruments[0].options;
  return { yaml, saved, loaded };
}

test("a range set in the panel round-trips through the saved YAML", () => {
  const { state, api } = editor();
  const inst = { type: "moving_map", row: 0, column: 0, span: { rows: 50, columns: 50 }, options: {} };
  type(api, inst, "airports_max_nm", "173");
  type(api, inst, "navaids_freq_max_nm", "0");
  type(api, inst, "roads_max_nm", "12.5");
  const { yaml, saved, loaded } = saveAndLoad(state, api, inst);
  assert.match(yaml, /^ {10}airports_max_nm: 173$/m);
  for (const o of [saved, loaded]) {
    assert.equal(o.airports_max_nm, 173);
    assert.equal(o.navaids_freq_max_nm, 0);
    assert.equal(o.roads_max_nm, 12.5);
  }
});

test("a range left alone, or cleared, stays out of the saved file", () => {
  const { state, api } = editor();
  const inst = { type: "moving_map", row: 0, column: 0, span: { rows: 50, columns: 50 }, options: {} };
  type(api, inst, "fixes_max_nm", "30");
  type(api, inst, "fixes_max_nm", "");
  const { saved, loaded } = saveAndLoad(state, api, inst);
  for (const name of Object.keys(DCLTR5)) {
    assert.equal(name in saved, false, `${name} saved`);
    assert.equal(name in loaded, false, `${name} loaded`);
  }
});
