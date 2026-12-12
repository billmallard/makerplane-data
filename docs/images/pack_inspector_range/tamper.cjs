// SPDX-License-Identifier: Apache-2.0
//
// Tampers with the live server's answers for highways-conus (size, or
// ETag after the first read) and prints what the page says. README.md.
const { chromium } = require("/app/node_modules/.pnpm/playwright@1.62.1/node_modules/playwright");
const path = require("path");
const SITE = process.env.SITE, MODE = process.argv[2];
(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext();
  let n = 0;
  await ctx.route("https://navdata.aerocommons.org/**", async (route) => {
    const u = new URL(route.request().url());
    if (["/inspect.html", "/assets/inspect-core.js", "/assets/inspect-range.js", "/assets/inspect-range-worker.js"].includes(u.pathname))
      return route.fulfill({ path: path.join(SITE, u.pathname), contentType: u.pathname.endsWith(".html") ? "text/html" : "text/javascript" });
    if (u.pathname.startsWith("/packs/")) {
      const r = await route.fetch(); const h = r.headers(); n++;
      if (MODE === "size") h["content-range"] = h["content-range"].replace(/\/\d+$/, "/403120129");
      if (MODE === "etag" && n > 1) h["etag"] = '"someone-replaced-it"';
      return route.fulfill({ response: r, headers: h });
    }
    return route.continue();
  });
  const page = await ctx.newPage();
  await page.goto("https://navdata.aerocommons.org/inspect.html?pack=highways-conus");
  await page.waitForSelector("#trust li.bad, #result .err", { timeout: 120000 });
  console.log(MODE, "=>", (await page.locator("#trust li.bad, #result .err").first().innerText()));
  await browser.close();
})();
