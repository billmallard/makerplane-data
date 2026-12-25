// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// BINDPANEL1 bench evidence (AER-8922): open a stored panel and Save it
// through the real editor.html functions, as the editor's Open then Save
// does, with the live schema.json. DROP_TYPE=<type> removes every instrument
// of that type first (the no-map panel). Writes the YAML bench_save.mjs PUTs.
//
//   node docs/evidence/bindpanel1-bench/resave.mjs IN.yaml schema.json OUT.yaml
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
const jsyaml = createRequire(new URL("../../../configurator/package.json", import.meta.url))("js-yaml");
import { editorSource, extractFunction } from "../../../configurator/test/support/extract.mjs";
const src = editorSource();
const fns = ["round1", "expandGroups", "coerceNumericOptions", "toScreenInstrument", "toPyefisDoc",
  "panelDatabindings", "currentAdvisory", "serializeDesign", "fromStoredDoc", "optionRefusals"];
const body = fns.map((f) => extractFunction(src, f)).join("\n\n");
const [inPath, schemaPath, outPath] = process.argv.slice(2);
const state = { schema: JSON.parse(readFileSync(schemaPath, "utf8")), groupsById: {},
  layoutAdvisory: await import("../../../configurator/public/layout_advisory.js") };
const api = new Function("state", "window", "jsyaml", "panelRules",
  `${body}\nreturn { fromStoredDoc, serializeDesign, optionRefusals };`)(state, { jsyaml }, jsyaml, globalThis.panelRules);
const parsed = api.fromStoredDoc(jsyaml.load(readFileSync(inPath, "utf8")));
const drop = process.env.DROP_TYPE;
const strip = (insts) => insts.filter((i) => i.type !== drop).map((i) => i.tabs ? { ...i, tabs: i.tabs.map((t) => ({ ...t, instruments: strip(t.instruments || []) })) } : i);
if (drop) for (const sc of parsed.screens) sc.instruments = strip(sc.instruments);
Object.assign(state, { screens: parsed.screens, defaultScreen: parsed.defaultScreen, screen: parsed.screen });
const text = api.serializeDesign();
const refused = api.optionRefusals(jsyaml.load(text));
if (refused.length) throw new Error("save would be refused: " + refused.map((r) => r.message).join("; "));
writeFileSync(outPath, text);
console.log(`wrote ${outPath}: ${text.length} bytes, ${(jsyaml.load(text).databindings || []).length} bindings`);
