// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-7531 (TESS6d): a panel with two com_radio instruments saves, loads and
// saves again unchanged, each radio keeping its own options; and the layout
// advisory takes a COM radio for what it is. The save path runs the REAL
// editor functions out of editor.html (test/support/extract.mjs); the
// com_radio schema entry is the one pyEfis builds, recorded by
// tools/com_radio_oracle.py.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import jsyaml from "js-yaml";
import * as adv from "../public/layout_advisory.js";
import { editorSource, extractFunction } from "./support/extract.mjs";

const COM_RADIO = JSON.parse(readFileSync(new URL("./fixtures/com_radio_pyefis.json", import.meta.url), "utf8")).schema_entry;

const at = (type, row = 0, column = 0, rows = 10, columns = 10, extra = {}) =>
  ({ type, row, column, span: { rows, columns }, ...extra });

const FUNCS = ["round1", "expandGroups", "coerceNumericOptions", "spanOf", "toScreenInstrument", "toPyefisDoc",
  "currentAdvisory", "panelDatabindings", "serializeDesign", "fromStoredDoc"];
const body = FUNCS.map((f) => extractFunction(editorSource(), f)).join("\n\n");
function editor(screens) {
  const state = {
    schema: { instruments: { com_radio: COM_RADIO, atitude_indicator: {}, cas_window: {} } },
    groupsById: {}, layoutAdvisory: adv, defaultScreen: "PFD",
    screen: { width: 1280, height: 800, inches: null },
    screens,
  };
  const api = new Function("state", "window", "jsyaml", `${body}\nreturn { serializeDesign, toPyefisDoc, fromStoredDoc, currentAdvisory };`)(state, { jsyaml }, jsyaml);
  return { state, api };
}

// Two radios as the inspector leaves them: COM1 at its defaults, COM2 with
// every kind of option set (the Radio field types "2", a select, two
// checkboxes, a colour token and a literal).
const COM1 = () => at("com_radio", 60, 0, 25, 60);
const COM2 = () => at("com_radio", 60, 60, 25, 60, { options: {
  radio_id: "2", channel_spacing: "8.33", show_volume: true, show_squelch: true,
  touch_edit: false, lamp_color: "state.valid", standby_color: "#40c0ff" } });
const screens = () => [{ name: "PFD", layout: { rows: 110, columns: 200 },
  instruments: [at("atitude_indicator", 0, 0, 60, 120), at("cas_window", 0, 120, 60, 80), COM1(), COM2()] }];

test("save: two com_radio instruments, each with its own options", () => {
  const { api } = editor(screens());
  const yaml = api.serializeDesign();
  const radios = jsyaml.load(yaml).screens.PFD.instruments.filter((i) => i.type === "com_radio");
  assert.equal(radios.length, 2);
  assert.deepEqual(radios[0], { type: "com_radio", row: 60, column: 0, span: { rows: 25, columns: 60 } });
  // radio_id is an integer Prop, so the typed "2" is saved as the number the
  // device's int() makes of it; channel_spacing is an enum and stays the
  // string the device's resolve_spacing reads ("8.33" quoted in the YAML).
  assert.deepEqual(radios[1].options, { radio_id: 2, channel_spacing: "8.33", show_volume: true,
    show_squelch: true, touch_edit: false, lamp_color: "state.valid", standby_color: "#40c0ff" });
  assert.match(yaml, /channel_spacing: '8\.33'/);
  assert.deepEqual(jsyaml.load(yaml), api.toPyefisDoc());
});

test("save, load, save: the same bytes", () => {
  const yaml = editor(screens()).api.serializeDesign();
  const { state, api } = editor([]);
  const parsed = api.fromStoredDoc(jsyaml.load(yaml));
  Object.assign(state, { screens: parsed.screens, defaultScreen: parsed.defaultScreen, screen: parsed.screen });
  assert.equal(api.serializeDesign(), yaml);
  const radios = state.screens[0].instruments.filter((i) => i.type === "com_radio");
  assert.deepEqual(radios.map((r) => (r.options || {}).radio_id ?? 1), [1, 2]);
});

test("channel_spacing: each choice is written as the string the device reads (TESS6b)", () => {
  assert.deepEqual(COM_RADIO.options.channel_spacing.enum, ["auto", "25", "8.33"]);
  for (const v of ["25", "8.33", "auto"]) {
    const s = screens();
    s[0].instruments[2].options = { channel_spacing: v };
    const yaml = editor(s).api.serializeDesign();
    assert.equal(jsyaml.load(yaml).screens.PFD.instruments[2].options.channel_spacing, v);
    if (v !== "auto") assert.match(yaml, new RegExp(`channel_spacing: '${v.replace(".", "\\.")}'`));
  }
});

test("the advisory: a COM radio is an ordinary instrument, never an alert cue", () => {
  // fix-gateway (dev 36e0501, config/connections/cas.yaml) ships no COM
  // alert, and com_radio flags its own data (red XXX, a stale lamp), so it
  // neither silences a CAS finding nor adds one.
  for (const a of adv.CAS_ALERTS) assert.ok(!a.cues.includes("com_radio"), a.id);
  const without = (keepCas) => screens().map((s) => ({ ...s, instruments: s.instruments
    .filter((i) => i.type !== "com_radio" && (keepCas || i.type !== "cas_window")) }));
  for (const keepCas of [true, false]) {
    const withRadios = screens().map((s) => ({ ...s, instruments: s.instruments.filter((i) => keepCas || i.type !== "cas_window") }));
    assert.deepEqual(editor(withRadios).api.currentAdvisory(), editor(without(keepCas)).api.currentAdvisory());
  }
  // Without a CAS window the screen still draws rule 1, with every alert named.
  const pfd = screens().map((s) => ({ ...s, instruments: s.instruments.filter((i) => i.type !== "cas_window") }));
  pfd.push({ name: "AUX", layout: { rows: 110, columns: 200 }, instruments: [at("cas_window")] });
  const r = editor(pfd).api.currentAdvisory();
  const f = r.findings.find((x) => x.rule === 1 && x.screen === "PFD");
  assert.match(f.text, /AP LINK LOST, HDG FAIL, NAV FAIL, FUEL QTY <n> NO DATA/);
});
