// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// makerplane-data#19, Phase B: the knob editor's per-type edit options, driven
// through the REAL editor (public/editor.html) with real clicks. A screen with
// an arc gauge and an airspeed tape, both on the knob ring. Each one's Knob
// section is captured (the gauge's catalogue entry declares the simple edit
// options, the tape's declares none); then the gauge's "write while turning"
// is ticked and its step set, the design is saved (the PUT is kept here), the
// page is reloaded from what was saved, and the gauge's Knob section is
// captured again. No Worker runs: /api/* is answered here and /assets/editor/*
// is proxied -- schema.json from ASSET_ORIGIN (default the dev site),
// fix_keys.json from FIX_ORIGIN (default prod; the dev bucket has none).
//
//   PW=/path/to/node_modules/playwright-core CHROME=/path/to/chrome-headless-shell \
//     node tools/knob_edit_capture.mjs OUTDIR

import { readFileSync, mkdirSync, writeFileSync } from "node:fs";
import { dirname, resolve, extname } from "node:path";
import { fileURLToPath } from "node:url";

const { chromium } = await import(resolve(process.env.PW, "index.mjs"));
const HERE = dirname(fileURLToPath(import.meta.url));
const PUBLIC = resolve(HERE, "..", "public");
const ASSET_ORIGIN = process.env.ASSET_ORIGIN || "https://pyefis-dev.aerocommons.org";
const FIX_ORIGIN = process.env.FIX_ORIGIN || "https://pyefis.aerocommons.org";
const [outDir] = process.argv.slice(2);
if (!outDir) throw new Error("usage: OUTDIR");
mkdirSync(outDir, { recursive: true });

let stored = `main: {screenWidth: 1024, screenHeight: 600, defaultScreen: PANEL}
screens:
  PANEL:
    module: pyefis.screens.screenbuilder
    title: PANEL
    layout: {rows: 110, columns: 200}
    encoder: ENC3
    encoder_button: BTN3
    encoder_timeout: 10000
    instruments:
      - {type: arc_gauge, row: 5, column: 5, span: {rows: 45, columns: 60}, options: {name: RPM, dbkey: TACH1, encoder_order: 10}}
      - {type: airspeed_tape, row: 5, column: 75, span: {rows: 95, columns: 30}, options: {encoder_order: 20}}
`;

const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml" };
const browser = await chromium.launch({ executablePath: process.env.CHROME });
const page = await browser.newPage({ viewport: { width: 1640, height: 2400 } });
await page.route("http://editor.local/**", async (route) => {
  const req = route.request();
  const p = new URL(req.url()).pathname;
  if (p === "/api/me") return route.fulfill({ json: { id: 1, email: "capture@local" } });
  if (p === "/api/devices/1/config" && req.method() === "PUT") {
    stored = JSON.parse(req.postData()).yaml;
    return route.fulfill({ json: { version: 2 } });
  }
  if (p === "/api/devices/1/config") return route.fulfill({ body: stored, contentType: "text/yaml" });
  if (p.startsWith("/api/")) return route.fulfill({ status: 404, body: "" });
  if (p.startsWith("/assets/")) {
    const origin = p.endsWith("/fix_keys.json") ? FIX_ORIGIN : ASSET_ORIGIN;
    const r = await fetch(`${origin}${p}?capture=${Date.now()}`);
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

const open = async () => {
  await page.goto("http://editor.local/editor?device=1");
  await page.waitForFunction(() => typeof state !== "undefined" && state.instruments && state.instruments.length === 2);
  await page.evaluate(() => document.fonts.ready);
};

// The selected instrument's Knob section, from its heading to the foot of the
// panel's last child, and the option names its Knob edit form shows.
const knobShot = async (i, name) => {
  await page.evaluate((i) => select(i), i);
  const h = page.locator("#props h3", { hasText: /^Knob$/ });
  const hb = await h.boundingBox(), pb = await page.locator("#props").boundingBox();
  const end = await page.evaluate(() => {
    const kids = [...$("props").children];
    const k = kids.findIndex((e) => e.tagName === "H3" && e.textContent === "Knob");
    const after = kids.slice(k).find((e, j) => j > 0 && e.tagName === "H3");
    const last = after ? after.previousElementSibling : kids.at(-1);
    return last.getBoundingClientRect().bottom;
  });
  await page.screenshot({ path: resolve(outDir, name),
    clip: { x: Math.floor(pb.x), y: Math.floor(hb.y - 8), width: Math.ceil(pb.width), height: Math.ceil(end - hb.y + 16) } });
  const form = await page.evaluate((i) => knobEditOptions(state.instruments[i]).map(([n]) => n), i);
  // Each moved option is drawn once in the whole panel: under Knob edit, not
  // also in the generic Options list.
  const counts = await page.evaluate((form) => {
    const meta = state.schema.instruments[state.instruments[state.selected].type];
    const labels = [...$("props").querySelectorAll(".field > label")].map((l) => l.textContent);
    return Object.fromEntries(form.map((n) => [n, labels.filter((t) => t === meta.options[n].label).length]));
  }, form);
  console.log(`${name}  ${state_type(i)}  knob edit: ${JSON.stringify(form)}  fields drawn: ${JSON.stringify(counts)}`);
};
const state_type = (i) => (i === 0 ? "arc_gauge" : "airspeed_tape");

await open();
console.log("schema encoder.options, arc_gauge:",
  JSON.stringify(await page.evaluate(() => state.schema.instruments.arc_gauge.encoder.options)));
await knobShot(0, "knob_b1_arc_gauge.png");
await knobShot(1, "knob_b2_airspeed_tape.png");

// Tick "write while turning" and set the step, through the fields themselves.
await page.evaluate(() => select(0));
const field = (opt) => page.locator("#props .field").filter({
  has: page.locator("label", { hasText: new RegExp("^" + opt) }) });
const labelOf = (n) => page.evaluate((n) => state.schema.instruments.arc_gauge.options[n].label, n);
await field(await labelOf("encoder_set_real_time")).locator("input").click();
await field(await labelOf("encoder_multiplier")).locator("input").fill("0.5");
await page.locator("#save").click();
await page.waitForFunction(() => /Saved/.test(document.body.innerText));
writeFileSync(resolve(outDir, "knob_b_saved.yaml"), stored);

await open();                                  // reload from what was saved
await knobShot(0, "knob_b3_arc_gauge_reloaded.png");
console.log("reloaded RPM options:", JSON.stringify(await page.evaluate(() => state.instruments[0].options)));
console.log("page errors:", JSON.stringify(errors));
await browser.close();
