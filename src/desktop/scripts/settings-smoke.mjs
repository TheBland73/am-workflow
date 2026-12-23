// Real Electron smoke for the settings module (#97): preferences survive a
// restart, environment checks use the live local service, and diagnostics are
// written only after the native save path is chosen.
import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, existsSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { _electron as electron } from 'playwright-core';
import { cleanInheritedEnvironment, electronExecutable, requiresNoSandbox, packageRoot } from './process-utils.mjs';

const artifacts = join(packageRoot, 'artifacts');
mkdirSync(artifacts, { recursive: true });
const tempRoot = mkdtempSync(join(tmpdir(), 'se-settings-smoke-'));
const userDataDir = join(tempRoot, 'user-data');
const runsDir = join(tempRoot, 'runs');
const hostDir = join(tempRoot, 'host');
mkdirSync(userDataDir, { recursive: true });
mkdirSync(runsDir, { recursive: true });
mkdirSync(hostDir, { recursive: true });
const mainEntry = join(packageRoot, 'out', 'main', 'index.js');
writeFileSync(join(hostDir, 'package.json'), JSON.stringify({ name: 'SE', productName: 'SE', version: '0.1.0', private: true, main: 'host.cjs' }));
writeFileSync(join(hostDir, 'host.cjs'), `require('electron'); require(${JSON.stringify(mainEntry)});\n`);
const env = cleanInheritedEnvironment({
  SE_DESKTOP_USER_DATA_DIR: userDataDir,
  SE_DESKTOP_RUNS_DIR: runsDir,
  SE_DESKTOP_SOFTWARE_RENDERING: '1',
});
const checks = [];
const report = { tempRoot, screenshots: [], checks, settingsPath: join(userDataDir, 'settings.json') };
const record = (name, detail) => { checks.push({ name, ok: true, detail }); console.log(`PASS ${name}${detail ? `: ${detail}` : ''}`); };
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function launch() {
  const app = await electron.launch({
    executablePath: electronExecutable(),
    args: [...(requiresNoSandbox() ? ['--no-sandbox'] : []), hostDir],
    cwd: packageRoot,
    env,
  });
  const page = await app.firstWindow({ timeout: 30000 });
  page.on('pageerror', (error) => { report.pageError = String(error); });
  await page.waitForSelector('.se-settings', { timeout: 30000 });
  return { app, page };
}

async function rootState(page) {
  return page.evaluate(() => {
    const html = document.documentElement;
    const active = document.activeElement;
    return {
      theme: html.dataset.theme,
      themePreference: html.dataset.themePreference,
      uiScale: html.dataset.uiScale,
      fontSize: html.style.fontSize,
      motion: html.dataset.motion,
      title: document.title,
      width: window.innerWidth,
      scrollWidth: document.documentElement.scrollWidth,
      activeTag: active?.tagName ?? null,
      activeLabel: active?.closest('label')?.textContent ?? null,
    };
  });
}

async function shot(page, name) {
  const path = join(artifacts, name);
  await page.screenshot({ path, fullPage: false });
  report.screenshots.push(path);
  console.log(`SHOT ${path}`);
}

async function stubSaveDialog(app, result) {
  await app.evaluate(({ dialog }, value) => {
    dialog.showSaveDialog = async () => value;
  }, result);
}

let first;
let second;
try {
  first = await launch();
  let { app, page } = first;
  assert.equal(report.pageError, undefined);
  const initial = await rootState(page);
  console.log('INITIAL', JSON.stringify(initial));
  assert.equal(initial.uiScale, '100');
  assert.equal(initial.fontSize, '100%');
  assert.equal(initial.motion, 'system');
  assert.equal(initial.themePreference, 'light');
  await page.waitForSelector('#settings-appearance');
  assert.equal(await page.locator('nav[aria-label="主导航"] [aria-label="设置与诊断"]').count(), 1);
  record('全局导航注册设置模块', initial.title);
  await shot(page, 'settings-01-light-default.png');

  // Keyboard operation: tab to a theme radio and choose it with the keyboard.
  const darkInput = page.locator('input[name="settings-theme"][value="dark"]');
  await darkInput.focus();
  await page.keyboard.press('Space');
  await page.waitForFunction(() => document.documentElement.dataset.theme === 'dark');
  await page.locator('input[name="settings-scale"][value="120"]').focus();
  await page.keyboard.press('Space');
  await page.locator('input[name="settings-motion"][value="reduce"]').focus();
  await page.keyboard.press('Space');
  const preview = await rootState(page);
  console.log('PREVIEW', JSON.stringify(preview));
  assert.equal(preview.theme, 'dark');
  assert.equal(preview.uiScale, '120');
  assert.equal(preview.fontSize, '120%');
  assert.equal(preview.motion, 'reduce');
  assert.equal(existsSync(report.settingsPath), false, 'preview must not write settings.json');
  record('立即预览不落盘', 'dark/120/reduce 仅作用于根节点');
  await shot(page, 'settings-02-dark-120-preview.png');

  await page.getByRole('button', { name: '保存设置', exact: true }).click();
  await page.getByText('设置已保存到本机应用数据目录。', { exact: false }).waitFor({ timeout: 10000 });
  assert.equal(existsSync(report.settingsPath), true);
  const persisted = JSON.parse(readFileSync(report.settingsPath, 'utf8'));
  console.log('SETTINGS_JSON', JSON.stringify(persisted));
  assert.deepEqual(persisted, { schemaVersion: 2, theme: 'dark', uiScale: '120', reduceMotion: 'reduce' });
  report.settings = persisted;
  record('保存写入应用数据目录', report.settingsPath);

  await app.close();
  first = null;

  second = await launch();
  ({ app, page } = second);
  await page.waitForFunction(() => document.documentElement.dataset.theme === 'dark');
  const restored = await rootState(page);
  console.log('RESTORED', JSON.stringify(restored));
  assert.equal(restored.theme, 'dark');
  assert.equal(restored.uiScale, '120');
  assert.equal(restored.motion, 'reduce');
  assert.equal(await page.locator('input[name="settings-theme"][value="dark"]').isChecked(), true);
  assert.equal(await page.locator('input[name="settings-scale"][value="120"]').isChecked(), true);
  assert.equal(await page.locator('input[name="settings-motion"][value="reduce"]').isChecked(), true);
  record('关闭并重启后偏好保留', 'dark/120/reduce');

  // Theme choice is explicit only: no system option and no live OS color-scheme response.
  const themeValues = await page.locator('input[name="settings-theme"]').evaluateAll((nodes) => nodes.map((node) => node.value));
  assert.deepEqual(themeValues, ['light', 'dark']);
  assert.equal(await page.locator('input[name="settings-theme"][value="system"]').count(), 0);
  await page.emulateMedia({ colorScheme: 'light' });
  await delay(200);
  assert.equal((await rootState(page)).theme, 'dark');
  await page.emulateMedia({ colorScheme: 'dark' });
  await delay(200);
  assert.equal((await rootState(page)).theme, 'dark');
  assert.equal(existsSync(report.settingsPath) && JSON.parse(readFileSync(report.settingsPath, 'utf8')).theme, 'dark');
  await page.emulateMedia({ colorScheme: null }).catch(() => undefined);
  record('主题仅显式浅色与深色且不随系统变化', 'theme options: light, dark; dark stays dark');

  // Real environment check against the local service.
  const checkButton = page.getByRole('button', { name: /开始检查|重新检查/ }).first();
  const beforeText = await page.locator('#settings-environment').innerText();
  console.log('ENV_BEFORE', beforeText.replace(/\s+/g, ' ').slice(0, 300));
  await checkButton.click();
  await page.waitForFunction(() => {
    const env = document.querySelector('#settings-environment');
    return env !== null && !env.querySelector('button')?.textContent?.includes('正在检查') && env.textContent?.includes('最近检查');
  }, null, { timeout: 120000 });
  await page.waitForFunction(() => document.querySelector('#settings-environment')?.textContent?.includes('最近检查'), null, { timeout: 120000 });
  const envText = (await page.locator('#settings-environment').innerText()).replace(/\s+/g, ' ');
  console.log('ENV_AFTER', envText.slice(0, 1800));
  assert.match(envText, /运行必备项|可选工具|模型凭证/);
  await shot(page, 'settings-03-environment-real.png');
  const readiness = await page.locator('.se-env-summary').getAttribute('data-tone');
  report.environment = { readiness, summary: envText.slice(0, 2500) };
  record('真实环境检查完成', `${readiness}; ${envText.match(/最近检查：[^ ]+ [^ ]+/)?.[0] ?? '已更新时间'}`);

  // About panel reflects the actual Electron runtime.
  const about = (await page.locator('#settings-about').innerText()).replace(/\s+/g, ' ');
  console.log('ABOUT', about.slice(0, 900));
  assert.ok(about.includes('45.8.2'), 'real Electron version');
  assert.ok(about.includes('production'), 'real build channel');
  assert.ok(about.includes(userDataDir), 'real userData path');
  report.about = about.slice(0, 1500);
  record('关于显示真实运行时与应用数据目录', 'Electron 45.8.2 / production');

  const exportPath = join(tempRoot, 'exported', 'se-diagnostics.json');
  mkdirSync(join(tempRoot, 'exported'), { recursive: true });
  await stubSaveDialog(app, { canceled: false, filePath: exportPath });
  await page.getByRole('button', { name: '导出脱敏诊断包', exact: true }).click();
  await page.getByText('诊断包已导出', { exact: true }).waitFor({ timeout: 10000 });
  assert.equal(existsSync(exportPath), true);
  const bundle = JSON.parse(readFileSync(exportPath, 'utf8'));
  console.log('BUNDLE_KEYS', Object.keys(bundle).join(','));
  console.log('BUNDLE', JSON.stringify(bundle).slice(0, 1600));
  assert.deepEqual(Object.keys(bundle).sort(), ['about', 'capabilities', 'environment', 'generatedAt', 'recentErrors', 'schemaVersion']);
  const bundleText = JSON.stringify(bundle);
  for (const secret of [tempRoot, userDataDir, 'sk-', 'ghp_', 'ANTHROPIC_API_KEY=']) assert.equal(bundleText.includes(secret), false, `leaked ${secret}`);
  await page.getByText('诊断包已导出', { exact: true }).scrollIntoViewIfNeeded();
  await delay(150);
  await shot(page, 'settings-04-export-success.png');
  report.export = { path: exportPath, bytes: readFileSync(exportPath).length, keys: Object.keys(bundle) };
  record('诊断包经桌面 IPC 写入所选路径', `${exportPath} (${report.export.bytes} bytes)`);

  // Native dialog cancelled: no file appears and UI says so.
  const cancelPath = join(tempRoot, 'exported', 'canceled.json');
  await stubSaveDialog(app, { canceled: true, filePath: cancelPath });
  await page.getByRole('button', { name: '导出脱敏诊断包', exact: true }).click();
  await page.getByText('已取消导出', { exact: true }).waitFor({ timeout: 10000 });
  assert.equal(existsSync(cancelPath), false);
  record('取消原生保存不写文件', 'canceled.json 不存在');

  // Write failure returns a clear error without crashing the UI.
  await stubSaveDialog(app, { canceled: false, filePath: join(tempRoot, 'missing-dir', 'fail.json') });
  await page.getByRole('button', { name: '导出脱敏诊断包', exact: true }).click();
  await page.getByText('导出失败', { exact: true }).waitFor({ timeout: 10000 });
  assert.equal(existsSync(join(tempRoot, 'missing-dir', 'fail.json')), false);
  await page.getByText('导出失败', { exact: true }).scrollIntoViewIfNeeded();
  await delay(150);
  await shot(page, 'settings-05-export-failure.png');
  record('写入失败显示明确错误', '不存在的目录');

  // Deterministic blocked-env observation: intercept only the next environment
  // requests in the real renderer; the rest of the app keeps talking to the
  // live local service. Never report this as a live probe result.
  await page.evaluate(() => {
    const now = new Date().toISOString();
    const check = (id, label, group, required, status, summary, hint = null) => ({
      id, label, group, required, status, summary, hint,
      detail: '', version: null, location: null, checkedAt: now,
    });
    const checks = [
      check('os-architecture', '操作系统与架构', 'required', true, 'ready', 'Windows x64'),
      check('python-runtime', '内置 Python 运行层', 'required', true, 'fail', '未检测到可用的 Python 运行层', '阶段 3 提供工具安装向导。'),
      check('project-access', '项目目录读写', 'required', true, 'ready', '项目目录可读写'),
      check('loopback-port', '本地服务端口', 'required', true, 'ready', '回环端口可用'),
      check('git', 'Git', 'optional', false, 'ready', '已检测到 Git', null),
      check('uv', 'uv', 'optional', false, 'warning', '版本较旧，不影响当前工作台', null),
      check('model-credential', '模型凭证', 'credentials', false, 'unknown', '尚未确认', '阶段 3 提供配置入口。'),
    ];
    const blocked = { state: 'checked', readiness: 'blocked', checkedAt: now, startedAt: now, durationMs: 12, checks };
    const checking = { state: 'checking', readiness: 'checking', checkedAt: null, startedAt: now, durationMs: null, checks: [] };
    const realFetch = window.fetch.bind(window);
    window.__seRestoreSmokeFetch = () => { window.fetch = realFetch; };
    const reply = (data, status = 200) => Promise.resolve(new Response(JSON.stringify({ ok: true, data }), {
      status, headers: { 'Content-Type': 'application/json' },
    }));
    window.fetch = (input, init) => {
      const url = typeof input === 'string' ? input : input.url;
      if (url.endsWith('/api/environment/check')) return reply(checking, 202);
      if (url.endsWith('/api/environment')) return reply(blocked);
      return realFetch(input, init);
    };
  });
  await page.getByRole('button', { name: /开始检查|重新检查/ }).first().click();
  await page.waitForFunction(() => document.querySelector('.se-env-summary')?.getAttribute('data-tone') === 'danger', null, { timeout: 10000 });
  assert.match((await page.locator('.se-env-summary').innerText()).replace(/\s+/g, ' '), /存在阻塞项/);
  assert.match((await page.locator('#settings-environment').innerText()).replace(/\s+/g, ' '), /未检测到可用的 Python 运行层/);
  await page.locator('#settings-environment').scrollIntoViewIfNeeded();
  await shot(page, 'settings-06-environment-blocked.png');
  report.blockedEnvironmentObservation = {
    simulated: true,
    readiness: await page.locator('.se-env-summary').getAttribute('data-tone'),
    note: '仅渲染器环境请求以阻塞快照替换，用于截图；上方 settings-03 为真实预检结果。',
  };
  record('阻塞态展示与分级提示', '渲染器拦截快照 blocked；非真实探测结果');
  await page.evaluate(() => { window.__seRestoreSmokeFetch(); });

  // Narrow window: the settings canvas stays within the viewport.
  await app.evaluate(({ BrowserWindow }) => {
    const window = BrowserWindow.getAllWindows()[0];
    window.setSize(760, 900);
  });
  await delay(700);
  const narrow = await rootState(page);
  console.log('NARROW', JSON.stringify(narrow));
  assert.ok(narrow.scrollWidth <= narrow.width + 1, `horizontal overflow: ${narrow.scrollWidth} > ${narrow.width}`);
  await shot(page, 'settings-07-narrow.png');
  report.narrow = narrow;
  record('窄窗口无横向溢出', `scrollWidth=${narrow.scrollWidth}, innerWidth=${narrow.width}, 请求宽度=760`);

  await app.close();
  second = null;
  report.passed = true;
  writeFileSync(join(artifacts, 'settings-smoke-report.json'), `${JSON.stringify(report, null, 2)}\n`);
  console.log(`SETTINGS_SMOKE_OK (${checks.length} checks)`);
} catch (error) {
  report.failure = String(error?.stack ?? error);
  writeFileSync(join(artifacts, 'settings-smoke-report.json'), `${JSON.stringify(report, null, 2)}\n`);
  if (first?.page && !first.page.isClosed()) await shot(first.page, 'settings-smoke-failure.png').catch(() => undefined);
  if (second?.page && !second.page.isClosed()) await shot(second.page, 'settings-smoke-failure.png').catch(() => undefined);
  console.error('SETTINGS_SMOKE_FAILED', error);
  process.exitCode = 1;
} finally {
  if (first?.app) await first.app.close().catch(() => undefined);
  if (second?.app) await second.app.close().catch(() => undefined);
  if (process.env.SE_SMOKE_KEEP_TEMP !== '1') rmSync(tempRoot, { recursive: true, force: true });
}
