// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-8191: day at full brightness is the preview from before. Renders the
// SVS block of two editor.html files (base: origin/dev) over every preview
// scene, eleven option sets, DIM absent/null/100 and two canvas sizes, and
// compares the pixels. Usage:
//   node day_ab.mjs <base editor.html> <new editor.html> <patch dir>
import { readFileSync } from "node:fs";
import { createCanvas } from "canvas";
import { svsSource } from "../../../test/support/extract.mjs";
const [baseHtml, newHtml, patchDir] = process.argv.slice(2);
const load = f => new Function(`${svsSource(readFileSync(f, "utf8"))}\nreturn renderSVS;`)();
const A = load(baseHtml), B = load(newHtml);
const variants = [{}, { svs_terrain_shading: "clearance" }, { svs_terrain_shading: "clearance", svs_safe_gradient: false },
  { pitchDegreesShown: 50 }, { svs_palette: "subdued" }, { svs_palette: "high_contrast", svs_haze: false },
  { svs_terrain_grid: 0, svs_terrain_texture: 0 }, { horizon_position: 70, svs_range_nm: 6 },
  { svs_scene_palette: "day" }, { svs_scene_palette: "dusk" }, { svs_follow_dimmer: false }];
let n = 0, same = 0;
for (const scene of ["coastal", "mountains", "approach", "final"]) {
  const patch = JSON.parse(readFileSync(`${patchDir}/${scene}.json`, "utf8"));
  for (const v of variants) for (const dim of [undefined, null, 100]) for (const [w, h] of [[800, 480], [400, 240]]) {
    const ca = createCanvas(w, h), cb = createCanvas(w, h);
    A(ca, patch, v); B(cb, patch, v, dim);
    const a = ca.getContext("2d").getImageData(0, 0, w, h).data, b = cb.getContext("2d").getImageData(0, 0, w, h).data;
    n++; if (Buffer.compare(Buffer.from(a.buffer), Buffer.from(b.buffer)) === 0) same++; else console.log("DIFF", scene, JSON.stringify(v), dim, w);
  }
}
console.log(`${same}/${n} identical`);
