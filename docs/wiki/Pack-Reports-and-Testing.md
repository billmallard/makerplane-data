# Pack Reports and Testing

Every published pack has a test record: the checks that were run on it, what
each one measured, and what each one cannot catch. The records are public, the
code that writes them is public, and anyone can re-run them on the pack they
downloaded. This page explains what a record says and how to use it. The pages
that show the records are on [[The navdata Website]].

A test record is evidence, not a certification. Passing every check does not
mean the data is correct, complete or current. Every record says so, and the
`cannot_catch` field on each check says exactly where its blind spot is.

## The record: `pack-report/1`

Each edition's record is at `reports/<id>/<cycle>/report.json`, and the catalog
entry carries its URL and SHA-256 (`report_url`, `report_sha256`), so the record
is covered by the catalog signature
([`packtools/report.py`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/report.py),
[`docs/pack_report.md`](https://github.com/billmallard/makerplane-data/blob/dev/docs/pack_report.md)).

| Field | What it holds |
|---|---|
| `record` | `build` (written by the publish gate), `retro` (written later from the published bytes), or `rejected` |
| `pack` | id, kind, cycle, SHA-256, size and `schema_version` |
| `origin` | `federal`, `agency`, `community` or `user-supplied` |
| `built` | When, from which commit, the builder commits, the Actions run, and the runner: `github-hosted`, `self-hosted` or `local` |
| `sources` | The upstream files the build read, each with its edition and SHA-256 |
| `previous` | The edition it was compared against |
| `checks` | One entry per check, below |
| `tables` | Row counts per table, this edition and the previous one |
| `summary` | Counts of pass, warn, fail and not run |
| `notice` | The standing notice |

Each check carries `id`, `title`, `status` (`pass`, `warn`, `fail`,
`not-run`), whether it is `blocking`, what it `measured` and `expected`, and
`cannot_catch`. A check that did not run says why, and a warning accepted by a
person carries their build note.

### Build records and retro records

The publish gate writes a `build` record before the pack is signed; see
[[Building and Publishing Packs]]. Editions published before the gate existed
got a `retro` record afterwards, written from the published bytes
([`packtools/retro.py`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/retro.py)).
A retro record cannot recover what was not kept, such as the upstream files, so
checks that need them show as not run. Its report page says so.

The check list grows. A report page also judges each edition against today's
list and says when today's gate would refuse it as a new build. That does not
take a published edition out of the catalog. It tells you which checks the
edition never had.

## The checks

The list depends on the kind
([`packtools/report.py`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/report.py)).
`packtool report --list-checks` prints it, with the DO-200B data quality
attributes each check protects (`protects:`); the per-kind matrix is
[`docs/data_quality_requirements.md`](https://github.com/billmallard/makerplane-data/blob/dev/docs/data_quality_requirements.md).
Blocking checks stop a publish when they fail. A check still awaiting review of its definition is marked
`pending_review` in the record: it runs and is shown, but never stops a
publish. The `PROC-FAS-*` checks, `TER-006`, `XS-001` and `XS-002` are in
that state.

| Group | Applies to | Checks |
|---|---|---|
| Every pack | all kinds | `PACK-001` header readable and names a known kind; `PACK-002` attribution and licence recorded; `PACK-003` origin recorded; `PACK-004` upstream sources recorded; `ACC-001` the device's own reader (pyEfis's; fix-gateway's for `gnss`) opens it and answers fixed lookups |
| Databases | SQLite kinds | `SQL-001` SQLite integrity check; `ROW-001` no empty table; `ROW-002` row counts within 10% of the previous edition, or a note; `ROW-003` no table of the previous edition missing |
| FAA input format | `navdata`, `navaids` | `SG-001` to `SG-004`, the schema guard's four layers |
| Coordinates | `navdata`, `airports`, `navaids`, `obstacles`, `procedures` | `GEO-001` coordinates valid and not at 0,0; `UNQ-001` identifiers that must be unique are unique; `GEO-002` points outside the US envelope, against the previous edition (FAA kinds) |
| Obstacles | `obstacles` | `OBS-001` at least 328,500 rows |
| Navaids | `navaids` | `UNQ-002` identifiers the FAA reuses, against the previous edition |
| Procedures | `procedures` | `PROC-TBL-001` tables present; airway, MSA and grid MORA consistency (`PROC-AWY-*`, `PROC-MSA-*`, `PROC-MORA-*`); `PROC-FIX-001` legs with a fix that could not be placed, outside the few the builder declares as gaps in the FAA file (the procedures build itself refuses any other); `PROC-FAS-001` to `PROC-FAS-003` final approach segment data blocks: every source block stored or named as a CRC drop, every stored block's CRC re-computes, and blocks with no approach in the pack; `PROC-DIFF-001` comparison against an independent database, not yet run |
| Terrain | `terrain` | `TER-001` to `TER-008`: tile files valid, inside the region, nothing lost from the previous edition, water masks present, elevation and voids sampled, every source tile present |
| Approach plates | `plates` | `PLT-001` every chart's PDF is stored, is a PDF, and matches its recorded length and sha256, and every stored PDF is a chart's; `PLT-002` chart records within 5% of the previous edition |
| VFR charts | `charts` | `CHT-001` each chart's airports drawn where NASR puts them (registration); `CHT-002` every tile the chart index counts is in the pack |
| OpenStreetMap | `water`, `highways` | `OSM-001`, `OSM-002`, `OSM-006` counts and length or area per region and per state; `OSM-004` bounding boxes; `IDX-001` spatial indexes cover every row; `OSM-003` highway columns match the schema version |
| Airspace | `airspace` | `ASP-001` every geometry is a closed, simple polygon; `ASP-002` no sector's floor above its ceiling; `ASP-003` one row per controlled and restrictive sector in the CIFP file the pack was built from; `ASP-004` every stored ring lies within tolerance of the vertices the CIFP publishes, Class B/C/D vertices sit inside the US envelope, and each Class B/C/D airspace contains its airport's reference point from the NASR airports pack (`--airports`) |
| GPS almanac and NANUs | `gnss` | `GNSS-001` the document is whole, every almanac value inside a GPS orbit's range, the almanac 14 days old at most, each outage well formed, the 14-day window; `GNSS-002` the almanac and newest NANU are not older than the previous edition's |
| Cross-source | several | `GLD-001` golden facts; `XS-001` airport elevations and `XS-002` obstacle bases against terrain (shown for review, never blocking) |

Kinds not yet allowed to publish (`rivers`, `cifp`, `magmodel`) can be
given a record, but it never clears the gate.

On an `airspace` pack, `ACC-001` opens the pack with pyEfis's own airspace
reader and asks for Class B sectors near five US metro areas
([`packtools/device_probe.py`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/device_probe.py)).
An airspace pack the reader cannot open fails like any other kind.

On a `plates` pack, `ACC-001` installs the pack as the device does and opens it
with pyEfis's plate reader. For two approaches per region it looks the plate up
by the CIFP approach ident, as the Flight Plan page's CHARTS key does, draws page
1 with the viewer's renderer and counts the ink, and finds the airport diagram.

## Re-run a report yourself

Everything a record says about a pack can be reproduced from the pack's bytes
with public code. The same steps are on the website at
[`/reports/check.html`](https://navdata.aerocommons.org/reports/check.html).

```bash
pip install "makerplane-data @ git+https://github.com/billmallard/makerplane-data"
curl -O https://navdata.aerocommons.org/packs/procedures-conus-2612.pack
packtool report --check procedures-conus-2612.pack
```

With no other arguments, `--check` fetches the signed catalog, checks its
signature, finds your file's entry by SHA-256, fetches that edition's record and
checks it against `report_sha256`. Then it re-runs every check and compares
status and measured values, row counts and pack identity. Each check prints as
reproduced, `MISMATCH`, not reproducible here (with the reason), or not run in
the record. It exits 1 on any mismatch. Offline, compare against a record you
saved with `--against report.json`.

Some checks need more than the pack. Comparing with the previous edition needs
that edition (`--previous OLD.pack`). The schema guard needs the FAA files the
build read. The device probe needs a pyEfis checkout (`--pyefis-src`).

### The weekly audit

`packtool report-audit` runs the same `--check` on every pack the signed
catalog lists, both editions of each id
([`packtools/audit.py`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/audit.py)).
It checks the catalog signature once, then for each pack checks the record
against `report_sha256` and the download against `sha256`, re-runs the
checks, and deletes the download. When the record's previous edition is
still in the catalog, its record is used, so the comparison checks reproduce
too.

Each record is re-run with the checks of the commit that wrote it (its
`built` or `retro` commit), so a check added since then does not fail an old
record. `--current-checks` runs today's checks instead, to ask whether
today's gate would still accept the pack. A record whose commit the clone
does not have is re-run with the current code, and the summary says so.

It skips, and lists with the reason, kinds that are not SQLite (terrain,
`gnss`, `magmodel`), any pack over `--max-bytes` (default 1 GB, which today
leaves out water), and any entry with no published record. It exits 1 on any
mismatch, or on a record or pack whose hash does not match. Other options:
`--only ID,ID`, `--cache DIR` (default `work/audit`), `--keep`, `--summary
FILE`, `--pyefis-src DIR` or `--no-device`, `--repo DIR`.

[`report-audit.yml`](https://github.com/billmallard/makerplane-data/blob/dev/.github/workflows/report-audit.yml)
runs it every Monday at 10:41 UTC, and by hand for a list of pack ids. It
only reads public files and writes nothing to the store.

### Which code built a pack

Packs built on GitHub-hosted runners carry a Sigstore build-provenance
attestation that names the workflow, commit and run that produced the file:

```bash
gh attestation verify highways-conus-2026q3r1.pack \
  --repo billmallard/makerplane-data \
  --signer-workflow billmallard/makerplane-data/.github/workflows/roads.yml \
  --deny-self-hosted-runners
```

The workflow is `cyclical.yml` for airports, navaids, obstacles, procedures and airspace,
`roads.yml` for roads, `water.yml` for water built on the runner, and
`charts.yml` for VFR charts. Terrain
and other packs built on a workstation have no attestation. For those, the
signed catalog and the test record are what you can check. An attestation says
which code made the bytes, not that the data is right.

## Known problems and the status file

A record never changes once it is signed. What happens to an edition later goes
in a separate, unsigned file beside it, `reports/<id>/<cycle>/status.json`
(schema `pack-status/1`), rewritten nightly
([`packtools/community.py`](https://github.com/billmallard/makerplane-data/blob/dev/packtools/community.py),
[`docs/community_loop.md`](https://github.com/billmallard/makerplane-data/blob/dev/docs/community_loop.md)):

| Field | Meaning |
|---|---|
| `state` | `current`, `pending` (not yet effective), `superseded`, `expired` or `retracted` |
| `state_reason` | Why |
| `listed` | Whether the signed catalog still lists the edition |
| `known_issues` | GitHub issues labelled for this pack: number, title, link, state, and the cycle they were reported against |
| `issues_url` | Where to see or open them |
| `signed` | Always `false`: this file is not covered by the signature |

### Reporting a data problem

If a pack disagrees with the official source, open a
[Data problem](https://github.com/billmallard/makerplane-data/issues/new?template=data_problem.yml)
issue. The form asks for the pack id, the edition, the location, what the pack
shows, and what the official source shows. When the issue is opened, a workflow
adds the `pack:<id>` label for each pack id named in the form. Labels are
created only from the signed catalog, every night, so a typo cannot create one.
The issue then appears in that edition's `known_issues`.

If you have run a pack on real hardware, the
[Tested on hardware](https://github.com/billmallard/makerplane-data/issues/new?template=tested_on_hardware.yml)
form records the outcome, the hardware, the software and the output of
`pyefis-data status`.
