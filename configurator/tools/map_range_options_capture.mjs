// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// DCLTR6 (AER-7158): the moving map's properties panel, as the REAL editor
// (public/editor.html) draws it, cropped to the layer switches and the
// per-layer range options DCLTR5 (pyEfis#697) added. The saved design sets
// two of them (airports 173 NM, roads 120 NM); the rest show their default
// as the placeholder. No Worker runs: /api/* is answered here, and
// /assets/editor/* (schema.json included) is proxied to ASSET_ORIGIN, the dev
// site by default, whose schema is built from the #697 merge.
//
//   PW=/path/to/playwright-core CHROME=/path/to/chrome-headless-shell \
//   [PUBLIC=/path/to/configurator/public] node tools/map_range_options_capture.mjs OUT.png
//
// PUBLIC defaults to this checkout's public/; point it at an older tree for
// the before picture.

import { readFileSync } from "node:fs";
import { dirname, resolve, extname } from "node:path";
import { fileURLToPath } from "node:url";

const { chromium } = await import(resolve(process.env.PW, "index.mjs"));
const HERE = dirname(fileURLToPath(import.meta.url));
const PUBLIC = process.env.PUBLIC || resolve(HERE, "..", "public");
const ASSET_ORIGIN = process.env.ASSET_ORIGIN || "https://pyefis-dev.aerocommons.org";
const [out] = process.argv.slice(2);
if (!out) throw new Error("usage: PW=... CHROME=... node tools/map_range_options_capture.mjs OUT.png");

const DESIGN = `main: {screenWidth: 1920, screenHeight: 1080, defaultScreen: MAP}
screens:
  MAP:
    module: pyefis.screens.screenbuilder
    title: MAP
    layout: {rows: 110, columns: 200}
    instruments:
      - type: moving_map
        row: 0
        column: 0
        span: {rows: 110, columns: 200}
        options:
          range_key: MAPRANGE
          airports_max_nm: 173
          roads_max_nm: 120
`;

const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml" };
const browser = await chromium.launch({ executablePath: process.env.CHROME });
const page = await browser.newPage({ viewport: { width: 1400, height: 6000 } });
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
// The layer options are advanced (DSC3): open Show all, Layers expanded.
await page.evaluate(() => {
  state.optionsView = { all: true, query: "", changed: false, open: { "moving_map:layers": true } };
  const c = $("codeToggle"); if (c.checked) c.click(); select(0);
});

// From the roads switch down to the traffic switch, the panel's full width.
const box = async (label) => page.evaluate((l) => {
  const f = [...document.querySelectorAll("#props .field")].find((e) => e.querySelector("label")?.firstChild?.textContent === l);
  const r = f.getBoundingClientRect();
  const p = document.getElementById("props").getBoundingClientRect();
  return { x: p.x, y: r.y, w: p.width, b: r.bottom };
}, label);
const top = await box("Layer: roads"), bottom = await box("Layer: traffic");
await page.screenshot({ path: out, clip: { x: top.x, y: top.y - 6, width: top.w, height: bottom.b - top.y + 12 } });
await browser.close();
