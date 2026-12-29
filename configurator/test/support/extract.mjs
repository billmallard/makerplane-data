// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// Shared "extract a real function out of editor.html by brace matching"
// helper -- used by tools/twin_proto.mjs (screenshotting one instrument twin)
// and test/*.test.mjs (round-tripping the save/load logic). The point, both
// places: run the ACTUAL editor.html source, not a reimplementation that can
// drift from it silently.

import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import * as panelRules from "../../public/panel_rules.js";

const HERE = dirname(fileURLToPath(import.meta.url));
export const EDITOR_PATH = resolve(HERE, "..", "..", "public", "editor.html");

// editor.html binds its top-level `panelRules` to public/panel_rules.js at
// boot (AGCFG1a), and its optionRefusals and describedTypesIn call into it.
// An extracted function reaches that name as a global, so bind it here: a
// test of the editor's save runs the shared module, as the page does.
globalThis.panelRules = panelRules;

export function editorSource() {
  return readFileSync(EDITOR_PATH, "utf8");
}

/** Source text of a top-level `function name(...) { ... }`, by brace matching. */
export function extractFunction(src, name) {
  const start = src.indexOf(`function ${name}(`);
  if (start === -1) throw new Error(`function ${name} not found in editor.html`);
  let depth = 0;
  for (let i = src.indexOf("{", start); i < src.length; i++) {
    if (src[i] === "{") depth++;
    else if (src[i] === "}" && --depth === 0) return src.slice(start, i + 1);
  }
  throw new Error(`unbalanced braces in ${name}`);
}

/** Source text of a top-level `const NAME = <expr>;` one-liner. */
export function extractConst(src, name) {
  const m = src.match(new RegExp(`const ${name} = [^;]+;`));
  if (!m) throw new Error(`const ${name} not found in editor.html`);
  return m[0];
}

/** Source text of the moving map's ND-mode block (consts and functions,
 *  "// --- moving map ND mode" up to mapDevicePx's comment). rangeRingGeom
 *  calls into it, so any test that extracts rangeRingGeom needs it too. */
export function ndModeSource(src) {
  const start = src.indexOf("// --- moving map ND mode");
  const end = src.indexOf("// The map widget's size in device pixels");
  if (start === -1 || end <= start) throw new Error("ND mode block not found in editor.html");
  return src.slice(start, end);
}

/** Source text of the SVS preview block: its consts and helpers, from
 *  "// ---- SVS data-driven preview" through the end of renderSVS(). A new
 *  helper in that block reaches every SVS test without a list to update. */
export function svsSource(src) {
  const start = src.indexOf("// ---- SVS data-driven preview");
  if (start === -1) throw new Error("SVS preview block not found in editor.html");
  const fn = extractFunction(src, "renderSVS");
  const end = src.indexOf(fn, start);
  if (end === -1) throw new Error("renderSVS not inside the SVS preview block");
  return src.slice(start, end + fn.length);
}

/** Source text of CONTROL_HELP, the editor's multi-line table of control
 *  names and tooltips (EDT1), from its line to its closing brace. */
export function controlHelpSource(src) {
  const start = src.indexOf("const CONTROL_HELP = {");
  if (start === -1) throw new Error("CONTROL_HELP not found in editor.html");
  return src.slice(start, src.indexOf("\n};\n", start) + 3);
}

/** What optionField calls to draw one option (DSC3): its help card, its
 *  Reset and their CONTROL_HELP wording. */
export const OPTION_FIELD_FNS = ["helpOn", "labelButton", "optionHelpCard", "optionSet", "optionField"];

/** Source text of optionField with every helper it draws through, so a test
 *  of one option's control runs the field exactly as the panel draws it.
 *  The caller still supplies what a change calls: setOpt, refWrites and the
 *  rest. */
export function optionFieldSource(src) {
  return controlHelpSource(src) + "\n" + extractConst(src, "PYEFIS_WIKI") + "\n"
    + OPTION_FIELD_FNS.map((n) => extractFunction(src, n)).join("\n\n");
}
