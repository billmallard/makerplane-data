// SPDX-License-Identifier: AGPL-3.0-or-later
// AGCFG1e (makerplane-data#469): one service layer for people and agents
// (src/configs.ts, src/profiles.ts), and only a person can activate. /api
// reaches the services through requireUser's session principal, which the
// rest of the suite exercises unchanged. Here the services are called
// directly with an OAuth principal, the kind /mcp will hold (AGCFG1f): it is
// refused activation of a config and of a profile, whatever its scopes, and
// the device keeps being served what a person last activated.

import { test, before } from "node:test";
import assert from "node:assert/strict";

import { bindings, loadModule, loadWorker, userCookie } from "./support/worker.mjs";

let app, configs, profiles;
before(async () => {
  app = await loadWorker();
  configs = await loadModule("src/configs.ts");
  profiles = await loadModule("src/profiles.ts");
});

const call = (env, path, { uid, method = "GET", body, headers = {} } = {}) =>
  app.fetch(new Request("https://pyefis-dev.example" + path, {
    method,
    headers: { ...(uid ? { cookie: userCookie(uid) } : {}),
      ...(body ? { "content-type": "application/json" } : {}), ...headers },
    body: body ? JSON.stringify(body) : undefined,
  }), env, { waitUntil() {} });

// A panel that places no instruments, told apart by its screen name.
const panel = (name) => `screens:\n  ${name}:\n    instruments: []\n`;
const profile = (name) => ({ profile: { schema_version: 1, meta: { aircraft_name: name }, values: {} } });

const person = (userId) => ({ userId, kind: "session", scopes: ["read", "draft"] });
const agent = (userId, scopes = ["read", "draft"]) => ({ userId, kind: "oauth", scopes });

// An owner's device, paired, with v1 active and v2 a draft; a profile with v1
// active and v2 a draft. All of it written by the person through /api.
async function world() {
  const env = bindings({ ENV: "dev" });
  const db = env.DB.sqlite;
  const user = (email) => db.prepare("INSERT INTO users (email) VALUES (?) RETURNING id").get(email).id;
  const owner = user("owner@example.com"), stranger = user("stranger@example.com");
  const project = db.prepare("INSERT INTO projects (user_id, name) VALUES (?, 'N123') RETURNING id").get(owner).id;
  const device = db.prepare("INSERT INTO devices (project_id, name) VALUES (?, 'pfd') RETURNING id").get(project).id;
  const { claim_code } = await (await call(env, `/api/devices/${device}/pair`, { uid: owner, method: "POST" })).json();
  const { device_token } = await (await call(env, "/device/pair", { method: "POST", body: { claim_code } })).json();
  const put = (path, body) => call(env, path, { uid: owner, method: "PUT", body });
  for (const [path, body] of [
    [`/api/devices/${device}/config`, { yaml: panel("ONE") }],
    [`/api/devices/${device}/config`, { yaml: panel("TWO"), activate: false }],
    [`/api/projects/${project}/aircraft`, profile("First")],
    [`/api/projects/${project}/aircraft`, { ...profile("Second"), activate: false }],
  ]) {
    const res = await put(path, body);
    assert.equal(res.status, 200, await res.clone().text());
  }
  const pull = async () => {
    const res = await call(env, "/device/config", { headers: { authorization: `Bearer ${device_token}` } });
    return { version: res.headers.get("x-config-version"), text: await res.text() };
  };
  const activeProfile = async () => (await profiles.getProfile(env, person(owner), project)).profile.version;
  return { env, owner, stranger, project, device, pull, activeProfile };
}

test("an agent cannot activate a config version; a person can", async () => {
  const w = await world();
  const refused = await configs.activateConfig(w.env, agent(w.owner), w.device, 2);
  assert.equal(refused.ok, false);
  assert.equal(refused.status, 403);
  assert.match(refused.body.error, /only a signed-in person/);
  assert.equal((await w.pull()).version, "1", "the device is still served the person's v1");
  // The same call as a person goes through, so the 403 is the kind, not the call.
  assert.deepEqual(await configs.activateConfig(w.env, person(w.owner), w.device, 2),
    { ok: true, active_version: 2 });
  assert.equal((await w.pull()).version, "2");
});

test("an agent cannot activate a profile version; a person can", async () => {
  const w = await world();
  const before = (await w.pull()).text;
  assert.match(before, /First/);
  const refused = await profiles.activateProfile(w.env, agent(w.owner), w.project, 2);
  assert.equal(refused.ok, false);
  assert.equal(refused.status, 403);
  assert.match(refused.body.error, /only a signed-in person/);
  assert.equal(await w.activeProfile(), 1);
  assert.equal((await w.pull()).text, before, "the served config is unchanged");
  assert.deepEqual(await profiles.activateProfile(w.env, person(w.owner), w.project, 2), { ok: true });
  assert.equal(await w.activeProfile(), 2);
  assert.match((await w.pull()).text, /Second/);
});

test("an agent's save is a draft: activate true is refused, absent stores a draft", async () => {
  const w = await world();
  const a = agent(w.owner);
  // Asked to go live: refused, and nothing is stored.
  const live = await configs.saveConfig(w.env, a, w.device, { yaml: panel("AGENT"), activate: true });
  assert.equal(live.status, 403);
  const liveProfile = await profiles.saveProfile(w.env, a, w.project, { ...profile("Agent"), activate: true });
  assert.equal(liveProfile.status, 403);
  const newest = await configs.getConfig(w.env, a, w.device, "newest");
  assert.equal(newest.cfg.version, 2, "no v3 was written");
  assert.equal((await profiles.listProfileVersions(w.env, a, w.project)).versions.length, 2);
  // No flag: a draft, which the device is not served.
  assert.deepEqual(await configs.saveConfig(w.env, a, w.device, { yaml: panel("AGENT") }),
    { ok: true, version: 3, active: false });
  assert.deepEqual(await profiles.saveProfile(w.env, a, w.project, profile("Agent")),
    { ok: true, version: 3, active: false });
  const pulled = await w.pull();
  assert.equal(pulled.version, "1");
  assert.match(pulled.text, /First/);
  // A person's save with no flag still goes live, as Save always has.
  assert.deepEqual(await configs.saveConfig(w.env, person(w.owner), w.device, { yaml: panel("FOUR") }),
    { ok: true, version: 4, active: true });
});

test("an agent goes through the same ownership and validation checks as a person", async () => {
  const w = await world();
  // Not the caller's device or project.
  assert.equal((await configs.getConfig(w.env, agent(w.stranger), w.device, "newest")).status, 404);
  assert.equal((await configs.saveConfig(w.env, agent(w.stranger), w.device, { yaml: panel("X") })).status, 404);
  assert.equal((await profiles.saveProfile(w.env, agent(w.stranger), w.project, profile("X"))).status, 404);
  assert.equal((await profiles.getProfile(w.env, agent(w.stranger), w.project)).profile, null);
  // The same refusals a person's save gets.
  const empty = await configs.saveConfig(w.env, agent(w.owner), w.device, { yaml: "" });
  assert.deepEqual([empty.status, empty.body], [400, { error: "yaml required" }]);
  const bad = await profiles.saveProfile(w.env, agent(w.owner), w.project, {});
  assert.equal(bad.status, 400);
  assert.equal((await configs.validateConfig(w.env, agent(w.owner), panel("OK"))).ok, true);
  assert.equal(profiles.validateProfile(agent(w.owner), profile("OK")).ok, true);
});

test("a grant without the draft scope can read but not save", async () => {
  const w = await world();
  const reader = agent(w.owner, ["read"]);
  const got = await configs.getConfig(w.env, reader, w.device, "active");
  assert.equal(got.ok, true);
  assert.equal(got.cfg.version, 1);
  const saved = await configs.saveConfig(w.env, reader, w.device, { yaml: panel("R"), activate: false });
  assert.deepEqual([saved.status, saved.body], [403, { error: "this sign-in has no draft scope" }]);
  assert.equal((await profiles.saveProfile(w.env, reader, w.project, profile("R"))).status, 403);
  const none = agent(w.owner, []);
  assert.equal((await configs.getConfig(w.env, none, w.device, "active")).status, 403);
  assert.equal((await profiles.getProfile(w.env, none, w.project)).status, 403);
});
