// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-7871 (tab_section Phase C), driven through the REAL editor
// (public/editor.html) with real mouse drags and clicks: the layers panel
// listing a tab's children, an existing top-level gauge dragged into the
// tab_section's showing tab (mid-drag and after), the tab's children
// reordered from the layers panel, and the gauge dragged back off the tab
// onto the screen. Each step writes a screenshot of canvas + properties and
// the step's saved YAML. No Worker runs: /api/* is answered here and
// /assets/editor/* is proxied from ASSET_ORIGIN (default the dev site).
//
//   PW=/path/to/node_modules/playwright CHROME=/path/to/chrome-headless-shell \
//     node tools/tab_phase_c_capture.mjs OUTDIR

import { readFileSync, mkdirSync, writeFileSync } from "node:fs";
import { dirname, resolve, extname } from "node:path";
import { fileURLToPath } from "node:url";

const { chromium } = await import(resolve(process.env.PW, "index.mjs"));
const HERE = dirname(fileURLToPath(import.meta.url));
const PUBLIC = resolve(HERE, "..", "public");
const ASSET_ORIGIN = process.env.ASSET_ORIGIN || "https://pyefis-dev.aerocommons.org";
const [outDir] = process.argv.slice(2);
if (!outDir) throw new Error("usage: OUTDIR");
mkdirSync(outDir, { recursive: true });

const DESIGN = `main: {screenWidth: 1024, screenHeight: 600, defaultScreen: PANEL}
screens:
  PANEL:
    module: pyefis.screens.screenbuilder
    title: PANEL
    layout: {rows: 110, columns: 200}
    instruments:
      - type: tab_section
        row: 5
        column: 5
        span: {rows: 100, columns: 110}
        tabs:
          - label: ENGINE
            layout: {rows: 110, columns: 200}
            instruments:
              - {type: static_text, row: 5, column: 10, span: {rows: 15, columns: 80}, options: {text: ENGINE}}
              - {type: vertical_bar_gauge, row: 30, column: 140, span: {rows: 70, columns: 40}, options: {name: OILP, dbkey: OILP1}}
          - label: FUEL
            layout: {rows: 110, columns: 200}
            instruments:
              - {type: static_text, row: 5, column: 10, span: {rows: 15, columns: 80}, options: {text: FUEL}}
      - {type: arc_gauge, row: 10, column: 130, span: {rows: 40, columns: 55}, options: {name: RPM, dbkey: TACH1}}
`;

const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml" };
const browser = await chromium.launch({ executablePath: process.env.CHROME });
const page = await browser.newPage({ viewport: { width: 1640, height: 900 } });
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
const errors = [];
page.on("pageerror", (e) => errors.push(String(e)));
page.on("dialog", (d) => d.accept());
await page.goto("http://editor.local/editor?device=1");
await page.waitForFunction(() => typeof state !== "undefined" && state.instruments && state.instruments.length === 2);
await page.evaluate(() => document.fonts.ready);

const shot = async (name) => {
  await page.evaluate(() => { const c = $("codeToggle"); if (c && c.checked) c.click(); });
  await page.waitForTimeout(200);
  const canvas = await page.locator("#canvas").boundingBox();
  const props = await page.locator("#props").boundingBox();
  const x = Math.floor(canvas.x), y = Math.floor(Math.min(canvas.y, props.y));
  await page.screenshot({ path: resolve(outDir, name),
    clip: { x, y, width: Math.ceil(props.x + props.width - x), height: Math.ceil(Math.max(canvas.height, 560)) } });
};
const save = async (name) => {
  writeFileSync(resolve(outDir, name), await page.evaluate(() => serializeDesign()));
  console.log(name, JSON.stringify(await page.evaluate(() => ({
    screen: state.instruments.map((i) => [i.type, i.row, i.column, i.span.rows, i.span.columns]),
    tab: (state.instruments.find((i) => i.type === "tab_section")?.tabs[0].instruments || [])
      .map((i) => [i.type, i.row, i.column, i.span.rows, i.span.columns]),
    sel: state.selected, nestedSel: state.nestedSel,
  }))));
};
const centre = async (sel) => {
  const b = await page.locator(sel).first().boundingBox();
  return { x: b.x + b.width / 2, y: b.y + b.height / 2 };
};

// 1. The layers panel lists both tabs' children under the tab_section.
await page.evaluate(() => select(0));
await shot("phase_c_1_layers.png");
await save("phase_c_1.yaml");

// 2. Drag the top-level arc gauge into the showing (ENGINE) tab: grab it near
// its top-left so it is not dropped on its own handle, release inside the tab.
const g = await page.locator('#canvas .inst[data-i="1"]').boundingBox();
const content = await page.locator('#canvas .inst[data-i="0"] > .tab-twin > .tab-twin-content').boundingBox();
await page.mouse.move(g.x + 10, g.y + 10);
await page.mouse.down();
const steps = 12, tx = content.x + content.width * 0.25, ty = content.y + content.height * 0.45;
for (let k = 1; k <= steps; k++) {
  await page.mouse.move(g.x + 10 + (tx - g.x - 10) * k / steps, g.y + 10 + (ty - g.y - 10) * k / steps);
}
await shot("phase_c_2_drag_into_tab.png");   // the tab's green drop outline
await page.mouse.up();
await shot("phase_c_3_in_tab.png");
await save("phase_c_3.yaml");

// 3. Send the gauge to the back of the tab from the layers panel.
await page.locator("#props ul.layers li.layer.nested.sel").click();
await page.locator("#props .layer-tools button[aria-label='Send to back']").click();
await shot("phase_c_4_reordered.png");
await save("phase_c_4.yaml");

// 4. Drag it off the tab onto the empty right side of the screen.
const canvasBox = await page.locator("#canvas").boundingBox();
const kid = await centre('#canvas .inst[data-child].sel');
await page.mouse.move(kid.x, kid.y);
await page.mouse.down();
const ox = canvasBox.x + canvasBox.width * 0.75, oy = canvasBox.y + canvasBox.height * 0.6;
for (let k = 1; k <= steps; k++) await page.mouse.move(kid.x + (ox - kid.x) * k / steps, kid.y + (oy - kid.y) * k / steps);
await shot("phase_c_5_drag_out.png");
await page.mouse.up();
await shot("phase_c_6_out_of_tab.png");
await save("phase_c_6.yaml");

console.log("page errors:", JSON.stringify(errors));
await browser.close();
