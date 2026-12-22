/** Real, read-only environment probes. Checks never install tools or modify project/run data. */
import { spawn } from 'node:child_process';
import { constants as fsConstants, existsSync } from 'node:fs';
import * as fsp from 'node:fs/promises';
import { createServer } from 'node:net';
import { arch as osArch, platform as osPlatform, release as osRelease } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import {
  UNCHECKED_ENVIRONMENT,
  type CapabilityItem,
  type EnvironmentCheck,
  type EnvironmentCheckGroup,
  type EnvironmentCheckId,
  type EnvironmentCheckStatus,
  type EnvironmentReadiness,
  type EnvironmentSnapshot,
} from '../../shared/environment-contract.ts';

export interface ProbeOutcome {
  readonly status: EnvironmentCheckStatus;
  readonly summary: string;
  readonly detail?: string;
  readonly version?: string | null;
  readonly location?: string | null;
  readonly hint?: string | null;
  readonly required?: boolean;
}
export type EnvironmentProbe = () => Promise<ProbeOutcome>;

export interface EnvironmentServiceOptions {
  readonly projectRoot: string;
  readonly env?: NodeJS.ProcessEnv;
  readonly now?: () => number;
  /** Replace individual probes (fault-injection fixtures for tests). */
  readonly probes?: Partial<Record<EnvironmentCheckId, EnvironmentProbe>>;
  /** Hard limit for one check; a check that exceeds it becomes `unknown`. */
  readonly timeoutMs?: number;
  /** Extra capability facts supplied by the host (e.g. attached run supervisor). */
  readonly hostCapabilities?: () => readonly CapabilityItem[];
}

export interface EnvironmentService {
  snapshot(): EnvironmentSnapshot;
  startCheck(): EnvironmentSnapshot;
  whenIdle(): Promise<EnvironmentSnapshot>;
  capabilities(): readonly CapabilityItem[];
}

interface CheckDefinition {
  readonly id: EnvironmentCheckId;
  readonly label: string;
  readonly group: EnvironmentCheckGroup;
  readonly required: boolean;
}

const DEFINITIONS: readonly CheckDefinition[] = [
  { id: 'os-architecture', label: '操作系统与架构', group: 'required', required: true },
  { id: 'python-runtime', label: 'Python 运行层与版本', group: 'required', required: true },
  { id: 'project-access', label: '项目目录可读写', group: 'required', required: true },
  { id: 'loopback-port', label: '本地回环端口', group: 'required', required: true },
  { id: 'git', label: 'Git', group: 'optional', required: false },
  { id: 'uv', label: 'uv 依赖管理器', group: 'optional', required: false },
  { id: 'model-credential', label: '模型凭据', group: 'credentials', required: false },
];

function bounded(value: string, max = 400): string {
  return value.length > max ? `${value.slice(0, max)}…` : value;
}

interface CommandResult {
  readonly code: number | null;
  readonly stdout: string;
  readonly stderr: string;
  readonly timedOut: boolean;
  readonly spawnError: NodeJS.ErrnoException | null;
}

function runCommand(command: string, args: readonly string[], options: { cwd?: string; env?: NodeJS.ProcessEnv; timeoutMs: number }): Promise<CommandResult> {
  return new Promise((resolveResult) => {
    let stdout = '';
    let stderr = '';
    let timedOut = false;
    let settled = false;
    let child: ReturnType<typeof spawn>;
    try {
      child = spawn(command, [...args], { cwd: options.cwd, env: options.env ?? process.env, windowsHide: true, shell: false, stdio: ['ignore', 'pipe', 'pipe'] });
    } catch (error) {
      resolveResult({ code: null, stdout: '', stderr: '', timedOut: false, spawnError: error as NodeJS.ErrnoException });
      return;
    }
    const timer = setTimeout(() => { timedOut = true; child.kill(); }, options.timeoutMs);
    const finish = (result: CommandResult): void => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      resolveResult(result);
    };
    child.stdout?.on('data', (chunk: Buffer | string) => { if (stdout.length < 8192) stdout += String(chunk); });
    child.stderr?.on('data', (chunk: Buffer | string) => { if (stderr.length < 8192) stderr += String(chunk); });
    child.once('error', (error: NodeJS.ErrnoException) => finish({ code: null, stdout, stderr, timedOut, spawnError: error }));
    child.once('close', (code) => finish({ code, stdout, stderr, timedOut, spawnError: null }));
  });
}

/** Same discovery rule as the run adapter: SE_PYTHON, then the nearest project `.venv`, then PATH. */
export function resolvePythonExecutable(cwd: string, env: NodeJS.ProcessEnv, platform = process.platform): string {
  if (env.SE_PYTHON !== undefined && env.SE_PYTHON.trim() !== '') return resolve(env.SE_PYTHON);
  let cursor = resolve(cwd);
  for (let depth = 0; depth < 7; depth += 1) {
    const candidate = platform === 'win32' ? join(cursor, '.venv', 'Scripts', 'python.exe') : join(cursor, '.venv', 'bin', 'python');
    if (existsSync(candidate)) return candidate;
    const parent = dirname(cursor);
    if (parent === cursor) break;
    cursor = parent;
  }
  return platform === 'win32' ? 'python.exe' : 'python';
}

async function readCredentialVariable(projectRoot: string, env: NodeJS.ProcessEnv): Promise<{ variable: string | null; required: boolean }> {
  const required = ['1', 'true', 'yes', 'on'].includes((env.SE_PROVIDER ?? '').trim().toLowerCase());
  let text: string;
  try {
    text = await fsp.readFile(join(projectRoot, 'se.toml'), 'utf8');
  } catch {
    return { variable: null, required };
  }
  let inModel = false;
  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (/^\[[^\]]+\]$/.test(line)) { inModel = line === '[model]'; continue; }
    if (!inModel) continue;
    const match = /^api_key_env\s*=\s*["']([A-Za-z_][A-Za-z0-9_]*)["']/.exec(line);
    if (match !== null) return { variable: match[1] as string, required };
  }
  return { variable: null, required };
}

export function createSystemEnvironmentProbes(options: { projectRoot: string; env?: NodeJS.ProcessEnv; platform?: NodeJS.Platform; arch?: string; timeoutMs?: number }): Record<EnvironmentCheckId, EnvironmentProbe> {
  const projectRoot = resolve(options.projectRoot);
  const env = options.env ?? process.env;
  const platform = options.platform ?? process.platform;
  const arch = options.arch ?? osArch();
  const timeout = options.timeoutMs ?? 6000;
  return {
    'os-architecture': async () => {
      const supportedPlatform = platform === 'win32' || platform === 'darwin' || platform === 'linux';
      const supportedArch = arch === 'x64' || arch === 'arm64';
      if (!supportedPlatform || !supportedArch) {
        return { status: 'fail', summary: `不支持的平台 ${platform} / ${arch}`, version: `${platform} ${arch}`, hint: '请在 64 位 Windows 10/11 上运行；阶段 3 提供其他平台支持。' };
      }
      return { status: 'ready', summary: `${platform === 'win32' ? 'Windows' : platform === 'darwin' ? 'macOS' : 'Linux'} · ${arch}`, detail: `系统版本 ${osRelease()}`, version: `${osRelease()} (${arch})` };
    },
    'python-runtime': async () => {
      const python = resolvePythonExecutable(projectRoot, env, platform);
      const script = 'import sys, importlib.util, importlib.metadata; print(sys.version.split()[0]); print(importlib.metadata.version("se") if importlib.util.find_spec("se") else "missing")';
      const result = await runCommand(python, ['-X', 'utf8', '-c', script], { cwd: projectRoot, env, timeoutMs: timeout });
      if (result.spawnError !== null || result.code === null) {
        if (result.timedOut) return { status: 'unknown', summary: 'Python 运行层检查超时', detail: `解释器：${python}`, location: python, hint: '请稍后重新检查；若持续超时，确认解释器没有被其他进程占用。' };
        return { status: 'fail', summary: '未检测到可执行的 Python 运行层', detail: `尝试的解释器：${python}`, location: python, hint: '开发环境可在项目根运行 uv sync；阶段 3 提供内置运行层的安装与修复引导。' };
      }
      const lines = result.stdout.trim().split(/\r?\n/);
      const pythonVersion = lines[0] ?? '';
      const layerVersion = lines[1] ?? '';
      if (result.code !== 0 || layerVersion === 'missing' || layerVersion === '') {
        return { status: 'fail', summary: '未检测到可导入的 se 运行层', detail: `Python ${pythonVersion || '未知版本'}；se 运行层缺失`, version: pythonVersion || null, location: python, hint: '在项目根运行 uv sync 恢复开发环境；阶段 3 将提供内置运行层与修复入口。' };
      }
      return { status: 'ready', summary: `Python ${pythonVersion} · se 运行层`, detail: `解释器：${python}；se ${layerVersion}`, version: `${pythonVersion} / se ${layerVersion}`, location: python };
    },
    'project-access': async () => {
      try {
        const stat = await fsp.stat(projectRoot);
        if (!stat.isDirectory()) return { status: 'fail', summary: '项目路径不是目录', location: projectRoot, hint: '请从有效的项目目录启动 SE。' };
        await fsp.access(projectRoot, fsConstants.R_OK | fsConstants.W_OK);
        return { status: 'ready', summary: '项目目录可读写', detail: projectRoot, location: projectRoot };
      } catch (error) {
        const code = (error as NodeJS.ErrnoException).code;
        return { status: 'fail', summary: code === 'ENOENT' ? '项目目录不存在' : '项目目录不可读写', detail: projectRoot, location: projectRoot, hint: '确认目录存在并拥有读写权限后重新检查；SE 不会自行修改权限。' };
      }
    },
    'loopback-port': async () => new Promise<ProbeOutcome>((resolveProbe) => {
      let settled = false;
      const done = (outcome: ProbeOutcome): void => { if (!settled) { settled = true; resolveProbe(outcome); } };
      const server = createServer();
      const timer = setTimeout(() => { server.close(); done({ status: 'unknown', summary: '本地回环端口探测超时', hint: '请重新检查；若持续超时，检查本机防火墙或安全软件。' }); }, Math.min(timeout, 2500));
      server.once('error', (error: NodeJS.ErrnoException) => { clearTimeout(timer); done({ status: 'fail', summary: '无法绑定本地回环端口', detail: bounded(error.message, 160), hint: '检查本机防火墙或安全软件是否阻止回环监听；阶段 3 提供修复引导。' }); });
      server.listen({ host: '127.0.0.1', port: 0, exclusive: true }, () => {
        const address = server.address();
        const port = typeof address === 'object' && address !== null ? address.port : null;
        server.close(() => { clearTimeout(timer); done({ status: 'ready', summary: port === null ? '本地回环端口可用' : `可绑定 127.0.0.1:${port}`, detail: '使用系统分配的临时端口探测后立即释放；未占用任何固定端口。', location: port === null ? null : `127.0.0.1:${port}` }); });
      });
    }),
    git: async () => {
      const result = await runCommand('git', ['--version'], { cwd: projectRoot, env, timeoutMs: timeout });
      const line = result.stdout.trim().split(/\r?\n/)[0] ?? '';
      if (result.spawnError !== null || result.code !== 0) {
        return { status: result.timedOut ? 'unknown' : 'warning', summary: result.timedOut ? 'Git 检查超时（可选）' : '未检测到 Git（可选）', hint: 'Git 是可选外部工具，缺失不阻塞启动；需要时可查看 docs/QUICKSTART.md，阶段 3 提供安装引导。' };
      }
      return { status: 'ready', summary: line || 'Git 已安装', version: line, location: null };
    },
    uv: async () => {
      const result = await runCommand('uv', ['--version'], { cwd: projectRoot, env, timeoutMs: timeout });
      const line = result.stdout.trim().split(/\r?\n/)[0] ?? '';
      if (result.spawnError !== null || result.code !== 0) {
        return { status: result.timedOut ? 'unknown' : 'warning', summary: result.timedOut ? 'uv 检查超时（可选）' : '未检测到 uv（可选）', hint: 'uv 仅用于开发环境的依赖管理，可选；阶段 3 提供安装引导。' };
      }
      return { status: 'ready', summary: line || 'uv 已安装', version: line };
    },
    'model-credential': async () => {
      const { variable, required } = await readCredentialVariable(projectRoot, env);
      if (variable === null) {
        return { status: 'unknown', required, summary: '无法确定模型凭据来源', detail: '未在 se.toml 的 [model] 段找到 api_key_env。', hint: '检查项目配置中的模型凭据变量名；本页不显示或修改任何密钥值。' };
      }
      if (env[variable] !== undefined && env[variable]?.trim() !== '') {
        return { status: 'ready', required, summary: `已配置（环境变量 ${variable}）`, detail: '凭据值已隐藏，仅检查环境变量是否存在且非空。' };
      }
      return {
        status: required ? 'fail' : 'warning', required,
        summary: `未配置（环境变量 ${variable} 为空或未设置）`,
        detail: required ? '已启用真实模型提供方，但缺少对应环境变量。' : '当前未启用真实模型提供方，演示规划器不读取该凭据。',
        hint: required ? `请在启动 SE 前设置环境变量 ${variable}；本页不读取或修改密钥值，阶段 3 提供配置引导。` : `切换到真实模型提供方前，请在启动 SE 前设置环境变量 ${variable}；阶段 3 提供配置引导。`,
      };
    },
  };
}

function overallReadiness(checks: readonly EnvironmentCheck[]): EnvironmentReadiness {
  const required = checks.filter((check) => check.required);
  if (required.some((check) => check.status === 'fail')) return 'blocked';
  if (required.some((check) => check.status === 'unknown')) return 'unknown';
  if (required.some((check) => check.status === 'warning')) return 'warning';
  return 'ready';
}

export function createEnvironmentService(options: EnvironmentServiceOptions): EnvironmentService {
  const now = options.now ?? Date.now;
  const timeoutMs = options.timeoutMs ?? 9000;
  const defaults = createSystemEnvironmentProbes({ projectRoot: options.projectRoot, env: options.env, timeoutMs: Math.min(timeoutMs, 6000) });
  const probes = { ...defaults, ...(options.probes ?? {}) };
  let snapshot: EnvironmentSnapshot = UNCHECKED_ENVIRONMENT;
  let running: Promise<EnvironmentSnapshot> | null = null;

  async function runOne(definition: CheckDefinition): Promise<EnvironmentCheck> {
    const at = new Date(now()).toISOString();
    const hint = definition.id === 'git' || definition.id === 'uv'
      ? '这是可选外部工具，缺失不阻塞启动；阶段 3 提供安装引导。'
      : '本项检查未能完成，请重新检查；阶段 3 提供修复引导。';
    const unknown = (summary: string, detail: string): EnvironmentCheck => ({
      id: definition.id, label: definition.label, group: definition.group, required: definition.required,
      status: 'unknown', summary, detail, version: null, location: null, hint, checkedAt: at,
    });
    let timer: NodeJS.Timeout | undefined;
    try {
      const outcome = await Promise.race([
        probes[definition.id](),
        new Promise<never>((_, reject) => { timer = setTimeout(() => reject(new Error('__timeout__')), timeoutMs); }),
      ]);
      return {
        id: definition.id, label: definition.label, group: definition.group,
        required: outcome.required ?? definition.required,
        status: outcome.status,
        summary: bounded(outcome.summary, 200),
        detail: bounded(outcome.detail ?? outcome.summary, 480),
        version: outcome.version === undefined || outcome.version === null ? null : bounded(outcome.version, 160),
        location: outcome.location === undefined || outcome.location === null ? null : bounded(outcome.location, 320),
        hint: outcome.hint === undefined || outcome.hint === null ? (outcome.status === 'ready' ? null : hint) : bounded(outcome.hint, 300),
        checkedAt: at,
      };
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      if (message === '__timeout__') return unknown('检查超时', `超过 ${timeoutMs} ms 未返回结果。`);
      return unknown('检查未完成', bounded(message, 200));
    } finally {
      if (timer !== undefined) clearTimeout(timer);
    }
  }

  async function execute(): Promise<EnvironmentSnapshot> {
    const startedMs = now();
    const startedAt = new Date(startedMs).toISOString();
    const checks = await Promise.all(DEFINITIONS.map((definition) => runOne(definition)));
    const finishedMs = now();
    snapshot = Object.freeze({
      state: 'checked',
      readiness: overallReadiness(checks),
      checkedAt: new Date(finishedMs).toISOString(),
      startedAt,
      durationMs: Math.max(0, finishedMs - startedMs),
      checks: Object.freeze(checks.map((check) => Object.freeze(check))),
    });
    return snapshot;
  }

  function hostCapabilities(): readonly CapabilityItem[] {
    const extra = options.hostCapabilities?.() ?? [];
    const withoutRunStart = extra.filter((item) => item.id !== 'run:start');
    const state = snapshot;
    const readyForStart = state.state === 'checked' && state.readiness === 'ready';
    return [
      { id: 'run:read', label: '查看运行记录', active: true, detail: '本机只读运行快照接口可用。' },
      { id: 'library:read', label: '资源库', active: false, detail: '阶段 3 提供内置资源库后启用。' },
      { id: 'settings:read', label: '设置与偏好', active: true, detail: '版本化偏好存储与环境检查可用。' },
      { id: 'environment:probe', label: '环境检查', active: true, detail: '真实只读探测，不安装工具、不改配置。' },
      { id: 'diagnostics:export', label: '诊断导出', active: true, detail: '仅生成脱敏诊断包；是否可写文件由桌面桥决定。' },
      ...withoutRunStart,
      { id: 'run:start', label: '启动新运行', active: readyForStart && extra.some((item) => item.id === 'run:start' && item.active), detail: readyForStart ? '需要宿主监督器支持；且最近一次环境检查全部必备项就绪。' : '尚未通过环境检查或宿主监督器未接入。' },
    ];
  }

  return {
    snapshot: () => snapshot,
    startCheck(): EnvironmentSnapshot {
      if (running !== null) return snapshot;
      const startedAt = new Date(now()).toISOString();
      snapshot = Object.freeze({ state: 'checking', readiness: 'checking', checkedAt: null, startedAt, durationMs: null, checks: Object.freeze([]) });
      const attempt = execute().finally(() => { if (running === attempt) running = null; });
      running = attempt;
      attempt.catch(() => undefined);
      return snapshot;
    },
    whenIdle(): Promise<EnvironmentSnapshot> {
      return running === null ? Promise.resolve(snapshot) : running;
    },
    capabilities: hostCapabilities,
  };
}

export function platformLabel(platform: NodeJS.Platform = osPlatform()): string {
  return platform === 'win32' ? 'Windows' : platform === 'darwin' ? 'macOS' : platform === 'linux' ? 'Linux' : platform;
}
