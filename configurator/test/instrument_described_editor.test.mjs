// SPDX-License-Identifier: AGPL-3.0-or-later
//
// INS10 (AER-6959): the editor's side of a described instrument. The REAL
// editor.html functions (test/support/extract.mjs) run against the real
// public/instrument_draw.js: an upload is refused with its rule id or becomes
// a palette type whose properties are its options, and a design that uses one
// is not saved while the device cannot draw it.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import jsyaml from "js-yaml";
import * as mod from "../public/instrument_draw.js";
import { editorSource, extractFunction } from "./support/extract.mjs";

const readJson = (rel) => JSON.parse(readFileSync(new URL(rel, import.meta.url), "utf8"));
const SCHEMA = readJson("../public/instrument_description.schema.json");
const TOKENS = readJson("./fixtures/color_tokens_pyefis.json").tokens.map((t) => [t.name, t.value, t.description]);

const src = editorSource();
// extractFunction starts at `function save(`, so the `async` before it is restored.
const body = ["addDescription", "describedTypesIn"].map((f) => extractFunction(src, f))
  .concat(`async ${extractFunction(src, "save")}`).join("\n\n");

function editor({ serialized = "", deviceId = 1 } = {}) {
  const calls = { fetch: [], status: [] };
  const state = {
    schema: { instruments: { arc_gauge: { label: "Arc Gauge" } } },
    shippedTypes: ["arc_gauge"], described: {},
    instrumentDraw: { mod, schema: SCHEMA },
  };
  const fn = new Function("state", "COLOR_TOKENS", "window", "jsyaml", "localStorage", "deviceId",
    "serializeDesign", "setStatus", "fetch", "TextDecoder",
    `${body}\nreturn { addDescription, describedTypesIn, save };`);
  const api = fn(state, TOKENS, { jsyaml }, jsyaml, { setItem() {} }, deviceId,
    () => serialized, (s) => calls.status.push(s),
    async (...a) => { calls.fetch.push(a); return { ok: true, json: async () => ({ version: 1 }) }; },
    TextDecoder);
  return { ...api, state, calls };
}

const DIAL = `
format: makerplane.instrument/1
type: user.test_dial
label: Test dial
family: scale_gauge
options:
  - {name: dbkey, kind: fixkey, default: OILP1, label: Oil pressure key}
  - {name: show_readout, kind: boolean, default: true}
  - {name: face, kind: color, default: surface.base, token: surface.base, label: Face}
inputs:
  value: {option: dbkey}
canvas: {width: 200, height: 200}
scale:
  input: value
  range: {from: 0, to: 100}
  angle: {start: -135, sweep: 270}
draw:
  - circle: {cx: 100, cy: 100, r: 97, fill: face}
  - pointer: {pivot: {x: 100, y: 100}, shape: [[-3, 10], [0, -80], [3, 10]], fill: ink.primary}
`;

test("a valid upload becomes a palette type whose properties are its options", () => {
  const e = editor();
  assert.deepEqual(e.addDescription(DIAL, true), []);
  const meta = e.state.schema.instruments["user.test_dial"];
  assert.equal(meta.label, "Test dial");
  assert.equal(meta.described, true);
  assert.deepEqual(meta.options, {
    dbkey: { type: "fixkey", default: "OILP1", label: "Oil pressure key" },
    show_readout: { type: "boolean", default: true, label: "show_readout" },
    face: { type: "color", default: "surface.base", label: "Face", token: "surface.base" },
  });
  assert.equal(e.state.described["user.test_dial"].text, DIAL);
});

test("an invalid upload is refused with its rule id and registers nothing", () => {
  const e = editor();
  const refusals = e.addDescription(DIAL.replace("fill: face", "fill: '#ff2000'"), true);
  assert.deepEqual(refusals.map((r) => [r.rule, r.path]), [["B6", "draw[0].circle.fill"]]);
  assert.equal(e.state.schema.instruments["user.test_dial"], undefined);
});

test("an upload that shadows a shipped type is refused under B9", () => {
  const e = editor();
  const refusals = e.addDescription(DIAL.replace("user.test_dial", "user.arc_gauge"), true);
  assert.deepEqual(refusals.map((r) => r.rule), ["B9"]);
});

test("a design that uses a described instrument, at any depth, is not saved", async () => {
  const doc = {
    screens: { PFD: { instruments: [{ type: "arc_gauge" }, { type: "tab_section",
      options: { tabs: [{ instruments: [{ type: "user.test_dial" }] }] } }] } },
  };
  const e = editor({ serialized: jsyaml.dump(doc) });
  assert.deepEqual(e.describedTypesIn(doc), ["user.test_dial"]);
  await e.save();
  assert.equal(e.calls.fetch.length, 0, "nothing sent");
  assert.match(e.calls.status.at(-1), /^Not saved: user\.test_dial is a described instrument/);
});

test("a design with no described instrument saves as before", async () => {
  const e = editor({ serialized: jsyaml.dump({ screens: { PFD: { instruments: [{ type: "arc_gauge" }] } } }) });
  await e.save();
  assert.equal(e.calls.fetch.length, 1);
  assert.equal(e.calls.status.at(-1), "Saved (v1)");
});
