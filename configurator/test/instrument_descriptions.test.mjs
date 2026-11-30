// SPDX-License-Identifier: AGPL-3.0-or-later
//
// INS11 (AER-7019): a described instrument's file travels with the design.
// The Worker checks the files sent with a save (the editor's own validator,
// refused with the rule id) and serves the stored ones as a top-level
// `instrument_descriptions:` block. The served text for one design is the
// committed fixture tests/fixtures/served_described_instrument.yaml, which
// the device side (tests/test_config_pull.py) installs, so the two legs are
// held to the same bytes.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, writeFileSync } from "node:fs";
import jsyaml from "js-yaml";
import {
  COLOR_TOKEN_NAMES, checkDescriptions, describedTypesIn, descriptionsKey, parseStoredDescriptions,
} from "../src/instrument_descriptions.ts";
import { serveDeviceConfig } from "../src/device_prefs.ts";
import { editorSource, extractConst } from "./support/extract.mjs";

const read = (rel) => readFileSync(new URL(rel, import.meta.url), "utf8");
const SCHEMA = JSON.parse(read("../public/instrument_description.schema.json"));
const DIAL = read("./fixtures/described_test_dial.yaml");
const SERVED_FIXTURE = new URL("../../tests/fixtures/served_described_instrument.yaml", import.meta.url);
const OPTS = { jsyaml, schema: SCHEMA, shippedTypes: ["arc_gauge", "button"] };

const PANEL = `main:
  defaultScreen: PFD
screens:
  PFD:
    instruments:
    - type: arc_gauge
      row: 0
      column: 0
      span: {rows: 50, columns: 50}
    - type: user.test_dial
      row: 0
      column: 100
      span: {rows: 50, columns: 50}
      options: {dbkey: OILP1}
`;

test("the Worker's token names are the editor's COLOR_TOKENS", () => {
  const editor = new Function(`${extractConst(editorSource(), "COLOR_TOKENS")}\nreturn COLOR_TOKENS;`)();
  assert.deepEqual(COLOR_TOKEN_NAMES, editor.map((t) => t[0]));
});

test("every user.* type at any depth, as the editor finds them", () => {
  const doc = { screens: { PFD: { instruments: [{ type: "arc_gauge" }, { type: "tab_section",
    options: { tabs: [{ instruments: [{ type: "user.b" }, { type: "user.a" }] }] } }] } } };
  assert.deepEqual(describedTypesIn(doc), ["user.a", "user.b"]);
  assert.deepEqual(describedTypesIn(null), []);
});

test("a design with its described instrument's file is accepted, unused files dropped", () => {
  const unused = DIAL.replace("user.test_dial", "user.other");
  const r = checkDescriptions(jsyaml.load(PANEL), { "user.test_dial": DIAL, "user.other": unused }, OPTS);
  assert.equal(r.ok, true);
  assert.deepEqual(r.stored, { "user.test_dial": DIAL });
});

test("a described instrument without its file is refused, naming it", () => {
  const r = checkDescriptions(jsyaml.load(PANEL), undefined, OPTS);
  assert.equal(r.ok, false);
  assert.equal(r.status, 422);
  assert.deepEqual(r.missing, ["user.test_dial"]);
});

test("a file the validator refuses is refused with its rule id", () => {
  const bad = DIAL.replace("fill: face", "fill: '#ff2000'");
  const r = checkDescriptions(jsyaml.load(PANEL), { "user.test_dial": bad }, OPTS);
  assert.equal(r.ok, false);
  assert.equal(r.status, 422);
  assert.deepEqual(r.refusals.map((x) => [x.rule, x.path]), [["B6", "draw[0].circle.fill"]]);
  assert.match(r.error, /^user\.test_dial refused: B6 /);
});

test("a file that shadows a shipped type is refused under B9", () => {
  const panel = PANEL.replace("user.test_dial", "user.arc_gauge");
  const r = checkDescriptions(jsyaml.load(panel), { "user.arc_gauge": DIAL.replace("user.test_dial", "user.arc_gauge") }, OPTS);
  assert.deepEqual(r.refusals.map((x) => x.rule), ["B9"]);
});

test("a file sent under another type's name is refused", () => {
  const panel = PANEL.replace("user.test_dial", "user.other");
  const r = checkDescriptions(jsyaml.load(panel), { "user.other": DIAL }, OPTS);
  assert.equal(r.ok, false);
  assert.match(r.error, /describes user\.test_dial/);
});

test("instruments of the wrong shape are a 400", () => {
  for (const bad of [null, [], "x", { "user.test_dial": 3 }])
    assert.equal(checkDescriptions(jsyaml.load(PANEL), bad, OPTS).status, 400, JSON.stringify(bad));
});

test("stored descriptions sit beside the panel and read back safely", () => {
  assert.equal(descriptionsKey("configs/1/2/v3.yaml"), "configs/1/2/v3.instruments.json");
  assert.deepEqual(parseStoredDescriptions(null), {});
  assert.deepEqual(parseStoredDescriptions("not json"), {});
  assert.deepEqual(parseStoredDescriptions(JSON.stringify({ "user.a": "x", "user.B": "y", other: "z", "user.c": 1 })),
    { "user.a": "x" });
});

test("a panel with no description is served exactly as before INS11", async () => {
  const before = await serveDeviceConfig(PANEL, 3, null);
  const after = await serveDeviceConfig(PANEL, 3, null, undefined, undefined, {}, {});
  assert.deepEqual(after, before);
  assert.equal(after.etag, '"v3"');
  assert.equal(after.body, PANEL);
});

test("the served block carries each file byte for byte, and is the device fixture", async () => {
  const served = await serveDeviceConfig(PANEL, 3, null, undefined, undefined, {}, { "user.test_dial": DIAL });
  const doc = jsyaml.load(served.body);
  const entry = doc.instrument_descriptions["user.test_dial"];
  assert.equal(Buffer.from(entry.base64, "base64").toString("utf8"), DIAL);
  assert.match(served.etag, /^"v3-p[0-9a-f]{12}"$/);
  if (process.env.UPDATE_FIXTURES) writeFileSync(SERVED_FIXTURE, served.body);
  assert.equal(served.body, readFileSync(SERVED_FIXTURE, "utf8"),
    "tests/fixtures/served_described_instrument.yaml is stale: rerun with UPDATE_FIXTURES=1");
});

test("a changed file is a new ETag; the same file is the same ETag", async () => {
  const a = await serveDeviceConfig(PANEL, 3, null, undefined, undefined, {}, { "user.test_dial": DIAL });
  const b = await serveDeviceConfig(PANEL, 3, null, undefined, undefined, {}, { "user.test_dial": DIAL });
  const c = await serveDeviceConfig(PANEL, 3, null, undefined, undefined, {},
    { "user.test_dial": DIAL.replace("label: Test dial", "label: Test dial 2") });
  assert.equal(a.etag, b.etag);
  assert.notEqual(a.etag, c.etag);
});

test("a panel blob with its own block is served without a second one", async () => {
  const panel = PANEL + "instrument_descriptions: {}\n";
  const served = await serveDeviceConfig(panel, 3, null, undefined, undefined, {}, { "user.test_dial": DIAL });
  assert.equal(served.body, panel);
  assert.equal(served.etag, '"v3"');
});
