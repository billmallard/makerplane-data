// SPDX-License-Identifier: Apache-2.0
// AER-8257 (FUELT1): the Fuel card's Total row. Usage in README.md.
import { chromium } from "/app/node_modules/.pnpm/playwright@1.62.1/node_modules/playwright/index.mjs";
import { readFileSync, existsSync } from "node:fs";
const PUB = process.argv[2], OUT = process.argv[3];
const b = await chromium.launch();
const p = await b.newPage({ viewport: { width: 1100, height: 900 }, deviceScaleFactor: 2 });
p.on("dialog", d => d.accept());
p.on("pageerror", e => console.error("pageerror", e.message));
await p.route("**/*", async (r) => {
  const u = new URL(r.request().url());
  if (u.hostname !== "cfg.test") return r.continue();
  if (u.pathname.startsWith("/assets/")) {
    const res = await fetch("https://pyefis-dev.aerocommons.org" + u.pathname);
    return r.fulfill({ status: res.status, body: Buffer.from(await res.arrayBuffer()),
      headers: { "content-type": res.headers.get("content-type") || "application/json" } });
  }
  if (u.pathname.startsWith("/api/")) return r.fulfill({ status: 404, body: "{}" });
  const f = PUB + (u.pathname === "/" ? "/aircraft.html" : u.pathname);
  if (!existsSync(f)) return r.fulfill({ status: 404, body: "" });
  const ct = f.endsWith(".js") ? "text/javascript" : f.endsWith(".html") ? "text/html" : "application/octet-stream";
  return r.fulfill({ status: 200, body: readFileSync(f), headers: { "content-type": ct } });
});
await p.goto("http://cfg.test/aircraft.html?demo=1");
await p.waitForSelector("#groups .card");
await p.selectOption("#template", "c170b");
await p.waitForTimeout(300);
const caps = p.locator('input[data-tank-field="capacity"]');
for (let i = 0; i < await caps.count(); i++) { await caps.nth(i).fill("42"); }
await p.locator('input[data-tank-field="unusable"]').nth(0).fill("1");
await p.locator('input[data-tank-field="unusable"]').nth(1).fill("1");
await p.locator('input[data-fk="FUELQT.lowAlarm"]').fill("8");
await p.waitForTimeout(200);
const card = p.locator(".card", { has: p.locator("h2", { hasText: "Fuel tanks" }) });
await card.screenshot({ path: OUT });
console.log(await p.evaluate(() => [...document.querySelectorAll('input[data-total]')].map(i => i.dataset.fk + "=" + (i.value || i.placeholder))));
console.log(await p.locator("#errbox").textContent());
await b.close();
