// SPDX-License-Identifier: AGPL-3.0-or-later
// refreshPanelBindings: the served panel YAML with its Tessera MAP page
// bindings derived again from the panel itself (AER-9430). The derivation is
// public/panel_bindings.js, the one the editor's save runs; this file only
// adds the YAML around it.
//
// A save writes the bindings into the stored version, so before AER-9430 a
// change to a stock record (makerplane-data#517: MAPSTYLE 1, 2 -> 1, 3)
// reached a device only after someone saved its panel again. Deriving at
// serve time delivers it on the next pull.
//
// Imported by device_prefs.ts, so node:test can load it directly.

import yaml from "js-yaml";
import { PAGE, panelDatabindings, type PanelBinding } from "../public/panel_bindings.js";

const PAGE_KEYS = new Set(PAGE.map((b) => `TSBTN{id}${b.slot}`));

// * A panel that names neither a moving map nor a `databindings:` key is
//   returned as the same text, unparsed.
// * Otherwise the stored `databindings:` records for the MAP page's slots
//   (TSBTN{id}53..63, 66..68) are replaced by the ones the panel's maps imply,
//   and every other record is kept as stored, after them. The editor stores
//   only page records, so an editor-saved panel serves exactly what a save
//   today would write.
// * When that is what is stored already (every panel saved since the last
//   change to the stock records), the stored text is served byte for byte
//   and `refreshed` is null, so its ETag does not move.
// * Otherwise the panel is dumped the way the editor saves it (js-yaml,
//   lineWidth 100, noRefs), keeping the leading comment block (the layout
//   advisory, LAYADV1), and `refreshed` is the list served, for the ETag.
// * A panel that does not parse is returned unchanged: the device's own
//   validation judges it.
export function refreshPanelBindings(panelYaml: string): { yaml: string; refreshed: unknown[] | null } {
  const same = { yaml: panelYaml, refreshed: null };
  if (!/moving_map/.test(panelYaml) && !/^databindings\s*:/m.test(panelYaml)) return same;
  let doc: unknown;
  try { doc = yaml.load(panelYaml); } catch { return same; }
  if (!doc || typeof doc !== "object" || Array.isArray(doc)) return same;
  const d = doc as Record<string, unknown>;
  const stored = d.databindings;
  // A `databindings:` that is not a list is left for the device to judge.
  if (stored !== undefined && stored !== null && !Array.isArray(stored)) return same;
  const own = (Array.isArray(stored) ? stored : []).filter((r) =>
    !(r && typeof r === "object" && PAGE_KEYS.has(String((r as Record<string, unknown>).key))));
  const want: unknown[] = [...panelDatabindings(d.screens) as PanelBinding[], ...own];
  if (JSON.stringify(stored === undefined || stored === null ? [] : stored) === JSON.stringify(want)) return same;
  if (want.length) d.databindings = want;
  else delete d.databindings;
  const head = /^(?:[ \t]*(?:#[^\n]*)?\n)*/.exec(panelYaml)![0];
  return { yaml: head + yaml.dump(d, { lineWidth: 100, noRefs: true }), refreshed: want };
}
