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
//   paintSvg           display list -> SVG nodes, a switch over the seven op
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
  B7: new Set(["bad", "fail", "fail_look", "flags", "hide_fail",
    "ignore_quality", "old", "on_bad", "on_never", "on_old", "on_stale",
    "on_valid", "quality", "show_fail", "stale", "suppress_fail", "valid"]),
};

const COMMON_OPTION_NAMES = new Set(["font_family", "font_percent"]);
export const STATIC_KINDS = ["circle", "rect", "line", "polyline", "polygon", "arc", "text"];
export const VALUE_BOUND_KINDS = ["pointer", "fill_bar", "readout"];
const COLOR_FIELDS = ["fill", "stroke"];
const BAND = "band";
const RED_AMBER_TOKENS = new Set(["state.warning", "state.caution"]);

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

// Parse a description: a string or UTF-8 bytes. Returns {doc, refusals}; doc
// is null when the text cannot be read as one plain mapping.
export function parse(input, jsyaml) {
  let bytes = null;
  let text = input;
  if (typeof input !== "string") bytes = input instanceof Uint8Array ? input : new Uint8Array(input);
  else bytes = new TextEncoder().encode(input);
  if (bytes.length > MAX_FILE_BYTES)
    return { doc: null, refusals: [refusal("B5", "", `${bytes.length} bytes, at most ${MAX_FILE_BYTES}`)] };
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
  "exclusiveMaximum", "items", "minItems", "maxItems", "properties", "required",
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
    for (const key of ["anyOf", "oneOf"])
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
    if (hasOwn(node, "pattern") && !regex(node.pattern).test(inst))
      this.fail(out, node, "pattern", path, `${repr(inst)} does not match ${node.pattern}`);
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
    if (hasOwn(node, "items"))
      inst.forEach((item, i) => this.walk(node.items, item, [...path, i], out));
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

function* checkS1(doc) {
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

function* checkB5(doc) {
  let count = 0;
  for (const [path, kind, , , depth] of elementsOf(doc)) {
    count++;
    if (kind === "group" && depth > MAX_GROUP_DEPTH)
      yield refusal("B5", fmtPath(path), `groups nest ${depth} deep, at most ${MAX_GROUP_DEPTH}`);
  }
  if (count > MAX_ELEMENTS) yield refusal("B5", "draw", `${count} elements in all, at most ${MAX_ELEMENTS}`);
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
// docs/instrument_description_spec.md sections 6 and 7. Pure. Every rule of
// the family lives here; the painter below has none.
//
// Where the spec leaves a geometric choice open, the choice made here is the
// one proposed to INS9 (AER-6958); INS9's recorded cases are the arbiter and
// this follows them.
// ---------------------------------------------------------------------------

export const MAX_TICKS = 128;
// The `dim` of a band on fail or old: an alpha suffix. Spec section 6 leaves
// the exact dim to INS9's first cases.
export const DIM_ALPHA = "80";
export const DEFAULT_FONT = "DejaVu Sans Condensed";
// Text has no shared font metrics between Qt and a browser, so placement that
// needs a text's size uses fixed factors of the font size.
export const TEXT_CENTRE = 0.35;      // baseline below a label's centre point
export const BOX_ADVANCE = 0.6;       // per character, for a boxed text's frame
export const BOX_PAD = 0.2;           // each side, x and y
export const BOX_HEIGHT = 1.2;

const round2 = (x) => { const v = Math.round(x * 100) / 100; return v === 0 ? 0 : v; };
const rad = (deg) => (deg * Math.PI) / 180;

// The point at `r` from (cx, cy), `deg` clockwise from 12 o'clock, y down.
const polar = (cx, cy, r, deg) => [cx + r * Math.sin(rad(deg)), cy - r * Math.cos(rad(deg))];

// Python's "%0{w}.{d}f" for a finite number.
function formatFixed(v, decimals, width) {
  let s = Math.abs(v).toFixed(decimals);
  const neg = v < 0 && Number(s) !== 0;
  const pad = width - s.length - (neg ? 1 : 0);
  if (pad > 0) s = "0".repeat(pad) + s;
  return (neg ? "-" : "") + s;
}

// The readout's text: the value_text digit mask (`000` = 089, `000.0` = 089.0).
export function formatMask(value, mask, decimals) {
  const dot = mask.indexOf(".");
  const d = dot >= 0 ? mask.length - dot - 1 : (decimals ?? 0);
  return formatFixed(value, d, mask.length);
}

// A 2D affine transform [a, b, c, d, e, f]: x' = a x + c y + e, y' = b x + d y + f.
const IDENTITY = [1, 0, 0, 1, 0, 0];
const mul = (m, n) => [
  m[0] * n[0] + m[2] * n[1], m[1] * n[0] + m[3] * n[1],
  m[0] * n[2] + m[2] * n[3], m[1] * n[2] + m[3] * n[3],
  m[0] * n[4] + m[2] * n[5] + m[4], m[1] * n[4] + m[3] * n[5] + m[5]];
const apply = (m, x, y) => [m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]];
const translate = (tx, ty) => [1, 0, 0, 1, tx, ty];
// Clockwise on screen (y down), as SVG's rotate().
const rotate = (deg) => { const c = Math.cos(rad(deg)), s = Math.sin(rad(deg)); return [c, s, -s, c, 0, 0]; };
const rotation = (m) => (Math.atan2(m[1], m[0]) * 180) / Math.PI;
const scaleOf = (m) => Math.hypot(m[0], m[1]);

function tokenTable(tokens) {
  if (tokens instanceof Map) return tokens;
  const out = new Map();
  for (const t of tokens || []) {
    if (Array.isArray(t)) out.set(t[0], t[1]);
    else if (isPlainObject(t)) out.set(t.name, t.value);
  }
  return out;
}

// One input's state, with the family's derived flags.
function inputState(state, name) {
  const st = isPlainObject(state) && isPlainObject(state[name]) ? state[name] : {};
  const aux = isPlainObject(st.aux) ? st.aux : {};
  const num = (v) => (typeof v === "number" && Number.isFinite(v) ? v : null);
  const value = num(st.value);
  const failLike = !!st.fail || !!st.old;
  return {
    value, aux: Object.fromEntries(["Min", "Max", "lowWarn", "lowAlarm", "highWarn", "highAlarm"].map((k) => [k, num(aux[k])])),
    fail: failLike, bad: !!st.bad, annunciate: !!st.annunciate,
  };
}

// Evaluate one description. args: {options, state, span: {width, height},
// tokens (name -> value), font}. The description must already be valid.
export function evaluate(desc, args = {}) {
  const tokens = tokenTable(args.tokens);
  const span = args.span || desc.canvas;
  const W = span.width, H = span.height;
  const cw = desc.canvas.width, ch = desc.canvas.height;
  const s = Math.min(W / cw, H / ch);
  const base = mul(translate((W - cw * s) / 2, (H - ch * s) / 2), [s, 0, 0, s, 0, 0]);

  const declared = new Map((desc.options || []).map((o) => [o.name, o]));
  const opts = {};
  for (const o of desc.options || []) opts[o.name] = o.default;
  for (const [k, v] of Object.entries(args.options || {})) if (declared.has(k)) opts[k] = v;
  const font = args.font || DEFAULT_FONT;

  const hex = (v) => {
    if (typeof v !== "string") return null;
    if (HEX6.test(v)) return v.toLowerCase();
    if (tokens.has(v)) { const t = tokens.get(v); return typeof t === "string" ? t.toLowerCase() : null; }
    return null;
  };
  const warning = hex("state.warning"), caution = hex("state.caution"), valid = hex("state.valid");
  const colour = (v) => {
    if (v === undefined || v === null) return null;
    if (declared.has(v) && declared.get(v).kind === "color") return hex(opts[v]);
    return hex(v);
  };

  const scale = desc.scale;
  const inputs = {};
  for (const name of Object.keys(desc.inputs)) inputs[name] = inputState(args.state, name);
  const main = inputs[scale.input];
  const end = (v) => (typeof v === "number" ? v : main.aux[v.slice(4)]);
  const from = end(scale.range.from), to = end(scale.range.to);
  const ranged = from !== null && to !== null && from !== to;
  const lo = Math.min(from, to), hi = Math.max(from, to);
  const frac = (v) => {
    const f = (v - from) / (to - from);
    return scale.clamp ? Math.min(1, Math.max(0, f)) : f;
  };
  const angle = scale.angle ? {
    start: scale.angle.start, sweep: scale.angle.sweep,
    cx: scale.angle.center ? scale.angle.center.x : cw / 2,
    cy: scale.angle.center ? scale.angle.center.y : ch / 2,
  } : null;
  const axis = scale.axis || null;
  const angleOf = (v) => angle.start + frac(v) * angle.sweep;
  const axisPoint = (v, offset = 0) => {
    const f = frac(v);
    const dx = axis.x2 - axis.x1, dy = axis.y2 - axis.y1, len = Math.hypot(dx, dy);
    // Positive offset is to the right of the axis's direction: below a bar
    // drawn left to right.
    return [axis.x1 + f * dx - (dy / len) * offset, axis.y1 + f * dy + (dx / len) * offset];
  };

  const bandColour = (st) => {
    if (st.fail || st.value === null) return null;
    if (st.annunciate) return warning;
    if (st.bad) return caution;
    const v = st.value, a = st.aux;
    if ((a.lowAlarm !== null && v < a.lowAlarm) || (a.highAlarm !== null && v > a.highAlarm)) return warning;
    if ((a.lowWarn !== null && v < a.lowWarn) || (a.highWarn !== null && v > a.highWarn)) return caution;
    return hex("ink.primary");
  };

  const ops = [];
  const P = (m, x, y) => apply(m, x, y).map(round2);
  const L = (m, l) => round2(l * scaleOf(m));
  const push = (kind, body, from_) => {
    const op = {};
    for (const [k, v] of Object.entries(body)) if (v !== null && v !== undefined) op[k] = v;
    op.from = from_;
    ops.push({ [kind]: op });
  };
  const stroked = (m, body) => ({
    stroke: colour(body.stroke), width: body.stroke !== undefined ? L(m, body.width ?? 1) : null,
    dash: Array.isArray(body.dash) ? body.dash.map((d) => L(m, d)) : null,
  });
  const visible = (body) => typeof body.visible_if !== "string" || opts[body.visible_if] === true;

  const textOp = (m, x, y, text, size, fill, anchor, fontName, from_, box) => {
    const [px, py] = P(m, x, y);
    const sz = L(m, size);
    if (box) {
      const w = [...text].length * BOX_ADVANCE * size + 2 * BOX_PAD * size;
      const h = BOX_HEIGHT * size;
      const left = anchor === "middle" ? x - w / 2 : anchor === "end" ? x - w : x;
      const [bx, by] = P(m, left, y - h + BOX_PAD * size);
      push("rect", { x: bx, y: by, w: L(m, w), h: L(m, h), stroke: fill, width: L(m, 1) }, from_);
    }
    push("text", { x: px, y: py, text, font: fontName || font, size: sz, fill, anchor: anchor || "start" }, from_);
  };

  const scaleValues = (every) => {
    if (!ranged || !(every > 0)) return [];
    const eps = 1e-9 * every;
    const out = [];
    for (let k = Math.ceil((lo - eps) / every); k * every <= hi + eps && out.length < MAX_TICKS; k++) out.push(k * every);
    return out;
  };

  const element = (el, m, from_, layer) => {
    const [kind, body] = Object.entries(el)[0];
    if (!visible(body)) return;
    switch (kind) {
      case "circle": {
        const [cx, cy] = P(m, body.cx, body.cy);
        push("circle", { cx, cy, r: L(m, body.r), fill: colour(body.fill), ...stroked(m, body), dash: null }, from_);
        return;
      }
      case "rect": {
        if (Math.abs(rotation(m)) > 1e-9) {
          const pts = [[body.x, body.y], [body.x + body.w, body.y], [body.x + body.w, body.y + body.h], [body.x, body.y + body.h]];
          push("polygon", { points: pts.map(([x, y]) => P(m, x, y)), fill: colour(body.fill), ...stroked(m, body), dash: null }, from_);
          return;
        }
        const [x, y] = P(m, body.x, body.y);
        push("rect", { x, y, w: L(m, body.w), h: L(m, body.h), rx: body.rx !== undefined ? L(m, body.rx) : null, fill: colour(body.fill), ...stroked(m, body), dash: null }, from_);
        return;
      }
      case "line": {
        const [x1, y1] = P(m, body.x1, body.y1), [x2, y2] = P(m, body.x2, body.y2);
        push("line", { x1, y1, x2, y2, ...stroked(m, body) }, from_);
        return;
      }
      case "polyline":
        push("polyline", { points: body.points.map(([x, y]) => P(m, x, y)), ...stroked(m, body) }, from_);
        return;
      case "polygon":
        push("polygon", { points: body.points.map(([x, y]) => P(m, x, y)), fill: colour(body.fill), ...stroked(m, body), dash: null }, from_);
        return;
      case "arc": {
        const [cx, cy] = P(m, body.cx, body.cy);
        push("arc", { cx, cy, r: L(m, body.r), start: round2(body.start + rotation(m)), sweep: round2(body.sweep), ...stroked(m, body) }, from_);
        return;
      }
      case "text": {
        let fill = colour(body.fill) || hex("ink.primary");
        if (body.role === "label" && main.annunciate && !main.fail) fill = warning;
        textOp(m, body.x, body.y, body.text, body.size, fill, body.anchor, body.font, from_, body.box === true);
        return;
      }
      case "group": {
        let g = m;
        if (body.translate) g = mul(g, translate(body.translate[0], body.translate[1]));
        if (body.rotate) g = mul(g, rotate(body.rotate));
        body.draw.forEach((child, i) => element(child, g, `${from_}.draw[${i}]`, layer));
        return;
      }
      case "bands": {
        if (!ranged) return;
        const a = main.aux;
        const regions = [];
        if (a.lowAlarm !== null) regions.push([lo, a.lowAlarm, warning]);
        if (a.lowWarn !== null) regions.push([a.lowAlarm ?? lo, a.lowWarn, caution]);
        if (a.lowWarn !== null || a.highWarn !== null) regions.push([a.lowWarn ?? lo, a.highWarn ?? hi, valid]);
        if (a.highWarn !== null) regions.push([a.highWarn, a.highAlarm ?? hi, caution]);
        if (a.highAlarm !== null) regions.push([a.highAlarm, hi, warning]);
        for (const [r0, r1, c] of regions) {
          const v0 = Math.max(lo, Math.min(hi, r0)), v1 = Math.max(lo, Math.min(hi, r1));
          if (!(v1 > v0) || !c) continue;
          const stroke = main.fail ? c + DIM_ALPHA : c;
          if (angle) {
            const a0 = angleOf(v0), a1 = angleOf(v1);
            const [cx, cy] = P(m, angle.cx, angle.cy);
            push("arc", { cx, cy, r: L(m, body.r), start: round2(Math.min(a0, a1) + rotation(m)), sweep: round2(Math.abs(a1 - a0)), stroke, width: L(m, body.width) }, from_);
          } else {
            const [x1, y1] = axisPoint(v0, body.offset), [x2, y2] = axisPoint(v1, body.offset);
            const [px1, py1] = P(m, x1, y1), [px2, py2] = P(m, x2, y2);
            push("line", { x1: px1, y1: py1, x2: px2, y2: py2, stroke, width: L(m, body.width) }, from_);
          }
        }
        return;
      }
      case "ticks": {
        const stroke = colour(body.stroke);
        for (const v of scaleValues(body.every)) {
          let p0, p1;
          if (angle) {
            const deg = angleOf(v);
            p0 = polar(angle.cx, angle.cy, body.r, deg);
            p1 = polar(angle.cx, angle.cy, body.r - body.length, deg);
          } else {
            const away = body.offset < 0 ? -1 : 1;
            p0 = axisPoint(v, body.offset);
            p1 = axisPoint(v, body.offset + away * body.length);
          }
          const [x1, y1] = P(m, ...p0), [x2, y2] = P(m, ...p1);
          push("line", { x1, y1, x2, y2, stroke, width: L(m, body.width ?? 1) }, from_);
        }
        return;
      }
      case "tick_labels": {
        const fill = colour(body.fill) || hex("ink.primary");
        for (const v of scaleValues(body.every)) {
          const [x, y] = angle ? polar(angle.cx, angle.cy, body.r, angleOf(v)) : axisPoint(v, body.offset);
          textOp(m, x, y + TEXT_CENTRE * body.size, formatFixed(v, body.decimals ?? 0, 0), body.size, fill, "middle", body.font, from_, false);
        }
        return;
      }
      case "pointer": {
        const st = inputs[body.input || scale.input];
        if (st.fail || st.value === null || !ranged) return;
        let fill = body.fill === BAND ? bandColour(st) : colour(body.fill);
        let stroke = body.stroke === BAND ? bandColour(st) : colour(body.stroke);
        if (st.bad) { if (fill) fill = caution; if (stroke) stroke = caution; }
        let pm;
        if (angle) pm = mul(m, mul(translate(body.pivot.x, body.pivot.y), rotate(angleOf(st.value))));
        else { const [x, y] = axisPoint(st.value); pm = mul(m, translate(x, y)); }
        push("polygon", { points: body.shape.map(([x, y]) => P(pm, x, y)), fill, stroke, width: stroke ? L(m, body.width ?? 1) : null }, from_);
        return;
      }
      case "fill_bar": {
        const st = inputs[body.input || scale.input];
        if (st.fail || st.value === null || !ranged || !axis) return;
        let fill = body.fill === BAND ? bandColour(st) : colour(body.fill);
        if (st.bad && fill) fill = caution;
        const half = body.width / 2;
        const corners = [axisPoint(from, -half), axisPoint(st.value, -half), axisPoint(st.value, half), axisPoint(from, half)];
        if (axis.y1 === axis.y2 || axis.x1 === axis.x2) {
          const xs = corners.map((c) => c[0]), ys = corners.map((c) => c[1]);
          const [x, y] = P(m, Math.min(...xs), Math.min(...ys));
          push("rect", { x, y, w: L(m, Math.max(...xs) - Math.min(...xs)), h: L(m, Math.max(...ys) - Math.min(...ys)), fill }, from_);
        } else {
          push("polygon", { points: corners.map(([x, y]) => P(m, x, y)), fill }, from_);
        }
        return;
      }
      case "readout": {
        const st = inputs[body.input || scale.input];
        let text, fill;
        if (st.fail || st.value === null) { text = "XXX"; fill = warning; }
        else {
          text = formatMask(st.value, body.mask, body.decimals);
          fill = body.fill === BAND ? bandColour(st) : (colour(body.fill) || hex("ink.primary"));
          if (st.bad) fill = caution;
          if (st.annunciate) fill = warning;
        }
        textOp(m, body.x, body.y, text, body.size, fill, body.anchor, body.font, from_, false);
        return;
      }
      default:
        return;
    }
  };

  desc.draw.forEach((el, i) => element(el, base, `draw[${i}]`, "draw"));
  if (main.fail && Array.isArray(desc.on_fail))
    desc.on_fail.forEach((el, i) => element(el, base, `on_fail[${i}]`, "on_fail"));

  return { format: DISPLAY_LIST_FORMAT, width: W, height: H, ops };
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
// Paint: display list -> SVG nodes. A switch over the seven op kinds, no
// logic. B8: every node from createElementNS, every text through textContent.
// ---------------------------------------------------------------------------

const SVG_NS = "http://www.w3.org/2000/svg";
const ANCHOR = { start: "start", middle: "middle", end: "end" };

// SVG wants #rrggbb plus a separate opacity; the display list carries #rrggbbaa.
function paint(node, attr, colour) {
  if (!colour) { node.setAttribute(attr, "none"); return; }
  node.setAttribute(attr, colour.slice(0, 7));
  if (colour.length === 9) node.setAttribute(`${attr}-opacity`, String(round2(parseInt(colour.slice(7), 16) / 255)));
}

function stroke(node, op) {
  paint(node, "stroke", op.stroke);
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

// Paint one display list into a new <svg> owned by `document`.
export function paintSvg(list, document) {
  const el = (name) => document.createElementNS(SVG_NS, name);
  const svg = el("svg");
  svg.setAttribute("viewBox", `0 0 ${list.width} ${list.height}`);
  svg.setAttribute("width", String(list.width));
  svg.setAttribute("height", String(list.height));
  for (const entry of list.ops) {
    const [kind, op] = Object.entries(entry)[0];
    let node;
    switch (kind) {
      case "circle":
        node = el("circle");
        node.setAttribute("cx", String(op.cx)); node.setAttribute("cy", String(op.cy)); node.setAttribute("r", String(op.r));
        paint(node, "fill", op.fill); stroke(node, op);
        break;
      case "rect":
        node = el("rect");
        for (const k of ["x", "y"]) node.setAttribute(k, String(op[k]));
        node.setAttribute("width", String(op.w)); node.setAttribute("height", String(op.h));
        if (op.rx) node.setAttribute("rx", String(op.rx));
        paint(node, "fill", op.fill); stroke(node, op);
        break;
      case "line":
        node = el("line");
        for (const k of ["x1", "y1", "x2", "y2"]) node.setAttribute(k, String(op[k]));
        stroke(node, op);
        break;
      case "polyline":
        node = el("polyline");
        node.setAttribute("points", pointsAttr(op.points));
        node.setAttribute("fill", "none"); stroke(node, op);
        break;
      case "polygon":
        node = el("polygon");
        node.setAttribute("points", pointsAttr(op.points));
        paint(node, "fill", op.fill); stroke(node, op);
        break;
      case "arc":
        node = el("path");
        node.setAttribute("d", arcPath(op.cx, op.cy, op.r, op.start, op.sweep));
        node.setAttribute("fill", "none"); stroke(node, op);
        break;
      case "text":
        node = el("text");
        node.setAttribute("x", String(op.x)); node.setAttribute("y", String(op.y));
        node.setAttribute("font-family", op.font);
        node.setAttribute("font-size", String(op.size));
        node.setAttribute("text-anchor", ANCHOR[op.anchor] || "start");
        paint(node, "fill", op.fill);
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
