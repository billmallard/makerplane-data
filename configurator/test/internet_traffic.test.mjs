// SPDX-License-Identifier: AGPL-3.0-or-later
//
// TFCNET7 (makerplane-data#442): the aircraft profile's internet traffic
// section, its save check, its ride to the device in the served `fixgw:`
// block, and the aircraft page's card. Imports the REAL
// public/internet_traffic.js (the aircraft page loads it too),
// src/aircraft_profile.ts (the save check) and src/device_prefs.ts (the
// module GET /device/config calls).

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import yaml from "js-yaml";
import { TFCNET_CITATION, TFCNET_DEFAULT, TFCNET_PROVIDERS, deviceInternetTraffic,
         internetTrafficErrors } from "../public/internet_traffic.js";
import { aircraftProfileErrors } from "./support/profile_schema.mjs";
import { deviceFixgw, serveDeviceConfig } from "../src/device_prefs.ts";
import { extractFunction } from "./support/extract.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const PAGE = readFileSync(resolve(HERE, "..", "public", "aircraft.html"), "utf8");
const PANEL = "main:\n  defaultScreen: PFD\nscreens:\n  PFD:\n    instruments: []\n";
const prof = (meta) => JSON.stringify({ schema_version: 2, meta, values: {} });
const on = (extra = {}) => ({ internet_traffic: { enabled: true, provider: "adsb.fi", radius_nm: 40, ...extra } });
const errs = (t) => internetTrafficErrors({ internet_traffic: t });

test("the defaults are fix-gateway's shipped connections/tfcnet.yaml: off, adsb.fi, 40 nm", () => {
  assert.deepEqual(TFCNET_DEFAULT, { enabled: false, provider: "adsb.fi", radius_nm: 40 });
  assert.deepEqual(TFCNET_PROVIDERS, ["adsb.fi", "adsb.lol"]);
  assert.deepEqual(errs(TFCNET_DEFAULT), []);
});

test("the provider is adsb.fi or adsb.lol", () => {
  for (const p of TFCNET_PROVIDERS) assert.deepEqual(errs({ ...TFCNET_DEFAULT, provider: p }), [], p);
  for (const p of ["adsb.one", "airplanes.live", "ADSB.FI", "", null, undefined])
    assert.deepEqual(errs({ ...TFCNET_DEFAULT, provider: p }),
                     ["meta.internet_traffic.provider must be one of adsb.fi, adsb.lol"], String(p));
});

test("the radius is a whole number of nm from 1 to 250, the plugin's range", () => {
  const BAD = "meta.internet_traffic.radius_nm must be a whole number of nm from 1 to 250";
  for (const r of [1, 40, 250]) assert.deepEqual(errs({ ...TFCNET_DEFAULT, radius_nm: r }), [], String(r));
  for (const r of [0, 251, 40.5, -1, "40", null, undefined, NaN])
    assert.deepEqual(errs({ ...TFCNET_DEFAULT, radius_nm: r }), [BAD], String(r));
});

test("enabled is a boolean, and only the four settings are settings", () => {
  for (const e of [1, "true", null, undefined])
    assert.deepEqual(errs({ ...TFCNET_DEFAULT, enabled: e }),
                     ["meta.internet_traffic.enabled must be true or false"], String(e));
  for (const k of ["url", "period_s", "api_key_header", "ownship_address"])
    assert.deepEqual(errs({ ...TFCNET_DEFAULT, [k]: "x" }), [`meta.internet_traffic.${k} is not a setting`]);
});

test("a key is up to 256 characters that ride as one quoted YAML scalar", () => {
  const BAD = "meta.internet_traffic.api_key must be up to 256 letters, digits and . _ ~ + / = : -";
  for (const k of ["abc123", "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0", "a.b_c~d+e/f=g:h", "k".repeat(256)])
    assert.deepEqual(errs({ ...TFCNET_DEFAULT, api_key: k }), [], k);
  for (const k of ["", "k".repeat(257), "a b", 'a"b', "a\\b", "a'b", "a#b", "a\nb", 123])
    assert.deepEqual(errs({ ...TFCNET_DEFAULT, api_key: k }), [BAD], String(k));
});

test("no section is valid; a non-object section is not", () => {
  assert.deepEqual(internetTrafficErrors({}), []);
  assert.deepEqual(internetTrafficErrors(null), []);
  for (const t of [null, true, "adsb.fi", []])
    assert.deepEqual(errs(t), ["meta.internet_traffic must be an object"]);
});

test("the save refuses what the form refuses, and the schema agrees", () => {
  assert.deepEqual(aircraftProfileErrors({ meta: on({ provider: "adsb.lol", api_key: "k1" }), values: {} }), []);
  assert.deepEqual(aircraftProfileErrors({ meta: { internet_traffic: TFCNET_DEFAULT }, values: {} }), []);
  assert.deepEqual(aircraftProfileErrors({ meta: on({ radius_nm: 300 }), values: {} }),
                   ["meta.internet_traffic.radius_nm must be a whole number of nm from 1 to 250"]);
});

test("deviceInternetTraffic: only an enabled, valid section, and the key only for adsb.lol", () => {
  assert.deepEqual(deviceInternetTraffic(on()), { provider: "adsb.fi", radius_nm: 40 });
  assert.deepEqual(deviceInternetTraffic(on({ provider: "adsb.lol", api_key: "k1", radius_nm: 25 })),
                   { provider: "adsb.lol", radius_nm: 25, api_key: "k1" });
  // adsb.fi takes no key: one kept in the profile is not sent.
  assert.deepEqual(deviceInternetTraffic(on({ api_key: "k1" })), { provider: "adsb.fi", radius_nm: 40 });
  assert.deepEqual(deviceInternetTraffic(on({ provider: "adsb.lol" })), { provider: "adsb.lol", radius_nm: 40 });
  assert.equal(deviceInternetTraffic({ internet_traffic: TFCNET_DEFAULT }), null);
  assert.equal(deviceInternetTraffic(on({ radius_nm: 0 })), null);
  assert.equal(deviceInternetTraffic({}), null);
  assert.equal(deviceInternetTraffic(undefined), null);
});

test("the settings ride quoted in fixgw.tfcnet", async () => {
  const p = prof(on({ provider: "adsb.lol", api_key: "0f1e-2d3c", radius_nm: 60 }));
  assert.deepEqual(deviceFixgw(p), { tfcnet: { provider: "adsb.lol", radius_nm: 60, api_key: "0f1e-2d3c" } });
  const s = await serveDeviceConfig(PANEL, 7, p);
  assert.ok(s.body.startsWith(PANEL), "panel YAML must reach the device byte-for-byte");
  assert.match(s.body, /^ {2}tfcnet:\n {4}provider: "adsb.lol"\n {4}radius_nm: 60\n {4}api_key: "0f1e-2d3c"\n/m);
  assert.deepEqual(yaml.load(s.body).fixgw,
                   { tfcnet: { provider: "adsb.lol", radius_nm: 60, api_key: "0f1e-2d3c" } });
});

test("a key of digits, or of 'true', reads back as the string it is", async () => {
  for (const k of ["1234567", "true", "1e3", "0x1F"]) {
    const s = await serveDeviceConfig(PANEL, 7, prof(on({ provider: "adsb.lol", api_key: k })));
    assert.equal(yaml.load(s.body).fixgw.tfcnet.api_key, k, k);
  }
});

test("ETag: turning it on, the provider, the radius and the key move it; off serves nothing", async () => {
  const at = async (meta) => (await serveDeviceConfig(PANEL, 7, prof(meta))).etag;
  const a = await at(on());
  assert.notEqual(a, await at(on({ radius_nm: 41 })));
  assert.notEqual(a, await at(on({ provider: "adsb.lol" })));
  assert.notEqual(await at(on({ provider: "adsb.lol" })), await at(on({ provider: "adsb.lol", api_key: "k" })));
  assert.equal(await at({}), await at({ internet_traffic: TFCNET_DEFAULT }));
  assert.doesNotMatch((await serveDeviceConfig(PANEL, 7, prof({ internet_traffic: TFCNET_DEFAULT }))).body,
                      /^fixgw:/m);
});

test("the settings ride beside the intercom and transponder in one fixgw block", async () => {
  const s = await serveDeviceConfig(PANEL, 7, prof({ intercom: { stations: 2, mixer: "xplane" },
    transponder: { vfr_code: "1200" }, ...on() }));
  assert.equal((s.body.match(/^fixgw:/gm) || []).length, 1);
  assert.deepEqual(yaml.load(s.body).fixgw, { intercom: { stations: 2, mixer: "xplane" },
    xpdr: { vfr_code: "1200" }, tfcnet: { provider: "adsb.fi", radius_nm: 40 } });
});

test("the page cites adsb.fi with its link where the provider is picked", () => {
  assert.equal(TFCNET_CITATION, "Traffic data: adsb.fi, https://adsb.fi");
  const card = PAGE.match(/<h2>Internet traffic<\/h2>([\s\S]*?)<\/div>\s*<div class="card"/)[1];
  assert.match(card, /<select id="tfcprov">/);
  const cite = card.match(/<p class="help" id="tfc-cite">([\s\S]*?)<\/p>/)[1];
  assert.equal(cite.replace(/<[^>]+>/g, "").replace(/\s+/g, " ").split(". ")[0],
               "Traffic data: adsb.fi, https://adsb.fi");
  assert.match(cite, /<a href="https:\/\/adsb\.fi"/);
  assert.match(cite, /non-commercial/);
  // The key is a secret of the pilot's: never shown in clear on the page.
  assert.match(card, /<input id="tfckey" type="password"/);
});

test("the card's status line says what the device will do", () => {
  const status = new Function(`${extractFunction(PAGE, "internetTrafficStatus")}\nreturn internetTrafficStatus;`)();
  assert.equal(status({}), "Off: fix-gateway's tfcnet plugin stays off.");
  assert.equal(status({ internet_traffic: TFCNET_DEFAULT }), "Off: fix-gateway's tfcnet plugin stays off.");
  assert.equal(status(on()), "On: adsb.fi, 40 nm round ownship, a poll every 2 s.");
  assert.match(status(on({ api_key: "k" })), /kept but not sent/);
  assert.match(status(on({ provider: "adsb.lol" })), /every 173 s, too slow to show traffic/);
  assert.equal(status(on({ provider: "adsb.lol", api_key: "k", radius_nm: 25 })),
               "On: adsb.lol with your key, 25 nm round ownship, a poll every 12 s.");
});
