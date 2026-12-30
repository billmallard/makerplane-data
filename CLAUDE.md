# CLAUDE.md — makerplane-data

Orientation for Claude sessions in this repo. Read this first, then the
human-facing [README.md](README.md). Two sibling CLAUDE.md files carry detail
this one deliberately does not duplicate:

- **[configurator/CLAUDE.md](configurator/CLAUDE.md)** — the web panel editor
  (Cloudflare Worker, `pyefis.aerocommons.org`). Read that before touching
  anything under `configurator/`.
- **[../CLAUDE.md](../CLAUDE.md)** — the `makerplane/` umbrella: how this repo
  fits the wider avionics stack (pyEfis, FIX-Gateway, the instrument-widget
  pipeline). Versioned in a private workspace repo, not here.

> **The wiki is generated.** The GitHub wiki is generated from `docs/wiki/` by
> `.github/workflows/wiki-sync.yml` on every merge to `dev`. Edit the pages here,
> not in the wiki; direct wiki edits are overwritten.

## What this repo is (two products, one repo)

1. **A Garmin-style nav-data currency system** — the Python side (`packtools/`
   builder + `pyefis_data/` on-Pi updater). Subscribe once, pull signed
   reference-data packs over WiFi or USB, and the EFIS tells you when something
   is stale. This is the repo's original purpose and where most of this doc's
   depth goes, because it has no other CLAUDE.md.
2. **The configurator** (`configurator/`) — a Cloudflare Worker web app for
   laying out pyEfis panels. Has its own CLAUDE.md; see above.

**Scope line (important):** this repo covers **reference-data currency only** —
terrain, airports, navaids, obstacles, water, roads, charts. It is **not** the
runtime flight-data bus. That contract is `canfix.json` / FIX-Gateway, in other
repos. Keep the two separate; don't blur pack data into the live bus.

## The one idea: the signed manifest is the contract

`manifest.json` is a single JSON catalog listing every pack with its currency
window, size, sha256, and URL. It sits between three legs that evolve
independently as long as its schema is frozen:

```
  LEG 1  BUILD   (packtools/)   GitHub Actions: fetch FAA/Copernicus/OSM,
                                build packs, embed pack_meta, sign the manifest
        │  packs + manifest.json + manifest.json.minisig
        ▼
  LEG 2  DISTRIBUTE             Cloudflare R2 (zero egress) at
                                navdata.aerocommons.org; static site + picker
        │  HTTPS  /  USB sneakernet
        ▼
  LEG 3  UPDATE  (pyefis_data/) verify signature -> verify sha256 -> stage
                                -> atomic symlink swap -> DATA flag on the EFIS
```

**Trust chain:** committed `keys/minisign.pub` verifies `manifest.json.minisig`
(ed25519, minisign format) → the manifest carries a per-pack sha256 → that
verifies each `.pack`. Compromising distribution is not enough to push a
malicious pack — that needs the offline secret key.

**Safety contract (avionics-adjacent — treat as load-bearing):** the Pi
verifies the manifest signature *before* trusting or caching it; a pack is
downloaded to `staging/`, sha256-verified against the signed manifest, and only
**then** moved into place and the `current` symlink atomically flipped. A bad
download, bad signature, or interrupted transfer can **never** disturb the live
data a running pyEfis is serving. Offline falls back to the last good cached
(still-verified) manifest. A verified manifest whose `generated` is older than
the cached one is refused and nothing installs from it (CERT3: a signature
proves who signed, not when); `--allow-rollback` is the logged override. When editing `pyefis_data/core.py` or the CLIs,
preserve verify-then-swap; don't introduce a path that installs before verifying.

## Package map

| Path | Leg | What |
|---|---|---|
| **`packtools/`** | 1 | Pack builder. `cycles` (AIRAC/DOF date math), `signing` (minisign ed25519, pure PyNaCl — shared with the Pi), `packmeta` (self-describing header inside every pack), `manifest` (catalog schema + canonical bytes + validation + prune), `regions`/`regions.yaml` (8 N-America bboxes), `sources` (upstream FAA URLs), `fetch`, `build/` (shim to pyEfis tools), `upload` (R2/S3 + LocalStore), `publish`, `advisories` (safety advisory feed schema + signed publish, L5), `vfr_crops` + `data/vfr_crops.yaml` (where each FAA Sectional/TAC raster is cut and which insets inside it are masked, checked each edition, docs/vfr_crops.md), `make_terrain`, `make_rivers` (Geofabrik GeoPackage -> ranked river and canal lines for the moving map, docs/rivers.md), `make_charts` (FAA VFR Sectional/TAC -> per-region tile packs, SECT4; `--upload` publishes through the gate, SECT6, docs/charts.md), `vfr_crops` (the SECT3 crop table + check), `ourairports`, `runway_profile` (SVSRWY2: USGS 3DEP centreline heights anchored to the NASR ends, the `runway_profiles` table of the airports pack, docs/runway_profiles.md), `run_cyclical` (the daily orchestrator), `cli` (`packtool`). |
| **`pyefis_data/`** | 3 | On-Pi updater. `config` (`~/.makerplane/pyefis/data.yaml`, construct-never-raises), `core` (`Updater`, `Remote`, inventory, the verify-then-swap install), `config_pull` (device panel-config pull + install + rollback), `panel_change` (CERT17: a pull that changed the panel stays on the Data Status screen until acknowledged, docs/panel_change_cue.md), `advisories` (opt-in advisory feed: verify, match on device, report into status.json), `cli` (`pyefis-data`), `systemd/` (user service + timer + USB-import udev/service). |
| **`configurator/`** | — | The web panel editor (Worker, TS). Own CLAUDE.md. |
| `.github/workflows/` | 1/2 | `ci.yml` (SPDX check + pytest + no-secrets dry-run), `cyclical.yml` (daily build+sign+upload), `terrain.yml`, `water.yml`, `roads.yml`, `rivers.yml` (dispatch builds; rivers also has a throwaway-key test mode to `test-fixtures/rivers/`), `charts.yml` (dispatch, once per 56-day VFR edition: VFR chart packs per region; by default a test build signed with a throwaway key to R2 `test-fixtures/charts/` only; `publish: true`, from main in the `signing` Environment, gates and signs each region into the manifest; docs/charts.md), `plates.yml` (Mon/Thu from main: FAA d-TPP approach plates per region each AIRAC cycle, gated and signed into the manifest, expired cycles pruned; a region's first publish is a dispatch; PLATEPUB1, docs/plates.md), `impact.yml` (TV9: builder PRs get a fixture-pack diff comment, docs/pr_impact.md), `site.yml` (deploys `site/` to the bucket root: on push to `main`, or dispatched), `advisories.yml` (dispatch: sign + upload `advisories/feed.json`, docs/advisories.md), `report-audit.yml` (weekly: re-run `report --check` on every live pack a hosted runner holds, each with the checks of the commit that wrote its record, read-only, docs/pack_report.md). |
| `site/` | 2 | Static Cloudflare site + on-device pack picker (`data.yaml.sample`). |
| `docs/` | — | Phase plan (`data_manager_implementation.md`), Cloudflare runbook, per-kind build notes (terrain/water/roads), licensing audit, the AC-DP-001 defensive publication, panel-config format, device deployment. |
| `keys/minisign.pub` | — | Signing **public** key (committed). The secret never is. |

**Pack kinds** (`packmeta.KINDS`): `navdata` (airports/runways), `navaids`
(NASR NAV/FIX/AWY), `obstacles` (FAA DOF), `terrain` (Copernicus GLO-30 region
tiles), `water` + `highways` (OSM, ODbL), `gnss` (NAVCEN GPS almanac + NANUs,
one JSON file, RAIM1; built and gated daily in `run_cyclical` since RAIM1b, docs/gnss.md),
`magmodel` (NCEI World Magnetic Model coefficients, one JSON file, MAGVAR2a;
built and installable, not yet published, docs/magmodel.md),
`charts` (FAA VFR Sectional + TAC tiles, one zip per region, installed as
`charts/<pack id>/current/charts.pack` for pyEfis's chart layer; SECT6,
docs/charts.md), `airspace` + `procedures` (built from the FAA CIFP by
`packtools/arinc424.py`, docs/airspace_cifp.md), `plates` (docs/plates.md),
`rivers` (OSM river and canal lines with a build-time `rank`, for the moving map;
docs/rivers.md), and `airports` (OurAirports). `cifp` is registered but has no builder.
Read `packmeta.KIND_RECORDS` for the full, current list.

## The CLIs (two entry points, `pyproject.toml [project.scripts]`)

`packtool` (build side):
```bash
packtool genkey --out keys                      # throwaway keypair (commit .pub only)
packtool build-pack SRC --id X --kind K ...      # built sqlite/zip -> signed pack (+ --upload to R2)
packtool make-terrain HGT_TREE --edition ...     # Copernicus GLO-30 -> region terrain packs
packtool verify work/manifest.json --pub keys/minisign.pub
packtool advisories advisories/feed.json --check-only   # validate the safety advisory feed (advisories.yml publishes it)
python -m packtools.run_cyclical --dry-run       # what today's cron would build (no net, no secrets)
```

`pyefis-data` (on the Pi; production public key is embedded in `cli.py` so
verification needs no file and no network):
```bash
pyefis-data status | catalog | sources | drives     # (+ --json; the picker drives these)
pyefis-data update [--only id,id] [--source DIR] [--progress]   # pull+verify+atomic-swap
                   [--allow-rollback]                  # accept an OLDER signed catalog (logged)
pyefis-data import <dir>                              # USB path, same verify contract
pyefis-data verify [path]                            # check a manifest signature
pyefis-data pair <code>                              # redeem a configurator claim code -> device token
pyefis-data config-pull [--wait-online N]            # pull this device's panel, install, restart pyEfis, roll back on crash
                        [--maintenance]              # on the ground: install a staged aircraft.ini, restart fix-gateway
pyefis-data panel-ack [--yes --hash H]               # acknowledge a panel change a pull made (clears the Data Status cue)
pyefis-data advisories [--enable|--disable|--check]  # opt-in signed safety advisory feed, matched on the device
```

`update --only` persists the selection to `data.yaml` (the on-device picker *is*
the yaml editor); a user Cancel (SIGTERM) unwinds cleanly and leaves live data
untouched. `config-pull` snapshots the panel first and rolls back if the new
config crashes pyEfis — a stable PID alone is a false "up" (a lingering FIX
thread), so it also rejects tracebacks in the service log.

## Tests & CI

```bash
pip install -e .[dev,plates,charts]
python -m pytest        # no network/secrets needed
```
CI (`ci.yml`) runs `scripts/spdx_check.py` (every source file must carry an SPDX
header), the full pytest, and a `run_cyclical --dry-run --date 2026-06-14`. PRs
also gate on **DCO sign-off** — every commit needs `Signed-off-by:` (see
CONTRIBUTING.md); commit with `git commit -s`.

## The pyEfis tool-sharing shim (don't vendor)

The FAA-data → sqlite build tools (`build_airport_db.py`, `build_obstacle_db.py`)
live in **pyEfis**, not here. `packtools/build/` invokes them by path via
`PYEFIS_TOOLS_DIR`; the `cyclical.yml` workflow checks out
`billmallard/pyEfis@dev` and points at its `tools/`. **Do not copy
that tool source into this repo** — one implementation. A standalone
`pyefis-tools` package is a later refactor (`pyproject.toml [tools]` extra is the
placeholder).

## Secrets — never commit or echo these

`.gitignore` blocks them, but be deliberate:

- `keys/minisign.sec` — the offline signing secret. Compromise = ability to sign
  malicious packs. In CI it's the `MINISIGN_SECRET_KEY` secret of the
  main-only `signing` Environment (base64, unencrypted for unattended
  signing); never printed, never committed. Custody, rotation, revocation:
  `docs/signing_key.md`.
- `CloudFlare R2 Bucket Keys.txt`, `.env` — R2/S3 credentials for uploads. The
  R2 token is **R2-scoped only**: it can put objects, it **cannot** deploy
  Workers/D1/KV (that's `wrangler login` OAuth — see configurator/CLAUDE.md).
- Don't paste any of these into commits, logs, PRs, or chat.

## Deploy / publish notes

- The daily pipeline is **live and unattended**: `cyclical.yml` builds + signs +
  uploads to R2, served at `https://navdata.aerocommons.org` (manifest at
  `/manifest.json`). Reproduce-from-nothing runbook: `docs/cloudflare_setup.md`.
- **Rule (from prior incident, reworded after AER-1935):** a new pack `kind`
  must be merged to **`dev`** — the branch devices actually track (see the
  branch model below) — **before** its first R2 publish. The original wording
  named `main`; AER-1702 followed it to the letter (the kind landed on `main`)
  and devices tracking `dev` still lost every pack in the manifest, not just
  the new one, because `main` was 15 commits ahead of `dev` on exactly the
  files that mattered. Merging to `main` alone proves nothing about what a
  device tracking `dev` will see. New kinds land as one record in
  `packmeta.KIND_RECORDS` (container, labels, builder, gate, device install
  route; `tests/test_kinds.py` fails on a kind-keyed table that names a kind
  the record lacks) on `dev` first, then promote to `qa`/`main`, then publish.
  The publish gate refuses a kind whose record has no device install route,
  and the production publish refuses, before signing, a kind not in `KINDS`
  on `origin/main`, naming main's commit (PUBKIND1, `packtools.publish`;
  `test-fixtures/` builds are not affected). AER-1935
  also hardened the client itself as defense-in-depth — an unrecognized kind
  is now dropped, not fatal, and can no longer poison the manifest cache — but
  that is a safety net, not a reason to skip the merge-order rule.
- The configurator deploys on merge (`deploy-configurator.yml`); see
  configurator/CLAUDE.md. A merge to `main` is a production release
  (`docs/release_process.md`).

## Branches and versions

- Branch model (since 2026-07-08): **`dev`** (active development — work here)
  → `qa` → `main`, promotion by merge; each push redeploys that environment
  (Worker + D1 migrations). Old feature branches (`feat/accounts-auth`, …) are
  parked history. Live thread state: `../STATE.md`.
- `packtools`/`pyefis_data` Phases A–F are complete and live end-to-end.
  The package version is in `pyproject.toml`.
- `ssh pyefis` reaches the Pi 5 test bench. It is a debug bench: use it freely,
  under the bench lock.

## Licensing (per-file SPDX is authoritative)

Multi-licensed by component — `docs/LICENSE-AUDIT.md` is the full audit:

- **Apache-2.0** — the data tools + device updater (`packtools/`,
  `pyefis_data/`, `site/`, `tests/`, `scripts/`). These are the interfaces third
  parties are meant to build against; Apache's patent grant + retaliation clause
  apply.
- **AGPL-3.0-or-later** — the hosted `configurator/` service.
- **GPL-3.0-or-later** — `configurator/public/editor.html` (ports GPL pyEfis
  widget preview code).
- **CC BY 4.0** — documentation.
- Packaged **data** carries its own terms (FAA = public domain, Copernicus =
  redistributable, OSM = ODbL attribution, NavCanada = user-supplied only); each
  pack embeds its `attribution` string.

Patent posture: the integrated architecture is disclosed as prior art in
`docs/AC-DP-001-architecture-disclosure.md` (intended to stay unencumbered).
Note `pyproject.toml` still declares `license = "MIT"` at the package level — the
per-file SPDX headers (Apache-2.0 on the code) are the authoritative statement.

## Conventions

- **No emojis** in code or commit messages.
- One focused commit per change; the user values commit-history granularity.
- Commit with `-s` (DCO sign-off) — CI enforces it on PRs.
- Every new source file needs an SPDX header (`scripts/spdx_check.py` gates it).
- `construct-never-raises` is a house rule on the Pi side: a missing/bad config
  or catalog yields defaults, never an exception — a typo can't brick the updater.
- Don't commit generated assets or built packs — packs live in R2; editor assets
  live in R2 sourced from pyEfis.
- **Do not push or open PRs to upstream `makerplane/*` without explicit
  authorisation** (standing instruction across all these repos).
