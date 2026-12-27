<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# Landing page without the Layout preview card (LAND1)

Rendered 2026-12-18 with headless Chromium (Playwright 1.62.1,
chrome-headless-shell 1234) at 900 px wide, full page.

- `before-*.png`: `configurator/public/index.html` from `origin/dev` at
  634292f.
- `after-*.png`: the same file with the Layout preview card removed
  (AER-8436).
- `*-signed-in.png`: `/api/me` answers a user, `/api/projects` two
  projects, and the first project is opened to show its devices.
- `*-signed-out.png`: `/api/me` answers 401. The two signed-out files are
  byte-identical (same md5).

The page is served from the local file through `page.route` on the
pyefis-dev origin. `/api/*` answers with the example data below, and
`/assets/*` goes to the live pyefis-dev Worker, which is where the
before render's preview thumbnails come from.

To regenerate: put `before.html` (from `git show
634292f:configurator/public/index.html`) and `after.html` beside the
script, then

```
LD_LIBRARY_PATH=<chromium libs> FONTCONFIG_FILE=<fonts.conf> node cap.cjs
```

The script logs, per render, whether `#preview-card` is visible, how many
`/assets/` requests the page made, and any console errors.

```js
const { chromium } = require('/app/node_modules/.pnpm/playwright@1.62.1/node_modules/playwright');
const fs = require('fs'); const path = require('path');
const glob = fs.readdirSync(process.env.HOME + '/.cache/ms-playwright/chromium_headless_shell-1234').filter(d => fs.existsSync(path.join(process.env.HOME, '.cache/ms-playwright/chromium_headless_shell-1234', d, 'chrome-headless-shell')));
const exe = path.join(process.env.HOME, '.cache/ms-playwright/chromium_headless_shell-1234', glob[0], 'chrome-headless-shell');
const DIR = __dirname; const ORIGIN = 'https://pyefis-dev.aerocommons.org';
const projects = [{ id: 'p1', name: 'RV-7 panel', updated_at: '2026-12-17 21:04:11' }, { id: 'p2', name: 'Sonex bench', updated_at: '2026-12-02 15:30:00' }];
const devices = [
  { id: 'd1', name: 'PFD', kind: 'pyefis', claimed_at: '2026-12-01 10:00:00', last_pull_at: '2026-12-17 20:00:00', latest_version: 5, latest_config_at: '2026-12-17 19:00:00', roles: { AuralEnabled: true, nodeID: 1 }, aural: null, node_id: null },
  { id: 'd2', name: 'MFD', kind: 'pyefis', claimed_at: null, roles: { AuralEnabled: false, nodeID: 2 }, aural: null, node_id: null }];
(async () => {
  const browser = await chromium.launch({ executablePath: exe });
  for (const variant of ['before', 'after']) for (const signedIn of [true, false]) {
    const page = await browser.newPage({ viewport: { width: 900, height: 1300 } });
    const errors = [];
    page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
    page.on('pageerror', e => errors.push(String(e)));
    const assetReqs = [];
    await page.route(ORIGIN + '/**', async (route) => {
      const u = new URL(route.request().url());
      if (u.pathname === '/' ) return route.fulfill({ contentType: 'text/html', body: fs.readFileSync(path.join(DIR, variant + '.html')) });
      if (u.pathname === '/api/me') return signedIn ? route.fulfill({ json: { user: { email: 'pilot@example.com', name: 'Example Pilot' } } }) : route.fulfill({ status: 401, json: { error: 'unauthenticated' } });
      if (u.pathname === '/api/projects') return route.fulfill({ json: { projects } });
      if (u.pathname === '/api/projects/p1') return route.fulfill({ json: { devices } });
      if (u.pathname.startsWith('/assets/')) { assetReqs.push(u.pathname); return route.continue(); }
      return route.fulfill({ status: 404, body: '' });
    });
    await page.goto(ORIGIN + '/');
    await page.waitForLoadState('networkidle');
    if (signedIn) { await page.click('#projects li button'); await page.waitForSelector('#devices li'); await page.waitForLoadState('networkidle'); await page.waitForTimeout(500); }
    const out = `${variant}-${signedIn ? 'signed-in' : 'signed-out'}.png`;
    await page.screenshot({ path: path.join(DIR, out), fullPage: true });
    const preview = await page.evaluate(() => { const c = document.getElementById('preview-card'); return c ? !c.classList.contains('hidden') : 'absent'; });
    console.log(out, 'previewVisible=' + preview, 'assetRequests=' + assetReqs.length, 'errors=' + JSON.stringify(errors));
    await page.close();
  }
  await browser.close();
})();
```
