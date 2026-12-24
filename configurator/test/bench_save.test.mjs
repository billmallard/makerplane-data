// SPDX-License-Identifier: AGPL-3.0-or-later
// BENCHAUTH1: tools/bench_save.mjs against the real Worker
// (test/support/worker.mjs), the way an agent runs it: log in, find a bench
// device across the projects granted to the bench agent, save a design that
// uses a described instrument, and read back what the device would pull.

import { test, before } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { bindings, loadWorker } from "./support/worker.mjs";
import { checkBase, main } from "../tools/bench_save.mjs";

const SECRET = "bench-save-test-secret-0123456789abcdef";
const BASE = "http://localhost:8787";
const DIAL = new URL("./fixtures/described_test_dial.yaml", import.meta.url).pathname;
let app;

before(async () => { app = await loadWorker(); });

function harness(vars = { ENV: "dev", DEV_AUTH: SECRET }) {
  const env = bindings(vars);
  const fetch = (url, init) => app.fetch(new Request(url, init), env, { waitUntil() {}, passThroughOnException() {} });
  const lines = [];
  const run = (...argv) => main(["--base", BASE, ...argv],
    { env: { PYEFIS_DEV_AUTH: SECRET }, fetch, log: (l) => lines.push(l) });
  return { env, fetch, lines, run };
}

// The pyEfis-dev layout: the owner's two bench projects, granted to the
// bench agent, with the never-paired placeholders that share one name, and a
// project of the same owner that is not granted.
async function benches(h) {
  const db = h.env.DB.sqlite;
  const bench = (await (await h.fetch(`${BASE}/auth/bench/session`, {
    method: "POST", headers: { authorization: `Bearer ${SECRET}` } })).json()).user.id;
  const owner = db.prepare("INSERT INTO users (email, name) VALUES ('bill@example.com', 'Bill') RETURNING id").get().id;
  const project = (name, grant) => {
    const id = db.prepare("INSERT INTO projects (user_id, name) VALUES (?, ?) RETURNING id").get(owner, name).id;
    if (grant) db.prepare("INSERT INTO project_grants (project_id, user_id) VALUES (?, ?)").run(id, bench);
    return id;
  };
  const device = (projectId, name) =>
    db.prepare("INSERT INTO devices (project_id, name) VALUES (?, ?) RETURNING id").get(projectId, name).id;
  const p1 = project("dev-panel1", true), p2 = project("beelink_linux", true), p3 = project("N-private", false);
  const ids = { pi: device(p1, "dev-pfd"), beelink: device(p2, "dev-pfd-beelink"), private: device(p3, "private-pfd") };
  for (let i = 0; i < 3; i++) device(p1, "placeholder_device");
  return { owner, bench, ids };
}

test("only pyefis-dev and a local server are accepted as --base", () => {
  assert.equal(checkBase("https://pyefis-dev.aerocommons.org/x"), "https://pyefis-dev.aerocommons.org");
  assert.equal(checkBase("http://localhost:8787"), "http://localhost:8787");
  for (const bad of ["https://pyefis.aerocommons.org", "https://pyefis-qa.aerocommons.org",
    "http://pyefis-dev.aerocommons.org", "https://pyefis-dev.aerocommons.org.evil.example"])
    assert.throws(() => checkBase(bad), /pyefis-dev only/, bad);
});

test("a refused login names the HTTP status and never prints the secret", async () => {
  const h = harness({ ENV: "prod", DEV_AUTH: SECRET });
  await assert.rejects(h.run("devices"), (e) => /HTTP 404/.test(e.message) && !e.message.includes(SECRET));
  assert.deepEqual(h.lines, []);
});

test("list the bench devices of both granted projects, save a design with a described instrument, and serve it", async () => {
  const h = harness();
  const { owner, ids } = await benches(h);
  // The editor schema the save checks described types against (rule B9).
  await h.env.CONFIGS.put("assets/editor/dev/schema.json", JSON.stringify({ instruments: { arc_gauge: {} } }));
  await h.run("devices");
  const listed = h.lines.slice(1).map((l) => /device \d+ "([^"]+)" {2}project \d+ "([^"]+)"/.exec(l).slice(1).join(" in "));
  assert.deepEqual(listed, ["dev-pfd in dev-panel1", ...Array(3).fill("placeholder_device in dev-panel1"),
    "dev-pfd-beelink in beelink_linux"]);

  const dir = mkdtempSync(join(tmpdir(), "bench-save-"));
  const design = join(dir, "design.yaml");
  writeFileSync(design, "screens:\n  PFD:\n    instruments:\n      - type: user.test_dial\n        row: 0\n        column: 0\n");
  await h.run("save", "dev-pfd", design, "--instrument", DIAL);
  assert.match(h.lines.at(-1), /^saved v1 on device \d+ "dev-pfd" \(project \d+ "dev-panel1", http:\/\/localhost:8787\)$/);
  await h.run("save", String(ids.beelink), design, "--instrument", DIAL);
  assert.match(h.lines.at(-1), /^saved v1 on device \d+ "dev-pfd-beelink" \(project \d+ "beelink_linux", /);
  await h.run("save", "dev-pfd", design, "--instrument", DIAL);
  assert.match(h.lines.at(-1), /^saved v2 /);

  // No project was made; the projects are still the owner's.
  const db = h.env.DB.sqlite;
  assert.deepEqual(db.prepare("SELECT DISTINCT user_id FROM projects").all().map((r) => r.user_id), [owner]);
  // What the Pi's next pull gets: v2, carrying the description file.
  const stored = [...h.env.CONFIGS.objects.keys()].filter((k) => k.endsWith(`/${ids.pi}/v2.instruments.json`));
  assert.equal(stored.length, 1);
  assert.ok(JSON.parse(h.env.CONFIGS.objects.get(stored[0]))["user.test_dial"]);
});

test("a save names one bench device exactly, or is refused", async () => {
  const h = harness();
  const { ids } = await benches(h);
  const dir = mkdtempSync(join(tmpdir(), "bench-save-"));
  const design = join(dir, "design.yaml");
  writeFileSync(design, "screens: {}\n");
  await assert.rejects(h.run("save", "DEV-PFD", design), /no bench device matches "DEV-PFD" \(bench devices: \d+ "dev-pfd", /);
  await assert.rejects(h.run("save", "placeholder_device", design), /more than one bench device matches "placeholder_device"/);
  // The owner's ungranted project is not searched, by name or by id.
  await assert.rejects(h.run("save", "private-pfd", design), /no bench device matches/);
  await assert.rejects(h.run("save", String(ids.private), design), /no bench device matches/);
  // A save missing the file for a described type it uses is the Worker's 422.
  writeFileSync(design, "screens:\n  PFD:\n    instruments:\n      - type: user.test_dial\n");
  await assert.rejects(h.run("save", "dev-pfd", design), /HTTP 422 no description file for user.test_dial/);
  assert.equal(h.env.DB.sqlite.prepare("SELECT COUNT(*) AS n FROM configs").get().n, 0);
});

test("with no project granted, devices lists none and a save says why", async () => {
  const h = harness();
  const dir = mkdtempSync(join(tmpdir(), "bench-save-"));
  writeFileSync(join(dir, "d.yaml"), "screens: {}\n");
  await h.run("devices");
  assert.equal(h.lines.length, 1);
  await assert.rejects(h.run("save", "dev-pfd", join(dir, "d.yaml")), /has the owner granted a project\?/);
});

test("the old add-device and pair commands are gone", async () => {
  const h = harness();
  await assert.rejects(h.run("add-device", "Pi 5"), /^Error: usage:/);
  await assert.rejects(h.run("pair", "dev-pfd"), /^Error: usage:/);
});
