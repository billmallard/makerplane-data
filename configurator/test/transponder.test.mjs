// SPDX-License-Identifier: AGPL-3.0-or-later
//
// XPDR4 (makerplane-data#422): the aircraft profile's transponder section, its
// save check, and its ride to the device in the served `fixgw:` block.
// Imports the REAL public/transponder.js (the aircraft page loads it too),
// src/aircraft_profile.ts (the save check) and src/device_prefs.ts (the
// module GET /device/config calls).

import { test } from "node:test";
import assert from "node:assert/strict";
import yaml from "js-yaml";
import { TRANSPONDER_VFR_DEFAULT, deviceTransponder, isTransponderCode,
         transponderErrors } from "../public/transponder.js";
import { aircraftProfileErrors } from "./support/profile_schema.mjs";
import { deviceFixgw, serveDeviceConfig } from "../src/device_prefs.ts";

const PANEL = "main:\n  defaultScreen: PFD\nscreens:\n  PFD:\n    instruments: []\n";
const prof = (meta) => JSON.stringify({ schema_version: 2, meta, values: {} });
const BAD = "meta.transponder.vfr_code must be four digits, each 0 to 7";

test("the default is fix-gateway's shipped 1200", () => {
  assert.equal(TRANSPONDER_VFR_DEFAULT, "1200");
  assert.ok(isTransponderCode(TRANSPONDER_VFR_DEFAULT));
});

test("a VFR code is four digits 0-7, as a string", () => {
  for (const c of ["1200", "0000", "7777", "1202", "0017"])
    assert.deepEqual(transponderErrors({ transponder: { vfr_code: c } }), [], c);
  for (const c of ["1208", "1290", "120", "12000", " 1200", "1200 ", "12a0", "", 1200, null, undefined])
    assert.deepEqual(transponderErrors({ transponder: { vfr_code: c } }), [BAD], String(c));
});

test("only the VFR code is a setting", () => {
  for (const k of ["code", "mode", "ident", "flight_id"])
    assert.deepEqual(transponderErrors({ transponder: { vfr_code: "1200", [k]: 1 } }),
                     [`meta.transponder.${k} is not a setting`]);
});

test("no section is valid; a non-object section is not", () => {
  assert.deepEqual(transponderErrors({}), []);
  assert.deepEqual(transponderErrors(null), []);
  for (const t of [null, 1200, "1200", ["1200"]])
    assert.deepEqual(transponderErrors({ transponder: t }), ["meta.transponder must be an object"]);
});

test("the save refuses what the form refuses, and the schema agrees", () => {
  assert.deepEqual(aircraftProfileErrors({ meta: { transponder: { vfr_code: "1202" } }, values: {} }), []);
  assert.deepEqual(aircraftProfileErrors({ meta: { transponder: { vfr_code: "1280" } }, values: {} }), [BAD]);
});

test("deviceTransponder: the section, or null when absent or invalid", () => {
  assert.deepEqual(deviceTransponder({ transponder: { vfr_code: "0017" } }), { vfr_code: "0017" });
  assert.equal(deviceTransponder({}), null);
  assert.equal(deviceTransponder({ transponder: { vfr_code: "1800" } }), null);
  assert.equal(deviceTransponder(undefined), null);
});

test("the code rides quoted in fixgw.xpdr, so leading zeros survive YAML", async () => {
  const p = prof({ transponder: { vfr_code: "0017" } });
  assert.deepEqual(deviceFixgw(p), { xpdr: { vfr_code: "0017" } });
  const s = await serveDeviceConfig(PANEL, 7, p);
  assert.ok(s.body.startsWith(PANEL), "panel YAML must reach the device byte-for-byte");
  assert.match(s.body, /^ {2}xpdr:\n {4}vfr_code: "0017"\n/m);
  assert.deepEqual(yaml.load(s.body).fixgw, { xpdr: { vfr_code: "0017" } });
});

test("the code rides beside the intercom in one fixgw block", async () => {
  const s = await serveDeviceConfig(PANEL, 7,
    prof({ intercom: { stations: 2, mixer: "xplane" }, transponder: { vfr_code: "1200" } }));
  assert.equal((s.body.match(/^fixgw:/gm) || []).length, 1);
  assert.deepEqual(yaml.load(s.body).fixgw,
                   { intercom: { stations: 2, mixer: "xplane" }, xpdr: { vfr_code: "1200" } });
});

test("ETag: the code moves it; no section, or an invalid one, serves no xpdr", async () => {
  const at = async (meta) => (await serveDeviceConfig(PANEL, 7, prof(meta))).etag;
  const a = await at({ transponder: { vfr_code: "1200" } });
  assert.notEqual(a, await at({ transponder: { vfr_code: "1202" } }));
  assert.equal(await at({}), await at({ transponder: { vfr_code: "1290" } }));
  assert.doesNotMatch((await serveDeviceConfig(PANEL, 7, prof({}))).body, /^fixgw:/m);
});
