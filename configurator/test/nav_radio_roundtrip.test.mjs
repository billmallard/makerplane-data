// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-7862 (NAVR4): a panel with two nav_radio instruments saves, loads and
// saves again unchanged, each radio keeping its own options; and the layout
// advisory takes a NAV radio for what it is. The save path runs the REAL
// editor functions out of editor.html (test/support/extract.mjs); the
// nav_radio schema entry is the one pyEfis builds, recorded by
// tools/nav_radio_oracle.py.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import jsyaml from "js-yaml";
import * as adv from "../public/layout_advisory.js";
import { editorSource, extractFunction } from "./support/extract.mjs";

const NAV_RADIO = JSON.parse(readFileSync(new URL("./fixtures/nav_radio_pyefis.json", import.meta.url), "utf8")).schema_entry;

const at = (type, row = 0, column = 0, rows = 10, columns = 10, extra = {}) =>
  ({ type, row, column, span: { rows, columns }, ...extra });

const FUNCS = ["round1", "expandGroups", "coerceNumericOptions", "spanOf", "toScreenInstrument", "toPyefisDoc",
  "currentAdvisory", "panelDatabindings", "serializeDesign", "fromStoredDoc"];
const body = FUNCS.map((f) => extractFunction(editorSource(), f)).join("\n\n");
function editor(screens) {
  const state = {
    schema: { instruments: { nav_radio: NAV_RADIO, atitude_indicator: {}, cas_window: {}, horizontal_situation_indicator: {} } },
    groupsById: {}, layoutAdvisory: adv, defaultScreen: "PFD",
    screen: { width: 1280, height: 800, inches: null },
    screens,
  };
  const api = new Function("state", "window", "jsyaml", `${body}\nreturn { serializeDesign, toPyefisDoc, fromStoredDoc, currentAdvisory };`)(state, { jsyaml }, jsyaml);
  return { state, api };
}

// Two radios as the inspector leaves them: NAV1 at its defaults, NAV2 with
// every kind of option set (the Radio field types "2", a checkbox, a colour
// token and a literal).
const NAV1 = () => at("nav_radio", 60, 0, 25, 60);
const NAV2 = () => at("nav_radio", 60, 60, 25, 60, { options: {
  radio_id: "2", touch_edit: false, tag_color: "state.valid", standby_color: "#40c0ff" } });
const screens = () => [{ name: "PFD", layout: { rows: 110, columns: 200 },
  instruments: [at("atitude_indicator", 0, 0, 60, 120), at("cas_window", 0, 120, 60, 80), NAV1(), NAV2()] }];

test("save: two nav_radio instruments, each with its own options", () => {
  const { api } = editor(screens());
  const yaml = api.serializeDesign();
  const radios = jsyaml.load(yaml).screens.PFD.instruments.filter((i) => i.type === "nav_radio");
  assert.equal(radios.length, 2);
  assert.deepEqual(radios[0], { type: "nav_radio", row: 60, column: 0, span: { rows: 25, columns: 60 } });
  // radio_id is an integer Prop, so the typed "2" is saved as the number the
  // device's int() makes of it: NAV2 reads NAV2FREQ and tunes NAVCMD2.
  assert.deepEqual(radios[1].options, { radio_id: 2, touch_edit: false, tag_color: "state.valid",
    standby_color: "#40c0ff" });
  assert.match(yaml, /radio_id: 2\n/);
  assert.deepEqual(jsyaml.load(yaml), api.toPyefisDoc());
});

test("save, load, save: the same bytes", () => {
  const yaml = editor(screens()).api.serializeDesign();
  const { state, api } = editor([]);
  const parsed = api.fromStoredDoc(jsyaml.load(yaml));
  Object.assign(state, { screens: parsed.screens, defaultScreen: parsed.defaultScreen, screen: parsed.screen });
  assert.equal(api.serializeDesign(), yaml);
  const radios = state.screens[0].instruments.filter((i) => i.type === "nav_radio");
  assert.deepEqual(radios.map((r) => (r.options || {}).radio_id ?? 1), [1, 2]);
});

test("the advisory: a NAV radio is an ordinary instrument, never an alert cue", () => {
  // NAV FAIL's cue is the HSI's NAV flag, the course deviation removed
  // (hsi _nav_flag_shown). nav_radio shows the tuned frequency and flags only
  // its own data (red XXX, a stale tag), never course guidance, so it does
  // not silence NAV FAIL or any other CAS finding, and adds none.
  for (const a of adv.CAS_ALERTS) assert.ok(!a.cues.includes("nav_radio"), a.id);
  const without = (keepCas) => screens().map((s) => ({ ...s, instruments: s.instruments
    .filter((i) => i.type !== "nav_radio" && (keepCas || i.type !== "cas_window")) }));
  for (const keepCas of [true, false]) {
    const withRadios = screens().map((s) => ({ ...s, instruments: s.instruments.filter((i) => keepCas || i.type !== "cas_window") }));
    assert.deepEqual(editor(withRadios).api.currentAdvisory(), editor(without(keepCas)).api.currentAdvisory());
  }
  // Without a CAS window or an HSI, two NAV radios still leave NAV FAIL named.
  const pfd = screens().map((s) => ({ ...s, instruments: s.instruments.filter((i) => i.type !== "cas_window") }));
  pfd.push({ name: "AUX", layout: { rows: 110, columns: 200 }, instruments: [at("cas_window")] });
  const r = editor(pfd).api.currentAdvisory();
  const f = r.findings.find((x) => x.rule === 1 && x.screen === "PFD");
  assert.match(f.text, /NAV FAIL/);
});
