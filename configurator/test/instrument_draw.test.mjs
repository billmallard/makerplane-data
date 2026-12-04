// SPDX-License-Identifier: AGPL-3.0-or-later
//
// INS10 (AER-6959): the configurator's interpreter for instrument
// descriptions, public/instrument_draw.js. The contract is pyEfis's
// (docs/instrument_description_spec.md, INS8); the corpus half runs against a
// pyEfis checkout named by PYEFIS_DIR, as CI does with pyEfis dev. With the
// variable set, a missing corpus is a failure, not a skip.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, existsSync } from "node:fs";
import jsyaml from "js-yaml";
import * as draw from "../public/instrument_draw.js";
import { runConformance, diffDisplayList, TOLERANCE } from "../tools/instrument_conformance.mjs";

const readJson = (rel) => JSON.parse(readFileSync(new URL(rel, import.meta.url), "utf8"));
const SCHEMA = readJson("../public/instrument_description.schema.json");
const DL_SCHEMA = readJson("../public/instrument_display_list.schema.json");
const TOKENS = readJson("./fixtures/color_tokens_pyefis.json").tokens;
const SHIPPED = Object.keys(readJson("./fixtures/schema_pyefis_dev.json").instruments);
const VOPTS = { jsyaml, schema: SCHEMA, tokens: TOKENS.map((t) => t.name), shippedTypes: SHIPPED };
const tokenValue = (name) => TOKENS.find((t) => t.name === name).value;

const rulesOf = (text) => [...new Set(draw.validateText(text, VOPTS).refusals.map((r) => r.rule))];

// A dial with one of everything the family draws, in the worked example's shape.
const DIAL = `
format: makerplane.instrument/1
type: user.test_dial
label: Test dial
family: scale_gauge
options:
  - {name: dbkey, kind: fixkey, default: OILP1}
  - {name: show_readout, kind: boolean, default: true}
  - {name: face, kind: color, default: surface.base, token: surface.base}
inputs:
  value: {option: dbkey}
canvas: {width: 200, height: 200}
scale:
  input: value
  range: {from: aux.Min, to: aux.Max}
  angle: {start: -135, sweep: 270}
  clamp: true
draw:
  - circle: {cx: 100, cy: 100, r: 97, fill: face, stroke: line.border, width: 2}
  - bands: {r: 86, width: 9}
  - ticks: {r: 94, every: 50, length: 14, width: 3, stroke: ink.primary}
  - tick_labels: {r: 64, every: 50, size: 15, fill: ink.primary}
  - text: {x: 100, y: 136, text: OIL PSI, size: 12, fill: ink.secondary, anchor: middle, role: label}
  - pointer: {pivot: {x: 100, y: 100}, shape: [[-3.5, 14], [0, -82], [3.5, 14]], fill: ink.primary}
  - readout: {x: 100, y: 172, mask: "000", size: 20, fill: band, anchor: middle, visible_if: show_readout}
on_fail:
  - text: {x: 100, y: 66, text: "OFF", size: 18, fill: state.warning, anchor: middle, box: true}
`;
const AUX = { Min: 0, Max: 100, lowAlarm: 10, lowWarn: 25, highWarn: 80, highAlarm: 95 };
const dial = () => draw.parse(DIAL, jsyaml).doc;
const run = (kind, value = 45, extra = {}) => draw.evaluate(dial(), {
  state: { value: { ...draw.previewState(kind, value, AUX), ...extra } }, tokens: TOKENS, span: { width: 200, height: 200 },
});
const opsOf = (list, kind, from) => list.ops.filter((o) => o[kind] && (!from || o[kind].from === from)).map((o) => o[kind]);

// ---------------------------------------------------------------- parsing

test("YAML reads as the device reads it: unquoted OFF is a boolean, so the file is refused", () => {
  const quoted = DIAL;
  const bare = DIAL.replace('text: "OFF"', "text: OFF");
  assert.deepEqual(rulesOf(quoted), []);
  assert.deepEqual(rulesOf(bare), ["S1"]);
});

test("YAML 1.1 numbers: 1e3 is a string to the device, so it is an expression (B1)", () => {
  assert.deepEqual(rulesOf(DIAL.replace("r: 97,", "r: 1e3,")), ["B1"]);
  assert.deepEqual(rulesOf(DIAL.replace("r: 97,", "r: 9.7e+1,")), []);
  assert.equal(draw.parse("a: 0x1F\nb: 1_000\nc: 010\nd: 1:30\n", jsyaml).doc.d, 90);
  assert.deepEqual(draw.parse("a: 0x1F\nb: 1_000\nc: 010\n", jsyaml).doc, { a: 31, b: 1000, c: 8 });
});

test("an alias, a duplicate field, two documents, bad UTF-8 and an oversize file are refused", () => {
  assert.deepEqual(rulesOf(DIAL.replace("canvas: {width: 200, height: 200}", "canvas: &c {width: 200, height: 200}\nx: *c")), ["B5"]);
  assert.deepEqual(rulesOf(DIAL.replace("family: scale_gauge", "family: scale_gauge\nfamily: scale_gauge")), ["S1"]);
  assert.deepEqual(rulesOf(DIAL + "\n---\na: 1\n"), ["S1"]);
  assert.deepEqual(rulesOf(new Uint8Array([0x66, 0x3a, 0x20, 0xff, 0x0a])), ["S1"]);
  assert.deepEqual(rulesOf(DIAL + "#".repeat(draw.MAX_FILE_BYTES)), ["B5"]);
  assert.deepEqual(rulesOf("- a\n- b\n"), ["S1"]);
});

// ---------------------------------------------------------------- validation

test("the test dial is valid against the copied schema", () => {
  assert.deepEqual(draw.validateText(DIAL, VOPTS).refusals, []);
});

test("every refusal names one rule, and a description refuses under the rule it breaks", () => {
  const cases = [
    ["type: user.test_dial", "type: user.arc_gauge", "B9"],
    ["format: makerplane.instrument/1", "format: makerplane.instrument/2", "B9"],
    ["fill: ink.secondary", "fill: '#ff0000'", "B6"],
    ["fill: ink.secondary", "fill: band", "B6"],
    ["text: OIL PSI", "text: <b>OIL</b>", "B8"],
    ["  - {name: face,", "  - {name: encoder_step, kind: boolean, default: false}\n  - {name: face,", "B2"],
    ["value: {option: dbkey}", "value: {option: show_readout}", "B3"],
    ["  - bands: {r: 86, width: 9}", "  - bands: {r: 86, width: 9, url: x}", "B4"],
    ["on_fail:", "on_old: []\non_fail:", "B7"],
    ["clamp: true", "clamp: true\n  calculate: x", "B1"],
  ];
  for (const [a, b, rule] of cases) {
    assert.ok(DIAL.includes(a), a);
    assert.deepEqual(rulesOf(DIAL.replace(a, b)), [rule], `${b} -> ${rule}`);
  }
});

test("B6's window is the spec's: red, amber, browns and dark oranges in; yellow, magenta out", () => {
  for (const c of ["#ff0000", "#ffaa00", "#a0522d", "#cc6600"]) assert.ok(draw.isRedOrAmber(c), c);
  for (const c of ["#ffff00", "#ff00ff", "#ffc0cb", "#300000", "#00ff00"]) assert.ok(!draw.isRedOrAmber(c), c);
});

test("the schema walker refuses a schema keyword it does not implement", () => {
  draw.checkSchemaKeywords(SCHEMA);
  draw.checkSchemaKeywords(DL_SCHEMA);
  assert.throws(() => draw.checkSchemaKeywords({ type: "object", patternProperties: {} }), /patternProperties/);
});

// ---------------------------------------------------------------- evaluation

test("every preview state evaluates to a display list the display-list schema accepts", () => {
  for (const kind of draw.PREVIEW_STATES) {
    const list = run(kind);
    assert.deepEqual(draw.validateDisplayList(list, DL_SCHEMA), [], kind);
    assert.equal(list.format, draw.DISPLAY_LIST_FORMAT);
  }
});

test("live: the pointer is drawn at its value; the readout reads it in the band colour", () => {
  const list = run("live", 50);
  const [pointer] = opsOf(list, "polygon", "draw[5]");
  // 50 of 0..100 on a -135..+135 sweep is 12 o'clock: the tip straight up.
  assert.deepEqual(pointer.points[1], [100, 18]);
  const [readout] = opsOf(list, "text", "draw[6]");
  assert.equal(readout.text, "050");
  assert.equal(readout.fill, tokenValue("ink.primary"));
  assert.equal(opsOf(list, "text", "on_fail[0]").length, 0, "on_fail is not drawn live");
});

test("live past a limit: the band colour is amber past warn and red past alarm", () => {
  assert.equal(opsOf(run("live", 85), "text", "draw[6]")[0].fill, tokenValue("state.caution"));
  assert.equal(opsOf(run("live", 97), "text", "draw[6]")[0].fill, tokenValue("state.warning"));
});

test("failed and old: no pointer, the readout's place reads XXX in red, the bands dim, on_fail drawn", () => {
  for (const kind of ["failed", "old"]) {
    const list = run(kind);
    assert.equal(opsOf(list, "polygon", "draw[5]").length, 0, `${kind}: pointer`);
    const [readout] = opsOf(list, "text", "draw[6]");
    assert.deepEqual([readout.text, readout.fill], ["XXX", tokenValue("state.warning")], kind);
    for (const band of opsOf(list, "arc", "draw[1]")) assert.equal(band.stroke.length, 9, `${kind}: band dimmed`);
    assert.deepEqual(opsOf(list, "text", "on_fail[0]").map((t) => t.text), ["OFF"], kind);
    assert.equal(opsOf(list, "rect", "on_fail[0]").length, 1, `${kind}: OFF boxed`);
  }
});

test("bad: the last value is kept, pointer and readout in amber", () => {
  const list = run("bad", 50);
  const [pointer] = opsOf(list, "polygon", "draw[5]");
  assert.equal(pointer.fill, tokenValue("state.caution"));
  const [readout] = opsOf(list, "text", "draw[6]");
  assert.deepEqual([readout.text, readout.fill], ["050", tokenValue("state.caution")]);
});

test("annunciate: the readout and the label turn red, unless the key is failed", () => {
  const ann = run("live", 50, { annunciate: true });
  assert.equal(opsOf(ann, "text", "draw[4]")[0].fill, tokenValue("state.warning"));
  assert.equal(opsOf(ann, "text", "draw[6]")[0].fill, tokenValue("state.warning"));
  const failed = run("failed", 50, { annunciate: true });
  assert.equal(opsOf(failed, "text", "draw[4]")[0].fill, tokenValue("ink.secondary"));
});

test("bands follow the key's own limits: five regions, red and amber only there", () => {
  const bands = opsOf(run("live"), "arc", "draw[1]");
  assert.deepEqual(bands.map((b) => b.stroke), ["state.warning", "state.caution", "state.valid", "state.caution", "state.warning"].map(tokenValue));
  assert.deepEqual(bands.map((b) => [b.start, b.sweep]), [[-135, 27], [-108, 40.5], [-67.5, 148.5], [81, 40.5], [121.5, 13.5]]);
  const none = draw.evaluate(dial(), { state: { value: draw.previewState("live", 45, { Min: 0, Max: 100 }) }, tokens: TOKENS });
  assert.equal(opsOf(none, "arc", "draw[1]").length, 0, "a key with no limits draws no region");
});

test("a visible_if option switched off drops the element; the span scales the canvas uniformly", () => {
  const off = draw.evaluate(dial(), { options: { show_readout: false }, state: { value: draw.previewState("live", 45, AUX) }, tokens: TOKENS });
  assert.equal(opsOf(off, "text", "draw[6]").length, 0);
  const wide = draw.evaluate(dial(), { state: { value: draw.previewState("live", 50, AUX) }, tokens: TOKENS, span: { width: 400, height: 100 } });
  const [face] = opsOf(wide, "circle", "draw[0]");
  assert.deepEqual([face.cx, face.cy, face.r, face.width], [200, 50, 48.5, 1]);
});

test("ticks are bounded at run time, whatever the key's range", () => {
  const list = draw.evaluate(dial(), { state: { value: draw.previewState("live", 5, { Min: 0, Max: 1e9 }) }, tokens: TOKENS });
  assert.equal(opsOf(list, "line", "draw[2]").length, draw.MAX_MARKS);
});

test("formatMask is value_text's digit mask: 000 = 089, 000.0 = 089.0", () => {
  assert.equal(draw.formatMask(89.4, "000"), "089");
  assert.equal(draw.formatMask(89.04, "000.0"), "089.0");
  assert.equal(draw.formatMask(7.25, "00.0", 1), "07.3");
  assert.equal(draw.formatMask(1234, "000"), "1234");
});

// ---------------------------------------------------------------- painting

// A DOM stand-in that records nodes and refuses every markup-parsing entry.
function fakeDocument() {
  const make = (ns, name) => {
    const node = {
      ns, name, attrs: {}, children: [], _text: "",
      setAttribute(k, v) { this.attrs[k] = v; },
      appendChild(c) { this.children.push(c); return c; },
      set textContent(v) { this._text = v; }, get textContent() { return this._text; },
    };
    for (const k of ["innerHTML", "outerHTML"])
      Object.defineProperty(node, k, { set() { throw new Error(`B8: ${k} set`); } });
    node.insertAdjacentHTML = () => { throw new Error("B8: insertAdjacentHTML"); };
    return node;
  };
  return { createElementNS: make, createElement() { throw new Error("not an SVG node"); } };
}

test("the painter builds SVG nodes and sets text as text (B8)", () => {
  const list = run("failed");
  list.ops.push({ text: { x: 1, y: 2, text: "<script>x</script>", font: "B612", size: 9, fill: "#ffffff", anchor: "start" } });
  const svg = draw.paintSvg(list, fakeDocument());
  assert.equal(svg.ns, "http://www.w3.org/2000/svg");
  assert.equal(svg.children.length, list.ops.length);
  const last = svg.children.at(-1);
  assert.deepEqual([last.name, last.textContent], ["text", "<script>x</script>"]);
  const dimmed = svg.children.find((n) => n.attrs["data-from"] === "draw[1]");
  assert.equal(dimmed.attrs["stroke-opacity"], "0.4");
});

test("nothing in the module parses markup", () => {
  const src = readFileSync(new URL("../public/instrument_draw.js", import.meta.url), "utf8")
    .split("\n").filter((l) => !l.trim().startsWith("//")).join("\n");
  for (const word of ["innerHTML", "outerHTML", "insertAdjacentHTML", "DOMParser", "createContextualFragment", "eval(", "Function("])
    assert.ok(!src.includes(word), word);
});

// ---------------------------------------------------------------- the corpus

test("diffDisplayList allows one rounding step and nothing more", () => {
  const a = { ops: [{ line: { x1: 1.23, stroke: "#ffffff" } }] };
  assert.equal(diffDisplayList({ ops: [{ line: { x1: 1.24, stroke: "#ffffff" } }] }, a), null);
  assert.match(diffDisplayList({ ops: [{ line: { x1: 1.23 + 2 * TOLERANCE, stroke: "#ffffff" } }] }, a), /x1/);
  assert.match(diffDisplayList({ ops: [{ line: { x1: 1.23, stroke: "#fffffe" } }] }, a), /stroke/);
});

const PYEFIS_DIR = process.env.PYEFIS_DIR;

test("pyEfis's conformance corpus passes exactly (PYEFIS_DIR)", { skip: !PYEFIS_DIR && "PYEFIS_DIR unset" }, () => {
  assert.ok(existsSync(`${PYEFIS_DIR}/conformance/instrument_description/manifest.json`), `no corpus under PYEFIS_DIR=${PYEFIS_DIR}`);
  const { failures, counts } = runConformance(PYEFIS_DIR);
  assert.deepEqual(failures, []);
  assert.ok(counts.descriptions > 0 && counts.schemas === 2, JSON.stringify(counts));
});
