// SPDX-License-Identifier: AGPL-3.0-or-later
// A device's saved panel configs, as services (AGCFG1e): get, validate, save,
// activate. Each takes the caller's Principal and makes the ownership and
// right checks itself, so /api (index.ts) and /mcp call the same functions
// and the configs table has one writer. A refusal is {ok: false, status, body}
// for the route to answer with; none of these knows about HTTP otherwise.

import yaml from "js-yaml";

import {
  activateConfigVersion,
  activeAircraftProfile,
  aircraftProfileHistory,
  configFor,
  getDevice,
  insertConfig,
  nextConfigVersion,
  projectDeviceRoles,
  type ConfigPick,
} from "./db";
import { retiredLabels, type RefTable } from "../public/aircraft_refs.js";
import { serveDeviceConfig } from "./device_prefs";
import { servedRoles } from "./device_roles";
import { editorSchema, isProdEnv, refSources, schemaRefs, shippedTypes } from "./editor_schema";
import { checkDescriptions, describedTypesIn, descriptionsKey, parseStoredDescriptions } from "./instrument_descriptions";
import DESCRIPTION_SCHEMA from "../public/instrument_description.schema.json";
import { optionRefusals } from "../public/panel_rules.js";
import { needPerson, needScope, saveActivates } from "./principal";
import type { Env, Principal, Refusal } from "./types";

type Bindings = Env["Bindings"];

export type ConfigRow = NonNullable<Awaited<ReturnType<typeof configFor>>>;

const configPrefix = (env?: string) => (isProdEnv(env) ? "configs" : `configs-${env}`);

const deviceNotFound: Refusal = { ok: false, status: 404, body: { error: "device not found" } };

// Whether a saved document places any instrument, on any screen.
const placesInstruments = (doc: unknown) =>
  Object.values((doc as { screens?: Record<string, unknown> } | null)?.screens || {})
    .some((sc) => Array.isArray((sc as { instruments?: unknown } | null)?.instruments)
      && ((sc as { instruments: unknown[] }).instruments.length > 0));

// The caller's device and the saved version `pick` names (cfg null when there
// is no such version). `pick` null means the caller's version did not parse:
// a 400, after the device is known to be theirs.
export async function getConfig(
  env: Bindings, p: Principal, deviceId: number, pick: ConfigPick | null,
): Promise<{ ok: true; device: Record<string, unknown>; pick: ConfigPick; cfg: ConfigRow | null } | Refusal> {
  const refused = needScope(p, "read");
  if (refused) return refused;
  const device = await getDevice(env.DB, p.userId, deviceId);
  if (!device) return deviceNotFound;
  if (pick === null) return { ok: false, status: 400, body: { error: "version must be a positive integer" } };
  return { ok: true, device, pick, cfg: await configFor(env.DB, Number(device["id"]), pick) };
}

// The instrument descriptions stored with a saved panel version (INS11), {}
// for a version saved without any.
export async function storedDescriptions(env: Bindings, yamlKey: string): Promise<Record<string, string>> {
  const obj = await env.CONFIGS.get(descriptionsKey(yamlKey));
  return parseStoredDescriptions(obj ? await obj.text() : null);
}

// The last label of every id the active profile no longer has, across every
// reference source: what an orphaned gauge keeps as its name.
async function retiredForProject(
  db: D1Database, projectId: number, profile: unknown, refs: RefTable,
): Promise<Record<string, string>> {
  const history = await aircraftProfileHistory(db, projectId);
  const out: Record<string, string> = {};
  for (const source of refSources(refs)) Object.assign(out, retiredLabels(history, source, profile));
  return out;
}

// One saved version of a device's config composed exactly as the device pull
// serves it: references resolved against the project's active profile, the
// preferences, fixgw, roles, profile and descriptions blocks, and the ETag.
// The pull and the download both come here, so they cannot drift. null when
// the version's blob is missing. Not principal-scoped: callers have already
// resolved the device through getConfig or a device token.
export async function composeServed(
  env: Bindings,
  deviceId: number,
  projectId: number,
  cfg: { version: number; yaml_r2_key: string },
): Promise<{ body: string; etag: string } | null> {
  const obj = await env.CONFIGS.get(String(cfg.yaml_r2_key));
  if (!obj) return null;
  const active = await activeAircraftProfile(env.DB, projectId);
  const profile = active ? active.json : null;
  const refs = await schemaRefs(env);
  const roles = servedRoles(await projectDeviceRoles(env.DB, projectId), deviceId);
  return serveDeviceConfig(await obj.text(), String(cfg.version), profile,
    () => retiredForProject(env.DB, projectId, profile, refs), refs, roles,
    await storedDescriptions(env, String(cfg.yaml_r2_key)), active ? active.version : null);
}

// The panel checks a save makes, on a non-empty YAML text: the design's
// options against this environment's schema with the editor's own module
// (BRF65, AGCFG1b), so a write that never went through the editor is refused
// as the editor would refuse it: 422, {errors: [{rule, where, type, option,
// value, allowed, message}]}. A design that places instruments is never
// passed unchecked: with no schema to check it against, it is a 503. Then
// `instruments` ({type: description file}, INS11): each user.* type's file is
// validated with the editor's own validator and refused with its rule id.
// `descriptions` is what a save stores beside the YAML.
async function checkPanel(
  env: Bindings, text: string, instruments: unknown,
): Promise<{ ok: true; descriptions: Record<string, string> } | Refusal> {
  let doc: unknown = null;
  try { doc = yaml.load(text); } catch { doc = null; }
  const schema = await editorSchema(env);
  if (!schema && placesInstruments(doc))
    return { ok: false, status: 503, body: { error: "cannot check the panel now (no editor schema); try again" } };
  const refused = schema ? optionRefusals(doc, schema) : [];
  if (refused.length)
    return { ok: false, status: 422, body: {
      error: refused.slice(0, 4).map((r) => r.message).join("; ")
        + (refused.length > 4 ? `; and ${refused.length - 4} more` : ""),
      errors: refused.map((r) => ({ rule: "BRF65", ...r })) } };
  let descriptions: Record<string, string> = {};
  if (describedTypesIn(doc).length || instruments !== undefined) {
    const shipped = await shippedTypes(env);
    if (!shipped && describedTypesIn(doc).length)
      return { ok: false, status: 503, body: { error: "cannot check instrument descriptions now (no editor schema); try again" } };
    const checked = checkDescriptions(doc, instruments, {
      jsyaml: yaml, schema: DESCRIPTION_SCHEMA, shippedTypes: shipped || [] });
    if (!checked.ok) {
      const { ok: _ok, status, ...err } = checked;
      return { ok: false, status, body: err };
    }
    descriptions = checked.stored;
  }
  return { ok: true, descriptions };
}

const yamlRequired: Refusal = { ok: false, status: 400, body: { error: "yaml required" } };

// Would this panel be accepted by a save? The same checks, nothing stored.
export async function validateConfig(
  env: Bindings, p: Principal, text: unknown, instruments?: unknown,
): Promise<{ ok: true } | Refusal> {
  const refused = needScope(p, "read");
  if (refused) return refused;
  if (typeof text !== "string" || text.length === 0) return yamlRequired;
  const checked = await checkPanel(env, text, instruments);
  return checked.ok ? { ok: true } : checked;
}

// Save a new version of a device's screen config: YAML blob -> R2, row -> D1,
// after the checks checkPanel makes. The descriptions the design uses are
// stored beside the YAML, before the row that makes the version pullable.
// `activate` (saveActivates: by default true for a signed-in person, false
// for anyone else) makes the new version the one the device is served; false
// stores a draft the device never pulls until it is activated.
export async function saveConfig(
  env: Bindings, p: Principal, deviceId: number,
  input: { yaml?: unknown; instruments?: unknown; activate?: unknown },
): Promise<{ ok: true; version: number; active: boolean } | Refusal> {
  const refused = needScope(p, "draft");
  if (refused) return refused;
  const device = await getDevice(env.DB, p.userId, deviceId);
  if (!device) return deviceNotFound;
  if (typeof input.yaml !== "string" || input.yaml.length === 0) return yamlRequired;
  const activate = saveActivates(p, input.activate);
  if (typeof activate !== "boolean") return activate;
  const checked = await checkPanel(env, input.yaml, input.instruments);
  if (!checked.ok) return checked;
  const version = await nextConfigVersion(env.DB, deviceId);
  const key = `${configPrefix(env.ENV)}/${p.userId}/${deviceId}/v${version}.yaml`;
  if (Object.keys(checked.descriptions).length)
    await env.CONFIGS.put(descriptionsKey(key), JSON.stringify(checked.descriptions));
  await env.CONFIGS.put(key, input.yaml);
  await insertConfig(env.DB, deviceId, version, key, activate);
  return { ok: true, version, active: activate };
}

// Make a saved version the one the device is served at its next pull. A
// signed-in person's act only; 404 when the device is not theirs or has no
// such version.
export async function activateConfig(
  env: Bindings, p: Principal, deviceId: number, version: number,
): Promise<{ ok: true; active_version: number } | Refusal> {
  const refused = needPerson(p);
  if (refused) return refused;
  return (await activateConfigVersion(env.DB, p.userId, deviceId, version))
    ? { ok: true, active_version: version }
    : { ok: false, status: 404, body: { error: "not found" } };
}
