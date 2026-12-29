// SPDX-License-Identifier: AGPL-3.0-or-later
// VSLIM2 / AER-9302: drive configurator/public/aircraft.html?demo=1 in headless
// Chromium, check the autopilot's vertical-speed limit rows, and capture them.
// Usage (from the repo root): PLAYWRIGHT=<path to playwright> node docs/images/aer-9302/capture.mjs
import { readFileSync } from "node:fs";
import { resolve, extname } from "node:path";
const pw = await import(process.env.PLAYWRIGHT || "playwright");
const { chromium } = pw.default ?? pw;
const PUB = resolve("configurator/public"), OUT = "docs/images/aer-9302";
const SCHEMA = readFileSync("configurator/test/fixtures/aircraft_params_schema_warmup.json");
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".json": "application/json" };
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1000, height: 900 }, deviceScaleFactor: 2 });
page.on("dialog", d => d.accept());
await page.route("http://cfg.test/**", route => {
  const p = new URL(route.request().url()).pathname;
  if (p === "/assets/editor/aircraft_params_schema.json")
    return route.fulfill({ body: SCHEMA, contentType: "application/json" });
  const f = resolve(PUB, "." + p);
  return route.fulfill({ body: readFileSync(f), contentType: TYPES[extname(f)] || "text/plain" });
});
await page.goto("http://cfg.test/aircraft.html?demo=1");
await page.waitForSelector("#groups .card");
const state = () => page.evaluate(() => ({ perf: profile.meta.performance,
  save: document.getElementById("save").disabled, err: document.getElementById("errbox").textContent,
  red: [...document.querySelectorAll("#performance input.err")].map(i => i.id) }));
const log = (what, s) => console.log(what, JSON.stringify(s));
// The two rows, with the error box (it sits at the top of the form) drawn above.
async function shot(name) {
  await page.evaluate(() => document.activeElement.blur());
  const rows = page.locator("#perf-ap_max_descent_fpm").locator("xpath=..");
  const last = page.locator("#perf-ap_max_climb_fpm").locator("xpath=..");
  await rows.scrollIntoViewIfNeeded();
  // Page coordinates, so the clip may run past the viewport.
  const sy = await page.evaluate(() => window.scrollY);
  const a = await rows.boundingBox(), b = await last.boundingBox();
  await page.screenshot({ path: `${OUT}/${name}_rows.png`, fullPage: true,
    clip: { x: a.x - 8, y: a.y + sy - 8, width: Math.max(a.width, b.width) + 16,
            height: b.y + b.height - a.y + 16 } });
  await page.locator("#errbox").screenshot({ path: `${OUT}/${name}_box.png` }).catch(() => {});
}
// 1. Both limits inside their ranges: saved as typed, Save enabled, no message.
await page.fill("#perf-ap_max_descent_fpm", "2200");
await page.fill("#perf-ap_max_climb_fpm", "1200");
log("valid", await state());
await shot("valid");
// 2. A 6,000 fpm descent limit: marked red, Save disabled, the range named.
await page.fill("#perf-ap_max_descent_fpm", "6000");
log("out-of-range", await state());
await shot("out_of_range");
// 3. A jet's climb limit on the demo's piston profile: warned, Save still enabled.
await page.fill("#perf-ap_max_descent_fpm", "2200");
await page.fill("#perf-ap_max_climb_fpm", "4000");
log("piston-warning", await state());
await shot("piston_warning");
await browser.close();
