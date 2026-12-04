// SPDX-License-Identifier: AGPL-3.0-or-later
// Instrument descriptions stored with the design they are used in (INS11).
//
// A described instrument is a `user.*` type drawn from a makerplane.instrument/1
// file (pyEfis docs/instrument_description_spec.md). The editor sends the file
// for every described type a design uses with the save; the Worker checks it
// again with the editor's own validator (public/instrument_draw.js) and stores
// the files beside the panel YAML in R2, as one JSON object {type: text}. The
// served config carries them as a top-level `instrument_descriptions:` block,
// and pyefis-data config-pull writes each to
// <config dir>/instruments/managed_<type>.yaml, where pyEfis (INS9) loads it.
//
// Pure functions, so node:test can load this file directly.

import { validateText } from "../public/instrument_draw.js";

export const DESCRIPTIONS_BLOCK = "instrument_descriptions";

// The colour token names the validator's B1 check accepts. The editor's
// COLOR_TOKENS, which test/color_tokens_twin.test.mjs pins to pyEfis; this
// list is pinned to that one by test/instrument_descriptions.test.mjs.
export const COLOR_TOKEN_NAMES = [
  "surface.base", "surface.raised", "ink.primary", "ink.secondary", "ink.muted",
  "line.border", "line.major", "line.minor", "line.fine", "accent",
  "state.valid", "state.caution", "state.warning", "nav.course", "nav.reference",
  "nav.ownship", "map.road", "map.water", "map.terrain",
];

// The R2 key of the descriptions stored with a saved panel version.
export const descriptionsKey = (yamlKey: string) =>
  yamlKey.replace(/\.yaml$/, "") + ".instruments.json";

// Every user.* type a design uses, at any depth (a tab_section's tabs too).
// The same walk as the editor's describedTypesIn.
export function describedTypesIn(doc: unknown): string[] {
  const out = new Set<string>();
  const walk = (v: unknown) => {
    if (Array.isArray(v)) v.forEach(walk);
    else if (v && typeof v === "object") {
      const t = (v as { type?: unknown }).type;
      if (typeof t === "string" && t.startsWith("user.")) out.add(t);
      Object.values(v).forEach(walk);
    }
  };
  walk(doc);
  return [...out].sort();
}

export interface Refusal { rule: string; path: string; message: string }

export type DescriptionsCheck =
  | { ok: true; stored: Record<string, string> }
  | { ok: false; status: 400 | 422; error: string; type?: string; missing?: string[]; refusals?: Refusal[] };

// Check the descriptions sent with a save against the design they came with.
// `given` is the request's `instruments` ({type: text}, or undefined). Every
// user.* type the design uses needs a file, and every file must pass the same
// validator the editor ran, for the type it is sent under. Files the design
// does not use are dropped, not stored. `yamlDoc` is the parsed panel YAML.
export function checkDescriptions(
  yamlDoc: unknown,
  given: unknown,
  opts: { jsyaml: unknown; schema: unknown; shippedTypes: string[] },
): DescriptionsCheck {
  if (given !== undefined && (given === null || typeof given !== "object" || Array.isArray(given)
      || !Object.values(given).every((t) => typeof t === "string")))
    return { ok: false, status: 400, error: "instruments must map each user.* type to its description file" };
  const files = (given || {}) as Record<string, string>;
  const used = describedTypesIn(yamlDoc);
  const missing = used.filter((t) => !Object.hasOwn(files, t));
  if (missing.length)
    return { ok: false, status: 422, missing,
      error: `no description file for ${missing.join(", ")}; add the file or remove the instrument` };
  const stored: Record<string, string> = {};
  for (const type of used) {
    const { doc, refusals } = validateText(files[type], {
      jsyaml: opts.jsyaml, schema: opts.schema, tokens: COLOR_TOKEN_NAMES, shippedTypes: opts.shippedTypes });
    if (refusals.length)
      return { ok: false, status: 422, type, refusals,
        error: `${type} refused: ${refusals[0].rule} ${refusals[0].path || "(file)"}: ${refusals[0].message}` };
    if ((doc as { type?: unknown }).type !== type)
      return { ok: false, status: 422, type,
        error: `the file sent for ${type} describes ${String((doc as { type?: unknown }).type)}` };
    stored[type] = files[type];
  }
  return { ok: true, stored };
}

// The stored descriptions as read back from R2: {type: text}, or {} when the
// object is absent or not that shape. Never throws.
export function parseStoredDescriptions(json: string | null): Record<string, string> {
  if (!json) return {};
  try {
    const v = JSON.parse(json);
    if (!v || typeof v !== "object" || Array.isArray(v)) return {};
    return Object.fromEntries(Object.entries(v).filter(
      ([k, t]) => /^user\.[a-z0-9_]+$/.test(k) && typeof t === "string")) as Record<string, string>;
  } catch { return {}; }
}

function base64(text: string): string {
  const bytes = new TextEncoder().encode(text);
  let bin = "";
  for (let i = 0; i < bytes.length; i += 0x8000)
    bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(bin);
}

export async function sha256Hex(text: string): Promise<string> {
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(buf), (b) => b.toString(16).padStart(2, "0")).join("");
}

// The served block: each file as base64 of its UTF-8 bytes with their
// sha256, so it reaches the device byte for byte whatever characters it
// holds (a YAML scalar would have to survive two parsers' rules). Sorted by
// type. "" when there are none.
export async function descriptionsBlock(files: Record<string, string>): Promise<string> {
  const types = Object.keys(files).sort();
  if (!types.length) return "";
  let out = "# Instrument descriptions this panel uses; pyefis-data config-pull writes\n"
    + "# each to instruments/managed_<type>.yaml, where pyEfis loads it.\n"
    + `${DESCRIPTIONS_BLOCK}:\n`;
  for (const t of types)
    out += `  ${t}:\n    sha256: "${await sha256Hex(files[t])}"\n    base64: "${base64(files[t])}"\n`;
  return out;
}
