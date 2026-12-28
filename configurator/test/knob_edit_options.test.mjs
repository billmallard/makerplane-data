// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// makerplane-data#19, Phase B: the knob editor's per-type edit options. Under
// the Knob section, an instrument shows the simple knob edit options
// (encoder_set_key, encoder_multiplier, encoder_set_real_time, encoder_revert,
// encoder_num_require_confirm) that its type's capability-catalogue entry
// (schema `encoder.options`, pyEfis #97) declares, and no others. They write
// the instrument's own options block, so they save and reload with it.
//
// Runs the REAL functions out of editor.html (brace-matched, not
// reimplemented -- see test/support/extract.mjs), against the dev schema
// fixture pyEfis exports.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import jsyaml from "js-yaml";
import { editorSource, extractFunction, extractConst } from "./support/extract.mjs";

const src = editorSource();
const CONSTS = ["KNOB_EDIT_OPTIONS", "KNOB_EDIT_NOTES"].map((c) => extractConst(src, c)).join("\n");
const FUNCS = [
  "knobEditOptions", "renderKnobEditOptions", "optionField", "setOpt", "roundTrip", "refWrites",
  "round1", "expandGroups", "coerceNumericOptions", "toScreenInstrument", "toPyefisDoc", "fromStoredDoc",
];
const body = CONSTS + "\n" + FUNCS.map((f) => extractFunction(src, f)).join("\n\n");

const DEV = JSON.parse(readFileSync(new URL("./fixtures/schema_pyefis_dev.json", import.meta.url), "utf8"));

// A minimal DOM: enough for optionField and renderKnobEditOptions.
class El {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this.handlers = {};
    this.className = ""; this.textContent = ""; this.title = ""; this.value = ""; this.checked = false;
  }
  setAttribute(k, v) { (this.attrs ||= {})[k] = v; }
  appendChild(c) { this.children.push(c); return c; }
  append(...cs) { this.children.push(...cs); }
  addEventListener(ev, fn) { this.handlers[ev] = fn; }
}
const document = { createElement: (t) => new El(t) };

function makeEditor(schema, instruments) {
  const state = {
    schema, groupsById: {}, aircraftRefs: null, defaultScreen: "PANEL",
    screens: [{ name: "PANEL", layout: { rows: 110, columns: 200 }, instruments }],
    screen: { width: 1280, height: 800, inches: null },
  };
  const api = new Function("state", "document", "renderCanvas", `${body}
    return { knobEditOptions, renderKnobEditOptions, toPyefisDoc, fromStoredDoc };`)(state, document, () => {});
  return { state, api };
}

const inst = (type, options = {}) => ({ type, row: 0, column: 0, span: { rows: 10, columns: 10 }, options });

// The form renderKnobEditOptions draws: each field's option name (its label's
// text is the schema label, so key the fields by the control they hold).
function form(api, i) {
  const p = new El("div");
  api.renderKnobEditOptions(p, i);
  return p;
}
const fields = (p) => p.children.filter((c) => c.className === "field");
// A Web Awesome control carries its own label: the label attribute, or a checkbox's text.
const labelOf = (f) => { const c = f.children.at(-1); return c.attrs?.label ?? (c.tagName === "WA-CHECKBOX" ? c.textContent : f.children.find((e) => e.tagName === "LABEL").textContent); };
const labels = (p) => fields(p).map(labelOf);
const control = (p, label) => fields(p).find((f) => labelOf(f) === label).children.at(-1);

test("the dev catalogue: a gauge shows its four declared edit options, a tape that declares none shows no form", () => {
  const { api } = makeEditor(DEV, []);
  const g = DEV.instruments.arc_gauge.options;
  assert.deepEqual(api.knobEditOptions(inst("arc_gauge")).map(([n]) => n),
    ["encoder_set_key", "encoder_multiplier", "encoder_set_real_time", "encoder_num_require_confirm"]);
  assert.deepEqual(labels(form(api, inst("arc_gauge"))),
    [g.encoder_set_key.label, g.encoder_multiplier.label, g.encoder_set_real_time.label, g.encoder_num_require_confirm.label]);
  // airspeed_tape is on the knob (selectable, editable) but declares only touch_edit.
  assert.equal(DEV.instruments.airspeed_tape.encoder.selectable, true);
  assert.deepEqual(api.knobEditOptions(inst("airspeed_tape")), []);
  assert.equal(form(api, inst("airspeed_tape")).children.length, 0);
  // The digit-mask / radio-tuning family is not offered here (Phase C).
  for (const n of ["encoder_num_mask", "encoder_num_8khz_channels", "encoder_coarse_multiplier", "touch_edit"])
    assert.ok(!api.knobEditOptions(inst("arc_gauge")).some(([x]) => x === n), n);
});

test("two types with different declared sets get two different forms, in catalogue-independent order", () => {
  const spec = (type, label) => ({ type, label });
  const SCHEMA = {
    common_options: {},
    instruments: {
      a: { options: { encoder_set_key: spec("fixkey", "Writes key"), encoder_multiplier: spec("number", "Step"),
                      encoder_set_real_time: spec("boolean", "Write while turning") },
           encoder: { selectable: true, editable: true, options: ["encoder_set_real_time", "encoder_set_key", "encoder_multiplier"] } },
      b: { options: { encoder_revert: spec("boolean", "Revert on timeout"), encoder_set_key: spec("fixkey", "Writes key"),
                      encoder_multiplier: spec("number", "Step") },
           // encoder_multiplier has field metadata but is not declared: not shown.
           encoder: { selectable: true, editable: true, options: ["encoder_revert", "encoder_set_key"] } },
      c: { options: {}, encoder: { selectable: true, editable: true, options: ["encoder_set_key"] } },   // no metadata
    },
  };
  const { api } = makeEditor(SCHEMA, []);
  assert.deepEqual(labels(form(api, inst("a"))), ["Writes key", "Step", "Write while turning"]);
  assert.deepEqual(labels(form(api, inst("b"))), ["Writes key", "Revert on timeout"]);
  assert.deepEqual(labels(form(api, inst("c"))), []);
});

test("toggling an option writes the instrument's options and round-trips through save/reload", () => {
  const rpm = inst("arc_gauge", { name: "RPM", dbkey: "TACH1", encoder_order: 10 });
  const { state, api } = makeEditor(DEV, [rpm]);
  const L = DEV.instruments.arc_gauge.options;

  const p = form(api, rpm);
  const rt = control(p, L.encoder_set_real_time.label);
  assert.equal(rt.checked, false);
  rt.checked = true; rt.handlers.change();
  const step = control(p, L.encoder_multiplier.label);
  step.value = "0.5"; step.handlers.input();
  const key = control(p, L.encoder_set_key.label);
  key.value = "TACHSET"; key.handlers.input();
  assert.deepEqual(rpm.options, { name: "RPM", dbkey: "TACH1", encoder_order: 10,
    encoder_set_real_time: true, encoder_multiplier: 0.5, encoder_set_key: "TACHSET" });

  // Save to YAML, reload it, and draw the form again from what came back.
  const text = jsyaml.dump(api.toPyefisDoc());
  const saved = jsyaml.load(text).screens.PANEL.instruments[0].options;
  assert.equal(saved.encoder_set_real_time, true);
  assert.equal(saved.encoder_multiplier, 0.5);
  assert.equal(saved.encoder_set_key, "TACHSET");
  const back = api.fromStoredDoc(jsyaml.load(text));
  const rpm2 = back.screens[0].instruments[0];
  state.screens = back.screens;
  const p2 = form(api, rpm2);
  assert.equal(control(p2, L.encoder_set_real_time.label).checked, true);
  assert.equal(control(p2, L.encoder_multiplier.label).value, 0.5);
  assert.equal(control(p2, L.encoder_set_key.label).value, "TACHSET");

  // Toggling back off and on again leaves it as the file had it (true), and
  // off-then-save writes false.
  const rt2 = control(p2, L.encoder_set_real_time.label);
  rt2.checked = false; rt2.handlers.change();
  assert.equal(rpm2.options.encoder_set_real_time, false);
  const off = jsyaml.load(jsyaml.dump(api.toPyefisDoc())).screens.PANEL.instruments[0].options;
  assert.equal(off.encoder_set_real_time, false);
});

test("an untouched form writes nothing: options stay unset, not set to the schema default", () => {
  const g = inst("numeric_display", { name: "BARO" });
  const { api } = makeEditor(DEV, [g]);
  const p = form(api, g);
  const rt = control(p, DEV.instruments.numeric_display.options.encoder_set_real_time.label);
  rt.checked = true; rt.handlers.change();
  rt.checked = false; rt.handlers.change();
  assert.deepEqual(g.options, { name: "BARO" });
});

test("the real-time and confirm fields carry their safety notes", () => {
  const { api } = makeEditor(DEV, []);
  const notes = form(api, inst("arc_gauge")).children.filter((c) => c.className === "muted knob-note").map((c) => c.textContent);
  assert.equal(notes.length, 2);
  assert.match(notes[0], /intermediate values reach the FIX bus/);
  assert.match(notes[1], /digit mask/);
});
