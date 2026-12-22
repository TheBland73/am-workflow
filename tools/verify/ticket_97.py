#!/usr/bin/env python3
"""Independent #97 acceptance verifier.

Runs the real Electron settings smoke, inspects its report and runtime files,
and executes an independent public-boundary probe against the TypeScript
services (settings store, environment probes, capability refresh, diagnostics,
and authenticated app-service HTTP). No implementation file is written here.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")
os.environ["NO_COLOR"] = "1"
os.environ["PYTHONUTF8"] = "1"

REPO = Path(__file__).resolve().parents[2]
DESKTOP = REPO / "src" / "desktop"
SMOKE = DESKTOP / "scripts" / "settings-smoke.mjs"
REPORT = DESKTOP / "artifacts" / "settings-smoke-report.json"
EVIDENCE = DESKTOP / "artifacts" / "ticket-97-verify.txt"
STARTED = time.monotonic()

PROBE_JS = r"""
import { createHash, randomBytes } from 'node:crypto';
import * as fs from 'node:fs';
import * as fsp from 'node:fs/promises';
import { registerHooks } from 'node:module';
import { tmpdir } from 'node:os';
import { join, resolve, dirname } from 'node:path';
import { pathToFileURL } from 'node:url';

const [repo, scratch] = process.argv.slice(2);
if (!repo || !scratch) throw new Error('arguments missing');
// Some shared TS contracts use extensionless relative imports; Node's native
// type stripping needs the explicit .ts suffix. Resolve those in-memory only.
registerHooks({
  resolve(specifier, context, nextResolve) {
    if ((specifier.startsWith('./') || specifier.startsWith('../')) && context.parentURL?.startsWith('file:')) {
      for (const suffix of ['', '.ts', '.tsx', '.js', '.mjs']) {
        try { return nextResolve(specifier + suffix, context); } catch { /* try next suffix */ }
      }
    }
    return nextResolve(specifier, context);
  },
});
const load = (rel) => import(pathToFileURL(join(repo, rel)).href);
const { createSettingsStore, settingsFilePath, SettingsValidationError } = await load('src/ui/server/settings-store.ts');
const { createEnvironmentService, createSystemEnvironmentProbes } = await load('src/ui/server/environment-service.ts');
const { createErrorLog, sanitizeText, createDiagnosticsExporter } = await load('src/ui/server/diagnostics.ts');
const { createAppService } = await load('src/ui/server/app-service.ts');
const { DEFAULT_APP_SETTINGS } = await load('src/shared/settings-contract.ts');

class VerifyError extends Error { constructor(tag) { super(tag); this.name = 'VerifyError'; } }
const need = (condition, tag) => { if (!condition) throw new VerifyError(tag); };
const checks = [];
async function check(name, fn) {
  try {
    const detail = await fn();
    checks.push({ name, pass: true, detail: typeof detail === 'string' ? detail : 'ok' });
  } catch (error) {
    const detail = error instanceof VerifyError ? error.message : `probe_error:${error?.name ?? 'unknown'}${typeof error?.code === 'string' ? ':' + error.code : ''}`;
    checks.push({ name, pass: false, detail });
  }
}
const freshDir = (label) => { const dir = join(scratch, label); fs.mkdirSync(dir, { recursive: true }); return dir; };
const valid = (over = {}) => ({ schemaVersion: 1, theme: 'dark', uiScale: '120', reduceMotion: 'reduce', ...over });
const bytes = (file) => fs.readFileSync(file);
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const sortedFiles = (dir) => fs.readdirSync(dir).sort();
const failure = () => ({ status: 'fail', summary: 'fixture unavailable', detail: 'fixture', version: null, location: null, hint: null });
const okProbe = (id) => async () => ({ status: 'ready', summary: `ready ${id}`, detail: `detail ${id}`, version: 'fixture-1', location: null });
const allIds = ['os-architecture', 'python-runtime', 'project-access', 'loopback-port', 'git', 'uv', 'model-credential'];

// ---- Settings: preview persistence is represented by absence of writes until save. ----
await check('settings.defaults_do_not_create_file', async () => {
  const dir = freshDir('settings-defaults'); const file = settingsFilePath(dir);
  need(file === join(resolve(dir), 'settings.json'), 'storage-location');
  const store = createSettingsStore(file); const snap = await store.load();
  need(snap.status === 'defaults' && snap.warning === null, 'defaults-status');
  need(same(snap.settings, DEFAULT_APP_SETTINGS), 'defaults-values');
  need(!fs.existsSync(file) && sortedFiles(dir).length === 0, 'load-must-not-write');
  return 'absent file -> default schema, zero writes';
});

await check('settings.preview_is_in_memory_and_save_persists', async () => {
  const dir = freshDir('settings-save'); const file = settingsFilePath(dir);
  const first = createSettingsStore(file); await first.load();
  const preview = valid({ theme: 'light', uiScale: '110', reduceMotion: 'allow' });
  need(!fs.existsSync(file), 'preview-before-save');
  const saved = await first.save(preview);
  need(saved.status === 'saved' && saved.warning === null && same(saved.settings, preview), 'saved-snapshot');
  need(fs.existsSync(file), 'file-created-on-save');
  const raw = fs.readFileSync(file, 'utf8'); const parsed = JSON.parse(raw);
  need(same(parsed, preview) && Object.keys(parsed).length === 4, 'exact-file-schema');
  need(raw.endsWith('\n'), 'file-newline');
  const restarted = createSettingsStore(file); const loaded = await restarted.load();
  need(loaded.status === 'saved' && loaded.warning === null && same(loaded.settings, preview), 'restart-reload');
  need(sortedFiles(dir).length === 1 && sortedFiles(dir)[0] === 'settings.json', 'no-temp-leftovers');
  return 'save -> exact persisted fields -> brand-new store reloads same settings';
});

await check('settings.concurrent_saves_are_serialized_and_last_wins', async () => {
  const dir = freshDir('settings-queue'); const file = settingsFilePath(dir); const store = createSettingsStore(file);
  const values = [
    valid({ theme: 'light', uiScale: '90', reduceMotion: 'allow' }),
    valid({ theme: 'dark', uiScale: '100', reduceMotion: 'reduce' }),
    valid({ theme: 'system', uiScale: '110', reduceMotion: 'system' }),
    valid({ theme: 'dark', uiScale: '120', reduceMotion: 'allow' }),
    valid({ theme: 'light', uiScale: '120', reduceMotion: 'reduce' }),
  ];
  const results = await Promise.all(values.map((value) => store.save(value)));
  need(results.every((snap) => snap.status === 'saved'), 'all-saved');
  need(same(JSON.parse(fs.readFileSync(file, 'utf8')), values.at(-1)), 'last-invocation-wins-on-disk');
  need(same(store.snapshot().settings, values.at(-1)), 'last-invocation-wins-snapshot');
  const again = createSettingsStore(file); need(same((await again.load()).settings, values.at(-1)), 'reload-last');
  need(sortedFiles(dir).length === 1, 'no-temp-leftovers');
  return '5 overlapping saves -> complete file equal to final invocation';
});

await check('settings.invalid_inputs_rejected_without_modifying_saved_file', async () => {
  const dir = freshDir('settings-invalid'); const file = settingsFilePath(dir); const store = createSettingsStore(file);
  const baseline = valid({ theme: 'system', uiScale: '90', reduceMotion: 'allow' });
  await store.save(baseline); const before = bytes(file);
  const bad = [
    valid({ theme: 'auto' }), valid({ uiScale: '150' }), valid({ uiScale: '130' }), valid({ uiScale: 120 }),
    valid({ reduceMotion: 'none' }), valid({ schemaVersion: 2 }), valid({ schemaVersion: '1' }),
    valid({ apiKey: 'should-not-persist' }), valid({ unknownField: true }),
    { schemaVersion: 1, theme: 'dark', uiScale: '120' }, null, [], 'dark', 7,
    JSON.parse('{"schemaVersion":1,"theme":"dark","uiScale":"120","reduceMotion":"reduce","__proto__":{"polluted":true}}'),
    { ...baseline, nested: { token: 'no' } },
  ];
  let rejected = 0;
  for (const input of bad) {
    let caught = null;
    try { await store.save(input); } catch (error) { caught = error; }
    need(caught instanceof SettingsValidationError, `reject-${rejected}`);
    need(!same(store.snapshot().settings, input) || typeof input !== 'object', 'no-invalid-snapshot');
    need(same(bytes(file), before), `file-unchanged-${rejected}`);
    rejected += 1;
  }
  need(same((await createSettingsStore(file).load()).settings, baseline), 'reload-original');
  need(({}).polluted === undefined, 'no-prototype-pollution');
  need(sortedFiles(dir).length === 1, 'no-temp-leftovers');
  return `${rejected} malformed/out-of-range/unknown-field inputs rejected; saved bytes unchanged`;
});

await check('settings.corrupt_file_is_preserved_until_explicit_overwrite', async () => {
  for (const [index, text] of ['{not json', JSON.stringify(valid({ surprise: 'private' })), '[]', ''].entries()) {
    const dir = freshDir(`settings-corrupt-${index}`); const file = settingsFilePath(dir); fs.writeFileSync(file, text, 'utf8');
    const store = createSettingsStore(file); const snap = await store.load();
    need(snap.status === 'corrupt' && snap.warning && snap.warning.length > 0, `corrupt-status-${index}`);
    need(same(snap.settings, DEFAULT_APP_SETTINGS), `corrupt-defaults-${index}`);
    need(fs.readFileSync(file, 'utf8') === text, `corrupt-source-preserved-${index}`);
    const chosen = valid({ theme: 'light', uiScale: '90', reduceMotion: 'allow' });
    const saved = await store.save(chosen);
    need(saved.status === 'saved' && same(saved.settings, chosen), `explicit-overwrite-${index}`);
    need(same((await createSettingsStore(file).load()).settings, chosen), `reload-after-overwrite-${index}`);
    need(sortedFiles(dir).length === 1, `no-temp-leftovers-${index}`);
  }
  return 'invalid JSON / unknown field / non-object / empty -> explicit defaults, untouched source, explicit overwrite succeeds';
});

await check('settings.failed_write_leaves_no_temp_or_partial_target', async () => {
  const dir = freshDir('settings-write-failure'); const file = settingsFilePath(dir);
  fs.mkdirSync(file); // rename over a non-empty directory must fail
  fs.writeFileSync(join(file, 'sentinel'), 'keep');
  const store = createSettingsStore(file);
  let rejected = false;
  try { await store.save(valid()); } catch { rejected = true; }
  need(rejected, 'write-failure-rejected');
  need(fs.statSync(file).isDirectory() && fs.readFileSync(join(file, 'sentinel'), 'utf8') === 'keep', 'existing-target-untouched');
  need(sortedFiles(dir).length === 1 && sortedFiles(dir)[0] === 'settings.json', 'temporary-file-cleaned');
  return 'rename failure rejects; existing target intact; no .tmp remains';
});

await check('settings.null_storage_is_memory_only', async () => {
  const dir = freshDir('settings-no-host'); const before = sortedFiles(dir);
  const store = createSettingsStore(null); const snap = await store.load();
  const saved = await store.save(valid({ theme: 'light', uiScale: '100', reduceMotion: 'allow' }));
  need(snap.status === 'defaults' && saved.status === 'defaults' && typeof saved.warning === 'string', 'memory-status');
  need(sortedFiles(dir).join('|') === before.join('|'), 'no-file-created');
  return 'null host path -> session-only status/defaults warning, zero file writes';
});

// ---- Real environment probes and input normalization. ----
let actualModelVariable = null;
await check('env.real_project_root_and_probes', async () => {
  const rootText = fs.readFileSync(join(repo, 'se.toml'), 'utf8');
  let inModel = false;
  for (const raw of rootText.split(/\r?\n/)) {
    const line = raw.trim();
    if (/^\[[^\]]+\]$/.test(line)) { inModel = line === '[model]'; continue; }
    if (inModel) { const m = /^api_key_env\s*=\s*["']([A-Za-z_][A-Za-z0-9_]*)["']/.exec(line); if (m) { actualModelVariable = m[1]; break; } }
  }
  need(actualModelVariable !== null, 'root-se-toml-model-variable');
  const tracked = ['se.toml', 'pyproject.toml', 'uv.lock'].map((name) => join(repo, name));
  const digest = () => tracked.map((p) => createHash('sha256').update(fs.readFileSync(p)).digest('hex'));
  const before = digest();
  const service = createEnvironmentService({ projectRoot: repo, env: process.env, timeoutMs: 9000 });
  const initial = service.startCheck();
  need(initial.state === 'checking' && initial.readiness === 'checking' && initial.checks.length === 0, 'fresh-service-no-stale-result');
  const snap = await service.whenIdle();
  need(same(digest(), before), 'probe-must-not-modify-project-config');
  need(snap.state === 'checked' && snap !== initial, 'checked-snapshot');
  need(same(snap.checks.map((c) => c.id), allIds), 'ordered-seven-probes');
  for (const c of snap.checks) {
    need(Number.isFinite(Date.parse(c.checkedAt)), `checkedAt-${c.id}`);
    need(Number.isFinite(Date.parse(snap.startedAt)) && Number.isFinite(Date.parse(snap.checkedAt)), 'snapshot-times');
    need(typeof snap.durationMs === 'number' && snap.durationMs >= 0, 'duration-number');
  }
  const byId = Object.fromEntries(snap.checks.map((c) => [c.id, c]));
  need(byId['os-architecture'].status === 'ready', 'os-ready');
  need(byId['python-runtime'].status === 'ready' && /Python/.test(byId['python-runtime'].summary) && /se /.test(byId['python-runtime'].summary), 'real-python-layer-ready');
  need(resolve(byId['python-runtime'].location) === resolve(repo, '.venv', 'Scripts', 'python.exe'), 'real-venv-path');
  need(byId['project-access'].status === 'ready' && byId['project-access'].detail === resolve(repo) && byId['project-access'].location === resolve(repo), 'real-project-details');
  need(byId['loopback-port'].status === 'ready' && /^127\.0\.0\.1:\d+$/.test(byId['loopback-port'].location), 'loopback-ready-location');
  need(byId.git.status === 'ready' && /git version/i.test(byId.git.summary), 'real-git-ready');
  need(byId.uv.status === 'ready' && /\buv\b/i.test(byId.uv.summary), 'real-uv-ready');
  const actualSecret = process.env[actualModelVariable];
  const providerOn = ['1', 'true', 'yes', 'on'].includes((process.env.SE_PROVIDER ?? '').trim().toLowerCase());
  const expected = actualSecret !== undefined && actualSecret.trim() !== '' ? 'ready' : providerOn ? 'fail' : 'warning';
  const cred = byId['model-credential'];
  need(cred.status === expected && cred.required === providerOn, 'credential-state-follows-real-env');
  need(cred.summary.includes(actualModelVariable) && !cred.summary.includes('已配置（') === (expected !== 'ready'), 'credential-summary-name-only');
  if (expected === 'ready') need(!JSON.stringify(snap).includes(actualSecret), 'real-secret-not-in-snapshot');
  need(snap.readiness === (expected === 'fail' ? 'blocked' : 'ready'), 'real-overall-readiness');
  return 'project root D:\\Project\\SE; 7 genuine results; required tools ready; model status follows real env without value';
});

await check('env.model_credential_normalization_and_no_secret_echo', async () => {
  const clone = () => { const e = { ...process.env }; delete e[actualModelVariable]; delete e.SE_PROVIDER; return e; };
  const probesFor = (env) => createSystemEnvironmentProbes({ projectRoot: repo, env, timeoutMs: 6000 });
  const canary = `sk-verify-${randomBytes(24).toString('hex')}`;
  let cases = 0;
  for (const raw of ['1', 'true', 'TRUE', ' TrUe ', 'yes', '\tYeS\n', 'on', ' ON ']) {
    const off = clone(); delete off[actualModelVariable]; off.SE_PROVIDER = raw;
    const absent = await probesFor(off)['model-credential']();
    need(absent.required === true && absent.status === 'fail', `truthy-missing-${cases}`);
    const on = clone(); on.SE_PROVIDER = raw; on[actualModelVariable] = canary;
    const present = await probesFor(on)['model-credential']();
    need(present.required === true && present.status === 'ready', `truthy-present-${cases}`);
    need(!JSON.stringify(present).includes(canary), `secret-not-echoed-${cases}`);
    need(present.summary.includes(actualModelVariable) && present.detail.includes('隐藏'), 'name-only-ready-summary');
    cases += 1;
  }
  for (const raw of [undefined, '', '   ', '0', 'false', 'off', 'no', 'truthy', '1 0', 'true,false', 'onn']) {
    const env = clone(); if (raw !== undefined) env.SE_PROVIDER = raw;
    const absent = await probesFor(env)['model-credential']();
    need(absent.required === false && absent.status === 'warning', `falsy-missing-${cases}`);
    const presentEnv = { ...env, [actualModelVariable]: canary };
    const present = await probesFor(presentEnv)['model-credential']();
    need(present.required === false && present.status === 'ready' && !JSON.stringify(present).includes(canary), `falsy-present-${cases}`);
    cases += 1;
  }
  for (const blank of ['', '   ', '\t\r\n']) {
    const env = { ...clone(), SE_PROVIDER: 'true', [actualModelVariable]: blank };
    const result = await probesFor(env)['model-credential']();
    need(result.required === true && result.status === 'fail', `blank-secret-is-missing-${cases}`); cases += 1;
  }
  need(!canary.includes('PL-um'), 'canary-independent');
  return `${cases} provider/secret matrix cases: only trimmed case-insensitive 1/true/yes/on enable requirement; blank = missing; canary never in output`;
});

await check('env.missing_tools_block_required_and_warn_optional', async () => {
  // Outside the repo ancestor chain: nearest-project-.venv discovery must not climb into the real checkout.
  const emptyProject = fs.mkdtempSync(join(tmpdir(), 'ticket97-empty-project-'));
  const emptyBin = fs.mkdtempSync(join(tmpdir(), 'ticket97-empty-bin-'));
  const minimal = { SystemRoot: process.env.SystemRoot ?? 'C:\\Windows', WINDIR: process.env.WINDIR ?? 'C:\\Windows', TEMP: scratch, TMP: scratch, PATH: emptyBin };
  try {
    const service = createEnvironmentService({ projectRoot: emptyProject, env: minimal, timeoutMs: 2500 });
    service.startCheck(); const snap = await service.whenIdle(); const byId = Object.fromEntries(snap.checks.map((c) => [c.id, c]));
    need(snap.state === 'checked' && snap.readiness === 'blocked', 'missing-python-blocks');
    need(byId['python-runtime'].status === 'fail' && byId['python-runtime'].required === true, 'python-required-fail');
    need(byId.git.status === 'warning' && byId.git.required === false, 'git-optional-warning');
    need(byId.uv.status === 'warning' && byId.uv.required === false, 'uv-optional-warning');
    need(byId['model-credential'].status === 'unknown', 'missing-se-toml-unknown');
    need(byId['project-access'].status === 'ready' && byId['loopback-port'].status === 'ready', 'independent-checks-still-run');
    need(!service.capabilities().find((c) => c.id === 'run:start').active, 'blocked-disables-start');
    need(sortedFiles(emptyProject).length === 0 && sortedFiles(emptyBin).length === 0, 'probes-write-nothing');
    return 'outside-repo empty project + tool-less PATH: required Python fail blocks; optional git/uv warn; credential unknown';
  } finally {
    fs.rmSync(emptyProject, { recursive: true, force: true }); fs.rmSync(emptyBin, { recursive: true, force: true });
  }
});

// ---- Capability gating, single-flight refresh, timeout, and real HTTP surface. ----
await check('capabilities.start_only_after_ready_and_refresh_is_single_flight', async () => {
  let clock = 1790000000000; let calls = 0; let gates = [];
  const probes = Object.fromEntries(allIds.map((id) => [id, () => { calls += 1; return new Promise((res) => gates.push((outcome) => res(outcome ?? { status: 'ready', summary: `ready ${id}`, detail: id }))); }]));
  const extra = () => [
    { id: 'run:start', label: 'fixture start', active: true, detail: 'host fixture startup capability' },
    { id: 'fixture:extra', label: 'fixture extra', active: true, detail: 'host extra preserved' },
  ];
  const svc = createEnvironmentService({ projectRoot: repo, env: {}, now: () => clock, probes, timeoutMs: 5000, hostCapabilities: extra });
  const caps = () => Object.fromEntries(svc.capabilities().map((c) => [c.id, c]));
  need(svc.snapshot().state === 'unchecked', 'initial-unchecked');
  let c = caps();
  need(c['run:start'].active === false && c['fixture:extra'].active === true, 'unchecked-does-not-inherit-host-true');
  for (const id of ['run:read', 'settings:read', 'environment:probe', 'diagnostics:export']) need(c[id].active === true, `base-active-${id}`);
  need(c['library:read'].active === false, 'unbuilt-library-inactive');
  clock += 10; const checking = svc.startCheck();
  need(calls === 7 && checking.state === 'checking' && checking.readiness === 'checking' && checking.checks.length === 0, 'immediate-checking-clears-old');
  need(svc.startCheck() === checking && calls === 7, 'second-start-while-running-coalesced');
  need(caps()['run:start'].active === false, 'checking-has-no-start-capability');
  gates.splice(0).forEach((release) => release());
  const first = await svc.whenIdle();
  need(first.state === 'checked' && first.readiness === 'ready' && first.checks.length === 7, 'first-ready');
  need(caps()['run:start'].active === true && caps()['fixture:extra'].active === true, 'ready-enables-host-backed-start');
  need(Date.parse(first.checkedAt) === clock, 'first-clock');
  clock += 100; calls = 0; const secondStart = svc.startCheck();
  need(calls === 7 && secondStart.state === 'checking' && caps()['run:start'].active === false, 'refresh-revokes-stale-ready');
  need(svc.snapshot().checks.length === 0 && svc.snapshot().readiness === 'checking', 'old-results-not-shown-during-refresh');
  gates.splice(0).forEach((release, i) => release(i === 2 ? { status: 'unknown', summary: 'fixture unknown', detail: 'fixture' } : undefined));
  const second = await svc.whenIdle();
  need(second !== first && second.readiness === 'unknown' && Date.parse(second.checkedAt) === clock, 'refresh-new-unknown-snapshot');
  need(caps()['run:start'].active === false, 'unknown-readiness-keeps-start-off');
  clock += 100; calls = 0; svc.startCheck();
  need(calls === 7 && gates.length === 7, 'third-refresh-really-executes');
  gates.splice(0).forEach((release) => release());
  const third = await svc.whenIdle();
  need(third.readiness === 'ready' && Date.parse(third.checkedAt) === clock && caps()['run:start'].active === true, 'recovery-after-new-success');
  // A host that never advertises run:start cannot get it from a ready probe set alone.
  const noHost = createEnvironmentService({ projectRoot: repo, env: {}, probes: Object.fromEntries(allIds.map((id) => [id, okProbe(id)])), timeoutMs: 5000 });
  noHost.startCheck(); const readyNoHost = await noHost.whenIdle();
  need(readyNoHost.readiness === 'ready' && noHost.capabilities().find((x) => x.id === 'run:start').active === false, 'ready-alone-does-not-enable-start');
  // Overridden non-ready outcome object must remain inert until the run resolves.
  let finishFailure; const failureSvc = createEnvironmentService({ projectRoot: repo, env: {}, timeoutMs: 5000, probes: { ...Object.fromEntries(allIds.map((id) => [id, okProbe(id)])), uv: () => new Promise((res) => { finishFailure = res; }) } });
  failureSvc.startCheck(); finishFailure(failure()); const withOptionalFailure = await failureSvc.whenIdle();
  need(withOptionalFailure.readiness === 'ready' && withOptionalFailure.checks.find((x) => x.id === 'uv').status === 'fail', 'outcome-recorded-not-thrown');
  return 'unchecked/checking/unknown never expose start; ready+host exposes; second check coalesced; 3 refreshes really run and update clock';
});

await check('env.probe_timeout_becomes_unknown_and_stays_bounded', async () => {
  const probes = { ...Object.fromEntries(allIds.map((id) => [id, okProbe(id)])), 'loopback-port': () => new Promise(() => {}) };
  const svc = createEnvironmentService({ projectRoot: repo, env: {}, probes, timeoutMs: 40 });
  const started = Date.now(); svc.startCheck(); const snap = await svc.whenIdle(); const elapsed = Date.now() - started;
  need(snap.state === 'checked' && snap.readiness === 'unknown', 'required-timeout-makes-unknown');
  const timed = snap.checks.find((c) => c.id === 'loopback-port');
  need(timed.status === 'unknown' && timed.summary.includes('超时') && timed.checkedAt, 'timeout-check-description');
  need(elapsed >= 25 && elapsed < 2000, 'timeout-bounded');
  need(svc.capabilities().find((x) => x.id === 'run:start').active === false, 'timeout-disables-start');
  return `hanging required probe -> unknown after ${elapsed} ms; overall readiness unknown`;
});

await check('api.authenticated_about_runtime_capabilities_and_diagnostics', async () => {
  let hold = false; let releases = []; let calls = 0;
  const probes = Object.fromEntries(allIds.map((id) => [id, () => { calls += 1; if (!hold) return Promise.resolve({ status: 'ready', summary: `ready ${id}`, detail: id }); return new Promise((res) => releases.push(() => res({ status: 'ready', summary: `ready ${id}`, detail: id }))); }]));
  const envSvc = createEnvironmentService({ projectRoot: repo, env: {}, probes, timeoutMs: 5000, hostCapabilities: () => [{ id: 'run:start', label: 'fixture start', active: true, detail: 'fixture' }] });
  envSvc.startCheck(); await envSvc.whenIdle(); hold = true;
  const dir = freshDir('api-service'); const userDir = join(dir, 'user-data'); const assetsDir = join(repo, 'src', 'ui', 'dist');
  const runtimeInfo = { electron: '97.8.7-fixture', chromium: '156.0.0.0-fixture', node: process.versions.node, buildChannel: 'verify-fixture' };
  const app = createAppService({ appInfo: { name: 'SE', version: '97.0.0-verify', platform: 'win32' }, runsDir: join(dir, 'runs'), assetsDir, secureCookies: false, userDataDir: userDir, projectRoot: repo, runtimeInfo, environmentService: envSvc });
  let addr = null;
  try {
    addr = await app.start();
    const unauth = await fetch(`${addr.origin}/api/about`); need(unauth.status === 401, 'api-requires-session');
    const boot = await fetch(addr.bootstrapUrl, { redirect: 'manual' }); need(boot.status === 303, 'bootstrap-redirect');
    const setCookie = boot.headers.get('set-cookie') ?? '';
    need(/HttpOnly/i.test(setCookie) && /SameSite=Strict/i.test(setCookie) && /Path=\//.test(setCookie), 'bootstrap-cookie-flags');
    const cookie = setCookie.split(';')[0];
    const get = async (path) => { const r = await fetch(`${addr.origin}${path}`, { headers: { cookie } }); need(r.status === 200, `get-status-${path}`); const body = await r.json(); need(body.ok === true, `get-envelope-${path}`); return body.data; };
    const about = await get('/api/about');
    need(about.name === 'SE' && about.version === '97.0.0-verify' && about.platform === 'win32' && about.buildChannel === 'verify-fixture', 'about-real-fields');
    need(same(about.runtime, { electron: runtimeInfo.electron, chromium: runtimeInfo.chromium, node: runtimeInfo.node }), 'about-runtime-supplied-by-host');
    need(about.dataDir === resolve(userDir) && about.logDir === join(resolve(userDir), 'logs'), 'about-real-dirs');
    let caps = await get('/api/capabilities'); let startCap = caps.items.find((x) => x.id === 'run:start');
    need(startCap && startCap.active === true, 'api-start-active-when-ready');
    const beforeCalls = calls;
    const post = await fetch(`${addr.origin}/api/environment/check`, { method: 'POST', headers: { cookie, origin: addr.origin, 'content-type': 'application/json' }, body: '{}' });
    need(post.status === 202, 'check-post-accepted'); const postBody = await post.json();
    need(postBody.ok === true && postBody.data.state === 'checking' && calls === beforeCalls + 7, 'post-invokes-real-refresh');
    caps = await get('/api/capabilities'); startCap = caps.items.find((x) => x.id === 'run:start');
    need(startCap && startCap.active === false, 'api-disables-start-while-refreshing');
    const mid = await get('/api/environment'); need(mid.state === 'checking' && mid.readiness === 'checking' && mid.checks.length === 0, 'api-shows-checking-not-old-result');
    need(releases.length === 7, 'seven-gated-probes'); releases.splice(0).forEach((release) => release());
    await envSvc.whenIdle();
    caps = await get('/api/capabilities'); startCap = caps.items.find((x) => x.id === 'run:start');
    need(startCap && startCap.active === true, 'api-reflects-refreshed-ready');
    const after = await get('/api/environment'); need(after.state === 'checked' && after.readiness === 'ready' && after.checks.length === 7, 'api-shows-refreshed-snapshot');
    const diag = await get('/api/diagnostics');
    need(same(Object.keys(diag), ['schemaVersion', 'generatedAt', 'about', 'environment', 'capabilities', 'recentErrors']), 'diag-exact-top-level');
    need(diag.about.version === '97.0.0-verify', 'diag-about-version');
    need(diag.capabilities.find((x) => x.id === 'run:start').active === true && diag.environment.readiness === 'ready', 'diag-reflects-live-capabilities');
    const settings = await get('/api/settings'); need(settings.status === 'defaults' && same(settings.settings, DEFAULT_APP_SETTINGS), 'api-settings-defaults');
    return 'cookie-protected HTTP /api/about + /api/settings + /api/diagnostics; real POST refresh flips run:start true->false->true';
  } finally {
    if (addr) await app.close();
  }
});

// ---- Diagnostics allow-list, bounded buffers, and sanitizer canaries (never printed). ----
await check('diagnostics.allowlist_bounds_and_sensitive_canaries_removed', async () => {
  const canaryKey = `sk-verify-${randomBytes(20).toString('hex')}`;
  const canaryGithub = `ghp_${'Q'.repeat(36)}`;
  const canaryJwt = `eyJ${'a'.repeat(14)}.${'b'.repeat(14)}.${'c'.repeat(14)}`;
  const canaryAws = `AKIA${'Z'.repeat(16)}`;
  const canaryBearer = `Bearer ${'verifyBearerPayload'}12345`;
  const canaryPassword = 'password=verifyPasswordSentinel';
  const canaryEnv = `CUSTOM_ENV_SENTINEL=${randomBytes(10).toString('hex')}`;
  const canaryJson = '{"CUSTOM_JSON_SENTINEL":"verifyJsonSentinel"}';
  const canaryUrl = 'https://verify-user-sentinel:verify-pass-sentinel@example.invalid/private';
  const canaries = [canaryKey, canaryGithub, canaryJwt, canaryAws, canaryBearer, 'verifyBearerPayload12345', 'verifyPasswordSentinel', randomBytes(0).toString(), canaryEnv.split('=')[1], canaryJson.split(':')[1].replaceAll('"', ''), canaryUrl, 'verify-pass-sentinel'];
  const omitted = 'OMITTED_PRIVATE_' + randomBytes(10).toString('hex');
  const home = 'C:\\Users\\verify-home-sentinel';
  const otherUserPath = 'C:\\Users\\other-user-sentinel\\private';
  const now = Date.parse('2026-12-22T12:00:00.000Z');
  const nasty = [canaryKey, canaryGithub, canaryJwt, canaryAws, canaryBearer, canaryPassword, canaryEnv, canaryJson, canaryUrl, `${home}\\private`, otherUserPath].join(' | ');
  need(nasty.length < 495, 'fixture-fits-before-truncation');
  const log = createErrorLog({ limit: 20, now: () => now });
  for (let i = 0; i < 5; i += 1) log.record(`old-${i}`, `old error ${i}`);
  for (let i = 0; i < 20; i += 1) log.record(`scope-${i}`, `normal error ${i}`);
  log.record(`scope-${canaryKey}`, nasty);
  need(log.entries().length === 20, 'error-ring-bound');
  need(!log.entries().some((e) => e.message.startsWith('old error')), 'error-ring-keeps-latest');
  const fakeCheck = { id: 'python-runtime', label: `Python ${canaryKey}`, group: 'required', required: true, status: 'ready', summary: `ready ${canaryGithub}`, detail: `${nasty} extra`, version: canaryAws, location: otherUserPath, hint: canaryEnv, checkedAt: '2026-12-22T12:00:00.000Z', secret: omitted };
  const fakeSnapshot = { state: 'checked', readiness: 'ready', checkedAt: '2026-12-22T12:00:00.000Z', startedAt: '2026-12-22T12:00:00.000Z', durationMs: 12.5, checks: [fakeCheck], secret: omitted };
  const fakeAbout = { name: 'SE', version: '97.0.0', platform: 'win32', buildChannel: 'verify-fixture', runtime: { electron: '97.8.7', chromium: '156.0.0.0', node: '24.0.0' }, dataDir: `${home}\\AppData\\Roaming\\SE`, logDir: `${otherUserPath}\\logs`, environment: { secret: omitted } };
  const manyCaps = Array.from({ length: 55 }, (_, i) => ({ id: i === 0 ? `cap-${canaryBearer}` : `cap:${i}`, label: `cap label ${i} ${i === 1 ? canaryPassword : ''}`, active: i % 2 === 0, detail: `detail ${i} ${i === 2 ? `${home}\\detail ${canaryUrl}` : ''}`, secret: omitted }));
  const exporter = createDiagnosticsExporter({ about: () => fakeAbout, environment: () => fakeSnapshot, capabilities: () => manyCaps, errors: log, homeDir: home, now: () => now });
  const bundle = exporter.exportBundle();
  const encoded = JSON.stringify(bundle);
  need(same(Object.keys(bundle), ['schemaVersion', 'generatedAt', 'about', 'environment', 'capabilities', 'recentErrors']), 'top-level-exact-allowlist');
  need(bundle.schemaVersion === 1 && bundle.generatedAt === new Date(now).toISOString(), 'schema-and-generatedAt');
  need(same(Object.keys(bundle.about), ['name', 'version', 'platform', 'buildChannel', 'runtime', 'dataDir', 'logDir']), 'about-exact-allowlist');
  need(same(Object.keys(bundle.about.runtime), ['electron', 'chromium', 'node']), 'runtime-exact-allowlist');
  need(bundle.about.name === 'SE' && bundle.about.version === '97.0.0' && bundle.about.buildChannel === 'verify-fixture', 'about-real-values-preserved');
  need(bundle.about.dataDir === '<USER_HOME>\\AppData\\Roaming\\SE' && bundle.about.logDir === '<USER_HOME>\\private\\logs', 'home-paths-redacted');
  need(same(Object.keys(bundle.environment), ['state', 'readiness', 'checkedAt', 'startedAt', 'durationMs', 'checks']), 'environment-exact-allowlist');
  need(bundle.environment.durationMs === 12.5 && bundle.environment.checks.length === 1, 'environment-safe-fields-preserved');
  need(same(Object.keys(bundle.environment.checks[0]), ['id', 'label', 'group', 'required', 'status', 'summary', 'detail', 'version', 'location', 'hint', 'checkedAt']), 'check-exact-allowlist');
  need(bundle.capabilities.length === 48, 'capability-limit-48');
  need(bundle.capabilities.every((c) => same(Object.keys(c), ['id', 'label', 'active', 'detail']) && typeof c.active === 'boolean'), 'capability-exact-allowlist');
  need(bundle.recentErrors.length === 20, 'errors-limit-20');
  need(bundle.recentErrors.every((e) => same(Object.keys(e), ['at', 'scope', 'message']) && e.message.length <= 500 && e.scope.length <= 60), 'error-exact-allowlist-and-bound');
  need(Buffer.byteLength(encoded, 'utf8') <= 256 * 1024, 'bundle-byte-limit');
  need(!encoded.includes(omitted), 'unknown/extra-fields-excluded');
  for (const canary of canaries.filter((x) => x.length > 0)) need(!encoded.includes(canary), 'canary-absent');
  need(!encoded.includes('verify-user-sentinel') && !encoded.includes('verify-pass-sentinel'), 'url-userinfo-absent');
  need(!encoded.includes('verify-home-sentinel') && !encoded.includes('other-user-sentinel'), 'usernames-absent');
  for (const marker of ['[REDACTED_KEY]', '[REDACTED_TOKEN]', '[REDACTED_ENV]', '[REDACTED]', '[REDACTED_CREDENTIALS]', '<USER_HOME>']) need(encoded.includes(marker), `redaction-marker-${marker}`);
  const direct = sanitizeText(nasty, { homeDir: home });
  need(direct.length > 0 && !direct.includes('verifyBearerPayload12345') && !direct.includes('verifyPasswordSentinel') && !direct.includes('verify-home-sentinel'), 'sanitizer-direct');
  return 'exact allow-list keys/depth; 48 caps, 20 errors, <=500 chars; all 9 synthetic credential forms + user paths removed; omitted fields never serialized';
});

process.stdout.write(JSON.stringify({ checks }) + '\n');
"""


class Verifier:
    def __init__(self) -> None:
        self.records: list[tuple[bool, str, str]] = []
        self.raw: list[str] = []

    def emit(self, line: str = "") -> None:
        print(line, flush=True)
        self.raw.append(line)

    def assertion(self, ok: bool, name: str, detail: str = "") -> bool:
        tag = "PASS" if ok else "FAIL"
        self.records.append((bool(ok), name, detail))
        self.emit(f"{tag} [{name}] {detail}" if detail else f"{tag} [{name}]")
        return bool(ok)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def main() -> int:
    v = Verifier()
    tmp = Path(tempfile.mkdtemp(prefix="ticket97-verify-", dir=str(DESKTOP / "artifacts")))
    smoke_root: Path | None = None
    probe_checks_seen = 0
    smoke_stdout = ""

    v.emit("Ticket #97 independent acceptance (real Electron + public TS boundaries)")
    v.emit(f"repo={REPO}")

    # ---- Static runtime prerequisites and genuine build freshness ----
    built = [
        DESKTOP / "out/main/index.js",
        DESKTOP / "out/preload/index.js",
        REPO / "src/ui/dist/index.html",
    ]
    freshness_ok = True
    for target in built:
        if not target.is_file():
            freshness_ok = False
            break
        # Main bundle is compared with desktop sources; UI dist with UI sources.
        source_root = (
            REPO / "src/ui/src" if target.name == "index.html" else REPO / "src/desktop/src"
        )
        newest = max((p.stat().st_mtime for p in source_root.rglob("*") if p.is_file()), default=0)
        if newest > target.stat().st_mtime + 1.5:
            freshness_ok = False
    v.assertion(
        freshness_ok,
        "build.existing_artifacts_are_fresh",
        "reuse electron-vite out + ui/dist; all newer-source mtimes checked",
    )
    node_exe = shutil.which("node")
    v.assertion(node_exe is not None, "tool.node_available", str(node_exe or "missing"))
    if node_exe is None or not freshness_ok:
        return finish(v)

    # ---- Real Electron smoke; capture its own lines, then independently inspect artifacts. ----
    env = os.environ.copy()
    env.update({"NO_COLOR": "1", "PYTHONUTF8": "1", "SE_SMOKE_KEEP_TEMP": "1"})
    smoke_started = time.time()
    try:
        completed = subprocess.run(
            [node_exe, str(SMOKE)],
            cwd=str(DESKTOP),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=165,
            encoding="utf-8",
            errors="replace",
        )
        smoke_stdout, smoke_stderr, smoke_code = (
            completed.stdout,
            completed.stderr,
            completed.returncode,
        )
    except subprocess.TimeoutExpired as exc:
        smoke_stdout = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        smoke_stderr = "TIMEOUT_AFTER_165S"
        smoke_code = -999
    smoke_elapsed = time.time() - smoke_started
    for line in smoke_stdout.splitlines():
        v.emit(f"  smoke| {line}")
    if smoke_stderr.strip():
        for line in smoke_stderr.strip().splitlines()[-14:]:
            v.emit(f"  smoke-stderr| {line}")
    v.assertion(
        smoke_code == 0,
        "electron.settings_smoke_exit_zero",
        f"exit={smoke_code}; elapsed={smoke_elapsed:.2f}s",
    )
    v.assertion(
        len([x for x in smoke_stdout.splitlines() if x.startswith("PASS ")]) == 12,
        "electron.smoke_emitted_twelve_passes",
        f"stdout_pass_lines={len([x for x in smoke_stdout.splitlines() if x.startswith('PASS ')])}",
    )

    report = None
    try:
        report = parse_json(REPORT)
    except Exception as exc:  # report parsing failure is a verifier failure, not a crash
        v.assertion(False, "electron.report_json_parse", type(exc).__name__)
    if isinstance(report, dict):
        report_mtime = REPORT.stat().st_mtime
        v.assertion(
            report_mtime >= smoke_started - 2.0,
            "electron.report_is_from_this_run",
            "report mtime is not older than invocation",
        )
        checks = report.get("checks")
        check_shape = (
            isinstance(checks, list)
            and len(checks) == 12
            and all(
                isinstance(c, dict)
                and c.get("ok") is True
                and isinstance(c.get("name"), str)
                and c.get("name")
                for c in checks
            )
        )
        v.assertion(
            check_shape,
            "electron.report_checks_12_all_ok",
            f"count={len(checks) if isinstance(checks, list) else 'invalid'}; passed={report.get('passed')}",
        )
        v.assertion(
            report.get("passed") is True,
            "electron.report_passed_true",
            "independent report boolean assertion",
        )
        names = [c.get("name", "") for c in checks] if isinstance(checks, list) else []
        expected_names = [
            "全局导航注册设置模块",
            "立即预览不落盘",
            "保存写入应用数据目录",
            "关闭并重启后偏好保留",
            "跟随系统动态响应并区分预览和保存",
            "真实环境检查完成",
            "关于显示真实运行时与应用数据目录",
            "诊断包经桌面 IPC 写入所选路径",
            "取消原生保存不写文件",
            "写入失败显示明确错误",
            "阻塞态展示与分级提示",
            "窄窗口无横向溢出",
        ]
        v.assertion(
            names == expected_names,
            "electron.report_covers_required_observable_flows",
            "12 named checks in order",
        )

        root_raw = report.get("tempRoot")
        if isinstance(root_raw, str):
            candidate = Path(root_raw)
            if (
                candidate.name.startswith("se-settings-smoke-")
                and candidate.parent.resolve() == Path(tempfile.gettempdir()).resolve()
            ):
                smoke_root = candidate
        v.assertion(
            smoke_root is not None and smoke_root.is_dir(),
            "electron.smoke_temp_root_exists_for_audit",
            str(smoke_root),
        )
        if smoke_root is not None:
            # Independently inspect persisted preferences created through Electron + HTTP IPC.
            settings_path = Path(str(report.get("settingsPath", "")))
            settings_under_root = (
                settings_path.resolve().is_relative_to(smoke_root.resolve())
                if settings_path.exists()
                else False
            )
            v.assertion(
                settings_under_root,
                "electron.settings_file_inside_isolated_user_data",
                "actual persisted path stays under isolated temp userData",
            )
            persisted = None
            try:
                persisted = parse_json(settings_path)
            except Exception:
                pass
            expected_settings = {
                "schemaVersion": 1,
                "theme": "dark",
                "uiScale": "120",
                "reduceMotion": "reduce",
            }
            v.assertion(
                persisted == expected_settings,
                "electron.persisted_preferences_exact",
                "schema v1 dark/120/reduce; no unknown keys or secrets",
            )
            v.assertion(
                (list(persisted.keys()) if isinstance(persisted, dict) else [])
                == list(expected_settings.keys()),
                "electron.persisted_preferences_key_allowlist",
                "exactly schemaVersion/theme/uiScale/reduceMotion",
            )
            # Chromium creates its own profile files; settings must leave no temp/backup or preview file.
            user_data = settings_path.parent
            settings_related = (
                sorted(p.name for p in user_data.iterdir() if p.name.startswith("settings"))
                if user_data.is_dir()
                else []
            )
            v.assertion(
                settings_related == ["settings.json"],
                "electron.no_extra_settings_temp_or_preview_files",
                f"settings-related entries={settings_related} (normal Chromium profile files ignored)",
            )

            # Independent file-level checks for successful export, cancel, and failure paths.
            exported = smoke_root / "exported" / "se-diagnostics.json"
            export_exists = exported.is_file()
            raw_export = exported.read_text(encoding="utf-8") if export_exists else ""
            bundle = None
            try:
                bundle = json.loads(raw_export)
            except Exception:
                pass
            exp_info = report.get("export") if isinstance(report.get("export"), dict) else {}
            v.assertion(
                export_exists
                and exp_info.get("path") is not None
                and Path(str(exp_info.get("path"))).resolve() == exported.resolve(),
                "electron.export_file_matches_reported_path",
                "se-diagnostics.json exists in isolated exported directory",
            )
            top_keys = [
                "schemaVersion",
                "generatedAt",
                "about",
                "environment",
                "capabilities",
                "recentErrors",
            ]
            v.assertion(
                isinstance(bundle, dict)
                and list(bundle.keys()) == top_keys
                and bundle.get("schemaVersion") == 1,
                "electron.exported_bundle_exact_top_level_allowlist",
                f"keys={list(bundle.keys()) if isinstance(bundle, dict) else 'unparseable'}",
            )
            v.assertion(
                export_exists
                and raw_export.endswith("\n")
                and isinstance(bundle, dict)
                and len(raw_export.encode("utf-8")) == exp_info.get("bytes"),
                "electron.exported_file_complete_and_count_matches",
                f"bytes={len(raw_export.encode('utf-8'))}",
            )
            about = bundle.get("about", {}) if isinstance(bundle, dict) else {}
            text_about = str(report.get("about", ""))
            real_runtime = isinstance(about, dict) and all(
                isinstance(about.get("runtime", {}).get(k), str) and about["runtime"][k]
                for k in ("electron", "chromium", "node")
            )
            about_matches = (
                real_runtime
                and all(
                    str(about["runtime"][k]) in text_about for k in ("electron", "chromium", "node")
                )
                and "production" == about.get("buildChannel")
                and "production" in text_about
            )
            v.assertion(
                about_matches and about.get("name") == "SE" and about.get("version") == "0.1.0",
                "electron.about_runtime_and_channel_match_real_ui",
                f"electron={about.get('runtime', {}).get('electron')}; node={about.get('runtime', {}).get('node')}; channel={about.get('buildChannel')}",
            )
            paths_real = (
                isinstance(about, dict)
                and isinstance(about.get("dataDir"), str)
                and isinstance(about.get("logDir"), str)
                and about["dataDir"] == str(user_data)
                and about["logDir"] == str(user_data / "logs")
            )
            # Directories may be redacted in exported JSON; acceptance only requires real about page path, so check UI text.
            v.assertion(
                paths_real
                or (str(user_data) in text_about and str(user_data / "logs") in text_about),
                "electron.about_data_and_log_paths_are_real",
                "about panel displays actual isolated data/log paths",
            )
            env_export = bundle.get("environment", {}) if isinstance(bundle, dict) else {}
            env_times = (
                isinstance(env_export, dict)
                and env_export.get("state") == "checked"
                and isinstance(env_export.get("checkedAt"), str)
                and isinstance(env_export.get("checkedAt"), str)
            )
            v.assertion(
                env_times and len(env_export.get("checks", [])) == 7,
                "electron.exported_environment_is_real_checked_snapshot",
                f"readiness={env_export.get('readiness')}; checks={len(env_export.get('checks', [])) if isinstance(env_export, dict) else 'invalid'}",
            )
            checks_by_id = (
                {c.get("id"): c for c in env_export.get("checks", []) if isinstance(c, dict)}
                if isinstance(env_export, dict)
                else {}
            )
            v.assertion(
                checks_by_id.get("project-access", {}).get("detail") == str(REPO)
                and checks_by_id.get("python-runtime", {}).get("status") == "ready"
                and checks_by_id.get("loopback-port", {}).get("status") == "ready",
                "electron.exported_probes_show_real_repo_python_loopback",
                "project-access detail=D:\\Project\\SE; python-runtime/loopback-port ready",
            )
            caps = bundle.get("capabilities", []) if isinstance(bundle, dict) else []
            cap_shapes = (
                isinstance(caps, list)
                and len(caps) >= 5
                and all(
                    isinstance(c, dict)
                    and list(c.keys()) == ["id", "label", "active", "detail"]
                    and isinstance(c.get("active"), bool)
                    for c in caps
                )
            )
            cap_map = (
                {c.get("id"): c for c in caps if isinstance(c, dict)}
                if isinstance(caps, list)
                else {}
            )
            base_active = all(
                cap_map.get(cid, {}).get("active") is True
                for cid in ("run:read", "settings:read", "environment:probe", "diagnostics:export")
            )
            library_truth = (
                cap_map.get("library:read", {}).get("active") is False
                or "library:read" not in cap_map
            )
            start_safe = (
                cap_map.get("run:start", {}).get("active") is True
                and isinstance(env_export, dict)
                and env_export.get("readiness") == "ready"
                and cap_map.get("run:control", {}).get("active") is True
            )
            v.assertion(
                cap_shapes and base_active and library_truth and start_safe,
                "electron.exported_capabilities_truthful_ready_supervised_no_fake_library",
                f"ids={list(cap_map)}; readiness={env_export.get('readiness')}; run:start.active={cap_map.get('run:start', {}).get('active')}; run:control.active={cap_map.get('run:control', {}).get('active')}; library:read.active={cap_map.get('library:read', {}).get('active')}",
            )
            recent = bundle.get("recentErrors", []) if isinstance(bundle, dict) else None
            err_shape = (
                isinstance(recent, list)
                and len(recent) <= 20
                and all(
                    isinstance(e, dict) and list(e.keys()) == ["at", "scope", "message"]
                    for e in recent
                )
            )
            v.assertion(
                err_shape,
                "electron.exported_errors_bounded_exact_schema",
                f"recentErrors={len(recent) if isinstance(recent, list) else 'invalid'}",
            )
            # A real environment secret must never occur in the persisted diode artifact (value is never printed).
            real_var_match = re.search(
                r"(?ms)^\[model\]\s*$(.*?)(?=^\[|\Z)",
                (REPO / "se.toml").read_text(encoding="utf-8"),
            )
            real_var = (
                re.search(
                    r"api_key_env\s*=\s*[\"']([A-Za-z_][A-Za-z0-9_]*)[\"']", real_var_match.group(1)
                )
                if real_var_match
                else None
            )
            real_secret = os.environ.get(real_var.group(1), "") if real_var else ""
            no_real_secret = len(real_secret.strip()) < 4 or real_secret not in raw_export
            v.assertion(
                no_real_secret,
                "electron.exported_bundle_excludes_real_env_secret",
                "checked against current environment value in memory; value never logged",
            )
            user_name = Path.home().name
            no_user_name = len(user_name) < 3 or user_name not in raw_export
            v.assertion(
                no_user_name,
                "electron.exported_bundle_contains_no_local_username",
                "Path.home().name absent from raw exported JSON",
            )
            raw_lower = raw_export.lower()
            obvious_secret_patterns = [
                r"sk-[a-z0-9_-]{16,}",
                r"ghp_[a-z0-9]{20,}",
                r"-----begin [a-z ]*private key-----",
            ]
            v.assertion(
                not any(re.search(pat, raw_lower) for pat in obvious_secret_patterns),
                "electron.exported_bundle_has_no_secret_like_tokens",
                "sk-/ghp_/PEM scan of actual exported file",
            )

            cancel_path = smoke_root / "exported" / "canceled.json"
            failed_dir = smoke_root / "missing-dir"
            failed_path = failed_dir / "fail.json"
            exported_files = (
                sorted(p.name for p in (smoke_root / "exported").iterdir())
                if (smoke_root / "exported").is_dir()
                else []
            )
            v.assertion(
                not cancel_path.exists() and exported_files == ["se-diagnostics.json"],
                "electron.cancel_wrote_nothing_and_export_not_overwritten",
                f"exported dir={exported_files}; canceled exists={cancel_path.exists()}",
            )
            v.assertion(
                not failed_path.exists()
                and (not failed_dir.exists() or not any(failed_dir.iterdir())),
                "electron.failure_wrote_no_file_or_dir",
                "missing-dir/fail.json absent; failure directory absent or empty",
            )
            # Optional preserve run evidence? Cleanup isolated temp here after audit; smoke screenshots/report stay in artifacts.
            try:
                shutil.rmtree(smoke_root)
            except OSError:
                pass

        shots = report.get("screenshots")
        shot_ok = isinstance(shots, list) and len(shots) >= 7
        names_seen = []
        if shot_ok:
            for item in shots:
                p = Path(item)
                names_seen.append(p.name)
                header = p.read_bytes()[:8] if p.is_file() else b""
                if not (
                    p.is_file()
                    and p.resolve().is_relative_to((DESKTOP / "artifacts").resolve())
                    and p.stat().st_size > 1000
                    and header == b"\x89PNG\r\n\x1a\n"
                    and p.stat().st_mtime >= smoke_started - 2.0
                ):
                    shot_ok = False
        v.assertion(
            shot_ok,
            "electron.real_png_screenshots_generated",
            f"{len(shots) if isinstance(shots, list) else 0} screenshots: {', '.join(names_seen)}",
        )
        narrow = report.get("narrow") if isinstance(report.get("narrow"), dict) else {}
        nw, sw = narrow.get("width"), narrow.get("scrollWidth")
        no_overflow = (
            isinstance(nw, (int, float))
            and isinstance(sw, (int, float))
            and 760 <= nw <= 900
            and sw <= nw + 1
        )
        v.assertion(
            no_overflow,
            "electron.narrow_viewport_no_horizontal_overflow",
            f"requested=760; measured innerWidth={nw}; scrollWidth={sw}; documentElement matches viewport",
        )
        v.assertion(
            nw == 868,
            "electron.record_actual_min_window_clamp_not_assumed_760",
            f"Electron clamps requested 760 to actual {nw}; overflow measured at real clamped width",
        )

    # ---- Independent behavioral probe against public service boundaries. ----
    probe_path = tmp / "probe.mjs"
    probe_path.write_text(PROBE_JS, encoding="utf-8")
    probe_env = os.environ.copy()
    probe_env.update({"NO_COLOR": "1", "PYTHONUTF8": "1"})
    try:
        probe = subprocess.run(
            [node_exe, str(probe_path), str(REPO), str(tmp / "fixtures")],
            cwd=str(REPO),
            env=probe_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=80,
            encoding="utf-8",
            errors="replace",
        )
        probe_data = None
        for line in reversed(probe.stdout.splitlines()):
            try:
                candidate = json.loads(line)
                if isinstance(candidate, dict) and isinstance(candidate.get("checks"), list):
                    probe_data = candidate
                    break
            except json.JSONDecodeError:
                continue
        if probe_data is None:
            err_lines = [x.strip() for x in probe.stderr.strip().splitlines() if x.strip()]
            err_hint = next(
                (x for x in err_lines if x.startswith("Error") or "ERR_" in x),
                err_lines[-1] if err_lines else "empty",
            )
            v.assertion(
                False,
                "probe.json_result_available",
                f"exit={probe.returncode}; stdout_lines={len(probe.stdout.splitlines())}; stderr_hint={err_hint[:300]}",
            )
        else:
            v.assertion(
                probe.returncode == 0,
                "probe.exit_zero",
                f"exit={probe.returncode}; {len(probe_data['checks'])} independent behavioral checks",
            )
            for item in probe_data["checks"]:
                probe_checks_seen += 1
                v.assertion(
                    item.get("pass") is True,
                    str(item.get("name", "probe.unnamed")),
                    str(item.get("detail", "")),
                )
            expected_probe_groups = [
                "settings.defaults_do_not_create_file",
                "settings.preview_is_in_memory_and_save_persists",
                "settings.concurrent_saves_are_serialized_and_last_wins",
                "settings.invalid_inputs_rejected_without_modifying_saved_file",
                "settings.corrupt_file_is_preserved_until_explicit_overwrite",
                "settings.failed_write_leaves_no_temp_or_partial_target",
                "settings.null_storage_is_memory_only",
                "env.real_project_root_and_probes",
                "env.model_credential_normalization_and_no_secret_echo",
                "env.missing_tools_block_required_and_warn_optional",
                "capabilities.start_only_after_ready_and_refresh_is_single_flight",
                "env.probe_timeout_becomes_unknown_and_stays_bounded",
                "api.authenticated_about_runtime_capabilities_and_diagnostics",
                "diagnostics.allowlist_bounds_and_sensitive_canaries_removed",
            ]
            names = [item.get("name") for item in probe_data["checks"]]
            v.assertion(
                len(names) == 14 and sorted(names) == sorted(expected_probe_groups),
                "probe.all_expected_independent_assertion_groups_executed",
                f"observed={len(names)}; expected={len(expected_probe_groups)}",
            )
    except subprocess.TimeoutExpired:
        v.assertion(False, "probe.completes_within_80s", "independent probe timed out")

    return finish(v, tmp)


def finish(v: Verifier, tmp: Path | None = None) -> int:
    if tmp is not None:
        try:
            shutil.rmtree(tmp)
        except OSError:
            pass
    elapsed = time.monotonic() - STARTED
    failures = [r for r in v.records if not r[0]]
    passed = len(v.records) - len(failures)
    v.emit("")
    v.emit(
        f"TICKET_97_VERIFY_SUMMARY total={len(v.records)} passed={passed} failed={len(failures)} elapsed_seconds={elapsed:.2f}"
    )
    if failures:
        for _, name, detail in failures:
            v.emit(f"FAILED_ASSERTION {name}: {detail}")
        outcome = "RESULT: FAIL"
    else:
        outcome = "RESULT: PASS"
    v.emit(outcome)
    try:
        EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
        EVIDENCE.write_text("\n".join(v.raw) + "\n", encoding="utf-8")
    except OSError:
        pass
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
