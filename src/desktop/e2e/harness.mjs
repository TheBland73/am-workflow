// Offline Electron E2E harness: real Electron window + real Node app service +
// real Python runtime + repository fake Anthropic endpoint. No UI mocks.
import { spawn, spawnSync } from 'node:child_process';
import { createServer } from 'node:net';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { _electron as electron } from 'playwright-core';

export const repoRoot = resolve(import.meta.dirname, '../../..');
export const desktopDir = resolve(import.meta.dirname, '..');
export const artifactsRoot = join(desktopDir, 'artifacts', 'e2e');

export function log(message) {
  process.stdout.write(`[e2e ${new Date().toISOString().slice(11, 19)}] ${message}\n`);
}

function freePort() {
  return new Promise((res, rej) => {
    const s = createServer();
    s.on('error', rej);
    s.listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => res(p)); });
  });
}

export function pythonExe() {
  if (process.env.SE_E2E_PYTHON) return process.env.SE_E2E_PYTHON;
  const candidate = join(repoRoot, '.venv', 'Scripts', 'python.exe');
  if (!existsSync(candidate)) throw new Error(`missing Python runtime for fixture: ${candidate}`);
  return candidate;
}

function waitUntil(predicate, timeoutMs, label, onTimeout) {
  const start = Date.now();
  return new Promise((resolvePromise, reject) => {
    const tick = () => {
      let value;
      try { value = predicate(); } catch { value = undefined; }
      if (value) { resolvePromise(value); return; }
      if (Date.now() - start > timeoutMs) {
        let extra = '';
        try { extra = onTimeout ? onTimeout() : ''; } catch (e) { extra = `(diagnostics failed: ${String(e)})`; }
        reject(new Error(`timeout waiting for ${label} after ${timeoutMs}ms\n${extra}`));
        return;
      }
      setTimeout(tick, 200);
    };
    tick();
  });
}

/** A temporary project copy with its own runs dir and a fixed offline model config. */
export function makeFixtures(caseName, port) {
  const stamp = `${new Date().toISOString().replace(/[-:.TZ]/g, '').slice(0, 14)}-${process.pid}`;
  const artifactDir = join(artifactsRoot, `${caseName}-${stamp}`);
  mkdirSync(artifactDir, { recursive: true });
  const base = mkdtempSync(join(tmpdir(), `se-e2e-${caseName}-`));
  const projectDir = join(base, 'project');
  const userDataDir = join(base, 'userdata');
  const outsideDir = join(base, 'outside');
  mkdirSync(projectDir, { recursive: true });
  mkdirSync(userDataDir, { recursive: true });
  mkdirSync(outsideDir, { recursive: true });
  writeFileSync(join(projectDir, 'se.toml'), [
    '# E2E fixture configuration: offline model endpoint + real runtime defaults.',
    '[model]',
    'provider = "anthropic"',
    `base_url = "http://127.0.0.1:${port}"`,
    'name = "fake-model-e2e"',
    'api_key_env = "ANTHROPIC_API_KEY"',
    'max_tokens = 16384',
    'request_timeout_s = 30',
    '',
    '[evaluation]',
    'author_revision_chunk_chars = 10000',
    '',
  ].join('\n'), 'utf8');
  writeFileSync(join(projectDir, 'README.md'), '# Offline E2E fixture project\n\nUsed by the desktop end-to-end suite only.\n', 'utf8');
  return { base, projectDir, userDataDir, outsideDir, runsDir: join(projectDir, 'runs'), artifactDir };
}

export class FakeProvider {
  constructor({ scenario = 'owner-decision', python = pythonExe(), cwd = repoRoot } = {}) {
    this.scenario = scenario; this.python = python; this.cwd = cwd; this.logs = []; this.requests = [];
  }
  async start() {
    this.port = await freePort();
    this.proc = spawn(this.python, ['-X', 'utf8', 'tools/fake_provider.py', '--port', String(this.port), '--scenario', this.scenario], {
      cwd: this.cwd, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'],
    });
    const text = () => this.logs.join('');
    this.proc.stdout.on('data', (d) => { this.logs.push(String(d)); });
    this.proc.stderr.on('data', (d) => { this.logs.push(String(d)); });
    await waitUntil(() => text().includes(`listening on http://127.0.0.1:${this.port}`), 20000, 'fake provider listening', () => text());
    return this.port;
  }
  async stop() {
    if (!this.proc || this.proc.exitCode !== null) return;
    this.proc.kill();
    await new Promise((r) => { const t = setTimeout(r, 3000); this.proc.once('exit', () => { clearTimeout(t); r(); }); });
  }
  output() { return this.logs.join(''); }
}

export function buildEnv({ port, python = null, providerEnabled = true, extra = {} }) {
  const env = {};
  for (const [key, value] of Object.entries(process.env)) {
    if (/^(SE_|ANTHROPIC_|DEEPSEEK_|OPENAI_|ELECTRON_)/i.test(key)) continue;
    if (value !== undefined) env[key] = value;
  }
  Object.assign(env, {
    SE_PROVIDER: providerEnabled ? '1' : '0',
    ANTHROPIC_BASE_URL: `http://127.0.0.1:${port}`,
    ANTHROPIC_API_KEY: 'e2e-test-key',
    ANTHROPIC_AUTH_TOKEN: '',
    SE_DESKTOP_SOFTWARE_RENDERING: '1',
  });
  if (python) env.SE_PYTHON = python;
  return Object.assign(env, extra);
}

export class DesktopApp {
  constructor({ fixture, mode = 'dev', exe = null, env, trace = true }) {
    this.fixture = fixture; this.mode = mode; this.exe = exe; this.baseEnv = env; this.trace = trace;
    this.pageErrors = []; this.consoleErrors = []; this.httpErrors = []; this.steps = [];
  }
  async launch({ userDataDir = this.fixture.userDataDir, runsDir = this.fixture.runsDir, envExtra = {} } = {}) {
    const env = {
      ...this.baseEnv,
      SE_DESKTOP_USER_DATA_DIR: userDataDir,
      SE_DESKTOP_RUNS_DIR: runsDir,
      ...envExtra,
    };
    const options = {
      cwd: this.mode === 'packaged' ? this.fixture.outsideDir : repoRoot,
      env,
      timeout: 90000,
      tracesDir: join(this.fixture.artifactDir, 'traces'),
    };
    if (this.mode === 'packaged') options.executablePath = this.exe;
    else {
      options.executablePath = join(desktopDir, 'node_modules', 'electron', 'dist', 'electron.exe');
      options.args = [desktopDir];
    }
    this.app = await electron.launch(options);
    this.app.process().on('exit', (code, signal) => { this.exitInfo = { code, signal }; });
    this.page = await this.app.firstWindow({ timeout: 90000 });
    this.page.on('pageerror', (error) => { this.pageErrors.push(String(error)); });
    this.page.on('console', (message) => { if (message.type() === 'error') this.consoleErrors.push(message.text()); });
    this.page.on('response', (response) => { if (response.status() >= 400) this.httpErrors.push(`${response.status()} ${response.url()}`); });
    if (this.trace) {
      await this.app.context().tracing.start({ screenshots: true, snapshots: true, sources: false });
      this.tracing = true;
    }
    await this.page.waitForLoadState('domcontentloaded');
    await this.page.locator('[data-testid="app"]').waitFor({ timeout: 60000 });
    await this.page.waitForTimeout(600);
    return this.page;
  }
  async screenshot(name) {
    const path = join(this.fixture.artifactDir, `${name}.png`);
    await this.page.screenshot({ path, fullPage: false });
    return path;
  }
  body() { return this.page.locator('body').innerText(); }
  async stopTracing() {
    if (!this.tracing) return;
    this.tracing = false;
    try { await this.app.context().tracing.stop({ path: join(this.fixture.artifactDir, 'trace.zip') }); } catch { /* app closed */ }
  }
  async close() {
    await this.stopTracing();
    if (this.app) {
      try { await Promise.race([this.app.close(), new Promise((_, rej) => setTimeout(() => rej(new Error('app.close timeout')), 15000))]); } catch {
        const pid = this.app.process().pid;
        if (pid) spawnSync('taskkill', ['/PID', String(pid), '/T', '/F'], { windowsHide: true });
      }
      this.app = null;
    }
  }
}

/** Poll the visible page until `predicate(text)` is true; returns the visible text. */
export async function waitForText(page, predicate, timeoutMs, label) {
  let last = '';
  const start = Date.now();
  for (;;) {
    last = await page.locator('body').innerText();
    if (predicate(last)) return last;
    if (Date.now() - start > timeoutMs) {
      throw new Error(`timeout waiting for visible text: ${label} (${timeoutMs}ms)\n--- visible text ---\n${last.slice(0, 4000)}`);
    }
    await page.waitForTimeout(250);
  }
}

export async function clickButton(page, name, { exact = true, timeout = 15000 } = {}) {
  const button = page.getByRole('button', { name, exact }).first();
  await button.waitFor({ state: 'visible', timeout });
  await button.click();
}

export function listRuns(runsDir) {
  if (!existsSync(runsDir)) return [];
  return readdirSync(runsDir).filter((name) => existsSync(join(runsDir, name, 'manifest.json')) || existsSync(join(runsDir, name, 'state.json')));
}

export function readJson(path) {
  return JSON.parse(readFileSync(path, 'utf8'));
}

export function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }
