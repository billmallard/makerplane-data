// SPDX-License-Identifier: AGPL-3.0-or-later
// Bench login (BENCHAUTH1, docs/environments.md section 9.6): a dev-only
// endpoint that mints a session for one fixed service user, "bench agent", so
// an agent can save a design onto a bench device without a human opening the
// editor.
//
// Fails closed, and every refusal is the same 404, so a caller learns nothing
// about which gate stopped it:
//   - ENV must be exactly "dev". Unset is prod (isProdEnv in index.ts), and qa
//     is refused too (Bill, 2026-12-23: pyefis-dev only).
//   - DEV_AUTH must be set, at least MIN_SECRET_LENGTH long, and sent as
//     `Authorization: Bearer <DEV_AUTH>`. It is a `wrangler secret`, never a
//     var, and is never set on qa or prod.
//
// The service user is an ordinary user row. What it can reach is what every
// /api route already scopes through `user_id`, plus the read and config-save
// routes of the projects their owner granted it (project_grants.ts, dev only). Its address is in the reserved
// .invalid TLD (RFC 2606), so no mailbox exists for a magic link and no
// Google account can carry it: this endpoint is the only way in.

import type { Context } from "hono";

import { sha256B64url } from "./crypto";
import { linkIdentity, upsertUser } from "./db";
import { startSession } from "./session";
import type { Env } from "./types";

export const BENCH_EMAIL = "bench-agent@bench.invalid";
export const BENCH_NAME = "bench agent";
export const MIN_SECRET_LENGTH = 32;
// A bench session lasts an hour, not the 30 days of a person's: the CLI logs
// in on every run, so a copied cookie stops working soon after.
export const BENCH_SESSION_SECONDS = 60 * 60;

// Whether this request may mint the bench session. Pure, so it can be tested
// without a Worker.
export async function benchAuthorized(
  env: { ENV?: string; DEV_AUTH?: string },
  authorization: string | undefined,
): Promise<boolean> {
  if (env.ENV !== "dev") return false;
  const secret = env.DEV_AUTH || "";
  if (secret.length < MIN_SECRET_LENGTH) return false;
  const auth = authorization || "";
  if (!auth.startsWith("Bearer ")) return false;
  // Compare digests, so the time taken says nothing about the secret.
  return (await sha256B64url(auth.slice(7).trim())) === (await sha256B64url(secret));
}

export async function benchSession(c: Context<Env>): Promise<Response> {
  if (!(await benchAuthorized(c.env, c.req.header("authorization"))))
    return c.json({ error: "not found" }, 404);
  const user = await upsertUser(c.env.DB, BENCH_EMAIL, BENCH_NAME);
  await linkIdentity(c.env.DB, user.id, "bench", BENCH_EMAIL);
  await startSession(c, user.id, BENCH_SESSION_SECONDS);
  return c.json({ user, expires_in: BENCH_SESSION_SECONDS });
}
