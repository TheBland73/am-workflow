// Real Electron runtime driver for ticket 107b (Windows desktop evidence).
// It launches the checkout's development entry with isolated user data, drives
// the real Settings theme radios through Playwright over CDP, and captures the
// native window with the existing PrintWindow helper. It never injects colors
// or calls production IPC directly: only a user click changes the theme.

import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import net from 'node:net';
import path from 'node:path';
import process from 'node:process';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const argv = process.argv.slice(2);
const options = {};
for (let i = 0; i < argv.length; i += 1) {
  if (argv[i].startsWith('--')) {
    options[argv[i].slice(2)] = argv[i + 1];
    i += 1;
  }
}
const repo = path.resolve(options.repo || path.resolve(HERE, '..', '..'));
const stamp = new Date().toISOString().replace(/[-:.]/g, '');
const evidence = path.resolve(options['evidence-dir'] || path.join(repo, '.se', 'ctx', '107b', `runtime-${stamp}-${process.pid}`));
const resultPath = path.resolve(options.result || path.join(evidence, 'electron-result.json'));
const python = options.python || 'python';
const WIN_HELPER = path.join(HERE, 'ticket_107_win32.py');
const dirs = {
  evidence,
  observations: path.join(evidence, 'observations'),
  screenshots: path.join(evidence, 'screenshots'),
  logs: path.join(evidence, 'logs'),
  appdata: path.join(evidence, 'appdata'),
  published: path.join(evidence, 'published-runs'),
};
for (const directory of Object.values(dirs)) fs.mkdirSync(directory, { recursive: true });
const state = {
  dev: null,
  browser: null,
  page: null,
  hwnd: 0,
  cdpPort: 0,
  info: null,
  uia: null,
  nativeButtons: [],
  screenshots: {},
  states: {},
  setupFailures: [],
  transcript: [],
  cleanup: null,
};

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const relative = (value) => path.relative(repo, value).replaceAll('\\', '/');

function line(message = '') {
  state.transcript.push(String(message));
  console.log(message);
}

function writeObservation(name, value) {
  const target = path.join(dirs.observations, name.endsWith('.json') ? name : `${name}.json`);
  fs.mkdirSync(path.dirname(target), { recursive: true });
  fs.writeFileSync(target, `${JSON.stringify(value, null, 2)}\n`, 'utf8');
  return target;
}

function failure(message) {
  state.setupFailures.push(String(message));
  line(`FAIL [B1-runtime] ${message}`);
}

function callWin(winArgs) {
  const completed = spawnSync(python, ['-X', 'utf8', WIN_HELPER, ...winArgs], {
    cwd: repo,
    env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' },
    encoding: 'utf8',
    windowsHide: true,
    timeout: 45000,
    maxBuffer: 16 * 1024 * 1024,
  });
  const stdout = (completed.stdout || '').trim();
  const stderr = (completed.stderr || '').trim();
  const last = stdout.split(/\r?\n/).filter(Boolean).at(-1) || '';
  let data;
  try {
    data = JSON.parse(last);
  } catch {
    throw new Error(`Win32 helper ${winArgs[0]} exit=${completed.status} spawnError=${completed.error?.message || ''} stdout=${stdout.slice(-1000)} stderr=${stderr.slice(-1000)}`);
  }
  if (completed.error || completed.status !== 0 || !data.ok) {
    throw new Error(`Win32 helper ${winArgs[0]} exit=${completed.status}: ${JSON.stringify(data).slice(0, 1000)} stderr=${stderr.slice(-1000)}`);
  }
  return data;
}

function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const port = server.address().port;
      server.close(() => resolve(port));
    });
  });
}

async function waitFor(fn, { timeout = 30000, interval = 200, label = 'condition' } = {}) {
  const started = Date.now();
  let lastError = null;
  while (Date.now() - started < timeout) {
    try {
      const value = await fn();
      if (value) return value;
    } catch (error) {
      lastError = error;
      if (error?.fatal) throw error;
    }
    await delay(interval);
  }
  throw new Error(`等待超时 ${timeout}ms (${label})${lastError ? `: ${lastError.message}` : ''}`);
}

function logTail(file, count = 18) {
  try {
    return fs.readFileSync(file, 'utf8').trim().split(/\r?\n/).slice(-count).join('\n');
  } catch {
    return '';
  }
}

function childEnv(extra) {
  const env = { ...process.env };
  for (const key of Object.keys(env)) {
    if (/^(SE_|ANTHROPIC_|DEEPSEEK_|OPENAI_|ELECTRON_)/i.test(key)) delete env[key];
  }
  return { ...env, ...extra };
}

function spawnLogged(command, commandArgs, { name, env, cwd = repo }) {
  const stdoutPath = path.join(dirs.logs, `${name}.stdout.log`);
  const stderrPath = path.join(dirs.logs, `${name}.stderr.log`);
  const outFd = fs.openSync(stdoutPath, 'w');
  const errFd = fs.openSync(stderrPath, 'w');
  let child;
  try {
    child = spawn(command, commandArgs, { cwd, env, windowsHide: true, stdio: ['ignore', outFd, errFd] });
  } finally {
    fs.closeSync(outFd);
    fs.closeSync(errFd);
  }
  child.on('error', (error) => line(`spawn ${name}: ${error.message}`));
  return { child, stdoutPath, stderrPath };
}

function startDev(cdpPort) {
  if (process.platform !== 'win32') throw new Error('real Windows Electron native capture requires win32');
  const env = childEnv({
    SE_DESKTOP_USER_DATA_DIR: dirs.appdata,
    SE_DESKTOP_RUNS_DIR: dirs.published,
    SE_DESKTOP_SOFTWARE_RENDERING: '1',
    NO_COLOR: '1',
    FORCE_COLOR: '0',
    PYTHONIOENCODING: 'utf-8',
    PYTHONUTF8: '1',
  });
  const command = `npm.cmd --prefix src/desktop run dev -- --remoteDebuggingPort ${cdpPort}`;
  const { child, stdoutPath, stderrPath } = spawnLogged(process.env.ComSpec || 'cmd.exe', ['/d', '/s', '/c', command], { name: 'dev-electron', env });
  state.dev = child;
  line(`$ ${command} (cwd=${repo}, rootPid=${child.pid}, isolatedUserData=${relative(dirs.appdata)})`);
  line(`  stdout=${relative(stdoutPath)} stderr=${relative(stderrPath)}`);
  return { stdoutPath, stderrPath };
}

async function connectRuntime(cdpPort, stdoutPath, stderrPath) {
  const endpoint = `http://127.0.0.1:${cdpPort}`;
  let targets = [];
  await waitFor(async () => {
    if (state.dev.exitCode !== null) {
      const error = new Error(`npm dev exited=${state.dev.exitCode}\n${logTail(stderrPath)}\n${logTail(stdoutPath)}`);
      error.fatal = true;
      throw error;
    }
    try {
      const response = await fetch(`${endpoint}/json/list`, { signal: AbortSignal.timeout(1200) });
      if (!response.ok) return false;
      targets = await response.json();
      return targets.some((item) => item.type === 'page' && /127\.0\.0\.1|Software Engine/.test(`${item.url} ${item.title}`));
    } catch {
      return false;
    }
  }, { timeout: 120000, interval: 350, label: 'real Electron devtools page' });
  line(`DEVTOOLS targets=${JSON.stringify(targets.filter((item) => item.type === 'page').map((item) => ({ title: item.title, url: item.url })))}`);
  const { chromium } = await import(pathToFileURL(path.join(repo, 'src', 'desktop', 'node_modules', 'playwright-core', 'index.mjs')).href);
  state.browser = await chromium.connectOverCDP(endpoint);
  const pages = state.browser.contexts().flatMap((context) => context.pages());
  state.page = pages.find((item) => /^http:\/\/127\.0\.0\.1/.test(item.url())) || pages[0];
  if (!state.page) throw new Error('CDP connected but no renderer page was found');
  await state.page.waitForSelector('[data-testid="app"]', { state: 'visible', timeout: 45000 });
  await state.page.waitForFunction(() => document.body.innerText.includes('Software Engine'), null, { timeout: 45000 });
  line(`CDP attached renderer url=${state.page.url()} title=${await state.page.title()}`);
}

async function rendererState() {
  return state.page.evaluate(() => {
    const root = document.documentElement;
    const rectOf = (element) => {
      if (!element) return null;
      const rect = element.getBoundingClientRect();
      return { left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom, width: rect.width, height: rect.height };
    };
    let bridgeKeys = [];
    let bridgeError = null;
    try {
      bridgeKeys = window.seDesktop && typeof window.seDesktop === 'object' ? Object.keys(window.seDesktop).sort() : [];
    } catch (error) {
      bridgeError = String(error);
    }
    return {
      url: location.href,
      title: document.title,
      viewport: { innerWidth: window.innerWidth, innerHeight: window.innerHeight, dpr: window.devicePixelRatio },
      dataset: { ...root.dataset },
      colorScheme: root.style.colorScheme,
      seDesktopMethods: bridgeKeys,
      seDesktopTitlebarType: typeof window.seDesktop?.setTitleBarTheme,
      literalDesktopPresent: Object.hasOwn(window, 'desktop'),
      bridgeError,
      topbarRect: rectOf(document.querySelector('.se-shell__topbar')),
      bodyTextIncludesEngine: document.body.innerText.includes('Software Engine'),
      settingsRadios: [...document.querySelectorAll('input[name="settings-theme"]')].map((element) => ({ value: element.value, checked: element.checked })),
    };
  });
}

async function capture(label, filename) {
  const output = path.join(dirs.screenshots, filename);
  const captured = callWin(['capture', '--hwnd', String(state.hwnd), '--out', output]);
  const entry = { ...captured, label };
  state.screenshots[label] = entry;
  writeObservation(`capture-${label}`, entry);
  line(`CAPTURE ${label}: path=${relative(output)} ${captured.width}x${captured.height} bytes=${captured.bytes} sha256=${captured.sha256}`);
  if (!fs.existsSync(output)) throw new Error(`capture helper reported success without file ${output}`);
  return entry;
}

async function recordState(label) {
  const value = await rendererState();
  state.states[label] = value;
  writeObservation(`state-${label}`, value);
  line(`RENDERER ${label}: dataset=${JSON.stringify(value.dataset)} colorScheme=${JSON.stringify(value.colorScheme)} seDesktopTitlebar=${JSON.stringify(value.seDesktopTitlebarType)} methods=${JSON.stringify(value.seDesktopMethods)} literalDesktop=${value.literalDesktopPresent}`);
  return value;
}

async function openSettings() {
  const page = state.page;
  const byButton = page.getByRole('button', { name: /设置与诊断/ }).first();
  const byText = page.getByText('设置与诊断', { exact: true }).first();
  const candidates = [byButton, byText];
  for (const candidate of candidates) {
    try {
      if ((await candidate.count()) > 0 && await candidate.isVisible()) {
        await candidate.click({ timeout: 5000 });
        if (await page.locator('input[name="settings-theme"]').first().count()) {
          line('UI opened 设置与诊断 using a visible sidebar control');
          return;
        }
      }
    } catch {
      // Try the next observed candidate.
    }
  }
  const visibleButtons = await page.locator('button').evaluateAll((items) => items.map((item) => (item.innerText || item.getAttribute('aria-label') || '').trim()).filter(Boolean).slice(0, 80));
  throw new Error(`settings control not found or radios did not render; visible buttons=${JSON.stringify(visibleButtons)}`);
}

async function chooseTheme(theme) {
  const page = state.page;
  const radio = page.locator(`input[name="settings-theme"][value="${theme}"]`).first();
  await radio.waitFor({ state: 'attached', timeout: 10000 });
  await radio.evaluate((element) => element.click());
  await page.waitForFunction((expected) => {
    const root = document.documentElement;
    return root.dataset.theme === expected && root.dataset.themePreference === expected;
  }, theme, { timeout: 10000 });
  await delay(900);
  line(`UI clicked theme radio value=${theme}; observed data-theme=${theme} data-theme-preference=${theme}`);
}

async function cleanupAll() {
  const log = {};
  if (state.browser) {
    try {
      await Promise.race([state.browser.close(), delay(4000)]);
      log.cdp = 'disconnected';
    } catch (error) {
      log.cdp = `error: ${error.message}`;
    }
  }
  if (state.dev?.pid) {
    const result = spawnSync('taskkill.exe', ['/PID', String(state.dev.pid), '/T', '/F'], { windowsHide: true, timeout: 15000 });
    const decode = (buffer) => {
      if (!buffer?.length) return '';
      try {
        return new TextDecoder('gbk').decode(buffer).trim();
      } catch {
        return buffer.toString('utf8').trim();
      }
    };
    log.dev = { pid: state.dev.pid, status: result.status, stdout: decode(result.stdout), stderr: decode(result.stderr) };
  }
  await delay(700);
  log.electronProcessesForRepo = (() => {
    try {
      const ps = spawnSync('powershell.exe', ['-NoProfile', '-Command', "Get-CimInstance Win32_Process -Filter \"Name='electron.exe'\" | Where-Object { $_.CommandLine -like '*D:\\Project\\SE\\src\\desktop*' } | Select-Object -ExpandProperty ProcessId"], { encoding: 'utf8', windowsHide: true, timeout: 10000 });
      return (ps.stdout || '').trim().split(/\r?\n/).filter(Boolean);
    } catch {
      return [];
    }
  })();
  state.cleanup = log;
  writeObservation('cleanup', log);
  line(`CLEANUP ${JSON.stringify(log)}`);
  return log;
}

async function main() {
  line(`ELECTRON_RUNTIME evidence=${relative(evidence)} repo=${repo} python=${python}`);
  try {
    state.cdpPort = await freePort();
    line(`PORTS electronRemoteDebugging=${state.cdpPort}`);
    const { stdoutPath, stderrPath } = startDev(state.cdpPort);
    await connectRuntime(state.cdpPort, stdoutPath, stderrPath);
    state.info = callWin(['inspect', '--root-pid', String(state.dev.pid)]);
    state.hwnd = state.info.hwnd;
    writeObservation('initial-window', state.info);
    line(`WINDOW hwnd=${state.hwnd} rect=${JSON.stringify(state.info.rect)} client=${JSON.stringify(state.info.client)} title=${state.info.title}`);
    if (!Number.isInteger(state.hwnd) || state.hwnd <= 0) throw new Error(`invalid hwnd ${JSON.stringify(state.hwnd)}`);
    await waitFor(async () => {
      const current = await rendererState();
      return current.bodyTextIncludesEngine && current.dataset.theme;
    }, { timeout: 15000, label: 'renderer themed' });
    // Initial screenshot records what the creation path painted before any
    // theme click. Python samples it as supporting evidence for default light.
    await delay(900);
    await recordState('initial');
    await capture('initial', 'initial.png');
    await openSettings();
    await chooseTheme('light');
    await recordState('light');
    await capture('light', 'light.png');
    await chooseTheme('dark');
    await recordState('dark');
    await capture('dark', 'dark.png');
    await chooseTheme('light');
    await recordState('light-again');
    await capture('light-again', 'light-again.png');
    state.uia = callWin(['uia', '--hwnd', String(state.hwnd)]);
    writeObservation('native-uia', state.uia);
    state.nativeButtons = (state.uia.controls || []).filter((item) => item.controlType === 'Button' && ['最小化', '最大化', '关闭'].includes(item.name)).map((item) => ({ name: item.name, rect: item.rect, enabled: item.enabled, offscreen: item.offscreen }));
    line(`RAW NATIVE UIA buttons=${JSON.stringify(state.nativeButtons)}`);
    if (state.nativeButtons.length !== 3 || new Set(state.nativeButtons.map((item) => item.name)).size !== 3) {
      throw new Error(`expected three native caption buttons, observed ${JSON.stringify(state.nativeButtons)}`);
    }
  } catch (error) {
    failure(`Electron runtime capture failed: ${error.stack || error.message}`);
  } finally {
    await cleanupAll();
  }
  const ok = state.setupFailures.length === 0 && Object.keys(state.screenshots).length >= 4 && state.nativeButtons.length === 3;
  const result = {
    ok,
    evidenceDir: evidence,
    devPid: state.dev?.pid || null,
    cdpPort: state.cdpPort,
    hwnd: state.hwnd,
    windowInfo: state.info,
    nativeButtons: state.nativeButtons,
    uia: state.uia,
    screenshots: state.screenshots,
    states: state.states,
    setupFailures: state.setupFailures,
    cleanup: state.cleanup,
  };
  fs.mkdirSync(path.dirname(resultPath), { recursive: true });
  fs.writeFileSync(resultPath, `${JSON.stringify(result, null, 2)}\n`, 'utf8');
  fs.writeFileSync(path.join(evidence, 'electron-driver.log'), `${state.transcript.join('\n')}\n`, 'utf8');
  line(`RUNTIME_RESULT ${JSON.stringify({ ok, failureCount: state.setupFailures.length, screenshots: Object.keys(state.screenshots), result: relative(resultPath) })}`);
  process.exitCode = ok ? 0 : 1;
}

await main();
