// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// DSC3 (makerplane-data#501): the properties panel's options list opens on an
// instrument's basic options, in sections, with "Show all", a search across
// labels and help, a changed-only filter and a Reset per option. An option
// whose switch is off is hidden, a colour says which theme role it follows,
// and an option's help opens as a card on a click or a tap.
//
// Runs the REAL renderOptionList and optionField out of editor.html
// (brace-matched, see test/support/extract.mjs) over the moving map's 91
// options as pyEfis#1117 sorts them, from the dev schema
// (fixtures/options_list_moving_map.json, whose _source says where from).

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { editorSource, extractConst, extractFunction, optionFieldSource } from "./support/extract.mjs";

const src = editorSource();
const SCHEMA = JSON.parse(readFileSync(new URL("./fixtures/options_list_moving_map.json", import.meta.url), "utf8"));
const MAP = { ...SCHEMA.common_options, ...SCHEMA.instruments.moving_map.options };

// --- a small DOM whose events bubble, as an edit's change does on the page ---
class El {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this.parent = null;
    this.attrs = {}; this.listeners = {}; this.style = {}; this.dataset = {};
    this.className = ""; this.textContent = ""; this.title = ""; this.value = "";
    this.checked = false; this.disabled = false; this.hidden = false; this.type = "";
    this.open = false; this.href = "";
    const cls = new Set();
    this.classList = { add: (c) => cls.add(c), remove: (c) => cls.delete(c), contains: (c) => cls.has(c),
      toggle: (c, on) => ((on ?? !cls.has(c)) ? cls.add(c) : cls.delete(c)) };
  }
  set innerHTML(_) { this.children = []; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  appendChild(c) { c.parent = this; this.children.push(c); return c; }
  append(...cs) { for (const c of cs) this.appendChild(c); }
  addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn); }
  dispatch(ev) {
    const e = { target: this, key: undefined, preventDefault() {} };
    for (let n = this; n; n = n.parent) for (const fn of n.listeners[ev] || []) fn(e);
  }
  click() { this.dispatch("click"); }
}
const document = {
  createElement: (t) => new El(t),
  createTextNode: (t) => Object.assign(new El("#text"), { textContent: t }),
};
const walk = (e, out = []) => { for (const c of e.children) { out.push(c); walk(c, out); } return out; };
const visible = (e, root) => { for (let n = e; n && n !== root; n = n.parent) if (n.hidden) return false; return true; };

// --- the real functions ----------------------------------------------------------
const FNS = ["renderOptionList", "optionsView", "optionNeeds", "optionMatches", "optionSections", "optionShown",
  "layerGroupedOptions", "setOpt", "roundTrip", "refWrites", "colorTokenField"];
const CONSTS = ["OPTION_TOOLS_MIN", "ANN_TILES_OPTION"];

function editor(schema = SCHEMA) {
  const state = { schema, aircraftRefs: null };
  const redraws = { canvas: 0, props: 0 };
  const api = new Function("document", "state", "renderCanvas", "renderProps", `
    const COLOR_TOKENS = [], COLOR_PROP_TOKENS = {};
    const activeThemePreferences = () => ({}), themeColors = () => ({});
    const resolveColorToken = (t, colors) => colors[t] ?? null;
    const isColorToken = (v) => typeof v === "string" && /^[a-z]+\\.[a-z_]+$/.test(v);
    const aircraftRefField = () => document.createElement("select");
    ${optionFieldSource(src)}
    ${CONSTS.map((c) => extractConst(src, c)).join("\n")}
    ${FNS.map((n) => extractFunction(src, n)).join("\n\n")}
    return { renderOptionList, optionField, optionSections, layerGroupedOptions };`)(
    document, state, () => redraws.canvas++, () => redraws.props++);
  return { state, api, redraws };
}

// The options list drawn for `options`, and what it shows.
function panel(options = {}, { schema = SCHEMA, opts = MAP, view } = {}) {
  const ed = editor(schema);
  if (view) ed.state.optionsView = { all: false, query: "", changed: false, open: {}, ...view };
  const inst = { type: "moving_map", options: { ...options } };
  const p = new El("div");
  ed.api.renderOptionList(p, inst, opts);
  const nodes = walk(p);
  const fieldOf = (n) => nodes.find((f) => f.className.split(" ")[0] === "field" && f.children[0].textContent === (opts[n].label || n));
  // The options shown, in the panel's order.
  const shown = () => {
    const at = new Map(walk(p).map((e, i) => [e, i]));
    return Object.keys(opts).filter((n) => visible(fieldOf(n), p)).sort((a, b) => at.get(fieldOf(a)) - at.get(fieldOf(b)));
  };
  const button = (text) => nodes.find((e) => e.tagName === "BUTTON" && e.textContent === text);
  const sections = () => nodes.filter((e) => e.className === "opt-group");
  return { ed, inst, p, nodes, fieldOf, shown, button, sections };
}
const BASIC = Object.keys(MAP).filter((n) => MAP[n].tier === "basic");

test("the moving map opens on its 12 basic options", () => {
  const { shown } = panel();
  assert.equal(BASIC.length, 12);
  assert.deepEqual(shown().sort(), [...BASIC].sort());
});

test("Show all reaches every option, once every switch an option needs is on", () => {
  const switches = Object.fromEntries([...new Set(Object.values(MAP).map((o) => o.depends_on).filter(Boolean))]
    .map((n) => [n, true]));
  const { shown, button, nodes } = panel(switches);
  const all = button("Show all");
  assert.equal(all.getAttribute("aria-pressed"), "false");
  all.click();
  assert.equal(all.getAttribute("aria-pressed"), "true");
  assert.deepEqual([...shown()].sort(), Object.keys(MAP).sort());
  assert.equal(nodes.find((e) => e.className === "muted opt-shown").textContent, `${Object.keys(MAP).length} of ${Object.keys(MAP).length}`);
  all.click();
  assert.deepEqual(shown().sort(), [...BASIC].sort(), "off again, back to the basic ones");
});

test("search finds an advanced option by a word in its help, not just its label", () => {
  // The airways layer: advanced, and "victor" is in its help, not its label.
  assert.equal(MAP.layer_airways.tier, "advanced");
  assert.match(MAP.layer_airways.help, /victor/);
  assert.doesNotMatch(MAP.layer_airways.label, /victor/i);
  const { shown, nodes } = panel();
  assert.ok(!shown().includes("layer_airways"));
  const box = nodes.find((e) => e.type === "search");
  box.value = "Victor"; box.dispatch("input");
  assert.deepEqual(shown(), ["layer_airways"], "found by a word of its help, in any case");
  box.value = ""; box.dispatch("input");
  assert.deepEqual(shown().sort(), [...BASIC].sort(), "an empty search goes back to the basic ones");
});

test("a search finds an option whose switch is off, and says which switch it needs", () => {
  const { shown, fieldOf } = panel({}, { view: { query: "charts path" } });
  assert.equal(MAP.charts_path.depends_on, "layer_charts");
  assert.equal(MAP.layer_charts.default, false);
  assert.deepEqual(shown(), ["charts_path"]);
  const note = walk(fieldOf("charts_path")).find((e) => e.className === "opt-needs");
  assert.equal(note.hidden, false);
  assert.equal(note.textContent, `Needs ${MAP.layer_charts.label} on`);
});

test("an option whose switch is off is hidden, and follows the switch when it is turned on", () => {
  const { shown, fieldOf, inst } = panel({}, { view: { all: true } });
  assert.ok(!shown().includes("charts_path"), "the charts layer is off, so its path is hidden");
  const sw = fieldOf("layer_charts").children.find((c) => c.type === "checkbox");
  sw.checked = true; sw.dispatch("change");
  assert.equal(inst.options.layer_charts, true);
  assert.ok(shown().includes("charts_path"), "turned on, its path shows");
  // A chain: the ring labels' angle needs the labels, which need the rings.
  const deep = panel({ layer_range_rings: false }, { view: { all: true } });
  assert.ok(!deep.shown().includes("range_ring_label_angle"));
});

test("Changed lists only what the panel sets, and Reset unsets an option", () => {
  const { shown, button, fieldOf, inst, ed } = panel({ range_nm: 40, declutter: false });
  button("Changed").click();
  assert.deepEqual(shown().sort(), ["declutter", "range_nm"]);
  const reset = walk(fieldOf("range_nm")).find((e) => e.className === "opt-reset");
  assert.equal(reset.hidden, false);
  assert.equal(reset.getAttribute("role"), "button");
  reset.click();
  assert.equal(Object.hasOwn(inst.options, "range_nm"), false, "unset: the device uses its default");
  assert.equal(ed.redraws.props, 1, "the panel redraws to show the default");
  // An option the panel does not set has no Reset.
  assert.equal(walk(fieldOf("orientation")).find((e) => e.className === "opt-reset").hidden, true);
});

test("a Reset appears as soon as an edit sets the option", () => {
  const { fieldOf } = panel();
  const f = fieldOf("range_nm");
  const reset = walk(f).find((e) => e.className === "opt-reset");
  assert.equal(reset.hidden, true);
  const inp = f.children.find((c) => c.tagName === "INPUT");
  inp.value = "25"; inp.dispatch("input");
  assert.equal(reset.hidden, false);
});

test("sections follow pyEfis's group order, the first open and the rest closed", () => {
  const { sections } = panel({}, { view: { all: true } });
  const order = SCHEMA.option_groups.map((g) => g.label);
  const labels = sections().filter((s) => !s.hidden).map((s) => s.children[0].children[0].textContent);
  // The font options are common to every instrument and not yet sorted: last, in More.
  assert.deepEqual(labels, [...order.filter((l) => labels.includes(l)), "More"]);
  const open = sections().filter((s) => !s.hidden && s.open);
  assert.equal(open.length, 1);
  assert.equal(open[0], sections().find((s) => !s.hidden));
});

test("the basic options are a short list: every section they fall in is open", () => {
  const { sections } = panel();
  const shown = sections().filter((s) => !s.hidden);
  assert.ok(shown.length > 1);
  assert.ok(shown.every((s) => s.open));
});

test("a section the user opens stays open for that instrument type", () => {
  const first = panel({}, { view: { all: true } });
  const view = first.ed.state.optionsView;
  const layers = first.sections().find((s) => s.children[0].children[0].textContent === "Layers");
  layers.children[0].click();   // the summary: records the click before the toggle
  assert.equal(view.open["moving_map:layers"], true);
});

test("an instrument whose options carry no tier or group lists them all, flat, as before", () => {
  const bare = Object.fromEntries(Object.entries(MAP).map(([n, o]) => [n, { ...o, group: null, tier: null }]));
  const { shown, sections, ed, button } = panel({ layer_roads: true, touch_gestures: true, zoom_rail: true,
    layer_charts: true, layer_terrain: true, layer_range_rings: true, range_ring_labels: true,
    layer_flight_plan: true }, { opts: bare });
  assert.equal(sections().length, 0);
  assert.equal(button("Show all"), undefined, "no tier, no Show all");
  assert.deepEqual(shown(), ed.api.layerGroupedOptions(Object.keys(bare)).map(([n]) => n));
});

test("a colour that carries a token says it follows the theme, and as which role", () => {
  const { fieldOf } = panel({ road_color: "#ff0000", layer_roads: true }, { view: { all: true } });
  const note = (n) => walk(fieldOf(n)).find((e) => e.className === "muted color-theme");
  assert.equal(MAP.symbol_color.token, "nav.ownship");
  assert.equal(note("symbol_color").textContent, "Follows the theme: nav.ownship");
  assert.equal(note("road_color").textContent, "A fixed colour: the theme's map.road no longer applies");
  assert.equal(note("road_casing_color").hidden, true, "no token, nothing to say");
});

test("an option's help opens as a card on a click, with its unit, range and manual page", () => {
  const { fieldOf } = panel();
  const f = fieldOf("range_nm");
  const info = walk(f).find((e) => e.className === "info");
  const card = f.children.find((e) => e.className === "opt-help");
  assert.equal(info.getAttribute("role"), "button");
  assert.equal(info.getAttribute("aria-expanded"), "false");
  assert.equal(card.hidden, true);
  info.click();
  assert.equal(card.hidden, false);
  assert.equal(info.getAttribute("aria-expanded"), "true");
  const text = walk(card).map((e) => e.textContent).join(" | ");
  assert.match(text, new RegExp(`From ${MAP.range_nm.min} to ${MAP.range_nm.max} NM`));
  const link = walk(card).find((e) => e.tagName === "A");
  assert.equal(link.href, "https://github.com/billmallard/pyEfis/wiki/" + MAP.range_nm.doc);
  info.click();
  assert.equal(card.hidden, true);
});

test("optionField's control stays its last child, where the other tests drive it", () => {
  const { ed } = panel();
  const f = ed.api.optionField({ type: "moving_map", options: {} }, "range_nm", MAP.range_nm);
  assert.equal(f.children.at(-1).tagName, "INPUT");
});
