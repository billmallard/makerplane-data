// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-345 acceptance criterion: an instrument placed into a tab_section's
// active tab via the canvas drop-target, and one hand-authored as YAML and
// pasted into the Code pane, must save to byte-identical output. Phase A
// (makerplane-data#40) already proved the save/load recursion works --
// verified directly on issue #44 by tracing fromStoredDoc()/toScreenInstrument()
// on origin/dev -- this test pins that proof down as a permanent regression
// guard now that Phase B's canvas changes (drop-target + nested twin) live
// nearby. It deliberately does NOT touch renderCanvas()/buildContainerTwin();
// those need a browser and aren't what's at risk here -- the wire format is.
//
// Runs the REAL functions out of editor.html (brace-matched, not
// reimplemented -- see test/support/extract.mjs / tools/twin_proto.mjs),
// so this fails the moment Phase B code accidentally changes
// toScreenInstrument()/fromStoredDoc()/expandGroups()'s behaviour.

import { test } from "node:test";
import assert from "node:assert/strict";
import jsyaml from "js-yaml";
import { editorSource, extractFunction, extractConst } from "./support/extract.mjs";

const FUNCS = ["round1", "expandGroups", "coerceNumericOptions", "spanOf", "toScreenInstrument", "toPyefisDoc", "fromStoredDoc"];
const body = FUNCS.map((f) => extractFunction(editorSource(), f)).join("\n\n");

// A fresh sandbox per scenario -- `state` is a free variable the extracted
// functions close over (the same trick editor.html itself relies on, and
// tools/twin_proto.mjs's proto page uses to stub `state`).
function makeSandbox() {
  const state = {
    schema: { instruments: { tab_section: { containers: [{ name: "tabs", label: "Tabs" }] } } },
    groupsById: {},
  };
  const build = new Function("state", `
    ${body}
    return { toPyefisDoc, fromStoredDoc };
  `);
  return { state, api: build(state) };
}

const HAND_AUTHORED_YAML = `
main:
  screenWidth: 1280
  screenHeight: 800
  defaultScreen: PANEL
screens:
  PANEL:
    module: pyefis.screens.screenbuilder
    title: PANEL
    layout: {rows: 110, columns: 200}
    instruments:
      - type: tab_section
        row: 10
        column: 10
        span: {rows: 60, columns: 100}
        tabs:
          - label: Tab 1
            layout: {rows: 110, columns: 200}
            instruments:
              - type: moving_map
                row: 20
                column: 30
                span: {rows: 40, columns: 60}
`;

test("a nested instrument placed via the drop-target round-trips byte-identically with hand-authored YAML", () => {
  // Path A: what the container-scoped drop-target produces (editor.html's
  // canvas drop handler + instrumentForDrop()) -- a plain instrument record
  // pushed straight into tabSection.tabs[activeTab].instruments, in the
  // tab's own coordinate space (AER-345 sec 4b), plus the editor-only
  // `activeTab` UI-state field that must never reach the saved doc.
  const a = makeSandbox();
  a.state.screens = [{
    name: "PANEL",
    layout: { rows: 110, columns: 200 },
    instruments: [{
      type: "tab_section",
      row: 10, column: 10, span: { rows: 60, columns: 100 },
      options: {},
      activeTab: 0,
      tabs: [{
        label: "Tab 1",
        layout: { rows: 110, columns: 200 },
        instruments: [{
          type: "moving_map",
          row: 20, column: 30, span: { rows: 40, columns: 60 },
          options: {},
        }],
      }],
    }],
  }];
  a.state.defaultScreen = "PANEL";
  a.state.screen = { width: 1280, height: 800 };
  const yamlA = jsyaml.dump(a.api.toPyefisDoc(), { lineWidth: 100, noRefs: true });

  // Path B: the same content hand-authored as YAML, pasted into the Code
  // pane (fromStoredDoc()) and immediately resaved.
  const b = makeSandbox();
  const parsed = b.api.fromStoredDoc(jsyaml.load(HAND_AUTHORED_YAML));
  b.state.screens = parsed.screens;
  b.state.defaultScreen = parsed.defaultScreen;
  b.state.screen = parsed.screen;
  const yamlB = jsyaml.dump(b.api.toPyefisDoc(), { lineWidth: 100, noRefs: true });

  assert.equal(yamlA, yamlB);
  assert.ok(!yamlA.includes("activeTab"), "editor-only UI state must never reach the saved doc");
});

// AER-665: tab_position/fg_color/bg_color are plain scalar Props on
// tab_section itself (not the nested "tabs" recursion above), so they ride
// through toScreenInstrument()/fromStoredDoc() as ordinary `options` -- no
// special-casing needed there. This pins that down as a regression guard,
// same as the sec-4b nested-instrument case above.
const HAND_AUTHORED_YAML_WITH_TAB_BAR_OPTIONS = `
main:
  screenWidth: 1280
  screenHeight: 800
  defaultScreen: PANEL
screens:
  PANEL:
    module: pyefis.screens.screenbuilder
    title: PANEL
    layout: {rows: 110, columns: 200}
    instruments:
      - type: tab_section
        row: 10
        column: 10
        span: {rows: 60, columns: 100}
        options: {tab_position: left, fg_color: '#e6edf3', bg_color: '#161b22'}
        tabs:
          - label: Tab 1
            layout: {rows: 110, columns: 200}
            instruments: []
`;

test("tab_position/fg_color/bg_color round-trip byte-identically with hand-authored YAML", () => {
  const a = makeSandbox();
  a.state.screens = [{
    name: "PANEL",
    layout: { rows: 110, columns: 200 },
    instruments: [{
      type: "tab_section",
      row: 10, column: 10, span: { rows: 60, columns: 100 },
      options: { tab_position: "left", fg_color: "#e6edf3", bg_color: "#161b22" },
      activeTab: 0,
      tabs: [{ label: "Tab 1", layout: { rows: 110, columns: 200 }, instruments: [] }],
    }],
  }];
  a.state.defaultScreen = "PANEL";
  a.state.screen = { width: 1280, height: 800 };
  const yamlA = jsyaml.dump(a.api.toPyefisDoc(), { lineWidth: 100, noRefs: true });

  const b = makeSandbox();
  const parsed = b.api.fromStoredDoc(jsyaml.load(HAND_AUTHORED_YAML_WITH_TAB_BAR_OPTIONS));
  b.state.screens = parsed.screens;
  b.state.defaultScreen = parsed.defaultScreen;
  b.state.screen = parsed.screen;
  const yamlB = jsyaml.dump(b.api.toPyefisDoc(), { lineWidth: 100, noRefs: true });

  assert.equal(yamlA, yamlB);
  assert.match(yamlA, /tab_position: left/);
  assert.match(yamlA, /fg_color: '#e6edf3'/);
  assert.match(yamlA, /bg_color: '#161b22'/);
});

// AER-7871 (AER-173 sec 6 Phase C): an EXISTING top-level instrument dragged
// into a tab, and back out. moveIntoTab()/moveOutOfTab() keep the instrument's
// rect on the glass and re-count it in the target grid's cells, so the saved
// YAML must equal the hand-authored doc of each end state. The numbers are
// chosen so the re-base is exact both ways: a 1000x550 canvas makes a screen
// cell 5x5 px; the tab_section's 500x300 box less the 22 px top tab bar
// leaves a 500x278 content box, which a 200x139 tab layout cuts into
// 2.5x2 px cells.
const MOVE_FUNCS = ["rootSpace", "spanOf", "rect", "snapTo", "clamp", "fontScale", "tabLabelPx", "tabBarThickness",
  "tabPosition", "tabContentGeom", "ensureContainerSlot", "defaultActiveTab",
  "screenFrame", "tabFrame", "inFrame", "rebaseGeom", "moveIntoTab", "moveOutOfTab", "reorderLayer"];
const MOVE_CONSTS = ["SNAP", "TAB_BAR_THICKNESS", "TAB_LABEL_PX", "TAB_MIN_LABEL_PX"];
const moveBody = MOVE_CONSTS.map((c) => extractConst(editorSource(), c)).join("\n")
  + "\n" + MOVE_FUNCS.map((f) => extractFunction(editorSource(), f)).join("\n\n");

function makeMoveSandbox(instruments) {
  const state = {
    schema: { instruments: { tab_section: { containers: [{ name: "tabs", label: "Tabs" }] }, moving_map: {} } },
    groupsById: {}, snap: false, canvasW: 1000, canvasH: 550,
  };
  state.screens = [{ name: "PANEL", layout: { rows: 110, columns: 200 }, instruments }];
  state.layout = state.screens[0].layout;
  state.instruments = instruments;
  state.defaultScreen = "PANEL";
  state.screen = { width: 1280, height: 800 };
  const api = new Function("state", `
    ${body}
    ${moveBody}
    return { toPyefisDoc, fromStoredDoc, moveIntoTab, moveOutOfTab, reorderLayer, rebaseGeom, screenFrame, tabFrame };
  `)(state);
  return { state, api };
}

const dumpDoc = (api) => jsyaml.dump(api.toPyefisDoc(), { lineWidth: 100, noRefs: true });
function dumpYaml(yaml) {
  const b = makeSandbox();
  const parsed = b.api.fromStoredDoc(jsyaml.load(yaml));
  b.state.screens = parsed.screens;
  b.state.defaultScreen = parsed.defaultScreen;
  b.state.screen = parsed.screen;
  return jsyaml.dump(b.api.toPyefisDoc(), { lineWidth: 100, noRefs: true });
}

const MAP_ON_SCREEN_YAML = `
main: {screenWidth: 1280, screenHeight: 800, defaultScreen: PANEL}
screens:
  PANEL:
    module: pyefis.screens.screenbuilder
    title: PANEL
    layout: {rows: 110, columns: 200}
    instruments:
      - type: tab_section
        row: 10
        column: 10
        span: {rows: 60, columns: 100}
        tabs:
          - label: Tab 1
            layout: {rows: 139, columns: 200}
            instruments: []
      - type: moving_map
        row: 30
        column: 40
        span: {rows: 20, columns: 40}
`;

// Screen (col 40, row 30) is px (200, 150); less the content origin (50, 72)
// that is (150, 78) px = tab cell (60, 39). Span 200x100 px = 80x50 tab cells.
const MAP_IN_TAB_YAML = `
main: {screenWidth: 1280, screenHeight: 800, defaultScreen: PANEL}
screens:
  PANEL:
    module: pyefis.screens.screenbuilder
    title: PANEL
    layout: {rows: 110, columns: 200}
    instruments:
      - type: tab_section
        row: 10
        column: 10
        span: {rows: 60, columns: 100}
        tabs:
          - label: Tab 1
            layout: {rows: 139, columns: 200}
            instruments:
              - type: moving_map
                row: 39
                column: 60
                span: {rows: 50, columns: 80}
`;

function screenWithMap() {
  return [
    { type: "tab_section", row: 10, column: 10, span: { rows: 60, columns: 100 }, options: {}, activeTab: 0,
      tabs: [{ label: "Tab 1", layout: { rows: 139, columns: 200 }, instruments: [] }] },
    { type: "moving_map", row: 30, column: 40, span: { rows: 20, columns: 40 }, options: {} },
  ];
}

test("an existing instrument dragged into a tab saves as the hand-authored nested doc, re-based to the tab grid", () => {
  const { state, api } = makeMoveSandbox(screenWithMap());
  assert.equal(dumpDoc(api), dumpYaml(MAP_ON_SCREEN_YAML));

  const ns = api.moveIntoTab(1, 0);
  assert.deepEqual(ns, { ci: 0, slot: "tabs", ti: 0, ii: 0 });
  assert.equal(state.instruments.length, 1, "the instrument leaves the screen's list");
  assert.equal(dumpDoc(api), dumpYaml(MAP_IN_TAB_YAML));
});

test("dragged back out of the tab, it saves exactly as it started", () => {
  const { state, api } = makeMoveSandbox(screenWithMap());
  const before = dumpDoc(api);
  const ns = api.moveIntoTab(1, 0);
  const j = api.moveOutOfTab(ns);
  assert.equal(j, 1);
  assert.equal(state.instruments[0].tabs[0].instruments.length, 0, "the tab is empty again");
  assert.equal(dumpDoc(api), before);
});

test("moving into a tab re-points the container's index when the instrument came from below it", () => {
  const inst = screenWithMap().reverse();   // map at 0, tab_section at 1
  const { state, api } = makeMoveSandbox(inst);
  const ns = api.moveIntoTab(0, 1);
  assert.equal(ns.ci, 0);
  assert.equal(state.instruments[ns.ci].type, "tab_section");
  assert.equal(dumpDoc(api), dumpYaml(MAP_IN_TAB_YAML));
});

test("a tab_section never goes into a tab, nor into itself", () => {
  const two = [...screenWithMap().slice(0, 1), ...screenWithMap().slice(0, 1)];
  const { state, api } = makeMoveSandbox(two);
  assert.equal(api.moveIntoTab(1, 0), null);
  assert.equal(api.moveIntoTab(0, 0), null);
  assert.equal(state.instruments.length, 2);
});

test("a drag released past the tab's edge lands where the pointer left it, held on the screen", () => {
  const { state, api } = makeMoveSandbox(screenWithMap());
  const ns = api.moveIntoTab(1, 0);
  // Tab-local (-20, 150): px (50 - 50, 72 + 300) = (0, 372) -> screen (0, 74.4) -> 74.
  const j = api.moveOutOfTab(ns, { column: -20, row: 150, span: { rows: 50, columns: 80 } });
  const m = state.instruments[j];
  assert.deepEqual({ row: m.row, column: m.column, span: m.span }, { row: 74, column: 0, span: { rows: 20, columns: 40 } });
});

test("re-basing holds a span too big for the target grid and keeps it inside", () => {
  const { state, api } = makeMoveSandbox(screenWithMap());
  // 150 screen columns = 750 px = 300 tab cells: held to the tab's 200, and
  // pulled back to column 0 so it fits.
  const g = api.rebaseGeom({ row: 0, column: 150, span: { rows: 100, columns: 150 } },
    api.screenFrame(), api.tabFrame(state.instruments[0]));
  assert.equal(g.span.columns, 200);
  assert.equal(g.column, 0);
  assert.equal(g.span.rows, 139);
  assert.equal(g.row, 0);
});

test("the tab bar's edge moves the tab frame: a left bar shifts the origin right, not down", () => {
  const inst = screenWithMap();
  inst[0].options = { tab_position: "left" };
  const { api } = makeMoveSandbox(inst);
  const f = api.tabFrame(inst[0]);
  assert.deepEqual({ ox: f.ox, oy: f.oy }, { ox: 72, oy: 50 });
  assert.equal(f.gw, (500 - 22) / 200);
  assert.equal(f.gh, 300 / 139);
});

test("reordering a tab's children changes their saved paint order, as the screen's layers do", () => {
  const inst = screenWithMap();
  inst[0].tabs[0].instruments = [
    { type: "moving_map", row: 0, column: 0, span: { rows: 10, columns: 10 }, options: {} },
    { type: "static_text", row: 5, column: 5, span: { rows: 10, columns: 10 }, options: {} },
  ];
  const { state, api } = makeMoveSandbox(inst);
  const kids = state.instruments[0].tabs[0].instruments;
  assert.equal(api.reorderLayer(kids, 1, "back"), 0);
  const saved = api.toPyefisDoc().screens.PANEL.instruments[0].tabs[0].instruments.map((c) => c.type);
  assert.deepEqual(saved, ["static_text", "moving_map"]);
  assert.equal(api.reorderLayer(kids, 0, "front"), 1);
  assert.deepEqual(kids.map((c) => c.type), ["moving_map", "static_text"]);
});
