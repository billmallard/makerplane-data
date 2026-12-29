// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// Drafts, the version a device is served, and what a draft would change
// (AGCFG1d, makerplane-data#449). The editor and the aircraft page both load
// this module; it holds no rule logic, only the words for a version list and
// a line diff. Which version is active is the Worker's (AGCFG1c): the editor
// reads it from x-config-version / x-active-version, the aircraft page from
// GET /api/projects/:id/aircraft/versions.

// One saved version: `state` is "active" (what the device is served),
// "draft" (saved after the active one, or with none active: the device has
// never seen it), or "earlier" (older than the active one).
function stateOf(version, active) {
  if (version === active) return "active";
  return active == null || version > active ? "draft" : "earlier";
}

// A device's panel versions, newest first. Versions are numbered 1..latest
// with no gaps (nextConfigVersion; nothing deletes one version), so the two
// numbers the Worker names are the whole list.
export function deviceVersions(latest, active) {
  const out = [];
  for (let v = Number(latest) || 0; v >= 1; v--) out.push({ version: v, state: stateOf(v, active ?? null) });
  return out;
}

// A project's aircraft profile versions, newest first, from the rows of
// GET /api/projects/:id/aircraft/versions ({version, active, created_at}).
export function profileVersions(rows) {
  const list = Array.isArray(rows) ? rows : [];
  const on = list.find((r) => Number(r.active) === 1 || r.active === true);
  const active = on ? Number(on.version) : null;
  return list
    .map((r) => ({ version: Number(r.version), state: stateOf(Number(r.version), active), created_at: r.created_at ?? null }))
    .sort((a, b) => b.version - a.version);
}

export function activeOf(versions) {
  const a = versions.find((v) => v.state === "active");
  return a ? a.version : null;
}

// The one line a page shows beside its Save: which version is open and which
// one the aircraft runs. `runs` names who is served it ("device runs" on the
// editor, "devices use" on the aircraft page). `open` is the version loaded
// into the page; null for a page with nothing saved.
export function versionSummary(versions, open, runs = "device runs") {
  if (!versions.length) return "nothing saved yet";
  const active = activeOf(versions);
  const row = versions.find((v) => v.version === open);
  const served = active == null ? `${runs} none yet` : `${runs} v${active}`;
  if (!row) return served;
  if (row.state === "active") return `v${row.version}, ${runs} this`;
  return `${row.state === "draft" ? "draft" : "earlier"} v${row.version}, ${served}`;
}

// What one row of a version list says about itself.
export function versionLabel(row, open) {
  const words = { active: "active", draft: "draft", earlier: "earlier" }[row.state];
  return `v${row.version} ${words}${row.version === open ? " (open)" : ""}`;
}

// A line diff of two texts, as [{op, text}] with op "=" (in both), "-" (only
// in `from`, the active version) or "+" (only in `to`). Longest common
// subsequence over the lines between the common head and tail. Past
// MAX_CELLS of table the middle is shown removed then added: still a true
// diff, only not the shortest, and a page never stalls on it.
export const MAX_CELLS = 4_000_000;

function linesOf(text) {
  const s = String(text ?? "");
  if (s === "") return [];
  const lines = s.split("\n");
  if (lines[lines.length - 1] === "") lines.pop();
  return lines;
}

export function lineDiff(from, to) {
  const a = linesOf(from), b = linesOf(to);
  let head = 0;
  while (head < a.length && head < b.length && a[head] === b[head]) head++;
  let tail = 0;
  while (tail < a.length - head && tail < b.length - head
         && a[a.length - 1 - tail] === b[b.length - 1 - tail]) tail++;
  const out = a.slice(0, head).map((text) => ({ op: "=", text }));
  const am = a.slice(head, a.length - tail), bm = b.slice(head, b.length - tail);
  const n = am.length, m = bm.length;
  if (n * m > MAX_CELLS) {
    out.push(...am.map((text) => ({ op: "-", text })), ...bm.map((text) => ({ op: "+", text })));
  } else {
    // lcs[i*(m+1)+j]: the LCS length of am[i..] and bm[j..].
    const w = m + 1, lcs = new Uint32Array((n + 1) * w);
    for (let i = n - 1; i >= 0; i--)
      for (let j = m - 1; j >= 0; j--)
        lcs[i * w + j] = am[i] === bm[j] ? lcs[(i + 1) * w + j + 1] + 1
          : Math.max(lcs[(i + 1) * w + j], lcs[i * w + j + 1]);
    let i = 0, j = 0;
    while (i < n && j < m) {
      if (am[i] === bm[j]) { out.push({ op: "=", text: am[i] }); i++; j++; }
      else if (lcs[(i + 1) * w + j] >= lcs[i * w + j + 1]) out.push({ op: "-", text: am[i++] });
      else out.push({ op: "+", text: bm[j++] });
    }
    while (i < n) out.push({ op: "-", text: am[i++] });
    while (j < m) out.push({ op: "+", text: bm[j++] });
  }
  out.push(...a.slice(a.length - tail).map((text) => ({ op: "=", text })));
  return out;
}

export function diffStat(ops) {
  let added = 0, removed = 0;
  for (const o of ops) { if (o.op === "+") added++; else if (o.op === "-") removed++; }
  return { added, removed };
}

// The rows a page draws for a diff: every changed line with `context` lines
// either side, and one {op: "skip", text} row for each run of unchanged lines
// left out. No change at all is one skip row that says so.
export function diffRows(ops, context = 3) {
  if (!ops.some((o) => o.op !== "=")) return [{ op: "skip", text: "no changes" }];
  const keep = ops.map(() => false);
  ops.forEach((o, i) => {
    if (o.op === "=") return;
    for (let k = Math.max(0, i - context); k <= Math.min(ops.length - 1, i + context); k++) keep[k] = true;
  });
  const rows = [];
  for (let i = 0; i < ops.length;) {
    if (keep[i]) { rows.push(ops[i++]); continue; }
    let j = i;
    while (j < ops.length && !keep[j]) j++;
    rows.push({ op: "skip", text: `${j - i} unchanged line${j - i === 1 ? "" : "s"}` });
    i = j;
  }
  return rows;
}

// The heading over a diff: what is compared with what, and the line counts.
export function diffTitle(version, active, ops) {
  const { added, removed } = diffStat(ops);
  const against = active == null ? "nothing active" : `active v${active}`;
  return `v${version} against ${against}: +${added} -${removed}`;
}
