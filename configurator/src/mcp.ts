// SPDX-License-Identifier: AGPL-3.0-or-later
// /mcp (AGCFG1f, makerplane-data#470): a builder's own agent reads their
// projects, devices, panels and aircraft profiles over the Model Context
// Protocol. oauth.ts puts it behind workers-oauth-provider on DEV only and
// hands it the grant's user; every tool goes through the AGCFG1e services
// (configs.ts, profiles.ts) or the same user_id-scoped queries /api makes, with
// an "oauth" principal holding the grant's scopes. Read tools only: nothing
// here saves, activates, pairs or deletes.
//
// Transport: MCP's Streamable HTTP, stateless. Each POST carries one JSON-RPC
// message and is answered with one JSON body (or 202 for a notification); no
// session id, no server-sent stream, so GET and DELETE are 405.

import yaml from "js-yaml";

import { getProject, listDevices, listProjects, projectDeviceRoles } from "./db";
import { composeServed, getConfig, validateConfig } from "./configs";
import { effectiveRoles } from "./device_roles";
import { editorSchema } from "./editor_schema";
import { needScope } from "./principal";
import { getProfile, getProfileVersion } from "./profiles";
import type { ConfigPick } from "./db";
import type { Env, Principal, Refusal } from "./types";

type Bindings = Env["Bindings"];

// Newest first. A client asking for one of these gets it back; any other gets
// the first, and decides for itself whether it can speak it.
export const PROTOCOL_VERSIONS = ["2025-11-25", "2025-06-18", "2025-03-26"];

const SERVER_INFO = { name: "pyefis-configurator", title: "pyEfis Configurator", version: "0.1.0" };

const INSTRUCTIONS = "Reads the signed-in builder's pyEfis projects (aircraft), their devices "
  + "(displays), each device's saved panel configs, the aircraft profile, and the instrument "
  + "schema. Read only: a person saves and activates panels in the editor.";

// --- tool results --------------------------------------------------------------

type Content = { type: "text"; text: string };
type ToolResult = { content: Content[]; isError?: boolean };

const text = (...parts: string[]): ToolResult => ({ content: parts.map((t) => ({ type: "text", text: t })) });
const json = (value: unknown): ToolResult => text(JSON.stringify(value, null, 2));
const failed = (message: string): ToolResult => ({ ...text(message), isError: true });
const refused = (r: Refusal): ToolResult => failed(JSON.stringify(r.body));

// A tool argument that must be a positive integer: the value, undefined when
// it is absent and optional, or the message refusing it.
function positiveInt(args: Record<string, unknown>, name: string, optional = false): number | undefined | string {
  const v = args[name];
  if (v === undefined && optional) return undefined;
  return Number.isInteger(v) && (v as number) > 0 ? (v as number) : `${name} must be a positive integer`;
}

// --- the tools -----------------------------------------------------------------

const id = (description: string) => ({ type: "integer", minimum: 1, description });
const READ = { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false };

interface Tool {
  name: string;
  title: string;
  description: string;
  inputSchema: Record<string, unknown>;
  call: (env: Bindings, p: Principal, args: Record<string, unknown>) => Promise<ToolResult>;
}

const object = (properties: Record<string, unknown> = {}, required: string[] = []) =>
  ({ type: "object", properties, required, additionalProperties: false });

export const TOOLS: Tool[] = [
  {
    name: "list_projects",
    title: "List projects",
    description: "The builder's projects. A project is one aircraft: its devices and its aircraft profile.",
    inputSchema: object(),
    async call(env, p) {
      const r = needScope(p, "read");
      if (r) return refused(r);
      return json({ projects: await listProjects(env.DB, p.userId) });
    },
  },
  {
    name: "list_devices",
    title: "List a project's devices",
    description: "The devices (displays) of one project, each with its newest saved panel version "
      + "(latest_version), the version it is served (active_version) and its display roles.",
    inputSchema: object({ project_id: id("A project id from list_projects") }, ["project_id"]),
    async call(env, p, args) {
      const r = needScope(p, "read");
      if (r) return refused(r);
      const projectId = positiveInt(args, "project_id");
      if (typeof projectId !== "number") return failed(String(projectId));
      const project = await getProject(env.DB, p.userId, projectId);
      if (!project) return failed(JSON.stringify({ error: "not found" }));
      const devices = (await listDevices(env.DB, p.userId, projectId)) as Record<string, unknown>[];
      const roles = effectiveRoles(await projectDeviceRoles(env.DB, projectId));
      return json({ project, devices: devices.map((d) => ({ ...d, roles: roles.get(Number(d["id"])) })) });
    },
  },
  {
    name: "get_config",
    title: "Get a saved panel config",
    description: "A device's panel config (pyEfis screen YAML) as it was saved: the newest version "
      + "by default (what the editor opens, perhaps a draft), or `version`.",
    inputSchema: object({
      device_id: id("A device id from list_devices"),
      version: id("A saved version; the newest when omitted"),
    }, ["device_id"]),
    call: (env, p, args) => savedConfig(env, p, args, "newest"),
  },
  {
    name: "get_served_config",
    title: "Preview a served panel config",
    description: "A device's panel config exactly as the device's next pull would receive it: the "
      + "active version by default (or `version`, a draft composed the same way), with aircraft "
      + "references resolved against the active profile and the preferences, fixgw, roles and "
      + "profile blocks added. Includes a link to draw it in the editor.",
    inputSchema: object({
      device_id: id("A device id from list_devices"),
      version: id("A saved version; the active one when omitted"),
    }, ["device_id"]),
    call: (env, p, args) => savedConfig(env, p, args, "active", true),
  },
  {
    name: "get_aircraft_profile",
    title: "Get the aircraft profile",
    description: "A project's aircraft parameter profile (speeds, limits, tanks, units): the active "
      + "version by default, or any saved `version`.",
    inputSchema: object({
      project_id: id("A project id from list_projects"),
      version: id("A saved version; the active one when omitted"),
    }, ["project_id"]),
    async call(env, p, args) {
      const projectId = positiveInt(args, "project_id");
      if (typeof projectId !== "number") return failed(String(projectId));
      const version = positiveInt(args, "version", true);
      if (typeof version === "string") return failed(version);
      const got = version === undefined
        ? await getProfile(env, p, projectId)
        : await getProfileVersion(env, p, projectId, version);
      if (!got.ok) return refused(got);
      return json(got.profile ?? { profile: null });
    },
  },
  {
    name: "list_instruments",
    title: "List instrument types",
    description: "Every instrument type this environment's editor offers, with its label and "
      + "category. get_schema with `instrument` gives one type's options.",
    inputSchema: object(),
    async call(env, p) {
      const r = needScope(p, "read");
      if (r) return refused(r);
      const schema = await editorSchema(env);
      if (!schema) return failed("the editor schema is not available now; try again");
      const all = schema.instruments as Record<string, { label?: string; category?: string; hidden?: boolean }>;
      return json({ instruments: Object.entries(all).filter(([, s]) => !s.hidden)
        .map(([type, s]) => ({ type, label: s.label, category: s.category })) });
    },
  },
  {
    name: "get_schema",
    title: "Get the panel schema",
    description: "The schema panel configs are checked against (pyEfis's schema.json). Without "
      + "`instrument`: the grid, layout fields, common options, actions and the instrument type "
      + "names. With `instrument`: that type's options, defaults and data keys.",
    inputSchema: object({ instrument: { type: "string", description: "An instrument type from list_instruments" } }),
    async call(env, p, args) {
      const r = needScope(p, "read");
      if (r) return refused(r);
      const schema = await editorSchema(env);
      if (!schema) return failed("the editor schema is not available now; try again");
      const all = schema.instruments as Record<string, unknown>;
      if (args.instrument === undefined) {
        const { instruments: _instruments, ...rest } = schema as Record<string, unknown>;
        return json({ ...rest, instrument_types: Object.keys(all) });
      }
      const type = String(args.instrument);
      if (!Object.prototype.hasOwnProperty.call(all, type)) return failed(`unknown instrument type: ${type}`);
      return json({ type, ...(all[type] as Record<string, unknown>) });
    },
  },
  {
    name: "validate_config",
    title: "Validate a panel config",
    description: "Run the checks a save makes (the editor's own panel rules against this "
      + "environment's schema, and any described-instrument files) on a panel YAML. Nothing is "
      + "stored. Answers ok, or the structured errors a save would be refused with.",
    inputSchema: object({
      yaml: { type: "string", description: "A pyEfis screen config (YAML text)" },
      instruments: { type: "object", additionalProperties: { type: "string" },
        description: "Optional: {type: description file} for each user.* type the panel uses" },
    }, ["yaml"]),
    async call(env, p, args) {
      const got = await validateConfig(env, p, args.yaml, args.instruments);
      return got.ok ? json({ ok: true }) : refused(got);
    },
  },
];

// get_config and get_served_config: the caller's device, the version picked,
// and its YAML, saved or composed for the pull.
async function savedConfig(
  env: Bindings, p: Principal, args: Record<string, unknown>, dflt: ConfigPick, served = false,
): Promise<ToolResult> {
  const deviceId = positiveInt(args, "device_id");
  if (typeof deviceId !== "number") return failed(String(deviceId));
  const version = positiveInt(args, "version", true);
  if (typeof version === "string") return failed(version);
  const got = await getConfig(env, p, deviceId, version ?? dflt);
  if (!got.ok) return refused(got);
  const { device, cfg } = got;
  if (!cfg) return failed(JSON.stringify({ error: "no config" }));
  const body = served
    ? (await composeServed(env, Number(device["id"]), Number(device["project_id"]), cfg))?.body
    : await (await env.CONFIGS.get(String(cfg.yaml_r2_key)))?.text();
  if (body === undefined) return failed(JSON.stringify({ error: "blob missing" }));
  const state = cfg.active_version === cfg.version ? "active (the device is served it)"
    : cfg.active_version == null ? "a draft (no version is active)"
      : `a draft (the device is served v${cfg.active_version})`;
  const head = {
    device_id: device["id"], device: device["name"], version: cfg.version,
    active_version: cfg.active_version, state,
    ...(served ? { editor: `${env.APP_URL}/editor?device=${device["id"]}` } : {}),
  };
  return text(yaml.dump(head, { lineWidth: -1 }).trimEnd(), body);
}

// --- JSON-RPC ------------------------------------------------------------------

interface RpcMessage { jsonrpc?: unknown; id?: unknown; method?: unknown; params?: unknown }

const rpcResult = (id: unknown, result: unknown) => ({ jsonrpc: "2.0", id, result });
const rpcError = (id: unknown, code: number, message: string) => ({ jsonrpc: "2.0", id, error: { code, message } });

// One JSON-RPC message from `p`'s agent: the response, or null for a
// notification (which gets none).
export async function handleRpc(env: Bindings, p: Principal, msg: RpcMessage): Promise<object | null> {
  const isRequest = msg && typeof msg === "object" && "id" in msg && msg.id !== null;
  if (!msg || typeof msg !== "object" || msg.jsonrpc !== "2.0" || typeof msg.method !== "string")
    return rpcError(isRequest ? msg.id : null, -32600, "invalid request");
  if (!isRequest) return null;
  const params = (msg.params && typeof msg.params === "object" ? msg.params : {}) as Record<string, unknown>;
  switch (msg.method) {
    case "initialize": {
      const asked = String(params.protocolVersion ?? "");
      return rpcResult(msg.id, {
        protocolVersion: PROTOCOL_VERSIONS.includes(asked) ? asked : PROTOCOL_VERSIONS[0],
        capabilities: { tools: { listChanged: false } },
        serverInfo: SERVER_INFO,
        instructions: INSTRUCTIONS,
      });
    }
    case "ping":
      return rpcResult(msg.id, {});
    case "tools/list":
      return rpcResult(msg.id, { tools: TOOLS.map(({ call: _call, ...t }) => ({ ...t, annotations: READ })) });
    case "tools/call": {
      const tool = TOOLS.find((t) => t.name === params.name);
      if (!tool) return rpcError(msg.id, -32602, `unknown tool: ${String(params.name)}`);
      const args = (params.arguments && typeof params.arguments === "object" ? params.arguments : {}) as Record<string, unknown>;
      return rpcResult(msg.id, await tool.call(env, p, args));
    }
    default:
      return rpcError(msg.id, -32601, `method not found: ${msg.method}`);
  }
}

// The Streamable HTTP endpoint, for a request the provider has already
// authenticated as `p`.
export async function mcpFetch(request: Request, env: Bindings, p: Principal): Promise<Response> {
  if (request.method !== "POST")
    return new Response(null, { status: 405, headers: { allow: "POST" } });
  let msg: unknown;
  try { msg = await request.json(); } catch {
    return Response.json(rpcError(null, -32700, "parse error"), { status: 400 });
  }
  if (Array.isArray(msg))
    return Response.json(rpcError(null, -32600, "batches are not supported"), { status: 400 });
  const out = await handleRpc(env, p, msg as RpcMessage);
  if (out === null) return new Response(null, { status: 202 });
  return Response.json(out);
}
