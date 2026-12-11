// SPDX-License-Identifier: AGPL-3.0-or-later
//
// WEB5 (makerplane-data#334): the profile validation tests also run against
// the profile's JSON Schema, docs/aircraft_profile.schema.json. Each test file
// that checks a profile imports the two check functions from here instead of
// src/aircraft_profile.ts. They are the real functions, so every assertion is
// unchanged, and each call also checks the profile against the schema: a
// profile the Worker accepts must pass the schema. The schema is never the
// stricter of the two. A profile the Worker refuses may still pass it, since
// some rules relate two fields (docs/aircraft_profile_schema.md, "Beyond the
// schema"); test/aircraft_profile_schema.test.mjs pins both sides, case by
// case, on the shared fixture set.
//
// A profile without schema_version is checked as delivered, with the current
// one (deviceProfile in src/device_prefs.ts).

import { readFileSync } from "node:fs";
import { schemaErrors } from "../../public/instrument_draw.js";
import * as real from "../../src/aircraft_profile.ts";
import { PROFILE_SCHEMA_VERSION } from "../../src/device_prefs.ts";

export const PROFILE_SCHEMA = JSON.parse(readFileSync(
  new URL("../../../docs/aircraft_profile.schema.json", import.meta.url), "utf8"));

export const profileSchemaErrors = (doc) => schemaErrors(doc, PROFILE_SCHEMA);

function mustPassSchema(profile) {
  if (!profile || typeof profile !== "object" || Array.isArray(profile)) return;
  const doc = "schema_version" in profile ? profile
    : { schema_version: PROFILE_SCHEMA_VERSION, ...profile };
  const errs = profileSchemaErrors(doc);
  if (errs.length)
    throw new Error("the Worker accepts this profile but docs/aircraft_profile.schema.json "
      + `refuses it: ${errs.map((e) => `${e.path || "(root)"} ${e.message}`).join("; ")}\n`
      + JSON.stringify(doc));
}

export function checkAircraftProfilePut(body) {
  const r = real.checkAircraftProfilePut(body);
  if (r.ok) mustPassSchema(body.profile);
  return r;
}

export function aircraftProfileErrors(profile) {
  const errs = real.aircraftProfileErrors(profile);
  if (!errs.length) mustPassSchema(profile);
  return errs;
}
