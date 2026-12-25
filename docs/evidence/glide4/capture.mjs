// SPDX-License-Identifier: Apache-2.0
import { chromium } from "/app/node_modules/.pnpm/playwright@1.62.1/node_modules/playwright/index.mjs";
import { readFileSync, existsSync } from "node:fs";
import { join } from "node:path";
const PUB = process.argv[2], OUT = process.argv[3];
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1100, height: 900 }, deviceScaleFactor: 1 });
page.on("dialog", d => d.accept());
const types = { js: "text/javascript", html: "text/html", css: "text/css", json: "application/json", svg: "image/svg+xml" };
await page.route("https://cfg.test/**", async (route) => {
  const u = new URL(route.request().url());
  if (u.pathname.startsWith("/assets/")) {
    const r = await fetch("https://pyefis-dev.aerocommons.org" + u.pathname);
    return route.fulfill({ status: r.status, body: Buffer.from(await r.arrayBuffer()), contentType: r.headers.get("content-type") || "" });
  }
  let p = u.pathname === "/" ? "/index.html" : u.pathname;
  if (!p.includes(".")) p += ".html";
  const f = join(PUB, p);
  if (!existsSync(f)) return route.fulfill({ status: 404, body: "" });
  return route.fulfill({ body: readFileSync(f), contentType: types[p.split(".").pop()] || "application/octet-stream" });
});
await page.goto("https://cfg.test/aircraft.html?demo=1");
await page.waitForSelector("#perf-glide_turn_bank_deg");
await page.waitForTimeout(1500);
const card = page.locator("#performance");
await card.screenshot({ path: OUT + "_empty.png" });
await page.fill("#perf-best_glide_kt", "68");
await page.fill("#perf-glide_ratio", "8.5");
await page.fill("#perf-glide_arrival_height_ft", "1000");
await page.fill("#perf-glide_turn_bank_deg", "30");
await page.waitForTimeout(300);
await card.screenshot({ path: OUT + "_set.png" });
await page.fill("#perf-glide_turn_bank_deg", "90");
await page.waitForTimeout(300);
await card.screenshot({ path: OUT + "_bank_err.png" });
const err = await page.locator("#errbox").textContent().catch(() => "");
console.log("errbox:", err);
await browser.close();
