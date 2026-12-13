// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-7531 (TESS6d): the com_radio twin against what the REAL pyEfis
// ComRadio paints. The expected values are not hand-written: they are dumped
// by tools/com_radio_oracle.py into test/fixtures/com_radio_pyefis.json
// (regenerate with the command in that script's header; CR_FONT_METRICS
// comes from the same fixture through tools/autopilot_panel_metrics.py).
// This test runs the REAL editor functions against them (see
// test/support/extract.mjs).

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { editorSource, extractFunction, extractConst } from "./support/extract.mjs";

const src = editorSource();
const CONSTS = ["AP_FONT_METRICS", "CR_FONT_METRICS", "CR_COLORS", "CR_KIND", "DEJAVU_ASCENT"];
const FUNCS = ["fontScale", "apColor", "apFontMetrics", "apFitToMask", "editIconGeom", "editIconSvg",
  "apEsc", "apRectSvg", "crBool", "crRadioId", "crFixed", "crRound", "crAdj", "crGeom", "crTextSvg", "crSvg"];
const twin = new Function(`
  ${CONSTS.map((c) => extractConst(src, c)).join("\n")}
  ${FUNCS.map((f) => extractFunction(src, f)).join("\n\n")}
  return { apFontMetrics, crGeom, crSvg, crFixed, crRadioId, CR_FONT_METRICS };
`)();

const FIXTURE = JSON.parse(readFileSync(
  new URL("./fixtures/com_radio_pyefis.json", import.meta.url), "utf8"));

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
      const m = twin.apFontMetrics(fam, r[0], twin.CR_FONT_METRICS);
      assert.equal(m.ascent, r[cols.indexOf("ascent")], `${fam} ${r[0]}px ascent`);
      assert.equal(m.descent, r[cols.indexOf("descent")], `${fam} ${r[0]}px descent`);
      assert.equal(m.height, r[cols.indexOf("height")], `${fam} ${r[0]}px height`);
      for (const mask of M.masks) assert.equal(m.adv[mask], r[cols.indexOf(mask)], `${fam} ${r[0]}px "${mask}"`);
    }
  }
});

test("the number formats are Python's", () => {
  // "%07.3f" and "%.0f" round an exact tie to even; toFixed rounds it up.
  assert.equal(twin.crFixed(118.0625, 3), "118.062");
  assert.equal(twin.crFixed(118.0635, 3), "118.064");   // not a tie: the double is above it
  assert.equal(twin.crFixed(10.5, 0), "10");
  assert.equal(twin.crFixed(11.5, 0), "12");
  assert.equal(twin.crFixed(2.5, 0), "2");
  assert.equal(twin.crFixed(121.5, 3), "121.500");
  assert.equal(twin.crRadioId("2"), 2);
  assert.equal(twin.crRadioId("2.7"), 2);
  assert.equal(twin.crRadioId("x"), 1);
  assert.equal(twin.crRadioId(null), 1);
});

test("the fixture walks every option the twin draws, and both lamp looks", () => {
  const seen = new Set(FIXTURE.cases.flatMap((c) => Object.keys(c.options)));
  for (const k of ["radio_id", "show_volume", "show_squelch", "touch_edit", "font_percent", "font_family",
    "active_color", "standby_color", "lamp_color", "label_color", "key_color", "line_color", "bg_color"])
    assert.ok(seen.has(k), k);
  const looks = new Set(FIXTURE.cases.flatMap((c) => [c.preview.tx, c.preview.rx, c.preview.standby_rx]));
  assert.deepEqual([...looks].sort(), [false, true]);
});

// The ops in paint order, and the twin's in the same order.
function twinOps(g) {
  const out = [{ op: "fill_rect", rgba: rgba(g.bg) }];
  g.rows.forEach((row, i) => {
    // _paint_label paints the lamps right to left.
    for (const l of [...row.lamps].reverse()) out.push({ op: "rounded_rect", lamp: l }, { op: "text", t: l.label, center: true });
    out.push({ op: "text", t: row.label });
    if (row.box) {
      out.push({ op: "rounded_rect", box: row.box }, { op: "text", t: row.freq, center: true });
      if (row.icon) out.push({ op: "ellipse", icon: row.icon }, { op: "path", icon: row.icon, part: "arc" },
        { op: "path", icon: row.icon, part: "head" });
    } else out.push({ op: "text", t: row.freq });
    if (row.name) out.push({ op: "text", t: row.name });
  });
  out.push({ op: "rounded_rect", swap: g.swap });
  for (const a of g.swap.arrows) out.push({ op: "path", arrow: a });
  for (const l of g.levels) out.push({ op: "text", t: l.label }, { op: "text", t: l.value });
  return out;
}

function textOp(t, op, what, center) {
  assert.equal(t.text, op.text, `${what} text`);
  closeRect(t.rect, op.rect, `${what} rect`, 1e-9);
  assert.equal(op.flags, center ? 0x84 : 0x81, `${what} alignment`);
  assert.equal(t.anchor, center ? "middle" : "start", `${what} anchor`);
  assert.deepEqual(rgba(t.color), op.pen.rgba, `${what} colour`);
  assert.equal(t.family, op.family, `${what} family`);
  assert.equal(t.bold, op.bold, `${what} bold`);
  const px = op.pixel_size > 0 ? op.pixel_size : op.point_size * PX;
  close(t.px, px, `${what} px`, 1e-9 * px);
  close(t.baseline, op.laid_out.y + op.ascent, `${what} baseline`);
  // Left: Qt lays the text out at the rect's edge. Centred: Qt snaps the
  // laid-out box to whole pixels, so half a pixel is allowed there.
  if (center) close(t.x, op.laid_out.x + op.laid_out.w / 2, `${what} centre x`, 0.5);
  else close(t.x, op.laid_out.x, `${what} left x`);
}

for (const c of FIXTURE.cases) {
  test(`matches pyEfis ComRadio: ${JSON.stringify(c.options)} @ ${c.w}x${c.h} ${JSON.stringify(c.preview)}`, () => {
    const g = twin.crGeom(c.options, c.preview, c.w, c.h);
    const want = twinOps(g);
    assert.deepEqual(want.map((o) => o.op), c.ops.map((o) => o.op), "paint ops in order");
    want.forEach((t, i) => {
      const op = c.ops[i], what = `op ${i} (${op.op}${op.text ? " " + op.text : ""})`;
      if (t.op === "fill_rect") {
        assert.deepEqual(t.rgba, op.rgba, "background");
        closeRect({ x: 0, y: 0, w: c.w, h: c.h }, op.rect, "background rect", 0);
      } else if (t.op === "text") {
        textOp(t.t, op, what, Boolean(t.center));
      } else if (t.lamp) {
        const l = t.lamp;
        closeRect(l.rect, op.rect, `${what} rect`);
        close(l.radius, op.rx, `${what} radius`);
        if (l.look === "on") {
          assert.equal(op.pen.style, "NoPen");
          assert.deepEqual(rgba(l.fill), op.brush.rgba, `${what} fill`);
        } else {
          assert.equal(op.brush.style, "NoBrush");
          assert.equal(op.pen.style, "SolidLine");
          assert.deepEqual(rgba(l.line), op.pen.rgba, `${what} outline`);
          close(l.lw, op.pen.width, `${what} outline width`);
        }
      } else if (t.box) {
        closeRect(t.box.rect, op.rect, `${what} rect`);
        close(t.box.radius, op.rx, `${what} radius`);
        close(t.box.strokeW, op.pen.width, `${what} border width`);
        assert.deepEqual(rgba(t.box.stroke), op.pen.rgba, `${what} border`);
        assert.deepEqual(op.brush.rgba, [0, 0, 0, 255], "opaque black readout");
      } else if (t.icon) {
        const ic = t.icon, c0 = ic.s / 2;
        close(ic.x, op.dx, `${what} icon x`); close(ic.y, op.dy, `${what} icon y`);
        if (t.op === "ellipse") {
          closeRect({ x: 0, y: 0, w: ic.s, h: ic.s }, op.rect, `${what} disc`);
          assert.deepEqual(op.brush.rgba, [0, 0, 0, 160]);
        } else if (t.part === "arc") {
          close(ic.pw, op.pen.width, `${what} arc width`);
          assert.deepEqual(op.pen.rgba, [0, 255, 255, 110]);
          const first = op.path[0], last = op.path[op.path.length - 1];
          close(c0 + ic.r, first[1], "arc start x"); close(c0, first[2], "arc start y");
          close(c0, last[1], "arc end x"); close(c0 + ic.r, last[2], "arc end y");
        } else {
          assert.deepEqual(op.brush.rgba, [0, 255, 255, 110]);
          const ex = c0, ey = c0 + ic.r, hh = ic.head;
          [[ex + hh, ey], [ex - hh * 0.15, ey - hh * 0.75], [ex - hh * 0.15, ey + hh * 0.75]]
            .forEach(([x, y], k) => { close(x, op.path[k][1], `head ${k} x`); close(y, op.path[k][2], `head ${k} y`); });
        }
      } else if (t.swap) {
        const s = t.swap;
        closeRect(s.rect, op.rect, `${what} key rect`);
        close(s.radius, op.rx, `${what} key radius`);
        close(s.lw, op.pen.width, `${what} key border width`);
        assert.deepEqual(rgba(s.line), op.pen.rgba, `${what} key border`);
        assert.deepEqual(rgba(s.face), op.brush.rgba, `${what} key face`);
      } else if (t.arrow) {
        close(g.swap.arrowW, op.pen.width, `${what} arrow width`);
        assert.deepEqual(rgba(g.swap.line), op.pen.rgba, `${what} arrow colour`);
        assert.equal(op.pen.cap, "RoundCap"); assert.equal(op.pen.join, "RoundJoin");
        assert.equal(op.brush.style, "NoBrush");
        assert.deepEqual(t.arrow.map((p) => p[0]), op.path.map((p) => p[0]), `${what} path verbs`);
        t.arrow.forEach(([, x, y], k) => { close(x, op.path[k][1], `${what} ${k} x`); close(y, op.path[k][2], `${what} ${k} y`); });
      } else assert.fail(`unmatched ${what}`);
    });

    // The markup carries each lamp with its state, and one row per frequency.
    const svg = twin.crSvg(g);
    const lamps = [...svg.matchAll(/data-lamp="([A-Z]+)" data-state="([a-z]+)"/g)].map((m) => m[1] + ":" + m[2]);
    const pv = c.preview, on = (v) => (v ? "on" : "off");
    assert.deepEqual(lamps, [`TX:${on(pv.tx)}`, `RX:${on(pv.rx)}`, `RX:${on(pv.standby_rx)}`]);
    assert.equal((svg.match(/class="cr-row"/g) || []).length, 2);
  });
}
