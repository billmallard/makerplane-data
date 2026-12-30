// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// EDT1 (makerplane-data#502): every editor control that is not drawn from the
// schema has a tooltip and an accessible name, held in one table in the page
// (CONTROL_HELP in editor.html). The areas are the toolbar, the code pane, the
// screens bar, the layer, position, knob and preview controls, and the options
// list's search, filters and Reset (DSC3).
//
// The toolbar and the code pane are markup, so they are read from the page
// source. The rest is built at run time, so this runs the REAL functions out
// of editor.html (brace-matched, see test/support/extract.mjs) against a
// small DOM and checks every control they draw. A control added to one of
// these areas with no CONTROL_HELP entry fails here.

import { test } from "node:test";
import assert from "node:assert/strict";
import { controlHelpSource as helpTableSource, editorSource, extractConst, extractFunction, optionFieldSource }
  from "./support/extract.mjs";

const src = editorSource();

// CONTROL_HELP is a multi-line object, so take it from its line to the
// closing brace rather than through extractConst's one-liner match.
const controlHelpSource = () => helpTableSource(src);
const HELP = new Function(`${controlHelpSource()}\nreturn CONTROL_HELP;`)();

// --- a small DOM --------------------------------------------------------------
class El {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this.parent = null;
    this.attrs = {}; this.handlers = {}; this.style = {}; this.dataset = {};
    this.className = ""; this.textContent = ""; this.title = ""; this.value = "";
    this.checked = false; this.disabled = false; this.hidden = false; this.type = "";
    const cls = new Set();
    this.classList = {
      add: (c) => cls.add(c), remove: (c) => cls.delete(c), contains: (c) => cls.has(c),
      toggle: (c, on) => ((on ?? !cls.has(c)) ? cls.add(c) : cls.delete(c)),
    };
  }
  set innerHTML(_) { this.children = []; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  appendChild(c) { if (c && typeof c === "object") c.parent = this; this.children.push(c); return c; }
  append(...cs) { for (const c of cs) this.appendChild(c); }
  addEventListener(ev, fn) { this.handlers[ev] = fn; }
  closest(sel) {
    for (let e = this; e; e = e.parent) if (e.tagName === sel.toUpperCase()) return e;
    return null;
  }
}
const document = {
  createElement: (t) => new El(t),
  createTextNode: (t) => Object.assign(new El("#text"), { textContent: t }),
};
El.prototype.click = function () { this.handlers.click?.({ preventDefault() {} }); };

const CONTROL_TAGS = new Set(["BUTTON", "INPUT", "SELECT", "TEXTAREA"]);
function controlsIn(root, out = []) {
  for (const c of root.children || []) {
    if (!(c instanceof El)) continue;
    // A hidden file picker is opened by its button, never reached on its own.
    // A span with the button role is a control too (an option's Reset), but
    // not an option's help button: its tooltip is the option's own help,
    // drawn from the schema.
    const role = c.getAttribute("role") === "button" && c.className !== "info";
    if ((CONTROL_TAGS.has(c.tagName) || role) && !(c.type === "file" && c.hidden)) out.push(c);
    controlsIn(c, out);
  }
  return out;
}
const textOf = (e) => (e.textContent || "") + (e.children || []).map(textOf).join("");
// The accessible name: aria-label, else a button's own text, else the text of
// the label that wraps it.
function accessibleName(c) {
  if (c.getAttribute("aria-label")) return c.getAttribute("aria-label");
  if (c.tagName === "BUTTON" && textOf(c).trim()) return textOf(c).trim();
  const l = c.closest("label");
  return l ? textOf(l).trim() : "";
}

// --- the real functions ----------------------------------------------------------
const CONSTS = ["KNOB_DEFAULTS", "DESCRIBED_SAMPLE", "DESCRIBED_PREVIEW_LABELS", "HSI_BRG_PREVIEW_LABELS",
  "SVS_DIM_PREVIEW_LEVELS"];
const FUNCS = ["helpOn", "renderScreensBar", "layerLabel", "renderProps", "renderNestedProps", "numGrid",
  "knobCapable", "knobOrderOf", "knobRing", "knobBindingMode", "setKnobBinding", "knobKeyChoices",
  "knobItemLabel", "renderKnobPanel", "renderKnobInstrument", "describedPreviewControl",
  "hsiBrgPreviewControl", "svsDimPreviewControl", "describedArtControl", "artUploadOffered",
  "renderOptionList", "optionsView", "optionNeeds", "optionMatches", "optionSections", "optionShown",
  "layerGroupedOptions", "setOpt", "roundTrip", "refWrites"];
const body = optionFieldSource(src) + "\n"
  + [...CONSTS, "OPTION_TOOLS_MIN", "ANN_TILES_OPTION"].map((c) => extractConst(src, c)).join("\n") + "\n"
  + FUNCS.filter((f) => f !== "helpOn").map((f) => extractFunction(src, f)).join("\n\n");

const SCHEMA = {
  common_options: {},
  instruments: {
    arc_gauge: { label: "Arc gauge", options: {}, encoder: { selectable: true, editable: true, options: [] } },
    tab_section: { label: "Tab section", options: {}, containers: [{ name: "tabs" }] },
    moving_map: { label: "Moving map", options: {
      range_nm: { type: "number", default: 10, label: "Range (NM)", group: "scale", tier: "basic" },
      layer_roads: { type: "boolean", default: false, label: "Layer: roads", group: "layers", tier: "advanced" },
    } },
  },
  option_groups: [{ id: "scale", label: "Scale" }, { id: "layers", label: "Layers" }],
};
const at = (type, extra = {}) => ({ type, row: 0, column: 0, span: { rows: 10, columns: 10 }, options: {}, ...extra });

function makeEditor() {
  const gauge = at("arc_gauge", { options: { name: "RPM", encoder_order: 10 } });
  const child = at("arc_gauge");
  const tabs = at("tab_section", { tabs: [{ label: "ENGINE", instruments: [child] }] });
  const group = { type: "group", id: "g1", row: 0, column: 0, span: { rows: 20, columns: 20 } };
  const instruments = [gauge, tabs, group];
  const els = { "screens-bar": new El("div"), props: new El("div") };
  const state = {
    schema: SCHEMA, groupsById: { g1: { label: "Engine cluster", instruments: [] } },
    fixKeys: [{ key: "ENC3", description: "Encoder 3" }, { key: "BTN3", description: "Button 3" }],
    defaultScreen: "PANEL", active: 1, selected: 2, nestedSel: null,
    screens: [
      { name: "PANEL", layout: { rows: 110, columns: 200 }, instruments },
      { name: "MAP", layout: { rows: 110, columns: 200 }, instruments: [],
        extra: { encoder: "ENC3", encoder_button: "BTN3", encoder_timeout: 10000 } },
    ],
    instruments, layout: { rows: 110, columns: 200 }, screen: { width: 1280, height: 800, inches: null },
    describedPreview: "live", hsiBrgPreview: "boot", svsPreviewDim: 100,
    described: { "user.oil": { doc: { art: { draw: [{}], source: { name: "oil.svg" } } }, text: "" } },
    svgArt: { withoutArt: () => "" },
  };
  // What the drawn controls call when used, or what the areas read beside
  // them: none of it runs to draw a control, so a no-op stands in.
  const STUBS = ["renderCanvas", "syncCode", "select", "selectNested", "switchScreen", "addScreen",
    "renameScreen", "setDefaultScreen", "deleteScreen", "renderCasWarning", "moveSelected", "ungroup",
    "repositionSelected", "moveKnobRing", "setKnobReachable", "moveOutOfTab", "showArtDialog",
    "prepareArt", "sha256Hex", "addDescription", "setStatus"];
  const api = new Function("document", "state", "$", "location", "__noop",
    `${STUBS.map((n) => `const ${n} = __noop;`).join("\n")}
    const migrationOffer = () => null, dpi = () => null, artReleaseNote = () => "";
    const ART_MIN_PYEFIS = null, ART_PROD_HOST = "pyefis.aerocommons.org";
    ${body}
    return { renderScreensBar, renderProps, renderNestedProps, renderKnobInstrument,
      describedPreviewControl, hsiBrgPreviewControl, svsDimPreviewControl, describedArtControl,
      renderOptionList };`)(
    document, state, (id) => els[id], { hostname: "dev.example" }, () => {});
  return { state, api, els, gauge, tabs };
}

// Every control the run-time areas draw, each with the area it came from.
function runtimeControls() {
  const { state, api, els, gauge } = makeEditor();
  const out = [];
  const take = (area, root) => { for (const c of controlsIn(root)) out.push({ area, c }); };

  // The screens bar, on a screen that is not the default (so Set default shows).
  api.renderScreensBar(); take("screens bar", els["screens-bar"]);
  // The properties panel with a group selected: layers, the knob panel on a
  // screen the knob drives, the position fields and Ungroup.
  state.screens[0].extra = { encoder: "ENC3", encoder_button: "BTN3", encoder_timeout: 10000 };
  state.active = 0;
  api.renderProps(); take("properties: group", els.props);
  // A selected instrument's own knob section.
  state.selected = 0;
  const knob = new El("div"); api.renderKnobInstrument(knob, gauge); take("knob", knob);
  // An instrument nested in a tab: Back, its position fields, and the tab buttons.
  const nested = new El("div");
  const ns = { ci: 1, slot: "tabs", ti: 0, ii: 0 };
  api.renderNestedProps(nested, state.instruments[1], ns, state.instruments[1].tabs[0], state.instruments[1].tabs[0].instruments[0]);
  take("properties: nested", nested);
  // The preview pickers and the face-art buttons.
  for (const [area, el] of [["preview", api.describedPreviewControl()], ["preview", api.hsiBrgPreviewControl()],
    ["preview", api.svsDimPreviewControl()], ["face art", api.describedArtControl(at("user.oil"))]]) {
    const w = new El("div"); w.appendChild(el); take(area, w);
  }
  // The options list of a tiered instrument, with one option set (its Reset).
  const map = at("moving_map", { options: { range_nm: 20 } });
  const opts = new El("div");
  api.renderOptionList(opts, map, state.schema.instruments.moving_map.options);
  // The search, the filters and Reset; each option's own control is drawn
  // from the schema, with the option's help.
  const inTools = (c) => { for (let e = c; e; e = e.parent) if (e.className === "opt-tools") return true; return false; };
  for (const c of controlsIn(opts)) if (inTools(c) || c.className === "opt-reset") out.push({ area: "options", c });
  return out;
}

// The toolbar and the code pane, as the markup declares them.
function markupControls() {
  const header = src.slice(src.indexOf("<header>"), src.indexOf("</header>"));
  const pane = src.slice(src.indexOf('<div id="code-pane">'), src.indexOf("</textarea>"));
  const out = [];
  for (const m of (header + pane).matchAll(/<(input|select|button|textarea|a)\b([^>]*)>/g)) {
    const id = /\bid="([^"]+)"/.exec(m[2]);
    out.push({ tag: m[1], id: id ? id[1] : null });
  }
  return out;
}

// --- the tests -------------------------------------------------------------------
test("every CONTROL_HELP entry has a tooltip in the house style, and a name or null", () => {
  for (const [key, entry] of Object.entries(HELP)) {
    assert.ok(Array.isArray(entry) && entry.length === 2, key);
    const [name, tip] = entry;
    assert.ok(name === null || (typeof name === "string" && name.trim()), `${key}: name`);
    assert.ok(typeof tip === "string" && tip.trim().length >= 10, `${key}: tooltip`);
    assert.ok(!tip.endsWith("."), `${key}: a tooltip has no closing full stop`);
  }
});

test("every toolbar and code-pane control has an id with a CONTROL_HELP name and tooltip", (t) => {
  const ctrls = markupControls();
  assert.ok(ctrls.length >= 18, `found ${ctrls.length} markup controls`);
  const untitled = ctrls.filter((c) => !c.id || !HELP[c.id] || !HELP[c.id][0]);
  t.diagnostic(`markup controls: ${ctrls.length}, untitled: ${untitled.length}`);
  assert.deepEqual(untitled, []);
  // ... and the page applies the table to them on load.
  assert.match(src, /\napplyToolbarHelp\(\);\n/);
  assert.ok(extractFunction(src, "applyToolbarHelp").includes("helpOn("));
});

test("no toolbar control keeps a tooltip of its own in the markup: the wording is in the table", () => {
  const header = src.slice(src.indexOf("<header>"), src.indexOf("</header>"));
  for (const m of header.matchAll(/<(input|select|button|textarea|a|label)\b([^>]*)>/g))
    assert.ok(!/\btitle=/.test(m[2]), `inline title on <${m[1]}${m[2]}>`);
});

test("every control the screens bar, layers, position, knob and preview areas draw has a tooltip and a name", (t) => {
  const ctrls = runtimeControls();
  const untitled = ctrls.filter(({ c }) => !c.title.trim() || !accessibleName(c))
    .map(({ area, c }) => `${area}: <${c.tagName.toLowerCase()}> ${textOf(c).trim() || c.type}`);
  t.diagnostic(`run-time controls: ${ctrls.length}, untitled: ${untitled.length}`);
  assert.deepEqual(untitled, []);
  // Each tooltip is the table's, not a string set beside it.
  const tips = new Set(Object.values(HELP).map(([, tip]) => tip));
  for (const { area, c } of ctrls) assert.ok(tips.has(c.title), `${area}: "${c.title}" is not in CONTROL_HELP`);
});

test("a button's accessible name contains its visible words (WCAG 2.5.3, label in name)", () => {
  for (const { area, c } of runtimeControls()) {
    const text = textOf(c).trim();
    const aria = c.getAttribute("aria-label");
    if (c.tagName !== "BUTTON" || !aria || !/[a-z]/i.test(text)) continue;
    assert.ok(aria.toLowerCase().includes(text.toLowerCase()), `${area}: "${aria}" does not contain "${text}"`);
  }
});

test("every CONTROL_HELP entry is reached by a control: no dead wording", () => {
  const ids = new Set(markupControls().map((c) => c.id));
  const tips = new Set(runtimeControls().map(({ c }) => c.title));
  // The default screen's tab is drawn in the same run as the others.
  const dead = Object.entries(HELP).filter(([key, [, tip]]) => !ids.has(key) && !tips.has(tip)).map(([k]) => k);
  assert.deepEqual(dead, []);
});

test("Push, Rotation and Set default say what they change on the aircraft", () => {
  assert.match(HELP["knob-encoder"][1], /On the device a turn/);
  assert.match(HELP["knob-button"][1], /On the device a push/);
  assert.match(HELP["screen-default"][1], /the device shows when it starts/);
});
