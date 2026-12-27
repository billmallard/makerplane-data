// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-7531: render the editor's com_radio twin (crGeom / crSvg, extracted
// from the REAL public/editor.html) at device px, in the schema's preview
// state, the twin half of the side-by-side with
// tools/com_radio_oracle.py --render. The preview block is the one the
// oracle read from pyEfis (test/fixtures/com_radio_pyefis.json). FONT_DIR
// holds the DejaVu TTFs the editor loads from jsdelivr (dejavu-fonts-ttf
// 2.37); OPTIONS is optional JSON for the options. RADIO=nav renders the
// nav_radio twin instead (AER-7862: crGeom with NR_KIND, the preview block
// from test/fixtures/nav_radio_pyefis.json), beside
// tools/nav_radio_oracle.py --render.
//
//   PW=/path/to/node_modules/playwright-core CHROME=/path/to/chrome-headless-shell \
//   FONT_DIR=/path/to/dejavu/ttf node tools/com_radio_capture.mjs OUT.png W H
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { editorSource, extractFunction, extractConst } from "../test/support/extract.mjs";

const { chromium } = await import(resolve(process.env.PW, "index.mjs"));
const [out, W, H] = process.argv.slice(2);
const w = Number(W), h = Number(H);
const src = editorSource();
const NAV = process.env.RADIO === "nav";
const CONSTS = ["AP_FONT_METRICS", "CR_FONT_METRICS", "CR_COLORS", "CR_KIND", "NR_FONT_METRICS", "NR_COLORS",
  "NR_KIND", "DEJAVU_ASCENT"];
const FUNCS = ["fontScale", "apColor", "apFontMetrics", "apFitToMask", "editIconGeom", "editIconSvg",
  "apEsc", "apRectSvg", "crBool", "crRadioId", "crFixed", "crRound", "crAdj", "crCourseText", "crGeom", "crTextSvg",
  "crSvg"];
const { crGeom, crSvg, CR_KIND, NR_KIND } = new Function(`
  ${CONSTS.map((c) => extractConst(src, c)).join("\n")}
  ${FUNCS.map((f) => extractFunction(src, f)).join("\n\n")}
  return { crGeom, crSvg, CR_KIND, NR_KIND };
`)();
const fixture = NAV ? "nav_radio_pyefis.json" : "com_radio_pyefis.json";
// PREVIEW (optional JSON) is merged over the schema's preview, as the oracle's --render takes it.
const pv = { ...JSON.parse(readFileSync(new URL(`../test/fixtures/${fixture}`, import.meta.url), "utf8")).schema_preview,
  ...JSON.parse(process.env.PREVIEW || "{}") };
const svg = crSvg(crGeom(JSON.parse(process.env.OPTIONS || "{}"), pv, w, h, NAV ? NR_KIND : CR_KIND));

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
  // utf-8, or NavRadio's "090\u00b0" decodes as Latin-1 ("090\u00c2\u00b0").
  if (name === "") return route.fulfill({ body: html, contentType: "text/html; charset=utf-8" });
  return route.fulfill({ body: readFileSync(resolve(process.env.FONT_DIR, name)), contentType: "font/ttf" });
});
await page.goto("http://cap.test/");
await page.evaluate(() => document.fonts.ready);
await page.locator("#f").screenshot({ path: out });
await browser.close();
