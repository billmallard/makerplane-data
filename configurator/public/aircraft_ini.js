// SPDX-License-Identifier: AGPL-3.0-or-later
// aircraft.ini: the aircraft profile's values in fix-gateway's init_data
// dialect (docs/canfix_configurator.md section 7). One compiler, two callers:
// the aircraft page's Download button and GET /device/config
// (src/device_prefs.ts), so the file a builder downloads and the file
// config-pull installs hold the same lines.
//
// fix-gateway's loader (fixgw/server.py) skips blank lines and lines that
// start with '#', and splits every other line on '='. A key the device's
// database does not have stops fix-gateway at startup. So:
//   * comments are '#' -- a ';' line holding an '=' would be read as a key;
//   * only `KEY.aux = <number>` (or `KEY = <number>`) lines are written, with
//     a plain FIX key and a finite number. Anything else in the profile is
//     left out rather than handed to the loader.
//
// Pure, no imports, never throws.

const KEY = /^[A-Za-z0-9]+(\.[A-Za-z0-9]+)?$/;

const CYLINDER = /^(CHT|EGT)(\d+)\.(.+)$/;

// The hottest-cylinder keys (CHTMAXe/EGTMAXe, fix-gateway's compute max over
// the engine's cylinders) follow the every-cylinder values: each aux of
// "CHT1.x"/"EGT1.x" is also CHTMAX1.x/EGTMAX1.x, unless the profile sets that
// aux itself (CYLPROF1, makerplane-data #393). Pseudo-instance level, so the
// page's ordering check and the server's see what the ini will carry.
export function withHottest(values) {
  const out = { ...(values || {}) };
  for (const [fk, v] of Object.entries(values || {})) {
    const m = CYLINDER.exec(fk);
    const hot = m && `${m[1]}MAX${m[2]}.${m[3]}`;
    if (hot && !(typeof out[hot] === "number" && Number.isFinite(out[hot]))) out[hot] = v;
  }
  return out;
}

// The tanks' capacity total, or null: the sum of every tank's capacity
// (contents, not usable: FUELT1, makerplane-data #408), only when every tank
// in a schema-2 meta.fuel has one. One tank without a capacity and no total
// is written, since a sum that leaves a tank out would read short.
export function fuelTotalCapacity(meta) {
  const fuel = meta && meta.fuel;
  const tanks = fuel && fuel.schema === 2 && Array.isArray(fuel.tanks) ? fuel.tanks : [];
  if (!tanks.length) return null;
  let sum = 0;
  for (const t of tanks) {
    const c = t && t.capacity;
    if (typeof c !== "number" || !Number.isFinite(c) || c <= 0) return null;
    sum += c;
  }
  return Math.round(sum * 1e6) / 1e6;
}

// The total gauge's key, FUELQT, as aircraft.ini carries it (FUELT1). Where
// the profile does not set them, and only when there is a capacity total:
// Min 0 and Max the total, and each of lowWarn/lowAlarm the sum of that aux
// over the tanks, when every tank has it. Without these lines fix-gateway
// keeps its stock default.ini total (Max 42, a 2 x 21 gal aircraft) whatever
// the tanks hold. The page writes Min/Max on a tank edit; this also covers a
// profile saved before FUELT1, so its next pull carries the total unedited.
export function withFuelTotal(values, meta) {
  const out = { ...(values || {}) };
  const total = fuelTotalCapacity(meta);
  if (total === null) return out;
  const set = (k) => typeof out[k] === "number" && Number.isFinite(out[k]);
  if (!set("FUELQT.Max")) {
    out["FUELQT.Max"] = total;
    if (!set("FUELQT.Min")) out["FUELQT.Min"] = 0;
  }
  for (const aux of ["lowWarn", "lowAlarm"]) {
    if (set(`FUELQT.${aux}`)) continue;
    let sum = 0, all = true;
    for (const t of meta.fuel.tanks) {
      const v = Number.isInteger(t.slot) ? out[`FUELQ${t.slot}.${aux}`] : undefined;
      if (typeof v === "number" && Number.isFinite(v)) sum += v; else { all = false; break; }
    }
    if (all) out[`FUELQT.${aux}`] = Math.round(sum * 1e6) / 1e6;
  }
  return out;
}

// "CHT1.x"/"EGT1.x" pseudo-instances -> CHT11..CHT1c for the profile's
// cylinder count, and CHTMAX1.x/EGTMAX1.x where not set (withHottest); every
// other key passes through. No cylinder count, no cylinder or follow lines.
export function expandCylinders(values, cylinders) {
  const out = {};
  const n = Number.isInteger(cylinders) && cylinders > 0 ? cylinders : 0;
  for (const [fk, v] of Object.entries(n ? withHottest(values) : values || {})) {
    const m = CYLINDER.exec(fk);
    if (m) {
      for (let c = 1; c <= n; c++) out[`${m[1]}${m[2]}${c}.${m[3]}`] = v;
    } else out[fk] = v;
  }
  return out;
}

// The Performance section's best-glide speed (PERF1) as IAS.Vg, fix-gateway's
// best-glide aux (GLIDE2), which its glide plugin reads (GLIDE4). Knots, IAS's
// native unit, as stored. No speed, no line: Vg has no default (D3). It is
// the section's number, over any IAS.Vg in the values.
export function withBestGlide(values, meta) {
  const out = { ...(values || {}) };
  const perf = meta && meta.performance;
  const vg = perf && typeof perf === "object" ? perf.best_glide_kt : undefined;
  if (typeof vg === "number" && Number.isFinite(vg) && vg > 0) out["IAS.Vg"] = vg;
  return out;
}

// The value lines, sorted by key, a blank line between FIX instances. Never
// starts or ends with a blank line.
export function aircraftIniLines(profile) {
  const p = profile && typeof profile === "object" ? profile : {};
  const values = p.values && typeof p.values === "object" && !Array.isArray(p.values) ? p.values : {};
  const meta = p.meta && typeof p.meta === "object" ? p.meta : {};
  const vals = expandCylinders(withBestGlide(withFuelTotal(values, meta), meta), meta.cylinders);
  const lines = [];
  let prev = null;
  for (const fk of Object.keys(vals).sort()) {
    const v = vals[fk];
    if (!KEY.test(fk) || typeof v !== "number" || !Number.isFinite(v)) continue;
    const inst = fk.split(".")[0];
    if (prev !== null && inst !== prev) lines.push("");
    prev = inst;
    lines.push(`${fk} = ${v}`);
  }
  return lines;
}

// The whole file: `header` lines (each made a '#' comment), a blank line, the
// values. Ends in exactly one newline, never a blank line, so it survives a
// YAML literal block (`|`, clip) byte for byte.
export function buildAircraftIni(profile, header) {
  const head = (header || []).map((h) => "# " + String(h).replace(/[\r\n]+/g, " "));
  const body = aircraftIniLines(profile);
  const lines = body.length ? [...head, "", ...body] : head;
  return lines.length ? lines.join("\n") + "\n" : "";
}
