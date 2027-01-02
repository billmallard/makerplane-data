// SPDX-License-Identifier: AGPL-3.0-or-later
// Shared types for the configurator Worker.

import type { OAuthHelpers } from "@cloudflare/workers-oauth-provider";

export interface Bindings {
  DB: D1Database;
  KV: KVNamespace;
  CONFIGS: R2Bucket;
  ASSETS: Fetcher;
  SESSION_SECRET: string;
  GOOGLE_CLIENT_ID: string;
  GOOGLE_CLIENT_SECRET: string;
  APP_URL: string;
  // Environment name (docs/environments.md). Unset/"prod" -> bare R2 prefixes,
  // so an un-migrated prod deploy is byte-identical to today. dev/qa isolate by
  // prefix. Non-secret var, set per-env in wrangler.jsonc.
  ENV?: "dev" | "qa" | "prod";
  // The bench login's secret (bench_auth.ts). A `wrangler secret` on dev only;
  // never set on qa or prod.
  DEV_AUTH?: string;
  MAIL_API_KEY?: string;
  MAIL_FROM?: string;
  // A builder's own agent (AGCFG1f, oauth.ts): the OAuth grants and tokens
  // workers-oauth-provider keeps. Bound on dev only, to DEV's KV namespace;
  // without it /mcp and the OAuth endpoints do not exist. OAUTH_PROVIDER is
  // the provider's helpers, which it sets for the requests it hands on.
  OAUTH_KV?: KVNamespace;
  OAUTH_PROVIDER?: OAuthHelpers;
}

// Who is calling (AGCFG1e): a signed-in person (the session cookie) or a
// builder's own agent (an OAuth grant, AGCFG1f). requireUser sets one for
// every /api request; the services in configs.ts and profiles.ts take it and
// make every ownership and right check there, so /api and /mcp share them.
// `scopes`: "read" (get, validate) and "draft" (save a version). Activation
// is not a scope: it belongs to kind "session" alone (CAP-1007).
export interface Principal {
  userId: number;
  kind: "session" | "oauth";
  scopes: readonly string[];
}

export interface Variables {
  userId: number;
  principal: Principal;
}

// A service's refusal: the status and the JSON body a route answers with.
export interface Refusal {
  ok: false;
  status: 400 | 403 | 404 | 413 | 422 | 503;
  body: Record<string, unknown>;
}

export type Env = { Bindings: Bindings; Variables: Variables };

export interface User {
  id: number;
  email: string;
  name: string | null;
}
