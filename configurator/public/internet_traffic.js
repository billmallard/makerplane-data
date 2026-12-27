// SPDX-License-Identifier: AGPL-3.0-or-later
// The aircraft profile's internet traffic section (TFCNET7,
// makerplane-data#442; fix-gateway doc/plugins/tfcnet.md, the TFCNET2 plugin).
//
// meta.internet_traffic = { enabled: boolean, provider: "adsb.fi" | "adsb.lol",
//                           radius_nm: 1..250, api_key?: string }.
//   * enabled turns fix-gateway's `tfcnet` plugin on (`TFCNET: true` under
//     `enabled:` in its preferences.yaml.custom). The plugin ships off; a
//     section with enabled false keeps the pilot's choices and sends nothing,
//     the same as no section.
//   * provider: adsb.fi open data is the default, adsb.lol the backup (Bill's
//     TFCNET5 ruling, 2026-12-22). adsb.fi is for personal, non-commercial use
//     and asks for its citation (TFCNET_CITATION) wherever its data is shown.
//   * radius_nm is the query radius round ownship, 1 to 250 nm as the plugin
//     takes it; the traffic block keeps the 32 nearest.
//   * api_key is the pilot's own adsb.lol key (sent by the plugin as
//     x-api-key): without one adsb.lol allows a poll every 173 s, too slow to
//     show traffic. Kept when the provider is adsb.fi, which takes none, but
//     only sent to the device with adsb.lol. Letters, digits and . _ ~ + / = :
//     -, so it rides as one quoted YAML scalar.
//   * One traffic source per installation: config-pull refuses to turn the
//     plugin on beside a stratux plugin running with traffic: true, the check
//     fix-gateway itself makes at start. The configurator cannot see that
//     plugin, so the refusal is the device's.
//
// One module, two callers: the aircraft page and the Worker (the save check
// in src/aircraft_profile.ts and the served fixgw block in
// src/device_prefs.ts), so the form refuses exactly what the save does.
//
// Pure, no imports, never throws.

export const TFCNET_PROVIDERS = ["adsb.fi", "adsb.lol"];
// fix-gateway's shipped connections/tfcnet.yaml.
export const TFCNET_DEFAULT = { enabled: false, provider: "adsb.fi", radius_nm: 40 };
export const TFCNET_RADIUS_MIN = 1;
export const TFCNET_RADIUS_MAX = 250;
export const TFCNET_KEY_MAX = 256;
// adsb.fi's terms ask for this wherever its data is shown.
export const TFCNET_CITATION = "Traffic data: adsb.fi, https://adsb.fi";

const KEY = /^[A-Za-z0-9._~+/=:-]+$/;
const KNOWN = ["enabled", "provider", "radius_nm", "api_key"];
const isObj = (x) => !!x && typeof x === "object" && !Array.isArray(x);

// Every rule meta.internet_traffic breaks, as a user-facing line; [] when it
// is valid or absent.
export function internetTrafficErrors(meta) {
  if (!isObj(meta) || meta.internet_traffic === undefined) return [];
  const t = meta.internet_traffic;
  if (!isObj(t)) return ["meta.internet_traffic must be an object"];
  const errs = [];
  if (typeof t.enabled !== "boolean")
    errs.push("meta.internet_traffic.enabled must be true or false");
  if (!TFCNET_PROVIDERS.includes(t.provider))
    errs.push(`meta.internet_traffic.provider must be one of ${TFCNET_PROVIDERS.join(", ")}`);
  if (!Number.isInteger(t.radius_nm) || t.radius_nm < TFCNET_RADIUS_MIN
      || t.radius_nm > TFCNET_RADIUS_MAX)
    errs.push(`meta.internet_traffic.radius_nm must be a whole number of nm from `
              + `${TFCNET_RADIUS_MIN} to ${TFCNET_RADIUS_MAX}`);
  if (t.api_key !== undefined
      && !(typeof t.api_key === "string" && t.api_key.length <= TFCNET_KEY_MAX && KEY.test(t.api_key)))
    errs.push(`meta.internet_traffic.api_key must be up to ${TFCNET_KEY_MAX} letters, digits `
              + "and . _ ~ + / = : -");
  for (const k of Object.keys(t))
    if (!KNOWN.includes(k)) errs.push(`meta.internet_traffic.${k} is not a setting`);
  return errs;
}

// What the device receives, {provider, radius_nm} plus api_key for adsb.lol
// when the profile sets one, or null when the section is absent, invalid or
// not enabled (the device then turns off what config-pull turned on).
export function deviceInternetTraffic(meta) {
  if (!isObj(meta) || meta.internet_traffic === undefined
      || internetTrafficErrors(meta).length || meta.internet_traffic.enabled !== true) return null;
  const t = meta.internet_traffic;
  const out = { provider: t.provider, radius_nm: t.radius_nm };
  if (t.provider === "adsb.lol" && t.api_key) out.api_key = t.api_key;
  return out;
}
