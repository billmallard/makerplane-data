// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// LIB1 spike preview (AER-9305): serve this branch's configurator/public/ on
// localhost so the panel editor runs from the branch, with no Worker, no D1
// and no deploy. The editor assets (schema, palette, groups, SVS) come from
// the dev configurator; /api/me answers a stub user, so the editor opens in
// scratch mode with no device, and nothing is saved anywhere.
//
//   node tools/lib1_preview.mjs            # http://localhost:8787/editor
//   PORT=9000 node tools/lib1_preview.mjs
//
// Add ?tokens=float to the editor URL to repaint the panel from the board's
// direction A token file.

import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { dirname, extname, join, normalize, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const PUBLIC = resolve(dirname(fileURLToPath(import.meta.url)), "..", "public");
const UPSTREAM = process.env.UPSTREAM || "https://pyefis-dev.aerocommons.org";
const PORT = Number(process.env.PORT || 8787);
const TYPES = {
  ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".mjs": "text/javascript",
  ".css": "text/css", ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png",
  ".webp": "image/webp", ".woff2": "font/woff2", ".ttf": "font/ttf",
};

async function proxy(req, res) {
  const r = await fetch(UPSTREAM + req.url);
  res.writeHead(r.status, { "content-type": r.headers.get("content-type") || "application/octet-stream" });
  res.end(Buffer.from(await r.arrayBuffer()));
}

export function handler(req, res) {
  const path = decodeURIComponent(new URL(req.url, "http://x").pathname);
  if (path.startsWith("/assets/")) return proxy(req, res).catch((e) => { res.writeHead(502); res.end(String(e)); });
  if (path === "/api/me") {
    res.writeHead(200, { "content-type": "application/json" });
    return res.end(JSON.stringify({ id: 1, email: "preview@lib1.invalid" }));
  }
  if (path.startsWith("/api/")) { res.writeHead(404, { "content-type": "application/json" }); return res.end("{}"); }
  let file = path === "/" ? "/index.html" : path;
  if (!extname(file)) file += ".html";   // the Worker drops .html the same way
  const full = normalize(join(PUBLIC, file));
  if (!full.startsWith(PUBLIC)) { res.writeHead(403); return res.end(); }
  readFile(full).then((body) => {
    res.writeHead(200, { "content-type": TYPES[extname(full)] || "application/octet-stream" });
    res.end(body);
  }, () => { res.writeHead(404); res.end("not found"); });
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  createServer(handler).listen(PORT, () => console.log(`LIB1 preview: http://localhost:${PORT}/editor`));
}
