// SPDX-License-Identifier: AGPL-3.0-or-later
// BENCHAUTH1 (AER-8841): project grants (src/project_grants.ts) through the
// real Worker (test/support/worker.mjs). The owner keeps two bench projects,
// as on pyefis-dev; both are granted to the bench agent, a third project of
// the same owner is not. With the grant the bench agent lists, reads and
// saves; everything else stays the owner's; and the grant does nothing on qa
// or prod even though the row is there.

import { test, before } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import { bindings, loadWorker, sessionCookie, userCookie } from "./support/worker.mjs";

const SECRET = "grant-test-secret-0123456789abcdef";
const URL_BASE = "https://pyefis-dev.example";
const PROFILE = { profile: {} };
let app;

before(async () => { app = await loadWorker(); });

const call = (env, cookie, path, method = "GET", body) =>
  app.fetch(new Request(URL_BASE + path, {
    method,
    headers: { cookie, ...(body === undefined ? {} : { "content-type": "application/json" }) },
    body: body === undefined ? undefined : JSON.stringify(body),
  }), env, { waitUntil() {}, passThroughOnException() {} });

// Bill's two bench projects and one he does not share, each with a device,
// a saved v1 and an active profile; the bench agent logged in and granted
// the first two.
async function world() {
  const env = bindings({ ENV: "dev", DEV_AUTH: SECRET });
  const db = env.DB.sqlite;
  const owner = db.prepare("INSERT INTO users (email, name) VALUES ('bill@example.com', 'Bill') RETURNING id").get().id;
  const ids = {};
  for (const [project, device] of [["dev-panel1", "dev-pfd"], ["beelink_linux", "dev-pfd-beelink"], ["N-private", "pfd"]]) {
    const p = db.prepare("INSERT INTO projects (user_id, name) VALUES (?, ?) RETURNING id").get(owner, project).id;
    const d = db.prepare("INSERT INTO devices (project_id, name) VALUES (?, ?) RETURNING id").get(p, device).id;
    const key = `configs-dev/${owner}/${d}/v1.yaml`;
    db.prepare("INSERT INTO configs (device_id, version, yaml_r2_key) VALUES (?, 1, ?)").run(d, key);
    await env.CONFIGS.put(key, `screens: {}\n# ${device} v1\n`);
    db.prepare("INSERT INTO aircraft_profiles (project_id, version, json, active) VALUES (?, 1, ?, 1)")
      .run(p, JSON.stringify({ name: project }));
    ids[project] = { project: p, device: d };
  }
  const res = await app.fetch(new Request(URL_BASE + "/auth/bench/session", {
    method: "POST", headers: { authorization: `Bearer ${SECRET}` } }), env, { waitUntil() {} });
  const bench = (await res.json()).user.id;
  for (const name of ["dev-panel1", "beelink_linux"])
    db.prepare("INSERT INTO project_grants (project_id, user_id) VALUES (?, ?)").run(ids[name].project, bench);
  return { env, db, owner, bench, ids, benchCookie: sessionCookie(res), ownerCookie: userCookie(owner) };
}

const versions = (db, device) =>
  db.prepare("SELECT version FROM configs WHERE device_id = ? ORDER BY version").all(device).map((r) => r.version);

test("a grant lists both bench projects, reads their devices, configs and profile, and saves", async () => {
  const w = await world();
  const as = (path, method, body) => call(w.env, w.benchCookie, path, method, body);
  const projects = (await (await as("/api/projects")).json()).projects;
  assert.deepEqual(projects.map((p) => [p.name, p.granted]), [["dev-panel1", true], ["beelink_linux", true]]);

  const { project: p1, device: d1 } = w.ids["dev-panel1"];
  const listed = await (await as(`/api/projects/${p1}`)).json();
  assert.deepEqual(listed.devices.map((d) => [d.name, d.latest_version]), [["dev-pfd", 1]]);
  assert.deepEqual((await (await as(`/api/projects/${p1}/aircraft`)).json()).profile, { name: "dev-panel1" });
  assert.equal(await (await as(`/api/devices/${d1}/config`)).text(), "screens: {}\n# dev-pfd v1\n");
  assert.equal((await as(`/api/devices/${d1}/preferences`)).status, 200);

  const saved = await as(`/api/devices/${d1}/config`, "PUT", { yaml: "screens: {}\n# from the bench\n" });
  assert.equal(saved.status, 200);
  assert.equal((await saved.json()).version, 2);
  assert.deepEqual(versions(w.db, d1), [1, 2]);
  // Stored beside the owner's own saves, and served as the next pull's.
  const key = w.db.prepare("SELECT yaml_r2_key FROM configs WHERE device_id = ? AND version = 2").get(d1).yaml_r2_key;
  assert.equal(key, `configs-dev/${w.owner}/${d1}/v2.yaml`);
  const served = await as(`/api/devices/${d1}/config/served`);
  assert.equal(served.status, 200);
  assert.equal(served.headers.get("x-config-version"), "2");
  assert.match(await served.text(), /# from the bench/);

  // The other bench project's profile is its own: one bench never reads the other's.
  const { project: p2 } = w.ids["beelink_linux"];
  assert.deepEqual((await (await as(`/api/projects/${p2}/aircraft`)).json()).profile, { name: "beelink_linux" });
});

test("a project of the same owner with no grant is refused, and left alone", async () => {
  const w = await world();
  const as = (path, method, body) => call(w.env, w.benchCookie, path, method, body);
  const { project, device } = w.ids["N-private"];
  assert.equal((await as(`/api/devices/${device}/config`, "PUT", { yaml: "mine: now\n" })).status, 404);
  for (const path of [`/api/projects/${project}`, `/api/devices/${device}/config`,
    `/api/devices/${device}/config/served`, `/api/devices/${device}/preferences`, `/api/devices/${device}/instruments`]) {
    const res = await as(path);
    // /instruments answers an empty set rather than a 404 for any device it cannot see.
    if (path.endsWith("/instruments")) assert.deepEqual(await res.json(), { instruments: {} }, path);
    else assert.equal(res.status, 404, path);
  }
  assert.equal((await (await as(`/api/projects/${project}/aircraft`)).json()).profile, null);
  assert.deepEqual(versions(w.db, device), [1]);
});

test("a grant cannot delete, rename or re-own the project, touch its devices, change the profile, or pair", async () => {
  const w = await world();
  const as = (path, method, body) => call(w.env, w.benchCookie, path, method, body);
  const { project, device } = w.ids["dev-panel1"];
  const before = JSON.stringify({
    project: w.db.prepare("SELECT * FROM projects WHERE id = ?").get(project),
    devices: w.db.prepare("SELECT * FROM devices WHERE project_id = ?").all(project),
    profiles: w.db.prepare("SELECT * FROM aircraft_profiles WHERE project_id = ?").all(project),
  });
  for (const [method, path, body] of [
    ["DELETE", `/api/projects/${project}`],
    // There is no rename or re-own route at all; these prove it stays so.
    ["PATCH", `/api/projects/${project}`, { name: "renamed", user_id: w.bench }],
    ["PUT", `/api/projects/${project}`, { name: "renamed", user_id: w.bench }],
    ["DELETE", `/api/devices/${device}`],
    ["POST", `/api/projects/${project}/devices`, { name: "extra" }],
    ["PATCH", `/api/devices/${device}`, { aural: false, node_id: 3 }],
    ["PUT", `/api/projects/${project}/aircraft`, PROFILE],
    ["POST", `/api/projects/${project}/aircraft/activate/1`],
    ["POST", `/api/devices/${device}/pair`],
  ]) {
    const res = await as(path, method, body);
    assert.equal(res.status, 404, `${method} ${path}`);
  }
  const after = JSON.stringify({
    project: w.db.prepare("SELECT * FROM projects WHERE id = ?").get(project),
    devices: w.db.prepare("SELECT * FROM devices WHERE project_id = ?").all(project),
    profiles: w.db.prepare("SELECT * FROM aircraft_profiles WHERE project_id = ?").all(project),
  });
  assert.equal(after, before);
  assert.equal(w.db.prepare("SELECT user_id FROM projects WHERE id = ?").get(project).user_id, w.owner);
});

for (const [label, vars] of [["qa", { ENV: "qa" }], ["prod", { ENV: "prod" }], ["ENV unset (prod)", { ENV: undefined }]]) {
  test(`on ${label} the grant row does nothing`, async () => {
    const w = await world();
    // The same database, rows and signed session, on another environment.
    const env = { ...w.env, ...vars };
    const as = (path, method, body) => call(env, w.benchCookie, path, method, body);
    const { project, device } = w.ids["dev-panel1"];
    assert.deepEqual((await (await as("/api/projects")).json()).projects, []);
    assert.equal((await as(`/api/projects/${project}`)).status, 404);
    assert.equal((await (await as(`/api/projects/${project}/aircraft`)).json()).profile, null);
    assert.equal((await as(`/api/devices/${device}/config`)).status, 404);
    assert.equal((await as(`/api/devices/${device}/config/served`)).status, 404);
    assert.equal((await as(`/api/devices/${device}/preferences`)).status, 404);
    assert.equal((await as(`/api/devices/${device}/config`, "PUT", { yaml: "screens: {}\n" })).status, 404);
    assert.deepEqual(versions(w.db, device), [1]);
  });
}

test("the owner still sees, saves and runs a granted project, and it is not marked shared to them", async () => {
  const w = await world();
  const as = (path, method, body) => call(w.env, w.ownerCookie, path, method, body);
  const projects = (await (await as("/api/projects")).json()).projects;
  assert.deepEqual(projects.map((p) => p.name).sort(), ["N-private", "beelink_linux", "dev-panel1"]);
  assert.ok(projects.every((p) => !("granted" in p)));
  const { project, device } = w.ids["dev-panel1"];
  assert.equal((await (await as(`/api/devices/${device}/config`, "PUT", { yaml: "screens: {}\n" })).json()).version, 2);
  // The owner-only operations the grant is refused still work for the owner.
  assert.equal((await as(`/api/projects/${project}/aircraft`, "PUT", PROFILE)).status, 200);
  assert.equal((await as(`/api/devices/${device}/pair`, "POST")).status, 200);
  assert.equal((await as(`/api/devices/${device}`, "DELETE")).status, 200);
  assert.equal((await as(`/api/devices/${device}`, "DELETE")).status, 404);
  assert.equal((await as(`/api/projects/${project}`, "DELETE")).status, 200);
  // Deleting the project takes its grant with it.
  assert.equal(w.db.prepare("SELECT COUNT(*) AS n FROM project_grants WHERE project_id = ?").get(project).n, 0);
});

// docs/bench_login.md step 4, read from the page and run as written, on a
// database where no agent has logged in yet: the login then lands on the user
// it made and sees exactly projects 1 and 2.
test("the runbook's grant statement, run before any bench login, grants projects 1 and 2", async () => {
  const doc = readFileSync(new URL("../../docs/bench_login.md", import.meta.url), "utf8");
  const blocks = [...doc.matchAll(/--command \\\n\s*"([^"]*INSERT OR IGNORE INTO project_grants[^"]*)"/g)];
  assert.equal(blocks.length, 1, "one grant statement in docs/bench_login.md");
  const env = bindings({ ENV: "dev", DEV_AUTH: SECRET });
  const db = env.DB.sqlite;
  const owner = db.prepare("INSERT INTO users (email, name) VALUES ('bill@example.com', 'Bill') RETURNING id").get().id;
  for (const name of ["dev-panel1", "beelink_linux", "N-private"])
    db.prepare("INSERT INTO projects (user_id, name) VALUES (?, ?)").run(owner, name);
  db.exec(blocks[0][1]);
  db.exec(blocks[0][1]); // a second run changes nothing
  assert.equal(db.prepare("SELECT COUNT(*) AS n FROM project_grants").get().n, 2);
  const res = await app.fetch(new Request(URL_BASE + "/auth/bench/session", {
    method: "POST", headers: { authorization: `Bearer ${SECRET}` } }), env, { waitUntil() {} });
  assert.equal(res.status, 200);
  assert.equal(db.prepare("SELECT COUNT(*) AS n FROM users").get().n, 2);
  const projects = (await (await call(env, sessionCookie(res), "/api/projects")).json()).projects;
  assert.deepEqual(projects.map((p) => [p.id, p.name]), [[1, "dev-panel1"], [2, "beelink_linux"]]);
});
