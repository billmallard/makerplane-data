// SPDX-License-Identifier: AGPL-3.0-or-later
// AGCFG1f (makerplane-data#470): a builder's own agent signs in with OAuth and
// reads over /mcp, on DEV only (src/oauth.ts, src/mcp.ts). Three things are
// proved here:
//   - every existing route answers the same through the Worker's new default
//     export as through the app alone, sign-in cookies included, on DEV
//     (behind the provider) and on PROD and QA (where it is the app itself);
//   - an agent connects the way claude.ai does (registration, consent on the
//     person's session, PKCE code exchange) and reads with the token;
//   - one user's agent cannot see another user's project, device or panel.

import { test, before } from "node:test";
import assert from "node:assert/strict";
import { createHash, randomBytes } from "node:crypto";

import { bindings, loadModule, sessionCookie, userCookie } from "./support/worker.mjs";

const ORIGIN = "https://pyefis-dev.example";
let worker, app;
before(async () => {
  const mod = await loadModule("src/index.ts");
  worker = mod.default;
  app = mod.app;
});

const call = (handler, env, path, { method = "GET", cookie, headers = {}, body, form } = {}) =>
  handler.fetch(new Request(ORIGIN + path, {
    method, redirect: "manual",
    headers: {
      ...(cookie ? { cookie } : {}),
      ...(body !== undefined ? { "content-type": "application/json" } : {}),
      ...(form ? { "content-type": "application/x-www-form-urlencoded" } : {}),
      ...headers,
    },
    body: body !== undefined ? JSON.stringify(body) : form ? new URLSearchParams(form).toString() : undefined,
  }), env, { waitUntil() {}, passThroughOnException() {} });

const panel = (name) => `screens:\n  ${name}:\n    instruments: []\n`;

// Two builders, each with a project, a paired device, an active panel, a
// draft and an aircraft profile. Everything written by the person through /api.
async function world(vars = { ENV: "dev" }) {
  const env = bindings(vars);
  const db = env.DB.sqlite;
  const out = { env };
  for (const who of ["alice", "bob"]) {
    const uid = db.prepare("INSERT INTO users (email, name) VALUES (?, ?) RETURNING id").get(`${who}@example.com`, who).id;
    const cookie = userCookie(uid);
    const project = (await (await call(app, env, "/api/projects", { method: "POST", cookie, body: { name: `${who} N1` } })).json()).project.id;
    const device = (await (await call(app, env, `/api/projects/${project}/devices`, { method: "POST", cookie, body: { name: `${who} pfd` } })).json()).device.id;
    for (const [path, body] of [
      [`/api/devices/${device}/config`, { yaml: panel(`${who.toUpperCase()}_ONE`) }],
      [`/api/devices/${device}/config`, { yaml: panel(`${who.toUpperCase()}_TWO`), activate: false }],
      [`/api/projects/${project}/aircraft`, { profile: { schema_version: 1, meta: { aircraft_name: `${who}'s` }, values: {} } }],
    ]) {
      const res = await call(app, env, path, { method: "PUT", cookie, body });
      assert.equal(res.status, 200, await res.clone().text());
    }
    out[who] = { uid, cookie, project, device };
  }
  return out;
}

// --- every existing route, the same answer ------------------------------------

// What a route answers, with the parts that differ from one run to the next
// (a fresh random state or token, the signed session's expiry) masked.
async function answer(res) {
  const mask = (s) => s && s
    .replace(/sid=[^;]+/g, "sid=<session>")
    .replace(/state=[^&]+/g, "state=<state>")
    .replace(/code_challenge=[^&]+/g, "code_challenge=<challenge>")
    .replace(/"(claim_code|device_token)":"[^"]+"/g, '"$1":"<random>"')
    .replace(/"(created_at|updated_at|claimed_at|last_pull_at|config_activated_at|active_config_at|latest_config_at)":"[^"]*"/g, '"$1":"<time>"');
  const h = {};
  for (const k of ["content-type", "location", "set-cookie", "etag", "x-config-version", "x-active-version",
    "content-disposition", "cache-control", "www-authenticate", "access-control-allow-origin"])
    h[k] = mask(res.headers.get(k));
  return { status: res.status, headers: h, body: mask(await res.text()) };
}

// The routes of src/index.ts, as each kind of caller makes them, in order (a
// pair before the pull that uses it; a magic link before its verify).
async function corpus(handler, w) {
  const { env, alice, bob } = w;
  const results = [];
  const run = async (label, path, opts) => results.push([label, await answer(await call(handler, env, path, opts))]);
  await run("healthz", "/healthz");
  await run("me, signed out", "/api/me");
  await run("me", "/api/me", { cookie: alice.cookie });
  await run("me, a forged cookie", "/api/me", { cookie: "sid=e30.forged" });
  await run("projects", "/api/projects", { cookie: alice.cookie });
  await run("project", `/api/projects/${alice.project}`, { cookie: alice.cookie });
  await run("someone else's project", `/api/projects/${bob.project}`, { cookie: alice.cookie });
  await run("aircraft", `/api/projects/${alice.project}/aircraft`, { cookie: alice.cookie });
  await run("aircraft versions", `/api/projects/${alice.project}/aircraft/versions`, { cookie: alice.cookie });
  await run("aircraft refs", `/api/projects/${alice.project}/aircraft/refs?source=fuel`, { cookie: alice.cookie });
  await run("config", `/api/devices/${alice.device}/config`, { cookie: alice.cookie });
  await run("config v1", `/api/devices/${alice.device}/config?version=1`, { cookie: alice.cookie });
  await run("config served", `/api/devices/${alice.device}/config/served`, { cookie: alice.cookie });
  await run("someone else's config", `/api/devices/${bob.device}/config`, { cookie: alice.cookie });
  await run("instruments", `/api/devices/${alice.device}/instruments`, { cookie: alice.cookie });
  await run("preferences", `/api/devices/${alice.device}/preferences`, { cookie: alice.cookie });
  await run("config save, refused", `/api/devices/${alice.device}/config`, { method: "PUT", cookie: alice.cookie, body: {} });
  await run("config save", `/api/devices/${alice.device}/config`, { method: "PUT", cookie: alice.cookie, body: { yaml: panel("THREE"), activate: false } });
  await run("activate", `/api/devices/${alice.device}/config/activate/3`, { method: "POST", cookie: alice.cookie });
  await run("pair", `/api/devices/${alice.device}/pair`, { method: "POST", cookie: alice.cookie });
  const code = [...env.KV.entries.keys()].find((k) => k.startsWith("pair:")).slice(5);
  const paired = await call(handler, env, "/device/pair", { method: "POST", body: { claim_code: code } });
  const { device_token } = await paired.clone().json();
  results.push(["device pair", await answer(paired)]);
  await run("device pull", "/device/config", { headers: { authorization: `Bearer ${device_token}` } });
  await run("device pull, a bad token", "/device/config", { headers: { authorization: "Bearer nope" } });
  await run("device pull, no token", "/device/config");
  await run("email request, refused", "/auth/email/request", { method: "POST", body: { email: "nope" } });
  await run("email request", "/auth/email/request", { method: "POST", body: { email: "carol@example.com" } });
  // The link's token is only in the mail; a test plants its hash, as emailRequest stores one.
  const token = "magic-link-token";
  await env.KV.put(`magic:${createHash("sha256").update(token).digest("base64url")}`, "carol@example.com");
  await run("email verify, signs in", `/auth/email/verify?token=${token}`);
  await run("email verify, used link", `/auth/email/verify?token=${token}`);
  await run("google start", "/auth/google/start");
  await run("google callback, no state", "/auth/google/callback");
  await run("bench session, refused", "/auth/bench/session", { method: "POST" });
  await run("logout", "/auth/logout", { method: "POST", cookie: alice.cookie });
  await run("asset, missing", "/assets/editor/schema.json");
  await run("static page", "/editor");
  await run("preflight on /api", "/api/me", { method: "OPTIONS" });
  await run("project delete", `/api/projects/${bob.project}`, { method: "DELETE", cookie: alice.cookie });
  return results;
}

for (const ENV of ["dev", "prod", "qa"]) {
  test(`every existing route answers the same through the Worker as through the app (${ENV})`, async () => {
    const before = await corpus(app, await world({ ENV }));
    const after = await corpus(worker, await world({ ENV }));
    assert.equal(after.length, before.length);
    for (let i = 0; i < before.length; i++) assert.deepEqual(after[i], before[i], before[i][0]);
    // The sign-in still sets the same session cookie and lands on the dashboard.
    const signIn = after.find(([label]) => label === "email verify, signs in")[1];
    assert.equal(signIn.status, 302);
    assert.equal(signIn.headers.location, ORIGIN);
    assert.match(signIn.headers["set-cookie"], /^sid=<session>; Max-Age=2592000; Path=\/; HttpOnly; Secure; SameSite=Lax$/);
  });
}

const AGENT_PATHS = ["/mcp", "/.well-known/oauth-authorization-server", "/.well-known/oauth-protected-resource/mcp",
  "/oauth/authorize", "/oauth/token", "/oauth/register"];

for (const ENV of ["prod", "qa", undefined]) {
  test(`no agent route exists on ${ENV ?? "an unset ENV (prod)"}`, async () => {
    const w = await world({ ENV });
    for (const path of AGENT_PATHS) {
      for (const method of ["GET", "POST"]) {
        const res = await call(worker, w.env, path, { method });
        assert.equal(res.status, 404, `${method} ${path}`);
        assert.equal(await res.text(), "not found", "the static-asset 404, as before");
      }
    }
  });
}

test("a DEV Worker without OAUTH_KV has no agent route either", async () => {
  const w = await world({ ENV: "dev", OAUTH_KV: undefined });
  for (const path of AGENT_PATHS) assert.equal((await call(worker, w.env, path)).status, 404, path);
});

// --- an agent connects ---------------------------------------------------------

const REDIRECT = "https://client.example/callback";

// Register a client as claude.ai does (dynamic registration, a public client
// with PKCE), then send the person to /oauth/authorize. Returns what each step
// answered, so a test can stop where it means to.
async function register(env) {
  const res = await call(worker, env, "/oauth/register", { method: "POST", body: {
    client_name: "Test agent", redirect_uris: [REDIRECT], token_endpoint_auth_method: "none",
    grant_types: ["authorization_code", "refresh_token"], response_types: ["code"],
  } });
  assert.equal(res.status, 201, await res.clone().text());
  return (await res.json()).client_id;
}

function authorizeUrl(clientId, challenge, state = "s-123") {
  return "/oauth/authorize?" + new URLSearchParams({
    response_type: "code", client_id: clientId, redirect_uri: REDIRECT, scope: "read", state,
    code_challenge: challenge, code_challenge_method: "S256", resource: `${ORIGIN}/mcp`,
  });
}

const pkce = () => {
  const verifier = randomBytes(32).toString("base64url");
  return { verifier, challenge: createHash("sha256").update(verifier).digest("base64url") };
};

// Every cookie a response sets, as one Cookie header value (name=value; ...).
const cookiesOf = (res) => (res.headers.getSetCookie?.() ?? [res.headers.get("set-cookie")])
  .filter(Boolean).map((c) => c.split(";")[0]).join("; ");

// The consent page for `who`, and the cookies and handle its form posts back.
async function consent(env, who, clientId, challenge) {
  const res = await call(worker, env, authorizeUrl(clientId, challenge), { cookie: who.cookie });
  const html = await res.text();
  assert.equal(res.status, 200, html);
  const handle = /name="handle" value="([^"]+)"/.exec(html)?.[1];
  assert.ok(handle, "the page carries a consent handle");
  return { html, handle, cookie: [who.cookie, cookiesOf(res)].filter(Boolean).join("; ") };
}

// The full connect: register, consent, Allow, code exchange. The access token.
async function connect(env, who) {
  const clientId = await register(env);
  const { verifier, challenge } = pkce();
  const page = await consent(env, who, clientId, challenge);
  const allowed = await call(worker, env, "/oauth/authorize", {
    method: "POST", cookie: page.cookie, form: { handle: page.handle, decision: "approve" } });
  assert.equal(allowed.status, 302, await allowed.clone().text());
  const back = new URL(allowed.headers.get("location"));
  assert.equal(back.origin + back.pathname, REDIRECT);
  assert.equal(back.searchParams.get("state"), "s-123");
  const res = await call(worker, env, "/oauth/token", { method: "POST", form: {
    grant_type: "authorization_code", code: back.searchParams.get("code"), redirect_uri: REDIRECT,
    client_id: clientId, code_verifier: verifier, resource: `${ORIGIN}/mcp`,
  } });
  const tokens = await res.json();
  assert.equal(res.status, 200, JSON.stringify(tokens));
  assert.equal(tokens.scope, "read");
  return tokens.access_token;
}

let rpcId = 0;
async function rpc(env, token, method, params) {
  const res = await call(worker, env, "/mcp", {
    method: "POST", headers: { authorization: `Bearer ${token}`, accept: "application/json, text/event-stream" },
    body: { jsonrpc: "2.0", id: ++rpcId, method, ...(params ? { params } : {}) } });
  assert.equal(res.status, 200, await res.clone().text());
  return (await res.json()).result;
}
const tool = (env, token, name, args = {}) => rpc(env, token, "tools/call", { name, arguments: args });
const textOf = (result) => result.content.map((c) => c.text).join("\n");

test("discovery: /mcp asks for a token and names where to get one", async () => {
  const { env } = await world();
  const res = await call(worker, env, "/mcp", { method: "POST", body: { jsonrpc: "2.0", id: 1, method: "initialize" } });
  assert.equal(res.status, 401);
  assert.match(res.headers.get("www-authenticate"),
    new RegExp(`resource_metadata="${ORIGIN}/.well-known/oauth-protected-resource/mcp"`));
  const resource = await (await call(worker, env, "/.well-known/oauth-protected-resource/mcp")).json();
  assert.equal(resource.resource, `${ORIGIN}/mcp`);
  assert.deepEqual(resource.authorization_servers, [ORIGIN]);
  assert.deepEqual(resource.scopes_supported, ["read"]);
  const as = await (await call(worker, env, "/.well-known/oauth-authorization-server")).json();
  assert.equal(as.authorization_endpoint, `${ORIGIN}/oauth/authorize`);
  assert.equal(as.token_endpoint, `${ORIGIN}/oauth/token`);
  assert.equal(as.registration_endpoint, `${ORIGIN}/oauth/register`);
  assert.deepEqual(as.scopes_supported, ["read"]);
});

test("signed out, the consent page signs the person in and brings them back", async () => {
  const { env } = await world();
  const clientId = await register(env);
  const url = authorizeUrl(clientId, pkce().challenge);
  const res = await call(worker, env, url);
  const html = await res.text();
  assert.equal(res.status, 200);
  assert.match(html, /Test agent/);
  assert.match(html, /href="\/auth\/google\/start"/);
  assert.doesNotMatch(html, /name="handle"/, "no consent before sign-in");
  assert.equal(res.headers.get("content-security-policy"), "frame-ancestors 'none'");
  const ret = cookiesOf(res);
  assert.match(res.headers.get("set-cookie"), /^__Host-mp-return=[^;]+; Max-Age=900; Path=\/; HttpOnly; Secure; SameSite=Lax/);
  // The magic link lands on the consent page, not the dashboard, and the cookie is spent.
  const token = "a-link";
  await env.KV.put(`magic:${createHash("sha256").update(token).digest("base64url")}`, "alice@example.com");
  const verified = await call(worker, env, `/auth/email/verify?token=${token}`, { cookie: ret });
  assert.equal(verified.status, 302);
  assert.equal(verified.headers.get("location"), ORIGIN + url);
  assert.ok(sessionCookie(verified), "the sign-in sets the session");
  assert.match(verified.headers.get("set-cookie"), /__Host-mp-return=; Max-Age=0/);
});

test("a return cookie naming anything but /oauth/authorize lands on the dashboard", async () => {
  const { env } = await world();
  for (const path of ["https://evil.example/", "//evil.example/", "/api/me", "/oauth/authorizex",
    "/oauth/authorize?x\r\nset-cookie: a=b", "/oauth/authorize?x y"]) {
    const token = `t-${path}`;
    await env.KV.put(`magic:${createHash("sha256").update(token).digest("base64url")}`, "alice@example.com");
    const res = await call(worker, env, `/auth/email/verify?token=${encodeURIComponent(token)}`,
      { cookie: `__Host-mp-return=${encodeURIComponent(path)}` });
    assert.equal(res.headers.get("location"), ORIGIN, path);
  }
});

test("on PROD a return cookie is ignored and left alone", async () => {
  const { env } = await world({ ENV: "prod" });
  const token = "p-link";
  await env.KV.put(`magic:${createHash("sha256").update(token).digest("base64url")}`, "alice@example.com");
  const res = await call(worker, env, `/auth/email/verify?token=${token}`,
    { cookie: "__Host-mp-return=%2Foauth%2Fauthorize%3Fx%3D1" });
  assert.equal(res.headers.get("location"), ORIGIN);
  assert.doesNotMatch(res.headers.get("set-cookie"), /mp-return/);
});

test("the consent page says who asks, where tokens go, and that it is read only", async () => {
  const { env, alice } = await world();
  const page = await consent(env, alice, await register(env), pkce().challenge);
  assert.match(page.html, /Test agent/);
  assert.match(page.html, /client\.example/);
  assert.match(page.html, /registered itself, so its name is not verified/);
  assert.match(page.html, /cannot save, activate, pair or delete anything/);
  assert.match(page.html, /alice@example\.com/);
});

test("Deny sends the client access_denied and no code", async () => {
  const { env, alice } = await world();
  const page = await consent(env, alice, await register(env), pkce().challenge);
  const res = await call(worker, env, "/oauth/authorize", {
    method: "POST", cookie: page.cookie, form: { handle: page.handle, decision: "deny" } });
  assert.equal(res.status, 302);
  const back = new URL(res.headers.get("location"));
  assert.equal(back.searchParams.get("error"), "access_denied");
  assert.equal(back.searchParams.get("code"), null);
});

test("a consent posted without the person's session is refused", async () => {
  const { env, alice } = await world();
  const page = await consent(env, alice, await register(env), pkce().challenge);
  const res = await call(worker, env, "/oauth/authorize", {
    method: "POST", cookie: page.cookie.replace(/sid=[^;]+;?\s*/, ""), form: { handle: page.handle, decision: "approve" } });
  assert.equal(res.status, 401);
});

test("an agent's token reads its person's projects over /mcp, with read tools only", async () => {
  const { env, alice } = await world();
  const token = await connect(env, alice);
  const init = await rpc(env, token, "initialize",
    { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "t", version: "1" } });
  assert.equal(init.protocolVersion, "2025-06-18");
  assert.deepEqual(init.capabilities, { tools: { listChanged: false } });
  const note = await call(worker, env, "/mcp", { method: "POST", headers: { authorization: `Bearer ${token}` },
    body: { jsonrpc: "2.0", method: "notifications/initialized" } });
  assert.equal(note.status, 202);

  const { tools } = await rpc(env, token, "tools/list");
  assert.deepEqual(tools.map((t) => t.name), ["list_projects", "list_devices", "get_config", "get_served_config",
    "get_aircraft_profile", "list_instruments", "get_schema", "validate_config"]);
  for (const t of tools) assert.equal(t.annotations.readOnlyHint, true, t.name);

  const { projects } = JSON.parse(textOf(await tool(env, token, "list_projects")));
  assert.deepEqual(projects.map((p) => p.name), ["alice N1"]);
  const { devices } = JSON.parse(textOf(await tool(env, token, "list_devices", { project_id: alice.project })));
  assert.deepEqual(devices.map((d) => [d.name, d.latest_version, d.active_version]), [["alice pfd", 2, 1]]);
  const newest = await tool(env, token, "get_config", { device_id: alice.device });
  assert.match(textOf(newest), /version: 2[\s\S]*a draft \(the device is served v1\)[\s\S]*ALICE_TWO/);
  const served = await tool(env, token, "get_served_config", { device_id: alice.device });
  assert.match(textOf(served), /version: 1[\s\S]*active[\s\S]*editor: https:\/\/pyefis-dev\.example\/editor\?device=/);
  assert.match(textOf(served), /ALICE_ONE/);
  const profile = JSON.parse(textOf(await tool(env, token, "get_aircraft_profile", { project_id: alice.project })));
  assert.equal(profile.profile.meta.aircraft_name, "alice's");
  assert.deepEqual(JSON.parse(textOf(await tool(env, token, "validate_config", { yaml: panel("X") }))), { ok: true });
});

test("a user's agent cannot see another user's project", async () => {
  const { env, alice, bob } = await world();
  const token = await connect(env, alice);
  const listed = JSON.parse(textOf(await tool(env, token, "list_projects")));
  assert.ok(!listed.projects.some((p) => p.id === bob.project));
  for (const [name, args] of [
    ["list_devices", { project_id: bob.project }],
    ["get_config", { device_id: bob.device }],
    ["get_config", { device_id: bob.device, version: 1 }],
    ["get_served_config", { device_id: bob.device }],
    ["get_aircraft_profile", { project_id: bob.project, version: 1 }],
  ]) {
    const got = await tool(env, token, name, args);
    assert.equal(got.isError, true, `${name} ${JSON.stringify(args)}`);
    assert.match(textOf(got), /not found/);
    assert.doesNotMatch(textOf(got), /BOB_|bob/);
  }
  // The active-profile read answers "none" for a project not the caller's, as /api does.
  assert.deepEqual(JSON.parse(textOf(await tool(env, token, "get_aircraft_profile", { project_id: bob.project }))),
    { profile: null });
  // And Bob's own agent does see it.
  const bobs = await connect(env, bob);
  assert.match(textOf(await tool(env, bobs, "get_config", { device_id: bob.device })), /BOB_TWO/);
});

test("an agent's token is not a session: /api refuses it", async () => {
  const { env, alice } = await world();
  const token = await connect(env, alice);
  const res = await call(worker, env, "/api/projects", { headers: { authorization: `Bearer ${token}` } });
  assert.equal(res.status, 401);
});

test("/mcp refuses a token it did not issue, GET, a batch and an unknown tool", async () => {
  const { env, alice } = await world();
  const bad = await call(worker, env, "/mcp", { method: "POST", headers: { authorization: "Bearer 1:2:3" },
    body: { jsonrpc: "2.0", id: 1, method: "tools/list" } });
  assert.equal(bad.status, 401);
  const token = await connect(env, alice);
  const get = await call(worker, env, "/mcp", { headers: { authorization: `Bearer ${token}` } });
  assert.equal(get.status, 405);
  const batch = await call(worker, env, "/mcp", { method: "POST", headers: { authorization: `Bearer ${token}` },
    body: [{ jsonrpc: "2.0", id: 1, method: "ping" }] });
  assert.equal(batch.status, 400);
  const res = await call(worker, env, "/mcp", { method: "POST", headers: { authorization: `Bearer ${token}` },
    body: { jsonrpc: "2.0", id: 9, method: "tools/call", params: { name: "activate_config", arguments: {} } } });
  assert.equal((await res.json()).error.code, -32602);
});
