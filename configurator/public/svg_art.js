// SPDX-License-Identifier: GPL-3.0-or-later
// The SVG converter for instrument art (INS15): an SVG face, uploaded in the
// Panel Editor, becomes the `art` block of a makerplane.instrument/1
// description. pyEfis owns the contract, docs/instrument_art_spec.md: section
// 2 is the subset this file accepts, section 3 the `art` it writes, section 9
// why there is one converter and it is this one (Architecture, AER-8343).
//
//   convertSvg   SVG text or bytes -> {ok, refusals, canvas, art, report}.
//                Refuse, never warn-and-apply: what the builder previews is
//                what they drew, or the upload is refused naming the rule and
//                the element that stopped it. Pure: no DOM but the parsed
//                document, no network, no clock.
//   artYaml,     the art block as YAML, and a description's text with that
//   withArt      block put in place of its old one.
//
// No SVG is stored or served: only the converted `art` leaves this module.
// The raw text is checked for a DOCTYPE internal subset or an ENTITY before
// any XML parser sees it, because a browser's parser expands internal
// entities while parsing. The parser is passed in (DOMParser in the browser,
// @xmldom/xmldom in node), so the module runs in both.
//
// The behaviour follows the INS12 prototype (pyEfis branch
// aer-8331/ins12-prototype-pd, ins12_prototype/svg2art.py, GPL-2.0-or-later),
// which measured the five faces of the spec's section 1; this file is
// GPL-3.0-or-later as instrument_draw.js beside it is. Its test is the corpus
// in test/svg_art/ (manifest.json): every subset row, every refusal, and the
// two public-domain measured faces.

import { RULES as DESCRIPTION_RULES, isRedOrAmber, rnd, rnd5, parse as parseDescription } from "./instrument_draw.js";

export const CONVERTER = "makerplane.svg_art/1";

// The rules a refusal names. The SVG rules apply to the SVG input only; the B
// rules are the description's own (spec section 4).
export const RULES = {
  SVG1: "the subset: an element, attribute or CSS feature outside it",
  SVG2: "compositing the painters do not share: an effect that needs an offscreen layer",
  SVG3: "text the format cannot hold: it would not become a text element faithfully",
  SVG4: "paint outside the gradient subset",
  B1: DESCRIPTION_RULES.B1,
  B2: DESCRIPTION_RULES.B2,
  B4: DESCRIPTION_RULES.B4,
  B5: DESCRIPTION_RULES.B5,
  B6: DESCRIPTION_RULES.B6,
  B8: DESCRIPTION_RULES.B8,
};
const RULE_ORDER = Object.keys(RULES);

// Every check, by id, with the rule it refuses under. `opts.skip` turns
// checks off one at a time: the corpus test proves each refusal case fails
// without its check (a case that passed anyway would test nothing).
export const CHECKS = {
  "source-size": "B5",       // a source file over 2 MiB
  "entity": "B5",            // a DOCTYPE internal subset, any ENTITY
  "xml": "SVG1",             // not UTF-8, not well-formed, root not <svg>
  "element": "SVG1",         // an SVG element outside the subset, <style>
  "attribute": "SVG1",       // an attribute outside the subset, `class`
  "property": "SVG1",        // a CSS property or value outside the subset
  "colour": "SVG1",          // hsl(), a system colour, any other colour form
  "canvas": "SVG1",          // no usable size, percentages, preserveAspectRatio
  "geometry": "SVG1",        // path data, points or a number that does not read
  "reference": "SVG1",       // a #id that names nothing usable, or a cycle
  "canvas-size": "B5",       // a canvas side over 2000
  "limits": "B5",            // art elements, points, gradients, stops, range
  "script": "B2",            // <script>, on* attributes, <a>
  "animation": "B1",         // <animate>, <animateTransform>, <animateMotion>, <set>
  "external": "B4",          // <image>, <foreignObject>, fonts, a reference outside the file
  "group-opacity": "SVG2",   // opacity below 1 on a group, a use or the root
  "effect": "SVG2",          // a filter, mask, clipPath, pattern, marker or symbol used
  "stroke-scale": "SVG2",    // a stroke under a scale more than 10 percent anisotropic
  "text-transform": "SVG3",  // rotated, skewed or mirrored text
  "text-position": "SVG3",   // per-glyph x/y, rotate, textLength, textPath, a run with no position
  "text-font": "SVG3",       // a font-family list with no known entry
  "text-style": "SVG3",      // italic, spacing, a stroke or a gradient on text
  "text-length": "SVG3",     // a run of more than 32 characters
  "text-markup": "B8",       // <, >, & or a control character in text
  "gradient": "SVG4",        // spreadMethod, objectBoundingBox, a moved focal point
  "red-amber": "B6",         // red or amber in any colour or gradient stop
};

export const MAX_SVG_BYTES = 2 * 1024 * 1024;
export const MAX_CANVAS = 2000;
export const MAX_ART_ELEMENTS = 1024;
export const MAX_GRADIENTS = 32;
export const MAX_STOPS = 16;
export const MAX_TEXT = 32;
export const MAX_CURVE_POINTS = 4096;
export const MAX_FILE_CURVE_POINTS = 16384;
const MAX_NUMBER = 10000;           // the description's `number`
const MAX_D_NUMBER = 99999.99;      // a number in a curve's `d`
const MAX_STROKE = 100;             // `stroke_width`, also a rect's rx
const MAX_FONT_SIZE = 500;
const MAX_DASHES = 8;
// The walk visits at most this many elements, `use` expansion included, and
// follows `use` this deep: a file of nested uses cannot make the walk
// unbounded (B5).
const MAX_VISITS = 100000;
const MAX_USE_DEPTH = 16;
// A stroke's scale may differ between axes by this much (spec section 2).
const STROKE_ANISOTROPY = 1.10;

// The reminder of section 6: art cannot move, so a needle, a limit arc or a
// printed value in it would lie. The report always carries it.
export const REMINDER = "Delete from the face any needle or pointer, any painted limit arc or "
  + "radial, and any value the face prints (a drum, a counter, a flag). Art never moves: "
  + "left in, a needle is the only needle on a failed gauge. The live pointer, bands and "
  + "readout come from the description.";

// The shipped fonts (the description schema's `font` enum) and the mapping of
// section 2. null = the instrument's own font_family (no `font` field).
export const SHIPPED_FONTS = ["DejaVu Sans Condensed", "DejaVu Sans", "DejaVu Sans Mono",
  "B612", "Inter", "Roboto", "Open Sans"];
export const FONT_MAP = new Map([
  ...SHIPPED_FONTS.map((f) => [f.toLowerCase(), f]),
  ["bitstream vera sans", "DejaVu Sans"],
  ["bitstream vera sans mono", "DejaVu Sans Mono"],
  ...["sans-serif", "sans", "arial", "helvetica", "liberation sans", "nimbus sans l",
    "freesans", "ubuntu"].map((f) => [f, null]),
]);

const SVG_NS = "http://www.w3.org/2000/svg";
const XLINK_NS = "http://www.w3.org/1999/xlink";

// Elements, by what the walk does with them.
const CONTAINERS = new Set(["svg", "g"]);
const SHAPES = new Set(["path", "rect", "circle", "ellipse", "line", "polyline", "polygon"]);
const DRAWN = new Set([...SHAPES, "text", "use"]);
const PAINT_SERVERS = new Set(["linearGradient", "radialGradient"]);
const IGNORED = new Set(["title", "desc", "metadata"]);
// Defined and unused, ignored; used, refused under SVG2.
const EFFECTS = new Set(["filter", "mask", "clipPath", "pattern", "marker", "symbol"]);
const REFUSED_ELEMENTS = new Map([
  ["script", "script"], ["a", "script"],
  ["animate", "animation"], ["animateTransform", "animation"], ["animateMotion", "animation"],
  ["animateColor", "animation"], ["set", "animation"],
  ["image", "external"], ["foreignObject", "external"], ["font", "external"],
  ["font-face", "external"], ["font-face-src", "external"], ["font-face-uri", "external"],
]);
const KNOWN = new Set([...CONTAINERS, ...DRAWN, ...PAINT_SERVERS, ...IGNORED, ...EFFECTS,
  "defs", "stop", "tspan"]);

// Attributes each element may carry, besides presentation attributes, `id`
// and `style`. Attributes in other namespaces (Inkscape's, RDF's, xml:space)
// are ignored; `xlink:href` is read as `href`.
const ELEMENT_ATTRS = {
  svg: ["width", "height", "viewBox", "preserveAspectRatio", "version", "baseProfile", "x", "y",
    "zoomAndPan", "contentScriptType", "contentStyleType", "transform"],
  g: ["transform"], defs: ["transform"],
  path: ["d", "transform"],
  rect: ["x", "y", "width", "height", "rx", "ry", "transform"],
  circle: ["cx", "cy", "r", "transform"],
  ellipse: ["cx", "cy", "rx", "ry", "transform"],
  line: ["x1", "y1", "x2", "y2", "transform"],
  polyline: ["points", "transform"], polygon: ["points", "transform"],
  text: ["x", "y", "dx", "dy", "transform", "rotate", "textLength", "lengthAdjust"],
  tspan: ["x", "y", "dx", "dy", "rotate", "textLength", "lengthAdjust"],
  use: ["x", "y", "width", "height", "href", "transform"],
  linearGradient: ["x1", "y1", "x2", "y2", "gradientUnits", "gradientTransform", "spreadMethod", "href"],
  radialGradient: ["cx", "cy", "r", "fx", "fy", "fr", "gradientUnits", "gradientTransform", "spreadMethod", "href"],
  stop: ["offset"],
};

// Properties of the subset (section 2's presentation row), and which inherit.
const INHERITED = new Set(["fill", "stroke", "stroke-width", "fill-opacity", "stroke-opacity",
  "fill-rule", "stroke-linecap", "stroke-linejoin", "stroke-dasharray", "stroke-dashoffset",
  "stroke-miterlimit", "font-family", "font-size", "font-weight", "font-style", "font-variant",
  "font-stretch", "letter-spacing", "word-spacing", "text-anchor", "visibility", "color",
  "marker", "marker-start", "marker-mid", "marker-end", "writing-mode", "direction",
  "text-decoration", "dominant-baseline", "alignment-baseline", "baseline-shift"]);
const SUBSET_PROPS = new Set(["fill", "stroke", "stroke-width", "fill-opacity", "stroke-opacity",
  "opacity", "fill-rule", "stroke-linecap", "stroke-linejoin", "stroke-dasharray", "font-family",
  "font-size", "font-weight", "text-anchor", "display", "visibility", "color",
  "stop-color", "stop-opacity", "transform"]);
// Properties outside the table that the subset reads only at a value with no
// effect: any other value is refused where it would draw differently.
// Inkscape writes most of these on every element, at these values.
const DEFAULT_ONLY = {
  "stroke-miterlimit": null,            // checked where a miter join meets a corner
  "stroke-dashoffset": null,            // checked where a dash is drawn
  "font-style": ["normal"],
  "font-variant": ["normal"],
  "font-stretch": ["normal"],
  "letter-spacing": ["normal", "0", "0px"],
  "word-spacing": ["normal", "0", "0px"],
  "writing-mode": ["lr-tb", "lr", "horizontal-tb"],
  "direction": ["ltr"],
  "text-decoration": ["none"],
  "dominant-baseline": ["auto"],
  "alignment-baseline": ["auto", "baseline"],
  "baseline-shift": ["baseline", "0", "0px"],
  "marker": ["none"], "marker-start": ["none"], "marker-mid": ["none"], "marker-end": ["none"],
  "filter": ["none"], "mask": ["none"], "clip-path": ["none"],
};
// Properties outside the table read at their default only, wherever they sit:
// any other value draws differently on some element below.
const DECLARED_DEFAULT = {
  "paint-order": [["normal"], "property"],
  "vector-effect": [["none"], "property"],
  "mix-blend-mode": [["normal"], "effect"],
  "isolation": [["auto"], "effect"],
};
// Properties with no effect on what this subset draws, whatever their value:
// rendering hints, Inkscape's line-height and text-align (its tspans carry
// their own positions), clipping of a viewport the art does not have.
const NO_EFFECT = new Set(["overflow", "enable-background", "color-interpolation",
  "color-interpolation-filters", "color-rendering", "shape-rendering", "text-rendering",
  "image-rendering", "line-height", "text-align", "solid-color", "solid-opacity",
  "clip-rule", "flood-color", "flood-opacity", "lighting-color", "font-variant-ligatures",
  "font-variant-caps", "font-variant-numeric", "font-variant-east-asian",
  "font-feature-settings", "text-indent", "text-transform", "block-progression",
  "inline-size", "white-space", "shape-padding", "shape-margin", "font-kerning"]);
const EFFECT_PROPS = ["filter", "mask", "clip-path"];
const MARKER_PROPS = ["marker", "marker-start", "marker-mid", "marker-end"];

const CAPS = new Set(["butt", "round", "square"]);
const JOINS = new Set(["miter", "round", "bevel"]);
const ANCHORS = new Set(["start", "middle", "end"]);

// The CSS named colours (CSS Color 4 section 6.1), which SVG reads.
const NAMED = new Map(("aliceblue f0f8ff antiquewhite faebd7 aqua 00ffff aquamarine 7fffd4 azure f0ffff "
  + "beige f5f5dc bisque ffe4c4 black 000000 blanchedalmond ffebcd blue 0000ff blueviolet 8a2be2 "
  + "brown a52a2a burlywood deb887 cadetblue 5f9ea0 chartreuse 7fff00 chocolate d2691e coral ff7f50 "
  + "cornflowerblue 6495ed cornsilk fff8dc crimson dc143c cyan 00ffff darkblue 00008b darkcyan 008b8b "
  + "darkgoldenrod b8860b darkgray a9a9a9 darkgreen 006400 darkgrey a9a9a9 darkkhaki bdb76b "
  + "darkmagenta 8b008b darkolivegreen 556b2f darkorange ff8c00 darkorchid 9932cc darkred 8b0000 "
  + "darksalmon e9967a darkseagreen 8fbc8f darkslateblue 483d8b darkslategray 2f4f4f "
  + "darkslategrey 2f4f4f darkturquoise 00ced1 darkviolet 9400d3 deeppink ff1493 deepskyblue 00bfff "
  + "dimgray 696969 dimgrey 696969 dodgerblue 1e90ff firebrick b22222 floralwhite fffaf0 "
  + "forestgreen 228b22 fuchsia ff00ff gainsboro dcdcdc ghostwhite f8f8ff gold ffd700 "
  + "goldenrod daa520 gray 808080 green 008000 greenyellow adff2f grey 808080 honeydew f0fff0 "
  + "hotpink ff69b4 indianred cd5c5c indigo 4b0082 ivory fffff0 khaki f0e68c lavender e6e6fa "
  + "lavenderblush fff0f5 lawngreen 7cfc00 lemonchiffon fffacd lightblue add8e6 lightcoral f08080 "
  + "lightcyan e0ffff lightgoldenrodyellow fafad2 lightgray d3d3d3 lightgreen 90ee90 lightgrey d3d3d3 "
  + "lightpink ffb6c1 lightsalmon ffa07a lightseagreen 20b2aa lightskyblue 87cefa "
  + "lightslategray 778899 lightslategrey 778899 lightsteelblue b0c4de lightyellow ffffe0 lime 00ff00 "
  + "limegreen 32cd32 linen faf0e6 magenta ff00ff maroon 800000 mediumaquamarine 66cdaa "
  + "mediumblue 0000cd mediumorchid ba55d3 mediumpurple 9370db mediumseagreen 3cb371 "
  + "mediumslateblue 7b68ee mediumspringgreen 00fa9a mediumturquoise 48d1cc mediumvioletred c71585 "
  + "midnightblue 191970 mintcream f5fffa mistyrose ffe4e1 moccasin ffe4b5 navajowhite ffdead "
  + "navy 000080 oldlace fdf5e6 olive 808000 olivedrab 6b8e23 orange ffa500 orangered ff4500 "
  + "orchid da70d6 palegoldenrod eee8aa palegreen 98fb98 paleturquoise afeeee palevioletred db7093 "
  + "papayawhip ffefd5 peachpuff ffdab9 peru cd853f pink ffc0cb plum dda0dd powderblue b0e0e6 "
  + "purple 800080 rebeccapurple 663399 red ff0000 rosybrown bc8f8f royalblue 4169e1 "
  + "saddlebrown 8b4513 salmon fa8072 sandybrown f4a460 seagreen 2e8b57 seashell fff5ee "
  + "sienna a0522d silver c0c0c0 skyblue 87ceeb slateblue 6a5acd slategray 708090 slategrey 708090 "
  + "snow fffafa springgreen 00ff7f steelblue 4682b4 tan d2b48c teal 008080 thistle d8bfd8 "
  + "tomato ff6347 turquoise 40e0d0 violet ee82ee wheat f5deb3 white ffffff whitesmoke f5f5f5 "
  + "yellow ffff00 yellowgreen 9acd32").split(" ").reduce((out, v, i, a) => {
  if (i % 2 === 0) out.push([v, `#${a[i + 1]}`]);
  return out;
}, []));

const NUM = "[+-]?(?:\\d+\\.?\\d*|\\.\\d+)(?:[eE][+-]?\\d+)?";
const RE_NUM = new RegExp(`^${NUM}$`);
const RE_LENGTH = new RegExp(`^(${NUM})(px|pt|pc|mm|cm|in|em|ex|%)?$`);
const UNIT_PX = { "": 1, px: 1, pt: 4 / 3, pc: 16, mm: 96 / 25.4, cm: 96 / 2.54, in: 96 };

class Refused extends Error {
  constructor(check, message) { super(message); this.check = check; }
}

// --------------------------------------------------------------------------
// Affine matrices in SVG's order [a, b, c, d, e, f]: x' = a x + c y + e,
// y' = b x + d y + f.
// --------------------------------------------------------------------------

const IDENTITY = [1, 0, 0, 1, 0, 0];

// m then n? No: m * n, so n applies first.
function mul(m, n) {
  return [m[0] * n[0] + m[2] * n[1], m[1] * n[0] + m[3] * n[1],
    m[0] * n[2] + m[2] * n[3], m[1] * n[2] + m[3] * n[3],
    m[0] * n[4] + m[2] * n[5] + m[4], m[1] * n[4] + m[3] * n[5] + m[5]];
}
const apply = (m, x, y) => [m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]];
const det = (m) => m[0] * m[3] - m[1] * m[2];
// A gradient's matrix as the format writes it: linear entries to 0.00001,
// the translation to 0.01 (spec section 4).
const matrixOut = (m) => [...m.slice(0, 4).map(rnd5), ...m.slice(4).map(rnd)];
const meanScale = (m) => Math.sqrt(Math.abs(det(m)));

// The two singular values of the linear part, largest first.
function singular(m) {
  const [a, b, c, d] = m;
  const p = a * a + b * b, q = c * c + d * d, r = a * c + b * d;
  const mid = (p + q) / 2, dev = Math.sqrt(((p - q) / 2) ** 2 + r * r);
  return [Math.sqrt(mid + dev), Math.sqrt(Math.max(0, mid - dev))];
}

// Rotation, uniform scale, reflection and translation only: a circle stays a
// circle. `tol` is relative to the scale.
function isSimilarity(m, tol = 1e-6) {
  const [s1, s2] = singular(m);
  return s1 > 0 && (s1 - s2) <= tol * s1;
}

// A uniform scale and translation, possibly mirrored along an axis: a rect
// stays an upright rect.
function isAxisAligned(m, tol = 1e-6) {
  const s = Math.max(Math.abs(m[0]), Math.abs(m[3]));
  return s > 0 && Math.abs(m[1]) <= tol * s && Math.abs(m[2]) <= tol * s
    && Math.abs(Math.abs(m[0]) - Math.abs(m[3])) <= tol * s;
}

// A transform list: matrix, translate, scale, rotate, skewX, skewY.
export function parseTransform(text) {
  let m = IDENTITY;
  const re = new RegExp(`\\s*,?\\s*([a-zA-Z]+)\\s*\\(([^)]*)\\)`, "y");
  let s = (text || "").trim();
  let pos = 0;
  while (pos < s.length) {
    re.lastIndex = pos;
    const hit = re.exec(s);
    if (!hit) throw new Refused("geometry", `transform ${JSON.stringify(text)} does not read`);
    pos = re.lastIndex;
    while (pos < s.length && /[\s,]/.test(s[pos])) pos++;
    const args = numberList(hit[2]);
    if (args === null) throw new Refused("geometry", `transform ${JSON.stringify(text)} does not read`);
    const n = args.length, name = hit[1];
    const bad = () => new Refused("geometry", `${name}() with ${n} arguments`);
    let t;
    if (name === "matrix") { if (n !== 6) throw bad(); t = args; }
    else if (name === "translate") { if (n < 1 || n > 2) throw bad(); t = [1, 0, 0, 1, args[0], args[1] ?? 0]; }
    else if (name === "scale") { if (n < 1 || n > 2) throw bad(); t = [args[0], 0, 0, args[1] ?? args[0], 0, 0]; }
    else if (name === "rotate") {
      if (n !== 1 && n !== 3) throw bad();
      const r = (args[0] * Math.PI) / 180, co = Math.cos(r), si = Math.sin(r);
      t = [co, si, -si, co, 0, 0];
      if (n === 3) t = mul(mul([1, 0, 0, 1, args[1], args[2]], t), [1, 0, 0, 1, -args[1], -args[2]]);
    } else if (name === "skewX") { if (n !== 1) throw bad(); t = [1, 0, Math.tan((args[0] * Math.PI) / 180), 1, 0, 0]; }
    else if (name === "skewY") { if (n !== 1) throw bad(); t = [1, Math.tan((args[0] * Math.PI) / 180), 0, 1, 0, 0]; }
    else throw new Refused("geometry", `transform ${name}() is not an SVG transform`);
    m = mul(m, t);
  }
  return m;
}

// "1, 2 3" -> [1, 2, 3]; null when something else is in the list.
function numberList(text) {
  const s = (text || "").trim();
  if (!s) return [];
  const re = new RegExp(`(${NUM})\\s*,?\\s*`, "y");
  const out = [];
  let pos = 0;
  while (pos < s.length) {
    re.lastIndex = pos;
    const hit = re.exec(s);
    if (!hit) return null;
    out.push(Number(hit[1]));
    pos = re.lastIndex;
  }
  return out;
}

// --------------------------------------------------------------------------
// Path data: every command, relative or absolute, to absolute M, L, C, Q and
// Z. Arcs become cubic segments of at most 90 degrees.
// --------------------------------------------------------------------------

// A token is a command when it is one letter: 1e1 is a number.
const isCommand = (t) => /^[A-Za-z]$/.test(t);

function pathTokens(d) {
  const out = [];
  const re = new RegExp(`\\s*,?\\s*(?:([MmLlHhVvCcSsQqTtAaZz])|(${NUM}))`, "y");
  let pos = 0;
  const s = d.trimEnd();
  while (pos < s.length) {
    re.lastIndex = pos;
    const hit = re.exec(s);
    if (!hit) throw new Refused("geometry", `path data does not read at ${JSON.stringify(s.slice(pos, pos + 12))}`);
    out.push(hit[1] ? hit[1] : hit[2]);
    pos = re.lastIndex;
  }
  return out;
}

// An arc's two flags may be packed with what follows ("a1 1 0 011 1").
function takeFlag(toks, i) {
  const t = toks[i];
  if (t === undefined || isCommand(t)) return null;
  if (t[0] === "0" || t[0] === "1") {
    if (t.length > 1) toks.splice(i, 1, t[0], t.slice(1));
    return Number(toks[i]);
  }
  return null;
}

export function parsePath(d) {
  const toks = pathTokens(d || "");
  const segs = [];
  let i = 0, cmd = null, cx = 0, cy = 0, sx = 0, sy = 0, lastC = null, lastQ = null;
  const num = () => {
    const t = toks[i];
    if (t === undefined || isCommand(t)) throw new Refused("geometry", "path data: a command is missing a number");
    i++;
    return Number(t);
  };
  while (i < toks.length) {
    if (isCommand(toks[i])) cmd = toks[i++];
    else if (cmd === null) throw new Refused("geometry", "path data must start with a moveto");
    else if (cmd === "Z" || cmd === "z") throw new Refused("geometry", "path data: a number after closepath");
    if (segs.length === 0 && cmd !== "M" && cmd !== "m") throw new Refused("geometry", "path data must start with a moveto");
    const C = cmd.toUpperCase(), rel = cmd !== C;
    const ox = rel ? cx : 0, oy = rel ? cy : 0;
    if (C === "Z") {
      segs.push(["Z"]); cx = sx; cy = sy; lastC = lastQ = null; cmd = null;
      continue;
    }
    if (C === "M") {
      cx = num() + ox; cy = num() + oy; sx = cx; sy = cy;
      segs.push(["M", cx, cy]);
      cmd = rel ? "l" : "L"; lastC = lastQ = null;
    } else if (C === "L") {
      cx = num() + ox; cy = num() + oy; segs.push(["L", cx, cy]); lastC = lastQ = null;
    } else if (C === "H") {
      cx = num() + ox; segs.push(["L", cx, cy]); lastC = lastQ = null;
    } else if (C === "V") {
      cy = num() + oy; segs.push(["L", cx, cy]); lastC = lastQ = null;
    } else if (C === "C" || C === "S") {
      let x1, y1;
      if (C === "C") { x1 = num() + ox; y1 = num() + oy; }
      else [x1, y1] = lastC ? [2 * cx - lastC[0], 2 * cy - lastC[1]] : [cx, cy];
      const x2 = num() + ox, y2 = num() + oy, x = num() + ox, y = num() + oy;
      segs.push(["C", x1, y1, x2, y2, x, y]);
      lastC = [x2, y2]; lastQ = null; cx = x; cy = y;
    } else if (C === "Q" || C === "T") {
      let x1, y1;
      if (C === "Q") { x1 = num() + ox; y1 = num() + oy; }
      else [x1, y1] = lastQ ? [2 * cx - lastQ[0], 2 * cy - lastQ[1]] : [cx, cy];
      const x = num() + ox, y = num() + oy;
      segs.push(["Q", x1, y1, x, y]);
      lastQ = [x1, y1]; lastC = null; cx = x; cy = y;
    } else if (C === "A") {
      const rx = num(), ry = num(), phi = num();
      const fa = takeFlag(toks, i); if (fa === null) throw new Refused("geometry", "path data: an arc flag is not 0 or 1"); i++;
      const fs = takeFlag(toks, i); if (fs === null) throw new Refused("geometry", "path data: an arc flag is not 0 or 1"); i++;
      const x = num() + ox, y = num() + oy;
      segs.push(...arcToCubics(cx, cy, rx, ry, phi, fa, fs, x, y));
      cx = x; cy = y; lastC = lastQ = null;
    }
  }
  return segs;
}

// SVG 1.1 appendix F.6.5: an endpoint arc as cubics of at most 90 degrees,
// radial error under 0.03 percent of the radius.
export function arcToCubics(x1, y1, rx, ry, phiDeg, fa, fs, x2, y2) {
  if (x1 === x2 && y1 === y2) return [];
  rx = Math.abs(rx); ry = Math.abs(ry);
  if (rx === 0 || ry === 0) return [["L", x2, y2]];
  const phi = (phiDeg * Math.PI) / 180, cp = Math.cos(phi), sp = Math.sin(phi);
  const dx = (x1 - x2) / 2, dy = (y1 - y2) / 2;
  const x1p = cp * dx + sp * dy, y1p = -sp * dx + cp * dy;
  const lam = (x1p * x1p) / (rx * rx) + (y1p * y1p) / (ry * ry);
  if (lam > 1) { rx *= Math.sqrt(lam); ry *= Math.sqrt(lam); }
  const num = rx * rx * ry * ry - rx * rx * y1p * y1p - ry * ry * x1p * x1p;
  const den = rx * rx * y1p * y1p + ry * ry * x1p * x1p;
  let co = den ? Math.sqrt(Math.max(0, num / den)) : 0;
  if (fa === fs) co = -co;
  const cxp = (co * rx * y1p) / ry, cyp = (-co * ry * x1p) / rx;
  const cx = cp * cxp - sp * cyp + (x1 + x2) / 2, cy = sp * cxp + cp * cyp + (y1 + y2) / 2;
  const angle = (ux, uy, vx, vy) => Math.atan2(ux * vy - uy * vx, ux * vx + uy * vy);
  const ux = (x1p - cxp) / rx, uy = (y1p - cyp) / ry, vx = (-x1p - cxp) / rx, vy = (-y1p - cyp) / ry;
  const t1 = angle(1, 0, ux, uy);
  let dt = angle(ux, uy, vx, vy);
  if (!fs && dt > 0) dt -= 2 * Math.PI;
  else if (fs && dt < 0) dt += 2 * Math.PI;
  const n = Math.max(1, Math.ceil(Math.abs(dt) / (Math.PI / 2) - 1e-9));
  const step = dt / n, k = (4 / 3) * Math.tan(step / 4);
  const out = [];
  for (let j = 0; j < n; j++) {
    const a1 = t1 + j * step, a2 = a1 + step;
    const [c1, s1, c2, s2] = [Math.cos(a1), Math.sin(a1), Math.cos(a2), Math.sin(a2)];
    const unit = [[c1 - k * s1, s1 + k * c1], [c2 + k * s2, s2 - k * c2], [c2, s2]];
    const seg = ["C"];
    for (const [px, py] of unit) {
      const X = rx * px, Y = ry * py;
      seg.push(cp * X - sp * Y + cx, sp * X + cp * Y + cy);
    }
    out.push(seg);
  }
  // The last point is the arc's own endpoint, exactly.
  out[out.length - 1][5] = x2; out[out.length - 1][6] = y2;
  return out;
}

// An ellipse as four 90-degree cubics, from (cx + rx, cy) toward +y, the
// direction SVG gives a circle's and an ellipse's outline (where a dash
// starts).
function ellipseSegs(cx, cy, rx, ry) {
  const segs = [["M", cx + rx, cy]];
  for (let q = 0; q < 4; q++) {
    const c = arcToCubics(...segs[segs.length - 1].slice(-2), rx, ry, 0, 0, 1,
      cx + rx * Math.cos(((q + 1) * Math.PI) / 2), cy + ry * Math.sin(((q + 1) * Math.PI) / 2));
    segs.push(...c);
  }
  segs.push(["Z"]);
  return segs;
}

// A rect's outline, from (x + rx, y) along the top, as SVG draws it.
function rectSegs(x, y, w, h, rx, ry) {
  if (!rx || !ry) return [["M", x, y], ["L", x + w, y], ["L", x + w, y + h], ["L", x, y + h], ["Z"]];
  const segs = [["M", x + rx, y], ["L", x + w - rx, y]];
  const corner = (ex, ey) => segs.push(...arcToCubics(...segs[segs.length - 1].slice(-2), rx, ry, 0, 0, 1, ex, ey));
  corner(x + w, y + ry); segs.push(["L", x + w, y + h - ry]);
  corner(x + w - rx, y + h); segs.push(["L", x + rx, y + h]);
  corner(x, y + h - ry); segs.push(["L", x, y + ry]);
  corner(x + rx, y); segs.push(["Z"]);
  return segs;
}

// A number as the description writes it: 0.01, no trailing zeros, no -0.
export function fmt(v) {
  return rnd(v).toFixed(2).replace(/0+$/, "").replace(/\.$/, "");
}

// --------------------------------------------------------------------------
// Values
// --------------------------------------------------------------------------

function parseNumber(text, what) {
  const s = String(text).trim();
  if (!RE_NUM.test(s)) throw new Refused("geometry", `${what} ${JSON.stringify(text)} is not a number`);
  return Number(s);
}

// A length in user units. `pct` is what 100 percent is (null: refused), `em`
// the font size an em is.
function parseLength(text, what, { pct = null, em = null } = {}) {
  const s = String(text).trim();
  const hit = RE_LENGTH.exec(s);
  if (!hit) throw new Refused("geometry", `${what} ${JSON.stringify(text)} is not a length`);
  const v = Number(hit[1]), unit = hit[2] || "";
  if (unit === "%") {
    if (pct === null) throw new Refused("property", `${what} ${JSON.stringify(text)}: a percentage is outside the subset`);
    return (v * pct) / 100;
  }
  if (unit === "em" || unit === "ex") {
    if (em === null) throw new Refused("property", `${what} ${JSON.stringify(text)}: ${unit} is outside the subset here`);
    return v * em * (unit === "ex" ? 0.5 : 1);
  }
  return v * UNIT_PX[unit];
}

// A colour of the subset to #rrggbb; null for none.
export function parseColour(text) {
  const s = String(text).trim();
  const lower = s.toLowerCase();
  if (lower === "none" || lower === "transparent") return null;
  let hit = /^#([0-9a-fA-F]{3})$/.exec(s);
  if (hit) return `#${[...hit[1]].map((c) => c + c).join("")}`.toLowerCase();
  hit = /^#([0-9a-fA-F]{6})$/.exec(s);
  if (hit) return `#${hit[1]}`.toLowerCase();
  hit = /^rgb\(\s*([^,\s)]+)\s*,\s*([^,\s)]+)\s*,\s*([^,\s)]+)\s*\)$/i.exec(s);
  if (hit) {
    const parts = hit.slice(1, 4);
    const pct = parts.every((p) => /^[+-]?(?:\d+\.?\d*|\.\d+)%$/.test(p));
    const ints = parts.every((p) => /^[+-]?\d+$/.test(p));
    if (pct || ints) {
      const v = parts.map((p) => {
        const n = pct ? (Number(p.slice(0, -1)) * 255) / 100 : Number(p);
        return Math.max(0, Math.min(255, Math.round(n)));
      });
      return `#${v.map((n) => n.toString(16).padStart(2, "0")).join("")}`;
    }
  }
  if (NAMED.has(lower)) return NAMED.get(lower);
  throw new Refused("colour", `${JSON.stringify(s)} is not a colour of the subset (#rgb, #rrggbb, rgb(), currentColor or a CSS named colour)`);
}

function parseOpacity(text, what) {
  const s = String(text).trim();
  const hit = new RegExp(`^(${NUM})(%?)$`).exec(s);
  if (!hit) throw new Refused("property", `${what} ${JSON.stringify(text)} is not an opacity`);
  const v = Number(hit[1]) / (hit[2] ? 100 : 1);
  return Math.max(0, Math.min(1, v));
}

// #rrggbb at an alpha: #rrggbbaa below full opacity, null when it draws nothing.
function withAlpha(hex, alpha) {
  const byte = Math.round(Math.max(0, Math.min(1, alpha)) * 255);
  if (byte === 0) return null;
  return byte === 255 ? hex : hex + byte.toString(16).padStart(2, "0");
}

// The id a url(#id) or href names; null when it is not #id in this file.
function localRef(text) {
  const s = String(text).trim();
  let hit = /^url\(\s*(['"]?)#([^'")\s]+)\1\s*\)/.exec(s);
  if (hit) return hit[2];
  hit = /^#(\S+)$/.exec(s);
  return hit ? hit[1] : null;
}

// --------------------------------------------------------------------------
// The converter
// --------------------------------------------------------------------------

const localName = (n) => n.localName || n.nodeName;
const isElement = (n) => n && n.nodeType === 1;
const isSvg = (n) => isElement(n) && n.namespaceURI === SVG_NS;
const children = (n) => Array.from(n.childNodes || []).filter(isElement);

class Converter {
  constructor(opts) {
    this.skip = new Set(opts.skip || []);
    this.refusals = [];
    this.draw = [];
    this.gradients = new Map();     // JSON of the paint -> name
    this.gradientBodies = {};
    this.substitutions = new Map();
    this.points = 0;
    this.texts = 0;
    this.visits = 0;
    this.useStack = [];
  }

  // Record a refusal unless its check is skipped. True when it was recorded:
  // the caller stops converting that element.
  refuse(check, el, message) {
    if (this.skip.has(check)) return false;
    const element = el ? this.where(el) : "(file)";
    if (!this.refusals.some((r) => r.check === check && r.element === element && r.message === message))
      this.refusals.push({ rule: CHECKS[check], check, element, message });
    return true;
  }

  // A thrown Refused, refused at `el`; true when recorded.
  caught(e, el) {
    if (!(e instanceof Refused)) throw e;
    return this.refuse(e.check, el, e.message);
  }

  // `<path id="x">`, or the element's path in the source.
  where(el) {
    const id = el.getAttribute && el.getAttribute("id");
    if (id) return `<${localName(el)} id="${id}">`;
    const parts = [];
    for (let n = el; isElement(n); n = n.parentNode) {
      const name = localName(n);
      const same = n.parentNode ? children(n.parentNode).filter((s) => localName(s) === name) : [n];
      parts.unshift(same.length > 1 ? `${name}[${same.indexOf(n) + 1}]` : name);
    }
    return `/${parts.join("/")}`;
  }

  href(el) {
    return el.getAttributeNS(XLINK_NS, "href") ?? el.getAttribute("href");
  }

  // --- the whole-file scan: what is refused wherever it sits --------------

  scan(root) {
    const visit = (el, inert) => {
      const name = localName(el);
      if (name === "script") {
        // In any namespace: an XHTML script runs in an SVG document too.
        this.refuse("script", el, "<script> is outside the subset: an instrument only draws");
        return;
      }
      if (el.namespaceURI !== SVG_NS) return;    // editor metadata: Inkscape's, RDF's
      if (REFUSED_ELEMENTS.has(name)) {
        const check = REFUSED_ELEMENTS.get(name);
        const why = { script: "a link is a command", animation: "geometry bound to time is an expression",
          external: "it draws something from outside the file" }[check];
        this.refuse(check, el, `<${name}>: ${why}`);
      } else if (name === "style") {
        this.refuse("element", el, "a <style> element: CSS beyond presentation attributes is outside the subset");
      } else if (name === "svg" && el !== this.root) {
        this.refuse("element", el, "a nested <svg> is outside the subset");
      } else if (!inert && !KNOWN.has(name)) {
        this.refuse(name === "textPath" ? "text-position" : "element", el, `<${name}> is outside the subset`);
      }
      for (const attr of Array.from(el.attributes || [])) {
        const an = attr.localName || attr.name;
        if (attr.namespaceURI === null || attr.namespaceURI === undefined || attr.namespaceURI === "") {
          if (/^on/i.test(an)) this.refuse("script", el, `the event attribute ${an}: an instrument only draws`);
          if (an === "class") this.refuse("attribute", el, "a class attribute: CSS beyond presentation attributes is outside the subset");
          if (/@import/i.test(attr.value)) this.refuse("property", el, "@import: CSS beyond presentation attributes is outside the subset");
          for (const m of attr.value.matchAll(/url\(\s*(['"]?)([^'")]*)\1\s*\)/g))
            if (!m[2].trim().startsWith("#")) this.refuse("external", el, `${an} names ${JSON.stringify(m[2].slice(0, 60))}, outside the file`);
        }
        if (an === "href" && (attr.namespaceURI === XLINK_NS || !attr.namespaceURI) && !attr.value.trim().startsWith("#"))
          this.refuse("external", el, `href ${JSON.stringify(attr.value.slice(0, 60))} is a reference outside the file`);
      }
      const quiet = inert || IGNORED.has(name) || EFFECTS.has(name) || REFUSED_ELEMENTS.has(name);
      for (const c of children(el)) visit(c, quiet);
    };
    visit(root, false);
  }

  // --- style --------------------------------------------------------------

  // The element's own declared properties: presentation attributes, then its
  // style attribute. Throws on a property outside the subset.
  declared(el) {
    const out = {};
    const take = (name, value) => {
      name = name.trim().toLowerCase();
      value = value.trim().replace(/\s*!important$/i, "");
      if (name.startsWith("-")) return;                        // -inkscape-font-specification
      if (NO_EFFECT.has(name)) return;
      if (value === "inherit") return;
      if (hasOwn(DECLARED_DEFAULT, name)) {
        const [values, check] = DECLARED_DEFAULT[name];
        if (!values.includes(value.toLowerCase()))
          throw new Refused(check, `${name}: ${value} is outside the subset${check === "effect" ? ": it needs an offscreen layer" : ""}`);
        return;
      }
      if (SUBSET_PROPS.has(name) || hasOwn(DEFAULT_ONLY, name)) { out[name] = value; return; }
      throw new Refused("property", `the property ${name}: ${JSON.stringify(value)} is outside the subset`);
    };
    for (const attr of Array.from(el.attributes || [])) {
      if (attr.namespaceURI) continue;
      const an = attr.localName || attr.name;
      if (an === "style" || an === "id" || an === "transform") continue;
      if (SUBSET_PROPS.has(an) || hasOwn(DEFAULT_ONLY, an) || hasOwn(DECLARED_DEFAULT, an) || NO_EFFECT.has(an)) take(an, attr.value);
    }
    const style = (el.getAttribute("style") || "").replace(/\/\*[\s\S]*?\*\//g, "");
    for (const decl of style.split(";")) {
      if (!decl.trim()) continue;
      const colon = decl.indexOf(":");
      if (colon < 0) throw new Refused("property", `style ${JSON.stringify(decl.trim())} does not read`);
      take(decl.slice(0, colon), decl.slice(colon + 1));
    }
    if (el.getAttribute("transform") !== null) out.transform = el.getAttribute("transform");
    return out;
  }

  // Attributes outside the subset for this element.
  checkAttributes(el, name) {
    const allowed = new Set([...(ELEMENT_ATTRS[name] || []), "id", "style", "class"]);
    for (const attr of Array.from(el.attributes || [])) {
      if (attr.namespaceURI === XLINK_NS && (attr.localName === "href")) continue;
      if (attr.namespaceURI) continue;
      const an = attr.localName || attr.name;
      if (allowed.has(an) || SUBSET_PROPS.has(an) || hasOwn(DEFAULT_ONLY, an) || hasOwn(DECLARED_DEFAULT, an) || NO_EFFECT.has(an)) continue;
      if (/^on/i.test(an)) continue;          // refused by the scan
      if (this.refuse("attribute", el, `the attribute ${an} is outside the subset`)) return false;
    }
    return true;
  }

  // The computed properties of `el`, from its parent's.
  computed(parent, own) {
    const out = {};
    for (const [k, v] of Object.entries(parent)) if (INHERITED.has(k)) out[k] = v;
    out.fontPx = parent.fontPx;
    out.weight = parent.weight;
    for (const [k, v] of Object.entries(own)) out[k] = v;
    if (hasOwn(own, "font-size")) {
      const v = own["font-size"].toLowerCase();
      const named = { "xx-small": 9, "x-small": 10, small: 13, medium: 16, large: 18, "x-large": 24, "xx-large": 32 };
      out.fontPx = hasOwn(named, v) ? named[v] : parseLength(v, "font-size", { pct: parent.fontPx, em: parent.fontPx });
    }
    if (hasOwn(own, "font-weight")) {
      const v = own["font-weight"].toLowerCase(), p = parent.weight;
      if (v === "normal") out.weight = 400;
      else if (v === "bold") out.weight = 700;
      else if (v === "bolder") out.weight = p < 600 ? 700 : 900;
      else if (v === "lighter") out.weight = p < 600 ? 100 : 400;
      else if (/^\d{3}$/.test(v)) out.weight = Number(v);
      else throw new Refused("property", `font-weight ${JSON.stringify(own["font-weight"])} is outside the subset`);
    }
    return out;
  }

  // --- the walk -----------------------------------------------------------

  walk(el, m, inh, groupOpacity) {
    if (!isSvg(el)) return;
    if (++this.visits > MAX_VISITS) throw new Refused("limits", `more than ${MAX_VISITS} elements to walk, use included`);
    const name = localName(el);
    if (!CONTAINERS.has(name) && !DRAWN.has(name)) return;    // defs, paint servers, refused or ignored
    if (name === "svg" && el !== this.root) return;
    if (!this.checkAttributes(el, name)) return;
    let own, st;
    try {
      own = this.declared(el);
      st = this.computed(inh, own);
    } catch (e) { if (this.caught(e, el)) return; own = {}; st = { ...inh }; }
    if ((own.display || "").toLowerCase() === "none") return;
    if (own.transform !== undefined) {
      try { m = mul(m, parseTransform(own.transform)); }
      catch (e) { if (this.caught(e, el)) return; }
    }
    for (const p of EFFECT_PROPS) {
      const v = (own[p] || "none").toLowerCase();
      if (v !== "none" && this.refuse("effect", el, `${p}: ${own[p]} needs an offscreen layer`)) return;
    }
    let opacity = 1;
    try { if (own.opacity !== undefined) opacity = parseOpacity(own.opacity, "opacity"); }
    catch (e) { if (this.caught(e, el)) return; }

    if (CONTAINERS.has(name) || name === "use") {
      if (opacity < 1 && this.refuse("group-opacity", el,
        `opacity ${own.opacity} on a ${name === "use" ? "use" : "group"} needs an offscreen layer`)) return;
      const inner = groupOpacity * opacity;
      if (name === "use") return this.use(el, m, st, inner);
      for (const c of children(el)) this.walk(c, m, st, inner);
      return;
    }
    const vis = (st.visibility || "visible").toLowerCase();
    if (vis === "hidden" || vis === "collapse") return;
    try {
      if (name === "text") this.text(el, m, st, groupOpacity * opacity);
      else this.shape(el, name, m, st, groupOpacity * opacity);
    } catch (e) { this.caught(e, el); }
  }

  use(el, m, st, opacity) {
    const id = localRef(this.href(el) || "");
    if (id === null) return;                   // refused by the scan (B4), or no href
    const target = this.ids.get(id);
    if (!target) { this.refuse("reference", el, `use names #${id}, which is not in the file`); return; }
    if (localName(target) === "symbol") { this.refuse("effect", el, `use of the <symbol> #${id} needs a viewport of its own`); return; }
    if (this.useStack.includes(target) || this.useStack.length >= MAX_USE_DEPTH) {
      this.refuse("reference", el, `use of #${id} refers back to itself or nests more than ${MAX_USE_DEPTH} deep`);
      return;
    }
    let x = 0, y = 0;
    try {
      x = el.getAttribute("x") !== null ? parseLength(el.getAttribute("x"), "x") : 0;
      y = el.getAttribute("y") !== null ? parseLength(el.getAttribute("y"), "y") : 0;
    } catch (e) { if (this.caught(e, el)) return; }
    this.useStack.push(target);
    try { this.walk(target, mul(m, [1, 0, 0, 1, x, y]), st, opacity); }
    finally { this.useStack.pop(); }
  }

  // --- paint ---------------------------------------------------------------

  // One paint (fill or stroke) at an alpha: null, "#rrggbb[aa]" or a gradient.
  paint(el, value, st, alpha, m, field) {
    const v = String(value).trim();
    if (/^url\(/i.test(v)) {
      const id = localRef(v);
      if (id === null) return null;            // refused by the scan (B4)
      return this.gradient(el, id, m, alpha, field);
    }
    if (/^(context-fill|context-stroke)$/i.test(v)) throw new Refused("colour", `${field} ${v} is outside the subset`);
    let hex;
    if (v.toLowerCase() === "currentcolor") hex = parseColour(st.color || "black") || null;
    else hex = parseColour(v);
    if (hex === null) return null;
    const out = withAlpha(hex, alpha);
    if (out !== null) this.redAmber(el, field, hex);
    return out;
  }

  redAmber(el, field, hex, extra = "") {
    if (isRedOrAmber(hex))
      throw new Refused("red-amber", `${field} ${hex}${extra} is red or amber. A limit marking comes from the key's limits (the family's bands), never from the picture: delete it or recolour it in the editor`);
  }

  gradient(el, id, m, alpha, field) {
    const g = this.ids.get(id);
    if (!g) throw new Refused("reference", `${field} names #${id}, which is not in the file`);
    const kind = localName(g);
    if (kind === "pattern") throw new Refused("effect", `${field} is the <pattern> #${id}: a pattern needs an offscreen tile`);
    if (!PAINT_SERVERS.has(kind)) throw new Refused("reference", `${field} names the <${kind}> #${id}, not a gradient`);
    // The href chain: Inkscape keeps the stops on one gradient and the
    // geometry on another that points at it.
    const chain = [];
    for (let x = g; x; ) {
      if (chain.includes(x)) throw new Refused("reference", `the gradient #${id} refers back to itself`);
      chain.push(x);
      const ref = localRef(this.href(x) || "");
      x = ref === null ? null : this.ids.get(ref);
      if (x && !PAINT_SERVERS.has(localName(x))) x = null;
    }
    const attr = (name, def, sameKind = true) => {
      for (const x of chain) if ((!sameKind || localName(x) === kind) && x.getAttribute(name) !== null) return x.getAttribute(name);
      return def;
    };
    if (attr("gradientUnits", "objectBoundingBox", false) !== "userSpaceOnUse")
      throw new Refused("gradient", `the gradient #${id} is in objectBoundingBox units; the subset reads userSpaceOnUse only`);
    const spread = attr("spreadMethod", "pad", false);
    if (spread !== "pad") throw new Refused("gradient", `the gradient #${id} has spreadMethod ${spread}; the subset reads pad only`);
    const stopsEl = chain.find((x) => children(x).some((c) => localName(c) === "stop"));
    const stops = [];
    let last = 0;
    for (const s of stopsEl ? children(stopsEl).filter((c) => localName(c) === "stop") : []) {
      let p;
      try { p = this.declared(s); } catch (e) { if (e instanceof Refused) throw new Refused(e.check, `a stop of #${id}: ${e.message}`); throw e; }
      const offText = (s.getAttribute("offset") || "0").trim();
      let off = offText.endsWith("%") ? parseNumber(offText.slice(0, -1), "offset") / 100 : parseNumber(offText, "offset");
      off = Math.max(last, Math.max(0, Math.min(1, off)));     // as SVG: never below the one before
      last = off;
      const colourText = p["stop-color"] ?? "black";
      const hex = colourText.toLowerCase() === "currentcolor" ? parseColour(p.color || "black") : parseColour(colourText);
      const a = (p["stop-opacity"] !== undefined ? parseOpacity(p["stop-opacity"], "stop-opacity") : 1) * alpha;
      // A transparent stop keeps its colour: the gradient blends toward it.
      const byte = Math.round(Math.max(0, Math.min(1, a)) * 255);
      const rgb = hex ?? "#000000";
      if (byte > 0) this.redAmber(el, field, rgb, ` (a stop of the gradient #${id})`);
      stops.push([rnd(off), byte === 255 ? rgb : rgb + byte.toString(16).padStart(2, "0")]);
    }
    const flat = (c) => (c.length === 9 && c.endsWith("00") ? null : c);
    if (stops.length === 0) return null;
    if (stops.length === 1) return flat(stops[0][1]);
    if (stops.length > MAX_STOPS) throw new Refused("limits", `the gradient #${id} has ${stops.length} stops, at most ${MAX_STOPS}`);
    const gm = mul(m, parseTransform(attr("gradientTransform", "", false)));
    const vb = this.viewport;
    const len = (name, def, pct) => parseLength(attr(name, def), name, { pct });
    const body = {};
    if (kind === "linearGradient") {
      const pts = [len("x1", "0%", vb.w), len("y1", "0%", vb.h), len("x2", "100%", vb.w), len("y2", "0%", vb.h)];
      if (isSimilarity(gm)) body.linear = [...apply(gm, pts[0], pts[1]), ...apply(gm, pts[2], pts[3])].map(rnd);
      else { body.linear = pts.map(rnd); body.matrix = matrixOut(gm); }
    } else {
      const diag = Math.hypot(vb.w, vb.h) / Math.SQRT2;
      const cx = len("cx", "50%", vb.w), cy = len("cy", "50%", vb.h), r = len("r", "50%", diag);
      const fx = len("fx", attr("cx", "50%"), vb.w), fy = len("fy", attr("cy", "50%"), vb.h);
      const fr = len("fr", "0", diag);
      if (Math.abs(fx - cx) > 1e-6 || Math.abs(fy - cy) > 1e-6 || fr !== 0)
        throw new Refused("gradient", `the radial gradient #${id} has its focal point away from the centre; the subset reads a centred one only`);
      if (!(r > 0)) return flat(stops[stops.length - 1][1]);
      if (isSimilarity(gm)) body.radial = [...apply(gm, cx, cy), r * meanScale(gm)].map(rnd);
      else { body.radial = [cx, cy, r].map(rnd); body.matrix = matrixOut(gm); }
    }
    body.stops = stops;
    const nums = [...(body.linear || body.radial), ...(body.matrix || [])];
    if (nums.some((v) => Math.abs(v) > MAX_NUMBER))
      throw new Refused("limits", `the gradient #${id} reaches past ${MAX_NUMBER} canvas units`);
    const key = JSON.stringify(body);
    if (!this.gradients.has(key)) {
      const name = `g${this.gradients.size}`;
      this.gradients.set(key, name);
      this.gradientBodies[name] = body;
    }
    return `gradient.${this.gradients.get(key)}`;
  }

  // Fill and stroke fields for a shape (or a text's fill).
  paints(el, st, opacity, m, { fill = true, stroke = true } = {}) {
    const out = {};
    if (fill) {
      const a = opacity * parseOpacity(st["fill-opacity"] ?? "1", "fill-opacity");
      const p = this.paint(el, st.fill ?? "black", st, a, m, "fill");
      if (p !== null) {
        out.fill = p;
        const rule = (st["fill-rule"] || "nonzero").toLowerCase();
        if (rule !== "nonzero" && rule !== "evenodd") throw new Refused("property", `fill-rule ${rule} is outside the subset`);
        out.fillRule = rule;
      }
    }
    if (stroke && st.stroke !== undefined) {
      const a = opacity * parseOpacity(st["stroke-opacity"] ?? "1", "stroke-opacity");
      const width = parseLength(st["stroke-width"] ?? "1", "stroke-width", { pct: Math.hypot(this.viewport.w, this.viewport.h) / Math.SQRT2 });
      const p = width > 0 ? this.paint(el, st.stroke, st, a, m, "stroke") : null;
      if (p !== null) {
        const [s1, s2] = singular(m);
        if (s2 === 0 || s1 / s2 > STROKE_ANISOTROPY)
          throw new Refused("stroke-scale", `a stroke under a scale ${s2 === 0 ? "that collapses an axis" : `${(s1 / s2).toFixed(2)} times larger on one axis`}: the painters draw it differently (at most ${STROKE_ANISOTROPY.toFixed(2)})`);
        const scale = meanScale(m);
        out.stroke = p;
        out.width = rnd(width * scale);
        if (out.width > MAX_STROKE) throw new Refused("limits", `a stroke ${out.width} wide, at most ${MAX_STROKE}`);
        if (out.width === 0) { delete out.stroke; delete out.width; return out; }
        const dash = this.dash(st, scale);
        if (dash) out.dash = dash;
        const cap = (st["stroke-linecap"] || "butt").toLowerCase();
        const join = (st["stroke-linejoin"] || "miter").toLowerCase();
        if (!CAPS.has(cap)) throw new Refused("property", `stroke-linecap ${cap} is outside the subset`);
        if (!JOINS.has(join)) throw new Refused("property", `stroke-linejoin ${join} is outside the subset`);
        out.cap = cap; out.join = join;
        const ml = st["stroke-miterlimit"];
        if (ml !== undefined) {
          const v = parseNumber(ml, "stroke-miterlimit");
          if (v < 1) throw new Refused("property", `stroke-miterlimit ${ml} is below 1`);
          out.miterlimit = v;
        }
      }
    }
    return out;
  }

  dash(st, scale) {
    const text = (st["stroke-dasharray"] || "none").trim();
    if (text.toLowerCase() === "none") return null;
    let list = text.split(/[\s,]+/).filter(Boolean).map((t) => parseLength(t, "stroke-dasharray"));
    if (list.some((v) => v < 0)) throw new Refused("property", `stroke-dasharray ${text} has a negative length`);
    if (list.reduce((a, b) => a + b, 0) === 0) return null;
    if (list.length % 2) list = [...list, ...list];
    if (list.some((v) => v === 0)) throw new Refused("property", `stroke-dasharray ${text} has a zero length, which the format cannot hold`);
    if (list.length > MAX_DASHES) throw new Refused("property", `stroke-dasharray ${text} has ${list.length} lengths, at most ${MAX_DASHES}`);
    const off = st["stroke-dashoffset"];
    if (off !== undefined && parseLength(off, "stroke-dashoffset") !== 0)
      throw new Refused("property", `stroke-dashoffset ${off} is outside the subset`);
    return list.map((v) => rnd(v * scale));
  }

  // --- shapes --------------------------------------------------------------

  shape(el, name, m, st, opacity) {
    const g = (k, def) => (el.getAttribute(k) === null ? def : el.getAttribute(k));
    const L = (k, def, pct) => parseLength(g(k, def), k, { pct });
    const vb = this.viewport, diag = Math.hypot(vb.w, vb.h) / Math.SQRT2;
    if (MARKER_PROPS.some((p) => (st[p] || "none").toLowerCase() !== "none") && name !== "rect" && name !== "circle" && name !== "ellipse")
      throw new Refused("effect", `a marker (${MARKER_PROPS.map((p) => st[p]).find((v) => v && v !== "none")}) needs a layer of its own`);
    const p = this.paints(el, st, opacity, m, { fill: name !== "line" });
    if (!("fill" in p) && !("stroke" in p)) return;
    const stroked = "stroke" in p;
    const plain = { fill: p.fill, stroke: p.stroke, width: p.width };
    if (name === "rect") {
      const x = L("x", "0", vb.w), y = L("y", "0", vb.h), w = L("width", "0", vb.w), h = L("height", "0", vb.h);
      if (!(w > 0) || !(h > 0)) return;
      let rx = g("rx", null) === null || g("rx") === "auto" ? null : L("rx", "0", vb.w);
      let ry = g("ry", null) === null || g("ry") === "auto" ? null : L("ry", "0", vb.h);
      if (rx === null) rx = ry ?? 0;
      if (ry === null) ry = rx;
      rx = Math.min(Math.abs(rx), w / 2); ry = Math.min(Math.abs(ry), h / 2);
      const s = Math.abs(m[0]);
      const sharp = !stroked || (p.join === "miter" && (p.miterlimit === undefined || p.miterlimit >= Math.SQRT2));
      if (isAxisAligned(m) && rx === ry && rx * s <= MAX_STROKE && !p.dash && sharp) {
        const [ax, ay] = apply(m, x, y), [bx, by] = apply(m, x + w, y + h);
        const body = { x: rnd(Math.min(ax, bx)), y: rnd(Math.min(ay, by)), w: rnd(w * s), h: rnd(h * s) };
        if (rx > 0) body.rx = rnd(rx * s);
        if (this.inRange([body.x, body.y, body.w, body.h]) && body.w > 0 && body.h > 0)
          return this.emit(el, "rect", { ...body, ...clean(plain) });
      }
      return this.curve(el, rectSegs(x, y, w, h, rx, ry), m, p, !(rx > 0) && p.miterlimit < Math.SQRT2);
    }
    if (name === "circle" || name === "ellipse") {
      const cx = L("cx", "0", vb.w), cy = L("cy", "0", vb.h);
      let rx, ry;
      if (name === "circle") rx = ry = L("r", "0", diag);
      else {
        const a = g("rx", "auto"), b = g("ry", "auto");
        if (a === "auto" && b === "auto") return;
        rx = a === "auto" ? L("ry", "0", vb.h) : L("rx", "0", vb.w);
        ry = b === "auto" ? rx : L("ry", "0", vb.h);
      }
      if (!(rx > 0) || !(ry > 0)) return;
      if (rx === ry && isSimilarity(m) && !p.dash) {
        const [x, y] = apply(m, cx, cy);
        const body = { cx: rnd(x), cy: rnd(y), r: rnd(rx * meanScale(m)) };
        if (this.inRange([body.cx, body.cy, body.r]) && body.r > 0) return this.emit(el, "circle", { ...body, ...clean(plain) });
      }
      return this.curve(el, ellipseSegs(cx, cy, rx, ry), m, p, false);
    }
    if (name === "line") {
      const segs = [["M", L("x1", "0", vb.w), L("y1", "0", vb.h)], ["L", L("x2", "0", vb.w), L("y2", "0", vb.h)]];
      return this.curve(el, segs, m, p, false);
    }
    if (name === "polyline" || name === "polygon") {
      const v = numberList((el.getAttribute("points") || "").replace(/,/g, " "));
      if (v === null || v.length % 2) throw new Refused("geometry", `points ${JSON.stringify((el.getAttribute("points") || "").slice(0, 40))} do not read as x,y pairs`);
      if (v.length < 4) return;
      const segs = [];
      for (let i = 0; i < v.length; i += 2) segs.push([i ? "L" : "M", v[i], v[i + 1]]);
      if (name === "polygon") segs.push(["Z"]);
      return this.curve(el, segs, m, p);
    }
    return this.curve(el, parsePath(el.getAttribute("d") || ""), m, p);
  }

  inRange(nums) { return nums.every((v) => Math.abs(v) <= MAX_NUMBER); }

  // A curve element from user-space segments. A subpath that follows a Z
  // without its own moveto gets one, so neither painter has to infer it.
  curve(el, segs, m, p, corners = true) {
    if (!segs.some((s) => s[0] !== "M" && s[0] !== "Z")) return;
    const out = [];
    let points = 0, start = null, closed = false;
    for (const s of segs) {
      if (s[0] === "Z") { out.push("Z"); closed = true; continue; }
      if (closed && s[0] !== "M") { out.push("M", ...start); points++; }
      closed = false;
      out.push(s[0]);
      for (let k = 1; k < s.length; k += 2) {
        const [x, y] = apply(m, s[k], s[k + 1]);
        if (Math.abs(rnd(x)) > MAX_D_NUMBER || Math.abs(rnd(y)) > MAX_D_NUMBER)
          throw new Refused("limits", `a point maps to (${rnd(x)}, ${rnd(y)}), past ${MAX_D_NUMBER} canvas units`);
        out.push(fmt(x), fmt(y));
        points++;
      }
      if (s[0] === "M") start = out.slice(-2);
    }
    if (points > MAX_CURVE_POINTS)
      throw new Refused("limits", `${points} points in one path, at most ${MAX_CURVE_POINTS}`);
    this.points += points;
    const body = { d: out.join(" ") };
    if ("fill" in p) body.fill = p.fill;
    if ("stroke" in p) {
      body.stroke = p.stroke;
      body.width = p.width;
      if (p.dash) body.dash = p.dash;
      if (p.cap !== "butt") body.cap = p.cap;
      if (p.join !== "miter") body.join = p.join;
      else if (corners && p.miterlimit !== undefined && p.miterlimit !== 4)
        throw new Refused("property", `stroke-miterlimit ${p.miterlimit} on a miter join: the format's limit is 4`);
    }
    if ("fill" in p && p.fillRule === "evenodd") body.fill_rule = "evenodd";
    this.emit(el, "curve", body);
  }

  emit(el, kind, body) {
    this.draw.push({ [kind]: body });
  }

  // --- text ----------------------------------------------------------------

  text(el, m, st, opacity) {
    const pos = { x: 0, y: 0, fresh: true };
    const preserve = (n) => {
      for (let x = n; isElement(x); x = x.parentNode) {
        const v = x.getAttributeNS("http://www.w3.org/XML/1998/namespace", "space") ?? x.getAttribute("xml:space");
        if (v) return v === "preserve";
      }
      return false;
    };
    const place = (node) => {
      for (const a of ["rotate", "textLength"])
        if (node.getAttribute(a) !== null) throw new Refused("text-position", `${a} on text: per-glyph placement is outside the subset`);
      const read = (a) => {
        const v = node.getAttribute(a);
        if (v === null || !v.trim()) return null;
        const list = numberList(v);
        if (list === null) return parseLength(v, a);      // one length with a unit
        if (list.length > 1) throw new Refused("text-position", `${a} ${JSON.stringify(v)}: per-glyph positions are outside the subset`);
        return list[0];
      };
      const x = read("x"), y = read("y"), dx = read("dx"), dy = read("dy");
      if (x !== null) { pos.x = x; pos.fresh = true; }
      if (y !== null) pos.y = y;
      if (dx !== null) pos.x += dx;
      if (dy !== null) pos.y += dy;
    };
    const run = (node, raw, ts) => {
      let s = raw.replace(/\r\n|\r|\n/g, preserve(node) ? " " : "").replace(/\t/g, " ");
      if (!preserve(node)) s = s.replace(/ +/g, " ").trim();
      if (!s.trim()) return;
      if (!pos.fresh) throw new Refused("text-position", `the run ${JSON.stringify(s.slice(0, 20))} has no x of its own: where it starts depends on the font`);
      pos.fresh = false;
      this.textRun(node, s, pos.x, pos.y, m, ts, opacity);
    };
    const visit = (node, ts) => {
      place(node);
      for (const c of Array.from(node.childNodes || [])) {
        if (c.nodeType === 3 || c.nodeType === 4) {
          try { run(node, c.nodeValue || "", ts); } catch (e) { if (this.caught(e, node)) continue; }
        } else if (isSvg(c)) {
          const n = localName(c);
          if (n === "tspan") {
            if (!this.checkAttributes(c, "tspan")) continue;
            let own, cts;
            try { own = this.declared(c); cts = this.computed(ts, own); }
            catch (e) { if (this.caught(e, c)) continue; cts = ts; }
            if ((own?.display || "").toLowerCase() === "none") continue;
            try { visit(c, cts); } catch (e) { this.caught(e, c); }
          } else if (n === "textPath") {
            this.refuse("text-position", c, "<textPath>: text along a path is outside the subset");
          } else if (!IGNORED.has(n) && !REFUSED_ELEMENTS.has(n)) {
            this.refuse("element", c, `<${n}> in text is outside the subset`);
          }
        }
      }
    };
    if (!(m[0] > 0 && m[3] > 0 && isAxisAligned(m, 1e-3)))
      throw new Refused("text-transform", "rotated, skewed or mirrored text: a text element is upright and unscaled between axes");
    visit(el, st);
  }

  textRun(node, s, x, y, m, st, opacity) {
    const vis = (st.visibility || "visible").toLowerCase();
    if (vis === "hidden" || vis === "collapse") return;
    if (/[<>&]/.test(s) || /[\u0000-\u001f]/.test(s))
      throw new Refused("text-markup", `the text ${JSON.stringify(s.slice(0, 20))} holds <, > or & or a control character: text is text, never markup`);
    if ([...s].length > MAX_TEXT)
      throw new Refused("text-length", `the text ${JSON.stringify(s.slice(0, 20))}... is ${[...s].length} characters, at most ${MAX_TEXT}`);
    for (const [prop, values] of [["font-style", ["normal"]], ["font-variant", ["normal"]], ["font-stretch", ["normal"]],
      ["letter-spacing", ["normal", "0", "0px"]], ["word-spacing", ["normal", "0", "0px"]],
      ["writing-mode", ["lr-tb", "lr", "horizontal-tb"]], ["direction", ["ltr"]], ["text-decoration", ["none"]],
      ["dominant-baseline", ["auto"]], ["alignment-baseline", ["auto", "baseline"]], ["baseline-shift", ["baseline", "0", "0px"]]]) {
      const v = (st[prop] ?? values[0]).toLowerCase();
      if (!values.includes(v)) throw new Refused("text-style", `${prop} ${v}: the format's text has no such style`);
    }
    if (st.stroke !== undefined && st.stroke.toLowerCase() !== "none")
      throw new Refused("text-style", "a stroke on text: the format's text is filled only");
    const font = this.font(node, st["font-family"]);
    const p = this.paints(node, st, opacity, m, { stroke: false });
    if (!("fill" in p)) return;
    if (typeof p.fill !== "string" || !p.fill.startsWith("#"))
      throw new Refused("text-style", "a gradient on text: the format's text has one colour");
    const scale = meanScale(m);
    const size = rnd(st.fontPx * scale);
    if (!(size > 0) || size > MAX_FONT_SIZE) throw new Refused("text-style", `a font size of ${size}, the format holds above 0 to ${MAX_FONT_SIZE}`);
    const [px, py] = apply(m, x, y);
    if (!this.inRange([px, py])) throw new Refused("limits", `the text at (${rnd(px)}, ${rnd(py)}) is past ${MAX_NUMBER} canvas units`);
    const body = { x: rnd(px), y: rnd(py), text: s, size };
    if (font) body.font = font;
    body.fill = p.fill;
    const anchor = (st["text-anchor"] || "start").toLowerCase();
    if (!ANCHORS.has(anchor)) throw new Refused("property", `text-anchor ${anchor} is outside the subset`);
    if (anchor !== "start") body.anchor = anchor;
    if (st.weight >= 600) body.weight = "bold";
    this.texts++;
    this.emit(node, "text", body);
  }

  // A font-family list to a shipped font, or null for the instrument's own.
  font(el, list) {
    if (list === undefined || !list.trim()) {
      this.substitute("(no font-family)", null, el);
      return null;
    }
    for (const raw of list.split(",")) {
      const name = raw.trim().replace(/^(['"])(.*)\1$/, "$2").trim();
      const key = name.toLowerCase();
      if (!FONT_MAP.has(key)) continue;
      const to = FONT_MAP.get(key);
      if (to !== name) this.substitute(name, to, el);
      return to;
    }
    throw new Refused("text-font", `font-family ${JSON.stringify(list)} names no font the device ships: use one of ${SHIPPED_FONTS.join(", ")}, a sans-serif family drawn in the instrument's font, or turn the text into outlines in the editor`);
  }

  substitute(from, to, el) {
    const key = `${from}\u0000${to}`;
    if (!this.substitutions.has(key)) this.substitutions.set(key, { from, to, count: 0, elements: [] });
    const s = this.substitutions.get(key);
    s.count++;
    if (s.elements.length < 3) s.elements.push(this.where(el));
  }

  // --- the canvas -----------------------------------------------------------

  canvas(root) {
    const par = root.getAttribute("preserveAspectRatio");
    if (par !== null && !/^\s*xMidYMid(\s+meet)?\s*$/.test(par))
      this.refuse("canvas", root, `preserveAspectRatio ${JSON.stringify(par)}: the subset reads xMidYMid meet only`);
    const vb = root.getAttribute("viewBox");
    if (vb !== null) {
      const v = numberList(vb.replace(/,/g, " "));
      if (v === null || v.length !== 4 || !(v[2] > 0) || !(v[3] > 0)) {
        this.refuse("canvas", root, `viewBox ${JSON.stringify(vb)} is not four numbers with a positive size`);
        return null;
      }
      return { w: v[2], h: v[3], m: [1, 0, 0, 1, -v[0], -v[1]] };
    }
    const dim = (k) => {
      const v = root.getAttribute(k);
      if (v === null) throw new Refused("canvas", `no viewBox and no ${k}: the canvas has no size`);
      if (/%\s*$/.test(v)) throw new Refused("canvas", `${k} ${JSON.stringify(v)}: a percentage size is outside the subset`);
      const hit = /^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*(px|mm|cm|in|pt)?\s*$/.exec(v);
      if (!hit || !(Number(hit[1]) > 0)) throw new Refused("canvas", `${k} ${JSON.stringify(v)} is not a size in px, mm, cm, in or pt`);
      return Number(hit[1]) * UNIT_PX[hit[2] || ""];
    };
    try { return { w: dim("width"), h: dim("height"), m: IDENTITY }; }
    catch (e) { this.caught(e, root); return null; }
  }

  run(doc, opts) {
    const root = doc.documentElement;
    this.root = root;
    if (!root || root.namespaceURI !== SVG_NS || localName(root) !== "svg") {
      this.refuse("xml", null, "the file's root is not an <svg> element");
      return;
    }
    this.ids = new Map();
    const index = (el) => {
      const id = el.getAttribute("id");
      if (id && !this.ids.has(id)) this.ids.set(id, el);
      for (const c of children(el)) index(c);
    };
    index(root);
    this.scan(root);
    const cv = this.canvas(root);
    if (!cv) return;
    this.viewport = { w: cv.w, h: cv.h };
    if (cv.w > MAX_CANVAS || cv.h > MAX_CANVAS)
      this.refuse("canvas-size", root, `a canvas of ${rnd(cv.w)} x ${rnd(cv.h)}, each side at most ${MAX_CANVAS}`);
    let m = cv.m;
    this.canvasOut = { width: rnd(cv.w), height: rnd(cv.h) };
    const target = opts.canvas;
    if (target && (target.width !== cv.w || target.height !== cv.h)) {
      const s = Math.min(target.width / cv.w, target.height / cv.h);
      m = mul([s, 0, 0, s, (target.width - cv.w * s) / 2, (target.height - cv.h * s) / 2], m);
      this.scaled = { from: { width: rnd(cv.w), height: rnd(cv.h) }, to: { width: target.width, height: target.height }, scale: rnd5(s) };
      this.canvasOut = { width: target.width, height: target.height };
    }
    const base = { fontPx: 16, weight: 400 };
    try { this.walk(root, m, base, 1); } catch (e) { this.caught(e, root); }
    if (this.draw.length > MAX_ART_ELEMENTS)
      this.refuse("limits", null, `${this.draw.length} art elements, at most ${MAX_ART_ELEMENTS}`);
    if (this.points > MAX_FILE_CURVE_POINTS)
      this.refuse("limits", null, `${this.points} path points in all, at most ${MAX_FILE_CURVE_POINTS}`);
    if (this.gradients.size > MAX_GRADIENTS)
      this.refuse("limits", null, `${this.gradients.size} gradients, at most ${MAX_GRADIENTS}`);
    if (!this.draw.length && !this.refusals.length)
      this.refuse("element", null, "nothing in the file is drawn");
  }
}

const hasOwn = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
const clean = (o) => Object.fromEntries(Object.entries(o).filter(([, v]) => v !== undefined && v !== null));

function defaultParseXml(text) {
  const doc = new DOMParser().parseFromString(text, "image/svg+xml");
  const err = doc.getElementsByTagName("parsererror")[0];
  if (err) throw new Error((err.textContent || "parser error").trim().split("\n")[0]);
  return doc;
}

// Convert one SVG. input: a string or bytes. opts:
//   parseXml(text) -> Document    DOMParser's, by default; throws on bad XML
//   canvas {width, height}        the description's canvas: the art is
//                                 scaled into it, centred (xMidYMid meet)
//   name, sha256                  recorded in art.source, never read back
//   skip                          check ids to turn off (the corpus test)
// Returns {ok, refusals: [{rule, check, element, message}], canvas, art,
// report: {substitutions, scaled, counts, reminder}}. When ok is false there
// is no art: a refused file converts to nothing.
export function convertSvg(input, opts = {}) {
  const conv = new Converter(opts);
  const done = () => {
    const order = (r) => RULE_ORDER.indexOf(r.rule);
    const refusals = conv.refusals.slice().sort((a, b) => order(a) - order(b));
    if (refusals.length) return { ok: false, refusals };
    const art = {};
    if (opts.name !== undefined || opts.sha256 !== undefined) {
      art.source = {};
      if (opts.name !== undefined) art.source.name = sourceName(opts.name);
      if (opts.sha256 !== undefined) art.source.sha256 = opts.sha256;
      art.source.converter = CONVERTER;
    }
    if (conv.gradients.size) art.gradients = conv.gradientBodies;
    art.draw = conv.draw;
    return {
      ok: true, refusals: [], canvas: conv.canvasOut, art,
      report: {
        substitutions: [...conv.substitutions.values()],
        scaled: conv.scaled || null,
        counts: { elements: conv.draw.length, points: conv.points, gradients: conv.gradients.size, texts: conv.texts },
        reminder: REMINDER,
      },
    };
  };
  const bytes = typeof input === "string" ? new TextEncoder().encode(input)
    : (input instanceof Uint8Array ? input : new Uint8Array(input));
  if (bytes.length > MAX_SVG_BYTES && conv.refuse("source-size", null, `${bytes.length} bytes, at most ${MAX_SVG_BYTES} (2 MiB)`))
    return done();
  let text;
  try { text = typeof input === "string" ? input : new TextDecoder("utf-8", { fatal: true }).decode(bytes); }
  catch (_) { conv.refuse("xml", null, "the file is not UTF-8 text"); return done(); }
  // Before any parser: a browser's XML parser expands internal entities while
  // parsing, so an entity bomb would cost its whole size before a check ran.
  if (/<!ENTITY/i.test(text) || /<!DOCTYPE[^>[]*\[/i.test(text)) {
    if (conv.refuse("entity", null, "a DOCTYPE internal subset or an ENTITY: entity expansion is unbounded cost")) return done();
  }
  let doc;
  try { doc = (opts.parseXml || defaultParseXml)(text.replace(/^﻿/, "")); }
  catch (e) { conv.refuse("xml", null, `not well-formed XML: ${String(e.message || e).split("\n")[0].slice(0, 120)}`); return done(); }
  conv.run(doc, opts);
  return done();
}

// art.source.name: literal text of at most 64 characters (B8).
function sourceName(name) {
  const s = [...String(name).replace(/[<>&\u0000-\u001f]/g, "_")];
  return s.length <= 64 ? s.join("") : s.slice(0, 61).join("") + "...";
}

// --------------------------------------------------------------------------
// Writing the art into a description
// --------------------------------------------------------------------------

// The art block as YAML: block structure, one JSON flow line per gradient
// and per element. JSON is YAML (flow style, double-quoted strings), its
// numbers here are plain decimals, and every string is quoted, so PyYAML's
// YAML 1.1 reads exactly what js-yaml does.
export function artYaml(art) {
  const lines = ["art:"];
  if (art.source) lines.push(`  source: ${JSON.stringify(art.source)}`);
  if (art.visible_if !== undefined) lines.push(`  visible_if: ${JSON.stringify(art.visible_if)}`);
  if (art.gradients && Object.keys(art.gradients).length) {
    lines.push("  gradients:");
    for (const [name, g] of Object.entries(art.gradients)) lines.push(`    ${name}: ${JSON.stringify(g)}`);
  }
  lines.push("  draw:");
  for (const el of art.draw) lines.push(`    - ${JSON.stringify(el)}`);
  return lines.join("\n") + "\n";
}

const jsonEqual = (a, b) => JSON.stringify(canonical(a)) === JSON.stringify(canonical(b));
function canonical(v) {
  if (Array.isArray(v)) return v.map(canonical);
  if (v && typeof v === "object") return Object.fromEntries(Object.keys(v).sort().map((k) => [k, canonical(v[k])]));
  return v;
}

// A description's text with `art` in place of its old art block, if any. The
// rest of the text is kept as written (comments, quoting, order). The result
// is read back: unless it holds exactly the old description plus this art,
// it throws, and nothing is changed.
export function withArt(text, art, jsyaml) {
  const before = parseDescription(text, jsyaml);
  if (!before.doc) throw new Error(`the description does not read: ${before.refusals.map((r) => r.message).join("; ")}`);
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const start = lines.findIndex((l) => /^art\s*:/.test(l));
  let kept = lines;
  if (start >= 0) {
    let end = start + 1;
    while (end < lines.length && !/^[^\s#]/.test(lines[end])) end++;
    kept = [...lines.slice(0, start), ...lines.slice(end)];
  }
  while (kept.length && kept[kept.length - 1].trim() === "") kept.pop();
  const out = kept.join("\n") + "\n" + artYaml(art);
  const after = parseDescription(out, jsyaml);
  const { art: oldArt, ...rest } = before.doc;
  const { art: newArt, ...restAfter } = after.doc || {};
  if (!after.doc || !jsonEqual(rest, restAfter) || !jsonEqual(newArt, art))
    throw new Error("the art could not be placed in this description's text without changing the rest; remove its art block by hand and try again");
  return out;
}

// The description's text without its art block (Remove art).
export function withoutArt(text, jsyaml) {
  const before = parseDescription(text, jsyaml);
  if (!before.doc) throw new Error("the description does not read");
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const start = lines.findIndex((l) => /^art\s*:/.test(l));
  if (start < 0) return text;
  let end = start + 1;
  while (end < lines.length && !/^[^\s#]/.test(lines[end])) end++;
  const out = [...lines.slice(0, start), ...lines.slice(end)].join("\n");
  const after = parseDescription(out, jsyaml);
  const { art: _gone, ...rest } = before.doc;
  if (!after.doc || hasOwn(after.doc, "art") || !jsonEqual(rest, after.doc))
    throw new Error("the art block could not be removed without changing the rest; remove it by hand");
  return out;
}
