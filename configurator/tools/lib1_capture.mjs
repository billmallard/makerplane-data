// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// LIB1 spike measurements (AER-9305). Runs this branch's editor through
// tools/lib1_preview.mjs in headless Chromium, drops one moving map, and
// writes to $OUT:
//   props-<tokens>.png        the properties panel as it opens, above the fold
//   props-<tokens>-full.png   the whole panel, unclipped
//   help-<tokens>.png         the panel with the first option's help shown by the keyboard
//   measure-<tokens>.json     bytes, tab stops, the accessibility tree, keyboard probes
//
//   PW=<playwright-core index.mjs> CHROME=<chrome binary> OUT=dir TOKENS=today|float \
//     [FONTS=<dir with B612-*.ttf>] node tools/lib1_capture.mjs

import { createServer } from "node:http";
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { gzipSync } from "node:zlib";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { handler } from "./lib1_preview.mjs";

const { chromium } = await import(process.env.PW || "playwright-core");
const OUT = resolve(process.env.OUT || "lib1-out");
const TOKENS = process.env.TOKENS || "today";
const PUBLIC = resolve(dirname(fileURLToPath(import.meta.url)), "..", "public");
mkdirSync(OUT, { recursive: true });

const server = createServer(handler).listen(0);
const base = `http://localhost:${server.address().port}`;
const browser = await chromium.launch({ executablePath: process.env.CHROME, args: ["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"] });
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
const errors = [];
page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
page.on("pageerror", (e) => errors.push(String(e)));
page.on("response", (r) => { if (r.status() >= 400) errors.push(`${r.status()} ${r.url()}`); });

// Every file this branch serves for the panel: the spike's own files and any vendored library.
const shipped = new Map();
page.on("response", async (r) => {
  const u = new URL(r.url());
  if (u.origin === base && r.status() === 200 && /^\/(spike|vendor)\//.test(u.pathname)) {
    const raw = readFileSync(join(PUBLIC, u.pathname));
    shipped.set(u.pathname, { raw: raw.length, gzip: gzipSync(raw, { level: 9 }).length });
  }
});

await page.goto(`${base}/editor?tokens=${TOKENS}`, { waitUntil: "networkidle", timeout: 90000 });
if (process.env.FONTS) {
  const face = (w, f) => `@font-face{font-family:"B612";font-weight:${w};src:url(data:font/ttf;base64,${readFileSync(join(process.env.FONTS, f)).toString("base64")})}`;
  await page.addStyleTag({ content: face(400, "B612-Regular.ttf") + face(700, "B612-Bold.ttf") });
}
await page.waitForTimeout(1500);
const item = page.locator(".pal-item", { has: page.locator(".lbl", { hasText: /^Moving Map$/ }) }).first();
const box = await page.locator("#canvas").boundingBox();
await item.dragTo(page.locator("#canvas"), { targetPosition: { x: box.width * 0.5, y: box.height * 0.5 } });
await page.waitForTimeout(1500);

const props = page.locator("#props");
await props.screenshot({ path: `${OUT}/props-${TOKENS}.png` });
// The whole panel, before any probe below changes a value.
const h = await props.evaluate((e) => e.scrollHeight);
await props.evaluate((e) => { e.style.maxHeight = "none"; e.style.height = "auto"; e.style.overflow = "visible"; });
await page.setViewportSize({ width: 1600, height: Math.min(Math.max(1000, h + 120), 16000) });
await page.waitForTimeout(600);
await props.screenshot({ path: `${OUT}/props-${TOKENS}-full.png` });
await props.evaluate((e) => { e.style.maxHeight = ""; e.style.height = ""; e.style.overflow = ""; });
await page.setViewportSize({ width: 1600, height: 1000 });
await page.waitForTimeout(600);

// What Chromium hands a screen reader for each option's control: its role,
// name and description, read from the accessibility tree through the shadow
// root where the control has one.
const cdp = await page.context().newCDPSession(page);
// The element that takes keyboard focus for an option: the control itself, or
// the first visible focusable inside it or inside its shadow root.
await page.addScriptTag({ content: `window.__lib1Control = (f) => {
  const FOC = "input,select,textarea,button,[role=combobox],[role=checkbox],[role=switch],[tabindex]";
  const ok = (e) => e.matches(FOC) && !e.classList.contains("help-btn") && e.getClientRects().length > 0;
  const find = (root) => {
    for (const e of root.querySelectorAll("*")) {
      if (e.shadowRoot) { const r = find(e.shadowRoot); if (r) return r; }
      if (ok(e)) return e;
    }
    return null;
  };
  const c = f.querySelector("[data-control]") || f.lastElementChild;
  if (c.shadowRoot) return find(c.shadowRoot) || c;
  return ok(c) ? c : (find(c) || c);
};` });
async function axOf(expr, n) {
  const out = [];
  for (let i = 0; i < n; i++) {
    const { result } = await cdp.send("Runtime.evaluate", { expression: `${expr}[${i}]` });
    if (!result.objectId) { out.push({ role: "none", name: "", description: "" }); continue; }
    const { nodes } = await cdp.send("Accessibility.getPartialAXTree", { objectId: result.objectId, fetchRelatives: false });
    const x = nodes[0] || {};
    out.push({ role: x.role?.value || "", name: x.name?.value || "", description: x.description?.value || "" });
  }
  return out;
}
const nTargets = await page.evaluate(() => (window.__lib1 = [...document.querySelectorAll("#props [data-opt]")].map(window.__lib1Control)).length);
const ax = await axOf("window.__lib1", nTargets);
const withHelp = await page.evaluate(() => [...document.querySelectorAll("#props [data-opt]")].filter((f) => f.querySelector("ac-help, wa-tooltip")).length);
const nBtns = await page.evaluate(() => (window.__lib1Btns = [...document.querySelectorAll("#props [data-opt] .help-btn")].filter((b) => b.tabIndex >= 0)).length);
const helpButtons = await axOf("window.__lib1Btns", nBtns);

// Tab stops from the first option control to the end of the panel, through shadow roots.
await page.evaluate(() => window.__lib1Control(document.querySelector("#props [data-opt]")).focus());
const deep = () => page.evaluate(() => {
  let a = document.activeElement;
  while (a && a.shadowRoot && a.shadowRoot.activeElement) a = a.shadowRoot.activeElement;
  const host = document.activeElement;
  const inProps = !!host && !!host.closest && !!host.closest("#props");
  const field = host && host.closest ? host.closest("[data-opt]") : null;
  return { tag: (a && a.tagName || "").toLowerCase(), host: (host && host.tagName || "").toLowerCase(), inProps, opt: field ? field.getAttribute("data-opt") : null };
});
const stops = [];
let at = await deep();
const optCount = await page.evaluate(() => document.querySelectorAll("#props [data-opt]").length);
for (let i = 0; i < 600 && at.inProps; i++) {
  stops.push(at);
  await page.keyboard.press("Tab");
  at = await deep();
}
const optStops = stops.filter((s) => s.opt).length;

// Keyboard probes: a select changes by arrow keys, a checkbox by Space, and the help shows on focus.
const probe = {};
async function focusOpt(type) {
  return page.evaluate((t) => {
    const f = document.querySelector(`#props [data-opt][data-kind="${t}"]`);
    if (!f) return null;
    window.__lib1Control(f).focus();
    return f.getAttribute("data-opt");
  }, type);
}
const valueOf = (opt) => page.evaluate((o) => {
  const c = document.querySelector(`#props [data-opt="${o}"] [data-control]`);
  return c ? String(c.checked ?? "") + "|" + String(c.value ?? "") : null;
}, opt);
let o = await focusOpt("enum");
if (o) {
  const before = await valueOf(o);
  // Two presses: a native select moves on each; a listbox opens on the first.
  await page.keyboard.press("ArrowDown"); await page.waitForTimeout(250);
  await page.keyboard.press("ArrowDown"); await page.waitForTimeout(250);
  await page.keyboard.press("Enter"); await page.waitForTimeout(250);
  probe.enum = { opt: o, before, after: await valueOf(o) };
  await page.keyboard.press("Escape");
  await page.evaluate(() => document.activeElement?.blur());
  // Put it back, so the pictures below show the value the panel opened with.
  await focusOpt("enum");
  await page.keyboard.press("ArrowUp"); await page.waitForTimeout(250);
  await page.keyboard.press("ArrowUp"); await page.waitForTimeout(250);
  await page.keyboard.press("Enter"); await page.waitForTimeout(250);
  await page.keyboard.press("Escape");
  probe.enum.restored = await valueOf(o);
}
o = await focusOpt("boolean");
if (o) {
  const before = await valueOf(o);
  await page.keyboard.press("Space"); await page.waitForTimeout(200);
  probe.boolean = { opt: o, before, after: await valueOf(o) };
  await page.keyboard.press("Space");
}
// Help by keyboard: reach the first option's control with Tab (so the browser
// treats the focus as keyboard focus), then look for a visible help bubble.
const helpShown = () => page.evaluate(() => {
  const vis = (e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e); return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none"; };
  return [...document.querySelectorAll(".ac-help-tip, wa-tooltip")].some((t) => t.tagName === "WA-TOOLTIP"
    ? !!t.shadowRoot?.querySelector("[part~=body]") && vis(t.shadowRoot.querySelector("[part~=body]")) && t.open : vis(t));
});
probe.helpProbeOpt = await page.evaluate(() => {
  const f = [...document.querySelectorAll("#props [data-opt]")].find((e) => e.querySelector("ac-help, wa-tooltip, .info"));
  window.__lib1Control(f).focus();
  return f.getAttribute("data-opt");
});
await page.keyboard.press("Shift+Tab"); await page.keyboard.press("Tab");
await page.waitForTimeout(900);
probe.helpOnControlFocus = await helpShown();
probe.focusedAfterTab = await deep();
await page.keyboard.press("Tab");   // the next stop: the help icon where it is one, else the next option
await page.waitForTimeout(900);
probe.secondStop = await deep();
probe.helpOnSecondStop = await helpShown();
await props.screenshot({ path: `${OUT}/help-${TOKENS}.png` });
await page.keyboard.press("Escape");


const files = [...shipped].map(([path, s]) => ({ path, ...s })).sort((a, b) => a.path.localeCompare(b.path));
const sum = (k) => files.reduce((t, f) => t + f[k], 0);
const result = {
  tokens: TOKENS, panelHeightPx: h, optionFields: optCount,
  bytes: { files: files.length, raw: sum("raw"), gzip: sum("gzip"), list: files },
  tab: { stopsInPanel: stops.length, stopsOnOptions: optStops, perOption: optCount ? +(optStops / optCount).toFixed(2) : null },
  ax: {
    controls: ax.length,
    named: ax.filter((a) => a.name).length,
    described: ax.filter((a) => a.description).length,
    unnamed: ax.filter((a) => !a.name).map((a) => a.role),
    optionsWithHelp: withHelp,
    helpButtonsInTabOrder: helpButtons.length,
    helpButtonsDescribed: helpButtons.filter((a) => a.description).length,
    helpButtonSample: helpButtons.slice(0, 3),
    sample: ax.slice(0, 14),
  },
  probe, errors,
};
writeFileSync(`${OUT}/measure-${TOKENS}.json`, JSON.stringify(result, null, 2));
console.log(JSON.stringify({ ...result, bytes: { ...result.bytes, list: undefined }, ax: { ...result.ax, sample: undefined } }, null, 1));
await browser.close();
server.close();
