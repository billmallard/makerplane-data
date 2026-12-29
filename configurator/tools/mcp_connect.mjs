#!/usr/bin/env node
// SPDX-License-Identifier: AGPL-3.0-or-later
// Connect to a deployed configurator's /mcp the way a builder's agent does
// (AGCFG1f, docs/agent_access.md) and read with it: dynamic registration, the
// consent page on a bench session, Allow, the PKCE code exchange, then
// initialize, tools/list and list_projects. It prints each step's status, and
// the projects the agent sees. DEV only, because the bench login is.
//
//   PYEFIS_DEV_AUTH=... node tools/mcp_connect.mjs [https://pyefis-dev.aerocommons.org]
//
// It never prints a token or the secret.

import { createHash, randomBytes } from "node:crypto";

const BASE = (process.argv[2] || "https://pyefis-dev.aerocommons.org").replace(/\/$/, "");
const SECRET = process.env.PYEFIS_DEV_AUTH;
if (!SECRET) { console.error("set PYEFIS_DEV_AUTH (the dev Worker's DEV_AUTH)"); process.exit(2); }
const REDIRECT = "http://127.0.0.1:9/callback";

const step = (name, res) => console.log(`${String(res.status).padEnd(4)} ${name}`);
const cookiesOf = (res) => res.headers.getSetCookie().map((c) => c.split(";")[0]);
function need(ok, message) { if (!ok) { console.error(`FAILED: ${message}`); process.exit(1); } }

// 1. What an agent sees first: a 401 naming the resource metadata.
let res = await fetch(`${BASE}/mcp`, { method: "POST", headers: { "content-type": "application/json" },
  body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "initialize" }) });
step("POST /mcp without a token", res);
need(res.status === 401 && /resource_metadata=/.test(res.headers.get("www-authenticate") || ""), "no Bearer challenge");
const meta = await (await fetch(`${BASE}/.well-known/oauth-authorization-server`)).json();
console.log(`     authorization server: ${meta.authorization_endpoint}, scopes ${JSON.stringify(meta.scopes_supported)}`);

// 2. Register, as claude.ai does.
res = await fetch(meta.registration_endpoint, { method: "POST", headers: { "content-type": "application/json" },
  body: JSON.stringify({ client_name: "mcp_connect.mjs", redirect_uris: [REDIRECT], token_endpoint_auth_method: "none",
    grant_types: ["authorization_code", "refresh_token"], response_types: ["code"] }) });
step("register a client", res);
const { client_id } = await res.json();
need(client_id, "no client_id");

// 3. The person's session: here the bench agent's (docs/bench_login.md).
res = await fetch(`${BASE}/auth/bench/session`, { method: "POST", headers: { authorization: `Bearer ${SECRET}` } });
step("bench session", res);
need(res.ok, "bench login refused");
const sid = cookiesOf(res).find((c) => c.startsWith("sid="));

// 4. Consent: the page, then Allow.
const verifier = randomBytes(32).toString("base64url");
const challenge = createHash("sha256").update(verifier).digest("base64url");
const authorize = `${meta.authorization_endpoint}?${new URLSearchParams({ response_type: "code", client_id,
  redirect_uri: REDIRECT, scope: "read", state: "mcp-connect", code_challenge: challenge,
  code_challenge_method: "S256", resource: `${BASE}/mcp` })}`;
res = await fetch(authorize, { headers: { cookie: sid }, redirect: "manual" });
step("consent page", res);
const html = await res.text();
const handle = /name="handle" value="([^"]+)"/.exec(html)?.[1];
need(handle, "no consent form on the page");
res = await fetch(meta.authorization_endpoint, { method: "POST", redirect: "manual",
  headers: { cookie: [sid, ...cookiesOf(res)].join("; "), "content-type": "application/x-www-form-urlencoded" },
  body: new URLSearchParams({ handle, decision: "approve" }) });
step("Allow", res);
const code = new URL(res.headers.get("location") || "http://x/").searchParams.get("code");
need(code, "no code in the redirect");

// 5. The code for a token.
res = await fetch(meta.token_endpoint, { method: "POST", headers: { "content-type": "application/x-www-form-urlencoded" },
  body: new URLSearchParams({ grant_type: "authorization_code", code, redirect_uri: REDIRECT, client_id,
    code_verifier: verifier, resource: `${BASE}/mcp` }) });
step("token exchange", res);
const tokens = await res.json();
need(tokens.access_token, "no access token");
console.log(`     scope ${tokens.scope}, expires in ${tokens.expires_in} s`);

// 6. Read.
let id = 0;
async function rpc(method, params) {
  const r = await fetch(`${BASE}/mcp`, { method: "POST", headers: { authorization: `Bearer ${tokens.access_token}`,
    "content-type": "application/json", accept: "application/json, text/event-stream" },
    body: JSON.stringify({ jsonrpc: "2.0", id: ++id, method, ...(params ? { params } : {}) }) });
  step(`mcp ${method}${params?.name ? ` ${params.name}` : ""}`, r);
  return (await r.json()).result;
}
const init = await rpc("initialize", { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "mcp_connect", version: "1" } });
console.log(`     ${init.serverInfo.name} ${init.serverInfo.version}, protocol ${init.protocolVersion}`);
const { tools } = await rpc("tools/list");
console.log(`     tools: ${tools.map((t) => t.name).join(", ")}`);
const listed = await rpc("tools/call", { name: "list_projects", arguments: {} });
const { projects } = JSON.parse(listed.content[0].text);
console.log(`     projects: ${projects.map((p) => `${p.id} ${p.name}`).join("; ") || "(none)"}`);
need(!listed.isError, "list_projects failed");
