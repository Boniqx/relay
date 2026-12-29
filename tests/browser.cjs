// Use installed Playwright and Chromium. Each execution owns one disposable app and database.
'use strict';

const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { randomUUID } = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { setTimeout: delay } = require('node:timers/promises');
const { chromium } = require('playwright');

const root = path.resolve(__dirname, '..');
const evidence = path.join(root, 'evidence');
// Direct Node runs must have the same isolation as check-browser.sh. Only pass
// paths and locale settings to the two child processes, never provider settings.
const childEnv = Object.fromEntries(
  ['HOME', 'PATH', 'TMPDIR', 'LANG', 'LC_ALL', 'RELAY_PYTHON']
    .filter((key) => process.env[key] !== undefined)
    .map((key) => [key, process.env[key]]),
);
const errors = [];
const button = (scope, name) => scope.getByRole('button', { name, exact: typeof name === 'string' });
const passwordInput = (page) => page.getByLabel('Passphrase', { exact: true });
const dialog = (page) => page.getByRole('dialog');
const field = (page, name) => dialog(page).locator('[name="' + name + '"]');
const row = (page, number) => page.locator('.job-row[data-number="' + number + '"]');
const visible = (locator) => locator.waitFor({ state: 'visible' });
const closed = (page) => dialog(page).waitFor({ state: 'hidden' });
const close = async (page) => {
  await button(dialog(page), 'Close').click();
  await closed(page);
};
const nav = (page, name) => button(page.getByRole('navigation'), name).click();
const search = (page, kind) => page.getByRole('searchbox', { name: 'Search ' + kind });
const directoryRow = (page, title) => page.locator('.results button').filter({ hasText: title });

async function ready(server, folder) {
  for (let i = 0; i < 150; i++) {
    if (server.exitCode !== null || server.signalCode) throw new Error('Relay exited during startup.');
    const link = path.join(folder, 'url');
    if (fs.existsSync(link)) {
      const url = fs.readFileSync(link, 'utf8').trim();
      if (/^http:\/\/127\.0\.0\.1:\d+\/$/.test(url)) {
        const response = await fetch(url, { redirect: 'error', signal: AbortSignal.timeout(750) }).catch(
          () => null,
        );
        if (response?.ok) {
          await response.body.cancel();
          return url;
        }
      }
    }
    await delay(100);
  }
  throw new Error('No Relay loopback URL became ready.');
}

async function newPage(browser, url, mobile) {
  const context = await browser.newContext({
    viewport: mobile ? { width: 390, height: 844 } : { width: 1440, height: 980 },
    isMobile: mobile,
    hasTouch: mobile,
    deviceScaleFactor: 1,
    locale: 'en-US',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
  });
  const origin = new URL(url).origin;
  await context.route('**/*', (route) => {
    if (new URL(route.request().url()).origin === origin) return route.continue();
    errors.push('Unexpected external request blocked.');
    return route.abort();
  });
  // Routes run newest first. Exercise the offline map state without fetching
  // public tiles or relying on map rendering for any dispatch interaction.
  await context.route('https://tile.openstreetmap.org/**', (route) => route.abort('blockedbyclient'));
  await context.routeWebSocket('**/*', (socket) => {
    errors.push('Unexpected WebSocket blocked.');
    return socket.close();
  });
  const page = await context.newPage();
  page.setDefaultTimeout(7500);
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => {
    if (msg.type() === 'error' && !msg.text().startsWith('Failed to load resource:')) errors.push(msg.text());
  });
  page.on('response', (response) => {
    const route = new URL(response.url()).pathname;
    if (response.status() >= 500 || (!route.startsWith('/api/') && response.status() >= 400)) {
      errors.push(response.status() + ' ' + route);
    }
  });
  await page.goto(url);
  await visible(page.getByRole('heading', { name: 'Sign in to Relay' }));
  return page;
}

async function fits(page) {
  const [width, viewport] = await page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
  assert.ok(width <= viewport + 1, 'Horizontal overflow at ' + viewport + 'px: ' + width + 'px');
}
async function capture(page, name) {
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  await fits(page);
  await page.mouse.move(0, 0);
  await page.screenshot({ path: path.join(evidence, name + '.png'), animations: 'disabled' });
}

// Exercise the desk’s same-origin cookie and CSRF contract. No session token leaves the browser.
async function api(page, path, { post, key, csrf = true, expect = 200 } = {}) {
  const result = await page.evaluate(
    async ({ path, post, key, csrf }) => {
      const options = { cache: 'no-store' };
      if (post !== undefined) {
        const headers = { 'Content-Type': 'application/json' };
        if (csrf) headers['X-CSRF-Token'] = (await (await fetch('/api/me')).json()).csrf;
        if (key) headers['Idempotency-Key'] = key;
        Object.assign(options, { method: 'POST', body: JSON.stringify(post), headers });
      }
      const r = await fetch('/api/' + path, options);
      const body = await r.json();
      if (path === 'me') delete body.csrf;
      return { status: r.status, body };
    },
    { path, post, key, csrf },
  );
  assert.equal(result.status, expect, path + ' returned ' + result.status + ', expected ' + expect);
  return result.body;
}

async function login(page, passphrase) {
  await passwordInput(page).fill(passphrase);
  await button(page, 'Sign in').click();
  await visible(page.getByRole('heading', { name: 'Dispatch board' }));
  await visible(row(page, 1041));
  const identity = await api(page, 'me');
  assert.equal(identity.coordinator, 'local');
  assert.equal(identity.planner, 'Rule-based simulation');
  assert.deepEqual(await api(page, 'runs/modes'), { simulation: true, openai: false });
}

async function logout(page) {
  await button(page, 'Your desk').click();
  await button(dialog(page), 'Sign out').click();
  await visible(page.getByRole('heading', { name: 'Sign in to Relay' }));
  await api(page, 'jobs', { expect: 401 });
}

async function dispatchTools(page) {
  await button(page, /^Short on parts/).click();
  assert.equal(await page.locator('.job-row').count(), 2);
  await button(page, /^Unassigned/).click();
  assert.equal(await page.locator('.job-row').count(), 1);
  await visible(row(page, 1050));
  await button(page, /^All jobs/).click();
  await button(page, 'Filters').click();
  await field(page, 'area').selectOption('Pearl District');
  await button(dialog(page), 'Apply filters').click();
  assert.equal(await page.locator('.job-row').count(), 1);
  await button(page, 'Area map').click();
  assert.equal(await dialog(page).locator('.place-job').count(), 1);
  await dialog(page).locator('.place-job').click();
  await closed(page);
  await button(page, 'Edit job').click();
  const when = await field(page, 'scheduled_at').inputValue();
  await field(page, 'scheduled_at').fill(when.slice(0, 10) + 'T10:30');
  await visible(dialog(page).getByText(/Same technician and time as job #1044/));
  await field(page, 'quantity').fill('13');
  await visible(dialog(page).getByText(/Short by 1/));
  await button(dialog(page), 'Cancel').click();
  await nav(page, 'Dispatch');
  console.log('PASS  Shortage and unassigned queues, area filter and job navigation, technician and stock warnings.');
}
async function checkWidths(page) {
  for (const width of [320, 375, 430, 600, 768, 820, 1001, 1024, 1150, 1280, 1440]) {
    await page.setViewportSize({ width, height: 980 });
    await fits(page);
    const result = await page.evaluate(() => {
      const tabs = [...document.querySelectorAll('.tab')];
      const overlap = tabs.some(
        (x, i) => i && tabs[i - 1].getBoundingClientRect().right > x.getBoundingClientRect().left,
      );
      const overflow = tabs.some((t) => t.scrollWidth > t.clientWidth + 1);
      const row = document.querySelector('.job-row');
      return { overlap, overflow, rowFits: row.scrollWidth <= row.clientWidth + 1 };
    });
    assert.deepEqual(
      result,
      { overlap: false, overflow: false, rowFits: true },
      'Layout failed at ' + width + 'px ' + JSON.stringify(result),
    );
  }
  console.log('PASS  Board, first row and tab controls fit at 11 widths from 320 to 1440 px.');
}
async function board(page, mobile) {
  assert.equal(await page.locator('.job-row').count(), 10);
  await capture(page, mobile ? 'mobile' : 'dispatch');
  if (mobile) {
    await row(page, 1041).tap();
    await visible(button(page, 'Plan dispatch'));
    await capture(page, 'mobile-job');
    await button(page, 'Back to jobs').tap();
  }
  await search(page, 'jobs').fill('Juniper House');
  assert.equal(await page.locator('.job-row').count(), 1);
  await search(page, 'jobs').fill('Unknown site');
  await visible(page.getByText('No matching jobs'));
  await search(page, 'jobs').fill('');
  await button(page, 'Filters').click();
  await field(page, 'priority').selectOption('Urgent');
  await button(dialog(page), 'Apply filters').click();
  await visible(row(page, 1041));
  assert.equal(await page.locator('.job-row').count(), 1);
  await button(page, /^Filters/).click();
  await button(dialog(page), 'Clear filters').click();
  await button(page, 'Next day').click();
  assert.equal(await page.locator('.job-row').count(), 4);
  await button(page, 'Today').click();
  await visible(row(page, 1041));
  await button(page, /^On hold/).click();
  assert.equal(await page.locator('.job-row').count(), 2);
  await button(page, /^All jobs/).click();
  await button(page, 'Sort jobs').click();
  await button(dialog(page), 'Priority, highest first').click();
  assert.equal(await page.locator('.job-row').nth(1).getAttribute('data-number'), '1044');
  await button(page, 'Sort jobs').click();
  await button(dialog(page), 'Scheduled time').click();
  await fits(page);
}

// Exercise the actual browser controls against same-origin fixtures. The test
// server runs with model settings unset, even if the shell was configured.
async function openaiControls(page) {
  const modes = new URL('/api/runs/modes', page.url()).href;
  const runs = new URL('/api/runs', page.url()).href;
  const job = (await api(page, 'jobs')).find((j) => j.number === 1041);
  const selector = page.getByLabel('Planning mode');
  await row(page, 1041).click();
  assert.equal(await selector.inputValue(), 'simulation');
  assert.equal(await selector.locator('option:checked').innerText(), 'Rule-based simulation');
  assert.ok(await selector.locator('option[value=openai]').isDisabled());
  let requests = [];
  await page.route(modes, (route) => route.fulfill({ json: { simulation: true, openai: true } }));
  await page.route(runs, async (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    requests.push(route.request().postDataJSON());
    return route.fulfill({ json: {
      id: randomUUID(), job_id: job.id, job_title: job.title, number: job.number, status: 'failed',
      mode: 'openai', planner: 'OpenAI', attempt: 1, coordinator: 'local', inference: 'fixture',
      live_inference: false, error: 'Simulated refusal', trace: [],
    } });
  });
  await page.reload();
  await row(page, 1041).click();
  assert.equal(await selector.inputValue(), 'simulation');
  await selector.selectOption('openai');
  page.once('dialog', (d) => d.dismiss());
  await button(page, 'Plan dispatch').click();
  assert.deepEqual(requests, []);
  page.once('dialog', (d) => d.accept());
  await button(page, 'Plan dispatch').click();
  await visible(dialog(page).getByText('Simulated refusal', { exact: true }));
  assert.deepEqual(requests, [{ job_id: job.id, mode: 'openai', synthetic: true }]);
  assert.equal(await button(dialog(page), 'Retry planning').count(), 0);
  await close(page);
  await page.unroute(modes);
  await page.unroute(runs);
  await page.reload();
  await visible(row(page, 1041));
  assert.equal((await api(page, 'runs')).length, 0);
  console.log('PASS  Simulation default, offline OpenAI gate, cancel, explicit synthetic request and fixture refusal.');
}

// Capture the public request key, never the session cookie, so a retry can reproduce the original POST.
async function propose(page, number) {
  await row(page, number).click();
  const request = page.waitForRequest(
    (req) => req.method() === 'POST' && new URL(req.url()).pathname === '/api/runs',
  );
  await button(page, 'Plan dispatch').click();
  const key = await (await request).headerValue('idempotency-key');
  assert.ok(key);
  await visible(dialog(page));
  return key;
}

async function approve(page) {
  const jobs = await api(page, 'jobs');
  const job = jobs.find((j) => j.number === 1041);
  const before = await api(page, 'parts/' + job.part_id);
  const key = await propose(page, job.number);
  await visible(button(dialog(page), 'Approve & apply'));
  const [run] = await api(page, 'runs');
  assert.equal(run.status, 'pending');
  assert.equal(run.number, job.number);
  assert.equal(run.coordinator, 'local');
  assert.equal(run.mode, 'simulation');
  assert.equal(run.inference, 'none');
  assert.equal(run.live_inference, false);
  assert.deepEqual(
    run.trace.map((s) => s.tool),
    ['start', 'read_job', 'read_part', 'propose_plan', 'request_approval'],
  );
  const endpoint = 'runs/' + run.id + '/approve';
  const post = { attempt: 1 };
  await api(page, endpoint, { post, csrf: false, expect: 403 });
  const duplicate = await api(page, 'runs', { key, post: { job_id: job.id } });
  assert.deepEqual(duplicate, run);
  await api(page, 'runs', { key, post: { job_id: jobs.find((j) => j.number === 1044).id }, expect: 409 });
  assert.equal((await api(page, 'runs')).length, 1);
  assert.deepEqual(await api(page, 'jobs/' + job.id), job);
  assert.deepEqual(await api(page, 'parts/' + job.part_id), before);
  await page.reload();
  await button(page, /^For approval/).click();
  assert.equal(await page.locator('.job-row').count(), 1);
  await button(page, 'Review plan').click();
  await visible(button(dialog(page), 'Approve & apply'));
  await capture(page, 'approval');
  await dialog(page).locator('summary').click();
  await visible(dialog(page).getByText('Read job', { exact: true }));
  await capture(page, 'trace');
  await button(dialog(page), 'Approve & apply').click();
  await visible(dialog(page).getByText('Applied', { exact: true }).first());
  const applied = await api(page, 'runs/' + run.id);
  assert.equal(applied.status, 'applied');
  assert.deepEqual(await api(page, endpoint, { post }), applied);
  assert.equal((await api(page, 'jobs/' + job.id)).status, 'In progress');
  const issued = await api(page, 'parts/' + job.part_id);
  assert.equal(issued.stock, before.stock - job.quantity);
  assert.equal(issued.version, before.version + 1);
  await close(page);
  await nav(page, /^Planner runs/);
  await page.getByLabel('Filter runs').selectOption('applied');
  await directoryRow(page, job.title).click();
  await visible(dialog(page).getByText('Applied', { exact: true }).first());
  await close(page);
  console.log(
    'PASS  Pending plan survives reload. CSRF and key conflicts blocked. Replay issues stock exactly once.',
  );
}

async function recoverOnPhone(page) {
  await propose(page, 1044);
  await visible(button(dialog(page), 'Retry planning'));
  const failed = (await api(page, 'runs')).find((r) => r.number === 1044);
  assert.equal(failed.status, 'failed');
  assert.match(failed.error, /RLY-024/);
  await visible(dialog(page).getByText(failed.error, { exact: true }).first());
  await fits(page);
  await button(dialog(page), 'Edit stock').click();
  assert.equal(await field(page, 'stock').inputValue(), '0');
  await field(page, 'stock').fill('3');
  await button(dialog(page), 'Save changes').click();
  await visible(button(dialog(page), 'Retry planning'));
  await close(page);
  // Create a newer rejected run. Retrying the older one must still surface it on the board.
  await button(page, 'Plan dispatch').click();
  await button(dialog(page), 'Reject plan').click();
  await visible(dialog(page).getByText('Rejected', { exact: true }).first());
  await close(page);
  await nav(page, /^Planner runs/);
  await page.getByLabel('Filter runs').selectOption('failed');
  await directoryRow(page, failed.job_title).click();
  await button(dialog(page), 'Retry planning').click();
  await visible(button(dialog(page), 'Approve & apply'));
  const endpoint = 'runs/' + failed.id;
  const pending = await api(page, endpoint);
  assert.equal(pending.status, 'pending');
  assert.equal(pending.attempt, 2);
  assert.ok(pending.trace.some((step) => step.tool === 'failure'));
  assert.ok(pending.trace.some((step) => step.tool === 'retry'));
  assert.deepEqual(await api(page, endpoint + '/retry', { post: { attempt: 1 } }), pending);
  await api(page, endpoint + '/approve', { post: { attempt: 1 }, expect: 409 });
  await close(page);
  await nav(page, 'Dispatch');
  await row(page, 1044).tap();
  await button(page, 'Review plan').click();
  await visible(dialog(page).getByText('Run ' + failed.id));
  await fits(page);
  await button(dialog(page), 'Reject plan').click();
  await visible(dialog(page).getByText('Rejected', { exact: true }).first());
  assert.equal((await api(page, endpoint)).status, 'rejected');
  assert.equal((await api(page, 'jobs/' + failed.job_id)).status, 'On hold');
  assert.equal((await api(page, 'parts/' + pending.plan.part_id)).stock, 3);
  await close(page);
  console.log(
    'PASS  Phone workflow shows shortage, restocks, retries, blocks stale approval and rejects without issuing.',
  );
}

// Wait for the dashboard reload after the dialog closes, before interacting with the next form.
async function saved(page, message) {
  await closed(page);
  await visible(page.getByRole('status').filter({ hasText: message }));
}
async function save(page, label, message) {
  await button(dialog(page), label).click();
  await saved(page, message);
}

async function findRecord(page, kind, title) {
  const records = await api(page, kind + '?q=' + encodeURIComponent(title));
  assert.equal(records.length, 1, kind + ' search should find one new record');
  return records[0];
}

async function removeRecord(page, kind) {
  await button(dialog(page), 'Delete ' + kind).click();
  await visible(dialog(page).getByRole('heading', { name: 'Confirm deletion' }));
  await button(dialog(page), 'Delete ' + kind).click();
}

async function crud(page) {
  await nav(page, 'Customers');
  await button(page, 'New customer').click();
  await field(page, 'name').fill('Piper Workshop');
  await field(page, 'address').fill('Glass Annex, Portland, OR');
  await field(page, 'area').selectOption('Buckman');
  await field(page, 'email').fill('contact@piper.example');
  await save(page, 'Create customer', 'Customer created');
  await search(page, 'customers').fill('Piper');
  await directoryRow(page, 'Piper Workshop').click();
  assert.equal(await field(page, 'email').inputValue(), 'contact@piper.example');
  assert.equal(await field(page, 'area').inputValue(), 'Buckman');
  await field(page, 'area').selectOption('Old Town');
  await field(page, 'name').fill('Piper Works');
  await field(page, 'contact').fill('Val Drew');
  await save(page, 'Save changes', 'Customer updated');
  const customer = await findRecord(page, 'customers', 'Piper Works');
  assert.equal(customer.contact, 'Val Drew');
  assert.equal(customer.area, 'Old Town');
  assert.equal(customer.version, 2);

  await nav(page, 'Parts');
  await button(page, 'New part').click();
  await field(page, 'name').fill('Return duct');
  await field(page, 'sku').fill('CAP-045');
  await field(page, 'stock').fill('-4');
  assert.equal(await field(page, 'stock').evaluate((input) => input.checkValidity()), false);
  await field(page, 'stock').fill('7');
  await button(dialog(page), 'Create part').click();
  await visible(dialog(page).getByText('That SKU is already in use.'));
  await field(page, 'sku').fill('DUCT-077');
  await save(page, 'Create part', 'Part created');
  await search(page, 'parts').fill('DUCT-077');
  await directoryRow(page, 'Return duct').click();
  await field(page, 'name').fill('Oval return duct');
  await field(page, 'stock').fill('8');
  await save(page, 'Save changes', 'Part updated');
  const part = await findRecord(page, 'parts', 'DUCT-077');
  assert.equal(part.stock, 8);
  assert.equal(part.version, 2);

  await nav(page, 'Dispatch');
  const date = (await api(page, 'jobs')).find((j) => j.number === 1041).scheduled_at.slice(0, 10);
  await button(page, 'New job').click();
  await field(page, 'title').fill('Piper duct refit');
  await field(page, 'customer_id').selectOption(customer.id);
  await field(page, 'scheduled_at').fill(date + 'T17:15');
  await field(page, 'part_id').selectOption(part.id);
  await field(page, 'quantity').fill('2');
  await field(page, 'notes').fill('Use the loading bay. <b>Test</b>');
  await save(page, 'Create job', 'Job created');
  await search(page, 'jobs').fill('Piper duct');
  await page.locator('.job-row').click();
  await visible(page.getByText('Use the loading bay. <b>Test</b>', { exact: true }));
  await button(page, 'Edit job').click();
  assert.equal(await field(page, 'notes').inputValue(), 'Use the loading bay. <b>Test</b>');
  await field(page, 'priority').selectOption('Urgent');
  await field(page, 'title').fill('Piper duct repair');
  await save(page, 'Save changes', 'Job updated');
  const job = await findRecord(page, 'jobs', 'Piper duct repair');
  assert.equal(job.priority, 'Urgent');
  assert.equal(job.version, 2);
  assert.equal(job.customer_id, customer.id);
  assert.equal(job.part_id, part.id);

  // The first delete must fail because a live job still references the part.
  await nav(page, 'Parts');
  await directoryRow(page, part.name).click();
  await removeRecord(page, 'part');
  await visible(dialog(page).getByText(/still in use/));
  await close(page);
  assert.deepEqual(await api(page, 'parts/' + part.id), part);
  await nav(page, 'Dispatch');
  await row(page, job.number).click();
  await button(page, 'Delete job').click();
  await save(page, 'Delete job', 'Job deleted');
  await api(page, 'jobs/' + job.id, { expect: 404 });
  for (const [section, kind, record] of [
    ['Parts', 'part', part],
    ['Customers', 'customer', customer],
  ]) {
    await nav(page, section);
    await directoryRow(page, record.name).click();
    await removeRecord(page, kind);
    await saved(page, kind === 'part' ? 'Part deleted' : 'Customer deleted');
    await api(page, kind + 's/' + record.id, { expect: 404 });
  }
  console.log(
    'PASS  Customer, part and job CRUD. Invalid stock, duplicate SKU and referenced-part delete blocked.',
  );
}

async function run() {
  fs.mkdirSync(evidence, { recursive: true });
  const folder = fs.mkdtempSync(require('node:path').join(require('node:os').tmpdir(),'relay-browser-'));
  const server = spawn('./launch.sh', ['--data', folder, '--coordination', 'local'], {
    cwd: root,
    env: childEnv,
    stdio: ['ignore', 'ignore', 'inherit'],
  });
  let browser, passphrase;
  try {
    const url = await ready(server, folder);
    passphrase = fs.readFileSync(path.join(folder, 'demo-passphrase'), 'utf8').trim();
    browser = await chromium.launch({
      headless: true,
      executablePath: process.env.RELAY_CHROMIUM,
      env: childEnv,
      args: ['--no-proxy-server', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'],
    });
    console.log('Chromium ' + browser.version() + ', local coordination, external traffic blocked');
    const desktop = await newPage(browser, url, false);
    await capture(desktop, 'login');
    await passwordInput(desktop).fill('wrong-' + randomUUID());
    await button(desktop, 'Sign in').click();
    await visible(desktop.getByText('Email or passphrase is incorrect.'));
    await login(desktop, passphrase);
    await board(desktop, false);
    await checkWidths(desktop);
    await dispatchTools(desktop);
    const phone = await newPage(browser, url, true);
    await login(phone, passphrase);
    await board(phone, true);
    console.log(
      'PASS  Rejected bad login, signed in, searched, filtered and changed dates at 1440×980 and 390×844.',
    );
    await openaiControls(desktop);
    await approve(desktop);
    await recoverOnPhone(phone);
    await crud(desktop);
    await logout(phone);
    await logout(desktop);
    assert.deepEqual(errors, []);
    console.log(
      'PASS  Both sessions revoked. No uncaught browser errors. Six screenshots saved to evidence/.',
    );
  } catch (error) {
    const report = [error.stack || String(error), ...errors].join('\n');
    console.error(passphrase ? report.replaceAll(passphrase, '[redacted]') : report);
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
