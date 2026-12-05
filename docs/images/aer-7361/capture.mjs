// SPDX-License-Identifier: AGPL-3.0-or-later
// Captures the aircraft page's Intercom card (AUD3). See README.md.
import { chromium } from "/app/node_modules/.pnpm/playwright@1.62.1/node_modules/playwright/index.mjs";
import { readFileSync, existsSync } from "node:fs";
const PUB = process.argv[2], OUT = process.argv[3];
const exe = (await import("node:child_process")).execSync("ls ~/.cache/ms-playwright/chromium_headless_shell-1234/*/chrome-headless-shell").toString().trim();
const b = await chromium.launch({ executablePath: exe });
const p = await b.newPage({ viewport: { width: 1100, height: 900 } });
p.on("dialog", d => d.accept());
p.on("pageerror", e => console.log("pageerror", e.message));
await p.route("https://x.test/**", async r => {
  const u = new URL(r.request().url());
  if (u.pathname.startsWith("/assets/")) {
    const res = await fetch("https://pyefis-dev.aerocommons.org" + u.pathname);
    return r.fulfill({ status: res.status, body: Buffer.from(await res.arrayBuffer()), contentType: res.headers.get("content-type") || "" });
  }
  let f = PUB + (u.pathname === "/" ? "/index.html" : u.pathname);
  if (!existsSync(f) && existsSync(f + ".html")) f += ".html";
  const ct = f.endsWith(".js") ? "text/javascript" : f.endsWith(".html") ? "text/html" : "application/octet-stream";
  return existsSync(f) ? r.fulfill({ body: readFileSync(f), contentType: ct }) : r.fulfill({ status: 404, body: "" });
});
await p.goto("https://x.test/aircraft.html?demo=1");
await p.waitForTimeout(1500);
await p.selectOption("#icstations", "4");
await p.waitForTimeout(300);
const card = p.locator(".card", { has: p.locator("#icstations") });
await card.screenshot({ path: OUT + "_4.png" });
await p.selectOption("#icmixer", "icom1");
await p.selectOption("#icstations", "1");
await card.screenshot({ path: OUT + "_1.png" });
await p.selectOption("#icstations", "");
await card.screenshot({ path: OUT + "_none.png" });
console.log(await p.evaluate(() => document.getElementById("intercom-out").textContent));
await b.close();
