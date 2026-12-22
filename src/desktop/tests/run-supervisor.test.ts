import { mkdtempSync, mkdirSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { createRunSupervisor, type RunSupervisor } from '../../ui/server/run-supervisor.ts';
import type { RuntimeAdapter, RuntimeProcessHandle, RuntimeLaunchRequest, ControlledCommandResult } from '../../ui/server/runtime-adapter.ts';
import { SupervisorError, type ProcessExit, type ProcessIdentity, type ProcessIdentityState, type RuntimeCapabilities, type RuntimeCapabilityEvidence } from '../../shared/supervisor-contract.ts';
import type { HumanCommand } from '../../shared/app-contract.ts';

const RUN_A = '11111111-1111-4111-8111-111111111111';
const RUN_B = '22222222-2222-4222-8222-222222222222';
const roots: string[] = [];
const supervisors: RunSupervisor[] = [];
const temp = (): string => { const path = mkdtempSync(join(tmpdir(), 'se-sup-')); roots.push(path); return path; };
const wait = (ms = 30): Promise<void> => new Promise((done) => setTimeout(done, ms));
afterEach(async () => { for (const supervisor of supervisors.splice(0)) await supervisor.shutdown({ terminate: true }).catch(() => undefined); for (const path of roots.splice(0)) rmSync(path, { recursive: true, force: true }); });

class FakeHandle implements RuntimeProcessHandle {
  readonly identity: ProcessIdentity;
  alive = true;
  childAlive = false;
  politeCalls = 0;
  constructor(readonly pid: number, private readonly log: string[], public politeWorks = false) {
    this.identity = { pid, createdAt: '2026-01-01T00:00:00.000Z', commandLine: 'fixture se run --idea x', kind: process.platform === 'win32' ? 'windows' : 'posix', processGroupId: process.platform === 'win32' ? null : pid };
  }
  private readonly listeners = new Set<(exit: ProcessExit) => void>();
  onExit(listener: (exit: ProcessExit) => void): () => void { this.listeners.add(listener); return () => this.listeners.delete(listener); }
  politeStop(): void { this.politeCalls += 1; this.log.push('polite'); if (this.politeWorks) this.exit(0); }
  async treeAlive(): Promise<boolean> { return this.alive || this.childAlive; }
  close(): void { this.alive = false; this.childAlive = false; }
  exit(code: number | null): void {
    if (!this.alive) return;
    this.alive = false;
    const exit = { code, signal: null, exitedAt: '2026-01-01T00:00:01.000Z' };
    for (const listener of this.listeners) listener(exit);
  }
}

class FakeAdapter implements RuntimeAdapter {
  readonly name = 'fixture-adapter';
  readonly capabilities: RuntimeCapabilities;
  readonly evidence: RuntimeCapabilityEvidence = { adapter: this.name, probedAt: '2026-01-01T00:00:00.000Z', detail: 'fixture' };
  readonly handles = new Map<number, FakeHandle>();
  readonly states = new Map<number, ProcessIdentityState>();
  readonly log: string[] = [];
  readonly controlCalls: Array<{ runId: string; command: HumanCommand }> = [];
  readonly resumeCalls: string[] = [];
  launchCalls = 0;
  terminateCalls = 0;
  nextPid = 4100;
  nextRun = 0;
  politeWorks = false;
  onLaunch?: (handle: FakeHandle, request: RuntimeLaunchRequest) => void;
  constructor(overrides: Partial<RuntimeCapabilities> = {}) {
    this.capabilities = { startNewRun: true, resumeExistingRun: false, submitControlledCommand: false, terminateProcessTree: true, ...overrides };
  }
  async launchNewRun(request: RuntimeLaunchRequest): Promise<RuntimeProcessHandle> {
    this.launchCalls += 1; this.log.push('launch');
    const handle = new FakeHandle(this.nextPid++, this.log, this.politeWorks);
    this.handles.set(handle.pid, handle);
    this.onLaunch?.(handle, request);
    return handle;
  }
  async inspectIdentity(identity: ProcessIdentity): Promise<ProcessIdentityState> {
    const explicit = this.states.get(identity.pid);
    if (explicit !== undefined) return explicit;
    const handle = this.handles.get(identity.pid);
    return handle === undefined ? 'absent' : await handle.treeAlive() ? 'same' : 'absent';
  }
  async terminateTree(identity: ProcessIdentity): Promise<{ confirmed: boolean; detail: string }> {
    this.terminateCalls += 1; this.log.push('terminate');
    if (this.states.has(identity.pid)) {
      if (this.states.get(identity.pid) !== 'same') return { confirmed: false, detail: 'identity mismatch' };
      this.states.set(identity.pid, 'absent');
      return { confirmed: true, detail: 'fixture tree killed' };
    }
    const handle = this.handles.get(identity.pid);
    if (handle === undefined) return { confirmed: false, detail: 'no handle' };
    handle.exit(1);
    return { confirmed: true, detail: 'fixture handle exited' };
  }
  async submitControlledCommand(runId: string, command: HumanCommand): Promise<ControlledCommandResult> {
    this.controlCalls.push({ runId, command }); this.log.push('control');
    return { accepted: true, detail: 'fake accepted, process deliberately still alive' };
  }
  async resumeExistingRun(runId: string): Promise<{ detail: string }> { this.resumeCalls.push(runId); return { detail: 'fixture resumed' }; }
}

function materialize(supervisorId: string, project: string, runs?: string): void {
  const runsRoot = runs ?? join(project, 'runs');
  const dir = join(runsRoot, supervisorId);
  mkdirSync(dir, { recursive: true });
  writeFileSync(join(dir, 'manifest.json'), JSON.stringify({ run_id: supervisorId }));
  writeFileSync(join(dir, 'state.json'), JSON.stringify({ run_id: supervisorId, status: 'running', updated_at: '2026-01-01T00:00:00.000Z' }));
}

async function setup(options: { caps?: Partial<RuntimeCapabilities>; supervisorFile?: string; timeout?: number; grace?: number; adapter?: FakeAdapter; materialize?: boolean } = {}) {
  const root = temp();
  const project = join(root, 'project'); mkdirSync(project);
  const adapter = options.adapter ?? new FakeAdapter(options.caps);
  if (options.materialize ?? true) adapter.onLaunch = () => materialize(adapter.nextRun === 0 ? RUN_A : RUN_B, project);
  const supervisor = await createRunSupervisor({ adapter, supervisorFile: options.supervisorFile ?? join(root, 'userdata', 'supervisor', 'supervisor.json'), runsResolver: (p) => join(p, 'runs'), ownershipTimeoutMs: options.timeout ?? 60, graceMs: options.grace ?? 15, pollIntervalMs: 5, idFactory: () => RUN_A });
  supervisors.push(supervisor);
  void adapter.nextRun;
  return { root, project, adapter, supervisor };
}

describe('trusted run supervisor', () => {
  it('attributes the single new run in the project and enforces per-project exclusivity', async () => {
    const { project, adapter, supervisor } = await setup();
    const started = await supervisor.startNewRun({ projectPath: project, idea: 'demo idea' });
    const confirmed = await supervisor.waitForRun(started.supervision.supervisionId, 500);
    expect(confirmed.attribution).toBe('confirmed');
    expect(confirmed.runId).toBe(RUN_A);
    expect(confirmed.formalStatus).toBe('running');
    await expect(supervisor.startNewRun({ projectPath: `${project}/.`, idea: 'second' })).rejects.toMatchObject({ code: 'SUPERVISOR_CONFLICT' });
    expect(adapter.launchCalls).toBe(1);
    expect(adapter.terminateCalls).toBe(0);
  });

  it('never guesses an unconfirmed run when no directory appears, but can stop its owned process', async () => {
    const { project, adapter, supervisor } = await setup({ materialize: false });
    const started = await supervisor.startNewRun({ projectPath: project, idea: 'no directory' });
    const pending = await supervisor.waitForRun(started.supervision.supervisionId, 500);
    expect(pending.attribution).toBe('unconfirmed');
    expect(pending.runId).toBeNull();
    expect(pending.attributionNote).toBe('startup_timeout');
    expect(adapter.log).not.toContain('terminate');
    const stopped = await supervisor.stop(started.supervision.supervisionId, { force: true });
    expect(stopped.confirmed).toBe(true);
    expect(adapter.terminateCalls).toBe(1);
  });

  it('refuses ambiguous ownership when two run directories appear after launch', async () => {
    const root = temp(); const project = join(root, 'project'); mkdirSync(project);
    const adapter = new FakeAdapter();
    adapter.onLaunch = () => { materialize(RUN_A, project); materialize(RUN_B, project); };
    const supervisor = await createRunSupervisor({ adapter, supervisorFile: join(root, 'state.json'), runsResolver: (p) => join(p, 'runs'), ownershipTimeoutMs: 500, pollIntervalMs: 5 });
    supervisors.push(supervisor);
    const started = await supervisor.startNewRun({ projectPath: project, idea: 'two' });
    const result = await supervisor.waitForRun(started.supervision.supervisionId, 500);
    expect(result.attribution).toBe('unconfirmed');
    expect(result.runId).toBeNull();
    expect(result.attributionNote).toContain('ambiguous_multiple_new_runs');
  });

  it('gracefully stops first and forces the verified tree only after the grace window', async () => {
    const { project, adapter, supervisor } = await setup({ caps: { submitControlledCommand: true }, grace: 10 });
    const started = await supervisor.startNewRun({ projectPath: project, idea: 'slow stop' });
    await supervisor.waitForRun(started.supervision.supervisionId, 500);
    const result = await supervisor.stop(started.supervision.supervisionId, { force: false });
    expect(result.confirmed).toBe(true);
    expect(result.supervision.processState).toBe('exited');
    expect(adapter.controlCalls).toEqual([{ runId: RUN_A, command: { type: 'pause', kill_running: true } }]);
    expect(adapter.log).toEqual(['launch', 'control', 'polite', 'terminate']);
    expect(adapter.terminateCalls).toBe(1);
  });

  it('accepts a polite exit without forcing and force skips polite and controlled commands', async () => {
    const first = await setup({ caps: { submitControlledCommand: true }, grace: 50 });
    first.adapter.politeWorks = true;
    const a = await first.supervisor.startNewRun({ projectPath: first.project, idea: 'polite' });
    await first.supervisor.waitForRun(a.supervision.supervisionId, 500);
    const stopped = await first.supervisor.stop(a.supervision.supervisionId, { force: false });
    expect(stopped.confirmed).toBe(true);
    expect(first.adapter.log).toEqual(['launch', 'control', 'polite']);
    const second = await setup({ caps: { submitControlledCommand: true } });
    const b = await second.supervisor.startNewRun({ projectPath: second.project, idea: 'force' });
    await second.supervisor.waitForRun(b.supervision.supervisionId, 500);
    expect((await second.supervisor.stop(b.supervision.supervisionId, { force: true })).confirmed).toBe(true);
    expect(second.adapter.log).toEqual(['launch', 'terminate']);
  });

  it('gates pause, resume, and start on probed capabilities without side effects', async () => {
    const { project, adapter, supervisor } = await setup({ caps: { startNewRun: false, resumeExistingRun: false } });
    await expect(supervisor.startNewRun({ projectPath: project, idea: 'x' })).rejects.toMatchObject({ code: 'CAPABILITY_UNAVAILABLE' });
    await expect(supervisor.resumeExistingRun(RUN_A)).rejects.toMatchObject({ code: 'CAPABILITY_UNAVAILABLE' });
    expect(adapter.launchCalls).toBe(0);
    expect(adapter.resumeCalls).toEqual([]);
    const enabled = await setup({ caps: { submitControlledCommand: true, resumeExistingRun: true } });
    const started = await enabled.supervisor.startNewRun({ projectPath: enabled.project, idea: 'pause' });
    await enabled.supervisor.waitForRun(started.supervision.supervisionId, 500);
    const paused = await enabled.supervisor.pause(started.supervision.supervisionId);
    expect(paused.confirmed).toBe(false);
    expect(enabled.adapter.controlCalls[0]?.command).toEqual({ type: 'pause', kill_running: false });
    expect(enabled.adapter.terminateCalls).toBe(0);
    const resumed = await enabled.supervisor.resumeExistingRun(RUN_A);
    expect(resumed).toMatchObject({ resumed: true, runId: RUN_A, adapter: 'fixture-adapter' });
    expect(enabled.adapter.resumeCalls).toEqual([RUN_A]);
    expect(enabled.adapter.launchCalls).toBe(1);
  });

  it('reports a still-live prior run after restart and stops only after identity verification', async () => {
    const root = temp(); const project = join(root, 'project'); mkdirSync(project); const file = join(root, 'userdata', 'supervisor.json');
    const firstAdapter = new FakeAdapter();
    firstAdapter.onLaunch = () => materialize(RUN_A, project);
    const first = await createRunSupervisor({ adapter: firstAdapter, supervisorFile: file, runsResolver: (p) => join(p, 'runs'), pollIntervalMs: 5 });
    const started = await first.startNewRun({ projectPath: project, idea: 'persist across restart' });
    await first.waitForRun(started.supervision.supervisionId, 500);
    // Simulate an abrupt owner crash by not calling shutdown: the child remains alive.
    const secondAdapter = new FakeAdapter();
    secondAdapter.states.set(started.supervision.pid, 'same');
    const second = await createRunSupervisor({ adapter: secondAdapter, supervisorFile: file, runsResolver: (p) => join(p, 'runs'), pollIntervalMs: 5 });
    supervisors.push(second);
    expect(second.snapshot().notices).toContainEqual(expect.objectContaining({ kind: 'prior_run_alive', runId: RUN_A, actionable: true }));
    const result = await second.stop(started.supervision.supervisionId, { force: false });
    expect(result.confirmed).toBe(true);
    expect(secondAdapter.terminateCalls).toBe(1);
    expect(secondAdapter.handles.get(started.supervision.pid)).toBeUndefined();
  });

  it('never kills a reused PID and preserves notices for an interrupted run', async () => {
    const root = temp(); const project = join(root, 'project'); mkdirSync(project); const file = join(root, 'userdata', 'supervisor.json');
    const firstAdapter = new FakeAdapter(); firstAdapter.onLaunch = () => materialize(RUN_A, project);
    const first = await createRunSupervisor({ adapter: firstAdapter, supervisorFile: file, runsResolver: (p) => join(p, 'runs'), pollIntervalMs: 5 });
    const started = await first.startNewRun({ projectPath: project, idea: 'reuse' });
    await first.waitForRun(started.supervision.supervisionId, 500);
    const reused = new FakeAdapter(); reused.states.set(started.supervision.pid, 'different');
    const second = await createRunSupervisor({ adapter: reused, supervisorFile: file, runsResolver: (p) => join(p, 'runs'), pollIntervalMs: 5 });
    supervisors.push(second);
    expect(second.snapshot().notices).toContainEqual(expect.objectContaining({ kind: 'ownership_unconfirmed', actionable: false }));
    await expect(second.stop(started.supervision.supervisionId, { force: false })).rejects.toBeInstanceOf(SupervisorError);
    expect(reused.terminateCalls).toBe(0);
    const original = firstAdapter.handles.get(started.supervision.pid) as FakeHandle;
    original.exit(0);
    for (let i = 0; i < 30 && first.snapshot().records[0]?.processState !== 'exited'; i += 1) await wait(5);
    const interrupted = new FakeAdapter();
    const third = await createRunSupervisor({ adapter: interrupted, supervisorFile: file, runsResolver: (p) => join(p, 'runs'), pollIntervalMs: 5 });
    supervisors.push(third);
    expect(third.snapshot().notices).toContainEqual(expect.objectContaining({ kind: 'prior_run_interrupted', runId: RUN_A, actionable: false }));
    expect(third.snapshot().records[0]?.formalStatus).toBe('running');
    expect(interrupted.terminateCalls).toBe(0);
  });
});
