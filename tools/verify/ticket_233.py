#!/usr/bin/env python3
"""Independent black-box acceptance verifier for V2-06 / ticket #233.

This file is owned by the verifier author. It exercises the shared contract,
runtime adapter, supervisor, HTTP app service and built Electron app as separate
real processes. It uses only an offline fake `se` CLI on PYTHONPATH for processes
that must stay alive; no model, network or real user data is touched.

Usage (from the ticket worktree or anywhere):
  .venv/Scripts/python.exe tools/verify/ticket_233.py
  .venv/Scripts/python.exe tools/verify/ticket_233.py --skip-gates
  .venv/Scripts/python.exe tools/verify/ticket_233.py --stage electron
  .venv/Scripts/python.exe tools/verify/ticket_233.py --keep-temp
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

PYTHON = sys.executable
IS_WINDOWS = os.name == "nt"

FAKE_CLI = r"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path


def main():
    args = sys.argv[1:]
    if '--help' in args:
        if args and args[0] == 'run':
            print('usage: se run [--idea IDEA]\noptions:\n  --idea IDEA   one-line idea')
        else:
            print('usage: se [-h] {run,check,seal,gc}\ncommands available: run check seal gc')
        return 0
    if not args or args[0] != 'run' or '--idea' not in args:
        print('unexpected fake CLI arguments', file=sys.stderr)
        return 2
    project = Path.cwd()
    runs = Path(os.environ.get('SE_VERIFY_FAKE_RUNS_DIR') or (project / 'runs'))
    run_id = os.environ.get('SE_VERIFY_FAKE_RUN_ID') or ('20261222T120005Z-fake-' + str(os.getpid()))
    run_dir = runs / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / 'manifest.json').write_text(json.dumps({'run_id': run_id, 'idea': args[args.index('--idea') + 1]}), encoding='utf-8')
    (run_dir / 'state.json').write_text(json.dumps({'seq': 1, 'status': 'running', 'updated_at': '2026-12-22T12:00:05.000Z'}), encoding='utf-8')
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(3600)'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    marker = os.environ.get('SE_VERIFY_FAKE_CHILD_MARKER')
    if marker:
        target = Path(marker)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(target.suffix + '.tmp-' + str(os.getpid()))
        temporary.write_text(json.dumps({'root': os.getpid(), 'child': child.pid, 'runId': run_id}), encoding='utf-8')
        os.replace(temporary, target)
    while True:
        time.sleep(1)


if __name__ == '__main__':
    raise SystemExit(main())
"""

NODE_PROBE = r"""
import fs from 'node:fs/promises';
import { existsSync, readFileSync, writeFileSync, mkdirSync, realpathSync } from 'node:fs';
import path from 'node:path';
import process from 'node:process';
import { spawnSync } from 'node:child_process';
import { pathToFileURL } from 'node:url';

const [worktree, pythonExe, tempRoot, fakePkg, assetsDir] = process.argv.slice(2);
const load = (rel) => import(pathToFileURL(path.join(worktree, rel)).href);
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
let passes = 0;
class ProbeFailure extends Error {}
function ok(condition, label, detail = '') {
  if (!condition) throw new ProbeFailure(`${label}${detail ? ': ' + detail : ''}`);
  passes += 1;
  console.log(`ok - ${label}`);
}
function same(actual, expected, label) {
  ok(actual === expected, label, `expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`);
}
async function waitUntil(predicate, timeoutMs, label, intervalMs = 25) {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    if (await predicate()) return;
    if (Date.now() >= deadline) throw new ProbeFailure(`timeout waiting for ${label}`);
    await delay(intervalMs);
  }
}
function pidAlive(pid) {
  try { process.kill(pid, 0); return true; } catch { return false; }
}
function taskkill(pid) {
  if (process.platform !== 'win32' || !Number.isInteger(pid) || pid <= 0) return;
  spawnSync('taskkill.exe', ['/PID', String(pid), '/T', '/F'], { stdio: 'ignore', windowsHide: true });
}
async function expectCode(promise, code, label) {
  try { await promise; } catch (error) {
    if (error instanceof ProbeFailure) throw error;
    same(error?.code, code, label);
    return;
  }
  throw new ProbeFailure(`${label}: expected rejection ${code}, but resolved`);
}
function jsonWrite(file, value) {
  mkdirSync(path.dirname(file), { recursive: true });
  writeFileSync(file, JSON.stringify(value, null, 2), 'utf8');
}

const {
  RunSupervisor, createRunSupervisor, createNodeSeRuntimeAdapter, spawnTreeProcess,
} = await load('src/ui/server/run-supervisor.ts');
const {
  SupervisorError, isRuntimeCapabilities, isSupervisionRecord,
  parseSupervisorStopRequest, parseSupervisorPauseRequest,
} = await load('src/shared/supervisor-contract.ts');
const { createAppService } = await load('src/ui/server/app-service.ts');

// ---- shared wire contract and strict request parsers -----------------------
ok(isRuntimeCapabilities({ startNewRun: true, resumeExistingRun: false, submitControlledCommand: false, terminateProcessTree: true }), 'capability shape accepts the four booleans');
ok(parseSupervisorStopRequest({ force: true }).ok && parseSupervisorStopRequest({ force: false }).ok, 'stop parser accepts boolean force');
ok(!parseSupervisorStopRequest({ force: 'yes' }).ok && !parseSupervisorStopRequest({ force: true, extra: 1 }).ok && !parseSupervisorStopRequest(null).ok, 'stop parser rejects non-boolean/extra fields');
ok(parseSupervisorPauseRequest({ kill_running: false }).ok, 'pause parser accepts only kill_running:false');
ok(!parseSupervisorPauseRequest({ kill_running: true }).ok && !parseSupervisorPauseRequest({}).ok && !parseSupervisorPauseRequest({ kill_running: false, force: true }).ok, 'pause parser rejects kill_running:true and extra fields');

// ---- real Node adapter + actual CLI capability probe ----------------------
if (!process.env.SE_VERIFY_FAKE_ONLY) {
const actualAdapter = await createNodeSeRuntimeAdapter({ cwd: worktree, pythonExecutable: pythonExe, env: { ...process.env } });
same(actualAdapter.name.length > 0, true, 'actual adapter has a name');
same(actualAdapter.capabilities.startNewRun, true, 'actual CLI advertises startNewRun');
same(actualAdapter.capabilities.resumeExistingRun, false, 'actual CLI has no resume capability');
same(actualAdapter.capabilities.submitControlledCommand, false, 'actual CLI has no controlled-command capability');
same(actualAdapter.capabilities.terminateProcessTree, true, 'actual adapter advertises verified tree termination');
ok(Number.isFinite(Date.parse(actualAdapter.evidence.probedAt)) && actualAdapter.evidence.detail.length > 0, 'actual adapter records capability evidence');
ok(typeof actualAdapter.resumeExistingRun !== 'function' && typeof actualAdapter.submitControlledCommand !== 'function', 'actual adapter does not expose unadvertised resume/control calls');
await actualAdapter.close?.();

const fakeAdapterNode = await createNodeSeRuntimeAdapter({
  cwd: worktree, pythonExecutable: pythonExe,
  env: { ...process.env, PYTHONPATH: fakePkg, SE_VERIFY_FAKE_RUN_ID: '20261222T120006Z-direct' },
});
ok(fakeAdapterNode.capabilities.startNewRun && fakeAdapterNode.capabilities.terminateProcessTree, 'fake se CLI passes real adapter probe');

const shortRoot = path.join(tempRoot, 'short-process');
mkdirSync(shortRoot, { recursive: true });
const shortHandle = await spawnTreeProcess(process.execPath, ['-e', 'setTimeout(() => process.exit(0), 30)'], {
  cwd: shortRoot, env: process.env, platform: process.platform,
});
let shortResult;
try {
  shortResult = await Promise.race([shortHandle.exit, delay(12000).then(() => { throw new ProbeFailure('short process did not exit'); })]);
  same(shortResult.code, 0, 'real short process exit code observed by handle');
  await waitUntil(async () => !(await shortHandle.treeAlive()), 3000, 'short process handle reports tree gone');
  same(await fakeAdapterNode.inspectIdentity(shortHandle.identity), 'absent', 'real exited short process identity becomes absent');
} finally {
  shortHandle.close();
}

const treeRoot = path.join(tempRoot, 'tree-process');
mkdirSync(treeRoot, { recursive: true });
const markerFile = path.join(treeRoot, 'child.json');
const rootScript = path.join(treeRoot, 'root.cjs');
writeFileSync(rootScript, [
  "const { spawn } = require('node:child_process');",
  "const fs = require('node:fs');",
  "const child = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)'], { stdio: 'ignore', windowsHide: true });",
  "fs.writeFileSync(process.argv[2], JSON.stringify({ child: child.pid }));",
  'setInterval(() => {}, 1000);',
].join('\n'), 'utf8');
const treeHandle = await spawnTreeProcess(process.execPath, [rootScript, markerFile], {
  cwd: treeRoot, env: process.env, platform: process.platform,
});
let treeChildPid = null;
try {
  await waitUntil(() => existsSync(markerFile), 8000, 'tree fixture child marker');
  treeChildPid = JSON.parse(readFileSync(markerFile, 'utf8')).child;
  ok(pidAlive(treeHandle.pid) && pidAlive(treeChildPid), 'real root and grandchild both alive before termination');
  same(await treeHandle.treeAlive(), true, 'real handle reports owned tree alive');
  const termination = await treeHandle.terminateTree();
  ok(termination.confirmed === true, 'real tree termination returns confirmed', JSON.stringify(termination));
  await waitUntil(() => !pidAlive(treeHandle.pid) && !pidAlive(treeChildPid), 8000, 'real tree root and grandchild gone');
  console.log(`ok - verified real tree kill root=${treeHandle.pid} grandchild=${treeChildPid} detail=${termination.detail}`);
} finally {
  treeHandle.close();
  taskkill(treeHandle.pid);
  if (treeChildPid) taskkill(treeChildPid);
}
await fakeAdapterNode.close?.();
}

// ---- deterministic supervisor tests through its public class --------------
let pidCounter = 41000;
const identityFor = (pid, tag = 'fake') => ({ pid, createdAt: `2026-12-22T00:00:00.000Z`, commandLine: `verify-${tag}-${pid}`, kind: process.platform === 'win32' ? 'windows' : 'posix', processGroupId: process.platform === 'win32' ? null : pid });
class FakeHandle {
  constructor(owner, request) {
    this.owner = owner; this.request = request; this.pid = ++pidCounter; this.identity = identityFor(this.pid, 'handle');
    this.alive = true; this.listeners = new Set(); this.politeCalls = 0; this.closed = false; this.exitInfo = null;
  }
  onExit(listener) { this.listeners.add(listener); if (!this.alive && this.exitInfo) listener(this.exitInfo); return () => this.listeners.delete(listener); }
  exit(code = 0, signal = null) {
    if (!this.alive) return;
    this.alive = false; this.exitInfo = { code, signal, exitedAt: new Date().toISOString() };
    for (const listener of [...this.listeners]) listener(this.exitInfo);
  }
  politeStop() { this.politeCalls += 1; if (this.owner.opts.politeExits) this.exit(0); }
  async treeAlive() { return this.alive; }
  close() { this.closed = true; }
}
class FakeAdapter {
  constructor(opts = {}) {
    this.opts = opts; this.name = opts.name ?? 'verify-fake-adapter';
    this.capabilities = { startNewRun: true, resumeExistingRun: true, submitControlledCommand: true, terminateProcessTree: true, ...(opts.capabilities ?? {}) };
    this.evidence = { adapter: this.name, probedAt: new Date().toISOString(), detail: 'offline in-memory probe' };
    this.launches = []; this.resumes = []; this.commands = []; this.terminations = []; this.handles = []; this.identities = []; this.identityState = opts.identityState ?? null; this.closed = false;
  }
  async launchNewRun(request) {
    this.launches.push(request);
    if (this.opts.launchDelayMs) await delay(this.opts.launchDelayMs);
    if (this.opts.launchThrows) throw new Error('fake launch failed');
    const handle = new FakeHandle(this, request); this.handles.push(handle);
    if (this.opts.createRunDir) {
      const runId = this.opts.runId ?? `20261222T120001Z-${String(this.launches.length).padStart(3, '0')}`;
      const runDir = path.join(request.runsDir, runId); mkdirSync(runDir, { recursive: true });
      writeFileSync(path.join(runDir, 'manifest.json'), JSON.stringify({ run_id: runId }), 'utf8');
      writeFileSync(path.join(runDir, 'state.json'), JSON.stringify({ seq: 1, status: 'running', updated_at: '2026-12-22T12:00:01.000Z' }), 'utf8');
      handle.createdRunId = runId;
    }
    if (this.opts.exitAfterMs) setTimeout(() => handle.exit(0), this.opts.exitAfterMs);
    return handle;
  }
  async inspectIdentity(identity) {
    this.identities.push(identity);
    if (this.identityState !== null) return this.identityState;
    const live = this.handles.find((item) => item.identity.pid === identity.pid && item.identity.createdAt === identity.createdAt);
    if (live) return live.alive ? 'same' : 'absent';
    return 'absent';
  }
  async terminateTree(identity) {
    this.terminations.push(identity);
    if (this.opts.terminateConfirmed === false) return { confirmed: false, detail: 'fake refusal' };
    const live = this.handles.find((item) => item.identity.pid === identity.pid);
    if (live) live.exit(137);
    return { confirmed: true, detail: 'fake verified tree terminated' };
  }
  async resumeExistingRun(runId) { this.resumes.push(runId); return { detail: 'fake resume accepted' }; }
  async submitControlledCommand(runId, command) {
    this.commands.push({ runId, command });
    if (this.opts.onControlled) return this.opts.onControlled(this, runId, command);
    return { accepted: true, detail: 'fake controlled command accepted' };
  }
  async close() { this.closed = true; }
}

const fakeDir = path.join(tempRoot, 'fake-supervisor'); mkdirSync(fakeDir, { recursive: true });
const project = path.join(fakeDir, 'project'); mkdirSync(project, { recursive: true });
const runsDir = path.join(project, 'runs');
const supFile = path.join(fakeDir, 'user-data', 'supervisor', 'supervisor.json');
let idSeq = 0;
const makeSupervisor = async (adapter, options = {}) => createRunSupervisor({
  adapter, supervisorFile: supFile, runsResolver: (p) => path.join(p, 'runs'),
  ownershipTimeoutMs: 120, graceMs: 25, pollIntervalMs: 5, idFactory: () => `verify-sup-${++idSeq}`, ...options,
});

const adapter1 = new FakeAdapter();
const sup1 = await makeSupervisor(adapter1);
ok(sup1 instanceof RunSupervisor, 'createRunSupervisor returns RunSupervisor');
ok(JSON.stringify(sup1.snapshot().capabilities) === JSON.stringify(adapter1.capabilities), 'snapshot carries adapter capabilities');
same(sup1.snapshot().records.length, 0, 'clean start has no supervision records');
await expectCode(sup1.startNewRun({ projectPath: project, idea: '   ' }), 'SUPERVISOR_BAD_REQUEST', 'blank idea rejected');
await expectCode(sup1.startNewRun({ projectPath: path.join(project, 'missing'), idea: 'x' }), 'SUPERVISOR_BAD_REQUEST', 'missing project rejected');
same(adapter1.launches.length, 0, 'invalid starts never launch');
const first = await sup1.startNewRun({ projectPath: project, idea: 'offline unowned probe' });
same(adapter1.launches.length, 1, 'valid start launches exactly once');
same(adapter1.launches[0].projectPath, realpathSync(project), 'launch receives canonical project path');
same(adapter1.launches[0].idea, 'offline unowned probe', 'launch receives idea as data');
same(adapter1.launches[0].runsDir, path.resolve(runsDir), 'launch receives resolved runs directory');
ok((await sup1.snapshot()).records.every(isSupervisionRecord), 'snapshotted records satisfy shared validator');
const firstWaited = await sup1.waitForRun(first.supervision.supervisionId, 600);
same(firstWaited.attribution, 'unconfirmed', 'no new real run directory => attribution unconfirmed');
same(firstWaited.runId, null, 'attribution never guessed from launch alone');
ok(existsSync(supFile), 'supervisor record persisted outside project/runs');
ok(!existsSync(path.join(runsDir, 'supervisor.json')) && !existsSync(path.join(project, 'supervisor.json')), 'no supervisor metadata written inside project runs');
const firstStop = await sup1.stop(first.supervision.supervisionId, { force: false });
same(firstStop.confirmed, true, 'unowned facade process can still be stopped after identity match');
same(firstStop.supervision.processState, 'exited', 'stop records exited');
same(adapter1.terminations.length, 1, 'polite non-exit escalates to one verified terminate');
same(adapter1.handles[0].alive, false, 'fake tree no longer alive after stop');
await sup1.shutdown({ terminate: false });

const adapter2 = new FakeAdapter({ createRunDir: true });
const sup2 = await makeSupervisor(adapter2);
const concurrent = await Promise.allSettled([
  sup2.startNewRun({ projectPath: project, idea: 'mutex first' }),
  sup2.startNewRun({ projectPath: project, idea: 'mutex second' }),
]);
same(concurrent.filter((item) => item.status === 'fulfilled').length, 1, 'per-project concurrent starts yield exactly one success');
const conflictResult = concurrent.find((item) => item.status === 'rejected');
same(conflictResult?.reason?.code, 'SUPERVISOR_CONFLICT', 'concurrent duplicate rejects with typed conflict');
same(adapter2.launches.length, 1, 'mutex prevents duplicate OS launch');
const active = concurrent.find((item) => item.status === 'fulfilled').value.supervision;
const attributed = await sup2.waitForRun(active.supervisionId, 1500);
same(attributed.attribution, 'confirmed', 'new real run directory after owned launch confirms attribution');
same(attributed.runId, '20261222T120001Z-001', 'attribution records the observed run id');
same(attributed.formalStatus, 'running', 'attribution projects formal state status read-only');
same(attributed.formalUpdatedAt, '2026-12-22T12:00:01.000Z', 'attribution projects formal updated_at');
same((await sup2.snapshot()).notices.length, 0, 'normal owned run needs no outstanding recovery notice');
const persisted = JSON.parse(readFileSync(supFile, 'utf8'));
ok(persisted.records.some((item) => item.supervisionId === active.supervisionId && item.runId === attributed.runId), 'persisted snapshot contains confirmed run');

const resumeId = '20261222T120002Z-resume-existing';
const resumed = await sup2.resumeExistingRun(resumeId);
same(resumed.resumed, true, 'resume capability true delegates resume');
same(resumed.runId, resumeId, 'resume preserves exact existing run id');
same(adapter2.resumes.join(','), resumeId, 'resume adapter called with exact run id');
same(adapter2.launches.length, 1, 'resume never falls through to launching a new run');
const pauseResult = await sup2.pause(active.supervisionId);
same(pauseResult.confirmed, false, 'ordinary pause is not reported as process termination');
same(adapter2.commands.length, 1, 'pause submits one controlled command');
same(adapter2.commands[0].runId, attributed.runId, 'pause targets attributed run');
same(JSON.stringify(adapter2.commands[0].command), JSON.stringify({ type: 'pause', kill_running: false }), 'ordinary pause requests kill_running:false');
same(adapter2.handles[0].alive, true, 'ordinary pause leaves process tree alive');
same(adapter2.terminations.length, 0, 'ordinary pause never falls back to kill');

const formalFile = path.join(runsDir, attributed.runId, 'state.json');
writeFileSync(formalFile, JSON.stringify({ seq: 2, status: 'completed', updated_at: '2026-12-22T12:00:02.000Z' }), 'utf8');
adapter2.handles[0].exit(0);
await waitUntil(async () => {
  const record = (await sup2.snapshot()).records.find((item) => item.supervisionId === active.supervisionId);
  return record.processState === 'exited' && record.formalStatus === 'completed';
}, 1500, 'exit refreshes formal projection');
const afterExit = (await sup2.snapshot()).records.find((item) => item.supervisionId === active.supervisionId);
same(afterExit.exit?.code, 0, 'exit code captured from real handle event');
same(afterExit.formalUpdatedAt, '2026-12-22T12:00:02.000Z', 'exit reread formal updated time');
await sup2.shutdown({ terminate: false });

const adapter3 = new FakeAdapter({
  createRunDir: true, runId: '20261222T120003Z-graceful',
  onControlled(owner, runId, command) {
    if (command.type === 'pause' && command.kill_running === true) owner.handles[0].exit(0);
    return { accepted: true, detail: 'fake accepted stop' };
  },
});
const sup3 = await makeSupervisor(adapter3);
const started3 = await sup3.startNewRun({ projectPath: project, idea: 'graceful controlled stop' });
await sup3.waitForRun(started3.supervision.supervisionId, 1000);
const stopped3 = await sup3.stop(started3.supervision.supervisionId, { force: false });
same(stopped3.confirmed, true, 'controlled stop accepted within grace is confirmed');
same(adapter3.commands.length, 1, 'non-force stop first uses controlled command');
same(JSON.stringify(adapter3.commands[0].command), JSON.stringify({ type: 'pause', kill_running: true }), 'stop uses explicit kill_running:true controlled request');
same(adapter3.terminations.length, 0, 'graceful controlled stop needs no killer');
same(adapter3.handles[0].politeCalls, 0, 'accepted controlled graceful exit skips polite root signal');
await sup3.shutdown({ terminate: false });

const adapter4 = new FakeAdapter({ createRunDir: true, capabilities: { submitControlledCommand: false, resumeExistingRun: false } });
const sup4 = await makeSupervisor(adapter4);
const started4 = await sup4.startNewRun({ projectPath: project, idea: 'real run without resume/control capability' });
await sup4.waitForRun(started4.supervision.supervisionId, 1000);
const beforeLaunches4 = adapter4.launches.length;
await expectCode(sup4.resumeExistingRun(resumeId), 'CAPABILITY_UNAVAILABLE', 'unavailable resume rejected');
await expectCode(sup4.pause(started4.supervision.supervisionId), 'CAPABILITY_UNAVAILABLE', 'unavailable controlled pause rejected');
same(adapter4.resumes.length, 0, 'unavailable resume never invokes adapter resume');
same(adapter4.commands.length, 0, 'unavailable pause never invents a command');
same(adapter4.terminations.length, 0, 'unavailable pause never uses force kill');
same(adapter4.launches.length, beforeLaunches4, 'unavailable resume/pause never spawn new run');
ok(adapter4.handles[0].alive, 'process remains alive after unavailable pause');
const stopped4 = await sup4.stop(started4.supervision.supervisionId, { force: false });
same(stopped4.confirmed, true, 'explicit stop still escalates verified tree');
same(adapter4.terminations.length, 1, 'explicit stop uses verified tree termination when no controlled capability');
await sup4.shutdown({ terminate: false });

const adapter5 = new FakeAdapter({ createRunDir: true });
const sup5 = await makeSupervisor(adapter5);
const started5 = await sup5.startNewRun({ projectPath: project, idea: 'force stop' });
await sup5.waitForRun(started5.supervision.supervisionId, 1000);
const stopped5 = await sup5.stop(started5.supervision.supervisionId, { force: true });
same(stopped5.confirmed, true, 'force stop reports confirmed');
same(adapter5.commands.length, 0, 'force stop skips controlled commands');
same(adapter5.handles[0].politeCalls, 0, 'force stop skips polite signal');
same(adapter5.terminations.length, 1, 'force stop goes directly to verified tree termination');
await sup5.shutdown({ terminate: false });

const adapter6 = new FakeAdapter({ createRunDir: true });
const sup6 = await makeSupervisor(adapter6);
const started6 = await sup6.startNewRun({ projectPath: project, idea: 'identity mismatch' });
await sup6.waitForRun(started6.supervision.supervisionId, 1000);
adapter6.identityState = 'different';
const stopped6 = await sup6.stop(started6.supervision.supervisionId, { force: true });
same(stopped6.confirmed, false, 'identity mismatch refuses confirmed stop');
same(adapter6.terminations.length, 0, 'identity mismatch never invokes terminate');
same(stopped6.supervision.processState, 'termination_failed', 'identity refusal leaves retryable termination_failed state');
adapter6.handles[0].exit(0);
await sup6.shutdown({ terminate: false });

const adapter7 = new FakeAdapter({ createRunDir: true, runId: '20261222T120007Z-preserved' });
const sup7 = await makeSupervisor(adapter7);
const started7 = await sup7.startNewRun({ projectPath: project, idea: 'preserve background' });
await sup7.waitForRun(started7.supervision.supervisionId, 1000);
const preservedFormal = readFileSync(formalFile, 'utf8').length;
const preservedStateFile = path.join(runsDir, '20261222T120007Z-preserved', 'state.json');
const preservedBytes = readFileSync(preservedStateFile, 'utf8');
await sup7.shutdown({ terminate: false });
ok(adapter7.handles[0].alive && existsSync(supFile), 'preserve shutdown keeps owned process alive and record persisted');
const adapter7b = new FakeAdapter({ identityState: 'same', capabilities: { submitControlledCommand: false } });
const sup7b = await makeSupervisor(adapter7b);
const snap7b = await sup7b.snapshot();
const notice7 = snap7b.notices.find((item) => item.supervisionId === started7.supervision.supervisionId);
same(notice7?.kind, 'prior_run_alive', 'restart with same identity and confirmed ownership reports prior_run_alive');
same(notice7?.actionable, true, 'prior_run_alive is actionable');
const legacyStopped = await sup7b.stop(started7.supervision.supervisionId, { force: false });
same(legacyStopped.confirmed, true, 'legacy prior process stops only through fresh identity + verified terminate');
same(adapter7b.terminations.length, 1, 'legacy stop invokes adapter termination once');
same(adapter7b.launches.length, 0, 'restart recovery never spawns replacement run');
same(readFileSync(preservedStateFile, 'utf8'), preservedBytes, 'supervisor recovery/stop leaves formal state.json bytes untouched');
ok(preservedFormal > 0, 'formal fixture had state content');
await sup7b.shutdown({ terminate: false });
ok(!existsSync(supFile), 'clean supervisor shutdown removes metadata when no active record remains');

const adapter8 = new FakeAdapter({ createRunDir: true });
const sup8 = await makeSupervisor(adapter8);
const started8 = await sup8.startNewRun({ projectPath: project, idea: 'terminate on close' });
await sup8.waitForRun(started8.supervision.supervisionId, 1000);
await sup8.shutdown({ terminate: true });
same(adapter8.handles[0].alive, false, 'shutdown terminate:true stops active owned tree');
same(adapter8.terminations.length, 1, 'shutdown terminate:true uses verified termination');
ok(!existsSync(supFile), 'shutdown terminate:true removes clean metadata');

const recoveryDir = path.join(fakeDir, 'recovery'); mkdirSync(recoveryDir, { recursive: true });
const recoveryProject = path.join(recoveryDir, 'project'); mkdirSync(recoveryProject, { recursive: true });
const recoveryRuns = path.join(recoveryProject, 'runs');
const recoveryRunId = '20261222T120009Z-interrupted';
mkdirSync(path.join(recoveryRuns, recoveryRunId), { recursive: true });
const interruptedState = JSON.stringify({ seq: 7, status: 'running', updated_at: '2026-12-22T12:00:09.000Z' });
writeFileSync(path.join(recoveryRuns, recoveryRunId, 'state.json'), interruptedState, 'utf8');
writeFileSync(path.join(recoveryRuns, recoveryRunId, 'manifest.json'), '{}', 'utf8');
const maskPid = 999999;
const makeRecord = (overrides = {}) => ({
  version: 1, supervisionId: 'prior-record-1', projectPath: recoveryProject, ideaSummary: 'prior',
  argsSummary: ['-X', 'utf8', '-m', 'se', 'run', '--idea', '<idea:5 chars>'], pid: maskPid,
  identity: identityFor(maskPid, 'prior'), startedAt: '2026-12-22T12:00:08.000Z', runId: recoveryRunId,
  attribution: 'confirmed', attributionNote: 'new_run_directory_observed_after_owned_launch',
  processState: 'alive', exit: null, formalStatus: 'running', formalUpdatedAt: '2026-12-22T12:00:09.000Z', lastError: null, ...overrides,
});
const recoveryFile = path.join(recoveryDir, 'user-data', 'supervisor', 'supervisor.json');
jsonWrite(recoveryFile, { version: 1, records: [makeRecord()] });
const adapter9 = new FakeAdapter({ identityState: 'absent' });
const sup9 = await createRunSupervisor({ adapter: adapter9, supervisorFile: recoveryFile, ownershipTimeoutMs: 30, graceMs: 10, pollIntervalMs: 5 });
const notice9 = sup9.snapshot().notices.find((item) => item.supervisionId === 'prior-record-1');
same(notice9?.kind, 'prior_run_interrupted', 'absent old process with confirmed run yields prior_run_interrupted');
same(notice9?.actionable, false, 'interrupted notice is read-only/non-actionable');
same(readFileSync(path.join(recoveryRuns, recoveryRunId, 'state.json'), 'utf8'), interruptedState, 'interrupted reconciliation does not rewrite formal state');
same(adapter9.terminations.length, 0, 'interrupted reconciliation never kills anything');
await sup9.shutdown({ terminate: false });

jsonWrite(recoveryFile, { version: 1, records: [makeRecord()] });
const adapter10 = new FakeAdapter({ identityState: 'different' });
const sup10 = await createRunSupervisor({ adapter: adapter10, supervisorFile: recoveryFile, ownershipTimeoutMs: 30, graceMs: 10, pollIntervalMs: 5 });
const notice10 = sup10.snapshot().notices.find((item) => item.supervisionId === 'prior-record-1');
same(notice10?.kind, 'ownership_unconfirmed', 'reused PID identity mismatch yields ownership_unconfirmed');
same(notice10?.actionable, false, 'reused PID notice is non-actionable');
await expectCode(sup10.stop('prior-record-1', { force: true }), 'SUPERVISOR_CONFLICT', 'reused PID stop rejected before adapter termination');
same(adapter10.terminations.length, 0, 'reused PID is never terminated');
await sup10.shutdown({ terminate: false });

// ---- real Node adapter through RunSupervisor + cross-instance restart -----
if (!process.env.SE_VERIFY_FAKE_ONLY) {
const realRoot = path.join(tempRoot, 'real-restart'); mkdirSync(realRoot, { recursive: true });
const realProject = path.join(realRoot, 'project'); mkdirSync(realProject, { recursive: true });
const realChildMarker = path.join(realRoot, 'child.json');
const realRunId = '20261222T120010Z-realrestart';
const realEnv = { ...process.env, PYTHONPATH: fakePkg, SE_VERIFY_FAKE_RUN_ID: realRunId, SE_VERIFY_FAKE_CHILD_MARKER: realChildMarker };
const realSupFile = path.join(realRoot, 'user-data', 'supervisor', 'supervisor.json');
let realRootPid = null; let realChildPid = null;
const adapterA = await createNodeSeRuntimeAdapter({ cwd: worktree, pythonExecutable: pythonExe, env: realEnv });
const supA = await createRunSupervisor({ adapter: adapterA, supervisorFile: realSupFile, ownershipTimeoutMs: 8000, graceMs: 120, pollIntervalMs: 15 });
let adapterB = null; let supB = null;
try {
  const startedReal = await supA.startNewRun({ projectPath: realProject, idea: 'real tree persisted across supervisor instance' });
  realRootPid = startedReal.supervision.pid;
  const confirmedReal = await supA.waitForRun(startedReal.supervision.supervisionId, 6000);
  same(confirmedReal.attribution, 'confirmed', 'real fake CLI new run dir confirms ownership');
  same(confirmedReal.runId, realRunId, 'real process maps exact new run id');
  await waitUntil(() => existsSync(realChildMarker), 5000, 'real fake CLI child marker');
  const marker = JSON.parse(readFileSync(realChildMarker, 'utf8')); realChildPid = marker.child;
  same(marker.root, realRootPid, 'real worker root pid matches supervision record');
  ok(pidAlive(realRootPid) && pidAlive(realChildPid), 'real worker tree alive before supervisor preserve');
  const realStateFile = path.join(realProject, 'runs', realRunId, 'state.json');
  const realFormalBytes = readFileSync(realStateFile, 'utf8');
  await supA.shutdown({ terminate: false });
  ok(pidAlive(realRootPid) && pidAlive(realChildPid), 'supervisor preserve leaves real worker tree alive');
  ok(existsSync(realSupFile), 'supervisor preserve leaves persisted record');
  adapterB = await createNodeSeRuntimeAdapter({ cwd: worktree, pythonExecutable: pythonExe, env: realEnv });
  supB = await createRunSupervisor({ adapter: adapterB, supervisorFile: realSupFile, ownershipTimeoutMs: 2000, graceMs: 120, pollIntervalMs: 15 });
  const realNotice = supB.snapshot().notices.find((item) => item.supervisionId === startedReal.supervision.supervisionId);
  same(realNotice?.kind, 'prior_run_alive', 'fresh supervisor instance recognizes real alive prior tree');
  same(realNotice?.actionable, true, 'real prior_run_alive is actionable');
  const stoppedReal = await supB.stop(startedReal.supervision.supervisionId, { force: false });
  ok(stoppedReal.confirmed === true, 'fresh supervisor confirms stop of prior real tree', JSON.stringify(stoppedReal));
  await waitUntil(() => !pidAlive(realRootPid) && !pidAlive(realChildPid), 8000, 'both prior real tree processes gone');
  same(readFileSync(realStateFile, 'utf8'), realFormalBytes, 'real supervisor restart/stop does not modify formal state bytes');
  await supB.shutdown({ terminate: false });
  await adapterB.close?.(); adapterB = null;
  await adapterA.close?.();
  ok(!existsSync(realSupFile), 'real supervisor metadata cleaned after confirmed stop');
} finally {
  try { await supB?.shutdown({ terminate: false }); } catch {}
  try { await adapterB?.close?.(); } catch {}
  try { await supA.shutdown({ terminate: false }); } catch {}
  try { await adapterA.close?.(); } catch {}
  if (realRootPid) taskkill(realRootPid);
  if (realChildPid) taskkill(realChildPid);
}
}

// ---- HTTP service through real app-service and real RunSupervisor ----------
const httpProject = path.join(tempRoot, 'http-project'); mkdirSync(httpProject, { recursive: true });
const httpRuns = path.join(httpProject, 'runs');
let httpSeq = 0;
const httpAdapter = new FakeAdapter({ createRunDir: true, runId: '20261222T120011Z-http' });
const httpSupervisor = await createRunSupervisor({ adapter: httpAdapter, supervisorFile: path.join(tempRoot, 'http-supervisor', 'supervisor.json'), ownershipTimeoutMs: 120, graceMs: 25, pollIntervalMs: 5, idFactory: () => `http-sup-${++httpSeq}` });
const service = createAppService({ appInfo: { name: 'SE Verify', version: '1.2.3-verify', platform: 'win32' }, runsDir: httpRuns, assetsDir, secureCookies: false, supervisor: httpSupervisor });
const address = await service.start();
let cookie = '';
async function request(pathname, { method = 'GET', body, auth = true } = {}) {
  const headers = {};
  if (auth) headers.Cookie = cookie;
  if (method !== 'GET') headers.Origin = address.origin;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const response = await fetch(address.origin + pathname, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  const text = await response.text(); let json = null;
  try { json = JSON.parse(text); } catch {}
  return { status: response.status, json, text, headers: response.headers };
}
try {
  const boot = await fetch(address.bootstrapUrl, { redirect: 'manual' });
  same(boot.status, 303, 'HTTP bootstrap issues session redirect');
  const rawCookie = boot.headers.get('set-cookie');
  ok(typeof rawCookie === 'string' && rawCookie.length > 10, 'HTTP bootstrap returns Set-Cookie');
  cookie = rawCookie.split(';')[0];
  same((await request('/api/supervisor', { auth: false })).status, 401, 'unauthenticated supervisor endpoint rejected');
  const initial = await request('/api/supervisor');
  same(initial.status, 200, 'GET /api/supervisor succeeds');
  same(initial.json?.ok, true, 'GET /api/supervisor returns ApiSuccess');
  ok(initial.json.data.capabilities.startNewRun === true && initial.json.data.capabilities.resumeExistingRun === true, 'HTTP snapshot carries current adapter capabilities');
  ok(Array.isArray(initial.json.data.records) && initial.json.data.records.length === 0, 'HTTP snapshot starts with empty persisted records');

  const badStart = await request('/api/supervisor/runs', { method: 'POST', body: { projectPath: httpProject, idea: '' } });
  same(badStart.status, 400, 'POST /api/supervisor/runs rejects blank idea with 400');
  same(httpAdapter.launches.length, 0, 'invalid HTTP start does not launch');
  const startResponse = await request('/api/supervisor/runs', { method: 'POST', body: { projectPath: httpProject, idea: 'HTTP black-box run' } });
  ok([200, 202].includes(startResponse.status), 'POST /api/supervisor/runs returns 200/202', `${startResponse.status} ${startResponse.text}`);
  same(startResponse.json?.ok, true, 'HTTP start returns ApiSuccess');
  const httpId = startResponse.json.data.supervision.supervisionId;
  await waitUntil(async () => {
    const snap = await request('/api/supervisor');
    return snap.json?.data?.records?.some((item) => item.supervisionId === httpId && item.attribution === 'confirmed');
  }, 2000, 'HTTP snapshot attribution confirmed', 20);
  const conflictHttp = await request('/api/supervisor/runs', { method: 'POST', body: { projectPath: httpProject, idea: 'duplicate' } });
  same(conflictHttp.status, 409, 'HTTP conflicting start returns 409');
  same(conflictHttp.json?.error?.code, 'SUPERVISOR_CONFLICT', 'HTTP conflict preserves typed error code');
  same(httpAdapter.launches.length, 1, 'HTTP conflict did not launch second process');

  const badStop = await request(`/api/supervisor/processes/${httpId}/stop`, { method: 'POST', body: { force: 'yes' } });
  same(badStop.status, 400, 'HTTP stop rejects non-boolean force');
  same(httpAdapter.terminations.length, 0, 'invalid HTTP stop never terminates');
  const badPause = await request(`/api/supervisor/processes/${httpId}/pause`, { method: 'POST', body: { kill_running: true } });
  same(badPause.status, 400, 'HTTP pause rejects kill_running:true');
  same(httpAdapter.commands.length, 0, 'rejected HTTP pause never forwards command');
  const pauseHttp = await request(`/api/supervisor/processes/${httpId}/pause`, { method: 'POST', body: { kill_running: false } });
  ok([200, 202].includes(pauseHttp.status), 'HTTP ordinary pause returns 200/202', `${pauseHttp.status} ${pauseHttp.text}`);
  same(pauseHttp.json?.ok, true, 'HTTP pause returns ApiSuccess');
  same(httpAdapter.commands.length, 1, 'HTTP pause forwards one controlled command');
  same(JSON.stringify(httpAdapter.commands[0].command), JSON.stringify({ type: 'pause', kill_running: false }), 'HTTP pause forwards kill_running:false');
  ok(httpAdapter.handles[0].alive, 'HTTP ordinary pause keeps process alive');

  const resumeRouteId = '20261222T120012Z-httpresume';
  const resumeHttp = await request(`/api/supervisor/runs/${resumeRouteId}/resume`, { method: 'POST', body: {} });
  ok([200, 202].includes(resumeHttp.status), 'HTTP resume returns 200/202', `${resumeHttp.status} ${resumeHttp.text}`);
  same(resumeHttp.json?.data?.resumed, true, 'HTTP resume reports resumed true');
  same(resumeHttp.json?.data?.runId, resumeRouteId, 'HTTP resume preserves run id');
  same(httpAdapter.resumes.join(','), resumeRouteId, 'HTTP resume delegates exact run id to adapter');
  same(httpAdapter.launches.length, 1, 'HTTP resume never launches new run');

  const stopHttp = await request(`/api/supervisor/processes/${httpId}/stop`, { method: 'POST', body: { force: true } });
  ok([200, 202].includes(stopHttp.status), 'HTTP force stop returns 200/202', `${stopHttp.status} ${stopHttp.text}`);
  same(stopHttp.json?.data?.confirmed, true, 'HTTP force stop reports confirmed');
  same(stopHttp.json?.data?.supervision?.processState, 'exited', 'HTTP stop returns exited record');
  same(httpAdapter.terminations.length, 1, 'HTTP force stop invokes verified termination once');
  same((await request(`/api/supervisor/processes/not-a-real-id/stop`, { method: 'POST', body: { force: true } })).status, 404, 'HTTP unknown supervision returns 404');
} finally {
  await service.close();
  await httpSupervisor.shutdown({ terminate: false });
}

const capProject = path.join(tempRoot, 'http-cap-project'); mkdirSync(capProject, { recursive: true });
const capAdapter = new FakeAdapter({ createRunDir: true, capabilities: { resumeExistingRun: false, submitControlledCommand: false } });
const capSupervisor = await createRunSupervisor({ adapter: capAdapter, supervisorFile: path.join(tempRoot, 'http-cap-supervisor', 'supervisor.json'), ownershipTimeoutMs: 120, graceMs: 25, pollIntervalMs: 5 });
const capService = createAppService({ appInfo: { name: 'SE Verify', version: '1.2.3-verify', platform: 'win32' }, runsDir: path.join(capProject, 'runs'), assetsDir, secureCookies: false, supervisor: capSupervisor });
const capAddress = await capService.start();
try {
  const bootstrap = await fetch(capAddress.bootstrapUrl, { redirect: 'manual' });
  const capCookie = bootstrap.headers.get('set-cookie').split(';')[0];
  const capRequest = async (pathname, options = {}) => {
    const headers = { Cookie: capCookie }; if ((options.method ?? 'GET') !== 'GET') headers.Origin = capAddress.origin; if (options.body !== undefined) headers['Content-Type'] = 'application/json';
    const response = await fetch(capAddress.origin + pathname, { method: options.method ?? 'GET', headers, body: options.body === undefined ? undefined : JSON.stringify(options.body) });
    return { status: response.status, json: await response.json().catch(() => null) };
  };
  const startedCap = await capRequest('/api/supervisor/runs', { method: 'POST', body: { projectPath: capProject, idea: 'capabilities false over HTTP' } });
  ok([200, 202].includes(startedCap.status), 'capability-limited HTTP start succeeds', JSON.stringify(startedCap));
  const capId = startedCap.json.data.supervision.supervisionId;
  await waitUntil(async () => (await capRequest('/api/supervisor')).json?.data?.records?.some((item) => item.supervisionId === capId && item.attribution === 'confirmed'), 2000, 'capability-limited run attributed');
  const capResume = await capRequest('/api/supervisor/runs/20261222T120013Z-unavailable/resume', { method: 'POST', body: {} });
  same(capResume.status, 409, 'HTTP resume with capability false returns 409');
  same(capResume.json?.error?.code, 'CAPABILITY_UNAVAILABLE', 'HTTP unavailable resume returns typed error');
  const capPause = await capRequest(`/api/supervisor/processes/${capId}/pause`, { method: 'POST', body: { kill_running: false } });
  same(capPause.status, 409, 'HTTP pause with capability false returns 409');
  same(capPause.json?.error?.code, 'CAPABILITY_UNAVAILABLE', 'HTTP unavailable pause returns typed error');
  ok(capAdapter.handles[0].alive, 'HTTP unavailable pause leaves process tree alive');
  same(capAdapter.terminations.length, 0, 'HTTP unavailable pause never kills');
  same(capAdapter.launches.length, 1, 'HTTP unavailable resume/pause never spawn replacement');
  await capRequest(`/api/supervisor/processes/${capId}/stop`, { method: 'POST', body: { force: true } });
} finally {
  await capService.close();
  await capSupervisor.shutdown({ terminate: false });
}

// ---- last: non-actionable unconfirmed ownership must not authorize a kill --
const unconfirmedDir = path.join(recoveryDir, 'unconfirmed'); mkdirSync(unconfirmedDir, { recursive: true });
const unconfirmedFile = path.join(unconfirmedDir, 'supervisor.json');
jsonWrite(unconfirmedFile, { version: 1, records: [makeRecord({ supervisionId: 'prior-unconfirmed', attribution: 'unconfirmed', attributionNote: 'startup_timeout' })] });
const adapter11 = new FakeAdapter({ identityState: 'same' });
const sup11 = await createRunSupervisor({ adapter: adapter11, supervisorFile: unconfirmedFile, ownershipTimeoutMs: 30, graceMs: 10, pollIntervalMs: 5 });
const notice11 = sup11.snapshot().notices.find((item) => item.supervisionId === 'prior-unconfirmed');
same(notice11?.kind, 'ownership_unconfirmed', 'alive but unconfirmed attribution yields ownership_unconfirmed');
same(notice11?.actionable, false, 'unconfirmed ownership notice is explicitly non-actionable');
await expectCode(sup11.stop('prior-unconfirmed', { force: true }), 'SUPERVISOR_CONFLICT', 'non-actionable ownership_unconfirmed refuses stop even when identity matches');
same(adapter11.terminations.length, 0, 'ownership_unconfirmed never terminates a matching process');
await sup11.shutdown({ terminate: false });

console.log(`NODE PROBE PASS (${passes} checks)`);
"""
ELECTRON_PROBE = r"""
import fs from 'node:fs';
import { existsSync, readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import path from 'node:path';
import process from 'node:process';
import { createRequire } from 'node:module';
import { spawn, spawnSync } from 'node:child_process';
import { pathToFileURL } from 'node:url';

const [worktree, desktop, pythonExe, fakePkg, tempRoot, progressFile] = process.argv.slice(2);
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
let passes = 0;
class ElectronFailure extends Error {}
function ok(condition, label, detail = '') {
  if (!condition) throw new ElectronFailure(`${label}${detail ? ': ' + detail : ''}`);
  passes += 1; console.log(`ok - ${label}`);
}
function same(actual, expected, label) { ok(actual === expected, label, `expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`); }
function pidAlive(pid) { try { process.kill(pid, 0); return true; } catch { return false; } }
function killTree(pid) {
  if (process.platform !== 'win32' || !Number.isInteger(pid) || pid <= 0) return;
  spawnSync('taskkill.exe', ['/PID', String(pid), '/T', '/F'], { stdio: 'ignore', windowsHide: true });
}
function writeProgress(data) { writeFileSync(progressFile, JSON.stringify(data, null, 2), 'utf8'); }
async function waitUntil(predicate, timeoutMs, label, intervalMs = 40) {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    if (await predicate()) return;
    if (Date.now() >= deadline) throw new ElectronFailure(`timeout waiting for ${label}`);
    await delay(intervalMs);
  }
}

const playwright = await import(pathToFileURL(path.join(desktop, 'node_modules/playwright-core/index.mjs')).href);
const { _electron: electron } = playwright;
const electronBinary = String(createRequire(path.join(desktop, 'package.json'))('electron'));
const electronEnv = { ...process.env };
delete electronEnv.ELECTRON_RUN_AS_NODE;
delete electronEnv.NODE_ENV_ELECTRON_VITE;
delete electronEnv.ELECTRON_RENDERER_URL;
const root = path.join(tempRoot, 'electron');
const userData = path.join(root, 'user-data');
const project = path.join(root, 'project');
const childMarker = path.join(root, 'child.json');
const runId = '20261222T120014Z-electron';
mkdirSync(project, { recursive: true });
Object.assign(electronEnv, {
  SE_DESKTOP_USER_DATA_DIR: userData,
  SE_DESKTOP_RUNS_DIR: path.join(root, 'published-runs'),
  SE_PYTHON: pythonExe,
  PYTHONPATH: fakePkg,
  SE_VERIFY_FAKE_RUN_ID: runId,
  SE_VERIFY_FAKE_CHILD_MARKER: childMarker,
  SE_VERIFY_FAKE_RUNS_DIR: path.join(project, 'runs'),
});
const progress = { electronPid: null, rootPid: null, grandchildPid: null };
writeProgress(progress);
let electronApp = null;
let page = null;
let completed = false;
let rootPid = null;
let childPid = null;
try {
  electronApp = await electron.launch({ executablePath: electronBinary, args: [desktop], cwd: desktop, env: electronEnv, timeout: 35000 });
  progress.electronPid = electronApp.process().pid; writeProgress(progress);
  page = await electronApp.firstWindow({ timeout: 35000 });
  await page.waitForLoadState('domcontentloaded');
  const api = async (method, route, body) => page.evaluate(async (req) => {
    const options = { method: req.method, headers: {} };
    if (req.body !== undefined) { options.headers['Content-Type'] = 'application/json'; options.body = JSON.stringify(req.body); }
    const response = await fetch(req.route, options);
    const text = await response.text(); let json = null;
    try { json = JSON.parse(text); } catch {}
    return { status: response.status, json, text };
  }, { method, route, body });
  let initial = null;
  await waitUntil(async () => {
    try { initial = await api('GET', '/api/supervisor'); return initial.status === 200 && initial.json?.ok === true; } catch { return false; }
  }, 20000, 'Electron authenticated /api/supervisor ready', 150);
  const caps = initial.json.data.capabilities;
  same(caps.startNewRun, true, 'Electron real runtime advertises startNewRun');
  same(caps.resumeExistingRun, false, 'Electron real runtime exposes no resume capability');
  same(caps.submitControlledCommand, false, 'Electron real runtime exposes no controlled-command capability');
  same(caps.terminateProcessTree, true, 'Electron real runtime advertises verified tree termination');
  same(initial.json.data.records.length, 0, 'Electron starts with clean supervisor records');

  const started = await api('POST', '/api/supervisor/runs', { projectPath: project, idea: 'Electron real process close acceptance' });
  ok([200, 202].includes(started.status), 'Electron POST /api/supervisor/runs succeeds', `${started.status} ${started.text}`);
  const supervisionId = started.json.data.supervision.supervisionId;
  rootPid = started.json.data.supervision.pid; progress.rootPid = rootPid; writeProgress(progress);
  let confirmed = null;
  await waitUntil(async () => {
    const snap = await api('GET', '/api/supervisor');
    confirmed = snap.json?.data?.records?.find((item) => item.supervisionId === supervisionId);
    return confirmed?.attribution === 'confirmed' && confirmed?.runId === runId;
  }, 20000, 'Electron real worker run attribution', 100);
  same(confirmed.processState, 'alive', 'Electron record tracks alive real worker');
  same(confirmed.formalStatus, 'running', 'Electron record reads formal running state without mutation');
  await waitUntil(() => existsSync(childMarker), 5000, 'Electron real worker child marker');
  const marker = JSON.parse(readFileSync(childMarker, 'utf8'));
  childPid = marker.child; progress.grandchildPid = childPid; writeProgress(progress);
  same(marker.root, rootPid, 'Electron marker root PID equals supervised PID');
  ok(pidAlive(rootPid) && pidAlive(childPid), 'Electron real worker root and grandchild alive');
  const formalFile = path.join(project, 'runs', runId, 'state.json');
  const formalBytes = readFileSync(formalFile, 'utf8');
  const supervisorFile = path.join(userData, 'supervisor', 'supervisor.json');
  ok(existsSync(supervisorFile), 'Electron supervisor metadata persisted under isolated userData');
  ok(!existsSync(path.join(project, 'runs', 'supervisor.json')), 'Electron supervisor metadata is not inside project runs');

  await electronApp.evaluate(({ dialog }) => {
    globalThis.__seVerifyChoice = 0;
    globalThis.__seVerifyDialogCalls = [];
    dialog.showMessageBoxSync = () => {
      globalThis.__seVerifyDialogCalls.push(globalThis.__seVerifyChoice);
      return globalThis.__seVerifyChoice;
    };
  });
  const choose = async (value) => electronApp.evaluate(({ dialog: _dialog }, choice) => { globalThis.__seVerifyChoice = choice; }, value);
  const dialogCalls = async () => electronApp.evaluate(() => globalThis.__seVerifyDialogCalls);
  const windowFlags = async () => electronApp.evaluate(({ BrowserWindow }) => {
    const wins = BrowserWindow.getAllWindows(); const w = wins[0];
    return { count: wins.length, visible: w ? w.isVisible() : false, destroyed: w ? w.isDestroyed() : true };
  });
  const closeWindow = async () => electronApp.evaluate(({ BrowserWindow }) => {
    const w = BrowserWindow.getAllWindows()[0]; if (!w) throw new Error('no main window'); w.close();
  });

  // Choice 0: minimize to background; service, supervisor, process tree all survive.
  await choose(0);
  await closeWindow();
  await waitUntil(async () => (await windowFlags()).visible === false, 5000, 'window hides for minimize choice');
  same((await api('GET', '/api/supervisor')).status, 200, 'hidden Electron window keeps authenticated service alive');
  ok(pidAlive(rootPid) && pidAlive(childPid), 'minimize-to-background keeps real worker tree alive');
  same(JSON.stringify(await dialogCalls()), JSON.stringify([0]), 'Electron close dialog invoked with minimize choice result');
  const second = spawn(electronBinary, [desktop], { cwd: desktop, env: electronEnv, stdio: 'ignore', windowsHide: true });
  const secondExit = await Promise.race([
    new Promise((resolve) => second.once('exit', (code, signal) => resolve({ code, signal }))),
    delay(12000).then(() => ({ code: 'timeout', signal: null })),
  ]);
  if (secondExit.code === 'timeout') second.kill();
  same(secondExit.code, 0, 'second Electron instance exits cleanly under single-instance lock');
  await waitUntil(async () => (await windowFlags()).visible === true, 8000, 'second launch restores hidden main window');
  ok(pidAlive(rootPid) && pidAlive(childPid), 'second-instance restore leaves owned process tree alive');

  // Choice 2: cancel; window remains and no stop is attempted.
  await choose(2);
  await closeWindow();
  await delay(250);
  same((await windowFlags()).visible, true, 'cancel close leaves window visible');
  ok(pidAlive(rootPid) && pidAlive(childPid), 'cancel close leaves worker tree alive');
  same(JSON.stringify(await dialogCalls()), JSON.stringify([0, 2]), 'cancel recorded as non-actionable dialog choice');

  // Choice 1: stop-and-exit must actually close app, kill root+grandchild, clean metadata, preserve state.json.
  await choose(1);
  const closedPromise = new Promise((resolve) => electronApp.once('close', () => resolve(true)));
  await closeWindow();
  // Capture the synchronous dialog result while the main process is still inspectable.
  same(JSON.stringify(await dialogCalls()), JSON.stringify([0, 2, 1]), 'stop-and-exit dialog choice recorded before exit');
  const closed = await Promise.race([closedPromise, delay(18000).then(() => false)]);
  if (!closed) {
    let diagnostic = null;
    try { diagnostic = await api('GET', '/api/supervisor'); } catch (error) { diagnostic = { error: String(error) }; }
    throw new ElectronFailure(`Electron remained open after stop-and-exit; snapshot=${JSON.stringify(diagnostic?.json?.data ?? diagnostic)} dialogs=${JSON.stringify(await dialogCalls().catch(() => null))} rootAlive=${pidAlive(rootPid)} childAlive=${pidAlive(childPid)}`);
  }
  ok(true, 'Electron closes after user chooses stop-and-exit');
  progress.electronPid = null;
  await waitUntil(() => !pidAlive(rootPid) && !pidAlive(childPid), 9000, 'Electron stop-and-exit removes root and grandchild');
  ok(!pidAlive(rootPid) && !pidAlive(childPid), 'Electron exit leaves no root or grandchild process behind');
  ok(!existsSync(supervisorFile), 'confirmed Electron exit cleans supervisor metadata');
  same(readFileSync(formalFile, 'utf8'), formalBytes, 'Electron exit leaves formal state.json bytes unchanged');
  console.log(`ELECTRON PROBE PASS (${passes} checks)`);
  completed = true;
  progress.rootPid = null; progress.grandchildPid = null; writeProgress(progress);
} finally {
  if (!completed) {
    if (progress.electronPid) killTree(progress.electronPid);
    if (rootPid) killTree(rootPid);
    if (childPid) killTree(childPid);
  }
}
"""


class VerificationError(RuntimeError):
    pass


def emit(text: str = "") -> None:
    try:
        print(text, flush=True)
    except UnicodeEncodeError:
        print(text.encode("ascii", "backslashreplace").decode("ascii"), flush=True)


def run_command(
    args: list[str], cwd: Path, timeout: int, extra_env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env["NO_COLOR"] = "1"
    if extra_env:
        env.update(extra_env)
    emit("$ " + " ".join(args))
    try:
        return subprocess.run(
            args,
            cwd=str(cwd),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        out = (
            exc.stdout
            if isinstance(exc.stdout, str)
            else (exc.stdout or b"").decode("utf-8", "replace")
        )
        raise VerificationError(f"TIMEOUT after {timeout}s: {args[0]} ...\n{out[-6000:]}") from exc


def checked(
    label: str, args: list[str], cwd: Path, timeout: int, extra_env: dict[str, str] | None = None
) -> str:
    result = run_command(args, cwd, timeout, extra_env)
    if result.returncode != 0:
        tail = result.stdout[-9000:]
        raise VerificationError(f"{label} failed (exit {result.returncode})\n{tail}")
    emit(f"PASS {label} (exit {result.returncode})")
    if result.stdout.strip():
        lines = [line for line in result.stdout.splitlines() if line.strip()]
        for line in lines[-4:]:
            emit("  " + line)
    return result.stdout


def preflight(worktree: Path) -> None:
    required = {
        "src/shared/supervisor-contract.ts": [
            "RuntimeCapabilities",
            "SupervisionRecord",
            "prior_run_alive",
            "prior_run_interrupted",
            "ownership_unconfirmed",
            "parseSupervisorStopRequest",
            "parseSupervisorPauseRequest",
        ],
        "src/ui/server/runtime-adapter.ts": [
            "export interface RuntimeAdapter",
            "createNodeSeRuntimeAdapter",
            "terminateTree",
            "inspectIdentity",
        ],
        "src/ui/server/run-supervisor.ts": [
            "export class RunSupervisor",
            "createRunSupervisor",
            "startNewRun",
            "resumeExistingRun",
            "stop(",
            "pause(",
            "shutdown",
        ],
        "src/ui/server/app-service.ts": [
            "supervisor?:",
            "RunSupervisorPort",
            "parts[0] === 'supervisor'",
            "parseSupervisorStopRequest",
            "parseSupervisorPauseRequest",
        ],
        "src/desktop/src/main/index.ts": [
            "createRunSupervisor",
            "showMessageBoxSync",
            "before-quit",
            "activeSupervisions",
        ],
    }
    missing: list[str] = []
    for rel, needles in required.items():
        path = worktree / rel
        if not path.is_file():
            missing.append(f"{rel} (file absent)")
            continue
        text = path.read_text(encoding="utf-8")
        for needle in needles:
            if needle not in text:
                missing.append(f"{rel} lacks {needle!r}")
    if missing:
        raise VerificationError(
            "public supervisor surfaces missing:\n  - " + "\n  - ".join(missing)
        )
    for tool in ["ruff", "mypy", "pytest"]:
        probe = run_command([PYTHON, "-m", tool, "--version"], worktree, 20)
        if probe.returncode != 0:
            emit(f"NOTE python -m {tool} unavailable: {probe.stdout.strip()[:160]}")
    emit("PASS preflight public surfaces and notice kinds present")


def ensure_build(worktree: Path, skip_build: bool) -> None:
    if skip_build:
        emit("SKIP build (--skip-build)")
        return
    checked(
        "UI build",
        ["npm.cmd" if IS_WINDOWS else "npm", "--prefix", str(worktree / "src/ui"), "run", "build"],
        worktree,
        300,
    )
    checked(
        "desktop build",
        [
            "npm.cmd" if IS_WINDOWS else "npm",
            "--prefix",
            str(worktree / "src/desktop"),
            "run",
            "build",
        ],
        worktree,
        300,
    )


def run_js(
    label: str, source: str, temp: Path, args: list[str], timeout: int, worktree: Path
) -> str:
    path = temp / f"{label}.mjs"
    path.write_text(source, encoding="utf-8")
    result = run_command(["node", str(path), *args], worktree, timeout)
    if result.returncode != 0:
        emit(result.stdout[-14000:])
        raise VerificationError(f"{label} probe failed (exit {result.returncode})")
    tail = [line for line in result.stdout.splitlines() if line.strip()]
    passes = sum(1 for line in tail if line.startswith("ok - "))
    emit(f"PASS {label} probe: {passes} checks")
    for line in tail[-8:]:
        emit("  " + line)
    return result.stdout


def taskkill_tree(pid: int | str | None) -> None:
    if not IS_WINDOWS or pid is None:
        return
    try:
        numeric = int(pid)
    except (TypeError, ValueError):
        return
    if numeric <= 0:
        return
    subprocess.run(
        ["taskkill", "/PID", str(numeric), "/T", "/F"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )


def cleanup_reported_procs(path: Path) -> None:
    if not path.is_file():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    for key in ("grandchildPid", "rootPid", "electronPid"):
        taskkill_tree(data.get(key))


def run_gates(worktree: Path, skip_gates: bool) -> None:
    if skip_gates:
        emit("SKIP Python/repository gates (--skip-gates)")
        return
    checked(
        "desktop typecheck",
        [
            "npm.cmd" if IS_WINDOWS else "npm",
            "--prefix",
            str(worktree / "src/desktop"),
            "run",
            "typecheck",
        ],
        worktree,
        300,
    )
    checked(
        "desktop tests",
        ["npm.cmd" if IS_WINDOWS else "npm", "--prefix", str(worktree / "src/desktop"), "test"],
        worktree,
        300,
    )
    checked(
        "UI tests",
        ["npm.cmd" if IS_WINDOWS else "npm", "--prefix", str(worktree / "src/ui"), "test"],
        worktree,
        300,
    )
    checked("ruff", [PYTHON, "-m", "ruff", "check", "src"], worktree, 180)
    checked("mypy", [PYTHON, "-m", "mypy", "src"], worktree, 300)
    checked("full pytest", [PYTHON, "-m", "pytest"], worktree, 1200)
    emit(
        "NOTE verifier authored by a non-implementer; record mutation-red/restored-green in DEVLOG per D-098."
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--worktree", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--stage", choices=["all", "node", "electron"], default="all")
    parser.add_argument("--skip-build", action="store_true")
    parser.add_argument("--skip-gates", action="store_true")
    parser.add_argument("--keep-temp", action="store_true")
    ns = parser.parse_args()
    worktree = ns.worktree.resolve()
    emit(f"== V2-06 / #233 independent verify: {worktree} ==")
    # Do not use tempfile.mkdtemp here: its restrictive DACL conflicts with the Windows DSH
    # sandbox identity. A normally-created unique workspace directory inherits writable ACLs.
    temp = worktree / f".verify-233-{os.getpid()}-{time.time_ns()}"
    temp.mkdir()
    progress_file = temp / "electron-processes.json"
    ok = False
    try:
        preflight(worktree)
        if ns.stage in ("all", "node", "electron"):
            ensure_build(worktree, ns.skip_build)
        fake_pkg = temp / "fake_py"
        package = fake_pkg / "se"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("", encoding="utf-8")
        (package / "__main__.py").write_text(FAKE_CLI, encoding="utf-8")
        assets = temp / "assets"
        assets.mkdir()
        (assets / "index.html").write_text(
            '<!doctype html><meta charset="utf-8"><title>verify</title><div id="root"></div>',
            encoding="utf-8",
        )
        if ns.stage in ("all", "node"):
            run_js(
                "node-probe",
                NODE_PROBE,
                temp,
                [str(worktree), PYTHON, str(temp), str(fake_pkg), str(assets)],
                240,
                worktree,
            )
        if ns.stage in ("all", "electron"):
            desktop = worktree / "src/desktop"
            if not (desktop / "out/main/index.js").is_file():
                raise VerificationError(
                    "built Electron main missing; run npm --prefix src/desktop run build"
                )
            if (
                not (desktop / "node_modules/playwright-core/index.mjs").is_file()
                or not (desktop / "node_modules/electron").is_dir()
            ):
                raise VerificationError("desktop node_modules missing electron/playwright-core")
            run_js(
                "electron-probe",
                ELECTRON_PROBE,
                temp,
                [str(worktree), str(desktop), PYTHON, str(fake_pkg), str(temp), str(progress_file)],
                120,
                worktree,
            )
        run_gates(worktree, ns.skip_gates)
        ok = True
        emit("VERIFY PASS ticket #233")
        return 0
    except VerificationError as exc:
        emit(f"VERIFY FAIL: {exc}")
        return 1
    finally:
        cleanup_reported_procs(progress_file)
        # The Electron probe writes electronPid at launch; kill any hung test shell before removing temp.
        if not ns.keep_temp:
            for attempt in range(5):
                try:
                    shutil.rmtree(temp)
                    break
                except OSError:
                    time.sleep(0.4)
        else:
            emit(f"kept temp: {temp}")
        emit("VERIFY RESULT: " + ("GREEN" if ok else "RED"))


if __name__ == "__main__":
    raise SystemExit(main())
