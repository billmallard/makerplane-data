// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AGCFG1a (CAP-904): the panel checks live in one module, public/panel_rules.js,
// which the editor loads and the Worker imports. Here the module is run on its
// own: BRF65's option refusals against the pyEfis dev schema fixture and a
// small schema for the range wordings the fixture does not carry, and INS11's
// walk for the user.* types a design uses. The editor's save through the module
// is test/option_refusal_save.test.mjs.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import * as rules from "../public/panel_rules.js";
import { describedTypesIn as workerWalk } from "../src/instrument_descriptions.ts";
import { editorSource, extractFunction } from "./support/extract.mjs";

const SCHEMA = JSON.parse(readFileSync(new URL("./fixtures/schema_pyefis_dev.json", import.meta.url), "utf8"));
const { optionRefusals, describedTypesIn } = rules;

const inst = (type, options, extra = {}) => ({ type, row: 0, column: 0, options, ...extra });
const panel = (screens) => ({ screens: Object.fromEntries(
  Object.entries(screens).map(([name, instruments]) => [name, { layout: { rows: 10, columns: 10 }, instruments }])) });
const tabs = (...pages) => inst("tab_section", {}, {
  tabs: pages.map(([label, instruments]) => ({ label, layout: { rows: 10, columns: 10 }, instruments })) });

test("an off-enum value and an out-of-range number are refused, each with its place and what is allowed", () => {
  const out = optionRefusals(panel({ MAP: [inst("moving_map", { range_nm: 900, nd_mode: "sideways" })] }), SCHEMA);
  assert.deepEqual(out, [
    { where: "MAP", type: "moving_map", option: "range_nm", value: 900, allowed: "1 to 500",
      message: "MAP, moving_map: range_nm 900 is not allowed (1 to 500)" },
    { where: "MAP", type: "moving_map", option: "nd_mode", value: "sideways",
      allowed: 'one of "off", "expanded", "ctr"',
      message: 'MAP, moving_map: nd_mode "sideways" is not allowed (one of "off", "expanded", "ctr")' },
  ]);
});

test("values the schema allows, options and types it does not declare, and null values pass", () => {
  const doc = panel({ MAP: [
    inst("moving_map", { range_nm: 500, nd_mode: "ctr", declutter: 2, not_in_schema: 12345, range_nm_x: null }),
    inst("moving_map", { range_nm: null }),
    inst("no_such_widget", { range_nm: 900 }),
  ] });
  assert.deepEqual(optionRefusals(doc, SCHEMA), []);
});

test("a common option is checked on every type the schema declares", () => {
  const out = optionRefusals(panel({ PFD: [inst("moving_map", { font_percent: 2 })] }), SCHEMA);
  assert.deepEqual(out.map((r) => r.message), ["PFD, moving_map: font_percent 2 is not allowed (0 to 1)"]);
});

test("a number is range-checked only when it is a number; a string is left to the editor's coercion", () => {
  assert.deepEqual(optionRefusals(panel({ MAP: [inst("moving_map", { range_nm: "900" })] }), SCHEMA), []);
});

test("refusals inside tabs name the tab, at any depth, and an unlabelled tab by its slot and number", () => {
  const doc = panel({ MAP: [tabs(
    ["Map", [inst("moving_map", { declutter: 7 })]],
    ["", [tabs(["Inner", [inst("moving_map", { nd_mode: "up" })]])]],
  )] });
  assert.deepEqual(optionRefusals(doc, SCHEMA).map((r) => r.message), [
    "MAP > Map, moving_map: declutter 7 is not allowed (one of 0, 1, 2, 3, 4)",
    'MAP > tabs 2 > Inner, moving_map: nd_mode "up" is not allowed (one of "off", "expanded", "ctr")',
  ]);
});

test("a range with only one bound says at least or at most", () => {
  const schema = { instruments: { g: { options: {
    lo: { type: "integer", min: 3 }, hi: { type: "number", max: 9 } } } } };
  assert.deepEqual(optionRefusals(panel({ S: [inst("g", { lo: 1, hi: 10 })] }), schema).map((r) => r.message),
    ["S, g: lo 1 is not allowed (at least 3)", "S, g: hi 10 is not allowed (at most 9)"]);
});

test("a document with no screens, or none at all, has nothing to refuse", () => {
  assert.deepEqual(optionRefusals({}, SCHEMA), []);
  assert.deepEqual(optionRefusals(null, SCHEMA), []);
  assert.deepEqual(optionRefusals({ screens: { A: null, B: { instruments: null } } }, SCHEMA), []);
});

test("a document no editor built is walked without throwing: a list that is not a list, options not a mapping", () => {
  assert.deepEqual(optionRefusals({ screens: { A: { instruments: 7 }, B: { instruments: { x: 1 } }, C: "x" } }, SCHEMA), []);
  assert.deepEqual(optionRefusals(panel({ MAP: [inst("moving_map", 5), inst("moving_map", "range_nm"), null, 3] }), SCHEMA), []);
});

test("describedTypesIn lists every user.* type once, sorted, at any depth", () => {
  const doc = panel({
    B: [inst("user.zeta", {}), tabs(["T", [inst("user.alpha", {}), inst("arc_gauge", {})]])],
    A: [inst("user.alpha", {})],
  });
  assert.deepEqual(describedTypesIn(doc), ["user.alpha", "user.zeta"]);
  assert.deepEqual(describedTypesIn(null), []);
  assert.deepEqual(describedTypesIn({ type: 7, x: [{ type: "user.q" }] }), ["user.q"]);
});

test("the Worker and the editor run this module, with no copy of either check left behind", () => {
  assert.equal(workerWalk, describedTypesIn, "src/instrument_descriptions.ts re-exports the module's walk");
  const src = editorSource();
  for (const name of ["optionRefusals", "describedTypesIn"])
    assert.match(extractFunction(src, name), new RegExp(`panelRules\\.${name}\\(`), `editor ${name} calls the module`);
  assert.ok(!src.includes("spec.enum.includes"), "the BRF65 walk is not inlined in editor.html");
  assert.ok(src.includes('panelRules = await import("/panel_rules.js")'), "the editor loads the module at boot");
});

test("if the module did not load, the editor refuses the save rather than skip the checks", () => {
  const fn = new Function("state", "panelRules", `${extractFunction(editorSource(), "optionRefusals")}\nreturn optionRefusals;`);
  const doc = panel({ MAP: [inst("moving_map", { range_nm: 10 })] });
  assert.deepEqual(fn({ schema: SCHEMA }, null)(doc).map((r) => r.message),
    ["the panel checks did not load (reload the page)"]);
  assert.deepEqual(fn({ schema: SCHEMA }, rules)(doc), []);
});
