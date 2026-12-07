// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-7531: the editor drawing the panel a bench device runs, one tab page in front.
// SCREEN is the device's installed screen file (config-pull's
// `screens/managed.yaml`, one screen at the top level). It is wrapped as the
// editor's stored design at the device's screen size and loaded through a
// mocked /api/devices/1/config. TAB names the tab_section page to bring to
// the front, as on the device. The editor page and its modules come from
// EDITOR_ORIGIN when set (the deployed site, so the capture shows what is
// served), else from this checkout's public/; /assets/editor/* always comes
// from ASSET_ORIGIN (default the dev site).
//
//   PW=/path/to/playwright-core CHROME=/path/to/chrome-headless-shell \
//   SCREEN=managed.yaml TAB=Radio W=1920 H=1080 [EDITOR_ORIGIN=https://pyefis-dev.aerocommons.org] \
//   node tools/tab_page_bench_capture.mjs OUT.png

import { readFileSync } from "node:fs";
import { dirname, resolve, extname } from "node:path";
import { fileURLToPath } from "node:url";

const { chromium } = await import(resolve(process.env.PW, "index.mjs"));
const HERE = dirname(fileURLToPath(import.meta.url));
const PUBLIC = resolve(HERE, "..", "public");
const ASSET_ORIGIN = process.env.ASSET_ORIGIN || "https://pyefis-dev.aerocommons.org";
const EDITOR_ORIGIN = process.env.EDITOR_ORIGIN || "";
const [out] = process.argv.slice(2);
const W = Number(process.env.W || 1920), H = Number(process.env.H || 1080);
const screen = readFileSync(process.env.SCREEN, "utf8");
const name = screen.match(/^([A-Za-z0-9_]+):/m)[1];
const DESIGN = `main: {screenWidth: ${W}, screenHeight: ${H}, defaultScreen: ${name}}\nscreens:\n`
  + screen.split("\n").map((l) => (l ? "  " + l : l)).join("\n");

const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".json": "application/json" };
const fetched = async (url) => {
  const r = await fetch(`${url}${url.includes("?") ? "&" : "?"}capture=${Date.now()}`);
  return { status: r.status, body: Buffer.from(await r.arrayBuffer()), contentType: r.headers.get("content-type") || "" };
};
const browser = await chromium.launch({ executablePath: process.env.CHROME });
const page = await browser.newPage({ viewport: { width: 2000, height: 1300 } });
page.on("dialog", (d) => d.accept());
await page.route("http://editor.local/**", async (route) => {
  const p = new URL(route.request().url()).pathname;
  if (p === "/api/me") return route.fulfill({ json: { id: 1, email: "capture@local" } });
  if (p === "/api/devices/1/config") return route.fulfill({ body: DESIGN, contentType: "text/yaml" });
  if (p.startsWith("/api/")) return route.fulfill({ status: 404, body: "" });
  if (p.startsWith("/assets/")) return route.fulfill(await fetched(`${ASSET_ORIGIN}${p}`));
  if (EDITOR_ORIGIN) return route.fulfill(await fetched(`${EDITOR_ORIGIN}${p}`));
  const file = p === "/editor" ? resolve(PUBLIC, "editor.html") : resolve(PUBLIC, p.slice(1));
  try {
    return route.fulfill({ body: readFileSync(file), contentType: TYPES[extname(file)] || "application/octet-stream" });
  } catch { return route.fulfill({ status: 404, body: "" }); }
});
await page.goto("http://editor.local/editor?device=1");
await page.waitForFunction(() => typeof state !== "undefined" && state.instruments && state.instruments.length > 0);
await page.evaluate(() => { const c = $("codeToggle"); if (c.checked) c.click(); });
const shown = await page.evaluate((tab) => {
  const ts = state.instruments.find((i) => i.type === "tab_section");
  const k = ts.tabs.findIndex((t) => t.label === tab);
  ts.activeTab = k;
  select(-1); renderCanvas();
  return { k, radios: ts.tabs[k].instruments.filter((i) => i.type === "com_radio").length,
    twins: document.querySelectorAll("#canvas .cr-row").length };
}, process.env.TAB || "Radio");
await page.evaluate(() => document.fonts.ready);
await page.waitForTimeout(800);
await page.locator("#canvas").screenshot({ path: out });
console.log(JSON.stringify({ editor: EDITOR_ORIGIN || "checkout", ...shown }));
await browser.close();
