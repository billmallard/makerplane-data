// SPDX-License-Identifier: AGPL-3.0-or-later
// PERF1 / AER-7736: drive configurator/public/aircraft.html?demo=1 in headless
// Chromium, check the Performance section end to end, and capture it.
// Usage (from the repo root): PLAYWRIGHT=<path to playwright> node docs/images/aer-7736/capture.mjs
import { readFileSync } from "node:fs";
import { resolve, extname } from "node:path";
const { chromium } = await import(process.env.PLAYWRIGHT || "playwright");
const PUB = resolve("configurator/public"), OUT = "docs/images/aer-7736";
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
const card = page.locator("#performance");
const type = async (id, v) => { await page.fill("#" + id, v); };
const state = () => page.evaluate(() => ({ perf: profile.meta.performance,
  save: document.getElementById("save").disabled, err: document.getElementById("errbox").textContent,
  red: [...document.querySelectorAll("#performance input.err")].map(i => i.id) }));
const log = (what, s) => console.log(what, JSON.stringify(s));

// 1. Vs and Vno set; all five performance numbers entered in kt.
await page.fill('input[data-fk="IAS.Vs"]', "50");
await page.fill('input[data-fk="IAS.Vno"]', "122");
for (const [id, v] of [["perf-best_glide_kt", "70"], ["perf-glide_ratio", "9"], ["perf-reserve_min", "45"],
                       ["perf-min_runway_ft", "2000"], ["perf-descent_fpm", "500"]]) await type(id, v);
log("valid-kt", await state());
await card.screenshot({ path: OUT + "/performance_valid_kt.png" });
// 2. Best glide below Vs: marked red, Save disabled, the server's message.
await type("perf-best_glide_kt", "45");
await type("perf-glide_ratio", "0");
await page.evaluate(() => document.activeElement.blur());
log("errors", await state());
await card.screenshot({ path: OUT + "/performance_errors.png" });
await page.locator("#errbox").screenshot({ path: OUT + "/performance_errors_box.png" });
// 3. Back to valid, then switch the entry unit to mph: best glide redisplays, storage stays kt.
await type("perf-best_glide_kt", "70"); await type("perf-glide_ratio", "9");
await page.selectOption("#speedunit", "mph");
log("mph", { shown: await page.inputValue("#perf-best_glide_kt"), unit: await page.textContent("#perf-vg-unit"), ...(await state()) });
// 4. Blank every field: the section disappears from the profile.
for (const id of ["best_glide_kt", "glide_ratio", "reserve_min", "min_runway_ft", "descent_fpm"]) await type("perf-" + id, "");
log("blank", await state());
await browser.close();
