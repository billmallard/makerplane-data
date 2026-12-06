// SPDX-License-Identifier: AGPL-3.0-or-later
// The aircraft profile's intercom section (AUD3, makerplane-data#294;
// fix-gateway doc/audio_panel_keys.md sections 2.1, 5.3 and 6.2).
//
// meta.intercom = { stations: 1..8, mixer: "none" | "icom1" | "xplane" }.
//   * stations is fix-gateway's database variable `h`: the per-station audio
//     keys (AUD1RX .. AUD<h>RX and the rest) exist only up to it. Station 1 is
//     the pilot and station 2 the copilot, always; which stations are crew is
//     not a setting (Bill's ruling 1, brief 2.1).
//   * mixer is the `audio` plugin's config, from which the gateway derives
//     AUDPATH (brief 5.3): none (no audio hardware yet), icom1 (the ICOM1
//     panel) or xplane (the sim bench).
//   * No intercom section at all means the aircraft has no managed audio
//     panel: the `audio` plugin is not loaded (brief 6.2).
// Levels and squelch are pilot state on the bus, never profile settings.
//
// One module, two callers: the aircraft page and the Worker (the save check
// in src/aircraft_profile.ts and the served fixgw block in
// src/device_prefs.ts), so the form refuses exactly what the save does.
//
// Pure, no imports, never throws.

export const INTERCOM_MAX_STATIONS = 8;
export const INTERCOM_MIXERS = ["none", "icom1", "xplane"];
// A new section starts here: fix-gateway's shipped `h` (brief 2.1) and no
// audio hardware.
export const INTERCOM_DEFAULT = { stations: 4, mixer: "none" };

const isObj = (x) => !!x && typeof x === "object" && !Array.isArray(x);

// Every rule meta.intercom breaks, as a user-facing line; [] when it is valid
// or absent.
export function intercomErrors(meta) {
  if (!isObj(meta) || meta.intercom === undefined) return [];
  const ic = meta.intercom;
  if (!isObj(ic)) return ["meta.intercom must be an object"];
  const errs = [];
  if (!Number.isInteger(ic.stations) || ic.stations < 1 || ic.stations > INTERCOM_MAX_STATIONS)
    errs.push(`meta.intercom.stations must be a whole number from 1 to ${INTERCOM_MAX_STATIONS}`);
  if (!INTERCOM_MIXERS.includes(ic.mixer))
    errs.push(`meta.intercom.mixer must be one of ${INTERCOM_MIXERS.join(", ")}`);
  for (const k of Object.keys(ic))
    if (k !== "stations" && k !== "mixer") errs.push(`meta.intercom.${k} is not a setting`);
  return errs;
}

// What the device receives, {stations, mixer}, or null when the profile has
// no valid intercom section (the device then leaves its audio alone).
export function deviceIntercom(meta) {
  if (!isObj(meta) || meta.intercom === undefined || intercomErrors(meta).length) return null;
  return { stations: meta.intercom.stations, mixer: meta.intercom.mixer };
}
