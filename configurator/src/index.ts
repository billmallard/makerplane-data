// SPDX-License-Identifier: AGPL-3.0-or-later
// makerplane-configurator: accounts/auth + design-storage API for the pyEfis
// configuration manager. See ../../docs/system_designer.md.

import { Hono, type Context } from "hono";
import yaml from "js-yaml";

import {
  activateAircraftProfileVersion,
  activateConfigVersion,
  activeAircraftProfile,
  aircraftProfileHistory,
  aircraftProfileVersion,
  claimDevice,
  configFor,
  createDevice,
  createProject,
  deleteDevice,
  deleteProject,
  deviceByTokenHash,
  getAircraftProfile,
  getDevice,
  getProject,
  getUser,
  insertConfig,
  listAircraftProfileVersions,
  listDevices,
  listProjects,
  nextConfigVersion,
  projectDeviceRoles,
  saveAircraftProfile,
  setClaimCode,
  setDeviceRoles,
  touchLastPull,
} from "./db";
import { checkAircraftProfilePut } from "./aircraft_profile";
import { orphanedBy } from "./aircraft_refs";
import { FALLBACK_REFS, refItems, refsFromSchema, retiredLabels, type RefTable } from "../public/aircraft_refs.js";
import { benchSession } from "./bench_auth";
import { claimCode, randomToken, sha256B64url } from "./crypto";
import { deviceFixgw, devicePreferences, serveDeviceConfig } from "./device_prefs";
import { effectiveRoles, MAX_NODE, servedRoles } from "./device_roles";
import { emailRequest, emailVerify } from "./email";
import { googleCallback, googleStart } from "./google";
import { checkDescriptions, describedTypesIn, descriptionsKey, parseStoredDescriptions } from "./instrument_descriptions";
import DESCRIPTION_SCHEMA from "../public/instrument_description.schema.json";
import { optionRefusals } from "../public/panel_rules.js";
import { endSession, requireUser } from "./session";
import type { ConfigPick } from "./db";
import type { Env } from "./types";

const PAIR_TTL_SECONDS = 15 * 60;

// R2 key/prefix composition per environment — see docs/environments.md §3.
// PROD uses the bare prefixes it has always used; DEV/QA nest under an env
// segment. D1 is per-env, so a stored config key already carries the right
// prefix on read — only the write path and the public /assets/* path compose it.
// A missing ENV is treated as prod, so an un-migrated prod deploy is unchanged.
const isProdEnv = (env?: string) => !env || env === "prod";
const configPrefix = (env?: string) => (isProdEnv(env) ? "configs" : `configs-${env}`);
const assetKey = (env: string | undefined, key: string) =>
  isProdEnv(env) ? key : key.replace(/^assets\/editor\//, `assets/editor/${env}/`);

const app = new Hono<Env>();

app.get("/healthz", (c) => c.json({ service: "makerplane-configurator", ok: true }));

// ----------------------------------------------------------------------------
// Auth
// ----------------------------------------------------------------------------
app.get("/auth/google/start", googleStart);
app.get("/auth/google/callback", googleCallback);
app.post("/auth/email/request", emailRequest);
app.get("/auth/email/verify", emailVerify);
// Dev only, behind a secret: the bench agent's session (BENCHAUTH1).
app.post("/auth/bench/session", benchSession);
app.post("/auth/logout", (c) => {
  endSession(c);
  return c.json({ ok: true });
});

// ----------------------------------------------------------------------------
// Session-protected API (designs live here as the editor grows)
// ----------------------------------------------------------------------------
app.use("/api/*", requireUser);

app.get("/api/me", async (c) => {
  const user = await getUser(c.env.DB, c.get("userId"));
  if (!user) return c.json({ error: "not found" }, 404);
  return c.json({ user });
});

app.get("/api/projects", async (c) => {
  return c.json({ projects: await listProjects(c.env.DB, c.get("userId")) });
});

app.post("/api/projects", async (c) => {
  const body = await c.req.json<{ name?: string }>().catch(() => ({ name: undefined }));
  const name = body.name?.trim();
  if (!name) return c.json({ error: "name required" }, 400);
  return c.json({ project: await createProject(c.env.DB, c.get("userId"), name) }, 201);
});

app.get("/api/projects/:id", async (c) => {
  const userId = c.get("userId");
  const projectId = Number(c.req.param("id"));
  const project = await getProject(c.env.DB, userId, projectId);
  if (!project) return c.json({ error: "not found" }, 404);
  const devices = (await listDevices(c.env.DB, userId, projectId)) as Record<string, unknown>[];
  // Each device's effective display roles (DSP1), so the dashboard shows the
  // node and the tone switch the device is served.
  const roles = effectiveRoles(await projectDeviceRoles(c.env.DB, projectId));
  return c.json({ project, devices: devices.map((d) => ({ ...d, roles: roles.get(Number(d["id"])) })) });
});

// --- aircraft parameter profile (docs/canfix_configurator.md Phase A) ------

// The active profile, or with ?version=N any saved one (a draft), so the
// aircraft page can open and diff it (AGCFG1d).
app.get("/api/projects/:id/aircraft", async (c) => {
  const q = c.req.query("version");
  if (q !== undefined) {
    if (!/^[1-9][0-9]*$/.test(q)) return c.json({ error: "version must be a positive integer" }, 400);
    const json = await aircraftProfileVersion(
      c.env.DB, c.get("userId"), Number(c.req.param("id")), Number(q));
    if (json === null) return c.json({ error: "not found" }, 404);
    return c.json({ version: Number(q), profile: JSON.parse(json) });
  }
  const row = await getAircraftProfile(
    c.env.DB, c.get("userId"), Number(c.req.param("id")));
  if (!row) return c.json({ profile: null });
  return c.json({
    version: row.version,
    created_at: row.created_at,
    profile: JSON.parse(String(row.json)),
  });
});

// `activate` (default true for a signed-in person, AGCFG1c): false stores the
// version as a draft, and the active profile every device is served with stays.
app.put("/api/projects/:id/aircraft", async (c) => {
  const body = await c.req.json<unknown>().catch(() => ({}));
  const checked = checkAircraftProfilePut(body);
  if (!checked.ok)
    return c.json({ error: checked.error, errors: checked.errors }, checked.status);
  const activate = activateFlag(body);
  if (activate === null) return c.json({ error: "activate must be true or false" }, 400);
  const saved = await saveAircraftProfile(
    c.env.DB, c.get("userId"), Number(c.req.param("id")), checked.text, activate);
  if (!saved) return c.json({ error: "not found" }, 404);
  return c.json({ ok: true, version: saved.version, active: saved.active });
});

app.get("/api/projects/:id/aircraft/versions", async (c) => {
  return c.json({
    versions: await listAircraftProfileVersions(
      c.env.DB, c.get("userId"), Number(c.req.param("id"))),
  });
});

app.post("/api/projects/:id/aircraft/activate/:v", async (c) => {
  const ok = await activateAircraftProfileVersion(
    c.env.DB, c.get("userId"), Number(c.req.param("id")),
    Number(c.req.param("v")));
  return ok ? c.json({ ok: true }) : c.json({ error: "not found" }, 404);
});

// Which published panels a profile would orphan if it became active: every
// device's active panel (the one it is served), resolved against the active profile and
// against the candidate ({profile} about to be saved, or {version} about to
// be activated). The page warns and lists them; it never refuses, because
// removing a tank is legitimate (brief section 5).
app.post("/api/projects/:id/aircraft/orphans", async (c) => {
  const userId = c.get("userId"), projectId = Number(c.req.param("id"));
  if (!(await getProject(c.env.DB, userId, projectId))) return c.json({ error: "not found" }, 404);
  const body = await c.req.json<{ profile?: unknown; version?: number }>().catch(() => ({}) as { profile?: unknown; version?: number });
  let candidate: unknown = body.profile;
  if (candidate === undefined && body.version !== undefined) {
    const v = await aircraftProfileVersion(c.env.DB, userId, projectId, Number(body.version));
    if (v === null) return c.json({ error: "version not found" }, 404);
    candidate = v;
  }
  if (candidate === undefined) return c.json({ error: "profile or version required" }, 400);
  const active = await getAircraftProfile(c.env.DB, userId, projectId);
  const before = active ? active["json"] : null;
  const panels = [];
  const refs = await schemaRefs(c.env);
  for (const d of (await listDevices(c.env.DB, userId, projectId)) as Record<string, unknown>[]) {
    const latest = await configFor(c.env.DB, Number(d["id"]), "active");
    if (!latest) continue;
    const obj = await c.env.CONFIGS.get(String(latest["yaml_r2_key"]));
    if (!obj) continue;
    const gauges = orphanedBy(await obj.text(), before, candidate, refs);
    if (gauges.length)
      panels.push({ device_id: d["id"], device: d["name"], version: latest["version"], gauges });
  }
  return c.json({ panels });
});

// --- which saved version (AGCFG1c) -----------------------------------------

// A save's `activate`: true when absent (a signed-in person's save goes live,
// as Save always has), the boolean when given, null for anything else.
function activateFlag(body: unknown): boolean | null {
  const v = (body as { activate?: unknown } | null)?.activate;
  if (v === undefined) return true;
  return typeof v === "boolean" ? v : null;
}

// `?version=N` as a version pick, `dflt` when absent, null when it is not a
// positive integer.
function versionPick(c: Context<Env>, dflt: ConfigPick): ConfigPick | null {
  const q = c.req.query("version");
  if (q === undefined) return dflt;
  return /^[1-9][0-9]*$/.test(q) ? Number(q) : null;
}

// Which version a response carries, and which one the device runs, so a page
// can say "draft v7, the device runs v5". No x-active-version when none is.
function versionHeaders(cfg: { version: number; active_version: number | null }): Record<string, string> {
  const h: Record<string, string> = { "x-config-version": String(cfg.version) };
  if (cfg.active_version != null) h["x-active-version"] = String(cfg.active_version);
  return h;
}

// --- aircraft references (docs/fuel_provider_model.md section 5, F3) -------

// The schema.json this environment serves the editor, parsed: one read for
// every check made against it. Cached per isolate for SCHEMA_TTL_MS; null when
// it is missing or does not parse.
const SCHEMA_TTL_MS = 60_000;
type EditorSchema = Parameters<typeof optionRefusals>[1];
let editorSchemaCache: { env: string; at: number; schema: EditorSchema | null } | null = null;

async function editorSchema(env: Env["Bindings"]): Promise<EditorSchema | null> {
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
async function schemaRefs(env: Env["Bindings"]): Promise<RefTable> {
  const schema = await editorSchema(env);
  let refs: RefTable | null = null;
  try { if (schema) refs = refsFromSchema(schema); } catch { refs = null; }
  return refs || FALLBACK_REFS;
}

// The shipped instrument type names (the schema's `instruments`), which a
// description's type may not shadow (rule B9). null when the schema cannot be
// read, and then a description is not accepted.
async function shippedTypes(env: Env["Bindings"]): Promise<string[] | null> {
  const schema = await editorSchema(env);
  return schema ? Object.keys(schema.instruments) : null;
}

// Whether a saved document places any instrument, on any screen.
const placesInstruments = (doc: unknown) =>
  Object.values((doc as { screens?: Record<string, unknown> } | null)?.screens || {})
    .some((sc) => Array.isArray((sc as { instruments?: unknown } | null)?.instruments)
      && ((sc as { instruments: unknown[] }).instruments.length > 0));

// The instrument descriptions stored with a saved panel version (INS11), {}
// for a version saved without any.
async function storedDescriptions(env: Env["Bindings"], yamlKey: string): Promise<Record<string, string>> {
  const obj = await env.CONFIGS.get(descriptionsKey(yamlKey));
  return parseStoredDescriptions(obj ? await obj.text() : null);
}

const refSources = (refs: RefTable) => new Set(Object.values(refs).map((r) => r.source));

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
// the version's blob is missing.
async function composeServed(
  env: Env["Bindings"],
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

// What the editor's picker and preview read: the items a source offers on
// the active profile ([{id, label, slot, slot_key, ...}]) and the last label
// of each id it no longer offers. Same functions the served config uses.
async function refsResponse(c: Context<Env>, projectId: number, profile: unknown) {
  const source = c.req.query("source") || "";
  const sources = refSources(await schemaRefs(c.env));
  if (!sources.has(source))
    return c.json({ error: "unknown source", sources: [...sources] }, 400);
  const history = await aircraftProfileHistory(c.env.DB, projectId);
  return c.json({
    source,
    items: refItems(profile, source),
    retired: retiredLabels(history, source, profile),
  });
}

app.get("/api/projects/:id/aircraft/refs", async (c) => {
  const userId = c.get("userId"), projectId = Number(c.req.param("id"));
  if (!(await getProject(c.env.DB, userId, projectId))) return c.json({ error: "not found" }, 404);
  const row = await getAircraftProfile(c.env.DB, userId, projectId);
  return refsResponse(c, projectId, row ? row["json"] : null);
});

// The same, by device: the editor knows its device, not its project.
app.get("/api/devices/:id/aircraft/refs", async (c) => {
  const userId = c.get("userId");
  const device = await getDevice(c.env.DB, userId, Number(c.req.param("id")));
  if (!device) return c.json({ error: "device not found" }, 404);
  const projectId = Number(device["project_id"]);
  const row = await getAircraftProfile(c.env.DB, userId, projectId);
  return refsResponse(c, projectId, row ? row["json"] : null);
});

// 404 when nothing went: not the caller's, or already gone. An "ok" there
// told a caller a refused delete had happened.
app.delete("/api/projects/:id", async (c) => {
  if (!(await deleteProject(c.env.DB, c.get("userId"), Number(c.req.param("id")))))
    return c.json({ error: "not found" }, 404);
  return c.json({ ok: true });
});

app.post("/api/projects/:id/devices", async (c) => {
  const body = await c.req
    .json<{ name?: string; kind?: string; width?: number; height?: number }>()
    .catch(() => ({}) as { name?: string; kind?: string; width?: number; height?: number });
  if (!body.name?.trim()) return c.json({ error: "name required" }, 400);
  const device = await createDevice(c.env.DB, c.get("userId"), Number(c.req.param("id")), {
    name: body.name.trim(),
    kind: body.kind,
    width: body.width,
    height: body.height,
  });
  if (!device) return c.json({ error: "project not found" }, 404);
  return c.json({ device }, 201);
});

// Display-role overrides (DSP1): { aural: true|false|null, node_id: 1..MAX_NODE|null },
// null = automatic; an omitted field is left as it is. A node number another
// device in the project has set is refused (409); automatic ones move aside.
app.patch("/api/devices/:id", async (c) => {
  const userId = c.get("userId");
  const device = await getDevice(c.env.DB, userId, Number(c.req.param("id")));
  if (!device) return c.json({ error: "device not found" }, 404);
  const body = await c.req.json<{ aural?: unknown; node_id?: unknown }>()
    .catch(() => ({}) as { aural?: unknown; node_id?: unknown });
  const rows = await projectDeviceRoles(c.env.DB, Number(device["project_id"]));
  const me = rows.find((r) => r.id === Number(device["id"]))!;
  let aural = me.aural;
  let nodeId = me.node_id;
  if ("aural" in body) {
    if (body.aural !== null && typeof body.aural !== "boolean")
      return c.json({ error: "aural must be true, false or null" }, 400);
    aural = body.aural === null ? null : body.aural ? 1 : 0;
  }
  if ("node_id" in body) {
    const n = body.node_id;
    if (n !== null && !(Number.isInteger(n) && (n as number) >= 1 && (n as number) <= MAX_NODE))
      return c.json({ error: `node_id must be 1-${MAX_NODE} or null` }, 400);
    if (n !== null && rows.some((r) => r.id !== me.id && r.node_id === n))
      return c.json({ error: `node ${n} is already set on another device in this project` }, 409);
    nodeId = n as number | null;
  }
  await setDeviceRoles(c.env.DB, userId, me.id, aural, nodeId);
  const after = rows.map((r) => (r.id === me.id ? { ...r, aural, node_id: nodeId } : r));
  return c.json({ ok: true, roles: effectiveRoles(after).get(me.id) });
});

app.delete("/api/devices/:id", async (c) => {
  if (!(await deleteDevice(c.env.DB, c.get("userId"), Number(c.req.param("id")))))
    return c.json({ error: "device not found" }, 404);
  return c.json({ ok: true });
});

// Save a new version of a device's screen config: YAML blob -> R2, row -> D1.
// `instruments` ({type: description file}) carries the file of every user.*
// type the design uses (INS11). Each is validated again here with the
// editor's own validator and refused with its rule id; the ones the design
// uses are stored beside the YAML, before the row that makes the version
// pullable. Before any of that, the design's options are checked against this
// environment's schema with the editor's own module (BRF65, AGCFG1b), so a
// write that never went through the editor is refused as the editor would
// refuse it: 422, {errors: [{rule, where, type, option, value, allowed,
// message}]}. A design that places instruments is never stored unchecked:
// with no schema to check it against, the save is a 503. `activate` (default
// true for a signed-in person, AGCFG1c) makes the new version the one the
// device is served; false stores a draft the device never pulls until it is
// activated (POST .../config/activate/:v).
app.put("/api/devices/:id/config", async (c) => {
  const userId = c.get("userId");
  const deviceId = Number(c.req.param("id"));
  const device = await getDevice(c.env.DB, userId, deviceId);
  if (!device) return c.json({ error: "device not found" }, 404);
  const body = await c.req.json<{ yaml?: string; instruments?: unknown; activate?: unknown }>()
    .catch(() => ({ yaml: undefined }) as { yaml?: string; instruments?: unknown; activate?: unknown });
  if (typeof body.yaml !== "string" || body.yaml.length === 0) {
    return c.json({ error: "yaml required" }, 400);
  }
  const activate = activateFlag(body);
  if (activate === null) return c.json({ error: "activate must be true or false" }, 400);
  let doc: unknown = null;
  try { doc = yaml.load(body.yaml); } catch { doc = null; }
  const schema = await editorSchema(c.env);
  if (!schema && placesInstruments(doc))
    return c.json({ error: "cannot check the panel now (no editor schema); try again" }, 503);
  const refused = schema ? optionRefusals(doc, schema) : [];
  if (refused.length)
    return c.json({ error: refused.slice(0, 4).map((r) => r.message).join("; ")
      + (refused.length > 4 ? `; and ${refused.length - 4} more` : ""),
      errors: refused.map((r) => ({ rule: "BRF65", ...r })) }, 422);
  let descriptions: Record<string, string> = {};
  if (describedTypesIn(doc).length || body.instruments !== undefined) {
    const shipped = await shippedTypes(c.env);
    if (!shipped && describedTypesIn(doc).length)
      return c.json({ error: "cannot check instrument descriptions now (no editor schema); try again" }, 503);
    const checked = checkDescriptions(doc, body.instruments, {
      jsyaml: yaml, schema: DESCRIPTION_SCHEMA, shippedTypes: shipped || [] });
    if (!checked.ok) {
      const { ok: _ok, status, ...err } = checked;
      return c.json(err, status);
    }
    descriptions = checked.stored;
  }
  const version = await nextConfigVersion(c.env.DB, deviceId);
  const key = `${configPrefix(c.env.ENV)}/${userId}/${deviceId}/v${version}.yaml`;
  if (Object.keys(descriptions).length)
    await c.env.CONFIGS.put(descriptionsKey(key), JSON.stringify(descriptions));
  await c.env.CONFIGS.put(key, body.yaml);
  await insertConfig(c.env.DB, deviceId, version, key, activate);
  return c.json({ ok: true, version, active: activate });
});

// Make a saved version the one the device is served at its next pull.
app.post("/api/devices/:id/config/activate/:v", async (c) => {
  const v = c.req.param("v");
  if (!/^[1-9][0-9]*$/.test(v)) return c.json({ error: "version must be a positive integer" }, 400);
  const ok = await activateConfigVersion(c.env.DB, c.get("userId"), Number(c.req.param("id")), Number(v));
  return ok ? c.json({ ok: true, active_version: Number(v) }) : c.json({ error: "not found" }, 404);
});

// The caller's device and the saved version a page reads (`?version=N`, else
// `dflt`; cfg null when there is no such version), or the response that
// refuses the request.
async function pickedConfig(c: Context<Env>, dflt: ConfigPick) {
  const device = await getDevice(c.env.DB, c.get("userId"), Number(c.req.param("id")));
  if (!device) return { refused: c.json({ error: "device not found" }, 404) };
  const pick = versionPick(c, dflt);
  if (pick === null) return { refused: c.json({ error: "version must be a positive integer" }, 400) };
  return { device, pick, cfg: await configFor(c.env.DB, Number(device["id"]), pick) };
}

// The instrument description files stored with a saved version (INS11), so
// the editor draws the design's described instruments again. {} when the
// device has nothing saved.
app.get("/api/devices/:id/instruments", async (c) => {
  const got = await pickedConfig(c, "newest");
  if (got.refused) return got.refused;
  if (!got.cfg) return got.pick === "newest" ? c.json({ instruments: {} }) : c.json({ error: "no config" }, 404);
  return c.json({ instruments: await storedDescriptions(c.env, String(got.cfg.yaml_r2_key)) },
    200, versionHeaders(got.cfg));
});

// A saved version's panel YAML as stored: the newest save by default (what
// the editor opens), any version with ?version=N.
app.get("/api/devices/:id/config", async (c) => {
  const got = await pickedConfig(c, "newest");
  if (got.refused) return got.refused;
  if (!got.cfg) return c.json({ error: "no config" }, 404);
  const obj = await c.env.CONFIGS.get(String(got.cfg.yaml_r2_key));
  if (!obj) return c.json({ error: "blob missing" }, 404);
  return c.body(await obj.text(), 200, { "content-type": "application/x-yaml", ...versionHeaders(got.cfg) });
});

// Download a saved config exactly as the device's next pull would receive it:
// the active version by default, references resolved, preferences and fixgw
// blocks appended, the same ETag. A hand-installed config and a pulled one
// cannot differ. ?version=N composes any other version (a draft) the same way.
app.get("/api/devices/:id/config/served", async (c) => {
  const got = await pickedConfig(c, "active");
  if (got.refused) return got.refused;
  const { device, cfg } = got;
  if (!cfg) return c.json({ error: "no config" }, 404);
  const served = await composeServed(c.env, Number(device["id"]), Number(device["project_id"]), cfg);
  if (!served) return c.json({ error: "blob missing" }, 404);
  const file = `${String(device["name"]).replace(/[^A-Za-z0-9_.-]+/g, "_")}-v${cfg.version}.yaml`;
  return c.body(served.body, 200, {
    "content-type": "application/x-yaml",
    "content-disposition": `attachment; filename="${file}"`,
    etag: served.etag,
    ...versionHeaders(cfg),
  });
});

// The device preferences the device would receive with its next pull (#108),
// derived from the owning project's active aircraft profile by the same
// function /device/config uses -- so the editor preview shows what the device
// will. {} when the profile sets nothing; `fixgw` likewise (P3f).
app.get("/api/devices/:id/preferences", async (c) => {
  const userId = c.get("userId");
  const device = await getDevice(c.env.DB, userId, Number(c.req.param("id")));
  if (!device) return c.json({ error: "device not found" }, 404);
  const row = await getAircraftProfile(c.env.DB, userId, Number(device["project_id"]));
  const profile = row ? row["json"] : null;
  return c.json({ preferences: devicePreferences(profile), fixgw: deviceFixgw(profile) });
});

// Pairing: the owner mints a short claim code (KV holds it with a TTL); the
// device redeems it for a long-lived token (see /device/pair below). #65 P1.
app.post("/api/devices/:id/pair", async (c) => {
  const userId = c.get("userId");
  const deviceId = Number(c.req.param("id"));
  const code = claimCode();
  if (!(await setClaimCode(c.env.DB, userId, deviceId, code))) {
    return c.json({ error: "device not found" }, 404);
  }
  await c.env.KV.put(`pair:${code}`, JSON.stringify({ deviceId }), {
    expirationTtl: PAIR_TTL_SECONDS,
  });
  return c.json({ claim_code: code, expires_in: PAIR_TTL_SECONDS });
});

// ----------------------------------------------------------------------------
// Device-facing endpoints (NOT session-authed — outside /api/*). Pairing is
// authorised by the claim code; later config pulls by the device token.
// ----------------------------------------------------------------------------
app.post("/device/pair", async (c) => {
  const body = await c.req.json<{ claim_code?: string }>().catch(() => ({}) as { claim_code?: string });
  const code = (body.claim_code || "").trim().toUpperCase();
  if (!code) return c.json({ error: "claim_code required" }, 400);
  const raw = await c.env.KV.get(`pair:${code}`);
  if (!raw) return c.json({ error: "invalid or expired code" }, 400);
  const { deviceId } = JSON.parse(raw) as { deviceId: number };
  const token = randomToken(32);
  const device = await claimDevice(c.env.DB, deviceId, await sha256B64url(token));
  if (!device) return c.json({ error: "device gone" }, 404);
  await c.env.KV.delete(`pair:${code}`); // single-use
  return c.json({ device_token: token, device_id: device["id"], name: device["name"] });
});

// The device pulls its active panel config (native pyEfis YAML; the version
// a person last activated, AGCFG1c, not the newest save), plus the
// `preferences:` (#108) and `fixgw:` (P3f) blocks from the project's aircraft
// profile, with its aircraft references resolved against that profile
// (aircraft_refs.ts), and the display roles in `main:` (DSP1, device_roles.ts)
// when the project has more than one device, and the profile document itself
// as `profile:` (WEB5). Authed by the device token (Bearer). ETag = config
// version (+ a hash of the blocks and the resolved references when there are
// any -- see device_prefs.ts), so the on-Pi updater can
// send If-None-Match and get a cheap 304 when nothing changed. #65 P2.
app.get("/device/config", async (c) => {
  const auth = c.req.header("authorization") || "";
  const token = auth.startsWith("Bearer ") ? auth.slice(7).trim() : "";
  if (!token) return c.json({ error: "missing bearer token" }, 401);
  const row = await deviceByTokenHash(c.env.DB, await sha256B64url(token));
  if (!row) return c.json({ error: "unknown device" }, 401);
  const deviceId = Number(row["id"]);
  await touchLastPull(c.env.DB, deviceId);
  const cfg = await configFor(c.env.DB, deviceId, "active");
  if (!cfg) return c.json({ error: "no config yet" }, 404);
  // The ETag depends on what is actually served (blob + preferences block), so
  // the blob is read before the 304 check. Devices pull on boot only; the extra
  // R2 read on a 304 is not worth a second code path that could disagree.
  const served = await composeServed(c.env, deviceId, Number(row["project_id"]), cfg);
  if (!served) return c.json({ error: "config blob missing" }, 404);
  if (c.req.header("if-none-match") === served.etag) {
    return c.body(null, 304, { etag: served.etag });
  }
  return c.body(served.body, 200, {
    "content-type": "application/x-yaml",
    etag: served.etag,
    "x-config-version": String(cfg.version),
  });
});

// Public editor assets (schema + thumbnails) from R2 under assets/. No auth;
// these are shared, not user data. (User configs live under configs/ and are
// only reachable through the authed /api routes above.)
app.get("/assets/*", async (c) => {
  const key = assetKey(c.env.ENV, c.req.path.replace(/^\/assets\//, "assets/"));
  const obj = await c.env.CONFIGS.get(key);
  if (!obj) return c.json({ error: "not found" }, 404);
  const headers: Record<string, string> = { "cache-control": "public, max-age=300" };
  const ct = obj.httpMetadata?.contentType;
  if (ct) headers["content-type"] = ct;
  return c.body(obj.body, 200, headers);
});

// Everything else (/, /index.html, static files) is served from public/ via
// the ASSETS binding -- same origin as the API so the session cookie applies.
app.all("*", (c) => c.env.ASSETS.fetch(c.req.raw));

export default app;
