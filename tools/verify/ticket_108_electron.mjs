// Real Electron runtime driver for ticket 108a's screenshot colour acceptance.
// It launches this checkout with isolated profile directories, opens the real
// Settings UI through Playwright over CDP, clicks the light/dark theme radios,
// and captures the normal native window with the existing PrintWindow helper.
// It never injects CSS colours or uses system-level mouse/keyboard input.

import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import net from 'node:net';
import path from 'node:path';
import process from 'node:process';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const options = {};
for (let index = 2; index < process.argv.length; index += 1) {
  if (process.argv[index].startsWith('--')) {
    options[process.argv[index].slice(2)] = process.argv[index + 1];
    index += 1;
  }
}
const repo = path.resolve(options.repo || path.resolve(HERE, '..', '..'));
const stamp = new Date().toISOString().replace(/[-:.]/g, '');
const evidence = path.resolve(
  options['evidence-dir'] ||
    path.join(repo, '.se', 'ctx', '108a', `runtime-${stamp}-${process.pid}`),
);
const resultPath = path.resolve(
  options.result || path.join(evidence, 'electron-result.json'),
);
const python = options.python || 'python';
const WIN_HELPER = path.join(HERE, 'ticket_107_win32.py');
const dirs = {
  screenshots: path.join(evidence, 'screenshots'),
  logs: path.join(evidence, 'logs'),
  appdata: path.join(evidence, 'appdata'),
  published: path.join(evidence, 'published-runs'),
};
for (const directory of Object.values(dirs)) {
  fs.mkdirSync(directory, { recursive: true });
}
const state = {
  dev: null,
  browser: null,
  page: null,
  cdpPort: 0,
  hwnd: 0,
  windowInfo: null,
  screenshots: {},
  states: {},
  setupFailures: [],
  cleanup: null,
  transcript: [],
};

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const relative = (value) => path.relative(repo, value).replaceAll('\\', '/');

function line(message = '') {
  state.transcript.push(String(message));
  console.log(message);
}

function failure(message) {
  state.setupFailures.push(String(message));
  line(`FAIL [A3-runtime] ${message}`);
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
    throw new Error(
      `Win32 helper ${winArgs[0]} exit=${completed.status} spawnError=${completed.error?.message || ''} stdout=${stdout.slice(-1000)} stderr=${stderr.slice(-1000)}`,
    );
  }
  if (completed.error || completed.status !== 0 || !data.ok) {
    throw new Error(
      `Win32 helper ${winArgs[0]} exit=${completed.status}: ${JSON.stringify(data).slice(0, 1000)} stderr=${stderr.slice(-1000)}`,
    );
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

async function waitFor(fn, { timeout = 30000, interval = 250, label = 'condition' } = {}) {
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
  throw new Error(
    `等待超时 ${timeout}ms (${label})${lastError ? `: ${lastError.message}` : ''}`,
  );
}

function logTail(file, count = 25) {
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

function spawnLogged(command, commandArgs, { name, env }) {
  const stdoutPath = path.join(dirs.logs, `${name}.stdout.log`);
  const stderrPath = path.join(dirs.logs, `${name}.stderr.log`);
  const outFd = fs.openSync(stdoutPath, 'w');
  const errFd = fs.openSync(stderrPath, 'w');
  let child;
  try {
    child = spawn(command, commandArgs, {
      cwd: repo,
      env,
      windowsHide: true,
      stdio: ['ignore', outFd, errFd],
    });
  } finally {
    fs.closeSync(outFd);
    fs.closeSync(errFd);
  }
  child.on('error', (error) => line(`spawn ${name}: ${error.message}`));
  return { child, stdoutPath, stderrPath };
}

function startDev(cdpPort) {
  if (process.platform !== 'win32') {
    throw new Error('real Windows Electron native capture requires win32');
  }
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
  const { child, stdoutPath, stderrPath } = spawnLogged(
    process.env.ComSpec || 'cmd.exe',
    ['/d', '/s', '/c', command],
    { name: 'dev-electron', env },
  );
  state.dev = child;
  line(
    `$ ${command} (cwd=${repo}, rootPid=${child.pid}, isolatedUserData=${relative(dirs.appdata)})`,
  );
  line(`  stdout=${relative(stdoutPath)} stderr=${relative(stderrPath)}`);
  return { stdoutPath, stderrPath };
}

async function connectRuntime(cdpPort, stdoutPath, stderrPath) {
  const endpoint = `http://127.0.0.1:${cdpPort}`;
  let targets = [];
  await waitFor(
    async () => {
      if (state.dev.exitCode !== null) {
        const error = new Error(
          `npm dev exited=${state.dev.exitCode}\n${logTail(stderrPath)}\n${logTail(stdoutPath)}`,
        );
        error.fatal = true;
        throw error;
      }
      try {
        const response = await fetch(`${endpoint}/json/list`, {
          signal: AbortSignal.timeout(1200),
        });
        if (!response.ok) return false;
        targets = await response.json();
        return targets.some(
          (item) =>
            item.type === 'page' &&
            /127\.0\.0\.1|Software Engine/.test(`${item.url} ${item.title}`),
        );
      } catch {
        return false;
      }
    },
    { timeout: 120000, interval: 350, label: 'real Electron devtools page' },
  );
  line(
    `DEVTOOLS targets=${JSON.stringify(
      targets
        .filter((item) => item.type === 'page')
        .map((item) => ({ title: item.title, url: item.url })),
    )}`,
  );
  const { chromium } = await import(
    pathToFileURL(
      path.join(repo, 'src', 'desktop', 'node_modules', 'playwright-core', 'index.mjs'),
    ).href
  );
  state.browser = await chromium.connectOverCDP(endpoint);
  const pages = state.browser
    .contexts()
    .flatMap((context) => context.pages());
  state.page = pages.find((item) => /^http:\/\/127\.0\.0\.1/.test(item.url())) || pages[0];
  if (!state.page) throw new Error('CDP connected but no renderer page was found');
  await state.page.waitForSelector('[data-testid="app"]', {
    state: 'visible',
    timeout: 45000,
  });
  await state.page.waitForFunction(
    () => document.body.innerText.includes('Software Engine'),
    null,
    { timeout: 45000 },
  );
  line(`CDP attached renderer url=${state.page.url()} title=${await state.page.title()}`);
}

async function rendererState() {
  return state.page.evaluate(() => {
    const root = document.documentElement;
    return {
      url: location.href,
      title: document.title,
      viewport: {
        innerWidth: window.innerWidth,
        innerHeight: window.innerHeight,
        dpr: window.devicePixelRatio,
      },
      dataset: { ...root.dataset },
      colorScheme: root.style.colorScheme,
      bodyTextIncludesEngine: document.body.innerText.includes('Software Engine'),
      settingsRadios: [...document.querySelectorAll('input[name="settings-theme"]')].map(
        (element) => ({ value: element.value, checked: element.checked }),
      ),
    };
  });
}

async function recordState(label) {
  const value = await rendererState();
  state.states[label] = value;
  line(
    `RENDERER ${label}: dataset=${JSON.stringify(value.dataset)} colorScheme=${JSON.stringify(value.colorScheme)} viewport=${JSON.stringify(value.viewport)}`,
  );
  return value;
}

function capture(label) {
  const output = path.join(dirs.screenshots, `${label}.png`);
  const captured = callWin(['capture', '--hwnd', String(state.hwnd), '--out', output]);
  const entry = { ...captured, label };
  state.screenshots[label] = entry;
  line(
    `CAPTURE ${label}: path=${relative(output)} ${captured.width}x${captured.height} bytes=${captured.bytes} sha256=${captured.sha256}`,
  );
  if (!fs.existsSync(output)) {
    throw new Error(`capture helper reported success without file ${output}`);
  }
  return entry;
}

async function openSettings() {
  const page = state.page;
  const candidates = [
    page.getByRole('button', { name: /设置与诊断/ }).first(),
    page.getByText('设置与诊断', { exact: true }).first(),
  ];
  for (const candidate of candidates) {
    try {
      if ((await candidate.count()) > 0 && (await candidate.isVisible())) {
        await candidate.click({ timeout: 5000 });
        if (await page.locator('input[name="settings-theme"]').first().count()) {
          line('UI opened 设置与诊断 using a visible sidebar control');
          return;
        }
      }
    } catch {
      // Try the next observed UI candidate.
    }
  }
  const visibleButtons = await page.locator('button').evaluateAll((items) =>
    items
      .map((item) => (item.innerText || item.getAttribute('aria-label') || '').trim())
      .filter(Boolean)
      .slice(0, 80),
  );
  throw new Error(
    `settings control not found or radios did not render; visible buttons=${JSON.stringify(visibleButtons)}`,
  );
}

async function chooseTheme(theme) {
  const page = state.page;
  const radio = page.locator(`input[name="settings-theme"][value="${theme}"]`).first();
  await radio.waitFor({ state: 'attached', timeout: 10000 });
  await radio.evaluate((element) => element.click());
  await page.waitForFunction(
    (expected) => {
      const root = document.documentElement;
      return root.dataset.theme === expected && root.dataset.themePreference === expected;
    },
    theme,
    { timeout: 10000 },
  );
  await delay(1100);
  line(`UI clicked theme radio value=${theme}; observed data-theme=${theme}`);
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
    const result = spawnSync(
      'taskkill.exe',
      ['/PID', String(state.dev.pid), '/T', '/F'],
      { windowsHide: true, timeout: 15000 },
    );
    const decode = (buffer) => {
      if (!buffer?.length) return '';
      try {
        return new TextDecoder('gbk').decode(buffer).trim();
      } catch {
        return buffer.toString('utf8').trim();
      }
    };
    log.dev = {
      pid: state.dev.pid,
      status: result.status,
      stdout: decode(result.stdout),
      stderr: decode(result.stderr),
    };
  }
  await delay(700);
  state.cleanup = log;
  line(`CLEANUP ${JSON.stringify(log)}`);
}

async function main() {
  line(`ELECTRON_RUNTIME evidence=${relative(evidence)} repo=${repo} python=${python}`);
  try {
    state.cdpPort = await freePort();
    line(`PORTS electronRemoteDebugging=${state.cdpPort}`);
    const { stdoutPath, stderrPath } = startDev(state.cdpPort);
    await connectRuntime(state.cdpPort, stdoutPath, stderrPath);
    state.windowInfo = callWin(['inspect', '--root-pid', String(state.dev.pid)]);
    state.hwnd = state.windowInfo.hwnd;
    line(
      `WINDOW hwnd=${state.hwnd} rect=${JSON.stringify(state.windowInfo.rect)} client=${JSON.stringify(state.windowInfo.client)} title=${state.windowInfo.title}`,
    );
    if (!Number.isInteger(state.hwnd) || state.hwnd <= 0) {
      throw new Error(`invalid hwnd ${JSON.stringify(state.hwnd)}`);
    }
    await waitFor(
      async () => {
        const current = await rendererState();
        return current.bodyTextIncludesEngine && current.dataset.theme;
      },
      { timeout: 15000, label: 'renderer themed' },
    );
    await delay(800);
    await recordState('initial');
    capture('initial');
    await openSettings();
    await chooseTheme('light');
    await recordState('light');
    capture('light');
    await chooseTheme('dark');
    await recordState('dark');
    capture('dark');
  } catch (error) {
    failure(`Electron runtime capture failed: ${error.stack || error.message}`);
  } finally {
    await cleanupAll();
  }
  const ok =
    state.setupFailures.length === 0 &&
    ['initial', 'light', 'dark'].every((name) => Boolean(state.screenshots[name]));
  const result = {
    ok,
    evidenceDir: evidence,
    devPid: state.dev?.pid || null,
    cdpPort: state.cdpPort,
    hwnd: state.hwnd,
    windowInfo: state.windowInfo,
    screenshots: state.screenshots,
    states: state.states,
    setupFailures: state.setupFailures,
    cleanup: state.cleanup,
  };
  fs.mkdirSync(path.dirname(resultPath), { recursive: true });
  fs.writeFileSync(resultPath, `${JSON.stringify(result, null, 2)}\n`, 'utf8');
  fs.writeFileSync(
    path.join(evidence, 'electron-driver.log'),
    `${state.transcript.join('\n')}\n`,
    'utf8',
  );
  line(
    `RUNTIME_RESULT ${JSON.stringify({
      ok,
      failureCount: state.setupFailures.length,
      screenshots: Object.keys(state.screenshots),
      result: relative(resultPath),
    })}`,
  );
  process.exitCode = ok ? 0 : 1;
}

await main();
