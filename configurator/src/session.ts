// SPDX-License-Identifier: AGPL-3.0-or-later
// Stateless signed-cookie sessions: the cookie is `<payload>.<hmac>` where
// payload is base64url(JSON {uid, exp}). No server-side session store needed.

import type { Context, Next } from "hono";
import { getCookie, setCookie, deleteCookie } from "hono/cookie";

import { b64urlFromString, hmacSign, hmacVerify, stringFromB64url } from "./crypto";
import type { Env, Principal } from "./types";

const COOKIE = "sid";
const TTL_SECONDS = 60 * 60 * 24 * 30; // 30 days

// `ttlSeconds` is shorter only for the bench login (bench_auth.ts).
export async function startSession(
  c: Context<Env>, userId: number, ttlSeconds: number = TTL_SECONDS,
): Promise<void> {
  const exp = Math.floor(Date.now() / 1000) + ttlSeconds;
  const payload = b64urlFromString(JSON.stringify({ uid: userId, exp }));
  const sig = await hmacSign(c.env.SESSION_SECRET, payload);
  setCookie(c, COOKIE, `${payload}.${sig}`, {
    httpOnly: true,
    secure: true,
    sameSite: "Lax",
    path: "/",
    maxAge: ttlSeconds,
  });
}

export function endSession(c: Context<Env>): void {
  deleteCookie(c, COOKIE, { path: "/" });
}

export async function currentUserId(c: Context<Env>): Promise<number | null> {
  const raw = getCookie(c, COOKIE);
  if (!raw) return null;
  const dot = raw.lastIndexOf(".");
  if (dot < 0) return null;
  const payload = raw.slice(0, dot);
  const sig = raw.slice(dot + 1);
  if (!(await hmacVerify(c.env.SESSION_SECRET, payload, sig))) return null;
  try {
    const data = JSON.parse(stringFromB64url(payload)) as { uid: number; exp: number };
    if (!data.exp || data.exp < Math.floor(Date.now() / 1000)) return null;
    return data.uid;
  } catch {
    return null;
  }
}

// Where a sign-in lands. An agent's sign-in page (oauth.ts, DEV only) sets a
// `__Host-` cookie naming its /oauth/authorize URL, so the Google callback and
// the magic link come back to the consent page instead of the dashboard. Only
// that path is honoured, and only on DEV; with no cookie (every sign-in
// before AGCFG1f) it is APP_URL, as it always was.
const RETURN_COOKIE = "mp-return";
const RETURN_SECONDS = 15 * 60;
export const AUTHORIZE_PATH = "/oauth/authorize";
// The consent page's path and its query, in printable ASCII only.
const RETURN_RE = new RegExp(`^${AUTHORIZE_PATH}\\?[\\x21-\\x7e]*$`);

export function setSignInReturn(c: Context<Env>, path: string): void {
  setCookie(c, RETURN_COOKIE, path, {
    httpOnly: true, secure: true, sameSite: "Lax", path: "/", maxAge: RETURN_SECONDS, prefix: "host",
  });
}

export function takeSignInReturn(c: Context<Env>): string {
  if (c.env.ENV !== "dev") return c.env.APP_URL;
  const path = getCookie(c, RETURN_COOKIE, "host");
  if (!path) return c.env.APP_URL;
  deleteCookie(c, RETURN_COOKIE, { path: "/", secure: true, prefix: "host" });
  return RETURN_RE.test(path) ? `${c.env.APP_URL}${path}` : c.env.APP_URL;
}

// A signed-in person: every scope, and (by its kind) the right to activate.
export const sessionPrincipal = (userId: number): Principal =>
  ({ userId, kind: "session", scopes: ["read", "draft"] });

// Hono middleware: 401s unauthenticated requests, otherwise stashes userId
// and the session's principal (AGCFG1e).
export async function requireUser(c: Context<Env>, next: Next): Promise<Response | void> {
  const uid = await currentUserId(c);
  if (uid === null) return c.json({ error: "unauthorized" }, 401);
  c.set("userId", uid);
  c.set("principal", sessionPrincipal(uid));
  await next();
}
