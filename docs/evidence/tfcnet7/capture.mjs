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
await page.waitForSelector("#tfcon");
await page.waitForTimeout(1500);
const card = page.locator(".card", { has: page.locator("#tfcon") });
await card.screenshot({ path: OUT + "_off.png" });
await page.selectOption("#tfcon", "1");
await page.selectOption("#tfcprov", "adsb.lol");
await page.fill("#tfcradius", "60");
await page.waitForTimeout(300);
await card.screenshot({ path: OUT + "_lol_nokey.png" });
await page.fill("#tfckey", "example-key-0000");
await page.fill("#tfcradius", "300");
await page.waitForTimeout(300);
await card.screenshot({ path: OUT + "_lol_radius_err.png" });
const err = await page.locator("#errbox").textContent().catch(() => "");
console.log("errbox:", err);
await browser.close();
