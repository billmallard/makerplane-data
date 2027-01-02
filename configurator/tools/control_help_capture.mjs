// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// EDT1 (makerplane-data#502): the REAL editor (public/editor.html) with its
// controls' tooltips and accessible names. Captures:
//
//   toolbar.png          the toolbar with the pointer away, for a before and
//                        after comparison (EDT1 changes no look)
//   toolbar_aria.txt     the toolbar's accessibility tree: each control's name
//   tip_<key>.png        the pointer on one control, with its tooltip text
//
// Headless Chromium does not paint the browser's native tooltip, so a tip
// capture hovers the control, reads the title the page set on it (or on the
// label around it) and draws that text in a box under the control. The words
// are the page's own; the box is the capture's.
//
// No Worker runs: /api/* is answered here and /assets/editor/* is proxied to
// ASSET_ORIGIN (default the dev site). PUBLIC_DIR serves another checkout's
// public/ (the before capture); TIPS=0 skips the tip captures.
//
//   PW=/path/to/playwright-core CHROME=/path/to/chrome-headless-shell \
//   node tools/control_help_capture.mjs OUTDIR

import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { dirname, resolve, extname } from "node:path";
import { fileURLToPath } from "node:url";

const { chromium } = await import(resolve(process.env.PW, "index.mjs"));
const HERE = dirname(fileURLToPath(import.meta.url));
const PUBLIC = process.env.PUBLIC_DIR || resolve(HERE, "..", "public");
const ASSET_ORIGIN = process.env.ASSET_ORIGIN || "https://pyefis-dev.aerocommons.org";
const TIPS = process.env.TIPS !== "0";
const [outDir] = process.argv.slice(2);
if (!outDir) throw new Error("usage: PW=... CHROME=... node tools/control_help_capture.mjs OUTDIR");
mkdirSync(outDir, { recursive: true });

// Two screens, the second open and bound to the knob, so Set default and the
// knob's Rotation and Push pickers all show.
const DESIGN = `main: {screenWidth: 1280, screenHeight: 800, defaultScreen: PFD}
screens:
  PFD:
    module: pyefis.screens.screenbuilder
    title: PFD
    layout: {rows: 110, columns: 200}
    instruments:
      - {type: arc_gauge, row: 10, column: 10, span: {rows: 40, columns: 60}, options: {name: RPM, dbkey: TACH1}}
  ENGINE:
    module: pyefis.screens.screenbuilder
    title: ENGINE
    layout: {rows: 110, columns: 200}
    encoder: ENC3
    encoder_button: BTN3
    instruments:
      - {type: arc_gauge, row: 10, column: 10, span: {rows: 40, columns: 60}, options: {name: RPM, dbkey: TACH1, encoder_order: 10}}
`;

const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml" };
const browser = await chromium.launch({ executablePath: process.env.CHROME });
const page = await browser.newPage({ viewport: { width: 1900, height: 900 } });
page.on("dialog", (d) => d.accept());
await page.route("http://editor.local/**", async (route) => {
  const p = new URL(route.request().url()).pathname;
  if (p === "/api/me") return route.fulfill({ json: { id: 1, email: "capture@local" } });
  if (p === "/api/devices/1/config") return route.fulfill({ body: DESIGN, contentType: "text/yaml" });
  if (p.startsWith("/api/")) return route.fulfill({ status: 404, body: "" });
  if (p.startsWith("/assets/")) {
    const r = await fetch(`${ASSET_ORIGIN}${p}`);
    return route.fulfill({ status: r.status, body: Buffer.from(await r.arrayBuffer()),
                           contentType: r.headers.get("content-type") || "" });
  }
  const file = p === "/editor" ? resolve(PUBLIC, "editor.html") : resolve(PUBLIC, p.slice(1));
  try {
    return route.fulfill({ body: readFileSync(file), contentType: TYPES[extname(file)] || "application/octet-stream" });
  } catch { return route.fulfill({ status: 404, body: "" }); }
});
await page.goto("http://editor.local/editor?device=1");
await page.waitForFunction(() => typeof state !== "undefined" && state.screens && state.screens.length === 2);
await page.evaluate(() => document.fonts.ready);
await page.mouse.move(950, 880);
await page.waitForTimeout(300);
await page.locator("header").screenshot({ path: resolve(outDir, "toolbar.png") });
writeFileSync(resolve(outDir, "toolbar_aria.txt"), await page.locator("header").ariaSnapshot() + "\n");
if (!TIPS) { await browser.close(); process.exit(0); }

// Open the second screen and select its gauge, so the panel shows the knob.
await page.evaluate(() => { switchScreen(1); select(0); });
await page.waitForTimeout(300);

async function tip(name, locator, region) {
  await locator.scrollIntoViewIfNeeded();
  await locator.hover();
  const box = await locator.boundingBox();
  const text = await locator.evaluate((e) => e.title || (e.closest("label") || {}).title || "");
  if (!text) throw new Error(`${name}: no title on the control`);
  await page.evaluate(({ x, y, text }) => {
    const d = document.createElement("div"); d.id = "capture-tip"; d.textContent = text;
    Object.assign(d.style, { position: "fixed", left: Math.min(x, innerWidth - 380) + "px", top: y + "px",
      maxWidth: "360px", background: "#f5f5f5", color: "#111", font: "12px sans-serif", padding: "4px 7px",
      border: "1px solid #767676", boxShadow: "1px 2px 4px rgba(0,0,0,.45)", zIndex: 99999 });
    document.body.appendChild(d);
  }, { x: box.x + 4, y: box.y + box.height + 8, text });
  const r = await region.boundingBox();
  const t = await page.locator("#capture-tip").boundingBox();
  const x0 = Math.min(r.x, t.x), y0 = Math.min(r.y, t.y);
  await page.screenshot({ path: resolve(outDir, `tip_${name}.png`),
    clip: { x: x0, y: y0, width: Math.max(r.x + r.width, t.x + t.width) - x0 + 4,
            height: Math.max(r.y + r.height, t.y + t.height) - y0 + 6 } });
  await page.evaluate(() => document.getElementById("capture-tip").remove());
  return text;
}

const header = page.locator("header");
console.log("snap:", await tip("snap", page.locator("#snapToggle"), header));
console.log("delete:", await tip("delete", page.locator("#del"), header));
const bar = page.locator("#screens-bar");
console.log("set_default:", await tip("set_default", bar.getByRole("button", { name: "Set default screen" }), bar));
const knob = page.locator(".knob-panel");
console.log("push:", await tip("push", page.getByRole("combobox", { name: "Push (encoder_button)" }), knob));
await browser.close();
