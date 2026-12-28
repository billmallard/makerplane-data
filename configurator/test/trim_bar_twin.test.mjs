// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-9162 (TRIMIND1, pyEfis#1019 / #1048): the bar gauges' trim style in
// the editor. Runs the REAL trimBarOps out of editor.html against what
// tools/trim_bar_oracle.py recorded the real VerticalBar and HorizontalBar
// painting (test/fixtures/trim_bar_pyefis.json): every rect, polygon, line
// and text, with its colour, rect, alignment and font size, over three sizes
// of each gauge, label and readout variants, and every state (neutral, either
// side, the takeoff band in and out of the scale, bad, old, failed, unbound).
// Then the editor's own wiring: the trim branch, the preview pose, and the
// takeoff band read from the aircraft.ini the device will be served.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { buildAircraftIni } from "../public/aircraft_ini.js";
import { editorSource, extractConst, extractFunction } from "./support/extract.mjs";

const FIXTURE = JSON.parse(readFileSync(new URL("./fixtures/trim_bar_pyefis.json", import.meta.url), "utf8"));
const src = editorSource();
const CONSTS = ["BAR_STYLES", "TRIM_KEY_RANGE", "TRIM_PREVIEW_VALUE", "TRIM_COLORS"];
const FNS = ["pyRound", "pyFixed1", "pyFixed", "trimBarOps", "iniAuxValues", "trimPreviewPose",
  "ndFont", "trimBarSVG", "barNameLine", "buildTrimGauge", "buildBarGauge"];

function load(state, extra = {}) {
  const body = CONSTS.map((n) => extractConst(src, n)).join("\n") + "\n"
    + FNS.map((n) => extractFunction(src, n)).join("\n")
    + `\nreturn { ${[...CONSTS, ...FNS].join(", ")} };`;
  const names = ["state", ...Object.keys(extra)];
  return new Function(...names, body)(state, ...Object.values(extra));
}
const E = load({});

// Numbers to 6 places, as the oracle wrote them; the family is the
// fixture's provenance, not something the twin returns.
function norm(ops) {
  return JSON.parse(JSON.stringify(ops, (k, v) =>
    k === "family" ? undefined : typeof v === "number" ? Math.round(v * 1e6) / 1e6 : v));
}
const pose = (r) => ({ ...r.pose, flag: r.options.unbound === true ? "fail" : r.pose.flag ?? null,
                       band: r.pose.band ?? null });

test("the fixture was measured in the widget's own font, at a pinned pyEfis commit", () => {
  assert.equal(FIXTURE.font, "DejaVu Sans Condensed");
  assert.match(FIXTURE.pyefis_commit, /^[0-9a-f]{40}$/);
  assert.deepEqual(FIXTURE.key_range, E.TRIM_KEY_RANGE);
  assert.ok(FIXTURE.records.length > 200);
});

test("trimBarOps draws what the real widget paints, op for op, in every recorded case", () => {
  for (const r of FIXTURE.records) {
    const got = norm(E.trimBarOps(r.options, r.type === "vertical_bar_gauge", r.w, r.h, pose(r)));
    assert.deepEqual(got, norm(r.ops),
      `${r.type} ${r.w}x${r.h} ${JSON.stringify(r.options)} ${JSON.stringify(r.pose)}`);
  }
});

test("the fixture covers each state the trim style has", () => {
  const has = (pred) => FIXTURE.records.some((r) => pred(r.ops, r));
  const fill = (rgba) => (ops) => ops.some((o) => o.op === "rect" && o.fill && o.fill.join() === rgba.join());
  assert.ok(has(fill(E.TRIM_COLORS.good.safe)), "a green takeoff band");
  assert.ok(has(fill(E.TRIM_COLORS.bad.safe)), "a band in the bad colour");
  assert.ok(has((ops) => ops.some((o) => o.op === "line")), "a red X");
  assert.ok(has((ops, r) => r.pose.band && !fill(E.TRIM_COLORS.good.safe)(ops) && !r.pose.flag),
            "a band set but off the scale or reversed, so none drawn");
  assert.ok(has((ops) => ops.some((o) => o.op === "text" && o.pen.rgba.join() === E.TRIM_COLORS.suspect.join())),
            "a bad value in the suspect amber");
  for (const t of ["vertical_bar_gauge", "horizontal_bar_gauge"])
    assert.ok(FIXTURE.records.some((r) => r.type === t && r.options.unbound), `${t} unbound`);
});

test("a failed, old or unbound trim gauge draws no pointer; any other draws one", () => {
  for (const r of FIXTURE.records) {
    const p = pose(r), ops = E.trimBarOps(r.options, r.type === "vertical_bar_gauge", r.w, r.h, p);
    const failed = p.flag === "fail" || p.flag === "old";
    assert.equal(ops.some((o) => o.op === "poly"), !failed);
    assert.equal(ops.filter((o) => o.op === "line").length, failed ? 2 : 0);
  }
});

// The editor's wiring.
class El {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.style = {}; this.children = []; this.className = ""; }
  appendChild(c) { this.children.push(c); return c; }
}
const document = { createElement: (t) => new El(t) };
const svgFromString = (s) => ({ svg: s });
const rect = () => ({ x: 0, y: 0, w: 100, h: 300 });
const dev = { w: 96, h: 353 };
const mapDevicePx = () => dev;
const wired = (state) => load(state, { document, svgFromString, rect, mapDevicePx,
  GAUGE_FAIL: { safe: "#808080", text: "#a0a0a4", pen: "#a0a0a4", value: "xxx" }, GAUGE_FILL: 0.62,
  sampleGaugeValue: () => "268" });
const inst = (options) => ({ type: "vertical_bar_gauge", row: 0, column: 0, span: { rows: 36, columns: 10 }, options });

test("bar_style trim draws the trim twin; bar, unset or another spelling draws the bar", () => {
  const W = wired({});
  assert.equal(W.buildBarGauge(inst({ bar_style: "trim" }), true).className, "gauge trimgauge");
  for (const s of [undefined, "bar", "Trim", "TRIM", " trim"])
    assert.match(W.buildBarGauge(inst({ bar_style: s }), true).className, /bargauge/,
                 `bar_style ${JSON.stringify(s)}: the widget tests == "trim" exactly`);
  assert.deepEqual(W.BAR_STYLES, ["bar", "trim"]);
});

test("the preview pose: the sample position, the band only with both ends, unbound fails", () => {
  const W = wired({ fixAux: { "TRIMP.takeoffLow": 10, "TRIMP.takeoffHigh": 35, "TRIMR.takeoffLow": -5 } });
  assert.deepEqual(W.trimPreviewPose({ dbkey: "TRIMP" }), { value: W.TRIM_PREVIEW_VALUE, band: [10, 35], flag: null });
  assert.equal(W.trimPreviewPose({ dbkey: "TRIMR" }).band, null, "one end set: no band");
  assert.equal(W.trimPreviewPose({ dbkey: "TRIMY" }).band, null);
  assert.equal(W.trimPreviewPose({}).band, null);
  assert.equal(W.trimPreviewPose({ dbkey: "TRIMP", unbound: true }).flag, "fail");
  assert.equal(wired({}).trimPreviewPose({ dbkey: "TRIMP" }).band, null, "no aircraft.ini: no band");
});

test("the band the preview draws is read from the aircraft.ini the device is served", () => {
  const ini = buildAircraftIni({ meta: {}, values: { "TRIMP.takeoffLow": 10, "TRIMP.takeoffHigh": 35,
                                                     "TRIMY.takeoffLow": -12.5, "IAS.Vs": 50 } }, ["header"]);
  assert.deepEqual(E.iniAuxValues(ini), { "IAS.Vs": 50, "TRIMP.takeoffHigh": 35, "TRIMP.takeoffLow": 10,
                                          "TRIMY.takeoffLow": -12.5 });
  assert.deepEqual(E.iniAuxValues(undefined), {});
  assert.deepEqual(E.iniAuxValues("# TRIMP.takeoffLow = 3\nTRIMP.takeoffHigh = x\n"), {});
});

test("the twin's SVG carries the band, the pointer and both labels at device px", () => {
  const W = wired({ fixAux: { "TRIMP.takeoffLow": 10, "TRIMP.takeoffHigh": 35 } });
  const o = { dbkey: "TRIMP", name: "TRIM", bar_style: "trim", high_label: "UP", low_label: "DN",
              show_value: false, show_units: false };
  const svg = W.buildTrimGauge(inst(o), true).children[0].svg;
  assert.match(svg, /viewBox="0 0 96 353"/);
  assert.match(svg, /fill="rgb\(0,255,0\)"/);
  assert.match(svg, /<polygon /);
  assert.match(svg, />UP<\/text>/); assert.match(svg, />DN<\/text>/); assert.match(svg, />TRIM<\/text>/);
  const failed = W.buildTrimGauge(inst({ ...o, unbound: true }), true).children[0].svg;
  assert.doesNotMatch(failed, /<polygon /);
  assert.match(failed, /stroke="rgb\(255,0,0\)"/);
});
