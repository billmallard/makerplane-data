// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-9377 (TRIMPAL1, pyEfis#1089): Pitch, Roll and Yaw Trim in the REAL
// editor's palette, then all three dragged onto an empty panel. No Worker
// runs: /api/* is answered here.
//   PALETTE_OUT  the palette's catalog section (the five CHT/EGT groups and the
//                three trim entries).
//   PLACED_OUT   the panel after a real drag of each entry onto the canvas,
//                with the pitch gauge selected so the inspector shows its
//                options, editable with no ungroup.
//   SAVED_OUT    the pyEfis config the editor saves for that panel (YAML).
// /assets/editor/groups.json is GROUPS_JSON (pyEfis tools/build_editor_assets.py
// built from the catalog change); the rest of /assets/editor/* is proxied to
// ASSET_ORIGIN (default the dev site).
//
//   PW=/path/to/playwright-core CHROME=/path/to/chrome-headless-shell \
//   GROUPS_JSON=/path/to/groups.json node tools/trim_palette_capture.mjs PALETTE_OUT PLACED_OUT SAVED_OUT

import { readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve, extname } from "node:path";
import { fileURLToPath } from "node:url";

const { chromium } = await import(resolve(process.env.PW, "index.mjs"));
const HERE = dirname(fileURLToPath(import.meta.url));
const PUBLIC = resolve(HERE, "..", "public");
const ASSET_ORIGIN = process.env.ASSET_ORIGIN || "https://pyefis-dev.aerocommons.org";
const [paletteOut, placedOut, savedOut] = process.argv.slice(2);
if (!paletteOut || !placedOut || !savedOut) throw new Error("usage: ... PALETTE_OUT PLACED_OUT SAVED_OUT");
if (!process.env.GROUPS_JSON) throw new Error("GROUPS_JSON must name the groups.json to serve");

const DESIGN = `main: {screenWidth: 1280, screenHeight: 800, defaultScreen: PFD}
screens:
  PFD:
    module: pyefis.screens.screenbuilder
    title: PFD
    layout: {rows: 110, columns: 200}
    instruments: []
`;
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml" };
const browser = await chromium.launch({ executablePath: process.env.CHROME });
const page = await browser.newPage({ viewport: { width: 1700, height: 1100 } });
page.on("dialog", (d) => d.accept());
await page.route("http://editor.local/**", async (route) => {
  const p = new URL(route.request().url()).pathname;
  if (p === "/api/me") return route.fulfill({ json: { id: 1, email: "capture@local" } });
  if (p === "/api/devices/1/config") return route.fulfill({ body: DESIGN, contentType: "text/yaml" });
  if (p.startsWith("/api/")) return route.fulfill({ status: 404, body: "" });
  if (p === "/assets/editor/groups.json")
    return route.fulfill({ body: readFileSync(process.env.GROUPS_JSON), contentType: "application/json" });
  if (p.startsWith("/assets/")) {
    const r = await fetch(`${ASSET_ORIGIN}${p}?capture=${Date.now()}`);
    return route.fulfill({ status: r.status, body: Buffer.from(await r.arrayBuffer()),
                           contentType: r.headers.get("content-type") || "" });
  }
  const file = p === "/editor" ? resolve(PUBLIC, "editor.html") : resolve(PUBLIC, p.slice(1));
  try {
    return route.fulfill({ body: readFileSync(file), contentType: TYPES[extname(file)] || "application/octet-stream" });
  } catch { return route.fulfill({ status: 404, body: "" }); }
});

await page.goto("http://editor.local/editor?device=1");
await page.waitForFunction(() => typeof state !== "undefined" && state.instruments && state.groups.length === 8);
await page.evaluate(() => { const c = $("codeToggle"); if (c.checked) c.click(); });
await page.evaluate(() => document.fonts.ready);
await page.waitForTimeout(500);

const entry = (label) => page.locator("#palette .pal-item", { has: page.locator(".lbl", { hasText: new RegExp(`^${label}$`) }) });
const labels = ["Pitch Trim", "Roll Trim", "Yaw Trim"];
for (const l of labels) if ((await entry(l).count()) !== 1) throw new Error(`no palette entry "${l}"`);
if ((await page.locator("#palette .pal-item > svg").count()) !== 3) throw new Error("the trim entries do not show the trim twin");
// The catalog section: from its "groups" heading to the last trim entry.
const head = await page.locator("#palette h3", { hasText: /^groups$/ }).boundingBox();
const last = await entry("Yaw Trim").boundingBox();
await page.screenshot({ path: paletteOut, clip: { x: head.x - 4, y: head.y - 4, width: Math.max(head.width, last.width) + 8,
                                                  height: last.y + last.height - head.y + 8 } });

// A real HTML5 drag of each entry onto the canvas, where pyEfis's stock
// screens put the trim cluster (lower left).
const canvas = page.locator("#canvas");
const cb = await canvas.boundingBox();
const at = [[0.05, 0.62], [0.13, 0.70], [0.13, 0.84]];
for (let i = 0; i < 3; i++)
  await entry(labels[i]).dragTo(canvas, { targetPosition: { x: cb.width * at[i][0], y: cb.height * at[i][1] } });
const placed = await page.evaluate(() => state.instruments.map((i) => ({ type: i.type, span: i.span, options: i.options })));
if (placed.length !== 3 || placed.some((i) => i.type === "group")) throw new Error(`placed: ${JSON.stringify(placed)}`);
await page.evaluate(() => { select(state.instruments.findIndex((i) => i.options.dbkey === "TRIMP")); renderCanvas(); });
await page.waitForTimeout(300);
const twins = await page.locator("#canvas .trimgauge").count();
if (twins !== 3) throw new Error(`the canvas shows ${twins} trim twins, not 3`);
await page.locator(".layout").screenshot({ path: placedOut });

const saved = await page.evaluate(() => window.jsyaml.dump(toPyefisDoc()));
writeFileSync(savedOut, saved);
console.log(JSON.stringify(placed));
await browser.close();
