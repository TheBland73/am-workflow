/** Read-only project preflight. The start route repeats this check before spawning anything. */
import { spawn } from 'node:child_process';
import * as fsp from 'node:fs/promises';
import { constants as fsConstants } from 'node:fs';
import { dirname, isAbsolute, join, resolve, sep } from 'node:path';
import {
  isRunId,
  type PreflightCategory,
  type PreflightCheck,
  type PreflightResult,
  type ResumableRun,
} from '../../shared/app-contract.ts';
import type { RunSupervisorPort } from './run-supervisor.ts';
import { resolvePythonExecutable } from './environment-service.ts';
import { readSealState } from './run-access.ts';
import { readFormalStatus } from './runtime-adapter.ts';

export interface PreflightServiceOptions {
  /** Application checkout whose Python package is probed (not the target project). */
  readonly projectRoot: string;
  readonly env?: NodeJS.ProcessEnv;
  readonly now?: () => number;
  readonly timeoutMs?: number;
  readonly pythonExecutable?: string;
  readonly getSupervisor?: () => RunSupervisorPort | undefined;
}

export interface PreflightService {
  check(projectPath: string): Promise<PreflightResult>;
}

interface ProbeOutput {
  readonly stage: 'runtime' | 'config' | 'ok';
  readonly ok: boolean;
  readonly message?: string;
  readonly version?: string;
  readonly runsDir?: string;
  readonly configExists?: boolean;
}

interface SpawnOutput {
  readonly stdout: string;
  readonly stderr: string;
  readonly code: number | null;
  readonly timedOut: boolean;
  readonly spawnError: NodeJS.ErrnoException | null;
}

function runBounded(command: string, args: readonly string[], options: { cwd: string; env: NodeJS.ProcessEnv; timeoutMs: number }): Promise<SpawnOutput> {
  return new Promise((done) => {
    let stdout = '';
    let stderr = '';
    let timedOut = false;
    let settled = false;
    let child: ReturnType<typeof spawn>;
    try {
      child = spawn(command, [...args], { cwd: options.cwd, env: options.env, windowsHide: true, shell: false, stdio: ['ignore', 'pipe', 'pipe'] });
    } catch (error) {
      done({ stdout, stderr, code: null, timedOut, spawnError: error as NodeJS.ErrnoException });
      return;
    }
    const finish = (result: SpawnOutput): void => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      done(result);
    };
    const timer = setTimeout(() => {
      timedOut = true;
      child.kill();
      finish({ stdout, stderr, code: null, timedOut, spawnError: null });
    }, Math.max(1, options.timeoutMs));
    child.stdout?.on('data', (chunk: Buffer | string) => { if (stdout.length < 16_384) stdout += String(chunk); });
    child.stderr?.on('data', (chunk: Buffer | string) => { if (stderr.length < 4_096) stderr += String(chunk); });
    child.once('error', (error: NodeJS.ErrnoException) => finish({ stdout, stderr, code: null, timedOut, spawnError: error }));
    child.once('close', (code) => finish({ stdout, stderr, code, timedOut, spawnError: null }));
  });
}

const PROBE_SCRIPT = [
  'import json, sys',
  'try:',
  '    import se',
  '    from se import load_config',
  '    version = str(getattr(se, "__version__", "unknown"))',
  'except Exception as exc:',
  '    print(json.dumps({"stage": "runtime", "ok": False, "message": str(exc)[:400]}, ensure_ascii=False))',
  '    raise SystemExit(0)',
  'try:',
  '    from pathlib import Path',
  '    import tomllib',
  '    config_path = Path(sys.argv[1])',
  '    cfg = load_config(config_path)',
  '    runs = str(getattr(getattr(cfg, "paths", None), "runs_dir", "runs"))',
  '    exists = config_path.exists()',
  '    print(json.dumps({"stage": "ok", "ok": True, "version": version, "runsDir": runs, "configExists": exists}, ensure_ascii=False))',
  'except Exception as exc:',
  '    print(json.dumps({"stage": "config", "ok": False, "version": version, "message": str(exc)[:400]}, ensure_ascii=False))',
].join('\n');

function shortError(value: string): string {
  return value.replace(/\s+/g, ' ').trim().slice(0, 240) || '未知错误';
}

function pass(id: string, category: PreflightCategory, reason: string, hint: string | null = null): PreflightCheck {
  return { id, category, level: 'pass', reason, hint };
}

function warn(id: string, category: PreflightCategory, reason: string, hint: string | null): PreflightCheck {
  return { id, category, level: 'warn', reason, hint };
}

function block(id: string, category: PreflightCategory, reason: string, hint: string | null): PreflightCheck {
  return { id, category, level: 'block', reason, hint };
}

function canonicalKey(path: string): string {
  const normalized = resolve(path);
  return process.platform === 'win32' ? normalized.toLowerCase() : normalized;
}

async function nearestWritableDirectory(target: string): Promise<{ ok: true; existed: boolean } | { ok: false }> {
  let cursor = resolve(target);
  for (let depth = 0; depth < 40; depth += 1) {
    try {
      const stat = await fsp.stat(cursor);
      if (!stat.isDirectory()) return { ok: false };
      try {
        await fsp.access(cursor, fsConstants.W_OK);
        return { ok: true, existed: depth === 0 };
      } catch {
        return { ok: false };
      }
    } catch (error) {
      const code = (error as NodeJS.ErrnoException).code;
      if (code !== 'ENOENT' && code !== 'ENOTDIR') return { ok: false };
      const parent = dirname(cursor);
      if (parent === cursor) return { ok: false };
      cursor = parent;
    }
  }
  return { ok: false };
}

async function probeRuntime(python: string, projectRoot: string, configPath: string, env: NodeJS.ProcessEnv, timeoutMs: number): Promise<ProbeOutput> {
  const pathDelimiter = sep === '\\' ? ';' : ':';
  const pythonPath = [join(projectRoot, 'src'), env.PYTHONPATH].filter((part): part is string => typeof part === 'string' && part !== '').join(pathDelimiter);
  const childEnv: NodeJS.ProcessEnv = { ...env, PYTHONPATH: pythonPath, PYTHONIOENCODING: 'utf-8' };
  let result: SpawnOutput;
  try {
    result = await runBounded(python, ['-X', 'utf8', '-c', PROBE_SCRIPT, configPath], { cwd: projectRoot, env: childEnv, timeoutMs });
  } catch (error) {
    return { stage: 'runtime', ok: false, message: shortError(error instanceof Error ? error.message : String(error)) };
  }
  if (result.timedOut) return { stage: 'runtime', ok: false, message: `探测超时（${timeoutMs} ms）` };
  if (result.spawnError !== null) return { stage: 'runtime', ok: false, message: shortError(result.spawnError.message) };
  const line = result.stdout.trim().split(/\r?\n/).filter((item) => item.trim() !== '').at(-1);
  if (line !== undefined) {
    try {
      const parsed = JSON.parse(line) as Partial<ProbeOutput>;
      if ((parsed.stage === 'runtime' || parsed.stage === 'config' || parsed.stage === 'ok') && typeof parsed.ok === 'boolean') {
        return {
          stage: parsed.stage,
          ok: parsed.ok,
          ...(typeof parsed.message === 'string' ? { message: shortError(parsed.message) } : {}),
          ...(typeof parsed.version === 'string' ? { version: parsed.version } : {}),
          ...(typeof parsed.runsDir === 'string' ? { runsDir: parsed.runsDir } : {}),
          ...(typeof parsed.configExists === 'boolean' ? { configExists: parsed.configExists } : {}),
        };
      }
    } catch {
      // A non-JSON line is summarized below without returning raw stderr or traceback.
    }
  }
  const detail = result.stderr.trim() !== '' ? result.stderr : result.stdout;
  return { stage: 'runtime', ok: false, message: `Python 探测未返回有效结果（退出码 ${String(result.code ?? '无')}）：${shortError(detail)}` };
}

async function listResumableRuns(runsDir: string, activeRunIds: ReadonlySet<string>): Promise<ResumableRun[]> {
  let entries;
  try {
    entries = await fsp.readdir(runsDir, { withFileTypes: true });
  } catch {
    return [];
  }
  const candidates: ResumableRun[] = [];
  for (const entry of entries) {
    if (!entry.isDirectory() || !isRunId(entry.name) || activeRunIds.has(entry.name)) continue;
    const runDir = join(runsDir, entry.name);
    try {
      const seal = await readSealState(runDir);
      if (seal.kind === 'sealed' || seal.kind === 'invalid') continue;
      const formal = await readFormalStatus(runDir);
      if (formal === null || formal.status === 'completed') continue;
      candidates.push({ runId: entry.name, status: formal.status, updatedAt: formal.updatedAt });
    } catch {
      // An unreadable or racing directory is not advertised as resumable.
    }
  }
  candidates.sort((left, right) => {
    const byTime = (right.updatedAt ?? '').localeCompare(left.updatedAt ?? '');
    return byTime !== 0 ? byTime : right.runId.localeCompare(left.runId);
  });
  return candidates;
}

export function createPreflightService(options: PreflightServiceOptions): PreflightService {
  const projectRoot = resolve(options.projectRoot);
  const env = options.env ?? process.env;
  const now = options.now ?? Date.now;
  const timeoutMs = options.timeoutMs ?? 10_000;
  const python = options.pythonExecutable ?? resolvePythonExecutable(projectRoot, env);

  async function check(projectPath: string): Promise<PreflightResult> {
    const checks: PreflightCheck[] = [];
    let canonical: string | null = null;
    const submitted = projectPath.trim();
    if (submitted === '' || submitted.includes('\0') || submitted.length > 4096) {
      checks.push(block('project', 'project', '项目目录参数无效。', '请重新选择项目目录。'));
    } else {
      try {
        const real = await fsp.realpath(resolve(submitted));
        const stat = await fsp.stat(real);
        if (!stat.isDirectory()) {
          checks.push(block('project', 'project', '所选路径不是目录。', '请选择包含项目配置和源码的文件夹。'));
        } else {
          // stat/realpath can succeed on a directory whose entries are not readable.
          await fsp.readdir(real, { withFileTypes: true });
          canonical = real;
          checks.push(pass('project', 'project', `项目目录存在且可解析：${real}`));
        }
      } catch (error) {
        const code = (error as NodeJS.ErrnoException).code;
        checks.push(block('project', 'project', code === 'ENOENT' ? '项目目录不存在。' : `项目目录不可读取（${shortError((error as Error).message)}）。`, '请确认路径拼写正确，并检查目录访问权限。'));
      }
    }

    const snapshot = (() => {
      try { return options.getSupervisor?.()?.snapshot() ?? null; } catch { return null; }
    })();
    const activeRecords = (snapshot?.records ?? []).filter((record) => ['starting', 'alive', 'stopping'].includes(record.processState));
    const activeRunIds = new Set(activeRecords.flatMap((record) => record.runId === null ? [] : [record.runId]));
    let resolvedRunsDir: string | null = null;
    let probe: ProbeOutput;
    if (canonical === null) {
      probe = { stage: 'runtime', ok: false, message: '项目目录无效，未执行加载。' };
    } else {
      probe = await probeRuntime(python, projectRoot, join(canonical, 'se.toml'), env, timeoutMs);
    }

    if (probe.stage === 'ok' && probe.ok === true) {
      checks.push(pass('runtime', 'runtime', `Python 运行层可用（SE ${probe.version ?? 'unknown'}）。`, null));
      if (probe.configExists === false) {
        checks.push(warn('config', 'config', '项目没有 se.toml，已按 SE 默认配置加载。', '可添加 se.toml 配置模型、路径与角色。'));
      } else {
        checks.push(pass('config', 'config', '项目配置已由 Python 配置加载器成功解析。'));
      }
      const rawRunsDir = probe.runsDir ?? 'runs';
      if (canonical !== null) resolvedRunsDir = isAbsolute(rawRunsDir) ? resolve(rawRunsDir) : resolve(canonical, rawRunsDir);
    } else {
      const detail = probe.message ?? '未知错误';
      if (probe.stage === 'config') {
        checks.push(pass('runtime', 'runtime', `Python 运行层可用（SE ${probe.version ?? 'unknown'}）。`, null));
        checks.push(block('config', 'config', `项目配置加载失败：${detail}`, '修正 se.toml 的语法或配置项后重新检查。'));
      } else {
        checks.push(block('runtime', 'runtime', `Python 运行层探测失败：${detail}`, '确认项目 Python 环境可运行 SE 的 src/se 包，再重新检查。'));
        checks.push(block('config', 'config', 'Python 运行层不可用，未能加载项目配置。', '先修复 Python 运行层，再重新检查配置。'));
      }
    }

    if (resolvedRunsDir !== null) {
      const output = await nearestWritableDirectory(resolvedRunsDir);
      if (!output.ok) {
        checks.push(block('output', 'output', `运行输出目录不可写：${resolvedRunsDir}`, '检查该路径是否为目录以及当前用户是否拥有写入权限。'));
        resolvedRunsDir = null;
      } else {
        checks.push(pass('output', 'output', output.existed ? `运行输出目录可写：${resolvedRunsDir}` : `运行输出目录尚未创建，最近的父目录可写：${resolvedRunsDir}`));
      }
    } else if (probe.stage !== 'ok') {
      checks.push(block('output', 'output', '配置未能加载，无法确认运行输出目录是否可写。', '修复运行层或配置后重新检查。'));
    } else {
      checks.push(block('output', 'output', '没有可用的项目目录来确定运行输出位置。', '重新选择项目目录。'));
    }

    const git = await runBounded('git', ['--version'], { cwd: canonical ?? projectRoot, env, timeoutMs: Math.min(timeoutMs, 3_000) });
    if (git.spawnError === null && !git.timedOut && git.code === 0) {
      checks.push(pass('tools', 'tools', `Git 可用（${shortError(git.stdout)}）。`));
    } else {
      checks.push(warn('tools', 'tools', '未探测到可用的 Git；版本记录相关步骤可能受影响。', '安装 Git 并确认它在 PATH 中，然后重新检查。'));
    }

    if (snapshot === null) {
      checks.push(block('supervisor', 'supervisor', '运行监督器未接入，无法启动受监督的运行。', '接入或打开带有运行监督器的桌面应用后重新检查。'));
    } else if (snapshot.capabilities.startNewRun !== true) {
      checks.push(block('supervisor', 'supervisor', '当前运行层未声明新建运行能力。', '等待运行适配器探测到新建运行能力后重新检查。'));
    } else {
      const key = canonical === null ? null : canonicalKey(canonical);
      const conflict = key === null ? undefined : activeRecords.find((record) => canonicalKey(record.projectPath) === key);
      if (conflict !== undefined) {
        checks.push(block('supervisor', 'supervisor', `该项目已有活动运行（监督 ${conflict.supervisionId}，${conflict.processState}）。`, '先到运行状态页查看或结束当前运行，再发起新运行。'));
      } else {
        checks.push(pass('supervisor', 'supervisor', '运行监督器可用，且该项目没有活动运行。'));
      }
    }

    const resumableRuns = resolvedRunsDir === null ? [] : await listResumableRuns(resolvedRunsDir, activeRunIds);
    const result: PreflightResult = {
      projectPath: canonical ?? submitted,
      ready: checks.every((item) => item.level !== 'block'),
      checks,
      resumableRuns,
      checkedAt: new Date(now()).toISOString(),
    };
    return result;
  }

  return { check };
}
