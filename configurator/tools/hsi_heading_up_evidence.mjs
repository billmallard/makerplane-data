// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-7250 (HSIO1b) evidence: an HSI saved with `orientation: arc`, as the
// editor previewed it before HSIO1b and as it does now, beside the real
// pyEfis widget, which has been heading-up only since HSIO1 (#696). The
// device half is the grab tools/hsi_turn_trend_oracle.py writes (the widget at
// the preview's sample pose and its standard-rate turn, 425 px); the twin
// halves are the REAL buildHSI() out of two editor.html files, rendered in
// headless Chromium at the same 425 px.
//
//   PW=/path/to/playwright-core CHROME=/path/to/chrome-headless-shell \
//     node tools/hsi_heading_up_evidence.mjs DEVICE_DIR BEFORE_EDITOR AFTER_EDITOR OUT_PNG
//
// Rows: top_panel, corners. Columns: device, twin before, twin after.

import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { extractConst, extractFunction } from "../test/support/extract.mjs";

const [deviceDir, beforePath, afterPath, outPng] = process.argv.slice(2);
const { chromium } = createRequire(import.meta.url)(process.env.PW);
const CONSTS = ["SOURCE_LABEL_MIN_CONTRAST", "ND_ADV", "ND_KERN"];
const FUNCS = ["svgFromString", "headingLabel", "_polar", "rgbaFromColor", "bgOpacity",
  "normHex", "_hexToRgb", "_rgbToHex", "_srgbToLinear", "_relativeLuminance", "contrastRatio",
  "_rgbToHsv", "_hsvToRgb", "darkenToContrast", "ndAdvance", "buildHSI"];
const builder = (path, name) => {
  const src = readFileSync(path, "utf8");
  return `const ${name} = (() => { let _svgUid = 0; `
    + CONSTS.map((c) => extractConst(src, c)).join("\n") + "\n"
    + FUNCS.map((f) => extractFunction(src, f)).join("\n") + "\nreturn buildHSI; })();";
};
const style = (() => { const s = readFileSync(afterPath, "utf8"); return s.slice(s.indexOf("<style>") + 7, s.indexOf("</style>")); })();

const SIZE = 425;
// The oracle's options (hsi_turn_trend_oracle.py render()), plus the old save's orientation.
const OPTS = { heading_bug_enabled: true, track_indicator_enabled: true, source_auto_color: true, orientation: "arc" };
const png = (p) => `data:image/png;base64,${readFileSync(p).toString("base64")}`;
const twin = (id, fn, layout) => `<div class="cell" id="${id}"></div><script>
  document.getElementById("${id}").appendChild(${fn}({ options: ${JSON.stringify({ ...OPTS, readout_layout: layout })} }));
</script>`;

let cells = "";
for (const layout of ["top_panel", "corners"]) {
  cells += `<div class="row"><div class="title">${layout}, saved with orientation: arc -- device (pyEfis dev) | editor before | editor after</div>`
    + `<img class="cell" src="${png(`${deviceDir}/rose_${layout}_r3.png`)}">`
    + twin(`b_${layout}`, "buildBefore", layout) + twin(`a_${layout}`, "buildAfter", layout) + "</div>";
}
const browser = await chromium.launch({ executablePath: process.env.CHROME });
const page = await browser.newPage({ viewport: { width: 3 * (SIZE + 12) + 12, height: 400 } });
page.on("pageerror", (e) => { throw e; });
await page.setContent(`<!doctype html><meta charset="utf-8"><style>${style}</style><style>
  html, body { margin: 0; background: #282828; color: #e6e6e6; font: 13px "DejaVu Sans"; }
  .row { display: flex; flex-wrap: wrap; gap: 12px; padding: 0 12px 12px; }
  .title { width: 100%; padding-top: 8px; }
  .cell { position: relative; width: ${SIZE}px; height: ${SIZE}px; background: #000; display: block; }
  .cell > svg { position: absolute; inset: 0; width: 100%; height: 100%; }
</style><script>${builder(beforePath, "buildBefore")}\n${builder(afterPath, "buildAfter")}</script>${cells}`);
await page.waitForTimeout(300);
await page.screenshot({ path: outPng, fullPage: true });
await browser.close();
console.log(outPng);
