// SPDX-License-Identifier: AGPL-3.0-or-later
//
// INS15: the Panel Editor's side of face art. The REAL editor.html functions
// (test/support/extract.mjs) run against the real public/svg_art.js and
// public/instrument_draw.js: an SVG is converted into the described type's
// file, or refused naming the rule and the element with nothing changed; the
// upload is not offered on the production tier until a released pyEfis draws
// art; the message names that release.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import jsyaml from "js-yaml";
import * as mod from "../public/instrument_draw.js";
import * as art from "../public/svg_art.js";
import { parseXml } from "../tools/svg_art_roundtrip.mjs";
import { editorSource, extractFunction, extractConst } from "./support/extract.mjs";

const readJson = (rel) => JSON.parse(readFileSync(new URL(rel, import.meta.url), "utf8"));
const SCHEMA = readJson("../public/instrument_description.schema.json");
const TOKENS = readJson("./fixtures/color_tokens_pyefis.json").tokens.map((t) => [t.name, t.value, t.description]);
const face = (name) => readFileSync(new URL(`./svg_art/${name}`, import.meta.url));

const src = editorSource();
const consts = ["ART_MIN_PYEFIS", "ART_PROD_HOST"].map((c) => extractConst(src, c));
const body = ["addDescription", "artUploadOffered", "artReleaseNote", "prepareArt", "artReportLines"]
  .map((f) => extractFunction(src, f)).join("\n\n");

function editor(minRelease) {
  const state = {
    schema: { instruments: { arc_gauge: { label: "Arc Gauge" } } },
    shippedTypes: ["arc_gauge"], described: {},
    instrumentDraw: { mod, schema: SCHEMA },
    // The browser's DOMParser is xmldom here.
    svgArt: { ...art, convertSvg: (b, o) => art.convertSvg(b, { ...o, parseXml }) },
  };
  const head = minRelease === undefined ? consts.join("\n")
    : consts.join("\n").replace("const ART_MIN_PYEFIS = null;", `const ART_MIN_PYEFIS = ${JSON.stringify(minRelease)};`);
  const fn = new Function("state", "COLOR_TOKENS", "window", "TextDecoder",
    `${head}\n${body}\nreturn { addDescription, artUploadOffered, artReleaseNote, prepareArt, artReportLines, ART_MIN_PYEFIS };`);
  return { ...fn(state, TOKENS, { jsyaml }, TextDecoder), state };
}

const DIAL = `# A test dial (our own work).
format: makerplane.instrument/1
type: user.art_test_dial
label: Art test dial
family: scale_gauge
options:
  - {name: dbkey, kind: fixkey, default: OILP1}
inputs:
  value: {option: dbkey}
canvas: {width: 200, height: 200}
scale:
  input: value
  range: {from: 0, to: 100}
  angle: {start: -135, sweep: 270}
draw:
  - pointer: {pivot: {x: 100, y: 100}, shape: [[-3, 10], [0, -80], [3, 10]], fill: band}
`;

test("no released pyEfis draws art yet: the upload is kept off the production tier", () => {
  const e = editor();
  assert.equal(e.ART_MIN_PYEFIS, null);
  assert.equal(e.artUploadOffered("pyefis.aerocommons.org"), false);
  for (const host of ["pyefis-dev.aerocommons.org", "pyefis-qa.aerocommons.org", "localhost"])
    assert.equal(e.artUploadOffered(host), true, host);
  assert.match(e.artReleaseNote(), /INVALID INSTRUMENT in place of this gauge/);
  assert.match(e.artReleaseNote(), /none is released yet/);
});

test("once the release is named, every tier offers it and the message names the release", () => {
  const e = editor("2.3.0");
  assert.equal(e.artUploadOffered("pyefis.aerocommons.org"), true);
  assert.match(e.artReleaseNote(), /pyEfis 2\.3\.0 or later/);
});

test("a refused SVG names its rule and element, and the description is unchanged", () => {
  const e = editor();
  assert.deepEqual(e.addDescription(DIAL), []);
  const before = e.state.described["user.art_test_dial"].text;
  const r = e.prepareArt("user.art_test_dial", face("faces/badseed_altimeter.svg"), "Altimeter.svg", "0".repeat(64));
  assert.deepEqual(r.refusals.map((x) => [x.rule, x.element]), [
    ["B6", '<path id="path2594">'], ["B6", '<path id="path1971">'], ["B6", '<path id="rect6449">']]);
  assert.equal(r.text, undefined);
  assert.equal(e.state.described["user.art_test_dial"].text, before);
});

test("an accepted face becomes the description's art, scaled into its canvas; only the art is kept", () => {
  const e = editor();
  e.addDescription(DIAL);
  const r = e.prepareArt("user.art_test_dial", face("faces/badseed_altimeter_b6_removed.svg"), "Altimeter.svg", "a".repeat(64));
  assert.equal(r.refusals, undefined, JSON.stringify(r.refusals));
  assert.ok(r.text.startsWith(DIAL), "the builder's file is kept as written");
  assert.equal(r.doc.art.draw.length, 63);
  assert.deepEqual(r.doc.art.source, { name: "Altimeter.svg", sha256: "a".repeat(64), converter: "makerplane.svg_art/1" });
  assert.ok(!/[<&]/.test(r.text), "no markup in the saved file");
  // Nothing is registered until the builder chooses Use this art.
  assert.equal(e.state.described["user.art_test_dial"].doc.art, undefined);
  assert.deepEqual(e.addDescription(r.text), []);
  assert.equal(e.state.described["user.art_test_dial"].doc.art.draw.length, 63);
  const lines = e.artReportLines(r.report, r.doc.canvas);
  assert.equal(lines[0], "63 elements, 335 path points, 0 gradients, 24 texts.");
  assert.match(lines[1], /^The face's 393\.94 x 387\.88 canvas is scaled by 0\.50769 into the instrument's 200 x 200, centred\.$/);
  assert.match(lines[2], /^Arial: drawn in the instrument's font \(16 texts, <tspan id="tspan2895">, .*, \.\.\.\)\.$/);
  assert.match(lines[3], /^Nimbus Sans L: drawn in the instrument's font \(8 texts/);
});

test("a face that would push the file past its limits is refused by the description's own check", () => {
  const e = editor();
  e.addDescription(DIAL);
  // 1025 circles: the converter refuses past 1024 art elements (B5).
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">${'<circle cx="1" cy="1" r="1" fill="#000000"/>'.repeat(1025)}</svg>`;
  const r = e.prepareArt("user.art_test_dial", new TextEncoder().encode(svg), "many.svg", "0".repeat(64));
  assert.deepEqual([...new Set(r.refusals.map((x) => x.rule))], ["B5"]);
});
