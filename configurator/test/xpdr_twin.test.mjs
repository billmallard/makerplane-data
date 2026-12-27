// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-8562 (XPDR4): the xpdr twin against what the REAL pyEfis Transponder
// paints. The expected values are not hand-written: they are dumped by
// tools/xpdr_oracle.py into test/fixtures/xpdr_pyefis.json (regenerate with
// the command in that script's header; XP_FONT_METRICS comes from the same
// fixture through tools/autopilot_panel_metrics.py). This test runs the REAL
// editor functions against them (see test/support/extract.mjs).

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { editorSource, extractFunction, extractConst } from "./support/extract.mjs";

const src = editorSource();
const CONSTS = ["XP_FONT_METRICS", "XP_COLORS", "XP_MODES", "XP_MODE_KEYS", "XP_SPECIAL_WORDS", "DEJAVU_ASCENT"];
const FUNCS = ["fontScale", "apColor", "apFontMetrics", "apFitToMask", "editIconGeom", "editIconSvg", "apEsc", "apRectSvg",
  "crBool", "crRound", "crAdj", "xpInt", "xpCodeText", "xpGeom", "xpStroke", "xpTextSvg", "xpSvg"];
const twin = new Function(`
  ${CONSTS.map((c) => extractConst(src, c)).join("\n")}
  ${FUNCS.map((f) => extractFunction(src, f)).join("\n\n")}
  return { apFontMetrics, xpGeom, xpSvg, xpCodeText, XP_FONT_METRICS };
`)();

const FIXTURE = JSON.parse(readFileSync(new URL("./fixtures/xpdr_pyefis.json", import.meta.url), "utf8"));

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
      const m = twin.apFontMetrics(fam, r[0], twin.XP_FONT_METRICS);
      assert.equal(m.ascent, r[cols.indexOf("ascent")], `${fam} ${r[0]}px ascent`);
      assert.equal(m.descent, r[cols.indexOf("descent")], `${fam} ${r[0]}px descent`);
      assert.equal(m.height, r[cols.indexOf("height")], `${fam} ${r[0]}px height`);
      for (const mask of M.masks) assert.equal(m.adv[mask], r[cols.indexOf(mask)], `${fam} ${r[0]}px "${mask}"`);
    }
  }
});

test("a code reads as code_text reads it", () => {
  assert.equal(twin.xpCodeText("1200"), "1200");
  assert.equal(twin.xpCodeText("0200"), "0200");
  assert.equal(twin.xpCodeText(7), "0007");
  assert.equal(twin.xpCodeText(7777), "7777");
  assert.equal(twin.xpCodeText("1280"), null);   // an 8 is not an octal digit
  assert.equal(twin.xpCodeText(12000), null);
  assert.equal(twin.xpCodeText(-1), null);
  assert.equal(twin.xpCodeText(""), null);
  assert.equal(twin.xpCodeText("12.5"), null);
  assert.equal(twin.xpCodeText(null), null);
});

test("the fixture walks every option, mode, flag and special series the twin draws", () => {
  const seen = new Set(FIXTURE.cases.flatMap((c) => Object.keys(c.options)));
  for (const k of ["touch_edit", "show_altitude", "show_adsb", "show_flight_id", "font_percent", "font_family",
    "active_color", "edit_color", "lamp_color", "label_color", "caution_color", "warning_color", "key_color",
    "line_color", "bg_color"])
    assert.ok(seen.has(k), k);
  const pvs = FIXTURE.cases.map((c) => c.preview);
  assert.deepEqual([...new Set(pvs.map((p) => p.mode))].sort(), ["ALT", "GND", "OFF", "ON", "STBY", "TEST"]);
  assert.deepEqual([...new Set(pvs.map((p) => p.special))].sort(), ["", "1", "2", "3", "4"]);
  // Each IFLAG flag the oracle raises, per field.
  const want = { code: "fail old bad missing", mode: "fail old bad missing", special: "fail old bad missing",
    reply: "old missing", adsb: "fail bad missing", ident: "bad missing", altitude: "fail bad missing",
    flight_id: "old bad missing" };
  for (const [f, flags] of Object.entries(want)) {
    for (const flag of flags.split(" ")) assert.ok(pvs.some((p) => (p.flags || {})[f] === flag), `${f} ${flag}`);
  }
  assert.ok(pvs.some((p) => (p.flags || {}).cmd === "missing"), "no XPDRCMD");
  // The editor's own state, the schema preview, is one of the cases.
  assert.ok(FIXTURE.cases.some((c) => JSON.stringify(c.preview) === JSON.stringify(FIXTURE.schema_preview)));
});

// The ops in paint order, and the twin's in the same order.
function twinOps(g) {
  const out = [{ op: "fill_rect", rgba: rgba(g.bg) }];
  for (const l of g.lamps) out.push({ op: "rounded_rect", shape: l }, { op: "text", t: l.label });
  out.push({ op: "text", t: g.label });
  out.push({ op: "rounded_rect", box: g.code }, { op: "text", t: g.code.text });
  if (g.code.icon) out.push({ op: "ellipse", icon: g.code.icon }, { op: "path", icon: g.code.icon, part: "arc" },
    { op: "path", icon: g.code.icon, part: "head" });
  if (g.word && g.word.stale) out.push({ op: "rounded_rect", shape: { ...g.word, dashed: true, fill: null } });
  else if (g.word) out.push({ op: "text", t: g.word.text });
  for (const s of g.side) out.push({ op: "text", t: s.t });
  for (const k of g.keys) out.push({ op: "rounded_rect", shape: k }, { op: "text", t: k.text });
  return out;
}

function textOp(t, op, what) {
  assert.equal(t.text, op.text, `${what} text`);
  closeRect(t.rect, op.rect, `${what} rect`, 1e-9);
  assert.equal(op.flags, t.anchor === "start" ? 0x81 : 0x84, `${what} alignment`);
  assert.deepEqual(rgba(t.color), op.pen.rgba, `${what} colour`);
  assert.equal(t.family, op.family, `${what} family`);
  assert.equal(t.bold, op.bold, `${what} bold`);
  const px = op.pixel_size > 0 ? op.pixel_size : op.point_size * PX;
  close(t.px, px, `${what} px`, 1e-9 * px);
  close(t.baseline, op.laid_out.y + op.ascent, `${what} baseline`);
  // Left: Qt lays the text out at the rect's edge. Centred: Qt snaps the
  // laid-out box to whole pixels, so half a pixel is allowed there.
  if (t.anchor === "start") close(t.x, op.laid_out.x, `${what} left x`);
  else close(t.x, op.laid_out.x + op.laid_out.w / 2, `${what} centre x`, 0.5);
}

function shapeOp(s, op, what) {
  closeRect(s.rect, op.rect, `${what} rect`);
  close(s.radius, op.rx, `${what} radius`);
  close(s.radius, op.ry, `${what} radius y`);
  if (s.fill) assert.deepEqual(rgba(s.fill), op.brush.rgba, `${what} fill`);
  else assert.equal(op.brush.style, "NoBrush", `${what} no fill`);
  if (!s.line) { assert.equal(op.pen.style, "NoPen", `${what} no outline`); return; }
  assert.equal(op.pen.style, s.dashed ? "DashLine" : "SolidLine", `${what} outline style`);
  if (s.dashed) assert.deepEqual(op.pen.dashes, [4, 2], `${what} dashes`);
  // QPen(colour, width): the square cap and bevel join the SVG states.
  assert.equal(op.pen.cap, "SquareCap", `${what} cap`); assert.equal(op.pen.join, "BevelJoin", `${what} join`);
  assert.deepEqual(rgba(s.line), op.pen.rgba, `${what} outline`);
  close(s.lw, op.pen.width, `${what} outline width`);
}

for (const c of FIXTURE.cases) {
  test(`matches pyEfis Transponder: ${JSON.stringify(c.options)} @ ${c.w}x${c.h} ${JSON.stringify(c.preview)}`, () => {
    const g = twin.xpGeom(c.options, c.preview, c.w, c.h);
    const want = twinOps(g);
    assert.deepEqual(want.map((o) => o.op), c.ops.map((o) => o.op), "paint ops in order");
    want.forEach((t, i) => {
      const op = c.ops[i], what = `op ${i} (${op.op}${op.text ? " " + op.text : ""})`;
      if (t.op === "fill_rect") {
        assert.deepEqual(t.rgba, op.rgba, "background");
        closeRect({ x: 0, y: 0, w: c.w, h: c.h }, op.rect, "background rect", 0);
      } else if (t.op === "text") {
        textOp(t.t, op, what);
      } else if (t.shape) {
        shapeOp(t.shape, op, what);
      } else if (t.box) {
        const b = t.box;
        closeRect(b.rect, op.rect, `${what} rect`);
        close(b.radius, op.rx, `${what} radius`);
        close(b.strokeW, op.pen.width, `${what} border width`);
        assert.equal(op.pen.style, "SolidLine");
        assert.equal(op.pen.cap, "SquareCap"); assert.equal(op.pen.join, "BevelJoin");
        assert.deepEqual(rgba(b.stroke), op.pen.rgba, `${what} border`);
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
      } else assert.fail(`unmatched ${what}`);
    });

    // The markup: one group per lamp and key, each with its look, and one
    // dashed stroke per dashed pen the device used.
    const svg = twin.xpSvg(g);
    const lamps = [...svg.matchAll(/data-lamp="([A-Z-]+)" data-state="([a-z]+)"/g)].map((m) => m[1]);
    assert.deepEqual(lamps, g.lamps.map((l) => l.name));
    assert.equal((svg.match(/class="xp-key"/g) || []).length, 6);
    const dashed = c.ops.filter((o) => o.pen && o.pen.style === "DashLine").length;
    assert.equal((svg.match(/stroke-dasharray/g) || []).length, dashed, "dashed outlines");
    const lit = c.ops.filter((o) => o.op === "rounded_rect" && o.pen.style === "NoPen").length;
    assert.equal(g.lamps.filter((l) => !l.line).length + g.keys.filter((k) => !k.line).length, lit, "lit lamps and keys");
  });
}

test("the editor shows the schema's preview fresh, and the stale looks only from flags", () => {
  const pv = FIXTURE.schema_preview;
  const svg = twin.xpSvg(twin.xpGeom({}, pv, 400, 240));
  assert.ok(!svg.includes("stroke-dasharray"), "nothing stale in the preview");
  assert.match(svg, /data-lamp="REPLY" data-state="on"/);
  assert.match(svg, /data-key="ALT" data-state="on"/);
  assert.match(svg, />1200<\/text>/);
  assert.match(svg, /xml:space="preserve"/);
  // The XPDR label starts on the whole pixel, as Qt draws it.
  const g = twin.xpGeom({}, pv, 333, 177);
  assert.ok(g.label.x % 1 !== 0);
  assert.ok(twin.xpSvg(g).includes(`<text x="${Math.floor(g.label.x)}" y="${g.label.baseline}" text-anchor="start"`));
});
