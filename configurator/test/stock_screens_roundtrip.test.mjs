// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// EDSPAN1 (AER-9585): every stock screen pyEfis ships loads and saves through
// the editor with no throw and no lost key. pyEfis's stock screens place
// `include` entries with no `span` (they take their size from the include);
// the save read `inst.span.rows` unguarded and threw on most of them, and
// since #480 `load()` serialised outside its try, so opening such a version
// rejected too. EDPSAVE1's own test (instrument_keys_roundtrip) uses a
// synthetic doc; this one reads the real files from the pyEfis checkout named
// by PYEFIS_DIR, as CI does with pyEfis dev (ci.yml's sparse checkout).
//
// Runs the REAL functions out of editor.html (brace-matched, not
// reimplemented -- see test/support/extract.mjs).

import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import jsyaml from "js-yaml";
import { editorSource, extractFunction } from "./support/extract.mjs";

const src = editorSource();
const FUNCS = [
  "round1", "spanOf", "rect", "expandGroups", "coerceNumericOptions", "toScreenInstrument", "toPyefisDoc", "fromStoredDoc",
];
const body = FUNCS.map((f) => extractFunction(src, f)).join("\n\n");
const SCHEMA = JSON.parse(readFileSync(new URL("./fixtures/schema_pyefis_dev.json", import.meta.url), "utf8"));

function roundtrip(doc) {
  const state = { schema: SCHEMA, groupsById: {} };
  const api = new Function("state", `${body}\n return { toPyefisDoc, fromStoredDoc };`)(state);
  Object.assign(state, api.fromStoredDoc(doc));
  return jsyaml.load(jsyaml.dump(api.toPyefisDoc(), { noRefs: true }));
}

// The keys of `a` that `b` dropped or changed, as paths. Options may be
// coerced (a quoted number becomes a number) or gain the editor's defaults
// (a moving map's range_key), so an option only has to survive by name;
// row, column and span only to round1.
function lost(a, b, path) {
  const out = [];
  for (const [k, v] of Object.entries(a)) {
    const p = `${path}.${k}`;
    if (!(k in b)) { out.push(p); continue; }
    if (k === "options" && v && typeof v === "object") {
      for (const o of Object.keys(v)) if (!(o in (b.options || {}))) out.push(`${p}.${o}`);
    } else if ((k === "row" || k === "column") && typeof v === "number") {
      if (b[k] !== Math.round(v * 10) / 10) out.push(p);
    } else if (k === "span" && v && typeof v === "object") {       // written rows-first; pyEfis's files vary
      for (const [s, n] of Object.entries(v)) if (b.span?.[s] !== Math.round(n * 10) / 10) out.push(`${p}.${s}`);
    } else if (Array.isArray(v) && v.every((x) => x && typeof x === "object" && !Array.isArray(x))
      && Array.isArray(b[k]) && b[k].length === v.length) {
      v.forEach((x, i) => out.push(...lost(x, b[k][i], `${p}[${i}]`)));   // tabs, their instruments
    } else if (JSON.stringify(v) !== JSON.stringify(b[k])) out.push(p);
  }
  return out;
}

const PYEFIS_DIR = process.env.PYEFIS_DIR;
const SCREENS_DIR = PYEFIS_DIR && `${PYEFIS_DIR}/src/pyefis/config/screens`;

// One editor screen per screenbuilder screen in a stock file; the other
// modules (a list screen, ...) are not the editor's to open.
function stockScreens() {
  const out = [];
  for (const f of readdirSync(SCREENS_DIR).filter((n) => n.endsWith(".yaml")).sort()) {
    const doc = jsyaml.load(readFileSync(`${SCREENS_DIR}/${f}`, "utf8")) || {};
    for (const [name, sc] of Object.entries(doc)) {
      if (sc && sc.module === "pyefis.screens.screenbuilder") out.push({ file: f, name, sc });
    }
  }
  return out;
}

test("acceptance: every stock pyEfis screen loads and saves with no throw and no lost key (PYEFIS_DIR)",
  { skip: !PYEFIS_DIR && "PYEFIS_DIR unset" }, () => {
    assert.ok(existsSync(SCREENS_DIR), `no stock screens under PYEFIS_DIR=${PYEFIS_DIR}`);
    const screens = stockScreens();
    assert.ok(screens.length >= 15, `only ${screens.length} stock screens found`);
    const threw = [], losses = [];
    for (const { file, name, sc } of screens) {
      let saved;
      try {
        saved = roundtrip({ main: { defaultScreen: name }, screens: { [name]: structuredClone(sc) } }).screens[name];
      } catch (e) { threw.push(`${file} ${name}: ${e.message}`); continue; }
      for (const [k, v] of Object.entries(sc)) {
        if (k === "title" || k === "instruments") continue;   // title is the editor's: the screen's name
        if (JSON.stringify(v) !== JSON.stringify(saved[k])) losses.push(`${file} ${name}.${k}`);
      }
      const ins = sc.instruments || [];
      if (saved.instruments.length !== ins.length) { losses.push(`${file} ${name}: instrument count`); continue; }
      ins.forEach((inst, i) => losses.push(...lost(inst, saved.instruments[i], `${file} ${name}[${i}]`)));
    }
    assert.deepEqual(threw, [], `threw ${threw.length}; screens ${screens.length}`);
    assert.deepEqual(losses, [], `${losses.length} key(s) lost`);
  });

test("a span-less instrument stays span-less on save, and the canvas draws it one cell", () => {
  const state = { schema: SCHEMA, groupsById: {} };
  const api = new Function("state", `${body}\n return { toPyefisDoc, fromStoredDoc, rect };`)(state);
  const inc = { type: "include,includes/ahrs/virtual_vfr.yaml", row: 0, column: 0 };
  Object.assign(state, api.fromStoredDoc({
    main: { defaultScreen: "PFD" },
    screens: { PFD: { module: "pyefis.screens.screenbuilder", layout: { rows: 110, columns: 200 }, instruments: [inc] } },
  }));
  assert.deepEqual(api.toPyefisDoc().screens.PFD.instruments, [inc]);
  assert.deepEqual(api.rect(inc, { gw: 4, gh: 5 }), { x: 0, y: 0, w: 4, h: 5 });
});

test("opening a version whose design cannot serialise resolves instead of rejecting", async () => {
  const loadSrc = `async ${extractFunction(src, "load")}`;
  const state = { savedYaml: "before" };
  const res = { ok: true, headers: new Map(), text: async () => "{}" };
  const load = new Function("state", "deviceId", "fetch", "window", "noteVersions", "loadDescriptions",
    "fromStoredDoc", "applyState", "serializeDesign", "renderVersionNote", `${loadSrc}\n return load;`)(
    state, "dev1", async () => res, {}, () => {}, async () => {},
    () => ({ screens: [] }), () => {}, () => { throw new TypeError("no span"); }, () => {});
  assert.equal(await load(3), true);
  assert.equal(state.savedYaml, null);
});
