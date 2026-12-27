// SPDX-License-Identifier: AGPL-3.0-or-later
// INS15 evidence: the real Panel Editor (configurator/public, this checkout)
// in headless Chromium, as the dev tier (pyefis-dev.aerocommons.org, where
// the upload is offered), with /api answered locally and the editor assets
// passed through to the dev configurator. See README.md for the command.

import { readFileSync } from "node:fs";
import { join, dirname, extname } from "node:path";
import { fileURLToPath } from "node:url";
import { tmpdir } from "node:os";

const HERE = dirname(fileURLToPath(import.meta.url));
const REPO = join(HERE, "..", "..", "..");
const PUBLIC = join(REPO, "configurator", "public");
const FACES = join(REPO, "configurator", "test", "svg_art", "faces");
const ORIGIN = "https://pyefis-dev.aerocommons.org";
const { chromium } = await import(process.env.PLAYWRIGHT_CORE);
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".json": "application/json" };

const browser = await chromium.launch({ executablePath: process.env.CHROME });
const page = await browser.newPage({ viewport: { width: 1500, height: 950 } });
page.on("pageerror", (e) => console.error("pageerror", e.message));
await page.route("https://cdn.jsdelivr.net/**", (r) => r.fulfill({ contentType: "text/javascript",
  body: readFileSync(join(REPO, "configurator", "node_modules", "js-yaml", "dist", "js-yaml.min.js")) }));
await page.route(/fonts\.(googleapis|gstatic)\.com/, (r) => r.abort());
await page.route(`${ORIGIN}/**`, (r) => {
  const path = new URL(r.request().url()).pathname;
  if (path === "/api/me") return r.fulfill({ contentType: "application/json", body: JSON.stringify({ id: 1, email: "demo@example.com" }) });
  if (path.startsWith("/api/")) return r.fulfill({ status: 404, body: "{}" });
  if (path.startsWith("/assets/")) return r.continue();
  const file = path === "/editor" ? "editor.html" : path.slice(1);
  try { return r.fulfill({ contentType: TYPES[extname(file)] || "application/octet-stream", body: readFileSync(join(PUBLIC, file)) }); }
  catch { return r.fulfill({ status: 404, body: "" }); }
});
await page.goto(`${ORIGIN}/editor`);
await page.waitForFunction(() => typeof state !== "undefined" && state.instrumentDraw && state.svgArt);

// The builder adds the description, places it and selects it.
await page.setInputFiles('input[type=file][accept=".yaml,.yml,.json"]', join(HERE, "altimeter_face.yaml"));
await page.evaluate(() => {
  const d = instrumentForDrop("user.altimeter_face");
  Object.assign(d, { column: 70, row: 20, span: { rows: 70, columns: 60 } });
  state.instruments.push(d);
  renderCanvas(); select(state.instruments.length - 1);
});
const upload = async (name) => {
  await page.setInputFiles('.art-control input[type=file]', join(FACES, name));
  await page.waitForSelector(".art-dialog");
};

// 1. A refused file: the unmodified Badseed face, its red and amber named.
await upload("badseed_altimeter.svg");
await page.locator(".art-dialog").screenshot({ path: join(HERE, "upload_refused.png") });
await page.click(".art-dialog button:has-text('Close')");

// 2. An accepted face, live and failed. The three-pointer altimeter: the
// Badseed face is black ink on a transparent dial, drawn for a white page,
// and nearly vanishes on a panel's black.
await upload("bsayusd_three_pointer_altimeter.svg");
await page.locator(".art-dialog").screenshot({ path: join(HERE, "upload_accepted.png") });
await page.click(".art-dialog button:has-text('Use this art')");

// 3. On the canvas, previewed as failed, with the properties panel.
await page.selectOption(".field select >> nth=-1", "failed").catch(() => {});
await page.evaluate(() => { state.describedPreview = "failed"; renderCanvas(); renderProps(); });
await page.screenshot({ path: join(HERE, "editor_failed.png") });
await page.locator(".art-control").screenshot({ path: join(HERE, "props_face_art.png") });

// 4. Fidelity: each public-domain face as Chromium draws the source, and its
// converted art as the configurator's painter draws it, 300 px on grey
// (#707070, as pyEfis docs/instrument_art_spec.md section 11).
const pairs = [];
for (const name of ["badseed_altimeter_b6_removed", "bsayusd_three_pointer_altimeter"]) {
  const svg = readFileSync(join(FACES, `${name}.svg`), "utf8");
  await page.evaluate(({ svg, name }) => {
    document.querySelectorAll(".fid").forEach((n) => n.remove());
    const conv = state.svgArt.convertSvg(svg, { canvas: { width: 300, height: 300 } });
    const D = state.instrumentDraw.mod;
    const doc = { canvas: { width: 300, height: 300 }, art: conv.art, draw: [], inputs: { value: {} },
      scale: { input: "value", range: { from: 0, to: 1 }, angle: { start: 0, sweep: 1 } }, options: [] };
    const after = D.paintSvg(D.evaluate(doc, { span: [300, 300], tokens: [] }), document);
    const before = new Image(300, 300);
    before.src = "data:image/svg+xml;base64," + btoa(unescape(encodeURIComponent(svg)));
    before.style.objectFit = "contain";
    const row = document.createElement("div");
    row.className = "fid";
    row.style.cssText = "position:fixed;left:0;top:0;z-index:99;display:flex;background:#707070";
    for (const [n, id] of [[before, `${name}-src`], [after, `${name}-art`]]) {
      const cell = document.createElement("div");
      cell.id = id; cell.style.cssText = "width:300px;height:300px;background:#707070";
      cell.appendChild(n); row.appendChild(cell);
    }
    document.body.appendChild(row);
    return before.decode();
  }, { svg, name });
  for (const side of ["src", "art"])
    await page.locator(`#${name}-${side}`).screenshot({ path: join(tmpdir(), `fidelity_${name}_${side}.png`) });
  pairs.push(name);
}
await browser.close();

// Mean level difference and pixels off by more than 32 (any channel), source
// against converted, as the spec's section 11 table.
const { loadImage, createCanvas } = await import(join(REPO, "configurator", "node_modules", "canvas", "index.js"));
const out = createCanvas(600, 600), octx = out.getContext("2d");
for (const [i, name] of pairs.entries()) {
  const px = [];
  for (const [j, side] of ["src", "art"].entries()) {
    const img = await loadImage(join(tmpdir(), `fidelity_${name}_${side}.png`));
    const c = createCanvas(300, 300), ctx = c.getContext("2d");
    ctx.drawImage(img, 0, 0, 300, 300);
    px.push(ctx.getImageData(0, 0, 300, 300).data);
    octx.drawImage(img, 300 * j, 300 * i, 300, 300);
  }
  let sum = 0, off = 0;
  for (let k = 0; k < px[0].length; k += 4) {
    let worst = 0;
    for (let ch = 0; ch < 3; ch++) { const d = Math.abs(px[0][k + ch] - px[1][k + ch]); sum += d; worst = Math.max(worst, d); }
    if (worst > 32) off++;
  }
  console.log(`${name}: mean level difference ${(sum / (300 * 300 * 3)).toFixed(2)}, ${((100 * off) / (300 * 300)).toFixed(2)} % of pixels off by more than 32`);
}
const { writeFileSync } = await import("node:fs");
writeFileSync(join(HERE, "fidelity.png"), out.toBuffer("image/png"));
