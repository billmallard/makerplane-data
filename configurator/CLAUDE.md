# CLAUDE.md

Orientation for Claude sessions working on the **pyEfis configuration manager**
(the website at <https://pyefis.aerocommons.org>). Read this first; see
[README.md](README.md) for the human-facing overview and
[../docs/system_designer.md](../docs/system_designer.md) for the product vision.

## What this is

A single **Cloudflare Worker** (Hono) that serves a web app where builders sign
in, lay out their pyEfis EFIS panels visually, store the designs, and push them
to their aircraft. One origin serves both the **editor UI**
(static `public/`) and the **accounts + design-storage API** (`/auth`, `/api`),
so the session cookie applies with no CORS.

## Where it lives + the two-repo split

- **This code:** `makerplane-data/configurator/`, branch **`dev`** (DEV/QA/PROD
  model since 2026-07-08: `dev` → `qa` → `main`, promotion by merge; each push
  deploys its environment).
- **Instrument rendering + editor assets:** the **`billmallard/pyEfis`** repo
  (branch `dev`). Workers can't run Qt, so pyEfis
  generates `schema.json`, palette SVGs, `groups.json`, and SVS images, served from
  R2. **If you change instrument options or add an instrument, you edit pyEfis**,
  not this repo: its `editor-assets.yml` rebuilds and uploads the schema, groups and
  palette for each environment when the change merges. Only the SVS scenes are
  uploaded by hand (below). See [README → Editor assets](README.md#editor-assets-generated-by-pyefis).

Branch off `dev` and open a PR to it; do **not** push to upstream `makerplane/*`
without explicit authorisation (standing instruction across these projects).

## Deploying (READ THIS)

**Merging deploys.** `.github/workflows/deploy-configurator.yml` runs on a push to
`dev`, `qa` or `main` that touches `configurator/`: it applies the D1 migrations,
then deploys that environment. A merge to `main` is a production release
(`docs/release_process.md`).

- **Do not run `npx wrangler deploy` or `npm run deploy` by hand.** With no `--env`
  they deploy production from your working tree.
- Hand `wrangler` commands (R2 uploads, D1 reads) use the **wrangler OAuth login**
  already done on this machine. **Do NOT set `CLOUDFLARE_API_TOKEN`** locally: the
  token in `CloudFlare R2 Bucket Keys.txt` (gitignored) is **R2-scoped only**.
- **Edge cache:** the deploy finishes, but the edge can serve
  the *previous* `public/` file for several seconds. When verifying with `curl`,
  re-fetch a few times until you see your change before concluding it failed —
  this has bitten every editor deploy. Pattern that works:
  ```bash
  for i in 1 2 3 4 5; do curl -sL URL -o /tmp/e.html; grep -q MARKER /tmp/e.html && break; done
  ```
  **`-L` is load-bearing:** Workers static assets 307-redirect `/editor.html`
  -> `/editor` (drop-extension handling), and the 307 body is EMPTY — a curl
  without `-L` greps 0 matches forever and reads as "deploy failed" when the
  deploy was fine (burned 2026-07-04).
- Secrets are already set in prod (`SESSION_SECRET`, `GOOGLE_CLIENT_ID`,
  `GOOGLE_CLIENT_SECRET`). `APP_URL` is a non-secret `var` in `wrangler.jsonc`.
- DB migrations run in the workflow; `npm run migrate:local` is for local work. `npm run migrate` writes the production D1.
- **Migrations must be additive (expand only).** `deploy-configurator.yml` applies
  the D1 migrations *before* it deploys the Worker, so for a moment the **old**
  Worker serves against the **new** schema. That is invisible only while a
  migration adds things: `CREATE TABLE/INDEX IF NOT EXISTS`, `ALTER TABLE ... ADD
  COLUMN` (nullable or with a default). A `DROP`, a `RENAME`, a type change, or a
  new `NOT NULL` column without a default breaks the old Worker in that window.
  A contracting change ships in **two releases**: (1) expand -- add the new
  column/table and deploy a Worker that no longer reads or writes the old one;
  (2) contract -- only once (1) is live in prod, a later release's migration
  drops or renames the old one. Never both in one migration file. (CFGDEPLOY1;
  the old deploy-then-migrate order served the 0.8.0 prod Worker ~2 s against a
  schema that lacked `devices.aural`/`node_id`.)

## Architecture map

- **`src/index.ts`** — the whole router. Public: `/healthz`, `/assets/*` (R2),
  catch-all → `ASSETS` static. Auth: `/auth/google/*`, `/auth/email/*`,
  `/auth/logout`, and on DEV only `/auth/bench/session` (the bench agent's
  login, behind the `DEV_AUTH` secret, `src/bench_auth.ts`,
  `../docs/bench_login.md`; agents save bench designs with
  `tools/bench_save.mjs`). Protected (`requireUser`): `/api/me`, `/api/projects[/:id]`,
  `/api/projects/:id/devices`, `/api/devices/:id[/config]`. Every `/api` query is
  **ownership-scoped through `user_id`**. `app` is a named export; the
  default export is `withAgentAccess(app)`.
- **`src/oauth.ts`**, **`src/mcp.ts`** — a builder's own agent (AGCFG1f,
  `../docs/agent_access.md`), **DEV only**: with `ENV` "dev" and `OAUTH_KV`
  bound, `workers-oauth-provider` fronts the app, owns the OAuth endpoints and
  checks the token on `/mcp`; our consent page is `/oauth/authorize`. Read
  tools only, through the services below as an `oauth` principal. Anywhere
  else the default export is the app, byte for byte
  (`test/agent_access.test.mjs`).
- **`src/configs.ts`**, **`src/profiles.ts`** — the services (get, validate,
  save, activate) for device configs and aircraft profiles (AGCFG1e). Each
  takes a `Principal {userId, kind: "session" | "oauth", scopes}`
  (`src/types.ts`, rights in `src/principal.ts`) and makes the ownership and
  right checks itself, so `/api` and `/mcp` share one writer. Only a
  `session` principal can activate. **`src/editor_schema.ts`** — the
  environment's `schema.json` read and what is derived from it.
- **`src/db.ts`** — all D1 SQL. **`src/session.ts`** — stateless signed cookie
  (`sid` = `b64url(JSON{uid,exp}).hmac`, 30 d) + `requireUser`, which sets
  the session's principal.
  **`src/google.ts`**, **`src/email.ts`/`src/mail.ts`**, **`src/crypto.ts`**
  (Web Crypto only). **`src/types.ts`** — `Bindings`.
- **`wrangler.jsonc`** — bindings (`DB` D1, `KV`, `CONFIGS` R2 `makerplane-configs`,
  `ASSETS` static `public/` with `run_worker_first`), the `pyefis.aerocommons.org`
  custom domain, `APP_URL`.
- **D1 schema** (`migrations/0001_init.sql`): `users, identities, projects,
  devices, configs`. The `devices` table already has `claim_code`,
  `device_token_hash`, `claimed_at`, `last_pull_at` for device pairing.
- **R2** (`makerplane-configs`): `configs/<user>/<device>/v<n>.yaml` (private, via
  authed `/api`) and `assets/editor/…` (public, via `/assets/*`).

## The editor — `public/editor.html` (the big file)

Vanilla JS, no build step. Key internals:

- **Twins vs `schema.json` (INS4, `docs/schema_twin_check.md`):** a twin
  constant that restates a spec enum/default, a new type's twin coverage
  (`PLACEHOLDER_ONLY`) and `SCHEMA_VERSION_MAX` are checked against the schema
  pyEfis builds by `tools/schema_twin_check.mjs`, which pyEfis CI runs.
  The aircraft reference table is read from the schema (`refsFromSchema`), not listed here.
- `const ASSETS = "/assets/editor"`. `boot()` loads `schema.json` + `groups.json`,
  checks `/api/me`, then loads the device's saved design via
  `GET /api/devices/:id/config`. **Save** = serialize the design to YAML (js-yaml)
  → `PUT /api/devices/:id/config { yaml }`.
- **`state`** holds `schema, layout {rows:110, columns:200}, screen {w,h,inches},
  instruments[], selected, groups, …`. The grid is pyEfis's normalised
  110×200; `rect()` maps grid→pixels (a JS port of `screenbuilder_layout`).
- **Instrument rendering** lives in `renderCanvas()`, which branches per type and
  calls a `build*(inst)` function returning a DOM node:
  - text: `LIVE_TEXT` set → HTML in the chosen web font.
  - gauges: `LIVE_GAUGE` → `buildArcGauge` / `buildBarGauge` (HTML/CSS + SVG).
  - `buildAttitude`, `buildHSI`, `buildTape` (airspeed/altimeter), `buildHeadingTape`,
    the dials (`buildAirspeedDial`/`buildAltimeterDial`/`buildVsiDial`/
    `buildTurnCoordinator`), `buildTrendTape`, `buildVsiPfd`, `buildWind`.
  - `buildVirtualVfr` → **a `<canvas>` rendered by `renderSVS()` from a real
    terrain data patch** (see "The SVS data-driven preview" below). The
    captured `svs/<scene>.webp` is only the loading/error fallback.
    `preview_scene` picks the scene (mountains / approach / coastal / final).
  - everything else → the static palette SVG from R2.
  - `setOpt()` re-renders so option edits update live.
- **Colour tokens** (CAP-121, pyEfis S1 #368): a colour option may hold a
  token (`ink.primary`) or a literal. Every colour field is a token-or-custom
  control (`colorTokenField`); the toolbar Theme picker sets `state.theme`
  (`PANEL_THEMES`; only pyEfis's built-in today). `buildInstrumentTwin` draws
  through `themedInstrument()`, a port of pyEfis `apply_theme_colors()`; the
  saved YAML keeps the token. `COLOR_TOKENS`/`COLOR_PROP_TOKENS` are pinned to
  pyEfis by `test/color_tokens_twin.test.mjs` -- regenerate the fixture with
  `tools/color_tokens_oracle.py` when pyEfis changes its tokens.
- Complex SVG built via the `svgFromString(...)` template helper; `_polar` for
  dial geometry.
- **Described instruments** (INS10, pyEfis `docs/instrument_description_spec.md`):
  "Add instrument file..." in the palette uploads a `makerplane.instrument/1`
  file. `public/instrument_draw.js` validates it (refused with the rule id),
  evaluates it to a display list and paints SVG; the twin IS the file, so there
  is no twin code per type. The two `instrument_*.schema.json` beside it are
  pyEfis's, copied: `tools/instrument_conformance.mjs <pyEfis root>` (CI, against
  pyEfis dev) fails when they drift or the corpus disagrees. INS11: `save()`
  sends each used type's file as `instruments`; the Worker re-validates it
  with the same module (`src/instrument_descriptions.ts`, 422 with the rule
  id) and stores it in R2 beside the YAML (`v<n>.instruments.json`);
  `GET /api/devices/:id/instruments` brings it back on load, and the served
  config carries it as `instrument_descriptions:` for config-pull to install.
- **Face art** (INS15, pyEfis `docs/instrument_art_spec.md`): a described
  instrument's properties offer **Add art from SVG...**. `public/svg_art.js`
  (the only SVG converter) turns the SVG into the file's `art` block in the
  browser, or refuses it naming the rule (SVG1-SVG4, B1, B2, B4, B5, B6, B8)
  and the element; `withArt` appends the block to the builder's own text and
  reads it back. The SVG is never stored or sent. Its corpus is
  `test/svg_art/` (`manifest.json`; hand-worked expected values, the two
  public-domain faces); `tools/svg_art_roundtrip.mjs` puts every accepted case
  in a description for both validators (CI runs pyEfis dev's). `ART_MIN_PYEFIS`
  in editor.html is null until a released pyEfis draws art: until then the
  upload is not offered on the production host. Set it when that release is
  cut.
- **Drafts and versions** (AGCFG1d): the header's version note, **Versions**
  (Open / Diff / Activate) and **Save as draft** in the editor and on
  `aircraft.html`. The words and the line diff are `public/config_versions.js`,
  shared by both pages; which version is active is the Worker's (AGCFG1c), read
  from `x-config-version`/`x-active-version` and `/aircraft/versions`.
  `test/config_versions.test.mjs` runs the page functions against the Worker.
- **Control help** (EDT1): the tooltip and accessible name of every control
  not drawn from the schema (toolbar, code pane, screens bar, layers,
  position, knob, preview pickers) live in one table, `CONTROL_HELP`, applied
  by `helpOn(el, key)`; a toolbar key is the element's id. A new control in
  those areas needs a row, or `test/control_help.test.mjs` fails. Schema
  options take their help from `schema.json`, not this table.
- Other features in the same file: layers/z-order (a tab_section's children
  too, and dragging an instrument into or out of a tab, `moveIntoTab`/
  `moveOutOfTab`), screen-size + DPI targeting,
  ghosted grid + snap, composition guides + smart alignment, element groups
  (drag/scale/ungroup), and the **live two-way YAML code pane** (`syncCode` /
  debounced `applyCode`; canvas↔YAML, focus-guarded so it never clobbers typing).

`public/index.html` is the dashboard (auth → projects → devices → `/editor?device=N`).

## The SVS data-driven preview (shipped 2026-07-02 — session handoff notes)

The virtual_vfr twin renders **real terrain live** instead of a static image.
Everything an option changes re-renders instantly. Architecture:

```
  pyEfis tools/export_svs_preview_patch.py        (SCENE POSES = source of truth)
    SRTM3 (D:/EarthData/srtm3) + NASR (pyEfis/nasr/airports.sqlite)
      -> work/svs_patches/<scene>.json   (two-tier elev grid + runways + meta)
      -> R2 assets/editor/svs/<scene>.json  (+ <scene>.webp fallback captures)
  editor.html renderSVS(canvas, patch, options)   (the JS twin of svs_gl.py)
    called from buildVirtualVfr; _svsPatchFor() caches the fetch per scene,
    calls renderCanvas() once when a patch lands (webp img shows until then).
```

Scenes: `coastal` (SBA 34.4275/-119.8546, 2500 ft, hdg 000), `mountains`
(Aspen 39.20/-106.85, 12500 ft, hdg 150), `approach` (Telluride ~3 NM final
RWY 9), `final` (**1 NM final RWY 7 KSBA at 600 ft AGL** — user-requested).

**Fidelity: the renderer is a PORT of svs.py/svs_gl.py, not an imitation.**
If you touch it, keep these tied to the pyEfis source (all verified against
the GL shader in `src/pyefis/instruments/ai/svs_gl.py`):
- Palettes + band logic: pyEfis `terrain_shading.py` (SVSSHADE2, #563; the
  GL shader generates its constants from it) -- `band()` in the order
  conflict (< 0 clearance), airport collapse (**elevation-gated**:
  `near_airport && elev_ft < field_elev + 400` -> no band; no field elevation
  collapses everything), warning, caution. Twin: `_svsBand`, `_svsGate`.
- `svs_terrain_shading` (default `relief`, AER-6498): relief paints the
  map's hypsometric stops (`_svsHypso`) where there is no band, lit as the
  vertex shader does (`_svsLight`: AMBIENT 0.35 + DIFFUSE 0.65 x n.sun, sun
  (-1,1,2)), with hazard bands lifted to at least 0.7 (`_svsHazardLight`).
  `clearance` keeps the preview's older approximate slope tone, byte for
  byte. `test/svs_shading_twin.test.mjs` pins all of it against
  `test/fixtures/svs_shading_pyefis.json` from `tools/svs_shading_oracle.py`;
  regenerate the fixture when terrain_shading.py moves.
- `svs_scene_palette` (`day` default | `night`) and the panel dimmer
  (SVSNIGHT1, pyEfis #870, AER-8191): `_svsSceneLight` ports
  `terrain_shading.scene_light()` (SCENE_PALETTES gain/ambient/diffuse/sky,
  DIM_FLOOR 0.2). Alert cells (a band on land) keep the day light and day
  haze. Every other cell (base, safe band, water) is multiplied by
  gain x (scene light / day light) on top of its day colour and hazes toward
  HAZE x sky. The sky gradient and the below-horizon backdrop are multiplied
  per channel by sky. The runway fill and markings take the gain. The DIM level is a
  preview control (`state.svsPreviewDim`, "Preview at panel dimmer", never
  saved), shown only where the served schema has `svs_follow_dimmer` and
  honoured only while that option is on. Day at DIM 100 is
  the earlier preview byte for byte. `test/svs_night_twin.test.mjs` pins it
  against the same oracle fixture.
- Safe gradient (clearance shading only): `mix(SAFE_LOW(128,117,56), SAFE, clearance-green/2500)`.
- Haze: `1 - exp(-d/haze_eff)` toward HAZE (166,196,230), where `haze_eff =
  min(max(haze_nm, 0.9*1.22*sqrt(alt_ft)), 200)` NM and `d` is **3D slant**
  distance (GL fogs by v_dist). Runway surface fogs at 0.4 strength.
- Projection: GL is `ppd * DEG_PER_RAD * tan(angle)` (camera.py); the twin's
  pinhole `f = H/(2*tan(fov/2))`, `fov = pitchDegreesShown` (default 30),
  matches within 2.3%. Proven by PIL blend-diff: the KSBA runways align.
- **No depth test on the device** — painter's order far→near, runways drawn
  after terrain. Keep it that way; it's faithful, not a shortcut.
- Water: patch cells are `-9999` sentinel where the EXPORTER flood-filled
  elev<=0 from the patch border (ocean). The GL itself only paints water for
  the heightmap void sentinel (`WATER_THR_M = -1000`) — on-device blue water
  comes from the water-polygon DB layer, which the preview approximates.

**To regenerate assets** (after changing scenes, poses, or the exporter):
```bash
cd pyEfis && PYTHONPATH="C:/pylib;src" python tools/export_svs_preview_patch.py --out work/svs_patches
PYTHONPATH="C:/pylib;src" python -m pyefis.editor.schema > work/svs_patches/schema.json
cd ../makerplane-data/configurator   # NO CLOUDFLARE_API_TOKEN (R2-scoped token can't deploy)
npx wrangler r2 object put makerplane-configs/assets/editor/svs/<scene>.json --file ... --content-type application/json --remote
```
The upload is live at once; no Worker deploy is needed.

**Pi reference captures** (fallback webps + fidelity A/B frames) are taken at
the exporter's poses: stop pyefis (`systemctl --user stop pyefis`), then
`QT_QPA_PLATFORM=eglfs QT_QPA_EGLFS_KMS_CONFIG=~/eglfs_hdmi.json
SVS_TERRAIN_ONLY=1 SVS_LAT/LON/ALT/HEAD=...
SVS_RANGE=15 SVS_AUTO_RANGE=false SVS_TILE_PATH=$HOME/EarthData/srtm3
SVS_SCREENSHOT=/tmp/x.png SVS_SCREENGRAB=1 SVS_SCREENSHOT_DELAY_MS=7000
timeout 60 ~/pyEfis/.venv/bin/python tests/visual_svs_test.py`, restart
pyefis. Output is 1920x1080 regardless of SVS_W/H (eglfs fullscreens).

**Validation workflow that worked:** extract the editor functions by brace
matching into a standalone proto page (inline the patch JSON — file:// fetch
is blocked), screenshot via the browse skill, PIL blend/diff against the Pi
capture. Structural alignment (runways, ridgelines) is the pass signal;
tonal deltas get tuned against the constants above.

**Known gaps (good next increments):** no airport flag poles / obstacle
markers in the canvas (device draws them; data could ride in the patch);
coastal zero-elev flats (Goleta Slough) render water-blue where the device
shows land — proper fix is shipping water-DB polygons in the patch;
`font_percent` doesn't drive twin label sizes yet; garmin chevron geometry
redo pending (pyEfis #85).

## Instrument-fidelity rule (important)

**HARD RULE: the live previews must reproduce what the device (pyEfis) actually
renders, as closely as the technology reasonably allows. No freelancing on
instrument appearance in the configurator.** This is a *fidelity* requirement, not
a style — the target look is whatever the pyEfis widget draws, whatever that look
is. pyEfis is the single source of truth; the twin tracks it and never invents.
**When building or changing an instrument twin: render the real pyEfis widget
first, then match it.** (The pyEfis visuals are themselves a work in progress
toward a category-leading catalog — when a widget's look improves, its twin
follows.)
- Reference renders: `python tools/render_instrument.py <type> --safe -o out.png`
  (in pyEfis; QPainter widgets render offscreen, GL/SVS do not).
- SVS/Virtual VFR: GL can't render in a browser or headless. Capture real frames
  with `tests/visual_svs_test.py` (`SVS_SCREENSHOT` + `SVS_SCREENGRAB`,
  `SVS_W/SVS_H` for size) on a machine with a GPU + local terrain data;
  the look is **hypsometric** (green below you → yellow/red near your altitude →
  magenta/purple above → blue sky, with a wireframe mesh + airport flags).
- Growing the catalog (more instrument types, variations, and visual quality) is
  an active goal. Every new type/variation is still bound by the fidelity rule above.

## Status / next

Done: auth, projects/devices/configs CRUD, the full editor with live
device-faithful previews, and **device deployment** (claim-code pairing →
scoped device token → `pyefis-data config-pull` with snapshot + crash
rollback). Open: **#9** here (a running device can lag the latest design) and pyEfis
**#85** (aircraft-symbol variants). Live thread state: `../../STATE.md`.

## Conventions

- No emojis in code or commit messages.
- Prefer a focused commit per change; the user values commit-history granularity.
- Two repos move together for editor work: pyEfis (`dev`, schema/assets) and
  makerplane-data (`dev`, this Worker). Note both SHAs when relevant, and
  promote them in lockstep through `qa` → prod.
- Don't commit generated assets here — they live in R2, sourced from pyEfis.
