// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// The data bindings a panel implies (BINDPANEL1, makerplane-data#331), in one
// module the editor loads at boot and the Worker imports. The editor writes
// them into each save; GET /device/config derives them again from the served
// panel (src/panel_bindings.ts, AER-9430), so a change to a stock record here
// reaches every device on its next pull, not only the panels saved since.
// Until AER-9430 this lived only inside editor.html, and a panel saved before
// makerplane-data#517 kept serving `MAPSTYLE, 1, 2` until someone saved it.
//
// The Tessera MAP page's keys write MAPAIRPORTS..MAPGLIDE, MAPSTYLE, MAPRADAR,
// MAPMETAR, MAPORIENT and MAPNDMODE, and only a moving map following those
// keys gives a press meaning. Each binding rides with the panel when some map
// on it follows the key the binding writes, so a panel without the map carries
// none. config-pull writes them as databindings/managed.yaml, the layer between
// pyEfis's stock bindings and the builder's own. {id} is left for the device
// (its nodeID). The records are pyEfis's stock ones, unchanged.
//
// Pure, no imports, never throws.

// pyEfis's pilot-toggle layers, on <layer_keys><ID>.
const LAYERS = ["AIRPORTS", "FIXES", "NAVAIDS", "AIRWAYS", "ROADS", "RIVERS",
  "TRAFFIC", "AIRSPACE", "GLIDE"];
const DIRECT = ["map_style_key", "nexrad_key", "flight_category_key", "orientation_key", "nd_mode_key"];
const toggle = (slot, key) => ({ slot, key, action: "toggle bit", args: key });
const wrap = (slot, key, args) => ({ slot, key, action: "change value wrap", args });

// databindings/stock.yaml, TSBTN{id}53..63 and 66..68.
export const PAGE = [
  toggle(53, "MAPAIRPORTS"), toggle(54, "MAPFIXES"), toggle(55, "MAPNAVAIDS"),
  toggle(56, "MAPAIRWAYS"), toggle(57, "MAPROADS"), toggle(58, "MAPRIVERS"),
  wrap(59, "MAPSTYLE", "MAPSTYLE, 1, 3"), toggle(60, "MAPRADAR"), toggle(61, "MAPMETAR"),
  toggle(62, "MAPTRAFFIC"), toggle(63, "MAPAIRSPACE"),
  wrap(66, "MAPORIENT", "MAPORIENT, 1, 2"),
  wrap(67, "MAPNDMODE", "MAPNDMODE, 1, 3, skip 1 while MAPORIENT 1"),
  toggle(68, "MAPGLIDE"),
];

// The bindings for `screens`, the native document's `screens:` map (any
// container pages included): [{key, condition, action, args}], in slot order.
export function panelDatabindings(screens) {
  const followed = new Set();
  const walk = (node) => {
    if (Array.isArray(node)) { node.forEach(walk); return; }
    if (!node || typeof node !== "object") return;
    if (node.type === "moving_map" && node.options && typeof node.options === "object") {
      const o = node.options;
      if (typeof o.layer_keys === "string" && o.layer_keys) for (const id of LAYERS) followed.add(o.layer_keys + id);
      for (const k of DIRECT) if (typeof o[k] === "string" && o[k]) followed.add(o[k]);
    }
    Object.values(node).forEach(walk);
  };
  walk(Object.values(screens && typeof screens === "object" ? screens : {}));
  return PAGE.filter((b) => followed.has(b.key)).map((b) =>
    ({ key: `TSBTN{id}${b.slot}`, condition: true, action: b.action, args: b.args }));
}
