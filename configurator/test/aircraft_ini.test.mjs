// SPDX-License-Identifier: AGPL-3.0-or-later
//
// ACINI1 (AER-5993): the compiled aircraft.ini rides to the device in the
// served `fixgw:` block with its sha256, and the ETag covers it. Imports the
// REAL public/aircraft_ini.js (the page's Download button runs it too) and
// src/device_prefs.ts (the module GET /device/config calls).

import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import yaml from "js-yaml";
import { aircraftIniLines, buildAircraftIni, expandCylinders, withHottest } from "../public/aircraft_ini.js";
import { AIRCRAFT_INI_HEADER, deviceFixgw, serveDeviceConfig } from "../src/device_prefs.ts";

const PANEL = "main:\n  defaultScreen: PFD\nscreens:\n  PFD:\n    instruments: []\n";
const sha = (s) => createHash("sha256").update(s, "utf8").digest("hex");
const prof = (values, meta = {}) => JSON.stringify({ schema_version: 2, meta, values });

test("cylinder pseudo-instances expand to the profile's count", () => {
  assert.deepEqual(expandCylinders({ "CHT1.highWarn": 400, "EGT1.Max": 1650, "OILP1.Min": 0 }, 2), {
    "CHT11.highWarn": 400, "CHT12.highWarn": 400, "CHTMAX1.highWarn": 400,
    "EGT11.Max": 1650, "EGT12.Max": 1650, "EGTMAX1.Max": 1650, "OILP1.Min": 0,
  });
  assert.deepEqual(expandCylinders({ "CHT1.Max": 500 }, undefined), {});
});

// CYLPROF1 (makerplane-data #393): CHTMAX1/EGTMAX1 are fix-gateway's
// hottest-cylinder keys. Left blank they fell back to the stock default.ini
// (highAlarm 232 C above a 230 C Max) or had no limits at all; now each aux
// follows the every-cylinder value unless the profile sets it.
const LYC = { "CHT1.Min": 0, "CHT1.Max": 300, "CHT1.highWarn": 232, "CHT1.highAlarm": 260,
              "EGT1.Min": 0, "EGT1.Max": 900, "EGT1.highWarn": 760, "EGT1.highAlarm": 815 };
const auxOf = (lines, inst) => lines.filter((l) => l.startsWith(inst + "."))
  .map((l) => l.slice(inst.length));

test("hottest cylinder: with only CHT1.*/EGT1.* set, CHTMAX1/EGTMAX1 carry the same aux lines", () => {
  for (const cylinders of [1, 4, 6]) {
    const lines = aircraftIniLines({ meta: { cylinders }, values: LYC });
    for (const t of ["CHT", "EGT"]) {
      const every = auxOf(lines, `${t}11`);
      assert.equal(every.length, 4, `${t}11 has its four aux`);
      for (let c = 1; c <= cylinders; c++) assert.deepEqual(auxOf(lines, `${t}1${c}`), every);
      assert.deepEqual(auxOf(lines, `${t}MAX1`), every, `${t}MAX1 follows ${t}1, ${cylinders} cyl`);
    }
  }
});

test("hottest cylinder: an override is written as given, per aux, the rest still follow", () => {
  const lines = aircraftIniLines({ meta: { cylinders: 4 },
    values: { ...LYC, "CHTMAX1.highAlarm": 250, "EGTMAX1.Max": 950 } });
  assert.deepEqual(auxOf(lines, "CHTMAX1"),
    [".Max = 300", ".Min = 0", ".highAlarm = 250", ".highWarn = 232"]);
  assert.deepEqual(auxOf(lines, "EGTMAX1"),
    [".Max = 950", ".Min = 0", ".highAlarm = 815", ".highWarn = 760"]);
  assert.match(lines.join("\n"), /^CHT14\.highAlarm = 260$/m, "cylinders keep the shared value");
  // Key order in the profile does not decide who wins.
  const rev = Object.fromEntries(Object.entries({ "CHTMAX1.highAlarm": 250, ...LYC }));
  assert.deepEqual(auxOf(aircraftIniLines({ meta: { cylinders: 4 }, values: rev }), "CHTMAX1"),
    [".Max = 300", ".Min = 0", ".highAlarm = 250", ".highWarn = 232"]);
});

test("hottest cylinder: a profile holding only CHTMAX values keeps them; engines stay apart", () => {
  const old = aircraftIniLines({ meta: { cylinders: 4 },
    values: { "CHTMAX1.highWarn": 232, "CHTMAX1.highAlarm": 260 } });
  assert.deepEqual(old, ["CHTMAX1.highAlarm = 260", "CHTMAX1.highWarn = 232"]);
  const twin = aircraftIniLines({ meta: { cylinders: 2 },
    values: { "CHT1.Max": 300, "CHT2.Max": 280 } });
  assert.deepEqual(auxOf(twin, "CHTMAX1"), [".Max = 300"]);
  assert.deepEqual(auxOf(twin, "CHTMAX2"), [".Max = 280"]);
  assert.deepEqual(withHottest({ "OILT1.Max": 130 }), { "OILT1.Max": 130 }, "other keys untouched");
});

test("lines: sorted, grouped by instance, only plain keys with finite numbers", () => {
  const lines = aircraftIniLines({
    meta: { cylinders: 1 },
    values: {
      "IAS.Vne": 160, "IAS.Vs": 48, "OILT1.Max": 245, "CHT1.highAlarm": 500,
      "IAS.Bad": null, "IAS.Str": "12", "IAS.Inf": Infinity,
      "IAS.Vfe = 1\nX": 5, "; comment": 1, "A.b.c": 2,
    },
  });
  assert.deepEqual(lines, [
    "CHT11.highAlarm = 500", "", "CHTMAX1.highAlarm = 500", "", "IAS.Vne = 160", "IAS.Vs = 48", "", "OILT1.Max = 245",
  ]);
});

test("file: '#' header, one trailing newline, never a blank last line", () => {
  const ini = buildAircraftIni({ values: { "IAS.Vne": 160 } }, ["a = b ; looks like a key", "two\nlines"]);
  assert.equal(ini, "# a = b ; looks like a key\n# two lines\n\nIAS.Vne = 160\n");
  for (const l of ini.split("\n")) assert.ok(l === "" || l.startsWith("#") || / = /.test(l), l);
  assert.equal(buildAircraftIni({ values: {} }, ["h"]), "# h\n");
});

test("deviceFixgw: the ini only when the profile holds a value", () => {
  assert.deepEqual(deviceFixgw(prof({})), {});
  assert.deepEqual(deviceFixgw(prof({ "IAS.Vs": "x" })), {});
  const f = deviceFixgw(prof({ "IAS.Vne": 160 }));
  assert.equal(f.aircraft_ini, AIRCRAFT_INI_HEADER.map((h) => "# " + h).join("\n") + "\n\nIAS.Vne = 160\n");
  assert.equal(f.ownship_address, undefined);
  for (const bad of [null, "", "{nope", "[]", 42]) assert.deepEqual(deviceFixgw(bad), {}, String(bad));
});

test("served: the literal block parses back to the exact file, sha matches", async () => {
  const p = prof({ "IAS.Vne": 160, "IAS.Vs0": 40, "CHT1.highWarn": 435, "FUELQ1.Max": 21.5 },
                 { cylinders: 4, registration: "N825V" });
  const s = await serveDeviceConfig(PANEL, 3, p);
  assert.ok(s.body.startsWith(PANEL), "panel text kept verbatim");
  const fx = yaml.load(s.body).fixgw;
  assert.equal(fx.ownship_address, "AB4549");
  assert.equal(fx.aircraft_ini, deviceFixgw(p).aircraft_ini);
  assert.equal(fx.aircraft_ini_sha256, sha(fx.aircraft_ini));
  assert.match(fx.aircraft_ini, /\nCHT14\.highWarn = 435\n/);
});

test("ETag: moves with a value, not with a save that changes none", async () => {
  const a = (await serveDeviceConfig(PANEL, 3, prof({ "IAS.Vne": 160 }))).etag;
  const b = (await serveDeviceConfig(PANEL, 3, prof({ "IAS.Vne": 161 }))).etag;
  const c = (await serveDeviceConfig(PANEL, 3, prof({ "IAS.Vne": 160 }, { engines: 1 }))).etag;
  assert.notEqual(a, '"v3"');
  assert.notEqual(a, b, "a value change must not 304");
  assert.equal(a, c, "a save that changes no delivered value must not re-pull");
});

test("no values: no aircraft_ini, body and ETag as for a profile with no fixgw block", async () => {
  const s = await serveDeviceConfig(PANEL, 3, prof({}));
  // Since NRSTHELI1 every profile serves preferences.aircraft (fixed_wing when
  // unset), so the body is the panel plus that block alone, and no fixgw:.
  assert.ok(s.body.startsWith(PANEL));
  assert.doesNotMatch(s.body, /^fixgw:/m);
  assert.deepEqual(yaml.load(s.body).preferences, { aircraft: { category: "fixed_wing" } });
  const buf = await crypto.subtle.digest("SHA-256",
    new TextEncoder().encode(JSON.stringify({ aircraft: { category: "fixed_wing" } })));
  const h = Array.from(new Uint8Array(buf).slice(0, 6), (b) => b.toString(16).padStart(2, "0")).join("");
  assert.equal(s.etag, `"v3-p${h}"`, "the hash covers the preferences block alone");
});
