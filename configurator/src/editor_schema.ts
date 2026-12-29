// SPDX-License-Identifier: AGPL-3.0-or-later
// The schema.json this environment serves the editor, and what is read off it:
// the aircraft reference table and the shipped instrument types. The routes
// and the services (configs.ts, profiles.ts) all check against this one read.

import { FALLBACK_REFS, refsFromSchema, type RefTable } from "../public/aircraft_refs.js";
import { optionRefusals } from "../public/panel_rules.js";
import type { Env } from "./types";

// R2 key/prefix composition per environment — see docs/environments.md §3.
// PROD uses the bare prefixes it has always used; DEV/QA nest under an env
// segment. D1 is per-env, so a stored config key already carries the right
// prefix on read — only the write path and the public /assets/* path compose it.
// A missing ENV is treated as prod, so an un-migrated prod deploy is unchanged.
export const isProdEnv = (env?: string) => !env || env === "prod";
export const assetKey = (env: string | undefined, key: string) =>
  isProdEnv(env) ? key : key.replace(/^assets\/editor\//, `assets/editor/${env}/`);

// The schema.json this environment serves the editor, parsed: one read for
// every check made against it. Cached per isolate for SCHEMA_TTL_MS; null when
// it is missing or does not parse.
const SCHEMA_TTL_MS = 60_000;
export type EditorSchema = Parameters<typeof optionRefusals>[1];
let editorSchemaCache: { env: string; at: number; schema: EditorSchema | null } | null = null;

export async function editorSchema(env: Env["Bindings"]): Promise<EditorSchema | null> {
  const now = Date.now();
  const which = env.ENV || "prod";
  if (editorSchemaCache && editorSchemaCache.env === which && now - editorSchemaCache.at < SCHEMA_TTL_MS)
    return editorSchemaCache.schema;
  let schema: EditorSchema | null = null;
  try {
    const obj = await env.CONFIGS.get(assetKey(env.ENV, "assets/editor/schema.json"));
    const parsed = obj ? JSON.parse(await obj.text()) : null;
    if (parsed && typeof parsed.instruments === "object" && parsed.instruments) schema = parsed;
  } catch { schema = null; }
  editorSchemaCache = { env: which, at: now, schema };
  return schema;
}

// The reference table is read off the editor's schema (refsFromSchema), so the
// served config, the download and the preview agree and a new pyEfis type with
// a tank option needs no edit here. A schema that is missing or does not parse
// serves FALLBACK_REFS, which is what was served before (INS4).
export async function schemaRefs(env: Env["Bindings"]): Promise<RefTable> {
  const schema = await editorSchema(env);
  let refs: RefTable | null = null;
  try { if (schema) refs = refsFromSchema(schema); } catch { refs = null; }
  return refs || FALLBACK_REFS;
}

// The shipped instrument type names (the schema's `instruments`), which a
// description's type may not shadow (rule B9). null when the schema cannot be
// read, and then a description is not accepted.
export async function shippedTypes(env: Env["Bindings"]): Promise<string[] | null> {
  const schema = await editorSchema(env);
  return schema ? Object.keys(schema.instruments) : null;
}

export const refSources = (refs: RefTable) => new Set(Object.values(refs).map((r) => r.source));
