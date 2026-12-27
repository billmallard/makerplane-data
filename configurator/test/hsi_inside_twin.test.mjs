// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-8718 (twin of pyEfis#953, RND1a): `readout_layout: inside` puts every
// readout inside the rose -- the heading window on the lubber line, HDG and
// CRS boxes in the upper quadrants, the nav-source label lower left and the
// bearing labels lower right. Runs the REAL buildHSI() out of editor.html
// (brace-matched, see test/support/extract.mjs) against
// test/fixtures/hsi_inside_pyefis.json, written by tools/hsi_inside_oracle.py
// from the widget on pyEfis branch aer-8618/rnd1a-round-gauges at beb10962
// (the layout is its commit d4970557), at 425 px, where its fontSize is
// 15 px. Regenerate the fixture with that tool; never hand-edit it.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { editorSource, extractConst, extractFunction } from "./support/extract.mjs";

const ORACLE = JSON.parse(readFileSync(new URL("./fixtures/hsi_inside_pyefis.json", import.meta.url), "utf8"));
const CONSTS = ["SOURCE_LABEL_MIN_CONTRAST", "ND_ADV", "ND_KERN"];
const FUNCS = ["svgFromString", "headingLabel", "_polar", "rgbaFromColor", "bgOpacity",
  "normHex", "_hexToRgb", "_rgbToHex", "_srgbToLinear", "_relativeLuminance", "contrastRatio",
  "_rgbToHsv", "_hsvToRgb", "darkenToContrast", "ndAdvance", "buildHSI"];
const body = CONSTS.map((c) => extractConst(editorSource(), c)).join("\n")
  + "\n\n" + FUNCS.map((f) => extractFunction(editorSource(), f)).join("\n\n");

function render(options, on = false) {
  const doc = {
    createElement() {
      const t = {};
      Object.defineProperty(t, "innerHTML", { set(v) { t._html = v; } });
      Object.defineProperty(t, "content", { get() { return { firstChild: { outerHTML: t._html } }; } });
      return t;
    },
  };
  const { buildHSI } = new Function("document", `let _svgUid = 0; ${body}\nreturn { buildHSI };`)(doc);
  return buildHSI({ options: { heading_bug_enabled: true, ...options } }, on ? { on: true } : undefined).outerHTML;
}

const attr = (a, k) => (a.match(new RegExp(`(?:^|\\s)${k}="([^"]*)"`)) || [])[1];
function texts(svg) {
  return [...svg.matchAll(/<text ([^>]*)>([^<]*)<\/text>/g)].map(([, a, text]) => ({
    x: +attr(a, "x"), y: +attr(a, "y"), size: +attr(a, "font-size"),
    bold: attr(a, "font-weight") === "700", fill: attr(a, "fill"), anchor: attr(a, "text-anchor"), text }));
}
// The readout boxes: every <rect> with an rgba(0,0,0,a) fill and a stroke.
function boxes(svg) {
  return [...svg.matchAll(/<rect ([^>]*)\/>/g)].map(([, a]) => a)
    .filter((a) => /^rgba\(0,0,0,/.test(attr(a, "fill") || "") && attr(a, "stroke"))
    .map((a) => ({ x: +attr(a, "x"), y: +attr(a, "y"), w: +attr(a, "width"), h: +attr(a, "height"),
      r: +attr(a, "rx"), alpha: +attr(a, "fill").match(/,([\d.]+)\)$/)[1],
      stroke: attr(a, "stroke"), sw: +attr(a, "stroke-width") }));
}
function rose(svg) {
  const m = svg.match(/<circle cx="([\d.]+)" cy="([\d.]+)" r="([\d.]+)"/);
  return { cx: +m[1], cy: +m[2], r: +m[3] };
}
// The rose's numerals, which the twin already draws; not this test's subject.
const NUMERALS = new Set(["N", "3", "6", "E", "12", "15", "S", "21", "24", "W", "30", "33"]);

// How far the twin may sit from the widget, and why.
// - The twin's rose is r 48 in every no-gutter layout; the widget's is
//   H/2 - 5 px, 48.82 at 425 px. `inside` keeps the twin's rose, so places
//   are compared in rose radii from the centre: exact up to the widget's
//   qRound of a label's left edge (0.5 px, 0.003 r).
// - Sizes, strokes and the offsets of a text from its anchor are compared
//   in fontSize units (the twin's FS is 44/12.5 units, the widget's 15 px
//   is 3.53 units at 425 px). They agree to float noise, except a
//   point-drawn label's qRound (0.5 px = 0.034 fontSize).
const TOL_R = 0.003, TOL_FS = 0.5 / 15 + 1e-9, EPS = 1e-6;
const FS_T = 44 / 12.5, FS_W = ORACLE.configs.inside.font_size * 100 / ORACLE.size;
const near = (a, b, tol, what) => assert.ok(Math.abs(a - b) <= tol, `${what}: twin ${a}, widget ${b} (tol ${tol})`);
// Twin and widget lengths, each in its own fontSize.
const nearFs = (a, b, tol, what) => near(a / FS_T, b / FS_W, tol, `${what} (fontSize units)`);

for (const [name, cfg] of Object.entries(ORACLE.configs)) {
  test(`inside twin matches the widget: ${name}`, () => {
    const svg = render(cfg.options, cfg.pointers_on);
    const tr = rose(svg), wr = cfg.rose;
    // No top gutter: the rose is centred, as for corners / none.
    assert.deepEqual([tr.cx, tr.cy], [50, 50]);
    assert.equal(tr.r, rose(render({ ...cfg.options, readout_layout: "corners" })).r);
    const rel = (v, c, r) => (v - c) / r;

    // Boxes, in the widget's paint order: heading window, HDG, CRS.
    const tb = boxes(svg), wb = cfg.boxes;
    assert.equal(tb.length, wb.length, "box count");
    tb.forEach((b, i) => {
      const [wx, wy, ww, wh] = wb[i].rect, tag = `${name} box ${i}`;
      near(rel(b.x + b.w / 2, tr.cx, tr.r), rel(wx + ww / 2, wr.cx, wr.r), TOL_R, `${tag} centre x`);
      // The heading window hangs by its top, the others by their centre.
      const ty = i === 0 ? b.y : b.y + b.h / 2, wyy = i === 0 ? wy : wy + wh / 2;
      near(rel(ty, tr.cy, tr.r), rel(wyy, wr.cy, wr.r), TOL_R, `${tag} anchor y`);
      nearFs(b.w, ww, EPS, `${tag} width`);
      nearFs(b.h, wh, EPS, `${tag} height`);
      nearFs(b.r, wb[i].radius, EPS, `${tag} radius`);
      nearFs(b.sw, wb[i].w, EPS, `${tag} stroke width`);
      assert.equal(b.alpha, wb[i].fill_alpha, `${tag} fill alpha`);
      assert.equal(b.stroke, wb[i].stroke, `${tag} stroke`);
    });

    // Texts. A box's text is placed from its box's top; a free label from
    // the INSIDE_BOX_Y line, the anchor the widget lays both quadrants off.
    const tt = texts(svg).filter((t) => !NUMERALS.has(t.text));
    const wt = cfg.texts.filter((t) => !NUMERALS.has(t.text));
    assert.deepEqual(tt.map((t) => t.text).sort(), wt.map((t) => t.text).sort(), "text set");
    for (const w of wt) {
      const t = tt.find((x) => x.text === w.text), tag = `${name} "${w.text}"`;
      nearFs(t.size, w.size, EPS, `${tag} size`);
      assert.equal(t.bold, w.bold, `${tag} bold`);
      assert.equal(t.fill, w.color, `${tag} colour`);
      assert.equal(t.anchor, "middle", `${tag} anchor`);
      // The box that holds it, if any.
      const bi = wb.findIndex(({ rect: [x, y, w2, h] }) => w.cx > x && w.cx < x + w2 && w.y > y && w.y < y + h);
      if (bi >= 0) {
        const b = tb[bi], [wx, wy, ww] = wb[bi].rect;
        nearFs(t.x - (b.x + b.w / 2), w.cx - (wx + ww / 2), EPS, `${tag} x in its box`);
        nearFs(t.y - b.y, w.y - wy, EPS, `${tag} baseline in its box`);
      } else {
        near(rel(t.x, tr.cx, tr.r), rel(w.cx, wr.cx, wr.r), TOL_R, `${tag} centre x`);
        const line = (c, r) => c + r * 0.42;
        nearFs(t.y - line(tr.cy, tr.r), w.y - line(wr.cy, wr.r), TOL_FS, `${tag} baseline below the 0.42 r line`);
      }
    }
  });
}

test("the oracle covers the boot labels, pointers on, and option colours", () => {
  const c = ORACLE.configs;
  assert.equal(ORACLE.size, 425);
  assert.ok(c.inside_brg12_boot.texts.some((t) => t.text === "2 OFF"));
  assert.ok(c.inside_brg12_on.texts.some((t) => t.text === "2 VOR2"));
  assert.equal(c.inside_colours.boxes[1].stroke, "#ffaa00");
});

test("inside: pointer 2's label sits one padded tap target under pointer 1's", () => {
  const svg = render({ readout_layout: "inside", bearing1_enabled: true, bearing2_enabled: true });
  const [a, b] = ["1 OFF", "2 OFF"].map((s) => texts(svg).find((t) => t.text === s));
  const w = ORACLE.configs.inside_brg12_boot.texts;
  const [wa, wb] = ["1 OFF", "2 OFF"].map((s) => w.find((t) => t.text === s));
  nearFs(b.y - a.y, wb.y - wa.y, EPS, "stack step");
  assert.equal(a.x, b.x);
});

test("inside draws no readout panel or tabs, and its source label is not the corner one", () => {
  const svg = render({ readout_layout: "inside", bearing1_enabled: true });
  assert.ok(!/rx="1\.4" fill="rgba\(0,0,0,0\.62\)"/.test(svg), "no top panel");
  assert.ok(!/>NONE</.test(svg), "no BRG tab");
  const gps = texts(svg).find((t) => t.text === "GPS");
  assert.equal(gps.anchor, "middle");
  assert.ok(gps.y > 50, "lower half of the rose");
});
