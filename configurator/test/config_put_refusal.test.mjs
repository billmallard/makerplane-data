// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AGCFG1b (CAP-904): PUT /api/devices/:id/config refuses what the editor's
// save refuses. The real Worker (test/support/worker.mjs) checks the design
// against the schema.json its environment serves, with the editor's own module
// (public/panel_rules.js), and answers 422 with each refusal structured. The
// editor's real save() (test/support/extract.mjs) is sent into the same Worker,
// so an editor save is shown still to pass, not assumed to.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import jsyaml from "js-yaml";

import { bindings, loadWorker, userCookie } from "./support/worker.mjs";
import { editorSource, extractFunction } from "./support/extract.mjs";

const SCHEMA_TEXT = readFileSync(new URL("./fixtures/schema_pyefis_dev.json", import.meta.url), "utf8");
const SCHEMA = JSON.parse(SCHEMA_TEXT);
const ORIGIN = "https://pyefis-dev.example";

// A fresh Worker per test: the schema is cached per isolate, as in production.
async function world({ schema = SCHEMA_TEXT } = {}) {
  const app = await loadWorker();
  const env = bindings({ ENV: "dev" });
  if (schema != null) await env.CONFIGS.put("assets/editor/dev/schema.json", schema);
  const db = env.DB.sqlite;
  const uid = db.prepare("INSERT INTO users (email) VALUES ('owner@example.com') RETURNING id").get().id;
  const project = db.prepare("INSERT INTO projects (user_id, name) VALUES (?, 'N123') RETURNING id").get(uid).id;
  const device = db.prepare("INSERT INTO devices (project_id, name) VALUES (?, 'pfd') RETURNING id").get(project).id;
  const cookie = userCookie(uid);
  // What the browser does with the editor's fetch: same origin, the session cookie.
  const fetch = (path, init = {}) => app.fetch(new Request(ORIGIN + path,
    { ...init, headers: { ...(init.headers || {}), cookie } }), env, { waitUntil() {} });
  const put = (yaml) => fetch(`/api/devices/${device}/config`,
    { method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify({ yaml }) });
  const versions = () => db.prepare("SELECT version FROM configs WHERE device_id = ?").all(device).map((r) => r.version);
  const stored = () => [...env.CONFIGS.objects.keys()].filter((k) => k.startsWith("configs-dev/"));
  return { env, device, fetch, put, versions, stored };
}

const at = (type, options, extra = {}) =>
  ({ type, row: 0, column: 0, span: { rows: 50, columns: 100 }, options, ...extra });

// The editor's save, extracted from editor.html, with `fetch` going to the Worker.
const src = editorSource();
const FUNCS = ["round1", "expandGroups", "coerceNumericOptions", "optionRefusals", "spanOf", "toScreenInstrument",
  "toPyefisDoc", "currentAdvisory", "panelDatabindings", "serializeDesign", "describedTypesIn"];
const body = FUNCS.map((f) => extractFunction(src, f)).join("\n\n") + `\n\nasync ${extractFunction(src, "save")}`;

function editor(w, instruments, schema = SCHEMA) {
  const status = [];
  const state = {
    schema, groupsById: {}, layoutAdvisory: null, described: {}, defaultScreen: "MAP",
    screen: { width: 1280, height: 800, inches: null },
    screens: [{ name: "MAP", layout: { rows: 110, columns: 200 }, instruments }],
    versions: { latest: null, active: null, open: null },
  };
  const save = new Function("state", "window", "jsyaml", "deviceId", "setStatus", "fetch", "renderVersionNote",
    `${body}\nreturn save;`)(state, { jsyaml }, jsyaml, w.device, (s) => status.push(s), w.fetch, () => {});
  return { save, status };
}

test("a bad config sent straight to the API is refused with the structured error, and nothing is stored", async () => {
  const w = await world();
  const yaml = jsyaml.dump({ screens: { MAP: { layout: { rows: 110, columns: 200 }, instruments: [
    at("moving_map", { range_nm: 900, nd_mode: "sideways" }),
    at("tab_section", {}, { tabs: [{ label: "Map", layout: { rows: 110, columns: 200 },
      instruments: [at("moving_map", { declutter: 7 })] }] }),
  ] } } });
  const res = await w.put(yaml);
  assert.equal(res.status, 422);
  const { error, errors } = await res.json();
  assert.match(error, /^MAP, moving_map: range_nm 900 is not allowed \(1 to 500\); /, "a client that prints `error` names them");
  assert.deepEqual(errors.map(({ rule, where, option, value, allowed }) => ({ rule, where, option, value, allowed })), [
    { rule: "BRF65", where: "MAP", option: "range_nm", value: 900, allowed: "1 to 500" },
    { rule: "BRF65", where: "MAP", option: "nd_mode", value: "sideways", allowed: 'one of "off", "expanded", "ctr"' },
    { rule: "BRF65", where: "MAP > Map", option: "declutter", value: 7, allowed: "one of 0, 1, 2, 3, 4" },
  ]);
  assert.equal(errors[0].type, "moving_map");
  assert.equal(errors[0].message, "MAP, moving_map: range_nm 900 is not allowed (1 to 500)");
  assert.deepEqual(w.versions(), [], "no version row");
  assert.deepEqual(w.stored(), [], "no YAML in R2");
});

test("an editor save still passes: the YAML the editor sends is stored as the next version", async () => {
  const w = await world();
  const e = editor(w, [at("moving_map", { range_nm: 500, nd_mode: "ctr", declutter: "2", not_in_schema: 12345 })]);
  await e.save();
  assert.equal(e.status.at(-1), "Saved v1: the device installs it at its next pull.");
  assert.deepEqual(w.versions(), [1]);
  const [key] = w.stored();
  const opts = jsyaml.load(await (await w.env.CONFIGS.get(key)).text()).screens.MAP.instruments[0].options;
  assert.deepEqual([opts.range_nm, opts.nd_mode, opts.declutter, opts.not_in_schema], [500, "ctr", 2, 12345]);
});

test("the editor names the Worker's refusals when its schema and the Worker's disagree", async () => {
  // The page loaded a schema that allowed more than the one the Worker now serves.
  const w = await world();
  const looser = structuredClone(SCHEMA);
  looser.instruments.moving_map.options.range_nm.max = 1000;
  const e = editor(w, [at("moving_map", { range_nm: 900 })], looser);
  await e.save();
  assert.equal(e.status.at(-1), "Save failed (422): MAP, moving_map: range_nm 900 is not allowed (1 to 500)");
  assert.deepEqual(w.versions(), []);
});

test("with no schema to check against, a design with instruments is a 503; one with none still saves", async () => {
  for (const schema of [null, "{not json"]) {
    const w = await world({ schema });
    const res = await w.put(jsyaml.dump({ screens: { MAP: { instruments: [at("moving_map", { range_nm: 50 })] } } }));
    assert.equal(res.status, 503);
    assert.deepEqual(w.stored(), []);
    const empty = await w.put("screens: {}\n");
    assert.equal(empty.status, 200);
    assert.deepEqual(w.versions(), [1]);
  }
});

test("a document no editor built is stored or refused, never a 500", async () => {
  const w = await world();
  for (const yaml of ["screens: {MAP: {instruments: 7}}\n", "screens: [1, 2]\n", "just a string\n",
    "screens: {MAP: {instruments: [{type: moving_map, options: 5}]}}\n"])
    assert.equal((await w.put(yaml)).status, 200, yaml);
});
