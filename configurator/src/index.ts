// SPDX-License-Identifier: AGPL-3.0-or-later
// makerplane-configurator: accounts/auth + design-storage API for the pyEfis
// configuration manager. See ../../docs/system_designer.md.

import { Hono, type Context } from "hono";

import {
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
  listDevices,
  listProjects,
  projectDeviceRoles,
  setClaimCode,
  setDeviceRoles,
  touchLastPull,
} from "./db";
import { orphanedBy } from "./aircraft_refs";
import { refItems, retiredLabels } from "../public/aircraft_refs.js";
import { benchSession } from "./bench_auth";
import { activateConfig, composeServed, getConfig, saveConfig, storedDescriptions } from "./configs";
import { claimCode, randomToken, sha256B64url } from "./crypto";
import { deviceFixgw, devicePreferences } from "./device_prefs";
import { effectiveRoles, MAX_NODE } from "./device_roles";
import { assetKey, refSources, schemaRefs } from "./editor_schema";
import { emailRequest, emailVerify } from "./email";
import { googleCallback, googleStart } from "./google";
import { withAgentAccess } from "./oauth";
import { activateProfile, getProfile, getProfileVersion, listProfileVersions, saveProfile } from "./profiles";
import { endSession, requireUser } from "./session";
import type { ConfigPick } from "./db";
import type { Env, Refusal } from "./types";

const PAIR_TTL_SECONDS = 15 * 60;

const app = new Hono<Env>();

// A service's refusal (configs.ts, profiles.ts) as the response it names.
const refuse = (c: Context<Env>, r: Refusal) => c.json(r.body, r.status);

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
  const projectId = Number(c.req.param("id"));
  const q = c.req.query("version");
  if (q !== undefined) {
    if (!/^[1-9][0-9]*$/.test(q)) return c.json({ error: "version must be a positive integer" }, 400);
    const got = await getProfileVersion(c.env, c.get("principal"), projectId, Number(q));
    if (!got.ok) return refuse(c, got);
    return c.json(got.profile);
  }
  const got = await getProfile(c.env, c.get("principal"), projectId);
  if (!got.ok) return refuse(c, got);
  return c.json(got.profile ?? { profile: null });
});

// `activate` (default true for a signed-in person, AGCFG1c): false stores the
// version as a draft, and the active profile every device is served with stays.
app.put("/api/projects/:id/aircraft", async (c) => {
  const body = await c.req.json<unknown>().catch(() => ({}));
  const saved = await saveProfile(c.env, c.get("principal"), Number(c.req.param("id")), body);
  if (!saved.ok) return refuse(c, saved);
  return c.json({ ok: true, version: saved.version, active: saved.active });
});

app.get("/api/projects/:id/aircraft/versions", async (c) => {
  const got = await listProfileVersions(c.env, c.get("principal"), Number(c.req.param("id")));
  if (!got.ok) return refuse(c, got);
  return c.json({ versions: got.versions });
});

app.post("/api/projects/:id/aircraft/activate/:v", async (c) => {
  const done = await activateProfile(c.env, c.get("principal"),
    Number(c.req.param("id")), Number(c.req.param("v")));
  return done.ok ? c.json({ ok: true }) : refuse(c, done);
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

// Save a new version of a device's screen config (configs.saveConfig: the
// editor's own panel and instrument-description checks, then YAML blob -> R2,
// row -> D1). `instruments` ({type: description file}) carries the file of
// every user.* type the design uses (INS11). A write that never went through
// the editor is refused as the editor would refuse it: 422, {errors: [{rule,
// where, type, option, value, allowed, message}]}, or 503 when there is no
// schema to check a design that places instruments against. `activate`
// (default true for a signed-in person, AGCFG1c) makes the new version the one
// the device is served; false stores a draft the device never pulls until it
// is activated (POST .../config/activate/:v).
app.put("/api/devices/:id/config", async (c) => {
  const body = await c.req.json<{ yaml?: unknown; instruments?: unknown; activate?: unknown }>()
    .catch(() => ({ yaml: undefined }) as { yaml?: unknown; instruments?: unknown; activate?: unknown });
  const saved = await saveConfig(c.env, c.get("principal"), Number(c.req.param("id")), body);
  if (!saved.ok) return refuse(c, saved);
  return c.json({ ok: true, version: saved.version, active: saved.active });
});

// Make a saved version the one the device is served at its next pull.
app.post("/api/devices/:id/config/activate/:v", async (c) => {
  const v = c.req.param("v");
  if (!/^[1-9][0-9]*$/.test(v)) return c.json({ error: "version must be a positive integer" }, 400);
  const done = await activateConfig(c.env, c.get("principal"), Number(c.req.param("id")), Number(v));
  return done.ok ? c.json({ ok: true, active_version: done.active_version }) : refuse(c, done);
});

// The caller's device and the saved version a page reads (`?version=N`, else
// `dflt`; cfg null when there is no such version), or the response that
// refuses the request.
async function pickedConfig(c: Context<Env>, dflt: ConfigPick) {
  const got = await getConfig(c.env, c.get("principal"), Number(c.req.param("id")), versionPick(c, dflt));
  if (!got.ok) return { refused: refuse(c, got) };
  return { device: got.device, pick: got.pick, cfg: got.cfg };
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

// The app as it answers every route above. The Worker is the app, behind the
// OAuth provider on DEV (/mcp, oauth.ts, AGCFG1f); every route here answers
// the same through either.
export { app };
export default withAgentAccess(app);
