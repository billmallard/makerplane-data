// SPDX-License-Identifier: AGPL-3.0-or-later
// Run the real Worker (src/index.ts) under node:test. esbuild (wrangler's own
// bundler, a devDependency) bundles it as wrangler would, and the bindings
// are stand-ins: D1 is node:sqlite with the repo's migrations applied, KV and
// R2 are maps, ASSETS answers 404. Enough for the /auth and /api routes.

import { readdirSync, readFileSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { DatabaseSync } from "node:sqlite";
import { createHmac } from "node:crypto";
import esbuild from "esbuild";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..", "..");

export async function loadWorker() {
  return (await loadModule("src/index.ts")).default;
}

// Any module of the Worker (a path from configurator/), bundled the same way,
// for a test that calls its exports directly.
export async function loadModule(path) {
  const out = await esbuild.build({
    entryPoints: [join(ROOT, path)],
    bundle: true, format: "esm", platform: "neutral", write: false,
    mainFields: ["module", "main"], conditions: ["worker", "import"],
    loader: { ".json": "json" }, logLevel: "error",
    alias: { "cloudflare:workers": join(ROOT, "test", "support", "cloudflare_workers.mjs") },
  });
  const file = join(mkdtempSync(join(tmpdir(), "worker-")), "index.mjs");
  writeFileSync(file, out.outputFiles[0].text);
  return import(pathToFileURL(file).href);
}

// D1's prepare/bind/first/all/run/batch over one in-memory SQLite database.
class Statement {
  constructor(db, sql, args = []) { this.db = db; this.sql = sql; this.args = args; }
  bind(...args) { return new Statement(this.db, this.sql, args); }
  async first(col) {
    const row = this.db.prepare(this.sql).get(...this.args);
    if (!row) return null;
    return col ? row[col] : { ...row };
  }
  async all() {
    return { results: this.db.prepare(this.sql).all(...this.args).map((r) => ({ ...r })) };
  }
  async run() {
    const info = this.db.prepare(this.sql).run(...this.args);
    return { meta: { changes: Number(info.changes), last_row_id: Number(info.lastInsertRowid) } };
  }
}

export function fakeD1() {
  const db = new DatabaseSync(":memory:");
  const dir = join(ROOT, "migrations");
  for (const f of readdirSync(dir).filter((n) => n.endsWith(".sql")).sort())
    db.exec(readFileSync(join(dir, f), "utf8"));
  return {
    sqlite: db,
    prepare: (sql) => new Statement(db, sql),
    async batch(stmts) {
      db.exec("BEGIN");
      try {
        const out = [];
        for (const s of stmts) out.push(await s.run());
        db.exec("COMMIT");
        return out;
      } catch (e) { db.exec("ROLLBACK"); throw e; }
    },
  };
}

// KV's get/put/delete/list over a map, with the `json` read, key metadata
// and expiry that workers-oauth-provider uses (oauth.ts, AGCFG1f).
export function fakeKV() {
  const m = new Map();
  const live = (k) => {
    const e = m.get(k);
    if (e && e.expiration && e.expiration <= Date.now() / 1000) { m.delete(k); return null; }
    return e || null;
  };
  return {
    entries: m,
    async get(k, opts) {
      const e = live(k);
      if (!e) return null;
      return (opts === "json" || opts?.type === "json") ? JSON.parse(e.value) : e.value;
    },
    async put(k, v, opts = {}) {
      const expiration = opts.expiration ?? (opts.expirationTtl ? Math.floor(Date.now() / 1000) + opts.expirationTtl : undefined);
      m.set(k, { value: String(v), metadata: opts.metadata, expiration });
    },
    async delete(k) { m.delete(k); },
    async list({ prefix = "", limit = 1000, cursor } = {}) {
      const names = [...m.keys()].filter((k) => k.startsWith(prefix) && live(k)).sort();
      const start = cursor ? Number(cursor) : 0;
      const page = names.slice(start, start + limit);
      const done = start + limit >= names.length;
      return {
        keys: page.map((name) => ({ name, metadata: m.get(name).metadata, expiration: m.get(name).expiration })),
        list_complete: done, ...(done ? {} : { cursor: String(start + limit) }),
      };
    },
  };
}

function fakeR2() {
  const m = new Map();
  return {
    objects: m,
    async get(k) {
      if (!m.has(k)) return null;
      const text = m.get(k);
      return { text: async () => text, body: text, httpMetadata: {} };
    },
    async put(k, v) { m.set(k, String(v)); },
  };
}

// Bindings for one environment. `vars` overrides ENV, DEV_AUTH and the rest.
// OAUTH_KV is KV, as wrangler.jsonc binds DEV's one namespace under both
// names; it only takes effect where ENV is "dev" (oauth.ts).
export function bindings(vars = {}) {
  const kv = fakeKV();
  return {
    DB: fakeD1(), KV: kv, OAUTH_KV: kv, CONFIGS: fakeR2(),
    ASSETS: { fetch: async () => new Response("not found", { status: 404 }) },
    SESSION_SECRET: "test-session-secret",
    GOOGLE_CLIENT_ID: "x", GOOGLE_CLIENT_SECRET: "x",
    APP_URL: "https://pyefis-dev.example",
    ...vars,
  };
}

// The `sid=...` pair from a response's Set-Cookie, for the next request.
export function sessionCookie(res) {
  const raw = res.headers.get("set-cookie") || "";
  const m = /(?:^|,\s*)(sid=[^;]+)/.exec(raw);
  return m ? m[1] : null;
}

// A session cookie for `uid`, signed the way src/session.ts signs one, for a
// test user with no login route of its own.
export function userCookie(uid, secret = "test-session-secret") {
  const payload = Buffer.from(JSON.stringify({ uid, exp: Math.floor(Date.now() / 1000) + 600 })).toString("base64url");
  return `sid=${payload}.${createHmac("sha256", secret).update(payload).digest("base64url")}`;
}
