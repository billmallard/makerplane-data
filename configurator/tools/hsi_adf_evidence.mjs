// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-7024 evidence: the HSI twin's ADF bearing pointer beside the real pyEfis
// widget, in the four states the editor's "Preview bearing pointers as"
// control offers. The device half is tools/hsi_adf_oracle.py --grab DIR (the
// widget driven by taps); the twin half is the REAL buildHSI() out of
// editor.html, rendered in headless Chromium at the same 425 px.
//
//   PW=/path/to/playwright-core CHROME=/path/to/chrome-headless-shell \
//     node tools/hsi_adf_evidence.mjs DEVICE_DIR OUT_DIR
//
// Writes OUT_DIR/sheet_1x.png (rows: the states; columns: device and twin,
// heading_up then arc) and OUT_DIR/labels_zoom4x.png (the pointer-2 label,
// device above twin, nearest-neighbour 4x).

import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { editorSource, extractConst, extractFunction } from "../test/support/extract.mjs";

const [deviceDir, outDir] = process.argv.slice(2);
const { chromium } = createRequire(import.meta.url)(process.env.PW);
const src = editorSource();
const style = src.slice(src.indexOf("<style>") + 7, src.indexOf("</style>"));
const CONSTS = ["SOURCE_LABEL_MIN_CONTRAST", "ND_ADV", "ND_KERN", "HSI_BRG_PREVIEWS"];
const FUNCS = ["svgFromString", "headingLabel", "_polar", "rgbaFromColor", "bgOpacity",
  "normHex", "_hexToRgb", "_rgbToHex", "_srgbToLinear", "_relativeLuminance", "contrastRatio",
  "_rgbToHsv", "_hsvToRgb", "darkenToContrast", "ndAdvance", "buildHSI"];
const body = CONSTS.map((c) => extractConst(src, c)).join("\n") + "\n"
  + FUNCS.map((f) => extractFunction(src, f)).join("\n");

const SIZE = 425;
const STATES = [["on", "ADF, HGT heard"], ["nostation", "no station (400 kHz)"], ["ant", "ANT"], ["off", "OFF"]];
const ORIENTATIONS = ["heading_up", "arc"];
const OPTS = { heading_bug_enabled: true, track_indicator_enabled: true, bearing1_enabled: true,
  bearing2_enabled: true, bearing2_source: "adf1", navaid_db_path: "navaids.sqlite", readout_layout: "top_panel" };
const png = (p) => `data:image/png;base64,${readFileSync(p).toString("base64")}`;

const twin = (id, state, orientation) => `<div class="cell" id="${id}"></div><script>(() => {
  document.getElementById("${id}").appendChild(buildHSI({ options: ${JSON.stringify({ ...OPTS, orientation })} },
    HSI_BRG_PREVIEWS["${state}"]));
})();</script>`;

let cells = "";
for (const [state, title] of STATES) {
  cells += `<div class="row"><div class="title">${title}: device | twin, heading_up then arc</div>`;
  for (const o of ORIENTATIONS) {
    cells += `<img class="cell" id="d_${state}_${o}" src="${png(`${deviceDir}/${state}_${o}.png`)}">`
      + twin(`t_${state}_${o}`, state, o);
  }
  cells += "</div>";
}
const browser = await chromium.launch({ executablePath: process.env.CHROME });
const page = await browser.newPage({ viewport: { width: 4 * (SIZE + 12) + 12, height: 400 } });
page.on("pageerror", (e) => { throw e; });
await page.setContent(`<!doctype html><meta charset="utf-8"><style>${style}</style><style>
  html, body { margin: 0; background: #282828; color: #e6e6e6; font: 13px "DejaVu Sans"; }
  .row { display: flex; flex-wrap: wrap; gap: 12px; padding: 0 12px 12px; }
  .title { width: 100%; padding-top: 8px; }
  .cell { position: relative; width: ${SIZE}px; height: ${SIZE}px; background: #000; display: block; }
  .cell > svg { position: absolute; inset: 0; width: 100%; height: 100%; }
</style><script>let _svgUid = 0; ${body}</script>${cells}`);
await page.waitForTimeout(300);
await page.screenshot({ path: `${outDir}/sheet_1x.png`, fullPage: true });

// The pointer-2 label: the bottom-right corner of each heading_up cell.
const crops = [];
for (const [state, title] of STATES) {
  for (const side of ["d", "t"]) {
    const box = await page.locator(`#${side}_${state}_heading_up`).boundingBox();
    const clip = { x: box.x + SIZE - 125, y: box.y + SIZE - 26, width: 125, height: 26 };
    crops.push([`${title}: ${side === "d" ? "device" : "twin"}`, (await page.screenshot({ clip, fullPage: true })).toString("base64")]);
  }
}
await page.setViewportSize({ width: 125 * 4 + 24, height: 400 });
await page.setContent(`<!doctype html><style>
  html, body { margin: 0; background: #282828; color: #e6e6e6; font: 13px "DejaVu Sans"; }
  div { padding: 8px 12px 0; } img { display: block; width: 500px; image-rendering: pixelated; margin-top: 4px; }
</style>${crops.map(([t, b]) => `<div>${t}<img src="data:image/png;base64,${b}"></div>`).join("")}<div></div>`);
await page.screenshot({ path: `${outDir}/labels_zoom4x.png`, fullPage: true });
await browser.close();
console.log(`${outDir}/sheet_1x.png, ${outDir}/labels_zoom4x.png`);
