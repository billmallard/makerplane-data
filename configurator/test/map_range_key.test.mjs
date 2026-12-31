// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// MAPNM1b (AER-6964, fix-gateway#293): MAPRANGE is the moving map's range in
// NM, no longer a rung index (fix-gateway#337, pyEfis#665).
//
//   1. Every moving map the editor writes carries `range_key: MAPRANGE`, so the
//      external controls (Tessera, Knobster) and the RANGE keys reach it with no
//      Bind-a-control on the screen. A key the user chose is kept.
//   2. Bind a control writes the schema's `bindable.step` action when one is
//      named: `step value: MAPRANGE, 1`, one rung of the map's own ladder, where
//      `change value: MAPRANGE,1` would be +1 NM a tap.
//
// Runs the REAL functions out of editor.html (test/support/extract.mjs).

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { editorSource, extractFunction } from "./support/extract.mjs";

const src = editorSource();
const SAVE = ["round1", "expandGroups", "coerceNumericOptions", "spanOf", "toScreenInstrument", "toPyefisDoc"];
const BIND = ["bindKeyName", "bindOpLabel", "applyBinding"];
const body = [...SAVE, ...BIND].map((f) => extractFunction(src, f)).join("\n\n");

// The moving_map.range_nm record as pyEfis#665 builds it, and the pre-#665 one.
const RANGE_STEP = { semantics: "scalar", key_option: "range_key", step: "step value" };
const RANGE_LADDER = { semantics: "index_ladder", key_option: "range_key", ladder_option: "range_ladder" };

function makeEditor(rangeBindable = RANGE_STEP) {
  const state = {
    schema: {
      common_options: {},
      instruments: {
        moving_map: {
          options: {
            range_nm: { type: "number", default: 10.0, bindable: rangeBindable },
            range_key: { type: "fixkey", default: "" },
            show_terrain: { type: "boolean", default: true,
              bindable: { semantics: "bool", key_option: "terrain_key" } },
          },
        },
        tab_section: { containers: [{ name: "tabs", label: "Tabs" }] },
      },
    },
    groupsById: {},
    screen: { width: 1280, height: 800, inches: null },
    defaultScreen: "PANEL",
  };
  const stubs = `
    function alert(m) { throw new Error(m); }
    function deriveConditionKeys() {}
    function renderCanvas() {}
    function renderProps() {}
  `;
  const api = new Function("state", `${stubs}\n${body}\nreturn { toPyefisDoc, applyBinding, bindOpLabel };`)(state);
  return { state, api };
}

const at = { row: 0, column: 0, span: { rows: 50, columns: 50 } };
const map = (options = {}) => ({ type: "moving_map", ...at, options });
const button = () => ({ type: "button", ...at, options: { dbkey: "TSBTN{id}12" } });

function save(instruments) {
  const { state, api } = makeEditor();
  state.screens = [{ name: "PANEL", layout: { rows: 110, columns: 200 }, instruments }];
  return api.toPyefisDoc().screens.PANEL.instruments;
}

test("a moving map with no range key is written following MAPRANGE", () => {
  const [out] = save([map()]);
  assert.equal(out.options.range_key, "MAPRANGE");
});

test("a moving map whose range key was cleared to empty still follows MAPRANGE", () => {
  const [out] = save([map({ range_key: "", range_nm: 20 })]);
  assert.equal(out.options.range_key, "MAPRANGE");
  assert.equal(out.options.range_nm, 20);
});

test("a range key the user chose is kept", () => {
  const [out] = save([map({ range_key: "MAP2RANGE" })]);
  assert.equal(out.options.range_key, "MAP2RANGE");
});

test("a moving map inside a tab section follows MAPRANGE", () => {
  const tabs = { type: "tab_section", ...at, options: {},
    tabs: [{ label: "MAP", layout: { rows: 110, columns: 200 }, instruments: [map()] }] };
  const [out] = save([tabs]);
  assert.equal(out.tabs[0].instruments[0].options.range_key, "MAPRANGE");
});

test("two maps on one screen both follow MAPRANGE (accepted: they zoom together)", () => {
  const out = save([map(), map()]);
  assert.deepEqual(out.map((i) => i.options.range_key), ["MAPRANGE", "MAPRANGE"]);
});

test("other instruments get no range key", () => {
  const [out] = save([button()]);
  assert.equal(out.options.range_key, undefined);
});

function bind(rangeBindable, propName = "range_nm") {
  const { state, api } = makeEditor(rangeBindable);
  const target = map();
  const inst = button();
  const spec = state.schema.instruments.moving_map.options[propName];
  api.applyBinding(inst, target, { name: propName, spec, bindable: spec.bindable }, "MAPRANGE", false);
  return { inst, target, api };
}

test("binding RANGE writes the schema's step action, one rung a tap", () => {
  const { inst, target } = bind(RANGE_STEP);
  assert.equal(target.options.range_key, "MAPRANGE");
  assert.deepEqual(inst.options.conditions,
    [{ when: "CLICKED eq true", actions: [{ "step value": "MAPRANGE, 1" }] }]);
});

test("a scalar setting with no step keeps change value", () => {
  const { inst } = bind({ semantics: "scalar", key_option: "range_key" });
  assert.deepEqual(inst.options.conditions[0].actions, [{ "change value": "MAPRANGE,1" }]);
});

test("a pre-#665 index ladder keeps change value wrap", () => {
  const { inst } = bind(RANGE_LADDER);
  assert.deepEqual(inst.options.conditions[0].actions, [{ "change value wrap": "MAPRANGE,1" }]);
});

test("a bool setting keeps toggle bit", () => {
  const { inst } = bind(RANGE_STEP, "show_terrain");
  assert.deepEqual(inst.options.conditions[0].actions, [{ "toggle bit": "MAPRANGE" }]);
});

test("the bind helper says a stepped setting steps its ladder", () => {
  const { api } = makeEditor();
  assert.equal(api.bindOpLabel(RANGE_STEP), "step along its own ladder");
  assert.equal(api.bindOpLabel(RANGE_LADDER), "cycle through the options");
  assert.equal(api.bindOpLabel({ semantics: "bool" }), "toggle it on / off");
});

test("the dev schema's own range record binds to step value", () => {
  // schema_pyefis_dev.json is the served dev schema, built from pyEfis#665.
  const dev = JSON.parse(readFileSync(new URL("./fixtures/schema_pyefis_dev.json", import.meta.url), "utf8"));
  const { inst } = bind(dev.instruments.moving_map.options.range_nm.bindable);
  assert.deepEqual(inst.options.conditions[0].actions, [{ "step value": "MAPRANGE, 1" }]);
  assert.ok(dev.actions.some((a) => a.verb === "step value"), "step value is in the actions catalogue");
});
