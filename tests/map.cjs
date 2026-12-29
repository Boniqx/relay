// Offline by default. --live opens a single authenticated desktop map and never retries.
'use strict';

const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const { setTimeout: delay } = require('node:timers/promises');
const { chromium } = require('playwright');

const root = path.resolve(__dirname, '..');
const evidence = path.join(root, 'evidence');
const childEnv = Object.fromEntries(
  ['HOME', 'PATH', 'TMPDIR', 'LANG', 'LC_ALL', 'RELAY_PYTHON']
    .filter((key) => process.env[key] !== undefined)
    .map((key) => [key, process.env[key]]),
);
const tile = /^https:\/\/tile\.openstreetmap\.org\/(?:12|14)\/\d{1,5}\/\d{1,5}\.png$/;
const button = (scope, name) => scope.getByRole('button', { name, exact: true });
const row = (page, n) => page.locator('.job-row[data-number="' + n + '"]');
const visible = (locator) => locator.waitFor({ state: 'visible' });
const activeMap = (page) => page.locator('.area-map:visible');

async function ready(server, folder) {
  const link = path.join(folder, 'url');
  for (let n = 0; n < 150; n++) {
    if (server.exitCode !== null || server.signalCode) throw new Error('Relay stopped during startup.');
    if (fs.existsSync(link)) {
      const url = fs.readFileSync(link, 'utf8').trim();
      if (/^http:\/\/127\.0\.0\.1:\d+\/$/.test(url)) {
        const response = await fetch(url, { redirect: 'error', signal: AbortSignal.timeout(750) })
          .catch(() => null);
        if (response?.ok) {
          await response.body.cancel();
          return url;
        }
      }
    }
    await delay(100);
  }
  throw new Error('No disposable Relay URL became ready.');
}

async function attribution(map) {
  const credit = map.locator('a.attribution');
  await visible(credit);
  assert.equal((await credit.innerText()).trim(), '© OpenStreetMap contributors');
  assert.equal(await credit.getAttribute('href'), 'https://www.openstreetmap.org/copyright');
}

async function capture(page, name) {
  const fits = await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1);
  assert.ok(fits, 'Map layout exceeds the viewport.');
  await page.screenshot({ path: path.join(evidence, name + '.png'), animations: 'disabled' });
}

async function checkOffline(page, requests, mobile) {
  if (mobile) {
    // Stay on the board for longer than the map's observer debounce.
    await delay(350);
    assert.equal(await activeMap(page).count(), 0);
    assert.equal(requests.length, 0, 'The hidden job pane requested tiles.');
    await row(page, 1041).tap();
  }
  const failed = page.locator('.area-map[data-state=failed]:visible');
  await visible(failed);
  await visible(failed.getByText('Map unavailable', { exact: true }));
  await attribution(failed);
  assert.ok(requests.length > 0, 'Expected a blocked map request.');
  await capture(page, mobile ? 'area-offline-mobile' : 'area-offline');
  const before = requests.length;
  await Promise.all([
    page.waitForRequest((request) => tile.test(request.url())),
    button(failed, 'Retry map').click(),
  ]);
  await visible(failed);
  assert.ok(requests.length > before, 'Retry did not request fresh tiles.');
  await attribution(failed);
  if (mobile) await button(page, 'Back to jobs').tap();
  await row(page, 1044).click();
  await visible(page.locator('.details').getByText('Job #1044', { exact: true }));
  await visible(button(page, 'Plan dispatch'));
  assert.ok(await button(page, 'Edit job').isEnabled());
  await visible(failed);
  console.log('PASS  ' + (mobile ? '390px mobile' : 'Desktop') +
    ' tile failure, attribution, manual retry and switching to job #1044.');
}

async function checkLive(page, requests, origin, mobile) {
  if (mobile) {
    await delay(250);
    assert.equal(requests.length, 0);
    await button(page, 'Area map').tap();
    await visible(page.getByRole('dialog'));
  }
  // Passive observation only. Playwright routing would disable the HTTP cache.
  const finished = page.locator('.area-map:is([data-state=ready],[data-state=failed]):visible');
  await finished.waitFor({ state: 'visible', timeout: 15000 });
  const ready = await finished.getAttribute('data-state') === 'ready';
  await capture(page, (ready ? 'area-live' : 'area-unavailable') + (mobile ? '-mobile' : ''));
  await attribution(finished);
  assert.ok(ready, 'Public tiles unavailable. Saved area-unavailable.png. No retries attempted.');
  await visible(button(finished, 'Zoom in'));
  await visible(button(finished, 'Zoom out'));
  if (!mobile) await visible(finished.locator('.site-pin'));
  else {
    assert.equal(await finished.locator('button.point').count(), 10);
    await button(finished, 'Buckman · 1 visit').tap();
    await visible(page.locator('.place.marked').getByText('Fieldstone Books', {exact:true}));
    await capture(page, 'area-selected-mobile');
  }
  const displayed = await finished.locator('.raster img').evaluateAll((images) => images.map((image) => ({
    url: image.currentSrc,
    valid: image.complete && image.naturalWidth === 256 && image.naturalHeight === 256 &&
      image.crossOrigin === 'anonymous' && image.referrerPolicy === 'origin',
  })));
  assert.ok(displayed.length > 0 && displayed.every((image) => image.valid));
  const sources = new Set(displayed.map((image) => image.url));
  assert.equal(requests.length, sources.size, 'Expected one request per visible tile.');
  for (const request of requests) {
    assert.ok(tile.test(request.url()) && sources.delete(request.url()), 'Unexpected or duplicate tile.');
    assert.ok(request.method() === 'GET' && request.resourceType() === 'image');
    const headers = await request.allHeaders();
    assert.ok(headers.referer === origin + '/', 'Tile Referer must be only the loopback origin.');
    assert.ok(headers.origin === origin && headers['sec-fetch-mode'] === 'cors', 'Expected CORS tiles.');
    assert.ok(!('cookie' in headers) && !('authorization' in headers), 'Tile credentials detected.');
    assert.ok(!/no-cache|no-store|max-age\s*=\s*0/i.test(
      [headers['cache-control'], headers.pragma].join(' ')), 'Browser cache bypass detected.');
    const response = await request.response();
    assert.ok(response?.ok(), 'Expected a successful tile response.');
  }
  assert.equal(sources.size, 0);
  console.log('PASS  One visible ' + (mobile ? 'mobile area overview' : 'desktop map') + ', ' + requests.length +
    ' HTTPS tiles, anonymous CORS, origin Referer, cache enabled, attribution and zoom controls.');
}

async function scenario(browser, url, password, { mobile = false, off = false, live = false } = {}) {
  const context = await browser.newContext({
    viewport: mobile ? { width: 390, height: 844 } : { width: 1440, height: 980 },
    isMobile: mobile, hasTouch: mobile, deviceScaleFactor: 1, locale: 'en-US',
    reducedMotion: 'reduce', serviceWorkers: 'block',
  });
  const origin = new URL(url).origin;
  const requests = [];
  let errors = 0, settings = 0;
  try {
    if (!live) {
      await context.route('**/*', (route) => {
        const request = route.request();
        const target = new URL(request.url());
        if (target.origin !== origin) return route.abort('blockedbyclient');
        if (off && request.method() === 'GET' && target.pathname === '/api/map') {
          return route.fulfill({ json: {} });
        }
        return route.continue();
      });
      await context.routeWebSocket('**/*', (socket) => { errors++; return socket.close(); });
    }
    const page = await context.newPage();
    page.setDefaultTimeout(7500);
    page.on('pageerror', () => errors++);
    page.on('request', (request) => {
      const target = new URL(request.url());
      if (target.origin === origin) {
        if (target.pathname === '/api/map') settings++;
      } else if (tile.test(request.url())) requests.push(request);
      else errors++;
    });
    await page.goto(url);
    await visible(page.getByRole('heading', { name: 'Sign in to Relay' }));
    assert.equal(await page.locator('.area-map').count(), 0);
    assert.equal(settings + requests.length, 0, 'Map requested before sign-in.');
    await page.getByLabel('Passphrase', { exact: true }).fill(password);
    await button(page, 'Sign in').click();
    await visible(row(page, 1041));
    if (live) {
      await checkLive(page, requests, origin, mobile);
    } else if (off) {
      await visible(activeMap(page).getByText('Map provider turned off', { exact: true }));
      await visible(button(page, 'Plan dispatch'));
      assert.equal(requests.length, 0);
      console.log('PASS  Mocked same-origin /api/map returned {}. Provider-off message, no tiles.');
    } else {
      await checkOffline(page, requests, mobile);
    }
    assert.ok(settings > 0, 'Missing authenticated configuration request.');
    assert.equal(errors, 0, 'Unexpected browser error or external destination.');
  } finally {
    await context.close();
  }
}

async function run() {
  const args = process.argv.slice(2);
  const live = args.length === 1 && ['--live','--live-mobile'].includes(args[0]);
  if (args.length && !live) throw new Error('Usage: ./check-map.sh [--live|--live-mobile]');
  fs.mkdirSync(evidence, { recursive: true });
  const folder = fs.mkdtempSync(require('node:path').join(require('node:os').tmpdir(),'relay-map-'));
  const server = spawn('./launch.sh', ['--data', folder, '--coordination', 'local'], {
    cwd: root, env: childEnv, stdio: ['ignore', 'ignore', 'inherit'],
  });
  let browser, password;
  try {
    const url = await ready(server, folder);
    password = fs.readFileSync(path.join(folder, 'demo-passphrase'), 'utf8').trim();
    const allowed = live ? ', EXCLUDE tile.openstreetmap.org' : '';
    browser = await chromium.launch({
      headless: true, executablePath: process.env.RELAY_CHROMIUM || undefined, env: childEnv,
      args: ['--no-proxy-server', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1' + allowed],
    });
    console.log('Chromium ' + browser.version() + (live ? ' live visible map only' : ' offline map checks'));
    if (live) {
      await scenario(browser, url, password, { live: true, mobile: args[0] === '--live-mobile' });
    } else {
      await scenario(browser, url, password);
      await scenario(browser, url, password, { mobile: true });
      await scenario(browser, url, password, { off: true });
    }
  } catch (error) {
    const report = error.stack || String(error);
    console.error(password ? report.replaceAll(password, '[redacted]') : report);
    process.exitCode = 1;
  } finally {
    await browser?.close().catch(() => {});
    if (server.exitCode === null && !server.signalCode) {
      const stopped = new Promise((resolve) => server.once('exit', resolve));
      server.kill('SIGTERM');
      await stopped;
    }
    fs.rmSync(folder, { recursive: true, force: true });
  }
}

run().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
