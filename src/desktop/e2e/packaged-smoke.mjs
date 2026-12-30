// Ticket 18 · packaged smoke: launch the built Windows app from a directory outside the repository.
// The fake provider is test infrastructure only; the desktop, UI, backend, queue and disk are real.
import { createHash } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { copyFileSync, cpSync, existsSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { arch, release } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { randomUUID } from 'node:crypto';
import {
  DesktopApp, FakeProvider, artifactsRoot, buildEnv, clickButton, listRuns, log, makeFixtures, readJson, sleep, waitForText,
} from './harness.mjs';

const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const BASELINE = new Set(runtimePythonPids());
const DROPPED_ENV = ['SE_PYTHON', 'SE_E2E_PYTHON', 'PYTHONPATH', 'PYTHONHOME', 'PYTHONSTARTUP', 'VIRTUAL_ENV', 'CONDA_PREFIX'];
let app = null;
let app2 = null;
let provider = null;
let fixture = null;
let copiedApp = null;
let reportPath = null;
const started = Date.now();
const report = {
  kind: 'packaged-smoke', startedAt: new Date().toISOString(), os: `${process.platform} ${release()} ${arch()}`,
  source: 'src/desktop/dist/win-unpacked', checks: [], evidence: {}, screenshots: [],
};

function runtimePythonPids() {
  const script = "Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^pythonw?\\.exe$' -and $_.CommandLine -match ' -m se (run|seal|gc)' } | ForEach-Object { $_.ProcessId }";
  const result = spawnSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', script], { encoding: 'utf8', windowsHide: true });
  return String(result.stdout ?? '').split(/\s+/).map(Number).filter((pid) => Number.isInteger(pid) && pid > 0);
}

async function until(fn, timeoutMs, label) {
  const deadline = Date.now() + timeoutMs;
  let last;
  while (Date.now() < deadline) {
    try {
      last = await fn();
      if (last) return last;
    } catch (error) {
      last = error;
    }
    await sleep(200);
  }
  throw new Error(`timeout waiting for ${label}; last=${last instanceof Error ? last.message : JSON.stringify(last)}`);
}

function check(name, condition, detail = '') {
  if (!condition) throw new Error(`packaged smoke check failed: ${name}${detail ? ` · ${detail}` : ''}`);
  report.checks.push({ name, ok: true, detail });
  log(`check ok: ${name}${detail ? ` · ${detail}` : ''}`);
}

async function shot(target, name) {
  const file = await target.screenshot(name);
  report.screenshots.push(file);
  return file;
}

function installDialogs(page) {
  const dialogs = [];
  page.on('dialog', (dialog) => {
    dialogs.push({ type: dialog.type(), message: dialog.message() });
    void dialog.accept().catch(() => {});
  });
  return dialogs;
}

function trackPosts(page) {
  const posts = [];
  page.on('request', (request) => {
    const url = new URL(request.url());
    if (request.method() !== 'POST' || !/\/api\/runs\/[^/]+\/control$/.test(url.pathname)) return;
    const key = request.headers()['idempotency-key'] ?? '';
    const body = request.postData() ?? '';
    posts.push({ key, body, path: url.pathname });
  });
  return posts;
}

function launchOptions(scenario, port) {
  const env = buildEnv({ port });
  for (const key of DROPPED_ENV) delete env[key];
  return { fixture, mode: 'packaged', exe: process.env.SE_PACKAGED_EXE ? resolve(process.env.SE_PACKAGED_EXE) : join(copiedApp, 'SE.exe'), env, trace: true };
}

async function waitForTodo(page) {
  await page.locator('.run-subnav__tab[data-module-id="interventions"]').click();
  return waitForText(page, (text) => text.includes('评价等你作出取舍') && text.includes('现在，需要你作决定'), 45000, 'packaged waiting_human');
}

async function main() {
  mkdirSync(artifactsRoot, { recursive: true });
  provider = new FakeProvider({ scenario: 'owner-decision' });
  const port = await provider.start();
  fixture = makeFixtures('packaged', port);
  const installedExe = process.env.SE_PACKAGED_EXE ? resolve(process.env.SE_PACKAGED_EXE) : null;
  const source = installedExe ? (process.env.SE_PACKAGED_SOURCE || dirname(installedExe)) : resolve(import.meta.dirname, '..', 'dist', 'win-unpacked');
  const portable = join(artifactsRoot, '..', '..', 'dist', 'SE-Portable-0.1.0-x64.exe');
  if (!existsSync(installedExe ?? join(source, 'SE.exe'))) throw new Error(`packaged output missing: ${installedExe ?? source}`);
  if (!installedExe) {
    copiedApp = join(fixture.base, 'portable-app');
    cpSync(source, copiedApp, { recursive: true });
  }
  // The operator launches from their project directory, which carries se.toml;
  // the inspected fixture lives outside the repository and outside the install tree.
  copyFileSync(join(fixture.projectDir, 'se.toml'), join(fixture.outsideDir, 'se.toml'));
  const exe = installedExe ?? join(copiedApp, 'SE.exe');
  const sha256 = (path) => createHash('sha256').update(readFileSync(path)).digest('hex').toUpperCase();
  report.source = installedExe ? 'installed' : 'src/desktop/dist/win-unpacked';
  report.artifact = installedExe
    ? { source, installedExe: exe, exeSha256: sha256(exe), bytes: readFileSync(exe).length }
    : { source, copiedExe: exe, copiedExeSha256: sha256(exe), bytes: readFileSync(exe).length };
  if (existsSync(portable)) report.artifact.portable = { path: portable, sha256: sha256(portable), bytes: readFileSync(portable).length };
  report.environment = { scenario: 'owner-decision', provider: `fake loopback http://127.0.0.1:${port}`, droppedEnv: DROPPED_ENV, userData: fixture.userDataDir, runsDir: join(fixture.projectDir, 'runs'), cwd: fixture.outsideDir };
  log(`packaged exe ready: ${exe} (${report.artifact.bytes} bytes), cwd=${fixture.outsideDir}`);

  // 1 · 启动：独立复制目录、独立用户数据、无仓库 Python 环境变量
  app = new DesktopApp(launchOptions('owner-decision', port));
  const page = await app.launch();
  const dialogs = installDialogs(page);
  const posts = trackPosts(page);
  await page.locator('[data-testid="app"]').waitFor({ timeout: 45000 });
  check('packaged executable launched with isolated userData', fixture.userDataDir.length > 0, page.url());
  check('renderer served from local loopback', /^http:\/\/127\.0\.0\.1:\d+\//.test(page.url()), page.url());
  await sleep(1200);
  await shot(app, '01-packaged-home');

  // 2 · 环境自检：打包自带 runtime 探测真实成功
  await page.locator('[data-testid="home-env-check"]').click();
  const readiness = await until(async () => {
    const label = (await page.locator('[data-testid="home-env-readiness"]').innerText()).trim();
    if (label.includes('检查中')) return null;
    return ['就绪', '有提醒', '被阻断', '待确认'].find((candidate) => label.includes(candidate)) ?? null;
  }, 60000, 'packaged environment check');
  const envText = await app.body();
  const envStats = (await page.locator('[data-testid="home-env-stats"]').innerText()).trim();
  check('bundled runtime environment check produced a valid result', envText.includes('结果有效'));
  check('bundled runtime environment check is ready with no blocking items', readiness === '就绪' && envStats.startsWith('阻断项 0'), `${readiness} · ${envStats}`);
  check('home reports unavailable continuation honestly', envText.includes('继续已有运行：未开放'));
  await shot(app, '02-packaged-env-check');

  // 3 · 新建运行：真实向导、真实 Python 后端、真实 control 队列
  await clickButton(page, '新建运行');
  await page.locator('#start-project').fill(fixture.projectDir);
  await clickButton(page, '检查项目');
  await waitForText(page, (text) => text.includes('检查通过，可以开始'), 45000, 'packaged project check');
  await page.locator('#start-idea').fill('打包版冒烟：验证独立目录启动、人工终止、封存、回执与重启后只读回看。');
  await sleep(600);
  await page.getByRole('button', { name: '开始运行', exact: true }).click();
  await page.getByRole('dialog').waitFor({ timeout: 10000 });
  await page.getByRole('dialog').getByRole('button', { name: '确认开始', exact: true }).click();
  await page.waitForURL(/\/runs\//, { timeout: 45000 });
  const runId = await until(() => {
    const match = page.url().match(/\/runs\/([^/?#]+)/);
    return match ? decodeURIComponent(match[1]) : null;
  }, 15000, 'packaged run URL');
  const runDir = join(fixture.projectDir, 'runs', runId);
  check('real run created by packaged backend', existsSync(join(runDir, 'state.json')), runId);
  await waitForTodo(page);
  await shot(app, '03-packaged-waiting-human');
  check('renderer has no exception after run creation', app.pageErrors.length === 0, JSON.stringify(app.pageErrors));

  // 4 · 人工决定：终止评价 → 等待真实封存 → 本机回执
  const reason = '打包版冒烟：操作者决定终止这次评价并封存，保留只读记录。';
  await page.locator('input[name="intervention-choice"][value="terminate"]').check();
  await page.locator('#iv-reason').fill(reason);
  await clickButton(page, '核对并提交');
  await page.getByRole('alertdialog').waitFor({ timeout: 10000 });
  await shot(app, '04-packaged-confirm');
  await clickButton(page, '确认后果并提交');
  const post = await until(() => posts[0], 10000, 'packaged control POST');
  const command = JSON.parse(post.body);
  check('control POST carries UUID v4 idempotency key', UUID_V4.test(post.key), post.key);
  check('control POST is the operator terminate decision', command.type === 'evaluation-decision' && command.decision === 'terminate' && command.reason === reason, post.path);
  const donePath = join(runDir, 'control', 'done', `${post.key}.json`);
  await until(() => existsSync(donePath), 30000, 'packaged control done');
  let sealed;
  try {
    sealed = await until(() => {
      const value = readJson(join(runDir, 'state.json'));
      const manifest = readJson(join(runDir, 'manifest.json'));
      return value.status === 'failed' && value.evaluation?.status === 'terminated' && value.failed_at && manifest.sealed_at ? { value, manifest } : null;
    }, 45000, 'packaged sealed outcome');
  } catch (error) {
    throw new Error(`${error.message}; state=${JSON.stringify(readJson(join(runDir, 'state.json')))}`);
  }
  const receiptFile = join(fixture.userDataDir, 'local-receipts', `${runId}.json`);
  const receipt = await until(() => {
    if (!existsSync(receiptFile)) return null;
    const doc = readJson(receiptFile);
    return doc.receipts?.some((entry) => entry.actionKey === post.key && entry.outcome === 'submitted' && entry.httpStatus === 202) ? doc : null;
  }, 15000, 'packaged local receipt');
  check('sealed run outcome is failed / terminated / manifest sealed', sealed.value.status === 'failed' && sealed.value.evaluation.status === 'terminated' && Boolean(sealed.manifest.sealed_at), `seq=${sealed.value.seq} sealed_at=${sealed.manifest.sealed_at}`);
  check('local receipt recorded submitted HTTP 202 for the same key', Boolean(receipt), receiptFile);
  report.evidence.formal = { runId, key: post.key, seq: sealed.value.seq, status: sealed.value.status, evaluation: sealed.value.evaluation.status, sealedAt: sealed.manifest.sealed_at, failedAt: sealed.value.failed_at, receiptOutcome: 'submitted', receiptHttpStatus: 202 };

  // 5 · 刷新后看到封存只读；证据、正式收据与只读预览
  await clickButton(page, '刷新并核对结果');
  const outcomeText = await waitForText(page, (text) => text.includes('已失败') && (text.includes('已封存') || text.includes('只读查看运行')) && text.includes('没有可操作待办'), 15000, 'packaged sealed UI');
  check('UI refreshed from authority to sealed read-only', outcomeText.includes('已失败'));
  await shot(app, '05-packaged-sealed');
  await page.locator('.run-subnav__tab[data-module-id="evaluation"]').click();
  await waitForText(page, (text) => text.includes('已终止') && text.includes('评价已终止，下游保持阻塞'), 20000, 'packaged evaluation terminated');
  await shot(app, '06-packaged-evaluation');
  await page.locator('.run-subnav__tab[data-module-id="flow"]').click();
  await waitForText(page, (text) => text.includes('运行流程') && text.includes('封存只读：节点拖动与布局保存已停用'), 30000, 'packaged flow sealed');
  await page.locator('.run-subnav__tab[data-module-id="evidence"]').click();
  await waitForText(page, (text) => text.includes('事件时间线') && text.includes('已确认事件'), 30000, 'packaged evidence timeline');
  await page.locator('[data-testid="evidence-tab-files"]').click();
  await page.locator('[data-testid="file-entry"]').filter({ hasText: 'proposal.md' }).click();
  await waitForText(page, (text) => text.includes('READ-ONLY PREVIEW') && text.includes('proposal.md') && text.includes('Context'), 25000, 'packaged evidence preview');
  await shot(app, '07-packaged-evidence-preview');
  await page.locator('.run-subnav__tab[data-module-id="interventions"]').click();
  await waitForText(page, (text) => text.includes('历史与回执'), 20000, 'packaged interventions history tab');
  await page.getByRole('tab', { name: '历史与回执', exact: true }).click();
  const local = await page.locator('[data-testid="history-local"]').innerText({ timeout: 15000 });
  check('history shows local receipt key in packaged UI', local.includes(post.key), local.slice(-160));
  const formal = await page.locator('[data-testid="history-formal"]').innerText();
  check('formal history records terminate separately', /terminat|终止/i.test(formal));
  await shot(app, '08-packaged-history-receipts');
  const leaveWarning = '当前有尚未安全提交的草稿。离开会清除本页草稿，仍要离开吗？';
  check('only the expected unsaved-draft leave confirmation appeared', dialogs.length === 1 && dialogs[0].type === 'confirm' && dialogs[0].message === leaveWarning, JSON.stringify(dialogs));
  check('renderer has no exception before restart', app.pageErrors.length === 0, JSON.stringify(app.pageErrors));

  // 6 · 退出并重启：最近运行仍在首页；点击“查看详情”进入只读运行
  await app.close();
  app = null;
  report.evidence.restart = { stateBeforeClose: readJson(join(runDir, 'state.json')).status };
  app2 = new DesktopApp(launchOptions('owner-decision', port));
  const page2 = await app2.launch();
  const dialogs2 = installDialogs(page2);
  const home = await waitForText(page2, (text) => text.includes(runId) && text.includes('已失败'), 45000, 'packaged restarted home row');
  const row = page2.locator(`[data-testid="home-run-row"][data-run-id="${runId}"]`);
  await row.waitFor({ timeout: 15000 });
  check('restarted home lists recent run with failed status', (await row.getAttribute('data-status')) === 'failed' && home.includes(runId));
  await shot(app2, '09-packaged-restarted-home');
  await row.getByRole('button', { name: '查看详情', exact: true }).click();
  await page2.waitForURL(new RegExp(`/runs/${runId}(?:/|$)`), { timeout: 20000 });
  await page2.locator('.run-subnav__tab[data-module-id="interventions"]').click({ timeout: 30000 });
  await waitForText(page2, (text) => text.includes('没有可操作待办') && text.includes('已封存'), 20000, 'packaged restarted read-only interventions');
  await shot(app2, '10-packaged-restarted-detail');
  check('home 查看详情 reopens the sealed run read-only after restart', page2.url().includes(`/runs/${runId}`), page2.url());
  check('restarted renderer has no exception', app2.pageErrors.length === 0, JSON.stringify(app2.pageErrors));
  const after = readJson(join(runDir, 'state.json'));
  check('sealed formal state unchanged across restart', after.seq === sealed.value.seq && after.status === 'failed' && after.evaluation?.status === 'terminated', `seq=${after.seq}`);
  check('restarted history still shows the local receipt', Boolean(readJson(receiptFile).receipts?.find((entry) => entry.actionKey === post.key)));
  report.evidence.afterRestart = { seq: after.seq, status: after.status, evaluation: after.evaluation.status, receipts: readJson(receiptFile).receipts.length };
}

try {
  await main();
  report.ok = true;
} catch (error) {
  report.ok = false;
  report.error = error?.stack ?? String(error);
  log(`PACKAGED SMOKE FAILED: ${error?.stack ?? error}`);
  try { if (app) await shot(app, 'zz-packaged-failure'); } catch {}
  try { if (app2) await shot(app2, 'zz-packaged-failure-restart'); } catch {}
} finally {
  report.durationMs = Date.now() - started;
  const leftovers = [];
  try { if (app) await app.close(); } catch (error) { log(`app close warning: ${error.message}`); }
  try { if (app2) await app2.close(); } catch (error) { log(`app2 close warning: ${error.message}`); }
  try { if (provider) await provider.stop(); } catch (error) { log(`provider stop warning: ${error.message}`); }
  for (let i = 0; i < 40; i += 1) {
    leftovers.splice(0, leftovers.length, ...runtimePythonPids().filter((pid) => !BASELINE.has(pid)));
    if (leftovers.length === 0) break;
    await sleep(250);
  }
  for (const pid of leftovers) spawnSync('taskkill', ['/PID', String(pid), '/T', '/F'], { windowsHide: true });
  report.leftoverBackendPids = leftovers;
  if (leftovers.length > 0 && report.ok) { report.ok = false; report.error = `leftover backend processes: ${leftovers.join(',')}`; }
  if (fixture) {
    for (let i = 0; i < 12; i += 1) {
      try { rmSync(fixture.base, { recursive: true, force: true, maxRetries: 3, retryDelay: 150 }); break; } catch (error) {
        if (i === 11) { report.cleanupError = error.message; report.ok = false; } else await sleep(250);
      }
    }
    report.tempRemoved = !existsSync(fixture.base);
    if (!report.tempRemoved && report.ok) { report.ok = false; report.error = 'temporary fixture directory was not removed'; }
  }
  report.finishedAt = new Date().toISOString();
  reportPath = process.env.SE_PACKAGED_REPORT ? resolve(process.env.SE_PACKAGED_REPORT) : join(artifactsRoot, 'packaged-smoke-report.json');
  writeFileSync(reportPath, JSON.stringify(report, null, 2));
  log(`packaged smoke ${report.ok ? 'PASS' : 'FAIL'} in ${report.durationMs}ms · report=${reportPath}`);
}
if (!report.ok) process.exitCode = 1;
