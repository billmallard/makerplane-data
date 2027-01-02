// SPDX-License-Identifier: AGPL-3.0-or-later
// Device preferences derived from the project's aircraft profile (#108).
//
// The aircraft profile is per PROJECT; the panel YAML is per DEVICE. The few
// profile settings the device itself must honour at boot (today only the
// altimeter-setting unit) are delivered by appending a top-level
// `preferences:` block to the served panel YAML. pyefis-data config-pull
// merges its `units` into the device's preferences.yaml.custom, which pyEfis
// reads as `units: {<unit group>: <unit>}`.
//
// The profile's minimum runway (NRSTRWY1, billmallard/pyEfis#778) rides in the
// same block as `nearest: {min_runway_ft: N}`; pyEfis dims a nearest airport
// whose longest runway is shorter. A display preference, not a FIX key.
//
// The profile's aircraft category (NRSTHELI1, billmallard/pyEfis#849) rides
// there too, as `aircraft: {category: fixed_wing|rotorcraft}`, its own
// top-level key and never inside `nearest` (config-pull refuses a `nearest`
// holding anything but min_runway_ft). pyEfis leaves heliports off a
// fixed-wing aircraft's nearest-airport list.
//
// The aircraft's ownship address (P3f, AER-5458) rides the same way, as a
// top-level `fixgw:` block: config-pull writes its one key into
// fix-gateway's preferences.yaml.custom, where the stratux traffic writer
// reads it when its own connection setting is blank.
//
// The aircraft's parameter values (ACINI1, AER-5993) ride in the same block
// as `aircraft_ini`, the compiled init_data file (public/aircraft_ini.js, the
// compiler the page's Download button runs), with its `aircraft_ini_sha256`.
// config-pull checks the hash, dry-runs the file through fix-gateway's own
// loader, and installs it as init_data/aircraft.ini, listed last in
// fix-gateway's default.yaml (docs/canfix_configurator.md section 7).
//
// The intercom section (AUD3, public/intercom.js) rides there too, as
// `intercom: {stations, mixer}`, plus `aux_duck_db` when the profile sets
// it. config-pull turns on fix-gateway's audio plugin with that mixer, sets
// its headset station count `h` and, when given, its AUX duck depth
// (`audio_aux_duck`, AUD3b), in fix-gateway's preferences.yaml.custom.
//
// The transponder section (XPDR4, public/transponder.js) rides there too, as
// `xpdr: {vfr_code: "dddd"}`, quoted so a code with leading zeros stays the
// code. config-pull writes it as `vfr_code` in the `xpdr:` block of
// fix-gateway's connections/xplane.yaml, the code the VFR key sets.
//
// The internet traffic section (TFCNET7, public/internet_traffic.js) rides
// there too when it is enabled, as `tfcnet: {provider, radius_nm}`, plus the
// pilot's `api_key` for adsb.lol. config-pull turns on fix-gateway's tfcnet
// plugin (`enabled: TFCNET: true` in its preferences.yaml.custom) and writes
// the three settings into connections/tfcnet.yaml.custom, the overlay
// fix-gateway lays over the shipped connection file.
//
// The Performance section's glide numbers (GLIDE4) ride there too, as
// `glide_ratio`, `glide_arrival_height_ft` and `glide_turn_bank_deg`, each
// only when set: the names fix-gateway's glide plugin reads from its top-level
// preferences. config-pull writes each as a marked top-level line of
// fix-gateway's preferences.yaml.custom, as it does the ownship address. The
// fourth, best-glide speed, is IAS.Vg in aircraft_ini.
//
// The Performance section's autopilot vertical-speed limits (VSLIM2) ride
// there too, as `ap_max_descent_fpm` and `ap_max_climb_fpm`, each only when
// set: top-level preference names, written by config-pull the way the glide
// numbers are. Unset, fix-gateway keeps its own limits (VSLIM1, 2,500 fpm down
// and 4,000 fpm up), so no default is served.
//
// The Performance section's cruise numbers (FUELRING3) ride there too, as
// `fuel: {cruise_ff_gph, cruise_tas_kt}`, only when both are set: the names
// fix-gateway's fuel plugin reads from its connection config (FUELRING2),
// which takes both or neither. config-pull writes them into
// connections/fuel.yaml.custom, the overlay fix-gateway lays over the shipped
// connection file. The reserves and the alternate allowance are stored and
// not delivered until the plugin reads them (FUELRING6, FUELRING8).
//
// The profile itself (WEB5, makerplane-data#334; docs/canfix_configurator.md
// section 8a) rides as a top-level `profile:` block: the active version's
// JSON document with its schema version, version number and sha256.
// config-pull writes it as aircraft_profile.json beside the panel config, so
// the aircraft carries its own definition and not only the values compiled
// from it.
//
// Pure functions, so node:test can load this file directly.

import { ownshipAddress } from "./ownship.ts";
import { AP_VS_LIMITS } from "./aircraft_profile.ts";
import { resolveAircraftRefs } from "./aircraft_refs.ts";
import { refreshPanelBindings } from "./panel_bindings.ts";
import { FALLBACK_REFS, type RefTable } from "../public/aircraft_refs.js";
import { aircraftIniLines, buildAircraftIni } from "../public/aircraft_ini.js";
import { deviceIntercom, type Intercom } from "../public/intercom.js";
import { deviceTransponder, type Transponder } from "../public/transponder.js";
import { deviceInternetTraffic, type InternetTraffic } from "../public/internet_traffic.js";
import { injectMainRoles, type MainRoles } from "./device_roles.ts";
import { DESCRIPTIONS_BLOCK, descriptionsBlock } from "./instrument_descriptions.ts";
import { AIRCRAFT_CATEGORIES } from "./aircraft_profile.ts";

export const BARO_UNITS = ["inHg", "hPa"] as const;
export type BaroUnit = (typeof BARO_UNITS)[number];

export interface DevicePreferences {
  units?: { Pressure?: BaroUnit };
  nearest?: { min_runway_ft: number };
  aircraft?: { category: AircraftCategory };
}

export type AircraftCategory = (typeof AIRCRAFT_CATEGORIES)[number];

// The device-relevant subset of an aircraft profile (a JSON string from D1, or
// an already-parsed object). Never throws: a missing/unparseable profile or an
// unknown value yields {} -- "the configurator does not manage this", which the
// device reads as "remove only what config-pull itself set earlier". Each key
// is independent: a profile with a minimum runway and no baro unit serves
// `nearest` alone.
//
// min_runway_ft is served in whole feet, rounded UP: runway lengths are whole
// feet, and for a whole number L, L < v exactly when L < ceil(v), so the
// rounding dims the same runways the stored value would. An integer also
// reaches PyYAML as an int, where a JS float could print as `1e+21`, which
// YAML 1.1 reads as a string. A value that is not a number above 0, or rounds
// past a safe integer, is not served.
//
// Every profile serves a category: the stored one, or fixed_wing when it has
// none (saved before the field existed) or one the save would refuse -- the
// aircraft page loads both as fixed_wing too (Bill, AER-7901). Only a project
// with no profile, or an unparseable one, serves no category, and that device
// keeps its full nearest list.
export function devicePreferences(profile: unknown): DevicePreferences {
  let doc: unknown = profile;
  if (typeof doc === "string") {
    try { doc = JSON.parse(doc); } catch { return {}; }
  }
  if (!doc || typeof doc !== "object" || Array.isArray(doc)) return {};
  const meta = (doc as { meta?: unknown }).meta;
  const cat = meta && typeof meta === "object" ? (meta as { category?: unknown }).category : undefined;
  const aircraft = {
    category: typeof cat === "string" && (AIRCRAFT_CATEGORIES as readonly string[]).includes(cat)
      ? cat as AircraftCategory : "fixed_wing" as AircraftCategory,
  };
  if (!meta || typeof meta !== "object") return { aircraft };
  const out: DevicePreferences = {};
  const baro = (meta as { baro_unit?: unknown }).baro_unit;
  if (typeof baro === "string" && (BARO_UNITS as readonly string[]).includes(baro))
    out.units = { Pressure: baro as BaroUnit };
  const perf = (meta as { performance?: unknown }).performance;
  const rwy = perf && typeof perf === "object" && !Array.isArray(perf)
    ? (perf as { min_runway_ft?: unknown }).min_runway_ft : undefined;
  if (typeof rwy === "number" && Number.isFinite(rwy) && rwy > 0
      && Number.isSafeInteger(Math.ceil(rwy)))
    out.nearest = { min_runway_ft: Math.ceil(rwy) };
  out.aircraft = aircraft;
  return out;
}

// The fix-gateway settings derived from the profile: the traffic writer's
// ownship_address (six upper-case hex digits) when the profile sets a
// registration or address, and the compiled aircraft.ini when the profile
// holds at least one value. A profile with no values sends no file, and the
// device keeps whatever it has (an absent key means "not managed", the way
// an absent block always has). The intercom section when the profile has
// one, the transponder's VFR code when the profile sets it, and the internet
// traffic settings when the profile turns it on. {} when none
// applies -- never throws.
export interface DeviceFixgw {
  ownship_address?: string;
  glide_ratio?: number;
  glide_arrival_height_ft?: number;
  glide_turn_bank_deg?: number;
  ap_max_descent_fpm?: number;
  ap_max_climb_fpm?: number;
  fuel?: Fuel;
  aircraft_ini?: string;
  intercom?: Intercom;
  xpdr?: Transponder;
  tfcnet?: InternetTraffic;
}

// The delivered file's header. No date or profile version: either would make
// a save that changes no value a new file, and so a fix-gateway restart.
export const AIRCRAFT_INI_HEADER = [
  "aircraft.ini -- compiled by the pyEfis configurator from this aircraft's profile.",
  "Installed by pyefis-data config-pull, which replaces it on the next pull:",
  "edit the profile, not this file. Values are FIX-database native units.",
  "VERIFY AGAINST YOUR POH.",
];

// The glide plugin's preference names (fix-gateway plugins/glide, GLIDE3),
// which are also the Performance section's field names.
export const GLIDE_PREFS = ["glide_ratio", "glide_arrival_height_ft", "glide_turn_bank_deg"] as const;

// The glide numbers the profile sets, as fix-gateway reads them. A value the
// save would refuse is not served, and nor is one whose decimal form PyYAML
// would not read back as a number (1e-7, which YAML 1.1 reads as a string).
// No default for any (D3), and no margin: each is served as stored.
function deviceGlide(meta: unknown): Partial<Record<(typeof GLIDE_PREFS)[number], number>> {
  const perf = meta && typeof meta === "object" ? (meta as { performance?: unknown }).performance : undefined;
  const out: Partial<Record<(typeof GLIDE_PREFS)[number], number>> = {};
  if (!perf || typeof perf !== "object" || Array.isArray(perf)) return out;
  for (const k of GLIDE_PREFS) {
    const v = (perf as Record<string, unknown>)[k];
    if (typeof v !== "number" || !Number.isFinite(v) || v <= 0) continue;
    if (k === "glide_turn_bank_deg" && v >= 90) continue;
    if (/^\d+(\.\d+)?$/.test(String(v))) out[k] = v;
  }
  return out;
}

// The autopilot's vertical-speed limits (VSLIM2), as fix-gateway reads them:
// each only when set, inside AP_VS_LIMITS, and a plain decimal, by the same
// rules as deviceGlide.
export const AP_VS_PREFS = ["ap_max_descent_fpm", "ap_max_climb_fpm"] as const;
function deviceVsLimits(meta: unknown): Partial<Record<(typeof AP_VS_PREFS)[number], number>> {
  const perf = meta && typeof meta === "object" ? (meta as { performance?: unknown }).performance : undefined;
  const out: Partial<Record<(typeof AP_VS_PREFS)[number], number>> = {};
  if (!perf || typeof perf !== "object" || Array.isArray(perf)) return out;
  for (const k of AP_VS_PREFS) {
    const v = (perf as Record<string, unknown>)[k];
    const [lo, hi] = AP_VS_LIMITS[k];
    if (typeof v !== "number" || !Number.isFinite(v) || v < lo || v > hi) continue;
    if (/^\d+(\.\d+)?$/.test(String(v))) out[k] = v;
  }
  return out;
}

// The fuel plugin's cruise numbers (fix-gateway plugins/fuel, FUELRING2),
// which are also the Performance section's field names.
export const FUEL_PREFS = ["cruise_ff_gph", "cruise_tas_kt"] as const;
export type Fuel = Record<(typeof FUEL_PREFS)[number], number>;

// The cruise numbers, as the fuel plugin reads them: both or neither, since
// the plugin takes one without the other as no planned basis at all. The same
// rules as deviceGlide: a value the save would refuse, or one PyYAML would not
// read back as a number, is not served, and none has a default.
function deviceFuel(meta: unknown): Fuel | null {
  const perf = meta && typeof meta === "object" ? (meta as { performance?: unknown }).performance : undefined;
  if (!perf || typeof perf !== "object" || Array.isArray(perf)) return null;
  const out: Partial<Fuel> = {};
  for (const k of FUEL_PREFS) {
    const v = (perf as Record<string, unknown>)[k];
    if (typeof v !== "number" || !Number.isFinite(v) || v <= 0 || !/^\d+(\.\d+)?$/.test(String(v)))
      return null;
    out[k] = v;
  }
  return out as Fuel;
}

export function deviceFixgw(profile: unknown): DeviceFixgw {
  let doc: unknown = profile;
  if (typeof doc === "string") {
    try { doc = JSON.parse(doc); } catch { return {}; }
  }
  if (!doc || typeof doc !== "object" || Array.isArray(doc)) return {};
  const out: DeviceFixgw = {};
  const addr = ownshipAddress((doc as { meta?: unknown }).meta);
  if (addr !== null) out.ownship_address = addr;
  Object.assign(out, deviceGlide((doc as { meta?: unknown }).meta));
  Object.assign(out, deviceVsLimits((doc as { meta?: unknown }).meta));
  const fuel = deviceFuel((doc as { meta?: unknown }).meta);
  if (fuel !== null) out.fuel = fuel;
  if (aircraftIniLines(doc).length) out.aircraft_ini = buildAircraftIni(doc, AIRCRAFT_INI_HEADER);
  const intercom = deviceIntercom((doc as { meta?: unknown }).meta);
  if (intercom !== null) out.intercom = intercom;
  const xpdr = deviceTransponder((doc as { meta?: unknown }).meta);
  if (xpdr !== null) out.xpdr = xpdr;
  const tfcnet = deviceInternetTraffic((doc as { meta?: unknown }).meta);
  if (tfcnet !== null) out.tfcnet = tfcnet;
  return out;
}

// The profile document schema version this Worker writes; every saved
// profile so far is version 1 (public/aircraft.html starts each one there).
export const PROFILE_SCHEMA_VERSION = 1;

export interface DeviceProfile {
  schema_version: number;
  version: number;
  json: string;
}

// The profile document the device receives (WEB5): the stored profile,
// re-serialised two-space indented with every non-ASCII character escaped,
// so the YAML literal block carrying it holds only printable ASCII lines
// (PyYAML refuses C1 controls and reads U+0085/U+2028 as line breaks). A
// profile saved before it carried `schema_version` is given the current one.
// `version` is the active profile version. null when the profile is
// missing, unparseable or not an object, or the version is not a positive
// integer -- never throws.
export function deviceProfile(profile: unknown, version: unknown): DeviceProfile | null {
  let doc: unknown = profile;
  if (typeof doc === "string") {
    try { doc = JSON.parse(doc); } catch { return null; }
  }
  if (!doc || typeof doc !== "object" || Array.isArray(doc)) return null;
  const v = typeof version === "string" ? Number(version) : version;
  if (typeof v !== "number" || !Number.isInteger(v) || v < 1) return null;
  const sv = (doc as { schema_version?: unknown }).schema_version;
  if (sv !== undefined && !(typeof sv === "number" && Number.isInteger(sv) && sv >= 1))
    return null;
  const out = sv === undefined ? { schema_version: PROFILE_SCHEMA_VERSION, ...doc } : doc;
  const json = JSON.stringify(out, null, 2)
    .replace(/[\u007f-￿]/g, (ch) => "\\u" + ch.charCodeAt(0).toString(16).padStart(4, "0"))
    + "\n";
  return { schema_version: (out as { schema_version: number }).schema_version, version: v, json };
}

const isEmpty = (p: DevicePreferences) =>
  (!p.units || Object.keys(p.units).length === 0) && !p.nearest && !p.aircraft;

async function sha256Hex(text: string): Promise<string> {
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(buf), (b) => b.toString(16).padStart(2, "0")).join("");
}

const shortHash = async (text: string) => (await sha256Hex(text)).slice(0, 12);

// What GET /device/config serves: the stored panel YAML with its aircraft
// references resolved (aircraft_refs.ts), plus a preferences block and a
// fixgw block when the profile sets them, and the ETag covering all of it.
//
// * A panel with no references is never re-serialised -- the blocks are
//   appended as text, so the user's YAML reaches the device byte-for-byte (a
//   js-yaml load/dump round trip would re-type scalars under YAML 1.2 rules
//   that PyYAML reads as 1.1, e.g. `1e3`).
// * No block and no reference -> ETag stays `"v<n>"`, exactly as before #108.
// * Otherwise -> `"v<n>-p<hash>"`, the hash over the blocks' content and the
//   resolved bindings (not the profile version), so a save that changes
//   nothing the device receives does not make it reinstall and restart, but
//   changing the unit, the address, a referenced tank's label or slot, or a
//   parameter value does. A preferences-only hash is the one #108 served. Since ACINI1 the
//   fixgw block carries the compiled aircraft.ini whenever the profile holds a
//   value, so the hash covers every parameter value: a value change is a
//   new ETag (that is the delivery), and each device whose profile holds values
//   re-pulls once when this ships. `nearest` (NRSTRWY1) is a key after
//   `units` in the preferences JSON, so a profile with no minimum runway
//   keeps the hash it had. `aircraft` (NRSTHELI1) follows `nearest` the
//   same way. Every profile serves a category (fixed_wing when it stores
//   none), so each device whose project has a profile re-pulls once when this
//   ships.
// * `retired` loads the last label of each id the profile no longer has. It
//   is called only when a reference is unbound.
// * `refs` is the reference table from the served schema.json
//   (refsFromSchema); FALLBACK_REFS when it could not be read.
// * A blob that already has its own top-level `preferences:` or `fixgw:` key
//   is served without that block (a duplicate key would be resolved silently
//   by PyYAML).
// * `roles` (DSP1, device_roles.ts) are written into the panel's `main:`
//   block, and the hash covers them, so a device whose node or tone switch
//   changes re-pulls. No roles (a one-device project with nothing set) leaves
//   the body and the ETag exactly as before DSP1.
// * `descriptions` (INS11, instrument_descriptions.ts) are the instrument
//   description files stored with this panel version, {type: text}; they ride
//   as a top-level `instrument_descriptions:` block and the hash covers each
//   file's sha256. None (every panel without a described instrument) leaves
//   the body and the ETag exactly as before INS11.
// * The Tessera MAP page bindings (`databindings:`) are derived again from
//   the stored panel (panel_bindings.ts, AER-9430), so a change to a stock
//   record reaches a panel saved before it. A panel whose stored bindings are
//   already the derived ones is untouched, body and ETag; one that differs
//   serves the derived ones and the hash covers them, so its device re-pulls.
// * `profileVersion` (WEB5) is the active profile's version. With it, the
//   profile document rides as a top-level `profile:` block (deviceProfile).
//   The hash covers the document's sha256 but not the version number, so a
//   save that changes nothing (a new version, the same document) is still a
//   304 and the device keeps the number it last installed. Each device whose
//   project has a profile re-pulls once when this ships, and from then on
//   every change to the profile is a new config.
export async function serveDeviceConfig(
  panelYaml: string,
  version: number | string,
  profile: unknown,
  retired?: () => Promise<Record<string, string>>,
  table: RefTable = FALLBACK_REFS,
  roles: MainRoles = {},
  descriptions: Record<string, string> = {},
  profileVersion: unknown = null,
): Promise<{ body: string; etag: string }> {
  const bound = refreshPanelBindings(panelYaml);
  panelYaml = bound.yaml;
  let refs = resolveAircraftRefs(panelYaml, profile, {}, table);
  if (retired && refs.bindings.some((b) => b.unbound))
    refs = resolveAircraftRefs(panelYaml, profile, await retired(), table);
  const main = injectMainRoles(refs.yaml, roles);
  const panel = main.yaml;
  const withRoles = Object.keys(main.roles).length > 0;
  let prefs = devicePreferences(profile);
  let fixgw = deviceFixgw(profile);
  if (/^preferences\s*:/m.test(panel)) prefs = {};
  if (/^fixgw\s*:/m.test(panel)) fixgw = {};
  if (new RegExp(`^${DESCRIPTIONS_BLOCK}\\s*:`, "m").test(panel)) descriptions = {};
  const doc = /^profile\s*:/m.test(panel) ? null : deviceProfile(profile, profileVersion);
  const described = await descriptionsBlock(descriptions);
  const withPrefs = !isEmpty(prefs);
  const withFixgw = fixgw.ownship_address !== undefined || fixgw.aircraft_ini !== undefined
    || GLIDE_PREFS.some((k) => fixgw[k] !== undefined)
    || AP_VS_PREFS.some((k) => fixgw[k] !== undefined) || fixgw.fuel !== undefined
    || fixgw.intercom !== undefined || fixgw.xpdr !== undefined || fixgw.tfcnet !== undefined;
  const withRefs = refs.bindings.length > 0;
  if (!withPrefs && !withFixgw && !withRefs && !withRoles && !described && !doc && !bound.refreshed) {
    return { body: panel, etag: `"v${version}"` };
  }
  let body = panel.replace(/\s*$/, "\n");
  if (withPrefs) {
    body += "# Aircraft preferences from the configurator's aircraft profile (not part\n"
      + "# of the panel design); pyefis-data config-pull merges these into\n"
      + "# preferences.yaml.custom.\n"
      + "preferences:\n";
    if (prefs.units && Object.keys(prefs.units).length)
      body += "  units:\n"
        + Object.entries(prefs.units).map(([g, u]) => `    ${g}: ${u}\n`).join("");
    if (prefs.nearest)
      body += `  nearest:\n    min_runway_ft: ${prefs.nearest.min_runway_ft}\n`;
    if (prefs.aircraft)
      body += `  aircraft:\n    category: ${prefs.aircraft.category}\n`;
  }
  if (withFixgw) {
    body += "# fix-gateway settings from the aircraft profile; pyefis-data config-pull\n"
      + "# writes them into fix-gateway's config.\n"
      + "fixgw:\n";
    // Quoted: fix-gateway refuses an unquoted address (123456 loads as an int).
    if (fixgw.ownship_address !== undefined)
      body += `  ownship_address: "${fixgw.ownship_address}"\n`;
    for (const k of GLIDE_PREFS)
      if (fixgw[k] !== undefined) body += `  ${k}: ${fixgw[k]}\n`;
    for (const k of AP_VS_PREFS)
      if (fixgw[k] !== undefined) body += `  ${k}: ${fixgw[k]}\n`;
    if (fixgw.fuel !== undefined)
      body += "  fuel:\n" + FUEL_PREFS.map((k) => `    ${k}: ${fixgw.fuel![k]}\n`).join("");
    if (fixgw.intercom !== undefined)
      body += `  intercom:\n    stations: ${fixgw.intercom.stations}\n`
        + `    mixer: ${fixgw.intercom.mixer}\n`
        + (fixgw.intercom.aux_duck_db !== undefined
          ? `    aux_duck_db: ${fixgw.intercom.aux_duck_db}\n` : "");
    // Quoted: YAML 1.1 reads an unquoted 0017 as the octal number 15.
    if (fixgw.xpdr !== undefined)
      body += `  xpdr:\n    vfr_code: "${fixgw.xpdr.vfr_code}"\n`;
    // Quoted: a provider or key is a string, never a number or a boolean.
    if (fixgw.tfcnet !== undefined)
      body += `  tfcnet:\n    provider: "${fixgw.tfcnet.provider}"\n`
        + `    radius_nm: ${fixgw.tfcnet.radius_nm}\n`
        + (fixgw.tfcnet.api_key !== undefined ? `    api_key: "${fixgw.tfcnet.api_key}"\n` : "");
    if (fixgw.aircraft_ini !== undefined) {
      // A literal block: the compiler ends the file in one newline and never a
      // blank line, which is exactly what `|` (clip) reads back.
      body += `  aircraft_ini_sha256: "${await sha256Hex(fixgw.aircraft_ini)}"\n`
        + "  aircraft_ini: |\n" + fixgw.aircraft_ini.split("\n").slice(0, -1)
          .map((l) => (l ? "    " + l : "")).join("\n") + "\n";
    }
  }
  body += described;
  const docSha = doc ? await sha256Hex(doc.json) : "";
  if (doc) {
    // A literal block, as for aircraft_ini: the document ends in one newline
    // and has no blank line, so `|` (clip) reads it back byte for byte.
    body += "# The aircraft profile document; pyefis-data config-pull writes `json`\n"
      + "# as aircraft_profile.json beside the panel config.\n"
      + `profile:\n  schema_version: ${doc.schema_version}\n  version: ${doc.version}\n`
      + `  sha256: "${docSha}"\n  json: |\n`
      + doc.json.split("\n").slice(0, -1).map((l) => "    " + l).join("\n") + "\n";
  }
  let block = withRoles
    ? JSON.stringify({ preferences: prefs, fixgw, refs: refs.bindings, main: main.roles })
    : withRefs ? JSON.stringify({ preferences: prefs, fixgw, refs: refs.bindings })
    : withFixgw ? JSON.stringify({ preferences: prefs, fixgw }) : JSON.stringify(prefs);
  // Appended, so every hash served before INS11 is unchanged.
  if (described) {
    const shas = await Promise.all(Object.keys(descriptions).sort()
      .map(async (t) => [t, await sha256Hex(descriptions[t])]));
    block += JSON.stringify({ descriptions: Object.fromEntries(shas) });
  }
  // Appended too, so every hash served before WEB5 is unchanged.
  if (doc) block += JSON.stringify({ profile: docSha });
  // Appended too (AER-9430), and only when the served bindings differ from the
  // stored ones, so every panel already serving them keeps its hash.
  if (bound.refreshed) block += JSON.stringify({ databindings: bound.refreshed });
  return { body, etag: `"v${version}-p${await shortHash(block)}"` };
}
