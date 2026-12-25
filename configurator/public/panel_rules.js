// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// The checks on a panel design (AGCFG1a, CAP-904), in one module the editor
// loads at boot and the Worker imports, as public/instrument_draw.js already
// is for an instrument description. Until AGCFG1a they lived only inside
// editor.html, so the server could not apply them.
//
// The input is the native pyEfis document the editor saves (toPyefisDoc:
// `screens: {NAME: {layout, instruments}}`, container pages such as a
// tab_section's under their slot), and the schema is the schema.json pyEfis
// generates (instruments, common_options, containers).
//
// Pure, no imports.

// Every user.* type a design uses, at any depth (a tab_section's tabs too),
// sorted (INS11). A described instrument is saved with its description file;
// this is the list of files a save must carry.
export function describedTypesIn(doc) {
  const out = new Set();
  const walk = (v) => {
    if (Array.isArray(v)) v.forEach(walk);
    else if (v && typeof v === "object") {
      if (typeof v.type === "string" && v.type.startsWith("user.")) out.add(v.type);
      Object.values(v).forEach(walk);
    }
  };
  walk(doc);
  return [...out].sort();
}

// The options in a design to be saved that its schema rules out (BRF65): a
// value outside an enum, or a number outside min..max. The device only warns
// and applies such a value, so a typo in a screen never blanks an instrument
// in flight; the save is where it is refused. Walks the doc, after the
// editor's coercion, into container tabs at any depth. An option or a type
// the schema does not declare is not checked. Each refusal names where it is,
// the option, the value and what the schema allows. The Worker runs it on a
// document nobody's editor built (AGCFG1b), so a list that is not a list, or
// options that are not a mapping, are skipped rather than thrown on.
export function optionRefusals(doc, schema) {
  const out = [];
  const fmt = (v) => typeof v === "string" ? JSON.stringify(v) : String(v);
  const walk = (instruments, where) => {
    for (const inst of Array.isArray(instruments) ? instruments : []) {
      const meta = schema.instruments[inst?.type];
      if (!meta) continue;
      const specs = { ...schema.common_options, ...meta.options };
      const options = inst.options && typeof inst.options === "object" ? inst.options : {};
      for (const [name, v] of Object.entries(options)) {
        const spec = specs[name];
        if (!spec || v == null) continue;
        let allowed = null;
        if (Array.isArray(spec.enum)) {
          if (!spec.enum.includes(v)) allowed = `one of ${spec.enum.map(fmt).join(", ")}`;
        } else if ((spec.type === "number" || spec.type === "integer") && typeof v === "number") {
          if ((spec.min != null && v < spec.min) || (spec.max != null && v > spec.max)) {
            allowed = spec.min == null ? `at most ${spec.max}`
              : spec.max == null ? `at least ${spec.min}` : `${spec.min} to ${spec.max}`;
          }
        }
        if (allowed) out.push({ where, type: inst.type, option: name, value: v, allowed,
          message: `${where}, ${inst.type}: ${name} ${fmt(v)} is not allowed (${allowed})` });
      }
      for (const slot of meta.containers || []) {
        const tabs = inst[slot.name];
        if (!Array.isArray(tabs)) continue;
        tabs.forEach((tab, i) => walk(tab?.instruments, `${where} > ${tab?.label || `${slot.name} ${i + 1}`}`));
      }
    }
  };
  for (const [name, sc] of Object.entries(doc?.screens || {})) walk(sc?.instruments, name);
  return out;
}
