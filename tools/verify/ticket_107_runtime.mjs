// Independent runtime acceptance driver for ticket 107a.
// It launches the real development entry, observes native windows/input with
// ticket_107_win32.py, and uses Playwright only to inspect the renderer and
// drive the existing UI when creating an active task. No production module is
// imported or mocked. All generated files stay under the evidence directory.

import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import net from 'node:net';
import path from 'node:path';
import process from 'node:process';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const WIN_HELPER = path.join(HERE, 'ticket_107_win32.py');
const args = process.argv.slice(2);
const options = {};
for (let i = 0; i < args.length; i += 1) {
  if (args[i].startsWith('--')) {
    options[args[i].slice(2)] = args[i + 1];
    i += 1;
  }
}
const repo = path.resolve(options.repo || path.resolve(HERE, '..', '..'));
const stamp = new Date().toISOString().replace(/[-:.]/g, '');
const evidence = path.resolve(options['evidence-dir'] || path.join(repo, '.se', 'ctx', '107a', `runtime-${stamp}-${process.pid}`));
const python = path.resolve(options.python || process.execPath);
const DIRS = {
  evidence,
  observations: path.join(evidence, 'observations'),
  screenshots: path.join(evidence, 'screenshots'),
  fixtures: path.join(evidence, 'fixtures'),
  logs: path.join(evidence, 'logs'),
  appdata: path.join(evidence, 'appdata'),
  published: path.join(evidence, 'published-runs'),
};
for (const directory of Object.values(DIRS)) fs.mkdirSync(directory, { recursive: true });
const rel = (value) => path.relative(repo, value).replaceAll('\\', '/');
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const state = { stage: 'A3', checks: [], failures: [], dev: null, provider: null, browser: null, page: null, hwnd: 0, cleanupSaved: false };
const transcript = [];

function line(message = '') {
  transcript.push(message);
  console.log(message);
}
function writeJson(name, data) {
  const target = name.includes('/') || name.includes('\\') ? path.join(DIRS.observations, name) : path.join(DIRS.observations, `${name}.json`);
  fs.mkdirSync(path.dirname(target), { recursive: true });
  fs.writeFileSync(target, `${JSON.stringify(data, null, 2)}\n`, 'utf8');
  return target;
}
function check(gate, name, condition, detail) {
  const passed = Boolean(condition);
  line(`${passed ? 'PASS' : 'FAIL'} [${gate}] ${name}: ${detail}`);
  state.checks.push({ gate, name, passed, detail });
  if (!passed) state.failures.push({ gate, name, detail });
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
    throw new Error(`Win32 helper ${winArgs[0]} exit=${completed.status} spawnError=${completed.error?.message || ''} stdout=${stdout} stderr=${stderr}`);
  }
  if (completed.error || completed.status !== 0 || !data.ok) {
    throw new Error(`Win32 helper ${winArgs[0]} exit=${completed.status}: ${JSON.stringify(data)} stderr=${stderr}`);
  }
  return data;
}
function win(label, winArgs) {
  const data = callWin(winArgs);
  writeJson(label, data);
  return data;
}
function capture(label, hwnd, filename) {
  const output = path.join(DIRS.screenshots, filename);
  const result = win(`capture-${label}`, ['capture', '--hwnd', String(hwnd), '--out', output]);
  line(`  saved ${rel(result.path)} ${result.width}x${result.height} bytes=${result.bytes} sha256=${result.sha256}`);
  return result;
}
async function waitFor(fn, { timeout = 30000, interval = 200, label = 'condition' } = {}) {
  const started = Date.now();
  let lastError;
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
function portOpen(port) {
  return new Promise((resolve) => {
    const socket = net.connect({ host: '127.0.0.1', port });
    socket.setTimeout(400);
    socket.once('connect', () => { socket.destroy(); resolve(true); });
    socket.once('error', () => resolve(false));
    socket.once('timeout', () => { socket.destroy(); resolve(false); });
  });
}
function logTail(file, count = 12) {
  try { return fs.readFileSync(file, 'utf8').trim().split(/\r?\n/).slice(-count).join('\n'); } catch { return ''; }
}
function childEnv(extra) {
  const env = { ...process.env };
  for (const key of Object.keys(env)) {
    if (/^(SE_|ANTHROPIC_|DEEPSEEK_|OPENAI_|ELECTRON_)/i.test(key)) delete env[key];
  }
  return { ...env, ...extra };
}
function spawnLogged(command, commandArgs, { name, env, cwd = repo }) {
  const stdoutPath = path.join(DIRS.logs, `${name}.stdout.log`);
  const stderrPath = path.join(DIRS.logs, `${name}.stderr.log`);
  const outFd = fs.openSync(stdoutPath, 'w');
  const errFd = fs.openSync(stderrPath, 'w');
  let child;
  try {
    child = spawn(command, commandArgs, { cwd, env, windowsHide: true, stdio: ['ignore', outFd, errFd] });
  } finally {
    fs.closeSync(outFd);
    fs.closeSync(errFd);
  }
  child.on('error', (error) => line(`  spawn ${name}: ${error.message}`));
  return { child, stdoutPath, stderrPath };
}

async function startProvider(port) {
  const projectPython = path.join(repo, '.venv', 'Scripts', 'python.exe');
  const providerPython = fs.existsSync(projectPython) ? projectPython : python;
  const { child, stdoutPath, stderrPath } = spawnLogged(providerPython, ['-X', 'utf8', path.join(repo, 'tools', 'fake_provider.py'), '--port', String(port), '--scenario', 'owner-decision'], {
    name: 'fake-provider',
    env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' },
  });
  state.provider = child;
  await waitFor(async () => {
    if (child.exitCode !== null) {
      const error = new Error(`fake provider 已退出 exit=${child.exitCode}: ${logTail(stderrPath)}`);
      error.fatal = true;
      throw error;
    }
    return portOpen(port);
  }, { timeout: 20000, interval: 150, label: 'fake provider listening' });
  line(`FAKE_PROVIDER ready pid=${child.pid} port=${port} scenario=owner-decision log=${rel(stdoutPath)}`);
}

function startDev(cdpPort) {
  const env = childEnv({
    SE_DESKTOP_USER_DATA_DIR: DIRS.appdata,
    SE_DESKTOP_RUNS_DIR: DIRS.published,
    SE_DESKTOP_SOFTWARE_RENDERING: '1',
    NO_COLOR: '1',
    FORCE_COLOR: '0',
    PYTHONIOENCODING: 'utf-8',
    PYTHONUTF8: '1',
  });
  if (process.platform !== 'win32') throw new Error('ticket_107 runtime requires a Windows desktop session for Win32 evidence');
  const command = `npm.cmd --prefix src/desktop run dev -- --remoteDebuggingPort ${cdpPort}`;
  const { child, stdoutPath, stderrPath } = spawnLogged(process.env.ComSpec || 'cmd.exe', ['/d', '/s', '/c', command], { name: 'dev-electron', env });
  state.dev = child;
  line(`$ ${command} (cwd=${repo}, rootPid=${child.pid}, isolated userData=${rel(DIRS.appdata)})`);
  line(`  stdout=${rel(stdoutPath)} stderr=${rel(stderrPath)}`);
  return { child, stdoutPath, stderrPath };
}

async function connectRuntime(cdpPort, stdoutPath, stderrPath) {
  const endpoint = `http://127.0.0.1:${cdpPort}`;
  let targets = [];
  await waitFor(async () => {
    if (state.dev.exitCode !== null) {
      const error = new Error(`npm dev 已退出 exit=${state.dev.exitCode}: ${logTail(stderrPath)}\n${logTail(stdoutPath)}`);
      error.fatal = true;
      throw error;
    }
    try {
      const response = await fetch(`${endpoint}/json/list`, { signal: AbortSignal.timeout(1200) });
      if (!response.ok) return false;
      targets = await response.json();
      return targets.some((item) => item.type === 'page' && /127\.0\.0\.1|Software Engine/.test(`${item.url} ${item.title}`));
    } catch { return false; }
  }, { timeout: 120000, interval: 350, label: 'real Electron devtools page' });
  line(`DEVTOOLS targets=${JSON.stringify(targets.filter((item) => item.type === 'page').map((item) => ({ title: item.title, url: item.url })))}`);
  const { chromium } = await import(pathToFileURL(path.join(repo, 'src', 'desktop', 'node_modules', 'playwright-core', 'index.mjs')).href);
  state.browser = await chromium.connectOverCDP(endpoint);
  const pages = state.browser.contexts().flatMap((context) => context.pages());
  state.page = pages.find((item) => /^http:\/\/127\.0\.0\.1/.test(item.url())) || pages[0];
  if (!state.page) throw new Error('CDP 已连接但没有 renderer page');
  await state.page.waitForSelector('[data-testid="app"]', { state: 'visible', timeout: 45000 });
  await state.page.waitForFunction(() => document.body.innerText.includes('Software Engine'), null, { timeout: 45000 });
  line(`CDP attached renderer url=${state.page.url()} title=${await state.page.title()}`);
}

async function domMetrics(page) {
  return page.evaluate(() => {
    const rectOf = (element) => {
      const rect = element.getBoundingClientRect();
      return { left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom, width: rect.width, height: rect.height };
    };
    const topbar = document.querySelector('.se-shell__topbar');
    if (!topbar) throw new Error('missing .se-shell__topbar');
    const style = getComputedStyle(topbar);
    const buttons = [...topbar.querySelectorAll('button, a, input, select, textarea')].map((element) => {
      const computed = getComputedStyle(element);
      return {
        tag: element.tagName,
        label: element.getAttribute('aria-label') || (element.textContent || '').trim().slice(0, 80),
        disabled: Boolean(element.disabled),
        rect: rectOf(element),
        appRegion: computed.webkitAppRegion || computed.getPropertyValue('-webkit-app-region') || '',
      };
    });
    const slots = [...topbar.querySelectorAll('.se-shell__toolbar-slot')].map((element) => ({
      className: element.className,
      rect: rectOf(element),
      display: getComputedStyle(element).display,
      text: (element.textContent || '').trim().slice(0, 80),
    }));
    return {
      url: location.href,
      title: document.title,
      innerWidth: window.innerWidth,
      innerHeight: window.innerHeight,
      devicePixelRatio: window.devicePixelRatio,
      topbar: {
        rect: rectOf(topbar),
        appRegion: style.webkitAppRegion || style.getPropertyValue('-webkit-app-region') || '',
        backgroundColor: style.backgroundColor,
      },
      buttons,
      slots,
      documentClient: { width: document.documentElement.clientWidth, height: document.documentElement.clientHeight },
    };
  });
}
function screenScale(info, metrics) {
  return { x: info.client.width / metrics.innerWidth, y: info.client.height / metrics.innerHeight };
}
function cssRectToScreen(info, metrics, rect) {
  const scale = screenScale(info, metrics);
  return {
    left: info.client.originX + rect.left * scale.x,
    top: info.client.originY + rect.top * scale.y,
    right: info.client.originX + rect.right * scale.x,
    bottom: info.client.originY + rect.bottom * scale.y,
  };
}
function cssPointToScreen(info, metrics, x, y) {
  const scale = screenScale(info, metrics);
  return [Math.round(info.client.originX + x * scale.x), Math.round(info.client.originY + y * scale.y)];
}
const uiaRectToScreen = (rect) => ({ left: rect[0], top: rect[1], right: rect[0] + rect[2], bottom: rect[1] + rect[3] });
function intersectionArea(a, b) {
  return Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left)) * Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top));
}
function nativeButtonsFromUia(uia) {
  return ['最小化', '最大化', '关闭'].map((name) => uia.controls.find((item) => item.controlType === 'Button' && item.name === name)).filter(Boolean);
}

async function checkWindow(page) {
  state.stage = 'A3';
  line('\n===== A3 真实开发入口 / 无系统标题栏 / 原生三键 / 真实拖拽与双击 / no-drag =====');
  const info = win('a3-initial-window', ['inspect', '--root-pid', String(state.dev.pid)]);
  state.hwnd = info.hwnd;
  line(`RAW A3 initial Win32: ${JSON.stringify({ hwnd: info.hwnd, pid: info.pid, title: info.title, className: info.className, rect: info.rect, client: info.client, insets: info.insets, dwmFrame: info.dwmFrame, dpi: info.dpi, metrics: info.metrics, style: info.style, exStyle: info.exStyle, zoomed: info.zoomed, minimized: info.minimized, visible: info.visible })}`);
  check('A3', '真实窗口正常可见', info.visible && !info.minimized && !info.zoomed && info.rect.width > 1000 && info.rect.height > 700,
    `hwnd=${info.hwnd} title=${info.title} class=${info.className} rect=${JSON.stringify(info.rect)} visible=${info.visible} IsZoomed=${info.zoomed} IsIconic=${info.minimized}`);
  check('A3', '无系统标题栏（物理客户区上内缩为 0）', info.insets.top <= 1 && info.insets.top < info.metrics.captionHeight && info.client.height >= info.rect.height - info.metrics.captionHeight,
    `insets=${JSON.stringify(info.insets)} physicalClient=${info.client.width}x${info.client.height} outer=${info.rect.width}x${info.rect.height} dpi=${info.dpi} systemCaptionMetric=${info.metrics.captionHeight}px style=${info.style}（不单凭保留的样式位判断；以实际客户区/DWM 数值与截图为准）`);
  capture('a3-main-normal', info.hwnd, 'a3-main-normal.png');

  const mainUia = win('a3-main-uia', ['uia', '--hwnd', String(info.hwnd)]);
  const nativeButtons = nativeButtonsFromUia(mainUia);
  line(`RAW A3 native UIA controls: ${JSON.stringify(mainUia.controls.filter((item) => item.controlType === 'Button').map((item) => ({ type: item.controlType, name: item.name, rect: item.rect, enabled: item.enabled, offscreen: item.offscreen })))}`);
  const topLimit = info.rect.top + Math.min(140, info.rect.height * 0.2);
  const threeKeys = nativeButtons.length === 3 && new Set(nativeButtons.map((item) => item.name)).size === 3 && nativeButtons.every((item) => Array.isArray(item.rect) && item.rect[2] > 0 && item.rect[3] > 0 && item.enabled && !item.offscreen && item.rect[0] >= info.rect.left + info.rect.width * 0.6 && item.rect[1] >= info.rect.top - 2 && item.rect[1] <= topLimit && item.rect[0] + item.rect[2] <= info.rect.right + 2 && item.rect[1] + item.rect[3] <= topLimit + 90);
  const ordered = [...nativeButtons].sort((a, b) => a.rect[0] - b.rect[0]).map((item) => item.name).join(',');
  check('A3', '右上角存在可见原生三键', threeKeys && ordered === '最小化,最大化,关闭', `UIA Button=${JSON.stringify(nativeButtons.map((item) => ({ name: item.name, rect: item.rect, enabled: item.enabled, offscreen: item.offscreen })))} outer=${JSON.stringify(info.rect)}`);

  const metrics = await domMetrics(page);
  const mappedButtons = metrics.buttons.map((button) => ({ ...button, screenRect: cssRectToScreen(info, metrics, button.rect) }));
  const nativeRects = nativeButtons.map((item) => ({ name: item.name, ...uiaRectToScreen(item.rect) }));
  for (const button of mappedButtons) {
    button.overlaps = nativeRects.filter((native) => intersectionArea(button.screenRect, native) > 1).map((native) => native.name);
  }
  writeJson('a3-dom-topbar-geometry', { info, metrics, mappedButtons, nativeRects });
  line(`RAW A3 renderer topbar: ${JSON.stringify({ viewport: [metrics.innerWidth, metrics.innerHeight], dpr: metrics.devicePixelRatio, cssScale: screenScale(info, metrics), topbar: metrics.topbar, buttons: mappedButtons.map((item) => ({ label: item.label, disabled: item.disabled, appRegion: item.appRegion, cssRect: item.rect, screenRect: item.screenRect, overlapsNative: item.overlaps })) })}`);
  const enabledButtons = mappedButtons.filter((item) => !item.disabled);
  const occluded = enabledButtons.filter((item) => item.overlaps.length > 0);
  check('A3', '顶栏启用的交互按钮不被原生标题栏浮层遮挡', enabledButtons.length >= 2 && occluded.length === 0,
    occluded.length === 0
      ? `enabled=${enabledButtons.map((item) => item.label).join(' / ')} nativeOverlay=[${nativeRects.map((item) => `${item.name}:${Math.round(item.left)}..${Math.round(item.right)}`).join(', ')}] 无交叠`
      : `启用按钮被遮挡: ${occluded.map((item) => {
        const area = (item.screenRect.right - item.screenRect.left) * (item.screenRect.bottom - item.screenRect.top);
        const covered = nativeRects.reduce((sum, native) => sum + intersectionArea(item.screenRect, native), 0);
        const cx = (item.screenRect.left + item.screenRect.right) / 2;
        const cy = (item.screenRect.top + item.screenRect.bottom) / 2;
        const centerHit = nativeRects.find((native) => cx >= native.left && cx <= native.right && cy >= native.top && cy <= native.bottom);
        return `${item.label} 屏幕矩形[${Math.round(item.screenRect.left)},${Math.round(item.screenRect.top)}..${Math.round(item.screenRect.right)},${Math.round(item.screenRect.bottom)}] 被原生按钮[${item.overlaps.join(',')}]覆盖约${Math.round(covered)}/${Math.round(area)}px²，中心屏幕点[${Math.round(cx)},${Math.round(cy)}]落在原生「${centerHit?.name || '无'}」上`;
      }).join('; ')}; enabled=${enabledButtons.map((item) => item.label).join(' / ')}`);

  const blank = await page.evaluate(() => {
    const topbar = document.querySelector('.se-shell__topbar');
    if (!topbar) return null;
    const rect = topbar.getBoundingClientRect();
    const blocked = 'button,a,input,select,textarea,[role="button"],[contenteditable="true"],.se-shell__toolbar-slot';
    for (const fraction of [0.12, 0.18, 0.25, 0.32, 0.4, 0.5, 0.6]) {
      const x = rect.left + rect.width * fraction;
      const y = rect.top + rect.height / 2;
      const element = document.elementFromPoint(x, y);
      if (!element || !topbar.contains(element)) continue;
      const interactive = element.closest(blocked);
      if (interactive && interactive !== topbar) continue;
      return { x, y, tag: element.tagName, className: typeof element.className === 'string' ? element.className : String(element.className?.baseVal || ''), text: (element.textContent || '').trim().slice(0, 40), topbarRect: { left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom }, nativeOverlayHere: false };
    }
    return null;
  });
  writeJson('a3-drag-point', blank || { missing: true });
  if (!blank) {
    check('A3', '顶栏空白拖拽点', false, '找不到不属于交互后代的空白点');
    return;
  }
  const [dragX, dragY] = cssPointToScreen(info, metrics, blank.x, blank.y);
  const overlapsStart = nativeRects.find((native) => dragX >= native.left && dragX <= native.right && dragY >= native.top && dragY <= native.bottom);
  line(`RAW A3 drag Point: ${JSON.stringify({ css: [blank.x, blank.y], screen: [dragX, dragY], element: `<${blank.tag}> ${blank.text}`, topbarAppRegion: metrics.topbar.appRegion, overlapsNative: overlapsStart?.name || null })}`);

  const dragDx = 120;
  const dragDy = 70;
  const drag = win('a3-real-drag', ['drag', '--hwnd', String(info.hwnd), '--x', String(dragX), '--y', String(dragY), '--to-x', String(dragX + dragDx), '--to-y', String(dragY + dragDy)]);
  line(`RAW A3 drag Win32: ${JSON.stringify({ from: drag.from, to: drag.to, expectedDelta: drag.expectedDelta, delta: drag.delta, beforeRect: drag.before.rect, afterRect: drag.after.rect, foregroundBefore: drag.foregroundBefore, foregroundDuring: drag.foregroundDuring, foregroundAfter: drag.foregroundAfter, zoomedAfter: drag.after.zoomed, visibleAfter: drag.after.visible })}`);
  // Win32 native window move consumes the initial drag threshold (about one
  // pointer step here), so the window legitimately follows the remaining
  // pointer travel rather than the raw mouse-down-to-up distance.
  const followsPointer = drag.delta[0] > dragDx * 0.5 && drag.delta[0] <= dragDx + 1 && drag.delta[1] > dragDy * 0.5 && drag.delta[1] <= dragDy + 1;
  check('A3', '真实按住顶栏空白区拖拽使窗口跟随移动', Boolean(blank) && !overlapsStart && followsPointer && drag.after.zoomed === false && drag.after.visible && drag.after.rect.width === drag.before.rect.width && drag.after.rect.height === drag.before.rect.height,
    `pointer ${JSON.stringify(drag.from)}→${JSON.stringify(drag.to)} rawPointerDelta=${JSON.stringify(drag.expectedDelta)} actualWindowDelta=${JSON.stringify(drag.delta)} before=${JSON.stringify(drag.before.rect)} after=${JSON.stringify(drag.after.rect)}；实际位移含原生拖拽死区后的同向跟随（大于指针行程一半且未超行程） foregroundDuring=${drag.foregroundDuring} expectedHwnd=${drag.hwnd}`);
  capture('a3-after-drag', info.hwnd, 'a3-after-drag.png');

  const beforeDouble = drag.after;
  const [doubleX, doubleY] = cssPointToScreen(beforeDouble, metrics, blank.x, blank.y);
  const doubleClick = win('a3-real-doubleclick', ['click', '--hwnd', String(info.hwnd), '--x', String(doubleX), '--y', String(doubleY), '--count', '2', '--gap-ms', '80', '--settle-ms', '700']);
  const afterDouble = win('a3-after-doubleclick-window', ['inspect', '--hwnd', String(info.hwnd)]);
  line(`RAW A3 doubleclick Win32: ${JSON.stringify({ point: [doubleX, doubleY], count: doubleClick.count, gapMs: doubleClick.gapMs, beforeRect: beforeDouble.rect, afterRect: afterDouble.rect, zoomedBefore: beforeDouble.zoomed, zoomedAfter: afterDouble.zoomed, minimizedAfter: afterDouble.minimized, visibleAfter: afterDouble.visible, hwndAfter: afterDouble.hwnd, foregroundAfter: doubleClick.foregroundAfter })}`);
  const unchangedOrMaximized = afterDouble.zoomed ? (afterDouble.rect.width > beforeDouble.rect.width && afterDouble.rect.height > beforeDouble.rect.height) : Math.abs(afterDouble.rect.left - beforeDouble.rect.left) <= 2 && Math.abs(afterDouble.rect.top - beforeDouble.rect.top) <= 2;
  check('A3', '双击顶栏可观察行为（不关闭/不崩溃/不最小化）', afterDouble.visible && !afterDouble.minimized && afterDouble.hwnd === info.hwnd && unchangedOrMaximized,
    `observed IsZoomed ${beforeDouble.zoomed}→${afterDouble.zoomed}, rect ${JSON.stringify(beforeDouble.rect)}→${JSON.stringify(afterDouble.rect)}, visible=${afterDouble.visible}, minimized=${afterDouble.minimized}; ${afterDouble.zoomed ? '原生双击最大化，符合工单保留原生最大化行为的约定，不属于意外行为' : '保持普通窗口且无异常位移'}`);
  capture('a3-after-doubleclick', info.hwnd, 'a3-after-doubleclick.png');
  let finalInfo = afterDouble;
  if (afterDouble.zoomed || afterDouble.minimized) {
    const restored = win('a3-restore-normal', ['restore', '--hwnd', String(info.hwnd)]);
    finalInfo = restored.after;
    check('A3', '双击最大化后可还原普通窗口', !finalInfo.zoomed && !finalInfo.minimized && finalInfo.visible && finalInfo.hwnd === info.hwnd, `IsZoomed=${finalInfo.zoomed} IsIconic=${finalInfo.minimized} rect=${JSON.stringify(finalInfo.rect)}`);
  }
  const movedUia = win('a3-main-uia-after-restore', ['uia', '--hwnd', String(info.hwnd)]);
  const activeNativeRects = nativeButtonsFromUia(movedUia).map((item) => ({ name: item.name, ...uiaRectToScreen(item.rect) }));

  const metricsAfter = await domMetrics(page);
  const mappedAfter = metricsAfter.buttons.map((button) => ({ ...button, screenRect: cssRectToScreen(finalInfo, metricsAfter, button.rect) }));
  const trigger = mappedAfter.find((item) => item.label === '打开命令面板');
  if (!trigger) {
    check('A3', '真实点击顶栏交互按钮（no-drag）', false, '找不到可见的「打开命令面板」按钮');
    return;
  }
  const tx = Math.round((trigger.screenRect.left + trigger.screenRect.right) / 2);
  const ty = Math.round((trigger.screenRect.top + trigger.screenRect.bottom) / 2);
  const triggerNativeOverlap = activeNativeRects.filter((native) => intersectionArea(trigger.screenRect, native) > 1).map((native) => native.name);
  const click = win('a3-command-real-click', ['click', '--hwnd', String(info.hwnd), '--x', String(tx), '--y', String(ty), '--settle-ms', '350']);
  const palette = page.locator('[role="dialog"][aria-labelledby="se-command-title"]');
  let paletteOpen = false;
  try { await palette.waitFor({ state: 'visible', timeout: 3500 }); paletteOpen = true; } catch { paletteOpen = false; }
  const expanded = await page.locator('button[aria-label="打开命令面板"]').getAttribute('aria-expanded');
  writeJson('a3-command-click-observation', { trigger, point: [tx, ty], nativeOverlap: triggerNativeOverlap, appRegion: trigger.appRegion, click: { cursorAfter: click.cursorAfter, foregroundAfter: click.foregroundAfter }, paletteOpen, ariaExpanded: expanded });
  line(`RAW A3 no-drag click: ${JSON.stringify({ label: trigger.label, appRegion: trigger.appRegion, cssRect: trigger.rect, screenRect: trigger.screenRect, nativeOverlap: triggerNativeOverlap, realCursor: [tx, ty], cursorAfter: click.cursorAfter, paletteOpen, ariaExpanded: expanded })}`);
  check('A3', '真实鼠标点击顶栏交互按钮可触发命令面板（no-drag 正常）', triggerNativeOverlap.length === 0 && paletteOpen && expanded === 'true', `button=${trigger.label} screenRect=${JSON.stringify(trigger.screenRect)} nativeOverlap=${JSON.stringify(triggerNativeOverlap)} realCursor=${[tx, ty]} cursorAfter=${JSON.stringify(click.cursorAfter)} paletteOpen=${paletteOpen} aria-expanded=${expanded}`);
  if (paletteOpen) capture('a3-command-palette-open', info.hwnd, 'a3-command-palette-open.png');
  let paletteClosed = false;
  if (paletteOpen) {
    await page.keyboard.press('Escape');
    try { await palette.waitFor({ state: 'detached', timeout: 3500 }); paletteClosed = true; } catch { paletteClosed = false; }
  }
  line(`INFO [A3] 关闭命令面板恢复现场: paletteClosed=${paletteClosed}`);
  return { info: finalInfo, metrics: metricsAfter };
}

async function createActiveRun(page, providerPort) {
  line('\n===== A4 真实活动任务 + 原生关闭三选对话框 + 真实取消 =====');
  const projectDir = path.join(DIRS.fixtures, 'project');
  fs.mkdirSync(projectDir, { recursive: true });
  fs.writeFileSync(path.join(projectDir, 'README.md'), '# Isolated 107a native close verification fixture\n', 'utf8');
  fs.writeFileSync(path.join(projectDir, 'se.toml'), [
    '# Isolated 107a runtime verification fixture.',
    '[model]',
    'provider = "anthropic"',
    `base_url = "http://127.0.0.1:${providerPort}"`,
    'name = "fake-model-107a"',
    'api_key_env = "ANTHROPIC_API_KEY"',
    'max_tokens = 16384',
    'request_timeout_s = 30',
    '',
    '[evaluation]',
    'author_revision_chunk_chars = 10000',
    '',
  ].join('\n'), 'utf8');
  const runIdOfUrl = (url) => {
    try {
      const parts = new URL(url).pathname.split('/').filter(Boolean);
      return parts[0] === 'runs' && parts[1] ? parts[1] : null;
    } catch { return null; }
  };
  line('UI 创建活动任务：main 内「新建运行」→ 填写隔离项目 → 检查 → 开始运行 → 确认开始');
  await page.locator('main').getByRole('button', { name: '新建运行', exact: true }).first().click();
  await page.locator('#start-project').waitFor({ state: 'visible', timeout: 10000 });
  await page.locator('#start-project').fill(projectDir);
  await page.getByRole('button', { name: '检查项目', exact: true }).click();
  await page.waitForFunction(() => document.body.innerText.includes('检查通过，可以开始'), null, { timeout: 40000 });
  await page.locator('#start-idea').fill('107a 独立运行态验收：验证活动任务存在时，原生关闭按钮弹出既有三选对话框并可取消。');
  await page.getByRole('button', { name: '开始运行', exact: true }).click();
  await page.getByRole('dialog').waitFor({ state: 'visible', timeout: 10000 });
  await page.getByRole('button', { name: '确认开始', exact: true }).click();
  await page.waitForURL((url) => url.pathname.startsWith('/runs/'), { timeout: 45000 });
  const runUrl = page.url();
  const runId = runIdOfUrl(runUrl);
  if (!runId) throw new Error(`运行页 URL 无 runId: ${runUrl}`);
  const stateFile = path.join(projectDir, 'runs', runId, 'state.json');
  await waitFor(() => fs.existsSync(stateFile), { timeout: 15000, label: 'run state.json' });
  let beforeState = null;
  await waitFor(() => {
    try {
      beforeState = JSON.parse(fs.readFileSync(stateFile, 'utf8').replace(/^\uFEFF/, ''));
      return beforeState.status === 'running';
    } catch { return false; }
  }, { timeout: 15000, label: 'running state' });
  const tree = win('a4-process-tree-before-close', ['process-tree', '--root-pid', String(state.dev.pid)]);
  const pythonWorkers = tree.processes.filter((item) => /^python/i.test(item.name));
  writeJson('a4-run-created', { runUrl, runId, projectDir, stateFile, stateBeforeClose: beforeState, pythonWorkers });
  line(`RAW A4 active run: ${JSON.stringify({ runUrl, runId, status: beforeState.status, seq: beforeState.seq, evaluationStatus: beforeState.evaluation?.status, stateFile: rel(stateFile), launcherTreePids: tree.processes.map((item) => `${item.pid}:${item.name}`) })}`);
  check('A4', '真实应用内存在活动任务', beforeState.status === 'running' && pythonWorkers.length > 0, `runId=${runId} state.status=${beforeState.status} seq=${beforeState.seq} evaluation.status=${beforeState.evaluation?.status} launcherTreePython=${JSON.stringify(pythonWorkers)}`);
  capture('a4-active-run', state.hwnd, 'a4-active-run-window.png');

  const mainUia = win('a4-main-uia', ['uia', '--hwnd', String(state.hwnd)]);
  const closeButton = mainUia.controls.find((item) => item.controlType === 'Button' && item.name === '关闭');
  if (!closeButton?.rect) {
    check('A4', '活动任务时原生关闭按钮可定位', false, `UIA 未找到关闭: ${JSON.stringify(mainUia.controls.filter((item) => item.controlType === 'Button'))}`);
    return { beforeState, afterState: beforeState, runId };
  }
  const closeX = Math.round(closeButton.rect[0] + closeButton.rect[2] / 2);
  const closeY = Math.round(closeButton.rect[1] + closeButton.rect[3] / 2);
  const closeClick = win('a4-native-close-real-click', ['click', '--hwnd', String(state.hwnd), '--x', String(closeX), '--y', String(closeY), '--settle-ms', '900']);
  line(`RAW A4 native close click: ${JSON.stringify({ button: closeButton, realCursor: [closeX, closeY], cursorAfter: closeClick.cursorAfter, foregroundBefore: closeClick.foregroundBefore, foregroundAfter: closeClick.foregroundAfter })}`);

  let dialog = null;
  try {
    dialog = await waitFor(() => {
      const result = callWin(['dialog', '--root-pid', String(state.dev.pid)]);
      return result.windows.length > 0 ? result.windows[0] : null;
    }, { timeout: 8000, interval: 250, label: 'native close dialog' });
  } catch (error) {
    line(`INFO A4 未观察到原生对话框: ${error.message}`);
  }
  if (!dialog) {
    const visible = callWin(['dialog', '--root-pid', String(state.dev.pid)]);
    writeJson('a4-dialog-missing', { closeClick: { cursorAfter: closeClick.cursorAfter, foregroundAfter: closeClick.foregroundAfter }, visibleWindows: visible.windows });
    check('A4', '原生关闭按钮触发 #32770 三选对话框', false, `真实点击关闭按钮后 8s 内未出现原生对话框；cursorAfter=${JSON.stringify(closeClick.cursorAfter)} foregroundAfter=${closeClick.foregroundAfter} windows=${JSON.stringify(visible.windows)}`);
    return { beforeState, afterState: beforeState, runId };
  }
  writeJson('a4-dialog-window', dialog);
  line(`RAW A4 native dialog Win32: ${JSON.stringify({ hwnd: dialog.hwnd, pid: dialog.pid, title: dialog.title, className: dialog.className, rect: dialog.rect, visible: dialog.visible, enabled: dialog.enabled, foreground: dialog.foreground })}`);
  check('A4', '原生关闭按钮触发 #32770 三选对话框', dialog.className === '#32770' && dialog.visible && dialog.title === '仍有运行正在进行', `native HWND=${dialog.hwnd} class=${dialog.className} title=${dialog.title} rect=${JSON.stringify(dialog.rect)} foreground=${dialog.foreground}`);

  const dialogUia = win('a4-dialog-uia', ['uia', '--hwnd', String(dialog.hwnd)]);
  const controls = dialogUia.controls;
  line(`RAW A4 dialog UIA: ${JSON.stringify({ rootName: dialogUia.rootName, controls: controls.map((item) => ({ type: item.controlType, id: item.automationId, name: item.name, rect: item.rect, enabled: item.enabled })) })}`);
  const instruction = '关闭窗口前，请选择如何处理正在运行的任务。';
  const detail = '最小化到后台后仍可继续运行；从任务栏或再次启动 SE 可恢复窗口。';
  const hasText = (text) => controls.some((item) => item.controlType === 'Text' && item.name === text);
  check('A4', '对话框标题与正文', dialog.title === '仍有运行正在进行' && hasText(instruction) && hasText(detail), `title=${dialog.title}; MainInstruction=${hasText(instruction)}; ContentText=${hasText(detail)}`);
  const buttonNames = ['最小化到后台', '停止运行并退出', '取消'];
  const dialogButtons = buttonNames.map((name) => controls.find((item) => item.name === name && ['Pane', 'Button'].includes(item.controlType) && Array.isArray(item.rect)));
  const buttonsValid = dialogButtons.every((item) => item && item.enabled && !item.offscreen && item.rect[2] > 40 && item.rect[3] > 20);
  const ascending = dialogButtons.every((item, index) => index === 0 || (item && dialogButtons[index - 1] && item.rect[0] > dialogButtons[index - 1].rect[0]));
  check('A4', '对话框包含并按顺序呈现三个按钮', buttonsValid && ascending, JSON.stringify(buttonNames.map((name, index) => ({ name, found: dialogButtons[index] ? { type: dialogButtons[index].controlType, id: dialogButtons[index].automationId, rect: dialogButtons[index].rect, enabled: dialogButtons[index].enabled } : null }))));
  capture('a4-native-dialog', dialog.hwnd, 'a4-native-dialog.png');

  const cancel = dialogButtons[2];
  let afterState = beforeState;
  let mainAfter = null;
  let dialogGone = false;
  let pageProbe = null;
  if (cancel) {
    const cancelX = Math.round(cancel.rect[0] + cancel.rect[2] / 2);
    const cancelY = Math.round(cancel.rect[1] + cancel.rect[3] / 2);
    const cancelClick = win('a4-native-cancel-real-click', ['click', '--x', String(cancelX), '--y', String(cancelY), '--settle-ms', '900']);
    line(`RAW A4 native cancel click: ${JSON.stringify({ realCursor: [cancelX, cancelY], cursorAfter: cancelClick.cursorAfter, foregroundBefore: cancelClick.foregroundBefore, foregroundAfter: cancelClick.foregroundAfter })}`);
    try {
      dialogGone = await waitFor(() => callWin(['dialog', '--root-pid', String(state.dev.pid)]).windows.length === 0, { timeout: 5000, interval: 250, label: 'dialog dismissed' });
    } catch { dialogGone = false; }
    const windowsAfter = win('a4-after-cancel-dialogs', ['dialog', '--root-pid', String(state.dev.pid)]);
    mainAfter = win('a4-after-cancel-window', ['inspect', '--hwnd', String(state.hwnd)]);
    await delay(700);
    try {
      afterState = JSON.parse(fs.readFileSync(stateFile, 'utf8').replace(/^\uFEFF/, ''));
    } catch (error) { line(`WARN 读取取消后的 state.json 失败: ${error.message}`); }
    try {
      pageProbe = await page.evaluate(() => ({ url: location.href, title: document.title, readyState: document.readyState, appVisible: Boolean(document.querySelector('[data-testid="app"]')), bodyText: document.body.innerText.slice(0, 160) }));
    } catch (error) { pageProbe = { error: error.message }; }
    capture('a4-after-cancel', state.hwnd, 'a4-after-cancel-window.png');
    writeJson('a4-after-cancel', { dialogGone, dialogsAfter: windowsAfter.windows, mainAfter, stateAfter: afterState, pageProbe });
    line(`RAW A4 after cancel: ${JSON.stringify({ dialogGone, remainingDialogs: windowsAfter.windows.length, mainHwnd: mainAfter.hwnd, visible: mainAfter.visible, minimized: mainAfter.minimized, zoomed: mainAfter.zoomed, rect: mainAfter.rect, stateStatus: afterState?.status, seq: afterState?.seq, pageProbe })}`);
    check('A4', '选择取消后对话框关闭、应用保持可用且任务仍活动', dialogGone && windowsAfter.windows.length === 0 && mainAfter.visible && !mainAfter.minimized && mainAfter.hwnd === state.hwnd && Boolean(pageProbe?.appVisible) && pageProbe?.readyState !== undefined && afterState?.status === 'running',
      `dialogGone=${dialogGone} mainVisible=${mainAfter.visible} mainMinimized=${mainAfter.minimized} sameHwnd=${mainAfter.hwnd === state.hwnd} rendererReady=${pageProbe?.readyState} appVisible=${pageProbe?.appVisible} state.status=${afterState?.status} seq=${afterState?.seq}`);
  } else {
    check('A4', '选择取消后对话框关闭、应用保持可用且任务仍活动', false, '取消按钮未能定位，无法执行真实点击');
  }
  return { beforeState, afterState, runId };
}

async function cleanupAll() {
  const log = {};
  if (state.browser) {
    try {
      await Promise.race([state.browser.close(), delay(4000)]);
      log.cdp = 'disconnected';
    } catch (error) { log.cdp = `error: ${error.message}`; }
  }
  for (const [name, child] of [['dev', state.dev], ['provider', state.provider]]) {
    if (!child?.pid) continue;
    const result = spawnSync('taskkill.exe', ['/PID', String(child.pid), '/T', '/F'], { windowsHide: true, timeout: 15000 });
    const decode = (buffer) => {
      if (!buffer?.length) return '';
      try { return new TextDecoder('gbk').decode(buffer).trim(); } catch { return buffer.toString('utf8').trim(); }
    };
    log[name] = { pid: child.pid, status: result.status, stdout: decode(result.stdout), stderr: decode(result.stderr) };
  }
  await delay(600);
  writeJson('cleanup', log);
  state.cleanupSaved = true;
  line(`CLEANUP ${JSON.stringify(log)}`);
  return log;
}

async function main() {
  const providerPort = await freePort();
  const cdpPort = await freePort();
  line(`RUNTIME evidence=${rel(evidence)} repo=${repo} python=${python}`);
  line(`PORTS fakeProvider=${providerPort} electronRemoteDebugging=${cdpPort}`);
  try {
    await startProvider(providerPort);
    const { stdoutPath, stderrPath } = startDev(cdpPort);
    await connectRuntime(cdpPort, stdoutPath, stderrPath);
    await checkWindow(state.page);
    await createActiveRun(state.page, providerPort);
  } catch (error) {
    const detail = `${error.stack || error.message}`;
    line(`FAIL [${state.stage}] 运行态验收异常: ${detail}`);
    state.checks.push({ gate: state.stage, name: 'runtime exception', passed: false, detail });
    state.failures.push({ gate: state.stage, name: 'runtime exception', detail });
  } finally {
    var cleanupLog = await cleanupAll();
  }
  const gateStatus = (gate) => {
    if (state.failures.some((item) => item.gate === gate)) return 'FAIL';
    return state.checks.some((item) => item.gate === gate) ? 'PASS' : 'NOT RUN';
  };
  const gates = {
    A3: { status: gateStatus('A3'), checks: state.checks.filter((item) => item.gate === 'A3') },
    A4: { status: gateStatus('A4'), checks: state.checks.filter((item) => item.gate === 'A4') },
  };
  const result = {
    ok: state.failures.length === 0,
    evidenceDir: evidence,
    hwnd: state.hwnd,
    gates,
    failures: state.failures,
    cleanup: cleanupLog,
  };
  fs.writeFileSync(path.join(evidence, 'runtime-result.json'), `${JSON.stringify(result, null, 2)}\n`, 'utf8');
  fs.writeFileSync(path.join(evidence, 'runner.stdout.log'), `${transcript.join('\n')}\n`, 'utf8');
  line(`RUNTIME_RESULT ${JSON.stringify({ ok: result.ok, A3: gates.A3.status, A4: gates.A4.status, failures: state.failures.map((item) => `${item.gate}:${item.name}`), evidenceDir: rel(evidence) })}`);
  process.exitCode = result.ok ? 0 : 1;
}

await main();
