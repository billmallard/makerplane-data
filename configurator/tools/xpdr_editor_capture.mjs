// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-8562 (XPDR4): a transponder placed in the REAL editor
// (public/editor.html) the way a builder places one: dragged from the
// palette ("Transponder") onto the canvas of a panel holding an attitude
// indicator, sized beside it and selected, so the inspector shows its
// options. No Worker runs: /api/* is answered here, /assets/editor/schema.json
// is SCHEMA (a schema.json built from pyEfis dev, `python -m
// pyefis.editor.schema`) when given, and the rest of /assets/editor/* is
// proxied to ASSET_ORIGIN (default the dev site). The saved YAML is printed.
//
//   PW=/path/to/playwright-core CHROME=/path/to/chrome-headless-shell \
//   SCHEMA=/path/to/schema.json node tools/xpdr_editor_capture.mjs OUT.png > saved.yaml

import { readFileSync } from "node:fs";
import { dirname, resolve, extname } from "node:path";
import { fileURLToPath } from "node:url";

const { chromium } = await import(resolve(process.env.PW, "index.mjs"));
const HERE = dirname(fileURLToPath(import.meta.url));
const PUBLIC = resolve(HERE, "..", "public");
const ASSET_ORIGIN = process.env.ASSET_ORIGIN || "https://pyefis-dev.aerocommons.org";
const [out] = process.argv.slice(2);
if (!out) throw new Error("usage: ... OUT.png");

const DESIGN = `main: {screenWidth: 1280, screenHeight: 800, defaultScreen: PFD}
screens:
  PFD:
    module: pyefis.screens.screenbuilder
    title: PFD
    layout: {rows: 110, columns: 200}
    instruments:
      - {type: atitude_indicator, row: 0, column: 0, span: {rows: 70, columns: 120}}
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
  if (p === "/assets/editor/schema.json" && process.env.SCHEMA)
    return route.fulfill({ body: readFileSync(process.env.SCHEMA), contentType: "application/json" });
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

// Drag the transponder from the palette beside the attitude indicator.
const item = page.locator(".pal-item", { hasText: "Transponder" });
const box = await page.locator("#canvas").boundingBox();
await item.dragTo(page.locator("#canvas"), { targetPosition: { x: box.width * 0.78, y: box.height * 0.2 } });
const n = await page.evaluate(() => state.instruments.filter((i) => i.type === "xpdr").length);
if (n !== 1) throw new Error(`placed ${n} transponders from the palette, not 1`);
// Size it beside the attitude indicator, and select it.
await page.evaluate(() => {
  const i = state.instruments.findIndex((inst) => inst.type === "xpdr");
  Object.assign(state.instruments[i], { row: 0, column: 125, span: { rows: 42, columns: 72 } });
  select(i); renderCanvas();
});
await page.evaluate(() => document.fonts.ready);
await page.waitForTimeout(500);
const twin = await page.locator('#canvas svg g.xp-code').count();
if (twin !== 1) throw new Error(`the canvas shows ${twin} xpdr twins, not 1`);
await page.locator(".layout").screenshot({ path: out });
console.log(await page.evaluate(() => serializeDesign()));
await browser.close();
