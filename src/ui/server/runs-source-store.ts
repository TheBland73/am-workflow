/**
 * Persistent source preference for the home page's run list. Selecting a
 * source never edits a project or changes the supervisor's target project.
 */
import { randomUUID } from "node:crypto";
import * as fsp from "node:fs/promises";
import { isAbsolute, join, resolve } from "node:path";
import {
  RUNS_SOURCE_MAX_PATH_LENGTH,
  RUNS_SOURCE_RECENT_LIMIT,
  type RunsSourceSnapshot,
} from "../../shared/runs-source-contract.ts";

const STORE_FILE = "runs-source.json";

export class RunsSourceInputError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "RunsSourceInputError";
  }
}

export interface RunsSourceStore {
  load(): Promise<void>;
  snapshot(): RunsSourceSnapshot;
  select(path: string): Promise<RunsSourceSnapshot>;
  reset(): Promise<RunsSourceSnapshot>;
}

interface StoredPreference {
  readonly version: 1;
  readonly currentPath: string | null;
  readonly recentPaths: readonly string[];
}

function errorCode(error: unknown): string | null {
  return typeof error === "object" && error !== null && "code" in error
    ? String((error as { code?: unknown }).code ?? "") : null;
}

function normalized(value: string): string {
  const path = resolve(value);
  return process.platform === "win32" ? path.toLocaleLowerCase("en-US") : path;
}

function samePath(left: string, right: string): boolean {
  return normalized(left) === normalized(right);
}

async function isDirectory(path: string): Promise<boolean> {
  try {
    return (await fsp.stat(path)).isDirectory();
  } catch {
    return false;
  }
}

async function isFile(path: string): Promise<boolean> {
  try {
    return (await fsp.stat(path)).isFile();
  } catch {
    return false;
  }
}

async function canonicalDirectory(path: string): Promise<string> {
  try {
    return await fsp.realpath(path);
  } catch {
    return path;
  }
}

function storedPreference(value: unknown): StoredPreference | null {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return null;
  const raw = value as Record<string, unknown>;
  if (raw.version !== 1) return null;
  const current = raw.currentPath;
  if (current !== null && (typeof current !== "string" || current.trim() === "" || current.includes("\0"))) return null;
  if (!Array.isArray(raw.recentPaths) || raw.recentPaths.length > RUNS_SOURCE_RECENT_LIMIT * 2) return null;
  if (!raw.recentPaths.every((item) => typeof item === "string" && item.trim() !== "" && !item.includes("\0"))) return null;
  return {
    version: 1,
    currentPath: current === null ? null : current.trim(),
    recentPaths: raw.recentPaths.map((item) => (item as string).trim()),
  };
}

export function createRunsSourceStore(
  defaultRunsDir: string,
  userDataDir: string | null,
): RunsSourceStore {
  const defaultPath = resolve(defaultRunsDir);
  const storeRoot = userDataDir === null ? null : resolve(userDataDir);
  const storeFile = storeRoot === null ? null : join(storeRoot, STORE_FILE);
  let selectedPath: string | null = null;
  let recentPaths: string[] = [];
  let notice: string | null = null;
  let tail: Promise<void> = Promise.resolve();

  function enqueue<T>(work: () => Promise<T>): Promise<T> {
    const run = tail.then(work, work);
    tail = run.then(() => undefined, () => undefined);
    return run;
  }

  function cleanRecent(paths: readonly string[], current: string | null): string[] {
    const result: string[] = [];
    for (const path of paths) {
      if (path === "" || samePath(path, defaultPath)) continue;
      if (current !== null && samePath(path, current)) continue;
      if (result.some((existing) => samePath(existing, path))) continue;
      result.push(path);
      if (result.length === RUNS_SOURCE_RECENT_LIMIT) break;
    }
    return result;
  }

  function snapshot(): RunsSourceSnapshot {
    return {
      currentPath: selectedPath ?? defaultPath,
      defaultPath,
      isDefault: selectedPath === null,
      recentPaths: [...recentPaths],
      notice,
    };
  }

  async function save(): Promise<string | null> {
    if (storeRoot === null || storeFile === null) return null;
    const temporary = join(storeRoot, `.runs-source.${randomUUID()}.tmp`);
    const preference: StoredPreference = {
      version: 1,
      currentPath: selectedPath,
      recentPaths,
    };
    let handle: fsp.FileHandle | null = null;
    try {
      await fsp.mkdir(storeRoot, { recursive: true });
      handle = await fsp.open(temporary, "wx", 0o600);
      await handle.writeFile(`${JSON.stringify(preference)}\n`, "utf8");
      await handle.sync();
      await handle.close();
      handle = null;
      await fsp.rename(temporary, storeFile);
      return null;
    } catch {
      return "记录目录已切换，但选择未能保存；下次启动时可能需要重新选择。";
    } finally {
      if (handle !== null) await handle.close().catch(() => undefined);
      await fsp.unlink(temporary).catch(() => undefined);
    }
  }

  async function discover(path: string): Promise<string> {
    const input = path.trim();
    if (input === "" || input.length > RUNS_SOURCE_MAX_PATH_LENGTH || input.includes("\0")) {
      throw new RunsSourceInputError("请选择有效的目录路径。");
    }
    if (!isAbsolute(input)) {
      throw new RunsSourceInputError("请选择完整的目录路径。");
    }
    let candidate: string;
    try {
      const info = await fsp.stat(input);
      if (!info.isDirectory()) throw new RunsSourceInputError("所选路径不是目录，请选择项目目录或运行记录目录。");
      candidate = await fsp.realpath(input);
    } catch (error) {
      if (error instanceof RunsSourceInputError) throw error;
      if (errorCode(error) === "ENOENT") throw new RunsSourceInputError("所选目录不存在，请重新选择。");
      throw new RunsSourceInputError("所选目录暂时无法读取，请检查访问权限后重试。");
    }
    const childRuns = join(candidate, "runs");
    if (await isDirectory(childRuns)) return canonicalDirectory(childRuns);
    if (await isFile(join(candidate, "se.toml"))) return childRuns;
    return candidate;
  }

  async function loadWork(): Promise<void> {
    notice = null;
    selectedPath = null;
    recentPaths = [];
    if (storeFile === null) return;
    let parsed: unknown;
    try {
      parsed = JSON.parse(await fsp.readFile(storeFile, "utf8"));
    } catch (error) {
      if (errorCode(error) !== "ENOENT") notice = "运行记录来源设置无法读取，已使用默认目录。";
      return;
    }
    const stored = storedPreference(parsed);
    if (stored === null) {
      notice = "运行记录来源设置无法读取，已使用默认目录。";
      return;
    }
    const existingRecent: string[] = [];
    for (const path of stored.recentPaths) {
      if (isAbsolute(path) && await isDirectory(path)) {
        existingRecent.push(await canonicalDirectory(path));
      }
    }
    if (stored.currentPath !== null) {
      if (isAbsolute(stored.currentPath) && await isDirectory(stored.currentPath)) {
        const current = await canonicalDirectory(stored.currentPath);
        if (!samePath(current, defaultPath)) selectedPath = current;
      } else {
        notice = "上次选择的记录目录已不存在，已改回默认目录。请重新选择记录目录。";
      }
    }
    recentPaths = cleanRecent(existingRecent, selectedPath);
  }

  return {
    load(): Promise<void> {
      return enqueue(loadWork);
    },
    snapshot,
    select(path: string): Promise<RunsSourceSnapshot> {
      return enqueue(async () => {
        const discovered = await discover(path);
        const previous = selectedPath;
        const next = samePath(discovered, defaultPath) ? null : discovered;
        selectedPath = next;
        recentPaths = cleanRecent(
          [discovered, ...(previous === null ? [] : [previous]), ...recentPaths],
          selectedPath,
        );
        notice = null;
        notice = await save();
        return snapshot();
      });
    },
    reset(): Promise<RunsSourceSnapshot> {
      return enqueue(async () => {
        const previous = selectedPath;
        selectedPath = null;
        recentPaths = cleanRecent(
          [...(previous === null ? [] : [previous]), ...recentPaths],
          selectedPath,
        );
        notice = null;
        notice = await save();
        return snapshot();
      });
    },
  };
}
