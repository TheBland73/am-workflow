/** Trusted main-process owner of supervised runtime children. */
import { randomUUID } from 'node:crypto';
import * as fsp from 'node:fs/promises';
import { basename, dirname, join, resolve } from 'node:path';
import { isRunId, type HumanCommand, type RunStatus } from '../../shared/app-contract.ts';
import {
  SUPERVISOR_RECORD_VERSION,
  SupervisorError,
  isSupervisionRecord,
  type AttributionState,
  type ProcessExit,
  type ProcessState,
  type ResumeExistingResult,
  type RuntimeCapabilities,
  type RuntimeCapabilityEvidence,
  type SupervisionRecord,
  type SupervisorNotice,
  type SupervisorOperationResult,
  type SupervisorSnapshot,
  type SupervisorStartResult,
} from '../../shared/supervisor-contract.ts';
import {
  readFormalStatus,
  type RuntimeAdapter,
  type RuntimeProcessHandle,
} from './runtime-adapter.ts';
export { createNodeSeRuntimeAdapter, NodeSeRuntimeAdapter, NodeSeProcessHandle, spawnTreeProcess, readFormalStatus } from './runtime-adapter.ts';
export type { RuntimeAdapter, RuntimeProcessHandle, RuntimeLaunchRequest, ControlledCommandResult, NodeSeRuntimeAdapterOptions, SpawnTreeOptions } from './runtime-adapter.ts';

export interface RunSupervisorPort {
  readonly capabilities: RuntimeCapabilities;
  readonly evidence: RuntimeCapabilityEvidence;
  snapshot(): SupervisorSnapshot;
  startNewRun(input: { readonly projectPath: string; readonly idea: string }): Promise<SupervisorStartResult>;
  stop(supervisionId: string, options: { readonly force: boolean }): Promise<SupervisorOperationResult>;
  pause(supervisionId: string): Promise<SupervisorOperationResult>;
  resumeExistingRun(runId: string): Promise<ResumeExistingResult>;
  shutdown(options?: { readonly terminate?: boolean }): Promise<void>;
}

export interface RunSupervisorOptions {
  readonly adapter: RuntimeAdapter;
  readonly userDataDir?: string;
  readonly supervisorFile?: string;
  readonly runsResolver?: (projectPath: string) => string | Promise<string>;
  readonly ownershipTimeoutMs?: number;
  readonly graceMs?: number;
  readonly pollIntervalMs?: number;
  readonly now?: () => number;
  readonly idFactory?: () => string;
}

interface PersistedFile {
  readonly version: 1;
  readonly records: readonly SupervisionRecord[];
}

const ACTIVE: readonly ProcessState[] = ['starting', 'alive', 'stopping'];
const sleep = (ms: number): Promise<void> => new Promise((done) => setTimeout(done, ms));
const MESSAGE: Record<string, string> = {
  SUPERVISOR_CONFLICT: '该项目已有活动运行，拒绝启动第二个进程',
  CAPABILITY_UNAVAILABLE: '当前运行层未声明该能力',
  SUPERVISOR_NOT_FOUND: '监督记录不存在',
  SUPERVISOR_BAD_REQUEST: '启动参数无效',
  SUPERVISOR_PROCESS_LOST: '无法启动运行进程',
};

export class RunSupervisor implements RunSupervisorPort {
  readonly capabilities: RuntimeCapabilities;
  readonly evidence: RuntimeCapabilityEvidence;
  private readonly adapter: RuntimeAdapter;
  private readonly supervisorFile: string;
  private readonly runsResolver: (projectPath: string) => string | Promise<string>;
  private readonly ownershipTimeoutMs: number;
  private readonly graceMs: number;
  private readonly pollIntervalMs: number;
  private readonly now: () => number;
  private readonly idFactory: () => string;
  private records: SupervisionRecord[] = [];
  private notices: SupervisorNotice[] = [];
  private readonly handles = new Map<string, RuntimeProcessHandle>();
  private readonly watchTokens = new Map<string, number>();
  private startLock: Promise<void> = Promise.resolve();
  private persistence: Promise<void> = Promise.resolve();
  private initialized: Promise<void> | null = null;
  private legacyTimer: ReturnType<typeof setInterval> | null = null;
  private shuttingDown = false;

  constructor(options: RunSupervisorOptions) {
    this.adapter = options.adapter;
    const userData = options.userDataDir ?? process.env.SE_DESKTOP_USER_DATA_DIR;
    if (options.supervisorFile === undefined && (userData === undefined || userData.trim() === '')) {
      throw new Error('RunSupervisor requires userDataDir or supervisorFile');
    }
    this.supervisorFile = options.supervisorFile ?? join(resolve(userData ?? '.'), 'supervisor', 'supervisor.json');
    this.runsResolver = options.runsResolver ?? ((project) => join(project, 'runs'));
    this.ownershipTimeoutMs = options.ownershipTimeoutMs ?? 30_000;
    this.graceMs = options.graceMs ?? 1_200;
    this.pollIntervalMs = options.pollIntervalMs ?? 40;
    this.now = options.now ?? (() => Date.now());
    this.idFactory = options.idFactory ?? (() => randomUUID());
    this.capabilities = { ...this.adapter.capabilities };
    this.evidence = { ...this.adapter.evidence };
  }

  initialize(): Promise<void> {
    if (this.initialized !== null) return this.initialized;
    this.initialized = this.loadAndReconcile();
    return this.initialized;
  }

  snapshot(): SupervisorSnapshot {
    return {
      capabilities: { ...this.capabilities },
      evidence: { ...this.evidence },
      records: this.records.map((record) => ({ ...record })),
      notices: this.notices.map((notice) => ({ ...notice })),
    };
  }

  private fail(code: SupervisorError['code'], detail?: string): never {
    throw new SupervisorError(code, detail ?? MESSAGE[code] ?? code);
  }

  private async withStartLock<T>(work: () => Promise<T>): Promise<T> {
    const previous = this.startLock;
    let release!: () => void;
    this.startLock = new Promise<void>((done) => { release = done; });
    await previous;
    try { return await work(); } finally { release(); }
  }

  private stamp(): string { return new Date(this.now()).toISOString(); }
  private isActive(record: SupervisionRecord): boolean { return ACTIVE.includes(record.processState); }
  private canonicalProject(project: string): string {
    const normalized = resolve(project);
    return process.platform === 'win32' ? normalized.toLowerCase() : normalized;
  }

  private async loadAndReconcile(): Promise<void> {
    let parsed: unknown = null;
    let exists = false;
    try {
      parsed = JSON.parse(await fsp.readFile(this.supervisorFile, 'utf8'));
      exists = true;
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== 'ENOENT') {
        // Preserve unrecognizable evidence instead of silently overwriting it.
        try { await fsp.rename(this.supervisorFile, `${this.supervisorFile}.unrecognized-${this.now()}`); } catch { /* remains untouched */ }
      }
    }
    if (parsed !== null && typeof parsed === 'object' && !Array.isArray(parsed) && Array.isArray((parsed as { records?: unknown }).records)) {
      const raw = (parsed as { records: unknown[] }).records;
      for (const item of raw) {
        if (!isSupervisionRecord(item)) {
          this.notices.push({ kind: 'ownership_unconfirmed', supervisionId: 'corrupt-record', projectPath: '', runId: null, actionable: false, message: '监督记录中存在无法识别的条目，未据此终止任何进程。' });
          continue;
        }
        if (!exists) continue;
        const record = { ...item };
        this.records.push(record);
        await this.reconcileRecord(record);
      }
    }
    if (this.records.length > 0) await this.persist();
    this.startLegacyWatch();
  }

  private async reconcileRecord(original: SupervisionRecord): Promise<void> {
    const id = original.supervisionId;
    let record = this.records.find((item) => item.supervisionId === id) ?? original;
    if (!this.isActive(record)) {
      if (record.attribution === 'unconfirmed') {
        this.notices.push({ kind: 'ownership_unconfirmed', supervisionId: id, projectPath: record.projectPath, runId: record.runId, actionable: false, message: '上次启动结果无法确认归属；未重启、未终止、未改正式状态。' });
      } else if (record.runId !== null) {
        const formal = await this.readStateFor(record);
        if (formal !== null && ['running', 'paused', 'needs_human'].includes(formal.status)) {
          this.notices.push({ kind: 'prior_run_interrupted', supervisionId: id, projectPath: record.projectPath, runId: record.runId, actionable: false, message: `上次监督的进程已退出，正式状态仍为 ${formal.status}；只读呈现，不推断完成或失败。` });
        }
      }
      return;
    }
    let observed: Awaited<ReturnType<RuntimeAdapter['inspectIdentity']>> = 'unknown';
    try { observed = await this.adapter.inspectIdentity(record.identity); } catch { observed = 'unknown'; }
    if (observed === 'same') {
      if (record.runId !== null && record.attribution === 'confirmed') {
        this.notices.push({ kind: 'prior_run_alive', supervisionId: id, projectPath: record.projectPath, runId: record.runId, actionable: true, message: `发现上次由本应用启动且仍存活的运行 ${record.runId}，可经受监督停止流程处理。` });
      } else {
        this.notices.push({ kind: 'ownership_unconfirmed', supervisionId: id, projectPath: record.projectPath, runId: record.runId, actionable: false, message: '遗留进程身份匹配，但没有已确认的 run 归属；不猜测、不终止。' });
      }
      return;
    }
    if (observed === 'absent') {
      record = await this.patch(id, (current) => ({ ...current, processState: 'exited', lastError: '重启对账确认原进程已不存在' }), false);
      if (record.runId !== null && record.attribution === 'confirmed') {
        const formal = await this.readStateFor(record);
        if (formal !== null && ['running', 'paused', 'needs_human'].includes(formal.status)) {
          this.notices.push({ kind: 'prior_run_interrupted', supervisionId: id, projectPath: record.projectPath, runId: record.runId, actionable: false, message: `上次运行被中断，正式状态仍为 ${formal.status}；未改正式状态。` });
        }
      } else {
        this.notices.push({ kind: 'ownership_unconfirmed', supervisionId: id, projectPath: record.projectPath, runId: record.runId, actionable: false, message: '无法确认上次运行归属及退出结果。' });
      }
      return;
    }
    this.notices.push({ kind: 'ownership_unconfirmed', supervisionId: id, projectPath: record.projectPath, runId: record.runId, actionable: false, message: observed === 'different' ? 'PID 已被其他进程复用，身份不一致；不会终止该进程。' : '无法读取进程身份；不会终止该进程。' });
  }

  private startLegacyWatch(): void {
    if (this.legacyTimer !== null) return;
    this.legacyTimer = setInterval(() => { void this.reconcileLegacyOnce().catch(() => undefined); }, Math.max(100, this.pollIntervalMs * 3));
    this.legacyTimer.unref();
  }

  private async reconcileLegacyOnce(): Promise<void> {
    for (const record of [...this.records]) {
      if (!this.isActive(record) || this.handles.has(record.supervisionId)) continue;
      let state: Awaited<ReturnType<RuntimeAdapter['inspectIdentity']>> = 'unknown';
      try { state = await this.adapter.inspectIdentity(record.identity); } catch { /* uncertain */ }
      if (state === 'absent') {
        await this.patch(record.supervisionId, (current) => ({ ...current, processState: 'exited', lastError: '后台对账确认原进程已退出' }));
        await this.refreshFormal(record.supervisionId);
      } else if (state === 'different') {
        await this.patch(record.supervisionId, (current) => ({ ...current, lastError: 'PID 身份不一致，已拒绝跟踪或终止' }));
      }
    }
  }

  private async patch(id: string, update: (record: SupervisionRecord) => SupervisionRecord, save = true): Promise<SupervisionRecord> {
    const index = this.records.findIndex((item) => item.supervisionId === id);
    if (index < 0) this.fail('SUPERVISOR_NOT_FOUND');
    const next = update(this.records[index] as SupervisionRecord);
    this.records[index] = next;
    if (save) await this.persist();
    return next;
  }

  private persist(): Promise<void> {
    const serialized = JSON.stringify({ version: 1, records: this.records } satisfies PersistedFile, null, 2);
    this.persistence = this.persistence.catch(() => undefined).then(async () => {
      const directory = dirname(this.supervisorFile);
      await fsp.mkdir(directory, { recursive: true });
      const temporary = `${this.supervisorFile}.tmp-${process.pid}-${randomUUID()}`;
      let handle: fsp.FileHandle | null = null;
      try {
        handle = await fsp.open(temporary, 'wx', 0o600);
        await handle.writeFile(serialized, 'utf8');
        await handle.sync();
        await handle.close();
        handle = null;
        await fsp.rename(temporary, this.supervisorFile);
      } finally {
        if (handle !== null) await handle.close().catch(() => undefined);
        await fsp.rm(temporary, { force: true }).catch(() => undefined);
      }
    });
    return this.persistence;
  }

  private async runDirectory(projectPath: string): Promise<string> {
    return resolve(await this.runsResolver(projectPath));
  }

  private async listRunIds(runsDir: string): Promise<string[]> {
    try {
      const entries = await fsp.readdir(runsDir, { withFileTypes: true });
      const ids: string[] = [];
      for (const entry of entries) {
        if (!entry.isDirectory() || !isRunId(entry.name)) continue;
        const stat = await fsp.lstat(join(runsDir, entry.name)).catch(() => null);
        if (stat !== null && stat.isDirectory() && !stat.isSymbolicLink()) ids.push(entry.name);
      }
      return ids.sort();
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === 'ENOENT') return [];
      throw error;
    }
  }

  private async validRunDirectory(runsDir: string, runId: string): Promise<boolean> {
    const directory = join(runsDir, runId);
    for (const file of ['manifest.json', 'state.json']) {
      try {
        const stat = await fsp.lstat(join(directory, file));
        if (!stat.isFile() || stat.isSymbolicLink()) return false;
      } catch { return false; }
    }
    return true;
  }

  private async readStateFor(record: SupervisionRecord): Promise<{ status: RunStatus; updatedAt: string | null } | null> {
    if (record.runId === null) return null;
    try {
      return await readFormalStatus(join(await this.runDirectory(record.projectPath), record.runId));
    } catch { return null; }
  }

  private async refreshFormal(id: string): Promise<void> {
    const record = this.records.find((item) => item.supervisionId === id);
    if (record === undefined || record.runId === null) return;
    const formal = await this.readStateFor(record);
    await this.patch(id, (current) => ({
      ...current,
      formalStatus: formal?.status ?? null,
      formalUpdatedAt: formal?.updatedAt ?? null,
    }));
  }

  startNewRun(input: { readonly projectPath: string; readonly idea: string }): Promise<SupervisorStartResult> {
    return this.withStartLock(async () => {
      if (!this.capabilities.startNewRun) this.fail('CAPABILITY_UNAVAILABLE', '当前运行适配器未探测到新建运行能力');
      if (this.shuttingDown) this.fail('CAPABILITY_UNAVAILABLE', '监督者正在退出');
      if (typeof input.projectPath !== 'string' || input.projectPath.trim() === '' || typeof input.idea !== 'string' || input.idea.trim() === '') {
        this.fail('SUPERVISOR_BAD_REQUEST');
      }
      if (input.idea.length > 32_000) this.fail('SUPERVISOR_BAD_REQUEST', '想法文本过长');
      let projectPath: string;
      try {
        projectPath = await fsp.realpath(input.projectPath);
        if (!(await fsp.stat(projectPath)).isDirectory()) this.fail('SUPERVISOR_BAD_REQUEST', '项目路径不是目录');
      } catch (error) {
        if (error instanceof SupervisorError) throw error;
        this.fail('SUPERVISOR_BAD_REQUEST', '项目目录不存在或不可访问');
      }
      const canonical = this.canonicalProject(projectPath);
      const conflict = this.records.find((record) => this.isActive(record) && this.canonicalProject(record.projectPath) === canonical);
      if (conflict !== undefined) this.fail('SUPERVISOR_CONFLICT', `项目已有活动运行（pid=${conflict.pid}, supervision=${conflict.supervisionId}）`);
      const runsDir = await this.runDirectory(projectPath);
      const before = new Set(await this.listRunIds(runsDir));
      let handle: RuntimeProcessHandle;
      try {
        handle = await this.adapter.launchNewRun({ projectPath, idea: input.idea, runsDir });
      } catch (error) {
        this.fail('SUPERVISOR_PROCESS_LOST', error instanceof Error ? error.message : String(error));
      }
      const supervisionId = this.idFactory();
      const startedAt = this.stamp();
      const record: SupervisionRecord = {
        version: SUPERVISOR_RECORD_VERSION,
        supervisionId,
        projectPath,
        ideaSummary: input.idea.trim().slice(0, 160),
        argsSummary: ['-X', 'utf8', '-m', 'se', 'run', '--idea', `<idea:${input.idea.length} chars>`],
        pid: handle.pid,
        identity: handle.identity,
        startedAt,
        runId: null,
        attribution: 'pending',
        attributionNote: null,
        processState: 'alive',
        exit: null,
        formalStatus: null,
        formalUpdatedAt: null,
        lastError: null,
      };
      this.records.push(record);
      this.handles.set(supervisionId, handle);
      this.attributionSnapshots.set(supervisionId, before);
      this.watchTokens.set(supervisionId, 0);
      await this.persist();
      handle.onExit((exit: ProcessExit) => { void this.onProcessExit(supervisionId, exit); });
      void this.watchAttribution(supervisionId, runsDir, before);
      return { supervision: { ...record } };
    });
  }

  private async onProcessExit(id: string, exit: ProcessExit): Promise<void> {
    const record = this.records.find((item) => item.supervisionId === id);
    if (record === undefined) return;
    await this.patch(id, (current) => ({
      ...current,
      processState: 'exited',
      exit,
      lastError: null,
    })).catch(() => undefined);
    const current = this.records.find((item) => item.supervisionId === id);
    if (current?.attribution === 'pending') {
      await this.checkAttributionOnce(id).catch(() => undefined);
      const after = this.records.find((item) => item.supervisionId === id);
      if (after?.attribution === 'pending') {
        this.watchTokens.set(id, (this.watchTokens.get(id) ?? 0) + 1);
        await this.patch(id, (item) => ({ ...item, attribution: 'unconfirmed', attributionNote: 'process_exited_without_new_run' })).catch(() => undefined);
      }
    }
    await this.refreshFormal(id).catch(() => undefined);
  }

  private async handleAlive(id: string): Promise<boolean> {
    const record = this.records.find((item) => item.supervisionId === id);
    const handle = this.handles.get(id);
    if (record === undefined || handle === undefined) return false;
    if (handle.treeAlive !== undefined) {
      try { return await handle.treeAlive(); } catch { /* fall through */ }
    }
    return this.isActive(record);
  }

  private async checkAttributionOnce(id: string): Promise<void> {
    const record = this.records.find((item) => item.supervisionId === id);
    if (record === undefined || record.attribution !== 'pending') return;
    const runsDir = await this.runDirectory(record.projectPath);
    const token = this.watchTokens.get(id) ?? 0;
    if (this.watchTokens.get(id) !== token && this.watchTokens.has(id)) return;
    const original = this.attributionSnapshots.get(id);
    if (original === undefined) return;
    const current = await this.listRunIds(runsDir);
    const fresh = current.filter((runId) => !original.has(runId));
    if (fresh.length === 0) return;
    if (fresh.length > 1) {
      this.watchTokens.set(id, token + 1);
      await this.patch(id, (item) => ({ ...item, attribution: 'unconfirmed', attributionNote: `ambiguous_multiple_new_runs:${fresh.join(',')}` }));
      return;
    }
    const runId = fresh[0] as string;
    if (!(await this.validRunDirectory(runsDir, runId))) return;
    this.watchTokens.set(id, token + 1);
    const formal = await readFormalStatus(join(runsDir, runId));
    await this.patch(id, (item) => ({
      ...item,
      runId,
      attribution: 'confirmed',
      attributionNote: 'new_run_directory_observed_after_owned_launch',
      formalStatus: formal?.status ?? null,
      formalUpdatedAt: formal?.updatedAt ?? null,
    }));
  }

  private readonly attributionSnapshots = new Map<string, Set<string>>();

  private async watchAttribution(id: string, runsDir: string, before: Set<string>): Promise<void> {
    void before;
    const deadline = this.now() + this.ownershipTimeoutMs;
    while (this.now() <= deadline) {
      const record = this.records.find((item) => item.supervisionId === id);
      if (record === undefined || record.attribution !== 'pending') { this.attributionSnapshots.delete(id); return; }
      await this.checkAttributionOnce(id).catch(() => undefined);
      const updated = this.records.find((item) => item.supervisionId === id);
      if (updated?.attribution !== 'pending') { this.attributionSnapshots.delete(id); return; }
      await this.refreshFormal(id).catch(() => undefined);
      await sleep(this.pollIntervalMs);
    }
    const record = this.records.find((item) => item.supervisionId === id);
    if (record?.attribution === 'pending') {
      this.watchTokens.set(id, (this.watchTokens.get(id) ?? 0) + 1);
      await this.patch(id, (item) => ({ ...item, attribution: 'unconfirmed', attributionNote: 'startup_timeout' })).catch(() => undefined);
    }
    this.attributionSnapshots.delete(id);
  }

  async waitForRun(id: string, timeoutMs = 5000): Promise<SupervisionRecord> {
    const deadline = Date.now() + timeoutMs;
    for (;;) {
      const record = this.records.find((item) => item.supervisionId === id);
      if (record === undefined) this.fail('SUPERVISOR_NOT_FOUND');
      if (record.attribution !== 'pending' || Date.now() >= deadline) {
        // A settled observation is not ambient state: wait until the snapshot
        // that contains it has reached disk before handing it to the caller.
        await this.persistence;
        const settled = this.records.find((item) => item.supervisionId === id);
        if (settled !== undefined) return { ...settled };
      }
      await sleep(Math.min(25, this.pollIntervalMs));
    }
  }

  private activeRecord(id: string): SupervisionRecord {
    const record = this.records.find((item) => item.supervisionId === id);
    if (record === undefined) this.fail('SUPERVISOR_NOT_FOUND');
    if (!this.isActive(record)) this.fail('SUPERVISOR_CONFLICT', '进程未在运行或已进入失败待重试状态');
    return record;
  }

  private async waitTreeGone(id: string, timeoutMs: number): Promise<boolean> {
    const deadline = Date.now() + timeoutMs;
    for (;;) {
      if (!(await this.handleAlive(id))) return true;
      if (Date.now() >= deadline) return false;
      await sleep(Math.min(25, this.pollIntervalMs));
    }
  }

  async stop(id: string, options: { readonly force: boolean }): Promise<SupervisorOperationResult> {
    const record = this.activeRecord(id);
    const handle = this.handles.get(id);
    if (handle === undefined) {
      if (record.attribution !== 'confirmed' || record.runId === null) {
        this.fail('SUPERVISOR_CONFLICT', 'ownership_unconfirmed: 缺少已确认的 run 归属，拒绝终止遗留进程');
      }
      // A legacy process can be stopped only after a fresh, exact identity check.
      const state = await this.adapter.inspectIdentity(record.identity).catch(() => 'unknown' as const);
      if (state !== 'same') this.fail('SUPERVISOR_CONFLICT', `process_identity_${state}: 拒绝终止无法确认归属的进程`);
      await this.patch(id, (item) => ({ ...item, processState: 'stopping', lastError: null }));
      const result = await this.adapter.terminateTree(record.identity);
      if (!result.confirmed) {
        await this.patch(id, (item) => ({ ...item, processState: 'termination_failed', lastError: `stop_timeout: ${result.detail}` }));
        return { supervision: { ...(this.records.find((item) => item.supervisionId === id) as SupervisionRecord) }, confirmed: false };
      }
      await this.patch(id, (item) => ({ ...item, processState: 'exited', lastError: null }));
      await this.refreshFormal(id);
      this.notices = this.notices.filter((notice) => notice.supervisionId !== id);
      return { supervision: { ...(this.records.find((item) => item.supervisionId === id) as SupervisionRecord) }, confirmed: true };
    }
    await this.patch(id, (item) => ({ ...item, processState: 'stopping', lastError: null }));
    let controlledAccepted = false;
    if (!options.force && this.capabilities.submitControlledCommand && record.runId !== null && this.adapter.submitControlledCommand !== undefined) {
      try {
        const command: HumanCommand = { type: 'pause', kill_running: true };
        const controlled = await this.adapter.submitControlledCommand(record.runId, command);
        controlledAccepted = controlled.accepted;
        if (acceptedWithinGrace(await this.waitTreeGone(id, this.graceMs))) {
          return this.finishConfirmedStop(id, handle, 'formal_controlled_stop_confirmed');
        }
      } catch { controlledAccepted = false; }
    }
    if (!options.force) {
      try { handle.politeStop(); } catch { /* verify before escalation */ }
      if (await this.waitTreeGone(id, this.graceMs)) {
        return this.finishConfirmedStop(id, handle, controlledAccepted ? 'graceful_exit_after_controlled_command' : 'graceful_exit_confirmed');
      }
    }
    const identityState = await this.adapter.inspectIdentity(record.identity).catch(() => 'unknown' as const);
    if (identityState !== 'same') {
      const message = `stop_timeout: identity_${identityState}_before_tree_termination`;
      await this.patch(id, (item) => ({ ...item, processState: 'termination_failed', lastError: message }));
      return { supervision: { ...(this.records.find((item) => item.supervisionId === id) as SupervisionRecord) }, confirmed: false };
    }
    const termination = await this.adapter.terminateTree(record.identity);
    if (!termination.confirmed) {
      await this.patch(id, (item) => ({ ...item, processState: 'termination_failed', lastError: `stop_timeout: ${termination.detail}` }));
      return { supervision: { ...(this.records.find((item) => item.supervisionId === id) as SupervisionRecord) }, confirmed: false };
    }
    return this.finishConfirmedStop(id, handle, `verified_tree_terminated:${termination.detail}`);
  }

  private async finishConfirmedStop(id: string, handle: RuntimeProcessHandle, detail: string): Promise<SupervisorOperationResult> {
    try { handle.close(); } catch { /* process already dead */ }
    this.watchTokens.set(id, (this.watchTokens.get(id) ?? 0) + 1);
    const current = this.records.find((item) => item.supervisionId === id) as SupervisionRecord;
    await this.patch(id, (item) => ({
      ...item,
      processState: 'exited',
      exit: item.exit ?? { code: null, signal: null, exitedAt: this.stamp() },
      lastError: null,
    }));
    await this.refreshFormal(id).catch(() => undefined);
    this.notices = this.notices.filter((notice) => notice.supervisionId !== id);
    void current;
    void detail;
    return { supervision: { ...(this.records.find((item) => item.supervisionId === id) as SupervisionRecord) }, confirmed: true };
  }

  async pause(id: string): Promise<SupervisorOperationResult> {
    const record = this.activeRecord(id);
    if (!this.capabilities.submitControlledCommand || this.adapter.submitControlledCommand === undefined) {
      this.fail('CAPABILITY_UNAVAILABLE', '当前运行层没有受控命令入口；普通暂停不会以强杀替代');
    }
    if (record.runId === null) this.fail('SUPERVISOR_CONFLICT', 'run 归属尚未确认，无法提交受控命令');
    const command: HumanCommand = { type: 'pause', kill_running: false };
    const result = await this.adapter.submitControlledCommand(record.runId, command);
    if (!result.accepted) this.fail('CAPABILITY_UNAVAILABLE', `受控暂停未接受：${result.detail}`);
    return { supervision: { ...record }, confirmed: false };
  }

  async resumeExistingRun(runId: string): Promise<ResumeExistingResult> {
    if (!isRunId(runId)) this.fail('SUPERVISOR_BAD_REQUEST', 'runId 无效');
    if (!this.capabilities.resumeExistingRun || this.adapter.resumeExistingRun === undefined) {
      this.fail('CAPABILITY_UNAVAILABLE', '当前运行层未声明继续已有运行能力；不会改用新建命令伪装');
    }
    const resumed = await this.adapter.resumeExistingRun(runId);
    return { resumed: true, runId, adapter: this.adapter.name, detail: resumed.detail };
  }

  async shutdown(options: { readonly terminate?: boolean } = {}): Promise<void> {
    this.shuttingDown = true;
    try {
      if (options.terminate === true) {
        for (const record of this.records.filter((item) => this.isActive(item))) {
          await this.stop(record.supervisionId, { force: false }).catch(() => undefined);
        }
      }
      const active = this.records.some((record) => this.isActive(record));
      if (!active) {
        if (this.legacyTimer !== null) { clearInterval(this.legacyTimer); this.legacyTimer = null; }
        for (const token of this.watchTokens.keys()) this.watchTokens.set(token, (this.watchTokens.get(token) ?? 0) + 1);
        this.watchTokens.clear();
        this.records = [];
        this.notices = [];
        this.handles.clear();
        this.persistence = this.persistence.catch(() => undefined);
        await this.persistence;
        await fsp.rm(this.supervisorFile, { force: true });
        await this.adapter.close?.();
      }
    } finally { this.shuttingDown = false; }
  }
}

function acceptedWithinGrace(gone: boolean): boolean { return gone; }

export async function createRunSupervisor(options: RunSupervisorOptions): Promise<RunSupervisor> {
  const supervisor = new RunSupervisor(options);
  await supervisor.initialize();
  return supervisor;
}

// Small read-only helper exposed for integration probes; it never writes state.
export async function readSupervisedFormalStatus(runsDir: string, runId: string): Promise<RunStatus | null> {
  return (await readFormalStatus(join(runsDir, basename(runId))))?.status ?? null;
}
