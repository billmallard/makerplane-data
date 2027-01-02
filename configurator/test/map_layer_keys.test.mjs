// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-7555 (found on the TESS9 bench, AER-7530): every moving map the editor
// writes follows the map's control keys, as it follows MAPRANGE. The Tessera
// MAP page and pyEfis's MAPCTL2 buttons write MAPAIRPORTS..MAPTRAFFIC,
// MAPSTYLE, MAPRADAR and MAPMETAR; a map saved without `layer_keys`,
// `map_style_key`, `nexrad_key` and `flight_category_key` lights the head's
// lamps but ignores every press. A key the user chose is kept.
//
// AER-8194: the same for the map page's ORIENT and ND keys, MAPORIENT and
// MAPNDMODE (MAPORIENT1, TESSND1), through `orientation_key` and `nd_mode_key`.
//
// Runs the REAL functions out of editor.html (test/support/extract.mjs).

import { test } from "node:test";
import assert from "node:assert/strict";
import { editorSource, extractFunction } from "./support/extract.mjs";

const src = editorSource();
const body = ["round1", "expandGroups", "coerceNumericOptions", "spanOf", "toScreenInstrument", "toPyefisDoc"]
  .map((f) => extractFunction(src, f)).join("\n\n");

const MAP_KEYS = { layer_keys: "MAP", map_style_key: "MAPSTYLE",
  nexrad_key: "MAPRADAR", flight_category_key: "MAPMETAR",
  orientation_key: "MAPORIENT", nd_mode_key: "MAPNDMODE" };

function save(instruments) {
  const state = {
    schema: { common_options: {}, instruments: {
      moving_map: { options: {} },
      tab_section: { containers: [{ name: "tabs", label: "Tabs" }] },
    } },
    groupsById: {},
    screen: { width: 1280, height: 800, inches: null },
    defaultScreen: "PANEL",
    screens: [{ name: "PANEL", layout: { rows: 110, columns: 200 }, instruments }],
  };
  const api = new Function("state", `function alert(m) { throw new Error(m); }\n${body}\nreturn { toPyefisDoc };`)(state);
  return api.toPyefisDoc().screens.PANEL.instruments;
}

const at = { row: 0, column: 0, span: { rows: 50, columns: 50 } };
const map = (options = {}) => ({ type: "moving_map", ...at, options });

test("a moving map is written following the map's layer, style, radar, METAR, orientation and ND keys", () => {
  const [out] = save([map()]);
  assert.deepEqual(out.options, { range_key: "MAPRANGE", ...MAP_KEYS });
});

test("keys cleared to empty still follow the map keys", () => {
  const [out] = save([map({ layer_keys: "", nexrad_key: "", orientation_key: "", nd_mode_key: "" })]);
  assert.equal(out.options.layer_keys, "MAP");
  assert.equal(out.options.nexrad_key, "MAPRADAR");
  assert.equal(out.options.orientation_key, "MAPORIENT");
  assert.equal(out.options.nd_mode_key, "MAPNDMODE");
});

test("keys the user chose are kept", () => {
  const [out] = save([map({ layer_keys: "MAP2", map_style_key: "MAP2STYLE" })]);
  assert.equal(out.options.layer_keys, "MAP2");
  assert.equal(out.options.map_style_key, "MAP2STYLE");
  assert.equal(out.options.flight_category_key, "MAPMETAR");
  const [out2] = save([map({ orientation_key: "MAP2ORIENT", nd_mode_key: "MAP2NDMODE" })]);
  assert.equal(out2.options.orientation_key, "MAP2ORIENT");
  assert.equal(out2.options.nd_mode_key, "MAP2NDMODE");
});

test("the map's own orientation and ND mode are written beside the keys", () => {
  // pyEfis seeds MAPORIENT and MAPNDMODE from them while the keys sit at their
  // initial, so a map configured north up or ND arc boots that way.
  const [out] = save([map({ orientation: "north_up", nd_mode: "expanded" })]);
  assert.equal(out.options.orientation, "north_up");
  assert.equal(out.options.nd_mode, "expanded");
  assert.equal(out.options.orientation_key, "MAPORIENT");
  assert.equal(out.options.nd_mode_key, "MAPNDMODE");
});

test("a moving map inside a tab section follows the map keys", () => {
  const tabs = { type: "tab_section", ...at, options: {},
    tabs: [{ label: "MAP", layout: { rows: 110, columns: 200 }, instruments: [map()] }] };
  const [out] = save([tabs]);
  assert.equal(out.tabs[0].instruments[0].options.layer_keys, "MAP");
});

test("other instruments get no map keys", () => {
  const [out] = save([{ type: "button", ...at, options: { dbkey: "TSBTN{id}12" } }]);
  for (const k of Object.keys(MAP_KEYS)) assert.equal(out.options[k], undefined);
});
