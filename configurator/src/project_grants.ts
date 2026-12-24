// SPDX-License-Identifier: AGPL-3.0-or-later
// Project grants (BENCHAUTH1, AER-8841; migrations/0004_project_grants.sql).
// The owner keeps the project (`projects.user_id` never changes); a grant row
// lets another user, the bench agent, list its devices, read their configs
// and the active profile, and save configs. Bill, 2026-12-24: "keep both
// projects mine and give agents shared access".
//
// How it stays that narrow: every db.ts query is still scoped to the owner's
// `user_id`. The few routes a grant opens ask `projectScope`/`deviceScope`
// which user id to scope with, and get the owner's only when the caller holds
// a grant. Every other route (delete, profile save or activate, pairing,
// device create, edit or delete) keeps the caller's own id, so the owner
// scope refuses it exactly as it refuses any stranger.
//
// A grant counts only when ENV is exactly "dev" (pyefis-dev only, Bill
// 2026-12-23). Unset is prod; qa is refused too.

import type { Env } from "./types";

type Bindings = Env["Bindings"];

export const grantsLive = (env: { ENV?: string }): boolean => env.ENV === "dev";

// The user id to scope a read or a save of this project with: its owner's
// when `userId` holds a live grant on it, otherwise `userId` itself.
export async function projectScope(env: Bindings, userId: number, projectId: number): Promise<number> {
  if (!grantsLive(env)) return userId;
  const row = await env.DB
    .prepare(
      `SELECT p.user_id FROM projects p
         JOIN project_grants g ON g.project_id = p.id
        WHERE p.id = ?1 AND g.user_id = ?2`,
    )
    .bind(projectId, userId)
    .first<{ user_id: number }>();
  return row ? row.user_id : userId;
}

// The same, through one of the project's devices.
export async function deviceScope(env: Bindings, userId: number, deviceId: number): Promise<number> {
  if (!grantsLive(env)) return userId;
  const row = await env.DB
    .prepare(
      `SELECT p.user_id FROM devices d
         JOIN projects p ON p.id = d.project_id
         JOIN project_grants g ON g.project_id = p.id
        WHERE d.id = ?1 AND g.user_id = ?2`,
    )
    .bind(deviceId, userId)
    .first<{ user_id: number }>();
  return row ? row.user_id : userId;
}

// The projects shared with `userId`, marked `granted: true`; none unless
// grants are live.
export async function grantedProjects(env: Bindings, userId: number): Promise<unknown[]> {
  if (!grantsLive(env)) return [];
  const res = await env.DB
    .prepare(
      `SELECT p.id, p.name, p.created_at, p.updated_at, 1 AS granted
         FROM projects p JOIN project_grants g ON g.project_id = p.id
        WHERE g.user_id = ?1 AND p.user_id != ?1
        ORDER BY p.id`,
    )
    .bind(userId)
    .all();
  return res.results.map((r) => ({ ...r, granted: true }));
}
