// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-8480 (AUD4): the audio_panel twin against what the REAL pyEfis
// AudioPanel paints. The expected values are not hand-written: they are
// dumped by tools/audio_panel_oracle.py into test/fixtures/audio_panel_pyefis.json
// (regenerate with the command in that script's header; AU_FONT_METRICS
// comes from the same fixture through tools/autopilot_panel_metrics.py).
// This test runs the REAL editor functions against them (see
// test/support/extract.mjs).

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { editorSource, extractFunction, extractConst } from "./support/extract.mjs";

const src = editorSource();
const CONSTS = ["AU_FONT_METRICS", "AU_COLORS", "AU_LAYOUT", "AU_LAMPS", "AU_MICS", "AU_LEVELS", "AU_PATH_CAUTIONS",
  "DEJAVU_ASCENT"];
const FUNCS = ["fontScale", "apColor", "apFontMetrics", "apFitToMask", "apEsc", "apRectSvg", "crBool", "crRadioId",
  "crRound", "crAdj", "crTextSvg", "auLevelText", "auGeom", "auSvg"];
const twin = new Function(`
  ${CONSTS.map((c) => extractConst(src, c)).join("\n")}
  ${FUNCS.map((f) => extractFunction(src, f)).join("\n\n")}
  return { apFontMetrics, auGeom, auSvg, auLevelText, AU_FONT_METRICS };
`)();

const FIXTURE = JSON.parse(readFileSync(
  new URL("./fixtures/audio_panel_pyefis.json", import.meta.url), "utf8"));

const close = (a, b, what, tol = 1e-9) =>
  assert.ok(Math.abs(a - b) <= tol, `${what}: twin ${a} vs pyEfis ${b}`);
const closeRect = (a, b, what, tol) => { for (const k of ["x", "y", "w", "h"]) close(a[k], b[k], `${what}.${k}`, tol); };
// The twin's [css "#rrggbb", alpha 0..1] as Qt's 0..255 rgba.
const rgba = ([css, a]) => [1, 3, 5].map((i) => parseInt(css.slice(i, i + 2), 16)).concat(Math.round(a * 255));
const PX = 96 / 72;

test("the twin's font table is Qt's metrics, value for value", () => {
  const M = FIXTURE.metrics, cols = M.columns;
  for (const [fam, rows] of Object.entries(M.families)) {
    for (const r of rows) {
      const m = twin.apFontMetrics(fam, r[0], twin.AU_FONT_METRICS);
      assert.equal(m.ascent, r[cols.indexOf("ascent")], `${fam} ${r[0]}px ascent`);
      assert.equal(m.descent, r[cols.indexOf("descent")], `${fam} ${r[0]}px descent`);
      assert.equal(m.height, r[cols.indexOf("height")], `${fam} ${r[0]}px height`);
      for (const mask of M.masks) assert.equal(m.adv[mask], r[cols.indexOf(mask)], `${fam} ${r[0]}px "${mask}"`);
    }
  }
});

test("the level readouts read as the panel's", () => {
  assert.equal(twin.auLevelText("vol", -12), "-12 dB");
  assert.equal(twin.auLevelText("sql", 3), "3");
  assert.equal(twin.auLevelText("alrtv", 0), "FLOOR");
  assert.equal(twin.auLevelText("alrtv", 10), "FLOOR +10");
  assert.equal(twin.auLevelText("auxv", 0), "0 dB");
});

test("the fixture walks every option the twin draws, every look and every path", () => {
  const seen = new Set(FIXTURE.cases.flatMap((c) => Object.keys(c.options)));
  for (const k of ["station", "font_percent", "font_family", "text_color", "label_color", "lamp_color", "mode_color",
    "caution_color", "key_color", "line_color", "bg_color"])
    assert.ok(seen.has(k), k);
  const looks = new Set(FIXTURE.cases.flatMap((c) => twin.auGeom(c.options, c.preview, c.w, c.h).keys.map((k) => k.look)));
  for (const l of ["lit", "dark", "fixed", "disabled"]) assert.ok(looks.has(l), l);
  const paths = new Set(FIXTURE.cases.map((c) => c.preview.path));
  assert.deepEqual([...paths].sort(), ["ANALOG", "DIGITAL", "NONE", "PENDING", "SIM", "UNKNOWN"]);
});

// The ops in paint order, and the twin's in the same order.
function twinOps(g) {
  const out = [{ op: "fill_rect", rgba: rgba(g.bg) }];
  for (const k of g.keys) {
    if (k.face) out.push({ op: "rounded_rect", face: k.face, key: k.id });
    for (const t of k.texts) out.push({ op: "text", t });
  }
  return out;
}

for (const c of FIXTURE.cases) {
  test(`matches pyEfis AudioPanel: ${JSON.stringify(c.options)} @ ${c.w}x${c.h} ${JSON.stringify(c.preview)}`, () => {
    const g = twin.auGeom(c.options, c.preview, c.w, c.h);
    assert.equal(g.seat, c.station, "the seat shown");
    const want = twinOps(g);
    assert.deepEqual(want.map((o) => o.op), c.ops.map((o) => o.op), "paint ops in order");
    want.forEach((t, i) => {
      const op = c.ops[i], what = `op ${i} (${op.op}${op.text ? " " + op.text : ""})`;
      if (t.op === "fill_rect") {
        assert.deepEqual(t.rgba, op.rgba, "background");
        closeRect({ x: 0, y: 0, w: c.w, h: c.h }, op.rect, "background rect", 0);
      } else if (t.op === "text") {
        const x = t.t;
        assert.equal(x.text, op.text, `${what} text`);
        closeRect(x.rect, op.rect, `${what} rect`, 1e-9);
        assert.equal(op.flags, 0x84, `${what} alignment`);
        assert.deepEqual(rgba(x.color), op.pen.rgba, `${what} colour`);
        assert.equal(x.family, op.family, `${what} family`);
        assert.equal(x.bold, op.bold, `${what} bold`);
        const px = op.pixel_size > 0 ? op.pixel_size : op.point_size * PX;
        close(x.px, px, `${what} px`, 1e-9 * px);
        close(x.baseline, op.laid_out.y + op.ascent, `${what} baseline`);
        // Qt snaps the centred laid-out box to whole pixels: half a pixel.
        close(x.x, op.laid_out.x + op.laid_out.w / 2, `${what} centre x`, 0.5);
      } else {
        const f = t.face;
        closeRect(f.rect, op.rect, `${what} rect`);
        close(f.radius, op.rx, `${what} radius`);
        assert.equal(op.pen.style, "SolidLine", `${what} border style`);
        close(f.lw, op.pen.width, `${what} border width`);
        assert.deepEqual(rgba(f.line), op.pen.rgba, `${what} border`);
        assert.deepEqual(rgba(f.fill), op.brush.rgba, `${what} face`);
      }
    });

    // The markup carries every key once, each lamp with its look.
    const svg = twin.auSvg(g);
    assert.equal((svg.match(/class="au-key"/g) || []).length, 26);
    const lamps = Object.fromEntries([...svg.matchAll(/data-key="([a-z0-9+-]+)" data-state="([a-z]+)"/g)].map((m) => [m[1], m[2]]));
    const crew = c.station <= 2, pv = c.preview;
    assert.equal(lamps.alerts, crew ? "fixed" : pv.alerts ? "lit" : "dark");
    assert.equal(lamps.mic1, crew ? (pv.mic === 1 ? "lit" : "dark") : "disabled");
    assert.equal(lamps.nav1, pv.nav1 ? "lit" : "dark");
  });
}
