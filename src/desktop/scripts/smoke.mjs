// Packaged desktop smoke: real Electron window + controlled app service + real React shell.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { _electron as electron } from 'playwright-core';
import { cleanInheritedEnvironment, electronExecutable, requiresNoSandbox } from './process-utils.mjs';

const packageRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const outMain = path.join(packageRoot, 'out', 'main', 'index.js');
const outPreload = path.join(packageRoot, 'out', 'preload', 'index.js');
const uiIndex = path.resolve(packageRoot, '..', 'ui', 'dist', 'index.html');
const artifactsDir = path.join(packageRoot, 'artifacts');
const reportPath = path.join(artifactsDir, 'smoke-report.json');
const electronBinary = electronExecutable();
const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'se-desktop-smoke-'));
const userDataDir = path.join(tempRoot, 'user-data');
const runsDir = path.join(tempRoot, 'runs');
const fixtureRun = path.join(runsDir, 'smoke-run');
const hostDir = path.join(tempRoot, 'host');
const bootstrapTrace = path.join(tempRoot, 'bootstrap-trace.ndjson');
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

fs.mkdirSync(artifactsDir, { recursive: true });
fs.mkdirSync(userDataDir, { recursive: true });
fs.mkdirSync(path.join(fixtureRun, 'artifacts'), { recursive: true });
fs.writeFileSync(path.join(fixtureRun, 'manifest.json'), JSON.stringify({ idea: 'Smoke Project', created_at: '2026-12-22T00:00:00Z' }));
fs.writeFileSync(path.join(fixtureRun, 'state.json'), JSON.stringify({ status: 'running', updated_at: '2026-12-22T00:01:00Z', tasks: [], tickets: [], evaluation: {} }));
fs.mkdirSync(hostDir, { recursive: true });
fs.writeFileSync(path.join(hostDir, 'package.json'), JSON.stringify({ name: 'SE', productName: 'SE', version: '0.1.0', private: true, main: 'host.cjs' }));
fs.writeFileSync(path.join(hostDir, 'host.cjs'), [
  "const { app, session } = require('electron');",
  "const fs = require('node:fs');",
  "const trace = process.env.SE_SMOKE_TRACE;",
  "if (trace) fs.appendFileSync(trace, JSON.stringify({ type: 'host', main: process.env.SE_SMOKE_MAIN, trace }) + '\\n');",
  "const hooked = new WeakSet();",
  "const hook = (sess) => {",
  "  if (!trace || hooked.has(sess)) return;",
  "  hooked.add(sess);",
  "  fs.appendFileSync(trace, JSON.stringify({ type: 'hook' }) + '\\n');",
  "  sess.webRequest.onBeforeRequest({ urls: ['<all_urls>'] }, (details, callback) => {",
  "    if (trace && details.url.includes('127.0.0.1')) fs.appendFileSync(trace, JSON.stringify({ type: 'before', url: details.url }) + '\\n');",
  "    callback({});",
  "  });",
  "  sess.webRequest.onBeforeRedirect({ urls: ['<all_urls>'] }, (details) => {",
  "    if (trace && details.url.includes('/bootstrap')) fs.appendFileSync(trace, JSON.stringify({ type: 'completed', url: details.url, status: details.statusCode }) + '\\n');",
  "  });",
  "  sess.webRequest.onCompleted({ urls: ['<all_urls>'] }, (details) => {",
  "    if (trace && details.url.includes('/bootstrap')) fs.appendFileSync(trace, JSON.stringify({ type: 'completed', url: details.url, status: details.statusCode }) + '\\n');",
  "  });",
  "};",
  "app.on('session-created', hook);",
  "app.on('browser-window-created', (_event, win) => hook(win.webContents.session));",
  "require(process.env.SE_SMOKE_MAIN);",
  '',
].join('\n'));

const env = cleanInheritedEnvironment({ SE_DESKTOP_USER_DATA_DIR: userDataDir, SE_DESKTOP_RUNS_DIR: runsDir, SE_SMOKE_MAIN: outMain, SE_SMOKE_TRACE: bootstrapTrace });
const launchArgs = [...(requiresNoSandbox() ? ['--no-sandbox'] : []), hostDir];
const checks = [];
const report = {
  app: null,
  renderer: null,
  api: null,
  security: {},
  csp: null,
  permissions: null,
  screenshots: {},
  singleInstance: null,
  lifecycle: null,
  network: { allObserved: [], blockedRequests: [] },
  electronLog: { stdoutTail: [], stderrTail: [] },
  checks,
  passed: false,
};
let electronApp = null;
let origin = '';
let observedBootstrapTicket = '';

async function externalFetch(url, init) {
  try {
    const response = await fetch(url, init);
    return { reachable: true, status: response.status, headers: Object.fromEntries(response.headers.entries()), text: await response.text() };
  } catch (error) {
    return { reachable: false, error: String(error) };
  }
}

function check(condition, message, detail) {
  checks.push({ ok: Boolean(condition), message });
  if (!condition) throw new Error(detail ? `${message}: ${detail}` : message);
}

function redact(text) {
  let value = String(text);
  if (observedBootstrapTicket) value = value.split(observedBootstrapTicket).join('[REDACTED_TICKET]');
  return value.replace(/\/bootstrap\?ticket=[^&\s"']+/g, '/bootstrap?ticket=[REDACTED_TICKET]');
}

async function evaluateCsp(page) {
  return page.evaluate(async () => {
    const violations = [];
    window.addEventListener('securitypolicyviolation', (event) => {
      violations.push({ violatedDirective: event.violatedDirective, effectiveDirective: event.effectiveDirective, blockedURI: event.blockedURI });
    });
    const before = performance.getEntriesByType('resource').length;
    window.__seCspProbe = 'clear';
    const script = document.createElement('script');
    script.textContent = "window.__seCspProbe = 'inline-script';";
    document.head.appendChild(script);
    const button = document.createElement('button');
    button.setAttribute('onclick', "window.__seCspProbe = 'inline-handler';");
    document.body.appendChild(button);
    button.click();
    const image = new Image();
    image.src = 'https://csp-blocked.invalid/probe.png';
    document.body.appendChild(image);
    let fetchError = null;
    try {
      await fetch('https://csp-blocked.invalid/probe', { mode: 'no-cors', cache: 'no-store' });
    } catch (error) {
      fetchError = String(error);
    }
    await new Promise((resolve) => setTimeout(resolve, 800));
    const resources = performance.getEntriesByType('resource').slice(before).map((entry) => entry.name);
    return { inlineScriptRan: window.__seCspProbe !== 'clear', probeValue: window.__seCspProbe, fetchRejected: fetchError !== null, violations, resources };
  });
}

try {
  check(fs.existsSync(outMain), 'desktop main bundle exists', outMain);
  check(fs.existsSync(outPreload), 'desktop preload bundle exists', outPreload);
  check(fs.existsSync(uiIndex), 'built real UI index exists', uiIndex);
  check(fs.existsSync(electronBinary), 'electron binary exists', electronBinary);

  electronApp = await electron.launch({ executablePath: electronBinary, args: launchArgs, cwd: packageRoot, env });
  const networkRequests = [];
  electronApp.context().on('request', (request) => networkRequests.push({ url: request.url(), method: request.method(), resourceType: request.resourceType() }));
  electronApp.context().on('response', (response) => {
    const record = networkRequests.find((item) => item.url === response.url() && item.status === undefined);
    if (record) record.status = response.status();
  });
  electronApp.process().stdout.on('data', (chunk) => report.electronLog.stdoutTail.push(String(chunk)));
  electronApp.process().stderr.on('data', (chunk) => report.electronLog.stderrTail.push(String(chunk)));
  const page = await electronApp.firstWindow({ timeout: 30000 });
  await page.waitForSelector('[data-testid="app"]', { timeout: 20000 });
  await delay(1200);
  const pageUrl = page.url();
  origin = new URL(pageUrl).origin;
  const traceEvents = fs.existsSync(bootstrapTrace) ? fs.readFileSync(bootstrapTrace, 'utf8').trim().split(/\r?\n/).filter(Boolean).map((line) => JSON.parse(line)) : [];
  const bootstrapRequest = traceEvents.find((item) => item.type === 'before' && item.url.includes('/bootstrap?ticket='));
  check(bootstrapRequest !== undefined, 'initial navigation used the one-time bootstrap URL', JSON.stringify(traceEvents.slice(0, 4)));
  observedBootstrapTicket = new URL(bootstrapRequest.url).searchParams.get('ticket') ?? '';
  check(observedBootstrapTicket.length >= 32, 'bootstrap ticket has high entropy');
  const bootstrapEntry = traceEvents.find((item) => item.type === 'completed' && item.url === bootstrapRequest.url);
  report.security.bootstrap = { entryObserved: true, finalPageUrl: pageUrl, bootstrapStatus: bootstrapEntry?.status ?? null, noReusableTicketInFinalUrl: !pageUrl.includes('ticket') };
  report.security.trace = traceEvents.map((item) => ({ ...item, url: item.url ? redact(item.url) : undefined }));
  check(bootstrapEntry?.status === 303, 'bootstrap responds with a one-time 303 redirect');
  check(/^http:\/\/127\.0\.0\.1:\d+$/.test(origin) && new URL(pageUrl).port !== '5173', 'renderer is served by the controlled loopback origin, not Vite');
  check(pageUrl === `${origin}/`, 'renderer ends on the controlled root without a ticket');
  check(bootstrapRequest.url === `${origin}/bootstrap?ticket=${encodeURIComponent(observedBootstrapTicket)}`, 'bootstrap URL belongs to the controlled origin');

  const native = await electronApp.evaluate(async ({ BrowserWindow, app }, expectedOrigin) => {
    const window = BrowserWindow.getAllWindows()[0];
    const cookies = await window.webContents.session.cookies.get({ url: expectedOrigin });
    const settings = window.webContents.getLastWebPreferences();
    return {
      windowCount: BrowserWindow.getAllWindows().length,
      visible: window.isVisible(),
      minimized: window.isMinimized(),
      resizable: window.isResizable(),
      menuBarVisible: window.isMenuBarVisible(),
      devToolsOpened: window.webContents.isDevToolsOpened(),
      title: window.getTitle(),
      url: window.webContents.getURL(),
      appName: app.getName(),
      appVersion: app.getVersion(),
      userData: app.getPath('userData'),
      cookies: cookies.map((cookie) => ({ name: cookie.name, httpOnly: cookie.httpOnly, secure: cookie.secure, sameSite: cookie.sameSite, path: cookie.path, valueLength: cookie.value.length, session: cookie.session })),
      settings: { contextIsolation: settings.contextIsolation, sandbox: settings.sandbox, nodeIntegration: settings.nodeIntegration, webSecurity: settings.webSecurity, devTools: settings.devTools, preload: settings.preload },
    };
  }, origin);
  report.app = { name: native.appName, version: native.appVersion, platform: process.platform, userData: native.userData };
  report.window = { windowCount: native.windowCount, visible: native.visible, resizable: native.resizable, menuBarVisible: native.menuBarVisible, devToolsOpened: native.devToolsOpened, title: native.title, settings: native.settings, cookies: native.cookies };
  check(native.windowCount === 1 && native.visible && !native.minimized && native.resizable, 'one visible native window');
  check(native.title === 'SE run view', 'real UI document title is shown', native.title);
  check(native.menuBarVisible === false && native.devToolsOpened === false, 'native menu bar and devtools are not shown in production');
  check(native.userData === userDataDir, 'packaged smoke uses isolated userData', native.userData);
  check(native.settings.contextIsolation === true && native.settings.sandbox === true && native.settings.nodeIntegration === false && native.settings.webSecurity === true, 'hardened renderer preferences');
  const sessionCookie = native.cookies.find((cookie) => cookie.name === 'se_session');
  check(native.cookies.length === 1 && sessionCookie !== undefined, 'one controlled session cookie');
  check(sessionCookie.httpOnly === true && sessionCookie.secure === true && String(sessionCookie.sameSite).toLowerCase() === 'strict' && sessionCookie.path === '/' && sessionCookie.valueLength >= 32, 'session cookie is HttpOnly, Secure, SameSite=Strict, high entropy');
  check(observedBootstrapTicket.length >= 32 && !JSON.stringify(report.window).includes(observedBootstrapTicket), 'native evidence excludes raw ticket');
  report.security.cookie = sessionCookie;

  const renderer = await page.evaluate(async () => {
    const bridge = window.seDesktop;
    const info = await bridge.getAppInfo();
    const resources = performance.getEntriesByType('resource').map((entry) => entry.name);
    const nav = performance.getEntriesByType('navigation')[0];
    return {
      href: location.href,
      origin: location.origin,
      pathname: location.pathname,
      search: location.search,
      hash: location.hash,
      title: document.title,
      readyState: document.readyState,
      hasApp: Boolean(document.querySelector('[data-testid="app"].se-app')),
      hasBanner: Boolean(document.querySelector('[data-testid="run-banner"]')),
      sectionCount: document.querySelectorAll('[data-testid="app"] section, [data-testid="app"] article, [data-testid="app"] nav, [data-testid="app"] main').length,
      appError: document.querySelector('[data-testid="app-error"]')?.textContent ?? null,
      rootChildren: document.querySelector('#root')?.children.length ?? 0,
      bodyText: (document.body.innerText ?? '').slice(0, 600),
      cookie: document.cookie,
      localStorage: Object.entries(localStorage),
      sessionStorage: Object.entries(sessionStorage),
      bridgeKeys: Object.keys(bridge),
      bridgeFrozen: Object.isFrozen(bridge),
      bridgeInfo: info,
      bridgeInfoFrozen: Object.isFrozen(info),
      bridgeSerialized: JSON.stringify(bridge),
      unsafe: { require: typeof window.require, process: typeof window.process, Buffer: typeof window.Buffer, seDesktop: typeof bridge },
      resources,
      navigationName: nav?.name ?? null,
      historyState: history.state,
    };
  });
  report.renderer = redact(JSON.stringify(renderer));
  report.renderer = JSON.parse(report.renderer);
  check(renderer.href === `${origin}/` && renderer.origin === origin && renderer.pathname === '/' && renderer.search === '' && renderer.hash === '', 'renderer location is the controlled root only');
  check(renderer.navigationName === `${origin}/`, 'navigation timing contains no bootstrap ticket', String(renderer.navigationName));
  check(renderer.title === 'SE run view' && renderer.readyState === 'complete' && renderer.hasApp && renderer.hasBanner && renderer.appError === null, 'real React app shell mounted without an error boundary', JSON.stringify({ title: renderer.title, readyState: renderer.readyState, hasApp: renderer.hasApp, hasBanner: renderer.hasBanner, error: renderer.appError }));
  check(renderer.resources.some((url) => /\/assets\/index-.*\.js$/.test(url) && url.startsWith(`${origin}/`)) && renderer.resources.some((url) => /\/assets\/index-.*\.css$/.test(url) && url.startsWith(`${origin}/`)), 'real UI JavaScript and CSS were loaded from the service', JSON.stringify(renderer.resources.slice(0, 6)));
  check(renderer.cookie === '' && renderer.localStorage.length === 0 && renderer.sessionStorage.length === 0, 'session token is absent from renderer storage');
  check(JSON.stringify(renderer.bridgeKeys) === JSON.stringify(['getAppInfo', 'pickFolder']) && renderer.bridgeFrozen, 'preload exports only the two frozen bridge functions');
  check(renderer.bridgeInfo.name === 'SE' && renderer.bridgeInfo.version === '0.1.0' && renderer.bridgeInfo.platform === process.platform && renderer.bridgeInfo.shellStatus === 'ready', 'getAppInfo returns projected app metadata', JSON.stringify(renderer.bridgeInfo));
  check(renderer.unsafe.require === 'undefined' && renderer.unsafe.process === 'undefined' && renderer.unsafe.Buffer === 'undefined' && renderer.unsafe.seDesktop === 'object', 'renderer has no Node globals and keeps the frozen bridge');
  check(!JSON.stringify(renderer).includes(observedBootstrapTicket), 'ticket does not appear in the renderer state, DOM or bridge');

  const api = await page.evaluate(async () => {
    const call = async (url) => {
      const response = await fetch(url, { credentials: 'same-origin', cache: 'no-store' });
      return { status: response.status, headers: Object.fromEntries(response.headers.entries()), body: await response.json() };
    };
    return { info: await call('/api/app/info'), runs: await call('/api/runs'), detail: await call('/api/runs/smoke-run'), data: await call('/api/runs/smoke-run/data/state.json') };
  });
  report.api = api;
  check(api.info.status === 200 && api.info.body.ok === true && api.info.body.data.name === 'SE' && api.info.body.data.version === '0.1.0' && api.info.body.data.platform === process.platform && api.info.body.data.apiVersion === 1, '/api/app/info returns the shared versioned contract');
  check(api.runs.status === 200 && api.runs.body.ok === true && api.runs.body.data.runs.some((run) => run.runId === 'smoke-run' && run.projectName === 'Smoke Project' && run.status === 'running'), '/api/runs lists the formal fixture run');
  check(api.detail.status === 200 && api.detail.body.ok === true && api.detail.body.data.runId === 'smoke-run' && api.detail.body.data.sealed === false && typeof api.detail.body.data.manifest === 'object' && typeof api.detail.body.data.state === 'object', '/api/runs/:id returns manifest/state metadata');
  check(api.data.status === 200 && api.data.body.ok === true && api.data.body.data.path === 'state.json' && api.data.body.data.kind === 'file' && JSON.parse(api.data.body.data.content).status === 'running', '/api/runs/:id/data/state.json reads the fixture through the whitelist');
  check(!Object.keys(api.info.headers).some((name) => name.startsWith('access-control-')), 'API responses do not enable CORS');

  const externalApi = await externalFetch(`${origin}/api/runs`);
  report.security.unauthenticatedApi = { status: externalApi.status, body: externalApi.reachable ? JSON.parse(externalApi.text) : null, cors: Object.keys(externalApi.headers ?? {}).filter((name) => name.startsWith('access-control-')) };
  check(externalApi.reachable && externalApi.status === 401 && JSON.parse(externalApi.text).ok === false && JSON.parse(externalApi.text).error.code === 'UNAUTHENTICATED' && report.security.unauthenticatedApi.cors.length === 0, 'external request without a cookie receives structured 401 and no CORS headers');
  const replay = await externalFetch(bootstrapRequest.url);
  report.security.bootstrapReplay = { status: replay.status, body: replay.reachable ? JSON.parse(replay.text) : null };
  check(replay.reachable && replay.status === 401 && JSON.parse(replay.text).error.code === 'UNAUTHENTICATED', 'bootstrap ticket cannot be reused');

  const beforeReloadBootstrap = networkRequests.filter((item) => item.url.includes('/bootstrap')).length;
  await page.reload({ waitUntil: 'domcontentloaded', timeout: 20000 });
  await page.waitForSelector('[data-testid="app"]', { timeout: 20000 });
  await delay(500);
  const afterReload = await page.evaluate(async () => {
    const response = await fetch('/api/runs', { credentials: 'same-origin', cache: 'no-store' });
    return { href: location.href, hasApp: Boolean(document.querySelector('[data-testid="app"].se-app')), status: response.status, cookie: document.cookie };
  });
  const afterReloadBootstrap = networkRequests.filter((item) => item.url.includes('/bootstrap')).length;
  report.security.reload = { beforeReloadBootstrap, afterReloadBootstrap, ...afterReload };
  check(afterReload.status === 200 && afterReload.hasApp && afterReload.href === `${origin}/` && afterReload.cookie === '', 'reload keeps the HttpOnly session and real UI');
  check(afterReloadBootstrap === beforeReloadBootstrap, 'reload does not reuse or revisit bootstrap');

  const headers = await page.evaluate(async () => {
    const response = await fetch(location.href, { cache: 'no-store' });
    return { status: response.status, headers: Object.fromEntries(response.headers.entries()) };
  });
  const cspHeader = headers.headers['content-security-policy'];
  report.csp = { status: headers.status, csp: cspHeader, referrerPolicy: headers.headers['referrer-policy'], contentType: headers.headers['content-type'], xContentTypeOptions: headers.headers['x-content-type-options'], xFrameOptions: headers.headers['x-frame-options'] };
  check(headers.status === 200 && typeof cspHeader === 'string' && cspHeader.includes("default-src 'self'") && cspHeader.includes("script-src 'self'") && cspHeader.includes("connect-src 'self'") && cspHeader.includes("object-src 'none'") && cspHeader.includes("frame-ancestors 'none'") && !cspHeader.includes('unsafe-eval') && !cspHeader.includes('*') && !cspHeader.includes('https://') && !cspHeader.includes('ws:'), 'CSP is delivered as a strict response header');
  check(headers.headers['referrer-policy'] === 'no-referrer' && headers.headers['x-content-type-options'] === 'nosniff' && headers.headers['x-frame-options'] === 'DENY', 'document hardening headers present');
  const csp = await evaluateCsp(page);
  report.csp.probe = csp;
  const cspResources = csp.resources.map((url) => {
    try { return new URL(url).origin + new URL(url).pathname; } catch { return 'invalid'; }
  });
  report.csp.probeResources = cspResources;
  check(!csp.inlineScriptRan && csp.probeValue === 'clear' && csp.fetchRejected, 'CSP blocks inline script/handler and external fetch at runtime');
  check(csp.violations.some((item) => item.effectiveDirective.startsWith('script-src')) && csp.violations.some((item) => item.effectiveDirective.startsWith('img-src')) && csp.violations.some((item) => item.effectiveDirective.startsWith('connect-src')), 'CSP emits inline, image and connect violations');
  check(!networkRequests.some((item) => item.url.startsWith('https://csp-blocked.invalid') && item.status !== undefined), 'blocked probe requests never received an HTTP response');

  const permissions = await page.evaluate(async () => {
    const query = async (name) => {
      try { return (await navigator.permissions.query({ name })).state; } catch { return 'denied'; }
    };
    return { notifications: await query('notifications'), camera: await query('camera'), microphone: await query('microphone'), geolocation: await query('geolocation') };
  });
  report.permissions = permissions;
  check(Object.values(permissions).every((state) => state === 'denied'), 'renderer permission requests are denied by the desktop policy', JSON.stringify(permissions));

  const navigation = await page.evaluate(async () => {
    let popupOpened = false;
    try { popupOpened = window.open(`${location.origin}/api/runs`, '_blank') !== null; } catch { popupOpened = false; }
    try { window.location.href = 'https://outside.invalid/escape'; } catch { /* blocked navigation can reject the evaluation */ }
    await new Promise((resolve) => setTimeout(resolve, 500));
    return { popupOpened, href: location.href, appPresent: Boolean(document.querySelector('[data-testid="app"]')) };
  }).catch(() => ({ popupOpened: false, href: page.url(), appPresent: false }));
  const afterNavigation = page.url() === `${origin}/` && await page.locator('[data-testid="app"]').count() === 1;
  report.security.navigation = { ...navigation, pageUrl: page.url(), stillOnControlledRoot: afterNavigation };
  check(afterNavigation && page.url() === `${origin}/`, 'renderer navigation away from the controlled app is denied');
  await page.goto(`${origin}/`, { waitUntil: 'domcontentloaded', timeout: 20000 });
  await page.waitForSelector('[data-testid="app"]', { timeout: 20000 });

  fs.mkdirSync(artifactsDir, { recursive: true });
  const semanticSurface = () => {
    const style = getComputedStyle(document.documentElement);
    return {
      colorScheme: style.colorScheme,
      canvas: style.getPropertyValue('--se-color-canvas').trim(),
      surface: style.getPropertyValue('--se-color-surface').trim(),
      text: style.getPropertyValue('--se-color-text').trim(),
    };
  };
  await page.emulateMedia({ colorScheme: 'light' });
  await page.evaluate(() => {
    document.documentElement.dataset.theme = 'light';
    document.documentElement.style.colorScheme = 'light';
  });
  await page.waitForFunction(() => window.matchMedia('(prefers-color-scheme: light)').matches && document.documentElement.dataset.theme === 'light');
  await delay(350);
  const lightSemantic = await page.evaluate(semanticSurface);
  await page.screenshot({ path: path.join(artifactsDir, 'shell-light.png') });
  await page.emulateMedia({ colorScheme: 'dark' });
  await page.evaluate(() => {
    document.documentElement.dataset.theme = 'dark';
    document.documentElement.style.colorScheme = 'dark';
  });
  await page.waitForFunction(() => window.matchMedia('(prefers-color-scheme: dark)').matches && document.documentElement.dataset.theme === 'dark');
  await delay(350);
  const darkSemantic = await page.evaluate(semanticSurface);
  await page.screenshot({ path: path.join(artifactsDir, 'shell-dark.png') });
  for (const theme of ['light', 'dark']) {
    const screenshotPath = path.join(artifactsDir, `shell-${theme}.png`);
    const bytes = fs.readFileSync(screenshotPath);
    report.screenshots[theme] = {
      path: screenshotPath,
      bytes: bytes.length,
      sha256: createHash('sha256').update(bytes).digest('hex'),
      semantic: theme === 'light' ? lightSemantic : darkSemantic,
    };
  }
  const lightShot = report.screenshots.light;
  const darkShot = report.screenshots.dark;
  check(
    lightShot.bytes > 5000 && darkShot.bytes > 5000
      && lightShot.sha256 !== darkShot.sha256
      && lightShot.semantic.colorScheme === 'light' && darkShot.semantic.colorScheme === 'dark'
      && lightShot.semantic.canvas !== darkShot.semantic.canvas
      && lightShot.semantic.surface !== darkShot.semantic.surface
      && lightShot.semantic.text !== darkShot.semantic.text,
    'real window screenshots captured with distinct light and dark semantic themes',
    JSON.stringify({ light: lightShot.semantic, dark: darkShot.semantic }),
  );
  await page.emulateMedia({ colorScheme: 'light' });

  await electronApp.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0]?.minimize());
  await delay(350);
  const second = spawn(electronBinary, launchArgs, { cwd: packageRoot, env, stdio: 'ignore', windowsHide: true });
  const secondExit = await new Promise((resolve) => {
    const timer = setTimeout(() => resolve({ code: null, signal: 'timeout' }), 12000);
    second.once('exit', (code, signal) => { clearTimeout(timer); resolve({ code, signal }); });
    second.once('error', (error) => { clearTimeout(timer); resolve({ code: null, signal: String(error) }); });
  });
  await delay(800);
  const restored = await electronApp.evaluate(({ BrowserWindow }) => {
    const window = BrowserWindow.getAllWindows()[0];
    return { count: BrowserWindow.getAllWindows().length, minimized: window?.isMinimized(), visible: window?.isVisible() ?? false };
  });
  report.singleInstance = { secondLaunched: true, secondExit, ...restored };
  check(restored.count === 1 && restored.minimized === false && restored.visible === true && secondExit.code === 0, 'second launch exits and restores the single native window', JSON.stringify(report.singleInstance));
  const afterRestore = await electronApp.evaluate(async ({ BrowserWindow }, expectedOrigin) => {
    const window = BrowserWindow.getAllWindows()[0];
    return {
      url: window.webContents.getURL(),
      title: window.getTitle(),
      appMounted: await window.webContents.executeJavaScript("Boolean(document.querySelector('[data-testid=\"app\"].se-app'))"),
      expectedOrigin,
    };
  }, origin);
  report.singleInstance.afterRestore = afterRestore;
  check(afterRestore.url === `${origin}/` && afterRestore.title === 'SE run view' && afterRestore.appMounted === true, 'single window still hosts the real UI after restore');

  await electronApp.close();
  electronApp = null;
  await delay(400);
  const afterClose = await externalFetch(`${origin}/api/app/info`);
  report.lifecycle = { origin, afterCloseReachable: afterClose.reachable, afterCloseError: afterClose.reachable ? null : afterClose.error };
  check(afterClose.reachable === false, 'closing the app stops the controlled HTTP server');
  const sanitizedRequests = networkRequests.map((item) => ({ ...item, url: redact(item.url) }));
  report.network.allObserved = sanitizedRequests;
  report.network.blockedRequests = sanitizedRequests.filter((item) => item.status === undefined && (item.url.startsWith('https://') || item.url.startsWith('devtools://')));
  report.passed = true;
  console.log(`SMOKE PASS (${checks.length} checks): ${origin}, ${report.app.name} ${report.app.version}, platform=${process.platform}`);
  console.log(`  native window: ${native.title}, real UI mounted, bridge=${renderer.bridgeKeys.join('+')}, safe cookie=${sessionCookie.httpOnly}/${sessionCookie.secure}/${sessionCookie.sameSite}`);
  console.log(`  bootstrap: 303 once, replay=${replay.status}, unauthenticated API=${externalApi.status}, reload kept session=${afterReload.status}`);
  console.log(`  CSP: inline blocked, handler blocked, external fetch blocked, violations=${csp.violations.length}`);
  console.log('  screenshots: src/desktop/artifacts/shell-light.png, shell-dark.png');
} catch (error) {
  report.error = String(error?.stack ?? error);
  console.error(`SMOKE FAIL: ${report.error}`);
  if (electronApp) {
    try {
      const windows = electronApp.windows();
      if (windows.length > 0) await windows[0].screenshot({ path: path.join(artifactsDir, 'smoke-failure.png') });
    } catch { /* diagnostics only */ }
  }
  process.exitCode = 1;
} finally {
  if (electronApp) await electronApp.close().catch(() => {});
  report.electronLog.stdoutTail = report.electronLog.stdoutTail.join('').split(/\r?\n/).slice(-20).map(redact);
  report.electronLog.stderrTail = report.electronLog.stderrTail.join('').split(/\r?\n/).slice(-25).map(redact);
  report.network.allObserved = (report.network.allObserved ?? []).map((item) => ({ ...item, url: redact(item.url) }));
  report.checks = checks;
  const serialized = redact(JSON.stringify(report, null, 2));
  fs.writeFileSync(reportPath, serialized);
  fs.rmSync(tempRoot, { recursive: true, force: true });
  console.log(`Report written: ${reportPath} (passed=${report.passed})`);
}
