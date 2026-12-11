// SPDX-License-Identifier: AGPL-3.0-or-later
//
// WEB5 (makerplane-data#334): the aircraft profile has a JSON Schema,
// docs/aircraft_profile.schema.json, so something other than this Worker can
// check a profile (the device holds it as aircraft_profile.json). The schema
// and the Worker's save check (src/aircraft_profile.ts) agree on the shared
// fixture set tests/fixtures/aircraft_profile_cases.json, case by case:
//   valid      -- both accept
//   refused    -- both refuse
//   beyond     -- the Worker refuses on a rule relating two fields, which the
//                 schema cannot express; the schema accepts
//   difference -- the Worker accepts, the schema refuses (three, each listed
//                 in docs/aircraft_profile_schema.md)
// The schema is checked by the walker the instrument descriptions use
// (public/instrument_draw.js), which throws on any keyword it does not
// implement, so no constraint in the schema is skipped here.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { checkSchemaKeywords } from "../public/instrument_draw.js";
import { checkAircraftProfilePut } from "../src/aircraft_profile.ts";
import { deviceProfile, PROFILE_SCHEMA_VERSION } from "../src/device_prefs.ts";
import { PROFILE_SCHEMA, profileSchemaErrors } from "./support/profile_schema.mjs";

const CASES = JSON.parse(readFileSync(
  new URL("../../tests/fixtures/aircraft_profile_cases.json", import.meta.url), "utf8")).cases;

const EXPECT = {
  valid: { worker: true, schema: true },
  refused: { worker: false, schema: false },
  beyond: { worker: false, schema: true },
  difference: { worker: true, schema: false },
};

test("the schema uses only keywords the walker implements", () => {
  assert.doesNotThrow(() => checkSchemaKeywords(PROFILE_SCHEMA));
});

test("the schema's version is the one the Worker serves", () => {
  assert.equal(PROFILE_SCHEMA.properties.schema_version.const, PROFILE_SCHEMA_VERSION);
  assert.equal(PROFILE_SCHEMA.$id, `makerplane.aircraft_profile/${PROFILE_SCHEMA_VERSION}`);
});

test("the fixture set covers every kind, and names are unique", () => {
  for (const kind of Object.keys(EXPECT))
    assert.ok(CASES.some((c) => c.kind === kind), `no ${kind} case`);
  assert.equal(new Set(CASES.map((c) => c.name)).size, CASES.length);
  for (const c of CASES) assert.ok(c.kind in EXPECT, `${c.name}: unknown kind ${c.kind}`);
  for (const c of CASES.filter((c) => c.kind === "beyond" || c.kind === "difference"))
    assert.ok(c.why, `${c.name}: say which rule`);
});

for (const c of CASES) {
  test(`${c.kind}: ${c.name}`, () => {
    // The real save check, not the schema-checking wrapper: here a
    // difference is expected and pinned instead.
    const worker = checkAircraftProfilePut({ profile: structuredClone(c.profile) });
    const schema = profileSchemaErrors(c.profile);
    const want = EXPECT[c.kind];
    assert.equal(worker.ok, want.worker,
      `Worker ${worker.ok ? "accepts" : "refuses"}: ${JSON.stringify(worker.errors ?? [])}`);
    assert.equal(schema.length === 0, want.schema,
      `schema ${schema.length ? "refuses" : "accepts"}: ${JSON.stringify(schema)}`);
  });
}

test("a valid profile saved without schema_version is delivered as one the schema accepts", () => {
  // deviceProfile fills in the schema version, so the one difference the
  // delivery itself closes is the missing field.
  for (const c of CASES.filter((c) => c.kind === "valid" || c.name === "no schema_version")) {
    const doc = deviceProfile(c.profile, 1);
    assert.ok(doc, c.name);
    assert.deepEqual(profileSchemaErrors(JSON.parse(doc.json)), [], c.name);
  }
});
