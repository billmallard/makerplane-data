// SPDX-License-Identifier: AGPL-3.0-or-later
// The aircraft profile's transponder section (XPDR4, makerplane-data#422;
// fix-gateway doc/transponder_control_spec.md sections 6 and 11).
//
// meta.transponder = { vfr_code: "dddd" }, four digits 0-7.
//   * vfr_code is the code the VFR key sets (the `VFR` verb on XPDRCMD). It is
//     an installation setting of the X-Plane transponder adapter, `vfr_code` in
//     the `xpdr:` block of fix-gateway's connections/xplane.yaml, never a FIX
//     key (Architecture A1, AER-8341). 1200 is the US VFR code; AIM 4-1-20.a.5
//     names 1202, 1255 and 1277 for other flights.
//   * Kept as a string, so a code with leading zeros stays the code: YAML 1.1
//     reads an unquoted 0017 as the octal number 15.
//   * No transponder section means the code is not managed: the device leaves
//     its adapter's setting alone, and fix-gateway's 1200 holds.
//
// One module, two callers: the aircraft page and the Worker (the save check
// in src/aircraft_profile.ts and the served fixgw block in
// src/device_prefs.ts), so the form refuses exactly what the save does.
//
// Pure, no imports, never throws.

// fix-gateway's shipped vfr_code (plugins/xplane/xpdr.py DEFAULT_VFR).
export const TRANSPONDER_VFR_DEFAULT = "1200";

const isObj = (x) => !!x && typeof x === "object" && !Array.isArray(x);

// True when `s` is a transponder code: a string of four digits 0-7.
export function isTransponderCode(s) {
  return typeof s === "string" && /^[0-7]{4}$/.test(s);
}

// Every rule meta.transponder breaks, as a user-facing line; [] when it is
// valid or absent.
export function transponderErrors(meta) {
  if (!isObj(meta) || meta.transponder === undefined) return [];
  const t = meta.transponder;
  if (!isObj(t)) return ["meta.transponder must be an object"];
  const errs = [];
  if (!isTransponderCode(t.vfr_code))
    errs.push("meta.transponder.vfr_code must be four digits, each 0 to 7");
  for (const k of Object.keys(t))
    if (k !== "vfr_code") errs.push(`meta.transponder.${k} is not a setting`);
  return errs;
}

// What the device receives, {vfr_code}, or null when the profile has no valid
// transponder section (the device then leaves the adapter's code alone).
export function deviceTransponder(meta) {
  if (!isObj(meta) || meta.transponder === undefined || transponderErrors(meta).length) return null;
  return { vfr_code: meta.transponder.vfr_code };
}
