// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// TRIMPAL1 (AER-9377, pyEfis#1089): Pitch, Roll and Yaw Trim are ready-made
// palette entries. pyEfis publishes them in groups.json as one-instrument
// entries (src/pyefis/editor/groups.py, whose tests hold their options to the
// stock includes/trim/ gauges). The editor drops one as an ordinary bar gauge
// with those options, so the builder edits it at once; its palette picture is
// the trim twin. The five CHT/EGT clusters still drop as groups and expand on
// save.
//
// test/fixtures/groups_pyefis.json is pyEfis tools/build_editor_assets.py's
// groups.json at the catalog change. Runs the REAL functions out of
// editor.html (test/support/extract.mjs).

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import jsyaml from "js-yaml";
import { editorSource, extractConst, extractFunction } from "./support/extract.mjs";

const CATALOG = JSON.parse(readFileSync(new URL("./fixtures/groups_pyefis.json", import.meta.url), "utf8"));
const src = editorSource();
const CONSTS = ["TRIM_KEY_RANGE", "TRIM_PREVIEW_VALUE", "TRIM_COLORS"];
const FNS = [
  "readyMadeInstrument", "instrumentForDrop", "groupThumb", "mapDevicePx",
  "pyRound", "pyFixed1", "pyFixed", "trimBarOps", "trimPreviewPose", "ndFont", "barNameLine", "trimBarSVG",
  "round1", "expandGroups", "coerceNumericOptions", "spanOf", "toScreenInstrument", "toPyefisDoc",
];
const TRIM = {
  "trim-pitch": { type: "vertical_bar_gauge", dbkey: "TRIMP", high: "UP", low: "DN" },
  "trim-roll": { type: "horizontal_bar_gauge", dbkey: "TRIMR", high: "R", low: "L" },
  "trim-yaw": { type: "horizontal_bar_gauge", dbkey: "TRIMY", high: "R", low: "L" },
};
const ENGINE = ["cht-4cyl", "egt-4cyl", "cht-2cyl", "egt-2cyl", "engine-4cyl"];

// A minimal element for groupThumb's img / div branches.
const fakeDocument = {
  createElement: (tag) => ({ tag, style: {}, children: [], appendChild(c) { this.children.push(c); } }),
};

function makeEditor() {
  const state = {
    schema: { common_options: {}, instruments: { vertical_bar_gauge: { options: {} }, horizontal_bar_gauge: { options: {} } } },
    groups: CATALOG.groups, groupsById: Object.fromEntries(CATALOG.groups.map((g) => [g.id, g])),
    screen: { width: 1280, height: 800 }, defaultScreen: "PANEL",
    screens: [{ name: "PANEL", layout: { rows: 110, columns: 200 }, instruments: [] }],
  };
  state.layout = state.screens[0].layout;
  state.instruments = state.screens[0].instruments;
  const body = CONSTS.map((n) => extractConst(src, n)).join("\n") + "\n"
    + FNS.map((n) => extractFunction(src, n)).join("\n\n")
    + `\nreturn { ${FNS.join(", ")} };`;
  const api = new Function("state", "renderSpace", "ASSETS", "document", "svgFromString", body)(
    state, null, "/assets", fakeDocument, (s) => ({ svg: s }));
  return { state, api };
}

function dropAndSave(ids) {
  const { state, api } = makeEditor();
  const dropped = ids.map((id, i) => {
    const inst = api.instrumentForDrop("group:" + id);
    inst.row = 0; inst.column = i * 60;
    state.instruments.push(inst);
    return inst;
  });
  const saved = jsyaml.load(jsyaml.dump(api.toPyefisDoc())).screens.PANEL.instruments;
  return { dropped, saved };
}

test("the catalog fixture carries the three trim entries after the five engine groups", () => {
  assert.deepEqual(CATALOG.groups.map((g) => g.id), [...ENGINE, ...Object.keys(TRIM)]);
});

for (const [id, want] of Object.entries(TRIM)) {
  test(`${id} drops as one editable ${want.type}, not a group`, () => {
    const def = CATALOG.groups.find((g) => g.id === id);
    const { dropped: [inst] } = dropAndSave([id]);
    assert.equal(inst.type, want.type);
    assert.equal(inst.id, undefined);
    assert.deepEqual(inst.span, def.defaultSpan);
    assert.deepEqual(inst.options, def.instruments[0].options);
    assert.equal(inst.options.dbkey, want.dbkey);
    assert.equal(inst.options.bar_style, "trim");
    assert.equal(inst.options.high_label, want.high);
    assert.equal(inst.options.low_label, want.low);
    assert.equal(inst.options.show_value, false);
    assert.equal(inst.options.show_units, false);
  });

  test(`${id}: the saved config holds one ${want.type} with the entry's options`, () => {
    const def = CATALOG.groups.find((g) => g.id === id);
    const { saved } = dropAndSave([id]);
    assert.equal(saved.length, 1);
    assert.equal(saved[0].type, want.type);
    assert.deepEqual(saved[0].span, def.defaultSpan);
    assert.deepEqual(saved[0].options, def.instruments[0].options);
  });
}

test("editing a dropped trim gauge leaves the catalog entry alone", () => {
  const { dropped: [a, b] } = dropAndSave(["trim-pitch", "trim-pitch"]);
  a.options.high_label = "NOSE UP";
  assert.equal(b.options.high_label, "UP");
  assert.equal(CATALOG.groups.find((g) => g.id === "trim-pitch").instruments[0].options.high_label, "UP");
});

test("pitch drops tall, roll and yaw wide", () => {
  const { dropped } = dropAndSave(Object.keys(TRIM));
  assert.ok(dropped[0].span.rows > dropped[0].span.columns);
  for (const inst of dropped.slice(1)) assert.ok(inst.span.columns > inst.span.rows);
});

test("all three placed save as three bar gauges", () => {
  const { saved } = dropAndSave(Object.keys(TRIM));
  assert.deepEqual(saved.map((i) => [i.type, i.options.dbkey]),
    Object.values(TRIM).map((t) => [t.type, t.dbkey]));
});

for (const id of ENGINE) {
  test(`${id} still drops as a group and saves as its children`, () => {
    const def = CATALOG.groups.find((g) => g.id === id);
    const { dropped: [inst], saved } = dropAndSave([id]);
    assert.deepEqual(inst, { type: "group", id, span: def.defaultSpan, row: 0, column: 0 });
    assert.equal(saved.length, def.instruments.length);
    assert.deepEqual(saved.map((i) => i.options), def.instruments.map((c) => c.options));
    assert.ok(saved.every((i) => i.type === "vertical_bar_gauge"));
  });
}

test("a trim entry's palette picture is its trim twin at the entry's size", () => {
  const { api } = makeEditor();
  for (const [id, want] of Object.entries(TRIM)) {
    const def = CATALOG.groups.find((g) => g.id === id);
    const one = api.readyMadeInstrument(def);
    const dev = api.mapDevicePx(one);
    const thumb = api.groupThumb(def);
    assert.equal(thumb.svg, api.trimBarSVG(one.options, want.type === "vertical_bar_gauge", dev.w, dev.h,
      api.trimPreviewPose(one.options)), id);
    assert.ok(thumb.svg.includes(`>${want.high}<`) && thumb.svg.includes(`>${want.low}<`), id);
  }
});

test("an engine group's palette picture is still its children's pictures in place", () => {
  const { api } = makeEditor();
  for (const id of ENGINE) {
    const def = CATALOG.groups.find((g) => g.id === id);
    const thumb = api.groupThumb(def);
    assert.equal(thumb.className, "pal-group", id);
    assert.equal(thumb.children.length, def.instruments.length, id);
    assert.ok(thumb.children.every((c) => c.src === "/assets/palette/vertical_bar_gauge.svg"), id);
  }
});
