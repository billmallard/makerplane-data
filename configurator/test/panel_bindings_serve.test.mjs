// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-9430: GET /device/config derives the Tessera MAP page bindings from the
// served panel, so a change to a stock record (makerplane-data#517, MAPSTYLE
// 1, 2 -> 1, 3) reaches a panel saved before it on the device's next pull,
// with no re-save. A panel already serving the derived records is untouched.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import jsyaml from "js-yaml";
import { refreshPanelBindings } from "../src/panel_bindings.ts";
import { serveDeviceConfig } from "../src/device_prefs.ts";

// What a save writes today for one moving map (panel_databindings.test.mjs
// pins the editor to it byte for byte).
const SAVED = readFileSync(new URL("../../tests/fixtures/served_panel_bindings.yaml", import.meta.url), "utf8");
// The same panel saved before #517: what the Beelink's version 97 serves.
const BEFORE_517 = SAVED.replace("args: MAPSTYLE, 1, 3", "args: MAPSTYLE, 1, 2");

const style = (text) => jsyaml.load(text).databindings.find((b) => b.key === "TSBTN{id}59").args;

test("the fixture is the case: before #517 the stored STYLE binding stops at NAV", () => {
  assert.notEqual(BEFORE_517, SAVED);
  assert.equal(style(BEFORE_517), "MAPSTYLE, 1, 2");
});

test("a panel saved before #517 serves MAPSTYLE, 1, 3, exactly what a save today writes", async () => {
  const s = await serveDeviceConfig(BEFORE_517, 97, null);
  assert.equal(style(s.body), "MAPSTYLE, 1, 3");
  assert.equal(s.body, SAVED);
});

test("the refreshed panel gets a new ETag, so a device holding v97 re-pulls", async () => {
  const a = await serveDeviceConfig(BEFORE_517, 97, null);
  const b = await serveDeviceConfig(BEFORE_517, 97, null);
  assert.match(a.etag, /^"v97-p[0-9a-f]{12}"$/);
  assert.equal(a.etag, b.etag);   // stable: the next pull after that is a 304
});

test("a panel already serving the stock records is served byte for byte, ETag unchanged", async () => {
  assert.deepEqual(await serveDeviceConfig(SAVED, 97, null), { body: SAVED, etag: '"v97"' });
});

test("a panel without a moving map is never parsed or changed", () => {
  const text = "main:\n  screens: [A]\nscreens:\n  A: {instruments: [{type: airspeed_tape, options: {x: 1e3}}]}\n";
  assert.deepEqual(refreshPanelBindings(text), { yaml: text, refreshed: null });
});

test("a map that follows fewer keys (saved before ORIENT and ND) keeps the records it has", () => {
  const doc = jsyaml.load(SAVED);
  const opts = doc.screens.MAP.instruments[0].options;
  delete opts.orientation_key; delete opts.nd_mode_key;
  doc.databindings = doc.databindings.filter((b) => !/\}6[67]$/.test(b.key));
  const text = jsyaml.dump(doc, { lineWidth: 100, noRefs: true });
  assert.equal(refreshPanelBindings(text).refreshed, null);
});

test("a stale map panel gains the bindings it lacks, and loses those its map no longer follows", () => {
  const doc = jsyaml.load(SAVED);
  doc.screens.MAP.instruments[0].options.map_style_key = "MAP2STYLE";
  doc.databindings = doc.databindings.filter((b) => b.key !== "TSBTN{id}68");   // saved before MAPGLIDE
  const out = jsyaml.load(refreshPanelBindings(jsyaml.dump(doc)).yaml).databindings.map((b) => b.key);
  assert.equal(out.includes("TSBTN{id}68"), true);
  assert.equal(out.includes("TSBTN{id}59"), false);
});

test("a record outside the MAP page's slots is kept, after the page's", () => {
  const own = { key: "TSBTN{id}12", condition: true, action: "toggle bit", args: "MYKEY" };
  const doc = jsyaml.load(BEFORE_517);
  doc.databindings.unshift(own);
  const out = jsyaml.load(refreshPanelBindings(jsyaml.dump(doc)).yaml).databindings;
  assert.deepEqual(out.at(-1), own);
  assert.equal(out.find((b) => b.key === "TSBTN{id}59").args, "MAPSTYLE, 1, 3");
});

test("the leading comment block (the layout advisory) survives the refresh", () => {
  const head = "# Layout advisory: example\n#   second line\n";
  const r = refreshPanelBindings(head + BEFORE_517);
  assert.equal(r.yaml, head + SAVED);
});

test("a panel that does not parse, or whose databindings is not a list, is left alone", () => {
  for (const text of ["screens: {A: [moving_map\n", SAVED.replace(/^databindings:[\s\S]*$/m, "databindings: 3\n")])
    assert.deepEqual(refreshPanelBindings(text), { yaml: text, refreshed: null });
});

test("a refreshed panel with a profile still carries the profile blocks after it", async () => {
  const profile = JSON.stringify({ schema_version: 1, meta: { baro_unit: "hPa" }, values: {} });
  const s = await serveDeviceConfig(BEFORE_517, 97, profile);
  const plain = await serveDeviceConfig(SAVED, 97, profile);
  assert.match(plain.body, /^preferences:$/m);
  assert.equal(s.body, plain.body);
  assert.notEqual(s.etag, plain.etag);   // the stored version differs, so the hash does too
});
