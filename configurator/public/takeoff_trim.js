// SPDX-License-Identifier: AGPL-3.0-or-later
// The aircraft profile's takeoff trim range (TRIMIND1, pyEfis#1019,
// fix-gateway#791 and its doc/trim_keys.md).
//
// values["TRIMP.takeoffLow"] / values["TRIMP.takeoffHigh"], and the same on
// TRIMR and TRIMY: the trim position range to set for takeoff, on the trim
// key's own scale, percent of the travel from neutral to the stop on that
// side, -100 to 100, positive nose up, right wing down and nose right.
//   * They are fix-gateway aux on the trim keys, as the V-speeds are on IAS,
//     so aircraft.ini carries them like any other value
//     (public/aircraft_ini.js); pyEfis's trim-style bar gauge draws a green
//     band between them.
//   * Blank is unset, and unset is valid: no band. The gauge draws the band
//     only when both ends are set and low is below high, so a pair out of
//     order is refused, and one end on its own is a warning.
//
// One module, two callers: the aircraft page and the Worker (the save check
// in src/aircraft_profile.ts), so the form refuses exactly what the save does.
//
// Pure, no imports, never throws.

// The trim keys, in the order the page shows them, with the direction a
// positive value means (fix-gateway database/trims.yaml).
export const TRIM_AXES = [
  { key: "TRIMP", label: "Pitch", plus: "nose up", minus: "nose down" },
  { key: "TRIMR", label: "Roll", plus: "right wing down", minus: "left wing down" },
  { key: "TRIMY", label: "Yaw", plus: "nose right", minus: "nose left" },
];

// The trim keys' range in fix-gateway, which the takeoff range lies within.
export const TRIM_MIN = -100;
export const TRIM_MAX = 100;

const isObj = (x) => !!x && typeof x === "object" && !Array.isArray(x);
const isNum = (v) => typeof v === "number" && Number.isFinite(v);

// Every rule the takeoff ranges break, as a user-facing line; [] when every
// range is valid or unset. `mark`, when given, is called with the value key
// ("TRIMP.takeoffLow") of every field an error names.
export function takeoffTrimErrors(values, mark) {
  const V = isObj(values) ? values : {};
  const errs = [];
  for (const { key, label } of TRIM_AXES) {
    const lk = `${key}.takeoffLow`, hk = `${key}.takeoffHigh`, lo = V[lk], hi = V[hk];
    for (const [k, v, end] of [[lk, lo, "low"], [hk, hi, "high"]]) {
      if (v === undefined || !isNum(v)) continue;
      if (v < TRIM_MIN || v > TRIM_MAX) {
        errs.push(`${label} takeoff trim ${end} end (${v}%) must be ${TRIM_MIN} to ${TRIM_MAX}%`);
        mark?.(k);
      }
    }
    if (isNum(lo) && isNum(hi) && !(lo < hi)) {
      errs.push(`${label} takeoff trim: the low end (${lo}%) must be below the high end (${hi}%)`);
      mark?.(lk); mark?.(hk);
    }
  }
  return errs;
}

// What to check before saving, not a refusal: an axis with only one end set
// draws no band on the display.
export function takeoffTrimWarnings(values) {
  const V = isObj(values) ? values : {};
  const out = [];
  for (const { key, label } of TRIM_AXES) {
    const lo = isNum(V[`${key}.takeoffLow`]), hi = isNum(V[`${key}.takeoffHigh`]);
    if (lo !== hi)
      out.push(`${label} takeoff trim has only its ${lo ? "low" : "high"} end set: the display draws no band until both are`);
  }
  return out;
}
