// SPDX-License-Identifier: AGPL-3.0-or-later
// AGCFG1d (makerplane-data#449): the editor and the aircraft page show the
// saved versions ("draft v7, device runs v5"), a diff against the active
// version, open a draft as its preview, Activate it, and Save as draft. The
// words and the diff are public/config_versions.js; the page wiring is the
// REAL editor.html / aircraft.html functions (brace-matched), with fetch
// going to the REAL Worker (test/support/worker.mjs), so "the device runs v5"
// is checked against what the device pull actually serves.

import { test, before } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import jsyaml from "js-yaml";

import * as CV from "../public/config_versions.js";
import { bindings, loadWorker, userCookie } from "./support/worker.mjs";
import { editorSource, extractFunction } from "./support/extract.mjs";

const AIRCRAFT = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)),
  "..", "public", "aircraft.html"), "utf8");

let app;
before(async () => { app = await loadWorker(); });

const ORIGIN = "https://pyefis-dev.example";
const call = (env, path, { uid, method = "GET", body, headers = {} } = {}) =>
  app.fetch(new Request(ORIGIN + path, {
    method,
    headers: { ...(uid ? { cookie: userCookie(uid) } : {}),
      ...(body ? { "content-type": "application/json" } : {}), ...headers },
    body,
  }), env, { waitUntil() {} });

// A panel that places no instruments (stored without a schema to check it
// against), told apart by its screen name.
const panel = (name) => `screens:\n  ${name}:\n    instruments: []\n`;

async function world() {
  const env = bindings({ ENV: "dev" });
  const db = env.DB.sqlite;
  const owner = db.prepare("INSERT INTO users (email) VALUES ('owner@example.com') RETURNING id").get().id;
  const project = db.prepare("INSERT INTO projects (user_id, name) VALUES (?, 'N123') RETURNING id").get(owner).id;
  const device = db.prepare("INSERT INTO devices (project_id, name) VALUES (?, 'pfd') RETURNING id").get(project).id;
  const { claim_code } = await (await call(env, `/api/devices/${device}/pair`, { uid: owner, method: "POST" })).json();
  const { device_token } = await (await call(env, "/device/pair",
    { method: "POST", body: JSON.stringify({ claim_code }) })).json();
  const pull = () => call(env, "/device/config", { headers: { authorization: `Bearer ${device_token}` } });
  // The page's fetch, signed in as the owner.
  const fetch = (url, opts = {}) => call(env, url, { uid: owner, method: opts.method, body: opts.body });
  return { env, owner, project, device, pull, fetch };
}

// ---- the words and the diff (public/config_versions.js) --------------------

test("a device's versions are 1..latest, newest first; newer than active is a draft", () => {
  assert.deepEqual(CV.deviceVersions(7, 5).map((v) => [v.version, v.state]),
    [[7, "draft"], [6, "draft"], [5, "active"], [4, "earlier"], [3, "earlier"], [2, "earlier"], [1, "earlier"]]);
  assert.deepEqual(CV.deviceVersions(2, null).map((v) => v.state), ["draft", "draft"]);
  assert.deepEqual(CV.deviceVersions(null, null), []);
});

test("a profile's versions come from the Worker's rows, its active flag naming the active one", () => {
  const rows = [{ version: 1, active: 0, created_at: "a" }, { version: 3, active: 0, created_at: "c" },
    { version: 2, active: 1, created_at: "b" }];
  assert.deepEqual(CV.profileVersions(rows),
    [{ version: 3, state: "draft", created_at: "c" }, { version: 2, state: "active", created_at: "b" },
     { version: 1, state: "earlier", created_at: "a" }]);
  assert.deepEqual(CV.profileVersions(undefined), []);
});

test("the summary says which version is open and which one the device runs", () => {
  const v = CV.deviceVersions(7, 5);
  assert.equal(CV.versionSummary(v, 7), "draft v7, device runs v5");
  assert.equal(CV.versionSummary(v, 5), "v5, device runs this");
  assert.equal(CV.versionSummary(v, 3), "earlier v3, device runs v5");
  assert.equal(CV.versionSummary(v, null), "device runs v5");
  assert.equal(CV.versionSummary(CV.deviceVersions(2, null), 2), "draft v2, device runs none yet");
  assert.equal(CV.versionSummary([], null), "nothing saved yet");
  assert.equal(CV.versionSummary(v, 7, "devices use"), "draft v7, devices use v5");
  assert.equal(CV.versionLabel(v[0], 7), "v7 draft (open)");
  assert.equal(CV.versionLabel(v[2], 7), "v5 active");
});

// Rebuild both sides from a diff: a diff that does not is not a diff.
const sides = (ops) => [
  ops.filter((o) => o.op !== "+").map((o) => o.text),
  ops.filter((o) => o.op !== "-").map((o) => o.text),
];

test("the line diff marks exactly the changed lines and rebuilds both texts", () => {
  const a = "main:\n  w: 1280\nscreens:\n  PFD:\n    x: 1\n    y: 2\n";
  const b = "main:\n  w: 1024\nscreens:\n  PFD:\n    x: 1\n    z: 3\n    y: 2\n";
  const ops = CV.lineDiff(a, b);
  assert.deepEqual(ops.filter((o) => o.op !== "=").map((o) => o.op + o.text),
    ["-  w: 1280", "+  w: 1024", "+    z: 3"]);
  assert.deepEqual(sides(ops), [a.trimEnd().split("\n"), b.trimEnd().split("\n")]);
  assert.deepEqual(CV.diffStat(ops), { added: 2, removed: 1 });
  assert.equal(CV.diffTitle(7, 5, ops), "v7 against active v5: +2 -1");
  assert.equal(CV.diffTitle(2, null, CV.lineDiff("", "x\n")), "v2 against nothing active: +1 -0");
});

test("a diff with nothing active shows the whole version added; identical texts show no change", () => {
  assert.deepEqual(CV.lineDiff("", "a\nb\n").map((o) => o.op), ["+", "+"]);
  assert.deepEqual(CV.diffRows(CV.lineDiff("a\nb\n", "a\nb\n")), [{ op: "skip", text: "no changes" }]);
});

test("unchanged runs fold to a counted row, keeping three lines of context", () => {
  const a = Array.from({ length: 20 }, (_, i) => `l${i}`);
  const b = a.slice(); b[10] = "CHANGED";
  const rows = CV.diffRows(CV.lineDiff(a.join("\n"), b.join("\n")));
  assert.deepEqual(rows.map((r) => r.op + r.text), [
    "skip7 unchanged lines", "=l7", "=l8", "=l9", "-l10", "+CHANGED", "=l11", "=l12", "=l13",
    "skip6 unchanged lines"]);
});

test("past the table limit the middle shows removed then added, still a true diff", () => {
  const n = Math.ceil(Math.sqrt(CV.MAX_CELLS)) + 1;
  const a = Array.from({ length: n }, (_, i) => `a${i}`).join("\n");
  const b = Array.from({ length: n }, (_, i) => `b${i}`).join("\n");
  const ops = CV.lineDiff(`head\n${a}\ntail`, `head\n${b}\ntail`);
  assert.deepEqual(CV.diffStat(ops), { added: n, removed: n });
  assert.deepEqual([ops[0], ops.at(-1)], [{ op: "=", text: "head" }, { op: "=", text: "tail" }]);
  assert.deepEqual(sides(ops), [`head\n${a}\ntail`.split("\n"), `head\n${b}\ntail`.split("\n")]);
});

// ---- the editor (editor.html), against the Worker ---------------------------

const EDITOR_FUNCS = ["noteVersions", "versionList", "renderVersionNote", "canvasUnsaved"];
const EDITOR_ASYNC = ["save", "load", "loadDescriptions", "configText", "activateVersion"];
const editorBody = EDITOR_FUNCS.map((f) => extractFunction(editorSource(), f))
  .concat(EDITOR_ASYNC.map((f) => `async ${extractFunction(editorSource(), f)}`)).join("\n\n");

function editor(w) {
  const classes = new Set();
  const el = { "ver-note": { textContent: "",
    classList: { toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)) } } };
  const status = [];
  const canvas = { yaml: "", opened: null };
  const state = { versions: { latest: null, active: null, open: null }, savedYaml: null,
    versionsMod: CV, described: {}, instrumentDraw: null };
  const api = new Function("state", "$", "deviceId", "fetch", "jsyaml", "window", "setStatus", "confirm",
    "serializeDesign", "optionRefusals", "describedTypesIn", "fromStoredDoc", "applyState", "showVersions",
    `${editorBody}\nreturn { save, load, configText, activateVersion, canvasUnsaved };`)(
    state, (id) => el[id], w.device, w.fetch, jsyaml, { jsyaml }, (s) => status.push(s), () => true,
    () => canvas.yaml, () => [], () => [], (doc) => doc,
    (parsed) => { canvas.opened = parsed; canvas.yaml = jsyaml.dump(parsed); }, () => {});
  return { ...api, state, status, canvas, note: () => el["ver-note"].textContent,
    draftNote: () => classes.has("ver-draft-note") };
}
const screenOf = (doc) => Object.keys(doc.screens)[0];

test("editor: Save serves the version; Save as draft does not, and says what the device runs", async () => {
  const w = await world();
  const e = editor(w);
  e.canvas.yaml = panel("ONE");
  await e.save(true);
  assert.equal(e.status.at(-1), "Saved v1: the device installs it at its next pull.");
  assert.equal(e.note(), "v1, device runs this");

  e.canvas.yaml = panel("DRAFT");
  await e.save(false);
  assert.equal(e.status.at(-1), "Saved draft v2: the device still runs v1.");
  assert.equal(e.note(), "draft v2, device runs v1");
  assert.equal(e.draftNote(), true, "a draft open is marked");
  assert.equal(e.canvasUnsaved(), false, "the draft is saved");
  const res = await w.pull();
  assert.equal(res.headers.get("x-config-version"), "1");
  assert.match(await res.text(), /ONE:/);
});

test("editor: opening the page shows the newest save and names the version the device runs", async () => {
  const w = await world();
  const first = editor(w);
  first.canvas.yaml = panel("ONE"); await first.save(true);
  first.canvas.yaml = panel("DRAFT"); await first.save(false);

  const e = editor(w);
  assert.equal(await e.load(), true);
  assert.equal(screenOf(e.canvas.opened), "DRAFT");
  assert.deepEqual(e.state.versions, { latest: 2, active: 1, open: 2 });
  assert.equal(e.note(), "draft v2, device runs v1");
  // The version list is every save.
  assert.deepEqual(CV.deviceVersions(e.state.versions.latest, e.state.versions.active).map((v) => CV.versionLabel(v, 2)),
    ["v2 draft (open)", "v1 active"]);
});

test("editor: the diff is the draft's stored YAML against the active version's", async () => {
  const w = await world();
  const e = editor(w);
  e.canvas.yaml = panel("ONE"); await e.save(true);
  e.canvas.yaml = panel("DRAFT"); await e.save(false);
  const ops = CV.lineDiff(await e.configText(1), await e.configText(2));
  assert.deepEqual(ops.filter((o) => o.op !== "=").map((o) => o.op + o.text), ["-  ONE:", "+  DRAFT:"]);
  await assert.rejects(e.configText(9), /v9 could not be read \(404\)/);
});

test("editor: opening an earlier version is its preview, and an edit after it is unsaved", async () => {
  const w = await world();
  const e = editor(w);
  e.canvas.yaml = panel("ONE"); await e.save(true);
  e.canvas.yaml = panel("DRAFT"); await e.save(false);
  assert.equal(await e.load(1), true);
  assert.equal(screenOf(e.canvas.opened), "ONE");
  assert.equal(e.note(), "v1, device runs this");
  assert.deepEqual(e.state.versions, { latest: 2, active: 1, open: 1 });
  assert.equal(e.canvasUnsaved(), false);
  e.canvas.yaml = panel("EDITED");
  assert.equal(e.canvasUnsaved(), true);
  assert.equal(await e.load(9), false, "no such version");
});

test("editor: Activate makes the draft the one the device pulls", async () => {
  const w = await world();
  const e = editor(w);
  e.canvas.yaml = panel("ONE"); await e.save(true);
  e.canvas.yaml = panel("DRAFT"); await e.save(false);
  await e.activateVersion(2);
  assert.equal(e.status.at(-1), "v2 is active: the device installs it at its next pull.");
  assert.equal(e.note(), "v2, device runs this");
  assert.equal(e.draftNote(), false);
  const res = await w.pull();
  assert.equal(res.headers.get("x-config-version"), "2");
  assert.match(await res.text(), /DRAFT:/);
  // And back again: a rollback is the same button on an earlier version.
  await e.activateVersion(1);
  assert.equal(e.note(), "draft v2, device runs v1");
  assert.equal((await w.pull()).headers.get("x-config-version"), "1");
});

// ---- the aircraft page (aircraft.html), against the Worker -----------------

const AIRCRAFT_FUNCS = ["renderVersionNote", "formUnsaved", "profileText"];
const AIRCRAFT_ASYNC = ["readProfile", "refreshVersions", "saveProfile", "openVersion", "activateVersion"];
const aircraftBody = AIRCRAFT_FUNCS.map((f) => extractFunction(AIRCRAFT, f))
  .concat(AIRCRAFT_ASYNC.map((f) => `async ${extractFunction(AIRCRAFT, f)}`)).join("\n\n");

function aircraftPage(w) {
  const classes = new Set();
  const el = {
    msg: { textContent: "", set innerHTML(v) { this.textContent = v.replace(/<[^>]+>/g, ""); } },
    "ver-label": { textContent: "", classList: { toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)) } },
  };
  const orphanChecks = [];
  const page = new Function("$", "PROJECT", "DEMO", "CV", "fetch", "confirm", "validate", "confirmOrphans",
    "normalizeProfile", "render", "closeVersions", "showVersions", "setTimeout",
    `let profile = null, savedVersion = null, versions = [], savedText = null;
     ${aircraftBody}
     return { saveProfile, openVersion, activateVersion, readProfile, refreshVersions, formUnsaved, profileText,
       get profile() { return profile; }, set profile(p) { profile = p; },
       get versions() { return versions; } };`)(
    (id) => el[id], w.project, false, CV, w.fetch, () => true, () => ({ hard: [] }),
    async (c) => { orphanChecks.push(c); return true; }, (p) => p, () => {}, () => {}, () => {}, () => {});
  return { page, orphanChecks, pill: () => el["ver-label"].textContent, draftPill: () => classes.has("draft"),
    msg: () => el.msg.textContent };
}
const prof = (name) => ({ schema_version: 1, meta: { aircraft_name: name }, values: {} });

test("aircraft page: Save as draft leaves every device's profile alone and skips the orphan check", async () => {
  const w = await world();
  await call(w.env, `/api/devices/${w.device}/config`,
    { uid: w.owner, method: "PUT", body: JSON.stringify({ yaml: panel("ONE") }) });
  const a = aircraftPage(w);
  a.page.profile = prof("First");
  await a.page.saveProfile(true);
  assert.equal(a.pill(), "v1, devices use this");
  assert.equal(a.orphanChecks.length, 1, "Save checks orphans, as before");
  const etag = (await w.pull()).headers.get("etag");

  a.page.profile = prof("Second");
  await a.page.saveProfile(false);
  assert.equal(a.msg(), "saved draft v2");
  assert.equal(a.pill(), "draft v2, devices use v1");
  assert.equal(a.draftPill(), true);
  assert.equal(a.orphanChecks.length, 1, "a draft changes no device, so it orphans nothing yet");
  const res = await w.pull();
  assert.equal(res.headers.get("etag"), etag);
  assert.doesNotMatch(await res.text(), /Second/);
});

test("aircraft page: a draft is read back by version, and its diff names the change", async () => {
  const w = await world();
  const a = aircraftPage(w);
  a.page.profile = prof("First"); await a.page.saveProfile(true);
  a.page.profile = prof("Second"); await a.page.saveProfile(false);
  assert.deepEqual((await a.page.readProfile(2)).profile, prof("Second"));
  assert.deepEqual((await a.page.readProfile(null)).profile, prof("First"), "no version: the active one");
  assert.equal(await a.page.readProfile(9), null);
  const ops = CV.lineDiff(a.page.profileText(prof("First")), a.page.profileText(prof("Second")));
  assert.deepEqual(ops.filter((o) => o.op !== "=").map((o) => o.op + o.text.trim()),
    ['-"aircraft_name": "First"', '+"aircraft_name": "Second"']);
});

test("aircraft page: opening a version previews it in the form; Activate checks orphans, then serves it", async () => {
  const w = await world();
  await call(w.env, `/api/devices/${w.device}/config`,
    { uid: w.owner, method: "PUT", body: JSON.stringify({ yaml: panel("ONE") }) });
  const a = aircraftPage(w);
  a.page.profile = prof("First"); await a.page.saveProfile(true);
  a.page.profile = prof("Second"); await a.page.saveProfile(false);

  await a.page.openVersion(1);
  assert.deepEqual(a.page.profile, prof("First"));
  assert.equal(a.pill(), "v1, devices use this");
  assert.equal(a.draftPill(), false);
  assert.equal(a.page.formUnsaved(), false);
  a.page.profile.meta.aircraft_name = "Edited";
  assert.equal(a.page.formUnsaved(), true);

  await a.page.activateVersion(2);
  assert.deepEqual(a.orphanChecks.at(-1), { version: 2 });
  assert.equal(a.pill(), "earlier v1, devices use v2");
  assert.match(await (await w.pull()).text(), /Second/);
});

test("GET /api/projects/:id/aircraft?version=N is the owner's, of a version that exists", async () => {
  const w = await world();
  await call(w.env, `/api/projects/${w.project}/aircraft`,
    { uid: w.owner, method: "PUT", body: JSON.stringify({ profile: prof("First"), activate: false }) });
  const get = (q, uid = w.owner) => call(w.env, `/api/projects/${w.project}/aircraft${q}`, { uid });
  let res = await get("?version=1");
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { version: 1, profile: prof("First") });
  assert.deepEqual(await (await get("")).json(), { profile: null }, "a draft is not the active profile");
  const stranger = w.env.DB.sqlite.prepare("INSERT INTO users (email) VALUES ('s@example.com') RETURNING id").get().id;
  assert.equal((await get("?version=1", stranger)).status, 404);
  assert.equal((await get("?version=2")).status, 404);
  assert.equal((await get("?version=0")).status, 400);
  assert.equal((await get("?version=one")).status, 400);
  assert.equal((await get("?version=1", null)).status, 401);
});
