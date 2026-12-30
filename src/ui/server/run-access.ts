/**
 * Shared, read-only run file access primitives (spec-ui §2.1/§2.2, D-074).
 * Used by both the legacy single-run page server and the controlled app
 * service; neither caller keeps a private copy of the whitelist or seal gate.
 */
import * as fsp from 'node:fs/promises';
import { isAbsolute, join, relative, sep } from 'node:path';
import { isPlainObject } from '../../shared/app-contract.ts';

export const HOST = '127.0.0.1';
// #157: usage sidecars are read-only observability data; scheduling and verdicts never depend on them.
export const DATA_FILES = new Set([
  'state.json',
  'graph.json',
  'events.jsonl',
  'layout.json',
  'manifest.json',
  'usage.json',
  'usage.jsonl',
]);
export const DATA_DIRS = [
  'artifacts',
  'logs',
  'quarantine',
  'control/rejected',
  'targets',
  'evaluations',
  'acceptances',
] as const;

export type SealState = { kind: 'missing' | 'invalid' | 'sealed' | 'open' };

/** 读取 Node 系统错误的 code；非对象异常一律视为无 code。 */
export function errorCode(error: unknown): string | undefined {
  if (typeof error !== 'object' || error === null || !('code' in error)) return undefined;
  const code = (error as { code?: unknown }).code;
  return typeof code === 'string' ? code : undefined;
}

export function hasHiddenSegment(rel: string): boolean {
  return rel.split('/').some((segment) => segment.startsWith('.'));
}

/** F-observability §2.1：点文件（含 .env / .git）明确拒绝，读与列举都不得放行。 */
export function isAllowedData(rel: string): boolean {
  if (hasHiddenSegment(rel)) return false;
  return DATA_FILES.has(rel) || DATA_DIRS.some((dir) => rel === dir || rel.startsWith(`${dir}/`));
}

/** 把 /data/<rel> 转成 run 目录内的相对路径；不允许 . / .. / 反斜杠 / 空段。 */
export function dataRelative(pathname: string): { rel: string; segments: string[] } | null | undefined {
  if (pathname !== '/data' && !pathname.startsWith('/data/')) return undefined;
  let raw: string;
  try {
    raw = decodeURIComponent(pathname.slice('/data/'.length));
  } catch {
    return null;
  }
  const rel = raw.replace(/\/+$/, '');
  if (!rel || rel.includes('\\') || rel.includes('\0')) return null;
  const segments = rel.split('/');
  if (segments.some((segment) => segment === '' || segment.startsWith('.'))) return null;
  if (!isAllowedData(rel)) return null;
  return { rel, segments };
}

export function dataRealRelative(runReal: string, real: string): string | null {
  const rel = relative(runReal, real);
  if (!rel || rel.startsWith('..') || isAbsolute(rel)) return null;
  return rel.split(sep).join('/');
}

export function stripBom(text: string): string {
  return text.charCodeAt(0) === 0xfeff ? text.slice(1) : text;
}

export async function readJsonFile<T>(path: string): Promise<T> {
  return JSON.parse(stripBom(await fsp.readFile(path, 'utf8'))) as T;
}

/**
 * 封存门只读 manifest（G-69 / spec-infra §1.2）。读不到 / JSON 损坏一律按
 * 不可写处理，绝不吞成“未封存”；UTF-8 BOM 视为合法编码先剥掉再解析。
 */
export async function readSealState(runDir: string): Promise<SealState> {
  let raw: string;
  try {
    raw = await fsp.readFile(join(runDir, 'manifest.json'), 'utf8');
  } catch (error) {
    const code = errorCode(error);
    if (code === 'ENOENT' || code === 'ENOTDIR') return { kind: 'missing' };
    throw error;
  }
  let manifest: unknown;
  try {
    manifest = JSON.parse(stripBom(raw));
  } catch {
    return { kind: 'invalid' };
  }
  if (!isPlainObject(manifest)) return { kind: 'invalid' };
  if (typeof manifest.sealed_at === 'string' && manifest.sealed_at.trim() !== '') {
    return { kind: 'sealed' };
  }
  return { kind: 'open' };
}

/** stat 只把 ENOENT 视为「不存在」；EPERM/EACCES/EBUSY 等一律上抛，不得静默当成缺失。 */
export async function statOrMissing(target: string) {
  try {
    return await fsp.stat(target);
  } catch (error) {
    if (errorCode(error) === 'ENOENT') return null;
    throw error;
  }
}
