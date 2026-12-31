// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// HSIO1b (AER-7250, twin of pyEfis HSIO1, #687/#696): the HSI is heading-up
// only. pyEfis removed its `orientation` option and the arc view, so the
// editor must not preview or save either:
//
//   1. buildHSI draws the heading-up rose whatever `orientation` an older
//      save carries -- "arc" included.
//   2. Saving an HSI writes no `orientation`, though unknown options otherwise
//      pass through. The moving map's own `orientation` (track_up/north_up) is
//      untouched.
//
// Runs the REAL functions out of editor.html (test/support/extract.mjs).

import { test } from "node:test";
import assert from "node:assert/strict";
import { editorSource, extractConst, extractFunction } from "./support/extract.mjs";

const src = editorSource();
const CONSTS = ["SOURCE_LABEL_MIN_CONTRAST", "ND_ADV", "ND_KERN"];
const FUNCS = ["svgFromString", "headingLabel", "_polar", "rgbaFromColor", "bgOpacity",
  "normHex", "_hexToRgb", "_rgbToHex", "_srgbToLinear", "_relativeLuminance", "contrastRatio",
  "_rgbToHsv", "_hsvToRgb", "darkenToContrast", "ndAdvance", "buildHSI"];
const hsiBody = CONSTS.map((c) => extractConst(src, c)).join("\n")
  + "\n\n" + FUNCS.map((f) => extractFunction(src, f)).join("\n\n");

function render(options) {
  const doc = {
    createElement() {
      const t = {};
      Object.defineProperty(t, "innerHTML", { set(v) { t._html = v; } });
      Object.defineProperty(t, "content", { get() { return { firstChild: { outerHTML: t._html } }; } });
      return t;
    },
  };
  const buildHSI = new Function("document", `let _svgUid = 0; ${hsiBody}\nreturn buildHSI;`)(doc);
  return buildHSI({ options }).outerHTML;
}

test("buildHSI has no arc branch: it never reads the orientation option", () => {
  const fn = extractFunction(src, "buildHSI");
  assert.doesNotMatch(fn, /\bo\.orientation\b|\["orientation"\]/);
});

for (const layout of ["top_panel", "corners", "split", "none"]) {
  test(`${layout}: an old save's orientation draws the same heading-up rose as none`, () => {
    const opts = { readout_layout: layout, bearing1_enabled: true, heading_bug_enabled: true };
    const rose = render(opts);
    assert.match(rose, /<circle cx="[\d.]+" cy="[\d.]+" r="[\d.]+" fill="[^"]*" stroke="#ffffff" stroke-width="0.8"/,
      "the rose ring is drawn");
    for (const orientation of ["arc", "north_up", "track_up", "heading_up"])
      assert.equal(render({ ...opts, orientation }), rose, orientation);
  });
}

// Save path: toScreenInstrument as toPyefisDoc calls it.
const SAVE = ["round1", "expandGroups", "coerceNumericOptions", "spanOf", "toScreenInstrument"];
const saveBody = SAVE.map((f) => extractFunction(src, f)).join("\n\n");
const state = {
  schema: {
    common_options: {},
    instruments: {
      horizontal_situation_indicator: { options: { readout_layout: { type: "enum", default: "top_panel" } } },
      moving_map: { options: { orientation: { type: "enum", default: "track_up" } } },
    },
  },
  groupsById: {},
};
const toScreenInstrument = new Function("state", `${saveBody}\nreturn toScreenInstrument;`)(state);
const at = { row: 0, column: 0, span: { rows: 50, columns: 50 } };

test("saving an HSI drops a stale orientation and keeps its other options", () => {
  for (const orientation of ["arc", "north_up", "track_up", "heading_up"]) {
    const inst = { type: "horizontal_situation_indicator", ...at,
      options: { orientation, readout_layout: "corners", some_future_option: 1 } };
    const out = toScreenInstrument(inst);
    assert.deepEqual(out.options, { readout_layout: "corners", some_future_option: 1 }, orientation);
    assert.equal(inst.options.orientation, orientation, "the editor's record is not mutated");
  }
});

test("an HSI whose only option was orientation saves with no options block", () => {
  const out = toScreenInstrument({ type: "horizontal_situation_indicator", ...at, options: { orientation: "arc" } });
  assert.equal(out.options, undefined);
});

test("the moving map keeps its own orientation", () => {
  const out = toScreenInstrument({ type: "moving_map", ...at, options: { orientation: "north_up", range_key: "X" } });
  assert.equal(out.options.orientation, "north_up");
});
