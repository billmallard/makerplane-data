// SPDX-License-Identifier: Apache-2.0
// INS10 evidence capture (README.md beside this file). Serves
// configurator/public/ as it is in the checkout, answers /api with a signed-in
// user and no saved design, takes /assets from the dev configurator, uploads
// the worked example, and captures the twin in each preview state, the
// properties panel, a refused upload and the save refusal.
//   node capture.mjs <configurator/public> <pyEfis corpus dir> <out dir>
const { chromium } = await import(process.env.PLAYWRIGHT || "playwright");
import fs from "node:fs"; import path from "node:path";
const PUB = process.argv[2], CORPUS = process.argv[3], OUT = process.argv[4];
const types = { ".html": "text/html", ".js": "text/javascript", ".json": "application/json", ".css": "text/css", ".svg": "image/svg+xml" };
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1500, height: 900 } });
const errors = [];
page.on("pageerror", (e) => errors.push(String(e)));
page.on("dialog", (d) => d.accept());
await page.route("**/*", async (route) => {
  const u = new URL(route.request().url());
  if (u.hostname !== "editor.test") return route.continue();
  if (u.pathname.startsWith("/assets/")) {
    const r = await fetch("https://pyefis-dev.aerocommons.org" + u.pathname);
    return route.fulfill({ status: r.status, body: Buffer.from(await r.arrayBuffer()), headers: { "content-type": r.headers.get("content-type") || "application/octet-stream" } });
  }
  if (u.pathname === "/api/me") return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ id: 1, email: "x@example.org" }) });
  if (u.pathname.startsWith("/api/")) return route.fulfill({ status: 404, contentType: "application/json", body: "{}" });
  const f = path.join(PUB, u.pathname === "/editor" ? "editor.html" : u.pathname);
  if (fs.existsSync(f) && fs.statSync(f).isFile()) return route.fulfill({ status: 200, body: fs.readFileSync(f), headers: { "content-type": types[path.extname(f)] || "application/octet-stream" } });
  return route.fulfill({ status: 404, body: "" });
});
await page.goto("http://editor.test/editor.html?device=1");
await page.waitForFunction(() => typeof state !== "undefined" && state.instrumentDraw && state.schema);
const input = page.locator(".pal-described input[type=file]");
await input.setInputFiles(path.join(CORPUS, "valid/oil_pressure_dial.yaml"));
await page.waitForFunction(() => state.schema.instruments["user.oil_press_dial"]);
await page.locator(".pal-item", { hasText: "Oil pressure (round dial)" }).screenshot({ path: `${OUT}/palette_entry.png` });
await page.evaluate(() => {
  state.instruments.push({ type: "user.oil_press_dial", row: 5, column: 5, span: { rows: 60, columns: 36 }, options: {} });
  state.selected = state.instruments.length - 1;
  renderCanvas(); renderProps();
});
for (const k of ["live", "bad", "old", "failed"]) {
  await page.evaluate((k) => { state.describedPreview = k; renderCanvas(); }, k);
  await page.locator(".inst.sel").screenshot({ path: `${OUT}/oil_${k}.png` });
}
const ops = await page.evaluate(() => [...document.querySelectorAll(".inst.sel svg.described > *")].map((n) => n.tagName + (n.textContent ? ":" + n.textContent : "")));
await page.locator("#props").screenshot({ path: `${OUT}/props.png` });
await page.evaluate(() => { const p = document.getElementById("props"); p.scrollTop = p.scrollHeight; });
await page.locator("#props").screenshot({ path: `${OUT}/props_preview.png` });
await page.click("#save");
const status = await page.evaluate(() => document.getElementById("status")?.textContent || "");
await input.setInputFiles(path.join(CORPUS, "invalid/b6_literal_red_text.yaml"));
await page.waitForTimeout(300);
await page.locator(".pal-described").screenshot({ path: `${OUT}/refused.png` });
const refused = await page.evaluate(() => document.querySelector(".pal-described .refused")?.textContent);
console.log(JSON.stringify({ errors, status, refused, ops }, null, 1));
await browser.close();
