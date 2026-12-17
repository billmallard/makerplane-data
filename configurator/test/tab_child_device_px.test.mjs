// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// AER-7531: an instrument on a tab_section page is drawn at the device size
// pyEfis gives it, not at its span's share of the whole screen. The expected
// sizes are dumped by tools/tab_child_px_oracle.py (real Screen + tab_section
// through screenbuilder) into test/fixtures/tab_child_px_pyefis.json; this
// runs the REAL editor functions against them (test/support/extract.mjs).

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { editorSource, extractFunction, extractConst } from "./support/extract.mjs";

const src = editorSource();
const CONSTS = ["TAB_BAR_THICKNESS", "TAB_LABEL_PX", "TAB_MIN_LABEL_PX"];
const FUNCS = ["fontScale", "tabLabelPx", "tabBarThickness", "tabPosition", "tabContentGeom", "mapDevicePx", "tabDeviceBox"];
const make = (screen, layout) => new Function("state", `
  let renderSpace = null;
  ${CONSTS.map((c) => extractConst(src, c)).join("\n")}
  ${FUNCS.map((f) => extractFunction(src, f)).join("\n\n")}
  return { mapDevicePx, tabDeviceBox, tabBarThickness, tabContentGeom, tabPosition,
    within: (space, fn) => { const p = renderSpace; renderSpace = space; try { return fn(); } finally { renderSpace = p; } } };
`)({ screen: { width: screen.w, height: screen.h }, layout });

const FIXTURE = JSON.parse(readFileSync(new URL("./fixtures/tab_child_px_pyefis.json", import.meta.url), "utf8"));
const vertical = (c) => ["left", "right"].includes(c.tab_section.options.tab_position);
const barPx = (c) => (vertical(c) ? c.bar.w : c.bar.h);

for (const c of FIXTURE.cases) {
  const label = `${c.screen.w}x${c.screen.h} ${JSON.stringify(c.tab_section.options)} tab ${c.tab_layout.rows}x${c.tab_layout.columns}`;
  const ts = c.tab_section;

  test(`the container's own box is the device's: ${label}`, () => {
    const ed = make(c.screen, c.layout);
    const d = ed.mapDevicePx(ts);
    // screenbuilder lays the grid out in whole pixels; the twin keeps fractions.
    assert.ok(Math.abs(d.w - c.box.w) <= 1, `w ${d.w} vs ${c.box.w}`);
    assert.ok(Math.abs(d.h - c.box.h) <= 1, `h ${d.h} vs ${c.box.h}`);
  });

  test(`a child on the page is the device's size: ${label}`, () => {
    const ed = make(c.screen, c.layout);
    const box = ed.tabDeviceBox(ts, c.tab_layout);
    const gap = Math.abs(barPx(c) - ed.tabBarThickness(ts));   // the editor strip vs Qt's sizeHint
    for (const ch of c.children) {
      const d = ed.within({ dev: box }, () => ed.mapDevicePx(ch));
      const fw = ch.span.columns / c.tab_layout.columns, fh = ch.span.rows / c.tab_layout.rows;
      // The law exactly: with Qt's own bar, the page box is the device's.
      const exact = ed.tabContentGeom({ x: 0, y: 0, w: ed.mapDevicePx(ts).w, h: ed.mapDevicePx(ts).h }, ed.tabPosition(ts), barPx(c));
      assert.ok(Math.abs(fw * exact.w - ch.geom.w) <= 1.5, `${ch.type} w law ${fw * exact.w} vs ${ch.geom.w}`);
      assert.ok(Math.abs(fh * exact.h - ch.geom.h) <= 1.5, `${ch.type} h law ${fh * exact.h} vs ${ch.geom.h}`);
      // The twin: off only by its share of the bar-thickness gap.
      const tw = 1.5 + (vertical(c) ? fw * gap : 0), th = 1.5 + (vertical(c) ? 0 : fh * gap);
      assert.ok(Math.abs(d.w - ch.geom.w) <= tw, `${ch.type} w ${d.w} vs ${ch.geom.w} (tol ${tw})`);
      assert.ok(Math.abs(d.h - ch.geom.h) <= th, `${ch.type} h ${d.h} vs ${ch.geom.h} (tol ${th})`);
    }
  });
}

test("outside a tab page nothing moves: the screen's grid, as before", () => {
  const ed = make({ w: 1920, h: 1080 }, { rows: 110, columns: 200 });
  assert.deepEqual(ed.mapDevicePx({ span: { rows: 30, columns: 90 } }), { w: 90 / 200 * 1920, h: 30 / 110 * 1080 });
});

test("buildContainerTwin hands its children the page's device box", () => {
  const fn = extractFunction(src, "buildContainerTwin");
  assert.match(fn, /const space = \{[^}]*dev: tabDeviceBox\(inst, tabLayout\)/);
  assert.match(fn, /withSpace\(space, \(\) => \{[\s\S]*buildInstrumentTwin\(childEl, child, childMeta, ci, 1\)/);
});
