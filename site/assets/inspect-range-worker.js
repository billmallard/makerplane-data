// SPDX-License-Identifier: Apache-2.0
//
// The worker inspect.html starts for a range-read pack. SQLite's reads are
// synchronous, and only a worker may make a synchronous request, so the
// engine and the pack live here. Messages in: {op: "open", entry} then
// {op: "query", sql, maxRows}. Messages out: {type: "step", ...} as each
// check passes, then {type: "done", ...} or {type: "error", message}.

import { RangeFile, SQLITE_WASM, openRange, runRange, startEngine } from "./inspect-range.js";

let sqlite3 = null, file = null, db = null;

// Both engine files are fetched with their pinned hashes; the module is then
// imported from the checked bytes, never from the CDN URL itself.
async function engine() {
  if (sqlite3) return sqlite3;
  const [js, wasm] = await Promise.all([SQLITE_WASM.js, SQLITE_WASM.wasm].map(async (p) => {
    const r = await fetch(p.url, { integrity: p.sri, mode: "cors" });
    if (!r.ok) throw new Error(`SQLite engine fetch failed (${r.status})`);
    return r.arrayBuffer();
  }));
  const url = URL.createObjectURL(new Blob([js], { type: "text/javascript" }));
  try { sqlite3 = await startEngine(await import(url), wasm); }
  finally { URL.revokeObjectURL(url); }
  return sqlite3;
}

// One Range request, made synchronously, pinned by If-Match once the first
// response has named the object's ETag.
const xhrGet = (url) => (start, end, etag) => {
  const x = new XMLHttpRequest();
  x.open("GET", url, false);
  x.responseType = "arraybuffer";
  x.setRequestHeader("Range", `bytes=${start}-${end}`);
  if (etag) x.setRequestHeader("If-Match", etag);
  x.send();
  return { status: x.status, contentRange: x.getResponseHeader("Content-Range"),
           etag: x.getResponseHeader("ETag"), body: new Uint8Array(x.response || new ArrayBuffer(0)) };
};

onmessage = async ({ data }) => {
  try {
    if (data.op === "open") {
      if (db) { db.close(); db = null; }
      const s = await engine();
      postMessage({ type: "step", check: "engine", version: s.version.libVersion });
      file = new RangeFile(data.entry, xhrGet(new URL(data.entry.url, data.base).href));
      const opened = openRange(s, file, (step) => postMessage({ type: "step", ...step }));
      db = opened.db;
      postMessage({ type: "done", tables: opened.tables, requests: file.requests, fetched: file.fetched });
    } else if (data.op === "query") {
      postMessage({ type: "done", ...runRange(sqlite3, db, file, data.sql, data.maxRows) });
    }
  } catch (e) {
    postMessage({ type: "error", message: e.message || String(e) });
  }
};
