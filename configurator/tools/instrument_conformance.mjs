#!/usr/bin/env node
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// INS10: run the configurator's instrument-description interpreter
// (public/instrument_draw.js) against a pyEfis checkout's conformance corpus
// (conformance/instrument_description/, INS8 and INS9). Both CIs run it:
// makerplane-data's against pyEfis dev, and pyEfis's against this file on
// makerplane-data dev (the twin check's checkout: main lags dev), so the side
// that lags goes red.
//
//   node tools/instrument_conformance.mjs <pyEfis root> [--shipped-types-from schema.json] [--json]
//
// Checks, each a failure on its own:
//   - the schema copies beside instrument_draw.js equal pyEfis's;
//   - every description is accepted, or refused under exactly the rule its
//     manifest entry names;
//   - every display-list sample is accepted or refused as listed;
//   - every evaluation case (INS9's `cases`) evaluates to its expected display
//     list, numbers within TOLERANCE, everything else exactly.
// Exit 0 when all pass, 1 on any failure, 2 when the check cannot run.

import { readFileSync, existsSync, readdirSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import jsyaml from "js-yaml";
import * as draw from "../public/instrument_draw.js";

const HERE = dirname(fileURLToPath(import.meta.url));
const PUBLIC = join(HERE, "..", "public");
const CORPUS = join("conformance", "instrument_description");
const SCHEMAS = {
  description: "instrument_description.schema.json",
  displayList: "instrument_display_list.schema.json",
};
// Display lists round coordinates to 0.01 px (spec section 7). Two correct
// roundings of the same value differ by at most one step.
export const TOLERANCE = 0.011;

const readJson = (p) => JSON.parse(readFileSync(p, "utf8"));

// The colour tokens and built-in values from pyEfis's own color_tokens.py, so
// the check reads the tokens of the same commit as the corpus.
export function tokensFromColorTokensPy(text) {
  const block = text.slice(text.indexOf("TOKENS = {"));
  const out = [];
  for (const m of block.slice(0, block.indexOf("\n}")).matchAll(/^\s*"([a-z][a-z0-9_.]*)":\s*\((?:"(#[0-9a-fA-F]{6})"|None)/gm))
    out.push({ name: m[1], value: m[2] ? m[2].toLowerCase() : null });
  return out;
}

function sameJson(a, b) {
  return JSON.stringify(a) === JSON.stringify(b);
}

// Where two display lists differ, or null. Numbers within TOLERANCE.
export function diffDisplayList(got, want, path = "") {
  if (typeof want === "number" && typeof got === "number")
    return Math.abs(got - want) <= TOLERANCE ? null : `${path}: ${got} != ${want}`;
  if (Array.isArray(want)) {
    if (!Array.isArray(got)) return `${path}: not a list`;
    if (got.length !== want.length) return `${path}: ${got.length} items, expected ${want.length}`;
    for (let i = 0; i < want.length; i++) {
      const d = diffDisplayList(got[i], want[i], `${path}[${i}]`);
      if (d) return d;
    }
    return null;
  }
  if (want && typeof want === "object") {
    if (!got || typeof got !== "object" || Array.isArray(got)) return `${path}: not a mapping`;
    const keys = new Set([...Object.keys(want), ...Object.keys(got)]);
    for (const k of keys) {
      if (!(k in got)) return `${path}.${k}: missing`;
      if (!(k in want)) return `${path}.${k}: unexpected`;
      const d = diffDisplayList(got[k], want[k], `${path}.${k}`);
      if (d) return d;
    }
    return null;
  }
  return got === want ? null : `${path}: ${JSON.stringify(got)} != ${JSON.stringify(want)}`;
}

// The evaluation cases (INS9's, `makerplane.conformance_case/1`): a manifest
// `cases` list of {file, why}; each file holds {description, span,
// font_family, theme, options, state, expect}, `description` relative to the
// corpus. Anything else is a failure,
// so a format change shows up red here rather than as zero cases.
function readCase(corpus, entry) {
  const c = readJson(join(corpus, entry.file));
  if (c.format !== "makerplane.conformance_case/1") throw new Error(`${entry.file}: format ${JSON.stringify(c.format)} (case format changed?)`);
  for (const k of ["description", "span", "state", "expect"])
    if (!(k in c)) throw new Error(`${entry.file}: no '${k}' (case format changed?)`);
  return c;
}

export function runConformance(root, opts = {}) {
  const corpus = join(root, CORPUS);
  const manifestPath = join(corpus, "manifest.json");
  if (!existsSync(manifestPath)) throw new Error(`no corpus at ${corpus}`);
  const manifest = readJson(manifestPath);
  const failures = [];
  const counts = { schemas: 0, descriptions: 0, display_lists: 0, cases: 0 };

  const schemas = {};
  for (const [k, file] of Object.entries(SCHEMAS)) {
    const theirs = readJson(join(root, "src", "pyefis", "editor", file));
    schemas[k] = readJson(join(PUBLIC, file));
    counts.schemas++;
    if (!sameJson(schemas[k], theirs))
      failures.push(`schema: configurator/public/${file} differs from pyEfis's; copy it over`);
  }

  const tokensPy = join(root, "src", "pyefis", "screens", "color_tokens.py");
  const tokens = opts.tokens || (existsSync(tokensPy)
    ? tokensFromColorTokensPy(readFileSync(tokensPy, "utf8"))
    : readJson(join(HERE, "..", "test", "fixtures", "color_tokens_pyefis.json")).tokens);
  const shippedTypes = opts.shippedTypes
    || Object.keys(readJson(opts.shippedTypesFrom || join(HERE, "..", "test", "fixtures", "schema_pyefis_dev.json")).instruments);
  const vopts = { jsyaml, schema: schemas.description, tokens: tokens.map((t) => t.name), shippedTypes };

  const listed = new Set();
  for (const entry of manifest.descriptions || []) {
    counts.descriptions++;
    listed.add(entry.file);
    const { doc, refusals } = draw.validateText(readFileSync(join(corpus, entry.file)), vopts);
    const rules = [...new Set(refusals.map((r) => r.rule))];
    const ok = entry.expect === "valid" ? rules.length === 0 : rules.length === 1 && rules[0] === entry.expect;
    if (!ok)
      failures.push(`description ${entry.file}: expected ${entry.expect}, got ${rules.length ? refusals.map(draw.refusalText).join("; ") : "valid"}`);
    // B5's drawing cost is a number-for-number contract (pyEfis INS19, INS20):
    // the manifest carries pyEfis's figures for every description that parses.
    if (entry.cost) {
      const got = doc ? draw.drawingCost(doc) : null;
      if (!got || ["frame", "static", "art"].some((k) => !(Math.abs(got[k] - entry.cost[k]) <= 1e-9)))
        failures.push(`description ${entry.file}: drawing cost ${JSON.stringify(got)}, pyEfis ${JSON.stringify(entry.cost)}`);
    }
  }
  for (const dir of ["valid", "invalid"])
    for (const f of existsSync(join(corpus, dir)) ? readdirSync(join(corpus, dir)) : [])
      if (!listed.has(`${dir}/${f}`)) failures.push(`description ${dir}/${f}: not in the manifest`);

  for (const entry of manifest.display_lists || []) {
    counts.display_lists++;
    const errs = draw.validateDisplayList(readJson(join(corpus, entry.file)), schemas.displayList);
    if ((entry.expect === "valid") !== (errs.length === 0))
      failures.push(`display list ${entry.file}: expected ${entry.expect}, got ${errs.length ? errs.join("; ") : "valid"}`);
  }

  for (const entry of manifest.cases || []) {
    counts.cases++;
    try {
      const c = readCase(corpus, entry);
      const { doc, refusals } = draw.validateText(readFileSync(join(corpus, c.description)), vopts);
      if (refusals.length) { failures.push(`case ${entry.file}: its description is refused: ${refusals.map(draw.refusalText).join("; ")}`); continue; }
      const got = draw.evaluate(doc, { options: c.options || {}, state: c.state, span: c.span, font: c.font_family, theme: c.theme, tokens });
      const schemaErrs = draw.validateDisplayList(got, schemas.displayList);
      if (schemaErrs.length) failures.push(`case ${entry.file}: output breaks the display-list schema: ${schemaErrs[0]}`);
      const d = diffDisplayList(got, c.expect);
      if (d) failures.push(`case ${entry.file}: ${d}`);
    } catch (e) {
      failures.push(`case ${entry.file}: ${e.message}`);
    }
  }
  if (!manifest.cases && existsSync(join(corpus, "cases")))
    failures.push("cases/ exists but the manifest lists no cases (case format changed?)");

  return { failures, counts };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const args = process.argv.slice(2);
  const json = args.includes("--json");
  const at = args.indexOf("--shipped-types-from");
  const shippedTypesFrom = at >= 0 ? args[at + 1] : undefined;
  const root = args.find((a, i) => !a.startsWith("--") && args[i - 1] !== "--shipped-types-from");
  if (!root) { console.error("usage: instrument_conformance.mjs <pyEfis root> [--shipped-types-from schema.json] [--json]"); process.exit(2); }
  let result;
  try { result = runConformance(root, { shippedTypesFrom }); }
  catch (e) { console.error(`error: ${e.message}`); process.exit(2); }
  if (json) console.log(JSON.stringify(result));
  else {
    for (const f of result.failures) console.log(`FAIL ${f}`);
    const c = result.counts;
    console.log(`${result.failures.length ? "FAILED" : "OK"}: ${c.schemas} schemas, ${c.descriptions} descriptions, ${c.display_lists} display lists, ${c.cases} evaluation cases`);
  }
  process.exit(result.failures.length ? 1 : 0);
}
