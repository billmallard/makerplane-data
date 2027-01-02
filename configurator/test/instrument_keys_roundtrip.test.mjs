// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// EDPSAVE1 (AER-8842): a load and save keeps every instrument and layout key
// the editor does not own. pyEfis reads `move`, `disabled`, `display_state`,
// `replace`, `preferences`, `ratio`, and a ganged gauge's `gang_type` and
// `groups` (screenbuilder.py raises without `gang_type`); the editor used to
// write back only type/row/column/span/options and layout rows/columns, so a
// stock screen lost them on its first save.
//
// Runs the REAL functions out of editor.html (brace-matched, not
// reimplemented -- see test/support/extract.mjs).

import { test } from "node:test";
import assert from "node:assert/strict";
import jsyaml from "js-yaml";
import { editorSource, extractFunction } from "./support/extract.mjs";

const src = editorSource();
const FUNCS = [
  "round1", "expandGroups", "coerceNumericOptions", "spanOf", "toScreenInstrument", "toPyefisDoc", "fromStoredDoc",
];
const body = FUNCS.map((f) => extractFunction(src, f)).join("\n\n");

const SCHEMA = {
  common_options: {},
  instruments: {
    arc_gauge: { label: "Arc gauge", options: {} },
    tab_section: { label: "Tabs", options: {}, containers: [{ name: "tabs" }] },
  },
};

function load(doc) {
  const state = { schema: SCHEMA, groupsById: {} };
  const api = new Function("state", `${body}\n return { toPyefisDoc, fromStoredDoc };`)(state);
  Object.assign(state, api.fromStoredDoc(doc));
  return { state, api };
}

const span = { rows: 20, columns: 40 };
// Shapes from pyEfis's own stock config (includes/arcs/horizontal/...).
const GANGED = {
  type: "ganged_arc_gauge", row: 0, column: 0, span, gang_type: "horizontal", display_state: 1,
  groups: [{ name: "Engine", instruments: [{ preferences: "ARC1" }, { preferences: "ARC2" }] }],
};
const ARC = {
  type: "arc_gauge", row: 20, column: 0, span, options: { dbkey: "OILP1" },
  move: { shrink: 10, justify: ["left"] }, disabled: false, display_state: 2,
  replace: { "{id}": "1" }, preferences: "ARC3", ratio: 1.5,
};
const DOC = {
  main: { screenWidth: 1280, screenHeight: 800, defaultScreen: "PFD" },
  screens: {
    PFD: {
      module: "pyefis.screens.screenbuilder", title: "PFD",
      layout: { rows: 110, columns: 200, draw_grid: true },
      instruments: [GANGED, ARC],
    },
  },
};

test("acceptance: every instrument and layout key pyEfis reads survives a load and save", () => {
  const { api } = load(structuredClone(DOC));
  const saved = jsyaml.load(jsyaml.dump(api.toPyefisDoc())).screens.PFD;
  assert.deepEqual(saved.layout, { rows: 110, columns: 200, draw_grid: true });
  assert.deepEqual(saved.instruments, [GANGED, ARC]);
});

test("a container's tab instruments keep their keys too", () => {
  const inner = { ...structuredClone(ARC), row: 0 };
  const doc = structuredClone(DOC);
  doc.screens.PFD.instruments = [{
    type: "tab_section", row: 0, column: 0, span, disabled: true,
    tabs: [{ label: "ENG", layout: { rows: 50, columns: 50 }, instruments: [inner] }],
  }];
  const { api } = load(doc);
  const saved = jsyaml.load(jsyaml.dump(api.toPyefisDoc())).screens.PFD.instruments[0];
  assert.equal(saved.disabled, true);
  assert.deepEqual(saved.tabs[0].instruments, [inner]);
});

test("editor scratch keys stay out of the saved instrument", () => {
  const doc = structuredClone(DOC);
  doc.screens.PFD.instruments = [{ ...structuredClone(ARC), activeTab: 1, _tileRaw: [true], _condRaw: [false] }];
  const { api } = load(doc);
  const saved = api.toPyefisDoc().screens.PFD.instruments[0];
  for (const k of ["activeTab", "_tileRaw", "_condRaw"]) assert.equal(k in saved, false, k);
  assert.deepEqual(saved, ARC);
});

test("an owned key is still the editor's: an edited row and stripped option win over the loaded ones", () => {
  const doc = structuredClone(DOC);
  doc.screens.PFD.instruments = [{ ...structuredClone(ARC), options: { dbkey: "OILP1", preview_scene: "x" } }];
  const { state, api } = load(doc);
  state.screens[0].instruments[0].row = 42;
  const saved = api.toPyefisDoc().screens.PFD.instruments[0];
  assert.equal(saved.row, 42);
  assert.deepEqual(saved.options, { dbkey: "OILP1" });
});
