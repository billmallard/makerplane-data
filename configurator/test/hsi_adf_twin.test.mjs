// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-7024 (ADF2 twin of pyEfis#629, pyEfis PR #675): a bearing pointer can be
// set to the ADF (bearingN_source: adf1). With the pointers stepped on, its
// corner label reads "n ADF <kHz>" with the looked-up NDB ident after it at
// alpha 205; amber with " X" when ADF1BRG is invalid; "n ANT <kHz>" in ANT and
// "n ADF OFF" when the ADF is off, both cyan with no needle (pyEfis #675 plus
// its label follow-up, Bill 2026-12-01). Runs the REAL buildHSI() out of editor.html
// against test/fixtures/hsi_adf_pyefis.json, written by tools/hsi_adf_oracle.py
// from the real widget driven by taps. Regenerate the fixture with that tool;
// never hand-edit it.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { editorSource, extractConst, extractFunction } from "./support/extract.mjs";

const ORACLE = JSON.parse(readFileSync(new URL("./fixtures/hsi_adf_pyefis.json", import.meta.url), "utf8"));
const CONSTS = ["SOURCE_LABEL_MIN_CONTRAST", "ND_ADV", "ND_KERN", "HSI_BRG_PREVIEWS"];
const FUNCS = ["svgFromString", "headingLabel", "_polar", "rgbaFromColor", "bgOpacity",
  "normHex", "_hexToRgb", "_rgbToHex", "_srgbToLinear", "_relativeLuminance", "contrastRatio",
  "_rgbToHsv", "_hsvToRgb", "darkenToContrast", "ndAdvance", "buildHSI"];
const body = CONSTS.map((c) => extractConst(editorSource(), c)).join("\n")
  + "\n\n" + FUNCS.map((f) => extractFunction(editorSource(), f)).join("\n\n");

const doc = {
  createElement() {
    const t = {};
    Object.defineProperty(t, "innerHTML", { set(v) { t._html = v; } });
    Object.defineProperty(t, "content", { get() { return { firstChild: { outerHTML: t._html } }; } });
    return t;
  },
};
const { buildHSI, HSI_BRG_PREVIEWS } = new Function("document",
  `let _svgUid = 0; ${body}\nreturn { buildHSI, HSI_BRG_PREVIEWS };`)(doc);

// The oracle's states as the twin's preview objects. nofreq (ADF1FREQ
// failed), the NDB-behind pair and ANT/OFF with ADF1BRG's flags clean are
// not offered in the editor's control, so they are built here.
const PREVIEW = { ...HSI_BRG_PREVIEWS, nofreq: { on: true, adf: { freq: null } },
  on_aft: { on: true, adf: { brg: 250 } }, ant_aft: { on: true, adf: { brg: 250, mode: 1, valid: false } },
  off_aft: { on: true, adf: { brg: 250, mode: 0, valid: false } },
  ant_flagless: { on: true, adf: { mode: 1 } }, off_flagless: { on: true, adf: { mode: 0 } } };
const render = (options, state) =>
  buildHSI({ options: { heading_bug_enabled: true, bearing1_enabled: true, bearing2_enabled: true, ...options } },
    PREVIEW[state]).outerHTML;

const hexRgba = (hex, alpha = 255) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)).concat(alpha);

// The corner labels as the widget records them: per pointer, the drawText
// calls in order, { text, rgba }. The twin's ident is a tspan in the same
// <text>, so it splits back into a second call.
function corners(svg) {
  const out = { 1: [], 2: [] };
  for (const [, x, attrs, inner] of svg.matchAll(/<text x="(3|97)" ([^>]*)>(.*?)<\/text>/g)) {
    const fill = attrs.match(/fill="([^"]*)"/)[1];
    const m = inner.match(/^(.*) <tspan fill-opacity="([\d.]+)">([^<]*)<\/tspan>$/);
    const calls = [{ text: m ? m[1] : inner, rgba: hexRgba(fill) }];
    if (m) calls.push({ text: m[3], rgba: hexRgba(fill, Math.round(Number(m[2]) * 255)) });
    out[x === "3" ? 1 : 2] = calls;
  }
  return out;
}

// Which needles are drawn, and at what angle. Rendered in a colour nothing
// else uses: on the rose each bar is a head shaft then a tail shaft, pointer
// 1 has one bar and pointer 2 two, so the line count decodes to the pair
// uniquely, and a pointer's first line (its head shaft, inner end to outer)
// gives its on-screen angle, deg clockwise from the lubber.
const NEEDLE_C = "#123456";
function needles(options, state) {
  const svg = render({ ...options, bearing_color: NEEDLE_C }, state);
  const lines = [...svg.matchAll(new RegExp(`<line x1="([-\\d.e]+)" y1="([-\\d.e]+)" x2="([-\\d.e]+)" y2="([-\\d.e]+)" stroke="${NEEDLE_C}"[^>]*stroke-linecap="round"`, "g"))]
    .map((m) => m.slice(1, 5).map(Number));
  const decode = { 0: [false, false], 2: [true, false], 4: [false, true], 6: [true, true] };
  assert.ok(lines.length in decode, `unexpected needle line count ${lines.length}`);
  const vis = decode[lines.length];
  const angle = ([x1, y1, x2, y2]) => ((Math.atan2(x2 - x1, -(y2 - y1)) * 180 / Math.PI) % 360 + 360) % 360;
  return [vis[0] ? angle(lines[0]) : null, vis[1] ? angle(lines[vis[0] ? 2 : 0]) : null].map((a, i) => ({ vis: vis[i], angle: a }));
}

test("the fixture covers every state, source pair and layout", () => {
  assert.equal(ORACLE.cases.length, 4 * 4 * 2 * 10);
  for (const c of ORACLE.cases) {
    for (const n of ["1", "2"]) {
      const want = c.options[`bearing${n}_source`] === "adf1" ? 4 : Number(n) - 1;
      assert.equal(c.pointers[n].src, want, "the tap wrote the pointer's source to BRGnSRC");
    }
  }
});

for (const c of ORACLE.cases) {
  const name = `${c.state} ${c.options.bearing1_source}/${c.options.bearing2_source} `
    + `${c.options.readout_layout} ${c.options.orientation}${c.options.navaid_db_path ? " +navaids" : ""}`;
  test(`${name}: corner labels and needles match the widget`, () => {
    const got = corners(render(c.options, c.state));
    const vis = needles(c.options, c.state);
    for (const n of [1, 2]) {
      assert.deepEqual(got[n], c.pointers[n].label, `pointer ${n} label`);
      assert.equal(vis[n - 1].vis, c.pointers[n].needle, `pointer ${n} needle`);
      if (c.pointers[n].needle) {
        const d = Math.abs(((vis[n - 1].angle - c.pointers[n].angle) % 360 + 540) % 360 - 180);
        assert.ok(d < 1e-6, `pointer ${n} needle angle ${vis[n - 1].angle} vs widget ${c.pointers[n].angle}`);
      }
    }
  });
}

test("the four states read as the pyEfis evidence does", () => {
  const o = { bearing2_source: "adf1", navaid_db_path: "navaids.sqlite", readout_layout: "corners" };
  const lab = (state) => corners(render(o, state))[2].map((c) => c.text).join(" ");
  assert.equal(lab("on"), "2 ADF 209 HGT");
  assert.equal(lab("nostation"), "2 ADF 400 X");
  assert.equal(lab("ant"), "2 ANT 209 HGT");
  assert.equal(lab("off"), "2 ADF OFF");
  assert.equal(lab("nofreq"), "2 ADF ---");
});

test("the frequency prints whole when whole, else one decimal on the 0.5 kHz step", () => {
  const o = { bearing1_source: "adf1", readout_layout: "corners" };
  const lab = (freq) => corners(buildHSI({ options: { bearing1_enabled: true, ...o } },
    { on: true, adf: { freq } }).outerHTML)[1][0].text;
  assert.equal(lab(209), "1 ADF 209");
  assert.equal(lab(1592.5), "1 ADF 1592.5");
  assert.equal(lab(352.3), "1 ADF 352.5");
  assert.equal(lab(352.2), "1 ADF 352");
});

test("the source option is read as the widget reads it", () => {
  // HSI._bearing_source: case and spaces are ignored, and a value the
  // pointer does not take falls back to its own VOR.
  const lab = (n, src) => corners(render({ [`bearing${n}_source`]: src, readout_layout: "corners" }, "on"))[n][0].text;
  assert.equal(lab(1, " ADF1 "), "1 ADF 209");
  assert.equal(lab(1, "adf2"), "1 VOR1");
  assert.equal(lab(1, "vor2"), "1 VOR1");
  assert.equal(lab(1, undefined), "1 VOR1");
  assert.equal(lab(2, "Adf1"), "2 ADF 209");
  assert.equal(lab(2, "adf2"), "2 VOR2");
  assert.equal(lab(2, "vor1"), "2 VOR2");
});

test("at boot an ADF pointer is Off like any other", () => {
  const svg = buildHSI({ options: { readout_layout: "corners", bearing1_enabled: true, bearing2_enabled: true,
    bearing2_source: "adf1", navaid_db_path: "x" } }).outerHTML;
  assert.deepEqual(Object.values(corners(svg)).map((c) => c.map((d) => d.text)), [["1 OFF"], ["2 OFF"]]);
});
