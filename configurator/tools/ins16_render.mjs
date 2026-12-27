#!/usr/bin/env node
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// INS16 evidence: pyEfis's art corpus face (valid/art_face.yaml), evaluated by
// public/instrument_draw.js and painted by its paintSvg in headless Chromium.
// Live and failed, at the canvas span and at a wide one.
//
//   node tools/ins16_render.mjs <pyEfis root> <out.png>
//
// Needs Playwright's Chromium (PLAYWRIGHT pointing at the playwright package).

import { readFileSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import jsyaml from "js-yaml";
import * as draw from "../public/instrument_draw.js";
import { tokensFromColorTokensPy } from "./instrument_conformance.mjs";

const [root, out] = process.argv.slice(2);
const PUBLIC = join(dirname(fileURLToPath(import.meta.url)), "..", "public");
const corpus = join(root, "conformance", "instrument_description");
const tokens = tokensFromColorTokensPy(readFileSync(join(root, "src", "pyefis", "screens", "color_tokens.py"), "utf8"));
const { doc } = draw.parse(readFileSync(join(corpus, "valid", "art_face.yaml")), jsyaml);
const aux = { Min: 0, Max: 100, lowAlarm: 10, lowWarn: 25, highWarn: 80, highAlarm: 90 };
const lists = [];
for (const span of [[300, 300], [400, 200]])
  for (const kind of ["live", "failed"])
    lists.push(draw.evaluate(doc, { state: { value: draw.previewState(kind, 62, aux) }, span, tokens }));

const { chromium } = await import(process.env.PLAYWRIGHT);
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 340 } });
await page.route("http://ins16/**", (route) => {
  const path = new URL(route.request().url()).pathname;
  if (path === "/") return route.fulfill({ contentType: "text/html", body:
    `<body style="margin:0;background:#555;display:flex;gap:12px;padding:12px;align-items:center"><script type="module">
      import { paintSvg } from "/instrument_draw.js";
      const lists = ${JSON.stringify(lists)};
      for (const l of lists) document.body.appendChild(paintSvg(l, document));
      document.title = "done";
    </script></body>` });
  return route.fulfill({ contentType: "text/javascript", body: readFileSync(join(PUBLIC, path.slice(1))) });
});
await page.goto("http://ins16/");
await page.waitForFunction(() => document.title === "done");
await page.screenshot({ path: out });
await browser.close();
