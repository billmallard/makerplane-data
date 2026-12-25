// SPDX-License-Identifier: AGPL-3.0-or-later
// The rights a principal (types.ts) carries, checked by the services in
// configs.ts and profiles.ts before anything is read or written (AGCFG1e).
// The right to activate -- to change what a device is served -- belongs to a
// signed-in person, never to an agent's grant, whatever its scopes (CAP-1007).

import type { Principal, Refusal } from "./types";

// null when `p` holds `scope`, else the 403 that refuses the call.
export function needScope(p: Principal, scope: "read" | "draft"): Refusal | null {
  return p.scopes.includes(scope) ? null
    : { ok: false, status: 403, body: { error: `this sign-in has no ${scope} scope` } };
}

// null when `p` is a signed-in person, else the 403 that refuses activation.
export function needPerson(p: Principal): Refusal | null {
  return p.kind === "session" ? null
    : { ok: false, status: 403, body: { error: "only a signed-in person can activate a version" } };
}

// A save's `activate`, as given: absent is true for a signed-in person (their
// save goes live, as Save always has) and false for anyone else (a draft). A
// non-boolean is a 400; true from anyone but a person is refused.
export function saveActivates(p: Principal, given: unknown): boolean | Refusal {
  if (given === undefined) return p.kind === "session";
  if (typeof given !== "boolean")
    return { ok: false, status: 400, body: { error: "activate must be true or false" } };
  if (given) {
    const refused = needPerson(p);
    if (refused) return refused;
  }
  return given;
}
