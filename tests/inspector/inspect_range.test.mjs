// SPDX-License-Identifier: Apache-2.0
//
// The range path (site/assets/inspect-range.js) run in node on the same
// engine files the page loads: @sqlite.org/sqlite-wasm from npm, at the
// version and hashes the page pins. The packs are built here, with the
// live water and highways schemas, and served by a fake Range server that
// can be told to misbehave.
//
//   (cd tests/inspector && npm ci) && node --test tests/inspector/*.test.mjs

import test from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import * as core from "../../site/assets/inspect-core.js";
import * as range from "../../site/assets/inspect-range.js";

const DIST = new URL("./node_modules/@sqlite.org/sqlite-wasm/dist/", import.meta.url);
const file = (url) => new URL(url.split("/").pop(), DIST);

// The opfs VFS installers warn that node is not a browser; nothing else
// here uses them.
const warn = console.warn, error = console.error;
console.warn = console.error = () => {};
const sqlite3 = await range.startEngine(await import(file(range.SQLITE_WASM.js.url)),
                                        readFileSync(file(range.SQLITE_WASM.wasm.url)));
console.warn = warn; console.error = error;

// As built by pyEfis tools (read from the live packs, 2026-12-11).
const SCHEMA = {
  highways: `
    CREATE TABLE highway_lines (id INTEGER PRIMARY KEY, fclass TEXT NOT NULL,
      min_lat REAL, max_lat REAL, min_lon REAL, max_lon REAL,
      verts BLOB NOT NULL, flags INTEGER NOT NULL DEFAULT 0, ref TEXT);
    CREATE VIRTUAL TABLE highway_rtree USING rtree(id, min_lat, max_lat, min_lon, max_lon);`,
  water: `
    CREATE TABLE water_polygons (id INTEGER PRIMARY KEY AUTOINCREMENT,
      min_lat REAL NOT NULL, max_lat REAL NOT NULL, min_lon REAL NOT NULL, max_lon REAL NOT NULL,
      kind TEXT NOT NULL, elev_ft REAL, vertices BLOB NOT NULL, triangles BLOB, rings BLOB);
    CREATE INDEX idx_bbox ON water_polygons(min_lat, max_lat, min_lon, max_lon);
    CREATE INDEX idx_kind ON water_polygons(kind);
    CREATE VIRTUAL TABLE water_rtree USING rtree(id, min_lat, max_lat, min_lon, max_lon);
    CREATE TABLE waterway_lines (id INTEGER PRIMARY KEY, fclass TEXT NOT NULL,
      min_lat REAL, max_lat REAL, min_lon REAL, max_lon REAL, verts BLOB NOT NULL);
    CREATE VIRTUAL TABLE waterway_rtree USING rtree(id, min_lat, max_lat, min_lon, max_lon);`,
};

// A grid of small features over the upper Midwest, one per 0.04 degrees,
// so the canned 3 nm box around Oshkosh holds a handful of them.
function buildPack(kind, id, cycle) {
  const db = new sqlite3.oo1.DB(":memory:");
  db.exec("PRAGMA page_size = 4096");
  db.exec(SCHEMA[kind]);
  db.exec("CREATE TABLE pack_meta (key TEXT PRIMARY KEY, value TEXT)");
  const meta = { id, kind, cycle, attribution: "OpenStreetMap contributors (ODbL)",
                 license: "ODbL-1.0", schema_version: "1" };
  for (const [k, v] of Object.entries(meta)) db.exec("INSERT INTO pack_meta VALUES (?, ?)", { bind: [k, v] });
  const blob = new Uint8Array(200).fill(7);
  const add = (table, rtree, cols, extra) => {
    const ins = db.prepare(`INSERT INTO ${table} (${cols}) VALUES (${cols.split(",").map(() => "?").join(",")})`);
    const idx = db.prepare(`INSERT INTO ${rtree} VALUES (last_insert_rowid(), ?, ?, ?, ?)`);
    let n = 0;
    db.transaction(() => {
      for (let lat = 42; lat < 46; lat += 0.04)
        for (let lon = -91; lon < -87; lon += 0.04) {
          const box = [lat, lat + 0.01, lon, lon + 0.01];
          ins.bind(extra(n++, box)).stepReset();
          idx.bind(box).stepReset();
        }
    });
    ins.finalize(); idx.finalize();
  };
  if (kind === "highways")
    add("highway_lines", "highway_rtree", "fclass,min_lat,max_lat,min_lon,max_lon,verts,ref",
        (n, b) => [n % 3 ? "secondary" : "motorway", ...b, blob, `US ${n % 99}`]);
  else {
    add("water_polygons", "water_rtree", "kind,min_lat,max_lat,min_lon,max_lon,vertices",
        (n, b) => [n % 4 ? "lake" : "reservoir", ...b, blob]);
    // waterway_lines stays empty, as in the published packs (packtools/report.py
    // _DECLARED_EMPTY): no canned query may depend on it.
  }
  db.exec("VACUUM");
  const bytes = sqlite3.capi.sqlite3_js_db_export(db);
  db.close();
  return { bytes, entry: { ...meta, url: `https://x/${id}.pack`, bytes: bytes.length,
                           sha256: "not computed on this path" } };
}

const PACKS = { highways: buildPack("highways", "highways-conus", "2026q3r1"),
                water: buildPack("water", "water-na", "2026q4r2") };

// A Range server over `bytes`. `fault(start, end, n)` may rewrite the n-th
// response before it is returned.
function server(bytes, { etag = '"v1"', fault = (r) => r, total = bytes.length } = {}) {
  let n = 0;
  const log = [];
  const get = (start, end, ifMatch) => {
    log.push({ start, end, ifMatch });
    if (ifMatch && ifMatch !== etag) return { status: 412, body: new Uint8Array(0) };
    return fault({ status: 206, contentRange: `bytes ${start}-${end}/${total}`, etag,
                   body: bytes.slice(start, end + 1) }, start, end, n++);
  };
  return { get, log };
}

function open(kind, opts = {}, entryEdit = {}) {
  const { bytes, entry } = PACKS[kind];
  const srv = server(opts.bytes || bytes, opts);
  const f = new range.RangeFile({ ...entry, ...entryEdit }, srv.get);
  const steps = [];
  const { db, tables } = range.openRange(sqlite3, f, (s) => steps.push(s));
  return { db, tables, f, srv, steps, entry };
}

test("the page's engine pins are the npm files the tests run", () => {
  for (const p of [range.SQLITE_WASM.js, range.SQLITE_WASM.wasm]) {
    const sri = "sha384-" + createHash("sha384").update(readFileSync(file(p.url))).digest("base64");
    assert.equal(sri, p.sri, p.url);
    assert.ok(p.url.includes(`@sqlite.org/sqlite-wasm@${range.SQLITE_WASM.version}/`));
  }
  const lock = JSON.parse(readFileSync(new URL("./package-lock.json", import.meta.url), "utf8"));
  assert.equal(lock.packages["node_modules/@sqlite.org/sqlite-wasm"].version, range.SQLITE_WASM.version);
});

test("a range pack opens after each check passes, in order", () => {
  const { db, tables, f, steps, entry } = open("water");
  assert.deepEqual(steps.map((s) => s.check), ["range", "header", "pack_meta", "open"]);
  assert.deepEqual(steps[0], { check: "range", etag: '"v1"', bytes: entry.bytes });
  assert.equal(steps[1].pageSize * steps[1].pages, entry.bytes);
  assert.deepEqual(steps[2].fields, ["id", "kind", "cycle", "attribution", "license"]);
  assert.ok(tables.water_polygons.includes("vertices") && tables.waterway_rtree.includes("max_lon"));
  assert.ok(f.etag === '"v1"');
  db.close();
});

test("every request after the first is pinned to the first ETag", () => {
  const { db, f, srv } = open("highways");
  range.runRange(sqlite3, db, f, core.CANNED.highways[0][1], core.MAX_ROWS);
  assert.ok(srv.log.length > 2);
  assert.equal(srv.log[0].ifMatch, null);
  assert.ok(srv.log.slice(1).every((r) => r.ifMatch === '"v1"'));
  db.close();
});

for (const kind of core.RANGE_KINDS) {
  test(`every canned ${kind} query runs and reads a small part of the pack`, () => {
    const { db, f, entry } = open(kind);
    for (const [label, sql] of [...core.CANNED[kind], ...core.COMMON_QUERIES]) {
      const r = range.runRange(sqlite3, db, f, sql, core.MAX_ROWS);
      assert.ok(r.rows.length > 0, label);
      // The point queries go through the R-tree: a few pages, not the file.
      if (label.includes("near a point")) assert.ok(r.fetched < entry.bytes / 4, `${label}: ${r.fetched}`);
    }
    const near = range.runRange(sqlite3, db, f, core.CANNED[kind][0][1], core.MAX_ROWS);
    assert.ok(near.rows.length >= 4 && near.rows.length < 100, String(near.rows.length));
    assert.ok(near.rows.every((row) => row[2] === null || typeof row[2] !== "object" || "blob" in row[2]));
    db.close();
  });
}

test("blobs come back as their length", () => {
  const { db, f } = open("highways");
  const r = range.runRange(sqlite3, db, f, "SELECT verts FROM highway_lines LIMIT 1", 10);
  assert.deepEqual(r.rows, [[{ blob: 200 }]]);
  db.close();
});

test("the pack cannot be written", () => {
  const { db, f } = open("highways");
  assert.throws(() => range.runRange(sqlite3, db, f, "DELETE FROM highway_lines", 10), /readonly|query_only/i);
  db.close();
});

test("a query that would scan the pack stops at its budget, and says why", () => {
  const { db, f } = open("water");
  const sql = "SELECT sum(length(vertices)) FROM water_polygons";
  assert.throws(() => range.runRange(sqlite3, db, f, sql, 10, 16384),
                /stopped after fetching .* filter through the R-tree/);
  // The budget is per query: the next one starts afresh.
  assert.equal(range.runRange(sqlite3, db, f, "SELECT count(*) FROM pack_meta", 10).rows[0][0], 6);
  assert.ok(range.runRange(sqlite3, db, f, sql, 10).rows[0][0] > 0);
  assert.equal(range.QUERY_BUDGET, 64 << 20);
  db.close();
});

// Each way the server can hand back the wrong bytes, and the check that
// refuses it. `when` is the response index the fault hits: 0 is the first
// (header) read, 1+ a read SQLite makes later.
const FAULTS = [
  ["a 200 with the whole file instead of a 206", 0, (r) => ({ ...r, status: 200 }), /expected 206/],
  ["a server copy of a different size", 0, (r, s, e) => ({ ...r, contentRange: `bytes ${s}-${e}/999` }),
   /server's copy is 999 bytes/],
  ["a different range than asked for", 0, (r, s, e) => ({ ...r, contentRange: `bytes ${s + 1}-${e}/${r.contentRange.split("/")[1]}` }),
   /asked for bytes/],
  ["a short body", 0, (r) => ({ ...r, body: r.body.slice(1) }), /asked for bytes/],
  ["no ETag", 0, (r) => ({ ...r, etag: null }), /no ETag/],
  ["a server that ignores If-Match and serves new bytes", 1, (r) => ({ ...r, etag: '"v2"' }),
   /changed on the server/],
];

for (const [name, when, fault, want] of FAULTS) {
  test(`refused: ${name}`, () => {
    const opts = { fault: (r, s, e, n) => (n === when ? fault(r, s, e) : r) };
    assert.throws(() => open("water", opts), want);
  });
}

test("refused: the object changed between two reads (412 on If-Match)", () => {
  const { bytes, entry } = PACKS.highways;
  let etag = '"v1"';
  const srv = server(bytes, { etag: '"v1"' });
  const f = new range.RangeFile(entry, (s, e, im) => {
    if (im && im !== etag) return { status: 412, body: new Uint8Array(0) };
    return srv.get(s, e, im);
  });
  const { db } = range.openRange(sqlite3, f);
  etag = '"v2"';
  f.cache.clear();
  assert.throws(() => range.runRange(sqlite3, db, f, core.CANNED.highways[0][1], 10), /changed on the server/);
  db.close();
});

test("refused: a header whose page count is not the signed size", () => {
  const bytes = PACKS.water.bytes.slice();
  bytes[31] ^= 1;  // low byte of the page count
  assert.throws(() => open("water", { bytes }), /header says \d+ pages/);
});

test("refused: a file that is not SQLite", () => {
  const bytes = PACKS.water.bytes.slice();
  bytes[0] = 0x50;
  assert.throws(() => open("water", { bytes }), /not a SQLite file/);
});

test("refused: pack_meta that names a different edition than the signed entry", () => {
  assert.throws(() => open("water", {}, { cycle: "2026q4r1" }),
                /pack_meta cycle is "2026q4r2"; the signed catalog says "2026q4r1"/);
  assert.throws(() => open("highways", {}, { id: "highways-other" }), /pack_meta id/);
});

test("header and response checks on their own", () => {
  const entry = { bytes: 8192 };
  const head = PACKS.water.bytes.slice(0, 100);
  assert.throws(() => core.checkSqliteHeader(entry, head), /the signed catalog says 8192/);
  assert.throws(() => core.checkSqliteHeader(entry, head.slice(0, 50)), /not a SQLite file/);
  const ok = { status: 206, contentRange: "bytes 0-1/8192", etag: '"a"', body: new Uint8Array(2) };
  assert.equal(core.checkRangeResponse(entry, 0, 1, ok, null), '"a"');
  assert.equal(core.checkRangeResponse(entry, 0, 1, ok, '"a"'), '"a"');
  assert.throws(() => core.checkRangeResponse(entry, 0, 1, { ...ok, contentRange: "bytes */8192" }, null),
                /malformed Content-Range/);
  assert.throws(() => core.checkRangeResponse(entry, 0, 1, { status: 412 }, '"a"'), /changed on the server/);
});

test("pack_meta compares the shared fields only when both sides have them", () => {
  const entry = { id: "w", kind: "water", cycle: "1", license: "ODbL-1.0", pyefis_commit: "" };
  assert.deepEqual(core.checkPackMeta(entry, [["id", "w"], ["kind", "water"], ["cycle", "1"],
                                              ["license", "ODbL-1.0"], ["pyefis_commit", "abc"]]),
                   ["id", "kind", "cycle", "license"]);
  assert.throws(() => core.checkPackMeta(entry, [["id", "w"], ["kind", "water"]]), /no cycle/);
  assert.throws(() => core.checkPackMeta(entry, [["id", "w"], ["kind", "water"], ["cycle", "1"],
                                                 ["license", "CC0"]]), /pack_meta license/);
});

test("water and highways are offered beside the whole-file kinds", () => {
  const m = { packs: ["navdata", "water", "highways", "terrain", "gnss"].map((kind) => ({ id: kind, kind })) };
  assert.deepEqual(core.openableEntries(m).map((p) => p.kind), ["navdata", "water", "highways"]);
  assert.deepEqual(core.sqliteEntries(m).map((p) => p.kind), ["navdata"]);
});
