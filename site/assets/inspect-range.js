// SPDX-License-Identifier: Apache-2.0
//
// The range path behind inspect.html, for packs too large to download whole
// (water, highways). SQLite reads the pack through a read-only VFS whose
// every read is a checked HTTP Range piece (inspect-core.js
// checkRangeResponse). No DOM and no network here: the caller hands in a
// synchronous `get(start, end, etag)`, so the worker can use sync XHR and
// tests/inspector/*.test.mjs can use a file.
//
// The engine is SQLite's own WebAssembly build, not sql.js: sql.js opens
// only bytes it already holds, and has no hook for a VFS.

import { checkPackMeta, checkRangeResponse, checkSqliteHeader } from "./inspect-core.js";

// @sqlite.org/sqlite-wasm, pinned by version and by hash. tests/inspector
// installs the same version from npm and a test holds the hashes to it.
const SQLITE_WASM_BASE = "https://cdn.jsdelivr.net/npm/@sqlite.org/sqlite-wasm@3.55.0-build1/dist/";
export const SQLITE_WASM = {
  version: "3.55.0-build1",
  js: { url: SQLITE_WASM_BASE + "sqlite3-bundler-friendly-CKJF5XEn.mjs",
        sri: "sha384-+9PTo0csl2e0N3HUlsXTN4IdV14TkXQihq+O4ax+u9px+5oZ6RfMbB/KdCZk98lk" },
  wasm: { url: SQLITE_WASM_BASE + "sqlite3.wasm",
          sri: "sha384-opZTzJr5kABKHc3a3mhpRszRy3Ft7DQnEcTialwcNghOqrWOABgBoFJkUxZaAjbe" },
};

// Start the engine from the two pinned files, given as bytes: `jsModule` is
// the module already imported from them, `wasmBytes` the checked wasm.
export function startEngine(jsModule, wasmBytes) {
  return jsModule.t({
    instantiateWasm: (info, done) => {
      WebAssembly.instantiate(wasmBytes, info).then((r) => done(r.instance));
      return {};
    },
  });
}

export const CHUNK = 65536;            // bytes per Range request
export const CACHE_CHUNKS = 1024;      // 64 MB of pieces kept
export const QUERY_BUDGET = 64 << 20;  // bytes one query may fetch

// The pack as SQLite sees it: pieces fetched on demand, each checked, kept
// in a bounded cache, and all pinned to the ETag of the first.
export class RangeFile {
  constructor(entry, get) {
    this.entry = entry;
    this.get = get;
    this.etag = null;
    this.cache = new Map();
    this.requests = 0;
    this.fetched = 0;
    this.limit = Infinity;
  }

  // Each query may fetch `bytes` more; a scan of a GB pack stops here.
  budget(bytes) { this.limit = this.fetched + bytes; }

  piece(i) {
    let c = this.cache.get(i);
    if (c) { this.cache.delete(i); this.cache.set(i, c); return c; }
    const start = i * CHUNK, end = Math.min(this.entry.bytes, start + CHUNK) - 1;
    if (this.fetched + (end - start + 1) > this.limit)
      throw new Error(`stopped after fetching ${(this.fetched / 1048576).toFixed(0)} MB; ` +
                      "on a pack this size, filter through the R-tree (see the canned queries)");
    const r = this.get(start, end, this.etag);
    this.etag = checkRangeResponse(this.entry, start, end, r, this.etag);
    this.requests++;
    this.fetched += r.body.length;
    c = r.body;
    this.cache.set(i, c);
    if (this.cache.size > CACHE_CHUNKS) this.cache.delete(this.cache.keys().next().value);
    return c;
  }

  // Up to `n` bytes from `offset`; fewer only at the end of the file.
  read(offset, n) {
    const out = new Uint8Array(Math.max(0, Math.min(n, this.entry.bytes - offset)));
    for (let w = 0; w < out.length;) {
      const i = Math.floor((offset + w) / CHUNK), c = this.piece(i), at = offset + w - i * CHUNK;
      const k = Math.min(out.length - w, c.length - at);
      out.set(c.subarray(at, at + k), w);
      w += k;
    }
    return out;
  }
}

const VFS = "inspect-range";

// Register the read-only VFS once per engine. It serves one file, `state.file`;
// a failed read records its error in `state.error`, since SQLite itself only
// reports "disk I/O error".
function installVfs(sqlite3) {
  if (sqlite3.inspectRange) return sqlite3.inspectRange;
  const { capi, wasm } = sqlite3;
  const state = { file: null, error: null };
  const vfs = new capi.sqlite3_vfs(), io = new capi.sqlite3_io_methods();
  const base = new capi.sqlite3_vfs(capi.sqlite3_vfs_find(null));
  io.$iVersion = 1;
  vfs.$iVersion = 1;
  vfs.$szOsFile = capi.sqlite3_file.structInfo.sizeof;
  vfs.$mxPathname = 1024;
  vfs.$zName = wasm.allocCString(VFS);
  for (const k of ["$xRandomness", "$xSleep", "$xCurrentTime", "$xGetLastError"]) vfs[k] = base[k];
  const OK = capi.SQLITE_OK, RO = capi.SQLITE_READONLY;
  sqlite3.vfs.installVfs({
    io: { struct: io, methods: {
      xClose: () => OK,
      xRead: (f, dest, n, offset) => {
        try {
          const got = state.file.read(Number(offset), n), heap = wasm.heap8u();
          heap.set(got, Number(dest));
          if (got.length === n) return OK;
          heap.fill(0, Number(dest) + got.length, Number(dest) + n);
          return capi.SQLITE_IOERR_SHORT_READ;
        } catch (e) {
          state.error = e;
          return capi.SQLITE_IOERR_READ;
        }
      },
      xWrite: () => RO, xTruncate: () => RO, xSync: () => OK,
      xFileSize: (f, out) => { wasm.poke64(out, BigInt(state.file.entry.bytes)); return OK; },
      xLock: () => OK, xUnlock: () => OK,
      xCheckReservedLock: (f, out) => { wasm.poke32(out, 0); return OK; },
      xFileControl: () => capi.SQLITE_NOTFOUND,
      xSectorSize: () => CHUNK,
      xDeviceCharacteristics: () => capi.SQLITE_IOCAP_IMMUTABLE,
    } },
    vfs: { struct: vfs, methods: {
      // The main database only: no journal, no WAL, no temp file is ever
      // opened through here.
      xOpen: (v, name, f, flags, outFlags) => {
        if (!(flags & capi.SQLITE_OPEN_MAIN_DB) || !state.file) return capi.SQLITE_CANTOPEN;
        const sf = new capi.sqlite3_file(f);
        sf.$pMethods = io.pointer;
        sf.dispose();
        if (outFlags) wasm.poke32(outFlags, capi.SQLITE_OPEN_READONLY);
        return OK;
      },
      xDelete: () => RO,
      xAccess: (v, name, flags, out) => { wasm.poke32(out, 0); return OK; },
      xFullPathname: (v, name, n, out) =>
        wasm.cstrncpy(out, name, n) < n ? OK : capi.SQLITE_CANTOPEN,
    } },
  });
  return (sqlite3.inspectRange = state);
}

// SQLite's message, or the range check that made the read fail.
function why(state, e) {
  const err = state.error || e;
  state.error = null;
  return err instanceof Error ? err : new Error(String(err));
}

// Open `file` (a RangeFile) and run the range path's checks, in order.
// `step(text)` is told each one as it passes. Returns the open database and
// the pack's tables (name -> column names). Throws on the first failure.
export function openRange(sqlite3, file, step = () => {}) {
  const state = installVfs(sqlite3);
  state.file = file;
  state.error = null;
  const head = file.read(0, 100);
  step({ check: "range", etag: file.etag, bytes: file.entry.bytes });
  const { pageSize, pages } = checkSqliteHeader(file.entry, head);
  step({ check: "header", pageSize, pages });
  let db;
  try {
    db = new sqlite3.oo1.DB({ filename: "file:pack?immutable=1", flags: "r", vfs: VFS });
    db.exec("PRAGMA query_only = 1");
    const fields = checkPackMeta(file.entry, db.selectArrays("SELECT key, value FROM pack_meta"));
    step({ check: "pack_meta", fields });
    const tables = {};
    for (const [name] of db.selectArrays(
      "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"))
      tables[name] = db.selectArrays("SELECT name FROM pragma_table_info(?)", [name]).map((r) => r[0]);
    step({ check: "open" });
    return { db, tables };
  } catch (e) {
    if (db) db.close();
    throw why(state, e);
  }
}

// Run one statement: at most `maxRows` rows, and at most `budget` bytes
// fetched. Blobs come back as their length, not their bytes.
export function runRange(sqlite3, db, file, sql, maxRows, budget = QUERY_BUDGET) {
  const state = installVfs(sqlite3);
  const before = { requests: file.requests, fetched: file.fetched };
  file.budget(budget);
  let stmt;
  try {
    stmt = db.prepare(sql);
    const columns = stmt.columnCount ? stmt.getColumnNames() : [], rows = [];
    let more = false;
    while (stmt.step()) {
      if (rows.length === maxRows) { more = true; break; }
      rows.push(stmt.get([]).map((v) => (v instanceof Uint8Array ? { blob: v.length }
                                         : typeof v === "bigint" ? String(v) : v)));
    }
    return { columns, rows, more, requests: file.requests - before.requests,
             fetched: file.fetched - before.fetched };
  } catch (e) {
    throw why(state, e);
  } finally {
    if (stmt) stmt.finalize();
    file.budget(Infinity);
  }
}
