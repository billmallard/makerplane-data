// SPDX-License-Identifier: AGPL-3.0-or-later
// A project's aircraft parameter profile, as services (AGCFG1e): get,
// validate, save, activate. Like configs.ts, each takes the caller's
// Principal and makes the ownership and right checks itself, so /api and
// /mcp share one writer of aircraft_profiles.

import {
  activateAircraftProfileVersion,
  aircraftProfileVersion,
  getAircraftProfile,
  listAircraftProfileVersions,
  saveAircraftProfile,
} from "./db";
import { checkAircraftProfilePut } from "./aircraft_profile";
import { needPerson, needScope, saveActivates } from "./principal";
import type { Env, Principal, Refusal } from "./types";

type Bindings = Env["Bindings"];

// The project's active profile; profile null when there is none, or the
// project is not the caller's.
export async function getProfile(
  env: Bindings, p: Principal, projectId: number,
): Promise<{ ok: true; profile: { version: number; created_at: string; profile: unknown } | null } | Refusal> {
  const refused = needScope(p, "read");
  if (refused) return refused;
  const row = await getAircraftProfile(env.DB, p.userId, projectId);
  if (!row) return { ok: true, profile: null };
  return { ok: true, profile: {
    version: row.version as number,
    created_at: row.created_at as string,
    profile: JSON.parse(String(row.json)),
  } };
}

// One saved version of the project's profile, a draft included, so the
// aircraft page can open and diff it (AGCFG1d). 404 when the project is not
// the caller's or has no such version.
export async function getProfileVersion(
  env: Bindings, p: Principal, projectId: number, version: number,
): Promise<{ ok: true; profile: { version: number; profile: unknown } } | Refusal> {
  const refused = needScope(p, "read");
  if (refused) return refused;
  const json = await aircraftProfileVersion(env.DB, p.userId, projectId, version);
  if (json === null) return { ok: false, status: 404, body: { error: "not found" } };
  return { ok: true, profile: { version, profile: JSON.parse(json) } };
}

// Every saved version of the project's profile, newest first ([] when the
// project is not the caller's).
export async function listProfileVersions(
  env: Bindings, p: Principal, projectId: number,
): Promise<{ ok: true; versions: unknown[] } | Refusal> {
  const refused = needScope(p, "read");
  if (refused) return refused;
  return { ok: true, versions: await listAircraftProfileVersions(env.DB, p.userId, projectId) };
}

// The checks a save makes on a profile body (aircraft_profile.ts); `text` is
// what a save stores.
function checkProfile(body: unknown): { ok: true; text: string } | Refusal {
  const checked = checkAircraftProfilePut(body);
  if (checked.ok) return checked;
  return { ok: false, status: checked.status, body: { error: checked.error, errors: checked.errors } };
}

// Would this profile body be accepted by a save? The same checks, nothing stored.
export function validateProfile(p: Principal, body: unknown): { ok: true } | Refusal {
  const refused = needScope(p, "read");
  if (refused) return refused;
  const checked = checkProfile(body);
  return checked.ok ? { ok: true } : checked;
}

// Store a new profile version. `body.activate` (saveActivates: by default
// true for a signed-in person, false for anyone else) makes it the active
// one; otherwise it is a draft and every device's served config is unchanged.
export async function saveProfile(
  env: Bindings, p: Principal, projectId: number, body: unknown,
): Promise<{ ok: true; version: number; active: boolean } | Refusal> {
  const refused = needScope(p, "draft");
  if (refused) return refused;
  const checked = checkProfile(body);
  if (!checked.ok) return checked;
  const activate = saveActivates(p, (body as { activate?: unknown } | null)?.activate);
  if (typeof activate !== "boolean") return activate;
  const saved = await saveAircraftProfile(env.DB, p.userId, projectId, checked.text, activate);
  if (!saved) return { ok: false, status: 404, body: { error: "not found" } };
  return { ok: true, version: saved.version as number, active: saved.active as boolean };
}

// Make a saved version the project's active profile. A signed-in person's
// act only; 404 when the project is not theirs or has no such version.
export async function activateProfile(
  env: Bindings, p: Principal, projectId: number, version: number,
): Promise<{ ok: true } | Refusal> {
  const refused = needPerson(p);
  if (refused) return refused;
  return (await activateAircraftProfileVersion(env.DB, p.userId, projectId, version))
    ? { ok: true }
    : { ok: false, status: 404, body: { error: "not found" } };
}
