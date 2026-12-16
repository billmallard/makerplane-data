// SPDX-License-Identifier: AGPL-3.0-or-later
//
// WEB5 (makerplane-data#334): the active aircraft profile rides to the device
// as a top-level `profile:` block -- the JSON document, its schema version,
// the profile version and the document's sha256. Imports the REAL
// src/device_prefs.ts, the module GET /device/config calls.
//
// The served body for FIXTURE_PROFILE is committed at
// tests/fixtures/served_profile_config.yaml, where the Python side
// (tests/test_config_pull_profile.py) installs it with PyYAML. The last test
// here fails when the Worker's output drifts from that file; regenerate it
// with `UPDATE_FIXTURE=1 node --test test/device_profile.test.mjs`.

import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import yaml from "js-yaml";
import { deviceProfile, PROFILE_SCHEMA_VERSION, serveDeviceConfig } from "../src/device_prefs.ts";

const PANEL = [
  "main:",
  "  defaultScreen: PFD",
  "screens:",
  "  PFD:",
  "    instruments:",
  "    - type: static_text",
  "      options: {text: 1e3}",
  "",
].join("\n");

const sha = (s) => createHash("sha256").update(s, "utf8").digest("hex");

// Non-ASCII on purpose: an accented tank label, a C1 control and U+2028,
// which PyYAML refuses or reads as a line break if they reach the YAML raw.
const FIXTURE_PROFILE = {
  schema_version: 1,
  meta: {
    engines: 1, cylinders: 4, tanks: 2, speed_unit: "kt", baro_unit: "inHg",
    fuel: { schema: 2, tanks: [{ id: "tk_1", label: "Réservoir G", slot: 1 },
                    { id: "tk_2", label: "R\u0085 ", slot: 2 }] },
  },
  values: {},
};

test("deviceProfile: document, schema version and version", () => {
  const d = deviceProfile(JSON.stringify(FIXTURE_PROFILE), 7);
  assert.equal(d.schema_version, 1);
  assert.equal(d.version, 7);
  assert.ok(d.json.endsWith("}\n") && !d.json.endsWith("\n\n"));
  assert.match(d.json, /^[\x20-\x7e\n]*$/, "printable ASCII only");
  assert.deepEqual(JSON.parse(d.json), FIXTURE_PROFILE, "escapes decode to the same profile");
  assert.equal(deviceProfile(FIXTURE_PROFILE, "7").version, 7, "D1 may hand back text");
});

test("deviceProfile: a profile saved without schema_version gets the current one", () => {
  const d = deviceProfile({ meta: {}, values: { "IAS.Vne": 160 } }, 2);
  assert.equal(d.schema_version, PROFILE_SCHEMA_VERSION);
  assert.deepEqual(JSON.parse(d.json),
    { schema_version: PROFILE_SCHEMA_VERSION, meta: {}, values: { "IAS.Vne": 160 } });
});

test("deviceProfile never throws; nothing to deliver -> null", () => {
  for (const [p, v] of [[null, 1], ["", 1], ["{not json", 1], ["[]", 1], ["42", 1],
                        [FIXTURE_PROFILE, null], [FIXTURE_PROFILE, 0], [FIXTURE_PROFILE, 1.5],
                        [FIXTURE_PROFILE, "x"], [{ schema_version: "1" }, 1],
                        [{ schema_version: 0 }, 1]]) {
    assert.equal(deviceProfile(p, v), null, `input ${JSON.stringify(p)} v=${v}`);
  }
});

test("no profile version: body and ETag exactly as before WEB5", async () => {
  const before = await serveDeviceConfig(PANEL, 3, JSON.stringify(FIXTURE_PROFILE));
  assert.ok(!/^profile:/m.test(before.body));
  const none = await serveDeviceConfig(PANEL, 3, null, undefined, undefined, {}, {}, 4);
  assert.equal(none.body, PANEL);
  assert.equal(none.etag, '"v3"');
});

test("served: panel verbatim, profile block parses, json matches its sha256", async () => {
  const out = await serveDeviceConfig(PANEL, 3, JSON.stringify(FIXTURE_PROFILE),
                                      undefined, undefined, {}, {}, 7);
  assert.ok(out.body.startsWith(PANEL));
  assert.match(out.etag, /^"v3-p[0-9a-f]{12}"$/);
  const doc = yaml.load(out.body);
  const p = doc.profile;
  assert.equal(p.schema_version, 1);
  assert.equal(p.version, 7);
  assert.equal(p.sha256, sha(p.json));
  assert.equal(p.json, deviceProfile(FIXTURE_PROFILE, 7).json, "literal block reads back byte for byte");
});

test("ETag: moves with the document, not with the version number", async () => {
  const at = (profile, v) => serveDeviceConfig(PANEL, 3, JSON.stringify(profile),
                                               undefined, undefined, {}, {}, v);
  const a = await at(FIXTURE_PROFILE, 7);
  const b = await at(FIXTURE_PROFILE, 8);
  assert.equal(a.etag, b.etag, "a save that changes nothing is still a 304");
  assert.notEqual(a.body, b.body, "the next real pull carries the new number");
  const relabel = structuredClone(FIXTURE_PROFILE);
  relabel.meta.fuel.tanks[0].label = "Left";
  assert.notEqual((await at(relabel, 9)).etag, a.etag, "a label-only change is delivered");
});

test("a blob carrying its own top-level profile: key gets no second one", async () => {
  const panel = PANEL + "profile: mine\n";
  const bare = { schema_version: 1, meta: {}, values: {} };
  const out = await serveDeviceConfig(panel, 3, bare, undefined, undefined, {}, {}, 7);
  // No profile: block; only the preferences block every profile carries.
  assert.equal(out.body.match(/^profile\s*:/gm).length, 1);
  assert.deepEqual(out, await serveDeviceConfig(panel, 3, bare));
});

test("other blocks keep their hashes: the profile hash is appended", async () => {
  // A baro unit alone: the #108 hash is over the preferences JSON; with the
  // profile it is that JSON followed by {"profile": sha}.
  const prof = { schema_version: 1, meta: { baro_unit: "hPa" }, values: {} };
  const without = await serveDeviceConfig(PANEL, 3, prof);
  const withDoc = await serveDeviceConfig(PANEL, 3, prof, undefined, undefined, {}, {}, 1);
  assert.ok(withDoc.body.startsWith(without.body), "profile block appended after the others");
  const docSha = sha(deviceProfile(prof, 1).json);
  const block = JSON.stringify({ units: { Pressure: "hPa" }, aircraft: { category: "fixed_wing" } })
    + JSON.stringify({ profile: docSha });
  assert.equal(withDoc.etag, `"v3-p${sha(block).slice(0, 12)}"`);
});

test("the served fixture the Python side installs is what the Worker serves", async () => {
  const url = new URL("../../tests/fixtures/served_profile_config.yaml", import.meta.url);
  const out = await serveDeviceConfig(PANEL, 3, JSON.stringify(FIXTURE_PROFILE),
                                      undefined, undefined, {}, {}, 7);
  if (process.env.UPDATE_FIXTURE) writeFileSync(url, out.body);
  assert.equal(readFileSync(url, "utf8"), out.body);
});
