# The navdata Website

[navdata.aerocommons.org](https://navdata.aerocommons.org) is a static site.
It serves the signed catalog, every pack, the test record for every pack, and a
few pages that read them. Nothing on it needs an account. The pages are built
from [`site/`](https://github.com/billmallard/makerplane-data/tree/dev/site)
and from the published records, by `packtool deploy-site`, `packtool
report-site` and `packtool schema-site`; see [[Building and Publishing Packs]].

| Path | What it is |
|---|---|
| `/` | The catalog: every pack, its cycle, currency, test summary and download |
| `/manifest.json`, `/manifest.json.minisig` | The signed catalog and its signature |
| `/packs/<id>-<cycle>.pack` | The packs |
| `/inspect.html` | The pack inspector: query a pack in the browser |
| `/reports/index.html` | Test reports for every pack |
| `/reports/<id>/index.html` | One pack's history across editions |
| `/reports/<id>/<cycle>/report.html` | One edition's test record (`report.json` beside it) |
| `/reports/check.html` | How to re-run the checks yourself |
| `/schema/index.html`, `/schema/<kind>.html` | The format of each pack kind |
| `/advisories.json`, `/advisories.json.minisig` | The signed safety advisory feed |
| `/data.yaml.sample` | A starting `data.yaml` for the device |

## The catalog

![The catalog page: the Navigation data group, with each pack's cycle, test summary, currency badge, size and download button](images/navdata-site/navdata_home.png)

The home page reads `manifest.json` and the report index, and lists every pack
in four groups: Navigation data, Terrain, Water and Roads. Each row shows:

- the pack's name and its origin: `federal` for FAA data, `agency` for
  Copernicus terrain (older terrain editions may still show `federal`),
  `community` for OpenStreetMap and OurAirports;
- the cycle and its effective dates, and a link to the next cycle when it is
  already published;
- the test summary (pass, warn, fail, not run), with links to the report and
  the pack's history;
- the attribution, a currency badge (current, expires in N days, expired, or
  the edition), the size, and a **Download** button.

**Download selected** fetches the ticked packs together with `manifest.json`
and `manifest.json.minisig`. Put them all in a folder named `makerplane-data/`
on a USB stick and the device can install from it; see
[[The On-Device Updater]]. The page lists the packs but does not check the
signature itself. The device does, and so does the inspector.

Below the catalog, the page says how to install packs on the EFIS, and lists
every data source and what is done to it.

## The pack inspector

![The pack inspector with navaids-conus 2611 open: the four trust checks passed, and a query listing the DEN, LAX, OSH and SEA navaids](images/navdata-site/inspector.png)

The inspector opens a published pack in your browser and lets you query it with
SQL. It downloads airports, navaids, obstacles and procedures packs whole.
Water and roads are too large for that, so it reads them in pieces (range
mode, below).

Before it opens anything it runs the same checks the device does, and lists
them under **Trust checks**:

1. The catalog's signature is good against the published key, checked with the
   browser's own Ed25519.
2. The pack's catalog entry: id, cycle, size and SHA-256.
3. The downloaded pack matches that size and SHA-256.
4. The pack is opened read-only (`PRAGMA query_only`).

SQLite runs in the page through [sql.js](https://sql.js.org), loaded from a
public CDN and pinned by hash. There are ready-made queries for each kind
(**A navaid by identifier**, **Pack header (pack_meta)**, **Tables and
indexes**, and so on). A query returns at most 1000 rows, and
**Link to this query** gives a URL that reopens the same pack and query.

The URL can also point straight at a place in a pack, which is how the test
reports link to a row they mention:

```
inspect.html?pack=<id>&cycle=<cycle>&sha256=<sha256>&table=<table>&row_id=<n>
inspect.html?pack=<id>&cycle=<cycle>&sha256=<sha256>&table=<table>&lat=<lat>&lon=<lon>
inspect.html?pack=<id>&cycle=<cycle>&sha256=<sha256>&q=<SQL>
```

A `lat`/`lon` locator finds rows within 0.05 degrees (about 3 nm) of the
point, in a table that has `lat` and `lon` columns
([`site/assets/inspect-core.js`](https://github.com/billmallard/makerplane-data/blob/dev/site/assets/inspect-core.js)).

### Range mode: water and roads

A water or roads pack is never downloaded whole, so its SHA-256 is never
computed. After the catalog checks, the page runs SQLite's own WebAssembly
build in a worker, loaded from jsDelivr and pinned by hash, and checks
instead:

1. The server answers byte ranges for the pack, and its copy is the signed
   size. The first answer's `ETag` pins every later read to that copy; if the
   file changes on the server, the next read fails.
2. The SQLite header's page size times page count is the signed size.
3. The pack's own `pack_meta` agrees with the signed entry.
4. The file is opened read-only (immutable, `PRAGMA query_only`).

These do not prove the bytes are the signed ones, and the page says so under
the checks: a copy of the same size, header and `pack_meta` with different
rows would pass. To check a whole pack, download it and compare its SHA-256
with the catalog's; `pyefis-data update` does that before it installs one.

Reads are 64 KB pieces, fetched only as a query needs them. One query may
fetch at most 64 MB, so a query that would scan a whole pack stops with a
message; the ready-made queries all filter through the spatial index. The
status line says how much each query fetched, in how many requests
([`site/assets/inspect-range.js`](https://github.com/billmallard/makerplane-data/blob/dev/site/assets/inspect-range.js)).

## Test reports

![The test reports index: one row per pack with its newest edition, check summary and number of editions](images/navdata-site/reports_index.png)

The reports index has one row per pack: its newest record, that record's check
summary, and how many editions have records.

Each pack's history page lists its editions and charts each table's row count
across them, then shows every check's status edition by edition:

![The history page for navaids-conus: two editions, and the row counts of the awy_segments, fixes and navaids tables](images/navdata-site/report_history.png)

An edition's report opens with its origin, dates and whether it is still in
the live catalog, then the check summary:

![The top of the procedures-conus 2612 report: federal, effective 2026-11-26 to 2026-12-24, in the live catalog; 15 pass, 0 warn, 0 fail, 2 not run](images/navdata-site/report_header.png)

The check table gives, for every check, what it measured, what it expected, and
what it cannot catch:

![Two rows of the check table: PACK-001 and PACK-002 passed, with what each measured, expected and cannot catch](images/navdata-site/report_checks.png)

When a record was written after its edition was published, the page says so,
and it says when today's publish gate would refuse the edition as a new build.
Those notes come from the record and the current check list; see
[[Pack Reports and Testing]] for what they mean.

## Check it yourself

![The Check it yourself page: install packtool, download a pack, re-run the checks](images/navdata-site/reports_check.png)

`/reports/check.html` gives the steps to reproduce a report from the pack bytes
with public code: install `packtool`, download a pack, run `packtool report
--check <file>`, and check the signature with stock `minisign`. Details are on
[[Pack Reports and Testing]].

## Pack formats

![The Pack formats page: one row per kind with its container, schema_version and the edition the page was generated from](images/navdata-site/schema_index.png)

`/schema/` documents what a device reads from each kind: its tables, columns and
indexes, or for terrain the file layout inside the zip. The pages are generated
from the published packs after each publish, never written by hand, and
`/schema/index.json` is the machine-readable index. See
[[Pack Format and the Manifest]].
