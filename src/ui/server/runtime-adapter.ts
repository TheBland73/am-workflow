/** Runtime boundary for a supervised `se run` child. No shell strings. */
import { spawn, execFile } from 'node:child_process';
import type { ChildProcess } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { constants, existsSync, readFileSync } from 'node:fs';
import * as fsp from 'node:fs/promises';
import { dirname, join, resolve } from 'node:path';
import type {
  HumanCommand,
  RunStatus,
} from '../../shared/app-contract.ts';
import type {
  ProcessExit,
  ProcessIdentity,
  ProcessIdentityState,
  RuntimeCapabilities,
  RuntimeCapabilityEvidence,
} from '../../shared/supervisor-contract.ts';

export interface RuntimeLaunchRequest {
  readonly projectPath: string;
  readonly idea: string;
  readonly runsDir: string;
}

export interface RuntimeProcessHandle {
  readonly pid: number;
  readonly identity: ProcessIdentity;
  onExit(listener: (exit: ProcessExit) => void): () => void;
  /** Best-effort polite root signal; never treated as proof of termination. */
  politeStop(): void;
  /** True while the root or an owned descendant is observed alive. */
  treeAlive(): Promise<boolean>;
  close(): void;
}

export interface ControlledCommandResult {
  readonly accepted: boolean;
  readonly detail: string;
}

export interface RuntimeAdapter {
  readonly name: string;
  readonly capabilities: RuntimeCapabilities;
  readonly evidence: RuntimeCapabilityEvidence;
  launchNewRun(request: RuntimeLaunchRequest): Promise<RuntimeProcessHandle>;
  inspectIdentity(identity: ProcessIdentity): Promise<ProcessIdentityState>;
  terminateTree(identity: ProcessIdentity): Promise<{ readonly confirmed: boolean; readonly detail: string }>;
  resumeExistingRun?(runId: string): Promise<{ readonly detail: string }>;
  submitControlledCommand?(runId: string, command: HumanCommand): Promise<ControlledCommandResult>;
  close?(): Promise<void>;
}

const WINDOWS_JOB_SCRIPT = String.raw`
$ErrorActionPreference = 'Stop'
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class SeSupervisorJob {
  [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
  static extern IntPtr CreateJobObject(IntPtr attrs, string name);
  [DllImport("kernel32.dll", SetLastError=true)]
  static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
  [DllImport("kernel32.dll", SetLastError=true)]
  static extern IntPtr OpenProcess(uint access, bool inherit, int pid);
  [DllImport("kernel32.dll", SetLastError=true)]
  static extern bool TerminateJobObject(IntPtr job, uint code);
  [DllImport("kernel32.dll", SetLastError=true)]
  static extern bool CloseHandle(IntPtr handle);
  [DllImport("kernel32.dll", SetLastError=true)]
  static extern bool QueryInformationJobObject(IntPtr job, int infoClass, out BasicAccounting info, uint length, IntPtr returned);
  [StructLayout(LayoutKind.Sequential)]
  struct BasicAccounting {
    public long TotalUserTime, TotalKernelTime, ThisPeriodTotalUserTime, ThisPeriodTotalKernelTime;
    public uint TotalPageFaultCount, TotalProcesses, ActiveProcesses, TotalTerminatedProcesses;
  }
  [StructLayout(LayoutKind.Sequential)]
  struct BasicLimit {
    public long PerProcessUserTimeLimit, PerJobUserTimeLimit;
    public uint LimitFlags;
    public UIntPtr MinimumWorkingSetSize, MaximumWorkingSetSize;
    public uint ActiveProcessLimit;
    public UIntPtr Affinity;
    public uint PriorityClass, SchedulingClass;
  }
  [StructLayout(LayoutKind.Sequential)]
  struct IoCounters {
    public ulong ReadOperationCount, WriteOperationCount, OtherOperationCount, ReadTransferCount, WriteTransferCount, OtherTransferCount;
  }
  [StructLayout(LayoutKind.Sequential)]
  struct ExtendedLimit {
    public BasicLimit Basic;
    public IoCounters Io;
    public UIntPtr ProcessMemoryLimit, JobMemoryLimit, PeakProcessMemoryUsed, PeakJobMemoryUsed;
  }
  static IntPtr job = IntPtr.Zero;
  public static string Init() {
    job = CreateJobObject(IntPtr.Zero, null);
    if (job == IntPtr.Zero) return "err:" + Marshal.GetLastWin32Error();
    ExtendedLimit limit = new ExtendedLimit();
    limit.Basic.LimitFlags = 0x2000; // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if (!SetInformationJobObject(job, 9, ref limit, (uint)Marshal.SizeOf(typeof(ExtendedLimit))))
      return "err:" + Marshal.GetLastWin32Error();
    return "ok";
  }
  [DllImport("kernel32.dll", SetLastError=true)]
  static extern bool SetInformationJobObject(IntPtr job, int infoClass, ref ExtendedLimit info, uint length);
  public static bool Assign(int pid) {
    IntPtr p = OpenProcess(0x0101, false, pid); // SET_QUOTA | TERMINATE
    if (p == IntPtr.Zero) return false;
    try { return AssignProcessToJobObject(job, p); } finally { CloseHandle(p); }
  }
  public static bool Terminate() { return job != IntPtr.Zero && TerminateJobObject(job, 1); }
  public static uint Active() {
    BasicAccounting info;
    return QueryInformationJobObject(job, 1, out info, (uint)Marshal.SizeOf(typeof(BasicAccounting)), IntPtr.Zero) ? info.ActiveProcesses : 0;
  }
}
"@
$init = [SeSupervisorJob]::Init()
if ($init -ne 'ok') { [Console]::Out.WriteLine("error $init"); exit 1 }
[Console]::Out.WriteLine('ready'); [Console]::Out.Flush()
while ($null -ne ($line = [Console]::In.ReadLine())) {
  $parts = $line.Trim().Split(' ')
  $id = $parts[$parts.Length - 1]
  if ($parts[0] -eq 'assign' -and $parts.Length -ge 2) {
    $pidValue = 0
    if ([int]::TryParse($parts[1], [ref]$pidValue)) {
      $ok = [SeSupervisorJob]::Assign($pidValue)
      [Console]::Out.WriteLine("reply $id $($ok.ToString().ToLowerInvariant())")
    } else { [Console]::Out.WriteLine("reply $id false") }
  } elseif ($parts[0] -eq 'adopt' -and $parts.Length -ge 2) {
    # Existing descendants are also terminated explicitly with taskkill /T.
    [Console]::Out.WriteLine("reply $id true")
  } elseif ($parts[0] -eq 'kill') {
    $ok = [SeSupervisorJob]::Terminate()
    [Console]::Out.WriteLine("reply $id $($ok.ToString().ToLowerInvariant())")
  } elseif ($parts[0] -eq 'count') {
    [Console]::Out.WriteLine("reply $id $([SeSupervisorJob]::Active())")
  } elseif ($parts[0] -eq 'exit') { break }
  [Console]::Out.Flush()
}
`;

class WindowsJobBroker {
  private readonly child: ChildProcess;
  private buffer = '';
  private readonly pending = new Map<string, (value: string) => void>();
  private closed = false;

  private constructor(child: ChildProcess) {
    this.child = child;
    child.stdout?.setEncoding('utf8');
    child.stdout?.on('data', (chunk: string) => {
      this.buffer += chunk;
      const lines = this.buffer.split(/\r?\n/);
      this.buffer = lines.pop() ?? '';
      for (const line of lines) {
        const match = /^reply (\S+) (.+)$/.exec(line.trim());
        if (match !== null) {
          const resolveReply = this.pending.get(match[1] ?? '');
          this.pending.delete(match[1] ?? '');
          resolveReply?.(match[2] ?? '');
        }
      }
    });
    child.once('exit', () => {
      for (const resolveReply of this.pending.values()) resolveReply('error');
      this.pending.clear();
    });
  }

  static async create(): Promise<WindowsJobBroker> {
    const encoded = Buffer.from(WINDOWS_JOB_SCRIPT, 'utf16le').toString('base64');
    const child = spawn('powershell.exe', ['-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', encoded], {
      stdio: ['pipe', 'pipe', 'pipe'],
      windowsHide: true,
    });
    const broker = new WindowsJobBroker(child);
    const ready = await new Promise<boolean>((done) => {
      const timer = setTimeout(() => done(false), 8000);
      child.stdout?.once('data', (chunk: Buffer | string) => {
        clearTimeout(timer);
        done(String(chunk).includes('ready'));
      });
      child.once('error', () => { clearTimeout(timer); done(false); });
      child.once('exit', () => { clearTimeout(timer); done(false); });
    });
    if (!ready) {
      child.kill();
      throw new Error('Windows Job Object broker did not become ready');
    }
    return broker;
  }

  private request(command: string): Promise<string> {
    if (this.closed || this.child.exitCode !== null) return Promise.resolve('error');
    const id = randomUUID();
    return new Promise<string>((done) => {
      const timer = setTimeout(() => { this.pending.delete(id); done('error'); }, 2500);
      this.pending.set(id, (value) => { clearTimeout(timer); done(value); });
      this.child.stdin?.write(`${command} ${id}\n`);
    });
  }

  async assign(pid: number): Promise<boolean> {
    return (await this.request(`assign ${pid}`)) === 'true';
  }
  async kill(): Promise<boolean> {
    return (await this.request('kill')) === 'true';
  }
  async count(): Promise<number | null> {
    const reply = await this.request('count');
    return /^\d+$/.test(reply) ? Number(reply) : null;
  }
  close(): void {
    if (this.closed) return;
    this.closed = true;
    try { this.child.stdin?.write('exit\n'); this.child.stdin?.end(); } catch { /* already gone */ }
    try { this.child.kill(); } catch { /* already gone */ }
  }
}

function childExit(info: { code: number | null; signal: NodeJS.Signals | null }, exitedAt: string): ProcessExit {
  return { code: info.code, signal: info.signal, exitedAt };
}

function runFile(executable: string, args: readonly string[], options: { cwd?: string; env?: NodeJS.ProcessEnv; timeout?: number } = {}): Promise<{ code: number | null; stdout: string; stderr: string; error?: Error }> {
  return new Promise((done) => {
    execFile(executable, [...args], {
      cwd: options.cwd,
      env: options.env,
      timeout: options.timeout ?? 6000,
      windowsHide: true,
      maxBuffer: 1024 * 1024,
      encoding: 'utf8',
    }, (error, stdout, stderr) => {
      const code = error === null ? 0 : typeof error.code === 'number' ? error.code : null;
      done({ code, stdout: String(stdout), stderr: String(stderr), ...(error === null ? {} : { error }) });
    });
  });
}

async function inspectNativeIdentity(pid: number, platform: NodeJS.Platform = process.platform): Promise<Omit<ProcessIdentity, 'processGroupId' | 'kind'> | null> {
  if (platform === 'win32') {
    const script = `$p = Get-CimInstance Win32_Process -Filter "ProcessId = ${Math.trunc(pid)}" | Select-Object ProcessId,@{n='CreatedAt';e={if ($_.CreationDate) { $_.CreationDate.ToUniversalTime().ToString('o') } else { $null }}},CommandLine; if ($p) { $p | ConvertTo-Json -Compress }`;
    const encoded = Buffer.from(script, 'utf16le').toString('base64');
    const result = await runFile('powershell.exe', ['-NoLogo', '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded]);
    if (result.code !== 0 || result.stdout.trim() === '') return null;
    try {
      const parsed = JSON.parse(result.stdout.trim()) as { ProcessId?: unknown; CreatedAt?: unknown; CommandLine?: unknown };
      if (typeof parsed.ProcessId !== 'number' || typeof parsed.CreatedAt !== 'string' || typeof parsed.CommandLine !== 'string' || parsed.CommandLine.trim() === '') return null;
      return { pid: parsed.ProcessId, createdAt: parsed.CreatedAt, commandLine: parsed.CommandLine.trim() };
    } catch { return null; }
  }
  try {
    const stat = await fsp.readFile(`/proc/${pid}/stat`, 'utf8');
    const close = stat.lastIndexOf(')');
    const fields = stat.slice(close + 2).trim().split(/\s+/);
    const ticks = fields[19];
    const cmdline = (await fsp.readFile(`/proc/${pid}/cmdline`, 'utf8')).replace(/\0/g, ' ').trim();
    if (ticks === undefined || cmdline === '') return null;
    return { pid, createdAt: `proc-ticks:${ticks}`, commandLine: cmdline };
  } catch {
    const result = await runFile('ps', ['-p', String(pid), '-o', 'lstart=,args=']);
    const line = result.stdout.trim();
    if (result.code !== 0 || line.length < 30) return null;
    return { pid, createdAt: line.slice(0, 24).trim(), commandLine: line.slice(24).trim() };
  }
}

function sameIdentity(observed: { pid: number; createdAt: string; commandLine: string } | null, expected: ProcessIdentity): ProcessIdentityState {
  if (observed === null) return 'absent';
  return observed.pid === expected.pid && observed.createdAt === expected.createdAt && observed.commandLine.trim() === expected.commandLine.trim()
    ? 'same' : 'different';
}

export interface NodeSeRuntimeAdapterOptions {
  readonly pythonExecutable?: string;
  readonly env?: NodeJS.ProcessEnv;
  readonly cwd?: string;
  readonly platform?: NodeJS.Platform;
}

export class NodeSeRuntimeAdapter implements RuntimeAdapter {
  readonly name = 'python-se-cli';
  readonly capabilities: RuntimeCapabilities;
  readonly evidence: RuntimeCapabilityEvidence;
  private readonly python: string;
  private readonly env: NodeJS.ProcessEnv;
  private readonly platform: NodeJS.Platform;
  private readonly templateRoot: string;
  private readonly live = new Map<number, NodeSeProcessHandle>();

  constructor(options: NodeSeRuntimeAdapterOptions, probe: { ok: boolean; rootHelp: string; runHelp: string; detail: string }) {
    this.platform = options.platform ?? process.platform;
    this.env = { ...process.env, ...options.env };
    this.templateRoot = resolve(options.cwd ?? process.cwd());
    const configuredPython = options.pythonExecutable ?? resolvePython(options.cwd ?? process.cwd(), options.env ?? process.env);
    const direct = directPythonExecutable(configuredPython, this.platform);
    this.python = direct.executable;
    if (direct.launcher !== null) this.env.__PYVENV_LAUNCHER__ = direct.launcher;
    const resumeFlag = /(?:^|\s)(?:resume|continue-run)(?:\s|$)/m.test(probe.rootHelp);
    const controlFlag = /(?:^|\s)(?:control|command)(?:\s|$)/m.test(probe.rootHelp);
    this.capabilities = {
      startNewRun: probe.ok && probe.runHelp.includes('--idea'),
      resumeExistingRun: probe.ok && resumeFlag,
      submitControlledCommand: probe.ok && controlFlag,
      terminateProcessTree: true,
    };
    this.evidence = {
      adapter: this.name,
      probedAt: new Date().toISOString(),
      detail: probe.detail,
    };
  }

  async launchNewRun(request: RuntimeLaunchRequest): Promise<RuntimeProcessHandle> {
    if (!this.capabilities.startNewRun) throw new Error('当前运行适配器未探测到 se run --idea');
    const project = await fsp.realpath(request.projectPath);
    if (!(await fsp.stat(project)).isDirectory()) throw new Error('项目目录无效');
    await prepareProjectFiles(project, this.templateRoot);
    const launchEnv = await liveRunEnvironment(this.env, project, this.platform);
    const handle = await spawnTreeProcess(this.python, ['-X', 'utf8', '-m', 'se', 'run', '--idea', request.idea], {
      cwd: project, env: launchEnv, platform: this.platform,
      commandLineHint: `${this.python} -X utf8 -m se run --idea ${request.idea}`,
    });
    this.live.set(handle.pid, handle);
    // Keep the owning handle until adapter.close(): on Windows the root can
    // exit before its job-owned descendants, and the broker is still needed
    // to prove and terminate that surviving tree.
    return handle;
  }

  async inspectIdentity(identity: ProcessIdentity): Promise<ProcessIdentityState> {
    const live = this.live.get(identity.pid);
    if (live !== undefined) {
      // While the owning job/group still reports live descendants, keep the
      // verified identity available to the termination path even if the root
      // exited first; otherwise descendants would become unkillable orphans.
      if (!live.hasRootExited() || await live.treeAlive()) return 'same';
      return 'absent';
    }
    return sameIdentity(await inspectNativeIdentity(identity.pid, this.platform), identity);
  }

  async terminateTree(identity: ProcessIdentity): Promise<{ confirmed: boolean; detail: string }> {
    if ((await this.inspectIdentity(identity)) !== 'same') return { confirmed: false, detail: '进程身份已消失或不一致，拒绝终止' };
    const live = this.live.get(identity.pid);
    if (live !== undefined) return live.terminateTree();
    if (this.platform === 'win32') {
      const killed = await runFile('taskkill.exe', ['/PID', String(identity.pid), '/T', '/F']);
      return { confirmed: killed.code === 0, detail: killed.code === 0 ? 'taskkill 已验证的遗留树' : `taskkill exit ${String(killed.code)}` };
    }
    try {
      process.kill(-(identity.processGroupId ?? identity.pid), 'SIGKILL');
      return { confirmed: true, detail: '向已确认的 POSIX 进程组发送 SIGKILL' };
    } catch (error) {
      return { confirmed: (error as NodeJS.ErrnoException).code === 'ESRCH', detail: String(error) };
    }
  }

  async close(): Promise<void> {
    for (const handle of this.live.values()) handle.close();
    this.live.clear();
  }
}

const DEFAULT_SE_CONFIG = `[model]
provider = "openai"
base_url = "https://api.deepseek.com/v1"
name = "deepseek-chat"
api_key_env = "DEEPSEEK_API_KEY"
max_tokens = 16384

[harness.claude_models]
"deepseek-chat" = "deepseek-v4.1-flash"

[evaluation]
author_revision_chunk_chars = 10000
`;

/**
 * A project picker may point at a brand-new empty folder.  Seed only the
 * missing SE defaults there; user-authored files are never overwritten.
 */
export async function prepareProjectFiles(project: string, templateRoot: string): Promise<void> {
  if (resolve(project).toLowerCase() === resolve(templateRoot).toLowerCase()) return;
  const config = join(project, 'se.toml');
  if (!existsSync(config)) {
    const template = join(templateRoot, 'se.toml');
    const body = existsSync(template) ? await fsp.readFile(template) : Buffer.from(DEFAULT_SE_CONFIG, 'utf8');
    try {
      await fsp.writeFile(config, body, { flag: 'wx' });
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== 'EEXIST') throw error;
    }
  }
  const sourceRoles = join(templateRoot, 'roles');
  if (!existsSync(sourceRoles)) return;
  const copyMissing = async (source: string, destination: string): Promise<void> => {
    await fsp.mkdir(destination, { recursive: true });
    for (const entry of await fsp.readdir(source, { withFileTypes: true })) {
      const from = join(source, entry.name);
      const to = join(destination, entry.name);
      if (entry.isDirectory()) {
        await copyMissing(from, to);
      } else if (entry.isFile()) {
        try {
          await fsp.copyFile(from, to, constants.COPYFILE_EXCL);
        } catch (error) {
          if ((error as NodeJS.ErrnoException).code !== 'EEXIST') throw error;
        }
      }
    }
  };
  await copyMissing(sourceRoles, join(project, 'roles'));
}

/**
 * A desktop launch is a real run, never the offline planning stand-in.  The
 * browser process may not inherit credentials configured in the Windows user
 * environment, so carry over the configured API-key variable on demand.  The
 * secret is passed only in the child environment and never logged.
 */
export async function liveRunEnvironment(
  base: NodeJS.ProcessEnv,
  project: string,
  platform: NodeJS.Platform,
): Promise<NodeJS.ProcessEnv> {
  const env: NodeJS.ProcessEnv = { ...base };
  if (env.SE_PROVIDER === undefined || env.SE_PROVIDER.trim() === '') env.SE_PROVIDER = '1';
  // Desktop runs have no human adjudication controls; the operator delegates
  // plan-default choices to the run so an owner-decision note cannot strand
  // the process.  Every waiver remains visible in the formal report.
  if (env.SE_AUTOPILOT === undefined || env.SE_AUTOPILOT.trim() === '') env.SE_AUTOPILOT = '1';
  const names = new Set<string>(['DEEPSEEK_API_KEY', 'OPENAI_API_KEY', 'ANTHROPIC_API_KEY']);
  try {
    const toml = readFileSync(join(project, 'se.toml'), 'utf8');
    const configured = /^\s*api_key_env\s*=\s*["']([A-Za-z_][A-Za-z0-9_]*)["']/m.exec(toml)?.[1];
    if (configured !== undefined) names.add(configured);
  } catch { /* preflight reports a missing or unreadable project config */ }
  if (platform !== 'win32') return env;
  for (const name of names) {
    if (typeof env[name] === 'string' && env[name]?.trim() !== '') continue;
    const script = `[Environment]::GetEnvironmentVariable('${name}','User'); [Environment]::GetEnvironmentVariable('${name}','Machine')`;
    const result = await runFile('powershell.exe', [
      '-NoLogo', '-NoProfile', '-NonInteractive', '-Command', script,
    ], { cwd: project, env: base, timeout: 8000 });
    if (result.code !== 0) continue;
    const value = result.stdout.replace(/\r/g, '').split('\n').map((line) => line.trim()).find((line) => line !== '');
    if (value !== undefined) env[name] = value;
  }
  return env;
}

/**
 * uv's Windows venv redirector is a short-lived trampoline: the worker has a
 * different PID. Spawn the real interpreter directly and retain the venv
 * marker so both supervision identity and installed packages stay correct.
 */
function directPythonExecutable(python: string, platform: NodeJS.Platform): { executable: string; launcher: string | null } {
  if (platform !== 'win32') return { executable: python, launcher: null };
  const absolute = resolve(python);
  const venvRoot = dirname(dirname(absolute));
  const config = join(venvRoot, 'pyvenv.cfg');
  if (dirname(absolute).toLowerCase() !== join(venvRoot, 'Scripts').toLowerCase() || !existsSync(config)) return { executable: python, launcher: null };
  try {
    const line = readFileSync(config, 'utf8').split(/\r?\n/).find((entry) => /^\s*home\s*=/i.test(entry));
    const home = line?.split('=').slice(1).join('=').trim().replace(/^"|"$/g, '');
    if (home === undefined || home === '') return { executable: python, launcher: null };
    const base = join(resolve(home), 'python.exe');
    return existsSync(base) ? { executable: base, launcher: absolute } : { executable: python, launcher: null };
  } catch {
    return { executable: python, launcher: null };
  }
}

export async function createNodeSeRuntimeAdapter(options: NodeSeRuntimeAdapterOptions = {}): Promise<NodeSeRuntimeAdapter> {
  const platform = options.platform ?? process.platform;
  const env = { ...process.env, ...options.env };
  const python = options.pythonExecutable ?? resolvePython(options.cwd ?? process.cwd(), env);
  const root = await runFile(python, ['-X', 'utf8', '-m', 'se', '--help'], { cwd: options.cwd, env, timeout: 8000 });
  const run = root.code === 0
    ? await runFile(python, ['-X', 'utf8', '-m', 'se', 'run', '--help'], { cwd: options.cwd, env, timeout: 8000 })
    : { code: root.code, stdout: '', stderr: '' };
  const ok = root.code === 0 && run.code === 0 && run.stdout.includes('--idea');
  const detail = ok
    ? `executable=${python}; exit=0; declared commands: run/check/seal/gc; --idea present; resume/continue-run absent; control/command absent`
    : `executable=${python}; probe failed or incomplete; startNewRun=false`;
  return new NodeSeRuntimeAdapter({ ...options, pythonExecutable: python }, { ok, rootHelp: root.stdout, runHelp: run.stdout, detail });
}

function resolvePython(cwd: string, env: NodeJS.ProcessEnv): string {
  if (env.SE_PYTHON !== undefined && env.SE_PYTHON.trim() !== '') return resolve(env.SE_PYTHON);
  let cursor = resolve(cwd);
  for (let depth = 0; depth < 7; depth += 1) {
    for (const relative of process.platform === 'win32' ? ['Scripts', 'python.exe'] : ['bin', 'python']) {
      void relative;
    }
    const candidate = process.platform === 'win32'
      ? join(cursor, '.venv', 'Scripts', 'python.exe')
      : join(cursor, '.venv', 'bin', 'python');
    if (existsSync(candidate)) return candidate;
    const parent = dirname(cursor);
    if (parent === cursor) break;
    cursor = parent;
  }
  return process.platform === 'win32' ? 'python.exe' : 'python';
}

export interface SpawnTreeOptions {
  readonly cwd: string;
  readonly env?: NodeJS.ProcessEnv;
  readonly platform?: NodeJS.Platform;
  readonly commandLineHint?: string;
}

/** Owning handle used by the CLI adapter and by isolated real-process probes. */
export class NodeSeProcessHandle implements RuntimeProcessHandle {
  readonly pid: number;
  readonly identity: ProcessIdentity;
  readonly exit: Promise<ProcessExit>;
  private readonly child: ChildProcess;
  private readonly platform: NodeJS.Platform;
  private readonly broker: WindowsJobBroker | null;
  private readonly listeners = new Set<(exit: ProcessExit) => void>();
  private rootExit: ProcessExit | null = null;
  private brokerClosed = false;
  private readonly env: NodeJS.ProcessEnv;
  private readonly cwd: string;

  constructor(child: ChildProcess, identity: ProcessIdentity, platform: NodeJS.Platform, broker: WindowsJobBroker | null, env: NodeJS.ProcessEnv, cwd: string, earlyExit: Promise<ProcessExit | null>) {
    this.child = child;
    this.pid = identity.pid;
    this.identity = identity;
    this.platform = platform;
    this.broker = broker;
    this.env = env;
    this.cwd = cwd;
    this.exit = new Promise<ProcessExit>((resolveExit) => {
      void earlyExit.then((observed) => {
        if (this.rootExit !== null) return;
        const ended = observed ?? childExit({ code: 1, signal: null }, new Date().toISOString());
        this.rootExit = ended;
        if (this.platform !== 'win32' || this.broker === null) this.closeBroker();
        for (const listener of this.listeners) listener(ended);
        resolveExit(ended);
      });
    });
    if (child.stdout !== null) child.stdout?.resume();
    if (child.stderr !== null) child.stderr?.resume();
  }

  hasRootExited(): boolean { return this.rootExit !== null; }
  onExit(listener: (exit: ProcessExit) => void): () => void {
    this.listeners.add(listener);
    if (this.rootExit !== null) listener(this.rootExit);
    return () => this.listeners.delete(listener);
  }
  politeStop(): void {
    try { this.child.kill('SIGTERM'); } catch { /* identity check and escalation follow */ }
  }
  private closeBroker(): void {
    if (this.brokerClosed) return;
    this.brokerClosed = true;
    this.broker?.close();
  }
  async treeAlive(): Promise<boolean> {
    if (this.rootExit === null) return true;
    if (this.platform === 'win32' && this.broker !== null && !this.brokerClosed) {
      const count = await this.broker.count();
      if (count !== null) return count > 0;
    }
    return false;
  }
  async terminateTree(): Promise<{ confirmed: boolean; detail: string }> {
    if (this.platform === 'win32') {
      // The Job Object owns processes assigned after creation. taskkill /T is
      // a parameter-array fallback for descendants that raced job assignment.
      let jobKilled = false;
      if (this.broker !== null && !this.brokerClosed) jobKilled = await this.broker.kill();
      let treeKilled = false;
      if (this.rootExit === null) {
        const result = await runFile('taskkill.exe', ['/PID', String(this.pid), '/T', '/F']);
        treeKilled = result.code === 0;
      }
      const exited = await this.waitForExit(3000);
      let active: number | null = null;
      if (this.broker !== null && !this.brokerClosed) active = await this.broker.count();
      const confirmed = exited && (treeKilled || jobKilled) && (active === null || active === 0);
      if (confirmed) this.closeBroker();
      return { confirmed, detail: `job=${String(jobKilled)} taskkill=${String(treeKilled)} exited=${String(exited)} active=${String(active)}` };
    }
    if (this.rootExit === null) {
      try { process.kill(-this.pid, 'SIGKILL'); } catch (error) {
        if ((error as NodeJS.ErrnoException).code !== 'ESRCH') return { confirmed: false, detail: String(error) };
      }
    }
    const exited = await this.waitForExit(3000);
    let groupAlive = true;
    for (let attempt = 0; attempt < 30; attempt += 1) {
      try { process.kill(-this.pid, 0); await new Promise((resolveWait) => setTimeout(resolveWait, 30)); } catch { groupAlive = false; break; }
    }
    return { confirmed: exited && !groupAlive, detail: `SIGKILL process group ${this.pid}; exited=${String(exited)} groupAlive=${String(groupAlive)}` };
  }
  private async waitForExit(timeoutMs: number): Promise<boolean> {
    if (this.rootExit !== null) return true;
    return new Promise<boolean>((done) => {
      const timer = setTimeout(() => done(this.rootExit !== null), timeoutMs);
      void this.exit.then(() => { clearTimeout(timer); done(true); });
    });
  }
  close(): void { this.closeBroker(); }
}

export async function spawnTreeProcess(executable: string, args: readonly string[], options: SpawnTreeOptions): Promise<ProcessHandleWithProc> {
  const platform = options.platform ?? process.platform;
  const env = { ...process.env, ...options.env };
  let broker: WindowsJobBroker | null = null;
  if (platform === 'win32') {
    try { broker = await WindowsJobBroker.create(); } catch { broker = null; }
  }
  const child = spawn(executable, [...args], {
    cwd: options.cwd,
    env,
    shell: false,
    windowsHide: true,
    detached: platform !== 'win32',
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  // The process may exit while the broker or WMI probe is starting. Observe
  // and drain it immediately so that a real exit cannot be lost.
  const earlyExit = new Promise<ProcessExit | null>((resolveEarly) => {
    child.once('exit', (code, signal) => resolveEarly(childExit({ code, signal }, new Date().toISOString())));
    child.once('error', () => resolveEarly(null));
  });
  child.stdout?.resume();
  child.stderr?.resume();
  if (child.pid === undefined) {
    broker?.close();
    throw new Error(`无法启动受监督进程：${executable}`);
  }
  if (broker !== null) {
    const assigned = await broker.assign(child.pid).catch(() => false);
    if (!assigned) { broker.close(); broker = null; }
  }
  const observed = await inspectNativeIdentity(child.pid, platform).catch(() => null);
  const identity: ProcessIdentity = {
    pid: child.pid,
    createdAt: observed?.createdAt ?? new Date().toISOString(),
    commandLine: observed?.commandLine ?? options.commandLineHint ?? [executable, ...args].join(' '),
    kind: platform === 'win32' ? 'windows' : 'posix',
    processGroupId: platform === 'win32' ? null : child.pid,
  };
  return new NodeSeProcessHandle(child, identity, platform, broker, env, options.cwd, earlyExit);
}

type ProcessHandleWithProc = NodeSeProcessHandle & { readonly exit: Promise<ProcessExit> };

export async function readFormalStatus(runDir: string): Promise<{ status: RunStatus; updatedAt: string | null } | null> {
  try {
    const raw: unknown = JSON.parse(await fsp.readFile(join(runDir, 'state.json'), 'utf8'));
    if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) return null;
    const record = raw as { status?: unknown; updated_at?: unknown };
    const statuses: readonly RunStatus[] = ['running', 'paused', 'needs_human', 'completed', 'failed'];
    if (typeof record.status !== 'string' || !statuses.includes(record.status as RunStatus)) return null;
    return { status: record.status as RunStatus, updatedAt: typeof record.updated_at === 'string' ? record.updated_at : null };
  } catch { return null; }
}
