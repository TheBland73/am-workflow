#!/usr/bin/env node
/**
 * Ticket 18 · repeatable Electron end-to-end suite (development entry).
 *
 * Every case starts the real Electron main process, the real loopback app-service and the real
 * Python runtime against a temporary project. Only the model HTTP endpoint is replaced by
 * FakeProvider. No renderer API is mocked except the explicitly labelled offline case, which
 * aborts the run-authority HTTP transport at the browser layer to exercise the degraded UI.
 */
import { spawnSync } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { appendFileSync, existsSync, mkdirSync, readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import {
  DesktopApp, FakeProvider, artifactsRoot, buildEnv, clickButton, listRuns, log, makeFixtures,
  pythonExe, readJson, sleep, waitForText,
} from './harness.mjs';

const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const BASELINE_PYTHON = new Set(runtimePythonPids());

function assert(condition, message) {
  if (!condition) throw new Error(`ASSERT: ${message}`);
}

function sha256(path) {
  return createHash('sha256').update(readFileSync(path)).digest('hex');
}

function runtimePythonPids() {
  const script = [
    "Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^pythonw?\\.exe$' -and $_.CommandLine -match ' -m se (run|seal|gc)' } | ForEach-Object { $_.ProcessId }",
  ].join('\n');
  const result = spawnSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', script], { encoding: 'utf8', windowsHide: true });
  return String(result.stdout ?? '').split(/\s+/).map((value) => Number(value)).filter((value) => Number.isInteger(value) && value > 0);
}

async function assertNoLeftoverRuntime() {
  let leftover = [];
  for (let i = 0; i < 40; i += 1) {
    leftover = runtimePythonPids().filter((pid) => !BASELINE_PYTHON.has(pid));
    if (leftover.length === 0) return;
    await sleep(250);
  }
  for (const pid of leftover) spawnSync('taskkill', ['/PID', String(pid), '/T', '/F'], { windowsHide: true });
  throw new Error(`leftover runtime python processes: ${leftover.join(',')}`);
}

function installDialogRecorder(page) {
  const dialogs = [];
  page.on('dialog', (dialog) => {
    dialogs.push({ type: dialog.type(), message: dialog.message() });
    void dialog.accept().catch(() => {});
  });
  return dialogs;
}

function trackControlPosts(page) {
  const posts = [];
  page.on('request', (request) => {
    if (request.method() !== 'POST') return;
    let pathname = '';
    try { pathname = new URL(request.url()).pathname; } catch { return; }
    if (!/^\/api\/runs\/[^/]+\/control$/.test(pathname)) return;
    const headers = request.headers();
    posts.push({ url: request.url(), key: headers['idempotency-key'] ?? null, body: request.postData(), at: Date.now() });
  });
  return posts;
}

function runPath(fixture, runId) {
  return join(fixture.runsDir, runId);
}

function stateOf(fixture, runId) {
  return readJson(join(runPath(fixture, runId), 'state.json'));
}

async function until(check, timeoutMs, label) {
  const started = Date.now();
  let lastError = null;
  for (;;) {
    try {
      const value = await check();
      if (value) return value;
      lastError = null;
    } catch (error) { lastError = error; }
    if (Date.now() - started > timeoutMs) {
      throw new Error(`timeout waiting for ${label} (${timeoutMs}ms)${lastError ? `: ${lastError.message}` : ''}`);
    }
    await sleep(200);
  }
}

async function flat(app) {
  return (await app.body()).replace(/\s*\n\s*/g, ' | ');
}

async function clickTab(page, moduleId) {
  await page.locator(`.run-subnav__tab[data-module-id="${moduleId}"]`).click();
}

async function refreshAuthority(page) {
  const preferred = page.getByRole('button', { name: '刷新并核对结果', exact: true });
  if ((await preferred.count()) > 0 && (await preferred.first().isVisible())) {
    await preferred.first().click();
    return;
  }
  const fallback = page.getByRole('button', { name: '刷新权威状态', exact: true });
  if ((await fallback.count()) > 0 && (await fallback.first().isVisible())) {
    await fallback.first().click();
    return;
  }
  await page.getByRole('button', { name: /^刷新/ }).first().click();
}

async function startFromHome(app, { envCheck = false } = {}) {
  const page = await app.launch();
  const dialogs = installDialogRecorder(page);
  const posts = trackControlPosts(page);
  if (envCheck) {
    await page.locator('[data-testid="home-env-check"]').waitFor({ state: 'visible', timeout: 30000 });
    await page.locator('[data-testid="home-env-check"]').click();
    const text = await waitForText(page, (body) => body.includes('结果有效') && (body.includes('环境已满足启动条件') || body.includes('必备条件已满足') || body.includes('必备条件没有通过') || body.includes('部分必备项的结果还不明确')), 30000, 'environment check finished');
    const summary = text.replace(/\s*\n\s*/g, ' | ');
    const readiness = summary.includes('必备条件没有通过') ? 'blocked (truthful snapshot; wizard preflight still decides start)' : summary.includes('环境已满足启动条件') ? 'ready' : summary.includes('必备条件已满足') ? 'warning' : 'unknown';
    assert(summary.includes('结果有效'), 'environment snapshot reports fresh valid result');
    log(`environment check finished: freshness=结果有效 readiness=${readiness}`);
    assert(summary.includes('继续已有运行：未开放'), 'unavailable resume entry is shown explicitly with its state');
    await app.screenshot('home-environment-ready');
  }
  return { page, dialogs, posts };
}

async function createRunFromWizard(page, app, fixture, idea, projectDir = fixture.projectDir) {
  const before = new Set(listRuns(fixture.runsDir));
  await page.locator('main').getByRole('button', { name: '新建运行', exact: true }).first().click();
  await page.locator('#start-project').waitFor({ state: 'visible', timeout: 15000 });
  await page.locator('#start-project').fill(projectDir);
  await clickButton(page, '检查项目');
  await waitForText(page, (text) => text.includes('检查通过，可以开始'), 30000, 'preflight');
  await page.locator('#start-idea').fill(idea);
  await clickButton(page, '开始运行');
  await page.getByRole('dialog').waitFor({ timeout: 10000 });
  await clickButton(page, '确认开始');
  await page.waitForURL(/\/runs\//, { timeout: 30000 });
  const runId = await until(() => listRuns(fixture.runsDir).find((id) => !before.has(id)), 10000, 'new run directory');
  assert(UUID_V4.test(runId.split('-').slice(-1)[0]) || /^[0-9A-Za-z]+-[0-9a-f]{8}$/.test(runId), `run id format ${runId}`);
  const runUrl = page.url();
  assert(/^http:\/\/127\.0\.0\.1:\d+\/runs\//.test(runUrl), `renderer URL is locally served: ${runUrl}`);
  log(`run ${runId} created via wizard (${runUrl.split('?')[0]})`);
  return runId;
}

async function waitForTodo(page, runId) {
  await clickTab(page, 'interventions');
  await page.locator('.iv-todo-list .iv-todo').first().waitFor({ state: 'visible', timeout: 45000 });
  const title = (await page.locator('.iv-context-title h2').innerText()).trim();
  assert(title.includes('评价等你作出取舍'), `evaluation waiting for human as a real todo item (${runId}): ${title}`);
}

async function fillDecision(page, { choice, reason, changes = null }) {
  await page.locator(`input[name="intervention-choice"][value="${choice}"]`).check();
  await page.locator('#iv-reason').fill(reason);
  if (changes !== null) await page.locator('#iv-changes').fill(changes);
}

async function confirmDecision(page) {
  await clickButton(page, '核对并提交');
  const dialog = page.getByRole('alertdialog');
  await dialog.waitFor({ timeout: 5000 });
  const text = (await dialog.innerText()).replace(/\s*\n\s*/g, ' | ');
  await clickButton(page, '确认后果并提交');
  return text;
}

function readReceipts(fixture, runId) {
  const path = join(fixture.userDataDir, 'local-receipts', `${runId}.json`);
  if (!existsSync(path)) return null;
  return readJson(path);
}

async function waitReceipt(fixture, runId, actionKey, predicate = () => true) {
  return until(async () => {
    const snapshot = readReceipts(fixture, runId);
    const receipt = snapshot?.receipts?.find((entry) => entry.actionKey === actionKey);
    return receipt && predicate(receipt) ? receipt : null;
  }, 10000, `local receipt ${actionKey}`);
}

async function directPost(page, runId, key, command) {
  return page.evaluate(async ({ id, idempotencyKey, payload }) => {
    const response = await fetch(`/api/runs/${encodeURIComponent(id)}/control`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Idempotency-Key': idempotencyKey, Accept: 'application/json' },
      body: JSON.stringify(payload),
    });
    return { status: response.status, text: await response.text() };
  }, { id: runId, idempotencyKey: key, payload: command });
}

function snapshotHashes(runDir, relativePaths) {
  const result = {};
  for (const relative of relativePaths) {
    const path = join(runDir, relative);
    result[relative] = existsSync(path) ? sha256(path) : null;
  }
  return result;
}

function assertHashesUnchanged(runDir, before, label) {
  const after = snapshotHashes(runDir, Object.keys(before));
  for (const [relative, hash] of Object.entries(before)) {
    assert(hash !== null, `${label}: protected file existed before: ${relative}`);
    assert(after[relative] === hash, `${label}: ${relative} stayed byte-identical`);
  }
  return after;
}

function controlFiles(runDir, kind) {
  const directory = join(runDir, 'control', kind);
  return existsSync(directory) ? readdirSync(directory).filter((name) => name.endsWith('.json')) : [];
}

function setup(caseName, scenario = 'owner-decision', trace = true) {
  const state = { name: caseName, app: null, provider: null, fixture: null, pageErrors: [], consoleErrors: [] };
  return { state, scenario, trace };
}

// ---------------------------------------------------------------------------------------------
// Case 1 · main chain: environment check → wizard → waiting_human → accept → accepted/running
// ---------------------------------------------------------------------------------------------
async function caseAcceptMainChain(state) {
  const provider = new FakeProvider({ scenario: 'owner-decision' });
  state.provider = provider;
  const port = await provider.start();
  const fixture = makeFixtures('accept', port);
  state.fixture = fixture;
  const app = new DesktopApp({ fixture, mode: 'dev', env: buildEnv({ port, python: pythonExe() }), trace: true });
  state.app = app;

  const { page, posts } = await startFromHome(app, { envCheck: true });
  await app.screenshot('01-home-ready');
  const idea = '做一个最小待办清单网页，能新增、勾选和删除待办。';
  const runId = await createRunFromWizard(page, app, fixture, idea);
  const runDir = runPath(fixture, runId);
  await waitForTodo(page, runId);
  const s0 = stateOf(fixture, runId);
  assert(s0.status === 'needs_human' && s0.evaluation?.status === 'waiting_human', `state is waiting_human: ${JSON.stringify({ status: s0.status, evaluation: s0.evaluation?.status })}`);
  assert(s0.evaluation?.waiting_reason !== undefined || s0.evaluation !== undefined, 'evaluation section present');
  for (const artifact of ['discussion.md', 'proposal.md']) {
    const path = join(runDir, 'artifacts', artifact);
    assert(existsSync(path) && statSync(path).size > 30, `artifact produced before human decision: ${artifact}`);
  }
  const threads = existsSync(join(runDir, 'targets')) ? readdirSync(join(runDir, 'targets')).length : 0;
  log(`waiting_human reached: seq=${s0.seq} artifacts=discussion.md,proposal.md targetsEntries=${threads}`);
  await app.screenshot('02-waiting-human-todo');

  // Invalid submit: nothing selected, no command may be queued.
  await clickButton(page, '核对并提交');
  const invalid = await waitForText(page, (text) => text.includes('还不能提交'), 5000, 'invalid submit feedback');
  assert(posts.length === 0, 'invalid submit posted no control command');
  assert(invalid.includes('请先选择要怎么处理'), 'invalid feedback names the missing choice');
  await app.screenshot('03-invalid-submit-blocked');

  const reason = 'E2E：核对需求规格，接受方案并保留下游约束。';
  const changes = '交付前必须保留离线验收记录。';
  await fillDecision(page, { choice: 'accept', reason, changes });
  await clickButton(page, '核对并提交');
  const dialog = page.getByRole('alertdialog');
  await dialog.waitFor({ timeout: 5000 });
  const dialogText = (await dialog.innerText()).replace(/\s*\n\s*/g, ' | ');
  assert(dialogText.includes('受控命令 · 二次确认') && dialogText.includes('交付前必须保留离线验收记录'), 'secondary confirmation shows consequence + required downstream condition');
  await app.screenshot('04-secondary-confirm');
  await clickButton(page, '确认后果并提交');

  const post = await until(() => posts[0], 8000, 'POST control');
  assert(UUID_V4.test(post.key ?? ''), `idempotency key is UUIDv4: ${post.key}`);
  const command = JSON.parse(post.body);
  assert(command.type === 'evaluation-decision' && command.evaluation_id === 'eval-0001', 'command targets evaluation-decision eval-0001');
  assert(command.decision === 'accept' && command.reason === reason, 'command carries accept + operator reason');
  assert(Array.isArray(command.required_changes) && command.required_changes.includes(changes), 'accept risk carries required_changes');

  const doneFile = join(runDir, 'control', 'done', `${post.key}.json`);
  await until(() => existsSync(doneFile), 15000, 'orchestrator consumed control command');
  assert(JSON.stringify(readJson(doneFile)) === JSON.stringify(command), 'consumed command equals submitted body');
  const receipt = await waitReceipt(fixture, runId, post.key, (entry) => entry.outcome === 'submitted');
  assert(receipt.httpStatus === 202, `local receipt submitted 202: ${receipt.httpStatus}`);

  const pendingUi = await waitForText(page, (text) => text.includes('已提交，等待编排器处理，尚未生效'), 8000, 'pending receipt UI');
  assert(pendingUi.includes('control/'), 'pending UI names queue receipt file');
  await app.screenshot('05-submitted-pending');

  const s1 = await until(() => {
    const value = stateOf(fixture, runId);
    return value.evaluation?.status === 'accepted' && value.status === 'running' ? value : null;
  }, 30000, 'evaluation accepted and run running');
  assert(s1.seq > s0.seq, `formal seq advanced: ${s0.seq} -> ${s1.seq}`);
  log(`accept effective: status=${s1.status} evaluation=${s1.evaluation.status} seq=${s1.seq} done=${post.key}.json receipt=${post.key.slice(0, 8)}`);

  await clickButton(page, '刷新并核对结果');
  const refreshed = await waitForText(page, (text) => text.includes('目标状态已变化') || text.includes('没有可提交的当前目标') || text.includes('只读查看运行'), 10000, 'refreshed authority');
  assert(!refreshed.includes('评价等你作出取舍 | 接受仍有未解决阻断项') || refreshed.includes('目标状态已变化') || refreshed.includes('没有可提交的当前目标'), 'old draft is visibly stale after refresh');
  await app.screenshot('06-accepted-after-refresh');

  await clickTab(page, 'evaluation');
  const dossier = await waitForText(page, (text) => text.includes('评价档案') && text.includes('已接受'), 15000, 'evaluation dossier shows accepted');
  assert(dossier.includes('accepted'), 'dossier keeps raw accepted status');
  await app.screenshot('07-evaluation-accepted');

  await clickTab(page, 'evidence');
  await waitForText(page, (text) => text.includes('事件时间线') && text.includes('已确认事件'), 15000, 'evidence timeline');
  await page.locator('[data-testid="evidence-tab-files"]').click();
  await page.locator('[data-testid="file-entry"]', { hasText: 'proposal.md' }).first().waitFor({ timeout: 15000 });
  await page.locator('[data-testid="file-entry"]', { hasText: 'proposal.md' }).first().click();
  const preview = await waitForText(page, (text) => text.includes('READ-ONLY PREVIEW') && text.includes('proposal.md') && text.includes('Context'), 10000, 'proposal preview');
  assert(preview.includes('proposal.md') || preview.includes('方案'), 'proposal.md preview visible read-only');
  await app.screenshot('08-evidence-proposal-preview');

  assert(app.pageErrors.length === 0, `no renderer exceptions: ${JSON.stringify(app.pageErrors)}`);
  log(`accept chain rendered: evaluation dossier + evidence preview; pageErrors=0`);
  state.evidence = { runId, status: s1.status, evaluation: s1.evaluation.status, seq: s1.seq, key: post.key, done: `control/done/${post.key}.json` };
}

// ---------------------------------------------------------------------------------------------
// Case 2 · terminate → sealed → read-only UI, rejected writes, immutable files, restart + receipts
// ---------------------------------------------------------------------------------------------
async function caseTerminateSealedRestart(state) {
  const provider = new FakeProvider({ scenario: 'owner-decision' });
  state.provider = provider;
  const port = await provider.start();
  const fixture = makeFixtures('sealed', port);
  state.fixture = fixture;
  let app = new DesktopApp({ fixture, mode: 'dev', env: buildEnv({ port, python: pythonExe() }), trace: true });
  state.app = app;
  const { page, posts } = await startFromHome(app);
  const runId = await createRunFromWizard(page, app, fixture, '验证人工终止、封存只读与重启后记录不丢。');
  const runDir = runPath(fixture, runId);
  await waitForTodo(page, runId);
  const s0 = stateOf(fixture, runId);
  assert(s0.evaluation?.status === 'waiting_human', 'waiting_human before terminate');
  await app.screenshot('01-todo-before-terminate');

  const reason = 'E2E：终止本次评价以验证封存只读与拒写。';
  await fillDecision(page, { choice: 'terminate', reason });
  const dialogText = await confirmDecision(page);
  assert(dialogText.includes('受控命令 · 二次确认') && dialogText.includes('终止'), 'terminate asks secondary confirmation');
  const post = await until(() => posts[0], 8000, 'POST terminate');
  assert(UUID_V4.test(post.key ?? ''), 'terminate key UUIDv4');
  const command = JSON.parse(post.body);
  assert(command.type === 'evaluation-decision' && command.decision === 'terminate' && command.reason === reason, 'terminate command body');
  await until(() => existsSync(join(runDir, 'control', 'done', `${post.key}.json`)), 15000, 'terminate consumed');
  const sealed = await until(() => {
    const value = stateOf(fixture, runId);
    const manifest = readJson(join(runDir, 'manifest.json'));
    return value.status === 'failed' && value.evaluation?.status === 'terminated' && value.failed_at && manifest.sealed_at ? { value, manifest } : null;
  }, 30000, 'failed/terminated/sealed');
  assert(!('sealed_at' in sealed.value) && Boolean(sealed.manifest.sealed_at), 'seal boundary is recorded in manifest.sealed_at; run state carries failed_at');
  const receipt = await waitReceipt(fixture, runId, post.key, (entry) => entry.outcome === 'submitted');
  assert(receipt.httpStatus === 202, 'terminate receipt recorded locally');
  log(`sealed: status=${sealed.value.status} evaluation=${sealed.value.evaluation.status} seq=${sealed.value.seq} failed_at=${sealed.value.failed_at} manifest.sealed_at=${sealed.manifest.sealed_at}`);

  await refreshAuthority(page);
  const afterRefresh = await waitForText(page, (text) => text.includes('已失败') && text.includes('没有可操作待办'), 12000, 'sealed state reflected');
  assert(afterRefresh.includes('已封存') || afterRefresh.includes('只读查看运行'), 'sealed read-only explanation visible');
  await app.screenshot('02-terminated-refreshed-readonly');

  // Tabs (native confirm for leaving the unsaved draft is accepted by the recorder).
  await clickTab(page, 'evaluation');
  const dossier = await waitForText(page, (text) => text.includes('已终止') && text.includes('评价已终止，下游保持阻塞'), 15000, 'evaluation terminated dossier');
  assert(dossier.includes('terminated'), 'dossier preserves raw terminated status');
  await app.screenshot('03-evaluation-terminated');
  await clickTab(page, 'flow');
  await waitForText(page, (text) => text.includes('运行流程') && text.includes('封存只读：节点拖动与布局保存已停用'), 15000, 'flow sealed read-only');
  await app.screenshot('04-flow-sealed-readonly');
  await clickTab(page, 'evidence');
  const timeline = await waitForText(page, (text) => text.includes('事件时间线') && text.includes('已确认事件'), 15000, 'evidence timeline');
  assert(timeline.includes('坏行') && timeline.includes('未识别类型'), 'timeline diagnostics visible');
  await app.screenshot('05-evidence-timeline');
  await page.locator('[data-testid="evidence-tab-files"]').click();
  await page.locator('[data-testid="file-entry"]', { hasText: 'proposal.md' }).first().waitFor({ timeout: 15000 });
  await page.locator('[data-testid="file-entry"]', { hasText: 'proposal.md' }).first().click();
  const preview = await waitForText(page, (text) => text.includes('READ-ONLY PREVIEW') && text.includes('proposal.md') && text.includes('Context'), 10000, 'sealed proposal preview');
  assert(preview.includes('proposal.md'), 'sealed run still previews artifacts read-only');
  await app.screenshot('06-evidence-files-preview');

  // Protected formal records stay byte-identical across sealed write attempts, close and restart.
  const protectedPaths = ['state.json', 'manifest.json', 'events.jsonl', 'graph.json', 'artifacts/proposal.md', 'artifacts/discussion.md', 'evaluations/eval-0001/decision.json', 'evaluations/eval-0001/human-decisions/hd-0001.json'];
  const hashes = snapshotHashes(runDir, protectedPaths);
  for (const path of ['done', 'rejected']) log(`control/${path}: ${controlFiles(runDir, path).join(',') || '(empty)'}`);
  const freshKey = randomUUID();
  const rejected = await page.evaluate(async ({ id, idempotencyKey, body }) => {
    const control = await fetch(`/api/runs/${encodeURIComponent(id)}/control`, { method: 'POST', headers: { 'Content-Type': 'application/json', 'Idempotency-Key': idempotencyKey }, body });
    const layout = await fetch(`/api/runs/${encodeURIComponent(id)}/layout`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    return { control: { status: control.status, text: await control.text() }, layout: { status: layout.status, text: await layout.text() } };
  }, { id: runId, idempotencyKey: freshKey, body: JSON.stringify(command) });
  assert(rejected.control.status === 409 && rejected.control.text.includes('RUN_SEALED'), `sealed control rejected: ${JSON.stringify(rejected.control)}`);
  assert(rejected.layout.status === 409 && rejected.layout.text.includes('RUN_SEALED'), `sealed layout rejected: ${JSON.stringify(rejected.layout)}`);
  assert(!controlFiles(runDir, 'done').includes(`${freshKey}.json`), 'rejected command never appears in control/done');
  const hashesAfterReject = assertHashesUnchanged(runDir, hashes, 'after sealed rejects');
  log(`sealed rejections: control=${rejected.control.status} layout=${rejected.layout.status} code=RUN_SEALED state_sha=${hashesAfterReject['state.json'].slice(0, 12)}`);

  // Restart the packaged composition with the same userData + runs directory.
  await app.close();
  state.app = null;
  await assertNoLeftoverRuntime();
  app = new DesktopApp({ fixture, mode: 'dev', env: buildEnv({ port, python: pythonExe() }), trace: false });
  state.app = app;
  const page2 = await app.launch();
  const dialogs2 = installDialogRecorder(page2);
  const row = page2.locator(`[data-testid="home-run-row"][data-run-id="${runId}"]`);
  await row.waitFor({ state: 'visible', timeout: 30000 });
  assert((await row.getAttribute('data-status')) === 'failed', 'home row reads sealed failed status from disk');
  assert((await row.innerText()).includes('查看详情'), 'home lists the sealed run after restart');
  await app.screenshot('07-restarted-home');
  await row.getByRole('button', { name: '查看详情', exact: true }).click();
  await page2.waitForURL(new RegExp(`/runs/${runId}`), { timeout: 15000 });
  assert((await stateOf(fixture, runId)).status === 'failed', 'restarted renderer reloaded authoritative state');

  await clickTab(page2, 'evaluation');
  await waitForText(page2, (text) => text.includes('已终止') && text.includes('评价已终止，下游保持阻塞'), 20000, 'evaluation after restart');
  await app.screenshot('08-restarted-evaluation');
  await clickTab(page2, 'flow');
  await waitForText(page2, (text) => text.includes('封存只读：节点拖动与布局保存已停用'), 15000, 'flow after restart');
  await clickTab(page2, 'evidence');
  await waitForText(page2, (text) => text.includes('事件时间线') && text.includes('已确认事件'), 15000, 'evidence after restart');
  await clickTab(page2, 'interventions');
  await waitForText(page2, (text) => text.includes('没有可操作待办') && text.includes('已封存'), 15000, 'interventions after restart');
  await page2.getByRole('tab', { name: '历史与回执', exact: true }).click();
  await page2.locator('[data-testid="history-local"]').waitFor({ timeout: 15000 });
  const local = await until(async () => {
    const text = await page2.locator('[data-testid="history-local"]').innerText();
    return text.includes(post.key) || text.includes('evaluation-decision') ? text : null;
  }, 15000, 'local receipt card after restart');
  assert(!local.includes('本机回执文件损坏或不可读'), 'local receipts readable after restart');
  const formal = await page2.locator('[data-testid="history-formal"]').innerText();
  assert(/terminat|终止/i.test(formal), 'formal record section shows the human terminate decision separately');
  await app.screenshot('09-restarted-history-receipts');
  assert(dialogs2.length === 0 || dialogs2.every((entry) => entry.type === 'confirm'), `only confirm dialogs were auto-accepted: ${JSON.stringify(dialogs2)}`);

  const persisted = await readReceipts(fixture, runId);
  assert(persisted.receipts.some((entry) => entry.actionKey === post.key), 'local receipt persisted in userData across restart');
  assertHashesUnchanged(runDir, hashesAfterReject, 'after restart');
  assert(app.pageErrors.length === 0, `no renderer exceptions after restart: ${JSON.stringify(app.pageErrors)}`);
  log(`restart verified: home row status=failed, dossier=terminated, flow=sealed-readonly, local receipts=${persisted.receipts.length}, formal history kept, protected files byte-identical`);
  state.evidence = { runId, sealedAt: sealed.manifest.sealed_at, failedAt: sealed.value.failed_at, status: sealed.value.status, evaluation: sealed.value.evaluation.status, seq: sealed.value.seq, protected: hashesAfterReject, receiptKey: post.key };
}

// ---------------------------------------------------------------------------------------------
// Case 3 · obsolete draft races the seal: server answers 409 RUN_SEALED, formal state untouched
// ---------------------------------------------------------------------------------------------
async function caseStaleSubmitRejected(state) {
  const provider = new FakeProvider({ scenario: 'owner-decision' });
  state.provider = provider;
  const port = await provider.start();
  const fixture = makeFixtures('stale', port);
  state.fixture = fixture;
  const app = new DesktopApp({ fixture, mode: 'dev', env: buildEnv({ port, python: pythonExe() }), trace: true });
  state.app = app;
  const { page, posts } = await startFromHome(app);
  // Install the fake renderer clock before the run page boots so every poll uses controllable timers.
  await page.clock.install();
  await page.reload({ waitUntil: 'domcontentloaded' });
  const runId = await createRunFromWizard(page, app, fixture, '验证过期草稿提交被服务端拒绝，不产生正式决定。');
  const runDir = runPath(fixture, runId);
  await waitForTodo(page, runId);
  const beforeBytes = readFileSync(join(runDir, 'state.json'));

  const reason = 'E2E：页面基于旧快照提交接受，应被拒绝。';
  const changes = '不应写入任何下游条件。';
  await fillDecision(page, { choice: 'accept', reason, changes });
  await app.screenshot('01-stale-draft-filled');

  // Freeze renderer timers after loading the confirmed draft so the page keeps that snapshot while
  // another controlled client seals the run. The operator can still click through the old form.
  await page.clock.pauseAt(Date.now());
  let clockPaused = true;
  const resumeClock = async () => {
    if (!clockPaused) return;
    clockPaused = false;
    await page.clock.resume();
  };

  const directKey = randomUUID();
  const terminate = { type: 'evaluation-decision', evaluation_id: 'eval-0001', decision: 'terminate', reason: 'E2E：另一受控客户端先终止评价，使页面草稿过期。', required_changes: [] };
  let accepted;
  let sealedState;
  let stalePost;
  try {
    accepted = await directPost(page, runId, directKey, terminate);
    assert(accepted.status === 202, `direct terminate accepted: ${accepted.status} ${accepted.text}`);
    await until(() => {
      const value = stateOf(fixture, runId);
      const manifest = readJson(join(runDir, 'manifest.json'));
      return value.status === 'failed' && value.evaluation?.status === 'terminated' && manifest.sealed_at;
    }, 30000, 'external terminate sealed');
    sealedState = stateOf(fixture, runId);
    assert(sealedState.evaluation?.status === 'terminated', 'external terminate is formal');
    assert((await flat(app)).includes('评价等你作出取舍'), 'stale page still shows the old todo before refresh');
    await app.screenshot('02-external-terminate-page-still-stale');

    // The renderer clock is deliberately frozen, so trigger visible operator actions directly in
    // the page instead of waiting on timer-based actionability polling.
    await page.evaluate(() => {
      const check = [...document.querySelectorAll('button')].find((button) => button.textContent?.trim() === '核对并提交');
      if (!(check instanceof HTMLButtonElement)) throw new Error('核对并提交 button is absent');
      check.click();
    });
    await until(() => page.locator('[role="alertdialog"]').count(), 5000, 'stale confirmation dialog');
    await app.screenshot('03-stale-confirm');
    await page.evaluate(() => {
      const dialog = document.querySelector('[role="alertdialog"]');
      const confirm = [...(dialog?.querySelectorAll('button') ?? [])].find((button) => button.textContent?.trim() === '确认后果并提交');
      if (!(confirm instanceof HTMLButtonElement)) throw new Error('确认后果并提交 button is absent');
      confirm.click();
    });
    stalePost = await until(() => posts.find((entry) => entry.key !== directKey), 8000, 'stale POST control');
  } finally {
    await resumeClock();
  }
  const rejectedUi = await waitForText(page, (text) => text.includes('RUN_SEALED') && text.includes('运行已封存，服务拒绝写入'), 12000, 'stale submit rejected sealed');
  assert(UUID_V4.test(stalePost.key) && stalePost.key !== directKey, 'stale draft uses its own idempotency key');
  const staleCommand = JSON.parse(stalePost.body);
  assert(staleCommand.decision === 'accept' && staleCommand.reason === reason, 'stale submit attempted accept with operator input');
  assert(Buffer.compare(beforeBytes, readFileSync(join(runDir, 'state.json'))) !== 0, 'state changed only because of the direct terminate');
  const after = stateOf(fixture, runId);
  assert(after.seq === sealedState.seq && after.status === 'failed' && after.evaluation?.status === 'terminated', 'stale accept changed no formal state');
  assert(!controlFiles(runDir, 'done').includes(`${stalePost.key}.json`), 'stale accept never landed in control/done');
  assert(controlFiles(runDir, 'done').includes(`${directKey}.json`), 'only direct terminate is in control/done');
  const decisions = existsSync(join(runDir, 'evaluations', 'eval-0001', 'human-decisions')) ? readdirSync(join(runDir, 'evaluations', 'eval-0001', 'human-decisions')) : [];
  assert(decisions.filter((name) => name.endsWith('.json')).length === 1, `exactly one formal human decision recorded: ${decisions.join(',')}`);
  await app.screenshot('04-stale-submit-rejected');
  assert(app.pageErrors.length === 0, `no renderer exceptions: ${JSON.stringify(app.pageErrors)}`);
  log(`stale draft rejected: ui contains RUN_SEALED, key=${stalePost.key} != ${directKey}, seq stayed ${after.seq}, formal decisions=${decisions.join(',')}`);
  state.evidence = { runId, directKey, staleKey: stalePost.key, seq: after.seq, rejectedUi: rejectedUi.includes('RUN_SEALED') };
}

// ---------------------------------------------------------------------------------------------
// Case 4 · loopback transport failure: truthful degraded panel, retained draft, retry recovers
// ---------------------------------------------------------------------------------------------
async function caseOfflineRetry(state) {
  const provider = new FakeProvider({ scenario: 'owner-decision' });
  state.provider = provider;
  const port = await provider.start();
  const fixture = makeFixtures('offline', port);
  state.fixture = fixture;
  const app = new DesktopApp({ fixture, mode: 'dev', env: buildEnv({ port, python: pythonExe() }), trace: true });
  state.app = app;
  const { page } = await startFromHome(app);
  const runId = await createRunFromWizard(page, app, fixture, '验证本机服务暂不可达时的降级提示、草稿保留与重试恢复。');
  await waitForTodo(page, runId);
  const stateFile = join(runPath(fixture, runId), 'state.json');
  const before = sha256(stateFile);

  const reason = 'E2E：离线期间的未提交判断，重试后应保留。';
  await fillDecision(page, { choice: 'accept', reason, changes: '离线期间不应丢条件。' });
  // Keep the host capability channel alive; cut only this run's authority endpoints.
  const routePattern = `**/api/runs/${runId}**`;
  await page.route(routePattern, (route) => route.abort('failed'));
  await page.getByRole('button', { name: '刷新权威状态', exact: true }).click();
  const degradedText = await waitForText(page, (text) => text.includes('当前状态暂不可用') || text.includes('权威状态暂不可用'), 15000, 'offline degraded banner');
  assert(degradedText.includes('权威状态暂不可用：提交与草稿修改已停用') || degradedText.includes('当前状态暂不可用'), 'degraded banner explains write lockdown');
  assert(degradedText.includes('草稿基于旧状态') && degradedText.includes('没有可提交的当前目标'), 'stale draft is visibly preserved read-only without a current todo');
  await app.screenshot('01-offline-authority-unavailable');
  assert((await page.locator('#iv-reason').inputValue()) === reason, 'reason draft retained during outage');
  assert((await page.locator('#iv-changes').inputValue()) === '离线期间不应丢条件。', 'changes draft retained during outage');
  assert((await page.locator('input[name="intervention-choice"]').count()) === 0, 'no decision control is offered while the target is unavailable');
  const submitButton = page.getByRole('button', { name: '核对并提交', exact: true });
  assert((await submitButton.count()) === 0 || await submitButton.first().isDisabled(), 'submit disabled while authority unavailable');
  assert(sha256(stateFile) === before, 'outage did not mutate formal state');
  assert(!existsSync(join(runPath(fixture, runId), 'control', 'done')) || controlFiles(runPath(fixture, runId), 'done').length === 0, 'outage queued no command');

  await page.unroute(routePattern);
  await page.getByRole('button', { name: '刷新权威状态', exact: true }).click();
  await waitForText(page, (text) => text.includes('现在，需要你作决定') && text.includes('评价等你作出取舍'), 15000, 'retry re-reads authority');
  await app.screenshot('02-retry-recovered');
  const retrySubmit = page.getByRole('button', { name: '核对并提交', exact: true });
  assert((await retrySubmit.count()) > 0 && !(await retrySubmit.first().isDisabled()), 'submit enabled again after retry');
  assert((await page.locator('#iv-reason').inputValue()) === reason, 'draft survived recovery');
  assert(await page.locator('input[name="intervention-choice"][value="accept"]').isChecked(), 'choice survived recovery');
  assert((await page.locator('#iv-changes').inputValue()) === '离线期间不应丢条件。', 'changes survived recovery');
  assert(sha256(stateFile) === before, 'recovery reads only, no write');
  assert(app.pageErrors.length === 0, `no renderer exceptions: ${JSON.stringify(app.pageErrors)}`);
  log(`offline degraded verified: banner shown, inputs retained, submit locked; retry restored todo; consoleErrors=${app.consoleErrors.length} (expected transport failures)`);
  state.evidence = { runId, seq: stateOf(fixture, runId).seq, degradedText: degradedText.match(/[^|]{0,30}暂不可用[^|]{0,80}/)?.[0] ?? 'visible', retry: 'todo restored readable' };
}

// ---------------------------------------------------------------------------------------------
// Case 5 · damaged timeline line + damaged evaluation JSON do not blank the shell; restoring heals
// ---------------------------------------------------------------------------------------------
async function caseDegradedFiles(state) {
  const provider = new FakeProvider({ scenario: 'owner-decision' });
  state.provider = provider;
  const port = await provider.start();
  const fixture = makeFixtures('degraded', port);
  state.fixture = fixture;
  let app = new DesktopApp({ fixture, mode: 'dev', env: buildEnv({ port, python: pythonExe() }), trace: true });
  state.app = app;
  const { page } = await startFromHome(app);
  const runId = await createRunFromWizard(page, app, fixture, '验证坏时间线行和坏评价 JSON 不白屏。');
  const runDir = runPath(fixture, runId);
  await waitForTodo(page, runId);
  const s0 = stateOf(fixture, runId);
  assert(s0.evaluation?.status === 'waiting_human', 'waiting before taking app down for fault injection');
  await app.close();
  state.app = null;
  await assertNoLeftoverRuntime();

  const eventsFile = join(runDir, 'events.jsonl');
  const reviewFile = join(runDir, 'evaluations', 'eval-0001', 'reviews', 'requirement.json');
  const reviewOriginal = readFileSync(reviewFile, 'utf8');
  appendFileSync(eventsFile, '{"broken": tru\n', 'utf8');
  writeFileSync(reviewFile, '{ this is not valid json', 'utf8');

  app = new DesktopApp({ fixture, mode: 'dev', env: buildEnv({ port, python: pythonExe() }), trace: false });
  state.app = app;
  const page2 = await app.launch();
  installDialogRecorder(page2);
  const row = page2.locator(`[data-testid="home-run-row"][data-run-id="${runId}"]`);
  await row.waitFor({ state: 'visible', timeout: 30000 });
  await row.getByRole('button', { name: '查看详情', exact: true }).click();
  await page2.waitForURL(new RegExp(`/runs/${runId}`), { timeout: 15000 });

  await clickTab(page2, 'evidence');
  await waitForText(page2, (text) => text.includes('事件时间线') && text.includes('已确认事件'), 20000, 'timeline with damaged line');
  const counts = await until(async () => {
    const text = (await page2.locator('[data-testid="timeline-counts"]').innerText()).replace(/\s+/g, ' ');
    return /坏行\s*1\b/.test(text) ? text : null;
  }, 15000, 'malformed line counted as 1');
  const evidenceText = await flat(app);
  assert(evidenceText.includes('运行开始') || evidenceText.includes('run_started'), 'confirmed events still listed beside the damaged line');
  await app.screenshot('01-damaged-timeline-counted');

  await clickTab(page2, 'evaluation');
  await waitForText(page2, (text) => text.includes('EVALUATION DOSSIER') && (text.includes('本席位评审记录无法读取') || text.includes('评价档案未能打开')), 20000, 'evaluation view did not white-screen');
  const evaluationText = await flat(app);
  const localized = /读取失败|无法读取|未能打开|内容无法解析|解析失败|损坏|格式/.test(evaluationText);
  assert(localized, `evaluation view surfaces the damaged review as a read failure: ${evaluationText.slice(0, 600)}`);
  assert(evaluationText.includes('评价档案') || evaluationText.includes('评价档案未能打开'), 'evaluation shell rendered around failure');
  await app.screenshot('02-damaged-evaluation-degraded');

  await clickTab(page2, 'flow');
  await waitForText(page2, (text) => text.includes('运行流程') && text.includes('运行图'), 15000, 'other views stay usable');
  await app.screenshot('03-damaged-other-view-usable');
  assert(app.pageErrors.length === 0, `no uncaught renderer exceptions with damaged files: ${JSON.stringify(app.pageErrors)}`);
  log(`degraded files verified: timeline counts="${counts.slice(0, 60)}", evaluation localized notice, flow still usable, pageErrors=0`);

  // Restore the review JSON and reopen: the archive reads normally again without any state mutation.
  await app.close();
  state.app = null;
  await assertNoLeftoverRuntime();
  writeFileSync(reviewFile, reviewOriginal, 'utf8');
  app = new DesktopApp({ fixture, mode: 'dev', env: buildEnv({ port, python: pythonExe() }), trace: false });
  state.app = app;
  const page3 = await app.launch();
  installDialogRecorder(page3);
  const row3 = page3.locator(`[data-testid="home-run-row"][data-run-id="${runId}"]`);
  await row3.waitFor({ state: 'visible', timeout: 30000 });
  await row3.getByRole('button', { name: '查看详情', exact: true }).click();
  await page3.waitForURL(new RegExp(`/runs/${runId}`), { timeout: 15000 });
  await clickTab(page3, 'evaluation');
  const healed = await waitForText(page3, (text) => text.includes('评价档案') && text.includes('三席评审') && !text.includes('评价档案未能打开'), 20000, 'evaluation healed after restoring JSON');
  assert(healed.includes('已完成'), 'restored review renders its normal content');
  await app.screenshot('04-restored-evaluation-readable');
  assert(stateOf(fixture, runId).evaluation?.status === 'waiting_human', 'run remains waiting_human; only derived display was degraded');
  log(`restored review JSON: evaluation dossier renders normally again; waiting_human preserved`);
  state.evidence = { runId, timelineCounts: counts, localizedNotice: true, restored: true };
}

// ---------------------------------------------------------------------------------------------
// Case 6 · two isolated runs: sealed run B stays read-only while run A remains live and decidable
// ---------------------------------------------------------------------------------------------
async function caseCrossRunIsolation(state) {
  const provider = new FakeProvider({ scenario: 'owner-decision' });
  state.provider = provider;
  const port = await provider.start();
  const fixture = makeFixtures('isolation', port);
  state.fixture = fixture;
  let app = new DesktopApp({ fixture, mode: 'dev', env: buildEnv({ port, python: pythonExe() }), trace: true });
  state.app = app;
  const started = await startFromHome(app);
  let page = started.page;
  const posts = started.posts;

  // The product permits one live run per project, so create the run that will be sealed FIRST.
  // Run B is driven through the real UI to terminate → failed/terminated → manifest.sealed_at.
  const ideaB = '隔离校验乙：先在界面里终止并封存，用于验证只读切换。';
  const runB = await createRunFromWizard(page, app, fixture, ideaB);
  await waitForTodo(page, runB);
  const dirB = runPath(fixture, runB);
  assert(stateOf(fixture, runB).evaluation?.status === 'waiting_human', 'run B waiting_human before terminate');
  await app.screenshot('01-run-b-waiting-human');

  const reason = 'E2E：终止乙运行并封存，之后仍只读；甲运行随后创建，二者互不影响。';
  await fillDecision(page, { choice: 'terminate', reason });
  const dialogText = await confirmDecision(page);
  assert(dialogText.includes('受控命令 · 二次确认') && dialogText.includes('终止'), 'terminate asks secondary confirmation');
  const postB = await until(() => posts.find((entry) => entry.key !== null && JSON.parse(entry.body).decision === 'terminate'), 8000, 'run B terminate POST');
  assert(postB.url.includes(`/api/runs/${runB}/control`), `control posted to run B endpoint: ${postB.url}`);
  await until(() => existsSync(join(dirB, 'control', 'done', `${postB.key}.json`)), 15000, 'run B terminate consumed');
  const sealedB = await until(() => {
    const value = stateOf(fixture, runB);
    const manifest = readJson(join(dirB, 'manifest.json'));
    return value.status === 'failed' && value.evaluation?.status === 'terminated' && value.failed_at && manifest.sealed_at ? { value, manifest } : null;
  }, 30000, 'run B failed/terminated/sealed');
  await refreshAuthority(page);
  const sealedUi = await waitForText(page, (text) => text.includes('已失败') && text.includes('没有可操作待办') && (text.includes('已封存') || text.includes('只读查看运行')), 12000, 'run B UI reflects seal');
  assert(sealedUi.includes(runB), 'sealed workbench shows run B id');
  assert((await page.locator('input[name="intervention-choice"]').count()) === 0, 'sealed run B renders no decision choices');
  await app.screenshot('02-run-b-sealed-readonly');
  const hashesB = snapshotHashes(dirB, ['state.json', 'manifest.json', 'events.jsonl', 'graph.json', 'artifacts/proposal.md', 'evaluations/eval-0001/decision.json', `control/done/${postB.key}.json`]);
  log(`run B sealed first: status=${sealedB.value.status} evaluation=${sealedB.value.evaluation.status} seq=${sealedB.value.seq} manifest.sealed_at=${sealedB.manifest.sealed_at}`);

  // Run pages deliberately have no home button or home navigation entry. Close and reopen the real
  // desktop app with the same userData/runs directory: home must list sealed run B from disk.
  await app.close();
  state.app = null;
  await assertNoLeftoverRuntime();
  app = new DesktopApp({ fixture, mode: 'dev', env: buildEnv({ port, python: pythonExe() }), trace: true });
  state.app = app;
  page = await app.launch();
  installDialogRecorder(page);
  const sealedHomeRow = page.locator(`[data-testid="home-run-row"][data-run-id="${runB}"]`);
  await sealedHomeRow.waitFor({ state: 'visible', timeout: 30000 });
  assert((await sealedHomeRow.getAttribute('data-status')) === 'failed', 'home after reopen reads sealed run B as failed from disk');
  assert((await sealedHomeRow.innerText()).includes('查看详情'), 'home lists sealed run B for read-only viewing');
  assertHashesUnchanged(dirB, hashesB, 'after closing and reopening the desktop app');
  await app.screenshot('02b-home-after-reopen-lists-sealed-run');
  const ideaA = '隔离校验甲：等待人工接受，不应受已封存的乙运行影响。';
  const runA = await createRunFromWizard(page, app, fixture, ideaA);
  assert(runA !== runB, 'two distinct run ids');
  await waitForTodo(page, runA);
  const dirA = runPath(fixture, runA);
  const hashesA = snapshotHashes(dirA, ['state.json', 'manifest.json']);
  const sA = stateOf(fixture, runA);
  assert(sA.status === 'needs_human' && sA.evaluation?.status === 'waiting_human', 'run A is waiting_human after run B sealed');
  assert((await page.locator('.iv-run-id').innerText()).includes(runA), 'new workbench header is scoped to run A');
  assert((await page.locator('.iv-todo-list .iv-todo').count()) === 1, 'run A exposes exactly its own waiting evaluation todo');
  assert((await page.locator('.iv-context-title h2').innerText()).includes('评价等你作出取舍'), 'run A todo title is its pending evaluation');
  assert(!controlFiles(dirA, 'done').includes(`${postB.key}.json`), 'run B terminate command is not in run A control/done');
  assertHashesUnchanged(dirB, hashesB, 'after creating and entering run A');
  await app.screenshot('03-run-a-waiting-human');
  log(`run A created second and is waiting_human: ${runA}; seq=${sA.seq}`);

  // Switch explicitly to sealed run B: it must stay read-only, with no run A todo leaking in.
  await page.locator('#run-switcher-input').fill(runB);
  await page.locator('form[aria-label="切换运行"] button[type="submit"]').click();
  await page.waitForURL(new RegExp(`/runs/${runB}`), { timeout: 15000 });
  await clickTab(page, 'interventions');
  const uiB = await waitForText(page, (text) => text.includes('已失败') && text.includes('没有可操作待办') && (text.includes('已封存') || text.includes('只读查看运行')), 15000, 'run B revisited as sealed');
  assert(uiB.includes(runB), 'workbench context shows run B id after switching');
  assert(!uiB.includes(runA), 'run A id is not mixed into sealed run B workbench text');
  assert((await page.locator('.iv-run-id').innerText()).includes(runB), 'interventions header belongs to run B');
  assert((await page.locator('.iv-todo-list .iv-todo').count()) === 0, 'sealed run B has no live todo items from run A');
  assert((await page.locator('.iv-rail-empty strong').innerText()).includes('没有可操作待办'), 'sealed run B rail reports no actionable todo');
  assert((await page.locator('.iv-context-title h2').count()) === 0, 'sealed run B renders no live decision context');
  assert((await page.locator('input[name="intervention-choice"]').count()) === 0, 'revisited sealed run B offers no decision controls');
  assertHashesUnchanged(dirB, hashesB, 'after switching to sealed run B');
  await app.screenshot('04-switched-to-sealed-run-b-readonly');

  // Switch back to run A: its own valid todo is intact, files still byte-identical, sealed B untouched.
  await page.locator('#run-switcher-input').fill(runA);
  await page.locator('form[aria-label="切换运行"] button[type="submit"]').click();
  await page.waitForURL(new RegExp(`/runs/${runA}`), { timeout: 15000 });
  await waitForTodo(page, runA);
  const uiA = await flat(app);
  assert(uiA.includes(runA), 'workbench context shows run A id after switching back');
  assert(!uiA.includes(runB), 'run B id is not mixed into run A workbench text after switching back');
  assert((await page.locator('.iv-run-id').innerText()).includes(runA), 'interventions header belongs to run A again');
  assert((await page.locator('.iv-todo-list .iv-todo').count()) === 1, 'run A still offers exactly its own valid todo');
  assert((await page.locator('.iv-context-title h2').innerText()).includes('评价等你作出取舍'), 'run A still renders its pending evaluation context');
  assert((await page.locator('input[name="intervention-choice"]').count()) > 0, 'run A decision controls are rendered');
  assertHashesUnchanged(dirA, hashesA, 'after viewing sealed run B and switching back');
  assertHashesUnchanged(dirB, hashesB, 'after switching back to run A');
  await app.screenshot('05-switched-back-to-active-run-a-todo');
  assert(app.pageErrors.length === 0, `no renderer exceptions: ${JSON.stringify(app.pageErrors)}`);
  log(`isolation verified: sealed runB=${runB} failed/terminated read-only with ${hashesB['state.json'].slice(0, 12)}; runA=${runA} waiting_human seq=${sA.seq} with ${hashesA['state.json'].slice(0, 12)}; both states byte-identical across both switches`);
  state.evidence = { activeRun: runA, sealedRun: runB, activeStateSha: hashesA['state.json'], sealedStateSha: hashesB['state.json'], sealedProtected: hashesB, seqA: sA.seq, seqB: sealedB.value.seq, sealedAt: sealedB.manifest.sealed_at, sealedControlKey: postB.key };
}

const CASES = {
  accept: caseAcceptMainChain,
  sealed: caseTerminateSealedRestart,
  stale: caseStaleSubmitRejected,
  offline: caseOfflineRetry,
  degraded: caseDegradedFiles,
  isolation: caseCrossRunIsolation,
};

async function main() {
  const requested = process.argv.slice(2).filter((argument) => !argument.startsWith('-'));
  const names = requested.length > 0 ? requested : Object.keys(CASES);
  for (const name of names) if (!(name in CASES)) throw new Error(`unknown e2e case: ${name}`);
  mkdirSync(artifactsRoot, { recursive: true });
  const startedAt = new Date();
  const report = { startedAt: startedAt.toISOString(), mode: 'development-entry', app: 'electron desktopDir (out/) + real loopback app-service + real Python runtime + fake model provider', cases: {} };
  let failed = 0;
  for (const name of names) {
    const setupState = setup(name);
    const state = setupState.state;
    const caseStart = Date.now();
    log(`CASE ${name} START`);
    let result;
    try {
      await CASES[name](state);
      result = { ok: true, ms: Date.now() - caseStart, evidence: state.evidence ?? null, pageErrors: state.app?.pageErrors ?? [], consoleErrors: state.app?.consoleErrors ?? [] };
      log(`CASE ${name} PASS (${result.ms}ms)`);
    } catch (error) {
      failed += 1;
      result = { ok: false, ms: Date.now() - caseStart, error: error.message, stack: error.stack };
      log(`CASE ${name} FAIL: ${error.message.split('\n')[0]}`);
      if (state.app) {
        try { result.body = (await flat(state.app)).slice(0, 2500); } catch { /* window may be gone */ }
        try { await state.app.screenshot(`${name}-failure`); } catch { /* ignore */ }
        result.pageErrors = state.app.pageErrors;
        result.consoleErrors = state.app.consoleErrors;
        result.httpErrors = state.app.httpErrors.filter((line) => !line.includes('/data/layout.json')).slice(0, 30);
      }
    } finally {
      if (state.app) {
        try { await state.app.close(); } catch { /* ignore */ }
        state.app = null;
      }
      if (state.provider) {
        try { await state.provider.stop(); } catch { /* ignore */ }
        state.provider = null;
      }
      await sleep(400);
      const leftovers = runtimePythonPids().filter((pid) => !BASELINE_PYTHON.has(pid));
      if (leftovers.length > 0) {
        for (const pid of leftovers) spawnSync('taskkill', ['/PID', String(pid), '/T', '/F'], { windowsHide: true });
        result.runtimeLeftoversKilled = leftovers;
      }
    }
    report.cases[name] = result;
    if (result.error) log(`CASE ${name} ERROR: ${result.error.split('\n').slice(0, 4).join(' / ')}`);
  }
  report.finishedAt = new Date().toISOString();
  report.passed = names.length - failed;
  report.failed = failed;
  const reportFile = join(artifactsRoot, `report-dev-${startedAt.toISOString().replace(/[-:.TZ]/g, '').slice(0, 14)}-${process.pid}.json`);
  writeFileSync(reportFile, JSON.stringify(report, null, 2), 'utf8');
  log(`REPORT ${reportFile}`);
  log(`SUMMARY total=${names.length} passed=${report.passed} failed=${failed}`);
  for (const name of names) log(`RESULT ${name}: ${report.cases[name]?.ok ? 'PASS' : 'FAIL'}`);
  process.exitCode = failed > 0 ? 1 : 0;
}

main().catch((error) => { log(`FATAL ${error.stack ?? error}`); process.exitCode = 1; });
