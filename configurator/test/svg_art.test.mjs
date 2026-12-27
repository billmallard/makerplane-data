// SPDX-License-Identifier: AGPL-3.0-or-later
// INS15: the SVG converter (public/svg_art.js) against its corpus,
// test/svg_art/manifest.json (pyEfis docs/instrument_art_spec.md section 9).
//
//   INSA-SUB-001  every accepted case converts to its expected art, each
//                 number within 0.01;
//   INSA-SUB-002  every refused case is refused under the rules it names and
//                 no other, naming its elements; and without its check it
//                 is not, so no case passes by accident;
//   INSA-SUB-003  text becomes text in a shipped font or the instrument's,
//                 or the file is refused: never outlines.
//
// The round trip (a converted face in a description, through the validator
// and the evaluator) is tools/svg_art_roundtrip.mjs, run here and in CI,
// where pyEfis dev's own validator then reads the same files.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import jsyaml from "js-yaml";
import * as art from "../public/svg_art.js";
import { roundTrip, parseXml } from "../tools/svg_art_roundtrip.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const CORPUS = join(HERE, "svg_art");
const manifest = JSON.parse(readFileSync(join(CORPUS, "manifest.json"), "utf8"));
const schema = JSON.parse(readFileSync(join(HERE, "..", "public", "instrument_description.schema.json"), "utf8"));

function input(c) {
  if (c.svg) return readFileSync(join(CORPUS, c.svg));
  // A file over 2 MiB is made, not committed: an accepted case padded with
  // a comment.
  const base = readFileSync(join(CORPUS, c.base), "utf8");
  const pad = c.pad_to - Buffer.byteLength(base) - "<!--  -->".length;
  return Buffer.from(base + `<!-- ${"x".repeat(pad)} -->`);
}
const label = (c) => c.svg || `${c.base} padded to ${c.pad_to} bytes`;
const convert = (c, opts = {}) => art.convertSvg(input(c), { parseXml, ...opts });

// Where two values differ, or null: numbers within 0.01, a curve's `d` token
// by token, everything else exactly.
const TOLERANCE = 0.011;
function diff(got, want, path = "") {
  if (typeof want === "number")
    return typeof got === "number" && Math.abs(got - want) <= TOLERANCE ? null : `${path}: ${JSON.stringify(got)} != ${want}`;
  if (typeof want === "string" && path.endsWith(".d")) {
    if (typeof got !== "string") return `${path}: not a string`;
    const g = got.split(" "), w = want.split(" ");
    if (g.length !== w.length) return `${path}: ${g.length} tokens != ${w.length}\n  got  ${got.slice(0, 200)}\n  want ${want.slice(0, 200)}`;
    for (let i = 0; i < w.length; i++) {
      const isNum = /^-?\d/.test(w[i]);
      if (isNum ? Math.abs(Number(g[i]) - Number(w[i])) > TOLERANCE : g[i] !== w[i])
        return `${path} token ${i}: ${g[i]} != ${w[i]}\n  got  ${got.slice(0, 200)}\n  want ${want.slice(0, 200)}`;
    }
    return null;
  }
  if (Array.isArray(want)) {
    if (!Array.isArray(got)) return `${path}: not a list`;
    if (got.length !== want.length) return `${path}: ${got.length} items != ${want.length}`;
    for (let i = 0; i < want.length; i++) { const d = diff(got[i], want[i], `${path}[${i}]`); if (d) return d; }
    return null;
  }
  if (want && typeof want === "object") {
    if (!got || typeof got !== "object") return `${path}: not an object`;
    const keys = new Set([...Object.keys(got), ...Object.keys(want)]);
    for (const k of keys) {
      if (!(k in want)) return `${path}.${k}: unexpected ${JSON.stringify(got[k])}`;
      if (!(k in got)) return `${path}.${k}: missing`;
      const d = diff(got[k], want[k], `${path}.${k}`);
      if (d) return d;
    }
    return null;
  }
  return got === want ? null : `${path}: ${JSON.stringify(got)} != ${JSON.stringify(want)}`;
}

const accepted = manifest.cases.filter((c) => c.expect === "accept");
const refused = manifest.cases.filter((c) => c.expect === "refuse");

test("the corpus has both kinds of case, and the two public-domain faces", () => {
  assert.ok(accepted.length >= 10 && refused.length >= 40, `${accepted.length} accepted, ${refused.length} refused`);
  for (const face of ["faces/badseed_altimeter.svg", "faces/bsayusd_three_pointer_altimeter.svg"])
    assert.ok(manifest.cases.some((c) => c.svg === face), face);
});

for (const c of accepted) {
  test(`INSA-SUB-001 accepted: ${c.svg} (${c.row})`, () => {
    const want = JSON.parse(readFileSync(join(CORPUS, c.art), "utf8"));
    const got = convert(c);
    assert.deepEqual(got.refusals, [], "refused");
    assert.equal(got.ok, true);
    assert.equal(diff(got.canvas, want.canvas, "canvas"), null);
    assert.equal(diff(got.art, want.art, "art"), null);
    // INSA-SUB-003: every substitution reported, every run of text a text.
    assert.deepEqual(got.report.substitutions.map(({ from, to, count }) => ({ from, to, count })), want.substitutions);
    assert.equal(got.report.counts.texts, want.texts);
    assert.equal(got.art.draw.filter((e) => "text" in e).length, want.texts);
    assert.equal(got.report.reminder, art.REMINDER);
  });
}

for (const c of refused) {
  test(`INSA-SUB-002 refused: ${label(c)} (${c.row})`, () => {
    const got = convert(c);
    assert.equal(got.ok, false, "accepted");
    assert.equal(got.art, undefined, "a refused file converts to nothing");
    assert.deepEqual([...new Set(got.refusals.map((r) => r.rule))].sort(), [...c.rules].sort(),
      got.refusals.map((r) => `${r.rule} ${r.element}: ${r.message}`).join("\n"));
    for (const r of got.refusals) {
      assert.ok(c.checks.includes(r.check), `refused by ${r.check}, not one of ${c.checks}: ${r.message}`);
      assert.equal(r.rule, art.CHECKS[r.check]);
      assert.ok(r.message && r.element, "names its element and why");
    }
    for (const el of c.elements)
      assert.ok(got.refusals.some((r) => r.element === el), `${el} not named: ${got.refusals.map((r) => r.element)}`);
  });

  // Each refusal case fails before its check exists: with the case's checks
  // off, the converter no longer refuses it as the corpus says.
  test(`refused without its check is not refused as listed: ${label(c)}`, () => {
    const got = convert(c, { skip: c.checks });
    const asListed = c.elements.every((el) => got.refusals.some((r) => r.element === el && c.rules.includes(r.rule)));
    assert.equal(asListed && !got.ok, false, `still refused with ${c.checks} off: ${JSON.stringify(got.refusals)}`);
  });
}

test("every check is held by a refused case", () => {
  const held = new Set(refused.flatMap((c) => c.checks));
  assert.deepEqual(Object.keys(art.CHECKS).filter((k) => !held.has(k)), []);
});

test("every rule the converter can name is named by a refused case", () => {
  const named = new Set(refused.flatMap((c) => c.rules));
  assert.deepEqual(Object.keys(art.RULES).filter((r) => !named.has(r)), []);
});

test("the shipped fonts are the description schema's font enum", () => {
  assert.deepEqual(art.SHIPPED_FONTS, schema.$defs.font.enum);
});

test("the source is recorded: name, sha256 and converter, never the SVG", () => {
  const c = manifest.cases.find((x) => x.svg === "faces/bsayusd_three_pointer_altimeter.svg");
  const bytes = input(c);
  const sha256 = createHash("sha256").update(bytes).digest("hex");
  const got = art.convertSvg(bytes, { parseXml, name: "3-Pointer <Altimeter>.svg", sha256 });
  assert.deepEqual(got.art.source, { name: "3-Pointer _Altimeter_.svg", sha256, converter: art.CONVERTER });
  const yaml = art.artYaml(got.art);
  assert.ok(!/<|&/.test(yaml), "no markup reaches the description");
  assert.ok(!yaml.includes("sodipodi") && !yaml.includes("inkscape"), "nothing of the source but its numbers");
});

test("the entity check runs on the raw text, before any parser", () => {
  let parsed = false;
  const c = refused.find((x) => x.svg === "refuse/b5_entity.svg");
  const got = art.convertSvg(input(c), { parseXml: (t) => { parsed = true; return parseXml(t); } });
  assert.equal(got.refusals[0].check, "entity");
  assert.equal(parsed, false, "the parser saw the file");
});

test("a target canvas scales the art into it, centred, and the report says so", () => {
  const c = accepted.find((x) => x.svg === "accept/viewbox_origin.svg");
  const got = convert(c, { canvas: { width: 200, height: 200 } });
  // 100 x 50 into 200 x 200: scale 2, centred vertically (50 down).
  assert.deepEqual(got.art.draw, [{ rect: { x: 20, y: 60, w: 60, h: 20, fill: "#336699" } }]);
  assert.deepEqual(got.canvas, { width: 200, height: 200 });
  assert.deepEqual(got.report.scaled, { from: { width: 100, height: 50 }, to: { width: 200, height: 200 }, scale: 2 });
});

// --- writing the art into a description ------------------------------------

const BASE = `# A test description (our own work).
format: makerplane.instrument/1
type: user.svg_art_test
label: SVG art test   # kept as written
family: scale_gauge
options:
  - {name: dbkey, kind: fixkey, default: OILP1}
inputs:
  value: {option: dbkey}
canvas: {width: 100, height: 50}
scale:
  input: value
  range: {from: 0, to: 100}
  angle: {start: -135, sweep: 270}
draw:
  - pointer: {pivot: {x: 50, y: 25}, shape: [[-2, 5], [0, -20], [2, 5]], fill: band}
`;

test("withArt appends the art and keeps the rest as written; again, it replaces it", () => {
  const c = accepted.find((x) => x.svg === "accept/viewbox_origin.svg");
  const first = art.withArt(BASE, convert(c, { name: "a.svg" }).art, jsyaml);
  assert.ok(first.startsWith(BASE), "the builder's text is kept byte for byte");
  assert.ok(first.includes("label: SVG art test   # kept as written"));
  const again = art.withArt(first, convert(accepted.find((x) => x.svg === "accept/size_units.svg")).art, jsyaml);
  assert.equal((again.match(/^art:/gm) || []).length, 1);
  assert.ok(again.includes('"circle"') && !again.includes('"rect"'), "the old art is gone");
  assert.equal(art.withoutArt(again, jsyaml).trimEnd(), BASE.trimEnd());
});

test("withArt refuses to touch a text it cannot place the art in exactly", () => {
  const odd = BASE + "art: {draw: [{circle: {cx: 1, cy: 1, r: 1, fill: '#000000'}}],\n  gradients: {}}\n";
  // The flow block continues on an indented line: the splice is caught by the
  // read-back if it went wrong, or works.
  const c = accepted.find((x) => x.svg === "accept/viewbox_origin.svg");
  const out = art.withArt(odd, convert(c).art, jsyaml);
  assert.equal((out.match(/^art:/gm) || []).length, 1);
  assert.throws(() => art.withArt("format: [", convert(c).art, jsyaml), /does not read/);
});

test("artYaml is read the same by the description's YAML 1.1 reader", () => {
  const c = accepted.find((x) => x.svg === "accept/text.svg");
  const a = convert(c, { name: "on.svg", sha256: "0".repeat(64) }).art;
  const back = jsyaml.load(art.artYaml(a)).art;
  assert.deepEqual(back, a);
});

test("round trip: every accepted case and face, in a description, validates and evaluates live and failed", () => {
  const results = roundTrip({ parseXml });
  assert.ok(results.length >= accepted.length);
  for (const r of results) assert.deepEqual(r.problems, [], r.name);
});
