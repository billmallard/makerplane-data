<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# The `gnss` pack: GPS almanac and NANUs for RAIM prediction

Status: **gated and built daily; first publish pending** (RAIM1, AER-6755;
RAIM1b, AER-8765). The builder, the JSON pack container, the device install,
the publish gate's gnss checks and the daily build are on `dev`. The daily
`cyclical.yml` run on `main` publishes `gnss-global` from the first run after
this reaches `main`. No `gnss` pack is in the live manifest yet.

## What it is for

RAIM prediction (fix-gateway `fixgw/raim/`, RAIM2; the flight-plan engine's
`FPLCMD RAIM`, RAIM3) has to place the GPS satellites at a future time and
leave out the ones the operators have said will be unusable. That needs two
inputs the receiver does not supply: a current **almanac** and the active
**NANUs** (Notice Advisory to Navstar Users). Both are free federal data from
the US Coast Guard Navigation Center (NAVCEN). Design: maos-workspace
`briefs/flight_plan_plan.md` section 3.3.2.

## Sources

| Data | URL | Notes |
|---|---|---|
| YUMA almanac | `https://navcen.uscg.gov/sites/default/files/gps/almanac/current_yuma.alm` | One record per PRN; the week is mod 1024 |
| Newest NANU | `https://navcen.uscg.gov/sites/default/files/gps/nanu/current_nanu.nnu` | One message only |
| Any NANU | `https://navcen.uscg.gov/sites/default/files/gps/nanu/<YYYY>/<YYYYNNN>.nnu` | Numbered densely from `<YYYY>001` |
| Each PRN's latest NANU | `https://navcen.uscg.gov/gps-constellation` | Only the `.nnu` links are read |

Use the `navcen.uscg.gov` host. `www.navcen.uscg.gov` answers some of these
paths with a 301 and others with a 403. NAVCEN data is a work of the US
federal government (17 U.S.C. 105). It carries no copyright in the US, and the
pack records it as `LicenseRef-US-Government-Work`.

The SEM almanac (`current_sem.al3`) has the same contents. The builder reads
YUMA only.

## How the NANUs are chosen

Walking back from the newest NANU by number, the builder stops at the first NANU
whose date-time group is more than 45 days old (`LOOKBACK_DAYS`). In January
the walk crosses into the previous year, and a binary search finds that year's
last number. A long-lived state that is older than the walk, such as an
UNUSUFN or a DECOM, comes from the constellation page's per-PRN links.

Superseding NANUs are resolved **by number, not by date-time group**. NAVCEN
has published an UNUSABLE (2026104, DTG 220629Z) whose DTG comes before the
UNUSUFN it closes (2026103, DTG 220937Z).

| Types | Effect on the outage list |
|---|---|
| FCSTDV, FCSTMX, FCSTUUFN, UNUSUFN, UNUNOREF, DECOM | adds its own window (no stop time if until further notice) |
| FCSTSUMM, FCSTRESCD, FCSTEXTD, UNUSABLE | replaces the window of the NANU it references |
| FCSTCANC | removes the window of the NANU it references |
| USABINIT | ends an open DECOM window on the same PRN with a different SVN (PRN reassigned) |
| GENERAL, LAUNCH, LEAPSEC | no window; the text is carried in `general` |

The type list is NAVCEN's "NANU Abbreviations and Descriptions" page, read
2026-11-27. A type outside it refuses the build. **GENERAL corrections are not
applied.** They are free text (2026001 corrects the dates of 2025090), so they
reach a person through `general` and never change `outages`.

## Fail-closed checks (the build, not the device)

A refused build publishes nothing. The last good pack keeps serving until it
expires. A build is refused for:

- an almanac record that has a missing, repeated or unknown field, or a value
  outside the range of a GPS orbit (for example sqrt(A) outside
  5100..5200 m^1/2, eccentricity above 0.03), a duplicate PRN, or records that
  disagree on the week or the TOA;
- fewer than 24 satellites;
- an almanac TOA more than 14 days before the build (NAVCEN's file is stale);
- a NANU whose header and NUMBER field disagree, whose JDAY does not match its
  calendar date, whose STOP is before its START, or whose type replaces or
  cancels another NANU without naming a reference;
- a gap in the NANU number sequence during the walk.

## The document (`mp-gnss/1`)

The pack is one JSON object, written with sorted keys and fixed separators so
the same inputs give the same bytes. `pack_meta` is a top-level key
(`packtools.packmeta.embed_json`).

```
schema        "mp-gnss/1"
generated     build time, UTC
almanac       format "yuma", origin "navcen", week (full), week_mod1024, toa_s,
              toa_gps (ISO; GPS time, which is ahead of UTC by the leap seconds, 18 s since 2017),
              satellites[]  prn, health, e, toa_s, i0, omega_dot, sqrt_a, omega0, w, m0, af0, af1
                            (YUMA units: rad, rad/s, m^1/2, s, s/s)
              sources[]     url, sha256, retrieved
nanu          latest, latest_dtg, considered[] (every NANU number read), lookback_days,
              outages[]     prn, svn, type, start, stop (null = until further notice), nanu, ref
              general[]     nanu, type, dtg, text
              sources[]     url, sha256, retrieved
license, license_url, attribution
pack_meta     id, kind "gnss", cycle, effective, expires, ...
```

The `almanac` and `nanu` sections are separable, and each carries its own
sources. A receiver that exports the broadcast almanac (RAIM7: subframes 4 and
5, or `$GPALM`) can be decoded into the same `almanac` object with a different
`origin`. The engine then uses whichever almanac is newer. NANUs are not
broadcast, so the `nanu` section only ever comes from this pack. A consumer
reports two ages: the almanac's (`almanac.toa_gps`) and the NANUs'
(`nanu.latest_dtg`).

`outages` keeps windows that are still open or that ended within the lookback.
A consumer filters by its own time window. A satellite with `health` other than
0 is unhealthy in the almanac whether or not a NANU names it.

## Currency

The cycle is the build date (`YYMMDD`). The pack expires 14 days later
(`cycles.daily_cycle`, the kind's `daily` cadence; `gnss.VALID_DAYS`; Bill accepted 14 days on 2026-11-27, AER-6755). The updater shows any pack as EXPIRES (white) within 7 days
of its expiry, and as EXPIRED (amber) after it. So a device that has gone a
week without a fresh pack shows white, and one that has gone two weeks shows
amber. It keeps using the pack either way. This is pack currency only. The
age limit for a RAIM prediction is RAIM3's setting (90 days by default, from
the GNX 375 guide).

## On the device

`pyefis-data` tracks the kind by default (`DEFAULT_TRACK_KINDS`) and installs
it like a single-file sqlite pack: verify the manifest signature, check the
sha256, move the file into `<root>/gnss/<cycle>/`, then flip the `current`
symlink. The path for fix-gateway to read is:

```
<root>/gnss/current/gnss.json          (/data/makerplane-data/gnss/current/gnss.json on the bench Pi)
```

fix-gateway has no pack reader yet (`briefs/architecture_audit.md` 2.2).
RAIM3 adds it, with this path as the default of its own config key.
`config_pull` injects nothing for this kind, because no fix-gateway setting
exists yet for it to fill in.

## Building one

```bash
packtool make-gnss --out work/gnss/gnss.json                         # live NAVCEN
packtool make-gnss --record tests/fixtures/gnss/<dir> --out ...      # live, and record every response
packtool make-gnss --fixture tests/fixtures/gnss/navcen-20261127 \
    --now 2026-11-27T16:00:00Z --out work/gnss/gnss.json             # replay a recording
packtool build-pack work/gnss/gnss.json --id gnss-global --kind gnss --sec keys/minisign.sec
```

`build-pack` sets the cycle, the expiry, the attribution and the licence for
this kind.

## The publish gate (RAIM1b)

A gnss pack goes through the same gate as every other kind
(`packtools/gate.py`, docs/pack_report.md). Beyond the common checks:

| Check | Blocking | What it does |
|---|---|---|
| `ACC-001` | yes | fix-gateway's own reader (`fixgw/raim/pack.py`, RAIM3) opens the pack in a separate process beside a fix-gateway checkout (`FIXGW_SRC_DIR`). It must keep every satellite and every outage window the pack holds, and read the same almanac time of applicability the builder resolved from the mod-1024 week |
| `GNSS-001` | yes | read from the pack's bytes: schema `mp-gnss/1`; at least 24 satellites (almanac entries, whatever their health: an almanac reporting the constellation unhealthy passes), unique PRNs, every almanac field present and inside the builder's GPS-orbit range; `toa_gps` equal to the full week plus `toa_s`, and -7 to 14 days before `generated`; every outage on PRN 1-32, from a window-setting NANU the build considered, stop not before start; NAVCEN sources with a sha256 in both sections; the cycle is the effective date, expiring 14 days later |
| `GNSS-002` | yes (first edition exempt) | the almanac TOA and the newest NANU number are each at or after the previous edition's. A signature proves who signed, not when; this keeps a step back in time out of the manifest |

`PACK-004` lists every NAVCEN file the build read, each with its sha256: the
almanac (its week and TOA as the edition), each NANU (its number), and the
constellation page (when it was read). `GNSS-002`'s metric is written by
`GNSS-001`, so a previous edition read back from its pack is judged as well as
one read from its record.

The probe runs another repo's code, so `run_device_probe` withholds the
signing key and the storage credentials from its environment
(`report.PROBE_WITHHELD_ENV`). That narrows what a reader can read; it is not
a sandbox.

## The daily build

`gnss-global` is a source of the daily run (`packtools/sources.py`, cadence
`daily`), per Bill (2026-11-27): the same run as the navigation data, not a
workflow of its own. `run_cyclical` builds it with `packtools.gnss` rather
than through `BUILDERS`, because the builder walks NAVCEN's NANU numbers
itself. `cyclical.yml` checks out `billmallard/fix-gateway@dev`
(`FIXGW_REPO`, `FIXGW_REF`) for `ACC-001`.

- One pack a day. The cycle is the date, so a second run the same day skips,
  and the next day is judged against the published one. The manifest keeps the
  two newest (`prune_old_cycles(keep=2)`).
- A NAVCEN file the builder refuses turns the run red and publishes nothing.
  A network error is a warning, like an FAA cycle that is not out yet. In both
  cases the last good pack keeps serving until it expires.
- Every daily publish cuts a GitHub Release for its record (TV8). With gnss in
  the run there is one every day.
- Devices take it on their existing `pyefis-data.timer` pull. A device with
  `track_kinds: []` (the bench Pi) installs it only when `gnss-global` is in
  its `packs` list.

## Test build, 2026-12-23

A live NAVCEN build, run through `CyclicalRunner` into a local store with a
key made for that one run (never the production key), was accepted by the
gate: 32 satellites, almanac TOA 2026-12-25T19:56:48Z (-2.1 days), 3 outage
windows, newest NANU 2026106, 37 sources, `ACC-001` 3/3 against fix-gateway
dev `dc4f52d`. Pack `gnss-global-261223`, 19,598 B, sha256 `16dfde21...7be6`.

On the bench Pi, the Pi's own `pyefis_data` (makerplane-data `dev`
`9623b8c`) installed that test-signed pack into a scratch root under `/tmp`
(not `/data/makerplane-data`). It verified the signature and the sha256 and
flipped `gnss/current` to `261223`, and status showed "GPS Almanac & NANUs,
current". The Pi's fix-gateway (`6aeae3b9`) read the installed file: 32
satellites, 3 exclusions. The production `pyefis-data` CLI trusts only the
production keys, so it cannot install a test-signed pack. That waits for the
first real publish.

This proves the gate and the install path. It says nothing about whether
NAVCEN's values are right.

A second build of the same cycle, made and uploaded by a one-off workflow
(`gnss-test-upload.yml` on branch `aer-8775/gnss-test-upload`, never merged;
run 51387931157, AER-8775), is served from R2 `test-fixtures/gnss/`. That
build container gets `AccessDenied` there; the repository's R2 secrets do not.
The gate accepted it (6 pass, 1 not run). Pack `gnss-global-261223`, 19,598 B,
sha256 `e04b44a7...549e`, at `test-fixtures/gnss/packs/`. Its report is at the
`report_url` the catalog names, under `test-fixtures/gnss/reports/`. The
catalog, its signature and the throwaway public key are under
`test-fixtures/gnss/261223/` (`gnss-test-catalog.json`). The served catalog
verifies with that key, and the production keys refuse it. The served pack
and report match the catalog's sha256.

## Not done yet

- The first publish (the daily run after this reaches `main`), then a real
  `pyefis-data update` on the bench Pi and a clean `status`.
