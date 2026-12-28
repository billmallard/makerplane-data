// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-9162 (TRIMIND1): the trim style in the REAL editor and the takeoff trim
// range on the REAL aircraft page. No Worker runs: /api/* is answered here.
//   EDITOR_OUT  a panel with pitch, roll and yaw trim gauges, the pitch one
//               selected so the inspector shows Style and the end labels. The
//               device's served aircraft.ini (built by public/aircraft_ini.js
//               from a profile with pitch 10 to 35 and yaw -20 to 10) gives
//               the pitch and yaw gauges their band; roll has none set.
//   AIRCRAFT_OUT  the aircraft page's Takeoff trim card (demo mode), pitch
//               10 to 35 typed in, and yaw 20 to -20, which it refuses.
// /assets/editor/schema.json is SCHEMA (built from pyEfis aer-9146/trimind1,
// `python -m pyefis.editor.schema`, which declares bar_style); the rest of
// /assets/editor/* is proxied to ASSET_ORIGIN (default the dev site).
//
//   PW=/path/to/playwright-core CHROME=/path/to/chrome-headless-shell \
//   SCHEMA=/path/to/schema.json node tools/trim_editor_capture.mjs EDITOR_OUT AIRCRAFT_OUT

import { readFileSync } from "node:fs";
import { dirname, resolve, extname } from "node:path";
import { fileURLToPath } from "node:url";
import { buildAircraftIni } from "../public/aircraft_ini.js";

const { chromium } = await import(resolve(process.env.PW, "index.mjs"));
const HERE = dirname(fileURLToPath(import.meta.url));
const PUBLIC = resolve(HERE, "..", "public");
const ASSET_ORIGIN = process.env.ASSET_ORIGIN || "https://pyefis-dev.aerocommons.org";
const [editorOut, aircraftOut] = process.argv.slice(2);
if (!editorOut || !aircraftOut) throw new Error("usage: ... EDITOR_OUT AIRCRAFT_OUT");

// As the stock includes set them (pyEfis includes/trim/*-slider-button-control.yaml).
const trim = (key, name, high, low) => `{name: ${name}, dbkey: ${key}, bar_style: trim, high_label: ${high}, low_label: ${low}, show_value: false, show_units: false}`;
const DESIGN = `main: {screenWidth: 1920, screenHeight: 1080, defaultScreen: PFD}
screens:
  PFD:
    module: pyefis.screens.screenbuilder
    title: PFD
    layout: {rows: 110, columns: 200}
    instruments:
      - {type: atitude_indicator, row: 0, column: 40, span: {rows: 70, columns: 120}}
      - {type: vertical_bar_gauge, row: 70, column: 1, span: {rows: 36, columns: 10}, options: ${trim("TRIMP", "TRIM", "UP", "DN")}}
      - {type: horizontal_bar_gauge, row: 78, column: 13, span: {rows: 10, columns: 26}, options: ${trim("TRIMR", "ROLL", "R", "L")}}
      - {type: horizontal_bar_gauge, row: 93, column: 13, span: {rows: 10, columns: 26}, options: ${trim("TRIMY", "YAW", "R", "L")}}
`;
const PROFILE = { schema_version: 1, meta: {}, values: {
  "TRIMP.takeoffLow": 10, "TRIMP.takeoffHigh": 35, "TRIMY.takeoffLow": -20, "TRIMY.takeoffHigh": 10 } };
const PREFS = { preferences: {}, fixgw: { aircraft_ini: buildAircraftIni(PROFILE, ["capture"]) } };

const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml" };
const browser = await chromium.launch({ executablePath: process.env.CHROME });
const page = await browser.newPage({ viewport: { width: 1700, height: 1100 } });
page.on("dialog", (d) => d.accept());
await page.route("http://editor.local/**", async (route) => {
  const p = new URL(route.request().url()).pathname;
  if (p === "/api/me") return route.fulfill({ json: { id: 1, email: "capture@local" } });
  if (p === "/api/devices/1/config") return route.fulfill({ body: DESIGN, contentType: "text/yaml" });
  if (p === "/api/devices/1/preferences") return route.fulfill({ json: PREFS });
  if (p.startsWith("/api/")) return route.fulfill({ status: 404, body: "" });
  if (p === "/assets/editor/schema.json" && process.env.SCHEMA)
    return route.fulfill({ body: readFileSync(process.env.SCHEMA), contentType: "application/json" });
  if (p.startsWith("/assets/")) {
    const r = await fetch(`${ASSET_ORIGIN}${p}?capture=${Date.now()}`);
    return route.fulfill({ status: r.status, body: Buffer.from(await r.arrayBuffer()),
                           contentType: r.headers.get("content-type") || "" });
  }
  const file = p === "/editor" ? resolve(PUBLIC, "editor.html")
    : p === "/aircraft" ? resolve(PUBLIC, "aircraft.html") : resolve(PUBLIC, p.slice(1));
  try {
    return route.fulfill({ body: readFileSync(file), contentType: TYPES[extname(file)] || "application/octet-stream" });
  } catch { return route.fulfill({ status: 404, body: "" }); }
});

await page.goto("http://editor.local/editor?device=1");
await page.waitForFunction(() => typeof state !== "undefined" && state.instruments && state.instruments.length === 4);
await page.evaluate(() => { const c = $("codeToggle"); if (c.checked) c.click(); });
await page.evaluate(() => { select(state.instruments.findIndex((i) => i.options && i.options.dbkey === "TRIMP")); renderCanvas(); });
await page.evaluate(() => document.fonts.ready);
await page.waitForTimeout(500);
const twins = await page.locator("#canvas .trimgauge").count();
if (twins !== 3) throw new Error(`the canvas shows ${twins} trim twins, not 3`);
const bands = await page.locator('#canvas .trimgauge rect[fill="rgb(0,255,0)"]').count();
if (bands !== 2) throw new Error(`${bands} takeoff bands drawn, not 2 (pitch and yaw)`);
await page.locator(".layout").screenshot({ path: editorOut });

await page.goto("http://editor.local/aircraft?demo=1");
await page.waitForFunction(() => typeof profile !== "undefined" && document.getElementById("trim-TRIMP-low"));
for (const [id, v] of [["trim-TRIMP-low", "10"], ["trim-TRIMP-high", "35"], ["trim-TRIMY-low", "20"], ["trim-TRIMY-high", "-20"]])
  await page.fill(`#${id}`, v);
const errText = await page.locator("#errbox").textContent();
if (!/Yaw takeoff trim: the low end \(20%\) must be below the high end \(-20%\)/.test(errText))
  throw new Error(`the page did not refuse yaw 20 to -20: ${errText}`);
// The card, with the refusal the page shows at the top of the groups below it.
await page.evaluate(() => {
  const card = document.getElementById("takeoff-trim"), box = document.getElementById("errbox");
  card.appendChild(box.cloneNode(true));
  window.scrollTo(0, 0);
});
await page.locator("#takeoff-trim").screenshot({ path: aircraftOut });
console.log(errText);
await browser.close();
