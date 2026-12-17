// SPDX-License-Identifier: Apache-2.0
// AER-8138 (CYLPROF1, makerplane-data #393): the aircraft page's Cylinders
// card, 4 cylinders, CHT1/EGT1 limits set. Serves configurator/public/ from
// the checkout given, with fix-gateway's real schema export (the test
// fixture, the same cylinder keys as the live schema), and prints the
// aircraft.ini lines Download would write for the hottest-cylinder keys.
// Usage: CHROME=<chrome-headless-shell> PLAYWRIGHT_CORE=<dir> \
//          node shot.mjs <configurator dir> <out dir> <name> [override]
const { chromium } = await import(process.env.PLAYWRIGHT_CORE + "/index.mjs");
import { readFileSync, existsSync } from "node:fs";
const [W, OUT, NAME, OVERRIDE] = process.argv.slice(2);
const schema = JSON.parse(readFileSync(W + "/test/fixtures/aircraft_params_schema_warmup.json", "utf8"));
const values = { "CHT1.Min": 0, "CHT1.Max": 300, "CHT1.highWarn": 232, "CHT1.highAlarm": 260,
                 "EGT1.Min": 0, "EGT1.Max": 900, "EGT1.highWarn": 760, "EGT1.highAlarm": 815 };
if (OVERRIDE) values["CHTMAX1.highAlarm"] = 255;
const saved = { schema_version: 2, meta: { engines: 1, cylinders: 4, speed_unit: "kt",
  baro_unit: "inHg", twin_speeds: false, fuel: { schema: 2, tanks: [] } }, values };
const b = await chromium.launch({ executablePath: process.env.CHROME });
const p = await b.newPage({ viewport: { width: 1000, height: 900 }, deviceScaleFactor: 2 });
p.on("dialog", d => d.accept());
const json = (r, o) => r.fulfill({ contentType: "application/json", body: JSON.stringify(o) });
await p.route("http://local/**", r => {
  const u = new URL(r.request().url()), m = r.request().method();
  if (u.pathname.startsWith("/assets/editor/aircraft_params_schema.json")) return json(r, schema);
  if (u.pathname === "/api/me") return json(r, { user: { email: "test@example.com" } });
  if (u.pathname === "/api/projects/p1") return json(r, { project: { name: "Cylinder test" } });
  if (u.pathname === "/api/projects/p1/aircraft" && m === "GET") return json(r, { version: 4, profile: saved });
  const f = W + "/public" + (u.pathname === "/aircraft.html" ? "/aircraft.html" : u.pathname);
  if (u.pathname.endsWith(".js") && existsSync(f))
    return r.fulfill({ contentType: "text/javascript", body: readFileSync(f, "utf8") });
  if (u.pathname.startsWith("/api/")) return json(r, {});
  return r.fulfill({ contentType: "text/html", body: readFileSync(W + "/public/aircraft.html", "utf8") });
});
await p.goto("http://local/aircraft.html?project=p1");
await p.waitForSelector("h2:text('Cylinders')");
await p.locator(".card", { has: p.locator("h2:text('Cylinders')") }).screenshot({ path: `${OUT}/${NAME}.png` });
const ini = await p.evaluate(() => buildIni());
console.log(NAME, "|", ini.split("\n").filter(l => /^(CHT|EGT)(MAX)?1[1-4]?\./.test(l)).join(" ; "));
console.log(NAME, "| errbox:", JSON.stringify(await p.textContent("#errbox")));
await b.close();
