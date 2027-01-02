// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// DSC3 (makerplane-data#501): the moving map's properties panel, as the REAL
// editor (public/editor.html) draws it, in each view the options list has.
// No Worker runs: /api/* is answered here, and /assets/editor/* is proxied to
// ASSET_ORIGIN (the dev site by default). SCHEMA, when set, is served as
// schema.json instead: a schema built from a pyEfis branch whose options
// carry their groups and tiers (DSC2, pyEfis#1117) before it reaches dev.
//
//   PW=/path/to/playwright CHROME=/path/to/chrome-headless-shell \
//   [PUBLIC=/path/to/configurator/public] [SCHEMA=/path/to/schema.json] \
//   node tools/options_list_capture.mjs OUTDIR [scene ...]
//
// Scenes: panel (as it opens), all (Show all, Layers open), search (a word of
// an option's help), help (an option's help card), changed (the changed
// filter), colour (a colour's theme note), canvas (the instrument preview
// alone, to compare before and after). PUBLIC defaults to this checkout's
// public/; point it at an older tree for the before pictures.

import { readFileSync } from "node:fs";
import { dirname, resolve, extname } from "node:path";
import { fileURLToPath } from "node:url";

const { chromium } = await import(resolve(process.env.PW, "index.mjs"));
const HERE = dirname(fileURLToPath(import.meta.url));
const PUBLIC = process.env.PUBLIC || resolve(HERE, "..", "public");
const ASSET_ORIGIN = process.env.ASSET_ORIGIN || "https://pyefis-dev.aerocommons.org";
const [outdir, ...asked] = process.argv.slice(2);
if (!outdir) throw new Error("usage: PW=... CHROME=... node tools/options_list_capture.mjs OUTDIR [scene ...]");
const scenes = asked.length ? asked : ["panel", "all", "search", "help", "changed", "colour", "canvas"];

// A moving map that sets a range and a custom road colour, so the changed
// filter and the colour note have something to show.
const DESIGN = `main: {screenWidth: 1280, screenHeight: 800, defaultScreen: MAP}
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
          range_nm: 20
          road_color: '#d08040'
`;

const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml" };
const browser = await chromium.launch({ executablePath: process.env.CHROME });

async function open() {
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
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
  await page.evaluate(() => { const c = $("codeToggle"); if (c.checked) c.click(); select(0); });
  return page;
}

// The properties panel from its Options heading to the end of its content,
// at full height however long the list is.
async function shootPanel(page, path, from = "Options") {
  const box = await page.evaluate((h) => {
    const p = document.getElementById("props");
    p.style.overflow = "visible"; p.style.height = "auto"; p.style.maxHeight = "none";
    const head = [...p.querySelectorAll("h3")].find((e) => e.textContent === h) || p.firstElementChild;
    const r = p.getBoundingClientRect(), t = head.getBoundingClientRect();
    const kids = [...p.children].filter((e) => e.offsetParent !== null);
    const bottom = Math.max(...kids.map((e) => e.getBoundingClientRect().bottom));
    return { x: r.x, y: t.y - 6, w: r.width, h: bottom - t.y + 18 };
  }, from);
  await page.setViewportSize({ width: 1280, height: Math.max(900, Math.ceil(box.y + box.h + 20)) });
  await page.screenshot({ path, clip: { x: box.x, y: box.y, width: box.w, height: box.h } });
}

for (const scene of scenes) {
  const page = await open();
  const path = resolve(outdir, `${scene}.png`);
  if (scene === "all") {
    await page.click("#props .opt-tools button:has-text('Show all')");
    await page.evaluate(() => {
      for (const d of document.querySelectorAll("#props details.opt-group"))
        d.open = d.querySelector("summary").firstChild.textContent === "Layers";
    });
  } else if (scene === "search") {
    await page.fill("#props .opt-tools input[type=search]", "victor");
  } else if (scene === "help") {
    // The label's first text is the option's name; Reset sits in it too.
    await page.evaluate(() => [...document.querySelectorAll("#props .field")]
      .find((f) => f.querySelector("label").firstChild.textContent === "Range (NM)").querySelector(".info").click());
  } else if (scene === "changed") {
    await page.click("#props .opt-tools button:has-text('Changed')");
  } else if (scene === "colour") {
    await page.fill("#props .opt-tools input[type=search]", "colour");
  } else if (scene === "canvas") {
    await page.evaluate(() => select(-1));
    const c = await page.$("#canvas");
    await c.screenshot({ path });
    console.log(path);
    await page.close();
    continue;
  }
  await shootPanel(page, path);
  console.log(path);
  await page.close();
}
await browser.close();
