// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-8191 (SVSNIGHT1, pyEfis #870): the SVS preview draws the scene in the
// `svs_scene_palette` (day | night) at a previewed panel dimmer level, as
// pyEfis terrain_shading.scene_light() and the svs_gl shaders do. The
// expected values in test/fixtures/svs_shading_pyefis.json come from the
// real module via tools/svs_shading_oracle.py, never typed by hand.
//
// Runs the real SVS block out of editor.html (test/support/extract.mjs).

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { createCanvas } from "canvas";
import { editorSource, svsSource } from "./support/extract.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const FX = JSON.parse(readFileSync(resolve(HERE, "fixtures", "svs_shading_pyefis.json"), "utf8"));
const C = FX.constants;
const SVS = new Function(`${svsSource(editorSource())}
return { SVS_HAZE_RGB, SVS_LIGHT, SVS_SCENE_PALETTES, SVS_DIM_FLOOR, SVS_PALETTES,
         _svsScenePalette, _svsDimGain, _svsSceneLight, _svsLight, renderSVS };`)();

const close = (a, b, eps = 1e-12) => Math.abs(a - b) <= eps;

test("SVS night twin: scene palettes and the dimmer floor are the module's", () => {
  assert.deepEqual(SVS.SVS_SCENE_PALETTES, C.SCENE_PALETTES);
  assert.equal(SVS.SVS_DIM_FLOOR, C.DIM_FLOOR);
  assert.equal(SVS._svsScenePalette(undefined), C.DEFAULT_SCENE_PALETTE);
  // the day palette's light is the day light alert terrain keeps
  assert.equal(SVS.SVS_SCENE_PALETTES.day.ambient, SVS.SVS_LIGHT.ambient);
  assert.equal(SVS.SVS_SCENE_PALETTES.day.diffuse, SVS.SVS_LIGHT.diffuse);
  // the twin's day haze is DAY_HAZE in 0..255, rounded
  C.DAY_HAZE.forEach((h, i) => assert.ok(Math.abs(SVS.SVS_HAZE_RGB[i] - 255 * h) <= 0.5));
});

test("SVS night twin: palette names normalise as scene_palette does", () => {
  for (const [v, want] of FX.scene_palette) assert.equal(SVS._svsScenePalette(v), want, `scene_palette(${v})`);
});

test("SVS night twin: the dimmer law is dim_gain's", () => {
  for (const [d, want] of FX.dim_gain) assert.ok(close(SVS._svsDimGain(d), want), `dim_gain(${d}) = ${SVS._svsDimGain(d)}, module ${want}`);
  assert.equal(SVS._svsDimGain(100), 1);
  assert.equal(SVS._svsDimGain(null), 1);
});

test("SVS night twin: scene light is scene_light's, haze on the twin's 0..255 scale", () => {
  for (const [name, d, want] of FX.scene_light) {
    const got = SVS._svsSceneLight(name, d);
    const at = `scene_light(${name}, ${d})`;
    for (const k of ["gain", "ambient", "diffuse"]) assert.ok(close(got[k], want[k]), `${at}.${k}`);
    want.sky.forEach((s, i) => assert.ok(close(got.sky[i], s), `${at}.sky[${i}]`));
    // haze = DAY_HAZE x sky; the twin carries DAY_HAZE as 166/196/230
    want.haze.forEach((h, i) => assert.ok(Math.abs(got.haze[i] - 255 * h) <= 0.5 * got.sky[i] + 1e-9, `${at}.haze[${i}]`));
  }
});

// --- through renderSVS ------------------------------------------------------

const W = 400, H = 240;
const patch = (name) => JSON.parse(readFileSync(resolve(HERE, "fixtures", `svs_${name}_patch.json`), "utf8"));
const COASTAL = patch("coastal"), APPROACH = patch("approach"), FINAL = patch("final");
function px(p, options, dim) {
  const cv = createCanvas(W, H);
  SVS.renderSVS(cv, p, options, dim);
  return cv.getContext("2d").getImageData(0, 0, W, H).data;
}
const buf = (d) => Buffer.from(d.buffer);

test("SVS night twin: day at full brightness is the preview from before", () => {
  // No palette, day, an unknown name; no dimmer, DIM 100. The pre-SVSNIGHT1
  // preview is pinned byte for byte against origin/dev in the PR (264 renders);
  // here every spelling of "day, full brightness" must agree.
  const ref = buf(px(COASTAL, {}));
  for (const [o, d] of [[{}, null], [{}, 100], [{ svs_scene_palette: "day" }, 100],
                        [{ svs_scene_palette: "dusk" }, null], [{ svs_scene_palette: "Day" }, 100]]) {
    assert.equal(Buffer.compare(buf(px(COASTAL, o, d)), ref), 0, `${JSON.stringify(o)} at DIM ${d}`);
  }
  assert.notEqual(Buffer.compare(buf(px(COASTAL, { svs_scene_palette: "night" })), ref), 0);
  assert.notEqual(Buffer.compare(buf(px(COASTAL, {}, 50)), ref), 0, "the dimmer must darken a day scene");
});

// Classify the hazard bands on a flat render (texture, grid and haze off), as
// svs_shading_twin.test.mjs does; interior pixels only, so antialiased polygon
// edges never count.
const FLAT = { svs_terrain_texture: 0, svs_terrain_grid: 0, svs_haze: false };
function bandMask(d) {
  const m = new Uint8Array(W * H);
  for (let i = 0; i < m.length; i++) {
    const r = d[4 * i], g = d[4 * i + 1], b = d[4 * i + 2];
    if (r > 60 && b > 60 && g < 20) m[i] = 3;
    else if (r > 60 && g < 0.35 * r && b < 0.1 * r + 2) m[i] = 2;
    else if (r > 60 && g > 0.55 * r && g < 0.85 * r && b < 0.1 * r + 2) m[i] = 1;
  }
  return m;
}
function interior(d) {
  const same = (i, j) => d[4 * i] === d[4 * j] && d[4 * i + 1] === d[4 * j + 1] && d[4 * i + 2] === d[4 * j + 2];
  const m = new Uint8Array(W * H);
  for (let y = 1; y < H - 1; y++) for (let x = 1; x < W - 1; x++) {
    const i = y * W + x;
    m[i] = same(i, i - 1) && same(i, i + 1) && same(i, i - W) && same(i, i + W) ? 1 : 0;
  }
  return m;
}

for (const shading of ["relief", "clearance"]) {
  test(`SVS night twin (${shading}): alert terrain is identical in every palette and dimmer level`, () => {
    for (const p of [APPROACH, COASTAL]) {
      const flat = { ...FLAT, svs_terrain_shading: shading };
      const day = px(p, flat);
      const band = bandMask(day), inner = interior(day);
      let n = 0;
      // haze on and off: alert terrain hazes toward the day haze too
      for (const extra of [{}, { svs_haze: true }]) {
        const ref = px(p, { ...flat, ...extra });
        for (const [o, d] of [[{ svs_scene_palette: "night" }, 100], [{ svs_scene_palette: "night" }, 0], [{}, 25]]) {
          const got = px(p, { ...flat, ...extra, ...o }, d);
          for (let i = 0; i < W * H; i++) {
            if (!band[i] || !inner[i]) continue;
            n++;
            for (let k = 0; k < 3; k++) {
              assert.equal(got[4 * i + k], ref[4 * i + k], `alert pixel ${i % W},${(i / W) | 0} moved (${JSON.stringify(o)}, DIM ${d})`);
            }
          }
        }
      }
      assert.ok(n > 1000, `too few alert pixels checked (${n})`);
    }
  });
}

test("SVS night twin: non-alert terrain takes gain x (night light / day light)", () => {
  // Per cell the device draws base x gain x (ambient + diffuse x sun); the
  // twin applies gain x scene light / day light to its day colour. Over all
  // sun angles that ratio lies between 0.55 x 0.70 (full sun) and
  // 0.55 x 0.28 / 0.35 (none). A missing gain or a missing light swap leaves it.
  const N = C.SCENE_PALETTES.night, Dy = C.SCENE_PALETTES.day;
  const lo = N.gain * (N.ambient + N.diffuse) / (Dy.ambient + Dy.diffuse);
  const hi = N.gain * N.ambient / Dy.ambient;
  for (const shading of ["relief", "clearance"]) {
    const flat = { ...FLAT, svs_terrain_shading: shading };
    const day = px(APPROACH, flat), night = px(APPROACH, { ...flat, svs_scene_palette: "night" });
    const band = bandMask(day), inner = interior(day);
    let n = 0, below = 0, above = 0;
    for (let i = 0; i < W * H; i++) {
      if (band[i] || !inner[i] || i < W * H * 0.55) continue;   // land below the horizon only
      const g = day[4 * i + 1];
      if (g < 60) continue;   // too dark for a ratio to survive 8-bit rounding
      const k = night[4 * i + 1] / g;
      n++;
      if (k < lo - 1.5 / g) below++;
      if (k > hi + 1.5 / g) above++;
    }
    assert.ok(n > 2000, `${shading}: too few base pixels (${n})`);
    assert.equal(below + above, 0, `${shading}: ${below} below ${lo.toFixed(3)}, ${above} above ${hi.toFixed(3)}`);
  }
});

test("SVS night twin: the dimmer scales a day scene's non-alert colours by dim_gain", () => {
  const day = px(APPROACH, FLAT), dim = px(APPROACH, FLAT, 0);
  const band = bandMask(day), inner = interior(day);
  const g = SVS._svsDimGain(0);
  let n = 0;
  for (let i = 0; i < W * H; i++) {
    if (band[i] || !inner[i]) continue;
    for (let k = 0; k < 3; k++) {
      const v = day[4 * i + k];
      if (v < 40) continue;
      n++;
      assert.ok(Math.abs(dim[4 * i + k] - v * g) <= 1.01, `px ${i}: ${dim[4 * i + k]} vs ${v} x ${g}`);
    }
  }
  assert.ok(n > 5000, `too few channels checked (${n})`);
});

test("SVS night twin: the sky is multiplied per channel by the scene's sky factor", () => {
  for (const [o, d] of [[{ svs_scene_palette: "night" }, 100], [{ svs_scene_palette: "night" }, 50], [{}, 10]]) {
    const L = SVS._svsSceneLight(o.svs_scene_palette, d);
    const day = px(COASTAL, {}), got = px(COASTAL, o, d);
    for (const y of [0, 20, 60]) {   // the sky gradient above the horizon
      const i = y * W + W / 2;
      for (let k = 0; k < 3; k++) {
        assert.ok(Math.abs(got[4 * i + k] - day[4 * i + k] * L.sky[k]) <= 1.01,
          `sky row ${y} ch ${k}: ${got[4 * i + k]} vs ${day[4 * i + k]} x ${L.sky[k]}`);
      }
    }
  }
});

test("SVS night twin: far non-alert terrain hazes toward the night haze, not the day haze", () => {
  // With haze on, a night pixel is mix(base x k, DAY_HAZE x sky, fog): never
  // brighter than the larger of k and the sky factor times the day pixel.
  // Fogging toward the day haze would leave far night terrain near day bright.
  const N = C.SCENE_PALETTES.night;
  const kMax = Math.max(N.gain * N.ambient / C.SCENE_PALETTES.day.ambient, ...N.sky);
  const band = bandMask(px(COASTAL, FLAT)), inner = interior(px(COASTAL, FLAT));
  const day = px(COASTAL, {}), night = px(COASTAL, { svs_scene_palette: "night" });
  let n = 0;
  for (let i = 0; i < W * H; i++) {
    if (band[i] || !inner[i]) continue;
    for (let k = 0; k < 3; k++) {
      const v = day[4 * i + k];
      if (v < 60) continue;
      n++;
      assert.ok(night[4 * i + k] <= kMax * v + 2, `px ${i % W},${(i / W) | 0} ch ${k}: night ${night[4 * i + k]}, day ${v}`);
    }
  }
  assert.ok(n > 5000, `too few channels checked (${n})`);
});

test("SVS night twin: the runway surface takes the scene gain", () => {
  // The final pose (1 NM final RWY 7, KSBA) looks down the runway. With haze
  // off its fill is the twin's grey (0x3d3d40); the night fill is gain x day.
  const day = px(FINAL, FLAT), night = px(FINAL, { ...FLAT, svs_scene_palette: "night" });
  const g = C.SCENE_PALETTES.night.gain;
  let n = 0;
  for (let i = 0; i < W * H; i++) {
    const r = day[4 * i], gg = day[4 * i + 1], b = day[4 * i + 2];
    if (r !== 0x3d || gg !== 0x3d || b !== 0x40) continue;   // exact: no edge blends
    n++;
    assert.ok(Math.abs(night[4 * i] - r * g) <= 1.01, `runway px ${i}: ${night[4 * i]} vs ${r} x ${g}`);
  }
  assert.ok(n > 20, `too few runway pixels (${n})`);
});

test("SVS night twin: water is scene colour, not alert: gain x the flat-ground light ratio", () => {
  // No preview pose looks at the sea, so turn the coastal camera south. Water
  // cells are flat and, with haze off, the palette's water colour exactly.
  const south = { ...COASTAL, meta: { ...COASTAL.meta, cam: { ...COASTAL.meta.cam, head: 180 } } };
  const day = px(south, FLAT), night = px(south, { ...FLAT, svs_scene_palette: "night" });
  const wat = SVS.SVS_PALETTES.clearance[4];
  const L = SVS._svsSceneLight("night", null);
  const k = L.gain * SVS._svsLight(0, 0, 0, 0, 90, 90, L) / SVS._svsLight(0, 0, 0, 0, 90, 90);
  let n = 0;
  for (let i = 0; i < W * H; i++) {
    if (day[4 * i] !== wat[0] || day[4 * i + 1] !== wat[1] || day[4 * i + 2] !== wat[2]) continue;
    n++;
    for (let c = 0; c < 3; c++) assert.ok(Math.abs(night[4 * i + c] - wat[c] * k) <= 1.01, `water px ${i} ch ${c}: ${night[4 * i + c]} vs ${wat[c]} x ${k}`);
  }
  assert.ok(n > 1000, `too few water pixels (${n})`);
});

test("SVS night twin: runway markings take the scene gain", () => {
  // The markings stroke white over the grey fill; at night no marking pixel
  // may be brighter than gain x white.
  const lit = (d) => {
    let n = 0, max = 0;
    for (let i = W * H / 2; i < W * H; i++) {
      const r = d[4 * i], g = d[4 * i + 1], b = d[4 * i + 2];
      if (Math.abs(r - g) < 6 && Math.abs(g - b) < 6 && r > 100) { n++; max = Math.max(max, r); }
    }
    return [n, max];
  };
  const [nDay] = lit(px(FINAL, FLAT));
  const [, maxNight] = lit(px(FINAL, { ...FLAT, svs_scene_palette: "night" }));
  assert.ok(nDay > 30, `too few marking pixels by day (${nDay})`);
  assert.ok(maxNight <= Math.round(255 * C.SCENE_PALETTES.night.gain) + 1, `a night marking pixel at ${maxNight}`);
});
