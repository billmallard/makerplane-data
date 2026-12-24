// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// BENCHAUTH1 (AER-8841): save a design onto a bench device on pyefis-dev
// without opening the editor. Logs in through the dev-only bench login
// (src/bench_auth.ts) as the bench agent, which reaches the bench devices
// through the projects their owner granted it (src/project_grants.ts), and
// does what the editor's Save does: PUT the panel YAML, with the description
// file of every user.* type it uses. It cannot add, pair or delete a device:
// those stay the owner's.
//
//   export PYEFIS_DEV_AUTH=...          # the dev Worker's DEV_AUTH (vault: pyefis_dev_auth)
//   node tools/bench_save.mjs devices
//   node tools/bench_save.mjs save dev-pfd design.yaml [--instrument user.x.yaml ...]
//
// --base URL picks the server: https://pyefis-dev.aerocommons.org (default)
// or a local `wrangler dev` (http://localhost:<port>). Any other host is
// refused here as well as by the Worker. The secret is read only from the
// environment and is never printed. The looks of a saved design are not this
// tool's to judge: it removes the mechanical save, not the glass check.

import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import yaml from "js-yaml";

export const DEFAULT_BASE = "https://pyefis-dev.aerocommons.org";

export function checkBase(base) {
  const u = new URL(base);
  const local = u.protocol === "http:" && ["localhost", "127.0.0.1"].includes(u.hostname);
  if (!(local || (u.protocol === "https:" && u.hostname === "pyefis-dev.aerocommons.org")))
    throw new Error(`refusing ${u.origin}: the bench login exists on pyefis-dev only`);
  return u.origin;
}

// Log in and return a client whose request() carries the session cookie.
export async function login({ base = DEFAULT_BASE, secret, fetch = globalThis.fetch }) {
  const origin = checkBase(base);
  if (!secret) throw new Error("PYEFIS_DEV_AUTH is not set");
  const res = await fetch(`${origin}/auth/bench/session`, {
    method: "POST", headers: { authorization: `Bearer ${secret}` },
  });
  if (res.status !== 200)
    throw new Error(`bench login refused (HTTP ${res.status}); is DEV_AUTH set on this server, and the secret current?`);
  const cookies = res.headers.getSetCookie ? res.headers.getSetCookie() : [res.headers.get("set-cookie") || ""];
  const sid = cookies.map((c) => /^(sid=[^;]+)/.exec(c)).find(Boolean);
  if (!sid) throw new Error("bench login returned no session cookie");
  const { user } = await res.json();
  const request = async (path, { method = "GET", body } = {}) => {
    const r = await fetch(`${origin}${path}`, {
      method,
      headers: { cookie: sid[1], ...(body === undefined ? {} : { "content-type": "application/json" }) },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const data = await r.json().catch(() => null);
    if (!r.ok) throw new Error(`${method} ${path}: HTTP ${r.status} ${data?.error ?? ""}`.trim());
    return data;
  };
  return { origin, user, request };
}

// Every device in every project granted to the bench agent, each with its
// project. Only granted projects: the bench agent's own, if any, are not
// bench devices.
export async function benchDevices(client) {
  const { projects } = await client.request("/api/projects");
  const out = [];
  for (const project of projects.filter((p) => p.granted)) {
    for (const device of (await client.request(`/api/projects/${project.id}`)).devices)
      out.push({ project, device });
  }
  return out;
}

// A device by its id or its exact name, across the granted projects. A name
// that matches no device, or more than one, is refused rather than guessed:
// a save on the wrong bench device costs a cycle.
export async function resolveDevice(client, which) {
  const all = await benchDevices(client);
  const byId = /^\d+$/.test(String(which)) ? all.filter((e) => e.device.id === Number(which)) : [];
  const hits = byId.length ? byId : all.filter((e) => e.device.name === which);
  if (hits.length !== 1) {
    const names = all.map((e) => `${e.device.id} "${e.device.name}"`).join(", ") || "none; has the owner granted a project?";
    throw new Error(`${hits.length ? "more than one" : "no"} bench device matches ${JSON.stringify(which)} (bench devices: ${names})`);
  }
  return hits[0];
}

// {type: text} for each description file, keyed by the file's own `type:`.
export function readInstruments(paths) {
  const out = {};
  for (const p of paths) {
    const text = readFileSync(p, "utf8");
    const type = (yaml.load(text) || {}).type;
    if (typeof type !== "string" || !type.startsWith("user."))
      throw new Error(`${p}: no user.* type: line, so it is not an instrument description`);
    if (Object.hasOwn(out, type)) throw new Error(`${p}: a second file for ${type}`);
    out[type] = text;
  }
  return out;
}

export async function save(client, which, yamlText, instruments = {}) {
  const { project, device } = await resolveDevice(client, which);
  const body = { yaml: yamlText, ...(Object.keys(instruments).length ? { instruments } : {}) };
  const { version } = await client.request(`/api/devices/${device.id}/config`, { method: "PUT", body });
  return { project, device, version };
}

function parse(argv) {
  const opts = { base: DEFAULT_BASE, instruments: [], rest: [] };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--base") opts.base = argv[++i];
    else if (a === "--instrument") opts.instruments.push(argv[++i]);
    else opts.rest.push(a);
  }
  return opts;
}

const USAGE = "usage: bench_save.mjs [--base URL] devices | save DEVICE DESIGN.yaml [--instrument FILE ...]";

export async function main(argv, { env = process.env, fetch = globalThis.fetch, log = console.log } = {}) {
  const opts = parse(argv);
  const [cmd, ...args] = opts.rest;
  if (!cmd) throw new Error(USAGE);
  const client = await login({ base: opts.base, secret: env.PYEFIS_DEV_AUTH, fetch });
  if (cmd === "devices" && args.length === 0) {
    log(`bench devices on ${client.origin}, as ${client.user.email}`);
    for (const { project, device: d } of await benchDevices(client))
      log(`  device ${d.id} "${d.name}"  project ${project.id} "${project.name}"  latest v${d.latest_version ?? "-"}  paired ${d.claimed_at ?? "no"}  last pull ${d.last_pull_at ?? "never"}`);
  } else if (cmd === "save" && args.length === 2) {
    const r = await save(client, args[0], readFileSync(args[1], "utf8"), readInstruments(opts.instruments));
    log(`saved v${r.version} on device ${r.device.id} "${r.device.name}" (project ${r.project.id} "${r.project.name}", ${client.origin})`);
  } else {
    throw new Error(USAGE);
  }
}

if (import.meta.url === pathToFileURL(process.argv[1] || "").href) {
  main(process.argv.slice(2)).catch((e) => { console.error(`bench_save: ${e.message}`); process.exit(1); });
}
