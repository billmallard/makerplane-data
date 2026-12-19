// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-8480: render the editor's audio_panel twin (auGeom / auSvg, extracted
// from the REAL public/editor.html) at device px, in the schema's preview
// state, the twin half of the side-by-side with
// tools/audio_panel_oracle.py --render. The preview block is the one the
// oracle read from pyEfis (test/fixtures/audio_panel_pyefis.json). FONT_DIR
// holds the DejaVu TTFs the editor loads from jsdelivr (dejavu-fonts-ttf
// 2.37); OPTIONS is optional JSON for the options.
//
//   PW=/path/to/node_modules/playwright-core CHROME=/path/to/chrome-headless-shell \
//   FONT_DIR=/path/to/dejavu/ttf node tools/audio_panel_capture.mjs OUT.png W H
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { editorSource, extractFunction, extractConst } from "../test/support/extract.mjs";

const { chromium } = await import(resolve(process.env.PW, "index.mjs"));
const [out, W, H] = process.argv.slice(2);
const w = Number(W), h = Number(H);
const src = editorSource();
const CONSTS = ["AU_FONT_METRICS", "AU_COLORS", "AU_LAYOUT", "AU_LAMPS", "AU_MICS", "AU_LEVELS", "AU_PATH_CAUTIONS",
  "DEJAVU_ASCENT"];
const FUNCS = ["fontScale", "apColor", "apFontMetrics", "apFitToMask", "apEsc", "apRectSvg", "crBool", "crRadioId",
  "crRound", "crAdj", "crTextSvg", "auLevelText", "auGeom", "auSvg"];
const { auGeom, auSvg } = new Function(`
  ${CONSTS.map((c) => extractConst(src, c)).join("\n")}
  ${FUNCS.map((f) => extractFunction(src, f)).join("\n\n")}
  return { auGeom, auSvg };
`)();
const pv = JSON.parse(readFileSync(new URL("../test/fixtures/audio_panel_pyefis.json", import.meta.url), "utf8")).schema_preview;
const svg = auSvg(auGeom(JSON.parse(process.env.OPTIONS || "{}"), pv, w, h));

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
