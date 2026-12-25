// SPDX-License-Identifier: AGPL-3.0-or-later
// BENCHAUTH1: tools/bench_save.mjs against the real Worker
// (test/support/worker.mjs), the way an agent runs it: log in, find or make the
// Bench project, add a device, save a design that uses a described
// instrument, and read back what the device would pull.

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

test("add a device, save a design with a described instrument, and serve it", async () => {
  const h = harness();
  // The editor schema the save checks described types against (rule B9).
  await h.env.CONFIGS.put("assets/editor/dev/schema.json", JSON.stringify({ instruments: { arc_gauge: {} } }));
  await h.run("add-device", "Pi 5", "--width", "1024", "--height", "600");
  assert.match(h.lines.at(-1), /^device \d+ "Pi 5" in project \d+ "Bench"$/);

  const dir = mkdtempSync(join(tmpdir(), "bench-save-"));
  const design = join(dir, "design.yaml");
  writeFileSync(design, "screens:\n  PFD:\n    instruments:\n      - type: user.test_dial\n        row: 0\n        column: 0\n");
  await h.run("save", "Pi 5", design, "--instrument", DIAL);
  assert.match(h.lines.at(-1), /^saved v1 on device \d+ "Pi 5" \(project \d+ "Bench", http:\/\/localhost:8787\)$/);
  await h.run("save", "Pi 5", design, "--instrument", DIAL);
  assert.match(h.lines.at(-1), /^saved v2 /);

  await h.run("devices");
  assert.match(h.lines.at(-1), /device \d+ "Pi 5" {2}latest v2 {2}active v2 /);
  // Still one Bench project after three runs.
  assert.equal(h.env.DB.sqlite.prepare("SELECT COUNT(*) AS n FROM projects WHERE name = 'Bench'").get().n, 1);
  // What the device's next pull gets: v2, carrying the description file.
  const stored = [...h.env.CONFIGS.objects.keys()].filter((k) => k.endsWith("v2.instruments.json"));
  assert.equal(stored.length, 1);
  assert.ok(JSON.parse(h.env.CONFIGS.objects.get(stored[0]))["user.test_dial"]);
});

test("a save names an existing Bench device exactly, or is refused", async () => {
  const h = harness();
  await h.run("add-device", "Pi 5");
  const dir = mkdtempSync(join(tmpdir(), "bench-save-"));
  const design = join(dir, "design.yaml");
  writeFileSync(design, "screens: {}\n");
  await assert.rejects(h.run("save", "pi 5", design), /no Bench device matches "pi 5" \(Bench devices: \d+ "Pi 5"\)/);
  await h.run("add-device", "Pi 5");
  await assert.rejects(h.run("save", "Pi 5", design), /more than one Bench device matches/);
  // A save missing the file for a described type it uses is the Worker's 422.
  writeFileSync(design, "screens:\n  PFD:\n    instruments:\n      - type: user.test_dial\n");
  await assert.rejects(h.run("save", "1", design), /HTTP 422 no description file for user.test_dial/);
});

test("a --draft save is not served until activate names it", async () => {
  const h = harness();
  await h.run("add-device", "Pi 5");
  const dir = mkdtempSync(join(tmpdir(), "bench-save-"));
  const design = join(dir, "design.yaml");
  writeFileSync(design, "screens:\n  PFD:\n    instruments: []\n");
  await h.run("save", "Pi 5", design);
  await h.run("save", "Pi 5", design, "--draft");
  assert.match(h.lines.at(-1), /^saved v2 as a draft on device /);
  await h.run("devices");
  assert.match(h.lines.at(-1), /latest v2 {2}active v1 /);
  await h.run("activate", "Pi 5", "2");
  assert.match(h.lines.at(-1), /^device \d+ "Pi 5" is served v2 at its next pull$/);
  await h.run("devices");
  assert.match(h.lines.at(-1), /latest v2 {2}active v2 /);
  await assert.rejects(h.run("activate", "Pi 5", "9"), /HTTP 404/);
  await assert.rejects(h.run("activate", "Pi 5", "two"), /usage:/);
});
