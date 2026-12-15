// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-8191 (SVSNIGHT1): the virtual_vfr SVS preview in the REAL editor
// (public/editor.html) at the approach pose, saved svs_scene_palette day and
// night, and night previewed at DIM 50 through the inspector's "Preview at
// panel dimmer" control (driven by selectOption, so the wiring is exercised).
// Then the inspector, and the saved design, to show the dimmer is not saved.
// No Worker runs: /api/* is answered here and /assets/editor/* is proxied to
// ASSET_ORIGIN (default the dev site), except schema.json when SCHEMA names a
// local one: the control only shows where the schema has svs_follow_dimmer,
// so until pyEfis SVSNIGHT1 is served, pass the branch's own schema
// (PYTHONPATH=src python -m pyefis.editor.schema > schema.json).
//
//   PW=/path/to/node_modules/playwright-core CHROME=/path/to/chrome-headless-shell \
//     [SCHEMA=schema.json] node tools/renders/AER-8191/editor_capture.mjs OUTDIR

import { readFileSync, mkdirSync } from "node:fs";
import { dirname, resolve, extname } from "node:path";
import { fileURLToPath } from "node:url";

const { chromium } = await import(resolve(process.env.PW, "index.mjs"));
const HERE = dirname(fileURLToPath(import.meta.url));
const PUBLIC = resolve(HERE, "..", "..", "..", "public");
const ASSET_ORIGIN = process.env.ASSET_ORIGIN || "https://pyefis-dev.aerocommons.org";
const [outDir] = process.argv.slice(2);
if (!outDir) throw new Error("usage: OUTDIR");
mkdirSync(outDir, { recursive: true });

const W = 800, H = 480;
const design = (opts) => `main: {screenWidth: ${W}, screenHeight: ${H}, defaultScreen: PFD}
screens:
  PFD:
    module: pyefis.screens.screenbuilder
    title: PFD
    layout: {rows: 100, columns: 100}
    instruments:
      - {type: virtual_vfr, row: 0, column: 0, span: {rows: 100, columns: 100}, options: ${JSON.stringify(opts)}}
`;
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml" };
const browser = await chromium.launch({ executablePath: process.env.CHROME });
let current = "";
async function open(opts) {
  current = design(opts);
  const page = await browser.newPage({ viewport: { width: 1700, height: 1000 } });
  await page.route("http://editor.local/**", async (route) => {
    const p = new URL(route.request().url()).pathname;
    if (p === "/api/me") return route.fulfill({ json: { id: 1, email: "capture@local" } });
    if (p === "/api/devices/1/config") return route.fulfill({ body: current, contentType: "text/yaml" });
    if (p.startsWith("/api/")) return route.fulfill({ status: 404, body: "" });
    if (process.env.SCHEMA && p.endsWith("/schema.json")) {
      return route.fulfill({ body: readFileSync(process.env.SCHEMA), contentType: "application/json" });
    }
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
  await page.waitForFunction(() => typeof state !== "undefined" && state.instruments && state.instruments.length === 1);
  await page.evaluate(() => { const c = $("codeToggle"); if (c.checked) c.click(); });
  await page.waitForSelector("#canvas .svsimg canvas", { timeout: 30000 });
  return page;
}
async function shot(page, name) {
  await page.evaluate(() => { state.selected = -1; renderCanvas(); });
  await page.waitForTimeout(300);
  await page.locator("#canvas").screenshot({ path: resolve(outDir, `${name}.png`) });
  console.log(`${name}.png`);
}
for (const pal of ["day", "night"]) {
  const page = await open({ preview_scene: "approach", svs_scene_palette: pal });
  await shot(page, `editor_${pal}_dim100`);
  if (pal === "night") {
    await page.evaluate(() => { state.selected = 0; renderCanvas(); renderProps(); });
    await page.waitForTimeout(300);
    const fields = page.locator("#props .field", { hasText: "Preview at panel dimmer" });
    console.log(`dimmer control present: ${await fields.count()}`);
    if (!(await fields.count())) { await page.close(); continue; }
    const sel = fields.locator("select");
    console.log(`control options ${JSON.stringify(await sel.evaluate((s) => [...s.options].map((o) => o.value)))}`);
    await sel.selectOption("50");
    await page.waitForTimeout(300);
    const field = page.locator("#props .field", { hasText: "Preview at panel dimmer" });
    await field.scrollIntoViewIfNeeded();
    await field.screenshot({ path: resolve(outDir, "editor_inspector.png") });
    console.log(`state.svsPreviewDim ${await page.evaluate(() => state.svsPreviewDim)}`);
    console.log(`saved design mentions dim: ${await page.evaluate(() => /dim/i.test(JSON.stringify(serializeDesign())))}`);
    await shot(page, `editor_night_dim50`);
  }
  await page.close();
}
await browser.close();
