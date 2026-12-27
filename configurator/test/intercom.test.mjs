// SPDX-License-Identifier: AGPL-3.0-or-later
//
// AUD3 (makerplane-data#294): the aircraft profile's intercom section, its
// save check, and its ride to the device in the served `fixgw:` block.
// Imports the REAL public/intercom.js (the aircraft page loads it too),
// src/aircraft_profile.ts (the save check) and src/device_prefs.ts (the
// module GET /device/config calls).

import { test } from "node:test";
import assert from "node:assert/strict";
import yaml from "js-yaml";
import { INTERCOM_AUX_DUCK_DEFAULT, INTERCOM_AUX_DUCK_MAX, INTERCOM_AUX_DUCK_MIN, INTERCOM_MAX_STATIONS,
         deviceIntercom, intercomErrors } from "../public/intercom.js";
import { aircraftProfileErrors } from "./support/profile_schema.mjs";
import { deviceFixgw, serveDeviceConfig } from "../src/device_prefs.ts";

const PANEL = "main:\n  defaultScreen: PFD\nscreens:\n  PFD:\n    instruments: []\n";
const prof = (meta) => JSON.stringify({ schema_version: 2, meta, values: {} });

test("the station range is fix-gateway's h: 1 to 8 (Bill's ruling 1)", () => {
  assert.equal(INTERCOM_MAX_STATIONS, 8);
  for (const n of [1, 2, 4, 8])
    assert.deepEqual(intercomErrors({ intercom: { stations: n, mixer: "none" } }), [], `stations ${n}`);
  for (const n of [0, 9, -1, 2.5, "4", null, undefined])
    assert.equal(intercomErrors({ intercom: { stations: n, mixer: "none" } }).length, 1, `stations ${n}`);
});

test("mixer is none, icom1 or xplane", () => {
  for (const m of ["none", "icom1", "xplane"])
    assert.deepEqual(intercomErrors({ intercom: { stations: 2, mixer: m } }), []);
  for (const m of ["ICOM1", "", "digital", undefined, 1])
    assert.equal(intercomErrors({ intercom: { stations: 2, mixer: m } }).length, 1, `mixer ${m}`);
});

test("which stations are crew is not a setting, nor are levels", () => {
  for (const k of ["crew", "volume", "squelch", "alert_level"])
    assert.deepEqual(intercomErrors({ intercom: { stations: 4, mixer: "none", [k]: 1 } }),
                     [`meta.intercom.${k} is not a setting`]);
});

test("no section is valid; a non-object section is not", () => {
  assert.deepEqual(intercomErrors({}), []);
  assert.deepEqual(intercomErrors(null), []);
  for (const ic of [null, 4, "4", [4]])
    assert.deepEqual(intercomErrors({ intercom: ic }), ["meta.intercom must be an object"]);
});

test("the save refuses what the form refuses", () => {
  assert.deepEqual(aircraftProfileErrors({ meta: { intercom: { stations: 4, mixer: "icom1" } }, values: {} }), []);
  assert.deepEqual(aircraftProfileErrors({ meta: { intercom: { stations: 9, mixer: "icom1" } }, values: {} }),
                   ["meta.intercom.stations must be a whole number from 1 to 8"]);
});

test("deviceIntercom: the section, or null when absent or invalid", () => {
  assert.deepEqual(deviceIntercom({ intercom: { stations: 4, mixer: "xplane" } }), { stations: 4, mixer: "xplane" });
  assert.equal(deviceIntercom({}), null);
  assert.equal(deviceIntercom({ intercom: { stations: 9, mixer: "none" } }), null);
  assert.equal(deviceIntercom(undefined), null);
});

test("a 4-station profile serves fixgw.intercom.stations 4", async () => {
  const p = prof({ intercom: { stations: 4, mixer: "none" } });
  assert.deepEqual(deviceFixgw(p), { intercom: { stations: 4, mixer: "none" } });
  const s = await serveDeviceConfig(PANEL, 7, p);
  assert.ok(s.body.startsWith(PANEL), "panel YAML must reach the device byte-for-byte");
  assert.deepEqual(yaml.load(s.body).fixgw, { intercom: { stations: 4, mixer: "none" } });
  assert.match(s.etag, /^"v7-p[0-9a-f]{12}"$/);
});

test("intercom rides beside the ownship address in one fixgw block", async () => {
  const s = await serveDeviceConfig(PANEL, 7,
    prof({ registration: "N825V", intercom: { stations: 2, mixer: "icom1" } }));
  assert.equal((s.body.match(/^fixgw:/gm) || []).length, 1);
  assert.deepEqual(yaml.load(s.body).fixgw,
                   { ownship_address: "AB4549", intercom: { stations: 2, mixer: "icom1" } });
});

test("ETag: the station count and the mixer move it; no section leaves it as before", async () => {
  const at = async (meta) => (await serveDeviceConfig(PANEL, 7, prof(meta))).etag;
  const four = await at({ intercom: { stations: 4, mixer: "none" } });
  assert.notEqual(four, await at({ intercom: { stations: 6, mixer: "none" } }));
  assert.notEqual(four, await at({ intercom: { stations: 4, mixer: "icom1" } }));
  assert.equal(four, await at({ intercom: { stations: 4, mixer: "none" }, speed_unit: "mph" }));
  // A profile without the section serves no fixgw block: its config is the
  // preferences block alone (since NRSTHELI1 every profile carries the
  // category), the same as a profile that sets nothing at all.
  assert.equal(await at({}), (await serveDeviceConfig(PANEL, 7,
    JSON.stringify({ schema_version: 1, meta: {}, values: {} }))).etag);
  assert.doesNotMatch((await serveDeviceConfig(PANEL, 7, prof({}))).body, /^fixgw:/m);
  assert.equal(await at({ registration: "N825V" }),
               await at({ registration: "N825V", intercom: { stations: 9, mixer: "none" } }));
});

// ---- AUD3b: the AUX input's duck depth (fix-gateway AUD0e, AUDAUXDUCK) ----

test("aux_duck_db is optional, a whole number of dB from 10 to 15", () => {
  assert.equal(INTERCOM_AUX_DUCK_MIN, 10);
  assert.equal(INTERCOM_AUX_DUCK_MAX, 15);
  assert.equal(INTERCOM_AUX_DUCK_DEFAULT, 12);
  assert.deepEqual(intercomErrors({ intercom: { stations: 4, mixer: "none" } }), []);
  for (const d of [10, 12, 15])
    assert.deepEqual(intercomErrors({ intercom: { stations: 4, mixer: "none", aux_duck_db: d } }), [], `duck ${d}`);
  for (const d of [9, 16, 0, -12, 12.5, "12", null, true])
    assert.deepEqual(intercomErrors({ intercom: { stations: 4, mixer: "none", aux_duck_db: d } }),
                     ["meta.intercom.aux_duck_db must be a whole number of dB from 10 to 15"], `duck ${d}`);
});

test("the save refuses an aux_duck_db outside the range", () => {
  assert.deepEqual(aircraftProfileErrors({ meta: { intercom: { stations: 4, mixer: "icom1", aux_duck_db: 15 } }, values: {} }), []);
  assert.deepEqual(aircraftProfileErrors({ meta: { intercom: { stations: 4, mixer: "icom1", aux_duck_db: 20 } }, values: {} }),
                   ["meta.intercom.aux_duck_db must be a whole number of dB from 10 to 15"]);
});

test("aux_duck_db rides in fixgw.intercom when set, and is absent when not", async () => {
  const set = await serveDeviceConfig(PANEL, 7, prof({ intercom: { stations: 4, mixer: "icom1", aux_duck_db: 13 } }));
  assert.deepEqual(yaml.load(set.body).fixgw, { intercom: { stations: 4, mixer: "icom1", aux_duck_db: 13 } });
  const unset = await serveDeviceConfig(PANEL, 7, prof({ intercom: { stations: 4, mixer: "icom1" } }));
  assert.doesNotMatch(unset.body, /aux_duck/);
  assert.deepEqual(deviceIntercom({ intercom: { stations: 4, mixer: "icom1" } }), { stations: 4, mixer: "icom1" });
  assert.notEqual(set.etag, unset.etag);
});
