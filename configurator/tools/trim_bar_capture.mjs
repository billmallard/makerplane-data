// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-9162 (TRIMIND1): render the editor's trim-style bar gauge twin
// (trimBarSVG, extracted from the REAL public/editor.html) for each evidence
// state, at device px over black, laid out as tools/trim_bar_oracle.py
// --render lays out the real widgets: the twin half of the side-by-side.
// FONT_DIR holds the DejaVu TTFs the editor loads (dejavu-fonts-ttf 2.37).
//
//   python3 tools/trim_bar_oracle.py --states > states.json
//   PW=/path/to/node_modules/playwright-core CHROME=/path/to/chrome-headless-shell \
//   FONT_DIR=/path/to/dejavu/ttf node tools/trim_bar_capture.mjs states.json OUT.png
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { editorSource, extractFunction, extractConst } from "../test/support/extract.mjs";

const { chromium } = await import(resolve(process.env.PW, "index.mjs"));
const [statesFile, out] = process.argv.slice(2);
const states = JSON.parse(readFileSync(statesFile, "utf8"));
const src = editorSource();
const { trimBarSVG } = new Function(`
  ${["TRIM_KEY_RANGE", "TRIM_COLORS"].map((c) => extractConst(src, c)).join("\n")}
  ${["pyRound", "pyFixed1", "pyFixed", "trimBarOps", "ndFont", "trimBarSVG"].map((f) => extractFunction(src, f)).join("\n\n")}
  const barNameLine = (name) => ({ text: name || "" });
  return { trimBarSVG };
`)();

// The oracle's layout: verticals in one row, horizontals under them, 24 px apart.
const gap = 24, verts = states.filter((s) => s.type === "vertical_bar_gauge"),
  horiz = states.filter((s) => s.type === "horizontal_bar_gauge");
const W = Math.max(verts.length * (96 + gap), horiz.length * (250 + gap)) + gap, H = 10 + 353 + gap + 98 + 10;
const cell = (s, x, y) => `<div style="position:absolute;left:${x}px;top:${y}px;width:${s.w}px;height:${s.h}px">`
  + trimBarSVG(s.options, s.type === "vertical_bar_gauge", s.w, s.h,
               { value: s.pose.value, band: s.pose.band ?? null, flag: s.pose.flag ?? null }) + "</div>";
let body = "", x = gap;
for (const s of verts) { body += cell(s, x, 10); x += s.w + gap; }
x = gap;
for (const s of horiz) { body += cell(s, x, 10 + 353 + gap); x += s.w + gap; }

const html = `<!doctype html><style>
  @font-face { font-family: "DejaVu Sans Condensed"; src: url("http://cap.test/DejaVuSansCondensed.ttf"); }
  html, body { margin: 0; background: #000; }
  #f { position: relative; width: ${W}px; height: ${H}px; }
  .gauge-svg { width: 100%; height: 100%; display: block; }
</style><div id="f">${body}</div>`;

const browser = await chromium.launch({ executablePath: process.env.CHROME });
const page = await browser.newPage({ viewport: { width: W + 20, height: H + 20 }, deviceScaleFactor: 1 });
await page.route("http://cap.test/**", (route) => {
  const name = new URL(route.request().url()).pathname.slice(1);
  if (name === "") return route.fulfill({ body: html, contentType: "text/html" });
  return route.fulfill({ body: readFileSync(resolve(process.env.FONT_DIR, name)), contentType: "font/ttf" });
});
await page.goto("http://cap.test/");
await page.evaluate(() => document.fonts.ready);
await page.locator("#f").screenshot({ path: out });
await browser.close();
