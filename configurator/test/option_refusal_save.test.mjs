// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// BRF65 (AER-7868): save() refuses an instrument option outside its schema's
// enum or range, and names each one. The REAL editor.html save path
// (test/support/extract.mjs) runs against the pyEfis dev schema fixture, so
// the enums and ranges checked are the ones pyEfis exports.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import jsyaml from "js-yaml";
import { editorSource, extractFunction } from "./support/extract.mjs";

const SCHEMA = JSON.parse(readFileSync(new URL("./fixtures/schema_pyefis_dev.json", import.meta.url), "utf8"));

const src = editorSource();
const FUNCS = ["round1", "expandGroups", "coerceNumericOptions", "optionRefusals", "spanOf", "toScreenInstrument",
  "toPyefisDoc", "currentAdvisory", "panelDatabindings", "serializeDesign", "describedTypesIn"];
// extractFunction starts at `function save(`, so the `async` before it is restored.
const body = FUNCS.map((f) => extractFunction(src, f)).join("\n\n") + `\n\nasync ${extractFunction(src, "save")}`;

const at = (type, options, extra = {}) =>
  ({ type, row: 0, column: 0, span: { rows: 50, columns: 100 }, options, ...extra });

function editor(instruments) {
  const calls = { fetch: [], status: [] };
  const state = {
    schema: SCHEMA, groupsById: {}, layoutAdvisory: null, described: {}, defaultScreen: "MAP",
    screen: { width: 1280, height: 800, inches: null },
    screens: [{ name: "MAP", layout: { rows: 110, columns: 200 }, instruments }],
    versions: { latest: null, active: null, open: null },
  };
  const api = new Function("state", "window", "jsyaml", "deviceId", "setStatus", "fetch", "renderVersionNote",
    `${body}\nreturn { save, optionRefusals, toPyefisDoc };`)(
    state, { jsyaml }, jsyaml, 1, (s) => calls.status.push(s),
    async (...a) => { calls.fetch.push(a); return { ok: true, json: async () => ({ version: 7, active: true }) }; },
    () => {});
  return { ...api, state, calls };
}
const sentOptions = (e) => jsyaml.load(JSON.parse(e.calls.fetch[0][1].body).yaml).screens.MAP.instruments[0].options;

test("an out-of-range option and an off-enum option are each refused by name, and nothing is sent", async () => {
  assert.deepEqual([SCHEMA.instruments.moving_map.options.range_nm.max, SCHEMA.instruments.moving_map.options.nd_mode.enum],
    [500, ["off", "expanded", "ctr"]], "the fixture must carry the range and enum this test leans on");
  const e = editor([at("moving_map", { range_nm: 900, nd_mode: "sideways" })]);
  await e.save();
  assert.equal(e.calls.fetch.length, 0, "nothing sent");
  const status = e.calls.status.at(-1);
  assert.match(status, /^Not saved: /);
  assert.match(status, /MAP, moving_map: range_nm 900 is not allowed \(1 to 500\)/);
  assert.match(status, /MAP, moving_map: nd_mode "sideways" is not allowed \(one of "off", "expanded", "ctr"\)/);
  assert.deepEqual(e.optionRefusals(e.toPyefisDoc()).map((r) => [r.option, r.value]),
    [["range_nm", 900], ["nd_mode", "sideways"]]);
});

test("a quoted number from the Code pane is checked after coercion", async () => {
  const e = editor([at("moving_map", { range_nm: "0.5" })]);
  await e.save();
  assert.equal(e.calls.fetch.length, 0);
  assert.match(e.calls.status.at(-1), /range_nm 0\.5 is not allowed \(1 to 500\)/);
});

test("an option inside a tab is refused with the tab named", async () => {
  const tabs = [{ label: "Map", layout: { rows: 110, columns: 200 }, instruments: [at("moving_map", { declutter: 7 })] }];
  const e = editor([at("tab_section", {}, { tabs })]);
  await e.save();
  assert.equal(e.calls.fetch.length, 0);
  assert.match(e.calls.status.at(-1), /MAP > Map, moving_map: declutter 7 is not allowed \(one of 0, 1, 2, 3, 4\)/);
});

test("values the schema allows save, and a numeric enum picked from the select saves as its number", async () => {
  // The <select> writes "2"; the device must get declutter: 2, not "2".
  const e = editor([at("moving_map", { range_nm: 500, nd_mode: "ctr", declutter: "2", not_in_schema: 12345 })]);
  await e.save();
  assert.equal(e.calls.fetch.length, 1, e.calls.status.at(-1));
  assert.equal(e.calls.status.at(-1), "Saved v7: the device installs it at its next pull.");
  const opts = sentOptions(e);
  assert.equal(opts.declutter, 2);
  assert.equal(opts.range_nm, 500);
  assert.equal(opts.not_in_schema, 12345, "an option the schema does not declare passes through unchecked");
});

test("a type the schema does not know is not checked", async () => {
  const e = editor([at("no_such_widget", { range_nm: 900 })]);
  await e.save();
  assert.equal(e.calls.status.at(-1), "Saved v7: the device installs it at its next pull.");
});
