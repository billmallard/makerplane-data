// SPDX-License-Identifier: AGPL-3.0-or-later
//
// INS10 (AER-6959): the editor's side of a described instrument. The REAL
// editor.html functions (test/support/extract.mjs) run against the real
// public/instrument_draw.js: an upload is refused with its rule id or becomes
// a palette type whose properties are its options. Since INS11 (AER-7019) a
// design that uses one is saved with the file, and the file comes back with
// the design on load.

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
const body = ["addDescription", "describedTypesIn", "optionRefusals"].map((f) => extractFunction(src, f))
  .concat(["save", "loadDescriptions"].map((f) => `async ${extractFunction(src, f)}`)).join("\n\n");

function editor({ serialized = "", deviceId = 1, respond = { ok: true, json: async () => ({ version: 1, active: true }) } } = {}) {
  const calls = { fetch: [], status: [] };
  const state = {
    schema: { instruments: { arc_gauge: { label: "Arc Gauge" } } },
    shippedTypes: ["arc_gauge"], described: {},
    instrumentDraw: { mod, schema: SCHEMA },
    versions: { latest: null, active: null, open: null },
  };
  const fn = new Function("state", "COLOR_TOKENS", "window", "jsyaml", "deviceId",
    "serializeDesign", "setStatus", "fetch", "TextDecoder", "renderVersionNote",
    `${body}\nreturn { addDescription, describedTypesIn, save, loadDescriptions };`);
  const api = fn(state, TOKENS, { jsyaml }, jsyaml, deviceId,
    () => serialized, (s) => calls.status.push(s),
    async (...a) => { calls.fetch.push(a); return respond; },
    TextDecoder, () => {});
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

const NESTED = {
  screens: { PFD: { instruments: [{ type: "arc_gauge" }, { type: "tab_section",
    options: { tabs: [{ instruments: [{ type: "user.test_dial" }] }] } }] } },
};

test("a design that uses a described instrument, at any depth, is saved with its file", async () => {
  const e = editor({ serialized: jsyaml.dump(NESTED) });
  assert.deepEqual(e.describedTypesIn(NESTED), ["user.test_dial"]);
  e.addDescription(DIAL, true);
  await e.save();
  assert.equal(e.calls.fetch.length, 1);
  const sent = JSON.parse(e.calls.fetch[0][1].body);
  assert.deepEqual(sent.instruments, { "user.test_dial": DIAL });
  assert.equal(e.calls.status.at(-1), "Saved v1: the device installs it at its next pull.");
});

test("a described instrument whose file the page does not hold is not saved", async () => {
  const e = editor({ serialized: jsyaml.dump(NESTED) });
  await e.save();
  assert.equal(e.calls.fetch.length, 0, "nothing sent");
  assert.match(e.calls.status.at(-1), /^Not saved: no description file for user\.test_dial\./);
});

test("a save the Worker refuses shows its reason", async () => {
  const e = editor({ serialized: jsyaml.dump(NESTED), respond: {
    ok: false, status: 422, json: async () => ({ error: "user.test_dial refused: B6 draw[0].circle.fill: red" }) } });
  e.addDescription(DIAL, true);
  await e.save();
  assert.equal(e.calls.status.at(-1), "Save failed (422): user.test_dial refused: B6 draw[0].circle.fill: red");
});

test("the files saved with the design come back on load and draw again", async () => {
  const e = editor({ respond: { ok: true, json: async () => ({ instruments: { "user.test_dial": DIAL } }) } });
  await e.loadDescriptions();
  assert.equal(e.calls.fetch[0][0], "/api/devices/1/instruments");
  assert.equal(e.state.described["user.test_dial"].text, DIAL);
  assert.equal(e.state.schema.instruments["user.test_dial"].described, true);
});

test("a design with no described instrument saves as before", async () => {
  const e = editor({ serialized: jsyaml.dump({ screens: { PFD: { instruments: [{ type: "arc_gauge" }] } } }) });
  await e.save();
  assert.equal(e.calls.fetch.length, 1);
  assert.deepEqual(JSON.parse(e.calls.fetch[0][1].body).instruments, {});
  assert.equal(e.calls.status.at(-1), "Saved v1: the device installs it at its next pull.");
});
