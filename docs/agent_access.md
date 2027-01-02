<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# Your own agent reads your panels: OAuth and MCP on pyefis-dev (AGCFG1f)

A builder can connect their own AI agent (claude.ai, or any MCP client) to the
configurator and let it read their projects, devices, saved panels and aircraft
profile. We run no model: the agent is the builder's (Bill, 2026-12-23: "it's
bring your own for now"). This is the last stage of AGCFG1 (makerplane-data#416),
built on AGCFG1e's service layer (#469): every tool calls the same functions
`/api` does, as an `oauth` principal.

**DEV only.** It exists on `pyefis-dev.aerocommons.org` and nowhere else.
Exposing it on QA or PROD is a separate ruling of Bill's.

## Connecting

In claude.ai: **Settings, Connectors, Add custom connector**, URL
`https://pyefis-dev.aerocommons.org/mcp`. Any other MCP client takes the same
URL; it must speak Streamable HTTP and OAuth 2.1 with dynamic client
registration.

The client is sent to `/oauth/authorize`. If you are not signed in to
pyefis-dev you sign in there, with Google or a magic link as usual, and come
back to the consent page. It names the client (a self-registered name is
marked unverified), the host its access is sent to (with a warning when that
is your own computer), and what it may do. **Allow** issues the grant; **Deny**
sends the client `access_denied`.

## What an agent can do

One scope, `read`, whatever the client asks for. The tools:

| Tool | What it returns |
|---|---|
| `list_projects` | Your projects (one per aircraft). |
| `list_devices` | One project's devices, with the newest saved version, the active one and the display roles. |
| `get_config` | A device's panel YAML as saved: the newest version (perhaps a draft), or `version`. |
| `get_served_config` | The panel exactly as the device's next pull would receive it: the active version (or `version`), references resolved, the preferences, fixgw, roles and profile blocks added, and a link to draw it in the editor. |
| `get_aircraft_profile` | A project's aircraft profile, the active version or `version`. |
| `list_instruments` | The instrument types this environment's editor offers. |
| `get_schema` | The schema panels are checked against; with `instrument`, one type's options. |
| `validate_config` | The checks a save makes, run on a panel YAML; nothing is stored. |

It cannot save, activate, pair or delete anything. Activation needs a signed-in
person in any case (AGCFG1e, `src/principal.ts`); saving a draft is a later
stage. Every tool is scoped through your user id exactly as `/api` is, so an
agent you connect sees your projects and no one else's.

## How it is built

- `configurator/src/oauth.ts`: the Worker's default export. On DEV, with
  `OAUTH_KV` bound, it is `@cloudflare/workers-oauth-provider`, which owns
  `/.well-known/oauth-authorization-server`,
  `/.well-known/oauth-protected-resource/mcp`, `/oauth/token` and
  `/oauth/register`, checks the bearer token on `/mcp`, and hands every other
  request to the app unchanged. Elsewhere it is the app itself, so those paths
  are the static-asset 404 they always were. The consent page is
  `/oauth/authorize`, also here.
- `configurator/src/mcp.ts`: the MCP endpoint. Streamable HTTP, stateless: one
  JSON-RPC message per POST, one JSON answer (202 for a notification); GET is
  405.
- Grants and tokens are in DEV's KV namespace, bound a second time as
  `OAUTH_KV` (`wrangler.jsonc`), under the provider's `client:`, `grant:` and
  `token:` prefixes. Tokens and secrets are stored only as hashes. An access
  token lasts an hour; a grant 30 days.
- Sign-in comes back to the consent page through a `__Host-mp-return` cookie
  the page sets (`src/session.ts`). Only an `/oauth/authorize?` path is
  honoured, only on DEV; with no cookie every sign-in lands on the dashboard,
  as before.
- Client ID metadata documents (CIMD) are off: they need the
  `global_fetch_strictly_public` compatibility flag, which would apply to QA
  and PROD too. Dynamic registration covers claude.ai.

## Tests and the live check

`configurator/test/agent_access.test.mjs`: every existing route answers the same
status, headers and body through the new default export as through the app
alone, on DEV, QA and PROD, sign-in cookies included; no agent path exists off
DEV; the full connect (registration, sign-in return, consent, Deny, PKCE
exchange); the read tools; and one user's agent refused every read of another
user's project, device and panel.

`configurator/tools/mcp_connect.mjs` makes the same connection against a
deployed DEV, on the bench login (`docs/bench_login.md`), and lists what the
agent sees:

```bash
PYEFIS_DEV_AUTH=... node configurator/tools/mcp_connect.mjs https://pyefis-dev.aerocommons.org
```

## Not in this stage

- Saving a draft and proposing a profile from an agent.
- A page listing the agents you have connected, with Revoke. Until then a grant
  ends when it expires (30 days), or when the client revokes it.
- QA and PROD.
