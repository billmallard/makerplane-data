// SPDX-License-Identifier: AGPL-3.0-or-later
//
// INS4 (AER-6587): tools/schema_twin_check.mjs, the check pyEfis CI runs
// against the schema.json it has just built, finds each kind of drift the
// twins can have from the spec, and nothing on a schema they agree with.
//
// The fixture is the dev schema.json the editor loaded on 2026-12-02
// (https://pyefis-dev.aerocommons.org/assets/editor/schema.json, sha256
// 2256449fc54441330c4a80a391f7fe57bd48f7abe43d8bcfc406731edbca41be,
// pyefis_commit 3625d7d, the pyEfis#697 merge), unmodified. Every seeded
// change below is applied to a copy of it.

import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { PLACEHOLDER_ONLY, checkSchemaTwins, twinTypes } from "../tools/schema_twin_check.mjs";
import { editorSource, extractFunction } from "./support/extract.mjs";

const RAW = readFileSync(new URL("./fixtures/schema_pyefis_dev.json", import.meta.url), "utf8");
const fresh = () => JSON.parse(RAW);
// The editor twins com_radio ahead of this fixture (pyEfis #752 adds the
// type), so it notes as undeclared. Drop this once the fixture declares it.
// Until then its entry comes from the com_radio oracle's fixture, which
// records the schema entry pyEfis builds (AER-7531). nav_radio is twinned
// ahead of the fixture the same way (pyEfis #771 adds the type, AER-7862),
// its entry from the nav_radio oracle's fixture, so it too notes as
// undeclared. fuel_load is listed placeholder-only ahead of the fixture
// (pyEfis #896 adds the type, AER-8199), so it notes as undeclared too.
// audio_panel is twinned ahead of the fixture as nav_radio was (pyEfis #931
// adds the type, AER-8480), its entry from the audio_panel oracle's
// fixture. xpdr was listed placeholder-only ahead of the fixture (pyEfis
// #919, AER-8494) until its twin landed (makerplane-data #422, AER-8562);
// it is now twinned ahead of the fixture the same way, its entry from the
// xpdr oracle's fixture (pyEfis #935). leg_line is listed placeholder-only
// ahead of the fixture as fuel_load was (pyEfis #1157 adds the type,
// AER-9475), so it notes as undeclared too.
const AHEAD = ["com_radio", "nav_radio", "fuel_load", "xpdr", "audio_panel", "leg_line"];
const COM_RADIO = JSON.parse(readFileSync(new URL("./fixtures/com_radio_pyefis.json", import.meta.url), "utf8")).schema_entry;
const NAV_RADIO = JSON.parse(readFileSync(new URL("./fixtures/nav_radio_pyefis.json", import.meta.url), "utf8")).schema_entry;
const AUDIO_PANEL = JSON.parse(readFileSync(new URL("./fixtures/audio_panel_pyefis.json", import.meta.url), "utf8")).schema_entry;
const XPDR = JSON.parse(readFileSync(new URL("./fixtures/xpdr_pyefis.json", import.meta.url), "utf8")).schema_entry;
const unlisted = (notes) => notes.filter((n) => !AHEAD.some((t) => n.startsWith(`${t}:`))
  && !n.startsWith("bar_style:"));
// bar_style is checked ahead of the fixture the same way (pyEfis #1048 adds
// it to both bar gauges, AER-9162), its entries from the trim oracle's
// fixture, which records the options pyEfis builds; until the fixture
// declares it, the dev schema notes it as undeclared.
const TRIM_OPTIONS = JSON.parse(readFileSync(new URL("./fixtures/trim_bar_pyefis.json", import.meta.url), "utf8")).schema_options;
const withBarStyle = (s) => {
  for (const [t, o] of Object.entries(TRIM_OPTIONS)) Object.assign(s.instruments[t].options, structuredClone(o));
  return s;
};
const SRC = editorSource();
const TOOL = fileURLToPath(new URL("../tools/schema_twin_check.mjs", import.meta.url));

// A schema from before INS4's pyEfis half, which did not stamp its commit.
const unstamped = (s) => {
  delete s.pyefis_commit;
  return s;
};
const only = (r, re) => {
  assert.ok(r.errors.length >= 1, "expected an error");
  for (const e of r.errors) assert.match(e, re);
};

test("the dev schema: nothing to report", () => {
  const r = checkSchemaTwins(fresh(), SRC);
  assert.deepEqual({ ...r, notes: unlisted(r.notes) }, { errors: [], warnings: [], notes: [] });
});

test("a schema with no stamp: no errors, and the one warning is the missing stamp", () => {
  const r = checkSchemaTwins(unstamped(fresh()), SRC);
  assert.deepEqual(r.errors, []);
  assert.equal(r.warnings.length, 1);
  assert.match(r.warnings[0], /^pyefis_commit:/);
});

// --- a seeded change to a spec enum or default is an error ----------------

test("fd_style: a new style, a dropped one, or a new default", () => {
  for (const edit of [
    (f) => f.enum.push("flight_path"),
    (f) => f.enum.splice(1, 1),
    (f) => { f.default = "cross_pointer"; },
  ]) {
    const s = fresh(); edit(s.instruments.atitude_indicator.options.fd_style);
    only(checkSchemaTwins(s, SRC), /^atitude_indicator\.fd_style /);
  }
});

test("bar_style: the bar gauges as pyEfis #1048 declares them agree with BAR_STYLES", () => {
  const r = checkSchemaTwins(withBarStyle(fresh()), SRC);
  assert.deepEqual(r.errors, []);
  assert.ok(!r.notes.some((n) => n.startsWith("bar_style:")));
  assert.ok(checkSchemaTwins(fresh(), SRC).notes.some((n) => /^bar_style: no type declares it/.test(n)));
});

test("bar_style: a new style, a dropped one, or a new default", () => {
  for (const t of Object.keys(TRIM_OPTIONS))
    for (const edit of [
      (f) => f.enum.push("needle"),
      (f) => f.enum.splice(1, 1),
      (f) => { f.default = "trim"; },
    ]) {
      const s = withBarStyle(fresh()); edit(s.instruments[t].options.bar_style);
      only(checkSchemaTwins(s, SRC), new RegExp(`^${t}\\.bar_style `));
    }
});

test("static_text alignment: a new value, or a default the unset preview does not match", () => {
  let s = fresh(); s.instruments.static_text.options.alignment.enum.push("AlignJustify");
  only(checkSchemaTwins(s, SRC), /^static_text\.alignment enum/);
  s = fresh(); s.instruments.static_text.options.alignment.default = "AlignCenter";
  only(checkSchemaTwins(s, SRC), /^static_text\.alignment default "AlignCenter" previews center/);
});

test("a colour default: autopilot panel, AP strip, value_text", () => {
  for (const [type, opt, re] of [
    ["autopilot_panel", "active_color", /^AP_COLORS\.active_color /],
    ["ap_annunciator", "warning_color", /^AP_STRIP_COLORS\.warning_color /],
    ["value_text", "prefix_color", /^VALUE_TEXT_DEFAULTS\.prefix_color /],
  ]) {
    const s = fresh(); s.instruments[type].options[opt].default = "#123456";
    only(checkSchemaTwins(s, SRC), re);
  }
  // Case is not a colour change.
  const s = fresh(); s.instruments.autopilot_panel.options.active_color.default = "#00FF00";
  assert.deepEqual(checkSchemaTwins(s, SRC).errors, []);
});

test("com_radio has a twin: pyEfis's entry passes, and its colour defaults are checked", () => {
  let s = withBarStyle(fresh());
  s.instruments.com_radio = structuredClone(COM_RADIO);
  const r = checkSchemaTwins(s, SRC);
  assert.deepEqual({ ...r, notes: r.notes.filter((n) => !/^(nav_radio|fuel_load|xpdr|audio_panel|leg_line):/.test(n)) },
    { errors: [], warnings: [], notes: [] });
  s = fresh();
  s.instruments.com_radio = structuredClone(COM_RADIO);
  s.instruments.com_radio.options.lamp_color.default = "#00ff80";
  only(checkSchemaTwins(s, SRC), /^CR_COLORS\.lamp_color "#00ff00" != com_radio default "#00ff80"/);
  s = fresh();
  s.instruments.com_radio = { ...structuredClone(COM_RADIO), options: {} };
  only(checkSchemaTwins(s, SRC), /^CR_COLORS\.[a-z_]+: com_radio declares no default for it/);
});

test("nav_radio has a twin: pyEfis's entry passes, and its colour defaults are checked", () => {
  let s = withBarStyle(fresh());
  s.instruments.nav_radio = structuredClone(NAV_RADIO);
  const r = checkSchemaTwins(s, SRC);
  assert.deepEqual({ ...r, notes: r.notes.filter((n) => !/^(com_radio|fuel_load|xpdr|audio_panel|leg_line):/.test(n)) },
    { errors: [], warnings: [], notes: [] });
  assert.ok(!PLACEHOLDER_ONLY.includes("nav_radio"));
  s = fresh();
  s.instruments.nav_radio = structuredClone(NAV_RADIO);
  s.instruments.nav_radio.options.tag_color.default = "#00ff80";
  only(checkSchemaTwins(s, SRC), /^NR_COLORS\.tag_color "#00ff00" != nav_radio default "#00ff80"/);
  s = fresh();
  s.instruments.nav_radio = { ...structuredClone(NAV_RADIO), options: {} };
  only(checkSchemaTwins(s, SRC), /^NR_COLORS\.[a-z_]+: nav_radio declares no default for it/);
});

test("audio_panel has a twin: pyEfis's entry passes, and its colour defaults are checked", () => {
  let s = withBarStyle(fresh());
  s.instruments.audio_panel = structuredClone(AUDIO_PANEL);
  const r = checkSchemaTwins(s, SRC);
  assert.deepEqual({ ...r, notes: r.notes.filter((n) => !/^(com_radio|nav_radio|fuel_load|xpdr|leg_line):/.test(n)) },
    { errors: [], warnings: [], notes: [] });
  assert.ok(!PLACEHOLDER_ONLY.includes("audio_panel"));
  s = fresh();
  s.instruments.audio_panel = structuredClone(AUDIO_PANEL);
  s.instruments.audio_panel.options.mode_color.default = "#4d8d00";
  only(checkSchemaTwins(s, SRC), /^AU_COLORS\.mode_color "#4d8dff" != audio_panel default "#4d8d00"/);
  s = fresh();
  s.instruments.audio_panel = { ...structuredClone(AUDIO_PANEL), options: {} };
  only(checkSchemaTwins(s, SRC), /^AU_COLORS\.[a-z_]+: audio_panel declares no default for it/);
});

test("xpdr has a twin: pyEfis's entry passes, and its colour defaults are checked", () => {
  let s = withBarStyle(fresh());
  s.instruments.xpdr = structuredClone(XPDR);
  const r = checkSchemaTwins(s, SRC);
  assert.deepEqual({ ...r, notes: r.notes.filter((n) => !/^(com_radio|nav_radio|fuel_load|audio_panel|leg_line):/.test(n)) },
    { errors: [], warnings: [], notes: [] });
  assert.ok(!PLACEHOLDER_ONLY.includes("xpdr"));
  s = fresh();
  s.instruments.xpdr = structuredClone(XPDR);
  s.instruments.xpdr.options.edit_color.default = "#00ff80";
  only(checkSchemaTwins(s, SRC), /^XP_COLORS\.edit_color "#00ffff" != xpdr default "#00ff80"/);
  s = fresh();
  s.instruments.xpdr = { ...structuredClone(XPDR), options: {} };
  only(checkSchemaTwins(s, SRC), /^XP_COLORS\.[a-z_]+: xpdr declares no default for it/);
});

test("a new colour option the twin does not know, and a value_text default that moves", () => {
  let s = fresh();
  s.instruments.autopilot_panel.options.glow_color = { type: "color", default: "#ff00ff" };
  only(checkSchemaTwins(s, SRC), /^AP_COLORS\.glow_color: missing/);
  s = fresh(); s.instruments.value_text.options.border_opacity.default = 80;
  only(checkSchemaTwins(s, SRC), /^VALUE_TEXT_DEFAULTS\.border_opacity /);
});

test("a per-type font default the text twin disagrees with is an error", () => {
  const s = fresh();
  s.instruments.value_text.options.font_family = { ...s.common_options.font_family, default: "Roboto" };
  only(checkSchemaTwins(s, SRC), /^TEXT_DEFAULTS\.value_text\.font "DejaVu Sans Condensed" != value_text\.font_family default "Roboto"/);
});

test("a common font default the text twins do not use, with no per-type one, is a warning for each", () => {
  const s = fresh();
  s.common_options.font_family.default = "Roboto";
  const r = checkSchemaTwins(s, SRC);
  assert.deepEqual(r.errors, []);
  assert.deepEqual(r.warnings.map((w) => w.split(":")[0]).sort(),
    ["heading_display", "numeric_display", "static_text", "value_text"]);
  for (const w of r.warnings) assert.match(w, /the twin's font is "DejaVu Sans Condensed".*the common one is "Roboto"/);
});

// --- twin coverage --------------------------------------------------------

test("the twin dispatch covers every type but the placeholder-only list", () => {
  const I = fresh().instruments;
  const twins = twinTypes(SRC, { instruments: I });
  assert.deepEqual(Object.keys(I).filter((t) => !twins.has(t)).sort(),
    PLACEHOLDER_ONLY.filter((t) => I[t]).sort());
});

test("fuel_load is placeholder-only: a schema declaring it with no twin passes", () => {
  const s = fresh();
  s.instruments.fuel_load = { label: "Fuel Load", options: {} };
  assert.deepEqual(checkSchemaTwins(s, SRC).errors, []);
  delete s.instruments.fuel_load;
  assert.ok(checkSchemaTwins(s, SRC).notes.includes("fuel_load: on PLACEHOLDER_ONLY, but the schema no longer declares it"));
});

test("xpdr has left PLACEHOLDER_ONLY: the twin draws it, and a dispatch without it is an error", () => {
  const s = fresh();
  s.instruments.xpdr = structuredClone(XPDR);
  assert.ok(twinTypes(SRC, s).has("xpdr"));
  assert.deepEqual(checkSchemaTwins(s, SRC).errors, []);
  const fn = extractFunction(SRC, "buildInstrumentTwin");
  const src = SRC.replace(fn, fn.replace('} else if (inst.type === "xpdr") {\n      el.appendChild(buildXpdr(inst));\n', ""));
  assert.notEqual(src, SRC);
  only(checkSchemaTwins(s, src), /^xpdr: no twin and not on PLACEHOLDER_ONLY/);
});

test("leg_line is placeholder-only: a schema declaring it with no twin passes", () => {
  const s = fresh();
  s.instruments.leg_line = { label: "Leg Line", options: {} };
  assert.deepEqual(checkSchemaTwins(s, SRC).errors, []);
  delete s.instruments.leg_line;
  assert.ok(checkSchemaTwins(s, SRC).notes.includes("leg_line: on PLACEHOLDER_ONLY, but the schema no longer declares it"));
});

test("weather_page is placeholder-only: a schema declaring it with no twin passes", () => {
  const s = fresh();
  s.instruments.weather_page = { label: "Weather", options: {} };
  assert.deepEqual(checkSchemaTwins(s, SRC).errors, []);
});

test("a new type with no twin, not on the list, is an error; a dropped one is only a note", () => {
  let s = fresh();
  s.instruments.engine_monitor = { label: "Engine Monitor", options: {} };
  only(checkSchemaTwins(s, SRC), /^engine_monitor: no twin and not on PLACEHOLDER_ONLY/);
  s = fresh(); delete s.instruments.weston; delete s.instruments.moving_map;
  const r = checkSchemaTwins(s, SRC);
  assert.deepEqual(r.errors, []);
  assert.deepEqual(unlisted(r.notes), ["weston: on PLACEHOLDER_ONLY, but the schema no longer declares it",
    "moving_map: the editor has a twin for it, but the schema no longer declares it"]);
});

test("a placeholder-only type that gains a twin must come off the list", () => {
  const fn = extractFunction(SRC, "buildInstrumentTwin");
  const src = SRC.replace(fn, fn.replace('} else if (inst.type === "moving_map") {',
    '} else if (inst.type === "weston") {\n      el.appendChild(buildWeston(inst));\n    } else if (inst.type === "moving_map") {'));
  assert.notEqual(src, SRC);
  only(checkSchemaTwins(fresh(), src), /^weston: has a twin now/);
});

test("an older schema (qa, main) without the newer types is notes, never errors", () => {
  const s = fresh();
  for (const t of ["autopilot_panel", "ap_annunciator"]) delete s.instruments[t];
  for (const t of ["atitude_indicator", "virtual_vfr"]) delete s.instruments[t].options.fd_style;
  const r = checkSchemaTwins(s, SRC);
  assert.deepEqual(r.errors, []);
  assert.ok(r.notes.some((n) => /^fd_style: no type declares it/.test(n)));
  assert.ok(r.notes.some((n) => /^autopilot_panel: not declared; AP_COLORS not checked/.test(n)));
});

// --- version, provenance, references -------------------------------------

test("schema_version: newer than the editor knows, or missing, is an error", () => {
  let s = fresh(); s.schema_version = 5;
  only(checkSchemaTwins(s, SRC), /^schema_version 5 is newer than the editor's SCHEMA_VERSION_MAX 4/);
  s = fresh(); delete s.schema_version;
  only(checkSchemaTwins(s, SRC), /^schema_version: missing/);
});

test("an aircraft_ref the resolver cannot resolve, or one declared two ways, is an error", () => {
  const tank = () => ({ ...fresh().instruments.arc_gauge.options.tank });
  let s = fresh(); s.instruments.checklist.options.list = { ...tank(), source: "aircraft.checklists" };
  only(checkSchemaTwins(s, SRC), /^checklist\.list: aircraft_ref source "aircraft\.checklists"/);
  s = fresh(); s.instruments.vertical_bar_gauge.options.tank.resolves = { dbkey: "slot_key" };
  only(checkSchemaTwins(s, SRC), /^vertical_bar_gauge\.tank: an aircraft_ref declared differently/);
  s = fresh(); s.instruments.arc_gauge.options.tank.multi = true;
  only(checkSchemaTwins(s, SRC), /^arc_gauge\.tank: a multi aircraft_ref/);
  s = fresh(); s.instruments.numeric_display.options.tank = tank();
  assert.deepEqual(checkSchemaTwins(s, SRC).errors, [], "a new type with the tank prop is fine");
});

// --- the command line pyEfis CI runs --------------------------------------

test("CLI: exit 0 on the dev schema, 1 unstamped under --strict, 1 on a seeded change, 2 with no path", () => {
  const dir = mkdtempSync(join(tmpdir(), "ins4-"));
  const write = (name, doc) => { const p = join(dir, name); writeFileSync(p, JSON.stringify(doc)); return p; };
  const run = (...a) => spawnSync(process.execPath, [TOOL, ...a], { encoding: "utf8" });
  const dev = write("dev.json", fresh());
  assert.equal(run(dev).status, 0);
  assert.equal(run(dev, "--strict").status, 0);
  assert.equal(run(write("unstamped.json", unstamped(fresh())), "--strict").status, 1);
  const bad = fresh(); bad.instruments.atitude_indicator.options.fd_style.enum.push("flight_path");
  const r = run(write("bad.json", bad));
  assert.equal(r.status, 1);
  assert.match(r.stdout, /^error: atitude_indicator\.fd_style enum/m);
  assert.equal(run().status, 2);
});
