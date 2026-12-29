# License audit — AeroCommons avionics stack

<!-- SPDX-License-Identifier: CC-BY-4.0 -->

**Status:** complete (AC-IP-001 Task 1). Audited 2026-07-04 from primary
sources: LICENSE/COPYING files, per-file license headers, and git history.
**License:** this document CC BY 4.0.

## Headline findings

1. **There is no GPLv2-only code anywhere in the stack.** Every upstream
   MakerPlane-hosted component (pyEfis, FIX-Gateway, pyAvTools,
   can-fix-arduinolib, pyAvMap) ships the GPLv2 text in COPYING/LICENSE, but
   the per-file headers uniformly read "either version 2 of the License, or
   (at your option) any later version" — i.e. **GPL-2.0-or-later**. Derived
   work may therefore be taken at GPLv3, which accepts Apache-2.0 code in one
   direction. The GPLv2-only/Apache-2.0 incompatibility flagged in AC-IP-001
   does not arise.
2. **Provenance:** the core stack is the work of **Phil Birkelbach**
   (first commits: pyEfis 2013-06-26, FIX-Gateway 2014-09-02, canfix-spec
   2018-05-02, pyAvTools 2019-02-06), hosted under the `makerplane` GitHub
   org. He is the primary upstream copyright holder; the CAN-FIX protocol is
   his design.
3. **One derived-work finding inside this repo:** the configurator's
   instrument preview twins in `configurator/public/editor.html` are
   documented ports of pyEfis rendering code (`renderSVS()` is a port of
   `svs.py`/`svs_gl.py`; the widget twins reproduce the GPL widgets'
   drawing logic). A port is a derived work, so that file cannot be
   Apache/AGPL-only — it is licensed **GPL-3.0-or-later** (an upgrade
   permitted by upstream's "or later", chosen for AGPL-3.0 §13
   compatibility with the rest of the configurator).
4. **canfix-spec has no license file** (upstream or fork). The fork
   republishes the spec via GitHub Pages on legally undefined terms.
   Resolution requires the upstream author (Phil) — being handled by Bill
   directly, outside this repo.

## Component classification

| Component | Upstream dependency | Classification | License obligation | License applied |
|---|---|---|---|---|
| `billmallard/pyEfis` fork (SVS, moving map, editor/schema, instruments, tools) | makerplane/pyEfis (GPL-2.0-or-later) | (a) derived | stay GPL-2.0-or-later | **GPL-2.0-or-later** (inherited; house-style headers) |
| `billmallard/fix-gateway` fork (xplane plugin work, schema exporter, future webserver *if in-process*) | makerplane/FIX-Gateway (GPL-2.0-or-later) | (a) derived | stay GPL-2.0-or-later | **GPL-2.0-or-later** (inherited) |
| `pyAvTools`, `can-fix-arduinolib`, `pyAvMap` | upstream (GPL-2.0-or-later) | (a) upstream, minimally touched | stay GPL-2.0-or-later | **GPL-2.0-or-later** (inherited) |
| `canfix-spec` fork (spec + Pages build) | Phil Birkelbach, **no license file** | (a) upstream document | undefined — needs upstream grant | **flagged**; Bill ↔ Phil resolving |
| makerplane-data `packtools/` (pack build pipeline, formats, signing) | none — communicates with pyEfis tools via **subprocess CLI** (`PYEFIS_TOOLS_DIR`), a mere-aggregation boundary | (b)/(c) independent | none flow in | **Apache-2.0** |
| makerplane-data `pyefis_data/` (on-device updater, status.json contract) | none — talks HTTP to R2, writes files pyEfis reads | (b) independent | none | **Apache-2.0** |
| makerplane-data `site/`, `tests/`, `scripts/` | none | (c) greenfield | none | **Apache-2.0** |
| makerplane-data `configurator/` (Cloudflare Worker, auth, D1/R2, dashboard, aircraft params UI) | none — serves HTTP; devices pull over HTTPS | (c) greenfield service | none | **AGPL-3.0-or-later** |
| `configurator/public/editor.html` (instrument twins) | pyEfis widget rendering code, **ported** | (a) derived | GPL family required | **GPL-3.0-or-later** (per-file SPDX) |
| `configurator/public/instrument_draw.js` (instrument-description interpreter, INS10) | pyEfis `editor/instrument_description.py` validator, **ported**; the two `instrument_*.schema.json` beside it are pyEfis's files, copied unchanged and checked equal in CI | (a) derived | GPL family required | **GPL-3.0-or-later** (per-file SPDX) |
| `configurator/public/svg_art.js` (the SVG face converter, INS15) | follows the INS12 prototype `ins12_prototype/svg2art.py` (pyEfis, GPL-2.0-or-later, unmerged evidence branch) | (a) derived | GPL family required | **GPL-3.0-or-later** (per-file SPDX) |
| `configurator/test/svg_art/faces/` (converter corpus faces) | two SVG instrument faces from Wikimedia Commons, by Badseed and Bsayusd, unmodified (one copy with three elements deleted) | third-party data | public domain | **public domain** (`configurator/test/svg_art/README.md`) |
| `docs/` here + AC-/MAOS- design docs | n/a | documentation | n/a | **CC BY 4.0** |

Classification key (from AC-IP-001): (a) derived work of GPL upstream;
(b) independent work that merely communicates with GPL code over a
network/CLI/file boundary; (c) fully greenfield.

## Boundary analysis (why the (b) classifications hold)

* **CAN-FIX / netfix TCP:** programs exchanging data over the bus or the
  netfix socket are separate programs, not a combined work. Third-party
  providers and gateway peers may use any license.
* **`PYEFIS_TOOLS_DIR` subprocess:** packtools invokes pyEfis build scripts
  as `python <script> <args>` child processes and consumes their sqlite
  output. Exec-and-exchange-files is the canonical mere-aggregation
  boundary; packtools stays Apache-2.0. (Vendoring or importing those
  scripts would change this — do not.)
* **status.json / config packs:** pyefis_data writes files; pyEfis reads
  them. Data interchange, not linking.
* **The one deliberate crossing:** the editor twins (above). The fidelity
  rule *requires* porting pyEfis drawing logic, so this file is and will
  remain GPL; the SPDX header and NOTICE make the boundary explicit inside
  an otherwise AGPL directory. AGPL-3.0 §13 / GPL-3.0 §13 expressly permit
  conveying the combined service. Since INS11 the Worker itself also imports
  `instrument_draw.js` (it re-validates a description on save,
  `src/instrument_descriptions.ts`), so the same §13 combination now runs
  server-side too; the file keeps its GPL-3.0-or-later header.

## License selection rationale (decided with Bill, 2026-07-04)

* **Apache-2.0 for interfaces, formats, SDKs** (packtools, pyefis_data,
  pack format, provider contracts): the explicit patent grant plus
  patent-retaliation clause is the point — third parties can build
  commercial hardware/providers against these boundaries without copyleft
  exposure, which is how the ecosystem leaves room for others to earn.
* **AGPL-3.0-or-later for the hosted services** (configurator, cloud
  delivery): prevents platform capture — anyone operating a modified copy
  as a service must publish their changes. Third-party commercialization
  happens *against* the Apache interfaces, not by forking the platform.
* **GPL-2.0-or-later where inherited** (never relicensed by us).
* **CC BY 4.0 for documentation** (CC licenses carry no patent language and
  are not suitable for code).
* Inbound = outbound, certified per commit via the **DCO**
  (see CONTRIBUTING.md). No CLA; consequently no dual-licensing of the
  AGPL components once outside contributions land — a deliberate,
  eyes-open trade in favour of community trust.

## Third-party code dependencies

Libraries a stack component imports in-process (and so combines with) are
recorded here when they are added, with the licence checked from primary
sources and its compatibility with the importing component's licence.

| Component | Dependency | License | Compatible? | Checked |
|---|---|---|---|---|
| `billmallard/fix-gateway` (DroneCAN-in plugin, fix-gateway#85, AER-4338) | [`dronecan`](https://pypi.org/project/dronecan/) `==1.0.27` (PyPI, pure Python, no further runtime deps); bundles DroneCAN DSDL message definitions | **MIT** — `LICENSE` in the 1.0.27 sdist ("Copyright (c) 2014-2015 Pavel Kirienko"), PyPI classifier `License :: OSI Approved :: MIT License`; the bundled DSDL comes from [DroneCAN/DSDL](https://github.com/dronecan/DSDL), also MIT | Yes — MIT is GPL-compatible, so the combined work stays GPL-2.0-or-later; obligation is to keep the MIT notice with any redistribution | 2026-10-31 (AER-4402) |
| `billmallard/pyEfis` (bundled fonts, FONT1, pyEfis#1074, AER-9303) | B612 and B612 Mono, eight TTF files copied unmodified from [polarsys/b612](https://github.com/polarsys/b612) commit `48ac6ba6` into `src/pyefis/fonts/` and loaded in-process by Qt at start-up | **OFL-1.1**: `OFL.txt` in that commit ("Copyright 2012 The B612 Project Authors"), no Reserved Font Name; the repository's other licences (EPL-2.0, EDL-1.0) cover its build scripts, which we do not ship. "B612" is an Eclipse Foundation trademark (`TRADEMARKS.md`), used only to name the unmodified files | Yes: OFL-1.1 lets the fonts be bundled with any software, GPL included, and does not reach the program that loads them. Obligations: ship `OFL.txt` and the copyright notice with every copy (done, `src/pyefis/fonts/OFL.txt`, shipped in the wheel), and never sell the fonts by themselves | 2026-12-28 (AER-9303) |

## Sourced third-party pack *data* (tracked separately from repo code)

The classification above is the repo's own code. Packaged **data** carries
its own terms per source, declared in each pack's `attribution` string
(`packtools/sources.py`); this section is the running record of what's been
checked, per AC-IP-001's remit to catch exactly this class of decision.

| Source | Layer | License | Redistribution? |
|---|---|---|---|
| FAA NASR/DOF/CIFP | airports, obstacles, navaids, cifp | US Government work — no copyright attaches (not a license grant) | Yes — public domain (`license=LicenseRef-us-public-domain`) |
| USGS 3DEP (1/3 arc-second DEM) | airports (`runway_profiles` table of `airports-conus`, SVSRWY2, [runway_profiles.md](runway_profiles.md)) | US Government work — no copyright attaches; USGS asks for credit ([usgs.gov/information-policies-and-instructions/copyrights-and-credits](https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits)) | Yes — public domain; credited in the pack's `attribution` |
| Copernicus GLO-30 | terrain | Copernicus DEM licence (ESA, GLO-30 free and open instance) | Yes — redistributable with source attribution (`license=LicenseRef-copernicus-dem-glo30`, `license_url` = the [COPDEM-30 licence](https://documentation.dataspace.copernicus.eu/APIs/SentinelHub/Data/DEM/resources/license/License-COPDEM-30.pdf)) |
| OurAirports | airports (non-US, e.g. `airports-canada`) | Public-domain dedication: "All data is released to the Public Domain" ([ourairports.com/data](https://ourairports.com/data/), checked 2026-10-28) | Yes (`license=LicenseRef-public-domain`; a dedication, so not the FAA's US-Government-work tag) |
| OpenStreetMap (via Geofabrik) / Natural Earth | water, highways | ODbL / public domain | Yes — ODbL requires attribution, carried in `attribution` and explicitly in `license`/`license_url` (`ODbL-1.0`) |
| NavCanada VNC | (Canadian charts) | proprietary, user-supplied only | **No** — never redistributed; user-supplied pack slot only |
| **openAIP** (Garrecht Avionik GmbH) | airspace (`airspace` kind + builder land in AER-547; not yet published to R2 — Bill's explicit go required, see AER-547) | **CC BY-NC 4.0**, confirmed live against openAIP's own API metadata 2026-08-23 | **Evaluated: yes, under its own terms.** Free, no-revenue distribution reads as non-commercial under CC's own NC definition; carry-not-relicense via per-pack `license`/`license_url` metadata (AER-546, additive fields on `PackMeta`/`Source`, landed 2026-09-03). Full writeup: [openaip_evaluation.md](openaip_evaluation.md). |

Reference data the **report** reads (catalogue v2, TV7; shipped in
`packtools/data/`, never inside a pack):

| File | Source | License |
|---|---|---|
| `admin1_na.json` | Natural Earth 1:10m Admin 1, v5.1.2, US/Canada/Mexico, simplified (`scripts/make_admin1.py`) | Public domain ([terms](https://www.naturalearthdata.com/about/terms-of-use/)); credited on the diff maps anyway |
| `glo30_tiles.txt` | The tile names in Copernicus's `tileList.txt` (`s3://copernicus-dem-30m`), filtered to our regions (`scripts/make_glo30_tiles.py`) | A list of tile names, no elevation data; Copernicus DEM licence as above |
| `golden_facts.yaml` | Values from FAA Chart Supplement pages, each entry citing its page | US Government work; the file itself CC BY 4.0 like the docs |

`PackMeta` (`packtools/packmeta.py`), `Source` (`packtools/sources.py`), and
`PackEntry` (`packtools/manifest.py`, AER-547) all carry additive
`license`/`license_url` fields alongside `attribution`: `attribution` stays
presentation text, `license` is a short machine-checkable tag (SPDX id,
`LicenseRef-*`, or e.g. `ODbL-1.0`), `license_url` the canonical link. The
catalog manifest now carries them through to the Pi, so a pack's license is
checkable without downloading and opening the pack itself.
The tag/URL per upstream lives in `packtools/sources.py`
(`LICENSE_BY_ATTRIBUTION`); entries published before a build path set them
are filled by `packtool backfill-licenses` (manifest-admin workflow, AER-4098),
which touches the manifest listing only, never the pack bytes.

## Enforcement

* Per-file `SPDX-License-Identifier` headers on all source files in this
  repo (applied 2026-07-04; `scripts/spdx_check.py --fix`).
* CI fails on new files without SPDX headers (`ci.yml` → spdx step) and on
  PR commits without DCO sign-off (`ci.yml` → dco job).
* Relicensing note: makerplane-data was MIT until 2026-07-04 with a single
  author (Bill Mallard, 142/142 commits), so the change to
  Apache-2.0/AGPL-3.0 required no third-party consent. Prior MIT-licensed
  snapshots remain MIT for anyone who obtained them — the new licenses
  govern this line of development forward.
