// SPDX-License-Identifier: AGPL-3.0-or-later
// A builder's own agent signs in (AGCFG1f, makerplane-data#470), on DEV only.
//
// withAgentAccess(app) is the Worker's default export. On DEV, with OAUTH_KV
// bound, it is workers-oauth-provider: it owns the OAuth endpoints and the
// discovery documents, checks the bearer token on /mcp (mcp.ts), and hands
// every other request to the app unchanged. Anywhere else (QA, PROD, a DEV
// without OAUTH_KV) it is the app itself, so none of those paths exist there.
//
// The consent page at /oauth/authorize is ours: the person signs in with the
// session they already use (Google or a magic link; session.ts brings them
// back here), sees which client is asking and where its tokens go, and allows
// or denies. A grant is for the `read` scope alone, whatever the client asked:
// an agent may read, and with AGCFG1e's rules it could at most save a draft,
// which this stage does not offer. The grant names the person's user id and
// nothing else; /mcp builds an "oauth" principal from it.

import { Hono } from "hono";
import OAuthProvider, { AuthorizationError, CimdFetchError } from "@cloudflare/workers-oauth-provider";
import type { ConsentDescription } from "@cloudflare/workers-oauth-provider";

import { getUser } from "./db";
import { mcpFetch } from "./mcp";
import { AUTHORIZE_PATH, currentUserId, setSignInReturn } from "./session";
import type { Env } from "./types";

type Bindings = Env["Bindings"];

export const MCP_PATH = "/mcp";
export const TOKEN_PATH = "/oauth/token";
export const REGISTER_PATH = "/oauth/register";
export const SCOPES = ["read"];

// What the grant stores and /mcp receives as ctx.props.
interface GrantProps { userId: number }

const escape = (v: string) => v.replace(/[&<>"']/g, (ch) => `&#${ch.charCodeAt(0)};`);

const page = (title: string, body: string, status = 200, headers = new Headers()) => {
  headers.set("content-type", "text/html; charset=utf-8");
  headers.set("cache-control", "no-store");
  // The consent page's own headers (beginConsent) already forbid framing.
  if (!headers.has("content-security-policy")) headers.set("content-security-policy", "frame-ancestors 'none'");
  return new Response(`<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>${escape(title)}</title>
<style>body{font:16px/1.45 system-ui,sans-serif;max-width:34rem;margin:3rem auto;padding:0 1rem;color:#1b1f24}
.box{border:1px solid #d0d7de;border-radius:8px;padding:1rem 1.25rem}.warn{color:#9a3412}
button,.btn{font:inherit;padding:.45rem 1rem;border-radius:6px;border:1px solid #8c959f;background:#f6f8fa;cursor:pointer;text-decoration:none;color:inherit;display:inline-block}
.muted{color:#57606a}.primary{background:#1f6feb;border-color:#1f6feb;color:#fff}input[type=email]{font:inherit;padding:.4rem;width:16rem}</style>
</head><body>${body}</body></html>`, { status, headers });
};

const errorPage = (message: string, status = 400) =>
  page("Cannot connect", `<h1>Cannot connect this app</h1><p>${escape(message)}</p>`, status);

function whoIsAsking(d: ConsentDescription): string {
  const origin = d.clientDomain
    ? `It is published by <strong>${escape(d.clientDomain)}</strong>.`
    : "It registered itself, so its name is not verified.";
  const local = d.redirectIsLoopback
    ? `<p class="warn"><strong>Access goes to an app on your own computer.</strong> Continue only if you just started connecting from it.</p>`
    : "";
  return `<p><strong>${escape(d.clientName)}</strong> wants to read your pyEfis Configurator account. ${origin}
Access will be sent to <strong>${escape(d.redirectHost)}</strong>.</p>${local}`;
}

const WHAT_IT_CAN = `<p>It will be able to <strong>read</strong> your projects, devices, saved panels and aircraft profiles,
and check a panel against the schema. It cannot save, activate, pair or delete anything.</p>`;

// GET: sign in first if need be, then the consent page. POST: Allow or Deny.
const authorize = new Hono<Env>();

authorize.get(AUTHORIZE_PATH, async (c) => {
  const oauth = c.env.OAUTH_PROVIDER!;
  try {
    const request = await oauth.parseAuthRequest(c.req.raw);
    const details = await oauth.describeConsent(request);
    const uid = await currentUserId(c);
    if (uid === null) {
      const url = new URL(c.req.url);
      setSignInReturn(c, url.pathname + url.search);
      return page("Sign in to connect", `<h1>Sign in to connect an app</h1><div class="box">${whoIsAsking(details)}
<p>Sign in to pyEfis Configurator (DEV) first. You will come back here to allow or deny it.</p>
<p><a class="btn primary" href="/auth/google/start">Sign in with Google</a></p>
<form id="m"><p>Or get a sign-in link by email:<br><input type="email" name="email" required placeholder="you@example.com"> <button>Send link</button></p></form>
<p id="sent" hidden>Check your email and open the link in this browser.</p></div>
<script>document.getElementById("m").onsubmit=async(e)=>{e.preventDefault();
await fetch("/auth/email/request",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({email:e.target.email.value})});
document.getElementById("sent").hidden=false;};</script>`, 200, new Headers(c.res.headers));
    }
    const user = await getUser(c.env.DB, uid);
    const consent = await oauth.beginConsent(request);
    return page("Allow access?", `<h1>Allow access?</h1><div class="box">${whoIsAsking(details)}${WHAT_IT_CAN}
<p class="muted">Signed in as ${escape(user?.email ?? `user ${uid}`)}.</p>
<form method="post"><input type="hidden" name="handle" value="${escape(consent.handle)}">
<button class="primary" name="decision" value="approve">Allow</button> <button name="decision" value="deny">Deny</button></form></div>`,
    200, consent.headers);
  } catch (e) {
    return authorizeError(e);
  }
});

authorize.post(AUTHORIZE_PATH, async (c) => {
  const oauth = c.env.OAUTH_PROVIDER!;
  const uid = await currentUserId(c);
  if (uid === null) return errorPage("You are no longer signed in. Start connecting again from your app.", 401);
  try {
    const form = await c.req.raw.formData();
    const handle = String(form.get("handle") ?? "");
    if (form.get("decision") !== "approve") {
      const denied = await oauth.denyConsent(c.req.raw, handle);
      return new Response(null, { status: 302, headers: denied.headers });
    }
    const approved = await oauth.approveConsent(c.req.raw, handle, { scope: SCOPES });
    const props: GrantProps = { userId: uid };
    const { redirectTo } = await oauth.completeAuthorization({
      request: approved.request, userId: String(uid), metadata: {}, scope: SCOPES, props,
    });
    approved.headers.set("location", redirectTo);
    return new Response(null, { status: 302, headers: approved.headers });
  } catch (e) {
    return authorizeError(e);
  }
});

// The provider's rules for an error: redirect to the client only once it and
// its redirect URI are validated, otherwise say so here.
function authorizeError(e: unknown): Response {
  if (e instanceof AuthorizationError && e.redirectTo) return Response.redirect(e.redirectTo, 302);
  if (e instanceof AuthorizationError) return errorPage(e.description || "The request is not valid.");
  if (e instanceof CimdFetchError) return errorPage("This app could not be verified.");
  throw e;
}

// One provider per origin (APP_URL), built on first use.
const providers = new Map<string, OAuthProvider<Bindings>>();

function providerFor(env: Bindings, app: { fetch: Hono<Env>["fetch"] }): OAuthProvider<Bindings> {
  let p = providers.get(env.APP_URL);
  if (p) return p;
  p = new OAuthProvider<Bindings>({
    apiRoute: MCP_PATH,
    apiHandler: {
      fetch: (request: Request, env: Bindings, ctx: ExecutionContext & { props: GrantProps; auth?: { scope: string[] } }) =>
        mcpFetch(request, env, {
          userId: Number(ctx.props.userId), kind: "oauth",
          scopes: (ctx.auth?.scope ?? []).filter((s) => SCOPES.includes(s)),
        }),
    } as never,
    defaultHandler: {
      fetch: (request: Request, env: Bindings, ctx: ExecutionContext) =>
        new URL(request.url).pathname === AUTHORIZE_PATH
          ? authorize.fetch(request, env, ctx)
          : app.fetch(request, env, ctx),
    } as never,
    authorizeEndpoint: AUTHORIZE_PATH,
    tokenEndpoint: TOKEN_PATH,
    clientRegistrationEndpoint: REGISTER_PATH,
    scopesSupported: SCOPES,
    requiredScopes: SCOPES,
    resourceMetadata: {
      resource: `${env.APP_URL}${MCP_PATH}`,
      authorization_servers: [env.APP_URL],
      bearer_methods_supported: ["header"],
      resource_name: "pyEfis Configurator (DEV)",
    },
  });
  providers.set(env.APP_URL, p);
  return p;
}

// Agents sign in on DEV only (QA and PROD are a separate ruling of Bill's).
export const agentAccessOn = (env: Bindings) => env.ENV === "dev" && !!env.OAUTH_KV;

export function withAgentAccess(app: Hono<Env>) {
  return {
    fetch(request: Request, env: Bindings, ctx: ExecutionContext): Response | Promise<Response> {
      return agentAccessOn(env) ? providerFor(env, app).fetch(request, env, ctx) : app.fetch(request, env, ctx);
    },
  };
}

