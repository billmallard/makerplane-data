// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-8562: render the editor's xpdr twin (xpGeom / xpSvg, extracted from the
// REAL public/editor.html) at device px, in the schema's preview state, the
// twin half of the side-by-side with tools/xpdr_oracle.py --render. The
// preview block is the one the oracle read from pyEfis
// (test/fixtures/xpdr_pyefis.json). FONT_DIR holds the DejaVu TTFs the editor
// loads from jsdelivr (dejavu-fonts-ttf 2.37); OPTIONS is optional JSON for
// the options, PREVIEW optional JSON merged into the preview (a `flags` map
// included, as the oracle's --render takes it).
//
//   PW=/path/to/node_modules/playwright-core CHROME=/path/to/chrome-headless-shell \
//   FONT_DIR=/path/to/dejavu/ttf node tools/xpdr_capture.mjs OUT.png W H
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { editorSource, extractFunction, extractConst } from "../test/support/extract.mjs";

const { chromium } = await import(resolve(process.env.PW, "index.mjs"));
const [out, W, H] = process.argv.slice(2);
const w = Number(W), h = Number(H);
const src = editorSource();
const CONSTS = ["XP_FONT_METRICS", "XP_COLORS", "XP_MODES", "XP_MODE_KEYS", "XP_SPECIAL_WORDS", "DEJAVU_ASCENT"];
const FUNCS = ["fontScale", "apColor", "apFontMetrics", "apFitToMask", "editIconGeom", "editIconSvg", "apEsc", "apRectSvg",
  "crBool", "crRound", "crAdj", "xpInt", "xpCodeText", "xpGeom", "xpStroke", "xpTextSvg", "xpSvg"];
const { xpGeom, xpSvg } = new Function(`
  ${CONSTS.map((c) => extractConst(src, c)).join("\n")}
  ${FUNCS.map((f) => extractFunction(src, f)).join("\n\n")}
  return { xpGeom, xpSvg };
`)();
const base = JSON.parse(readFileSync(new URL("../test/fixtures/xpdr_pyefis.json", import.meta.url), "utf8")).schema_preview;
const pv = { ...base, ...JSON.parse(process.env.PREVIEW || "{}") };
const svg = xpSvg(xpGeom(JSON.parse(process.env.OPTIONS || "{}"), pv, w, h));

// The editor's own @font-face set.
const face = (fam, wt, file) => `@font-face { font-family: "${fam}"; font-weight: ${wt}; src: url("http://cap.test/${file}"); }`;
const html = `<!doctype html><style>
  ${face("DejaVu Sans Condensed", 400, "DejaVuSansCondensed.ttf")}
  ${face("DejaVu Sans Condensed", 700, "DejaVuSansCondensed-Bold.ttf")}
  ${face("DejaVu Sans", 400, "DejaVuSans.ttf")}
  ${face("DejaVu Sans", 700, "DejaVuSans-Bold.ttf")}
  html, body { margin: 0; background: #000; }
  #f { width: ${w}px; height: ${h}px; }
  .gauge-svg { width: 100%; height: 100%; display: block; }
</style><div id="f">${svg}</div>`;

const browser = await chromium.launch({ executablePath: process.env.CHROME });
const page = await browser.newPage({ viewport: { width: w + 20, height: h + 20 }, deviceScaleFactor: 1 });
await page.route("http://cap.test/**", (route) => {
  const name = new URL(route.request().url()).pathname.slice(1);
  if (name === "") return route.fulfill({ body: html, contentType: "text/html" });
  return route.fulfill({ body: readFileSync(resolve(process.env.FONT_DIR, name)), contentType: "font/ttf" });
});
await page.goto("http://cap.test/");
await page.evaluate(() => document.fonts.ready);
await page.locator("#f").screenshot({ path: out });
await browser.close();
