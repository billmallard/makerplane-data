// SPDX-License-Identifier: AGPL-3.0-or-later
// BENCHAUTH1: the dev-only bench login (src/bench_auth.ts) and what the
// session it mints can reach, through the real Worker (test/support/worker.mjs).
//
// Every refusal is a 404: prod (ENV set or unset), qa, no DEV_AUTH, a short
// DEV_AUTH, no or a wrong bearer. With the right secret on dev the session is
// the bench agent's, and without a grant (project_grants.test.mjs) it reaches
// only its own projects' devices: a save on another user's device is refused
// and leaves that device's versions alone.

import { test, before } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import { bindings, loadWorker, sessionCookie } from "./support/worker.mjs";

const SECRET = "s".repeat(24) + "-bench-secret-0123456789";
const URL_BASE = "https://pyefis-dev.example";
let app;

before(async () => { app = await loadWorker(); });

const call = (env, path, init = {}) =>
  app.fetch(new Request(URL_BASE + path, init), env, { waitUntil() {}, passThroughOnException() {} });

const login = (env, bearer) =>
  call(env, "/auth/bench/session", {
    method: "POST",
    headers: bearer === undefined ? {} : { authorization: bearer },
  });

const userCount = (env) => env.DB.sqlite.prepare("SELECT COUNT(*) AS n FROM users").get().n;

for (const [label, vars] of [
  ["ENV=prod", { ENV: "prod", DEV_AUTH: SECRET }],
  ["ENV unset (prod)", { DEV_AUTH: SECRET }],
  ["ENV=qa", { ENV: "qa", DEV_AUTH: SECRET }],
  ["dev without DEV_AUTH", { ENV: "dev" }],
  ["dev with a DEV_AUTH shorter than 32", { ENV: "dev", DEV_AUTH: "short-secret" }],
]) {
  test(`404 and no session on ${label}, even with the matching bearer`, async () => {
    const env = bindings(vars);
    const res = await login(env, `Bearer ${vars.DEV_AUTH ?? SECRET}`);
    assert.equal(res.status, 404);
    assert.equal(sessionCookie(res), null);
    assert.equal(userCount(env), 0);
  });
}

for (const [label, bearer] of [
  ["no authorization header", undefined],
  ["a wrong secret", `Bearer ${SECRET}x`],
  ["the secret without the Bearer scheme", SECRET],
  ["the secret under another scheme", `Digest ${SECRET}`],
  ["an empty bearer", "Bearer "],
]) {
  test(`404 and no session on dev with ${label}`, async () => {
    const env = bindings({ ENV: "dev", DEV_AUTH: SECRET });
    const res = await login(env, bearer);
    assert.equal(res.status, 404);
    assert.equal(sessionCookie(res), null);
    assert.equal(userCount(env), 0);
  });
}

// The second gate's other half: DEV_AUTH is a per-env secret, so it must never
// appear in wrangler.jsonc (a committed, plaintext var would reach every env
// that inherits it), and only the dev env may say ENV=dev.
test("wrangler.jsonc sets no DEV_AUTH anywhere, and ENV=dev only on the dev env", () => {
  const text = readFileSync(new URL("../wrangler.jsonc", import.meta.url), "utf8");
  assert.doesNotMatch(text, /DEV_AUTH/);
  const cfg = JSON.parse(text.replace(/^\s*\/\/.*$/gm, ""));
  assert.equal(cfg.vars.ENV, "prod");
  for (const [name, env] of Object.entries(cfg.env))
    assert.equal(env.vars.ENV === "dev", name === "dev", `env.${name} ENV=${env.vars.ENV}`);
});

test("the right secret on dev mints a one-hour session for the bench agent", async () => {
  const env = bindings({ ENV: "dev", DEV_AUTH: SECRET });
  const res = await login(env, `Bearer ${SECRET}`);
  assert.equal(res.status, 200);
  const body = await res.json();
  assert.equal(body.user.email, "bench-agent@bench.invalid");
  assert.equal(body.expires_in, 3600);
  assert.match(res.headers.get("set-cookie"), /Max-Age=3600/);
  const me = await call(env, "/api/me", { headers: { cookie: sessionCookie(res) } });
  assert.equal(me.status, 200);
  assert.equal((await me.json()).user.email, "bench-agent@bench.invalid");
  // A second login is the same user, not a new one.
  const again = await (await login(env, `Bearer ${SECRET}`)).json();
  assert.equal(again.user.id, body.user.id);
  assert.equal(userCount(env), 1);
});

test("the bench session saves on its own Bench device and is refused on another user's", async () => {
  const env = bindings({ ENV: "dev", DEV_AUTH: SECRET });
  const db = env.DB.sqlite;
  // Someone else's aircraft: a user, a project, a device with one saved version.
  const owner = db.prepare("INSERT INTO users (email, name) VALUES ('owner@example.com', 'Owner') RETURNING id").get().id;
  const theirProject = db.prepare("INSERT INTO projects (user_id, name) VALUES (?, 'N123') RETURNING id").get(owner).id;
  const theirDevice = db.prepare("INSERT INTO devices (project_id, name) VALUES (?, 'device 1') RETURNING id").get(theirProject).id;
  db.prepare("INSERT INTO configs (device_id, version, yaml_r2_key) VALUES (?, 1, 'configs-dev/x/v1.yaml')").run(theirDevice);
  await env.CONFIGS.put("configs-dev/x/v1.yaml", "theirs: true\n");

  const cookie = sessionCookie(await login(env, `Bearer ${SECRET}`));
  const json = (path, method, body) => call(env, path, {
    method, headers: { cookie, "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

  const project = (await (await json("/api/projects", "POST", { name: "Bench" })).json()).project;
  const device = (await (await json(`/api/projects/${project.id}/devices`, "POST", { name: "Pi 5" })).json()).device;
  const saved = await json(`/api/devices/${device.id}/config`, "PUT", { yaml: "screens: {}\n" });
  assert.equal(saved.status, 200);
  assert.equal((await saved.json()).version, 1);

  // Only the Bench project is visible.
  const projects = (await (await json("/api/projects", "GET")).json()).projects;
  assert.deepEqual(projects.map((p) => p.name), ["Bench"]);

  // Another user's device: no save, no read, no pairing code, no project.
  const refused = await json(`/api/devices/${theirDevice}/config`, "PUT", { yaml: "mine: now\n" });
  assert.equal(refused.status, 404);
  assert.equal((await json(`/api/devices/${theirDevice}/config`, "GET")).status, 404);
  assert.equal((await json(`/api/devices/${theirDevice}/pair`, "POST")).status, 404);
  assert.equal((await json(`/api/projects/${theirProject}`, "GET")).status, 404);
  const theirs = db.prepare("SELECT version FROM configs WHERE device_id = ?").all(theirDevice);
  assert.deepEqual(theirs.map((r) => r.version), [1]);
  assert.equal(await (await env.CONFIGS.get("configs-dev/x/v1.yaml")).text(), "theirs: true\n");
});
