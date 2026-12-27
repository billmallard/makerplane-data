#!/usr/bin/env node
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// INS15: a converted face round-trips. Every accepted case of the converter
// corpus (test/svg_art/manifest.json), the public-domain faces included, is
// converted, put into a description (svg_art.js withArt), and then:
//   - validated by the configurator's validator (instrument_draw.js);
//   - evaluated in the live and failed states, each display list valid
//     against the display-list schema, the art ops first and all of them,
//     and the pointer gone on fail (spec section 6: the art is unchanged);
// and with --out DIR each description is written as DIR/<case>.yaml, which
// CI then hands to pyEfis dev's own validator (the format's authority,
// spec section 9):
//
//   node tools/svg_art_roundtrip.mjs [--out DIR]
//   PYTHONPATH=<pyEfis>/src python -m pyefis.editor.instrument_description \
//     --shipped-types-from DIR/shipped.json DIR/*.yaml
//
// Exit 0 when every case passes, 1 otherwise.

import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { join, dirname, basename } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import jsyaml from "js-yaml";
import { DOMParser } from "@xmldom/xmldom";
import * as draw from "../public/instrument_draw.js";
import { convertSvg, withArt } from "../public/svg_art.js";

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, "..");
const CORPUS = join(ROOT, "test", "svg_art");
const readJson = (p) => JSON.parse(readFileSync(p, "utf8"));

// xmldom stands in for the browser's DOMParser; a parse error is an error.
export const parseXml = (text) => new DOMParser({
  onError: (level, message) => { if (level !== "warning") throw new Error(message); },
}).parseFromString(text, "image/svg+xml");

// A description of our own around the art: the art's canvas, a pointer at
// its centre, the live parts drawn over the face.
export function descriptionFor(name, canvas) {
  const cx = canvas.width / 2, cy = canvas.height / 2, r = Math.min(cx, cy);
  return `# INS15 round trip: the converter corpus case ${name}, as a builder's upload makes it.
format: makerplane.instrument/1
type: user.svg_art_${name.replace(/[^a-z0-9_]/g, "_")}
label: SVG art ${name}
family: scale_gauge
options:
  - {name: dbkey, kind: fixkey, default: OILP1}
inputs:
  value: {option: dbkey}
canvas: {width: ${canvas.width}, height: ${canvas.height}}
scale:
  input: value
  range: {from: 0, to: 100}
  angle: {start: -135, sweep: 270}
draw:
  - pointer: {pivot: {x: ${cx}, y: ${cy}}, shape: [[-2, ${Math.round(r * 0.1)}], [0, -${Math.round(r * 0.8)}], [2, ${Math.round(r * 0.1)}]], fill: band}
`;
}

export function roundTrip({ parseXml: px = parseXml } = {}) {
  const manifest = readJson(join(CORPUS, "manifest.json"));
  const schema = readJson(join(ROOT, "public", "instrument_description.schema.json"));
  const dlSchema = readJson(join(ROOT, "public", "instrument_display_list.schema.json"));
  const tokens = readJson(join(ROOT, "test", "fixtures", "color_tokens_pyefis.json")).tokens;
  const out = [];
  for (const c of manifest.cases.filter((x) => x.expect === "accept")) {
    const name = basename(c.svg, ".svg");
    const problems = [];
    const conv = convertSvg(readFileSync(join(CORPUS, c.svg)), { parseXml: px, name: basename(c.svg) });
    if (!conv.ok) { out.push({ name, problems: [`refused: ${JSON.stringify(conv.refusals)}`] }); continue; }
    const text = withArt(descriptionFor(name, conv.canvas), conv.art, jsyaml);
    const { doc, refusals } = draw.validateText(text, {
      jsyaml, schema, tokens: tokens.map((t) => t.name), shippedTypes: ["airspeed_dial", "altimeter_dial"] });
    problems.push(...refusals.map(draw.refusalText));
    if (doc) {
      for (const state of ["live", "failed"]) {
        const list = draw.evaluate(doc, {
          span: [300, 300], tokens,
          state: { value: draw.previewState(state, 50, { Min: 0, Max: 100 }) },
        });
        problems.push(...draw.validateDisplayList(list, dlSchema).map((e) => `${state}: ${e}`));
        const n = conv.art.draw.length;
        const fromArt = list.ops.map((o) => Object.values(o)[0].from.startsWith("art["));
        if (fromArt.slice(0, n).some((x) => !x) || fromArt.slice(n).some((x) => x))
          problems.push(`${state}: the ${n} art ops are not all first`);
        const pointer = list.ops.some((o) => Object.values(o)[0].from === "draw[0]");
        if (pointer !== (state === "live")) problems.push(`${state}: the pointer is ${pointer ? "drawn" : "missing"}`);
      }
    }
    out.push({ name, text, problems });
  }
  return out;
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  const i = process.argv.indexOf("--out");
  const dir = i > 0 ? process.argv[i + 1] : null;
  const results = roundTrip();
  if (dir) {
    mkdirSync(dir, { recursive: true });
    // B9 only refuses a user. type that shadows a shipped one; these are all
    // user.svg_art_*, so no shipped name can matter.
    writeFileSync(join(dir, "shipped.json"), JSON.stringify({ instruments: {} }));
  }
  let bad = 0;
  for (const r of results) {
    if (dir && r.text) writeFileSync(join(dir, `${r.name}.yaml`), r.text);
    console.log(`${r.problems.length ? "FAIL" : "ok  "} ${r.name}${r.problems.length ? "\n  " + r.problems.join("\n  ") : ""}`);
    if (r.problems.length) bad++;
  }
  console.log(`${results.length - bad} of ${results.length} round-trip`);
  process.exit(bad ? 1 : 0);
}
