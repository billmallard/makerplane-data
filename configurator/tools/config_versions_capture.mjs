// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AGCFG1d (AER-8962, makerplane-data#449): drafts, the diff against the active
// version, and Activate, as the REAL editor and aircraft page show them. The
// REAL Worker runs here (test/support/worker.mjs: src/index.ts bundled, D1 on
// node:sqlite, R2 a map) and answers /api/* for one signed-in owner, so every
// number on the page is the Worker's. /assets/editor/* is proxied to
// ASSET_ORIGIN (default the dev site), whose schema.json is also what the
// Worker checks a save against.
//
// The editor: v1 and v2 saved and activated, v3 saved as a draft; then the
// Versions dialog with v3's diff, and the same after Activate. The aircraft
// page: the Cessna 170B template saved, a change saved as a draft, then its
// diff. Every step is a click on the page, not a call made for it.
//
//   PW=/path/to/playwright-core CHROME=/path/to/chrome-headless-shell \
//   node tools/config_versions_capture.mjs OUTDIR   # e.g. ../docs/images/aer-8962

import { readFileSync, mkdirSync } from "node:fs";
import { dirname, resolve, extname } from "node:path";
import { fileURLToPath } from "node:url";
import { bindings, loadWorker, userCookie } from "../test/support/worker.mjs";

const { chromium } = await import(resolve(process.env.PW, "index.mjs"));
const HERE = dirname(fileURLToPath(import.meta.url));
const PUBLIC = resolve(HERE, "..", "public");
const ASSET_ORIGIN = process.env.ASSET_ORIGIN || "https://pyefis-dev.aerocommons.org";
const [outDir] = process.argv.slice(2);
if (!outDir) throw new Error("usage: ... OUTDIR");
mkdirSync(outDir, { recursive: true });

const app = await loadWorker();
const env = bindings({ ENV: "dev" });
const schema = await (await fetch(`${ASSET_ORIGIN}/assets/editor/schema.json?capture=${Date.now()}`)).text();
await env.CONFIGS.put("assets/editor/dev/schema.json", schema);
const db = env.DB.sqlite;
const owner = db.prepare("INSERT INTO users (email) VALUES ('builder@example.com') RETURNING id").get().id;
const project = db.prepare("INSERT INTO projects (user_id, name) VALUES (?, 'N170B') RETURNING id").get(owner).id;
const device = db.prepare("INSERT INTO devices (project_id, name) VALUES (?, 'Left PFD') RETURNING id").get(project).id;
const api = (path, init = {}) => app.fetch(new Request("https://editor.local" + path, {
  ...init, headers: { cookie: userCookie(owner), ...(init.body ? { "content-type": "application/json" } : {}) },
}), env, { waitUntil() {} });

const inst = (type, row, column, rows, columns) => `      - {type: ${type}, row: ${row}, column: ${column}, span: {rows: ${rows}, columns: ${columns}}}`;
const design = (instruments) => `main: {screenWidth: 1280, screenHeight: 800, defaultScreen: PFD}
screens:
  PFD:
    module: pyefis.screens.screenbuilder
    title: PFD
    layout: {rows: 110, columns: 200}
    instruments:
${instruments.join("\n")}
`;
const V1 = [inst("atitude_indicator", 0, 40, 70, 120), inst("horizontal_situation_indicator", 70, 60, 40, 80)];
const V2 = [...V1, inst("airspeed_tape", 0, 10, 70, 28)];
const V3 = [inst("atitude_indicator", 0, 40, 70, 120), inst("horizontal_situation_indicator", 70, 50, 40, 100),
  inst("airspeed_tape", 0, 10, 70, 28), inst("altimeter_tape", 0, 162, 70, 28)];
for (const [instruments, activate] of [[V1, true], [V2, true], [V3, false]]) {
  const res = await api(`/api/devices/${device}/config`, { method: "PUT",
    body: JSON.stringify({ yaml: design(instruments), activate }) });
  if (!res.ok) throw new Error(`seed save: ${res.status} ${await res.text()}`);
}

const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".json": "application/json" };
async function route(r) {
  const req = r.request();
  const u = new URL(req.url());
  if (u.pathname.startsWith("/api/")) {
    const res = await api(u.pathname + u.search, { method: req.method(), body: req.postData() || undefined });
    return r.fulfill({ status: res.status, body: Buffer.from(await res.arrayBuffer()),
      headers: Object.fromEntries(res.headers) });
  }
  if (u.pathname.startsWith("/assets/")) {
    const res = await fetch(`${ASSET_ORIGIN}${u.pathname}?capture=${Date.now()}`);
    return r.fulfill({ status: res.status, body: Buffer.from(await res.arrayBuffer()),
      contentType: res.headers.get("content-type") || "" });
  }
  const name = { "/editor": "editor.html", "/aircraft": "aircraft.html" }[u.pathname] || u.pathname.slice(1);
  try {
    const file = resolve(PUBLIC, name);
    return r.fulfill({ body: readFileSync(file), contentType: TYPES[extname(file)] || "application/octet-stream" });
  } catch { return r.fulfill({ status: 404, body: "" }); }
}

const browser = await chromium.launch({ executablePath: process.env.CHROME });
const shot = (page, name, sel) => (sel ? page.locator(sel) : page).screenshot({ path: resolve(outDir, name) });

// ---- the editor ----
{
  const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
  page.on("dialog", (d) => d.accept());
  await page.route("http://editor.local/**", route);
  await page.goto(`http://editor.local/editor?device=${device}`);
  await page.waitForFunction(() => document.getElementById("ver-note").textContent.length > 0);
  await page.evaluate(() => document.fonts.ready);
  await page.waitForTimeout(800);
  await shot(page, "editor_draft_open.png");
  console.log("editor note:", await page.textContent("#ver-note"));
  await page.click("#versions-btn");
  await page.click(".ver-dialog tr:first-child button:text('Diff')");
  await page.waitForSelector(".ver-diff");
  await shot(page, "editor_versions_diff.png", ".ver-dialog");
  await page.click(".ver-dialog tr:first-child button:text('Activate')");
  await page.waitForFunction(() => /runs this/.test(document.getElementById("ver-note").textContent));
  await shot(page, "editor_versions_activated.png", ".ver-dialog");
  console.log("editor note after Activate:", await page.textContent("#ver-note"));
  const pull = db.prepare("SELECT active_config_version AS v FROM devices WHERE id = ?").get(device).v;
  console.log("device is served v" + pull);
  await page.close();
}

// ---- the aircraft page ----
{
  const page = await browser.newPage({ viewport: { width: 1280, height: 1000 } });
  page.on("dialog", (d) => d.accept());
  await page.route("http://editor.local/**", route);
  await page.goto(`http://editor.local/aircraft?project=${project}`);
  await page.waitForFunction(() => document.getElementById("ver-label").textContent === "nothing saved yet");
  await page.selectOption("#template", "c170b");
  await page.click("#save");
  await page.waitForFunction(() => /devices use this/.test(document.getElementById("ver-label").textContent));
  // A change saved as a draft: Vne 139 -> 142, typed into the form.
  await page.locator("input[data-fk='IAS.Vne']").fill("142");
  await page.click("#save-draft");
  await page.waitForFunction(() => /^draft v2/.test(document.getElementById("ver-label").textContent));
  await page.evaluate(() => window.scrollTo(0, 0));
  await shot(page, "aircraft_draft_header.png", "header");
  console.log("aircraft pill:", await page.textContent("#ver-label"));
  await page.click("#versions-btn");
  await page.click(".ver-dialog tr:first-child button:text('Diff')");
  await page.waitForSelector(".ver-diff");
  await shot(page, "aircraft_versions_diff.png", ".ver-dialog");
  await page.close();
}
await browser.close();
