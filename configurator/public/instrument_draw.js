// SPDX-License-Identifier: GPL-3.0-or-later
// The configurator's interpreter for a draw-only instrument description
// (`makerplane.instrument/1`, INS10). pyEfis owns the contract:
// docs/instrument_description_spec.md, the two schemas and the conformance
// corpus (conformance/instrument_description/, INS8). This module is its
// second implementation, held to the same corpus as pyEfis's (INS9):
//
//   parse + validate   a port of pyEfis src/pyefis/editor/instrument_description.py
//                      (schema walker and semantic pass, rules S1, B1-B9). A
//                      port of GPL-2.0-or-later code, so this file is
//                      GPL-3.0-or-later, as editor.html is (docs/LICENSE-AUDIT.md).
//   evaluate           (description, options, state, span) -> display list.
//                      Pure: no DOM, no clock, no randomness.
//   paintSvg           display list -> SVG nodes, a switch over the eight op
//                      kinds. Nodes come from createElementNS and text from
//                      textContent, never from a parsed string (B8).
//
// The schemas are pyEfis's own files, copied beside this module
// (instrument_description.schema.json, instrument_display_list.schema.json);
// test/instrument_draw.test.mjs fails when they drift from pyEfis dev's.
// js-yaml, the colour tokens and the shipped type names are passed in, so the
// module has no imports and runs in the browser, in node and in pyEfis CI.

export const FORMAT = "makerplane.instrument/1";
export const DISPLAY_LIST_FORMAT = "makerplane.display_list/1";

// The rule ids. A refusal always names exactly one.
export const RULES = {
  S1: "well-formed: a required field, a type or a value outside its set",
  B1: "no expressions: every string is a literal, a token, a closed source name or a declared option",
  B2: "no command: no action, event, write or knob vocabulary",
  B3: "no input but declared keys: every input is a fixkey option",
  B4: "no external resources: no URL, include, image or font file",
  B5: "bounded cost: element, point, text and grouping limits",
  B6: "red and amber come only from the key",
  B7: "quality is not authorable: on_fail only adds static elements",
  B8: "text is text: a literal string, never markup",
  B9: "versioned: known format and family, a user. type that shadows no shipped one",
};
const RULE_ORDER = Object.keys(RULES);

export const MAX_FILE_BYTES = 64 * 1024;
export const MAX_ELEMENTS = 256;
export const MAX_GROUP_DEPTH = 4;

// The art limits (pyEfis docs/instrument_art_spec.md section 7). A file with
// `art` may be larger; the schema holds the element, gradient and stop counts
// and the length of one curve's `d`, and checkB5 counts the points.
export const MAX_ART_FILE_BYTES = 256 * 1024;
export const MAX_CURVE_POINTS = 4096;
export const MAX_FILE_CURVE_POINTS = 16384;

// The drawing-cost limits (pyEfis docs/instrument_art_spec.md section 7.1,
// INS19 and INS20), in canvas sides. Of draw and on_fail, the elements from the
// first value-bound one to the last are drawn every frame (MAX_FRAME_COST), the
// rest once per cache key (MAX_STATIC_COST); art once per span. The same
// constants as pyEfis's COST_*.
export const MAX_FRAME_COST = 16;
export const MAX_STATIC_COST = 144;
export const MAX_ART_COST = 256;
const COST_WIDTH = 0.3;
const COST_DENSITY = 0.03;
const COST_DENSITY_MAX = 100;
const COST_POINT = 0.001;
const COST_GLYPH = 0.05;
const COST_GLYPH_SIZE = 0.2;
const COST_BANDS = 5;
const COST_AUX_LABEL = 6;

// Field names an author might reach for that belong to a banned vocabulary.
// The schema refuses every unknown field anyway; this only decides which rule
// the refusal names.
export const CLOSURE_VOCABULARY = {
  B2: new Set(["action", "actions", "adjust", "binding", "bindings", "click",
    "command", "commands", "emit", "event", "events", "hotspot", "hotspots",
    "key_event", "on_click", "on_press", "on_release", "on_touch", "output",
    "press", "property_assign", "publish", "send", "set", "set_key", "swap",
    "touch", "write", "writes"]),
  B4: new Set(["bitmap", "file", "font_file", "font_url", "href", "image",
    "images", "import", "imports", "include", "includes", "path", "raster",
    "src", "svg", "uri", "url", "$ref"]),
  // The value-bound primitives are here so that one named in `art.draw`
  // (which binds to nothing) is refused under B7, as in `on_fail`.
  B7: new Set(["bad", "fail", "fail_look", "fill_bar", "flags", "hide_fail",
    "ignore_quality", "old", "on_bad", "on_never", "on_old", "on_stale",
    "on_valid", "pointer", "quality", "readout", "show_fail", "stale",
    "suppress_fail", "valid"]),
};

const COMMON_OPTION_NAMES = new Set(["font_family", "font_percent"]);
export const STATIC_KINDS = ["circle", "rect", "line", "polyline", "polygon", "arc", "text", "curve"];
export const VALUE_BOUND_KINDS = ["pointer", "fill_bar", "readout"];
const COLOR_FIELDS = ["fill", "stroke"];
const BAND = "band";
const RED_AMBER_TOKENS = new Set(["state.warning", "state.caution"]);
const GRADIENT_PREFIX = "gradient.";
// Points per path command: a coordinate pair is one point.
export const CURVE_COMMAND_POINTS = { M: 1, L: 1, Q: 2, C: 3 };

// ---------------------------------------------------------------------------
// Small helpers that keep Python's semantics where JS differs.
// ---------------------------------------------------------------------------

const isPlainObject = (v) =>
  v !== null && typeof v === "object" && Object.getPrototypeOf(v) === Object.prototype;
const hasOwn = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
const get = (o, k) => (isPlainObject(o) && hasOwn(o, k) ? o[k] : undefined);
// Code points, as Python's len(str).
const strLen = (s) => [...s].length;

// Roughly Python's repr, for messages only (rules and paths are the contract).
function repr(v) {
  if (v === undefined || v === null) return "None";
  if (v === true) return "True";
  if (v === false) return "False";
  if (typeof v === "string") return `'${v}'`;
  if (Array.isArray(v)) return `[${v.map(repr).join(", ")}]`;
  if (isPlainObject(v)) return `{${Object.entries(v).map(([k, x]) => `${repr(k)}: ${repr(x)}`).join(", ")}}`;
  return String(v);
}

// JSON equality: true is not 1.
function jsonEqual(a, b) {
  if (typeof a === "boolean" || typeof b === "boolean") return a === b;
  if (Array.isArray(a) && Array.isArray(b))
    return a.length === b.length && a.every((x, i) => jsonEqual(x, b[i]));
  if (isPlainObject(a) && isPlainObject(b)) {
    const ka = Object.keys(a), kb = Object.keys(b);
    return ka.length === kb.length && ka.every((k) => hasOwn(b, k) && jsonEqual(a[k], b[k]));
  }
  return a === b;
}

// Python ==, where True == 1 and False == 0.
function pyEqual(a, b) {
  const num = (v) => (typeof v === "boolean" ? Number(v) : v);
  if ((typeof a === "boolean" || typeof a === "number") && (typeof b === "boolean" || typeof b === "number"))
    return num(a) === num(b);
  return jsonEqual(a, b);
}

function fmtPath(parts) {
  let out = "";
  for (const p of parts) out += typeof p === "number" ? `[${p}]` : (out ? `.${p}` : p);
  return out;
}

const refusal = (rule, path, message) => ({ rule, path, message });
export const refusalText = (r) => `${r.rule} ${r.path || "(file)"}: ${r.message}`;

// ---------------------------------------------------------------------------
// YAML, read as pyEfis reads it: PyYAML's SafeLoader is YAML 1.1, js-yaml's
// default schema is YAML 1.2. The difference is not cosmetic here. Unquoted
// OFF is a boolean to the device and a string to js-yaml, and 1e3 is a string
// to the device and a number to js-yaml. So the implicit types below are
// SafeLoader's resolvers, regex for regex.
// ---------------------------------------------------------------------------

// A YAML 1.1 timestamp. SafeLoader builds a date, which no schema type
// accepts; this stands in for it.
export class YamlTimestamp {
  constructor(text) { this.text = text; }
  toString() { return this.text; }
}

const RE_BOOL = /^(?:yes|Yes|YES|no|No|NO|true|True|TRUE|false|False|FALSE|on|On|ON|off|Off|OFF)$/;
const RE_FLOAT = /^(?:[-+]?(?:[0-9][0-9_]*)\.[0-9_]*(?:[eE][-+][0-9]+)?|\.[0-9][0-9_]*(?:[eE][-+][0-9]+)?|[-+]?[0-9][0-9_]*(?::[0-5]?[0-9])+\.[0-9_]*|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN))$/;
const RE_INT = /^(?:[-+]?0b[0-1_]+|[-+]?0[0-7_]+|[-+]?(?:0|[1-9][0-9_]*)|[-+]?0x[0-9a-fA-F_]+|[-+]?[1-9][0-9_]*(?::[0-5]?[0-9])+)$/;
const RE_TIMESTAMP = /^(?:[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]|[0-9][0-9][0-9][0-9]-[0-9][0-9]?-[0-9][0-9]?(?:[Tt]|[ \t]+)[0-9][0-9]?:[0-9][0-9]:[0-9][0-9](?:\.[0-9]*)?(?:[ \t]*(?:Z|[-+][0-9][0-9]?(?::[0-9][0-9])?))?)$/;

function base60(digits) {
  let value = 0;
  for (const part of digits.split(":")) value = value * 60 + Number(part);
  return value;
}

function constructInt(text) {
  let v = text.replace(/_/g, "");
  let sign = 1;
  if (v[0] === "-") { sign = -1; v = v.slice(1); } else if (v[0] === "+") v = v.slice(1);
  if (v === "0") return 0;
  if (v.startsWith("0b")) return sign * parseInt(v.slice(2), 2);
  if (v.startsWith("0x")) return sign * parseInt(v.slice(2), 16);
  if (v[0] === "0") return sign * parseInt(v, 8);
  if (v.includes(":")) return sign * base60(v);
  return sign * Number(v);
}

function constructFloat(text) {
  let v = text.replace(/_/g, "").toLowerCase();
  let sign = 1;
  if (v[0] === "-") { sign = -1; v = v.slice(1); } else if (v[0] === "+") v = v.slice(1);
  if (v === ".inf") return sign * Infinity;
  if (v === ".nan") return NaN;
  if (v.includes(":")) {
    const [whole, frac] = v.split(".");
    return sign * (base60(whole) + Number(`0.${frac || 0}`));
  }
  return sign * Number(v.endsWith(".") ? v.slice(0, -1) : v);
}

const _yamlSchemas = new WeakMap();

// SafeLoader's implicit types as a js-yaml schema.
export function pyyamlSchema(jsyaml) {
  if (_yamlSchemas.has(jsyaml)) return _yamlSchemas.get(jsyaml);
  const T = jsyaml.Type;
  const scalar = (tag, re, construct) => new T(tag, {
    kind: "scalar", resolve: (d) => d !== null && re.test(d), construct,
  });
  const schema = jsyaml.FAILSAFE_SCHEMA.extend({
    implicit: [
      jsyaml.types.null,
      scalar("tag:yaml.org,2002:bool", RE_BOOL, (d) => /^(?:yes|true|on)$/i.test(d)),
      scalar("tag:yaml.org,2002:int", RE_INT, constructInt),
      scalar("tag:yaml.org,2002:float", RE_FLOAT, constructFloat),
      scalar("tag:yaml.org,2002:timestamp", RE_TIMESTAMP, (d) => new YamlTimestamp(d)),
      jsyaml.types.merge,
      // SafeLoader resolves a plain `=` to a tag it has no constructor for.
      scalar("tag:yaml.org,2002:value", /^=$/, () => { throw new Error("could not determine a constructor for the tag 'tag:yaml.org,2002:value'"); }),
    ],
    explicit: [jsyaml.types.binary, jsyaml.types.omap, jsyaml.types.pairs, jsyaml.types.set],
  });
  _yamlSchemas.set(jsyaml, schema);
  return schema;
}

// True when the YAML uses an alias (`*name`). js-yaml resolves aliases
// silently; its listener sees each node open, so look at the first
// significant character there.
function usesAlias(text, jsyaml, schema) {
  let found = false;
  const listener = (event, st) => {
    if (event !== "open" || found) return;
    let i = st.position;
    const s = st.input;
    for (;;) {
      while (i < s.length && " \t\r\n".includes(s[i])) i++;
      if (s[i] === "#") { while (i < s.length && s[i] !== "\n") i++; continue; }
      break;
    }
    if (s[i] === "*") found = true;
  };
  jsyaml.loadAll(text, () => {}, { schema, listener });
  return found;
}

function refuseSize(bytes, art) {
  const limit = art ? MAX_ART_FILE_BYTES : MAX_FILE_BYTES;
  if (bytes.length <= limit) return [];
  return [refusal("B5", "", `${bytes.length} bytes, at most ${limit}${art ? " even with art" : ""}`)];
}

// Parse a description: a string or UTF-8 bytes. Returns {doc, refusals}; doc
// is null when the text cannot be read as one plain mapping. A file over 64
// KiB is read only as far as finding its `art` block: one that is not a plain
// mapping with `art` is refused under B5 exactly as before art existed.
export function parse(input, jsyaml) {
  const bytes = typeof input === "string" ? new TextEncoder().encode(input)
    : (input instanceof Uint8Array ? input : new Uint8Array(input));
  const big = refuseSize(bytes, true);
  if (big.length) return { doc: null, refusals: big };
  const out = parseBytes(input, bytes, jsyaml);
  if (!(isPlainObject(out.doc) && hasOwn(out.doc, "art"))) {
    const size = refuseSize(bytes, false);
    if (size.length) return { doc: null, refusals: size };
  }
  return out;
}

function parseBytes(input, bytes, jsyaml) {
  let text = input;
  if (typeof input !== "string") {
    try { text = new TextDecoder("utf-8", { fatal: true }).decode(bytes); }
    catch (e) { return { doc: null, refusals: [refusal("S1", "", `not UTF-8: ${e.message}`)] }; }
  }
  const schema = pyyamlSchema(jsyaml);
  const docs = [];
  try {
    if (usesAlias(text, jsyaml, schema))
      return { doc: null, refusals: [refusal("B5", "", "YAML aliases are not allowed")] };
    // js-yaml refuses a duplicate field itself ("duplicated mapping key").
    jsyaml.loadAll(text, (d) => docs.push(d), { schema });
  } catch (e) {
    const dup = /duplicated mapping key/.test(String(e.reason || e.message));
    return { doc: null, refusals: [refusal("S1", "", dup ? `duplicate field (${e.message.split("\n")[0]})` : `not readable YAML: ${e.message.split("\n")[0]}`)] };
  }
  if (docs.length !== 1)
    return { doc: null, refusals: [refusal("S1", "", "a file holds exactly one document")] };
  const doc = docs[0];
  if (!isPlainObject(doc))
    return { doc: null, refusals: [refusal("S1", "", "the file must be a mapping")] };
  return { doc, refusals: [] };
}

// ---------------------------------------------------------------------------
// The schema walker: the JSON Schema 2020-12 keywords the schema uses, and no
// others.
// ---------------------------------------------------------------------------

const ANNOTATIONS = ["$schema", "$id", "$comment", "title", "description", "x-rule"];
const ASSERTIONS = ["$defs", "$ref", "type", "enum", "const", "minLength",
  "maxLength", "pattern", "minimum", "maximum", "exclusiveMinimum",
  "exclusiveMaximum", "items", "prefixItems", "minItems", "maxItems", "properties", "required",
  "additionalProperties", "propertyNames", "minProperties", "maxProperties",
  "anyOf", "oneOf"];
export const SUPPORTED_KEYWORDS = new Set([...ANNOTATIONS, ...ASSERTIONS]);
const BOUND_KEYWORDS = new Set(["maxItems", "maxLength", "maxProperties"]);

// Throw naming any keyword the walker does not implement, so a constraint
// added to the schema can never be ignored here.
export function checkSchemaKeywords(schema) {
  const visit = (node, path) => {
    if (typeof node === "boolean") return;
    if (!isPlainObject(node)) throw new Error(`${path}: a schema must be an object or boolean`);
    const unknown = Object.keys(node).filter((k) => !SUPPORTED_KEYWORDS.has(k)).sort();
    if (unknown.length) throw new Error(`${path}: unsupported keyword(s) ${repr(unknown)}`);
    for (const key of ["properties", "$defs"])
      for (const [name, sub] of Object.entries(node[key] || {})) visit(sub, `${path}/${key}/${name}`);
    for (const key of ["items", "additionalProperties", "propertyNames"])
      if (hasOwn(node, key)) visit(node[key], `${path}/${key}`);
    for (const key of ["anyOf", "oneOf", "prefixItems"])
      (node[key] || []).forEach((sub, i) => visit(sub, `${path}/${key}/${i}`));
  };
  visit(schema, "#");
}

function isType(value, name) {
  switch (name) {
    case "object": return isPlainObject(value);
    case "array": return Array.isArray(value);
    case "string": return typeof value === "string";
    case "boolean": return typeof value === "boolean";
    case "null": return value === null;
    case "integer": return typeof value === "number" && Number.isInteger(value);
    case "number": return typeof value === "number";
    default: throw new Error(`unknown schema type ${repr(name)}`);
  }
}

// The rule a schema error is refused under: depends only on the schema node,
// the keyword and, for an unknown field, the field's name.
function attribute(node, keyword, key) {
  if (keyword === "additionalProperties")
    for (const [rule, words] of Object.entries(CLOSURE_VOCABULARY))
      if (words.has(key)) return rule;
  const xr = node["x-rule"];
  if (typeof xr === "string") return xr;
  if (isPlainObject(xr) && hasOwn(xr, keyword)) return xr[keyword];
  if (BOUND_KEYWORDS.has(keyword)) return "B5";
  if (keyword === "additionalProperties") return "B1";
  return "S1";
}

const _regexCache = new Map();
const regex = (p) => {
  if (!_regexCache.has(p)) _regexCache.set(p, new RegExp(p, "u"));
  return _regexCache.get(p);
};

class Walker {
  constructor(schema) {
    checkSchemaKeywords(schema);
    this.root = schema;
  }

  resolve(ref) {
    if (!ref.startsWith("#/")) throw new Error(`only local $ref is supported, got ${repr(ref)}`);
    let node = this.root;
    for (const part of ref.slice(2).split("/")) node = node[part];
    return node;
  }

  errors(instance) {
    const out = [];
    this.walk(this.root, instance, [], out);
    return out;
  }

  fail(out, node, keyword, path, message, key) {
    out.push(refusal(attribute(node, keyword, key), fmtPath(path), message));
  }

  walk(node, inst, path, out) {
    if (node === true) return;
    if (node === false) { this.fail(out, {}, "false", path, "no value is allowed here"); return; }
    if (hasOwn(node, "$ref")) this.walk(this.resolve(node.$ref), inst, path, out);
    if (hasOwn(node, "type")) {
      const types = Array.isArray(node.type) ? node.type : [node.type];
      if (!types.some((t) => isType(inst, t))) {
        this.fail(out, node, "type", path, `expected ${types.join("/")}, got ${repr(inst)}`);
        return;
      }
    }
    if (hasOwn(node, "const") && !jsonEqual(inst, node.const))
      this.fail(out, node, "const", path, `must be ${repr(node.const)}, got ${repr(inst)}`);
    if (hasOwn(node, "enum") && !node.enum.some((e) => jsonEqual(inst, e)))
      this.fail(out, node, "enum", path, `${repr(inst)} is not one of ${repr(node.enum)}`);
    if (typeof inst === "string") this.string(node, inst, path, out);
    else if (typeof inst === "number") this.number(node, inst, path, out);
    else if (Array.isArray(inst)) this.array(node, inst, path, out);
    else if (isPlainObject(inst)) this.object(node, inst, path, out);
    for (const key of ["anyOf", "oneOf"])
      if (hasOwn(node, key)) this.combinator(node, key, inst, path, out);
  }

  string(node, inst, path, out) {
    const n = strLen(inst);
    if (hasOwn(node, "minLength") && n < node.minLength)
      this.fail(out, node, "minLength", path, `shorter than ${node.minLength} characters`);
    if (hasOwn(node, "maxLength") && n > node.maxLength)
      this.fail(out, node, "maxLength", path, `${n} characters, at most ${node.maxLength}`);
    if (hasOwn(node, "pattern") && !regex(node.pattern).test(inst)) {
      // A curve's d can run to 90112 characters and its grammar to 700: name
      // both briefly.
      const shown = n <= 64 ? repr(inst) : `${repr([...inst].slice(0, 48).join(""))}... (${n} characters)`;
      const grammar = node.pattern.length <= 100 ? node.pattern : "its grammar (see the schema's description)";
      this.fail(out, node, "pattern", path, `${shown} does not match ${grammar}`);
    }
  }

  number(node, inst, path, out) {
    for (const [key, bad, word] of [
      ["minimum", (v, b) => v < b, "below"],
      ["maximum", (v, b) => v > b, "above"],
      ["exclusiveMinimum", (v, b) => v <= b, "at or below"],
      ["exclusiveMaximum", (v, b) => v >= b, "at or above"]])
      if (hasOwn(node, key) && bad(inst, node[key]))
        this.fail(out, node, key, path, `${repr(inst)} is ${word} ${node[key]}`);
  }

  array(node, inst, path, out) {
    if (hasOwn(node, "minItems") && inst.length < node.minItems)
      this.fail(out, node, "minItems", path, `${inst.length} items, at least ${node.minItems}`);
    if (hasOwn(node, "maxItems") && inst.length > node.maxItems)
      this.fail(out, node, "maxItems", path, `${inst.length} items, at most ${node.maxItems}`);
    const prefix = node.prefixItems || [];
    prefix.forEach((sub, i) => { if (i < inst.length) this.walk(sub, inst[i], [...path, i], out); });
    if (hasOwn(node, "items"))
      inst.forEach((item, i) => { if (i >= prefix.length) this.walk(node.items, item, [...path, i], out); });
  }

  object(node, inst, path, out) {
    for (const name of node.required || [])
      if (!hasOwn(inst, name)) this.fail(out, node, "required", path, `missing required field ${repr(name)}`);
    const n = Object.keys(inst).length;
    if (hasOwn(node, "minProperties") && n < node.minProperties)
      this.fail(out, node, "minProperties", path, `${n} fields, at least ${node.minProperties}`);
    if (hasOwn(node, "maxProperties") && n > node.maxProperties)
      this.fail(out, node, "maxProperties", path, `${n} fields, at most ${node.maxProperties}`);
    const props = node.properties || {};
    for (const [key, value] of Object.entries(inst)) {
      if (hasOwn(node, "propertyNames")) this.walk(node.propertyNames, key, [...path, key], out);
      if (hasOwn(props, key)) this.walk(props[key], value, [...path, key], out);
      else if (hasOwn(node, "additionalProperties")) {
        const extra = node.additionalProperties;
        if (extra === false) this.fail(out, node, "additionalProperties", path, `unknown field ${repr(key)}`, key);
        else this.walk(extra, value, [...path, key], out);
      }
    }
  }

  combinator(node, key, inst, path, out) {
    const branches = node[key];
    const results = branches.map((b) => { const errs = []; this.walk(b, inst, path, errs); return errs; });
    const passing = results.filter((e) => e.length === 0).length;
    if ((key === "anyOf" && passing) || (key === "oneOf" && passing === 1)) return;
    // A branch picked by its `kind` const reports its own errors.
    const kinds = branches.map((b) => get(get(b, "properties"), "kind")?.const ?? null);
    if (isPlainObject(inst) && kinds.every((k) => k !== null)) {
      for (let i = 0; i < kinds.length; i++)
        if (jsonEqual(inst.kind, kinds[i])) { out.push(...results[i]); return; }
      this.fail(out, node, key, [...path, "kind"], `kind ${repr(inst.kind)} is not one of ${repr(kinds)}`);
      return;
    }
    const message = key === "oneOf" && passing > 1
      ? `${repr(inst)} matches more than one alternative`
      : `${repr(inst)} matches none of the allowed alternatives`;
    this.fail(out, node, key, path, message);
  }
}

const _walkers = new WeakMap();
function walkerFor(schema) {
  if (!_walkers.has(schema)) _walkers.set(schema, new Walker(schema));
  return _walkers.get(schema);
}

// The schema pass alone, as refusals.
export const schemaErrors = (doc, schema) => walkerFor(schema).errors(doc);

// Schema errors for one display list (the evaluator's output), as text.
export const validateDisplayList = (doc, schema) => walkerFor(schema).errors(doc).map(refusalText);

// ---------------------------------------------------------------------------
// The semantic pass. Each check reads defensively: it runs even when the
// schema pass has already refused the file, so every refusal is reported.
// ---------------------------------------------------------------------------

function optionsOf(doc) {
  const out = new Map();
  const opts = doc.options;
  if (Array.isArray(opts))
    opts.forEach((o, i) => {
      if (isPlainObject(o) && typeof o.name === "string" && !out.has(o.name)) out.set(o.name, [i, o]);
    });
  return out;
}

const optionKind = (doc, name) => optionsOf(doc).get(name)?.[1].kind ?? null;

// [path, kind, body, layer, groupDepth] for every well-formed element of draw
// and on_fail, groups included, children after their group.
function elementsOf(doc) {
  const out = [];
  const visit = (seq, path, layer, depth) => {
    if (!Array.isArray(seq)) return;
    seq.forEach((el, i) => {
      if (!(isPlainObject(el) && Object.keys(el).length === 1)) return;
      const [kind, body] = Object.entries(el)[0];
      if (!isPlainObject(body)) return;
      const here = [...path, i, kind];
      const inner = kind === "group" ? depth + 1 : depth;
      out.push([here, kind, body, layer, inner]);
      if (kind === "group") visit(body.draw, [...here, "draw"], layer, inner);
    });
  };
  visit(doc.draw, ["draw"], "draw", 0);
  visit(doc.on_fail, ["on_fail"], "on_fail", 0);
  return out;
}

const artOf = (doc) => (isPlainObject(doc.art) ? doc.art : {});

// [path, kind, body] for every well-formed element of art.draw.
function artElementsOf(doc) {
  const draw = artOf(doc).draw;
  const out = [];
  (Array.isArray(draw) ? draw : []).forEach((el, i) => {
    if (!(isPlainObject(el) && Object.keys(el).length === 1)) return;
    const [kind, body] = Object.entries(el)[0];
    if (isPlainObject(body)) out.push([["art", "draw", i, kind], kind, body]);
  });
  return out;
}

const gradientsOf = (doc) => (isPlainObject(artOf(doc).gradients) ? artOf(doc).gradients : {});

// [path, body] for every curve: in draw, on_fail and art.
function curvesOf(doc) {
  const out = [];
  for (const [path, kind, body] of elementsOf(doc)) if (kind === "curve") out.push([path, body]);
  for (const [path, kind, body] of artElementsOf(doc)) if (kind === "curve") out.push([path, body]);
  return out;
}

// The coordinate pairs in a curve's `d`: one for M and L, two for Q, three
// for C. Command letters only, so it reads a malformed `d` too.
export function curvePoints(d) {
  if (typeof d !== "string") return 0;
  let n = 0;
  for (const ch of d) n += CURVE_COMMAND_POINTS[ch] || 0;
  return n;
}

function* checkS1(doc) {
  for (const [name, grad] of Object.entries(gradientsOf(doc))) {
    const stops = isPlainObject(grad) ? grad.stops : undefined;
    const offsets = Array.isArray(stops)
      ? stops.filter((st) => Array.isArray(st) && st.length && typeof st[0] === "number").map((st) => st[0]) : [];
    if (offsets.some((b, i) => i > 0 && b < offsets[i - 1]))
      yield refusal("S1", fmtPath(["art", "gradients", name, "stops"]), "stop offsets must ascend");
  }
  const names = (Array.isArray(doc.options) ? doc.options : [])
    .filter(isPlainObject).map((o) => o.name);
  const key = (n) => (n === undefined || n === null ? "None" : String(n));
  const dupes = [...new Set(names.filter((n) => names.filter((m) => pyEqual(m, n)).length > 1).map(key))].sort();
  for (const name of dupes) yield refusal("S1", "options", `option '${name}' declared twice`);
  for (const [name, [i]] of optionsOf(doc))
    if (COMMON_OPTION_NAMES.has(name))
      yield refusal("S1", fmtPath(["options", i, "name"]),
        `${repr(name)} is the screen builder's common option; a description may not redeclare it`);
  const scale = isPlainObject(doc.scale) ? doc.scale : {};
  const kind = hasOwn(scale, "angle") ? "angle" : (hasOwn(scale, "axis") ? "axis" : null);
  const rng = isPlainObject(scale.range) ? scale.range : {};
  if (hasOwn(rng, "from") && pyEqual(rng.from, rng.to))
    yield refusal("S1", "scale.range", "from and to are the same");
  if (isPlainObject(scale.angle) && pyEqual(scale.angle.sweep, 0))
    yield refusal("S1", "scale.angle.sweep", "a sweep of 0 draws nothing");
  yield* scalePointsRefusals(scale.points);
  if (kind === null) return;
  for (const [path, elKind, body] of elementsOf(doc)) {
    const where = fmtPath(path);
    if (["bands", "ticks", "tick_labels"].includes(elKind)) {
      const want = kind === "angle" ? "r" : "offset";
      const other = kind === "angle" ? "offset" : "r";
      if (!hasOwn(body, want) || hasOwn(body, other))
        yield refusal("S1", where, `on an ${kind} scale, place it with '${want}' and not '${other}'`);
    } else if (elKind === "pointer" && kind === "angle" && !hasOwn(body, "pivot")) {
      yield refusal("S1", where, "a pointer on an angle scale needs a pivot");
    } else if (elKind === "fill_bar" && kind !== "axis") {
      yield refusal("S1", where, "fill_bar needs an axis scale");
    }
  }
}

// `scale.points` (INS17): a mapping that only ever moves forward along the
// scale, and stays on it. A value or position out of order would fold the
// scale back on itself, so one printed numeral would have two pointer
// positions.
function* scalePointsRefusals(points) {
  if (!Array.isArray(points)) return;
  const pairs = points.filter((p) => Array.isArray(p) && p.length === 2 && p.every((x) => isType(x, "number")));
  if (pairs.length !== points.length) return; // the schema pass refuses the malformed pair
  for (const [i, [, f]] of pairs.entries())
    if (!(f >= 0 && f <= 1))
      yield refusal("S1", fmtPath(["scale", "points", i, 1]),
        `position ${repr(f)} is off the scale: a fraction from 0 to 1`);
  for (let i = 1; i < pairs.length; i++) {
    const [[v0, f0], [v1, f1]] = [pairs[i - 1], pairs[i]];
    if (!(v1 > v0))
      yield refusal("S1", fmtPath(["scale", "points", i, 0]),
        `value ${repr(v1)} does not follow ${repr(v0)}: values strictly ascending`);
    if (!(f1 > f0))
      yield refusal("S1", fmtPath(["scale", "points", i, 1]),
        `position ${repr(f1)} does not follow ${repr(f0)}: positions strictly ascending`);
  }
}

function* checkB1(doc, ctx) {
  for (const [path, , body] of elementsOf(doc)) {
    const ref = body.visible_if;
    if (typeof ref === "string" && optionKind(doc, ref) !== "boolean")
      yield refusal("B1", fmtPath([...path, "visible_if"]), `${repr(ref)} is not a declared boolean option`);
    for (const field of COLOR_FIELDS) {
      const value = body[field];
      if (typeof value !== "string" || value.startsWith("#") || value === BAND) continue;
      if (value.includes(".")) {
        if (!ctx.tokens.has(value))
          yield refusal("B1", fmtPath([...path, field]), `${repr(value)} is not a colour token`);
      } else if (optionKind(doc, value) !== "color") {
        yield refusal("B1", fmtPath([...path, field]), `${repr(value)} is not a declared colour option`);
      }
    }
  }
  const ref = artOf(doc).visible_if;
  if (typeof ref === "string" && optionKind(doc, ref) !== "boolean")
    yield refusal("B1", "art.visible_if", `${repr(ref)} is not a declared boolean option`);
  const gradients = gradientsOf(doc);
  for (const [path, , body] of artElementsOf(doc))
    for (const field of COLOR_FIELDS) {
      const value = body[field];
      if (typeof value === "string" && value.startsWith(GRADIENT_PREFIX)
          && !hasOwn(gradients, value.slice(GRADIENT_PREFIX.length)))
        yield refusal("B1", fmtPath([...path, field]), `${repr(value)} names no gradient in art.gradients`);
    }
  for (const [, [i, o]] of optionsOf(doc)) {
    const d = o.default;
    if (o.kind === "color" && typeof d === "string" && !d.startsWith("#") && !ctx.tokens.has(d))
      yield refusal("B1", fmtPath(["options", i, "default"]), `${repr(d)} is not a colour token`);
  }
}

function* checkB2(doc) {
  for (const [name, [i]] of optionsOf(doc))
    if (name.startsWith("encoder_") || name === "touch_edit")
      yield refusal("B2", fmtPath(["options", i, "name"]),
        `${repr(name)} makes the instrument a knob or touch target; a description only draws`);
}

function* checkB3(doc) {
  const inputs = isPlainObject(doc.inputs) ? doc.inputs : {};
  for (const [name, body] of Object.entries(inputs)) {
    const opt = isPlainObject(body) ? body.option : undefined;
    if (typeof opt === "string" && optionKind(doc, opt) !== "fixkey")
      yield refusal("B3", fmtPath(["inputs", name, "option"]), `${repr(opt)} is not a declared fixkey option`);
  }
  const scale = isPlainObject(doc.scale) ? doc.scale : {};
  const used = [[["scale", "input"], scale.input]];
  for (const [path, kind, body] of elementsOf(doc))
    if (VALUE_BOUND_KINDS.includes(kind) && hasOwn(body, "input")) used.push([[...path, "input"], body.input]);
  for (const [path, name] of used)
    if (typeof name === "string" && !hasOwn(inputs, name))
      yield refusal("B3", fmtPath(path), `${repr(name)} is not a declared input`);
}

// B5's drawing cost, the twin of pyEfis's drawing_cost: the same lengths,
// in the same order, with the square root written out. An element the cost
// cannot read (MALFORMED) adds nothing; the schema pass refuses it.
const MALFORMED = Symbol("malformed");
const CURVE_NUMBER = /^-?[0-9]{1,5}(\.[0-9]{1,2})?$/;

function costNum(value) {
  if (!isType(value, "number")) throw MALFORMED;
  return value;
}

function costField(body, key, fallback) {
  if (!hasOwn(body, key)) {
    if (fallback === undefined) throw MALFORMED;
    return fallback;
  }
  return costNum(body[key]);
}

function costPoints(value) {
  if (!(Array.isArray(value) && value.length)) throw MALFORMED;
  return value.map((p) => {
    if (!(Array.isArray(p) && p.length === 2)) throw MALFORMED;
    return [costNum(p[0]), costNum(p[1])];
  });
}

function dist(x1, y1, x2, y2) {
  const dx = x2 - x1, dy = y2 - y1;
  return Math.sqrt(dx * dx + dy * dy);
}

function extent(points) {
  if (!points.length) return 0;
  const xs = points.map((p) => p[0]), ys = points.map((p) => p[1]);
  return Math.max(Math.max(...xs) - Math.min(...xs), Math.max(...ys) - Math.min(...ys));
}

function pathCost(side, strokeLen, fillLen, segments, width, dash, ext) {
  let pieces = 0;
  if (width > 0 && dash && dash.length) {
    let period = 0;
    for (const d of dash) period += Math.max(d, MIN_DASH * width);
    pieces = strokeLen * dash.length / (2 * period);
  }
  const outline = (2 * strokeLen + fillLen + COST_WIDTH * width * segments
    + 2 * width * pieces) / side;
  const reach = (ext + width) / side;
  const density = reach > 0 ? Math.min(outline / reach, COST_DENSITY_MAX) : 0;
  return outline * (1 + COST_DENSITY * density) + COST_POINT * (segments + pieces);
}

const textCost = (side, glyphs, size) => glyphs * (COST_GLYPH + COST_GLYPH_SIZE * size / side);

function curveGeometry(d, filled) {
  if (typeof d !== "string") throw MALFORMED;
  const toks = d.split(" ");
  let i = 0, length = 0, segments = 0, start = null, cur = null;
  const pts = [];
  const close = () => { if (start !== null) length += dist(cur[0], cur[1], start[0], start[1]); };
  while (i < toks.length) {
    const cmd = toks[i];
    i++;
    if (cmd === "Z") {
      if (start !== null) {
        length += dist(cur[0], cur[1], start[0], start[1]);
        segments++;
        cur = start;
      }
      continue;
    }
    if (!hasOwn(CURVE_COMMAND_POINTS, cmd) || i + 2 * CURVE_COMMAND_POINTS[cmd] > toks.length
        || (cmd !== "M" && cur === null)) throw MALFORMED;
    const coords = [];
    for (let k = 0; k < CURVE_COMMAND_POINTS[cmd]; k++) {
      const x = toks[i], y = toks[i + 1];
      if (!(CURVE_NUMBER.test(x) && CURVE_NUMBER.test(y))) throw MALFORMED;
      coords.push([Number(x), Number(y)]);
      i += 2;
    }
    pts.push(...coords);
    if (cmd === "M") {
      if (filled) close();
      start = cur = coords[0];
      continue;
    }
    for (const p of coords) {
      length += dist(cur[0], cur[1], p[0], p[1]);
      cur = p;
    }
    segments++;
  }
  if (filled) close();
  return [length, segments, extent(pts)];
}

function costRange(scale) {
  const rng = isPlainObject(scale.range) ? scale.range : {};
  return isType(rng.from, "number") && isType(rng.to, "number") ? [rng.from, rng.to] : null;
}

function labelGlyphs(scale, decimals) {
  const frac = decimals ? Math.trunc(decimals) + 1 : 0;
  const rng = costRange(scale);
  if (rng === null) return COST_AUX_LABEL + frac;
  const [lo, hi] = rng;
  return String(Math.trunc(Math.max(Math.abs(lo), Math.abs(hi)))).length
    + (Math.min(lo, hi) < 0 ? 1 : 0) + frac;
}

function marks(scale, every) {
  if (!(every > 0)) throw MALFORMED;
  const rng = costRange(scale);
  if (rng === null) return MAX_MARKS;
  return Math.min(MAX_MARKS, Math.floor(Math.abs(rng[1] - rng[0]) / every + 1e-9) + 1);
}

function costText(value) {
  if (typeof value !== "string") throw MALFORMED;
  return strLen(value);
}

function elementCost(side, scale, kind, body) {
  const stroked = hasOwn(body, "stroke") && costField(body, "width", 1) > 0;
  const width = stroked ? costField(body, "width", 1) : 0;
  const filled = hasOwn(body, "fill");
  let dash = null;
  if (stroked && hasOwn(body, "dash")) {
    if (!Array.isArray(body.dash)) throw MALFORMED;
    dash = body.dash.map(costNum);
  }
  const path = (strokeLen, fillLen, segments, ext) =>
    pathCost(side, stroked ? strokeLen : 0, filled ? fillLen : 0, segments, width, dash, ext);

  if (kind === "line") {
    const p = [[costField(body, "x1"), costField(body, "y1")], [costField(body, "x2"), costField(body, "y2")]];
    return path(dist(p[0][0], p[0][1], p[1][0], p[1][1]), 0, 1, extent(p));
  }
  if (kind === "polyline" || kind === "polygon" || kind === "pointer") {
    const p = costPoints(body[kind === "pointer" ? "shape" : "points"]);
    let length = 0;
    for (let k = 1; k < p.length; k++) length += dist(p[k - 1][0], p[k - 1][1], p[k][0], p[k][1]);
    if (kind === "polyline") return path(length, 0, p.length - 1, extent(p));
    length += dist(p[p.length - 1][0], p[p.length - 1][1], p[0][0], p[0][1]);
    return path(length, length, p.length, extent(p));
  }
  if (kind === "rect") {
    const w = costField(body, "w"), h = costField(body, "h");
    return path(2 * (w + h), 2 * (w + h), 4, Math.max(w, h));
  }
  if (kind === "circle") {
    const r = costField(body, "r");
    return path(2 * Math.PI * r, 2 * Math.PI * r, 1, 2 * r);
  }
  if (kind === "arc") {
    const r = costField(body, "r");
    return path(r * Math.abs(costField(body, "sweep")) * Math.PI / 180, 0, 1, 2 * r);
  }
  if (kind === "curve") {
    const [length, segments, ext] = curveGeometry(body.d, filled);
    return path(length, length, segments, ext);
  }
  if (kind === "text" || kind === "readout") {
    const size = costField(body, "size");
    const glyphs = kind === "text" ? costText(body.text) : costText(body.mask) + 1;
    let cost = textCost(side, glyphs, size);
    // The evaluator's frame, drawn with width 1.
    if (body.box === true) {
      const w = size * (CHAR_ADVANCE * glyphs + 2 * BOX_PAD);
      cost += pathCost(side, 2 * (w + BOX_HEIGHT * size), 0, 4, 1, null, w);
    }
    return cost;
  }
  if (kind === "ticks") {
    const length = costField(body, "length");
    return marks(scale, costField(body, "every"))
      * pathCost(side, length, 0, 1, costField(body, "width", 1), null, length);
  }
  if (kind === "tick_labels")
    return marks(scale, costField(body, "every"))
      * textCost(side, labelGlyphs(scale, costField(body, "decimals", 0)), costField(body, "size"));
  if (kind !== "bands" && kind !== "fill_bar") return 0;
  const w = costField(body, "width");
  if (kind === "bands" && isPlainObject(scale.angle)) {
    const r = costField(body, "r");
    return pathCost(side, r * Math.abs(costField(scale.angle, "sweep")) * Math.PI / 180, 0,
      COST_BANDS, w, null, 2 * r);
  }
  if (!isPlainObject(scale.axis)) throw MALFORMED;
  const a = scale.axis;
  const length = dist(costField(a, "x1"), costField(a, "y1"), costField(a, "x2"), costField(a, "y2"));
  if (kind === "bands")
    return pathCost(side, 0, 2 * length + 2 * COST_BANDS * w, COST_BANDS, 0, null, Math.max(length, w));
  return pathCost(side, 0, 2 * (length + w), 4, 0, null, Math.max(length, w));
}

// [start, stop): the elements drawn every frame, as positions in kinds (draw
// then on_fail in paint order, groups walked through), from the first
// value-bound element to the last; empty and at the end with none. pyEfis's
// frame_run (INS20).
export function frameRun(kinds) {
  const live = [];
  kinds.forEach((kind, i) => {
    if (VALUE_BOUND_KINDS.includes(kind)) live.push(i);
  });
  if (!live.length) return [kinds.length, kinds.length];
  return [live[0], live[live.length - 1] + 1];
}

// B5's drawing cost in canvas sides: { frame: draw and on_fail from the first
// value-bound element to the last, static: the rest of draw and on_fail, art },
// or null when the canvas or scale is not readable.
export function drawingCost(doc) {
  const canvas = doc.canvas, scale = doc.scale;
  if (!isPlainObject(canvas)) return null;
  let side;
  try {
    side = Math.max(costField(canvas, "width"), costField(canvas, "height"));
  } catch (e) {
    if (e === MALFORMED) return null;
    throw e;
  }
  if (!(side > 0 && isPlainObject(scale))) return null;
  const total = (elements) => {
    let cost = 0;
    for (const [kind, body] of elements) {
      try {
        cost += elementCost(side, scale, kind, body);
      } catch (e) {
        if (e !== MALFORMED) throw e;
      }
    }
    return cost;
  };
  const leaves = elementsOf(doc).filter(([, kind]) => kind !== "group").map(([, kind, body]) => [kind, body]);
  const [start, stop] = frameRun(leaves.map(([kind]) => kind));
  return {
    frame: total(leaves.slice(start, stop)),
    static: total([...leaves.slice(0, start), ...leaves.slice(stop)]),
    art: total(artElementsOf(doc).map(([, kind, body]) => [kind, body])),
  };
}

function* checkB5(doc) {
  let count = 0;
  for (const [path, kind, , , depth] of elementsOf(doc)) {
    count++;
    if (kind === "group" && depth > MAX_GROUP_DEPTH)
      yield refusal("B5", fmtPath(path), `groups nest ${depth} deep, at most ${MAX_GROUP_DEPTH}`);
  }
  if (count > MAX_ELEMENTS) yield refusal("B5", "draw", `${count} elements in all, at most ${MAX_ELEMENTS}`);
  let total = 0;
  for (const [path, body] of curvesOf(doc)) {
    const n = curvePoints(body.d);
    total += n;
    if (n > MAX_CURVE_POINTS)
      yield refusal("B5", fmtPath([...path, "d"]), `${n} points, at most ${MAX_CURVE_POINTS} in one curve`);
  }
  if (total > MAX_FILE_CURVE_POINTS)
    yield refusal("B5", "", `${total} curve points in the file, at most ${MAX_FILE_CURVE_POINTS}`);
  const cost = drawingCost(doc);
  if (cost === null) return;
  if (cost.frame > MAX_FRAME_COST)
    yield refusal("B5", "draw",
      `drawing cost ${cost.frame.toFixed(1)} canvas sides each frame (from the first value-bound element to the last), at most ${MAX_FRAME_COST}`);
  if (cost.static > MAX_STATIC_COST)
    yield refusal("B5", "draw",
      `drawing cost ${cost.static.toFixed(1)} canvas sides once per cache key (draw and on_fail outside the value-bound run), at most ${MAX_STATIC_COST}`);
  if (cost.art > MAX_ART_COST)
    yield refusal("B5", "art", `drawing cost ${cost.art.toFixed(1)} canvas sides, at most ${MAX_ART_COST}`);
}

// Python's colorsys.rgb_to_hsv.
function rgbToHsv(r, g, b) {
  const maxc = Math.max(r, g, b), minc = Math.min(r, g, b);
  if (minc === maxc) return [0, 0, maxc];
  const range = maxc - minc;
  const s = range / maxc;
  const rc = (maxc - r) / range, gc = (maxc - g) / range, bc = (maxc - b) / range;
  let h;
  if (r === maxc) h = bc - gc;
  else if (g === maxc) h = 2 + rc - bc;
  else h = 4 + gc - rc;
  h = (((h / 6) % 1) + 1) % 1;
  return [h, s, maxc];
}

// True for a literal colour in the red-to-amber window: hue at or below 50
// degrees or at or above 335, saturation at least 0.5, value at least 0.35.
export function isRedOrAmber(hex) {
  const h = hex.replace(/^#/, "");
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16) / 255);
  const [hue0, sat, val] = rgbToHsv(r, g, b);
  const hue = hue0 * 360;
  return sat >= 0.5 && val >= 0.35 && (hue <= 50 || hue >= 335);
}

const HEX6 = /^#[0-9a-fA-F]{6}$/;
const ART_HEX = /^#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?$/;

// A literal #rrggbb or #rrggbbaa in B6's window, whatever its alpha.
const isRedOrAmberLiteral = (v) => typeof v === "string" && ART_HEX.test(v) && isRedOrAmber(v.slice(0, 7));

const ART_B6 = "in art, red and amber are refused: a limit marking comes from the key's limits (the family's bands), never from the picture";

function redOrAmberReason(doc, value, ctx) {
  if (typeof value !== "string") return null;
  if (value.startsWith("#")) return HEX6.test(value) && isRedOrAmber(value) ? `${value} is red or amber` : null;
  if (RED_AMBER_TOKENS.has(value)) return `${value} is red or amber`;
  if (ctx.tokens.has(value)) return null;
  const entry = optionsOf(doc).get(value);
  if (!entry || entry[1].kind !== "color") return null;
  for (const field of ["default", "token"]) {
    const inner = entry[1][field];
    if (RED_AMBER_TOKENS.has(inner)) return `option ${repr(value)} ${field} ${inner} is red or amber`;
    if (typeof inner === "string" && HEX6.test(inner) && isRedOrAmber(inner))
      return `option ${repr(value)} ${field} ${inner} is red or amber`;
  }
  return null;
}

function* checkB6(doc, ctx) {
  for (const [path, kind, body, layer] of elementsOf(doc))
    for (const field of COLOR_FIELDS) {
      const value = body[field];
      const where = fmtPath([...path, field]);
      if (value === BAND) {
        if (!VALUE_BOUND_KINDS.includes(kind))
          yield refusal("B6", where, "the band colour is the value's colour; only a pointer, fill_bar or readout may use it");
        continue;
      }
      if (layer === "on_fail") continue;
      const reason = redOrAmberReason(doc, value, ctx);
      if (reason)
        yield refusal("B6", where, `${reason}; outside on_fail, red and amber come only from the key's limits (bands, or fill: band)`);
    }
  for (const [path, , body] of artElementsOf(doc))
    for (const field of COLOR_FIELDS)
      if (isRedOrAmberLiteral(body[field]))
        yield refusal("B6", fmtPath([...path, field]), `${body[field]} is red or amber; ${ART_B6}`);
  for (const [name, grad] of Object.entries(gradientsOf(doc))) {
    const stops = isPlainObject(grad) ? grad.stops : undefined;
    for (const [i, stop] of (Array.isArray(stops) ? stops : []).entries()) {
      const value = Array.isArray(stop) && stop.length > 1 ? stop[1] : undefined;
      if (isRedOrAmberLiteral(value))
        yield refusal("B6", fmtPath(["art", "gradients", name, "stops", i]), `${value} is red or amber; ${ART_B6}`);
    }
  }
}

function* checkB9(doc, ctx) {
  const t = doc.type;
  if (!(typeof t === "string" && t.startsWith("user."))) return;
  const local = t.slice(5).toLowerCase();
  if (ctx.shipped().has(local)) yield refusal("B9", "type", `${repr(t)} shadows the shipped type ${repr(local)}`);
}

// Each rule's semantic checks. A rule with none here is held by the schema
// alone.
export const SEMANTIC_CHECKS = { S1: checkS1, B1: checkB1, B2: checkB2, B3: checkB3, B5: checkB5, B6: checkB6, B9: checkB9 };

function context({ tokens, shippedTypes }) {
  if (!tokens) throw new Error("validate needs the colour token names");
  const tokenSet = new Set(tokens instanceof Map ? tokens.keys() : tokens);
  let shipped = null;
  return {
    tokens: tokenSet,
    shipped: () => {
      if (shipped === null) {
        if (!shippedTypes) throw new Error("B9 needs the shipped type names (the editor schema's instruments)");
        shipped = new Set([...shippedTypes].map((s) => String(s).toLowerCase()));
      }
      return shipped;
    },
  };
}

function sortRefusals(found) {
  const seen = new Set();
  const unique = found.filter((r) => {
    const k = `${r.rule}\u0000${r.path}\u0000${r.message}`;
    if (seen.has(k)) return false;
    seen.add(k);
    return true;
  });
  return unique.sort((a, b) =>
    RULE_ORDER.indexOf(a.rule) - RULE_ORDER.indexOf(b.rule) || (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
}

// All refusals for one parsed description, in rule order; empty means valid.
// opts: {schema, tokens, shippedTypes, rules}. `rules` restricts the run to
// those ids (the mutation check removes one rule at a time).
export function validate(doc, opts) {
  const active = new Set(opts.rules || RULE_ORDER);
  const found = schemaErrors(doc, opts.schema).filter((r) => active.has(r.rule));
  const ctx = context(opts);
  for (const [rule, check] of Object.entries(SEMANTIC_CHECKS))
    if (active.has(rule)) found.push(...check(doc, ctx));
  return sortRefusals(found);
}

// Parse and validate. opts as validate, plus `jsyaml`. Returns {doc, refusals}.
export function validateText(input, opts) {
  const { doc, refusals } = parse(input, opts.jsyaml);
  const active = new Set(opts.rules || RULE_ORDER);
  const early = refusals.filter((r) => active.has(r.rule));
  if (doc === null) return { doc: null, refusals: early };
  return { doc, refusals: [...early, ...validate(doc, opts)] };
}

// ---------------------------------------------------------------------------
// Evaluate: (description, options, state, span) -> display list.
// docs/instrument_description_spec.md sections 6 and 7. A port of pyEfis
// src/pyefis/instruments/described/evaluate.py (INS9), the reference: the
// conformance cases are recorded from it and tools/instrument_conformance.mjs
// holds this to them. Pure: no DOM, no clock, no font metrics.
// ---------------------------------------------------------------------------

export const DEFAULT_FONT = "DejaVu Sans Condensed";
// At most this many ticks or labels per element, and ops in all, so a bad aux
// range cannot make a paint unbounded (B5 at run time).
export const MAX_MARKS = 128;
// The painter's smallest dash entry, a fraction of the stroke width (pyEfis
// paint.py MIN_DASH); drawingCost counts dashes at this length.
export const MIN_DASH = 0.01;
export const MAX_OPS = 4096;
// The fail and old look's dim for the limit bands: the band colour at this alpha.
export const DIM_ALPHA = "66";
export const FAIL_TEXT = "XXX";
// Text geometry without font metrics, in units of the text's size.
const CHAR_ADVANCE = 0.6, BOX_PAD = 0.2, BOX_ASCENT = 0.9, BOX_HEIGHT = 1.2, LABEL_DROP = 0.35;

export class EvaluationLimit extends Error {}

// Round to 0.01 px, half up, with no negative zero.
export function rnd(x) {
  const v = Math.floor(x * 100 + 0.5) / 100;
  return v === 0 ? 0 : v;
}

// Round to 0.00001, half up, with no negative zero: a gradient matrix's
// linear entries.
export function rnd5(x) {
  const v = Math.floor(x * 100000 + 0.5) / 100000;
  return v === 0 ? 0 : v;
}

// A curve's `d` in span pixels keeps the description's grammar: no number
// past five integer digits (pyEfis docs/instrument_art_spec.md section 4).
export const MAX_D_NUMBER = 99999.99;

// A rounded span coordinate as written in a curve's `d`: toFixed(2), then
// trailing zeros and a bare point dropped.
export function dNumber(v) {
  if (Math.abs(v) > MAX_D_NUMBER) throw new EvaluationLimit(`a curve point at ${v} px is past ${MAX_D_NUMBER}`);
  return v.toFixed(2).replace(/0+$/, "").replace(/\.$/, "");
}

// `v` with `decimals` digits after the point, the integer part zero-padded so
// the whole is `intDigits` digits plus the point and decimals wide. A minus
// sign counts in the width (`-05` for `000`); a value that rounds to zero has
// no sign. toFixed is the rounding the reference names: the exact binary
// value, ties away from zero.
export function formatNumber(v, decimals = 0, intDigits = 1) {
  let text = Math.abs(v).toFixed(decimals);
  const sign = v < 0 && Number(text) !== 0 ? "-" : "";
  const width = intDigits + (decimals ? 1 + decimals : 0);
  const pad = width - sign.length - text.length;
  if (pad > 0) text = "0".repeat(pad) + text;
  return sign + text;
}

// [intDigits, decimals] from a readout's digit mask; its own `decimals` wins.
export function maskFormat(mask, decimals) {
  const dot = mask.indexOf(".");
  const whole = dot < 0 ? mask : mask.slice(0, dot);
  const frac = dot < 0 ? "" : mask.slice(dot + 1);
  return [whole.length, decimals === undefined || decimals === null ? frac.length : decimals];
}

// The readout text for a value and a mask (value_text's `000` = 062).
export function formatMask(value, mask, decimals) {
  const [digits, d] = maskFormat(mask, decimals);
  return formatNumber(value, d, digits);
}

const AUX_KEYS = ["Min", "Max", "lowWarn", "lowAlarm", "highWarn", "highAlarm"];
const num = (v) => (typeof v === "number" && Number.isFinite(v) ? v : null);

// One input's state, normalised. An input missing from `state` is failed.
export function inputState(state, name) {
  const s = isPlainObject(state) ? state[name] : undefined;
  if (!isPlainObject(s))
    return { value: null, old: false, bad: false, fail: true, annunciate: false, aux: Object.fromEntries(AUX_KEYS.map((k) => [k, null])) };
  const aux = isPlainObject(s.aux) ? s.aux : {};
  return {
    value: num(s.value), old: s.old === true, bad: s.bad === true, fail: s.fail === true,
    annunciate: s.annunciate === true, aux: Object.fromEntries(AUX_KEYS.map((k) => [k, num(aux[k])])),
  };
}

const lost = (st) => st.fail || st.old;

function tokenTable(tokens) {
  if (tokens instanceof Map) return tokens;
  const out = new Map();
  for (const t of tokens || []) {
    if (Array.isArray(t)) out.set(t[0], t[1] ?? null);
    else if (isPlainObject(t)) out.set(t.name, t.value ?? null);
  }
  return out;
}

const IMMUTABLE_GROUPS = ["nav", "state"];

// Colour fields to lower-case hex, or null (draw nothing). Outside on_fail,
// red and amber come only from the key (B6): an instance option or a theme
// value that names one falls back to the file's default or the token's
// built-in value.
class Colours {
  constructor(doc, options, theme, tokens) {
    this.theme = theme || {};
    this.options = options;
    this.tokens = tokens;
    this.decl = new Map((doc.options || []).filter((o) => o.kind === "color").map((o) => [o.name, o]));
  }
  isToken(v) { return typeof v === "string" && this.tokens.has(v); }
  builtin(t) { return this.tokens.get(t) ?? null; }
  resolveToken(t) {
    if (hasOwn(this.theme, t) && !IMMUTABLE_GROUPS.includes(t.split(".")[0])) return this.theme[t];
    return this.builtin(t);
  }
  token(t, guarded) {
    let value = this.resolveToken(t);
    if (value === null || value === undefined || !HEX6.test(String(value))) value = this.builtin(t);
    if (value === null || value === undefined) return null;
    if (guarded && !RED_AMBER_TOKENS.has(t) && isRedOrAmber(value)) value = this.builtin(t);
    return value ? value.toLowerCase() : null;
  }
  literal(value, guarded) {
    if (typeof value === "string" && HEX6.test(value)) {
      if (guarded && isRedOrAmber(value)) return null;
      return value.toLowerCase();
    }
    if (this.isToken(value)) {
      if (guarded && RED_AMBER_TOKENS.has(value)) return null;
      return this.token(value, guarded);
    }
    return null;
  }
  resolve(value, layer) {
    if (value === undefined || value === null) return null;
    const guarded = layer !== "on_fail";
    if (this.decl.has(value)) {
      const chosen = this.options[value];
      let out = chosen !== undefined && chosen !== null ? this.literal(chosen, guarded) : null;
      if (out === null) out = this.literal(this.decl.get(value).default, guarded);
      return out;
    }
    return this.literal(value, guarded);
  }
  // A token the family itself chooses (the band colours, the fail look).
  state(t) { return this.token(t, true); }
}

// An affine frame (a, b, c, d, e, f): x' = a x + b y + c, y' = d x + e y + f.
function compose(m, g) {
  const [a, b, c, d, e, f] = m, [ga, gb, gc, gd, ge, gf] = g;
  return [a * ga + b * gd, a * gb + b * ge, a * gc + b * gf + c,
    d * ga + e * gd, d * gb + e * ge, d * gc + e * gf + f];
}

class Frame {
  constructor(m, scale, rotation) { this.m = m; this.scale = scale; this.rotation = rotation; }
  pt(x, y) { const [a, b, c, d, e, f] = this.m; return [rnd(a * x + b * y + c), rnd(d * x + e * y + f)]; }
  len(v) { return rnd(v * this.scale); }
  group(body) {
    const [tx, ty] = body.translate || [0, 0];
    const rot = body.rotate ?? 0;
    const r = rad(rot);
    return new Frame(compose(this.m, [Math.cos(r), -Math.sin(r), tx, Math.sin(r), Math.cos(r), ty]), this.scale, this.rotation + rot);
  }
}

const rad = (deg) => (deg * Math.PI) / 180;
// Degrees clockwise from 12 o'clock, y down.
const polar = (cx, cy, r, deg) => [cx + r * Math.sin(rad(deg)), cy - r * Math.cos(rad(deg))];
const rotatePt = (x, y, deg) => { const a = rad(deg); return [x * Math.cos(a) - y * Math.sin(a), x * Math.sin(a) + y * Math.cos(a)]; };
// Python's `a % b` for the rotation test.
const pyMod = (a, b) => ((a % b) + b) % b;

// The family's one value mapping (spec section 2, Scale).
class Scale {
  constructor(doc, aux) {
    const sc = doc.scale;
    this.clamp = sc.clamp === true;
    const ends = [sc.range.from, sc.range.to].map((e) => (typeof e === "string" ? aux[e.slice(4)] : e));
    [this.frm, this.to] = ends;
    this.ok = !ends.includes(null) && this.frm !== this.to;
    if (!this.ok) return;
    this.lo = Math.min(...ends); this.hi = Math.max(...ends);
    // INS17: [value, fraction] breakpoints, or null for the linear map.
    this.points = hasOwn(sc, "points") ? sc.points.map(([v, f]) => [v, f]) : null;
    if (sc.angle) {
      this.kind = "angle";
      this.start = sc.angle.start; this.sweep = sc.angle.sweep;
      const c = sc.angle.center || { x: doc.canvas.width / 2, y: doc.canvas.height / 2 };
      this.cx = c.x; this.cy = c.y;
    } else {
      this.kind = "axis";
      ({ x1: this.x1, y1: this.y1, x2: this.x2, y2: this.y2 } = sc.axis);
      const dx = this.x2 - this.x1, dy = this.y2 - this.y1, n = Math.hypot(dx, dy);
      // The positive offset side: the axis direction turned clockwise.
      [this.nx, this.ny] = n ? [-dy / n, dx / n] : [0, 0];
    }
  }
  t(v) {
    if (this.points !== null) return this.piecewise(v);
    const t = (v - this.frm) / (this.to - this.frm); return this.clamp ? Math.min(1, Math.max(0, t)) : t;
  }
  // The fraction of the scale for `v`, linear between breakpoints and along
  // the end segment past either end. `clamp` pins the value to the range
  // first, as the linear map pins it at the end stop.
  piecewise(v) {
    if (this.clamp) v = Math.min(this.hi, Math.max(this.lo, v));
    const pts = this.points;
    let i = 1;
    while (i < pts.length - 1 && v > pts[i][0]) i++;
    const [[v0, f0], [v1, f1]] = [pts[i - 1], pts[i]];
    return f0 + (v - v0) * (f1 - f0) / (v1 - v0);
  }
  angle(v) { return this.start + this.t(v) * this.sweep; }
  at(v, offset = 0) {
    const t = this.t(v);
    return [this.x1 + t * (this.x2 - this.x1) + offset * this.nx, this.y1 + t * (this.y2 - this.y1) + offset * this.ny];
  }
  marks(every) {
    const k0 = Math.ceil(this.lo / every - 1e-9), k1 = Math.floor(this.hi / every + 1e-9);
    const out = [];
    for (let k = k0; k <= Math.min(k1, k0 + MAX_MARKS - 1); k++) out.push(k * every);
    return out;
  }
  regions(aux) {
    const { lowAlarm: la, lowWarn: lw, highWarn: hw, highAlarm: ha } = aux;
    if (la === null && lw === null && hw === null && ha === null) return [];
    const out = [];
    if (la !== null) out.push([this.lo, la, "state.warning"]);
    if (lw !== null) out.push([la === null ? this.lo : la, lw, "state.caution"]);
    const lowIn = lw !== null ? lw : (la !== null ? la : this.lo);
    const highIn = hw !== null ? hw : (ha !== null ? ha : this.hi);
    out.push([lowIn, highIn, "state.valid"]);
    if (hw !== null) out.push([hw, ha === null ? this.hi : ha, "state.caution"]);
    if (ha !== null) out.push([ha, this.hi, "state.warning"]);
    const clipped = [];
    for (let [v1, v2, token] of out) {
      v1 = Math.max(v1, this.lo); v2 = Math.min(v2, this.hi);
      if (v1 < v2) clipped.push([v1, v2, token]);
    }
    return clipped;
  }
}

// The family's value colour for one input, as a token; null on fail or old.
export function bandToken(st) {
  if (lost(st)) return null;
  if (st.annunciate) return "state.warning";
  if (st.bad) return "state.caution";
  const v = st.value, a = st.aux;
  if (v !== null) {
    if ((a.lowAlarm !== null && v < a.lowAlarm) || (a.highAlarm !== null && v > a.highAlarm)) return "state.warning";
    if ((a.lowWarn !== null && v < a.lowWarn) || (a.highWarn !== null && v > a.highWarn)) return "state.caution";
  }
  return "ink.primary";
}

// [path, kind, body, layer, groups] for every element in paint order; groups
// yield their children and are not themselves drawn.
function walk(doc) {
  const out = [];
  const visit = (seq, prefix, layer, groups) => {
    (seq || []).forEach((el, i) => {
      const [kind, body] = Object.entries(el)[0];
      const path = `${prefix}[${i}]`;
      if (kind === "group") visit(body.draw, `${path}.draw`, layer, [...groups, body]);
      else out.push([path, kind, body, layer, groups]);
    });
  };
  visit(doc.draw, "draw", "draw", []);
  visit(doc.on_fail, "on_fail", "on_fail", []);
  return out;
}

class Ops {
  constructor() { this.ops = []; }
  add(kind, body, where) {
    const b = {};
    for (const [k, v] of Object.entries(body)) if (v !== null && v !== undefined) b[k] = v;
    if (kind !== "text" && !("fill" in b) && !("stroke" in b)) return;   // draws nothing
    if (kind === "text" && !("fill" in b)) return;
    if (!("stroke" in b)) for (const k of ["width", "dash", "cap", "join"]) delete b[k];
    if (!("fill" in b)) delete b.fill_rule;
    b.from = where;
    if (this.ops.length >= MAX_OPS) throw new EvaluationLimit(`more than ${MAX_OPS} display-list ops`);
    this.ops.push({ [kind]: b });
  }
}

function strokeFields(fr, body, stroke) {
  const out = { stroke };
  if (stroke !== null && stroke !== undefined) {
    out.width = fr.len(body.width ?? 1);
    if (Array.isArray(body.dash) && body.dash.length) out.dash = body.dash.map((d) => fr.len(d));
  }
  return out;
}

// A text op at the element's x, y (the baseline), plus its frame when asked.
function textOp(ops, fr, body, text, fill, font, where) {
  const size = body.size, anchor = body.anchor ?? "start", x = body.x, y = body.y;
  if (body.box && fill !== null && fill !== undefined) {
    const w = CHAR_ADVANCE * size * [...text].length;
    const left = x - { start: 0, middle: w / 2, end: w }[anchor] - BOX_PAD * size;
    const top = y - BOX_ASCENT * size;
    const corners = [[left, top], [left + w + 2 * BOX_PAD * size, top],
      [left + w + 2 * BOX_PAD * size, top + BOX_HEIGHT * size], [left, top + BOX_HEIGHT * size]];
    if (pyMod(fr.rotation, 360) === 0) {
      const p0 = fr.pt(...corners[0]);
      ops.add("rect", { x: p0[0], y: p0[1], w: fr.len(w + 2 * BOX_PAD * size), h: fr.len(BOX_HEIGHT * size), stroke: fill, width: fr.len(1) }, where);
    } else {
      ops.add("polygon", { points: corners.map((c) => fr.pt(...c)), stroke: fill, width: fr.len(1) }, where);
    }
  }
  const p = fr.pt(x, y);
  ops.add("text", { x: p[0], y: p[1], text, font, size: fr.len(size), fill, anchor, weight: body.weight }, where);
}

// Evaluate one valid description. args: {options, state, span: [w, h] or
// {width, height}, font (the instrument's font_family), theme ({token: hex}),
// tokens (the built-in token table: [{name, value}] or a Map)}.
export function evaluate(doc, args = {}) {
  const span = args.span || [doc.canvas.width, doc.canvas.height];
  const width = Array.isArray(span) ? span[0] : span.width;
  const height = Array.isArray(span) ? span[1] : span.height;
  const fontFamily = args.font || DEFAULT_FONT;
  const tokens = tokenTable(args.tokens);
  const cw = doc.canvas.width, ch = doc.canvas.height;
  const s = Math.min(width / cw, height / ch);
  const base = new Frame([s, 0, (width - cw * s) / 2, 0, s, (height - ch * s) / 2], s, 0);

  const decl = new Map((doc.options || []).map((o) => [o.name, o]));
  const opts = {};
  for (const [n, o] of decl) opts[n] = o.default;
  for (const [k, v] of Object.entries(args.options || {})) if (decl.has(k)) opts[k] = v;
  const colours = new Colours(doc, opts, args.theme, tokens);
  const switches = {};
  for (const [n, o] of decl)
    if (o.kind === "boolean") switches[n] = typeof opts[n] === "boolean" ? opts[n] : o.default === true;

  const states = {};
  for (const n of Object.keys(doc.inputs)) states[n] = inputState(args.state, n);
  const scaleIn = doc.scale.input;
  const scale = new Scale(doc, states[scaleIn].aux);
  const anyLost = Object.values(states).some(lost);
  const labelAlert = Object.values(states).some((st) => st.annunciate && !lost(st));
  const visible = (body, groups) => [...groups, body].every((b) => !hasOwn(b, "visible_if") || switches[b.visible_if] === true);

  const ops = new Ops();
  artOps(ops, doc, base, colours, switches, fontFamily);
  for (const [where, kind, body, layer, groups] of walk(doc)) {
    if (layer === "on_fail" && !anyLost) continue;
    if (!visible(body, groups)) continue;
    let fr = base;
    for (const g of groups) fr = fr.group(g);
    const col = (field) => colours.resolve(body[field], layer);

    if (STATIC_KINDS.includes(kind)) {
      staticOp(ops, fr, kind, body, col, colours, where, fontFamily, labelAlert && body.role === "label");
      continue;
    }
    if (["bands", "ticks", "tick_labels"].includes(kind) && !scale.ok) continue;
    if (kind === "bands") {
      const isLost = lost(states[scaleIn]);
      for (const [v1, v2, token] of scale.regions(states[scaleIn].aux))
        bandOp(ops, fr, scale, body, v1, v2, colours.state(token) + (isLost ? DIM_ALPHA : ""), where);
      continue;
    }
    if (kind === "ticks") {
      const stroke = col("stroke");
      for (const v of scale.marks(body.every)) tickOp(ops, fr, scale, body, v, stroke, where);
      continue;
    }
    if (kind === "tick_labels") {
      const fill = col("fill") || colours.state("ink.primary");
      const font = body.font ?? fontFamily;
      for (const v of scale.marks(body.every)) tickLabelOp(ops, fr, scale, body, v, fill, font, where);
      continue;
    }
    const st = states[body.input ?? scaleIn];
    const band = bandToken(st);
    const vcol = (field) => (body[field] === BAND ? (band ? colours.state(band) : null) : col(field));

    if (kind === "readout") {
      const font = body.font ?? fontFamily;
      if (lost(st)) { textOp(ops, fr, body, FAIL_TEXT, colours.state("state.warning"), font, where); continue; }
      if (st.value === null) continue;
      let fill;
      if (st.annunciate) fill = colours.state("state.warning");
      else if (st.bad) fill = colours.state("state.caution");
      else fill = vcol("fill") || colours.state("ink.primary");
      const [digits, decimals] = maskFormat(body.mask, body.decimals);
      textOp(ops, fr, body, formatNumber(st.value, decimals, digits), fill, font, where);
      continue;
    }
    if (lost(st) || st.value === null || !scale.ok) continue;
    if (kind === "pointer") {
      let fill = vcol("fill"), stroke = vcol("stroke");
      if (st.bad) {
        const caution = colours.state("state.caution");
        fill = fill !== null ? caution : null;
        stroke = stroke !== null ? caution : null;
      }
      pointerOp(ops, fr, scale, body, st.value, fill, stroke, where);
    } else if (kind === "fill_bar") {
      fillBarOp(ops, fr, scale, body, st.value, vcol("fill"), where);
    }
  }
  return { format: DISPLAY_LIST_FORMAT, width: rnd(width), height: rnd(height), ops: ops.ops };
}

// ---------------------------------------------------------------------------
// Art (pyEfis docs/instrument_art_spec.md sections 3 and 4)
// ---------------------------------------------------------------------------

// The art ops, before every other op, each `from: art[i]`. Art binds to
// nothing: no state, no option but the layer's visible_if, no theme.
function artOps(ops, doc, base, colours, switches, fontFamily) {
  const art = doc.art;
  if (!art) return;
  if (hasOwn(art, "visible_if") && switches[art.visible_if] !== true) return;
  const gradients = art.gradients || {};
  art.draw.forEach((el, i) => {
    const [kind, body] = Object.entries(el)[0];
    const col = (field) => artPaint(body[field], gradients, base);
    if (kind === "text" && col("fill") === null) return;
    staticOp(ops, base, kind, body, col, colours, `art[${i}]`, fontFamily, false);
  });
}

// A literal art colour, lower-case; null for anything else, or for red or
// amber (B6 at run time: the validator has already refused them).
function artColour(value) {
  if (!(typeof value === "string" && ART_HEX.test(value))) return null;
  return isRedOrAmber(value.slice(0, 7)) ? null : value.toLowerCase();
}

function artPaint(value, gradients, base) {
  if (typeof value === "string" && value.startsWith(GRADIENT_PREFIX)) {
    const grad = get(gradients, value.slice(GRADIENT_PREFIX.length));
    return grad ? gradientPaint(grad, base) : null;
  }
  return artColour(value);
}

// A gradient paint in span pixels. Without a matrix its points and radius map
// like any other; with one, they stay in gradient space and the matrix
// becomes the span transform times the file's matrix (SVG's order, linear
// entries to 0.00001, translation to 0.01).
function gradientPaint(grad, base) {
  const stops = grad.stops.map(([off, c]) => [off, artColour(c)]);
  if (stops.some(([, c]) => c === null)) return null;
  const out = {};
  const m = grad.matrix;
  if (m === undefined || m === null) {
    if (hasOwn(grad, "linear")) {
      const [x1, y1, x2, y2] = grad.linear;
      out.linear = [...base.pt(x1, y1), ...base.pt(x2, y2)];
    } else {
      const [cx, cy, r] = grad.radial;
      out.radial = [...base.pt(cx, cy), base.len(r)];
    }
  } else {
    const key = hasOwn(grad, "linear") ? "linear" : "radial";
    out[key] = grad[key].map(rnd);
    const [A, B, C, D, E, F] = base.m, [a, b, c, d, e, f] = m;
    out.matrix = [rnd5(A * a + B * b), rnd5(D * a + E * b), rnd5(A * c + B * d), rnd5(D * c + E * d),
      rnd(A * e + B * f + C), rnd(D * e + E * f + F)];
  }
  out.stops = stops;
  return out;
}

// `d` with every point mapped to span pixels, in the same grammar.
function curveD(fr, d) {
  const toks = d.split(" ");
  const out = [];
  for (let i = 0; i < toks.length;) {
    const cmd = toks[i++];
    out.push(cmd);
    for (let k = 0; k < (CURVE_COMMAND_POINTS[cmd] || 0); k++, i += 2) {
      const [x, y] = fr.pt(Number(toks[i]), Number(toks[i + 1]));
      out.push(dNumber(x), dNumber(y));
    }
  }
  return out.join(" ");
}

function staticOp(ops, fr, kind, body, col, colours, where, fontFamily, alert) {
  let fill = col("fill");
  const stroke = col("stroke");
  const rotated = pyMod(fr.rotation, 360) !== 0;
  if (kind === "circle") {
    const c = fr.pt(body.cx, body.cy);
    ops.add("circle", { cx: c[0], cy: c[1], r: fr.len(body.r), fill, ...strokeFields(fr, body, stroke) }, where);
  } else if (kind === "rect" && !rotated) {
    const p = fr.pt(body.x, body.y);
    ops.add("rect", { x: p[0], y: p[1], w: fr.len(body.w), h: fr.len(body.h), rx: body.rx ? fr.len(body.rx) : null,
      fill, ...strokeFields(fr, body, stroke) }, where);
  } else if (kind === "rect") {
    // A rotated rect is a polygon; a rotated corner radius is dropped.
    const { x, y, w, h } = body;
    ops.add("polygon", { points: [fr.pt(x, y), fr.pt(x + w, y), fr.pt(x + w, y + h), fr.pt(x, y + h)],
      fill, ...strokeFields(fr, body, stroke) }, where);
  } else if (kind === "line") {
    const a = fr.pt(body.x1, body.y1), b = fr.pt(body.x2, body.y2);
    ops.add("line", { x1: a[0], y1: a[1], x2: b[0], y2: b[1], ...strokeFields(fr, body, stroke) }, where);
  } else if (kind === "polyline") {
    ops.add("polyline", { points: body.points.map(([x, y]) => fr.pt(x, y)), ...strokeFields(fr, body, stroke) }, where);
  } else if (kind === "polygon") {
    ops.add("polygon", { points: body.points.map(([x, y]) => fr.pt(x, y)), fill, ...strokeFields(fr, body, stroke) }, where);
  } else if (kind === "arc") {
    const c = fr.pt(body.cx, body.cy);
    ops.add("arc", { cx: c[0], cy: c[1], r: fr.len(body.r), start: rnd(body.start + fr.rotation), sweep: rnd(body.sweep),
      ...strokeFields(fr, body, stroke) }, where);
  } else if (kind === "curve") {
    ops.add("curve", { d: curveD(fr, body.d), fill, ...strokeFields(fr, body, stroke),
      cap: body.cap ?? "butt", join: body.join ?? "miter", fill_rule: body.fill_rule ?? "nonzero" }, where);
  } else if (kind === "text") {
    if (fill === null) fill = colours.state("ink.primary");   // a text op always has a fill
    if (alert) fill = colours.state("state.warning");
    textOp(ops, fr, body, body.text, fill, body.font ?? fontFamily, where);
  }
}

function bandOp(ops, fr, scale, body, v1, v2, colour, where) {
  const w = body.width;
  if (scale.kind === "angle") {
    const a1 = scale.angle(v1), a2 = scale.angle(v2);
    const c = fr.pt(scale.cx, scale.cy);
    ops.add("arc", { cx: c[0], cy: c[1], r: fr.len(body.r), start: rnd(a1 + fr.rotation), sweep: rnd(a2 - a1),
      stroke: colour, width: fr.len(w) }, where);
    return;
  }
  const off = body.offset;
  const pts = [scale.at(v1, off - w / 2), scale.at(v2, off - w / 2), scale.at(v2, off + w / 2), scale.at(v1, off + w / 2)];
  ops.add("polygon", { points: pts.map(([x, y]) => fr.pt(x, y)), fill: colour }, where);
}

function tickOp(ops, fr, scale, body, v, stroke, where) {
  const length = body.length;
  let x1, y1, x2, y2;
  if (scale.kind === "angle") {
    const a = scale.angle(v);
    [x1, y1] = polar(scale.cx, scale.cy, body.r, a);
    [x2, y2] = polar(scale.cx, scale.cy, body.r - length, a);
  } else {
    const off = body.offset;
    // Toward the axis: a tick at offset 0 runs to the negative side.
    const sign = off >= 0 ? 1 : -1;
    [x1, y1] = scale.at(v, off);
    [x2, y2] = scale.at(v, off - sign * length);
  }
  const a = fr.pt(x1, y1), b = fr.pt(x2, y2);
  ops.add("line", { x1: a[0], y1: a[1], x2: b[0], y2: b[1], ...strokeFields(fr, body, stroke) }, where);
}

function tickLabelOp(ops, fr, scale, body, v, fill, font, where) {
  const [x, y] = scale.kind === "angle" ? polar(scale.cx, scale.cy, body.r, scale.angle(v)) : scale.at(v, body.offset);
  const size = body.size;
  const p = fr.pt(x, y + LABEL_DROP * size);
  ops.add("text", { x: p[0], y: p[1], text: formatNumber(v, body.decimals ?? 0), font, size: fr.len(size), fill, anchor: "middle" }, where);
}

function pointerOp(ops, fr, scale, body, v, fill, stroke, where) {
  let pts;
  if (scale.kind === "angle") {
    const a = scale.angle(v), px = body.pivot.x, py = body.pivot.y;
    pts = body.shape.map(([x, y]) => { const [rx, ry] = rotatePt(x, y, a); return fr.pt(px + rx, py + ry); });
  } else {
    const [ax, ay] = scale.at(v);
    pts = body.shape.map(([x, y]) => fr.pt(ax + x, ay + y));
  }
  ops.add("polygon", { points: pts, fill, ...strokeFields(fr, body, stroke) }, where);
}

function fillBarOp(ops, fr, scale, body, v, fill, where) {
  const w = body.width, v0 = scale.frm;
  const pts = [scale.at(v0, -w / 2), scale.at(v, -w / 2), scale.at(v, w / 2), scale.at(v0, w / 2)];
  ops.add("polygon", { points: pts.map(([x, y]) => fr.pt(x, y)), fill }, where);
}

// The four preview states of the editor's selector, as evaluate's state for
// one input with the given aux limits: live (a value inside the limits),
// bad, old and failed. `value` is the value shown live.
export const PREVIEW_STATES = ["live", "bad", "old", "failed"];
export function previewState(kind, value, aux) {
  const base = { value, aux: { ...aux }, old: false, bad: false, fail: false, annunciate: false };
  if (kind === "bad") base.bad = true;
  else if (kind === "old") base.old = true;
  else if (kind === "failed") base.fail = true;
  return base;
}

// ---------------------------------------------------------------------------
// Paint: display list -> SVG nodes. A switch over the eight op kinds, no
// logic. B8: every node from createElementNS, every text through textContent.
// ---------------------------------------------------------------------------

const SVG_NS = "http://www.w3.org/2000/svg";
const ANCHOR = { start: "start", middle: "middle", end: "end" };

// SVG wants #rrggbb plus a separate opacity; the display list carries
// #rrggbbaa. A stop's opacity is stop-opacity, not stop-color-opacity.
function colourAttrs(node, attr, colour) {
  node.setAttribute(attr, colour.slice(0, 7));
  const opacity = attr === "stop-color" ? "stop-opacity" : `${attr}-opacity`;
  if (colour.length === 9) node.setAttribute(opacity, String(rnd(parseInt(colour.slice(7), 16) / 255)));
}

// One gradient paint as a <linearGradient> or <radialGradient> in user space
// (span pixels), pad spread and the focal point at the centre, SVG's defaults.
function gradientNode(el, g, id) {
  const linear = hasOwn(g, "linear");
  const node = el(linear ? "linearGradient" : "radialGradient");
  node.setAttribute("id", id);
  node.setAttribute("gradientUnits", "userSpaceOnUse");
  const names = linear ? ["x1", "y1", "x2", "y2"] : ["cx", "cy", "r"];
  names.forEach((k, i) => node.setAttribute(k, String((linear ? g.linear : g.radial)[i])));
  if (g.matrix) node.setAttribute("gradientTransform", `matrix(${g.matrix.join(" ")})`);
  for (const [offset, colour] of g.stops) {
    const stop = el("stop");
    stop.setAttribute("offset", String(offset));
    colourAttrs(stop, "stop-color", colour);
    node.appendChild(stop);
  }
  return node;
}

// Fill or stroke: none, a colour, or a gradient through `defs` (painter state).
function paint(node, attr, colour, defs) {
  if (!colour) { node.setAttribute(attr, "none"); return; }
  if (typeof colour === "string") { colourAttrs(node, attr, colour); return; }
  node.setAttribute(attr, `url(#${defs.add(colour)})`);
}

function stroke(node, op, defs) {
  paint(node, "stroke", op.stroke, defs);
  if (op.stroke) node.setAttribute("stroke-width", String(op.width ?? 1));
  if (op.dash && op.dash.length) node.setAttribute("stroke-dasharray", op.dash.join(" "));
}

const pointsAttr = (pts) => pts.map(([x, y]) => `${x},${y}`).join(" ");

// An arc as a path: degrees clockwise from 12 o'clock, as the display list.
function arcPath(cx, cy, r, start, sweep) {
  if (Math.abs(sweep) >= 360) {
    const [x0, y0] = polar(cx, cy, r, start), [x1, y1] = polar(cx, cy, r, start + 180);
    return `M ${x0} ${y0} A ${r} ${r} 0 1 1 ${x1} ${y1} A ${r} ${r} 0 1 1 ${x0} ${y0}`;
  }
  const [x0, y0] = polar(cx, cy, r, start), [x1, y1] = polar(cx, cy, r, start + sweep);
  const large = Math.abs(sweep) > 180 ? 1 : 0, cwFlag = sweep >= 0 ? 1 : 0;
  return `M ${x0} ${y0} A ${r} ${r} 0 ${large} ${cwFlag} ${x1} ${y1}`;
}

// Gradient ids are unique per page: several painted instruments share one
// document's id space.
let _paintSerial = 0;

// Paint one display list into a new <svg> owned by `document`.
export function paintSvg(list, document) {
  const el = (name) => document.createElementNS(SVG_NS, name);
  const svg = el("svg");
  svg.setAttribute("viewBox", `0 0 ${list.width} ${list.height}`);
  svg.setAttribute("width", String(list.width));
  svg.setAttribute("height", String(list.height));
  // A <defs> only when an op uses a gradient, first so every url() resolves.
  const prefix = `idg${++_paintSerial}-`;
  const defs = {
    node: null, n: 0,
    add(g) {
      if (!this.node) this.node = svg.appendChild(el("defs"));
      const id = `${prefix}${this.n++}`;
      this.node.appendChild(gradientNode(el, g, id));
      return id;
    },
  };
  for (const entry of list.ops) {
    const [kind, op] = Object.entries(entry)[0];
    let node;
    switch (kind) {
      case "circle":
        node = el("circle");
        node.setAttribute("cx", String(op.cx)); node.setAttribute("cy", String(op.cy)); node.setAttribute("r", String(op.r));
        paint(node, "fill", op.fill, defs); stroke(node, op, defs);
        break;
      case "rect":
        node = el("rect");
        for (const k of ["x", "y"]) node.setAttribute(k, String(op[k]));
        node.setAttribute("width", String(op.w)); node.setAttribute("height", String(op.h));
        if (op.rx) node.setAttribute("rx", String(op.rx));
        paint(node, "fill", op.fill, defs); stroke(node, op, defs);
        break;
      case "line":
        node = el("line");
        for (const k of ["x1", "y1", "x2", "y2"]) node.setAttribute(k, String(op[k]));
        stroke(node, op, defs);
        break;
      case "polyline":
        node = el("polyline");
        node.setAttribute("points", pointsAttr(op.points));
        node.setAttribute("fill", "none"); stroke(node, op, defs);
        break;
      case "polygon":
        node = el("polygon");
        node.setAttribute("points", pointsAttr(op.points));
        paint(node, "fill", op.fill, defs); stroke(node, op, defs);
        break;
      case "curve":
        node = el("path");
        node.setAttribute("d", op.d);
        paint(node, "fill", op.fill, defs); stroke(node, op, defs);
        if (op.fill) node.setAttribute("fill-rule", op.fill_rule ?? "nonzero");
        if (op.stroke) {
          node.setAttribute("stroke-linecap", op.cap ?? "butt");
          node.setAttribute("stroke-linejoin", op.join ?? "miter");
          node.setAttribute("stroke-miterlimit", "4");
        }
        break;
      case "arc":
        node = el("path");
        node.setAttribute("d", arcPath(op.cx, op.cy, op.r, op.start, op.sweep));
        node.setAttribute("fill", "none"); stroke(node, op, defs);
        break;
      case "text":
        node = el("text");
        node.setAttribute("x", String(op.x)); node.setAttribute("y", String(op.y));
        node.setAttribute("font-family", op.font);
        node.setAttribute("font-size", String(op.size));
        node.setAttribute("text-anchor", ANCHOR[op.anchor] || "start");
        if (op.weight === "bold") node.setAttribute("font-weight", "bold");
        paint(node, "fill", op.fill, defs);
        node.textContent = op.text;
        break;
      default:
        continue;
    }
    if (op.from) node.setAttribute("data-from", op.from);
    svg.appendChild(node);
  }
  return svg;
}
