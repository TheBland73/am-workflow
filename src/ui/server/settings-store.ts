/** Controlled storage for versioned, non-secret user preferences (app data directory only). */
import { randomBytes } from 'node:crypto';
import * as fsp from 'node:fs/promises';
import { dirname, join, resolve } from 'node:path';
import {
  DEFAULT_APP_SETTINGS,
  parseAppSettings,
  type AppSettings,
  type SettingsSnapshot,
  type SettingsStatus,
} from '../../shared/settings-contract.ts';

export class SettingsValidationError extends Error {
  readonly issues: readonly string[];
  constructor(issues: readonly string[]) {
    super(`设置无效：${issues.join('；')}`);
    this.name = 'SettingsValidationError';
    this.issues = issues;
  }
}

export interface SettingsStore {
  snapshot(): SettingsSnapshot;
  load(): Promise<SettingsSnapshot>;
  save(input: unknown): Promise<SettingsSnapshot>;
}

export function settingsFilePath(userDataDir: string): string {
  return join(resolve(userDataDir), 'settings.json');
}

export function createSettingsStore(file: string | null): SettingsStore {
  let snapshot: SettingsSnapshot = { settings: { ...DEFAULT_APP_SETTINGS }, status: 'defaults', warning: null };
  let loaded = false;
  let queue: Promise<unknown> = Promise.resolve();

  function fallback(status: SettingsStatus, warning: string | null): SettingsSnapshot {
    snapshot = { settings: { ...DEFAULT_APP_SETTINGS }, status, warning };
    return snapshot;
  }

  async function readFromDisk(): Promise<SettingsSnapshot> {
    if (file === null) {
      return fallback('defaults', '应用数据目录尚未由宿主提供，设置仅在本次会话生效。');
    }
    let text: string;
    try {
      text = await fsp.readFile(file, 'utf8');
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === 'ENOENT') {
        return fallback('defaults', null);
      }
      return fallback('corrupt', '设置文件无法读取，已使用默认值；原文件未被修改。');
    }
    let raw: unknown;
    try {
      raw = JSON.parse(text);
    } catch {
      return fallback('corrupt', '设置文件不是有效的 JSON，已使用默认值；原文件未被修改。');
    }
    const parsed = parseAppSettings(raw);
    if (!parsed.ok) {
      return fallback('corrupt', `设置文件包含无效或未知字段（${parsed.issues.join('；')}），已使用默认值；原文件未被修改。`);
    }
    snapshot = { settings: parsed.settings, status: 'saved', warning: null };
    return snapshot;
  }

  async function writeToDisk(settings: AppSettings): Promise<SettingsSnapshot> {
    if (file === null) {
      snapshot = { settings, status: 'defaults', warning: '应用数据目录尚未由宿主提供，设置仅在本次会话生效。' };
      return snapshot;
    }
    await fsp.mkdir(dirname(file), { recursive: true });
    const temporary = `${file}.${randomBytes(6).toString('hex')}.tmp`;
    try {
      await fsp.writeFile(temporary, `${JSON.stringify(settings, null, 2)}\n`, { encoding: 'utf8', mode: 0o600, flag: 'wx' });
      await fsp.rename(temporary, file);
    } catch (error) {
      await fsp.rm(temporary, { force: true }).catch(() => undefined);
      throw error;
    }
    snapshot = { settings, status: 'saved', warning: null };
    return snapshot;
  }

  return {
    snapshot: () => snapshot,
    load: () => {
      if (!loaded) {
        loaded = true;
        queue = queue.then(readFromDisk, readFromDisk);
      }
      return queue.then(() => snapshot);
    },
    save: (input: unknown) => {
      const parsed = parseAppSettings(input);
      if (!parsed.ok) return Promise.reject(new SettingsValidationError(parsed.issues));
      const operation = async (): Promise<SettingsSnapshot> => {
        loaded = true;
        return writeToDisk(parsed.settings);
      };
      const next = queue.then(operation, operation);
      queue = next.catch(() => undefined);
      return next;
    },
  };
}
