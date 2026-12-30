# Pack test record: `pack-report/1`

<!-- SPDX-License-Identifier: CC-BY-4.0 -->

**Status:** schema, 2026-10-28 (AER-4099, testing-visibility item TV1).
`packtool report` writes records and `packtool report --check` re-runs them
(AER-4100, TV2; see [Writing and checking a record](#writing-and-checking-a-record)).
Catalogue v2 (TV7, AER-4571) adds cross-source, golden-fact, per-state and
terrain checks, pending QA review ([Catalogue v2](#catalogue-v2-tv7)).
Nothing publishes one yet: the publish wiring is TV3. The `auspex` section
(below) was approved 2026-11-01, AER-4581; `packtool report --auspex` carries
it into a record.

Every pack edition gets one test record: the checks that ran on it, what each
one measured, and what each one **cannot** catch. It is evidence, never a
warranty. It does not say a pack is right; it says what was looked at and what
was found.

Source of the design: `makerplane/briefs/testing_visibility_plan.md`
sections 4.1, 4.2, 4.6 and 4.7 (maos-workspace). Where this document and the
plan disagree, the plan wins and this document is the bug.

## Where it lives

```
reports/<id>/<cycle>/report.json      the record (this schema)
reports/<id>/<cycle>/report.html      rendered from the JSON, never hand-written
reports/rejected/<id>/<cycle>/<built.at>-<sha12>/report.json
                                      a build the gate refused (D4); one key per attempt
```

Same R2 bucket and hostname as the packs (`navdata.aerocommons.org`).

## Binding to the signed manifest

The manifest entry for the pack carries `report_url` and `report_sha256`
(see [Manifest fields](#manifest-fields)). `report_sha256` is the sha256 of
the exact bytes of `report.json` as uploaded, so the minisign signature that
a device already checks over `manifest.json` also covers the report. A record
cannot be swapped after publish without breaking that hash.

Serialize the same way as the manifest (`Manifest.to_bytes`): UTF-8,
`sort_keys`, 2-space indent, trailing newline. Hash those bytes; upload those
bytes.

A record is **immutable**. Things learned after publish (a defect found
later, superseded, expired, retracted, an after-publish Auspex run) go in the
separate, unsigned `status.json` overlay (TV8, [community_loop.md](community_loop.md)),
never into the record.

## Top-level fields

| Field | Type | Required | Meaning |
|---|---|---|---|
| `schema` | string | yes | Always `"pack-report/1"`. |
| `record` | string enum | yes | `build`, `retro` or `rejected`. See below. |
| `pack` | object | yes | Which bytes this record is about. |
| `origin` | string enum | yes | `federal`, `agency`, `community` or `user-supplied`; same value as the manifest `origin`. |
| `built` | object | yes | Who built it, from what code, where. |
| `sources` | array | yes | Upstream inputs. May be empty only for `retro` when the inputs are no longer known; say so in a `not-run` check. |
| `previous` | object or `null` | yes | The edition this one is compared against; `null` for a first edition. |
| `checks` | array | yes | One object per check. Never empty. |
| `tables` | object | yes | Row counts per table, with the previous edition's counts. |
| `summary` | object | yes | Tally of `checks[].status`. |
| `notice` | string | yes | The short standing text, verbatim (below). |
| `metrics` | object | no | Per-check breakdowns keyed by check id (below). |
| `gated` | boolean | no | `false` when the pack's kind has no check catalogue QA has accepted as a gate (`report.UNGATED`: cifp, magmodel). |
| `ungated` | string | when `gated` is `false` | Why the kind is ungated. |
| `auspex` | object | no | At most one. Fixed schema, approved 2026-11-01, AER-4581 (below). |

Consumers ignore unknown top-level fields, so `pack-report/1` may gain
optional fields. Removing or changing the meaning of a field is
`pack-report/2`. The `auspex` section is the exception: it is closed (below).

### `record`

- **`build`** -- written by the build job itself, from the same bytes, before
  the manifest is signed. The normal case.
- **`retro`** -- written after the fact for an edition published before
  `pack-report/1` existed (TV4). It describes the published bytes; `built`
  fields that can no longer be recovered are `null`, and any check that
  cannot be reproduced on the old bytes is `not-run` with its reason. Who
  wrote it, and with what code, is in the optional top-level `retro` object
  (below), never in `built`. See "Retro records (TV4)".
- **`rejected`** -- a build the gate refused (D4). It is never listed in the
  manifest. It is published because "the gate caught it" is evidence the gate
  works.

### `pack`

| Field | Type | Meaning |
|---|---|---|
| `id` | string | Manifest id, e.g. `procedures-conus`. |
| `kind` | string | One of `packmeta.KINDS`. |
| `cycle` | string | Manifest cycle. |
| `sha256` | string | 64 lowercase hex; equals the manifest entry's `sha256`. |
| `bytes` | integer | Pack size; equals the manifest entry's `bytes`. |
| `schema_version` | string | The pack's own content schema version, from `pack_meta`. |

### `built`

| Field | Type | Meaning |
|---|---|---|
| `at` | string | ISO-8601 UTC time the build started. |
| `repo` | string | `billmallard/makerplane-data`. |
| `commit` | string | Full commit sha; equals the manifest `build_commit`. |
| `builder_refs` | object | Other repos the build ran code from, name to full sha, e.g. `{"pyEfis": "..."}`. `pyEfis` is the pack's `pack_meta.pyefis_commit` when it has one (CERT5a); a record whose `builder_refs` disagree with it is refused. Otherwise it is the HEAD of the checkout the device probe ran. |
| `run_url` | string or `null` | The CI run, if any. |
| `runner` | string | `github-hosted`, `self-hosted`, or `local`. |

### `sources[]`

| Field | Type | Meaning |
|---|---|---|
| `name` | string | e.g. `FAA CIFP`, `Copernicus GLO-30`, `OpenStreetMap (Geofabrik)`. |
| `edition` | string | The upstream edition or cycle. |
| `url` | string | Where it was fetched. |
| `retrieved` | string | ISO-8601 UTC. |
| `sha256` | string | sha256 of what was fetched. |

### `previous`

`{"cycle": "...", "sha256": "..."}` of the edition the deltas in `tables` and
any delta checks were computed against, or `null`.

### `checks[]`

| Field | Type | Required | Meaning |
|---|---|---|---|
| `id` | string | yes | Stable check id, e.g. `PROC-AWY-002`. Never reused for a different check. |
| `title` | string | yes | What it checks, in one line. |
| `status` | string enum | yes | `pass`, `warn`, `fail` or `not-run`. |
| `blocking` | boolean | yes | Whether a `fail` stops the publish. |
| `measured` | number, string or `null` | yes | What the check found. `null` only for `not-run`. |
| `expected` | number or string | yes | What the check accepts, in words a reader can apply. |
| `cannot_catch` | string | yes | A plain statement of what this check would miss. Never empty. |
| `since` | string | no | The issue or change that introduced the check, e.g. `AER-1979`. |
| `note` | string | for `warn` and `not-run` | For `not-run`, why it did not run. For `warn`, the build note explaining it; a `warn` without one blocks the publish (plan 4.3). |
| `not_run_reason` | string | no | For `not-run`, a short reason key, e.g. `first-edition`, `no-previous`, `mosaic-pack`. Only a key the catalogue entry declares can exempt a blocking check (below). |
| `exempt` | string | no | For `not-run` with a declared `not_run_reason`: the catalogue's reason for the exemption, copied from `Check.exempt`. An exempt check is `not-run`, never `pass`. |
| `raised` | boolean | no | `true` when the check crashed. It is recorded as `fail`, and it blocks the publish whatever `blocking` says: it measured nothing. |
| `provisional` | string | no | The check's threshold has no measured baseline yet; this says so and why. |
| `pending_review` | string | no | QA has not reviewed the check yet (plan section 4.4). Copied from the catalogue (`Check.review`); while the catalogue entry carries it, the check never stops a publish. |

`not-run` is a first-class status. A check that exists but did not run is
listed as `not-run` with its `note`. Leaving it out would imply it passed.

**What blocks a publish** (`report.publish_blockers`, QA AER-4102):

The gate takes the check set and each check's `blocking` flag from the
catalogue for the record's kind in `packtools/report.py`, never from the
record it judges (R1). Editing `blocking`, dropping a check or changing
`record` in a record cannot clear it.

- a record that is not `build`: only a build record can clear the gate (R1);
- a catalogue check missing from the record, or a kind that is not known (R1);
- a check that raised, whatever its `blocking` flag (C2);
- a blocking check that failed;
- a `warn` with no build note;
- in a `build` record, a blocking check that is `not-run`, unless its
  `not_run_reason` is one the check's catalogue entry declares (C1). The
  declaration lives in `packtools/report.py` (`Check.exempt`), never in the
  record or at run time. Declared today: `first-edition` on the delta checks
  `OSM-001`, `ROW-003` and `TER-006`, given only when the caller passes
  `--first-edition`; and `mosaic-pack` on `TER-002`, only for the pack whose
  `pack_meta.id` is `terrain-mosaic` (R2). A regional terrain pack with no
  native tiles fails `TER-002`. `ACC-001` declares no exemption: a missing
  or unloadable pyEfis reader always blocks, and so does `--no-device`. (It
  declared `no-reader` for airspace until pyEfis had an airspace reader,
  AER-7394; AIRSP4b, AER-7612, removed it, so a record written under it no
  longer clears the gate);
- in a `build` record, a kind that is ungated.

A `retro` or `rejected` record never clears the gate.

A check can "pass". A pack is never "passed".

### `tables`

`{"<table>": {"rows": <int>, "prev": <int or null>}}`. `prev` is `null` when
`previous` is `null` or the table is new.

### `summary`

`{"pass": n, "warn": n, "fail": n, "not_run": n}` -- the tally of
`checks[].status`, nothing else. A renderer reads this for the catalog line;
it must equal the tally of `checks` or the record is malformed.

### `metrics`

Optional. The detail behind a check's one-line `measured`, keyed by check
id, so that the next edition's delta checks can read it from this record
without the old pack: `OSM-001` per-region feature counts, `GEO-002` points
outside the coverage envelope per column, `UNQ-002` reused-ident counts,
`PROC-FIX-001` unresolved legs by fix type, `ACC-001` the device query
results, `TER-002` tile counts. `--check` compares `checks` and `tables`,
not `metrics`.

### `notice`

Exactly the manifest `notice` text, `packtools.manifest.NOTICE`:

> Experimental / Amateur-Built use only. Not certified. This data is provided
> as-is with no warranty and any use of the data is at your own risk.

## The `auspex` section

> **Approved 2026-11-01, AER-4581**, at the TV14 schema review: the shape
> below (plan section 4.6 transcribed), the `coverage` figures included,
> with the interpretations under [Validation rules](#validation-rules).

Auspex is a proprietary AI test engine, named in pack reports as a black box
(D2; `oracle_gate.md` firewall rule 3, standing call). Its evidence enters a
report only through this section, and **this section's schema is the wall:
a field it does not define does not cross.** Unlike the rest of the record,
it is closed -- no additional fields at any level. A section with an unknown
field is malformed and must not be published.

QA writes this section. AVIONICS-DATA's code only carries it through and
checks it against this shape.

```json
"auspex": {
  "engine": "Auspex -- proprietary AI test engine; method not published",
  "engine_build": "<opaque id>",
  "check": "pack_check",
  "run_at": "2026-10-28T00:00:00Z",
  "when": "pre-publish",
  "verdict": "fail",
  "coverage": {"checked": 0, "covered": 0, "skipped": 0, "unreadable": 0},
  "findings": [{
    "locator": {"table": "water", "row_id": 0, "hole": 0, "lat": 0.0, "lon": 0.0},
    "statement": "...", "expected": "...", "actual": "...", "issue": "#NNN"}],
  "what_a_pass_means": "The pack does not contradict itself. It never means the pack is right about the world."
}
```

| Field | Type | Meaning |
|---|---|---|
| `engine` | string | Exactly the string above, the published line. The only description of the engine a report ever carries. |
| `engine_build` | string | An opaque id for which build ran, matching `[A-Za-z0-9._-]{1,64}`. Nothing about it. |
| `check` | string | The named check, e.g. `pack_check`. |
| `run_at` | string | ISO-8601 UTC. |
| `when` | string enum | `pre-publish` (section is in the signed record) or `after-publish` (section is a dated addendum, `auspex-<date>.json`, listed with its sha256 in `status.json`; the record is never edited). |
| `verdict` | string enum | `pass`, `fail` or `inconclusive`. `pass` carries zero findings, `fail` at least one. |
| `coverage` | object | `checked`, `covered`, `skipped`, `unreadable`: this run, on this pack. Non-negative integers. These cross (approved with the schema). |
| `findings[]` | array | Testcase shape: what is wrong, never how it was found. `locator` (where to look), `statement`, `expected`, `actual`, `issue`. Each is checkable without Auspex. |
| `what_a_pass_means` | string | Exactly the capability statement above. |

### Validation rules

Every field above is required except where stated. A section that breaks any
of these is malformed: `packtool report --auspex` refuses it and writes no
record, and `report.validate_report` (used by the publish gate and the report
site) calls a record carrying it malformed. `packtools.report.validate_auspex`
is the implementation; this list is the statement.

- **Closed at every level**: the section, `coverage`, each finding and each
  `locator` have exactly the fields named here and no others.
- `engine` and `what_a_pass_means` are the exact strings in the example.
- `engine_build` matches `[A-Za-z0-9._-]{1,64}`.
- `check` is a non-empty string; `run_at` is ISO-8601 UTC ending in `Z`.
- `when` is `pre-publish` in a record. `after-publish` is valid only in a
  dated addendum beside the record.
- `verdict`: `pass` has no findings; `fail` has at least one;
  `inconclusive` may have either.
- `coverage`: all four counts, each a non-negative integer.
- Each finding: `locator`, `statement`, `expected`, `actual` required;
  `issue` optional. The four text fields are strings.
- `locator`: `table` (non-empty string) and `row_id` (integer) required;
  `hole` (integer), `lat` and `lon` optional, and `lat`/`lon` only as a pair
  (latitude -90..90, longitude -180..180).

The section is carried verbatim: the bytes QA wrote are re-serialized with
the rest of the record (sort_keys, 2-space indent), so it sits inside the
bytes `report_sha256` hashes and the manifest signature covers.

Never in this section, or anywhere else in a report: the method, rubrics,
labels or corpus; the engine's own performance (precision, recall,
false-pass rates); totals across runs.

`packtool report --check` prints this section's results as "not reproducible
here (Auspex)", with each finding's locator.

## Writing and checking a record

```bash
packtool report PACK [--previous PREV.pack|PREV.report.json | --first-edition] \
                [--inputs DIR] [--note CHECK_ID=TEXT ...] [--sources sources.json] \
                [--terrain SOURCE ...] [--airports AIRPORTS.pack] [--golden-facts FILE] \
                [--auspex auspex.json] [-o out.json]
packtool report --check PACK [--against report.json|URL] [--previous ...]
packtool report --list-checks [--kind KIND]
packtool diffmap THIS.report.json PREV.report.json [-o diffmap.html]
```

`packtool report` runs the kind's catalogue and writes the record in the
canonical bytes above. It exits 1 when the record would stop a publish (the
rules under [`checks[]`](#checks)). The record is written either way.

`--auspex` takes QA's pre-publish `auspex` section and carries it verbatim
as the record's `auspex` value. It is checked against the
[validation rules](#validation-rules) first; a section that does not match
exits non-zero and writes no record at all.

`--first-edition` declares that the pack's id has no earlier edition. It is
the only way a blocking delta check may be `not-run` in a build record: a
missing `--previous` without it blocks, so a forgotten argument cannot pass
as a first edition.

`--check` re-runs the checks on a pack you downloaded and compares each
check's `status` and `measured`, plus `tables` and the pack's identity,
against the published record. Without `--against` it finds the record
through the signed live manifest (signature, then the pack's sha256, then
`report_sha256`). A check that needs something you did not supply (the
previous edition for a delta, the upstream CSVs for `schema_guard` layers
1-3, a pyEfis checkout for device acceptance) prints as "not reproducible
here" with the reason, not as a mismatch. It exits 1 on any mismatch.

### The weekly audit (BRF74)

```bash
packtool report-audit [--only id,id] [--max-bytes N] [--cache DIR] [--keep] \
                      [--summary FILE] [--pyefis-src DIR | --no-device] \
                      [--repo DIR | --current-checks]
```

`report-audit` runs `--check` on every pack the signed live manifest lists,
both editions of each id. It verifies the manifest signature once, then for
each pack fetches `report.json` (checked against `report_sha256`), downloads
the pack (checked against `sha256`), re-runs the checks and deletes the
download. When the record's `previous` is an edition the manifest still
carries, that edition's published record is supplied as `--previous`, so
the delta checks reproduce as well; otherwise they print as not reproducible
here, with the reason in the summary.

**Each record is re-run with the checks that wrote it** (Bill, AER-7879).
That is `retro.commit` for a retro record and `built.commit` for a build
record. The audit checks that commit out of `--repo` as a detached worktree
and runs its `build_report` and `compare` in a separate process. A check
added or tightened since a record was written therefore does not fail that
record. The job goes red only when the same code, on the same bytes, no
longer gives the published number. If a record names no commit, or the
clone does not have it, the record is re-run with the current code. The
summary's "Checks from" column says which code ran each record.
`--current-checks` instead runs every record with this checkout's checks.
That answers a different question: would today's gate still accept the
pack? Device acceptance uses whichever pyEfis `--pyefis-src` points at, not
the one in the record.

Any mismatch, and any pack it could not audit (a report or pack whose hash
does not match), exits 1, naming the pack, the check and both values.
What it does not cover is listed as skipped, with the reason: kinds whose
container is not SQLite in the kind record (terrain, gnss), any pack over `--max-bytes` (1 GB; today the
water pack), and any entry with no published record.

`.github/workflows/report-audit.yml` runs it every Monday, and on dispatch
for a comma list of ids. A scheduled run checks out `main` with full
history, so the commits that wrote the records are available, and
`pyEfis@dev` for device acceptance. The job summary carries the mismatch, covered and skipped tables. It is
read-only: it downloads public objects and writes nothing to R2.

A mismatch says the published number and this week's re-run, by the same
code, disagree: the bytes (fixed by the signed `sha256`), the published
record, or the environment the checks ran in has changed. Read the two
values before acting.

Why pinned is the default: the first run (2026-12-11) used the current
checks. Both live navaids editions were built 2026-11-26 and pass `SG-004`
in their records. The row floors for the holds tables (AER-6323) landed
2026-12-05, so the current checks fail those editions on `holds 0` and
`hold_limits 0`. That is drift in the catalogue, not in the packs, and it
would have kept the job red until the editions expired.

Every request either command makes sends its own user agent: the CDN
answers 403 to Python's default `urllib` one (`packtools.fetch.USER_AGENT`).

### Device acceptance (ACC-001)

pyEfis's own reader opens the pack and answers a fixed set of queries for
the kind: airports near five US cities, ident lookups, airway legs, road
and water features near fixed points, Class B airspace near the same five
cities, one terrain tile or mosaic level (`packtools/device_probe.py`).
A gnss pack is read by fix-gateway, so its probe runs fix-gateway's RAIM
reader beside a fix-gateway checkout (`FIXGW_SRC_DIR`) and checks it kept
every satellite and outage (RAIM1b, docs/gnss.md). No probe process sees the
signing key or the storage credentials (`report.PROBE_WITHHELD_ENV`).
The airspace reader sits in pyEfis's map package, whose `__init__` is the
map widget and imports PyQt6; the probe imports the reader module without
running that `__init__`, so the build host needs numpy but not Qt. The probe runs in its own process against
a separate pyEfis checkout (`--pyefis-src`, `PYEFIS_SRC_DIR`, or the
`src/` beside `PYEFIS_TOOLS_DIR`), the same way the builders run
`pyEfis/tools`; no pyEfis code is in this repo. If no checkout is available,
or its reader cannot be imported (for terrain the SVS reader needs PyQt6),
the check is `not-run` with the reason, and in a build record that blocks
the publish. The terrain query requires the grid side the tile's size
implies, not just a non-empty grid. The charts probe (SECT6) installs the
pack as the device does (`<pack id>/current/charts.pack`), opens it with
`map.chart_tiles.ChartTiles`, decodes the largest tile of every level, and
composes a window over it; the chart reader decodes PNGs with Qt, so this
probe needs PyQt6 (`charts.yml` installs it in the publish job).

### The v1 check catalogue

`packtool report --list-checks` prints every kind's checks with their
expectation and `cannot_catch` line; `packtools/report.py` is the source.
Thresholds are named constants at the top of that file.
Each check also names the DO-200B data quality attributes it protects
(`protects:`); the per-kind matrix, and the attributes no check covers, are
in [data_quality_requirements.md](data_quality_requirements.md).

**QA reviews the definitions and thresholds (AER-4102)** before any of them
gates a publish (plan section 4.4). The author proposes; QA decides what to
accept. QA's first verdict (catalogue v1 at `1913743`) was "changes
needed" for every kind; AER-4137 applies those changes and awaits QA's
re-verdict. `ROW-002`, `GEO-002` and `OSM-001`'s thresholds are accepted
only as provisional (`provisional` in the record).

Which checks apply:

| Applies to | Checks |
|---|---|
| Every kind | `PACK-001..004` identity, attribution and license, origin, sources; `ACC-001` device acceptance |
| SQLite packs | `SQL-001` quick_check; `ROW-001` no empty table (water declares `waterway_lines` empty by design); `ROW-002` row counts against the previous edition; `ROW-003` no table of the previous edition gone, unless `schema_version` changed |
| navdata, navaids | `SG-001..004`, the four `schema_guard` layers, persisted |
| obstacles | `OBS-001` row floor (the FAA DOF `schema_guard` contract runs at build time only; the report does not run `SG-001..004` for obstacles yet) |
| navdata, airports, navaids, obstacles, procedures | `GEO-001` valid coordinates; `UNQ-001` unique identifiers |
| FAA kinds | `GEO-002` points outside the US coverage envelope against the previous edition |
| navaids | `UNQ-002` identifiers the FAA reuses, against the previous edition |
| procedures | `PROC-TBL-001` every table the builder's schema creates is present, blocking, so a first edition with no `ROW-003` baseline still refuses a dropped table (AER-4598); `PROC-FIX-001` unresolved-fix legs, a warn on any leg outside the builder's `KNOWN_SOURCE_GAPS` (AER-5612; the builder itself refuses such a leg, so this catches a pack built without that gate); `PROC-AWY-001`, `PROC-AWY-002` airway idents and the AER-1979 area merge; `PROC-MSA-001` every source PS record stored (needs `--inputs`), `PROC-MSA-002` sectors tile 360 degrees, `PROC-MSA-003` altitude and radius bounds, `PROC-MSA-004` unresolved MSA centres (AER-4446); `PROC-MORA-001`..`003` Grid MORA cell count (30 per band, band floor), duplicate cells and value range, all blocking, and `PROC-MORA-004` the `UNK` cell count (AER-4447); `PROC-FAS-001` source `PP` records = stored FAS blocks + CRC drops, each drop named (needs `--inputs`), `PROC-FAS-002` every stored block's CRC re-computes from its record, `PROC-FAS-003` blocks with no approach, all three pending QA review (AER-5623, docs/fas_blocks.md); `PROC-GLD-001` and `PROC-DIFF-001` (`not-run`) |
| airspace | `ASP-001` every geometry a closed, simple polygon; `ASP-002` no sector floor above its ceiling; `ASP-003` CIFP sectors reconcile with the source `FAACIFP18` (exempt for an openAIP pack, which has no CIFP rows). AER-4445. `ASP-004` sectors sit where the source `FAACIFP18` and the NASR airports pack put them (needs `--inputs` and `--airports`; AER-7408, below). Reviewed by QA (AER-7394, AER-7408, below): accepted, and airspace is gated |
| navdata, airports | `XS-001` field elevation against Copernicus terrain (v2) |
| obstacles | `XS-002` obstacle base against Copernicus terrain (v2) |
| navdata, navaids, obstacles | `GLD-001` golden facts (v2) |
| terrain | `TER-001` member layout and sizes; `TER-002` tiles inside the region; `TER-006` no native tile of the previous edition missing; `TER-003` water masks (AER-2287); `TER-004` sampled elevation range; v2: `TER-005` spot heights against field elevations, `TER-007` every Copernicus tile in the region present, `TER-008` void share of every native tile |
| gnss | `GNSS-001` the mp-gnss/1 document whole, in a GPS orbit's range, the almanac 14 days old at most and the 14-day window; `GNSS-002` not older than the previous edition (first edition exempt). Both blocking. RAIM1b, docs/gnss.md |
| plates | `PLT-001` every chart record's PDF stored, every stored PDF a chart's, each one a PDF of the length and sha256 its row records; `PLT-002` chart records within 5% of the previous edition (first edition exempt; provisional). Both blocking. `ACC-001` through pyEfis's `PlateIndex` and plate renderer: two approaches per region found by CIFP ident and drawn, and their airport diagrams. `plate_georef` is declared empty for `ROW-001`. PLATEPUB1, docs/plates.md |
| charts | `CHT-001` registration: per chart, NASR's airports against where the built tiles draw them, with the SECT5 limits, and at least one chart judged (needs `--airports`; docs/charts.md); `CHT-002` the tiles held per tier and level equal `charts_index.json`'s counts. Both blocking. SECT6 |
| water, highways, rivers | `IDX-001` every R-tree indexes every row of its table, plus `rtreecheck` |
| water, highways, rivers | `OSM-001` counts per region (#17); v2: `OSM-002` counts per state or province, `OSM-006` length or summed polygon area per state or province; `OSM-004` bounding boxes; `OSM-005` coverage map (`not-run`, TV5); highways and rivers also `OSM-003` schema version (AER-1715) |
| rivers | `RIV-001` river and canal lines at or above their floors (half an observed build), and no other class; `RIV-002` every line ranked 1-3, rank 1 only on rivers, a rank-1 line within 2 km of eleven places on major rivers; `RIV-003` each of the 48 contiguous states and DC at or above half its count in an observed build. All blocking; `ACC-001` through pyEfis `HighwayDB`. makerplane-data#16, docs/rivers.md |
| cifp, magmodel | **Ungated** (`report.UNGATED`): the record is written with `gated: false`, and a build record of these kinds never clears the gate |

### The airspace catalogue: QA review (AER-7394)

QA reviewed `ASP-001`..`003` against
[data_quality_requirements.md](data_quality_requirements.md) and a local
build of cycle 2612 (2,867 rows, the same count as 2611). On 2612,
`ASP-001`, `ASP-002` and `ASP-003` pass, and each one does what its
`expected` line says. Mutations of the 2612 pack show what the three do not
cover:

| Defect injected into the 2612 pack | Caught by |
|---|---|
| 40 Class B/C/D rows deleted | `ASP-003` |
| latitude and longitude swapped in every ring | `ASP-001` (some positions fall out of range) |
| every longitude's sign flipped (west to east) | nothing |
| every sector moved 0.5 degrees north | nothing |
| every ring mirrored east-west about its own centre | nothing |
| feet MSL ceilings relabelled as flight levels | nothing |
| floor raised to equal the ceiling on half the Class B/C/D sectors | nothing |

**Verdict: not yet accepted as a gate.** For airspace, position is the
data: a pilot uses a sector's boundary to know whether they are inside
it. Every other FAA kind with positions has a check that puts them
somewhere checkable (`GEO-002`, `GLD-001`, `PROC-GLD-001`). The airspace
catalogue has none: its only accuracy check is `ASP-002`. The FAA ADDS
differential in [airspace_cifp.md](airspace_cifp.md) is a one-time
script, not a gate, so a regression in a later cycle would not be seen.

The missing check is a position check. Proposed as `ASP-004`; it is not
added here. Its suggested shape: every Class B, C and D airspace contains
the reference point of the airport it is named for, taken from a source
other than CIFP (the NASR airport, as the `airports-conus` pack carries
it), and every vertex falls inside the US coverage envelope. Measured on
2612 against `airports-conus` 2612, for feasibility only:

- 662 of the 696 Class B/C/D airspaces have an ARP in that pack. The
  other 34 are Alaskan airports, which the pack does not cover.
- The ARP falls inside one of its airspace's sectors for 655 of the 662.
  The 7 outside are KBGR (the source discrepancy, see
  [airspace_cifp.md](airspace_cifp.md)), three Canadian airports whose
  airspace reaches into the US (CYVR, CYXX, CYAM), and KINS, KBIF and
  KNWL, which are not yet explained. The check would need a declared,
  by-identity list for the cases that are right as published, the same
  way `TER-002` declares its mosaic pack.
- Injected defects: the longitude sign flip puts 662 of 662 ARPs outside
  their airspace, and a 0.1 degree (6 NM) shift puts 508 outside. A ring
  mirrored about its centre moves only 5 more, because most surface areas
  are circles around the airport.

Two smaller findings, for the same follow-on:

- `ASP-002` accepts a floor equal to its ceiling at any height. On 2612
  all 16 such rows are surface-to-surface holes (`zero_height`). A sector
  with an equal non-zero floor and ceiling has no source convention that
  explains it, so `ASP-002` could fail it.
- `ACC-001` runs pyEfis's airspace reader (above). Its declared
  `no-reader` exemption ended with AIRSP4b (AER-7612).

When `ASP-004` lands and QA accepts it, `airspace` leaves `UNGATED`.
(It has: QA accepted `ASP-004` on AER-7408, below.)

### `ASP-004`: sector position (AER-7408)

**QA's verdict (AER-7408, 2026-12-06): accepted at `fbbffb8`**, after one
change (rows the check could not match to a source sector, below). QA
rebuilt 2612 from its own inputs (byte-identical pack) and ran 15 cases
with its own harness; the clean build passes and all 14 mutations fail.
`airspace` has left `UNGATED`. Whether `airspace-conus` publishes is still
`implemented=False` in `sources.py`, the first-publish approval.

`ASP-004` is the position check QA asked for. It is blocking, and it has
three parts. Each one uses a reference that is not the pack:

1. **Source vertices.** Every boundary vertex `FAACIFP18` publishes (read
   from `--inputs`, as `ASP-003` reads it) must lie within 0.01 NM of the
   stored ring. 0.01 NM is the builder's arc densify tolerance. For a
   circle sector, every ring point must lie within 0.01 NM of the published
   radius about the published origin. The builder puts each vertex on the
   ring, so on 2612 the worst offset is 0.0022 NM, from an out-and-back
   spike the builder removes (KOKC). This part catches a mirrored or
   shifted ring, and it is the only part that covers special-use (`UR`)
   sectors. Every CIFP row must match a source sector by id, and every
   source sector must have a row; either kind of mismatch fails the check.
   Without that, a row whose id drifted from the format the check rebuilds
   would never be looked at. QA showed this on #310: with a space added to
   every `UR` id and those sectors moved 30 NM north, `ASP-001` to `ASP-004`
   all passed. The check now fails that case, reporting 1,281 of 2,867
   rows checked. The measured line opens with how many rows were checked.
2. **US envelope.** Every Class B/C/D vertex must lie inside
   `report.US_ENVELOPE`. Part 1 shares the ARINC coordinate decoder with
   the builder, so a decoder sign error moves the source and the ring
   together and part 1 passes. This part catches that case. `UR` sectors
   are counted, not judged: 36 real warning areas on 2612 lie offshore,
   beyond the envelope.
3. **NASR airports.** Each Class B/C/D airspace (one ARINC airspace:
   section, region, type and centre) must contain its airport's reference
   point. The point comes from the NASR airports pack (`--airports`,
   `airports-conus`), not from CIFP. The two products use different ids.
   In K1-K7 the ICAO id is "K" plus the FAA location id. Outside CONUS the
   first letter is dropped only when the airport is in the state the
   region names: PABE is Bethel AK, and must not match ABE (Allentown PA).
   At least 90% of CONUS airspaces must find their airport, or the check
   fails, so a reference that stops matching cannot pass on no airports.

**On 2612** (local build, 2,867 rows, against `airports-conus` 2612, the
live published pack, sha256 `4d92db79...`), `ASP-004` passes:

- 2,867 of 2,867 rows were checked against their source sector, and 0 of
  them are off their source vertices.
- 0 Class B/C/D sectors are outside the envelope.
- 666 of 675 matched airports are inside their airspace, and 668 of 668
  CONUS airspaces matched. 0 airports are outside apart from the 9 declared
  exceptions below.

The record is
[images/aer-7408/airspace-conus-2612.report.json](images/aer-7408/airspace-conus-2612.report.json).

**QA's mutations, on that build** (`python -m tests.asp_mutations`, table in
[images/aer-7408/asp004_mutations_2612.md](images/aer-7408/asp004_mutations_2612.md)):

| Defect injected into the 2612 pack | `ASP-004` | What caught it |
|---|---|---|
| none | pass | |
| every longitude's sign flipped | fail | 2,867 sectors off source; 1,281 Class B/C/D sectors outside the envelope; 666 airports outside |
| every sector moved 0.5 degrees north | fail | 2,867 sectors off source (30 NM); 660 airports outside |
| every ring mirrored east-west about its own centre | fail | 2,301 sectors off source; 2 airports outside. Of the other 566, 511 are circles, which a mirror leaves unchanged; the published vertices of the rest still land on the mirrored ring within 0.01 NM |
| KSBA Class C alone moved 6 NM north | fail | both KSBA sectors off source (6.00 and at least 1.68 NM). The airport is still inside the moved outer shelf, so part 3 alone would have missed this |

The unit tests run the same mutations on the committed fixture
(`tests/test_build_airspace_cifp.py`). They also cover a 6 NM shift of R-2508,
which has no airport, and a decoder that flips longitude in the source too:
part 1 passes there, and parts 2 and 3 fail it.

**Declared exceptions** (`report.ASP_ARP_EXCEPTIONS`). These are declared by
identity, the way `TER-002` declares the mosaic pack. Each one gives its
reason and says when to remove it. They excuse only part 3: the vertices of
each one are still tested.

| Airspace | Why the airport is outside | ADDS |
|---|---|---|
| KBGR Class C | CIFP codes sector A's arc counter-clockwise, so the surface area is a small notch ([airspace_cifp.md](airspace_cifp.md)). A source error | airport **inside** (ADDS draws the 5 NM surface area) |
| CYVR Class C | Vancouver: the record is only the part inside the US, south of 49 N | outside |
| CYXX Class D | Abbotsford (Lynden - Abbotsford): only the part inside the US, south of 49 N | no Class D under that id |
| CYAM Class D | Sault Ste Marie, Ontario: only the part of its 5 NM circle south of the St Marys River, the border | no Class D under that id |
| KINS Class D | Creech AFB lies inside R-4806W (surface to unlimited); the Class D is the part of its 5 NM circle south of 36 35 N | outside |
| KBIF Class D | Biggs AAF lies inside the El Paso Class C surface area (KELP A); the Class D is the part beyond El Paso's 5 NM circle | outside ("EL PASO CLASS D2") |
| KNWL Class D | Waldron NOLF lies inside the Corpus Christi NAS Class D (KNGP A); the Class D is the part beyond KNGP's 4.3 NM circle | outside |
| KSEA Class D | two Class D areas filed under Sea-Tac beside the Seattle Class B surface area, which holds the airport | outside ("CLASS D1") |
| KLAX Class D | two Class D areas filed under LAX, north and south of the Los Angeles Class B surface area, which holds the airport | outside |

QA's feasibility run found 7 outside. This run finds 9 because it judges
each ARINC airspace on its own: the KSEA and KLAX Class D areas are separate
airspaces from their Class B, which does contain the airport. KINS, KBIF and
KNWL were unexplained before. Each one is a Class D drawn around another
airspace that holds the airport. In the FAA's ADDS data, which is built from
NASR rather than CIFP, the airport is outside the same airspace for all
seven airspaces ADDS carries under that id and class.
`scripts/asp004_adds_check.py` makes that comparison; its output is in
[images/aer-7408/asp004_adds_exceptions.md](images/aer-7408/asp004_adds_exceptions.md).

An exception that stops applying makes `ASP-004` **warn**. That happens if
the airport is found inside again (the FAA corrects KBGR), or if the
airspace or the airport is gone. A warn stops a publish until a person
writes a build note, so a stale exception cannot go on excusing an airspace
unnoticed.

**What it cannot catch** (its `cannot_catch` line, in short):

- A boundary drawn wrong between correct vertices, such as an arc swept the
  wrong way round (KBGR). Part 1 passes it; part 3 catches it only when the
  airport ends up outside.
- An error the CIFP itself carries, since the CIFP is the reference for part 1.
- A decoder error that stays inside the envelope, on `UR` sectors, which
  have no airport to check against. The same goes for the 27 of 702 Class
  B/C/D airspaces whose airport no id rule matches (Alaska, Hawaii, Puerto
  Rico, USVI, Guam).
- A shift smaller than 0.01 NM.
- An openAIP pack: `ASP-004` is `not-run` there, a declared exemption.

**The new gate input.** `ASP-004` needs `--airports`, and without it the
check does not run, which blocks. `run_cyclical` therefore gives the
airspace gate the `airports-conus` pack of the same cycle
(`run_cyclical.AIRSPACE_REFERENCE`). It takes the pack from this run's
working manifest: either the verified live manifest, or a pack built and
uploaded earlier in the same run (`airports-conus` comes before
`airspace-conus` in `SOURCES`). It downloads the pack from the store and
checks it against that entry's sha256. If no such pack exists, the
airspace pack is refused. This runs nightly since `airspace-conus` was
implemented (AER-4495).

### Catalogue v2 (TV7)

Plan section 4.3's remaining checks: independent-source comparisons, a
golden-facts file open to pull requests, per-state diffs with maps for the
OSM packs, and the fuller terrain checks.

**QA's verdict (AER-4584 and AER-4597, 2026-11-01).** `GLD-001`,
`TER-007` and `TER-008` gate a publish: they are non-blocking, so a warn
needs a build note. `OSM-002` and `OSM-006` gate as blocking checks. The rest still carry `Check.review` (`report.V2_REVIEW`): the record
shows `pending_review` and `publish_blockers` passes over the check (not on
a warn without a note, not on a fail, not when it raised or is missing from
an older record). Removing `review` is QA's call:

- `XS-001`, `XS-002`, `TER-005`: accepted; `review` comes off in the change
  that wires `--terrain` and `--airports` into the gate, which must show the
  new-outlier counts across two consecutive editions.
- `OSM-002`, `OSM-006`: blocking, like `OSM-001`, so a state at zero stops
  a publish (as first written they were non-blocking, and a `fail` from a
  non-blocking check never blocks: the #17 case would have published).
  Cleared by QA on re-review (AER-4597).
- `TER-009` (water mask against samples at or below 0 m) was **withdrawn**:
  QA rejected the definition. Coastal marsh that rounds to 0 m in the
  integer-metre surface model read as sea, and a real defect (the `.wmask`
  leaves the tile's border posts unset even in open ocean) scored 96% and
  passed. A redefined check needs a sea reference that is not quantized
  elevation and must judge the border ring on its own.

| Check | Kind | Compares | Needs |
|---|---|---|---|
| `XS-001` | navdata, airports | Field elevation against Copernicus terrain at the ARP (bilinear between the four posts around it) | `--terrain` |
| `XS-002` | obstacles | Obstacle base (`amsl_ft - agl_ft`) against Copernicus terrain | `--terrain` |
| `TER-005` | terrain | The same as XS-001, from the terrain side: this pack's tiles under each airport of an airports pack | `--airports` |
| `GLD-001` | navdata, navaids, obstacles | Each fact in `packtools/data/golden_facts.yaml` for the kind ([golden_facts.md](golden_facts.md)) | nothing |
| `TER-007` | terrain | Native tiles against every GLO-30 tile that exists inside the region (`packtools/data/glo30_tiles.txt`, from the Copernicus tile list) | nothing |
| `TER-008` | terrain | Void share of every native tile, not a sample | nothing |
| `OSM-002` | water, highways, rivers | Feature counts per US state, Canadian province and Mexican state against the previous edition | `--previous` |
| `OSM-006` | water, highways, rivers | Line length (km), or the sum of stored polygon areas (km2), per state or province against the previous edition | `--previous` |

`--terrain` takes a terrain pack, a directory of `<N44>/<N44W122>.hgt`
tiles, or the `https://` URL of a published pack, and may be repeated (the
eight live regional packs cover every airport in airports-conus). A URL is
read by HTTP range request, one tile at a time (about 4 MB each), each
member checked against its zip CRC-32 and pinned to the object the first
request saw with `If-Match`. The pack's own sha256 is not checked that way,
so the record names the terrain it used (`metrics.XS-001.terrain`) but does
not bind it.

**How XS-001, XS-002 and TER-005 judge.** Copernicus is a surface model
(trees, buildings, rooftop helipads) on 30 m posts, and a wrong FAA value
looks the same as a wrong tile. So the checks do not call either side
wrong. They list every point beyond the outlier bound (500 ft) in
`metrics`, and warn when the median difference is beyond 50 ft (something
systematic: units, datum, swapped coordinates) or when a point is beyond
the bound that was not beyond it in the previous edition. The outliers
the previous edition had are carried forward and listed, not accepted.

Baseline, measured on 2026-11-01 against the eight live 2024edr1 terrain
packs:

| Pack | Compared | Median abs. difference | p95 | p99 | Beyond 500 ft |
|---|---|---|---|---|---|
| airports-conus 2612, field elevation | 19,294 of 19,450 | 8.8 ft | 70 ft | 196 ft | 51 |
| obstacles-conus 261001, AMSL minus AGL | 652,659 of 657,181 | 3.4 ft | 23 ft | 53 ft | 95 |

| terrain-us-central 2024edr1 (TER-005), field elevation | 5,902 of 5,902 | 7.4 ft | 46 ft | | 9 |

Most of the airport outliers are hospital heliports whose FAA elevation
looks like it lost a digit (IA09 Grinnell, 18 ft on terrain of about
1,015 ft). Most of the obstacle outliers are Mexican and Canadian DOF
entries. Neither list is a finding about our builds.

On the same terrain-us-central pack, TER-007 found all 311 expected tiles,
TER-008 no tile with any void. (The withdrawn TER-009 warned on five Gulf
coast tiles there; QA traced that to marsh at 0 m, see above.)

**OSM-002 and OSM-006** bin each feature by the centre of its bounding box
against Natural Earth 1:10m state and province boundaries, simplified to
about 1 km (`packtools/data/admin1_na.json`, made by
`scripts/make_admin1.py`). Natural Earth leaves bays out of its land
polygons, so a point in none takes the nearest state within 0.1 degree;
what is still in none is binned `outside` and not judged. Both editions
are binned with the same file, so a border approximation moves nothing
between them; a change to the file does, so land one with a note.
Counting catches a state that loses features; lengths and areas also catch
features that shrank (a simplification bug), which counts cannot see. For
polygons the figure is the **sum of stored polygon areas, not water area**:
water packs store overlapping polygons (QA measured 231,605 km2 of `water`
rows inside a 147,000 km2 box over Lake Michigan), so overlaps count each
time and a lost polygon that another overlaps shows as a smaller drop or
none. Relative change between editions is still meaningful, since both are
summed the same way.

Both are blocking. A previous edition whose record predates the per-state
checks (has no OSM-002/OSM-006 entry at all) is a declared exemption
(`no-previous-metric`): every live record does, and without it the first
gated build would be refused, and so would every build after it, because a
refused record never becomes the previous edition. The record carries the
metrics, so the next edition is judged. A v2 record that lists the check
but holds no metric (it raised) is not exempt (`previous-metric-missing`),
and a missing `--previous` is not an exemption either.

A **retro** record written under catalogue v1 is the exception the
paragraph above missed: it lists OSM-002 as a `not-run` placeholder
("planned for catalogue v2") with no metric, so it is neither exempt nor
comparable, and the next build of that id was refused (`water-na`
2026q2r6, AER-4676). When the previous edition's bound record is `retro`
and lacks an OSM-002/OSM-006 metric, the gate reports on that edition's
pack instead (sha256-checked against the signed manifest, as for an
edition with no record), so the checks run against real per-state
figures. A `build` record is never replaced this way.

Accepted residual (QA and Elon, AER-4597): each OSM pack id's first gated
edition is judged per region only (OSM-001), so a single state at zero
inside a growing region would publish that once. Closing it means the gate
re-reports the previous pack whenever its record lacks the metric, about
1,000 s plus a 3 GB fetch on a water build, for one edition per id; judged
not worth it.

**Diff maps.** The report page of an OSM edition draws one map per table
for OSM-002 and OSM-006: each state coloured by its change against the
previous edition, red for losses and blue for gains, with a direct label,
a tooltip and a table of the same numbers (`packtools/diffmap.py`).
`packtool diffmap` writes the same figures for two records as one HTML
page. Attribution: OpenStreetMap contributors (ODbL), boundaries Natural
Earth (public domain).

Not wired into the publish paths yet: the gate passes no `--terrain` or
`--airports`, so XS-001, XS-002 and TER-005 are `not-run` with a declared
reason in gate-written records. GLD-001, TER-007, TER-008 and OSM-002/006 need
no extra input and run there today; GLD-001, TER-007 and TER-008 gate.

## The publish gate (TV3)

Every path that adds a pack to the live manifest runs the gate
(`packtools/gate.py`) on the exact file it is about to upload, before the
manifest is signed: the cyclical run (`run_cyclical`) and everything that
calls `packtools.publish.publish` (`build-pack --upload` for roads and
water, `make-terrain --upload` from the QNAP entrypoint, `make-plates
--upload`). In order:

1. **Verify the live manifest.** Its signature is checked against the
   signing key before anything is decided from it. A missing or bad
   signature stops the publish.
2. **Refuse an (id, cycle) already listed.** A published record is
   immutable, so a rebuild publishes under a new cycle tag.
   `make-terrain --upload` skips a region already listed at the edition, the
   way the cyclical run skips a present cycle.
3. **Check the entry against the file.** The entry's `sha256` and `bytes`
   must match it.
4. **Find the previous edition in the signed live manifest, and nowhere
   else.**
   - No edition of the id listed (and none accepted earlier in the same
     run): this is a first edition (`--first-edition`).
   - Otherwise the newest edition ranked below this one is the previous one.
     The gate reads its bound record (hash-checked against `report_sha256`).
     For an edition published before records existed, it reports on that
     edition's pack instead (hash-checked against `sha256`).
   - Listed but unreadable: there is no previous record, and not a first
     edition either, so every blocking delta check blocks.
   - Nothing in config, and no flag on a scheduled run, can declare a first
     edition.
5. **Write the record in this job, from these bytes.** It runs with the
   device probe on and with the build notes the person who started the run
   wrote. A note key is `CHECK` or `<pack id>:CHECK`; the cyclical run takes
   only `<pack id>@<cycle>:CHECK`, so a note cannot carry to the next
   cycle. A note naming no check in the kind's catalogue is refused.
6. **Judge it.** The record's `pack` (id, kind, cycle, sha256, bytes) must
   equal the file being signed, hashed again after the checks ran. The
   record must pass `validate_report`. Then `publish_blockers` decides,
   taking the check set and the `blocking` flags from the catalogue, not
   from the record.

An **accepted** pack's record is uploaded to
`reports/<id>/<cycle>/report.json`, then the pack, and the manifest entry
gets `report_url`, `report_sha256`, `origin` and `build_commit` before the
manifest is signed. A **refused** pack's record is uploaded with `record:
rejected` to `reports/rejected/<id>/<cycle>/<built.at>-<sha12>/report.json`.
Nothing else is written. When one publish carries several packs, nothing is
published unless every pack is accepted.

Every write of the manifest, retract and license backfill included, goes
through `publish.sign_and_put`. It calls `manifest.validate(obj,
previous=live)`, which refuses two things:

- a new entry without a record;
- a changed `report_url` or `report_sha256` on an entry the live manifest
  had already bound to a record.

**Build notes come only from a person.** The scheduled cyclical run has
none, so a check that warns refuses its pack every night until someone who
has looked at the warn dispatches `cyclical.yml` by hand with `notes`
(`{"procedures-conus@2612:ROW-002": "why"}`). `roads.yml` and `water.yml`
take a `notes` input. The terrain entrypoint reads
`$PACK_OUT/build-notes-$EDITION.txt`, a file named for the edition.

**Job summaries** are rendered from the records: `summary.record_markdown`,
in `run_cyclical` and in `packtool job-summary --records <out>/reports`. A
run that stopped before any pack reached the gate says it has no record.

## Retro records (TV4)

`packtool retro` (`packtools/retro.py`) gives every live manifest entry that
has no record a `retro` one, one pack at a time, from the published bytes.
On the QNAP it runs as `packtools/cloud/retro.sh`
(`docker-compose.retro.yml`, memory capped, sharing the terrain build's
lock so the two never run together). Per entry, oldest edition of each id
first:

1. download the pack and check its sha256 and size against the **signed**
   live manifest; a mismatch is an error and nothing is written for it;
2. run the kind's catalogue as a `retro` record, with the device probe;
3. upload `reports/<id>/<cycle>/report.json` and bind it: reload the signed
   manifest, fill the entry's `report_url` and `report_sha256` (and a blank
   `origin` and `notice`), and re-sign through `publish.sign_and_put`;
4. write `schema/<kind>.json` from the open pack (below);
5. delete the pack before the next.

What the record finds is published as found, failures included. Nothing
retracts, re-publishes or edits a pack; the run lists every `fail` in its
summary for a person to decide on.

**What a retro record says.**

- `built`: `at`, `builder_refs`, `run_url` and `runner` are `null`/empty;
  `commit` is the entry's `build_commit`, which no pre-gate entry has, so
  `null`. `built` never names the code that wrote the retro record.
- `retro` (optional top-level object, retro records only): `written_at`,
  `commit` (the makerplane-data commit that wrote the record), `probe_refs`
  (the pyEfis commit the device probe ran), `run_url`, `runner`.
- `sources` is empty, and PACK-004 is `not-run` with the note that the
  inputs were not recorded when the edition was built.
- `previous` is the edition ranked just below in the signed manifest, read
  from its bound record (the run does the older one first). With none, the
  delta checks are `not-run` (`no-previous`). A retro record never claims
  `first-edition`: editions older than the listed ones were pruned.

**The binding exception.** `manifest.validate(obj, previous=..., retro=...)`
refuses any change to an existing binding, and refuses a new binding on an
entry `previous` listed without one -- unless `retro` carries that entry's
record bytes, and those bytes hash to the new `report_sha256`, say `record:
retro`, and describe the entry's unchanged sha256, size and url. A `retro`
record offered for an entry that is new, already bound, or not bound in the
write is refused too. `sign_and_put` passes `retro` through, so there is no
side route: a build record reaches the manifest only with a new
`(id, cycle)`, through the gate.

The run is re-runnable: a bound entry is not pending. Every manifest write
is a compare-and-set (`packtools.publish.commit`, MANIFEST1): a writer that
read the manifest before another one signed re-reads, re-applies its edit
and retries, so a publish that overlaps a bind no longer drops it. The run
still re-reads the manifest at the end and reports any binding it cannot
find as an error; a re-run binds it again.

The report page of a retro record says it was written after publication,
and lists what today's gate would refuse it for as a new build, leaving out
"record is retro" (true of every retro record).

**Pack formats (`schema/<kind>.json`, makerplane-data#137).** While a pack is
open the run also writes its format, `pack-schema/1` (`packtools/packschema.py`):
each table's `sqlite_master` statement verbatim (inline DDL comments
survive), `PRAGMA table_info`, indexes, R-trees (their shadow tables folded
under them), the `pack_meta` keys and `schema_version`, and the pack id and
cycle it came from; for a zip pack, the member layout by name pattern. A kind
with several ids (terrain) gets the file of the last one processed, which
`from` names. Rendering it is #137's job.

Dry run, no credentials, nothing written to the bucket:

```bash
packtool retro --dry-run --from-url https://navdata.aerocommons.org \
    --only airports-conus,procedures-conus --no-device --out /tmp/retro
```

## Report pages (TV5)

`packtool report-site` (`packtools/reportsite.py`) renders the public pages
from the records in the bucket. It never writes a record; it owns only:

```
reports/index.json                   per-edition tally the catalog line reads
reports/index.html                   every pack with a record
reports/check.html                   check it yourself (the --check walk-through)
reports/<id>/index.html              history: editions, row-count trends, check status over time
reports/<id>/<cycle>/report.html     one edition, with the standing text below
```

`site.yml` runs it after `deploy-site` and daily at 11:20 UTC, so a record a
publish path uploads gets its page with no deploy. A catalog row whose edition
has no record says "No test report yet for this edition."; it is not hidden.

Before rendering, every string in a record is scrubbed of local paths, IP
addresses, internal hostnames and links to non-public hosts. Links are drawn
only to an allowlist of public hosts, so a board id such as `AER-1979`
appears as bare text. The build fails, and writes nothing, if any page
carries a banned word outside the standing text and the notice, or a host
detail the scrub missed.

Preview locally from the committed fixture records:

```bash
packtool report-site --from tests/fixtures/report_site --out /tmp/preview
python -m http.server -d /tmp/preview      # then open /index.html
```

## Manifest fields

`PackEntry` (`packtools/manifest.py`) gains five fields. All are additive and
default to `""`, with no `manifest_version` bump -- the same pattern as
`license`/`license_url` (AER-546/547).

| Field | Meaning |
|---|---|
| `report_url` | Absolute URL of this edition's `report.json`. |
| `report_sha256` | sha256 of those exact bytes, 64 lowercase hex. |
| `origin` | `federal`, `agency`, `community` or `user-supplied` (`manifest.ORIGINS`; `docs/do200b_applicability.md` section 5). A pedigree label, not a quality score. |
| `notice` | `manifest.NOTICE`, verbatim. `PackEntry.from_pack` fills it by default. |
| `build_commit` | Full makerplane-data commit sha that built the pack. |

**The publish gate.** `validate(obj, previous=prior_manifest)` refuses any
entry whose `(id, cycle)` is not in `prior_manifest` unless it has a
`report_url`, a 64-hex `report_sha256` and a non-empty `notice` (and, if
`origin` is set, one of the three values). Entries already published stay
valid without any of these; their records arrive as `retro` reports (TV4,
bound under the narrow exception in "Retro records (TV4)").
The publish paths start passing `previous` when TV3 gives them a report to
publish -- passing it before then would refuse every nightly build.

**Devices.** The device parse path calls `validate` without `previous` and
never looks at these fields, and `PackEntry.from_dict` drops any field it
does not know. So a device released before these fields existed reads a
manifest that has them exactly as it reads one that does not
(`tests/test_pi_updater.py::test_device_ignores_unknown_manifest_fields`).

## Wording

Every string a report, a renderer or a manifest field carries follows plan
section 4.7. It is evidence. These words are never used about a pack or a
check result: verified, certified, approved, safe, compliant, airworthy.

The page block every rendered report carries ("What this report is and is
not") is the long form in plan section 4.7, verbatim.

## Example

The plan's sketch for `procedures-conus` 2611. Row counts are the real values
measured 2026-10-28; sha fields and the check list are placeholders.

```json
{
  "schema": "pack-report/1",
  "record": "build",
  "pack": {"id": "procedures-conus", "kind": "procedures", "cycle": "2611",
           "sha256": "<64 hex>", "bytes": 21798912, "schema_version": "1"},
  "origin": "federal",
  "built": {"at": "2026-10-28T03:10:00Z", "repo": "billmallard/makerplane-data",
            "commit": "<40 hex>", "builder_refs": {"pyEfis": "<40 hex>"},
            "run_url": "https://github.com/billmallard/makerplane-data/actions/runs/<id>",
            "runner": "github-hosted"},
  "sources": [{"name": "FAA CIFP", "edition": "2611", "url": "<url>",
               "retrieved": "2026-10-28T03:00:00Z", "sha256": "<64 hex>"}],
  "previous": {"cycle": "2610", "sha256": "<64 hex>"},
  "checks": [
    {"id": "PROC-AWY-002", "title": "Airway idents unique per area code",
     "status": "pass", "blocking": true, "measured": 0, "expected": "0 collisions",
     "cannot_catch": "An airway whose legs are all present but in the wrong order.",
     "since": "AER-1979"},
    {"id": "PROC-DIFF-001", "title": "Independent differential against a commercial database",
     "status": "not-run", "blocking": false, "measured": null,
     "expected": "no unexplained differences",
     "cannot_catch": "Errors shared by both databases.",
     "note": "Not yet run (AER-1702)."}
  ],
  "tables": {"airways": {"rows": 1244, "prev": 1504},
             "airway_legs": {"rows": 16960, "prev": 19391}},
  "summary": {"pass": 1, "warn": 0, "fail": 0, "not_run": 1},
  "notice": "Experimental / Amateur-Built use only. Not certified. This data is provided as-is with no warranty and any use of the data is at your own risk."
}
```
