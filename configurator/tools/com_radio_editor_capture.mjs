// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-7531 (TESS6d): two COM radios placed in the REAL editor
// (public/editor.html) the way a builder places them: dragged from the
// palette onto the canvas of a panel holding an attitude indicator. The
// second is set to radio 2 with its volume row in the inspector, and the
// capture shows it selected. No Worker runs: /api/* is answered here, and
// /assets/editor/* is proxied to ASSET_ORIGIN (default the dev site, whose
// schema.json already declares com_radio). The saved YAML is printed.
//
// AER-7862 (NAVR4): RADIO=nav places two NAV radios instead ("NAV Radio"
// from the palette), the second set to radio 2 with touch to tune off.
//
//   PW=/path/to/playwright-core CHROME=/path/to/chrome-headless-shell \
//   node tools/com_radio_editor_capture.mjs OUTDIR > OUTDIR/saved.yaml

import { readFileSync, mkdirSync } from "node:fs";
import { dirname, resolve, extname } from "node:path";
import { fileURLToPath } from "node:url";

const { chromium } = await import(resolve(process.env.PW, "index.mjs"));
const HERE = dirname(fileURLToPath(import.meta.url));
const PUBLIC = resolve(HERE, "..", "public");
const ASSET_ORIGIN = process.env.ASSET_ORIGIN || "https://pyefis-dev.aerocommons.org";
const NAV = process.env.RADIO === "nav";
const TYPE = NAV ? "nav_radio" : "com_radio";
const [outDir] = process.argv.slice(2);
if (!outDir) throw new Error("usage: ... OUTDIR");
mkdirSync(outDir, { recursive: true });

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

// Drag the radio from the palette twice, below and beside the attitude.
const item = page.locator(".pal-item", { hasText: NAV ? "NAV Radio" : "COM Radio" });
const box = await page.locator("#canvas").boundingBox();
for (const [fx, fy] of [[0.70, 0.12], [0.70, 0.55]]) {
  await item.dragTo(page.locator("#canvas"), { targetPosition: { x: box.width * fx, y: box.height * fy } });
}
const n = await page.evaluate((t) => state.instruments.filter((i) => i.type === t).length, TYPE);
if (n !== 2) throw new Error(`placed ${n} radios from the palette, not 2`);
// Size them as a radio stack and make the second one radio 2 with its
// volume row (NAV: touch to tune off), through setOpt (the inspector's own
// write).
await page.evaluate(([t, nav]) => {
  const radios = state.instruments.map((inst, i) => [inst, i]).filter(([inst]) => inst.type === t);
  radios.forEach(([inst], k) => Object.assign(inst, { row: k * 40, column: 125, span: { rows: 38, columns: 70 } }));
  const [, i2] = radios[1];
  select(i2);
  setOpt(state.instruments[i2], "radio_id", 2);
  if (nav) setOpt(state.instruments[i2], "touch_edit", false);
  else setOpt(state.instruments[i2], "show_volume", true);
  select(i2); renderCanvas();
}, [TYPE, NAV]);
await page.evaluate(() => document.fonts.ready);
await page.waitForTimeout(500);
await page.locator(".layout").screenshot({ path: resolve(outDir, "editor_two_radios.png") });
await page.locator("#canvas").screenshot({ path: resolve(outDir, "canvas_two_radios.png") });
console.log(await page.evaluate(() => serializeDesign()));
await browser.close();
