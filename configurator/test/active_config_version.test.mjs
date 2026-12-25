// SPDX-License-Identifier: AGPL-3.0-or-later
// AGCFG1c (makerplane-data#448): a device is served its active config version,
// not the newest save, through the real Worker (test/support/worker.mjs). A
// save activates by default, so the editor's Save works as it always has;
// `activate: false` stores a draft the pull never returns until
// POST /api/devices/:id/config/activate/:v. Migration 0004 fills the pointer
// in from the newest save, so no device changes what it is served at deploy.
// Aircraft profile saves take the same flag.

import { test, before } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { DatabaseSync } from "node:sqlite";

import { bindings, loadWorker, userCookie } from "./support/worker.mjs";

const MIGRATIONS = join(dirname(fileURLToPath(import.meta.url)), "..", "migrations");

let app;
before(async () => { app = await loadWorker(); });

const call = (env, path, { uid, method = "GET", body, headers = {} } = {}) =>
  app.fetch(new Request("https://pyefis-dev.example" + path, {
    method,
    headers: { ...(uid ? { cookie: userCookie(uid) } : {}),
      ...(body ? { "content-type": "application/json" } : {}), ...headers },
    body: body ? JSON.stringify(body) : undefined,
  }), env, { waitUntil() {} });

// A panel that places no instruments: stored without a schema to check it
// against, and told apart by its screen name.
const panel = (name) => `screens:\n  ${name}:\n    instruments: []\n`;

async function world() {
  const env = bindings({ ENV: "dev" });
  const db = env.DB.sqlite;
  const user = (email) => db.prepare("INSERT INTO users (email) VALUES (?) RETURNING id").get(email).id;
  const owner = user("owner@example.com"), stranger = user("stranger@example.com");
  const project = db.prepare("INSERT INTO projects (user_id, name) VALUES (?, 'N123') RETURNING id").get(owner).id;
  const device = db.prepare("INSERT INTO devices (project_id, name) VALUES (?, 'pfd') RETURNING id").get(project).id;
  // Pair it the way a device does: claim code from the owner, token from /device/pair.
  const { claim_code } = await (await call(env, `/api/devices/${device}/pair`, { uid: owner, method: "POST" })).json();
  const { device_token } = await (await call(env, "/device/pair", { method: "POST", body: { claim_code } })).json();
  const save = async (name, extra = {}) =>
    call(env, `/api/devices/${device}/config`, { uid: owner, method: "PUT", body: { yaml: panel(name), ...extra } });
  const pull = () => call(env, "/device/config", { headers: { authorization: `Bearer ${device_token}` } });
  return { env, db, owner, stranger, project, device, save, pull };
}

test("migration 0004 fills the active version in from the newest save", () => {
  const db = new DatabaseSync(":memory:");
  const files = readdirSync(MIGRATIONS).filter((n) => n.endsWith(".sql")).sort();
  const at = files.indexOf("0004_active_config_version.sql");
  assert.ok(at > 0, "migration 0004 exists");
  for (const f of files.slice(0, at)) db.exec(readFileSync(join(MIGRATIONS, f), "utf8"));
  // Yesterday's database: two devices with saves (out of order), one with none.
  const u = db.prepare("INSERT INTO users (email) VALUES ('a@example.com') RETURNING id").get().id;
  const p = db.prepare("INSERT INTO projects (user_id, name) VALUES (?, 'N1') RETURNING id").get(u).id;
  const dev = (n) => db.prepare("INSERT INTO devices (project_id, name) VALUES (?, ?) RETURNING id").get(p, n).id;
  const a = dev("a"), b = dev("b"), none = dev("none");
  const cfg = db.prepare("INSERT INTO configs (device_id, version, yaml_r2_key) VALUES (?, ?, 'k')");
  for (const v of [1, 3, 2]) cfg.run(a, v);
  cfg.run(b, 1);
  for (const f of files.slice(at)) db.exec(readFileSync(join(MIGRATIONS, f), "utf8"));
  const active = (id) => db.prepare("SELECT active_config_version AS v, config_activated_at AS at FROM devices WHERE id = ?").get(id);
  assert.equal(active(a).v, 3);
  assert.equal(active(b).v, 1);
  assert.equal(active(none).v, null);
  // When it became active: the newest save's time, as the dashboard read it before.
  const newest = (id) => db.prepare("SELECT created_at FROM configs WHERE device_id = ? ORDER BY version DESC LIMIT 1").get(id).created_at;
  assert.equal(active(a).at, newest(a));
  assert.equal(active(none).at, null);
});

test("a save activates by default: the pull serves it, as Save always has", async () => {
  const w = await world();
  const s1 = await w.save("ONE");
  assert.equal(s1.status, 200);
  assert.deepEqual(await s1.json(), { ok: true, version: 1, active: true });
  let res = await w.pull();
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("x-config-version"), "1");
  assert.match(await res.text(), /ONE:/);
  assert.equal((await w.save("TWO", { activate: true })).status, 200);
  res = await w.pull();
  assert.equal(res.headers.get("x-config-version"), "2");
  assert.match(await res.text(), /TWO:/);
});

test("a draft is not served until it is activated", async () => {
  const w = await world();
  await w.save("ONE");
  const draft = await w.save("DRAFT", { activate: false });
  assert.deepEqual(await draft.json(), { ok: true, version: 2, active: false });

  // The device keeps the active version while the newer draft exists.
  let res = await w.pull();
  assert.equal(res.headers.get("x-config-version"), "1");
  const body = await res.text();
  assert.match(body, /ONE:/);
  assert.doesNotMatch(body, /DRAFT/);
  const etag = res.headers.get("etag");
  assert.equal((await w.pull()).headers.get("etag"), etag);

  // The editor opens the newest save, and is told which version the device runs.
  res = await call(w.env, `/api/devices/${w.device}/config`, { uid: w.owner });
  assert.equal(res.headers.get("x-config-version"), "2");
  assert.equal(res.headers.get("x-active-version"), "1");
  assert.match(await res.text(), /DRAFT:/);
  res = await call(w.env, `/api/devices/${w.device}/config?version=1`, { uid: w.owner });
  assert.match(await res.text(), /ONE:/);

  // The download is what the next pull receives: the active version, same ETag.
  res = await call(w.env, `/api/devices/${w.device}/config/served`, { uid: w.owner });
  assert.equal(res.headers.get("x-config-version"), "1");
  assert.equal(res.headers.get("etag"), etag);
  // ... and a draft is previewed composed the same way, naming its version.
  res = await call(w.env, `/api/devices/${w.device}/config/served?version=2`, { uid: w.owner });
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("x-config-version"), "2");
  assert.equal(res.headers.get("x-active-version"), "1");
  assert.match(res.headers.get("content-disposition"), /-v2\.yaml/);
  const draftEtag = res.headers.get("etag");
  assert.notEqual(draftEtag, etag);

  // The dashboard sees both numbers.
  const { devices } = await (await call(w.env, `/api/projects/${w.project}`, { uid: w.owner })).json();
  assert.equal(devices[0].latest_version, 2);
  assert.equal(devices[0].active_version, 1);
  assert.ok(devices[0].active_config_at);

  // Activated, it is what the device pulls, byte for byte the preview.
  res = await call(w.env, `/api/devices/${w.device}/config/activate/2`, { uid: w.owner, method: "POST" });
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { ok: true, active_version: 2 });
  res = await w.pull();
  assert.equal(res.headers.get("x-config-version"), "2");
  assert.equal(res.headers.get("etag"), draftEtag);
  assert.match(await res.text(), /DRAFT:/);

  // And an earlier version can be activated again (a rollback).
  await call(w.env, `/api/devices/${w.device}/config/activate/1`, { uid: w.owner, method: "POST" });
  assert.equal((await w.pull()).headers.get("x-config-version"), "1");
});

test("a device whose only save is a draft has no config to pull", async () => {
  const w = await world();
  await w.save("DRAFT", { activate: false });
  const res = await w.pull();
  assert.equal(res.status, 404);
  assert.deepEqual(await res.json(), { error: "no config yet" });
  assert.equal((await call(w.env, `/api/devices/${w.device}/config/served`, { uid: w.owner })).status, 404);
  // The editor still opens the draft.
  const opened = await call(w.env, `/api/devices/${w.device}/config`, { uid: w.owner });
  assert.equal(opened.status, 200);
  assert.equal(opened.headers.get("x-active-version"), null);
});

test("activate is the owner's, of a version that exists", async () => {
  const w = await world();
  await w.save("ONE");
  await w.save("DRAFT", { activate: false });
  const post = (uid, v) => call(w.env, `/api/devices/${w.device}/config/activate/${v}`, { uid, method: "POST" });
  assert.equal((await post(w.stranger, 2)).status, 404);
  assert.equal((await post(w.owner, 9)).status, 404);
  assert.equal((await post(w.owner, "0")).status, 400);
  assert.equal((await post(w.owner, "two")).status, 400);
  assert.equal((await post(undefined, 2)).status, 401);
  assert.equal((await w.pull()).headers.get("x-config-version"), "1");
});

test("a save's activate flag must be a boolean, and nothing is stored when it is not", async () => {
  const w = await world();
  for (const activate of ["false", 0, null]) {
    const res = await w.save("BAD", { activate });
    assert.equal(res.status, 400, JSON.stringify(activate));
  }
  assert.equal(w.db.prepare("SELECT COUNT(*) AS n FROM configs").get().n, 0);
  assert.equal((await call(w.env, `/api/devices/${w.device}/config?version=abc`, { uid: w.owner })).status, 400);
});

test("a profile saved as a draft leaves the active profile, and the served config, alone", async () => {
  const w = await world();
  await w.save("ONE");
  const put = (profile, extra = {}) => call(w.env, `/api/projects/${w.project}/aircraft`,
    { uid: w.owner, method: "PUT", body: { profile, ...extra } });
  const first = { schema_version: 1, meta: { aircraft_name: "First" }, values: {} };
  let res = await put(first);
  assert.equal(res.status, 200, await res.clone().text());
  assert.deepEqual(await res.json(), { ok: true, version: 1, active: true });
  const before = await w.pull();
  const etag = before.headers.get("etag");
  assert.match(await before.text(), /First/);

  res = await put({ ...first, meta: { aircraft_name: "Second" } }, { activate: false });
  assert.deepEqual(await res.json(), { ok: true, version: 2, active: false });
  const got = await (await call(w.env, `/api/projects/${w.project}/aircraft`, { uid: w.owner })).json();
  assert.equal(got.version, 1);
  const after = await w.pull();
  assert.equal(after.headers.get("etag"), etag);
  assert.doesNotMatch(await after.text(), /Second/);
  const { versions } = await (await call(w.env, `/api/projects/${w.project}/aircraft/versions`, { uid: w.owner })).json();
  assert.deepEqual(versions.map((v) => [v.version, v.active]), [[2, 0], [1, 1]]);
  assert.equal((await put(first, { activate: "yes" })).status, 400);

  // The existing activate route makes the draft live.
  await call(w.env, `/api/projects/${w.project}/aircraft/activate/2`, { uid: w.owner, method: "POST" });
  const live = await w.pull();
  assert.notEqual(live.headers.get("etag"), etag);
  assert.match(await live.text(), /Second/);
});
