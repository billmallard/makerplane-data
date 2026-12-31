// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// BINDPANEL1 (makerplane-data#331): the data bindings a panel implies ride
// with it. A moving map following the Tessera MAP page's keys (AER-7555,
// AER-8194) brings the bindings that write them; a panel without one brings
// none, so a device without the map carries no dead bindings. The records are
// pyEfis's stock ones, {id} left for the device.
//
// Runs the REAL functions out of editor.html (test/support/extract.mjs), with
// the real public/panel_bindings.js the editor loads at boot (AER-9430).

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import jsyaml from "js-yaml";
import { editorSource, extractFunction } from "./support/extract.mjs";
import * as panelBindings from "../public/panel_bindings.js";

const src = editorSource();
const body = ["round1", "expandGroups", "coerceNumericOptions", "spanOf", "toScreenInstrument", "toPyefisDoc",
  "panelDatabindings", "serializeDesign"]
  .map((f) => extractFunction(src, f)).join("\n\n");

function editor(screens, window = {}, mod = panelBindings) {   // no jsyaml: serializeDesign writes JSON
  const state = {
    panelBindings: mod,
    schema: { common_options: {}, instruments: {
      moving_map: { options: {} },
      airspeed_tape: { options: {} },
      tab_section: { containers: [{ name: "tabs", label: "Tabs" }] },
    } },
    groupsById: {},
    screen: { width: 1280, height: 800, inches: null },
    defaultScreen: Object.keys(screens)[0],
    screens: Object.entries(screens).map(([name, instruments]) =>
      ({ name, layout: { rows: 110, columns: 200 }, instruments })),
  };
  return new Function("state", "window", "jsyaml",
    `function alert(m) { throw new Error(m); }\nfunction currentAdvisory() { return null; }\n${body}\n`
    + "return { toPyefisDoc, panelDatabindings, serializeDesign };")(state, window, window.jsyaml);
}
const saved = (screens) => JSON.parse(editor(screens).serializeDesign());

const at = { row: 0, column: 0, span: { rows: 50, columns: 50 } };
const map = (options = {}) => ({ type: "moving_map", ...at, options });
const asi = () => ({ type: "airspeed_tape", ...at, options: {} });

// databindings/stock.yaml on pyEfis dev 4ffbdad, TSBTN{id}53..63 and 66..68.
const STOCK = [
  ["53", "toggle bit", "MAPAIRPORTS"], ["54", "toggle bit", "MAPFIXES"],
  ["55", "toggle bit", "MAPNAVAIDS"], ["56", "toggle bit", "MAPAIRWAYS"],
  ["57", "toggle bit", "MAPROADS"], ["58", "toggle bit", "MAPRIVERS"],
  ["59", "change value wrap", "MAPSTYLE, 1, 3"], ["60", "toggle bit", "MAPRADAR"],
  ["61", "toggle bit", "MAPMETAR"], ["62", "toggle bit", "MAPTRAFFIC"],
  ["63", "toggle bit", "MAPAIRSPACE"], ["66", "change value wrap", "MAPORIENT, 1, 2"],
  ["67", "change value wrap", "MAPNDMODE, 1, 3, skip 1 while MAPORIENT 1"],
  ["68", "toggle bit", "MAPGLIDE"],
].map(([slot, action, args]) => ({ key: `TSBTN{id}${slot}`, condition: true, action, args }));

test("a panel with a moving map saves the MAP page bindings, as pyEfis's stock ones", () => {
  assert.deepEqual(saved({ PANEL: [map()] }).databindings, STOCK);
});

test("a panel without a moving map saves no databindings block", () => {
  const doc = saved({ PANEL: [asi()] });
  assert.equal("databindings" in doc, false);
  assert.deepEqual(Object.keys(doc), ["main", "screens"]);
});

test("a map inside a tab section, on a second screen, still brings them", () => {
  const tabs = { type: "tab_section", ...at, options: {},
    tabs: [{ label: "MAP", layout: { rows: 110, columns: 200 }, instruments: [map()] }] };
  assert.deepEqual(saved({ PFD: [asi()], MFD: [tabs] }).databindings, STOCK);
});

test("two maps bring each binding once", () => {
  assert.deepEqual(saved({ PANEL: [map(), map()] }).databindings, STOCK);
});

test("a map on keys of its own brings only the bindings for keys it still follows", () => {
  // MAP2 layers and a MAP2STYLE style: the Tessera writes MAP*, so its layer
  // and style presses mean nothing here; radar, METAR, orientation and ND
  // still follow the stock keys.
  const keys = saved({ PANEL: [map({ layer_keys: "MAP2", map_style_key: "MAP2STYLE" })] })
    .databindings.map((b) => b.args.split(",")[0]);
  assert.deepEqual(keys, ["MAPRADAR", "MAPMETAR", "MAPORIENT", "MAPNDMODE"]);
});

test("panelDatabindings reads only moving maps", () => {
  const { panelDatabindings } = editor({ PANEL: [] });
  const notMap = { PANEL: { instruments: [{ type: "airspeed_tape", options: { layer_keys: "MAP" } }] } };
  assert.deepEqual(panelDatabindings(notMap), []);
  assert.deepEqual(panelDatabindings(undefined), []);
});

test("the save is byte for byte the fixture config-pull's tests install", () => {
  // tests/fixtures/served_panel_bindings.yaml is what tests/test_config_pull_bindings.py
  // pulls; this keeps the two sides on one contract.
  const url = new URL("../../tests/fixtures/served_panel_bindings.yaml", import.meta.url);
  const panel = { type: "moving_map", row: 0, column: 0, span: { rows: 110, columns: 200 }, options: {} };
  const text = editor({ MAP: [panel] }, { jsyaml }).serializeDesign();
  assert.equal(text, readFileSync(url, "utf8"));
});

test("an editor that could not load panel_bindings.js saves none (the pull derives them)", () => {
  const doc = JSON.parse(editor({ PANEL: [map()] }, {}, null).serializeDesign());
  assert.equal("databindings" in doc, false);
});
