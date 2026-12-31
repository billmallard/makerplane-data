// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-8562 (XPDR4): a panel with an xpdr instrument saves, loads and saves
// again unchanged, keeping its options; and the layout advisory takes the
// transponder head for an ordinary instrument. The save path runs the REAL
// editor functions out of editor.html (test/support/extract.mjs); the xpdr
// schema entry is the one pyEfis builds, recorded by tools/xpdr_oracle.py.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import jsyaml from "js-yaml";
import * as adv from "../public/layout_advisory.js";
import { editorSource, extractFunction } from "./support/extract.mjs";

const XPDR = JSON.parse(readFileSync(new URL("./fixtures/xpdr_pyefis.json", import.meta.url), "utf8")).schema_entry;

const at = (type, row = 0, column = 0, rows = 10, columns = 10, extra = {}) =>
  ({ type, row, column, span: { rows, columns }, ...extra });

const FUNCS = ["round1", "expandGroups", "coerceNumericOptions", "spanOf", "toScreenInstrument", "toPyefisDoc",
  "currentAdvisory", "panelDatabindings", "serializeDesign", "fromStoredDoc"];
const body = FUNCS.map((f) => extractFunction(editorSource(), f)).join("\n\n");
function editor(screens) {
  const state = {
    schema: { instruments: { xpdr: XPDR, atitude_indicator: {}, cas_window: {} } },
    groupsById: {}, layoutAdvisory: adv, defaultScreen: "PFD",
    screen: { width: 1280, height: 800, inches: null },
    screens,
  };
  const api = new Function("state", "window", "jsyaml", `${body}\nreturn { serializeDesign, toPyefisDoc, fromStoredDoc, currentAdvisory };`)(state, { jsyaml }, jsyaml);
  return { state, api };
}

// One head at its defaults and one with every kind of option set, as the
// inspector leaves them: the four checkboxes, a colour token, a literal and
// the knob's ring position typed as text.
const PLAIN = () => at("xpdr", 60, 0, 25, 60);
const SET = () => at("xpdr", 60, 60, 25, 60, { options: {
  touch_edit: false, show_altitude: false, show_adsb: false, show_flight_id: false,
  lamp_color: "state.valid", edit_color: "#40c0ff", encoder_order: "3" } });
const screens = () => [{ name: "PFD", layout: { rows: 110, columns: 200 },
  instruments: [at("atitude_indicator", 0, 0, 60, 120), at("cas_window", 0, 120, 60, 80), PLAIN(), SET()] }];

test("the schema entry is pyEfis's: the options the inspector offers", () => {
  for (const k of ["touch_edit", "show_altitude", "show_adsb", "show_flight_id", "lamp_color",
                   "edit_color", "encoder_order"])
    assert.ok(XPDR.options[k], k);
});

test("save: xpdr instruments, each with its own options", () => {
  const { api } = editor(screens());
  const yaml = api.serializeDesign();
  const heads = jsyaml.load(yaml).screens.PFD.instruments.filter((i) => i.type === "xpdr");
  assert.equal(heads.length, 2);
  assert.deepEqual(heads[0], { type: "xpdr", row: 60, column: 0, span: { rows: 25, columns: 60 } });
  // encoder_order is an integer Prop, so the typed "3" is saved as the number.
  assert.deepEqual(heads[1].options, { touch_edit: false, show_altitude: false, show_adsb: false,
    show_flight_id: false, lamp_color: "state.valid", edit_color: "#40c0ff", encoder_order: 3 });
  assert.deepEqual(jsyaml.load(yaml), api.toPyefisDoc());
});

test("save, load, save: the same bytes", () => {
  const yaml = editor(screens()).api.serializeDesign();
  const { state, api } = editor([]);
  const parsed = api.fromStoredDoc(jsyaml.load(yaml));
  Object.assign(state, { screens: parsed.screens, defaultScreen: parsed.defaultScreen, screen: parsed.screen });
  assert.equal(api.serializeDesign(), yaml);
  const heads = state.screens[0].instruments.filter((i) => i.type === "xpdr");
  assert.deepEqual(heads.map((h) => (h.options || {}).show_adsb ?? true), [true, false]);
});

test("the advisory: the transponder head is an ordinary instrument, never an alert cue", () => {
  // A special code is annunciated on the head itself, with no CAS line
  // (fix-gateway doc/transponder_control_spec.md section 12, decision 3), so
  // the head neither silences a CAS finding nor adds one.
  for (const a of adv.CAS_ALERTS) assert.ok(!a.cues.includes("xpdr"), a.id);
  for (const keepCas of [true, false]) {
    const keep = (i) => keepCas || i.type !== "cas_window";
    const withHeads = screens().map((s) => ({ ...s, instruments: s.instruments.filter(keep) }));
    const without = screens().map((s) => ({ ...s, instruments: s.instruments
      .filter((i) => i.type !== "xpdr" && keep(i)) }));
    assert.deepEqual(editor(withHeads).api.currentAdvisory(), editor(without).api.currentAdvisory());
  }
});
