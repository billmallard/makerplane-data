// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// BENCHAUTH1 (AER-8841): save a design onto a bench device on pyefis-dev
// without opening the editor. Logs in through the dev-only bench login
// (src/bench_auth.ts) as the bench agent, whose own "Bench" project holds the
// bench devices, and does what the editor's Save does: PUT the panel YAML,
// with the description file of every user.* type it uses.
//
//   export PYEFIS_DEV_AUTH=...          # the dev Worker's DEV_AUTH (vault: pyefis_dev_auth)
//   node tools/bench_save.mjs devices
//   node tools/bench_save.mjs save "Pi 5" design.yaml [--instrument user.x.yaml ...] [--draft]
//   node tools/bench_save.mjs activate "Pi 5" 7    # make v7 the version the device is served
//   node tools/bench_save.mjs add-device "Pi 5" [--width 1024 --height 600]
//   node tools/bench_save.mjs pair "Pi 5"        # prints a claim code for `pyefis-data pair`
//
// --base URL picks the server: https://pyefis-dev.aerocommons.org (default)
// or a local `wrangler dev` (http://localhost:<port>). Any other host is
// refused here as well as by the Worker. The secret is read only from the
// environment and is never printed. The looks of a saved design are not this
// tool's to judge: it removes the mechanical save, not the glass check.
// A save goes live at the device's next pull, as the editor's Save does;
// --draft stores it without changing what the device is served (AGCFG1c).

import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import yaml from "js-yaml";

export const DEFAULT_BASE = "https://pyefis-dev.aerocommons.org";
export const BENCH_PROJECT = "Bench";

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

// The bench agent's "Bench" project, created on first use.
export async function benchProject(client) {
  const { projects } = await client.request("/api/projects");
  const found = projects.filter((p) => p.name === BENCH_PROJECT);
  if (found.length > 1) throw new Error(`${found.length} projects named ${BENCH_PROJECT}; delete the extras`);
  if (found.length) return found[0];
  return (await client.request("/api/projects", { method: "POST", body: { name: BENCH_PROJECT } })).project;
}

export async function benchDevices(client) {
  const project = await benchProject(client);
  return { project, devices: (await client.request(`/api/projects/${project.id}`)).devices };
}

// A device by its id or its exact name, in the Bench project only. A name
// that matches no device, or more than one, is refused rather than guessed:
// a save on the wrong bench device costs a cycle.
export async function resolveDevice(client, which) {
  const { project, devices } = await benchDevices(client);
  const byId = /^\d+$/.test(String(which)) ? devices.filter((d) => d.id === Number(which)) : [];
  const hits = byId.length ? byId : devices.filter((d) => d.name === which);
  if (hits.length !== 1) {
    const names = devices.map((d) => `${d.id} "${d.name}"`).join(", ") || "none";
    throw new Error(`${hits.length ? "more than one" : "no"} Bench device matches ${JSON.stringify(which)} (Bench devices: ${names})`);
  }
  return { project, device: hits[0] };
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

export async function save(client, which, yamlText, instruments = {}, { draft = false } = {}) {
  const { project, device } = await resolveDevice(client, which);
  const body = { yaml: yamlText, ...(Object.keys(instruments).length ? { instruments } : {}),
    ...(draft ? { activate: false } : {}) };
  const { version } = await client.request(`/api/devices/${device.id}/config`, { method: "PUT", body });
  return { project, device, version };
}

function parse(argv) {
  const opts = { base: DEFAULT_BASE, instruments: [], rest: [] };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--base") opts.base = argv[++i];
    else if (a === "--instrument") opts.instruments.push(argv[++i]);
    else if (a === "--width") opts.width = Number(argv[++i]);
    else if (a === "--height") opts.height = Number(argv[++i]);
    else if (a === "--draft") opts.draft = true;
    else opts.rest.push(a);
  }
  return opts;
}

const USAGE = "usage: bench_save.mjs [--base URL] devices | save DEVICE DESIGN.yaml [--instrument FILE ...] [--draft]"
  + " | activate DEVICE VERSION | add-device NAME [--width W --height H] | pair DEVICE";

export async function main(argv, { env = process.env, fetch = globalThis.fetch, log = console.log } = {}) {
  const opts = parse(argv);
  const [cmd, ...args] = opts.rest;
  if (!cmd) throw new Error(USAGE);
  const client = await login({ base: opts.base, secret: env.PYEFIS_DEV_AUTH, fetch });
  if (cmd === "devices" && args.length === 0) {
    const { project, devices } = await benchDevices(client);
    log(`project ${project.id} "${project.name}" (${client.origin}, as ${client.user.email})`);
    for (const d of devices)
      log(`  device ${d.id} "${d.name}"  latest v${d.latest_version ?? "-"}  active v${d.active_version ?? "-"}  paired ${d.claimed_at ?? "no"}  last pull ${d.last_pull_at ?? "never"}`);
  } else if (cmd === "save" && args.length === 2) {
    const r = await save(client, args[0], readFileSync(args[1], "utf8"), readInstruments(opts.instruments),
      { draft: opts.draft });
    log(`saved v${r.version}${opts.draft ? " as a draft" : ""} on device ${r.device.id} "${r.device.name}" (project ${r.project.id} "${r.project.name}", ${client.origin})`);
  } else if (cmd === "activate" && args.length === 2 && /^[1-9][0-9]*$/.test(args[1])) {
    const { device } = await resolveDevice(client, args[0]);
    await client.request(`/api/devices/${device.id}/config/activate/${args[1]}`, { method: "POST" });
    log(`device ${device.id} "${device.name}" is served v${args[1]} at its next pull`);
  } else if (cmd === "add-device" && args.length === 1) {
    const project = await benchProject(client);
    const { device } = await client.request(`/api/projects/${project.id}/devices`, {
      method: "POST", body: { name: args[0], width: opts.width, height: opts.height } });
    log(`device ${device.id} "${device.name}" in project ${project.id} "${project.name}"`);
  } else if (cmd === "pair" && args.length === 1) {
    const { device } = await resolveDevice(client, args[0]);
    const r = await client.request(`/api/devices/${device.id}/pair`, { method: "POST" });
    log(`claim code for device ${device.id} "${device.name}": ${r.claim_code} (expires in ${r.expires_in} s)`);
  } else {
    throw new Error(USAGE);
  }
}

if (import.meta.url === pathToFileURL(process.argv[1] || "").href) {
  main(process.argv.slice(2)).catch((e) => { console.error(`bench_save: ${e.message}`); process.exit(1); });
}
