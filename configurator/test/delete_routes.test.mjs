// SPDX-License-Identifier: AGPL-3.0-or-later
// DELETE /api/projects/:id and DELETE /api/devices/:id through the real Worker
// (test/support/worker.mjs). Both are scoped to the caller's own projects, and
// a delete that removes nothing -- someone else's row, or one already gone --
// answers 404, not ok: an "ok" told the caller a refused delete had happened.

import { test, before } from "node:test";
import assert from "node:assert/strict";

import { bindings, loadWorker, userCookie } from "./support/worker.mjs";

let app;
before(async () => { app = await loadWorker(); });

const del = (env, uid, path) => app.fetch(new Request("https://pyefis-dev.example" + path,
  { method: "DELETE", headers: { cookie: userCookie(uid) } }), env, { waitUntil() {} });

function world() {
  const env = bindings({ ENV: "dev" });
  const db = env.DB.sqlite;
  const user = (email) => db.prepare("INSERT INTO users (email) VALUES (?) RETURNING id").get(email).id;
  const owner = user("owner@example.com"), stranger = user("stranger@example.com");
  const project = db.prepare("INSERT INTO projects (user_id, name) VALUES (?, 'N123') RETURNING id").get(owner).id;
  const device = db.prepare("INSERT INTO devices (project_id, name) VALUES (?, 'pfd') RETURNING id").get(project).id;
  const count = (table) => db.prepare(`SELECT COUNT(*) AS n FROM ${table}`).get().n;
  return { env, owner, stranger, project, device, count };
}

test("another user's delete is a 404 and removes nothing", async () => {
  const w = world();
  assert.equal((await del(w.env, w.stranger, `/api/devices/${w.device}`)).status, 404);
  assert.equal((await del(w.env, w.stranger, `/api/projects/${w.project}`)).status, 404);
  assert.equal(w.count("devices"), 1);
  assert.equal(w.count("projects"), 1);
});

test("the owner's delete is ok once, then a 404", async () => {
  const w = world();
  const dev = await del(w.env, w.owner, `/api/devices/${w.device}`);
  assert.equal(dev.status, 200);
  assert.deepEqual(await dev.json(), { ok: true });
  assert.equal(w.count("devices"), 0);
  assert.equal((await del(w.env, w.owner, `/api/devices/${w.device}`)).status, 404);
  assert.equal((await del(w.env, w.owner, `/api/projects/${w.project}`)).status, 200);
  assert.equal(w.count("projects"), 0);
  assert.equal((await del(w.env, w.owner, `/api/projects/${w.project}`)).status, 404);
});
