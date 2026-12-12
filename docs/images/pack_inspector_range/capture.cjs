// SPDX-License-Identifier: Apache-2.0
//
// Opens a pack in inspect.html on the live origin, with the page and its
// modules served from this checkout, clicks every canned query, and saves
// a full-page capture. See README.md beside this file.
const { chromium } = require("/app/node_modules/.pnpm/playwright@1.62.1/node_modules/playwright");
const path = require("path");
const SITE = process.env.SITE;
const [,, pack, shot] = process.argv;
(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1200, height: 1400 } });
  await ctx.route("https://navdata.aerocommons.org/**", (route) => {
    const u = new URL(route.request().url());
    const local = ["/inspect.html", "/assets/inspect-core.js", "/assets/inspect-range.js", "/assets/inspect-range-worker.js"].includes(u.pathname);
    if (local) return route.fulfill({ path: path.join(SITE, u.pathname), contentType: u.pathname.endsWith(".html") ? "text/html" : "text/javascript" });
    return route.continue();
  });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => console.log("pageerror:", e.message));
  const done = async () => page.waitForFunction(() => { const s = document.getElementById("status").textContent;
    return (/ms/.test(s)) || document.querySelector("#result .err") || document.querySelector("#trust li.bad"); }, null, { timeout: 240000 });
  await page.goto(`https://navdata.aerocommons.org/inspect.html?pack=${pack}`);
  await done();
  const chips = await page.locator("#canned button").allInnerTexts();
  for (let i = 0; i < chips.length; i++) {
    await page.evaluate(() => { document.getElementById("status").textContent = ""; });
    await page.locator("#canned button").nth(i).click();
    await done();
    const err = await page.locator("#result .err").count() ? await page.locator("#result .err").innerText() : "";
    const firstRow = await page.locator("#result table tr").nth(1).innerText().catch(() => "");
    console.log(`${chips[i]} | ${await page.locator("#status").innerText()} | ${err || firstRow.replace(/\s+/g, " ").slice(0, 90)}`);
  }
  if (shot) { await page.locator("#canned button").nth(0).click(); await done(); await page.screenshot({ path: shot, fullPage: true }); }
  await browser.close();
})();
