# docs/ index

Routing file for this docs tree: what each document is and whether it is
**live reference** or a **historical record**. Plans that shipped are kept for
the record — check status here before acting on any individual doc.

Conventions match the pyEfis docs index: new docs carry a dated `Status:`
header; executed plans get marked `COMPLETE — historical` in place; when a
doc's guidance needs correcting twice, fix the doc (edit the source, not the
output); adding a doc means adding its line here. Live workstream state lives
in the workspace ledger (`makerplane/STATE.md`, local umbrella dir).

## Reference & runbooks (live — trust these)

| Doc | What |
|---|---|
| [cloudflare_setup.md](cloudflare_setup.md) | Reproduce-from-nothing Cloudflare runbook (R2, Worker, D1) |
| [ci_build_pipeline.md](ci_build_pipeline.md) | CI / daily cyclical build pipeline |
| [release_process.md](release_process.md) | **PROCESS** — versioned `dev→qa→main` releases + tag; the kind-on-main-before-publish rule (adopted 2026-08-01) |
| [panel_config_format.md](panel_config_format.md) | Panel/screen config format the configurator emits |
| [device_deployment.md](device_deployment.md) | Device pairing + config-pull deployment path |
| [on_device_pack_picker.md](on_device_pack_picker.md) | On-device pack picker (shipped) |
| [terrain.md](terrain.md) · [water.md](water.md) · [roads.md](roads.md) · [airspace_cifp.md](airspace_cifp.md) | Per-kind pack build notes |
| [LICENSE-AUDIT.md](LICENSE-AUDIT.md) | Component → license map (authoritative with per-file SPDX) |
| [AC-DP-001-architecture-disclosure.md](AC-DP-001-architecture-disclosure.md) | Defensive publication — awaiting Bill's TDCommons submission |

## Specs & plans (open)

| Doc | Status |
|---|---|
| [pack_report.md](pack_report.md) | SCHEMA 2026-10-28 — `pack-report/1` per-pack test record + the five additive manifest fields (TV1); the `auspex` section approved 2026-11-01, AER-4581 (`packtool report --auspex`) |
| [environments.md](environments.md) | SPEC, §9 locked 2026-07-08 — DEV/QA/PROD env split; **implementation not started** |
| [dev_navdata_environment.md](dev_navdata_environment.md) | DESIGN NOTE 2026-08-01 — a DEV pack origin (`dev.navdata`); fills the "navdata OUT" gap in environments.md; **open decisions for Bill** |
| [canfix_configurator.md](canfix_configurator.md) | SPEC — V-speed/gauge-band profiles → fixgw init_data; **awaiting Bill's review** |
| [control_bindings.md](control_bindings.md) | SPEC — control-bindings umbrella (Button shipped) |
| [knob_encoder_configurator.md](knob_encoder_configurator.md) | SPEC — knob/encoder bindings (awaiting hardware) |
| [control_head_configurator.md](control_head_configurator.md) | BRIEF 2026-12-03 (TESS8, AER-7224) — the Tessera control head in the configurator: module catalogue, touch-size and legibility rules, free-page writes, delivery, preview; decided by Bill 2026-12-04 (up to two heads per device; no rail tap moves focus; the gear toggles the menu); no code until promoted |
| [soft_controls_configurator.md](soft_controls_configurator.md) | Soft-controls configurator notes |
| [hpf_holds.md](hpf_holds.md) | VERIFIED 2026-11-22 (HOLDFIX3, AER-6323) — NASR HPF as the source of published holds: fields, CIFP cross-check, proposed `holds` tables, rollout order |
| [magmodel.md](magmodel.md) | MAGVAR2a (AER-7892) — the `magmodel` pack: NCEI's WMM coefficients as `mp-magmodel/1` JSON, the test-value checks, the device path for fix-gateway, the publish gate's GNSS checks and the daily build (RAIM1b) |
| [gnss.md](gnss.md) | RAIM1 (AER-6755) — the `gnss` pack: NAVCEN almanac + NANUs, the `mp-gnss/1` JSON, fail-closed checks, the device path for fix-gateway; built, not yet published |
| [nasr_2601_dpn_prep.md](nasr_2601_dpn_prep.md) | Prep for the NASR 26-01 DPN subscriber change (companion PDF here) |
| [regionalize_bulk_packs.md](regionalize_bulk_packs.md) | PLAN — extend the provider model to water/highways/obstacles |
| [canadian_airports.md](canadian_airports.md) | Airport provider model via OurAirports — prototype proven |
| [europe_coverage.md](europe_coverage.md) | Parking lot — "not started, future Bill" |
| [svs_runway_terrain.md](svs_runway_terrain.md) | Investigation complete; decision DEFERRED to real-flight validation |
| [runway_profiles.md](runway_profiles.md) | SVSRWY2 (AER-9187) — the `runway_profiles` table in `airports-conus`: USGS 3DEP centreline heights anchored to the NASR ends, the trust rules and the 2613 measurements behind them |
| [aircraft_params_schema_env_prefix_fix.md](aircraft_params_schema_env_prefix_fix.md) | Env-prefix R2 gotcha note (untracked — should be committed) |
| [do200b_applicability.md](do200b_applicability.md) | RESEARCH BRIEF 2026-09-07 — DO-200B/AC 20-153B applicability; verdict: not legally required, adopt a per-source pedigree label on engineering merit, do nothing else |
| [route_sync.md](route_sync.md) | DESIGN PASS 2026-09-08 (FP9, AER-811) — configurator route/user-waypoint sync D1 schema, pull/push endpoints, token scope; **awaiting Bill's review, no code until approved** |
| [vfr_sectional_spike.md](vfr_sectional_spike.md) | BRIEF 2026-12-09 (SECT1, AER-7676): the VFR Sectional and TAC raster pack. Measured sizes per region, the tile scheme on the terrain cell grid, a `vfr_cycle()` (the VFR editions are not on the DOF grid), and Pi 5 draw cost. Nothing built. Bill ruled 2026-12-10: `charts` kind and rasterio approved, and ownship allowed on VFR raster charts (§5.1); the first publish is still his |
| [hangar_write_path.md](hangar_write_path.md) | BRIEF 2026-12-10 (WEB3, AER-7735): the hangar write path. Maintenance mode declared on the panel, a panel code for configuration writes, signed packs and config files handed to the existing installers by a maintenance service, local profile edit with a Python port of the compiler, and the sync rule. Nothing built; auth and sync are Bill's |
| [seattle_avionics_compatibility.md](seattle_avionics_compatibility.md) | RESEARCH BRIEF 2026-09-07 — licensing/interop evaluation vs. Seattle Avionics ChartData; verdict: distracts from CAP-206, do not pursue |

## Historical (executed — record only)

| Doc | Why kept |
|---|---|
| [data_manager_strategy.md](data_manager_strategy.md) | Strategy behind the shipped system (canonical copy; phases A–F live) |
| [data_manager_implementation.md](data_manager_implementation.md) | Phase plan A–G — execution record; A–F complete and live |
| [terrain_cloud_build_plan.md](terrain_cloud_build_plan.md) | Executed — terrain build is LIVE on the QNAP (EC2 remains the lift path) |
| [terrain_github_runner_plan.md](terrain_github_runner_plan.md) | PLAN, deferred — QNAP-as-runner variant, superseded by the direct QNAP build |
